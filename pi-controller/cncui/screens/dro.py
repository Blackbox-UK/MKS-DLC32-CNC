"""DRO: live X/Y/Z, zero / set each axis, machine status, job progress and job controls."""
import pygame

from .. import gfx
from .. import grbl as G
from ..gcode import fmt_duration
from ..grbl import PiJob
from ..ui import GAP, M, TOP, W
from . import Screen, fmt

ROW_H = 150
PANEL_W = 580
CARD_Y = TOP + 3 * (ROW_H + GAP)
CARD_H = 172
LOW_Y = CARD_Y + CARD_H + GAP
LOW_H = 1156 - LOW_Y
PREV_W = 440


class DroScreen(Screen):
    name, title, icon = "dro", "DRO", "dro"

    def draw(self, c, ui):
        g = self.grbl
        mv = g.can_move
        for a in range(3):
            y = TOP + a * (ROW_H + GAP)
            r = pygame.Rect(M, y, PANEL_W, ROW_H)
            gfx.inset(c, r, gfx.PANEL)
            gfx.text(c, "XYZ"[a], 96, gfx.ACCENT, r.x + 14, r.y, h=ROW_H - 24)
            col = gfx.TEXT if g.connected else gfx.DIM
            gfx.text(c, fmt(g.wpos[a]), 92, col, r.x + 96, r.y + 2, w=r.w - 114, h=ROW_H - 36, align="right")
            gfx.text(c, "Machine " + fmt(g.mpos[a]), 24, gfx.DIM, r.x + 96, r.bottom - 42, w=r.w - 114,
                     align="right", valign="top")
            # tap the number to type a position for this axis
            ui.add(f"set_{a}", (r.x + 90, r.y, r.w - 90, r.h), style="row", enabled=mv,
                   on_click=lambda a=a: self.set_axis(a))
            ui.add(f"zero_{a}", (M + PANEL_W + GAP, y, W - 2 * M - PANEL_W - GAP, ROW_H), "XYZ"[a], "zero",
                   enabled=mv, on_click=lambda a=a: g.send(f"G10 L20 P0 {'XYZ'[a]}0"), size=30, stack=True)
        self.draw_card(c, ui)
        self.draw_lower(c, ui)

    def set_axis(self, a):
        g = self.grbl
        self.app.numpad(f"Set {'XYZ'[a]} work position", fmt(g.wpos[a]),
                        lambda v: g.send(f"G10 L20 P0 {'XYZ'[a]}{v:.4f}"),
                        hint="The machine does not move. Sets where it is now.")

    # ---------------------------------------------------------------- status / job card
    def draw_card(self, c, ui, r=None):
        g = self.grbl
        r = r or pygame.Rect(M, CARD_Y, W - 2 * M, CARD_H)
        j = g.job
        x, w = r.x + 20, r.w - 40
        rm = g.remote
        if j is None and not g.sd_running and rm is not None and (rm.streaming or g.state in (G.ST_RUN, G.ST_HOLD)):
            gfx.inset(c, r, gfx.PANEL)
            gfx.text(c, f"PC sender  {rm.peer}", 28, gfx.TEXT, x, r.y + 12, w=w)
            el = (_now() - rm.stream_start) if rm.stream_start else 0
            gfx.text(c, f"{rm.stream_lines} lines   Elapsed {fmt_duration(el)}" +
                     (f"   {rm.errors} errors" if rm.errors else ""), 24, gfx.DIM, x, r.y + 56, w=w)
            gfx.text(c, f"Feed {g.feed:.0f} ({g.ov[0]}%)   Spindle {g.spindle:.0f} ({g.ov[2]}%)", 24, gfx.DIM, x,
                     r.y + 90, w=w)
            gfx.text(c, "Sent: " + rm.last_line, 22, gfx.YELLOW, x, r.y + 126, w=w)
            return
        if j is not None or g.sd_running:
            gfx.inset(c, r, gfx.PANEL)
            if j is not None:
                name, pct = j.job.name, j.progress * 100
                elapsed, left = j.elapsed, j.remaining
                ln = j.exec_line
                line_txt = j.job.lines[ln] if ln < j.job.total else ""
                line = f"Line {j.job.src_line[ln] if ln < j.job.total else j.job.total}: {line_txt}" if j.active \
                    else ""
            else:
                name, pct = g.sd_file.lstrip("/"), g.sd_pct
                elapsed = _now() - (g.sd_started or _now())
                left = elapsed * (100 - pct) / pct if pct > 1 else 0
                line = f"Line {g.sd_line}: {g.sd_line_text}" if g.sd_line else "SD card job"
            status_col = gfx.TEXT
            if j is not None and not j.active:
                status_col = gfx.GREEN if j.state == PiJob.DONE else gfx.lighten(gfx.RED, 60)
            gfx.text(c, name, 28, status_col, x, r.y + 12, w=w - 130)
            gfx.text(c, f"{pct:.1f}%", 28, gfx.TEXT, x + w - 130, r.y + 12, w=130, align="right")
            bar = pygame.Rect(x, r.y + 54, w, 20)
            fill = int(bar.w * max(0.0, min(100.0, pct)) / 100)
            gfx.vgradient(c, (bar.x, bar.y, bar.w, bar.h), gfx.darken(gfx.PANEL, 110), gfx.darken(gfx.PANEL, 30))
            if fill:
                fc = gfx.GREEN if (j is not None and j.state == PiJob.DONE) else gfx.ACCENT
                gfx.vgradient(c, (bar.x, bar.y, fill, bar.h), gfx.lighten(fc, 70), gfx.darken(fc, 40))
            if j is not None and not j.active:
                msg = "Finished" if j.state == PiJob.DONE else (j.error_msg or "Stopped")
                gfx.text(c, f"{msg} after {fmt_duration(j.elapsed)}", 24, status_col, x, r.y + 86, w=w - 150)
                ui.add("job_clear", (r.right - 150, r.y + 84, 132, 72), "OK", "check", on_click=g.dismiss_job,
                       size=26)
            else:
                info = f"Elapsed {fmt_duration(elapsed)}   Left ~{fmt_duration(left)}"
                if j is not None and j.card:
                    info += "   SD card"
                if j is not None and j.resent:
                    info += f"   Resent {j.resent}"
                if j is not None and j.copying:
                    info = "Copying to the DLC32's SD card" + (f"   Resent {j.resent}" if j.resent else "")
                    line = "Nothing moves yet. The job starts when the copy is checked."
                if j is not None and j.state == PiJob.PAUSED:
                    info = "A line was rejected. Press Stop."
                gfx.text(c, info, 24, gfx.DIM, x, r.y + 86, w=w)
                col = gfx.lighten(gfx.RED, 60) if (j is not None and j.state == PiJob.PAUSED) else gfx.YELLOW
                text = j.error_msg if (j is not None and j.state == PiJob.PAUSED) else line
                gfx.text(c, text, 22, col, x, r.y + 124, w=w)
            return
        if g.state == G.ST_ALARM and g.connected:
            base = gfx.darken(gfx.RED, 150)
            gfx.inset(c, r, base)
            gfx.text(c, "Alarm: unlock or home", 30, gfx.TEXT, x, r.y + 14, w=w)
            detail = g.msg if g.msg_err else "Check the machine, then Unlock or Home."
            for i, ln in enumerate(_wrap(detail, 24, w)[:2]):
                gfx.text(c, ln, 24, gfx.lighten(gfx.RED, 110), x, r.y + 64 + i * 34, w=w)
            return
        gfx.inset(c, r, gfx.PANEL)
        sp = (f"Spindle {g.spindle:.0f} rpm" + (" CCW" if g.spindle_ccw else "")) if g.spindle_on else "Spindle off"
        gfx.text(c, f"Feed {g.feed:.0f} mm/min", 26, gfx.DIM, x, r.y + 14, w=w // 2)
        gfx.text(c, sp, 26, gfx.DIM, x + w // 2, r.y + 14, w=w // 2, align="right")
        gfx.text(c, f"Overrides  feed {g.ov[0]}%  rapid {g.ov[1]}%  spindle {g.ov[2]}%", 22, gfx.DIM, x,
                 r.y + 56, w=w)
        gfx.text(c, g.modal or "", 22, gfx.DIM, x, r.y + 92, w=w)
        flags = []
        if g.flood:
            flags.append("Flood")
        if g.mist:
            flags.append("Mist")
        if g.pins:
            flags.append("Pins " + g.pins)
        if self.app.loaded is not None:
            flags.append("File: " + self.app.loaded.name)
        gfx.text(c, "   ".join(flags), 22, gfx.YELLOW, x, r.y + 128, w=w)

    # ---------------------------------------------------------------- preview and buttons
    def draw_lower(self, c, ui):
        g = self.grbl
        j = g.job
        prev = pygame.Rect(M, LOW_Y, PREV_W, LOW_H)
        pc_job = j is None and g.remote is not None and g.job_active
        job = j.job if j is not None else (None if (pc_job or g.sd_running) else self.app.loaded)
        done = j.exec_seg if (j is not None and j.active) else (len(job.segs) if (j and j.state == PiJob.DONE) else None)
        title = "" if job else ("SD card job: no preview" if g.sd_running else
                                ("Job from the PC: no preview" if g.remote is not None and g.job_active
                                 else "No file loaded"))
        self.app.preview.draw(c, prev, job, g.wpos if g.connected else None, done, title)
        bx = M + PREV_W + GAP
        bw = W - M - bx
        bh = (LOW_H - 3 * GAP) // 4
        ys = [LOW_Y + i * (bh + GAP) for i in range(4)]
        half = (bw - GAP) // 2
        if g.job_active:
            pi = j is not None and j.active
            hold = g.state in (G.ST_HOLD, G.ST_DOOR) or (pi and j.state == PiJob.PAUSED)
            if hold:
                ui.add("resume", (bx, ys[0], bw, bh), "Resume", "play", gfx.GREEN, size=28,
                       enabled=not (pi and j.state == PiJob.PAUSED),
                       on_click=g.resume_job if pi else lambda: g.realtime(G.RT_RESUME))
            else:
                ui.add("pause", (bx, ys[0], bw, bh), "Pause", "pause", gfx.ORANGE, size=28,
                       enabled=not (pi and j.copying),
                       on_click=lambda: g.realtime(G.RT_HOLD))
            ui.add("stop", (bx, ys[1], bw, bh), "Stop", "stop", gfx.RED, size=28,
                   on_click=lambda: self.app.confirm("Stop the job?", "The machine stops, the spindle turns off and "
                                                     "the job ends. It cannot be resumed.", "Stop", gfx.RED,
                                                     g.stop_job, icon="stop"))
            ui.add("f_minus", (bx, ys[2], half, bh), "F-", sub=f"{g.ov[0]}%", repeat=True, size=30,
                   on_click=lambda: g.realtime(G.RT_FEED_MINUS10))
            ui.add("f_plus", (bx + half + GAP, ys[2], half, bh), "F+", repeat=True, size=30,
                   on_click=lambda: g.realtime(G.RT_FEED_PLUS10))
            ui.add("s_minus", (bx, ys[3], half, bh), "S-", sub=f"{g.ov[2]}%", repeat=True, size=30,
                   on_click=lambda: g.realtime(G.RT_SPIN_MINUS10))
            ui.add("s_plus", (bx + half + GAP, ys[3], half, bh), "S+", repeat=True, size=30,
                   on_click=lambda: g.realtime(G.RT_SPIN_PLUS10))
            return
        alarm = g.connected and g.state == G.ST_ALARM
        ok = g.connected and g.state in (G.ST_IDLE, G.ST_ALARM)
        ui.add("home", (bx, ys[0], bw, bh), "Home", "home", gfx.BUTTON, enabled=ok, size=28,
               on_click=lambda: g.send("$H"))
        ui.add("unlock", (bx, ys[1], bw, bh), "Unlock", "unlock", gfx.ORANGE if alarm else gfx.BUTTON,
               enabled=alarm, size=28, on_click=lambda: g.send("$X"))
        ui.add("zero_all", (bx, ys[2], bw, bh), "Zero XYZ", "zero", enabled=g.can_move, size=26,
               on_click=lambda: self.app.confirm("Zero all axes?", "Sets the work origin X0 Y0 Z0 where the tool "
                                                 "is now.", "Zero", gfx.GREEN,
                                                 lambda: g.send("G10 L20 P0 X0 Y0 Z0"), icon="zero"))
        ui.add("goto0", (bx, ys[3], bw, bh), "Go to 0", "target", enabled=g.can_move, size=26,
               on_click=lambda: self.app.jog_screen().ask_goto_zero())

    def encoder(self, steps, pressed):
        g = self.grbl
        if g.job_active and steps:
            b = G.RT_FEED_PLUS1 if steps > 0 else G.RT_FEED_MINUS1
            for _ in range(min(abs(steps), 10)):
                g.realtime(b)


def _now():
    import time

    return time.monotonic()


def _wrap(t, size, w):
    from ..ui import wrap

    return wrap(t, size, w)
