"""INI config. Every section whose name starts with "cnc" or "printer" adds a machine:

    [server]
    port = 8090
    password =            ; optional: asks for it in the browser (user name anything)

    [cnc]
    name = 3018 CNC
    pi_url = http://192.168.1.40:8081   ; the Pi controller's status feed (used first)
    host = 192.168.1.50   ; the DLC32's IP on your WiFi (fallback while the Pi is off)
    poll_ms = 500
    webcam_url =          ; optional camera snapshot URL, e.g. http://cnc-pi:8081/?action=snapshot

    [printer]
    name = 3D printer
    url = http://printer.local:7125
    api_key =             ; only if Moonraker isn't set to trust this machine
    webcam = yes
"""
import configparser
import os

DEFAULT_PATHS = [
    os.path.expanduser("~/.config/rmon/rmon.ini"),
    "/etc/rmon/rmon.ini",
]


class Config:
    def __init__(self):
        self.bind = "0.0.0.0"
        self.port = 8090
        self.password = ""
        self.title = "Workshop monitor"
        self.machines = []   # dicts with "kind" = cnc | printer


def load(path=None):
    cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    used = None
    for p in ([path] if path else DEFAULT_PATHS):
        if p and os.path.exists(p):
            cp.read(p)
            used = p
            break
    if path and used is None:
        raise FileNotFoundError(path)
    return from_parser(cp), used


def from_parser(cp):
    c = Config()
    if cp.has_section("server"):
        s = cp["server"]
        c.bind = s.get("bind", c.bind)
        c.port = s.getint("port", c.port)
        c.password = s.get("password", "")
        c.title = s.get("title", c.title)
    for name in cp.sections():
        sec = cp[name]
        if not sec.getboolean("enabled", True):
            continue
        if name.startswith("cnc"):
            c.machines.append({
                "kind": "cnc",
                "name": sec.get("name", "CNC"),
                "host": sec.get("host", "").strip(),
                "pi_url": _url(sec.get("pi_url", "").strip()),
                "port": sec.getint("port", 23),
                "poll_ms": sec.getint("poll_ms", 500),
                "webcam_url": sec.get("webcam_url", "").strip(),
                "webcam_rotation": sec.getint("webcam_rotation", 0),
            })
        elif name.startswith("printer"):
            url = _url(sec.get("url", "").strip())
            c.machines.append({
                "kind": "printer",
                "name": sec.get("name", "3D printer"),
                "url": url,
                "api_key": sec.get("api_key", "").strip(),
                "webcam": sec.getboolean("webcam", True),
                "web_url": sec.get("web_url", "").strip(),
            })
    return c


def _url(u):
    return "http://" + u if u and "://" not in u else u
