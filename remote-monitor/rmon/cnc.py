"""CNC side: watch the MKS DLC32 over its own WiFi (Grbl_Esp32 telnet server, port 23).

The only thing ever sent is the Grbl real-time status query "?". Grbl_Esp32 answers it
to the client that asked, so the Pi controller on the screen UART never sees these
reports and nothing about the machine changes.

Grbl_Esp32 allows one telnet client at a time, so this monitor takes that slot.
"""
import asyncio
import logging
import time

from .grbl_status import Status

log = logging.getLogger("rmon.cnc")

STATUS_QUERY = b"?"


class CncMonitor:
    def __init__(self, name, host, port=23, poll_ms=500, timeout_s=3.0, webcam_url="", webcam_rotation=0,
                 on_change=None):
        self.name = name
        self.host = host
        self.port = port
        self.poll_s = max(0.1, poll_ms / 1000.0)
        self.timeout_s = timeout_s
        self.on_change = on_change or (lambda: None)
        self.status = Status()
        # Optional camera watching the machine: any URL that returns one JPEG/PNG per
        # request (e.g. ustreamer/mjpg-streamer "?action=snapshot" on the CNC's Pi).
        self.webcam = {"name": f"{name} camera", "snapshot_url": webcam_url, "flip_h": False, "flip_v": False,
                       "rotation": webcam_rotation} if webcam_url else None
        self.link = "connecting"   # connecting | online | offline
        self.error = ""
        self.firmware = ""
        self.last_report = 0.0
        self.busy_since = None     # wall time the machine left Idle for Run/Hold
        self._got_first = False
        self._task = None
        self._stop = asyncio.Event()

    # -- public -----------------------------------------------------------------
    def start(self):
        self._task = asyncio.ensure_future(self._run())

    async def stop(self):
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass

    def snapshot(self):
        d = {
            "kind": "cnc",
            "name": self.name,
            "host": f"{self.host}:{self.port}",
            "link": self.link,
            "error": self.error,
            "firmware": self.firmware,
            "age": round(time.time() - self.last_report, 1) if self.last_report else None,
            "busy_since": self.busy_since,
            # Job name/progress for jobs the Pi streams will come from the Pi later.
            "job": None,
            "webcam": None if not self.webcam else {
                k: self.webcam[k] for k in ("name", "flip_h", "flip_v", "rotation")},
        }
        d.update(self.status.as_dict())
        sd = d.get("sd")
        if sd:
            d["job"] = {"source": "dlc32-sd", "file": sd["file"], "pct": sd["pct"],
                        "line": sd["line"], "text": sd["text"]}
        return d

    # -- internals --------------------------------------------------------------
    def _set_link(self, link, error=""):
        if link != self.link or error != self.error:
            self.link, self.error = link, error
            self.on_change()

    async def _run(self):
        backoff = 1.0
        while not self._stop.is_set():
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
            if st.state in ("Run", "Hold", "Jog", "Home"):
                if self.busy_since is None and st.state != "Jog":
                    self.busy_since = self.last_report
            elif st.state in ("Idle", "Alarm"):
                self.busy_since = None
            self.on_change()
            return True
        if line.startswith("Grbl "):
            self.firmware = line
            self.on_change()
        elif st.other_line(line):
            self.on_change()
        return False

    async def _sleep(self, s):
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=s)
        except asyncio.TimeoutError:
            pass


def _why(e):
    s = str(e) or type(e).__name__
    return s if len(s) < 120 else s[:117] + "..."
