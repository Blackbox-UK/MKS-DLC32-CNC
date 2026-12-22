"""Widgets and input handling: buttons rebuilt every frame (immediate mode, like the TFT43
firmware), drag-to-scroll areas, and the overlays (confirm, keyboard, number pad)."""
import time

import pygame

from . import gfx

W, H = 720, 1280
BAR_H = 76
NAV_H = 112
NAV_Y = H - NAV_H
TOP = BAR_H + 12
BOTTOM = NAV_Y - 12
M = 12  # outer margin
GAP = 12


class Button:
    __slots__ = ("key", "rect", "label", "icon", "color", "enabled", "selected", "on_click", "on_press",
                 "on_release", "style", "size", "icon_size", "repeat", "sub", "stack", "label_color")

    def __init__(self, key, rect, label="", icon=None, color=gfx.BUTTON, enabled=True, selected=False,
                 on_click=None, on_press=None, on_release=None, style="normal", size=28, icon_size=None,
                 repeat=False, sub="", stack=None, label_color=None):
        self.key = key
        self.rect = pygame.Rect(rect)
        self.label = label
        self.icon = icon
        self.color = color
        self.enabled = enabled
        self.selected = selected
        self.on_click = on_click
        self.on_press = on_press
        self.on_release = on_release
        self.style = style
        self.size = size
        self.icon_size = icon_size
        self.repeat = repeat
        self.sub = sub
        self.stack = stack
        self.label_color = label_color

    def draw(self, surf, down):
        r = self.rect
        if self.style in ("tab", "tab_active"):
            act = self.style == "tab_active"
            base = gfx.lighten(gfx.TAB, 40) if act else gfx.TAB
            top = gfx.darken(base, 40) if down else gfx.lighten(base, 50 if act else 25)
            gfx.vgradient(surf, r, top, gfx.darken(base, 50))
            pygame.draw.line(surf, gfx.lighten(gfx.TAB, 30), r.topleft, r.bottomleft)
            pygame.draw.line(surf, gfx.darken(gfx.TAB, 80), (r.right - 1, r.top), (r.right - 1, r.bottom))
            if act:
                surf.fill(gfx.ACCENT, (r.x, r.y, r.w, 5))
            fg = gfx.TEXT if act else gfx.DIM
            icol = gfx.ACCENT if act else fg
            isz = self.icon_size or 44
            gfx.icon(surf, self.icon, isz, icol, r.centerx, r.y + 14 + isz // 2)
            gfx.text(surf, self.label, self.size, fg, r.x, r.y + 14 + isz + 6, w=r.w, align="center", valign="top")
            return
        if self.style == "row":  # touch area over content the screen draws itself: just a press tint
            if down:
                tint = pygame.Surface(r.size, pygame.SRCALPHA)
                tint.fill((255, 255, 255, 36))
                surf.blit(tint, r.topleft)
            return
        base = gfx.PANEL if not self.enabled else gfx.ACCENT if self.selected else self.color
        gfx.bevel(surf, r, base, down, r=14 if min(r.w, r.h) > 60 else 10)
        fg = self.label_color or (gfx.TEXT if self.enabled else gfx.mix(gfx.DIM, gfx.PANEL, 90))
        d = 2 if down else 0
        isz = self.icon_size or (min(56, max(28, int(min(r.w, r.h) * 0.42))) if self.icon else 0)
        label = self.label
        stack = self.stack
        tw = gfx.text_width(label, self.size) if label else 0
        if stack is None:
            stack = bool(self.icon and label and (isz + 12 + tw > r.w - 20) and r.h >= isz + self.size + 16)
        if self.icon and label and stack:
            fs = self.size if gfx.text_width(label, self.size) <= r.w - 12 else max(18, self.size - 6)
            th = gfx.font(fs).get_height()
            y0 = r.y + (r.h - isz - th - 2) // 2 + d
            gfx.icon(surf, self.icon, isz, fg, r.centerx + d, y0 + isz // 2)
            gfx.text(surf, label, fs, fg, r.x + 4 + d, y0 + isz + 2, w=r.w - 8, align="center", valign="top")
        elif self.icon and label:
            tw = min(tw, r.w - isz - 32)
            x = r.x + (r.w - isz - 12 - tw) // 2 + d
            gfx.icon(surf, self.icon, isz, fg, x + isz // 2, r.centery + d)
            gfx.text(surf, label, self.size, fg, x + isz + 12, r.y + d, w=tw + 2, h=r.h)
        elif self.icon:
            gfx.icon(surf, self.icon, isz, fg, r.centerx + d, r.centery + d)
        elif label:
            if self.sub:
                th = gfx.font(self.size).get_height()
                sh = gfx.font(20).get_height()
                y0 = r.y + (r.h - th - sh) // 2 + d
                gfx.text(surf, label, self.size, fg, r.x + 6 + d, y0, w=r.w - 12, align="center", valign="top")
                gfx.text(surf, self.sub, 20, (gfx.WHITE if self.selected else gfx.lighten(gfx.DIM, 40)) if self.enabled else fg, r.x + 6 + d,
                         y0 + th, w=r.w - 12, align="center", valign="top")
            else:
                gfx.text(surf, label, self.size, fg, r.x + 6 + d, r.y + d, w=r.w - 12, h=r.h, align="center")


class ScrollArea:
    """A region that scrolls by dragging. The screen draws it; taps are reported back."""

    def __init__(self, key, rect, content_h, get_off, set_off, on_tap=None):
        self.key = key
        self.rect = pygame.Rect(rect)
        self.content_h = content_h
        self.get_off = get_off
        self.set_off = set_off
        self.on_tap = on_tap

    def clamp(self, off):
        return max(0, min(off, max(0, self.content_h - self.rect.h)))


class UI:
    """Per-frame registry of what can be touched, plus the touch state machine."""

    DRAG_START = 14

    def __init__(self, app):
        self.app = app
        self.buttons = []
        self.areas = []
        self.pressed = None      # Button being held
        self.pressed_key = None
        self.drag = None         # (area, start_y, start_off, moved)
        self.down_pos = None
        self.repeat_at = 0.0

    def begin(self):
        self.buttons = []
        self.areas = []

    def add(self, *a, **kw):
        b = Button(*a, **kw)
        self.buttons.append(b)
        return b

    def area(self, *a, **kw):
        s = ScrollArea(*a, **kw)
        self.areas.append(s)
        return s

    def draw_buttons(self, surf):
        for b in self.buttons:
            b.draw(surf, b.key == self.pressed_key)

    # ---------------------------------------------------------------- input
    def touch_down(self, x, y):
        self.down_pos = (x, y)
        for b in reversed(self.buttons):
            if b.rect.collidepoint(x, y):
                if not b.enabled:
                    return
                self.pressed = b
                self.pressed_key = b.key
                self.app.click()
                if b.on_press:
                    b.on_press()
                self.repeat_at = time.monotonic() + 0.45
                return
        for a in self.areas:
            if a.rect.collidepoint(x, y):
                self.drag = [a, y, a.get_off(), False]
                return

    def touch_move(self, x, y):
        if self.drag:
            a, y0, off0, moved = self.drag
            if not moved and abs(y - y0) >= self.DRAG_START:
                self.drag[3] = True
            if self.drag[3]:
                a.set_off(a.clamp(off0 - (y - y0)))

    def touch_up(self, x, y):
        b = self.pressed
        if b is not None:
            self.pressed = None
            self.pressed_key = None
            if b.on_release:
                b.on_release()
            # the finger may have moved: accept the release anywhere on the same button
            same = next((n for n in self.buttons if n.key == b.key), b)
            if same.rect.collidepoint(x, y) and b.on_click:
                b.on_click()
        elif self.drag:
            a, y0, off0, moved = self.drag
            self.drag = None
            if not moved and a.on_tap and a.rect.collidepoint(x, y):
                a.on_tap(x - a.rect.x, y - a.rect.y + a.get_off())

    def tick(self):
        """Auto-repeat for buttons that ask for it (overrides, +/-)."""
        b = self.pressed
        if b is not None and b.repeat and time.monotonic() >= self.repeat_at:
            self.repeat_at = time.monotonic() + 0.12
            if b.on_click:
                b.on_click()
            return True
        return False

    def cancel(self):
        if self.pressed is not None and self.pressed.on_release:
            self.pressed.on_release()
        self.pressed = None
        self.pressed_key = None
        self.drag = None


# ---------------------------------------------------------------- overlays
class Confirm:
    def __init__(self, title, text, ok_label, color, on_ok, icon="check"):
        self.title, self.text, self.ok_label, self.color, self.on_ok, self.icon = title, text, ok_label, color, on_ok, icon

    def draw(self, app, surf, ui):
        self.app = app
        lines = wrap(self.text, 28, W - 80 - 80)[:10]
        ch = 120 + len(lines) * 40 + 30 + 140
        card = pygame.Rect(40, (H - ch) // 2 - 60, W - 80, ch)
        gfx.inset(surf, card, gfx.lighten(gfx.PANEL, 8), r=20)
        surf.fill(self.color, (card.x + 20, card.y + 20, 8, 70))
        gfx.text(surf, self.title, 38, gfx.TEXT, card.x + 44, card.y + 18, w=card.w - 70, h=76)
        for i, ln in enumerate(lines):
            gfx.text(surf, ln, 28, gfx.DIM, card.x + 40, card.y + 120 + i * 40)
        bw = (card.w - 3 * 24) // 2
        ui.add("cf_cancel", (card.x + 24, card.bottom - 140, bw, 112), "Cancel", "close", gfx.BUTTON,
               on_click=app.close_overlay, size=30)
        ui.add("cf_ok", (card.x + 48 + bw, card.bottom - 140, bw, 112), self.ok_label, self.icon, self.color,
               on_click=self._ok, size=30)

    def _ok(self):
        self.app.close_overlay()
        self.on_ok()


def wrap(text, size, width):
    out = []
    for para in text.split("\n"):
        words = para.split(" ")
        cur = ""
        for w_ in words:
            t = (cur + " " + w_).strip()
            if gfx.text_width(t, size) <= width or not cur:
                cur = t
            else:
                out.append(cur)
                cur = w_
        out.append(cur)
    return out


class Keyboard:
    """Full on-screen keyboard. mode: 'gcode' (capitals, history), 'text', 'password'."""

    ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]
    SYMS = ["1234567890", "$#=[]()<>/", "-+.,:;_?!", "%*&@\"'\\"]

    def __init__(self, title, initial, on_done, mode="text", history=None, ok_label="OK"):
        self.title = title
        self.buf = initial
        self.on_done = on_done
        self.mode = mode
        self.shift = mode == "gcode"
        self.sym = False
        self.history = history if history is not None else []
        self.hist_i = None
        self.ok_label = ok_label
        self.show = mode != "password"

    def draw(self, app, surf, ui):
        self.app = app
        top = 520
        surf.fill(gfx.darken(gfx.BG, 30), (0, top - 12, W, H - top + 12))
        field = pygame.Rect(M, top, W - 2 * M, 150)
        gfx.inset(surf, field, gfx.CONSOLE, r=14)
        gfx.text(surf, self.title, 24, gfx.DIM, field.x + 20, field.y + 14)
        shown = self.buf if self.show else "•" * len(self.buf)
        t = shown + "_"
        while gfx.text_width(t, 40) > field.w - 40 and len(t) > 1:
            t = t[1:]
        gfx.text(surf, t, 40, gfx.TEXT, field.x + 20, field.y + 60, h=70)
        y = field.bottom + 16
        if self.mode == "gcode":
            bw = (W - 2 * M - 3 * GAP) // 4
            ui.add("kb_prev", (M, y, bw, 72), "Prev", "up", enabled=bool(self.history), on_click=self._prev, size=24)
            ui.add("kb_next", (M + bw + GAP, y, bw, 72), "Next", "down", enabled=self.hist_i is not None,
                   on_click=self._next, size=24)
            ui.add("kb_clear", (M + 2 * (bw + GAP), y, bw, 72), "Clear", enabled=bool(self.buf),
                   on_click=lambda: setattr(self, "buf", ""), size=24)
            ui.add("kb_q", (M + 3 * (bw + GAP), y, bw, 72), "?", on_click=lambda: self._type("?"), size=30)
        elif self.mode == "password":
            ui.add("kb_show", (M, y, 220, 72), "Hide" if self.show else "Show", enabled=True,
                   on_click=lambda: setattr(self, "show", not self.show), size=24)
        y += 88
        rows = self.SYMS if self.sym else self.ROWS
        kw, kh, g = 62, 86, 8
        for ri, row in enumerate(rows):
            n = len(row)
            extra = 2 if ri == 3 else 0
            total = (n + extra) * kw + (n + extra - 1) * g + (60 if ri == 3 else 0)
            x = (W - total) // 2
            if ri == 3:
                ui.add("kb_shift", (x, y, kw + 30, kh), "", "up", selected=self.shift and not self.sym,
                       enabled=not self.sym, on_click=self._toggle_shift)
                x += kw + 30 + g
            for ch in row:
                c = ch.upper() if self.shift and not self.sym else ch
                ui.add("kb_" + str(ri) + ch, (x, y, kw, kh), c, on_click=lambda c=c: self._type(c), size=32)
                x += kw + g
            if ri == 3:
                ui.add("kb_del", (x, y, kw + 30, kh), "", "back", on_click=self._del, repeat=True)
            y += kh + g
        bw = 140
        ui.add("kb_sym", (M, y, bw, kh), "abc" if self.sym else "#+=", on_click=self._toggle_sym, size=28)
        ui.add("kb_space", (M + bw + g, y, W - 2 * M - 3 * bw - 3 * g - 40, kh), "space",
               on_click=lambda: self._type(" "), size=24)
        ui.add("kb_cancel", (W - M - 2 * bw - g - 40, y, bw, kh), "", "close", on_click=app.close_overlay)
        ui.add("kb_ok", (W - M - bw - 40, y, bw + 40, kh), self.ok_label, color=gfx.GREEN, on_click=self._done,
               size=28)

    def _type(self, c):
        if len(self.buf) < 120:
            self.buf += c
        if self.shift and self.mode == "text":
            self.shift = False

    def _del(self):
        self.buf = self.buf[:-1]

    def _toggle_shift(self):
        self.shift = not self.shift

    def _toggle_sym(self):
        self.sym = not self.sym

    def _prev(self):
        if not self.history:
            return
        self.hist_i = len(self.history) - 1 if self.hist_i is None else max(0, self.hist_i - 1)
        self.buf = self.history[self.hist_i]

    def _next(self):
        if self.hist_i is None:
            return
        self.hist_i += 1
        if self.hist_i >= len(self.history):
            self.hist_i = None
            self.buf = ""
        else:
            self.buf = self.history[self.hist_i]

    def _done(self):
        self.app.close_overlay()
        self.on_done(self.buf)


class NumPad:
    def __init__(self, title, initial, on_done, hint="", allow_negative=True):
        self.title = title
        self.buf = initial
        self.on_done = on_done
        self.hint = hint
        self.fresh = True  # first key replaces the initial value
        self.allow_negative = allow_negative

    def draw(self, app, surf, ui):
        self.app = app
        card = pygame.Rect(60, 200, W - 120, 900)
        gfx.inset(surf, card, gfx.lighten(gfx.PANEL, 8), r=20)
        gfx.text(surf, self.title, 32, gfx.TEXT, card.x + 30, card.y + 20, w=card.w - 60, h=56)
        if self.hint:
            gfx.text(surf, self.hint, 22, gfx.DIM, card.x + 30, card.y + 76, w=card.w - 60)
        field = pygame.Rect(card.x + 24, card.y + 116, card.w - 48, 100)
        gfx.inset(surf, field, gfx.CONSOLE, r=12)
        gfx.text(surf, self.buf or "0", 60, gfx.DIM if self.fresh else gfx.TEXT, field.x + 16, field.y,
                 w=field.w - 32, h=field.h, align="right")
        keys = ["7", "8", "9", "4", "5", "6", "1", "2", "3", "-", "0", "."]
        kw = (card.w - 48 - 2 * GAP) // 3
        kh = 104
        y0 = field.bottom + 20
        for i, k in enumerate(keys):
            x = card.x + 24 + (i % 3) * (kw + GAP)
            y = y0 + (i // 3) * (kh + GAP)
            en = k != "-" or self.allow_negative
            ui.add("np_" + k, (x, y, kw, kh), "±" if k == "-" else k, enabled=en, on_click=lambda k=k: self._key(k),
                   size=44)
        y = y0 + 4 * (kh + GAP)
        ui.add("np_del", (card.x + 24, y, kw, kh), "", "back", on_click=self._del, repeat=True)
        ui.add("np_cancel", (card.x + 24 + kw + GAP, y, kw, kh), "", "close", on_click=app.close_overlay)
        ui.add("np_ok", (card.x + 24 + 2 * (kw + GAP), y, kw, kh), "OK", color=gfx.GREEN, on_click=self._ok, size=36)

    def _key(self, k):
        if self.fresh:
            self.buf = "" if k != "-" else self.buf
            self.fresh = False
        if k == "-":
            self.buf = self.buf[1:] if self.buf.startswith("-") else "-" + self.buf
        elif k == "." and "." in self.buf:
            return
        elif len(self.buf) < 10:
            self.buf += k

    def _del(self):
        self.fresh = False
        self.buf = self.buf[:-1]

    def _ok(self):
        try:
            v = float(self.buf or "0")
        except ValueError:
            return
        self.app.close_overlay()
        self.on_done(v)
