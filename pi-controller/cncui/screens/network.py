"""Network: the DLC32's own WiFi (status, scan, join, hotspot, off), as on the TFT43.

Uses the $Net/... commands of our DLC32 build. FluidNC and older firmware have others, and
restart the controller to use a new network (see net_join in grbl.py)."""
import time

import pygame

from .. import gfx
from ..ui import GAP, M, TOP, W
from . import Screen

ROW = 84
RESTARTS = "The controller restarts to do this. It loses its position: home the machine afterwards."
BH = 88


def signal_bars(c, x, y, pct, on, off):
    lit = 4 if pct >= 75 else 3 if pct >= 50 else 2 if pct >= 25 else 1 if pct > 0 else 0
    for i in range(4):
        h = 8 + i * 7
        c.fill(on if i < lit else off, (x + i * 10, y + 30 - h, 7, h))


class NetworkScreen(Screen):
    name, title, icon = "net", "Network", "wifi"

    def __init__(self, app):
        super().__init__(app)
        self.off = 0
        self.polled = 0.0
        self.waiting = False      # joined / changed mode: waiting for the result
        self.join_sta = False
        self.wait_seq = 0
        self.fresh = 0
        self.ssid = ""
        self.scan_at = 0.0
        self.scan_tries = 0

    def busy(self):
        n = self.grbl.net
        return self.waiting or (n is not None and n["state"] == "connecting")

    def can_change(self):
        g = self.grbl
        return g.connected and not g.job_active and not self.busy()

    def on_show(self):
        g = self.grbl
        if g.connected and not g.job_active:
            g.net_status()
            self.polled = time.monotonic()
            if not g.aps:
                self.scan()

    def scan(self):
        g = self.grbl
        if g.net_scan():
            self.scan_at = time.monotonic()
            self.scan_tries = 0

    def update(self):
        g = self.grbl
        now = time.monotonic()
        if self.app.screen is not self or not g.connected or g.job_active:
            return
        # the controller may still be scanning: ask again
        if g.scan_busy and now - self.scan_at > 2.0 and self.scan_tries < 6 and g.queue_idle():
            self.scan_tries += 1
            self.scan_at = now
            g.net_scan()
        period = 2.0 if self.busy() else 10.0
        if now - self.polled > period and g.queue_idle() and not g.net_unsupported:
            self.polled = now
            g.net_status()
        if self.waiting and g.net_seq != self.wait_seq and g.net and g.net["state"] != "connecting":
            self.fresh += 1
            self.wait_seq = g.net_seq
            if self.fresh >= 2:  # the first reply may predate the change
                self.waiting = False
                if self.join_sta:
                    if g.net["state"] == "connected":
                        g.set_msg(f"WiFi: joined {g.net['ssid']}")
                    else:
                        g.set_msg(f"Could not join {self.ssid}", True)

    def join(self, ssid, password):
        g = self.grbl
        self.ssid = ssid
        if g.net_join(ssid, password) == "restart":
            g.set_msg("Saved; the controller restarts to join")
            self.restarted()
        else:
            self._wait(True)

    def set_mode(self, mode):
        if self.grbl.net_mode(mode) == "restart":
            self.grbl.set_msg("Saved; the controller restarts")
            self.restarted()
        else:
            self._wait(False)

    def restarted(self):
        """The old status says nothing about the new network."""
        self.grbl.net = None
        self.polled = time.monotonic()

    def _wait(self, sta):
        self.waiting = True
        self.join_sta = sta
        self.fresh = 0
        self.wait_seq = self.grbl.net_seq
        self.polled = 0.0

    def pick(self, ap):
        ssid = ap["ssid"]
        if ap["locked"]:
            self.app.keyboard(f"Password for {ssid}", "", lambda pw: self.ask_restart(ssid, pw), mode="password",
                              ok_label="Join")
        elif self.grbl.fluidnc:
            self.grbl.set_msg("FluidNC only joins networks with a password", True)
        else:
            self.app.confirm(f"Join {ssid}?", "This network is open (no password).", "Join", gfx.GREEN,
                             lambda: self.join(ssid, ""), icon="wifi")

    def ask_restart(self, ssid, password):
        if not self.grbl.fluidnc:
            self.join(ssid, password)
        elif len(password) < 8:
            self.grbl.set_msg("The password needs 8 characters or more", True)
        else:
            self.app.confirm(f"Join {ssid}?", RESTARTS, "Join", gfx.ORANGE, lambda: self.join(ssid, password),
                             icon="wifi")

    def other(self):
        self.app.keyboard("Network name (SSID)", "", lambda s: s and self.app.keyboard(
            f"Password for {s} (empty if open)", "", lambda pw: self.ask_restart(s, pw), mode="password", ok_label="Join"))

    def tap(self, x, y):
        i = int(y // ROW)
        if 0 <= i < len(self.grbl.aps) and self.can_change():
            self.pick(self.grbl.aps[i])

    def scroll(self, dy):
        self.off = max(0, min(self.off + dy, max(0, len(self.grbl.aps) * ROW - 400)))

    def draw(self, c, ui):
        g = self.grbl
        n = g.net
        r = pygame.Rect(M, TOP, W - 2 * M, 220)
        self.card(c, r, "Controller WiFi")
        if g.net_unsupported:
            lines = [("This controller firmware has no $Net commands.", gfx.DIM),
                     ("Joining saves the settings and restarts it.", gfx.DIM)]
        elif n is None:
            lines = [("Waiting for the controller…" if g.connected else "Not connected", gfx.DIM)]
        else:
            mode = {"STA": "Client", "AP": "Hotspot", "OFF": "Off"}.get(n["mode"], n["mode"])
            col = gfx.GREEN if n["state"] in ("connected", "ap") else gfx.YELLOW if n["state"] == "connecting" \
                else gfx.lighten(gfx.RED, 60)
            lines = [(f"{mode}: {n['state']}" + ("  (working…)" if self.waiting else ""), col),
                     (f"Network  {n['ssid'] or '-'}", gfx.TEXT),
                     (f"IP  {n['ip'] or '-'}", gfx.TEXT)]
            if n["mode"] == "STA" and n["state"] == "connected":
                signal_bars(c, r.right - 70, r.y + 40, n["signal"], gfx.GREEN, gfx.darken(gfx.PANEL, 40))
                lines.append((f"Signal  {n['signal']}%", gfx.DIM))
        for i, (t, col) in enumerate(lines):
            gfx.text(c, t, 28 if i == 0 else 24, col, r.x + 20, r.y + 44 + i * 42, w=r.w - 120)

        y = r.bottom + GAP
        bw = (W - 2 * M - 3 * GAP) // 4
        ok = self.can_change()
        restarts = " " + RESTARTS if g.fluidnc else ""
        ui.add("scan", (M, y, bw, BH), "Scan", "refresh", size=22, stack=True,
               enabled=g.connected and not g.job_active and not g.net_unsupported and not self.busy(),
               on_click=self.scan)
        ui.add("other", (M + bw + GAP, y, bw, BH), "Other", "keyboard", size=22, stack=True, enabled=ok,
               on_click=self.other)
        ui.add("ap", (M + 2 * (bw + GAP), y, bw, BH), "Hotspot", "hotspot", size=22, stack=True,
               enabled=ok and not g.net_unsupported,
               on_click=lambda: self.app.confirm("Start the hotspot?", "The controller leaves your network and "
                                                 f"makes its own ({'FluidNC' if g.fluidnc else 'MKS_DLC'}). A WiFi link "
                                                 "from the Pi will drop." + restarts,
                                                 "Hotspot", gfx.ORANGE, lambda: self.set_mode("AP"), icon="hotspot"))
        ui.add("off", (M + 3 * (bw + GAP), y, bw, BH), "Off", "power", gfx.RED, size=22, stack=True,
               enabled=ok and not g.net_unsupported,
               on_click=lambda: self.app.confirm("Turn WiFi off?", "The controller's WiFi turns off until you turn "
                                                 "it back on here." + restarts, "Turn off", gfx.RED,
                                                 lambda: self.set_mode("OFF"), icon="power"))
        y += BH + GAP
        box = pygame.Rect(M, y, W - 2 * M, 1156 - y)
        gfx.inset(c, box, gfx.PANEL)
        area = box.inflate(-8, -8)
        aps = g.aps
        ui.area("aps", area, len(aps) * ROW, lambda: self.off, lambda v: setattr(self, "off", v), self.tap)
        clip = c.get_clip()
        c.set_clip(area)
        cur = n["ssid"] if (n and n["state"] == "connected") else None
        for i, ap in enumerate(aps):
            yy = area.y + i * ROW - self.off
            if yy > area.bottom or yy + ROW < area.y:
                continue
            rr = pygame.Rect(area.x, yy + 2, area.w, ROW - 4)
            is_cur = ap["ssid"] == cur
            if is_cur:
                gfx.bevel(c, rr, gfx.ACCENT, r=10)
            fg = gfx.WHITE if is_cur else (gfx.TEXT if ok else gfx.DIM)
            signal_bars(c, rr.x + 16, rr.y + 20, ap["signal"], gfx.WHITE if is_cur else gfx.GREEN,
                        gfx.darken(gfx.ACCENT if is_cur else gfx.PANEL, 70))
            gfx.text(c, ap["ssid"], 28, fg, rr.x + 70, rr.y, w=rr.w - 140, h=rr.h)
            if ap["locked"]:
                gfx.icon(c, "lock", 32, gfx.WHITE if is_cur else gfx.DIM, rr.right - 40, rr.centery)
            if not is_cur and i < len(aps) - 1:
                c.fill(gfx.darken(gfx.PANEL, 50), (rr.x + 12, rr.bottom + 1, rr.w - 24, 1))
        if not aps:
            t = "Scanning…" if (g.scan_busy or (g.connected and time.monotonic() - self.scan_at < 4)) else \
                ("Tap Scan to look for networks" if g.connected else "")
            gfx.text(c, t, 24, gfx.DIM, area.x, area.y, w=area.w, h=area.h // 2, align="center")
        c.set_clip(clip)
