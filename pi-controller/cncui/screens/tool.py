"""Tool: spindle on/off and speed, coolant, feed / spindle / rapid overrides."""
import pygame

from .. import gfx
from .. import grbl as G
from ..ui import GAP, M, TOP, W
from . import Screen

BH = 92


class ToolScreen(Screen):
    name, title, icon = "tool", "Tool", "spindle"

    def on_show(self):
        g = self.grbl
        if not g.settings and g.can_move:
            g.send("$$", quiet=True)

    def spindle(self, rpm):
        g = self.grbl
        mx = g.spindle_max or 12000.0
        rpm = max(0.0, min(mx, rpm))
        g.send(f"M3 S{rpm:.0f}")

    def draw(self, c, ui):
        g = self.grbl
        idle = g.can_move
        mx = g.spindle_max or 0.0
        # spindle
        r = pygame.Rect(M, TOP, W - 2 * M, 2 * BH + 3 * GAP + 120)
        self.card(c, r, "Spindle")
        state = (f"{g.spindle:.0f} rpm" if g.spindle_on else "Off") if g.connected else "--"
        gfx.text(c, state, 56, gfx.TEXT if g.spindle_on else gfx.DIM, r.x + 20, r.y + 36, w=r.w // 2, h=72)
        gfx.text(c, f"max {mx:.0f} rpm ($30)" if mx else "max rpm not read yet", 22, gfx.DIM, r.x + r.w // 2,
                 r.y + 36, w=r.w // 2 - 20, h=72, align="right")
        y = r.y + 120
        bw = (r.w - 32 - GAP) // 2
        ui.add("sp_off", (r.x + 16, y, bw, BH), "Off", "power", gfx.RED, enabled=idle, size=30,
               on_click=lambda: g.send("M5"))
        ui.add("sp_set", (r.x + 16 + bw + GAP, y, bw, BH), "Set rpm", "keyboard", enabled=idle, size=28,
               on_click=lambda: self.app.numpad("Spindle speed (rpm)", f"{(g.spindle or mx / 2):.0f}", self.spindle,
                                                hint=f"Starts the spindle clockwise (M3). Max {mx:.0f} rpm.",
                                                allow_negative=False))
        y += BH + GAP
        bw4 = (r.w - 32 - 3 * GAP) // 4
        for i, pct in enumerate((25, 50, 75, 100)):
            ui.add(f"sp_{pct}", (r.x + 16 + i * (bw4 + GAP), y, bw4, BH), f"{pct}%",
                   sub=f"{mx * pct / 100:.0f}" if mx else "", enabled=idle and mx > 0, size=30,
                   on_click=lambda pct=pct: self.spindle(mx * pct / 100))

        # coolant
        r2 = pygame.Rect(M, r.bottom + GAP, W - 2 * M, BH + 64)
        self.card(c, r2, "Coolant")
        ok = g.connected
        y = r2.y + 48
        bw = (r2.w - 32 - GAP) // 2
        ui.add("flood", (r2.x + 16, y, bw, BH), "Flood " + ("on" if g.flood else "off"), "coolant",
               selected=g.flood, enabled=ok, size=26,
               on_click=lambda: g.realtime(G.RT_FLOOD_TOGGLE) if g.job_active else g.send("M9" if g.flood else "M8"))
        ui.add("mist", (r2.x + 16 + bw + GAP, y, bw, BH), "Mist " + ("on" if g.mist else "off"), "coolant",
               selected=g.mist, enabled=ok, size=26,
               on_click=lambda: g.realtime(G.RT_MIST_TOGGLE) if g.job_active else g.send("M9" if g.mist else "M7"))

        # overrides
        r3 = pygame.Rect(M, r2.bottom + GAP, W - 2 * M, 1156 - r2.bottom - GAP)
        self.card(c, r3, "Overrides")
        rows = [
            ("Feed", g.ov[0], [("-10", G.RT_FEED_MINUS10), ("100%", G.RT_FEED_100), ("+10", G.RT_FEED_PLUS10)]),
            ("Spindle", g.ov[2], [("-10", G.RT_SPIN_MINUS10), ("100%", G.RT_SPIN_100), ("+10", G.RT_SPIN_PLUS10)]),
            ("Rapid", g.ov[1], [("25%", G.RT_RAPID_25), ("50%", G.RT_RAPID_50), ("100%", G.RT_RAPID_100)]),
        ]
        y = r3.y + 48
        rh = min(BH, (r3.bottom - y - 16 - 2 * GAP) // 3)
        lw = 200
        bw = (r3.w - 32 - lw - 2 * GAP) // 3
        for ri, (name, val, btns) in enumerate(rows):
            gfx.text(c, name, 26, gfx.TEXT, r3.x + 20, y, h=rh // 2 + 6)
            gfx.text(c, f"{val}%", 34, gfx.ACCENT if val != 100 else gfx.DIM, r3.x + 20, y + rh // 2 - 6,
                     h=rh // 2 + 6)
            for bi, (lab, byte) in enumerate(btns):
                ui.add(f"ov{ri}{bi}", (r3.x + 16 + lw + bi * (bw + GAP), y, bw, rh), lab, size=30, enabled=ok,
                       repeat=lab.startswith(("+", "-")), on_click=lambda byte=byte: g.realtime(byte))
            y += rh + GAP
