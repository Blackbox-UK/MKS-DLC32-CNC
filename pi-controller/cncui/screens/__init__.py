"""The tabs: as on the TFT43 (DRO, Jog, Files, Tool, Code, Setup, Network), plus Camera when a
USB webcam is set up."""
from .. import gfx


class Screen:
    name = ""
    title = ""
    icon = ""

    def __init__(self, app):
        self.app = app
        self.grbl = app.grbl

    def on_show(self):
        pass

    def update(self):
        """Called every loop, before drawing."""

    def draw(self, c, ui):
        raise NotImplementedError

    def scroll(self, dy):
        pass

    def encoder(self, steps, pressed):
        """Rotary encoder: steps turned (+/-), or a press of its button."""
        if steps:
            self.scroll(steps * 60)

    # helpers
    def card(self, c, rect, title=None, base=gfx.PANEL):
        gfx.inset(c, rect, base, r=14)
        if title:
            gfx.text(c, title, 22, gfx.DIM, rect[0] + 18, rect[1] + 10)


def fmt(v, dec=3):
    s = f"{v:.{dec}f}"
    if s.startswith("-") and float(s) == 0:
        s = s[1:]
    return s


def make_screens(app):
    from .code import CodeScreen
    from .dro import DroScreen
    from .files import FilesScreen
    from .jog import JogScreen
    from .network import NetworkScreen
    from .setup import SetupScreen
    from .tool import ToolScreen

    screens = [DroScreen(app), JogScreen(app), FilesScreen(app), ToolScreen(app), CodeScreen(app)]
    if getattr(app, "camera", None) is not None:
        from .camera import CameraScreen

        screens.append(CameraScreen(app))
    return screens + [SetupScreen(app), NetworkScreen(app)]
