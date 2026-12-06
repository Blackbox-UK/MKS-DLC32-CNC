"""Direct Linux framebuffer output (/dev/fb0) and evdev touch input, with no GPU or EGL.

Used on the Pi when no desktop is running: the app draws into a pygame Surface whose pixel
format matches the framebuffer, and each frame is copied into the mmapped /dev/fb0. Touch
comes straight from the touchscreen's /dev/input/event* device.
"""
import fcntl
import glob
import mmap
import os
import queue
import struct
import threading

import pygame

# ---------------------------------------------------------------- framebuffer


def _sysfs(fbdev, name, default=""):
    try:
        with open(f"/sys/class/graphics/{os.path.basename(fbdev)}/{name}") as f:
            return f.read().strip()
    except OSError:
        return default


class FrameBuffer:
    def __init__(self, path="/dev/fb0", size=None, bpp=None, stride=None):
        self.path = path
        if size is None:
            w, h = (int(v) for v in _sysfs(path, "virtual_size", "0,0").split(","))
        else:
            w, h = size
        self.w, self.h = w, h
        self.bpp = bpp or int(_sysfs(path, "bits_per_pixel", "32"))
        self.stride = stride or int(_sysfs(path, "stride", "0")) or w * self.bpp // 8
        if self.bpp not in (16, 32):
            raise RuntimeError(f"{path}: {self.bpp} bits per pixel not supported")
        self.fd = os.open(path, os.O_RDWR)
        self.length = self.stride * h
        self.mm = mmap.mmap(self.fd, self.length, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        self._row = self.w * self.bpp // 8

    def make_surface(self):
        """A Surface in the framebuffer's own pixel format (XRGB8888 or RGB565)."""
        if self.bpp == 32:
            return pygame.Surface((self.w, self.h), 0, 32, (0xFF0000, 0x00FF00, 0x0000FF, 0))
        return pygame.Surface((self.w, self.h), 0, 16, (0xF800, 0x07E0, 0x001F, 0))

    def show(self, surf):
        if surf.get_bitsize() != self.bpp or surf.get_size() != (self.w, self.h):
            tmp = self.make_surface()
            tmp.blit(surf, (0, 0))
            surf = tmp
        data = surf.get_view("0")
        pitch = surf.get_pitch()
        if pitch == self.stride:
            self.mm[0:self.length] = memoryview(data).cast("B")[:self.length]
        else:
            mv = memoryview(data).cast("B")
            for y in range(self.h):
                o = y * self.stride
                self.mm[o:o + self._row] = mv[y * pitch:y * pitch + self._row]

    def unblank(self):
        try:
            with open(f"/sys/class/graphics/{os.path.basename(self.path)}/blank", "w") as f:
                f.write("0")
        except OSError:
            pass

    def close(self):
        try:
            self.mm.close()
        finally:
            os.close(self.fd)


# ---------------------------------------------------------------- touch (evdev)
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT = 0
BTN_TOUCH = 0x14A
ABS_X, ABS_Y = 0x00, 0x01
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x2F, 0x35, 0x36, 0x39
EVENT = struct.Struct("llHHi")  # struct input_event (64-bit time fields)
DOWN, MOVE, UP = "down", "move", "up"


def _eviocgabs(code):
    # _IOR('E', 0x40 + code, struct input_absinfo) ; input_absinfo = 6 x int32 = 24 bytes
    return (2 << 30) | (24 << 16) | (ord("E") << 8) | (0x40 + code)


def find_touchscreen():
    """First input device that reports absolute X/Y positions (multi-touch or single)."""
    for ev in sorted(glob.glob("/sys/class/input/event*")):
        try:
            with open(os.path.join(ev, "device/capabilities/abs")) as f:
                words = f.read().split()
        except OSError:
            continue
        bits = 0
        for w in words:  # most significant word first
            bits = (bits << 64) | int(w, 16)
        if (bits >> ABS_MT_POSITION_X) & 1 or ((bits >> ABS_X) & 1 and (bits >> ABS_Y) & 1):
            return "/dev/input/" + os.path.basename(ev)
    return None


class TouchParser:
    """Turns raw input events into (kind, fx, fy) with fx/fy in 0..1. Follows the first finger."""

    def __init__(self, xmax, ymax):
        self.xmax = max(1, xmax)
        self.ymax = max(1, ymax)
        self.x = self.y = 0
        self.down = False
        self.was_down = False
        self.moved = False
        self.slot = 0
        self.first_slot = None

    def feed(self, etype, code, value):
        out = None
        if etype == EV_ABS:
            if code == ABS_MT_SLOT:
                self.slot = value
            elif code == ABS_MT_TRACKING_ID:
                if value >= 0 and self.first_slot is None:
                    self.first_slot = self.slot
                elif value < 0 and self.slot == self.first_slot:
                    self.first_slot = None
            elif code in (ABS_MT_POSITION_X, ABS_X) and (code == ABS_X or self.slot == (self.first_slot or 0)):
                self.x, self.moved = value, True
            elif code in (ABS_MT_POSITION_Y, ABS_Y) and (code == ABS_Y or self.slot == (self.first_slot or 0)):
                self.y, self.moved = value, True
        elif etype == EV_KEY and code == BTN_TOUCH:
            self.down = value != 0
        elif etype == EV_SYN and code == SYN_REPORT:
            fx, fy = self.x / self.xmax, self.y / self.ymax
            if self.down and not self.was_down:
                out = (DOWN, fx, fy)
            elif self.down and self.moved:
                out = (MOVE, fx, fy)
            elif not self.down and self.was_down:
                out = (UP, fx, fy)
            self.was_down = self.down
            self.moved = False
        return out


class Touch:
    def __init__(self, path=None):
        self.path = path or find_touchscreen()
        if not self.path:
            raise RuntimeError("no touchscreen found in /dev/input")
        self.fd = os.open(self.path, os.O_RDONLY)
        xmax = self._absmax(ABS_MT_POSITION_X) or self._absmax(ABS_X) or 719
        ymax = self._absmax(ABS_MT_POSITION_Y) or self._absmax(ABS_Y) or 1279
        self.parser = TouchParser(xmax, ymax)
        self.q = queue.Queue()
        self._stop = False
        self.dead = False  # set when the device goes away; the app then looks for it again
        threading.Thread(target=self._run, name="touch", daemon=True).start()

    def _absmax(self, code):
        try:
            buf = fcntl.ioctl(self.fd, _eviocgabs(code), bytes(24))
            return struct.unpack("6i", buf)[2]
        except OSError:
            return 0

    def _run(self):
        size = EVENT.size
        while not self._stop:
            try:
                data = os.read(self.fd, size * 64)
            except OSError:
                self.dead = True
                break
            if not data:
                self.dead = True
                break
            for i in range(0, len(data) - size + 1, size):
                _, _, t, c, v = EVENT.unpack_from(data, i)
                ev = self.parser.feed(t, c, v)
                if ev:
                    self.q.put(ev)

    def events(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def close(self):
        self._stop = True
        try:
            os.close(self.fd)
        except OSError:
            pass
