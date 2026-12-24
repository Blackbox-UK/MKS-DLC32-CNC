"""The Pi's web page, for a PC or phone:  http://<Pi IP>/   Live job progress, camera and
G-code upload. The page itself is web/index.html.

Files go into the G-code folder ([files] dir) and show up in Files -> Pi on the touchscreen.
The page can only show the machine's status, list that folder and add to it: it can't start,
pause or stop a job, delete anything or send anything to the controller.

    GET /                        the page
    GET /api/status              what the machine is doing (status.py), read once a second by the page
    GET /api/program/<id>        the G-code of the program in the status, for the viewer (web/viewer.js)
    GET /api/files               [{"name", "size", "mtime"}, ...]
    PUT /api/files/<name>        the file as the request body; ?replace=1 to overwrite

Uploads use PUT so that another web site open in the same browser can't make them: a browser
asks this server first before sending a PUT across sites, and it doesn't agree.
"""
import glob
import json
import os
import shutil
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .screens.files import EXTS
from .status import program, status

MAX_SIZE = 200 << 20          # bytes in one file
KEEP_FREE = 200 << 20         # never fill the SD card further than this
CHUNK = 64 << 10
TMP_PREFIX = ".upload-"       # hidden, so a half-received file is never listed on the screen
BAD_CHARS = set('/\\:*?"<>|')

_WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
with open(os.path.join(_WEB, "viewer.js"), "rb") as _f:
    VIEWER = _f.read()
with open(os.path.join(_WEB, "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read().replace("@EXTS@", ",".join(EXTS))


class Refused(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def check_name(name):
    if not name or name.startswith(".") or name != name.strip() or len(name.encode("utf-8", "replace")) > 200 or \
            any(ch in BAD_CHARS or not ch.isprintable() for ch in name):
        raise Refused(400, "this file name can't be used, rename the file and try again")
    if not name.lower().endswith(EXTS):
        raise Refused(400, "not a G-code file name (" + " ".join(EXTS) + ")")
    return name


def list_files(root):
    out = []
    try:
        for e in os.scandir(root):
            if e.name.startswith(".") or not e.name.lower().endswith(EXTS):
                continue
            try:
                if e.is_file():
                    st = e.stat()
                    out.append({"name": e.name, "size": st.st_size, "mtime": int(st.st_mtime)})
            except OSError:
                pass
    except OSError:
        pass
    return sorted(out, key=lambda f: f["name"].lower())


def receive(root, name, stream, length, replace=False):
    """Save `length` bytes from `stream` as root/name. The name only appears once the whole
    file is safely on the card. Returns the path."""
    path = os.path.join(root, check_name(name))
    if length <= 0:
        raise Refused(400, "the file is empty")
    if length > MAX_SIZE:
        raise Refused(413, f"too big (the limit is {MAX_SIZE >> 20} MB)")

    def check_free_name():
        if os.path.isdir(path):
            raise Refused(400, "there is a folder with this name on the Pi")
        if os.path.exists(path) and not replace:
            raise Refused(409, "already on the Pi")

    check_free_name()
    os.makedirs(root, exist_ok=True)
    if shutil.disk_usage(root).free - length < KEEP_FREE:
        raise Refused(507, "not enough space left on the Pi")
    fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX, dir=root)
    try:
        with os.fdopen(fd, "wb") as f:
            left = length
            while left:
                data = stream.read(min(CHUNK, left))
                if not data:
                    raise ConnectionError("upload cut off")
                if b"\0" in data:
                    raise Refused(400, "this isn't a text file, so it can't be G-code")
                f.write(data)
                left -= len(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        check_free_name()
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


class _Body:
    """Counts what was read of the request body, so that the rest can be thrown away."""

    def __init__(self, f, length):
        self.f = f
        self.left = length

    def read(self, n):
        data = self.f.read(min(n, self.left))
        self.left -= len(data)
        return data


class FileServer:
    def __init__(self, root, port=80, host="", on_file=None, status=None, program=None):
        """on_file(path) is called from a server thread after each upload; status() returns what
        /api/status answers, program() the gcode.Job for the viewer or None."""
        self.port = port
        self.error = ""
        self.httpd = None
        for p in glob.glob(os.path.join(glob.escape(root), TMP_PREFIX + "*")):   # power cut during an upload
            try:
                os.unlink(p)
            except OSError:
                pass

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"
            timeout = 30      # seconds without any data: the sender has gone

            def log_message(self, *a):
                pass

            def _reply(self, code, body, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path in ("/", "/index.html"):
                    self._reply(200, PAGE.encode(), "text/html; charset=utf-8")
                elif path == "/api/status" and status is not None:
                    self._reply(200, json.dumps(status()).encode())
                elif path == "/viewer.js":
                    self._reply(200, VIEWER, "text/javascript; charset=utf-8")
                elif path.startswith("/api/program/") and program is not None:
                    job = program()
                    if job is None or path != "/api/program/" + job.id:
                        self.send_error(404)
                        return
                    self._reply(200, job.text().encode("utf-8", "replace"), "text/plain; charset=utf-8")
                elif path == "/api/files":
                    self._reply(200, json.dumps(list_files(root)).encode())
                else:
                    self.send_error(404)

            def do_PUT(self):
                url = urllib.parse.urlsplit(self.path)
                if not url.path.startswith("/api/files/"):
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers["Content-Length"])
                except (TypeError, ValueError):
                    self.send_error(411)
                    return
                name = urllib.parse.unquote(url.path[len("/api/files/"):])
                replace = urllib.parse.parse_qs(url.query).get("replace") == ["1"]
                body = _Body(self.rfile, max(0, length))
                try:
                    path = receive(root, name, body, length, replace)
                except Refused as e:
                    code, msg = e.code, str(e)
                except ConnectionError:
                    return
                except TimeoutError:
                    return
                except OSError as e:
                    code, msg = 500, f"the Pi couldn't save it: {e.strerror or e}"
                else:
                    code, msg = 200, "on the Pi"
                    if on_file is not None:
                        on_file(path)
                # a browser only shows the answer once it has sent everything
                try:
                    if length <= MAX_SIZE:
                        while body.left and body.read(CHUNK):
                            pass
                    self._reply(code, json.dumps({"message": msg}).encode())
                except OSError:
                    pass

        try:
            ThreadingHTTPServer.daemon_threads = True
            self.httpd = ThreadingHTTPServer((host, port), Handler)
        except OSError as e:
            self.error = f"Upload page: port {port}: {e.strerror or e}"
            return
        threading.Thread(target=self.httpd.serve_forever, name="files-http", daemon=True).start()

    def close(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()


def start_files(app):
    port = app.cfg.getint("web", "port")
    if not port:
        return None
    srv = FileServer(os.path.expanduser(app.cfg.get("files", "dir")), port, on_file=app.uploads.append,
                     status=lambda: status(app), program=lambda: (program(app) or (None,))[0])
    if srv.error:
        app.grbl.set_msg(srv.error, True)
        return None
    return srv
