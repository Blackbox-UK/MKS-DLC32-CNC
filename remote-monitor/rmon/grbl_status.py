"""Parse Grbl 1.1 / Grbl_Esp32 status reports into a plain dict.

Grbl only includes some fields (WCO, Ov, A) every few reports, so the parser keeps the
last value of those in a Status object and fills them in from the cache.
"""

ALARMS = {
    1: "Hard limit", 2: "Soft limit", 3: "Reset while moving", 4: "Probe fail: already touching",
    5: "Probe fail: no contact", 6: "Homing fail: reset", 7: "Homing fail: door open",
    8: "Homing fail: pull-off", 9: "Homing fail: no switch", 10: "Homing fail: dual axis",
    20: "Emergency stop",
}


def _floats(s, n=3):
    out = []
    for p in s.split(",")[:n]:
        try:
            out.append(float(p))
        except ValueError:
            out.append(0.0)
    while len(out) < n:
        out.append(0.0)
    return out


class Status:
    """Running state of one Grbl connection, fed one status line at a time."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = "Unknown"
        self.substate = ""
        self.mpos = [0.0, 0.0, 0.0]
        self.wpos = [0.0, 0.0, 0.0]
        self.wco = [0.0, 0.0, 0.0]
        self.feed = 0.0
        self.spindle = 0.0
        self.ov = [100, 100, 100]
        self.spindle_on = False
        self.spindle_ccw = False
        self.flood = False
        self.mist = False
        self.pins = ""
        self.sd_pct = None
        self.sd_file = ""
        self.sd_line = None
        self.sd_line_text = ""
        self.alarm = None
        self.message = ""
        # Emergency stop (our DLC32 build adds |ES:1 while the button is in, |ES:0 once it is
        # released but not yet reset; no field when there is no stop): None | "active" | "released"
        self.estop = None

    def parse(self, line):
        """Parse a "<...>" status report. Returns False if it isn't one."""
        line = line.strip()
        if not (line.startswith("<") and line.endswith(">")):
            return False
        fields = line[1:-1].split("|")
        state, _, sub = fields[0].partition(":")
        self.state, self.substate = state, sub
        if state != "Alarm":
            self.alarm = None
        mpos = wpos = None
        have_a = have_pn = have_sd = have_ln = have_es = False
        for f in fields[1:]:
            key, _, val = f.partition(":")
            if key == "MPos":
                mpos = _floats(val)
            elif key == "WPos":
                wpos = _floats(val)
            elif key == "WCO":
                self.wco = _floats(val)
            elif key == "FS":
                self.feed, self.spindle = _floats(val, 2)
            elif key == "F":
                self.feed = _floats(val, 1)[0]
            elif key == "Ov":
                self.ov = [int(v) for v in _floats(val)]
            elif key == "Pn":
                self.pins = val
                have_pn = True
            elif key == "A":
                self.spindle_on = "S" in val or "C" in val
                self.spindle_ccw = "C" in val
                self.flood = "F" in val
                self.mist = "M" in val
                have_a = True
            elif key == "SD":
                pct, _, name = val.partition(",")
                try:
                    self.sd_pct = float(pct)
                except ValueError:
                    self.sd_pct = 0.0
                self.sd_file = name
                have_sd = True
            elif key == "ES":
                self.estop = "active" if val.strip() == "1" else "released"
                have_es = True
            elif key == "SDLn":
                num, _, text = val.partition(":")
                try:
                    self.sd_line = int(num)
                except ValueError:
                    self.sd_line = None
                self.sd_line_text = text
                have_ln = True
        if mpos is not None:
            self.mpos = mpos
            self.wpos = [mpos[i] - self.wco[i] for i in range(3)]
        elif wpos is not None:
            self.wpos = wpos
            self.mpos = [wpos[i] + self.wco[i] for i in range(3)]
        # Grbl leaves these fields out when they're empty/off, unlike WCO and Ov which
        # are only left out to save bandwidth. Ov and A are sent together, so A is only
        # known to be off when Ov is present.
        if not have_a and "Ov:" in line:
            self.spindle_on = self.spindle_ccw = self.flood = self.mist = False
        if not have_pn:
            self.pins = ""
        if not have_es:
            self.estop = None
        if not have_sd:
            self.sd_pct, self.sd_file = None, ""
        if not have_ln:
            self.sd_line, self.sd_line_text = None, ""
        return True

    def other_line(self, line):
        """Handle a non-status line (alarms, messages). Returns True if it changed anything."""
        line = line.strip()
        if line.startswith("ALARM:"):
            try:
                code = int(line[6:])
            except ValueError:
                code = 0
            self.alarm = {"code": code, "text": ALARMS.get(code, "Alarm")}
            return True
        if line.startswith("[MSG:") and line.endswith("]"):
            self.message = line[5:-1]
            return True
        return False

    def as_dict(self):
        return {
            "state": self.state,
            "substate": self.substate,
            "wpos": [round(v, 3) for v in self.wpos],
            "mpos": [round(v, 3) for v in self.mpos],
            "feed": self.feed,
            "spindle": self.spindle,
            "ov": list(self.ov),
            "spindle_on": self.spindle_on,
            "spindle_ccw": self.spindle_ccw,
            "flood": self.flood,
            "mist": self.mist,
            "pins": self.pins,
            "alarm": self.alarm,
            "message": self.message,
            "estop": self.estop,
            "sd": None if self.sd_pct is None else {
                "file": self.sd_file, "pct": self.sd_pct,
                "line": self.sd_line, "text": self.sd_line_text},
        }
