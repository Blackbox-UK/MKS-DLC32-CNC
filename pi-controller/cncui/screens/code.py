"""Code: G-code console (sent / received), the job's current line, keyboard to send anything."""
import pygame

from .. import gfx
from .. import grbl as G
from ..ui import GAP, M, TOP, W
from . import Screen

LINE_H = 32
LOG_H = 760
BH = 70


class CodeScreen(Screen):
    name, title, icon = "code", "Code", "console"

    def __init__(self, app):
        super().__init__(app)
        self.off = 0          # pixels scrolled up from the newest line
        self.follow = True
        self.seen = 0

    def scroll(self, dy):
        n = len(self.grbl.log)
        mx = max(0, n * LINE_H - (LOG_H - 16))
        # dy > 0 means "show newer"
        self.off = max(0, min(mx, self.off - dy))

    def draw(self, c, ui):
        g = self.grbl
        box = pygame.Rect(M, TOP, W - 2 * M, LOG_H)
        gfx.inset(c, box, gfx.CONSOLE)
        area = box.inflate(-16, -16)
        log = list(g.log)
        total = len(log) * LINE_H
        if g.log_seq != self.seen:
            if self.off > 0:  # keep the view still while reading older lines
                self.off += (g.log_seq - self.seen) * LINE_H
            self.seen = g.log_seq
        mx = max(0, total - area.h)
        self.off = max(0, min(self.off, mx))
        # ScrollArea works in "content offset from top"; convert
        ui.area("log", area, total, lambda: mx - self.off, lambda v: setattr(self, "off", mx - v))
        clip = c.get_clip()
        c.set_clip(area)
        top = mx - self.off
        first = top // LINE_H
        for i in range(first, min(len(log), first + area.h // LINE_H + 2)):
            kind, text = log[i]
            y = area.y + i * LINE_H - top
            if total < area.h:
                y += area.h - total  # newest at the bottom
            col = {G.LOG_TX: gfx.ACCENT, G.LOG_ERR: gfx.lighten(gfx.RED, 60), G.LOG_INFO: gfx.YELLOW}.get(kind, gfx.TEXT)
            prefix = {G.LOG_TX: "> ", G.LOG_RX: "< ", G.LOG_ERR: "< ", G.LOG_INFO: "# "}[kind]
            gfx.text(c, prefix + text, 22, col, area.x + 6, y, w=area.w - 12, h=LINE_H)
        c.set_clip(clip)
        if self.off > 0:
            ui.add("log_end", (box.right - 100, box.bottom - 92, 84, 76), "", "down", on_click=self._to_end)

        # current job line
        jr = pygame.Rect(M, box.bottom + GAP, W - 2 * M, 80)
        gfx.inset(c, jr, gfx.PANEL)
        j = g.job
        if j is not None and j.active:
            i = min(j.exec_line, j.job.total - 1)
            t = "Copying to the DLC32's SD card" if j.copying else f"Line {j.job.src_line[i]}: {j.job.lines[i]}"
            col = gfx.YELLOW
        elif g.sd_line:
            t, col = f"Line {g.sd_line}: {g.sd_line_text}", gfx.YELLOW
        elif g.sd_running:
            t, col = f"SD job {g.sd_pct:.1f}% (line not reported)", gfx.DIM
        else:
            t, col = "No job running", gfx.DIM
        gfx.text(c, t, 24, col, jr.x + 18, jr.y, w=jr.w - 36, h=jr.h)

        y = jr.bottom + GAP
        ok = g.connected
        bw = (W - 2 * M - GAP) * 2 // 3
        ui.add("kbd", (M, y, bw, BH), "Send a command", "keyboard", enabled=ok, size=26,
               on_click=lambda: self.app.keyboard("Send to the controller", "", self.app.send_user_command,
                                                  mode="gcode", ok_label="Send"))
        ui.add("clear", (M + bw + GAP, y, W - 2 * M - bw - GAP, BH), "Clear", "trash", size=26,
               on_click=g.clear_log)
        y += BH + GAP
        quick = [("$$", "$$"), ("$#", "$#"), ("$G", "$G"), ("$I", "$I"), ("?", "?")]
        bw = (W - 2 * M - (len(quick) - 1) * GAP) // len(quick)
        for i, (lab, cmd) in enumerate(quick):
            ui.add(f"q{i}", (M + i * (bw + GAP), y, bw, 1156 - y), lab, enabled=ok, size=28,
                   on_click=lambda cmd=cmd: self.app.send_user_command(cmd))

    def _to_end(self):
        self.off = 0
