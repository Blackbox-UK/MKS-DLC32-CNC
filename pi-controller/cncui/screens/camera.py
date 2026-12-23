"""Camera: live picture from a USB webcam with the readout and job controls under it, and the
address of the stream for a PC or phone."""
import time

import pygame

from .. import gfx
from .. import grbl as G
from ..grbl import PiJob
from ..ui import GAP, M, TOP, W
from . import Screen, fmt

VIEW_H = 522            # 4:3 picture across the full width
XYZ_Y = TOP + VIEW_H + GAP
XYZ_H = 104
CARD_Y = XYZ_Y + XYZ_H + GAP
CARD_H = 172
BTN_Y = CARD_Y + CARD_H + GAP
BTN_H = 1156 - BTN_Y


class CameraScreen(Screen):
    name, title, icon = "camera", "Camera", "camera"

    def __init__(self, app):
        super().__init__(app)
        self.cam = app.camera
        self._scaled = (None, -1, None)   # (surface, seq, size)

    def update(self):
        if self.app.screen is self and self.app.idle is None:
            self.cam.want(1.0)

    def draw(self, c, ui):
        self.draw_view(c, pygame.Rect(M, TOP, W - 2 * M, VIEW_H))
        self.draw_xyz(c)
        # the DRO tab's status / job card, in the same place on both tabs' layouts
        dro = next(s for s in self.app.screens if s.name == "dro")
        dro.draw_card(c, ui, pygame.Rect(M, CARD_Y, W - 2 * M, CARD_H))
        self.draw_buttons(c, ui)

    def draw_view(self, c, r):
        cam = self.cam
        frame = cam.frame
        gfx.inset(c, r, (0, 0, 0), r=10)
        inner = r.inflate(-8, -8)
        if frame is not None and cam.status == "on":
            fw, fh = frame.get_size()
            s = min(inner.w / fw, inner.h / fh)
            size = (int(fw * s), int(fh * s))
            img, seq, sz = self._scaled
            if seq != cam.seq or sz != size:
                img = pygame.transform.scale(frame, size)
                self._scaled = (img, cam.seq, size)
            c.blit(img, (inner.centerx - size[0] // 2, inner.centery - size[1] // 2))
            if cam.clients:
                gfx.text(c, f"{cam.clients} watching", 20, gfx.WHITE, inner.x + 10, inner.y + 6, valign="top")
            return
        st = cam.status
        if st == "none":
            msg, sub = "No camera found", "Plug a USB webcam into the Pi"
        elif st.startswith("error"):
            msg, sub = "Camera problem", st[6:].strip()
        else:
            msg, sub = "Starting the camera…", cam.name
        gfx.icon(c, "camera", 96, gfx.DIM, inner.centerx, inner.centery - 60)
        gfx.text(c, msg, 30, gfx.TEXT, inner.x, inner.centery + 10, w=inner.w, align="center", valign="top")
        gfx.text(c, sub, 22, gfx.DIM, inner.x + 20, inner.centery + 56, w=inner.w - 40, align="center", valign="top")

    def draw_xyz(self, c):
        g = self.grbl
        bw = (W - 2 * M - 2 * GAP) // 3
        for a in range(3):
            r = pygame.Rect(M + a * (bw + GAP), XYZ_Y, bw, XYZ_H)
            gfx.inset(c, r, gfx.PANEL)
            gfx.text(c, "XYZ"[a], 44, gfx.ACCENT, r.x + 12, r.y, h=r.h)
            gfx.text(c, fmt(g.wpos[a]), 44, gfx.TEXT if g.connected else gfx.DIM, r.x + 50, r.y, w=r.w - 62,
                     h=r.h, align="right")

    def draw_buttons(self, c, ui):
        g = self.grbl
        j = g.job
        n = 4
        bw = (W - 2 * M - (n - 1) * GAP) // n
        h = BTN_H - 44
        xs = [M + i * (bw + GAP) for i in range(n)]
        if g.job_active:
            pi = j is not None and j.active
            hold = g.state in (G.ST_HOLD, G.ST_DOOR) or (pi and j.state == PiJob.PAUSED)
            if hold:
                ui.add("c_resume", (xs[0], BTN_Y, bw, h), "Resume", "play", gfx.GREEN, size=24, stack=True,
                       enabled=not (pi and j.state == PiJob.PAUSED),
                       on_click=g.resume_job if pi else lambda: g.realtime(G.RT_RESUME))
            else:
                ui.add("c_pause", (xs[0], BTN_Y, bw, h), "Pause", "pause", gfx.ORANGE, size=24, stack=True,
                       enabled=not (pi and j.copying),
                       on_click=lambda: g.realtime(G.RT_HOLD))
            ui.add("c_stop", (xs[1], BTN_Y, bw, h), "Stop", "stop", gfx.RED, size=24, stack=True,
                   on_click=lambda: self.app.confirm("Stop the job?", "The machine stops, the spindle turns off and "
                                                     "the job ends. It cannot be resumed.", "Stop", gfx.RED,
                                                     g.stop_job, icon="stop"))
            ui.add("c_fminus", (xs[2], BTN_Y, bw, h), "F-", sub=f"{g.ov[0]}%", repeat=True, size=30,
                   on_click=lambda: g.realtime(G.RT_FEED_MINUS10))
            ui.add("c_fplus", (xs[3], BTN_Y, bw, h), "F+", repeat=True, size=30,
                   on_click=lambda: g.realtime(G.RT_FEED_PLUS10))
        else:
            alarm = g.connected and g.state == G.ST_ALARM
            ok = g.connected and g.state in (G.ST_IDLE, G.ST_ALARM)
            ui.add("c_home", (xs[0], BTN_Y, bw, h), "Home", "home", enabled=ok, size=24, stack=True,
                   on_click=lambda: g.send("$H"))
            ui.add("c_unlock", (xs[1], BTN_Y, bw, h), "Unlock", "unlock", gfx.ORANGE if alarm else gfx.BUTTON,
                   enabled=alarm, size=24, stack=True, on_click=lambda: g.send("$X"))
            ui.add("c_jog", (xs[2], BTN_Y, bw, h), "Jog", "move", size=24, stack=True,
                   on_click=lambda: self.app.show_name("jog"))
            ui.add("c_goto0", (xs[3], BTN_Y, bw, h), "Go to 0", "target", enabled=g.can_move, size=24, stack=True,
                   on_click=lambda: self.app.jog_screen().ask_goto_zero())
        srv = self.app.camera_server
        if srv is not None and not srv.error:
            from .setup import pi_ip

            now = time.monotonic()
            if now - getattr(self, "_ip_at", -99) > 10:
                self._ip, self._ip_at = pi_ip(), now
            info = f"Watch from a PC or phone:  http://{self._ip}:{srv.port}"
        elif srv is not None:
            info = srv.error
        else:
            info = "Stream to a PC is off ([camera] stream_port)"
        gfx.text(c, info, 22, gfx.DIM, M, BTN_Y + h, w=W - 2 * M, h=BTN_H - h, align="center")
