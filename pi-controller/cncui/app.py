"""Main loop: display, input, top bar, navigation and screens."""
import collections
import configparser
import glob
import os
import time

import pygame

from . import __version__, gfx
from . import grbl as G
from .link import make_link
from .preview import Preview
from .saver import Saver
from .estop import EstopOverlay
from .ui import BAR_H, H, NAV_H, NAV_Y, UI, W, Confirm, Keyboard, NumPad

DEFAULTS = {
    "link": {"type": "serial", "port": "/dev/serial0", "baud": "115200", "host": "", "telnet_port": "23"},
    "display": {"rotate": "0", "touch_rotate": "", "fullscreen": "yes", "saver_minutes": "10",
                "blank_minutes": "30", "fps": "20", "brightness": "100"},
    "jog": {"steps": "0.1, 1, 10, 50", "feeds": "auto", "z_feed_max": "600",
            "y_follows_bed": "yes"},
    "probe": {"thickness": "0.0", "feed": "80", "distance": "50", "retract": "5"},
    "files": {"dir": "~/gcode", "usb": "/media"},
    "stream": {"rx_buffer": "127", "status_ms": "200", "sd_card": "auto"},
    "encoder": {"enabled": "no", "pin_a": "17", "pin_b": "27", "pin_button": "22"},
    "bridge": {"enabled": "yes", "port": "23"},
    "camera": {"enabled": "auto", "device": "auto", "size": "640x480", "fps": "15", "rotate": "0",
               "stream_port": "8080"},
    "status": {"port": "8081"},
    "web": {"port": "80"},
}


def load_config(path):
    cfg = configparser.ConfigParser()
    cfg.read_dict(DEFAULTS)
    if path and os.path.exists(path):
        cfg.read(path)
    cfg.path = path
    return cfg


def save_config(cfg):
    path = getattr(cfg, "path", None)
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            cfg.write(f)
    except OSError:
        pass


SAVER_BRIGHTNESS = 40  # %, or the set brightness if that is lower


class Backlight:
    """Touch Display 2 backlight through /sys/class/backlight (needs write access, see install.sh)."""

    def __init__(self):
        paths = sorted(glob.glob("/sys/class/backlight/*/brightness"))
        self.path = paths[0] if paths else None
        self.max = 255
        if self.path:
            try:
                with open(os.path.join(os.path.dirname(self.path), "max_brightness")) as f:
                    self.max = int(f.read().strip())
            except (OSError, ValueError):
                pass

    def get_pct(self):
        if not self.path:
            return None
        try:
            with open(self.path) as f:
                return round(int(f.read().strip()) * 100 / max(1, self.max))
        except (OSError, ValueError):
            return None

    def set_pct(self, pct):
        if not self.path:
            return False
        pct = max(5, min(100, pct))
        return self._write(max(1, round(self.max * pct / 100)))

    def off(self):
        """Only the light. Blanking the panel itself would also cut the touch chip's power."""
        return self._write(0)

    def _write(self, value):
        if not self.path:
            return False
        try:
            with open(self.path, "w") as f:
                f.write(str(value))
            return True
        except OSError:
            return False


class App:
    def __init__(self, cfg, link=None, window_scale=None, headless=False, framebuffer=None):
        self.cfg = cfg
        self.framebuffer = framebuffer
        self.fb = None
        self.touch = None
        self.headless = headless
        self.window_scale = window_scale
        self.running = True
        self.overlay = None
        self.estop_overlay = EstopOverlay(self)
        self.ui = UI(self)
        self.preview = Preview()
        self.backlight = Backlight()
        # start at the saved brightness: the backlight may have been left dimmed (or off) by a
        # previous run that was killed while idle
        self.bright = max(10, min(100, cfg.getint("display", "brightness", fallback=100)))
        self.backlight.set_pct(self.bright)
        self.saver = Saver()
        self.idle = None            # None (in use), "saver" or "blank"
        self._watch = None
        self.last_touch = time.monotonic()
        self.loaded = None          # gcode.Job loaded from the Pi's files
        self.loading = None         # path being parsed in the background
        self.cmd_history = []
        self.exit_action = None     # "restart", "shutdown" after the loop ends
        self.grbl = G.Grbl(link or make_link(cfg), rx_buffer=cfg.getint("stream", "rx_buffer"),
                           status_ms=cfg.getint("stream", "status_ms"))
        self.grbl.use_card = cfg.get("stream", "sd_card").lower() != "no"
        self.encoder = None
        self.bridge = None
        self.camera = self.camera_server = None
        self.status_server = None
        self.file_server = None
        self.uploads = collections.deque()   # paths received by the upload page, for check_uploads()
        from .camera import start_camera

        self.camera, self.camera_server = start_camera(self)
        from .screens import make_screens

        self.screens = make_screens(self)
        self.screen = self.screens[0]
        self._init_display()

    # ---------------------------------------------------------------- display
    def _init_display(self):
        self.rotate = self.cfg.getint("display", "rotate") % 360
        # touch_rotate: empty = same as rotate. Set it on its own when the kernel already turns the
        # picture (video=...,rotate=180 in cmdline.txt) but the touch still needs turning.
        tr = self.cfg.get("display", "touch_rotate", fallback="").strip()
        self.touch_rotate = int(tr) % 360 if tr else self.rotate
        if self.headless:
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        pygame.display.init()
        pygame.font.init()
        if self.headless:
            self.screen_surf = pygame.display.set_mode((1, 1))
            self.canvas = pygame.Surface((W, H))
            self.direct = False
            return
        if self.framebuffer:
            from .fbdev import FrameBuffer, Touch

            pygame.display.set_mode((1, 1))  # dummy driver: fonts and surfaces need an initialised display
            self.fb = FrameBuffer(self.framebuffer)
            self.fb.unblank()
            self.screen_surf = self.fb.make_surface()
            self.direct = self.rotate == 0 and (self.fb.w, self.fb.h) == (W, H)
            self.canvas = self.screen_surf if self.direct else pygame.Surface((W, H))
            self._touch_class = Touch
            self._next_touch_try = 0.0
            self._open_touch()
            return
        pygame.mouse.set_visible(self.window_scale is not None)
        if self.window_scale:
            size = (int(W * self.window_scale), int(H * self.window_scale))
            if self.rotate in (90, 270):
                size = size[::-1]
            self.screen_surf = pygame.display.set_mode(size)
            pygame.display.set_caption("CNC controller")
        else:
            flags = pygame.FULLSCREEN if self.cfg.getboolean("display", "fullscreen") else 0
            self.screen_surf = pygame.display.set_mode((0, 0), flags)
        sw, sh = self.screen_surf.get_size()
        # draw straight into the display surface when no rotation or scaling is needed
        self.direct = self.rotate == 0 and (sw, sh) == (W, H)
        self.canvas = self.screen_surf if self.direct else pygame.Surface((W, H))

    def _open_touch(self):
        """Open the touchscreen. At boot the app can start before the touch driver has made its
        /dev/input device, so the run loop keeps calling this every 2 s until it is found."""
        now = time.monotonic()
        if now < self._next_touch_try:
            return
        self._next_touch_try = now + 2.0
        try:
            self.touch = self._touch_class(self.cfg.get("display", "touch", fallback="") or None)
            print("touch:", self.touch.path, flush=True)
        except (OSError, RuntimeError) as e:
            if not getattr(self, "_touch_err_shown", False):
                print("touch:", e, "(will keep looking)", flush=True)
                self._touch_err_shown = True

    def present(self):
        if self.headless:
            return
        if not self.direct:
            img = self.canvas
            if self.rotate:
                img = pygame.transform.rotate(img, -self.rotate)
            if img.get_size() != self.screen_surf.get_size():
                sw, sh = self.screen_surf.get_size()
                iw, ih = img.get_size()
                s = min(sw / iw, sh / ih)
                img = pygame.transform.smoothscale(img, (int(iw * s), int(ih * s)))
                self.screen_surf.fill((0, 0, 0))
                self.screen_surf.blit(img, ((sw - img.get_width()) // 2, (sh - img.get_height()) // 2))
            else:
                self.screen_surf.blit(img, (0, 0))
        if self.fb is not None:
            self.fb.show(self.screen_surf)
        else:
            pygame.display.flip()

    def to_canvas(self, fx, fy, r=None):
        """Touch position as fractions 0..1 -> canvas pixels (undoing rotation and scaling)."""
        if r is None:
            r = self.touch_rotate
        if r == 90:
            fx, fy = fy, 1 - fx
        elif r == 180:
            fx, fy = 1 - fx, 1 - fy
        elif r == 270:
            fx, fy = 1 - fy, fx
        return int(fx * W), int(fy * H)

    def _mouse_to_canvas(self, pos):
        sw, sh = self.screen_surf.get_size()
        cw, ch = (H, W) if self.rotate in (90, 270) else (W, H)
        s = min(sw / cw, sh / ch)
        ox, oy = (sw - cw * s) / 2, (sh - ch * s) / 2
        fx = (pos[0] - ox) / (cw * s)
        fy = (pos[1] - oy) / (ch * s)
        return self.to_canvas(fx, fy, self.rotate)

    # ---------------------------------------------------------------- overlays and helpers
    def show(self, screen):
        self.ui.cancel()
        self.screen = screen
        screen.on_show()

    def show_name(self, name):
        for s in self.screens:
            if s.name == name:
                self.show(s)

    def jog_screen(self):
        return next(s for s in self.screens if s.name == "jog")

    def confirm(self, title, text, ok_label, color, on_ok, icon="check"):
        self.ui.cancel()
        self.overlay = Confirm(title, text, ok_label, color, on_ok, icon)

    def keyboard(self, title, initial, on_done, mode="text", ok_label="OK"):
        self.ui.cancel()
        self.overlay = Keyboard(title, initial, on_done, mode, self.cmd_history if mode == "gcode" else None, ok_label)

    def numpad(self, title, initial, on_done, hint="", allow_negative=True):
        self.ui.cancel()
        self.overlay = NumPad(title, initial, on_done, hint, allow_negative)

    def close_overlay(self):
        self.ui.cancel()
        self.overlay = None

    def click(self):
        pass  # no buzzer on the Pi display; hook for a GPIO buzzer later

    def send_user_command(self, line):
        line = line.strip()
        if not line:
            return
        if not self.cmd_history or self.cmd_history[-1] != line:
            self.cmd_history.append(line)
            del self.cmd_history[:-30]
        if line in ("?", "!", "~"):
            self.grbl.realtime(line.encode())
        else:
            self.grbl.send(line)

    # ---------------------------------------------------------------- drawing
    def draw(self):
        c = self.canvas
        if self.estop_overlay.update():
            self.close_overlay()  # e.g. a "Run?" question from before the stop
        c.fill(gfx.BG)
        self.ui.begin()
        self.screen.draw(c, self.ui)
        self._draw_bar(c)
        self._draw_nav(c)
        self.ui.draw_buttons(c)
        overlay = self.estop_overlay if self.estop_overlay.visible else self.overlay
        if overlay is not None:
            if self._dim_layer is None:
                self._dim_layer = pygame.Surface((W, H), pygame.SRCALPHA)
                self._dim_layer.fill((0, 0, 0, 170))
            c.blit(self._dim_layer, (0, 0))
            self.ui.begin()
            overlay.draw(self, c, self.ui)
            self.ui.draw_buttons(c)

    _dim_layer = None

    def state_colors(self):
        g = self.grbl
        if not g.connected:
            return gfx.BUTTON, gfx.DIM
        return {
            G.ST_IDLE: (gfx.GREEN, gfx.BLACK), G.ST_RUN: (gfx.ACCENT, gfx.BLACK), G.ST_JOG: (gfx.ACCENT, gfx.BLACK),
            G.ST_HOME: (gfx.ACCENT, gfx.BLACK), G.ST_HOLD: (gfx.YELLOW, gfx.BLACK), G.ST_DOOR: (gfx.YELLOW, gfx.BLACK),
            G.ST_ALARM: (gfx.RED, gfx.WHITE), G.ST_CHECK: (gfx.ORANGE, gfx.BLACK), G.ST_SLEEP: (gfx.ORANGE, gfx.BLACK),
        }.get(g.state, (gfx.BUTTON, gfx.DIM))

    def _draw_bar(self, c):
        g = self.grbl
        gfx.vgradient(c, (0, 0, W, BAR_H), gfx.lighten(gfx.BAR, 30), gfx.darken(gfx.BAR, 40))
        c.fill(gfx.darken(gfx.BAR, 120), (0, BAR_H, W, 2))
        bg, fg = self.state_colors()
        pill = pygame.Rect(12, 12, 196, BAR_H - 26)
        gfx.bevel(c, pill, bg, r=12)
        st = g.state_text if g.connected else ("No link" if not g.link_open else "No reply")
        gfx.text(c, st, 28, fg, pill.x, pill.y, w=pill.w, h=pill.h, align="center")
        # message: errors stay 20 s, others 6 s; then the controller version
        age = time.monotonic() - g.msg_time
        if g.msg and age < (20 if g.msg_err else 6):
            m, col = g.msg, (gfx.lighten(gfx.RED, 80) if g.msg_err else gfx.DIM)
        elif g.state == G.ST_ALARM and g.connected:
            m, col = "Alarm: unlock or home", gfx.lighten(gfx.RED, 80)
        else:
            m, col = (g.version or ("Waiting for the controller" if g.link_open else "Opening the link")), gfx.DIM
        right = 118 if g.remote is None else 170
        from .ui import wrap

        lines = wrap(m, 22, W - 228 - right)
        if len(lines) == 1:
            gfx.text(c, lines[0], 22, col, 224, 0, w=W - 228 - right, h=BAR_H)
        else:
            gfx.text(c, lines[0], 22, col, 224, 8, w=W - 228 - right)
            gfx.text(c, " ".join(lines[1:]), 22, col, 224, 38, w=W - 228 - right)
        gfx.text(c, self.grbl.link.name + (" + PC" if g.remote is not None else ""), 22, gfx.DIM, W - right, 0, w=right - 52, h=BAR_H, align="right")
        gfx.led(c, W - 28, BAR_H // 2, 12, gfx.GREEN if g.connected else gfx.YELLOW if g.link_open else gfx.RED)

    def _draw_nav(self, c):
        n = len(self.screens)
        for i, s in enumerate(self.screens):
            x0 = i * W // n
            x1 = (i + 1) * W // n
            self.ui.add("nav_" + s.name, (x0, NAV_Y, x1 - x0, NAV_H), s.title, s.icon,
                        style="tab_active" if s is self.screen else "tab", size=20,
                        on_click=lambda s=s: self.show(s))

    # ---------------------------------------------------------------- loop
    def handle_event(self, e):
        t = e.type
        if t == pygame.QUIT:
            self.running = False
            return
        if t in (pygame.FINGERDOWN, pygame.FINGERUP, pygame.FINGERMOTION):
            x, y = self.to_canvas(e.x, e.y)
            self._touch(t, x, y)
        elif t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            if getattr(e, "touch", False):
                return  # synthesized from touch: already handled as a finger event
            if t == pygame.MOUSEMOTION and not e.buttons[0]:
                return
            if t != pygame.MOUSEMOTION and e.button != 1:
                if t == pygame.MOUSEBUTTONDOWN and e.button in (4, 5):
                    self.screen.scroll(-80 if e.button == 4 else 80)
                return
            x, y = self._mouse_to_canvas(e.pos)
            self._touch({pygame.MOUSEBUTTONDOWN: pygame.FINGERDOWN, pygame.MOUSEBUTTONUP: pygame.FINGERUP,
                         pygame.MOUSEMOTION: pygame.FINGERMOTION}[t], x, y)
        elif t == pygame.MOUSEWHEEL:
            self.screen.scroll(-e.y * 80)
        elif t == pygame.KEYDOWN and e.key == pygame.K_ESCAPE and self.window_scale:
            self.running = False

    _ignore_until_up = False

    def _touch(self, t, x, y):
        if self.idle:
            # first touch only wakes the screen
            self.wake()
            self._ignore_until_up = True
            return
        self.last_touch = time.monotonic()
        if self._ignore_until_up:
            if t == pygame.FINGERUP:
                self._ignore_until_up = False
            return
        if t == pygame.FINGERDOWN:
            self.ui.touch_down(x, y)
        elif t == pygame.FINGERMOTION:
            self.ui.touch_move(x, y)
        else:
            self.ui.touch_up(x, y)

    def wake(self):
        """Someone or something needs the screen: show it, and start the idle time again."""
        self.last_touch = time.monotonic()
        if self.idle:
            self.idle = None
            self.saver.stop()
            self.backlight.set_pct(self.bright)

    def check_uploads(self):
        """Files that arrived through the upload page: show them, and read a replaced one again."""
        while self.uploads:
            path = self.uploads.popleft()
            next(s for s in self.screens if s.name == "files").file_arrived(path)
            self.grbl.set_msg("Received " + os.path.basename(path))

    def _check_idle(self):
        """Screen saver, then a blank screen, when nobody uses it and nothing is running."""
        g = self.grbl
        stopped = g.estop is not None or (g.connected and g.state == G.ST_ALARM)
        running = not stopped and (g.job_active or g.spindle_on or g.state in (G.ST_JOG, G.ST_HOME, G.ST_DOOR) or
                                   (g.remote is not None and g.remote.streaming))
        # a stop, an alarm, or the controller coming or going: always show it
        watch = (g.connected, g.estop, stopped)
        if running or watch != self._watch:
            self._watch = watch
            self.wake()
            return
        saver, blank = (self.cfg.getfloat("display", k) * 60 for k in ("saver_minutes", "blank_minutes"))
        t = time.monotonic() - self.last_touch
        if 0 < blank < t:
            if self.idle != "blank":
                self.idle = "blank"
                self.saver.stop()
                self.canvas.fill((0, 0, 0))
                self.present()
                self.backlight.off()
        elif 0 < saver < t and not stopped:  # a stop or alarm stays readable until the screen goes blank
            if self.idle != "saver":
                self.idle = "saver"
                self.saver.start()
                self.backlight.set_pct(min(self.bright, SAVER_BRIGHTNESS))

    def run(self):
        self.grbl.start()
        from .bridge import start_bridge

        self.bridge = start_bridge(self)
        from .status import start_status

        self.status_server = start_status(self)
        from .webfiles import start_files

        self.file_server = start_files(self)
        if self.cfg.getboolean("encoder", "enabled"):
            from .encoder import start_encoder

            self.encoder = start_encoder(self)
        clock = pygame.time.Clock()
        fps = self.cfg.getint("display", "fps")
        last_seq = -1
        last_cam = -1
        last_draw = 0.0
        dirty = True
        try:
            while self.running:
                for e in pygame.event.get():
                    self.handle_event(e)
                    dirty = True
                if self.fb is not None and (self.touch is None or self.touch.dead):
                    if self.touch is not None:
                        print("touch: device lost, looking again", flush=True)
                        self.touch.close()
                        self.touch = None
                    self._open_touch()
                if self.touch is not None:
                    from .fbdev import DOWN, MOVE

                    for kind, fx, fy in self.touch.events():
                        x, y = self.to_canvas(fx, fy)
                        t = pygame.FINGERDOWN if kind == DOWN else pygame.FINGERMOTION if kind == MOVE \
                            else pygame.FINGERUP
                        self._touch(t, x, y)
                        dirty = True
                if self.ui.tick():
                    dirty = True
                if self.grbl.seq != last_seq:
                    last_seq = self.grbl.seq
                    dirty = True
                if self.encoder is not None:
                    steps, pressed = self.encoder.poll()
                    if steps or pressed:
                        if self.idle is None:  # like a touch, the first turn only wakes the screen
                            self.screen.encoder(steps, pressed)
                        self.wake()
                        dirty = True
                self.check_uploads()
                self.screen.update()
                if self.camera is not None and self.screen.name == "camera" and self.camera.seq != last_cam:
                    last_cam = self.camera.seq
                    dirty = True
                now = time.monotonic()
                if now - last_draw > 1.0:
                    dirty = True  # clocks, message timeouts
                was_idle = self.idle
                self._check_idle()
                if was_idle and not self.idle:
                    dirty = True
                if self.idle == "saver":
                    self.saver.draw(self.canvas, now)
                    self.present()
                elif self.idle is None and dirty:
                    self.draw()
                    self.present()
                    last_draw = now
                    dirty = False
                clock.tick(fps)
        finally:
            self.ui.cancel()
            if self.bridge:
                self.bridge.close()
            if self.camera_server:
                self.camera_server.close()
            if self.status_server:
                self.status_server.close()
            if self.file_server:
                self.file_server.close()
            if self.camera:
                self.camera.close()
            self.grbl.shutdown()
            if self.encoder:
                self.encoder.close()
            self.wake()
            if self.touch is not None:
                self.touch.close()
            if self.fb is not None:
                self.screen_surf.fill((0, 0, 0))
                self.fb.show(self.screen_surf)
            pygame.quit()
        return self.exit_action

    def screenshot(self, path):
        self.draw()
        pygame.image.save(self.canvas, path)


__all__ = ["App", "load_config", "save_config", "__version__"]
