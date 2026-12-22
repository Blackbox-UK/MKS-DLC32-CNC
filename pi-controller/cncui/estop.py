"""Emergency stop: the full-screen message, and an optional E-stop contact on a Pi GPIO.

The button is wired to the DLC32's J5, which is the ESP32's reset line. While it is pressed the
controller is off and can't say so: grbl.py takes the silence for the stop. A second contact
wired to the Pi (docs/ESTOP.md) tells a pressed button from lost power or a loose cable.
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
            if g.estop_input:
                return "EMERGENCY STOP", gfx.RED, [
                    "The E-stop button is pressed.",
                    "Make the machine safe, then turn the button to release it."]
            if g.estop_input is False:
                return "CONTROLLER STOPPED", gfx.RED, [
                    "The controller has stopped answering, but the E-stop button is not pressed.",
                    "Check the DLC32's power and the cable to the Pi."]
            return "EMERGENCY STOP", gfx.RED, [
                "The controller has stopped answering.",
                "Either the E-stop is pressed, or the DLC32 has lost its power or its cable to the Pi.",
                "Make the machine safe, then release the E-stop."]
        title = "E-STOP RELEASED" if g.estop_seen else "CONTROLLER IS BACK"
        if g.estop_restarted:
            text = ["The controller has restarted and lost its position. X, Y and Z on this screen are wrong now.",
                    "Raise the tool clear, then home or zero X, Y and Z again before you run anything."]
        else:
            text = ["The controller is answering again. Its position may be wrong.",
                    "Check X, Y and Z against the machine before you run anything."]
        return title, gfx.ORANGE, text

    def draw(self, app, c, ui):
        g = app.grbl
        title, color, paras = self.message()
        c.fill(gfx.darken(color, 175))
        pygame.draw.rect(c, color, (0, 0, W, H), 18)
        cx, cy, r = W // 2, 250, 130
        k = r * 0.4142  # octagon
        pts = [(cx - k, cy - r), (cx + k, cy - r), (cx + r, cy - k), (cx + r, cy + k),
               (cx + k, cy + r), (cx - k, cy + r), (cx - r, cy + k), (cx - r, cy - k)]
        pygame.draw.polygon(c, color, pts)
        pygame.draw.polygon(c, gfx.WHITE, pts, 8)
        gfx.text(c, "STOP" if g.estop == "active" else "!", 72 if g.estop == "active" else 130, gfx.WHITE,
                 cx - r, cy - r, w=2 * r, h=2 * r, align="center")
        gfx.text(c, title, 58, gfx.WHITE, 40, 420, w=W - 80, align="center")
        y = 540
        for p in paras:
            for ln in wrap(p, 32, W - 120):
                gfx.text(c, ln, 32, gfx.TEXT, 60, y)
                y += 44
            y += 22
        j = g.job
        if j is not None and not j.active and j.state == j.ABORTED:
            gfx.text(c, f"Job ended: {j.job.name}", 26, gfx.YELLOW, 60, y + 6, w=W - 120)
        if g.estop == "released":
            ui.add("estop_ok", (60, H - 210, W - 120, 140), "OK, I will re-zero", "check", gfx.ORANGE,
                   on_click=g.clear_estop, size=34)
        elif not g.estop_input:
            ui.add("estop_hide", (W // 2 - 130, H - 170, 260, 100), "Hide", "close", gfx.BUTTON,
                   on_click=self.hide, size=30)


class EstopInput:
    """A volt-free contact of the E-stop button between a GPIO and GND, polled from the main loop."""

    STEADY = 2  # equal readings in a row, so a spike from the spindle is not a stop

    def __init__(self, app, pin, contact="nc", device=None):
        if device is None:
            from gpiozero import DigitalInputDevice  # python3-gpiozero

            device = DigitalInputDevice(pin, pull_up=True)
        self.dev = device
        self.grbl = app.grbl
        self.nc = contact.strip().lower() != "no"
        self.last = None
        self.count = 0

    def poll(self):
        closed = bool(self.dev.value)  # pull_up: active = connected to GND
        pressed = (not closed) if self.nc else closed
        self.count = self.count + 1 if pressed == self.last else 1
        self.last = pressed
        if self.count >= self.STEADY:
            self.grbl.set_estop_input(pressed)

    def close(self):
        self.dev.close()


def start_estop(app):
    cfg = app.cfg
    if not cfg.getboolean("estop", "enabled"):
        return None
    try:
        return EstopInput(app, cfg.getint("estop", "pin"), cfg.get("estop", "contact"))
    except Exception as e:  # noqa: BLE001 - no GPIO or pin busy: the link still shows a stop
        app.grbl.set_msg(f"E-stop input not available: {e}", True)
        return None
