"""What differs when the DLC32 runs FluidNC instead of the Grbl_Esp32 firmware.

FluidNC speaks the same Grbl protocol, so most of grbl.py is shared. The alarm and error numbers
above the Grbl ones, the SD card listing and the WiFi commands are its own.
"""
import json
import re

# Alarms after which FluidNC ignores $X and $H until it gets a Ctrl-X
CRITICAL_ALARMS = (1, 2, 13)

ALARMS = {
    3: "Stopped while moving", 10: "Spindle control", 11: "An input was on at start-up",
    12: "Already on a limit switch: unlock, move off it, then home",
    13: "Emergency stop", 14: "Not homed yet: home the machine", 15: "Starting up", 16: "I/O expander reset",
    17: "Error in the file", 18: "Probe touched while moving",
}
ERRORS = {
    18: "No homing set up", 19: "This axis can't home alone", 39: "Parameter out of range",
    40: "An input is on: check the switches", 62: "SD folder won't open", 63: "SD folder not found",
    68: "Folder not deleted", 69: "File not deleted", 70: "File not renamed", 71: "Command rejected",
    82: "File not created", 83: "Format failed", 150: "Bad pin in config.yaml",
    151: "Bad setting in config.yaml", 152: "Error in config.yaml: see the start-up messages",
    160: "File upload failed", 161: "File download failed", 162: "Read-only: change it in config.yaml",
}

GCODE_EXTS = (".nc", ".gcode", ".gc", ".ngc", ".tap", ".cnc", ".g", ".ncc", ".txt", ".nc1")


def version(line):
    """The version in the start-up banner or the $I answer, or "" if it isn't FluidNC."""
    m = re.search(r"FluidNC (v?[^\s\])]+)", line)
    return "FluidNC " + m.group(1) if m else ""


def escape(value):
    """A setting's value: FluidNC undoes %xx, and ! ? ~ would act at once instead of being sent."""
    return "".join(c if c not in "%!?~" else f"%{ord(c):02X}" for c in value)


class SdListing:
    """Turns the $SD/List answer into (path, size) rows.

    Names come without their folder, indented one space for each level:
        [FILE: top.nc|SIZE:12]
        [DIR:sub]
        [FILE:  inside.nc|SIZE:34]
    """

    def __init__(self):
        self.dirs = []
        self.files = []

    def line(self, s):
        m = re.match(r"\[(DIR|FILE):( *)(.*?)(?:\|SIZE:(\d+))?\]?$", s)
        if not m:
            return
        kind, name = m.group(1), m.group(3)
        depth = len(m.group(2)) - (kind == "FILE")
        del self.dirs[max(0, depth):]
        if kind == "DIR":
            self.dirs.append(name)
        elif name.lower().endswith(GCODE_EXTS):
            self.files.append(("/" + "/".join(self.dirs + [name]), int(m.group(4) or 0)))


def parse_wifi_status(lines, mode_setting=""):
    """The $WiFi/Status answer as the same dict the other firmware's [NET:...] line gives."""
    net = {"mode": "OFF", "state": "off", "signal": 0, "ip": "", "ssid": ""}
    for s in lines:
        key, _, val = s.partition(": ")
        val = val.strip()
        if key == "Current WiFi Mode":
            net["mode"] = {"STA": "STA", "AP": "AP"}.get(val.split(" ")[0], "OFF")
            net["state"] = {"STA": "not connected", "AP": "ap"}.get(net["mode"], "off")
        elif key == "Connected to":
            net["ssid"], net["state"] = val, "connected"
        elif key == "SSID" and net["mode"] == "AP":
            net["ssid"] = val
        elif key == "Signal":
            net["signal"] = int(re.sub(r"\D", "", val) or 0)
        elif key == "IP":
            net["ip"] = val
    return net


def parse_aps(lines):
    """The $WiFi/ListAPs answer (JSON cut into lines), strongest first, each name once."""
    text = "".join(re.sub(r"^\[(?:MSG:)?JSON:(.*)\]$", r"\1", s) for s in lines)
    try:
        found = json.loads(text[text.index("{"):])["AP_LIST"]
    except (ValueError, KeyError, TypeError):
        return []
    best = {}
    for ap in found:
        ssid = ap.get("SSID", "")
        signal = int(ap.get("SIGNAL", 0))
        if ssid and signal >= best.get(ssid, {"signal": -1})["signal"]:
            best[ssid] = {"signal": signal, "locked": str(ap.get("IS_PROTECTED", 1)) in ("1", "true", "True"),
                          "ssid": ssid}
    return sorted(best.values(), key=lambda a: -a["signal"])
