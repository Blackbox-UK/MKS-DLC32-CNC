"""A small simulated Grbl_Esp32 controller (MKS DLC32 flavour) for demo mode and tests.

It answers the protocol the UI uses: status reports, ok/error, $ commands, jogging,
homing, probing, G0-G3 motion over time, overrides, feed hold / resume / reset,
SD card jobs ($SD/List, $SD/Run) and the $Net/... WiFi commands of our DLC32 build.
"""
import collections
import math
import re
import threading
import time

from .check import LineChecker
from .gcode import Interpreter, clean_line
from .linkcheck import Receiver

BANNER = "Grbl 1.3a ['$' for help]"


def demo_program(scale=1.0):
    """A short engraving job: border, circles and a star (in mm, around X0 Y0)."""
    g = ["(demo job)", "G21 G90 G17", "M3 S10000", "G0 Z5", "G0 X0 Y0"]

    def plunge(depth=-0.5, f=200):
        g.append(f"G1 Z{depth:.3f} F{f}")

    # rounded border 60 x 40
    w, h, r = 60 * scale, 40 * scale, 5 * scale
    g.append(f"G0 X{r:.3f} Y0")
    plunge()
    g.append("F800")
    g += [f"G1 X{w - r:.3f} Y0", f"G3 X{w:.3f} Y{r:.3f} I0 J{r:.3f}", f"G1 Y{h - r:.3f}",
          f"G3 X{w - r:.3f} Y{h:.3f} I{-r:.3f} J0", f"G1 X{r:.3f}", f"G3 X0 Y{h - r:.3f} I0 J{-r:.3f}",
          f"G1 Y{r:.3f}", f"G3 X{r:.3f} Y0 I{r:.3f} J0", "G0 Z5"]
    # three circles
    for cx in (12, 30, 48):
        cx *= scale
        cy, cr = 28 * scale, 6 * scale
        g.append(f"G0 X{cx + cr:.3f} Y{cy:.3f}")
        plunge()
        g.append(f"G2 X{cx + cr:.3f} Y{cy:.3f} I{-cr:.3f} J0 F600")
        g.append("G0 Z5")
    # star
    pts = []
    for i in range(11):
        a = math.pi / 2 + i * math.pi / 5
        rr = (10 if i % 2 == 0 else 4) * scale
        pts.append((30 * scale + rr * math.cos(a), 12 * scale + rr * math.sin(a)))
    g.append(f"G0 X{pts[0][0]:.3f} Y{pts[0][1]:.3f}")
    plunge()
    for x, y in pts[1:]:
        g.append(f"G1 X{x:.3f} Y{y:.3f} F700")
    g += ["G0 Z5", "M5", "G0 X0 Y0"]
    return g


class SimGrbl:
    PLAN = 16
    RX = 256

    def __init__(self, speed=1.0, start_in_alarm=True):
        self.speed = speed
        self.start_in_alarm = start_in_alarm
        self.lock = threading.RLock()
        self.out = collections.deque()
        self.rx = bytearray()
        self.rx_peak = 0
        self.overflow = False
        self.received = []  # every complete line, for tests
        self.settings = {
            "0": "10", "1": "25", "2": "0", "3": "2", "4": "0", "5": "1", "6": "0", "10": "1", "11": "0.010",
            "12": "0.002", "13": "0", "20": "0", "21": "0", "22": "1", "23": "3", "24": "100.000",
            "25": "1000.000", "26": "250", "27": "1.000", "30": "12000", "31": "0", "32": "0", "33": "1000",
            "100": "800.000", "101": "800.000", "102": "800.000", "110": "2000.000", "111": "2000.000",
            "112": "1000.000", "120": "200.000", "121": "200.000", "122": "200.000", "130": "300.000",
            "131": "180.000", "132": "45.000",
        }
        self.sd_files = {"/pcb-isolation-top.nc": demo_program(), "/logo-engrave.gcode": demo_program(0.6),
                         "/test-square.nc": ["G21 G90", "G0 Z3", "G0 X0 Y0", "G1 Z-0.2 F100", "G1 X20 F500",
                                             "G1 Y20", "G1 X0", "G1 Y0", "G0 Z3"]}
        self.net = {"mode": "STA", "state": "connected", "signal": 72, "ip": "192.168.1.57", "ssid": "HomeNet"}
        self.ssid = "HomeNet"
        self.off = False
        self.noise = None  # function(bytes) -> bytes: damage on the wire to the controller, for tests
        self.link = None  # Receiver: like DLC32 1.1.5, which checks job lines for damage
        self.card = None      # with link: True = an SD card is fitted (DLC32 1.2.0), False = not, None = 1.1.5
        self.card_job = None  # dict(lines, n, state, err)
        self.card_delay = 0.0  # seconds to store a line
        self.card_bad = None  # error the card gives at the end of a copy, for tests
        self.es = None  # E-stop: None, "1" button in, "0" released but not reset
        self.surface_mz = -38.0  # probe plate top, machine Z
        self._reset_machine(cold=True)

    # ---------------------------------------------------------------- machine
    def _reset_machine(self, cold=False):
        self.state = "Alarm" if (cold and self.start_in_alarm) else "Idle"
        self.hold = None            # None, "decel", "rest"
        self.hold_t = 0.0
        if cold:
            self.mpos = [-150.0, -90.0, -5.0]
            self.wco = [-180.0, -140.0, -40.0]
        self.moves = collections.deque()  # (start, end, rate mm/min, kind, line_tag)
        self.cur = None
        self.cur_t = 0.0
        self.pending = collections.deque()  # complete lines waiting to be processed
        self.interp = Interpreter()
        self.interp.pos = self._wpos()
        if self.link:
            self.link.stop()
        self.card_job = None
        self.first_rt = (0, 0.0)
        self.asked = time.monotonic()
        self.held_rt = None   # (byte, time): a real-time command inside a checked line
        self.checker = LineChecker()  # rejects bad lines like the firmware
        self.feed_mode_rate = 0.0
        self.ov = [100, 100, 100]
        self.spindle_rpm = 0
        self.spindle_on = False
        self.flood = False
        self.mist = False
        self.ov_wait, self.ov_sent = 0, None
        self.jogging = False
        self.homing = None
        self.probing = None
        self.sd = None  # dict(name, lines, idx, total_bytes, done_bytes)
        self.last = time.monotonic()

    def _wpos(self):
        return [self.mpos[i] - self.wco[i] for i in range(3)]

    def press_estop(self):
        """The E-stop's NC contact opens: our DLC32 build stops, latches and reports |ES:1."""
        with self.lock:
            self.es = "1"
            self._reset_machine()
            self.state = "Alarm"
            self.rx.clear()
            self.out.extend(["ALARM:20", "", BANNER])

    def release_estop(self):
        with self.lock:
            self.es = "0"

    def controller_off(self):
        """No power, or held in reset through J5: no motion, no spindle, no answers."""
        with self.lock:
            self.off = True
            self.out.clear()
            self.rx.clear()

    def controller_on(self):
        """The ESP32 starts again: it thinks the machine is at 0, but the work offsets are kept."""
        with self.lock:
            self._reset_machine()
            self.es = None
            self.mpos = [0.0, 0.0, 0.0]
            self.interp.pos = self._wpos()
            self.off = False
            self.boot()

    def boot(self):
        with self.lock:
            self._reset_machine(cold=False)
            self.state = "Alarm" if self.start_in_alarm else "Idle"
            self.out.append("")
            self.out.append(BANNER)
            if self.start_in_alarm:
                self.out.append("[MSG:'$H'|'$X' to unlock]")

    # ---------------------------------------------------------------- link side
    def receive(self, data):
        with self.lock:
            if self.off:
                return
            if self.noise:
                data = self.noise(data)
            for b in data:
                if b == 0x3F:
                    self.asked = time.monotonic()
                elif self.card_job and self.card_job["state"] in "RE" and (b in (0x7E, 0x18) or b >= 0x80):
                    first, self.first_rt = self.first_rt, (b, time.monotonic())
                    if first[0] != b or time.monotonic() - first[1] > 0.1:
                        continue  # a single one could be noise
                    self.first_rt = (0, 0.0)
                if self.link and self.link.active and b != 0x3F:
                    if b in (0x21, 0x7E, 0x18) or b >= 0x80:
                        if self.rx:
                            self.held_rt = (b, time.monotonic())
                            continue
                    else:
                        self.held_rt = None  # the line goes on: it was noise
                self._byte(b)
            backlog = len(self.rx) + sum(len(x) + 1 for x in self.pending)
            self.rx_peak = max(self.rx_peak, backlog)
            if backlog > self.RX:
                self.overflow = True
            self._process()

    def _byte(self, b):
        if b == 0x3F:  # ?
            self._status()
        elif b == 0x21:  # !
            if self.state in ("Run", "Jog") or self.cur or self.moves:
                if self.jogging:
                    self._jog_cancel()
                elif not self.hold:
                    self.hold = "decel"
                    self.hold_t = time.monotonic()
                    self.state = "Hold"
        elif b == 0x7E:  # ~
            if self.hold:
                self.hold = None
                self.state = "Run" if (self.cur or self.moves or self.sd) else "Idle"
                self.last = time.monotonic()
        elif b == 0x18:
            moving = (self.cur or self.moves) and self.hold != "rest"
            alarm = self.state == "Alarm"
            self._reset_machine()
            self.out.append("")
            self.out.append(BANNER)
            if moving:
                self.state = "Alarm"
                self.out.append("ALARM:3")
            elif alarm:
                self.state = "Alarm"
                self.out.append("[MSG:'$H'|'$X' to unlock]")
            self.rx.clear()
        elif b == 0x85:
            if self.jogging:
                self._jog_cancel()
        elif b in (0x90, 0x91, 0x92, 0x93, 0x94):
            d = {0x91: 10, 0x92: -10, 0x93: 1, 0x94: -1}.get(b)
            self.ov[0] = 100 if d is None else max(10, min(200, self.ov[0] + d))
        elif b in (0x95, 0x96, 0x97):
            self.ov[1] = {0x95: 100, 0x96: 50, 0x97: 25}[b]
        elif b in (0x99, 0x9A, 0x9B, 0x9C, 0x9D):
            d = {0x9A: 10, 0x9B: -10, 0x9C: 1, 0x9D: -1}.get(b)
            self.ov[2] = 100 if d is None else max(10, min(200, self.ov[2] + d))
        elif b == 0xA0:
            self.flood = not self.flood
        elif b == 0xA1:
            self.mist = not self.mist
        elif b in (10, 13):
            if self.rx or (self.link and self.link.active):
                line = self.rx.decode("utf-8", "replace")
                self.rx.clear()
                self.pending.append(line)
                self.received.append(line)
        elif b < 0x80:
            self.rx.append(b)

    def readline(self, timeout):
        end = time.monotonic() + timeout
        while True:
            with self.lock:
                if self.held_rt and time.monotonic() - self.held_rt[1] > 0.025:
                    b, self.held_rt = self.held_rt[0], None
                    self._byte(b)
                if not self.off:
                    self._update()
                if self.out:
                    return self.out.popleft()
            if time.monotonic() >= end:
                return None
            time.sleep(min(0.005, max(0.0, end - time.monotonic())))

    # ---------------------------------------------------------------- reports
    def _status(self):
        st = self.state
        if st == "Hold":
            st = "Hold:0" if self.hold == "rest" else "Hold:1"
        m = ",".join(f"{v:.3f}" for v in self.mpos)
        w = ",".join(f"{v:.3f}" for v in self.wco)
        feed = 0.0
        if self.cur and not self.hold:
            feed = self.cur[2] * (self.ov[0] / 100.0 if self.cur[3] == 1 else 1)
        spin = self.spindle_rpm * self.ov[2] / 100.0 if self.spindle_on else 0
        free = self.PLAN - len(self.moves) - (1 if self.cur else 0)
        parts = [st, f"MPos:{m}", f"Bf:{max(0, free)},{self.RX - len(self.rx)}", f"FS:{feed:.0f},{spin:.0f}",
                 f"WCO:{w}"]
        a = ("S" if self.spindle_on else "") + ("F" if self.flood else "") + ("M" if self.mist else "")
        # like Grbl: at once after a change, otherwise only in every 10th report
        ov = f"Ov:{self.ov[0]},{self.ov[1]},{self.ov[2]}"
        self.ov_wait -= 1
        if self.ov_wait <= 0 or (ov, a) != self.ov_sent:
            self.ov_wait, self.ov_sent = 10, (ov, a)
            parts.append(ov)
            if a:
                parts.append("A:" + a)
        if self.sd:
            pct = 100.0 * self.sd["done_bytes"] / max(1, self.sd["total_bytes"])
            parts.append(f"SD:{pct:.2f},{self.sd['name']}")
            if self.sd["idx"] > 0:
                n = self.sd["idx"]
                parts.append(f"SDLn:{n}:{self.sd['lines'][n - 1][:32]}")
        if self.card_job:
            k = self.card_job
            parts.append(f"Job:{k['n']},{len(k['lines'])},{k['state']}{k['err'] or ''}")
        if self.es is not None:
            parts.append("ES:" + self.es)
        self.out.append("<" + "|".join(parts) + ">")

    # ---------------------------------------------------------------- commands
    def _process(self):
        while self.pending:
            if len(self.moves) >= self.PLAN:
                return  # planner full: the line waits in the receive buffer
            if self.homing or self.probing:
                return
            line = self.pending.popleft()
            if self.sd and not line.startswith("$"):
                self.out.append("error:120")
                continue
            if self.link:
                action, line = self.link.line(line)
                if action in ("line", "resend"):
                    self.out.append(f"[{action.upper()}:{self.link.next:02X}]")
                    continue
                if action == "ok":
                    self._ok()
                    continue
                if action in ("copy", "store", "start"):
                    self._card_line(action, line)
                    continue
                if action == "refuse":
                    self._err(self.link.error)
                    continue
                n = len(self.out)
                self._command(line.strip())
                err = next((x for x in list(self.out)[n:] if x.startswith("error:")), None)
                if action == "run" and err:
                    self.link.error = int(err[6:])
                continue
            self._command(line.strip())

    def _card_line(self, action, line):
        err = None
        if action == "copy":
            err = 60 if not self.card else 8 if self.state != "Idle" else None
            if err:
                self.link.stop()
            else:
                self.card_job = {"lines": [], "n": 0, "state": "S", "err": 0}
        elif action == "store":
            time.sleep(self.card_delay)
            self.card_job["lines"].append(line)
        elif self.card_bad:
            err = self.link.error = self.card_bad
            self.card_job = None
        else:
            self.link.locked = True
            self.card_job["state"] = "R"
            self.asked = time.monotonic()
        if err:
            self._err(err)
        else:
            self._ok()

    def _card_run(self):
        """Take lines from the card, like card_job_run_line() in the firmware."""
        k = self.card_job
        if time.monotonic() - self.asked > 3.0 and self.state == "Run":
            self._byte(0x21)
            self.out.append("[MSG:No contact with the screen: job on hold]")
            return
        while k["n"] < len(k["lines"]) and len(self.moves) < self.PLAN:
            k["n"] += 1
            n_out = len(self.out)
            self._command(k["lines"][k["n"] - 1])
            answers = [self.out.pop() for _ in range(len(self.out) - n_out)]
            err = next((x for x in answers if x.startswith("error:")), None)
            if err:
                k["state"], k["err"] = "E", int(err[6:])
                self.link.stop()
                self.hold, self.hold_t, self.state = "decel", time.monotonic(), "Hold"
                return
        if k["n"] >= len(k["lines"]) and not self.moves and not self.cur:
            k["state"] = "D"
            self.link.stop()

    def _ok(self):
        self.out.append("ok")

    def _err(self, n):
        self.out.append(f"error:{n}")

    def _command(self, line):
        u = line.upper()
        if not u:
            self._ok()
            return
        if u == "$ESTOP/RESET":
            if self.es == "1":
                self._err(140)
                return
            if self.es == "0":
                self.es = None
                self.state = "Idle"
            self._ok()
            return
        if self.es is not None and (not u.startswith("$") or u.startswith(("$J", "$H", "$X"))):
            self._err(140)
            return
        if u.startswith("$"):
            self._dollar(line)
            return
        if u.startswith("[ESP"):
            if u.startswith("[ESP111]"):
                self.out.append(self.net["ip"])
            self._ok()
            return
        if self.state == "Alarm":
            self._err(9)
            return
        code = self.checker.check(u)
        if code is not None:
            self._err(code)
            return
        fm = re.search(r"F([\d.]+)", u)
        if fm:
            self.feed_mode_rate = float(fm.group(1))
        elif not self.feed_mode_rate and self.checker.motion in (1, 2, 3) and re.search(r"[XYZ]", u) \
                and not re.match(r"G10|G92|G28", u):
            self._err(22)  # no feed rate since the last reset
            return
        if self.state == "Check":
            self._ok()
            return
        if "G38.2" in u:
            m = re.search(r"Z([-+]?[\d.]+)", u)
            dist = float(m.group(1)) if m else -10.0
            fm = re.search(r"F([\d.]+)", u)
            rate = float(fm.group(1)) if fm else 100.0
            if self.mpos[2] <= self.surface_mz:
                self.state = "Alarm"
                self.out.append("ALARM:4")
                self._ok()
                return
            target = self.mpos[2] + dist if "G91" in u or True else dist
            if self.settings["20"] == "1" and target < -float(self.settings["132"]):
                self.state = "Alarm"  # checked before the move, like the firmware
                self.out.append("ALARM:2")
                self._ok()
                return
            self.probing = {"target": target, "rate": rate, "line": line}
            self.state = "Run"
            return  # "ok" when the probe finishes
        m = re.match(r"G10\s*L20\s*P(\d)(.*)", u.replace(" ", " "))
        if m:
            for letter, val in re.findall(r"([XYZ])\s*([-+]?[\d.]+)", m.group(2)):
                i = "XYZ".index(letter)
                self.wco[i] = self.mpos[i] - float(val)
            self.interp.pos = self._wpos() if not self.moves and not self.cur else self.interp.pos
            self._ok()
            return
        if u.startswith("G92"):
            for letter, val in re.findall(r"([XYZ])\s*([-+]?[\d.]+)", u):
                i = "XYZ".index(letter)
                self.wco[i] = self.mpos[i] - float(val)
            self._ok()
            return
        # spindle / coolant (applied when the line is planned: close enough for a demo)
        sm = re.search(r"S([\d.]+)", u)
        if sm:
            self.spindle_rpm = float(sm.group(1))
        if re.search(r"M0?3\b|M0?4\b", u):
            self.spindle_on = True
        if re.search(r"M0?5\b", u):
            self.spindle_on = False
        if re.search(r"M0?8\b", u):
            self.flood = True
        if re.search(r"M0?7\b", u):
            self.mist = True
        if re.search(r"M0?9\b", u):
            self.flood = self.mist = False
        segs = []
        if not self.moves and not self.cur:
            self.interp.pos = self._wpos()
        self.interp.execute(u, segs)
        rate = self.interp.feed or 500.0
        for s in segs:
            r = 2000.0 if s[6] == 0 else rate
            self.moves.append(((s[0], s[1], s[2]), (s[3], s[4], s[5]), r, s[6]))
        if segs and self.state == "Idle":
            self.state = "Run"
            self.last = time.monotonic()
        self._ok()

    def _dollar(self, line):
        u = line.upper()
        if u == "$$":
            for k in sorted(self.settings, key=lambda x: int(x)):
                self.out.append(f"${k}={self.settings[k]}")
            self._ok()
        elif u == "$I":
            self.out.append(("[VER:1.1.2022042101-v1.1.5:]" if self.card is None else
                             "[VER:1.1.2022042101-v1.2.0:]") if self.link else "[VER:1.3a.20220421:]")
            self.out.append("[OPTIONS:V,15,128]")
            self._ok()
        elif u == "$G":
            g = "G91" if not self.interp.absolute else "G90"
            spin = "M3" if self.spindle_on else "M5"
            cool = "M8" if self.flood else "M9"
            self.out.append(f"[GC:G0 G54 G17 G21 {g} G94 {spin} {cool} T0 F{self.interp.feed:.0f} "
                            f"S{self.spindle_rpm:.0f}]")
            self._ok()
        elif u == "$#":
            self.out.append("[G54:{:.3f},{:.3f},{:.3f}]".format(*self.wco))
            self._ok()
        elif u == "$C":
            if self.state == "Check":
                self._reset_machine()
                self.out.append("[MSG:Disabled]")
            elif self.state == "Idle":
                self.state = "Check"
                self.out.append("[MSG:Enabled]")
            else:
                self._err(8)
                return
            self._ok()
        elif u == "$X":
            if self.state == "Alarm":
                self.state = "Idle"
                self.out.append("[MSG:Caution: Unlocked]")
            self._ok()
        elif u.startswith("$H"):
            axes = u[2:] or "XYZ"
            self.homing = {"axes": [("XYZ".index(a)) for a in axes if a in "XYZ"], "t": time.monotonic()}
            self.state = "Home"
        elif u.startswith("$J="):
            if self.state not in ("Idle", "Jog"):
                self._err(8 if self.state != "Alarm" else 9)
                return
            body = u[3:]
            rel = "G91" in body
            vals = dict((a, float(v)) for a, v in re.findall(r"([XYZF])\s*([-+]?[\d.]+)", body))
            if "F" not in vals:
                self._err(22)
                return
            start = self.moves[-1][1] if self.moves else tuple(self._wpos())
            end = list(start)
            for i, a in enumerate("XYZ"):
                if a in vals:
                    end[i] = start[i] + vals[a] if rel else vals[a]
            # soft limits: machine range [-max travel, 0]
            for i in range(3):
                mz = end[i] + self.wco[i]
                lo = -float(self.settings[str(130 + i)])
                if mz > 0.0 or mz < lo:
                    if self.settings["20"] == "1":
                        self._err(15)
                        return
            self.moves.append((tuple(start), tuple(end), vals["F"], 2))
            self.jogging = True
            self.state = "Jog"
            self.last = time.monotonic()
            self._ok()
        elif u.startswith("$SD/LIST"):
            for name, lines in self.sd_files.items():
                self.out.append(f"[FILE:{name}|SIZE:{sum(len(x) + 1 for x in lines)}]")
            self._ok()
        elif u.startswith("$SD/RUN="):
            name = line[8:]
            if name not in self.sd_files:
                self._err(65)
                return
            if self.state != "Idle":
                self._err(8)
                return
            lines = [clean_line(x) for x in self.sd_files[name]]
            lines = [x for x in lines if x]
            self.sd = {"name": name, "lines": lines, "idx": 0,
                       "total_bytes": sum(len(x) + 1 for x in lines), "done_bytes": 0}
            self.state = "Run"
            self._ok()
        elif u.startswith("$NET/STATUS"):
            n = self.net
            self.out.append(f"[NET:{n['mode']}|{n['state']}|{n['signal']}|{n['ip']}|{n['ssid']}]")
            self._ok()
        elif u.startswith("$NET/SCAN"):
            for sig, locked, ssid in ((72, 1, "HomeNet"), (55, 1, "Workshop"), (31, 0, "Guest WiFi"),
                                      (18, 1, "BT-Hub-4F2A")):
                self.out.append(f"[NETAP:{sig}|{locked}|{ssid}]")
            self.out.append("[NETSCAN:4]")
            self._ok()
        elif u.startswith("$NET/SSID="):
            self.ssid = line[10:]
            self._ok()
        elif u.startswith("$NET/PASS="):
            self._ok()
        elif u.startswith("$NET/RECONNECT"):
            mode = line.split("=", 1)[1].upper() if "=" in line else "STA"
            if mode == "AP":
                self.net = {"mode": "AP", "state": "ap", "signal": 0, "ip": "192.168.4.1", "ssid": "MKS_DLC"}
            elif mode == "OFF":
                self.net = {"mode": "OFF", "state": "off", "signal": 0, "ip": "", "ssid": ""}
            else:
                self.net = {"mode": "STA", "state": "connected", "signal": 64, "ip": "192.168.1.57",
                            "ssid": self.ssid}
            self._ok()
        elif re.match(r"^\$\d+=", u):
            k, v = line[1:].split("=", 1)
            self.settings[k] = v
            self._ok()
        else:
            self._err(3)

    def _jog_cancel(self):
        self.moves.clear()
        self.cur = None
        self.jogging = False
        self.state = "Idle"
        self.interp.pos = self._wpos()

    # ---------------------------------------------------------------- time
    def _update(self):
        now = time.monotonic()
        dt = (now - self.last) * self.speed
        self.last = now
        if self.hold == "decel" and now - self.hold_t > 0.25:
            self.hold = "rest"
        if self.homing:
            if now - self.homing["t"] > 1.2 / max(1.0, self.speed):
                for i in self.homing["axes"]:
                    self.mpos[i] = -1.0 if i < 2 else -1.0
                self.homing = None
                self.state = "Idle"
                self.interp.pos = self._wpos()
                self._ok()
                self._process()
            return
        if self.probing:
            p = self.probing
            step = p["rate"] / 60.0 * dt
            self.mpos[2] -= step
            if self.mpos[2] <= self.surface_mz:
                self.mpos[2] = self.surface_mz
                self.probing = None
                self.state = "Idle"
                self.out.append("[PRB:{:.3f},{:.3f},{:.3f}:1]".format(*self.mpos))
                self.interp.pos = self._wpos()
                self._ok()
                self._process()
            elif self.mpos[2] <= p["target"]:
                self.probing = None
                self.state = "Alarm"
                self.out.append("ALARM:5")
                self._ok()
            return
        if self.hold:
            return
        if self.card_job and self.card_job["state"] == "R":
            self._card_run()
            if self.hold:
                return
        if self.sd and len(self.moves) < 4:
            # feed SD lines into the planner
            sd = self.sd
            while sd["idx"] < len(sd["lines"]) and len(self.moves) < self.PLAN:
                line = sd["lines"][sd["idx"]]
                sd["idx"] += 1
                sd["done_bytes"] += len(line) + 1
                n_out = len(self.out)
                self._command(line)
                while len(self.out) > n_out:
                    self.out.pop()  # SD lines don't answer "ok"
            if sd["idx"] >= len(sd["lines"]) and not self.moves and not self.cur:
                self.sd = None
                self.state = "Idle"
                self.out.append("[MSG:Program End]")
        while dt > 0 and (self.cur or self.moves):
            if not self.cur:
                self.cur = self.moves.popleft()
                self.cur_t = 0.0
            a, b, rate, kind = self.cur
            length = math.dist(a, b)
            speed = rate / 60.0 * (self.ov[0] / 100.0 if kind == 1 else self.ov[1] / 100.0 if kind == 0 else 1)
            if length <= 1e-9 or speed <= 0:
                self.cur = None
                continue
            need = (1.0 - self.cur_t) * length / speed
            if dt >= need:
                dt -= need
                self.cur = None
                self._set_wpos(b)
            else:
                self.cur_t += dt * speed / length
                dt = 0
                t = self.cur_t
                self._set_wpos([a[i] + (b[i] - a[i]) * t for i in range(3)])
            self._process()
        if not self.cur and not self.moves and self.state in ("Run", "Jog") and not self.sd:
            self.state = "Idle"
            self.jogging = False

    def _set_wpos(self, w):
        for i in range(3):
            self.mpos[i] = w[i] + self.wco[i]
