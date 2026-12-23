#!/usr/bin/env python3
"""First power-up test for the 3018 + MKS DLC32, run over SSH on the Pi controller.

Talks Grbl straight to the DLC32 over the Pi's GPIO UART (/dev/serial0, the EXP1 screen port).
The touchscreen app (cncui.service) holds that port, so the script stops the service while it
runs and starts it again when it exits.

Stages, each one asked for before it runs (Enter = run, s = skip, q = quit):

    link      the serial link answers, firmware version, state
    settings  $$ dump, saved to a file, checked against the expected values
    inputs    limit switch and probe inputs, by hand, with no motion
    jog       a small jog on each axis (Z, X, Y), you confirm direction; optional ruler check
    homing    only if homing is enabled ($22=1): Z, then X, then Y
    probe     probe input, then an optional slow probe onto the touch plate
    spindle   low speed, then an optional 50 % voltage check of the PWM-to-0-10V converter
    wire      only with --only wire: G-code in check mode, spindle off then on, counts damaged lines

While anything moves or the spindle runs: ANY KEY = STOP (feed hold, spindle off, soft reset).
Ctrl-C does the same and quits. The machine's power switch / E-stop is still your real stop.

    python3 tools/machine_test.py                  all stages
    python3 tools/machine_test.py --only jog,spindle
    python3 tools/machine_test.py --console        type Grbl commands by hand
    python3 tools/machine_test.py --sim            dry run against the built-in simulator
"""
import argparse
import collections
import os
import queue
import random
import re
import select
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (os.path.dirname(HERE), "/opt/cncui"):
    if os.path.isdir(os.path.join(p, "cncui")) and p not in sys.path:
        sys.path.insert(0, p)

from cncui.link import LinkError, SerialLink, SimLink  # noqa: E402

STAGES = ["link", "settings", "inputs", "jog", "homing", "probe", "spindle"]
EXTRA_STAGES = ["wire"]  # only with --only: looks for damaged G-code on the Pi to DLC32 wire

# Settings that must have these values (spindle: 500 W DC spindle through the PWM-to-0-10V
# converter, which needs 1-3 kHz PWM). Anything else is reported, not judged.
REQUIRED = {
    "30": (12000.0, "spindle max rpm (S value for 100 % PWM)"),
    "31": (0.0, "spindle min rpm"),
    "32": (0.0, "laser mode OFF (must be off for a spindle)"),
    "33": (1000.0, "spindle PWM frequency, Hz (converter needs 1-3 kHz)"),
}

NAMES = {
    "0": "step pulse, us", "1": "step idle delay, ms (255 = motors stay locked)",
    "2": "step pulse invert mask", "3": "direction invert mask (X=1 Y=2 Z=4)",
    "4": "stepper enable invert", "5": "limit pins invert", "6": "probe pin invert",
    "10": "status report mask", "13": "report inches", "20": "soft limits", "21": "hard limits",
    "22": "homing enable", "23": "homing direction mask", "24": "homing feed, mm/min",
    "25": "homing seek, mm/min", "26": "homing debounce, ms", "27": "homing pull-off, mm",
    "30": "spindle max rpm", "31": "spindle min rpm", "32": "laser mode", "33": "spindle PWM Hz",
    "100": "X steps/mm", "101": "Y steps/mm", "102": "Z steps/mm",
    "110": "X max rate, mm/min", "111": "Y max rate, mm/min", "112": "Z max rate, mm/min",
    "120": "X accel, mm/s^2", "121": "Y accel, mm/s^2", "122": "Z accel, mm/s^2",
    "130": "X max travel, mm", "131": "Y max travel, mm", "132": "Z max travel, mm",
}

# Which way the tool moves relative to the work on a 3018 (Y moves the bed, X and Z the spindle).
DIRECTION = {
    "X": "the spindle moves to the RIGHT (seen from the front)",
    "Y": "the BED moves TOWARDS YOU (the tool goes towards the back of the work)",
    "Z": "the spindle moves UP",
}

ALARMS = {
    "1": "hard limit: a limit switch triggered (or a limit input is wired/inverted wrongly)",
    "2": "soft limit: the move would leave the machine's travel ($130-$132)",
    "3": "reset while moving: position may be lost, unlock or home again",
    "4": "probe already touching before the probe move started",
    "5": "probe did not touch within the probe distance",
    "6": "homing reset", "7": "homing: safety door opened",
    "8": "homing: could not clear the switch on pull-off (check $27 pull-off, switch wiring)",
    "9": "homing: switch not found within travel (check the switch, $23 direction, $130-$132)",
}

ERRORS = {
    "3": "command not recognised by this firmware", "8": "not allowed while moving or in Alarm",
    "9": "locked: machine is in Alarm (unlock with $X or home)", "15": "jog beyond soft limits",
    "20": "unsupported command", "22": "feed rate missing",
}

SIM_BANNER_RE = re.compile(r"^Grbl\s")


class Stop(Exception):
    """The operator pressed STOP (or something unsafe happened): the machine was halted."""


class Quit(Exception):
    pass


# --------------------------------------------------------------------------- console
class Console:
    """Terminal I/O: prompts, a 'was a key pressed' check while things move, and a log file."""

    def __init__(self, log_path=None):
        self.tty = sys.stdin.isatty()
        self.color = sys.stdout.isatty()
        self.log = open(log_path, "a", encoding="utf-8") if log_path else None
        self.log_path = log_path
        self._saved = None

    def _w(self, text):
        if self.log:
            self.log.write(time.strftime("%H:%M:%S ") + re.sub(r"\x1b\[[0-9;]*m", "", text) + "\n")
            self.log.flush()

    def _c(self, code, s):
        return f"\x1b[{code}m{s}\x1b[0m" if self.color else s

    def say(self, s=""):
        print(s, flush=True)
        self._w(s)

    def head(self, s):
        self.say("")
        self.say(self._c("1;36", "== " + s + " " + "=" * max(0, 60 - len(s))))

    def ok(self, s):
        self.say(self._c("32", "  OK    ") + s)

    def warn(self, s):
        self.say(self._c("33", "  WARN  ") + s)

    def fail(self, s):
        self.say(self._c("1;31", "  FAIL  ") + s)

    def info(self, s):
        self.say("        " + s)

    def big(self, s):
        self.say(self._c("1;41;97", " " + s + " "))

    def status_line(self, s):
        if self.color:
            sys.stdout.write("\r\x1b[K  " + s)
            sys.stdout.flush()

    def end_status(self):
        if self.color:
            sys.stdout.write("\r\x1b[K")
            sys.stdout.flush()

    def ask(self, prompt, default=""):
        """One line from the operator (read straight from fd 0, so no input is buffered away
        from key_pressed())."""
        sys.stdout.write(self._c("1", prompt) + " ")
        sys.stdout.flush()
        buf = bytearray()
        while True:
            b = os.read(0, 1)
            if not b:
                raise Quit()
            if b in (b"\n", b"\r"):
                break
            buf.extend(b)
        ans = buf.decode("utf-8", "replace").strip()
        self._w(f"{prompt} -> {ans!r}")
        return ans or default

    def yes(self, prompt, default=False):
        a = self.ask(prompt + (" [Y/n]" if default else " [y/N]")).lower()
        return default if not a else a.startswith("y")

    def keys_on(self):
        """Watch for single key presses (no Enter needed) while the machine moves."""
        if self.tty and self._saved is None:
            import termios
            import tty
            self._saved = termios.tcgetattr(0)
            tty.setcbreak(0)  # keeps Ctrl-C working
        self.drain_keys()

    def keys_off(self):
        if self._saved is not None:
            import termios
            termios.tcsetattr(0, termios.TCSADRAIN, self._saved)
            self._saved = None

    def drain_keys(self):
        while self.key_pressed():
            pass

    def key_pressed(self):
        r, _, _ = select.select([0], [], [], 0)
        if r:
            data = os.read(0, 64)
            if not data:
                raise Quit()
            return data
        return None


# --------------------------------------------------------------------------- machine
class Machine:
    """Grbl over a link: a reader thread sorts replies, a poller asks for status 5x a second."""

    def __init__(self, link, con):
        self.link = link
        self.con = con
        self.wlock = threading.Lock()
        self.replies = queue.Queue()
        self.collect = None
        self.status = {}
        self.status_t = 0.0
        self.status_count = 0
        self.states_seen = set()
        self.wco = (0.0, 0.0, 0.0)
        self.alarm = None
        self.probe_result = None
        self.banner = None
        self.banner_event = threading.Event()
        self.junk_bytes = 0
        self.messages = []
        self.running = False
        self.poll = True
        self.quiet = False  # True: don't log every reply (thousands during the wire test)
        self.link_error = None

    # -- low level
    def open(self):
        if not self.link.open():
            return False
        self.running = True
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._poller, daemon=True).start()
        return True

    def close(self):
        self.running = False
        time.sleep(0.25)
        self.link.close()

    def write(self, data):
        with self.wlock:
            self.link.write(data)

    def _poller(self):
        while self.running:
            if self.poll:
                try:
                    self.write(b"?")
                except LinkError as e:
                    self.link_error = str(e)
            time.sleep(0.2)

    def _reader(self):
        while self.running:
            try:
                line = self.link.readline(0.1)
            except LinkError as e:
                self.link_error = str(e)
                time.sleep(0.5)
                try:
                    self.link.open()
                except Exception:  # noqa: BLE001
                    pass
                continue
            if line is None:
                continue
            line = line.strip()
            if not line:
                continue
            if any(ord(c) > 126 or (ord(c) < 32 and c != "\t") for c in line):
                self.junk_bytes += len(line)
                continue
            self.handle(line)

    def handle(self, line):
        if line.startswith("<") and line.endswith(">"):
            self._status(line[1:-1])
            return
        if not self.quiet:
            self.con._w("<- " + line)
        if line == "ok":
            self.replies.put(("ok", None))
        elif line.startswith("error"):
            self.replies.put(("error", line.split(":", 1)[1].strip() if ":" in line else "?"))
        elif line.startswith("ALARM:"):
            self.alarm = line[6:].strip()
            self.con.end_status()
            self.con.big(f"ALARM {self.alarm}: {ALARMS.get(self.alarm, '')}")
        elif line.startswith("[PRB:"):
            self.probe_result = line
            if self.collect is not None:
                self.collect.append(line)
        elif SIM_BANNER_RE.match(line):
            self.banner = line
            self.banner_event.set()
        elif self.collect is not None:
            self.collect.append(line)
        else:
            self.messages.append(line)
            if line.startswith("[MSG:"):
                self.con.end_status()
                self.con.info("DLC32 says: " + line)

    def _status(self, body):
        parts = body.split("|")
        st = {"state": parts[0].split(":")[0], "raw": body}
        for f in parts[1:]:
            k, _, v = f.partition(":")
            st[k] = v
        if "WCO" in st:
            self.wco = tuple(float(x) for x in st["WCO"].split(",")[:3])
        if "MPos" in st:
            st["pos"] = tuple(float(x) for x in st["MPos"].split(",")[:3])
        elif "WPos" in st:
            w = [float(x) for x in st["WPos"].split(",")[:3]]
            st["pos"] = tuple(w[i] + self.wco[i] for i in range(3))
        st["pins"] = st.get("Pn", "")
        fs = st.get("FS", "0,0").split(",")
        st["feed"] = float(fs[0]) if fs and fs[0] else 0.0
        st["rpm"] = float(fs[1]) if len(fs) > 1 and fs[1] else 0.0
        self.status = st
        self.status_t = time.monotonic()
        self.status_count += 1
        self.states_seen.add(st["state"])

    @property
    def state(self):
        return self.status.get("state", "?")

    @property
    def pos(self):
        return self.status.get("pos", (0.0, 0.0, 0.0))

    def fresh_status(self, timeout=2.0):
        n = self.status_count
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.status_count > n + 1:  # one full poll after now
                return self.status
            time.sleep(0.02)
        return None

    # -- commands
    def send(self, line):
        while not self.replies.empty():
            self.replies.get_nowait()
        self.con._w("-> " + line)
        self.write(line.encode() + b"\n")

    def wait_reply(self, timeout, watch=False, show=None):
        """Wait for ok/error. With watch=True any key press stops the machine (raises Stop)."""
        end = time.monotonic() + timeout
        while True:
            if watch:
                self.check_stop()
            if show:
                show()
            try:
                return self.replies.get(timeout=0.05)
            except queue.Empty:
                pass
            if time.monotonic() > end:
                return ("timeout", None)

    def cmd(self, line, timeout=5.0):
        """Send one line, return (ok, error_code, lines printed before the ok)."""
        self.collect = []
        try:
            self.send(line)
            kind, code = self.wait_reply(timeout)
            return kind == "ok", (code if kind == "error" else kind if kind != "ok" else None), list(self.collect)
        finally:
            self.collect = None

    def check_stop(self):
        k = self.con.key_pressed()
        if k:
            self.stop("key pressed")

    def stop(self, why="stop"):
        """Feed hold, spindle off, soft reset. Always safe to call."""
        self.con.end_status()
        try:
            self.write(b"!")
            time.sleep(0.3)
            self.banner_event.clear()
            self.write(b"\x18")
            self.banner_event.wait(3.0)
        except LinkError:
            pass
        self.con.big(f"STOPPED ({why}): feed hold + soft reset sent, spindle off")
        time.sleep(0.4)
        raise Stop(why)

    def wait_motion(self, timeout, watch=True, label=""):
        """After a move was accepted: wait until the machine has moved and is Idle again."""
        start = time.monotonic()
        end = start + timeout
        seen_moving = False
        while True:
            if watch:
                self.check_stop()
            st = self.state
            if st in ("Run", "Jog", "Home", "Hold"):
                seen_moving = True
            elif st == "Alarm":
                self.con.end_status()
                return False
            elif st == "Idle" and (seen_moving or time.monotonic() - start > 0.8) and self.status_t > start + 0.25:
                self.con.end_status()
                return True
            self.con.status_line(f"{label} {st:6s} {fmt_pos(self.pos)}   (any key = STOP)")
            if time.monotonic() > end:
                self.con.end_status()
                self.stop("timed out waiting for the move to finish")
            time.sleep(0.05)

    def soft_reset(self):
        self.banner_event.clear()
        self.write(b"\x18")
        self.banner_event.wait(3.0)
        time.sleep(0.3)

    def read_settings(self):
        ok, err, lines = self.cmd("$$", timeout=8)
        if not ok:
            return None
        out = {}
        for ln in lines:
            m = re.match(r"^\$(\d+)=([^\s(]*)", ln)
            if m:
                out[m.group(1)] = m.group(2)
        return out, lines

    def set_setting(self, key, value):
        ok, err, _ = self.cmd(f"${key}={value}")
        return ok, err


def fmt_pos(p):
    return "X{:9.3f}  Y{:9.3f}  Z{:9.3f}".format(*p)


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fmt_val(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


# --------------------------------------------------------------------------- the test
class Tester:
    def __init__(self, m, con, args):
        self.m = m
        self.con = con
        self.args = args
        self.results = []  # (stage, result, note)
        self.settings = {}
        self.fitted = ""   # limit switches the operator says are fitted, e.g. "XYZ"

    def result(self, stage, res, note=""):
        self.results.append((stage, res, note))

    # ---------------------------------------------------------------- helpers
    def explain_error(self, err):
        return f"error {err}: {ERRORS.get(str(err), 'see the Grbl error list')}" if err not in (None, "timeout") \
            else "no reply from the DLC32 (timeout)"

    def ensure_idle(self, why):
        """Bring the machine to Idle, unlocking an Alarm only with the operator's OK."""
        st = self.m.fresh_status() or {}
        state = st.get("state", "?")
        if state == "Idle":
            return True
        if state in ("Hold", "Door"):
            self.con.warn(f"machine is in {state}: sending a soft reset to clear it")
            self.m.soft_reset()
            st = self.m.fresh_status() or {}
            state = st.get("state", "?")
            if state == "Idle":
                return True
        if state == "Alarm":
            self.con.warn(f"machine is in ALARM (last alarm: {self.m.alarm or 'at power-up'}); {why} needs it unlocked.")
            self.con.info("Unlocking ($X) means Grbl doesn't know where the axes are. Check every axis has")
            self.con.info("room to move a few mm both ways and nothing is under the tool.")
            if not self.con.yes("Unlock now with $X?"):
                return False
            ok, err, _ = self.m.cmd("$X")
            if not ok:
                self.con.info("$X refused, sending a soft reset first (needed after a hard-limit alarm)")
                self.m.soft_reset()
                ok, err, _ = self.m.cmd("$X")
            st = self.m.fresh_status() or {}
            if st.get("state") == "Idle":
                self.m.alarm = None
                self.con.ok("unlocked, machine Idle")
                return True
            self.con.fail(f"still {st.get('state', '?')} after $X ({self.explain_error(err) if not ok else 'ok'})")
            if "X" in st.get("pins", "") or "Y" in st.get("pins", "") or "Z" in st.get("pins", ""):
                self.con.info(f"limit inputs active right now: Pn:{st['pins']}  (see the inputs stage)")
            return False
        self.con.fail(f"machine is '{state}', expected Idle")
        return False

    def run_stage(self, name):
        fn = getattr(self, "stage_" + name)
        try:
            fn()
        except Stop as e:
            self.result(name, "STOPPED", str(e))
            self.con.info("Machine stopped. It will be in Alarm if it was moving; the next stage offers $X.")
            self.con.keys_off()
        finally:
            self.con.keys_off()

    # ---------------------------------------------------------------- stages
    def stage_link(self):
        self.con.head("1. Serial link to the DLC32")
        st = self.m.fresh_status(timeout=3.0)
        if not st:
            self.con.fail("no status reply from the DLC32 within 3 s")
            if self.m.junk_bytes:
                self.con.info(f"received {self.m.junk_bytes} bytes of garbage: wrong baud rate or wrong firmware")
            self.con.info("Check: DLC32 powered (machine PSU on or USB in); it runs the tft43 build (stock")
            self.con.info("firmware has no screen port on EXP1); yellow -> Pi pin 10, orange -> Pi pin 8,")
            self.con.info("red -> Pi pin 14. If unsure, swap yellow and orange (power off first).")
            self.result("link", "FAIL", "no reply")
            raise Quit()
        self.con.ok(f"status reply: <{st['raw']}>")
        t0 = time.monotonic()
        ok, err, lines = self.m.cmd("$I", timeout=3)
        rtt = (time.monotonic() - t0) * 1000
        ver = " ".join(lines) if lines else "?"
        if ok:
            self.con.ok(f"firmware: {ver}   (reply in {rtt:.0f} ms)")
        else:
            self.con.warn(f"$I: {self.explain_error(err)}")
        if "FluidNC" in ver:
            self.con.fail("this DLC32 runs FluidNC, and this script is for the Grbl_Esp32 firmware only")
            self.con.info("(it reads and writes $ settings that FluidNC keeps in config.yaml instead).")
            self.con.info("Use the first tests in fluidnc/INSTALL.md.")
            self.result("link", "FAIL", "FluidNC")
            raise Quit()
        state = st["state"]
        if state == "Alarm":
            self.con.info("state ALARM: normal at power-up when homing is enabled. It gets unlocked before moving.")
        else:
            self.con.info(f"state {state}")
        self.con.info(f"position {fmt_pos(self.m.pos)}")
        if st["pins"]:
            self.con.warn(f"inputs already active with nothing touched: Pn:{st['pins']} (checked in the inputs stage)")
        self.result("link", "PASS", ver)

    def stage_settings(self):
        self.con.head("2. Grbl settings ($$)")
        r = self.m.read_settings()
        if not r:
            self.con.fail("$$ got no answer")
            self.result("settings", "FAIL", "no $$ reply")
            return
        self.settings, lines = r
        path = os.path.join(self.args.outdir, time.strftime("settings-%Y%m%d-%H%M%S.txt"))
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        self.con.ok(f"{len(self.settings)} settings read, backup saved to {path}")
        for k in sorted(NAMES, key=int):
            if k in self.settings:
                self.con.info(f"${k:<4}= {self.settings[k]:<12} {NAMES[k]}")
        self.con.say("")
        bad = []
        for k, (want, what) in REQUIRED.items():
            have = fnum(self.settings.get(k))
            if have is None:
                self.con.warn(f"${k} not reported by this firmware ({what})")
            elif abs(have - want) > 1e-6:
                self.con.fail(f"${k}={self.settings[k]}, expected {fmt_val(want)}  ({what})")
                bad.append(k)
            else:
                self.con.ok(f"${k}={fmt_val(want)}  {what}")
        s = self.settings
        if s.get("20") == "1" and s.get("22") != "1":
            self.con.warn("soft limits on ($20=1) but homing off ($22=0): soft limits need homing, Grbl refuses this")
        if s.get("21") == "1":
            self.con.info("hard limits on ($21=1): pressing a limit switch will raise ALARM 1. Expected in the inputs test.")
        if s.get("22") == "1":
            self.con.info(f"homing on ($22=1), direction mask $23={s.get('23')}, pull-off $27={s.get('27')} mm")
        else:
            self.con.info("homing off ($22=0): the homing stage will be skipped")
        for k in ("100", "101", "102"):
            v = fnum(s.get(k))
            if v is not None and not 20 <= v <= 3200:
                self.con.warn(f"${k}={v:g} steps/mm looks unusual; the jog stage can measure it")
        if bad:
            self.con.say("")
            self.con.info("These must be fixed for the spindle to work as intended.")
            for k in bad:
                want = REQUIRED[k][0]
                if self.con.yes(f"Set ${k}={fmt_val(want)} now (was {s[k]})?", default=True):
                    ok, err = self.m.set_setting(k, fmt_val(want))
                    if ok:
                        self.con.ok(f"${k}={fmt_val(want)} written")
                    else:
                        self.con.fail(f"${k} write refused: {self.explain_error(err)}")
            r = self.m.read_settings()
            if r:
                self.settings = r[0]
            still = [k for k in REQUIRED if fnum(self.settings.get(k)) is not None
                     and abs(fnum(self.settings[k]) - REQUIRED[k][0]) > 1e-6]
            if still:
                self.result("settings", "FAIL", "still wrong: " + " ".join("$" + k for k in still))
                return
            self.result("settings", "PASS", "fixed: " + " ".join("$" + k for k in bad))
            return
        self.result("settings", "PASS", f"backup {os.path.basename(path)}")

    def stage_inputs(self):
        self.con.head("3. Limit switch and probe inputs (no motion)")
        st = self.m.fresh_status() or {}
        idle_pins = st.get("pins", "")
        problems = []
        if idle_pins:
            self.con.warn(f"with nothing touched these inputs read ACTIVE: Pn:{idle_pins}")
            if any(a in idle_pins for a in "XYZ"):
                self.con.info("Limit inputs active at rest: either no switches are fitted while $5 inverts the")
                self.con.info(f"inputs ($5={self.settings.get('5', '?')}), or the switches are NC/NO the other way round.")
                problems.append("limits active at rest")
            if "P" in idle_pins:
                self.con.info(f"Probe active at rest: probe clip touching the plate, or $6 inverted ($6={self.settings.get('6', '?')}).")
                problems.append("probe active at rest")
            if any(a in idle_pins for a in "XYZ") and self.settings.get("5") in ("0", "1"):
                new = "0" if self.settings["5"] == "1" else "1"
                if self.con.yes(f"Flip the limit input sense now ($5={new})?"):
                    self.m.set_setting("5", new)
                    self.settings["5"] = new
                    st = self.m.fresh_status() or {}
                    idle_pins = st.get("pins", "")
                    self.con.info(f"now reads Pn:{idle_pins or '(none)'}")
                    if not any(a in idle_pins for a in "XYZ"):
                        problems.remove("limits active at rest")
                        self.con.ok("limit inputs now inactive at rest")
        else:
            self.con.ok("no inputs active at rest")
        fitted = self.con.ask("Which limit switches are fitted? (e.g. xyz, xy, none) [none]:", "none").upper()
        self.fitted = "" if fitted.startswith("N") else "".join(a for a in "XYZ" if a in fitted)
        want = list(self.fitted) + ["P"]
        self.con.say("")
        self.con.info("Now, by hand: press and hold each fitted limit switch for a second, then touch the")
        self.con.info("probe clip to the plate. The list below ticks each input as it is seen.")
        if self.settings.get("21") == "1" and self.fitted:
            self.con.info("Hard limits are on, so a switch press raises ALARM 1. That's fine, it is cleared after.")
        self.con.info("Press Enter when done (or after 60 s it ends by itself).")
        seen = set()
        self.con.keys_on()
        try:
            end = time.monotonic() + 60
            while time.monotonic() < end:
                k = self.con.key_pressed()
                if k:
                    break
                pins = (self.m.status.get("pins", "") or "")
                for c in pins:
                    if c in "XYZP" and c not in idle_pins:
                        seen.add(c)
                ticks = "  ".join(f"{c}:{'YES' if c in seen else '-- '}" for c in want)
                self.con.status_line(f"now Pn:{pins or '-':6s}  seen  {ticks}   state {self.m.state}")
                if all(c in seen for c in want):
                    time.sleep(0.5)
                    break
                time.sleep(0.05)
        finally:
            self.con.end_status()
            self.con.keys_off()
        for c in want:
            label = "probe" if c == "P" else f"{c} limit"
            if c in seen:
                self.con.ok(f"{label} input works")
            else:
                self.con.fail(f"{label} input never seen")
                problems.append(f"{label} not seen")
        extra = seen - set(want)
        if extra:
            self.con.warn("also seen (not expected as fitted): " + " ".join(sorted(extra)))
        if self.m.state == "Alarm" and self.m.alarm == "1":
            self.con.info("clearing the hard-limit alarm (soft reset + $X) ...")
            self.m.soft_reset()
            self.m.cmd("$X")
            self.m.alarm = None
        self.result("inputs", "PASS" if not problems else "FAIL", "; ".join(problems) or
                    f"seen {''.join(sorted(seen)) or 'none'}")

    def _jog(self, axis, dist, feed, label):
        before = self.m.pos
        ok, err, _ = self.m.cmd(f"$J=G91 G21 {axis}{dist:g} F{feed:g}")
        if not ok:
            self.con.fail(f"jog refused: {self.explain_error(err)}")
            return None
        t = abs(dist) / feed * 60 + 5
        self.con.keys_on()
        try:
            done = self.m.wait_motion(t, label=label)
        finally:
            self.con.keys_off()
        if not done:
            self.con.fail(f"jog ended in {self.m.state}")
            return None
        self.m.fresh_status()
        i = "XYZ".index(axis)
        return self.m.pos[i] - before[i]

    def stage_jog(self):
        self.con.head("4. Jog each axis")
        if not self.ensure_idle("jogging"):
            self.result("jog", "SKIP", "machine not Idle")
            return
        dist = self.args.jog_mm
        notes = []
        allpass = True
        self.con.info(f"Each axis jogs +{dist:g} mm and back. Any key while moving = STOP.")
        self.con.info("Directions are the tool relative to the work, as on a 3018.")
        for axis in ("Z", "X", "Y"):
            feed = self.args.z_feed if axis == "Z" else self.args.xy_feed
            while True:
                self.con.say("")
                a = self.con.ask(f"{axis}: jog +{dist:g} mm at F{feed:g}. Expect: {DIRECTION[axis]}.  "
                                 "[Enter]=go, s=skip:").lower()
                if a.startswith("s"):
                    notes.append(f"{axis} skipped")
                    break
                moved = self._jog(axis, dist, feed, f"{axis}+")
                if moved is None:
                    allpass = False
                    notes.append(f"{axis} jog failed")
                    if not self.ensure_idle("the next jog"):
                        self.result("jog", "FAIL", "; ".join(notes))
                        return
                    break
                self.con.info(f"Grbl reports {axis} moved {moved:+.3f} mm")
                ans = self.con.ask(f"Did it physically move {dist:g} mm the right way? "
                                   "y=yes, n=didn't move, r=wrong way:").lower()
                back = self._jog(axis, -dist, feed, f"{axis}-")
                if back is None:
                    allpass = False
                    notes.append(f"{axis} return jog failed")
                    break
                if ans.startswith("y"):
                    self.con.ok(f"{axis} jogs correctly")
                    if self.con.yes(f"Check {axis} steps/mm with a ruler (jogs {self.args.measure_mm:g} mm)?"):
                        self._measure(axis, feed)
                    break
                if ans.startswith("r"):
                    old = int(fnum(self.settings.get("3")) or 0)
                    bit = 1 << "XYZ".index(axis)
                    new = old ^ bit
                    self.con.warn(f"{axis} runs backwards. Fix: flip its bit in $3 (direction invert): ${3}={old} -> {new}")
                    if self.con.yes(f"Set $3={new} and jog {axis} again?", default=True):
                        ok, err = self.m.set_setting("3", str(new))
                        if ok:
                            self.settings["3"] = str(new)
                            continue
                        self.con.fail(f"$3 write refused: {self.explain_error(err)}")
                    allpass = False
                    notes.append(f"{axis} reversed")
                    break
                allpass = False
                notes.append(f"{axis} did not move")
                self.con.fail(f"{axis} did not move although Grbl moved it")
                self.con.info("Check: motor plugged into the right driver socket, machine PSU on (12-24 V on the")
                self.con.info("DLC32, not just USB/Pi), stepper enable sense $4, driver/jumpers. Never plug or")
                self.con.info("unplug a motor with power on (it kills drivers and caused trouble on the bench).")
                if not self.con.yes(f"Try {axis} again?"):
                    break
        self.result("jog", "PASS" if allpass else "FAIL", "; ".join(notes))

    def _measure(self, axis, feed):
        d = self.args.measure_mm
        self.con.info(f"Mark the start (or zero a caliper/dial gauge), then press Enter to jog {d:g} mm.")
        self.con.ask("[Enter]:")
        if self._jog(axis, d, feed, f"{axis}+") is None:
            return
        got = fnum(self.con.ask("Measured travel in mm (blank = skip):"))
        self._jog(axis, -d, feed, f"{axis}-")
        if not got or got <= 0:
            return
        key = str(100 + "XYZ".index(axis))
        old = fnum(self.settings.get(key))
        if old is None:
            return
        err = (got - d) / d * 100
        if abs(err) < 1.0:
            self.con.ok(f"{axis} travel within {err:+.1f} % - ${key}={old:g} is right")
            return
        new = round(old * d / got, 3)
        self.con.warn(f"{axis} moved {got:g} mm for {d:g} mm ({err:+.1f} %). Suggested ${key}={new:g} (now {old:g})")
        if self.con.yes(f"Set ${key}={new:g}?"):
            ok, e = self.m.set_setting(key, f"{new:g}")
            if ok:
                self.settings[key] = f"{new:g}"
                self.con.ok(f"${key}={new:g} written; re-run the measurement to confirm")

    def stage_homing(self):
        self.con.head("5. Limit switches / homing")
        if self.settings.get("22") != "1":
            self.con.info("Homing is off ($22=0), skipping.")
            if self.fitted:
                self.con.info(f"Switches fitted ({self.fitted}). Once their inputs test OK: set $23 (direction mask,")
                self.con.info("0 = all home towards +), $22=1, and run this stage again. Soft limits $20=1 need homing.")
            self.result("homing", "SKIP", "$22=0")
            return
        st = self.m.fresh_status() or {}
        if any(a in st.get("pins", "") for a in "XYZ"):
            self.con.fail(f"a limit input is active right now (Pn:{st['pins']}): homing would fail or crash. Fix inputs first.")
            self.result("homing", "FAIL", "limit active before homing")
            return
        self.con.info(f"Each axis moves towards its switch (direction mask $23={self.settings.get('23')}),")
        self.con.info(f"touches it, backs off {self.settings.get('27', '?')} mm and re-touches slowly.")
        self.con.info("Watch the FIRST move direction. If an axis heads AWAY from its switch, press any key.")
        if self.m.state == "Alarm":
            self.con.info("(the machine is in Alarm, which homing is allowed to clear)")
        done = []
        for axis in ("Z", "X", "Y"):
            a = self.con.ask(f"Home {axis} (${'H' + axis})? [Enter]=go, s=skip, q=stop homing:").lower()
            if a.startswith("q"):
                break
            if a.startswith("s"):
                continue
            ok = self._home("$H" + axis, axis)
            if ok is None:
                self.con.warn("single-axis homing not supported by this firmware")
                if self.con.yes("Run full homing $H (Z first, then X and Y together) instead?"):
                    ok = self._home("$H", "all")
                    if ok:
                        done = list("XYZ")
                break
            if not ok:
                self.result("homing", "FAIL", f"{axis} failed, homed: {''.join(done) or 'none'}")
                return
            done.append(axis)
        self.result("homing", "PASS" if done else "SKIP", f"homed {''.join(done) or 'none'}")

    def _home(self, cmd, label):
        self.m.collect = []
        self.m.send(cmd)
        self.con.keys_on()
        try:
            kind, code = self.m.wait_reply(120, watch=True, show=lambda: self.con.status_line(
                f"homing {label}: {self.m.state:6s} {fmt_pos(self.m.pos)}   (any key = STOP)"))
        finally:
            self.m.collect = None
            self.con.end_status()
            self.con.keys_off()
        if kind == "error" and code in ("3", "20"):
            return None
        if kind != "ok":
            self.con.fail(f"homing {label}: {self.explain_error(code) if kind == 'error' else kind}"
                          + (f", ALARM {self.m.alarm}: {ALARMS.get(self.m.alarm, '')}" if self.m.alarm else ""))
            return False
        self.m.fresh_status()
        self.con.ok(f"homed {label}: machine position {fmt_pos(self.m.pos)}")
        return True

    def stage_probe(self):
        self.con.head("6. Probe")
        st = self.m.fresh_status() or {}
        if "P" in st.get("pins", ""):
            self.con.fail("probe reads TOUCHING with the clip off? Check $6 (probe invert) and the wiring.")
        self.con.info("Touch the clip to the plate: the probe input should show. Enter when done.")
        seen = False
        self.con.keys_on()
        try:
            end = time.monotonic() + 30
            while time.monotonic() < end:
                if self.con.key_pressed():
                    break
                p = "P" in (self.m.status.get("pins", "") or "")
                seen = seen or p
                self.con.status_line(f"probe input: {'TOUCHING' if p else 'open    '}   seen: {'YES' if seen else 'no'}")
                time.sleep(0.05)
        finally:
            self.con.end_status()
            self.con.keys_off()
        if not seen:
            self.con.fail("probe input never seen")
            self.result("probe", "FAIL", "input not seen")
            return
        self.con.ok("probe input works")
        if not self.con.yes(f"Do a real probe move (down at most {self.args.probe_mm:g} mm at F{self.args.probe_feed:g})?"):
            self.result("probe", "PASS", "input only")
            return
        if not self.ensure_idle("probing"):
            self.result("probe", "PASS", "input only (not Idle)")
            return
        self.con.info(f"Put the plate under the bit, clip on the bit, bit less than {self.args.probe_mm:g} mm above the plate.")
        self.con.info("Spindle stays off. Any key = STOP.")
        self.con.ask("[Enter] when ready:")
        st = self.m.fresh_status() or {}
        if "P" in st.get("pins", ""):
            self.con.fail("probe already reads touching: lift Z first")
            self.result("probe", "FAIL", "touching before start")
            return
        self.m.probe_result = None
        self.m.alarm = None
        self.m.collect = []
        self.m.send(f"G91 G38.2 Z-{self.args.probe_mm:g} F{self.args.probe_feed:g}")
        self.con.keys_on()
        try:
            t = self.args.probe_mm / self.args.probe_feed * 60 + 10
            kind, code = self.m.wait_reply(t, watch=True, show=lambda: self.con.status_line(
                f"probing: {self.m.state:6s} {fmt_pos(self.m.pos)}   (any key = STOP)"))
            if kind == "timeout":
                self.m.stop("probe timed out")
        finally:
            self.m.collect = None
            self.con.end_status()
            self.con.keys_off()
        prb = self.m.probe_result
        self.m.fresh_status()
        if prb and prb.rstrip("]").endswith(":1") and self.m.state != "Alarm":
            z = prb[5:].split(":")[0].split(",")[2]
            self.con.ok(f"probe touched at machine Z {float(z):.3f}  ({prb})")
            self.m.cmd(f"G91 G0 Z{self.args.retract:g}", timeout=10)
            self.con.keys_on()
            try:
                self.m.wait_motion(10, label="lift")
            finally:
                self.con.keys_off()
            self.m.cmd("G90")
            self.con.info(f"lifted {self.args.retract:g} mm. Work zero was NOT changed.")
            self.result("probe", "PASS", f"contact at Z {float(z):.3f}")
        else:
            self.m.cmd("G90")
            why = f"ALARM {self.m.alarm}: {ALARMS.get(self.m.alarm, '')}" if self.m.alarm else (prb or kind)
            self.con.fail(f"probe move failed: {why}")
            self.result("probe", "FAIL", why)

    def _spin(self, s, seconds, label, until_enter=False):
        """Run M3 S<s>, show live rpm, stop on any key (or on Enter when until_enter)."""
        ok, err, _ = self.m.cmd(f"M3 S{s:g}")
        if not ok:
            self.con.fail(f"M3 refused: {self.explain_error(err)}")
            return False
        self.con.keys_on()
        try:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                k = self.con.key_pressed()
                if k:
                    if until_enter and k in (b"\n", b"\r"):
                        break
                    self.m.stop("key pressed")
                st = self.m.status
                left = end - time.monotonic()
                hint = "Enter = next, other key = STOP" if until_enter else "any key = STOP"
                self.con.status_line(f"{label}: S{s:g}  reported {st.get('rpm', 0):.0f} rpm  "
                                     f"[{st.get('A', '-')}]  {left:4.0f} s   ({hint})")
                time.sleep(0.1)
        finally:
            self.con.end_status()
            self.con.keys_off()
        return True

    def stage_spindle(self):
        self.con.head("7. Spindle")
        smax = fnum(self.settings.get("30")) or 12000.0
        if fnum(self.settings.get("32")) not in (None, 0.0):
            self.con.fail("laser mode is on ($32=1): fix it in the settings stage first")
            self.result("spindle", "FAIL", "$32=1")
            return
        if not self.ensure_idle("the spindle"):
            self.result("spindle", "SKIP", "machine not Idle")
            return
        self.con.big("SPINDLE WILL RUN")
        self.con.info("Before going on: collet nut tight (no bit, or a bit clear of everything), nothing")
        self.con.info("loose on the bed, hands and cables clear, eye protection on.")
        low = round(smax * self.args.spindle_pct / 100.0)
        if not self.con.yes(f"Run the spindle at S{low:g} ({self.args.spindle_pct:g} %, ~{low / smax * 10:.1f} V) for 5 s?"):
            self.result("spindle", "SKIP", "not run")
            return
        notes = []
        passed = True
        try:
            if not self._spin(low, 5, "low speed"):
                self.result("spindle", "FAIL", "M3 refused")
                return
            self.m.cmd("M5")
            self.con.ok("M5 sent, spindle off")
            ans = self.con.ask("Did the spindle run, and turn CLOCKWISE seen from above? y / n=didn't run / r=anticlockwise:").lower()
            if ans.startswith("n"):
                passed = False
                notes.append("did not run")
                self.con.fail("spindle did not run")
                self.con.info("Check: PSU mains on and its ON/OFF bridged; converter powered; DLC32 PWM pin to the")
                self.con.info("converter's PWM input with common GND; converter 0-10V out to the PSU's speed terminals.")
                self.con.info("Measure the converter output while it runs at 50 % (next question) to find the break.")
            elif ans.startswith("r"):
                passed = False
                notes.append("runs anticlockwise")
                self.con.warn("spindle runs anticlockwise: swap the two motor wires at the PSU output (power off!).")
            else:
                self.con.ok("spindle runs clockwise")
            if self.con.yes(f"Voltage check: run at 50 % (S{smax / 2:g}) until you press Enter and measure the "
                            "converter's 0-10V output?"):
                self.con.info("Expect about 5.0 V. Press Enter when you've read the meter.")
                if self._spin(smax / 2, 120, "50 %", until_enter=True):
                    self.m.cmd("M5")
                    v = fnum(self.con.ask("Measured volts (blank = skip):"))
                    if v is not None:
                        if abs(v - 5.0) <= 0.3:
                            self.con.ok(f"{v:g} V at 50 %: converter scaled right")
                        else:
                            passed = False
                            self.con.warn(f"{v:g} V at 50 %, expected 5.0 V. Turn the converter's pot until 50 % reads 5.0 V")
                            self.con.info("(so 100 % = 10 V = 12000 rpm). If it reads 0 V, the converter gets no PWM:")
                            self.con.info("check $33=1000 and the PWM wire.")
                        notes.append(f"{v:g} V at 50 %")
            if self.con.yes(f"Short run at full speed S{smax:g} (3 s)?"):
                self._spin(smax, 3, "full speed")
                self.m.cmd("M5")
                notes.append("full speed ok")
        finally:
            try:
                ok, _, _ = self.m.cmd("M5", timeout=2)
                if not ok:
                    self.m.soft_reset()
            except LinkError:
                pass
        st = self.m.fresh_status() or {}
        if "S" in st.get("A", "") or st.get("rpm", 0) > 0:
            self.con.fail("Grbl still reports the spindle on, sending reset")
            self.m.soft_reset()
        self.result("spindle", "PASS" if passed else "FAIL", "; ".join(notes))

    # ---------------------------------------------------------------- console
    # -- wire: does G-code arrive undamaged?
    def _wire_phase(self, label, seconds):
        """Stream arcs in check mode ($C: read and checked, never moved) and count the rejected ones.

        Each arc comes after a G1 to its own start point, so one damaged line can't spoil the next.
        The points are at 3-4-5 angles, where a change of 0.01 in any number is an arc error. If
        damage resets the controller it leaves check mode, but it also forgets the feed rate, and
        without one it refuses G1 and G2: nothing moves.
        Returns (lines answered, damaged, lost, reset).
        """
        m = self.m
        ok, err, _ = m.cmd("$C")
        end = time.monotonic() + 3.0
        while ok and m.state != "Check" and time.monotonic() < end:
            time.sleep(0.05)
        if m.state != "Check":
            self.con.fail(f"check mode did not start: {self.explain_error(err)}")
            return None
        x0, y0 = (m.pos[i] - m.wco[i] for i in range(2))
        for line in ("G21G90G17G94", "F100"):
            if not m.cmd(line)[0]:
                self.con.fail(f"{line} was refused in check mode: it may have been damaged. Run the test again.")
                return None
        rng = random.Random(1)
        m.banner_event.clear()
        m.alarm = None
        m.quiet = True
        inflight, todo = collections.deque(), collections.deque()
        done = bad = lost = 0
        start = last = time.monotonic()
        try:
            while True:
                m.check_stop()
                now = time.monotonic()
                if m.banner_event.is_set() or m.alarm:
                    return done, bad + 1, lost, True
                if now - start < seconds:
                    while True:
                        if not todo:
                            cx, cy = x0 + rng.uniform(-1, 1), y0 + rng.uniform(-1, 1)
                            cx, cy = round(cx, 2), round(cy, 2)
                            todo.append(f"G1 X{cx - 1.5:.2f} Y{cy + 2:.2f}")
                            todo.append(f"G2 X{cx + 2:.2f} Y{cy + 1.5:.2f} I1.50 J-2.00")
                        n = len(todo[0]) + 1
                        if sum(inflight) + n > 127:
                            break
                        m.write(todo.popleft().encode() + b"\n")
                        inflight.append(n)
                elif not inflight:
                    return done, bad, lost, False
                try:
                    kind, _ = m.replies.get(timeout=0.05)
                    last = time.monotonic()
                    if inflight:
                        inflight.popleft()
                    done += 1
                    bad += kind == "error"
                except queue.Empty:
                    if time.monotonic() - last > 1.5:  # a damaged line end: its answer never comes
                        lost += len(inflight)
                        inflight.clear()
                        last = time.monotonic()
                if done % 50 == 0:
                    self.con.status_line(f"{label}: {done} lines, {bad + lost} damaged   (any key = STOP)")
        finally:
            m.quiet = False
            self.con.end_status()

    def stage_wire(self):
        con, m = self.con, self.m
        con.info("Sends G-code in the DLC32's check mode: it is read and checked, but the axes don't move.")
        con.info("First with the spindle off, then with it running. The spindle must be clear of everything.")
        if not self.ensure_idle("the wire test"):
            self.result("wire", "SKIP", "machine not Idle")
            return
        settings, _ = m.read_settings()
        m.fresh_status()
        if settings.get("20", "0") == "1":
            for i, a in enumerate("XY"):
                if not -float(settings.get(str(130 + i), 0)) + 10 <= m.pos[i] <= -10:
                    con.fail(f"{a} is within 10 mm of the end of its travel. Home, jog to the middle, run this again.")
                    self.result("wire", "SKIP", f"{a} too close to the end of travel")
                    return
        seen = []
        for spin in (False, True):
            label = "spindle on" if spin else "spindle off"
            rpm = self.args.wire_rpm
            if spin:
                if not con.yes(f"Start the spindle at S{rpm:g} for about {self.args.wire_seconds + 5:g} s?"):
                    break
            con.keys_on()
            try:
                if spin:
                    ok, err, _ = m.cmd(f"M3 S{rpm:g}", timeout=15)
                    if not ok:
                        con.fail(f"M3 was refused: {self.explain_error(err)}")
                        break
                    end = time.monotonic() + 3.0
                    while time.monotonic() < end:
                        m.check_stop()
                        time.sleep(0.05)
                r = self._wire_phase(label, self.args.wire_seconds)
            finally:
                con.keys_off()
                m.soft_reset()  # leaves check mode and stops the spindle
            if r is None:
                self.result("wire", "FAIL", "test could not run")
                return
            done, bad, lost, reset = r
            seen.append(bad + lost)
            (con.fail if bad + lost else con.ok)(
                f"{label}: {done} lines sent, {bad + lost} damaged" +
                (". The damage reset the controller, so this part ended early" if reset else ""))
        note = ", ".join(f"{n} damaged with spindle {w}" for n, w in zip(seen, ("off", "on")))
        if not seen:
            self.result("wire", "FAIL", "test could not run")
        elif seen[0]:
            con.info("Lines are damaged even with the spindle off: check for a loose or long wire, and the ground.")
            self.result("wire", "FAIL", note)
        elif len(seen) == 1:
            self.result("wire", "SKIP", note + ", spindle part not run")
        elif seen[1]:
            con.info("Only with the spindle running: its interference gets into the wire. Move or shield the wire.")
            self.result("wire", "FAIL", note)
        else:
            con.info("No damage seen. The motors stand still here and nothing is being cut, so this doesn't rule")
            con.info("out interference during a real job.")
            self.result("wire", "PASS", note)

    def console(self):
        self.con.head("Grbl console")
        self.con.info("Type Grbl commands ($$, $X, $J=G91 X1 F300, M3 S3000 ...).  Special words:")
        self.con.info("  hold = feed hold (!)  resume = cycle start (~)  reset = soft reset (Ctrl-X)  ? = status")
        self.con.info("  quit (or Ctrl-D) = leave")
        while True:
            line = self.con.ask("grbl>")
            low = line.lower()
            if low in ("quit", "exit", "q"):
                return
            if low == "hold":
                self.m.write(b"!")
                continue
            if low == "resume":
                self.m.write(b"~")
                continue
            if low == "reset":
                self.m.soft_reset()
                self.con.info(self.m.banner or "(no banner)")
                continue
            if low in ("?", "status"):
                self.m.fresh_status()
                self.con.info("<" + self.m.status.get("raw", "") + ">")
                continue
            if not line:
                continue
            ok, err, lines = self.m.cmd(line, timeout=30)
            for ln in lines:
                self.con.info(ln)
            self.con.info("ok" if ok else self.explain_error(err))

    def summary(self):
        self.con.head("Summary")
        for stage, res, note in self.results:
            fn = {"PASS": self.con.ok, "FAIL": self.con.fail}.get(res, self.con.warn)
            fn(f"{stage:9s} {res:8s} {note}")
        if not self.results:
            self.con.info("no stages run")
        if self.con.log_path:
            self.con.info(f"full log: {self.con.log_path}")


# --------------------------------------------------------------------------- service handling
def stop_service(con, name):
    """The touchscreen app holds the UART: stop it for the test. Returns True if it was running."""
    try:
        r = subprocess.run(["systemctl", "is-active", "--quiet", name])
    except FileNotFoundError:
        return False
    if r.returncode != 0:
        return False
    con.info(f"Stopping the touchscreen app ({name}) so the test can use the serial port (sudo) ...")
    r = subprocess.run(["sudo", "systemctl", "stop", name])
    if r.returncode != 0:
        con.fail(f"could not stop {name}; stop it yourself: sudo systemctl stop {name}")
        raise SystemExit(1)
    time.sleep(1.0)
    return True


def start_service(con, name):
    con.info(f"Starting the touchscreen app again ({name}) ...")
    subprocess.run(["sudo", "systemctl", "start", name])


def main(argv=None):
    ap = argparse.ArgumentParser(description="First power-up test for the 3018 / MKS DLC32 (run on the Pi).")
    ap.add_argument("--port", default="/dev/serial0", help="serial port (default /dev/serial0 = DLC32 EXP1 link)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--sim", action="store_true", help="use the built-in simulator instead of the machine")
    ap.add_argument("--only", default="", help="comma list of stages: " + ",".join(STAGES + EXTRA_STAGES))
    ap.add_argument("--wire-seconds", type=float, default=60.0, help="wire test: length of each part (default 60)")
    ap.add_argument("--wire-rpm", type=float, default=8000.0, help="wire test: spindle speed (default 8000)")
    ap.add_argument("--console", action="store_true", help="just open a Grbl command console")
    ap.add_argument("--service", default="cncui", help="systemd service holding the port (stopped while testing)")
    ap.add_argument("--keep-service-stopped", action="store_true", help="don't restart the touchscreen app at the end")
    ap.add_argument("--jog-mm", type=float, default=2.0, help="jog test distance (default 2)")
    ap.add_argument("--measure-mm", type=float, default=10.0, help="ruler check distance (default 10)")
    ap.add_argument("--xy-feed", type=float, default=300.0)
    ap.add_argument("--z-feed", type=float, default=150.0)
    ap.add_argument("--probe-mm", type=float, default=10.0, help="max probe travel (default 10)")
    ap.add_argument("--probe-feed", type=float, default=60.0)
    ap.add_argument("--retract", type=float, default=3.0)
    ap.add_argument("--spindle-pct", type=float, default=25.0, help="low-speed spindle test, %% of $30 (default 25)")
    ap.add_argument("--outdir", default=os.path.expanduser("~/machine-test"), help="where logs and $$ backups go")
    args = ap.parse_args(argv)

    stages = [s.strip() for s in args.only.split(",") if s.strip()] or list(STAGES)
    for s in stages:
        if s not in STAGES + EXTRA_STAGES:
            ap.error(f"unknown stage {s!r}; choose from {', '.join(STAGES + EXTRA_STAGES)}")
    stages = [s for s in STAGES + EXTRA_STAGES if s in stages]  # always in the safe order
    if "link" not in stages:
        stages.insert(0, "link")
    if "settings" not in stages and any(s in stages for s in ("inputs", "jog", "homing", "spindle")):
        stages.insert(1, "settings")  # later stages need the settings

    os.makedirs(args.outdir, exist_ok=True)
    con = Console(os.path.join(args.outdir, time.strftime("test-%Y%m%d-%H%M%S.log")))
    con.head("3018 / MKS DLC32 machine test")
    con.say("  While anything moves or the spindle runs: ANY KEY = STOP (hold + reset). Ctrl-C = stop and quit.")
    con.say("  Keep the machine's power switch / E-stop within reach anyway.")

    # If the SSH session drops (SIGHUP) or the script is killed, stop the machine like Ctrl-C.
    def _interrupt(signum, frame):
        raise KeyboardInterrupt()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, _interrupt)

    was_running = False
    if args.sim:
        from cncui.sim import SimGrbl
        link = SimLink(SimGrbl(speed=1.0))
    else:
        was_running = stop_service(con, args.service)
        link = SerialLink(args.port, args.baud)
    m = Machine(link, con)
    t = Tester(m, con, args)
    try:
        if not m.open():
            con.fail(f"cannot open {args.port}. Is something else using it? (sudo fuser -v {args.port})")
            return 1
        con.ok(f"opened {link.port_open} at {args.baud} baud")
        if args.console:
            t.stage_link()
            t.console()
            return 0
        if not args.sim:
            con.say("")
            con.info("Before starting: machine PSU on, axes roughly mid-travel, nothing clamped under the")
            con.info("tool, spindle collet empty or bit well clear, E-stop / power switch within reach.")
            if not con.yes("Ready?", default=True):
                return 0
        for i, s in enumerate(stages):
            if s != "link":
                con.say("")
                a = con.ask(f"Next: {s} ({i + 1}/{len(stages)}). [Enter]=run, s=skip, q=quit:").lower()
                if a.startswith("q"):
                    break
                if a.startswith("s"):
                    t.result(s, "SKIP", "skipped by operator")
                    continue
            t.run_stage(s)
            if m.link_error and not m.status:
                con.fail(f"serial link error: {m.link_error}")
                break
    except Quit:
        pass
    except KeyboardInterrupt:
        con.keys_off()
        try:
            m.stop("Ctrl-C")
        except Stop:
            pass
        t.result("aborted", "STOPPED", "Ctrl-C")
    finally:
        con.keys_off()
        try:
            t.summary()
        finally:
            if m.running:
                m.close()
            if was_running and not args.keep_service_stopped:
                start_service(con, args.service)
    return 0 if all(r[1] in ("PASS", "SKIP") for r in t.results) else 2


if __name__ == "__main__":
    sys.exit(main())
