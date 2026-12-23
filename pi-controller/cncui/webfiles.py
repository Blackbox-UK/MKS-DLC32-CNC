"""Web page to put G-code on the Pi from a PC or phone:  http://<Pi IP>/

Files go into the G-code folder ([files] dir) and show up in Files -> Pi on the touchscreen.
The page can only list that folder and add to it: it can't start a job, delete anything or
send anything to the controller.

    GET /                        the page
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

MAX_SIZE = 200 << 20          # bytes in one file
KEEP_FREE = 200 << 20         # never fill the SD card further than this
CHUNK = 64 << 10
TMP_PREFIX = ".upload-"       # hidden, so a half-received file is never listed on the screen
BAD_CHARS = set('/\\:*?"<>|')

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>CNC files</title><style>
*{box-sizing:border-box}
body{margin:0 auto;padding:24px 16px;max-width:720px;background:#15181c;color:#e8eaed;
font:17px/1.45 system-ui,"Segoe UI",Roboto,sans-serif}
h1{font-size:26px;margin:0 0 16px}h2{font-size:19px;margin:32px 0 8px}
#drop{display:block;border:2px dashed #5b6672;border-radius:12px;padding:36px 16px;text-align:center;
background:#1e2329;cursor:pointer}
#drop.over,#drop:focus-within{border-color:#4aa8ff;background:#22303d}
#drop b{display:block;font-size:20px}
#pick{position:absolute;opacity:0;width:1px;height:1px}
.dim{color:#a3adb8}.ok{color:#6fdc8c}.err{color:#ff8f8f}
#log div{padding:8px 2px;overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse}td{padding:9px 6px;border-top:1px solid #323941}
td:first-child{overflow-wrap:anywhere}td+td{text-align:right;white-space:nowrap;color:#a3adb8}
</style></head><body>
<h1>Send G-code to the CNC</h1>
<label id="drop"><b>Choose files</b><span class="dim">or drop them here</span>
<input id="pick" type="file" multiple accept="@EXTS@"></label>
<div id="log" role="status"></div>
<p class="dim">Files show up on the touchscreen under Files, Pi. Jobs are started there, not from this page.</p>
<h2>On the Pi</h2><table><tbody id="list"></tbody></table>
<script>
const $ = id => document.getElementById(id);
const size = n => n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : n >= 1024 ? Math.round(n / 1024) + " KB" : n + " B";
let names = new Set(), queue = Promise.resolve();

async function list() {
  try {
    const r = await fetch("/api/files", {cache: "no-store"});
    if (!r.ok) throw 0;
    const files = await r.json();
    names = new Set(files.map(f => f.name));
    $("list").replaceChildren(...files.map(f => {
      const tr = document.createElement("tr");
      for (const t of [f.name, size(f.size), new Date(f.mtime * 1000).toLocaleString([], {dateStyle: "medium", timeStyle: "short"})])
        tr.insertCell().textContent = t;
      return tr;
    }));
    if (!files.length) $("list").insertRow().insertCell().textContent = "No G-code files yet";
  } catch (e) {
    $("list").replaceChildren();
    $("list").insertRow().insertCell().textContent = "Can't reach the Pi. Reload the page to try again.";
  }
}

function put(file, replace, line) {
  return new Promise(done => {
    const x = new XMLHttpRequest();
    x.open("PUT", "/api/files/" + encodeURIComponent(file.name) + (replace ? "?replace=1" : ""));
    x.upload.onprogress = e => {
      if (e.lengthComputable) line.textContent = file.name + ": " + Math.floor(100 * e.loaded / e.total) + "%";
    };
    x.onload = () => {
      let m = "";
      try { m = JSON.parse(x.responseText).message; } catch (e) {}
      done([x.status, m || "error " + x.status]);
    };
    x.onerror = () => done([0, "the connection to the Pi was lost, so the file was not saved"]);
    x.send(file);
  });
}

async function send(file) {
  const line = document.createElement("div");
  line.textContent = file.name + ": waiting";
  $("log").append(line);
  await list();
  let replace = false, st = 409, msg = "";
  while (st === 409) {
    if (names.has(file.name) && !replace) {
      if (!confirm(file.name + " is already on the Pi. Replace it?")) {
        line.textContent = file.name + ": not sent, the one on the Pi was kept";
        return;
      }
      replace = true;
    }
    [st, msg] = await put(file, replace, line);
    if (st === 409) {
      if (replace) break;
      names.add(file.name);
    }
  }
  line.className = st === 200 ? "ok" : "err";
  line.textContent = file.name + ": " + msg;
  await list();
}

function add(files) { for (const f of [...files]) queue = queue.then(() => send(f)); }
$("pick").onchange = e => { add(e.target.files); e.target.value = ""; };
addEventListener("dragover", e => { e.preventDefault(); $("drop").classList.add("over"); });
addEventListener("dragleave", e => { if (!e.relatedTarget) $("drop").classList.remove("over"); });
addEventListener("drop", e => { e.preventDefault(); $("drop").classList.remove("over"); add(e.dataTransfer.files); });
list();
</script></body></html>""".replace("@EXTS@", ",".join(EXTS))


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
    def __init__(self, root, port=80, host="", on_file=None):
        """on_file(path) is called from a server thread after each upload."""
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
    srv = FileServer(os.path.expanduser(app.cfg.get("files", "dir")), port, on_file=app.uploads.append)
    if srv.error:
        app.grbl.set_msg(srv.error, True)
        return None
    return srv
