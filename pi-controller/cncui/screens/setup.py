"""Setup: link to the controller, probe settings, screen brightness, system, about."""
import socket

import pygame

from .. import __version__, gfx
from ..app import save_config
from ..link import SerialLink, SimLink, TelnetLink
from ..ui import GAP, M, TOP, W
from . import Screen

BH = 84


def pi_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the outgoing interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "no network"


class SetupScreen(Screen):
    name, title, icon = "setup", "Setup", "settings"

    LINKS = [("uart", "Direct", "link"), ("usb", "USB", "usb"), ("wifi", "WiFi", "wifi"), ("demo", "Demo", "dro")]

    def __init__(self, app):
        super().__init__(app)
        self.ip = ""

    def on_show(self):
        self.ip = pi_ip()

    def current_link(self):
        link = self.grbl._new_link or self.grbl.link
        if isinstance(link, SimLink):
            return "demo"
        if isinstance(link, TelnetLink):
            return "wifi"
        port = link.port
        return "usb" if ("USB" in port or "ACM" in port or "by-id" in port or port == "usb") else "uart"

    def set_link(self, kind):
        cfg = self.app.cfg
        if kind == "wifi" and not cfg.get("link", "host"):
            self.ask_host(then_switch=True)
            return
        if kind == "uart":
            cfg.set("link", "type", "serial")
            cfg.set("link", "port", "/dev/serial0")
            link = SerialLink("/dev/serial0", cfg.getint("link", "baud"))
        elif kind == "usb":
            from ..link import find_serial_ports

            usb = [p for p in find_serial_ports() if "USB" in p or "ACM" in p or "by-id" in p]
            port = usb[0] if usb else "/dev/ttyUSB0"
            cfg.set("link", "type", "serial")
            cfg.set("link", "port", port)
            link = SerialLink(port, cfg.getint("link", "baud"))
        elif kind == "wifi":
            cfg.set("link", "type", "wifi")
            link = TelnetLink(cfg.get("link", "host"), cfg.getint("link", "telnet_port"))
        else:
            cfg.set("link", "type", "demo")
            link = SimLink()
        save_config(cfg)
        self.grbl.set_link(link)

    def ask_host(self, then_switch=False):
        cfg = self.app.cfg

        def done(text):
            cfg.set("link", "host", text.strip())
            save_config(cfg)
            if then_switch or self.current_link() == "wifi":
                if text.strip():
                    self.set_link("wifi")

        self.app.keyboard("Controller IP address (telnet, port 23)", cfg.get("link", "host"), done)

    def set_probe(self, key, title, hint, neg=False):
        cfg = self.app.cfg

        def done(v):
            cfg.set("probe", key, f"{v:g}")
            save_config(cfg)

        self.app.numpad(title, cfg.get("probe", key), done, hint=hint, allow_negative=neg)

    def set_bright(self, d):
        app = self.app
        app.bright = max(5, min(100, app.bright + d))
        if not app.backlight.set_pct(app.bright):
            self.grbl.set_msg("Brightness: no access to the backlight", True)
        app.cfg.set("display", "brightness", str(app.bright))
        save_config(app.cfg)

    def set_idle(self, key, title):
        cfg = self.app.cfg

        def done(v):
            cfg.set("display", key, f"{max(0, v):g}")
            save_config(cfg)

        self.app.numpad(title, cfg.get("display", key), done,
                        hint="0 = never. Never while something is running.", allow_negative=False)

    def quit(self, action):
        self.app.exit_action = action
        self.app.running = False

    def draw(self, c, ui):
        g = self.grbl
        app = self.app
        cfg = app.cfg
        # connection
        r = pygame.Rect(M, TOP, W - 2 * M, 2 * BH + GAP + 106)
        self.card(c, r, "Connection to the controller")
        port = getattr(g.link, "port_open", "") or ""
        st = "connected" if g.connected else ("open, no reply" if g.link_open else "not open")
        gfx.text(c, f"{g.link.name}  {port}  ({st})", 22, gfx.TEXT if g.connected else gfx.DIM, r.x + 18, r.y + 44,
                 w=r.w - 36)
        y = r.y + 86
        cur = self.current_link()
        bw = (r.w - 32 - 3 * GAP) // 4
        for i, (k, lab, ic) in enumerate(self.LINKS):
            ui.add("link_" + k, (r.x + 16 + i * (bw + GAP), y, bw, BH), lab, ic, selected=cur == k, size=24,
                   stack=True, on_click=lambda k=k: self.set_link(k))
        y += BH + GAP
        bw = (r.w - 32 - GAP) // 2
        host = cfg.get("link", "host") or "not set"
        ui.add("host", (r.x + 16, y, bw, BH), "WiFi IP", "keyboard", sub=host, size=24, stack=False,
               on_click=self.ask_host)
        ui.add("reconnect", (r.x + 16 + bw + GAP, y, bw, BH), "Reconnect", "refresh", size=24,
               on_click=lambda: g.set_link(g.link))

        # probe
        r2 = pygame.Rect(M, r.bottom + GAP, W - 2 * M, BH + 60)
        self.card(c, r2, "Probe Z (Jog tab)")
        bw = (r2.w - 32 - 3 * GAP) // 4
        items = [("thickness", "Plate", "mm", "Probe plate thickness (mm)", "Z is set to this at contact."),
                 ("feed", "Feed", "mm/min", "Probe feed (mm/min)", "Slow is more accurate."),
                 ("distance", "Max", "mm", "Probe distance (mm)", "Gives up (alarm) after this far."),
                 ("retract", "Lift", "mm", "Lift after probing (mm)", "Moves up this far after contact.")]
        for i, (key, lab, unit, title, hint) in enumerate(items):
            ui.add("pr_" + key, (r2.x + 16 + i * (bw + GAP), r2.y + 48, bw, BH), lab,
                   sub=f"{cfg.getfloat('probe', key):g} {unit}", size=26,
                   on_click=lambda key=key, title=title, hint=hint: self.set_probe(key, title, hint))

        # display
        r3 = pygame.Rect(M, r2.bottom + GAP, W - 2 * M, BH + 60)
        self.card(c, r3, "Screen")
        bw = (r3.w - 32 - 4 * GAP) // 5
        y = r3.y + 48
        ui.add("br_minus", (r3.x + 16, y, bw, BH), "", "sun", sub="", repeat=True, icon_size=30,
               on_click=lambda: self.set_bright(-10))
        gfx.text(c, f"{app.bright}%", 30, gfx.TEXT, r3.x + 16 + bw + GAP, y, w=bw, h=BH, align="center")
        ui.add("br_plus", (r3.x + 16 + 2 * (bw + GAP), y, bw, BH), "", "sun", repeat=True, icon_size=48,
               on_click=lambda: self.set_bright(10))
        for i, (key, lab, title) in enumerate((
                ("saver_minutes", "Saver", "Screen saver after (minutes)"),
                ("blank_minutes", "Off", "Screen off after (minutes)"))):
            mins = cfg.getfloat("display", key)
            ui.add(key, (r3.x + 16 + (3 + i) * (bw + GAP), y, bw, BH), lab, sub=f"{mins:g} min" if mins else "never",
                   size=26, on_click=lambda key=key, title=title: self.set_idle(key, title))

        # system
        r4 = pygame.Rect(M, r3.bottom + GAP, W - 2 * M, 1156 - r3.bottom - GAP)
        self.card(c, r4, "System")
        bw = (r4.w - 32 - GAP) // 2
        y = r4.y + 48
        ui.add("reset", (r4.x + 16, y, bw, BH), "Reset ctrl", "power", gfx.RED, enabled=g.connected, size=24,
               on_click=lambda: app.confirm("Reset the controller?", "Stops any motion and clears the queue "
                                            "(Grbl soft reset).", "Reset", gfx.RED,
                                            lambda: g.realtime(b"\x18"), icon="power"))
        ui.add("settings", (r4.x + 16 + bw + GAP, y, bw, BH), "Settings $$", "console", enabled=g.can_move,
               size=24, on_click=lambda: (g.send("$$"), app.show_name("code")))
        y += BH + GAP
        ui.add("restart", (r4.x + 16, y, bw, BH), "Restart app", "refresh", size=24,
               enabled=not g.job_active,
               on_click=lambda: app.confirm("Restart the screen app?", "The controller is not affected.", "Restart",
                                            gfx.ORANGE, lambda: self.quit("restart"), icon="refresh"))
        ui.add("shutdown", (r4.x + 16 + bw + GAP, y, bw, BH), "Shut down", "power", gfx.RED, size=24,
               enabled=not g.job_active,
               on_click=lambda: app.confirm("Shut down the Pi?", "Wait for the green light on the Pi to stop "
                                            "flashing before switching the power off. The controller is not "
                                            "affected.", "Shut down", gfx.RED, lambda: self.quit("shutdown"),
                                            icon="power"))
        y += BH + GAP + 8
        about = [f"Screen  Pi controller v{__version__}",
                 f"Controller  {g.version or ('not connected' if not g.connected else 'Grbl')}",
                 f"Pi IP  {self.ip or pi_ip()}"]
        for i, t in enumerate(about):
            if y + i * 34 + 30 < r4.bottom:
                gfx.text(c, t, 22, gfx.DIM, r4.x + 20, y + i * 34, w=r4.w - 40)
