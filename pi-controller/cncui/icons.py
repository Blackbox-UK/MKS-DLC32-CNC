"""Line icons, the same set and shapes as the TFT43 firmware (tools/gen_icons.py there),
drawn with pygame at 8x size and scaled down so they are smooth at any size.

All shapes are given on a 24 x 24 grid.
"""
import math

import pygame

K = 8
W = 2.4  # stroke width in grid units
WHITE = (255, 255, 255, 255)
CLEAR = (0, 0, 0, 0)


def _p(x, y):
    return (x * K, y * K)


def line(s, pts, w=W, color=WHITE):
    r = w * K / 2
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        dx, dy = x1 - x0, y1 - y0
        d = math.hypot(dx, dy) or 1
        nx, ny = -dy / d * w / 2, dx / d * w / 2
        pygame.draw.polygon(s, color, [_p(x0 + nx, y0 + ny), _p(x1 + nx, y1 + ny), _p(x1 - nx, y1 - ny),
                                       _p(x0 - nx, y0 - ny)])
    for x, y in pts:
        pygame.draw.circle(s, color, _p(x, y), r)


def poly(s, pts, color=WHITE):
    pygame.draw.polygon(s, color, [_p(x, y) for x, y in pts])


def circle(s, cx, cy, r, w=W, fill=False, color=WHITE):
    if fill:
        pygame.draw.circle(s, color, _p(cx, cy), r * K)
    else:
        arc(s, cx - r, cy - r, cx + r, cy + r, 0, 360, w, color)


def rect(s, x0, y0, x1, y1, w=W, fill=False, r=1.5, color=WHITE):
    box = pygame.Rect(round(x0 * K), round(y0 * K), round((x1 - x0) * K), round((y1 - y0) * K))
    pygame.draw.rect(s, color, box, 0 if fill else round(w * K), border_radius=round(r * K))


def arc(s, x0, y0, x1, y1, start, end, w=W, color=WHITE):
    """Arc inside the box, PIL convention: degrees clockwise from 3 o'clock, stroke inside."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rx, ry = (x1 - x0) / 2, (y1 - y0) / 2
    if end <= start:
        end += 360
    n = max(8, int((end - start) / 4))
    outer, inner = [], []
    for i in range(n + 1):
        a = math.radians(start + (end - start) * i / n)
        c, sn = math.cos(a), math.sin(a)
        outer.append(_p(cx + rx * c, cy + ry * sn))
        inner.append(_p(cx + (rx - w) * c, cy + (ry - w) * sn))
    pygame.draw.polygon(s, color, outer + inner[::-1])


def arrow(s, ang):
    c, sn = math.cos(ang), math.sin(ang)

    def rot(x, y):
        return (12 + x * c - y * sn, 12 + x * sn + y * c)

    poly(s, [rot(9, 0), rot(0, -8), rot(0, -3.5), rot(-8, -3.5), rot(-8, 3.5), rot(0, 3.5), rot(0, 8)])


# ---------------------------------------------------------------- the icons
def i_dro(s):
    circle(s, 12, 12, 8)
    for a, b in (((12, 1), (12, 7)), ((12, 17), (12, 23)), ((1, 12), (7, 12)), ((17, 12), (23, 12))):
        line(s, [a, b])
    circle(s, 12, 12, 2.2, fill=True)


def i_move(s):
    line(s, [(12, 3), (12, 21)])
    line(s, [(3, 12), (21, 12)])
    for tip, l1, l2 in (((12, 1.5), (8.5, 5), (15.5, 5)), ((12, 22.5), (8.5, 19), (15.5, 19)),
                        ((1.5, 12), (5, 8.5), (5, 15.5)), ((22.5, 12), (19, 8.5), (19, 15.5))):
        poly(s, [tip, l1, l2])


def i_files(s):
    poly(s, [(2, 5), (9, 5), (11, 7.5), (22, 7.5), (22, 20), (2, 20)])


def i_spindle(s):
    rect(s, 7, 2, 17, 9, fill=True)
    rect(s, 10, 9, 14, 13, fill=True, r=0.5)
    poly(s, [(10.5, 13), (13.5, 13), (12, 22.5)])
    line(s, [(4, 15), (7, 14)], w=1.8)
    line(s, [(20, 15), (17, 14)], w=1.8)


def i_console(s):
    rect(s, 1.5, 3.5, 22.5, 20.5)
    line(s, [(6, 9), (10, 12), (6, 15)])
    line(s, [(12, 16), (18, 16)])


def i_settings(s):
    for i in range(8):
        a = i * math.pi / 4
        c, sn = math.cos(a), math.sin(a)
        poly(s, [(12 + x * c - y * sn, 12 + x * sn + y * c) for x, y in ((-2.2, 7), (2.2, 7), (2.2, 11), (-2.2, 11))])
    circle(s, 12, 12, 7.5, fill=True)
    circle(s, 12, 12, 3, fill=True, color=CLEAR)


def i_home(s):
    poly(s, [(12, 2.5), (22.5, 12), (19.5, 12), (19.5, 21), (14.5, 21), (14.5, 15), (9.5, 15), (9.5, 21),
             (4.5, 21), (4.5, 12), (1.5, 12)])


def i_unlock(s):
    rect(s, 4, 11, 20, 22, fill=True)
    arc(s, 7, 2, 17, 14, 180, 330)
    circle(s, 12, 16, 1.5, fill=True, color=CLEAR)


def i_lock(s):
    rect(s, 4, 11, 20, 22, fill=True)
    arc(s, 7, 3, 17, 17, 180, 360)
    line(s, [(7.2, 10), (7.2, 12)])
    line(s, [(16.8, 10), (16.8, 12)])
    circle(s, 12, 16, 1.5, fill=True, color=CLEAR)


def i_hotspot(s):
    circle(s, 12, 12, 2.6, fill=True)
    for r in (6.5, 10.5):
        arc(s, 12 - r, 12 - r, 12 + r, 12 + r, 140, 220)
        arc(s, 12 - r, 12 - r, 12 + r, 12 + r, 320, 400)


def i_play(s):
    poly(s, [(6, 3), (20, 12), (6, 21)])


def i_pause(s):
    rect(s, 5, 3, 10, 21, fill=True, r=1)
    rect(s, 14, 3, 19, 21, fill=True, r=1)


def i_stop(s):
    rect(s, 4, 4, 20, 20, fill=True, r=2)


def i_zero(s):
    arc(s, 6, 3, 18, 21, 0, 360)
    line(s, [(4, 21), (20, 3)])


def i_probe(s):
    poly(s, [(12, 17), (6, 9), (10, 9), (10, 1.5), (14, 1.5), (14, 9), (18, 9)])
    rect(s, 2, 19, 22, 22.5, fill=True, r=0.8)


def i_refresh(s):
    arc(s, 4, 4, 20, 20, 40, 330)
    poly(s, [(15, 2), (22.5, 4.5), (17, 10.5)])


def i_wifi(s):
    for r in (10, 6.5):
        arc(s, 12 - r, 19 - r, 12 + r, 19 + r, 225, 315)
    circle(s, 12, 19, 2.2, fill=True)


def i_keyboard(s):
    rect(s, 1.5, 5, 22.5, 19)
    for y in (8.5, 12):
        for x in (5, 9, 13, 17):
            rect(s, x, y, x + 2.2, y + 2.2, fill=True, r=0.3)
    rect(s, 7, 15.2, 17, 16.8, fill=True, r=0.3)


def i_coolant(s):
    poly(s, [(12, 2), (18, 12), (6, 12)])
    circle(s, 12, 15, 6.2, fill=True)


def i_power(s):
    arc(s, 3.5, 4, 20.5, 21, 300, 600)
    line(s, [(12, 2), (12, 11)])


def i_trash(s):
    rect(s, 5, 7, 19, 22, fill=True)
    rect(s, 3, 4, 21, 6, fill=True, r=0.5)
    rect(s, 9, 1.5, 15, 4, fill=True, r=0.5)


# new for the Pi screen
def i_sdcard(s):
    poly(s, [(5, 2), (15, 2), (19, 6), (19, 22), (5, 22)])
    for x in (8, 11, 14):
        rect(s, x, 4, x + 1.6, 8, fill=True, r=0.2, color=CLEAR)


def i_file(s):
    poly(s, [(5, 1.5), (14, 1.5), (19.5, 7), (19.5, 22.5), (5, 22.5)])
    poly(s, [(13, 1.5), (13, 8.5), (19.5, 8.5)], color=CLEAR)
    line(s, [(8.5, 13), (16, 13)], w=1.8, color=CLEAR)
    line(s, [(8.5, 17), (16, 17)], w=1.8, color=CLEAR)


def i_folder_up(s):
    poly(s, [(2, 5), (9, 5), (11, 7.5), (22, 7.5), (22, 20), (2, 20)])
    poly(s, [(12, 9.5), (17, 14.5), (14, 14.5), (14, 18), (10, 18), (10, 14.5), (7, 14.5)], color=CLEAR)


def i_sun(s):
    circle(s, 12, 12, 4.5, fill=True)
    for i in range(8):
        a = i * math.pi / 4
        line(s, [(12 + 7.5 * math.cos(a), 12 + 7.5 * math.sin(a)), (12 + 10 * math.cos(a), 12 + 10 * math.sin(a))],
             w=2.2)


def i_check(s):
    line(s, [(4, 12.5), (9.5, 18), (20, 6)], w=3)


def i_close(s):
    line(s, [(5, 5), (19, 19)], w=3)
    line(s, [(19, 5), (5, 19)], w=3)


def i_usb(s):
    rect(s, 7, 9, 17, 23, fill=True, r=1.5)
    rect(s, 8.5, 1.5, 15.5, 9.5, w=2)
    rect(s, 10, 4, 11.4, 6, fill=True, r=0)
    rect(s, 12.6, 4, 14, 6, fill=True, r=0)


def i_link(s):
    rect(s, 2, 8, 13, 16, w=2.4, r=4)
    rect(s, 11, 8, 22, 16, w=2.4, r=4)


def i_target(s):  # go to zero
    circle(s, 12, 12, 9)
    circle(s, 12, 12, 4)
    circle(s, 12, 12, 1.4, fill=True)


def i_camera(s):
    rect(s, 2.5, 7, 21.5, 20, r=2.5)
    poly(s, [(8, 7), (9.5, 4), (14.5, 4), (16, 7)])
    circle(s, 12, 13.5, 4.2)
    circle(s, 18.2, 9.6, 0.9, fill=True)


ICONS = {
    "dro": i_dro, "move": i_move, "files": i_files, "spindle": i_spindle, "console": i_console,
    "settings": i_settings, "home": i_home, "unlock": i_unlock, "lock": i_lock, "hotspot": i_hotspot,
    "play": i_play, "pause": i_pause, "stop": i_stop, "zero": i_zero, "probe": i_probe, "refresh": i_refresh,
    "wifi": i_wifi, "keyboard": i_keyboard, "coolant": i_coolant, "power": i_power, "trash": i_trash,
    "back": lambda s: arrow(s, math.pi), "up": lambda s: arrow(s, -math.pi / 2),
    "down": lambda s: arrow(s, math.pi / 2), "left": lambda s: arrow(s, math.pi), "right": lambda s: arrow(s, 0),
    "sdcard": i_sdcard, "file": i_file, "folder_up": i_folder_up, "sun": i_sun, "check": i_check,
    "close": i_close, "usb": i_usb, "link": i_link, "target": i_target,
    "camera": i_camera,
}

_cache = {}


def get(name, size, color):
    """Icon as a Surface with per-pixel alpha, `size` pixels square, in `color`."""
    key = (name, size, tuple(color))
    surf = _cache.get(key)
    if surf is None:
        mask = _cache.get((name, size))
        if mask is None:
            big = pygame.Surface((24 * K, 24 * K), pygame.SRCALPHA)
            big.fill(CLEAR)
            ICONS[name](big)
            mask = pygame.transform.smoothscale(big, (size, size))
            _cache[(name, size)] = mask
        surf = mask.copy()
        surf.fill(tuple(color[:3]) + (255,), special_flags=pygame.BLEND_RGBA_MULT)
        _cache[key] = surf
    return surf
