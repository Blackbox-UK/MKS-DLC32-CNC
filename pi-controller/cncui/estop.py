"""Emergency stop: the full-screen page.

The DLC32 stops by itself when the button's NC contact opens, holds the stop, and reports it
(grbl.py: estop, estop_dlc). This page shows it, and resets it once the button is released. It also
comes up when the controller stops answering. Wiring and tests: docs/ESTOP.md.
"""
import pygame

from . import gfx
from .ui import H, W, wrap


class EstopOverlay:
    """Covers the whole screen, on top of any other overlay."""

    def __init__(self, app):
        self.app = app
        self.shown = None     # estop state at the last update
        self.hidden = False   # "Hide" pressed, to reach Setup while there is no reply

    def update(self):
        """Follow the controller. True when the message has just come up or changed."""
        s = self.app.grbl.estop
        if s == self.shown:
            return False
        self.shown = s
        self.hidden = False
        return s is not None

    @property
    def visible(self):
        return self.shown is not None and not self.hidden

    def hide(self):
        self.app.ui.cancel()
        self.hidden = True

    def message(self):
        """(title, colour, paragraphs)"""
        g = self.app.grbl
        if g.estop == "active":
            if g.estop_dlc:
                return "EMERGENCY STOP", gfx.RED, [
                    "The E-stop button is pressed, or its wire is broken. Motion and spindle are stopped.",
                    "The spindle supply still has power: switch it off before you touch the tool.",
                    "When it is safe, turn the button to release it."]
            return "CONTROLLER STOPPED", gfx.RED, [
                "The controller has stopped answering. If anything is still moving, "
                "switch the machine's power off.",
                "Check the DLC32's power and its cable to the Pi."]
        if g.estop_restarted:
            text = ["The controller has restarted and lost its position. X, Y and Z on this screen are wrong now.",
                    "Raise the tool clear, then home or zero X, Y and Z again before you run anything."]
        else:
            text = ["If it was moving when it stopped, X, Y and Z may be wrong now.",
                    "Check them, and home or zero again if needed, before you run anything."]
        if g.estop_dlc:
            return "EMERGENCY STOP", gfx.RED, ["The button is released. The machine stays stopped until you "
                                               "press Reset. Nothing moves when you do."] + text
        return "CONTROLLER IS BACK", gfx.ORANGE, text

    def draw(self, app, c, ui):
        g = app.grbl
        title, color, paras = self.message()
        c.fill(gfx.darken(color, 175))
        pygame.draw.rect(c, color, (0, 0, W, H), 18)
        cx, cy, r = W // 2, 220, 130
        k = r * 0.4142  # octagon
        pts = [(cx - k, cy - r), (cx + k, cy - r), (cx + r, cy - k), (cx + r, cy + k),
               (cx + k, cy + r), (cx - k, cy + r), (cx - r, cy + k), (cx - r, cy - k)]
        pygame.draw.polygon(c, color, pts)
        pygame.draw.polygon(c, gfx.WHITE, pts, 8)
        stop = color == gfx.RED
        gfx.text(c, "STOP" if stop else "!", 72 if stop else 130, gfx.WHITE, cx - r, cy - r, w=2 * r, h=2 * r,
                 align="center")
        gfx.text(c, title, 58, gfx.WHITE, 40, 380, w=W - 80, align="center")
        y = 490
        for p in paras:
            for ln in wrap(p, 32, W - 120):
                gfx.text(c, ln, 32, gfx.TEXT, 60, y)
                y += 44
            y += 22
        j = g.job
        if j is not None and not j.active and j.state == j.ABORTED:
            gfx.text(c, f"Job ended: {j.job.name}", 26, gfx.YELLOW, 60, y + 6, w=W - 120)
        big = (60, H - 220, W - 120, 150)
        if g.estop_dlc:
            out = g.estop == "released"
            busy = g.estop_resetting
            ui.add("estop_reset", big, "Resetting..." if busy else "RESET" if out else "Release the button first",
                   "unlock" if out else None, gfx.GREEN, enabled=out and not busy, on_click=g.clear_estop,
                   label_color=None if out else gfx.TEXT,
                   size=44 if out else 34)
        elif g.estop == "released":
            ui.add("estop_ok", big, "OK, I will re-zero", "check", gfx.ORANGE, on_click=g.clear_estop, size=34)
        else:
            ui.add("estop_hide", (W // 2 - 130, H - 190, 260, 100), "Hide", "close", gfx.BUTTON,
                   on_click=self.hide, size=30)
