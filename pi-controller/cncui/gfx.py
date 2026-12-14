"""Drawing: the TFT43 look (dark steel, shaded buttons, recessed panels), with caching so
a full redraw stays cheap on a Raspberry Pi 3B."""
import os

import pygame

from . import icons

# Palette: the TFT43 firmware's colours (src/gfx.h there)
BG = (18, 22, 30)
BAR = (40, 48, 62)
PANEL = (30, 36, 48)
BUTTON = (62, 74, 96)
TAB = (44, 52, 68)
TEXT = (236, 240, 245)
DIM = (140, 152, 170)
ACCENT = (56, 150, 250)
GREEN = (40, 175, 90)
YELLOW = (240, 190, 40)
ORANGE = (236, 125, 40)
RED = (212, 56, 56)
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
CONSOLE = (12, 15, 20)

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono-Bold.ttf",
    os.path.join(os.path.dirname(__file__), "fonts", "DejaVuSansMono-Bold.ttf"),
]


def mix(a, b, t):
    """t = 0..255: a -> b"""
    return tuple(int(a[i] + (b[i] - a[i]) * t / 255 + 0.5) for i in range(3))


def lighten(c, amount):
    return mix(c, WHITE, amount)


def darken(c, amount):
    return mix(c, BLACK, amount)


# ---------------------------------------------------------------- fonts and text
_fonts = {}
_font_path = None


def font(size):
    global _font_path
    f = _fonts.get(size)
    if f is None:
        if _font_path is None:
            _font_path = next((p for p in FONT_PATHS if os.path.exists(p)), "")
        f = pygame.font.Font(_font_path or None, size)
        _fonts[size] = f
    return f


_text_cache = {}


def render(text, size, color):
    key = (text, size, color)
    s = _text_cache.get(key)
    if s is None:
        if len(_text_cache) > 1500:
            _text_cache.clear()
        s = font(size).render(text, True, color)
        _text_cache[key] = s
    return s


def text_width(text, size):
    return font(size).size(text)[0]


def fit(text, size, width):
    """Shorten text with an ellipsis so it fits in width pixels."""
    if text_width(text, size) <= width:
        return text
    f = font(size)
    while text and f.size(text + "…")[0] > width:
        text = text[:-1]
    return text + "…"


def text(surf, s, size, color, x, y, w=None, h=None, align="left", valign="center"):
    """Draw text. With w/h it is placed inside the box (shortened to fit)."""
    if w is not None:
        s = fit(s, size, w)
    img = render(s, size, color)
    tw, th = img.get_size()
    if w is not None:
        if align == "center":
            x = x + (w - tw) // 2
        elif align == "right":
            x = x + w - tw
    if h is not None:
        if valign == "center":
            y = y + (h - th) // 2
        elif valign == "bottom":
            y = y + h - th
    surf.blit(img, (x, y))
    return tw


# ---------------------------------------------------------------- shapes
_shape_cache = {}


def _cached(key, make):
    s = _shape_cache.get(key)
    if s is None:
        if len(_shape_cache) > 800:
            _shape_cache.clear()
        s = make()
        _shape_cache[key] = s
    return s


def _gradient(w, h, top, bottom):
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    for y in range(h):
        t = 0 if h <= 1 else y * 255 // (h - 1)
        pygame.draw.line(s, mix(top, bottom, t) + (255,), (0, y), (w - 1, y))
    return s


def _round_mask(w, h, r):
    """White, anti-aliased rounded rectangle (alpha = coverage)."""
    ss = 3
    big = pygame.Surface((w * ss, h * ss), pygame.SRCALPHA)
    big.fill((0, 0, 0, 0))
    pygame.draw.rect(big, (255, 255, 255, 255), big.get_rect(), border_radius=r * ss)
    return pygame.transform.smoothscale(big, (w, h))


def _rounded_gradient(w, h, r, top, bottom):
    g = _gradient(w, h, top, bottom)
    if r > 0:
        g.blit(_round_mask(w, h, r), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    return g


def vgradient(surf, rect, top, bottom):
    x, y, w, h = rect
    if w <= 0 or h <= 0:
        return
    surf.blit(_cached(("g", w, h, top, bottom), lambda: _gradient(w, h, top, bottom)), (x, y))


def bevel_face(base, pressed=False):
    top = darken(base, 60) if pressed else lighten(base, 70)
    bottom = lighten(base, 20) if pressed else darken(base, 55)
    return top, bottom


def _make_bevel(w, h, r, base, pressed):
    s = pygame.Surface((w, h + 6), pygame.SRCALPHA)
    s.fill((0, 0, 0, 0))
    # soft drop shadow
    sh = _round_mask(w, h, r)
    sh.fill((0, 0, 0, 120), special_flags=pygame.BLEND_RGBA_MULT)
    small = pygame.transform.smoothscale(sh, (max(1, w // 4), max(1, h // 4)))
    sh = pygame.transform.smoothscale(small, (w, h))
    s.blit(sh, (0, 4))
    # rim: light top edge, dark bottom edge
    rim_top = darken(base, 120) if pressed else lighten(base, 140)
    rim_bottom = darken(base, 130)
    s.blit(_rounded_gradient(w, h, r, rim_top, rim_bottom), (0, 0))
    top, bottom = bevel_face(base, pressed)
    s.blit(_rounded_gradient(w - 4, h - 4, max(0, r - 2), top, bottom), (2, 2))
    # gloss on the upper half
    if not pressed:
        gl = _rounded_gradient(w - 8, max(2, h // 2 - 4), max(0, r - 4), lighten(base, 110), lighten(base, 70))
        gl.fill((255, 255, 255, 40), special_flags=pygame.BLEND_RGBA_MULT)
        s.blit(gl, (4, 4))
    return s


def bevel(surf, rect, base, pressed=False, r=14):
    x, y, w, h = rect
    surf.blit(_cached(("b", w, h, r, base, pressed), lambda: _make_bevel(w, h, r, base, pressed)), (x, y))


def inset_face(base):
    return darken(base, 40), lighten(base, 12)


def _make_inset(w, h, r, base):
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    s.fill((0, 0, 0, 0))
    s.blit(_rounded_gradient(w, h, r, darken(base, 140), lighten(base, 50)), (0, 0))
    t, b = inset_face(base)
    s.blit(_rounded_gradient(w - 4, h - 4, max(0, r - 2), t, b), (2, 2))
    # inner shadow along the top
    sh = _rounded_gradient(w - 4, min(10, h // 3), max(0, r - 2), darken(base, 120), inset_face(base)[0])
    sh.fill((255, 255, 255, 150), special_flags=pygame.BLEND_RGBA_MULT)
    s.blit(sh, (2, 2))
    return s


def inset(surf, rect, base=PANEL, r=14):
    x, y, w, h = rect
    surf.blit(_cached(("i", w, h, r, base), lambda: _make_inset(w, h, r, base)), (x, y))


def icon(surf, name, size, color, cx, cy):
    img = icons.get(name, size, color)
    surf.blit(img, (cx - size // 2, cy - size // 2))


def led(surf, cx, cy, r, color):
    def make():
        d = r * 2 + 4
        s = pygame.Surface((d, d), pygame.SRCALPHA)
        s.fill((0, 0, 0, 0))
        g = _rounded_gradient(r * 2, r * 2, r, lighten(color, 120), darken(color, 60))
        s.blit(g, (2, 2))
        hl = _rounded_gradient(r, r // 2 + 1, r // 4, lighten(color, 200), lighten(color, 120))
        s.blit(hl, (2 + r // 2, 2 + r // 4))
        return s

    img = _cached(("led", r, color), make)
    surf.blit(img, (cx - r - 2, cy - r - 2))
