"""Grbl 1.1 / Grbl_Esp32 protocol client, running in its own thread.

The UI thread reads the public fields (plain Python values, replaced as a whole, so a
reader never sees a half-written value) and calls send() / realtime() / start_job() /
stop_job(). Everything that touches the link happens in the Grbl thread.

A job is copied to the SD card in the DLC32 and run from there if it has one (PiJob.card).
Otherwise it is streamed: streaming uses Grbl's character-counting protocol: lines are sent while the
bytes not yet acknowledged fit in the controller's receive buffer.
"""
import collections
import math
import re
import threading
import time

from . import linkcheck
from .link import LinkError

ST_UNKNOWN, ST_IDLE, ST_RUN, ST_HOLD, ST_JOG, ST_ALARM, ST_DOOR, ST_CHECK, ST_HOME, ST_SLEEP = range(10)
_STATES = {"Idle": ST_IDLE, "Run": ST_RUN, "Hold": ST_HOLD, "Jog": ST_JOG, "Alarm": ST_ALARM, "Door": ST_DOOR,
           "Check": ST_CHECK, "Home": ST_HOME, "Sleep": ST_SLEEP}

# real-time command bytes
RT_STATUS = b"?"
RT_HOLD = b"!"
RT_RESUME = b"~"
RT_RESET = b"\x18"
RT_JOG_CANCEL = b"\x85"
RT_FEED_100, RT_FEED_PLUS10, RT_FEED_MINUS10, RT_FEED_PLUS1, RT_FEED_MINUS1 = b"\x90", b"\x91", b"\x92", b"\x93", b"\x94"
RT_RAPID_100, RT_RAPID_50, RT_RAPID_25 = b"\x95", b"\x96", b"\x97"
RT_SPIN_100, RT_SPIN_PLUS10, RT_SPIN_MINUS10 = b"\x99", b"\x9A", b"\x9B"
RT_FLOOD_TOGGLE, RT_MIST_TOGGLE = b"\xA0", b"\xA1"

LOG_TX, LOG_RX, LOG_ERR, LOG_INFO = range(4)

ALARMS = {
    1: "Hard limit", 2: "Soft limit", 3: "Reset while moving", 4: "Probe fail: already touching",
    5: "Probe fail: no contact", 6: "Homing fail: reset", 7: "Homing fail: door open",
    8: "Homing fail: pull-off", 9: "Homing fail: no switch", 10: "Homing fail: dual axis",
    20: "Emergency stop",
}
ERRORS = {
    1: "Expected command letter", 2: "Bad number format", 3: "Invalid $ statement", 4: "Negative value",
    5: "Homing not enabled", 6: "Step pulse too short", 7: "Settings read failed", 8: "Not idle",
    9: "Locked: alarm or jog", 10: "Soft limits need homing", 11: "Line too long", 12: "Step rate too high",
    13: "Safety door open", 14: "Startup line too long", 15: "Travel exceeded", 16: "Invalid jog command",
    17: "Laser mode needs PWM", 20: "Unsupported command", 21: "Modal group conflict",
    22: "Feed rate not set", 23: "Needs an integer", 24: "Two commands need axis words",
    25: "Repeated word", 26: "No axis words", 27: "Invalid line number", 28: "Missing value",
    29: "G59.x not supported", 30: "G53 needs G0 or G1", 31: "Axis words not used",
    32: "Arc needs in-plane axis", 33: "Invalid target", 34: "Arc radius error", 35: "Arc needs offsets",
    36: "Unused words", 37: "Tool offset axis error", 38: "Tool number too big",
    60: "SD card not mounted", 61: "SD read failed", 62: "SD folder failed", 63: "SD folder empty",
    64: "SD file empty", 65: "SD file not found", 66: "SD open failed", 67: "SD card busy",
    70: "Bluetooth failed", 71: "WiFi failed", 80: "Number out of range", 81: "Invalid value",
    90: "Message failed", 100: "NVS write failed", 101: "NVS read failed", 110: "Authentication failed",
    120: "Another client is running a job", 130: "Jog cancelled",
    140: "E-stop: release the button first",
}


def alarm_text(code):
    return ALARMS.get(code, "Unlock or home")


def error_text(code):
    return ERRORS.get(code, "Command rejected")


def _floats(s, n=3):
    out = []
    for part in s.split(","):
        try:
            out.append(float(part))
        except ValueError:
            out.append(0.0)
    while len(out) < n:
        out.append(0.0)
    return out


# Lines only a controller sends. While the DLC32 is held in reset or has no power its TX pin floats,
# so whatever else arrives then is noise and must not count as an answer.
_REPLY = re.compile(r"<[A-Z][a-z]+[|:>]|ok$|error[: ]\s*\d|ALARM:\d|Grbl \d|\[[A-Z0-9]+:|\$[0-9A-Za-z/_]+=")

ESTOP_RESET = "$EStop/Reset"  # our DLC32 build: refused (error 140) while the button is still in

# commands a PC program may still send after an E-stop, before it is reset on the screen
_READ_ONLY = ("$$", "$I", "$G", "$#", "$N", "$")


class PiJob:
    """State of a job started from the Pi: streamed, or run from the DLC32's SD card."""

    IDLE, RUNNING, PAUSED, STOPPING, DONE, ABORTED = "idle", "running", "paused", "stopping", "done", "aborted"

    def __init__(self, job):
        self.job = job
        self.state = PiJob.RUNNING
        self.sent = 0           # lines written to the controller
        self.acked = 0          # lines answered with ok / error
        self.exec_line = 0      # index of the line the machine is executing (estimate)
        self.exec_seg = 0
        self.errors = 0
        self.error_msg = ""
        # Checksums (linkcheck.py), with firmware that has them. None: lines go out as they are.
        self.link = None        # "start" until the controller has agreed, then "run"
        self.link_tries = 0     # goes at the same point without getting any further
        self.accepted = 0       # lines the controller has taken; the closing line counts too
        self.query = None       # `sent` when we asked where the controller is
        self.rewind_at = None   # last answer while going back to `accepted`
        self.wait_from = 0.0    # last answer, or last time we asked
        self.resent = 0         # damaged or lost lines
        # From the DLC32's SD card: "copy" while the lines go there, then "run". None: streamed.
        # While it runs, `sent` and `acked` are the lines the DLC32 says it has taken.
        self.card = None
        self.card_missing = 0   # status reports in a row that didn't mention the job
        self.started = time.monotonic()
        self.ended = None

    @property
    def elapsed(self):
        return (self.ended or time.monotonic()) - self.started

    @property
    def progress(self):
        """0..1, by estimated machine time of the executing line. While copying: how much is copied."""
        j = self.job
        if self.copying:
            return min(1.0, self.accepted / j.total) if j.total else 0.0
        if self.state == PiJob.DONE:
            return 1.0
        if not j.total:
            return 0.0
        if j.est_seconds > 0 and j.t_end:
            done_t = j.t_end[self.exec_line - 1] if self.exec_line > 0 else 0.0
            return max(0.0, min(1.0, done_t / j.est_seconds))
        return self.exec_line / j.total

    @property
    def remaining(self):
        """Estimated seconds left, scaled by how the job has run so far."""
        j = self.job
        if self.state == PiJob.DONE:
            return 0.0
        done_t = j.t_end[self.exec_line - 1] if (j.t_end and self.exec_line > 0) else 0.0
        left = max(0.0, j.est_seconds - done_t)
        if done_t > 20 and self.elapsed > 20:
            ratio = max(0.5, min(3.0, self.elapsed / done_t))
            left *= ratio
        return left

    @property
    def copying(self):
        return self.card == "copy"

    @property
    def active(self):
        return self.state in (PiJob.RUNNING, PiJob.PAUSED, PiJob.STOPPING)


class RemoteStats:
    """A PC program (G-code sender) connected through the Pi's network bridge."""

    def __init__(self, peer):
        self.peer = peer
        self.sent = 0
        self.acked = 0
        self.errors = 0
        self.last_line = ""     # last line the controller accepted
        self.last_at = 0.0
        self.since = time.monotonic()
        self.stream_start = None  # when the current burst of lines began
        self.stream_lines = 0

    @property
    def streaming(self):
        return time.monotonic() - self.last_at < 3.0


class Grbl:
    POLL_S = 0.2           # status report period while connected
    POLL_SLOW_S = 1.0      # while not answering
    LINK_TIMEOUT = 2.5     # no reply for this long = not connected
    REBOOT_GAP = 1.0       # a start-up banner after this much silence = the controller restarted
    OK_TIMEOUT = 20.0      # give up waiting for "ok" to a UI command
    PLAN_SIZE = 16

    def __init__(self, link, rx_buffer=127, status_ms=200):
        self.link = link
        self.rx_buffer = rx_buffer
        self.POLL_S = status_ms / 1000.0
        self._lock = threading.Lock()
        self._cmdq = collections.deque()
        self._rtq = collections.deque()
        self._inflight = collections.deque()  # (length, tag, text)
        self._thread = None
        self._stop = threading.Event()
        self._new_link = None
        self._next_open = 0.0
        self._last_poll = 0.0
        self._last_rx = 0.0
        self._stop_pending_at = None
        self._hold_sent_at = 0.0
        self._reset_sent_at = 0.0
        self.use_card = True
        self._scan_n = []
        self._after_connect = False
        # Emergency stop: None, "active", or "released" (button out, not reset on the screen yet).
        # The DLC32 reports its E-stop input itself (estop_dlc). A controller that goes silent
        # (no power, cable off, held in reset through J5) is treated as a stop too. Kept when
        # the link reopens.
        self.estop = None
        self.estop_dlc = False       # reported by the DLC32, which then also holds the stop
        self.estop_restarted = False  # the controller restarted: its position is lost
        self.reset_state()

        self.log = collections.deque(maxlen=400)
        self.log_seq = 0
        self.msg = ""
        self.msg_err = False
        self.msg_seq = 0
        self.msg_time = 0.0
        self.seq = 0             # bumps on any change, so the UI knows to redraw
        self.bridge = None       # network bridge (bridge.py), set by the app
        self._remoteq = collections.deque()
        self.remote = None       # RemoteStats while a PC program is connected through the bridge
        self.last_status = ""    # raw last status report, answered to the PC's "?"
        self.sent_count = 0      # for tests: everything written, in order
        self.sent_lines = collections.deque(maxlen=200)

    # ------------------------------------------------------------------ state
    def reset_state(self):
        self.link_open = False
        self.connected = False
        self.state = ST_UNKNOWN
        self.state_text = "----"
        self.mpos = (0.0, 0.0, 0.0)
        self.wpos = (0.0, 0.0, 0.0)
        self.wco = (0.0, 0.0, 0.0)
        self.feed = 0.0
        self.spindle = 0.0
        self.ov = (100, 100, 100)
        self.pins = ""
        self.spindle_on = self.spindle_ccw = self.flood = self.mist = False
        self.buf_blocks = None
        self.buf_bytes = None
        self.sd_running = False
        self.sd_pct = 0.0
        self.sd_file = ""
        self.sd_line = 0
        self.sd_line_text = ""
        self.sd_started = None
        self.version = ""
        self.alarm_code = None   # code of the last ALARM:n line
        self.card = None    # (lines taken, lines, state, error) from |Job:, a job on the DLC32's SD card
        self.settings = {}
        self.settings_seq = 0
        self.modal = ""
        self.probe = None   # (x, y, z, ok) from [PRB:...]
        self.ip = ""
        self.net = None     # dict(mode, state, signal, ip, ssid) from [NET:...]
        self.net_seq = 0
        self.net_unsupported = False
        self.scan_busy = False
        self.aps = []
        self.aps_seq = 0
        self.sd_files = []
        self.sd_files_loading = False
        self.sd_files_seq = 0
        self.job = None     # PiJob

    def _changed(self):
        self.seq += 1

    def set_msg(self, text, err=False):
        self.msg = text
        self.msg_err = err
        self.msg_time = time.monotonic()
        self.msg_seq += 1
        self._changed()

    def _log(self, kind, text):
        for secret in ("$Net/Pass=", "[ESP101]"):
            if text.startswith(secret):
                text = secret + ("********" if len(text) > len(secret) else "")
        self.log.append((kind, text))
        self.log_seq += 1
        self._changed()

    def clear_log(self):
        self.log.clear()
        self.log_seq += 1
        self._changed()

    # ------------------------------------------------------------------ derived
    @property
    def job_active(self):
        return self.sd_running or (self.job is not None and self.job.active) or self.state in (ST_RUN, ST_HOLD)

    @property
    def card_busy(self):
        """The DLC32 is copying, running or holding a job on its SD card, and takes no other lines."""
        return self.card is not None and self.card[2] in "SRE"

    @property
    def can_move(self):
        return self.connected and self.estop is None and self.state in (ST_IDLE, ST_JOG) and not self.job_active

    @property
    def spindle_max(self):
        try:
            return float(self.settings.get("30", 0) or 0)
        except ValueError:
            return 0.0

    def setting_float(self, key, default=0.0):
        try:
            return float(self.settings.get(str(key), default))
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------ UI calls
    def start(self):
        self._thread = threading.Thread(target=self._run, name="grbl", daemon=True)
        self._thread.start()

    def shutdown(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        try:
            self.link.close()
        except Exception:  # noqa: BLE001
            pass

    def set_link(self, link):
        """Switch to another link (from Setup). Takes effect in the Grbl thread."""
        self._new_link = link

    def send(self, line, quiet=False):
        """Queue a command line. Returns False (and says why in the top bar) if not possible now."""
        if not self.connected:
            if not quiet:
                self.set_msg("Not connected", True)
            return False
        if self.estop is not None:
            if not quiet:
                self.set_msg("Reset the E-stop first", True)
            return False
        if (self.job is not None and self.job.active) or self.card_busy:
            if not quiet:
                self.set_msg("Job running: wait or stop it first", True)
            return False
        with self._lock:
            if len(self._cmdq) > 32:
                return False
            self._cmdq.append(line)
        return True

    # ---- emergency stop
    def clear_estop(self):
        """The Reset / OK button. Only possible once the E-stop is released again."""
        if self.estop != "released":
            return
        if self.estop_dlc:
            # the DLC32 holds the stop: ask it, and wait until its status says it is over
            if not self.estop_resetting:
                with self._lock:
                    self._cmdq.append(ESTOP_RESET)
        else:
            self._estop_end()
        self._changed()

    @property
    def estop_resetting(self):
        return ESTOP_RESET in self._cmdq or any(ref == ESTOP_RESET for _, _, ref in list(self._inflight))

    def _estop_begin(self, why, dlc=False):
        if self.estop is None:
            self.estop_restarted = False
        if self.estop != "active":
            self._log(LOG_ERR, why)
        self.estop = "active"
        self.estop_dlc = dlc
        with self._lock:
            self._cmdq.clear()  # nothing queued before the stop may run after it
            self._remoteq.clear()
            self._inflight.clear()
        if not dlc:
            self.last_status = ""   # no longer true: don't keep telling the PC "Run"
        self._stop_pending_at = None
        j = self.job
        if j is not None and j.active:
            j.state = PiJob.ABORTED
            j.ended = time.monotonic()
            j.error_msg = why
        self._changed()

    def _estop_release(self):
        self.estop = "released"
        self._log(LOG_INFO, "E-stop released" if self.estop_dlc else "Controller answering again")
        self._changed()

    def _estop_end(self):
        self.estop = None
        self.estop_dlc = self.estop_restarted = False
        self._log(LOG_INFO, "E-stop reset")
        self.set_msg("Stop cleared: check X, Y and Z")

    def _estop_status(self, field):
        """The |ES: field of a status report: "1" button in, "0" released but not reset, None no stop."""
        if field is None:
            if self.estop_dlc:
                self._estop_end()
            return
        if not self.estop_dlc or (field == "1" and self.estop != "active"):
            self._estop_begin("E-stop pressed", dlc=True)
        if field != "1" and self.estop == "active":
            self._estop_release()

    def realtime(self, byte):
        with self._lock:
            self._rtq.append(byte)

    # ---- network bridge (called from the bridge thread)
    def remote_connected(self, peer):
        self.remote = RemoteStats(peer)
        self._log(LOG_INFO, f"PC connected: {peer}")
        self.set_msg(f"PC connected: {peer}")

    def remote_disconnected(self):
        with self._lock:
            self._remoteq.clear()
        if self.remote is not None:
            self._log(LOG_INFO, f"PC disconnected: {self.remote.peer}")
            self.set_msg("PC disconnected")
        self.remote = None

    def remote_line(self, line):
        """A command line from the PC. Answered through the bridge when the controller replies."""
        if not self.connected:
            return "error:9"
        if (self.job is not None and self.job.active) or self.card_busy:
            return "error:8"  # the Pi is running a job itself
        if self.estop is not None and line.strip() not in _READ_ONLY:
            return "error:9"  # not until the E-stop is reset on the screen
        with self._lock:
            self._remoteq.append(line)
        return None

    def remote_realtime(self, byte):
        if byte == RT_STATUS:
            return self.last_status or None  # answered from the Pi's own polling
        self.realtime(byte)
        return None

    @property
    def remote_busy(self):
        return bool(self._remoteq) or any(tag == "remote" for _, tag, _ in self._inflight)

    def jog_cancel(self):
        """Stop a jog, including one still queued or not yet parsed by the controller."""
        with self._lock:
            for c in [c for c in self._cmdq if c.startswith("$J=")]:
                self._cmdq.remove(c)
            if any(tag == "cmd" and str(ref).startswith("$J=") for _, tag, ref in self._inflight):
                self._cancel_jog_on_ok = True
        self.realtime(RT_JOG_CANCEL)

    _cancel_jog_on_ok = False

    def queue_idle(self):
        return not self._cmdq and not self._inflight

    def start_job(self, job):
        if not self.can_move:
            self.set_msg("Controller not ready", True)
            return False
        if not job.total:
            self.set_msg("Nothing to run in this file", True)
            return False
        if job.reject is not None:
            i, code = job.reject
            self.set_msg(f"Not started. Line {job.src_line[i]}: error {code}: {error_text(code)}", True)
            return False
        if self.remote_busy:
            self.set_msg("The PC is sending to the controller", True)
            return False
        with self._lock:
            self._cmdq.clear()
            j = PiJob(job)
            j.link = "start" if linkcheck.supported(self.version) else None
            if self.use_card and linkcheck.card_supported(self.version):
                j.card = "copy"
            self.job = j
        self._log(LOG_INFO, f"Job started: {job.name} ({job.total} lines)")
        if j.link is None:
            self._log(LOG_INFO, "This controller can't check lines for damage")
        self.set_msg(f"Copying {job.name} to the DLC32" if j.card else f"Running {job.name}")
        return True

    def resume_job(self):
        """Carry on after a feed hold. Not after a rejected line: the controller skipped it, so
        every move after it would start from the wrong place."""
        j = self.job
        if j and j.state == PiJob.PAUSED:
            self.set_msg("The controller rejected a line: stop the job", True)
            return
        self.realtime(RT_RESUME)
        self._changed()

    def stop_job(self):
        """Feed hold, then soft reset once the machine has stopped (or after 5 s)."""
        if self.job is not None and self.job.active:
            self.job.state = PiJob.STOPPING
        self.realtime(RT_HOLD)
        self._stop_pending_at = self._hold_sent_at = time.monotonic()
        self._changed()

    def dismiss_job(self):
        if self.job is not None and not self.job.active:
            self.job = None
            self._changed()

    # ------------------------------------------------------------------ thread
    def _run(self):
        while not self._stop.is_set():
            if self._new_link is not None:
                try:
                    self.link.close()
                except Exception:  # noqa: BLE001
                    pass
                self.link = self._new_link
                self._new_link = None
                self._link_lost("Link changed", quiet=True)
                self.estop = None
                self.estop_dlc = False
                self._next_open = 0.0
            if not self.link.is_open:
                now = time.monotonic()
                if now >= self._next_open:
                    try:
                        ok = self.link.open()
                    except Exception:  # noqa: BLE001
                        ok = False
                    if ok:
                        self._link_opened()
                    else:
                        self._next_open = now + 2.0
                time.sleep(0.05)
                continue
            try:
                line = self.link.readline(0.01)
                n = 0
                while line is not None:
                    if line:
                        self.handle_line(line)
                    n += 1
                    if n > 200:
                        break
                    line = self.link.readline(0)
                self._service()
            except LinkError as e:
                self._link_lost(f"Link lost: {e}")

    def _write(self, data):
        self.link.write(data)

    def _write_rt(self, byte):
        """A real-time command. While lines are checked the controller takes one inside a line for
        noise, so end the line first in case its own end was damaged."""
        j = self.job
        ours = j is not None and j.active
        start = b"\n" if byte in (RT_HOLD, RT_RESUME, RT_RESET) and ((ours and j.link) or self.card_busy) else b""
        if byte != RT_HOLD and ((ours and j.card == "run") or self.card_busy):
            byte *= 2  # the DLC32 ignores a single one then: it could be noise
        self._write(start + byte)

    def _link_opened(self):
        self.reset_state_keep_log()
        self.link_open = True
        self._last_rx = time.monotonic()
        self._last_poll = 0.0
        self._after_connect = True
        self._log(LOG_INFO, f"Opened {getattr(self.link, 'port_open', '') or self.link.name}")
        self._changed()

    def reset_state_keep_log(self):
        with self._lock:
            self._cmdq.clear()
            self._inflight.clear()
        job = self.job
        self.reset_state()
        if job is not None and job.active:
            job.state = PiJob.ABORTED
            job.ended = time.monotonic()
            job.error_msg = "Link lost during the job"
            self.job = job

    def _link_lost(self, why, quiet=False):
        try:
            self.link.close()
        except Exception:  # noqa: BLE001
            pass
        was = self.connected
        self.reset_state_keep_log()
        self._next_open = time.monotonic() + 2.0
        if was and not quiet:
            self.set_msg(why, True)
        self._changed()

    def _service(self):
        now = time.monotonic()
        # real-time bytes first
        while self._rtq:
            with self._lock:
                b = self._rtq.popleft()
            self._write_rt(b)
            name = {RT_HOLD: "[feed hold]", RT_RESUME: "[resume]", RT_RESET: "[reset]",
                    RT_JOG_CANCEL: "[jog cancel]"}.get(b)
            if name:
                self._log(LOG_TX, name)

        # link timeout
        if self.connected and now - self._last_rx > self.LINK_TIMEOUT:
            self.connected = False
            self.state = ST_UNKNOWN
            self.state_text = "----"
            # also drops queued commands: never replay stale ones (e.g. jogs) when it answers again
            self._estop_begin("Controller stopped answering")
            self.set_msg("No reply from controller", True)

        # stop sequence: reset once at rest
        if self._stop_pending_at is not None:
            if self.state == ST_RUN and now - self._hold_sent_at > 0.6:
                self._hold_sent_at = now  # still moving: the hold got lost
                self._write_rt(RT_HOLD)
            rested = self.state_text.startswith("Hold:0") or self.state in (ST_IDLE, ST_ALARM, ST_UNKNOWN)
            if rested or now - self._stop_pending_at > 5.0:
                self._stop_pending_at = None
                self._write_rt(RT_RESET)
                self._reset_sent_at = now
                self._log(LOG_TX, "[reset]")
                with self._lock:
                    self._cmdq.clear()
                    self._remoteq.clear()
                    self._inflight.clear()
                if self.job is not None and self.job.active:
                    self.job.state = PiJob.ABORTED
                    self.job.ended = now
                    self.job.error_msg = "Stopped"
                self.set_msg("Stopped")

        # UI command timeout
        if self._inflight and self._inflight[0][1] == "cmd" and now - self._inflight_at > self.OK_TIMEOUT:
            self._inflight.popleft()

        if self.connected:
            self._send_job_lines()
            self._send_remote_lines()
            self._send_commands()

        period = self.POLL_S if self.connected else self.POLL_SLOW_S
        if now - self._last_poll >= period:
            self._last_poll = now
            self._write(RT_STATUS)

    _inflight_at = 0.0

    def _send_commands(self):
        # UI commands go one at a time (wait for ok), and never while a job is streaming
        if self._inflight or not self._cmdq:
            return
        if (self.job is not None and self.job.active) or self.card_busy:
            return
        with self._lock:
            line = self._cmdq.popleft()
        if line.startswith("$SD/List"):
            self.sd_files = []
            self.sd_files_loading = True
        if line.startswith("$Net/Scan"):
            self._scan_n = []
        data = (line + "\n").encode("utf-8", "replace")
        self._write(data)
        self._inflight.append((len(data), "cmd", line))
        self._inflight_at = time.monotonic()
        self.sent_lines.append(line)
        self._log(LOG_TX, line)

    def _send_remote_lines(self):
        used = sum(n for n, _, _ in self._inflight)
        while self._remoteq:
            text = self._remoteq[0]
            data = (text + "\n").encode("utf-8", "replace")
            if self._inflight and used + len(data) > self.rx_buffer:
                break
            with self._lock:
                self._remoteq.popleft()
            self._write(data)
            self._inflight.append((len(data), "remote", text))
            self.sent_lines.append(text)
            used += len(data)
            r = self.remote
            if r is not None:
                r.sent += 1

    def _to_pc(self, line):
        b = self.bridge
        if b is not None and self.remote is not None:
            b.send_line(line)

    def _send_job_lines(self):
        j = self.job
        if j is None or j.state != PiJob.RUNNING or j.card == "run":
            return
        if j.link:
            self._send_checked_lines(j)
            return
        lines = j.job.lines
        used = sum(n for n, _, _ in self._inflight)
        burst = 0
        while j.sent < len(lines) and burst < 50:
            text = lines[j.sent]
            data = (text + "\n").encode("utf-8", "replace")
            if self._inflight and used + len(data) > self.rx_buffer:
                break
            self._write(data)
            self._inflight.append((len(data), "job", j.sent))
            self.sent_lines.append(text)
            used += len(data)
            j.sent += 1
            burst += 1

    # ---- job lines with a counter and checksum (linkcheck.py). Line i has counter i + 1.
    LINK_WAIT = 2.0    # no answer for this long: ask where the controller is
    LINK_TRIES = 20
    COPY_WAIT = 4.0    # for the answer to a new copy: the DLC32 looks for its card first
    LINK_QUIET = 0.15  # after a damaged line: long enough for the lines already sent to be refused

    def _send_checked_lines(self, j):
        now = time.monotonic()
        if j.link == "start":
            if self._inflight and (self._inflight[0][1] != "link" or 
                                   now - j.wait_from < (self.COPY_WAIT if j.copying else 1.0)):
                return
            self._inflight.clear()
            j.link_tries += 1
            if j.link_tries > (self.LINK_TRIES // 4 if j.copying else self.LINK_TRIES):
                self._not_started(j, "the wire to the controller is too noisy")
                return
            data = linkcheck.frame(linkcheck.COPY if j.copying else linkcheck.START, 0)
            self._write(data)
            self._inflight.append((len(data), "link", None))
            j.wait_from = now
            return
        if j.rewind_at is not None:
            if now - j.rewind_at < self.LINK_QUIET:
                return
            j.rewind_at = j.query = None
            self._inflight.clear()
            j.sent = j.accepted
            j.link_tries += 1
            j.wait_from = now
        elif self._inflight and self.state != ST_HOLD and now - j.wait_from > self.LINK_WAIT:
            # Either the controller is busy with a long move, or a line end or an answer was lost.
            # The empty line ends a broken line and asks which one is next.
            self._write(b"\n")
            j.query = j.sent
            j.wait_from = now + 3.0
        if j.link_tries > self.LINK_TRIES and j.copying:
            self._not_started(j, "the wire to the controller is too noisy")
            return
        if j.link_tries > self.LINK_TRIES:
            j.state = PiJob.PAUSED
            j.error_msg = "The wire to the controller is too noisy"
            self.set_msg(j.error_msg, True)
            self._write_rt(RT_HOLD)
            self._log(LOG_TX, "[feed hold]")
            return
        lines = j.job.lines
        used = sum(n for n, _, _ in self._inflight)
        burst = 0
        while j.sent <= len(lines) and burst < 50:
            text = lines[j.sent] if j.sent < len(lines) else (linkcheck.RUN if j.copying else linkcheck.STOP)
            data = linkcheck.frame(text, j.sent + 1)
            if self._inflight and used + len(data) > self.rx_buffer:
                break
            if not self._inflight:
                j.wait_from = now
            self._write(data)
            self._inflight.append((len(data), "job", j.sent))
            self.sent_lines.append(text)
            used += len(data)
            j.sent += 1
            burst += 1

    def _not_started(self, j, why):
        """Give up copying a job. Nothing has moved, and a reset makes the DLC32 forget the copy."""
        j.state = PiJob.ABORTED
        j.ended = time.monotonic()
        j.error_msg = "Not started: " + why
        self._log(LOG_ERR, j.error_msg)
        self.set_msg(j.error_msg, True)
        self._inflight.clear()
        if j.copying:
            self._write(b"\n" + RT_RESET)
            self._reset_sent_at = j.ended

    def _card_runs(self, j):
        """The whole job is on the card and the DLC32 has started it."""
        j.card = "run"
        j.sent = j.acked = 0
        j.started = time.monotonic()
        self._inflight.clear()
        self._log(LOG_INFO, "Copied and checked: running from the DLC32's SD card" +
                  (f" ({j.resent} damaged lines sent again)" if j.resent else ""))
        self.set_msg(f"Running {j.job.name}")

    def _link_reply(self, damaged, counter):
        """[RESEND:hh] or [LINE:hh]: the controller has taken every line before counter hh."""
        j = self.job
        if j is None or j.link != "run" or j.state != PiJob.RUNNING or j.card == "run":
            return
        now = time.monotonic()
        n = j.accepted + ((counter - j.accepted - 1) & 0xFF)
        if n > j.sent:
            return  # can't be: the answer itself was damaged
        self._accepted(j, n)
        if j.card == "run":
            return
        while self._inflight and self._inflight[0][2] < n:
            self._inflight.popleft()
        if not damaged:
            if j.query is None:
                return
            damaged = n < j.query
            j.query = None
        if damaged:
            if j.rewind_at is None:
                j.resent += 1
                src = j.job.src_line[n] if n < len(j.job.src_line) else "end"
                self._log(LOG_INFO, f"Line {src} was damaged on the wire: sent again")
            j.rewind_at = now

    def _accepted(self, j, n):
        if n > j.accepted:
            j.accepted = n
            j.link_tries = 0
        j.wait_from = time.monotonic()
        if not j.copying:
            j.acked = max(j.acked, min(n, j.job.total))
        elif n > j.job.total:
            self._card_runs(j)
            return
        if j.rewind_at is not None:
            j.rewind_at = j.wait_from

    # ------------------------------------------------------------------ parsing
    def handle_line(self, s):
        if _REPLY.match(s):
            now = time.monotonic()
            silent = now - self._last_rx
            self._last_rx = now
            restarted = s.startswith("Grbl ") and silent > self.REBOOT_GAP
            if not self.connected:
                self.connected = True
                self.set_msg("Connected")
            elif restarted and self.estop is None:
                self._estop_begin("Controller restarted")  # a press too short for the timeout
            if self.estop is not None and restarted:
                self.estop_restarted = True
            if self.estop == "active" and not self.estop_dlc:
                self._estop_release()
        elif not self.connected:
            return  # noise on the line
        if s.startswith("<"):
            self.last_status = s
            self._parse_status(s)
            if self._after_connect:
                self._after_connect = False
                self._queue_startup()
            self._changed()
            return
        if s == "ok":
            self._reply(None)
            return
        if s.startswith("error"):
            # "error:N" (Grbl) or "error N" (Grbl_Esp32 busy reply)
            m = re.search(r"(\d+)", s)
            code = int(m.group(1)) if m else 0
            j = self.job
            if not (j is not None and j.link and (j.link == "start" or j.state == PiJob.PAUSED)):
                # (checked lines after a rejected one are all refused with the same error)
                self._log(LOG_ERR, s)
            self._reply(code)
            return
        m = re.fullmatch(r"\[(RESEND|LINE):([0-9A-F]{2})\]", s)
        if m:
            self._link_reply(m.group(1) == "RESEND", int(m.group(2), 16))
            self._changed()
            return
        if self.remote is not None and s not in ("ok",) and not s.startswith("error"):
            if (self._inflight and self._inflight[0][1] == "remote") or \
                    s.startswith(("ALARM:", "[MSG:", "Grbl ", "[PRB:")):
                self._to_pc(s)
        if s.startswith("ALARM:"):
            self._log(LOG_ERR, s)
            try:
                code = int(s[6:].strip())
            except ValueError:
                code = 0
            self.state = ST_ALARM
            self.alarm_code = code or None
            self.set_msg(f"Alarm {code}: {alarm_text(code)}", True)
            with self._lock:
                self._cmdq.clear()  # anything queued behind a failed probe or homing must not run
                self._remoteq.clear()
            j = self.job
            if j is not None and j.active:
                j.state = PiJob.ABORTED
                j.ended = time.monotonic()
                j.error_msg = f"Alarm {code}: {alarm_text(code)}"
                self._inflight.clear()
            return
        if s.startswith("Grbl ") or s.startswith("[VER:"):
            if s.startswith("Grbl "):
                # controller (re)started: drop anything waiting for an answer
                if not self.version:  # the banner says less than $I, which is asked again below
                    self.version = s.split("[")[0].strip()
                with self._lock:
                    self._cmdq.clear()
                    self._remoteq.clear()
                    self._inflight.clear()
                self.sd_files_loading = False
                j = self.job
                if j is not None and j.active:
                    j.state = PiJob.ABORTED
                    j.ended = time.monotonic()
                    j.error_msg = j.error_msg or "Controller reset"
                self._log(LOG_RX, s)
                self.set_msg(s)
                self._after_connect = True
            else:
                v = s[5:].rstrip("]").split(":")[0]
                self.version = "Grbl " + v
                self._log(LOG_RX, s)
            self._changed()
            return

        self._log(LOG_RX, s)
        m = re.match(r"^\$([0-9A-Za-z/_]+)=(.*)$", s)
        if m:
            self.settings = dict(self.settings)
            self.settings[m.group(1)] = m.group(2).strip()
            self.settings_seq += 1
        elif s.startswith("[GC:"):
            self.modal = s[4:].rstrip("]")
        elif s.startswith("[PRB:"):
            body = s[5:].rstrip("]")
            parts = body.split(":")
            xyz = _floats(parts[0])
            self.probe = (xyz[0], xyz[1], xyz[2], len(parts) > 1 and parts[1].startswith("1"))
        elif s.startswith("[NET:"):
            self._parse_net(s[5:])
        elif s.startswith("[NETAP:"):
            self._parse_ap(s[7:])
        elif s.startswith("[NETSCAN:"):
            if s[9:].startswith("busy"):
                self.scan_busy = True
            else:
                self.scan_busy = False
                self.aps = list(self._scan_n)
                self.aps_seq += 1
        elif s.startswith("[FILE:"):
            self._parse_file(s)
        elif s.startswith("[MSG:"):
            self.set_msg(s[5:].rstrip("]"))
        elif re.fullmatch(r"\d+\.\d+\.\d+\.\d+", s):
            self.ip = s  # reply to [ESP111]
        self._changed()

    def _queue_startup(self):
        with self._lock:
            for c in ("$I", "$$", "$G"):
                if c not in self._cmdq:
                    self._cmdq.append(c)

    def _reply(self, code):
        if not self._inflight:
            if code is not None:
                self.set_msg(f"Error {code}: {error_text(code)}", True)
            return
        _, tag, ref = self._inflight.popleft()
        if tag == "link":
            j = self.job
            if j is None:
                return
            if code is None:
                j.link = "run"
                j.link_tries = 0
            elif j.copying and code == 60:
                j.card = None
                j.link_tries = 0
                self._log(LOG_INFO, "No SD card in the DLC32: sending the job line by line")
                self.set_msg(f"No SD card: running {j.job.name} from the Pi")
            elif j.copying and code in (8, 66, 67, 140):
                self._not_started(j, error_text(code))
            return
        if tag == "remote":
            self._to_pc("ok" if code is None else f"error:{code}")
            r = self.remote
            if r is not None:
                now = time.monotonic()
                if r.stream_start is None or now - r.last_at > 3.0:
                    r.stream_start = now
                    r.stream_lines = 0
                r.acked += 1
                r.stream_lines += 1
                r.last_line = ref
                r.last_at = now
                if code is not None:
                    r.errors += 1
                    self._log(LOG_ERR, f"PC line {ref!r}: error {code}")
            if code is None:
                self._setting_sent(ref)
            self._changed()
            return
        if tag == "job":
            j = self.job
            if j is not None and j.copying and code is not None:
                if j.state == PiJob.RUNNING:
                    self._not_started(j, "the SD card in the DLC32 failed" if code in (61, 66) else error_text(code))
            elif j is not None:
                self._accepted(j, ref + 1)
                if j.link and j.state == PiJob.PAUSED:
                    return
                if code is not None:
                    j.errors += 1
                    src = j.job.src_line[ref] if ref < len(j.job.src_line) else ref + 1
                    if j.state != PiJob.PAUSED:  # the first one is the cause, the rest follow from it
                        j.error_msg = f"Line {src}: error {code}: {error_text(code)}"
                        self.set_msg(j.error_msg, True)
                    self._log(LOG_ERR, f"line {src}: {j.job.lines[ref] if ref < j.job.total else ''}")
                    if j.state == PiJob.RUNNING:
                        j.state = PiJob.PAUSED
                        self._write_rt(RT_HOLD)
                        self._log(LOG_TX, "[feed hold]")
        else:
            if ref.startswith("$J=") and self._cancel_jog_on_ok:
                # the jog was parsed after the cancel byte arrived: cancel it again
                self._cancel_jog_on_ok = False
                self._write(RT_JOG_CANCEL)
            if ref.startswith("$SD/List"):
                self.sd_files_loading = False
                self.sd_files_seq += 1
            if code is not None:
                if ref.startswith("$Net/") and code == 3:
                    self.net_unsupported = True
                self.set_msg(f"Error {code}: {error_text(code)}", True)
            else:
                self._setting_sent(ref)
            if re.search(r"G10|G92|G5[4-9]|G43|G49|M[345]|M[789]|\$X|\$H", ref) and "$G" not in self._cmdq:
                with self._lock:
                    self._cmdq.append("$G")
        self._changed()

    def _setting_sent(self, line):
        """The controller accepted a $n=value line: keep our copy of the settings in step."""
        m = re.fullmatch(r"\$(\d+)=(-?\d+\.?\d*)", re.sub(r"\s", "", line))
        if m:
            self.settings = {**self.settings, m.group(1): m.group(2)}
            self.settings_seq += 1

    def _parse_status(self, s):
        body = s.strip("<>")
        fields = body.split("|")
        self.state_text = fields[0]
        self.state = _STATES.get(fields[0].split(":")[0], ST_UNKNOWN)
        estop = card = None
        have_m = have_w = have_sd = have_a = have_ov = have_ln = have_pn = False
        mpos = wpos = None
        for f in fields[1:]:
            if f.startswith("MPos:"):
                mpos = _floats(f[5:])
                have_m = True
            elif f.startswith("WPos:"):
                wpos = _floats(f[5:])
                have_w = True
            elif f.startswith("WCO:"):
                self.wco = tuple(_floats(f[4:])[:3])
            elif f.startswith("FS:"):
                v = _floats(f[3:], 2)
                self.feed, self.spindle = v[0], v[1]
            elif f.startswith("F:"):
                self.feed = _floats(f[2:], 1)[0]
            elif f.startswith("Ov:"):
                v = _floats(f[3:])
                self.ov = (int(v[0]), int(v[1]), int(v[2]))
                have_ov = True
            elif f.startswith("Bf:"):
                v = _floats(f[3:], 2)
                self.buf_blocks, self.buf_bytes = int(v[0]), int(v[1])
            elif f.startswith("Pn:"):
                self.pins = f[3:]
                have_pn = True
            elif f.startswith("A:"):
                a = f[2:]
                self.spindle_on = "S" in a or "C" in a
                self.spindle_ccw = "C" in a
                self.flood = "F" in a
                self.mist = "M" in a
                have_a = True
            elif f.startswith("ES:"):
                estop = f[3:]
            elif f.startswith("Job:"):
                m = re.fullmatch(r"(\d+),(\d+),([SRDE])(\d*)", f[4:])
                card = (int(m[1]), int(m[2]), m[3], int(m[4] or 0)) if m else self.card
            elif f.startswith("SDLn:"):
                rest = f[5:]
                num, _, text = rest.partition(":")
                try:
                    self.sd_line = int(num)
                except ValueError:
                    self.sd_line = 0
                self.sd_line_text = text
                have_ln = True
            elif f.startswith("SD:"):
                pct, _, name = f[3:].partition(",")
                try:
                    self.sd_pct = float(pct)
                except ValueError:
                    self.sd_pct = 0.0
                self.sd_file = name
                have_sd = True
        if have_m:
            self.mpos = tuple(mpos[:3])
            self.wpos = tuple(mpos[i] - self.wco[i] for i in range(3))
        elif have_w:
            self.wpos = tuple(wpos[:3])
            self.mpos = tuple(wpos[i] + self.wco[i] for i in range(3))
        self.card = card
        self._estop_status(estop)
        if not have_pn:
            self.pins = ""
        # Ov and A come together, only in every 10th or 20th report: without Ov, no A means "not said", not "off"
        if have_ov and not have_a:
            self.spindle_on = self.spindle_ccw = self.flood = self.mist = False
        if not have_ln:
            self.sd_line, self.sd_line_text = 0, ""
        j = self.job
        if self.card_busy and not (j is not None and j.active):
            if j is not None and j.card and time.monotonic() - self._reset_sent_at > 1.0:
                # this job has ended here, so it must end there too: the reset got lost
                if self._stop_pending_at is None:
                    self.stop_job()
            # this program was restarted in the middle of it
            have_sd = True
            self.sd_file = "Program on the DLC32's card"
            self.sd_line = self.card[0]
            self.sd_pct = 100.0 * self.card[0] / max(1, self.card[1])
        if have_sd and not self.sd_running:
            self.sd_started = time.monotonic()
        self.sd_running = have_sd
        if not have_sd:
            self.sd_pct = 0.0
        self._track_job()

    def _track_job(self):
        j = self.job
        if j is None:
            return
        if j.card == "run" and j.state in (PiJob.RUNNING, PiJob.PAUSED):
            self._follow_card(j)
        elif j.copying and j.active and self.card is not None and self.card[2] == "R":
            self._card_runs(j)
        if j.state in (PiJob.RUNNING, PiJob.PAUSED) and not j.copying:
            job = j.job
            # follow the tool along the toolpath to find the line being executed
            lo = job.seg_end[j.exec_line - 1] if j.exec_line > 0 else 0
            hi = job.seg_end[j.acked - 1] if j.acked > 0 else 0
            p = self.wpos
            best = None
            for i in range(lo, min(hi, lo + 4000)):
                s = job.segs[i]
                if _seg_dist(p, s) < 0.02:
                    best = i
                    break
            if best is not None:
                import bisect
                j.exec_seg = best
                j.exec_line = max(j.exec_line, bisect.bisect_right(job.seg_end, best))
            elif self.state == ST_IDLE and j.acked >= j.sent:
                j.exec_line = j.acked
            if j.card:
                done = self.card is not None and self.card[2] == "D" and self.state == ST_IDLE
            else:
                done = j.acked >= job.total and (not j.link or j.sent > job.total) and self.state == ST_IDLE \
                    and not self._inflight
            if done:
                j.state = PiJob.DONE
                j.exec_line = job.total
                j.ended = time.monotonic()
                self._log(LOG_INFO, f"Job finished: {job.name}" +
                          (f", {j.resent} damaged lines sent again" if j.resent else ""))
                self.set_msg(f"Job finished in {_dur(j.elapsed)}")
                with self._lock:
                    self._cmdq.append("$G")

    def _follow_card(self, j):
        """What the last status report says about the job the DLC32 is running from its card."""
        if self.card is None:
            j.card_missing += 1
            if j.card_missing >= 3:
                j.state = PiJob.ABORTED
                j.ended = time.monotonic()
                j.error_msg = j.error_msg or "The controller ended the job"
                self.set_msg(j.error_msg, True)
            return
        j.card_missing = 0
        n, _, state, code = self.card
        j.sent = j.acked = min(n, j.job.total)
        if state == "E" and j.state == PiJob.RUNNING:
            i = max(0, j.acked - 1)
            j.state = PiJob.PAUSED  # the DLC32 has put the machine on hold itself
            j.errors += 1
            src = j.job.src_line[i]
            j.error_msg = f"Line {src}: error {code}: {error_text(code)}"
            self._log(LOG_ERR, f"line {src}: {j.job.lines[i]}")
            self.set_msg(j.error_msg, True)

    def _parse_net(self, body):
        body = body.rstrip("]")
        parts = body.split("|", 4)
        if len(parts) < 5:
            return
        try:
            sig = int(parts[2])
        except ValueError:
            sig = 0
        self.net = {"mode": parts[0], "state": parts[1], "signal": sig, "ip": parts[3], "ssid": parts[4]}
        self.ip = parts[3]
        self.net_unsupported = False
        self.net_seq += 1

    def _parse_ap(self, body):
        body = body.rstrip("]")
        parts = body.split("|", 2)
        if len(parts) < 3:
            return
        try:
            sig = int(parts[0])
        except ValueError:
            sig = 0
        self._scan_n.append({"signal": sig, "locked": parts[1] == "1", "ssid": parts[2]})

    def _parse_file(self, s):
        # [FILE:/name.nc|SIZE:1234]
        body = s[6:].rstrip("]")
        name, _, rest = body.partition("|")
        size = 0
        m = re.search(r"SIZE:(\d+)", rest)
        if m:
            size = int(m.group(1))
        self.sd_files = self.sd_files + [(name, size)]


def _seg_dist(p, s):
    ax, ay, az, bx, by, bz = s[0], s[1], s[2], s[3], s[4], s[5]
    dx, dy, dz = bx - ax, by - ay, bz - az
    L = dx * dx + dy * dy + dz * dz
    if L == 0:
        t = 0.0
    else:
        t = ((p[0] - ax) * dx + (p[1] - ay) * dy + (p[2] - az) * dz) / L
        t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return math.dist(p, (ax + dx * t, ay + dy * t, az + dz * t))


def _dur(seconds):
    from .gcode import fmt_duration

    return fmt_duration(seconds)
