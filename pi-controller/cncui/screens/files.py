"""Files: G-code on the Pi (and USB sticks) streamed from the Pi, or on the DLC32's SD card."""
import os
import threading

import pygame

from .. import gcode, gfx
from ..grbl import error_text
from ..ui import GAP, M, TOP, W
from . import Screen
from .setup import pi_ip

EXTS = (".nc", ".gcode", ".gc", ".ngc", ".tap", ".cnc", ".g", ".ncc", ".txt", ".nc1")
ROW = 72
LIST_Y = TOP + 80 + GAP + 44
LIST_H = 8 * ROW + 8
DET_Y = LIST_Y + LIST_H + GAP
RUN_H = 88
DET_H = 1156 - RUN_H - GAP - DET_Y


def human_size(n):
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


class FilesScreen(Screen):
    name, title, icon = "files", "Files", "files"

    def __init__(self, app):
        super().__init__(app)
        self.source = "pi"
        self.root = os.path.expanduser(app.cfg.get("files", "dir"))
        self.usb_root = app.cfg.get("files", "usb")
        self.cwd = None      # None = top level (G-code folder + USB sticks)
        self.entries = []    # (kind, name, path, size) kind: dir, file, usb, up
        self.off = 0
        self.sel = None      # path (Pi) or name (SD)
        self.sd_seen = -1
        self._load_id = 0    # the newest load; older ones still running are ignored
        self.address = ""    # of the upload page

    # ---------------------------------------------------------------- listing
    def on_show(self):
        ip = pi_ip() if self.app.file_server is not None else ""
        self.address = ip if ip[:1].isdigit() else ""
        if self.source == "pi":
            self.refresh()
        elif not self.grbl.sd_files and self.grbl.connected and not self.grbl.job_active:
            self.grbl.send("$SD/List", quiet=True)

    def usb_mounts(self):
        out = []
        if os.path.isdir(self.usb_root):
            for d in sorted(os.listdir(self.usb_root)):
                p = os.path.join(self.usb_root, d)
                if not os.path.isdir(p):
                    continue
                if os.path.ismount(p):
                    out.append(p)
                else:  # /media/<user>/<label> (desktop automount)
                    try:
                        out += [os.path.join(p, e) for e in sorted(os.listdir(p)) if
                                os.path.ismount(os.path.join(p, e))]
                    except OSError:
                        pass
        return out

    def refresh(self):
        e = []
        if self.cwd is None:
            os.makedirs(self.root, exist_ok=True) if not os.path.exists(self.root) else None
            for p in self.usb_mounts():
                e.append(("usb", "USB: " + os.path.basename(p), p, 0))
            e += self._scan(self.root)
        else:
            e.append(("up", "..", os.path.dirname(self.cwd), 0))
            e += self._scan(self.cwd)
        self.entries = e
        self.off = 0

    def _scan(self, d):
        dirs, files = [], []
        try:
            for name in sorted(os.listdir(d), key=str.lower):
                if name.startswith("."):
                    continue
                p = os.path.join(d, name)
                if os.path.isdir(p):
                    dirs.append(("dir", name, p, 0))
                elif name.lower().endswith(EXTS):
                    try:
                        files.append(("file", name, p, os.path.getsize(p)))
                    except OSError:
                        pass
        except OSError:
            pass
        return dirs + files

    def at_top(self, path):
        return path is None or os.path.normpath(path) == os.path.normpath(self.root) or path in self.usb_mounts()

    def open_dir(self, path):
        self.cwd = path
        self.sel = None
        self.refresh()

    def go_up(self):
        if self.cwd is None:
            return
        if self.at_top(self.cwd):
            self.cwd = None
        else:
            self.cwd = os.path.dirname(self.cwd)
        self.refresh()

    def select_file(self, path):
        self.sel = path
        loaded = self.app.loaded
        if loaded is not None and loaded.path == path and not loaded.changed():
            return
        self.load(path)

    def load(self, path):
        self.app.loading = path
        self._load_id += 1
        me = self._load_id
        if self.app.loaded is not None and self.app.loaded.path == path:
            self.app.loaded = None      # the old contents must not be shown or run any more
        rapid = max(self.grbl.setting_float(110, 0), self.grbl.setting_float(111, 0)) or 1500.0

        def work():
            job = gcode.load(path, rapid_rate=rapid)
            if me == self._load_id:
                self.app.loaded = job
                self.app.loading = None
                self.grbl._changed()

        threading.Thread(target=work, daemon=True).start()

    def file_arrived(self, path):
        """The upload page saved this file (called on the UI thread)."""
        if self.source == "pi":
            off = self.off
            self.refresh()
            self.off = off
            self.scroll(0)
        loaded = self.app.loaded
        if self.app.loading == path:
            self.load(path)
        elif loaded is not None and loaded.path == path:
            if self.grbl.job_active:
                self.app.loaded = None   # don't slow a running job down: read it when it is tapped
            else:
                self.load(path)

    def reload_changed(self, job):
        """True (and reads it again) if the file on disk is no longer the one that was checked."""
        if self.app.loaded is job and not job.changed():
            return False
        if self.app.loaded is job:
            self.load(job.path)
        self.grbl.set_msg("The file has changed: check it, then press Run again", True)
        return True

    def rows(self):
        if self.source == "pi":
            return self.entries
        return [("sdfile", n.lstrip("/"), n, s) for n, s in self.grbl.sd_files]

    def tap(self, x, y):
        i = int(y // ROW)
        rows = self.rows()
        if not 0 <= i < len(rows):
            return
        kind, name, path, size = rows[i]
        if kind in ("dir", "usb"):
            self.open_dir(path)
        elif kind == "up":
            self.go_up()
        elif kind == "file":
            self.select_file(path)
        elif kind == "sdfile":
            self.sel = path

    def scroll(self, dy):
        self.off = max(0, min(self.off + dy, max(0, len(self.rows()) * ROW - LIST_H)))

    # ---------------------------------------------------------------- drawing
    def draw(self, c, ui):
        g = self.grbl
        if g.sd_files_seq != self.sd_seen:
            self.sd_seen = g.sd_files_seq
            if self.source == "sd":
                self.sel = None
                self.off = 0
        bw = (W - 2 * M - 3 * GAP) // 4
        ui.add("src_pi", (M, TOP, bw, 80), "Pi", "files", selected=self.source == "pi", size=28,
               on_click=lambda: self._source("pi"))
        ui.add("src_sd", (M + bw + GAP, TOP, bw, 80), "SD card", "sdcard", selected=self.source == "sd", size=24,
               on_click=lambda: self._source("sd"))
        ui.add("up", (M + 2 * (bw + GAP), TOP, bw, 80), "Up", "folder_up", size=26,
               enabled=self.source == "pi" and self.cwd is not None, on_click=self.go_up)
        ui.add("refresh", (M + 3 * (bw + GAP), TOP, bw, 80), "", "refresh",
               enabled=self.source == "pi" or (g.connected and not g.job_active), on_click=self._refresh)
        if self.source == "pi":
            home = os.path.expanduser("~")
            where = os.path.normpath(self.cwd if self.cwd is not None else self.root)
            if where.startswith(home):
                where = "~" + where[len(home):]
            if self.cwd is None:
                where += "  +  USB sticks"
        else:
            where = "DLC32 SD card" + ("  (loading…)" if g.sd_files_loading else "")
        gfx.text(c, where, 22, gfx.DIM, M + 6, TOP + 80 + GAP, w=W - 2 * M - 12, h=40)

        box = pygame.Rect(M, LIST_Y, W - 2 * M, LIST_H)
        gfx.inset(c, box, gfx.PANEL)
        rows = self.rows()
        area = box.inflate(-8, -8)
        ui.area("files", area, len(rows) * ROW, lambda: self.off, lambda v: setattr(self, "off", v), self.tap)
        clip = c.get_clip()
        c.set_clip(area)
        first = self.off // ROW
        for i in range(first, min(len(rows), first + LIST_H // ROW + 2)):
            kind, name, path, size = rows[i]
            y = area.y + i * ROW - self.off
            rr = pygame.Rect(area.x, y + 2, area.w, ROW - 4)
            sel = path == self.sel
            if sel:
                gfx.bevel(c, rr, gfx.ACCENT, r=10)
            ic = {"dir": "files", "usb": "usb", "up": "folder_up", "file": "file", "sdfile": "file"}[kind]
            col = gfx.WHITE if sel else gfx.TEXT
            gfx.icon(c, ic, 36, gfx.WHITE if sel else (gfx.ACCENT if kind != "file" and kind != "sdfile" else
                                                         gfx.DIM), rr.x + 34, rr.centery)
            gfx.text(c, name, 26, col, rr.x + 66, rr.y, w=rr.w - 66 - 130, h=rr.h)
            if size:
                gfx.text(c, human_size(size), 22, gfx.WHITE if sel else gfx.DIM, rr.right - 130, rr.y, w=118,
                         h=rr.h, align="right")
            if i < len(rows) - 1 and not sel:
                c.fill(gfx.darken(gfx.PANEL, 50), (rr.x + 12, rr.bottom + 1, rr.w - 24, 1))
        if not rows:
            msg = "No G-code files" if self.source == "pi" else (
                "Loading…" if g.sd_files_loading else "No files (tap refresh)")
            gfx.text(c, msg, 24, gfx.DIM, area.x, area.y, w=area.w, h=area.h, align="center")
        c.set_clip(clip)
        if len(rows) * ROW > area.h:  # scroll bar
            frac = area.h / (len(rows) * ROW)
            bh = max(40, int(area.h * frac))
            by = area.y + int((area.h - bh) * self.off / max(1, len(rows) * ROW - area.h))
            c.fill(gfx.lighten(gfx.PANEL, 40), (area.right - 6, by, 4, bh))

        self.draw_details(c, ui)

    def _source(self, s):
        self.source = s
        self.sd_seen = self.grbl.sd_files_seq
        self.off = 0
        self.sel = None
        self.on_show()

    def _refresh(self):
        if self.source == "pi":
            self.refresh()
        else:
            self.sel = None
            self.grbl.send("$SD/List")

    def draw_details(self, c, ui):
        g = self.grbl
        app = self.app
        pw = 300
        prev = pygame.Rect(M, DET_Y, pw, DET_H)
        info = pygame.Rect(M + pw + GAP, DET_Y, W - 2 * M - pw - GAP, DET_H)
        gfx.inset(c, info, gfx.PANEL)
        x, w = info.x + 16, info.w - 32
        job = None
        if self.source == "pi" and self.sel:
            job = app.loaded if (app.loaded is not None and app.loaded.path == self.sel) else None
            app.preview.draw(c, prev, job, None, None, "Reading…" if app.loading == self.sel else "")
            if job is not None:
                lines = [job.name, f"{human_size(job.size)}, {job.total} lines"]
                if job.bounds:
                    b = job.bounds
                    lines.append(f"X {b[0]:.1f} to {b[3]:.1f}")
                    lines.append(f"Y {b[1]:.1f} to {b[4]:.1f}")
                    lines.append(f"Z {b[2]:.1f} to {b[5]:.1f}")
                lines.append(f"About {gcode.fmt_duration(job.est_seconds)}")
                if job.error:
                    lines.append(job.error)
                if job.reject:
                    i, code = job.reject
                    lines[2:] = [f"Can't run: line {job.src_line[i]}, error {code}", error_text(code)]
                for i, t in enumerate(lines):
                    col = gfx.lighten(gfx.RED, 60) if job.reject and i >= len(lines) - 2 else gfx.DIM
                    gfx.text(c, t, 26 if i == 0 else 22, gfx.TEXT if i == 0 else col, x, info.y + 14 + i * 38, w=w)
        elif self.source == "sd" and self.sel:
            app.preview.draw(c, prev, None, None, None, "No preview")
            size = next((s for n, s in g.sd_files if n == self.sel), 0)
            gfx.text(c, self.sel.lstrip("/"), 26, gfx.TEXT, x, info.y + 14, w=w)
            gfx.text(c, human_size(size), 22, gfx.DIM, x, info.y + 52, w=w)
            gfx.text(c, "Runs on the DLC32 from", 22, gfx.DIM, x, info.y + 90, w=w)
            gfx.text(c, "its own SD card.", 22, gfx.DIM, x, info.y + 120, w=w)
        else:
            app.preview.draw(c, prev, None, None, None, "Select a file")
            gfx.text(c, "Tap a file to see it.", 22, gfx.DIM, x, info.y + 14, w=w)
            if self.source == "pi" and self.address:
                port = app.file_server.port
                gfx.text(c, "Send files from a PC:", 22, gfx.DIM, x, info.y + 66, w=w)
                gfx.text(c, f"http://{self.address}" + ("" if port == 80 else f":{port}"), 26, gfx.TEXT, x,
                         info.y + 98, w=w)

        ok = g.can_move and ((self.source == "pi" and job is not None and job.total > 0 and not job.reject) or
                             (self.source == "sd" and bool(self.sel)))
        label = "Run"
        ui.add("run", (M, 1156 - RUN_H, W - 2 * M, RUN_H), label, "play", gfx.GREEN, enabled=ok, size=32,
               on_click=self.ask_run)

    def ask_run(self):
        g = self.grbl
        if self.source == "pi":
            job = self.app.loaded
            if job is None or self.reload_changed(job):
                return

            def go():
                if self.reload_changed(job):
                    return
                if g.start_job(job):
                    self.app.show_name("dro")

            self.app.confirm("Run this file?", f"{job.name}\n{job.total} lines, about "
                             f"{gcode.fmt_duration(job.est_seconds)}. Check the tool, the work zero and that "
                             f"the spindle is safe to start.", "Run", gfx.GREEN, go, icon="play")
        else:
            name = self.sel

            def go():
                g.send("$SD/Run=" + (name if name.startswith("/") else "/" + name))
                self.app.show_name("dro")

            self.app.confirm("Run this file?", f"{name.lstrip('/')} from the DLC32's SD card. Check the tool, the "
                             f"work zero and that the spindle is safe to start.", "Run", gfx.GREEN, go, icon="play")
