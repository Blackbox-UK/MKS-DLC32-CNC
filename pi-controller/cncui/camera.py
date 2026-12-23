"""USB webcam: live picture on the Camera tab, and a stream to watch from a PC or phone.

Frames come from the webcam through pygame.camera (Video4Linux2, no extra packages). The
camera only runs while someone is looking: the Camera tab is open, or a browser is watching
the stream or the web page (web/index.html, which asks for one snapshot after another). Otherwise it is closed, so it costs nothing while a job runs on the DRO tab.

The stream is plain MJPEG over HTTP (default port 8080):
    http://<pi-ip>:8080/            page with the live picture
    http://<pi-ip>:8080/stream      MJPEG stream (VLC, OBS, <img src=...>, ...)
    http://<pi-ip>:8080/snapshot.jpg  one picture
"""
import glob
import io
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pygame

IDLE_CLOSE_S = 3.0     # close the camera this long after the last viewer goes away
SNAP_S = 0.2           # time between frames when only snapshots are wanted (the web page) ...
SNAP_BUSY_S = 1.0      # ... and while a job is being sent, which must not be held up
RETRY_S = 3.0          # look for / reopen the camera this often after a failure


def find_cameras():
    """USB video capture devices (skips the Pi's own codec / ISP devices and the metadata
    node that each USB webcam also has)."""
    out = []
    for d in sorted(glob.glob("/sys/class/video4linux/video*"), key=lambda p: int(p.rsplit("video", 1)[1] or 0)):
        try:
            dev = os.path.realpath(os.path.join(d, "device"))
            with open(os.path.join(d, "index")) as f:
                index = int(f.read().strip() or 0)
        except (OSError, ValueError):
            continue
        if "/usb" in dev and index == 0:
            out.append("/dev/" + os.path.basename(d))
    return out


def camera_name(dev):
    try:
        with open(f"/sys/class/video4linux/{os.path.basename(dev)}/name") as f:
            return f.read().strip()
    except OSError:
        return os.path.basename(dev)


class Camera:
    def __init__(self, device="auto", size=(640, 480), flip=False, fps=15, opener=None):
        self.device_cfg = device
        self.req_size = size
        self.flip = flip
        self.period = 1.0 / max(1, fps)
        self._opener = opener or _open_pygame_camera
        self.frame = None          # latest pygame Surface
        self.seq = 0               # counts frames
        self.device = ""
        self.name = ""
        self.size = None
        self.status = "off"        # off / starting / on / none / error text
        self.view_until = 0.0      # the Camera tab keeps pushing this forward
        self.busy = lambda: False  # True while a job is being sent from here
        self.snap_until = 0.0      # a browser is asking for snapshots
        self.clients = 0           # browsers watching the stream
        self._clients_lock = threading.Lock()
        self._jpeg = (None, -1)    # (bytes, seq)
        self._jpeg_lock = threading.Lock()
        self._new = threading.Condition()
        self._stop = threading.Event()
        threading.Thread(target=self._run, name="camera", daemon=True).start()

    # ---------------------------------------------------------------- demand
    def want(self, seconds=1.0):
        """Called by the Camera tab every frame it is shown."""
        self.view_until = max(self.view_until, time.monotonic() + seconds)

    def add_client(self, n):
        with self._clients_lock:
            self.clients += n

    def want_snapshot(self):
        self.snap_until = time.monotonic() + IDLE_CLOSE_S

    def _live(self):
        return self.clients > 0 or time.monotonic() < self.view_until

    def _wanted(self):
        return self._live() or time.monotonic() < self.snap_until

    def _period(self):
        if self._live():
            return self.period
        return max(self.period, SNAP_BUSY_S if self.busy() else SNAP_S)

    # ---------------------------------------------------------------- capture thread
    def _pick_device(self):
        if self.device_cfg and self.device_cfg != "auto":
            return self.device_cfg if os.path.exists(self.device_cfg) else None
        cams = find_cameras()
        return cams[0] if cams else None

    def _run(self):
        cam = None
        last_want = 0.0
        next_try = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if self._wanted():
                last_want = now
            if cam is None:
                if now - last_want > 0.2 or now < next_try:
                    if now - last_want > IDLE_CLOSE_S and self.status in ("on", "starting"):
                        self.status = "off"
                    time.sleep(0.1)
                    continue
                dev = self._pick_device()
                if dev is None:
                    self.status = "none"
                    next_try = now + RETRY_S
                    continue
                self.status = "starting"
                try:
                    cam = self._opener(dev, self.req_size)
                    self.device, self.name = dev, camera_name(dev)
                    self.status = "on"
                    print(f"camera: {dev} ({self.name}) {cam.get_size()[0]}x{cam.get_size()[1]}", flush=True)
                except Exception as e:  # noqa: BLE001 - any driver error: try again later
                    cam = None
                    self.status = f"error: {e}"
                    print("camera:", e, flush=True)
                    next_try = now + RETRY_S
                continue
            if now - last_want > IDLE_CLOSE_S:
                _close(cam)
                cam = None
                self.status = "off"
                continue
            try:
                if not cam.query_image():   # don't block (and hold the GIL) waiting for a frame
                    time.sleep(0.005)
                    continue
                img = cam.get_image()
            except Exception as e:  # noqa: BLE001 - unplugged or driver error
                print("camera: lost:", e, flush=True)
                _close(cam)
                cam = None
                self.status = "error: camera lost"
                next_try = now + RETRY_S
                continue
            if self.flip:
                img = pygame.transform.flip(img, True, True)
            self.size = img.get_size()
            self.frame = img
            with self._new:
                self.seq += 1
                self._new.notify_all()
            # don't read faster than needed (the camera keeps the newest frame)
            period = self._period()
            end = now + period
            while time.monotonic() < end and not self._stop.is_set():
                time.sleep(min(0.05, max(0.0, end - time.monotonic())))
                if self._live():      # someone opened the Camera tab or the stream
                    end = min(end, now + self.period)
            if period > self.period:
                _drop_old_frames(cam)
        if cam is not None:
            _close(cam)

    # ---------------------------------------------------------------- JPEG for the stream
    def jpeg(self):
        """The latest frame as JPEG bytes (encoded once per frame, however many viewers)."""
        with self._jpeg_lock:
            data, seq = self._jpeg
            if seq == self.seq or self.frame is None:
                return data
            seq, frame = self.seq, self.frame
            buf = io.BytesIO()
            pygame.image.save(frame, buf, "frame.jpg")
            self._jpeg = (buf.getvalue(), seq)
            return self._jpeg[0]

    def wait_frame(self, after_seq, timeout=2.0):
        with self._new:
            self._new.wait_for(lambda: self.seq != after_seq or self._stop.is_set(), timeout)
        return self.seq

    def close(self):
        self._stop.set()
        with self._new:
            self._new.notify_all()


def _open_pygame_camera(dev, size):
    import pygame.camera

    if not getattr(_open_pygame_camera, "ready", False):
        pygame.camera.init()
        _open_pygame_camera.ready = True
    cam = pygame.camera.Camera(dev, size, "RGB")
    cam.start()
    return cam


def _drop_old_frames(cam):
    """The driver has kept up to two frames from just after the last read. Without this a slow
    reader would always see the past. get_raw() skips the slow conversion to a picture."""
    try:
        for _ in range(2):
            if cam.query_image():
                cam.get_raw()
    except Exception:  # noqa: BLE001 - reported by the next read
        pass


def _close(cam):
    try:
        cam.stop()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- HTTP stream
PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width">
<title>CNC camera</title><style>body{margin:0;background:#111;color:#bbb;font:16px sans-serif;
text-align:center}img{max-width:100%;max-height:96vh;margin-top:1vh}</style></head>
<body><img src="/stream" alt="camera"></body></html>"""


def make_handler(camera):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def _head(self, ctype, length=None):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache, no-store")
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                body = PAGE.encode()
                self._head("text/html; charset=utf-8", len(body))
                self.wfile.write(body)
            elif path in ("/stream", "/stream.mjpg", "/video"):
                self._stream()
            elif path in ("/snapshot", "/snapshot.jpg"):
                camera.want_snapshot()
                # a fresh one, not one from minutes ago
                seq = camera.seq
                deadline = time.monotonic() + 6.0
                while camera.seq == seq and time.monotonic() < deadline:
                    camera.want_snapshot()
                    camera.wait_frame(seq, 0.5)
                if camera.seq == seq:
                    self.send_error(503, "No camera picture")
                    return
                data = camera.jpeg()
                try:
                    self._head("image/jpeg", len(data))
                    self.wfile.write(data)
                except OSError:
                    pass
            else:
                self.send_error(404)

        def _stream(self):
            camera.add_client(1)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-cache, no-store")
                self.end_headers()
                seq = -1
                while not camera._stop.is_set():
                    new = camera.wait_frame(seq, 2.0)
                    if new == seq or camera.frame is None:
                        continue
                    seq = new
                    data = camera.jpeg()
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                                     % len(data))
                    self.wfile.write(data)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError, socket.timeout, OSError):
                pass
            finally:
                camera.add_client(-1)

    return Handler


class StreamServer:
    def __init__(self, camera, port=8080, host=""):
        self.camera = camera
        self.port = port
        self.error = ""
        self.httpd = None
        try:
            ThreadingHTTPServer.daemon_threads = True
            self.httpd = ThreadingHTTPServer((host, port), make_handler(camera))
        except OSError as e:
            self.error = f"Camera stream: port {port}: {e.strerror or e}"
            return
        threading.Thread(target=self.httpd.serve_forever, name="camera-http", daemon=True).start()

    def close(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()


def start_camera(app):
    """Camera and stream from the [camera] settings, or (None, None) when turned off."""
    cfg = app.cfg
    mode = cfg.get("camera", "enabled").strip().lower()
    if mode in ("no", "off", "false", "0"):
        return None, None
    dev = cfg.get("camera", "device").strip() or "auto"
    if mode == "auto" and dev == "auto" and not find_cameras():
        return None, None
    try:
        w, h = (int(v) for v in cfg.get("camera", "size").lower().split("x"))
    except ValueError:
        w, h = 640, 480
    cam = Camera(dev, (w, h), flip=cfg.getint("camera", "rotate") % 360 == 180, fps=cfg.getint("camera", "fps"))

    def sending():
        g = app.grbl
        return (g.job is not None and g.job.active) or (g.remote is not None and g.remote.streaming)

    cam.busy = sending
    server = None
    port = cfg.getint("camera", "stream_port")
    if port:
        server = StreamServer(cam, port)
        if server.error:
            app.grbl.set_msg(server.error, True)
    return cam, server
