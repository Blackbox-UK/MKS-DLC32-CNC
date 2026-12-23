"""Jog: X/Y/Z by step or hold-to-jog, speeds, homing, zero, go to zero, probe Z, unlock."""
import math

import pygame

from .. import gfx
from .. import grbl as G
from ..ui import GAP, M, TOP, W
from . import Screen, fmt

PAD = 160
DRO_H = 112
PAD_Y = TOP + DRO_H + GAP
X0 = 16
ZX = X0 + 3 * (PAD + GAP) + 12
ROW_Y = PAD_Y + 3 * (PAD + GAP) + 4
ROW_H = 92


class JogScreen(Screen):
    name, title, icon = "jog", "Jog", "move"

    def __init__(self, app):
        super().__init__(app)
        cfg = app.cfg
        self.steps = [float(s) for s in cfg.get("jog", "steps").split(",") if s.strip()]
        self.feeds = [int(float(s)) for s in cfg.get("jog", "feeds").split(",") if s.strip()]
        self.z_feed_max = cfg.getfloat("jog", "z_feed_max")
        # the bed moves in Y, not the tool: down = bed towards the operator = Y+
        self.y_up = -1 if cfg.getboolean("jog", "y_follows_bed") else 1
        self.step_i = min(1, len(self.steps) - 1)
        self.feed_i = min(1, len(self.feeds) - 1)
        self.hold_mode = False  # jog while the arrow is held
        self.enc_axis = 0
        self.jogging = False

    # ---------------------------------------------------------------- commands
    def feed_for(self, axis):
        f = self.feeds[self.feed_i]
        return min(f, self.z_feed_max) if axis == 2 else f

    def jog_step(self, axis, sign, step=None):
        d = (step or self.steps[self.step_i]) * sign
        self.grbl.send(f"$J=G91 G21 {'XYZ'[axis]}{fmt(d, 3)} F{self.feed_for(axis)}")

    def hold_distance(self, axis, sign):
        """How far a hold-to-jog may go: to the soft limit if known, else the axis travel."""
        g = self.grbl
        travel = g.setting_float(130 + axis, 0.0) or 300.0
        if g.settings.get("20", "0") == "1":
            neg_home = (int(g.setting_float(23, 0)) >> axis) & 1
            lo, hi = (0.0, travel) if neg_home else (-travel, 0.0)
            m = g.mpos[axis]
            room = (hi - m) if sign > 0 else (m - lo)
            return max(0.0, room - 0.2)
        return travel

    def hold_start(self, axis, sign):
        d = self.hold_distance(axis, sign)
        if d < 0.01:
            self.grbl.set_msg("At the soft limit", True)
            return
        self.jogging = True
        self.grbl.send(f"$J=G91 G21 {'XYZ'[axis]}{fmt(d * sign, 3)} F{self.feed_for(axis)}")

    def hold_end(self):
        if self.jogging:
            self.jogging = False
            self.grbl.jog_cancel()

    def arrow(self, ui, key, rect, icon, axis, sign, enabled):
        if self.hold_mode:
            ui.add(key, rect, "", icon, enabled=enabled, on_press=lambda: self.hold_start(axis, sign),
                   on_release=self.hold_end, icon_size=64)
        else:
            ui.add(key, rect, "", icon, enabled=enabled, on_click=lambda: self.jog_step(axis, sign), icon_size=64)

    def ask_goto_zero(self):
        g = self.grbl
        self.app.confirm("Go to XY zero?", "Lifts Z to 5 mm above work zero, then moves to X0 Y0.", "Go",
                         gfx.GREEN, lambda: (g.send("G90 G0 Z5"), g.send("G90 G0 X0 Y0")), icon="target")

    def ask_probe(self):
        cfg = self.app.cfg
        t = cfg.getfloat("probe", "thickness")
        f = cfg.getfloat("probe", "feed")
        dist = cfg.getfloat("probe", "distance")
        up = cfg.getfloat("probe", "retract")
        g = self.grbl
        note = ""
        if g.settings.get("20", "0") == "1":
            # the controller refuses a probe move that could pass the soft limit, even if the plate is nearer
            room = self.hold_distance(2, -1)
            if room < 1.0:
                g.set_msg("No Z travel left to probe", True)
                return
            if room < dist:
                dist = math.floor(room * 10) / 10
                note = " (all the Z travel left)"

        def run():
            g.send(f"G38.2 G91 Z-{fmt(dist, 2)} F{fmt(f, 0)}")
            g.send(f"G10 L20 P0 Z{fmt(t, 3)}")
            g.send(f"G91 G0 Z{fmt(up, 2)}")
            g.send("G90")

        self.app.confirm("Probe Z?", f"Plate under the tool and clip attached. Probes down up to {dist:g} mm{note} "
                         f"at {f:g} mm/min, sets Z = {t:g} mm (plate thickness) at contact, then lifts {up:g} mm.",
                         "Probe", gfx.GREEN, run, icon="probe")

    # ---------------------------------------------------------------- drawing
    def draw(self, c, ui):
        g = self.grbl
        mv = g.can_move
        r = pygame.Rect(M, TOP, W - 2 * M, DRO_H)
        gfx.inset(c, r, gfx.PANEL)
        cw = r.w // 3
        for a in range(3):
            x = r.x + a * cw
            sel = self.app.encoder is not None and a == self.enc_axis
            gfx.text(c, "XYZ"[a], 40, gfx.YELLOW if sel else gfx.ACCENT, x + 18, r.y, h=r.h)
            gfx.text(c, fmt(g.wpos[a]), 40, gfx.TEXT if g.connected else gfx.DIM, x + 50, r.y, w=cw - 64, h=r.h,
                     align="right")
        P, S = PAD, PAD + GAP
        y0 = PAD_Y
        self.arrow(ui, "y_up", (X0 + S, y0, P, P), "up", 1, self.y_up, mv)
        self.arrow(ui, "xm", (X0, y0 + S, P, P), "left", 0, -1, mv)
        self.arrow(ui, "xp", (X0 + 2 * S, y0 + S, P, P), "right", 0, 1, mv)
        self.arrow(ui, "y_down", (X0 + S, y0 + 2 * S, P, P), "down", 1, -self.y_up, mv)
        ui.add("jstop", (X0 + S, y0 + S, P, P), "", "stop", gfx.RED, enabled=g.state == G.ST_JOG,
               on_click=g.jog_cancel, icon_size=60)
        ui.add("zero_xy", (X0, y0, P, P), "XY", "zero", enabled=mv, size=28, stack=True,
               on_click=lambda: g.send("G10 L20 P0 X0 Y0"))
        ui.add("goto0", (X0 + 2 * S, y0, P, P), "Go 0", "target", enabled=mv, size=28, stack=True,
               on_click=self.ask_goto_zero)
        ui.add("probe", (X0, y0 + 2 * S, P, P), "Probe", "probe", enabled=mv, size=28, stack=True,
               on_click=self.ask_probe)
        alarm = g.connected and g.state == G.ST_ALARM
        ui.add("unlock", (X0 + 2 * S, y0 + 2 * S, P, P), "Unlock", "unlock", gfx.ORANGE if alarm else gfx.BUTTON,
               enabled=alarm, size=28, stack=True, on_click=lambda: g.send("$X"))
        self.arrow(ui, "zp", (ZX, y0, P, P), "up", 2, 1, mv)
        ui.add("zero_z", (ZX, y0 + S, P, P), "Z", "zero", enabled=mv, size=28, stack=True,
               on_click=lambda: g.send("G10 L20 P0 Z0"))
        self.arrow(ui, "zm", (ZX, y0 + 2 * S, P, P), "down", 2, -1, mv)
        gfx.text(c, "Z", 22, gfx.DIM, ZX, y0 - 2, w=P, align="center", valign="bottom")

        # steps (+ hold mode), speeds, homing
        y = ROW_Y
        n = len(self.steps) + 1
        bw = (W - 2 * M - (n - 1) * GAP) // n
        for i, s in enumerate(self.steps):
            ui.add(f"step{i}", (M + i * (bw + GAP), y, bw, ROW_H), f"{s:g}", sub="mm",
                   selected=(i == self.step_i and not self.hold_mode), size=34,
                   on_click=lambda i=i: self._set_step(i))
        ui.add("hold", (M + (n - 1) * (bw + GAP), y, bw, ROW_H), "Hold", sub="to jog", selected=self.hold_mode,
               size=30, on_click=self._set_hold)
        y += ROW_H + GAP
        n = len(self.feeds)
        bw = (W - 2 * M - (n - 1) * GAP) // n
        for i, f in enumerate(self.feeds):
            ui.add(f"feed{i}", (M + i * (bw + GAP), y, bw, ROW_H), str(f), sub="mm/min", selected=i == self.feed_i,
                   size=34, on_click=lambda i=i: setattr(self, "feed_i", i))
        y += ROW_H + GAP
        ok = g.connected and g.state in (G.ST_IDLE, G.ST_ALARM)
        bw = (W - 2 * M - 3 * GAP) // 4
        for i, (lab, cmd) in enumerate((("All", "$H"), ("X", "$HX"), ("Y", "$HY"), ("Z", "$HZ"))):
            ui.add(f"home{i}", (M + i * (bw + GAP), y, bw, ROW_H), lab, "home", enabled=ok, size=26,
                   on_click=lambda cmd=cmd: g.send(cmd))
        y += ROW_H + GAP
        info = pygame.Rect(M, y, W - 2 * M, 1156 - y)
        gfx.inset(c, info, gfx.PANEL)
        if self.hold_mode:
            t = f"Hold an arrow to jog at {self.feeds[self.feed_i]} mm/min; let go to stop."
        else:
            t = f"Each tap moves {self.steps[self.step_i]:g} mm at {self.feeds[self.feed_i]} mm/min."
        gfx.text(c, t, 22, gfx.DIM, info.x + 18, info.y, w=info.w - 36, h=info.h)

    def _set_step(self, i):
        self.step_i = i
        self.hold_mode = False

    def _set_hold(self):
        self.hold_mode = not self.hold_mode

    def encoder(self, steps, pressed):
        if pressed:
            self.enc_axis = (self.enc_axis + 1) % 3
            return
        if steps and self.grbl.can_move:
            step = min(self.steps[self.step_i], 1.0)
            self.jog_step(self.enc_axis, 1 if steps > 0 else -1, step * abs(steps))
