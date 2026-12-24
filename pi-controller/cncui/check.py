"""Check G-code lines the way the DLC32 does (gc_execute_line in GCode.cpp), without sending them.

Used before a job starts, so that a line the controller would reject is found before anything
is cut. Only errors that depend on the file alone are reported: anything that depends on the
machine (soft limits, a feed rate set earlier, reversible spindle) is left to the controller.
"""
import math
import re

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)")

# command -> modal group; two commands of one group on a line are error 21
_G = {0: 1, 1: 1, 2: 1, 3: 1, 38.2: 1, 38.3: 1, 38.4: 1, 38.5: 1, 80: 1, 4: 0, 10: 0, 28: 0, 28.1: 0, 30: 0, 30.1: 0,
      53: 0, 92: 0, 92.1: 0, 17: 2, 18: 2, 19: 2, 90: 3, 91: 3, 91.1: 4, 93: 5, 94: 5, 20: 6, 21: 6, 40: 7, 43.1: 8,
      49: 8, 54: 12, 55: 12, 56: 12, 57: 12, 58: 12, 59: 12, 61: 13}
_M = {0: "M4", 1: "M4", 2: "M4", 30: "M4", 3: "M7", 4: "M7", 5: "M7", 6: "M6", 7: "M8", 8: "M8", 9: "M8",
      62: "M10", 63: "M10", 64: "M10", 65: "M10", 67: "M10", 68: "M10"}
_VALUES = "EFIJKLNPQRSTXYZ"
_PLANES = {17: (0, 1), 18: (2, 0), 19: (1, 2)}


class LineChecker:
    """Feed it the lines of a file in order: check(line) returns a Grbl error code or None.

    Like the controller, a rejected line changes nothing, so the next arc still starts from the
    end of the last accepted move. A position that can't be known from the file is None.
    """

    def __init__(self):
        self.pos = [None, None, None]
        self.motion = 0
        self.plane = 17
        self.scale = 1.0
        self.absolute = True

    def check(self, line):
        s = re.sub(r"\s", "", line).upper().replace("%", "")
        if not s or s[0] in "$[":
            return None
        gs, vals, groups = [], {}, set()
        i = 0
        while i < len(s):
            letter = s[i]
            if not "A" <= letter <= "Z":
                return 1
            m = _NUMBER.match(s, i + 1)
            if not m:
                return 2
            v = float(m.group())
            i = m.end()
            if letter in "GM":
                v = round(v, 2)
                group = (_G if letter == "G" else _M).get(v)
                if group is None:
                    return 20
                if group in groups:
                    return 21
                groups.add(group)
                if letter == "G":
                    gs.append(v)
            elif letter not in _VALUES:
                return 20
            elif letter in vals:
                return 25
            elif v < 0 and letter in "FNPTS":
                return 4
            else:
                vals[letter] = v
        return self._apply(gs, vals)

    def _apply(self, gs, vals):
        motion, plane, scale, absolute = self.motion, self.plane, self.scale, self.absolute
        for g in gs:
            if g in (0, 1, 2, 3, 80) or 38 < g < 39:
                motion = g
            elif g in _PLANES:
                plane = g
            elif g in (20, 21):
                scale = 25.4 if g == 20 else 1.0
            elif g in (90, 91):
                absolute = g == 90
        axes = [a in vals for a in "XYZ"]
        other = [g for g in gs if g in (4, 10, 28, 28.1, 30, 30.1, 92, 92.1, 43.1, 49)]
        moves = any(axes) and not other
        pos = list(self.pos)
        if moves:
            for k, a in enumerate("XYZ"):
                if a in vals:
                    v = vals[a] * scale
                    pos[k] = v if absolute else (None if pos[k] is None else pos[k] + v)
        ijk = [a in vals for a in "IJK"]
        if moves and motion in (2, 3) and 53 not in gs:
            err = self._arc(pos, vals, ijk, _PLANES[plane], scale)
            if err:
                return err
        elif not other and (any(ijk) or "R" in vals):
            return 36
        self.motion, self.plane, self.scale, self.absolute = motion, plane, scale, absolute
        self.pos = pos
        if 53 in gs or 38 < motion < 39 or any(g in (10, 28, 30, 92, 92.1) or 54 <= g <= 59 for g in gs):
            self.pos = [None, None, None]  # depends on the machine's offsets or on the probe
        return None

    def _arc(self, end, vals, ijk, plane, scale):
        a, b = plane
        if not ("XYZ"[a] in vals or "XYZ"[b] in vals):
            return 32
        known = None not in (self.pos[a], self.pos[b], end[a], end[b])
        if "R" in vals:
            if any(ijk):
                return 36
            if known:
                d2 = (end[a] - self.pos[a]) ** 2 + (end[b] - self.pos[b]) ** 2
                if d2 == 0 and end == self.pos:
                    return 33
                if 4 * (vals["R"] * scale) ** 2 < d2 - 1e-4:
                    return 34
            return None
        if not (ijk[a] or ijk[b]):
            return 35
        if known:
            i, j = vals.get("IJK"[a], 0.0) * scale, vals.get("IJK"[b], 0.0) * scale
            r = math.hypot(i, j)
            off = abs(math.hypot(end[a] - self.pos[a] - i, end[b] - self.pos[b] - j) - r)
            if off > 0.5 or off > max(0.005, 0.001 * r):
                return 33
        return None
