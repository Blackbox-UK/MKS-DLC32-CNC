"""Screen saver: a cutter tracing made-up toolpaths. It never shows positions, so it can't be
mistaken for the real machine."""
import math
import random

import pygame

from . import gfx
from .ui import H, W

STEP = 4            # px between points along a path
CUT_SECONDS = 32    # about how long one pattern takes
HOLD_SECONDS = 4
FADE_SECONDS = 1.5
TRAIL = 70          # points that still glow behind the cutter
GROUND = (10, 13, 19)
HOT = (255, 214, 130)
COLOURS = [gfx.ACCENT, (40, 190, 190), gfx.GREEN, (150, 120, 250), gfx.ORANGE]


# ---------------------------------------------------------------- patterns: lists of polylines, radius 1
def _polar(radius, turns=1.0, n=900, start=0.0):
    out = []
    for i in range(n + 1):
        a = start + 2 * math.pi * turns * i / n
        r = radius(a - start)
        out.append((r * math.cos(a), r * math.sin(a)))
    return out


def _circle(r, cx=0.0, cy=0.0):
    return [(x + cx, y + cy) for x, y in _polar(lambda a: r, n=240)]


def gear():
    teeth = random.choice((12, 16, 20))

    def tooth(a):
        return 0.91 + 0.09 * max(-1.0, min(1.0, 2.6 * math.sin(teeth * a)))

    holes = random.choice((5, 6))
    paths = [_circle(r) for r in (0.08, 0.14, 0.20)]
    for i in range(holes):
        a = 2 * math.pi * i / holes
        paths += [_circle(r, 0.5 * math.cos(a), 0.5 * math.sin(a)) for r in (0.07, 0.14)]
    return paths + [_circle(0.74), _polar(tooth, n=1600)]


def rose():
    n, d = random.choice(((5, 2), (7, 3), (5, 3), (7, 4), (8, 5)))
    turns = d if n * d % 2 else 2 * d
    return [_polar(lambda a: math.cos(n * a / d), turns=turns, n=600 * turns), _circle(1.0)]


def spirograph():
    big, small = random.choice(((10, 3), (12, 5), (14, 5), (16, 7), (9, 4)))
    pen = random.uniform(0.7, 1.0) * small
    k = 1.0 / (big - small + pen)
    n = 500 * small
    out = []
    for i in range(n + 1):
        a = 2 * math.pi * small * i / n
        b = (big - small) * a / small
        out.append((k * ((big - small) * math.cos(a) + pen * math.cos(b)),
                    k * ((big - small) * math.sin(a) - pen * math.sin(b))))
    return [out]


def flower_pocket():
    petals = random.choice((5, 6, 8))
    twist = random.choice((-1, 1)) * random.uniform(0.0, 0.5)
    return [_polar(lambda a, s=s: s * (0.82 + 0.18 * math.cos(petals * a)), start=twist * (1 - s))
            for s in (0.1 * i for i in range(1, 11))]


def spiral():
    turns = random.choice((9, 11))
    sides = random.choice((4, 6))
    end = 2 * math.pi * turns

    def edge(a):
        return math.cos(math.pi / sides) / math.cos((a % (2 * math.pi / sides)) - math.pi / sides)

    def radius(a):
        # round in the middle, changing to a polygon at the edge
        t = a / end
        return t * (1 - t + t * edge(a))

    return [_polar(radius, turns=turns, n=500 * turns) + _polar(edge)]


def star():
    points = random.choice((5, 7, 8))
    paths = []
    for i in range(1, 9):
        s = i / 8
        path = []
        for k in range(2 * points + 1):
            r = s if k % 2 == 0 else s * 0.55
            a = math.pi * k / points - math.pi / 2
            path.append((r * math.cos(a), r * math.sin(a)))
        paths.append(path)
    return paths


PATTERNS = [gear, rose, spirograph, flower_pocket, spiral, star]


def resample(path, step=STEP):
    """Points an even distance apart, so the cutter moves at a steady speed."""
    out = [path[0]]
    need = step
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        d = math.hypot(x1 - x0, y1 - y0)
        at = need
        while at <= d:
            out.append((x0 + (x1 - x0) * at / d, y0 + (y1 - y0) * at / d))
            at += step
        need = at - d
    out.append(path[-1])
    return out


class Saver:
    def __init__(self):
        self.base = None
        self.last_pattern = None
        self.colour = None

    def start(self):
        """Begin again with a new pattern."""
        self.base = pygame.Surface((W, H))
        self.last_time = None
        self.sparks = []
        self._next()

    def stop(self):
        self.base = None  # 3.5 MB

    def _next(self):
        make = random.choice([p for p in PATTERNS if p is not self.last_pattern])
        self.last_pattern = make
        self.colour = random.choice([k for k in COLOURS if k != self.colour])
        size = random.randint(270, 315)
        cx = random.randint(size + 30, W - size - 30)
        cy = random.randint(size + 60, H - size - 110)
        # (x, y, cutting): the moves between the paths are lifted
        pts = []
        for path in make():
            path = resample([(cx + size * x, cy + size * y) for x, y in path])
            if pts:
                pts += [(x, y, False) for x, y in resample([pts[-1][:2], path[0]], STEP * 4)]
            pts += [(x, y, i > 0) for i, (x, y) in enumerate(path)]
        self.pts = pts
        self.rate = max(45.0, len(pts) / CUT_SECONDS)  # points a second
        self.pos = 0.0
        self.drawn = 0
        self.done_for = 0.0
        self.hint_x = random.randint(60, W - 300)
        self._ground()

    def _ground(self):
        b = self.base
        b.fill(GROUND)
        for x in range(0, W, 60):
            b.fill((17, 22, 31), (x, 0, 1, H))
        for y in range(20, H, 60):
            b.fill((17, 22, 31), (0, y, W, 1))
        gfx.text(b, "Touch to wake", 22, (74, 84, 102), self.hint_x, H - 60)

    def _line(self, surf, i, colour):
        x0, y0, _ = self.pts[i - 1]
        x1, y1, _ = self.pts[i]
        pygame.draw.line(surf, colour, (x0, y0), (x1, y1), 3)

    def draw(self, c, now):
        dt = 0.0 if self.last_time is None else min(0.2, max(0.0, now - self.last_time))
        self.last_time = now
        last = len(self.pts) - 1
        self.pos = min(last, self.pos + self.rate * dt)
        at = int(self.pos)
        for i in range(self.drawn + 1, at + 1):
            if self.pts[i][2]:
                self._line(self.base, i, self.colour)
        self.drawn = at
        c.blit(self.base, (0, 0))
        if at >= last:
            self.done_for += dt
            fade = self.done_for - HOLD_SECONDS
            if fade > FADE_SECONDS:
                self._next()
                c.blit(self.base, (0, 0))
            elif fade > 0:
                k = int(255 * (1 - fade / FADE_SECONDS))
                c.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
            return
        for i in range(max(1, at - TRAIL), at + 1):  # still hot behind the cutter
            if self.pts[i][2]:
                self._line(c, i, gfx.mix(self.colour, HOT, 255 * (i - at + TRAIL) // TRAIL))
        self._tool(c, at, dt)

    def _tool(self, c, at, dt):
        x, y, cutting = self.pts[at]
        x, y = int(x), int(y)
        c.fill((30, 38, 52), (0, y, W, 1))  # the gantry
        c.fill((30, 38, 52), (x, 0, 1, H))
        if cutting:
            for _ in range(2):
                a = random.uniform(0, 2 * math.pi)
                v = random.uniform(60, 190)
                self.sparks.append([x, y, v * math.cos(a), v * math.sin(a), random.uniform(0.15, 0.45)])
        live = []
        for s in self.sparks:
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            s[4] -= dt
            if s[4] > 0:
                live.append(s)
                c.fill(gfx.mix(GROUND, HOT, int(255 * min(1.0, s[4] / 0.4))), (int(s[0]), int(s[1]), 3, 3))
        self.sparks = live
        r = 13 if cutting else 17  # lifted: nearer to you
        pygame.draw.circle(c, (120, 132, 152), (x, y), r, 3)
        pygame.draw.circle(c, HOT if cutting else (90, 102, 122), (x, y), 5)
