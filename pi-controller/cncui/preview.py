"""Top (XY) view of a job's toolpath, with the part already cut and the tool position."""
import pygame

from . import gfx

CUT = (70, 160, 250)
RAPID = (90, 100, 120)
DONE = (60, 200, 110)
TOOL = (240, 190, 40)
ORIGIN = (212, 90, 90)


class Preview:
    def __init__(self):
        self._key = None
        self._base = None
        self._done = None
        self._done_upto = 0
        self._xf = None
        self.trail = []  # tool positions, for jobs without a file to draw (SD card jobs)

    def _fit(self, job, w, h):
        b = job.bounds if job and job.bounds else (0, 0, 0, 1, 1, 0)
        xmin, ymin, xmax, ymax = min(b[0], 0), min(b[1], 0), max(b[3], 0), max(b[4], 0)
        pad = 24
        sx = (w - 2 * pad) / max(1e-6, xmax - xmin)
        sy = (h - 2 * pad) / max(1e-6, ymax - ymin)
        s = min(sx, sy)
        ox = pad + ((w - 2 * pad) - (xmax - xmin) * s) / 2 - xmin * s
        oy = h - pad - ((h - 2 * pad) - (ymax - ymin) * s) / 2 + ymin * s
        return s, ox, oy

    def _build(self, job, w, h):
        s, ox, oy = self._fit(job, w, h)
        self._xf = (s, ox, oy)
        base = pygame.Surface((w, h), pygame.SRCALPHA)
        base.fill((0, 0, 0, 0))
        # grid every 10 mm (or 50 mm when zoomed out)
        step = 10 if s * 10 >= 14 else 50
        b = job.bounds
        gx0, gx1 = int((b[0] if b else 0) // step) - 1, int((b[3] if b else 1) // step) + 2
        gy0, gy1 = int((b[1] if b else 0) // step) - 1, int((b[4] if b else 1) // step) + 2
        grid = gfx.darken(gfx.PANEL, 40)
        for gx in range(min(gx0, 0), max(gx1, 1)):
            x = ox + gx * step * s
            if 0 <= x < w:
                pygame.draw.line(base, grid, (x, 0), (x, h))
        for gy in range(min(gy0, 0), max(gy1, 1)):
            y = oy - gy * step * s
            if 0 <= y < h:
                pygame.draw.line(base, grid, (0, y), (w, y))
        # origin
        pygame.draw.line(base, ORIGIN, (ox - 12, oy), (ox + 12, oy), 2)
        pygame.draw.line(base, ORIGIN, (ox, oy - 12), (ox, oy + 12), 2)
        rapid, cut = [], []
        for seg in job.segs:
            p0 = (ox + seg[0] * s, oy - seg[1] * s)
            p1 = (ox + seg[3] * s, oy - seg[4] * s)
            if seg[6] == 0:
                rapid.append((p0, p1))
            elif seg[5] <= 0.001 or seg[2] <= 0.001:
                cut.append((p0, p1))
        for p0, p1 in rapid:
            pygame.draw.line(base, RAPID, p0, p1, 1)
        for p0, p1 in cut:
            pygame.draw.aaline(base, CUT, p0, p1)
        self._base = base
        self._done = pygame.Surface((w, h), pygame.SRCALPHA)
        self._done.fill((0, 0, 0, 0))
        self._done_upto = 0

    def draw(self, surf, rect, job, wpos=None, done_seg=None, title=""):
        rect = pygame.Rect(rect)
        gfx.inset(surf, rect, gfx.CONSOLE, r=14)
        inner = rect.inflate(-8, -8)
        if job is None or not job.segs:
            if title:
                gfx.text(surf, title, 22, gfx.DIM, inner.x, inner.y, w=inner.w, h=inner.h, align="center")
            return
        key = (id(job), inner.w, inner.h)
        if key != self._key:
            self._key = key
            self._build(job, inner.w, inner.h)
        s, ox, oy = self._xf
        if done_seg is not None:
            if done_seg < self._done_upto:
                self._done.fill((0, 0, 0, 0))
                self._done_upto = 0
            for seg in job.segs[self._done_upto:done_seg]:
                if seg[6] != 0:
                    pygame.draw.line(self._done, DONE, (ox + seg[0] * s, oy - seg[1] * s),
                                     (ox + seg[3] * s, oy - seg[4] * s), 3)
            self._done_upto = max(self._done_upto, done_seg)
        surf.blit(self._base, inner.topleft)
        if done_seg is not None:
            surf.blit(self._done, inner.topleft)
        if wpos is not None:
            x = inner.x + ox + wpos[0] * s
            y = inner.y + oy - wpos[1] * s
            if inner.collidepoint(x, y):
                pygame.draw.circle(surf, TOOL, (int(x), int(y)), 9, 3)
                pygame.draw.line(surf, TOOL, (x - 16, y), (x - 6, y), 2)
                pygame.draw.line(surf, TOOL, (x + 6, y), (x + 16, y), 2)
                pygame.draw.line(surf, TOOL, (x, y - 16), (x, y - 6), 2)
                pygame.draw.line(surf, TOOL, (x, y + 6), (x, y + 16), 2)
        if title:
            gfx.text(surf, title, 20, gfx.DIM, inner.x + 10, inner.y + 6, w=inner.w - 20)
        b = job.bounds
        if b:
            gfx.text(surf, f"{b[3] - b[0]:.1f} x {b[4] - b[1]:.1f} mm", 20, gfx.DIM, inner.x + 10,
                     inner.bottom - 30, w=inner.w - 20, align="right")
