"""G-code file loading: lines to stream, toolpath for the preview, bounds and time estimate.

Only what a 3-axis router job needs is interpreted (G0-G3, G17, G20/G21, G90/G91, F);
everything else is passed through to Grbl untouched.
"""
import math
import os
import re
import time

from .check import LineChecker

_WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_PAREN = re.compile(r"\([^)]*\)")


def clean_line(raw):
    """Strip comments and surrounding space. Returns '' for lines with nothing to send."""
    s = _PAREN.sub("", raw)
    i = s.find(";")
    if i >= 0:
        s = s[:i]
    s = s.strip()
    if s == "%":
        return ""
    return s


def _stamp(st):
    return st.st_ino, st.st_size, st.st_mtime_ns


class Job:
    """A loaded G-code file.

    lines     list of text lines to send (comments removed, blank lines dropped)
    src_line  1-based line number in the file for each entry of lines
    segs      toolpath: list of (x0, y0, z0, x1, y1, z1, kind) with kind 0 = rapid, 1 = cut
    seg_end   for each entry of lines, number of segs produced up to and including it
    t_end     for each entry of lines, estimated seconds from the start to its end
    """

    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        self.size = 0
        self.lines = []
        self.src_line = []
        self.segs = []
        self.seg_end = []
        self.t_end = []
        self.bounds = None  # (xmin, ymin, zmin, xmax, ymax, zmax) of cutting moves (all moves if none)
        self.est_seconds = 0.0
        self.error = ""
        self.reject = None  # (index in lines, Grbl error code) of the first line the controller would refuse
        self.id = str(time.time_ns())   # tells the web page when it needs to fetch the program again
        self._text = None
        self.stamp = None   # what the file looked like when it was read, see changed()

    def text(self):
        """The lines to run on the line numbers they have in the file, and nothing on the others:
        what the web page's G-code viewer reads."""
        if self._text is None:
            out = []
            for n, s in zip(self.src_line, self.lines):
                out.extend([""] * (n - 1 - len(out)))
                out.append(s)
            self._text = "\n".join(out)
        return self._text

    def changed(self):
        """True if the file has been replaced since it was read. (A file that is gone, such as on
        a USB stick that was pulled out, doesn't count: all of it is in memory.)"""
        try:
            return self.stamp is not None and _stamp(os.stat(self.path)) != self.stamp
        except OSError:
            return False

    @property
    def total(self):
        return len(self.lines)

    def line_at_time(self, seconds):
        """Index of the line being executed after `seconds` of estimated machine time."""
        import bisect

        return min(len(self.t_end) - 1, bisect.bisect_left(self.t_end, seconds)) if self.t_end else 0


def load(path, rapid_rate=1500.0, max_lines=2_000_000):
    job = Job(path)
    try:
        job.size = os.path.getsize(path)
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            job.stamp = _stamp(os.fstat(f.fileno()))
            raw_lines = f.readlines()
    except OSError as e:
        job.error = str(e)
        return job
    interp = Interpreter(rapid_rate)
    checker = LineChecker()
    for n, raw in enumerate(raw_lines, 1):
        s = clean_line(raw)
        if not s:
            continue
        job.lines.append(s)
        job.src_line.append(n)
        if job.reject is None:
            code = checker.check(s)
            if code is not None:
                job.reject = (len(job.lines) - 1, code)
        interp.execute(s, job.segs)
        job.seg_end.append(len(job.segs))
        job.t_end.append(interp.seconds)
        if len(job.lines) >= max_lines:
            job.error = "File too long"
            break
    job.est_seconds = interp.seconds
    job.bounds = interp.bounds()
    return job


class Interpreter:
    def __init__(self, rapid_rate=1500.0):
        self.pos = [0.0, 0.0, 0.0]
        self.absolute = True
        self.scale = 1.0  # 25.4 in G20
        self.motion = 0
        self.feed = 0.0
        self.plane = 17
        self.rapid = rapid_rate
        self.seconds = 0.0
        self.cut_box = [math.inf, math.inf, math.inf, -math.inf, -math.inf, -math.inf]
        self.all_box = [math.inf, math.inf, math.inf, -math.inf, -math.inf, -math.inf]

    def bounds(self):
        b = self.cut_box if self.cut_box[0] != math.inf else self.all_box
        return tuple(b) if b[0] != math.inf else None

    def _grow(self, box, p):
        for i in range(3):
            if p[i] < box[i]:
                box[i] = p[i]
            if p[i] > box[i + 3]:
                box[i + 3] = p[i]

    def execute(self, line, segs):
        u = line.upper()
        if u.startswith("$") or u.startswith("["):
            return
        words = _WORD.findall(u)
        if not words:
            return
        target = {}
        ijk = {}
        r = None
        nonmodal = None
        for letter, val in words:
            try:
                v = float(val)
            except ValueError:
                continue
            if letter == "G":
                g = round(v, 1)
                if g in (0, 1, 2, 3):
                    self.motion = int(g)
                elif g == 17 or g == 18 or g == 19:
                    self.plane = int(g)
                elif g == 20:
                    self.scale = 25.4
                elif g == 21:
                    self.scale = 1.0
                elif g == 90:
                    self.absolute = True
                elif g == 91:
                    self.absolute = False
                elif g in (10, 28, 30, 53, 92, 38.2, 38.3, 38.4, 38.5, 28.1, 30.1, 92.1):
                    nonmodal = g
                elif g == 80:
                    self.motion = -1
            elif letter in "XYZ":
                target["XYZ".index(letter)] = v * self.scale
            elif letter in "IJK":
                ijk["IJK".index(letter)] = v * self.scale
            elif letter == "R":
                r = v * self.scale
            elif letter == "F":
                self.feed = v * self.scale
        if nonmodal is not None or not target:
            # G10/G28/G92/probing and friends: positions are machine dependent, so they are
            # not drawn; a G92/G10 also changes coordinates, which we cannot follow exactly.
            return
        if self.motion not in (0, 1, 2, 3):
            return
        end = list(self.pos)
        for i, v in target.items():
            end[i] = v if self.absolute else self.pos[i] + v
        kind = 0 if self.motion == 0 else 1
        if self.motion in (2, 3) and self.plane == 17 and (ijk or r is not None):
            pts = self._arc(end, ijk, r, self.motion == 2)
        else:
            pts = [end]
        start = self.pos
        length = 0.0
        for p in pts:
            segs.append((start[0], start[1], start[2], p[0], p[1], p[2], kind))
            length += math.dist(start, p)
            self._grow(self.all_box, p)
            if kind == 1:
                self._grow(self.cut_box, start)
                self._grow(self.cut_box, p)
            start = p
        rate = self.rapid if kind == 0 else (self.feed or self.rapid)
        if rate > 0:
            self.seconds += length / rate * 60.0
        self.pos = end

    def _arc(self, end, ijk, r, cw):
        x0, y0, z0 = self.pos
        x1, y1, z1 = end
        if r is not None and not ijk:
            dx, dy = x1 - x0, y1 - y0
            d = math.hypot(dx, dy)
            if d == 0 or abs(r) < d / 2 - 1e-6:
                return [end]
            h = math.sqrt(max(0.0, r * r - d * d / 4))
            # Grbl: positive R = arc <= 180 degrees, negative = larger
            sign = -1 if cw else 1
            if r < 0:
                sign = -sign
            cx = x0 + dx / 2 - sign * h * dy / d
            cy = y0 + dy / 2 + sign * h * dx / d
        else:
            cx = x0 + ijk.get(0, 0.0)
            cy = y0 + ijk.get(1, 0.0)
        a0 = math.atan2(y0 - cy, x0 - cx)
        a1 = math.atan2(y1 - cy, x1 - cx)
        rad = math.hypot(x0 - cx, y0 - cy)
        if cw:
            sweep = a0 - a1
            if sweep <= 1e-9:
                sweep += 2 * math.pi
            sweep = -sweep
        else:
            sweep = a1 - a0
            if sweep <= 1e-9:
                sweep += 2 * math.pi
        n = max(2, min(128, int(abs(sweep) * rad / 0.5) + 1))
        pts = []
        for k in range(1, n + 1):
            t = k / n
            a = a0 + sweep * t
            pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a), z0 + (z1 - z0) * t))
        pts[-1] = (x1, y1, z1)
        return pts


def fmt_duration(seconds):
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"
