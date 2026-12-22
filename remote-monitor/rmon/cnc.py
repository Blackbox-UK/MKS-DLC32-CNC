"""CNC side. Two sources, the Pi controller first:

1. The Pi controller's read-only status feed (GET <pi_url>/api/status, see
   docs/PI_STATUS_FEED.md). It has everything the Pi shows, including the file it is
   streaming and its progress.
2. Fallback while the Pi is off or can't reach the DLC32: the DLC32's own WiFi (Grbl_Esp32
   telnet server, port 23). The only thing ever sent there is the Grbl real-time status
   query "?", which Grbl_Esp32 answers to the client that asked, so nothing about the
   machine changes. Grbl_Esp32 allows one telnet client at a time; the link is dropped as
   soon as the Pi answers again, to free that slot.
"""
import asyncio
import logging
import time
from urllib.parse import urlsplit

import aiohttp

from .grbl_status import Status

log = logging.getLogger("rmon.cnc")

STATUS_QUERY = b"?"
PI_LOST_S = 3.0        # Pi silent this long -> use the DLC32 directly
PI_RETRY_S = 5.0       # how often to look for the Pi again while it's gone
STATE_KEYS = ("state", "substate", "wpos", "mpos", "feed", "spindle", "ov", "spindle_on", "spindle_ccw",
              "flood", "mist", "pins", "alarm", "message", "estop")


class CncMonitor:
    def __init__(self, name, host, port=23, poll_ms=500, timeout_s=3.0, webcam_url="", webcam_rotation=0,
                 pi_url="", on_change=None):
        self.name = name
        self.pi_url = pi_url.rstrip("/")
        self.host = host
        self.port = port
        self.poll_s = max(0.1, poll_ms / 1000.0)
        self.timeout_s = timeout_s
        self.on_change = on_change or (lambda: None)
        self.status = Status()
        # Optional camera watching the machine: any URL that returns one JPEG/PNG per
        # request (e.g. ustreamer/mjpg-streamer "?action=snapshot" on the CNC's Pi).
        # If not set, the Pi feed's camera hint is used.
        self.webcam_url = webcam_url
        self.webcam_rotation = webcam_rotation
        # DLC32 telnet link
        self.link = "idle" if self.pi_url else "connecting"   # idle | connecting | online | offline
        self.error = ""
        self.firmware = ""
        self.last_report = 0.0
        # Pi feed
        self.pi = None             # last /api/status answer
        self.pi_ok = False         # Pi answering
        self.pi_error = ""
        self.pi_last = 0.0
        self.pi_tried = False
        self.busy_since = None     # wall time the machine left Idle for Run/Hold
        self._busy_state = None
        self._got_first = False
        self._tasks = []
        self._need_dlc = asyncio.Event()
        if not self.pi_url:
            self._need_dlc.set()
        self._stop = asyncio.Event()

    # -- public -----------------------------------------------------------------
    def start(self):
        if self.host:
            self._tasks.append(asyncio.ensure_future(self._run()))
        if self.pi_url:
            self._tasks.append(asyncio.ensure_future(self._run_pi()))

    async def stop(self):
        self._stop.set()
        self._need_dlc.set()
        for t in self._tasks:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    @property
    def source(self):
        """Where the readout comes from right now: "pi", "dlc32" or None."""
        if self.pi_ok and self.pi.get("link") == "online":
            return "pi"
        if self.link == "online":
            return "dlc32"
        return None

    @property
    def webcam(self):
        url = self.webcam_url
        if not url and self.pi_ok and self.pi.get("camera"):
            cam = self.pi["camera"]
            u = urlsplit(self.pi_url)
            url = f"{u.scheme}://{u.hostname}:{cam.get('snapshot_port', 8080)}{cam.get('snapshot_path', '/snapshot.jpg')}"
        if not url:
            return None
        return {"name": f"{self.name} camera", "snapshot_url": url, "flip_h": False, "flip_v": False,
                "rotation": self.webcam_rotation}

    def snapshot(self):
        src = self.source
        cam = self.webcam
        d = {
            "kind": "cnc",
            "name": self.name,
            "source": src,
            "webcam": None if not cam else {k: cam[k] for k in ("name", "flip_h", "flip_v", "rotation")},
            "busy_since": self.busy_since,
        }
        if src == "pi":
            p = self.pi
            d.update({k: p.get(k) for k in STATE_KEYS})
            d.update({
                "host": urlsplit(self.pi_url).netloc,
                "link": "online",
                "error": "",
                "firmware": p.get("firmware") or "",
                "age": round(time.time() - self.pi_last, 1),
                "job": p.get("job"),
            })
            return d
        st = self.status.as_dict()
        d.update({k: st[k] for k in STATE_KEYS})
        d["host"] = f"{self.host}:{self.port}" if self.host else urlsplit(self.pi_url).netloc
        d["firmware"] = self.firmware
        d["age"] = round(time.time() - self.last_report, 1) if self.last_report else None
        d["job"] = None
        sd = st.get("sd")
        if sd:
            d["job"] = {"source": "dlc32-sd", "state": "paused" if st["state"] == "Hold" else "running",
                        "file": sd["file"], "pct": sd["pct"], "line": sd["line"], "lines": None,
                        "text": sd["text"], "elapsed": None, "remaining": None, "peer": None}
        if src == "dlc32":
            d["link"], d["error"] = "online", ""
            if self.pi_url:
                d["note"] = ("Pi controller can't reach the DLC32" if self.pi_ok
                             else "Pi controller not answering") + ": reading the DLC32 over WiFi"
            return d
        # nothing usable
        errs = []
        if self.pi_url:
            if self.pi_ok:
                errs.append("Pi controller has no link to the DLC32")
            elif self.pi_error:
                errs.append(f"Pi controller: {self.pi_error}")
        if self.host and self.error:
            errs.append(f"DLC32: {self.error}")
        waiting = (self.pi_url and not self.pi_tried) or self.link == "connecting"
        d["link"] = "connecting" if waiting and not errs else "offline"
        d["error"] = "; ".join(errs)
        return d

    # -- internals --------------------------------------------------------------
    def _set_link(self, link, error=""):
        if link != self.link or error != self.error:
            self.link, self.error = link, error
            self.on_change()

    async def _run(self):
        backoff = 1.0
        while not self._stop.is_set():
            if not self._need_dlc.is_set():
                self._set_link("idle")
                await self._need_dlc.wait()
                backoff = 1.0
                continue
            self._set_link("connecting", self.error)
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port), timeout=5.0)
            except (OSError, asyncio.TimeoutError) as e:
                self._set_link("offline", f"Can't reach {self.host}:{self.port} ({_why(e)})")
                await self._sleep(backoff)
                backoff = min(backoff * 2, 30.0)
                continue
            log.info("connected to %s:%s", self.host, self.port)
            try:
                await self._session(reader, writer)
                backoff = 1.0
            except (OSError, asyncio.TimeoutError, ConnectionError) as e:
                if self._got_first:
                    self._set_link("offline", f"Link lost ({_why(e)})")
                else:
                    self._set_link("offline", "The DLC32 dropped the connection before answering: another "
                                              f"telnet client may have its only slot ({_why(e)})")
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
            await self._sleep(backoff)

    async def _session(self, reader, writer):
        self._got_first = got_first = False
        buf = b""
        next_poll = 0.0
        last_rx = time.monotonic()
        while not self._stop.is_set():
            if not self._need_dlc.is_set():
                log.info("Pi feed is back: closing the DLC32 telnet link")
                return
            now = time.monotonic()
            if now >= next_poll:
                writer.write(STATUS_QUERY)
                await writer.drain()
                next_poll = now + self.poll_s
            try:
                chunk = await asyncio.wait_for(reader.read(1024), timeout=max(0.05, next_poll - time.monotonic()))
            except asyncio.TimeoutError:
                chunk = None
            if chunk == b"":
                raise ConnectionError("closed by the DLC32")
            if chunk:
                last_rx = time.monotonic()
                buf += chunk
                *lines, buf = buf.split(b"\n")
                for raw in lines:
                    line = bytes(c for c in raw if 32 <= c < 127).decode("ascii")
                    if line:
                        if self._line(line) and not got_first:
                            self._got_first = got_first = True
                            self._set_link("online")
                if len(buf) > 4096:
                    buf = b""
            if time.monotonic() - last_rx > self.timeout_s:
                raise asyncio.TimeoutError(f"no answer for {self.timeout_s:.0f}s")

    def _line(self, line):
        """Returns True for a status report."""
        st = self.status
        if st.parse(line):
            self.last_report = time.time()
            if self.source == "dlc32":
                self._track_busy(st.state, self.last_report)
            self.on_change()
            return True
        if line.startswith("Grbl "):
            self.firmware = line
            self.on_change()
        elif st.other_line(line):
            self.on_change()
        return False

    def _track_busy(self, state, now):
        if state in ("Run", "Hold", "Home"):
            if self.busy_since is None:
                self.busy_since = now
        elif state in ("Idle", "Alarm"):
            self.busy_since = None

    # -- Pi feed ----------------------------------------------------------------
    async def _run_pi(self):
        url = self.pi_url + "/api/status"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as http:
            while not self._stop.is_set():
                try:
                    async with http.get(url) as r:
                        if r.status != 200:
                            raise aiohttp.ClientResponseError(r.request_info, (), status=r.status,
                                                              message=f"HTTP {r.status}")
                        data = await r.json(content_type=None)
                    if not isinstance(data, dict) or "state" not in data:
                        raise ValueError("not a cncui status answer")
                    self.pi, self.pi_ok, self.pi_error = data, True, ""
                    self.pi_last = time.time()
                    self.pi_tried = True
                    if data.get("link") == "online":
                        self._need_dlc.clear()      # telnet session notices and hangs up
                        self._track_busy(data.get("state"), self.pi_last)
                    else:
                        self._need_dlc.set()
                    self.on_change()
                    await self._sleep(self.poll_s)
                    continue
                except aiohttp.ClientConnectorError:
                    err = f"can't reach {urlsplit(self.pi_url).netloc}"
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                    err = _why(e)
                first = not self.pi_tried
                self.pi_tried = True
                self.pi_error = err
                if first or (self.pi_ok and time.time() - self.pi_last > PI_LOST_S):
                    if self.pi_ok:
                        log.info("Pi feed lost (%s), using the DLC32 directly", err)
                    self.pi_ok = False
                    self._need_dlc.set()
                    self.on_change()
                await self._sleep(self.poll_s if self.pi_ok else PI_RETRY_S)

    async def _sleep(self, s):
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=s)
        except asyncio.TimeoutError:
            pass


def _why(e):
    s = str(e) or type(e).__name__
    return s if len(s) < 120 else s[:117] + "..."
