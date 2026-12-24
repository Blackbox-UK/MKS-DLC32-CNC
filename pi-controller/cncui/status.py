"""Read-only status feed for the remote monitor:  GET http://<Pi IP>:8081/api/status

JSON built from what the Pi already knows from its own status polling, so it adds nothing
to the serial link. GET only; nothing here can send anything to the controller.
Schema: remote-monitor/docs/PI_STATUS_FEED.md.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from . import grbl as G
from .grbl import PiJob


def _r(v, n=3):
    return round(float(v), n)


def program(app):
    """(gcode.Job, line number being run or None, finished) of the program to look at: the running
    or last job, or else the file opened on the touchscreen. None if we don't have it."""
    g, j, loaded = app.grbl, app.grbl.job, app.loaded
    if j is not None and (j.active or loaded is None or loaded is j.job):
        n = j.job.src_line
        return j.job, n[min(j.exec_line, len(n) - 1)] if n and not j.copying else None, j.state == PiJob.DONE
    if loaded is None or g.sd_running or (g.remote is not None and g.remote.streaming):
        return None
    return loaded, None, False


def status(app):
    g = app.grbl
    state_word, _, sub = (g.state_text if g.connected else "Unknown").partition(":")
    if state_word in ("", "----"):
        state_word = "Unknown"
    alarm = None
    if g.connected and g.state == G.ST_ALARM:
        code = g.alarm_code
        alarm = {"code": code, "text": G.alarm_text(code) if code else "Unlock or home"}
    hold = g.state in (G.ST_HOLD, G.ST_DOOR)
    job = None
    j = g.job
    rm = g.remote
    if j is not None:
        n = j.job.total
        ln = j.exec_line
        running = j.active
        job = {
            "source": "dlc32-sd" if j.card else "pi",
            "state": "sending" if (j.copying and running) else "paused" if (j.state == PiJob.RUNNING and hold) else j.state,
            "file": j.job.name,
            "line": j.job.src_line[ln] if (running and ln < n and not j.copying) else None,
            "lines": (j.job.src_line[-1] if j.job.src_line else n) or None,
            "text": j.job.lines[ln] if (running and ln < n and not j.copying) else "",
            "pct": _r(j.progress * 100, 1),
            "elapsed": _r(j.elapsed, 1),
            "remaining": None if j.copying else _r(j.remaining, 1) if running else (0.0 if j.state == PiJob.DONE else None),
            "errors": j.errors,
            "error": j.error_msg,
            "peer": None,
        }
    elif g.sd_running:
        el = time.monotonic() - (g.sd_started or time.monotonic())
        pct = g.sd_pct
        job = {
            "source": "dlc32-sd", "state": "paused" if hold else "running", "file": g.sd_file.lstrip("/").split("/")[-1],
            "line": g.sd_line or None, "lines": None, "text": g.sd_line_text or "", "pct": _r(pct, 1),
            "elapsed": _r(el, 1), "remaining": _r(el * (100 - pct) / pct, 1) if pct > 1 else None,
            "errors": 0, "error": "", "peer": None,
        }
    elif rm is not None and (rm.streaming or g.state in (G.ST_RUN, G.ST_HOLD)):
        el = (time.monotonic() - rm.stream_start) if rm.stream_start else 0.0
        job = {
            "source": "pc", "state": "paused" if hold else "running", "file": "", "line": None, "lines": None,
            "text": rm.last_line, "pct": None, "elapsed": _r(el, 1), "remaining": None, "errors": rm.errors, "error": "",
            "peer": rm.peer,
        }
    prog = program(app)
    if prog is not None:
        prog = {"id": prog[0].id, "name": prog[0].name, "line": prog[1], "done": prog[2]}
    cam_srv = getattr(app, "camera_server", None)
    camera = None
    if cam_srv is not None and not cam_srv.error:
        camera = {"snapshot_port": cam_srv.port, "snapshot_path": "/snapshot.jpg"}
    return {
        "app": "cncui",
        "version": __version__,
        "time": round(time.time(), 2),
        "link": "online" if g.connected else "offline",
        "firmware": g.version or "",
        "state": state_word,
        "substate": sub,
        "wpos": [_r(v) for v in g.wpos],
        "mpos": [_r(v) for v in g.mpos],
        "feed": _r(g.feed, 1),
        "spindle": _r(g.spindle, 1),
        "ov": list(g.ov),
        "spindle_on": bool(g.spindle_on),
        "spindle_ccw": bool(g.spindle_ccw),
        "flood": bool(g.flood),
        "mist": bool(g.mist),
        "pins": g.pins or "",
        "alarm": alarm,
        "message": g.msg or "",
        "estop": g.estop,
        "job": job,
        "program": prog,
        "camera": camera,
    }


class StatusServer:
    def __init__(self, app, port=8081, host=""):
        self.port = port
        self.error = ""
        self.httpd = None

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.split("?")[0].rstrip("/") != "/api/status":
                    self.send_error(404)
                    return
                body = json.dumps(status(app)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        try:
            ThreadingHTTPServer.daemon_threads = True
            self.httpd = ThreadingHTTPServer((host, port), Handler)
        except OSError as e:
            self.error = f"Status feed: port {port}: {e.strerror or e}"
            return
        threading.Thread(target=self.httpd.serve_forever, name="status-http", daemon=True).start()

    def close(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()


def start_status(app):
    port = app.cfg.getint("status", "port")
    if not port:
        return None
    srv = StatusServer(app, port)
    if srv.error:
        app.grbl.set_msg(srv.error, True)
        return None
    return srv
