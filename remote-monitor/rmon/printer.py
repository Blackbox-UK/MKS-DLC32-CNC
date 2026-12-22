"""Printer side: watch a Klipper printer through Moonraker's websocket JSON-RPC API.

Only read-only methods are called: server.info, server.connection.identify,
printer.objects.subscribe, server.files.metadata and server.webcams.list.
"""
import asyncio
import itertools
import logging
import time
from urllib.parse import quote, urljoin, urlsplit

import aiohttp

from . import __version__

log = logging.getLogger("rmon.printer")

SUBSCRIBE = {
    "webhooks": ["state", "state_message"],
    "print_stats": None,
    "virtual_sdcard": ["progress", "is_active", "file_position"],
    "display_status": ["progress", "message"],
    "toolhead": ["position", "homed_axes", "max_velocity"],
    "gcode_move": ["gcode_position", "speed_factor", "extrude_factor", "speed"],
    "extruder": ["temperature", "target", "power"],
    "heater_bed": ["temperature", "target", "power"],
    "fan": ["speed"],
}


class PrinterMonitor:
    def __init__(self, name, url, api_key="", webcam=True, web_url="", on_change=None):
        self.name = name
        self.url = url.rstrip("/")          # e.g. http://printer.local:7125
        self.api_key = api_key
        self.webcam_enabled = webcam
        self.web_url = web_url
        self.on_change = on_change or (lambda: None)
        self.link = "connecting"            # connecting | online | offline
        self.error = ""
        self.klippy = "unknown"             # ready | startup | shutdown | error | disconnected
        self.klippy_message = ""
        self.objects = {}
        self.metadata = {}                  # for the file in print_stats.filename
        self.webcam = None                  # first enabled webcam from Moonraker
        self._meta_for = None
        self._ids = itertools.count(1)
        self._pending = {}
        self._ws = None
        self._session = None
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
        if self._session:
            await self._session.close()

    def headers(self):
        return {"X-Api-Key": self.api_key} if self.api_key else {}

    def http_base(self):
        """Base URL relative webcam URLs are resolved against: the Mainsail web server,
        which is normally port 80 on the same host as Moonraker."""
        if self.web_url:
            return self.web_url.rstrip("/") + "/"
        u = urlsplit(self.url)
        return f"{u.scheme}://{u.hostname}/"

    def thumbnail_url(self):
        thumbs = self.metadata.get("thumbnails") or []
        if not thumbs:
            return None
        best = max(thumbs, key=lambda t: t.get("width", 0) * t.get("height", 0))
        fname = self.objects.get("print_stats", {}).get("filename") or ""
        folder = fname.rsplit("/", 1)[0] + "/" if "/" in fname else ""
        return f"{self.url}/server/files/gcodes/{quote(folder + best['relative_path'])}"

    def snapshot(self):
        o = self.objects
        ps = o.get("print_stats", {})
        vsd = o.get("virtual_sdcard", {})
        ds = o.get("display_status", {})
        th = o.get("toolhead", {})
        gm = o.get("gcode_move", {})
        md = self.metadata
        state = ps.get("state", "standby")
        progress = _file_progress(vsd, md)
        if progress is None:
            progress = ds.get("progress") or vsd.get("progress") or 0.0
        print_dur = ps.get("print_duration") or 0.0
        left_file = (print_dur / progress - print_dur) if progress > 0.01 else None
        est = md.get("estimated_time")
        left_slicer = max(0.0, est - print_dur) if est else None
        info = ps.get("info") or {}
        return {
            "kind": "printer",
            "name": self.name,
            "host": urlsplit(self.url).netloc,
            "link": self.link,
            "error": self.error,
            "klippy": self.klippy,
            "klippy_message": self.klippy_message,
            "state": state,
            "message": ps.get("message") or ds.get("message") or "",
            "file": ps.get("filename") or "",
            "progress": round(progress, 4),
            "print_duration": print_dur,
            "total_duration": ps.get("total_duration") or 0.0,
            "left_file": left_file,
            "left_slicer": left_slicer,
            "filament_used": ps.get("filament_used") or 0.0,
            "filament_total": md.get("filament_total"),
            "layer": info.get("current_layer"),
            "layers": info.get("total_layer") or md.get("layer_count"),
            "position": [round(v, 2) for v in (gm.get("gcode_position") or th.get("position") or [0, 0, 0, 0])[:4]],
            "homed": th.get("homed_axes", ""),
            "speed": gm.get("speed"),
            "speed_factor": gm.get("speed_factor"),
            "extrude_factor": gm.get("extrude_factor"),
            "extruder": _heater(o.get("extruder")),
            "bed": _heater(o.get("heater_bed")),
            "fan": (o.get("fan") or {}).get("speed"),
            "thumbnail": bool(self.thumbnail_url()),
            "webcam": None if not self.webcam else {
                k: self.webcam[k] for k in ("name", "flip_h", "flip_v", "rotation")},
        }

    # -- connection ---------------------------------------------------------------
    def _set_link(self, link, error=""):
        if link != self.link or error != self.error:
            self.link, self.error = link, error
            self.on_change()

    async def _run(self):
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=5))
        backoff = 1.0
        ws_url = self.url.replace("http://", "ws://").replace("https://", "wss://") + "/websocket"
        while not self._stop.is_set():
            self._set_link("connecting", self.error)
            try:
                async with self._session.ws_connect(ws_url, headers=self.headers(), heartbeat=20) as ws:
                    self._ws = ws
                    reader = asyncio.ensure_future(self._reader(ws))
                    try:
                        await self._setup()
                        backoff = 1.0
                        await reader
                    finally:
                        reader.cancel()
                        self._fail_pending()
                        self._ws = None
                self._set_link("offline", "Moonraker closed the connection")
            except aiohttp.ClientConnectorError:
                self._set_link("offline", f"Can't reach Moonraker at {urlsplit(self.url).netloc}")
            except aiohttp.WSServerHandshakeError as e:
                hint = " (set api_key, or add this machine to trusted_clients)" if e.status in (401, 403) else ""
                self._set_link("offline", f"Moonraker refused the connection: {e.status}{hint}")
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError, RpcError) as e:
                self._set_link("offline", f"{_why(e)}")
            self.klippy = "unknown"
            await self._sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    async def _reader(self, ws):
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                if msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    break
                continue
            try:
                data = msg.json()
            except ValueError:
                continue
            if "id" in data and data["id"] in self._pending:
                fut = self._pending.pop(data["id"])
                if not fut.done():
                    if "error" in data:
                        fut.set_exception(RpcError(data["error"].get("message", "error")))
                    else:
                        fut.set_result(data.get("result"))
            elif "method" in data:
                await self._notify(data["method"], data.get("params") or [])
        self._fail_pending()

    async def call(self, method, params=None, timeout=10.0):
        ws = self._ws
        if ws is None:
            raise RpcError("not connected")
        rid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        msg = {"jsonrpc": "2.0", "method": method, "id": rid}
        if params is not None:
            msg["params"] = params
        await ws.send_json(msg)
        return await asyncio.wait_for(fut, timeout)

    def _fail_pending(self):
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(RpcError("connection closed"))
        self._pending.clear()

    async def _setup(self):
        ident = {"client_name": "rmon", "version": __version__, "type": "other",
                 "url": "https://github.com/Blackbox-UK/MKS-DLC32-CNC"}
        if self.api_key:
            ident["api_key"] = self.api_key
        try:
            await self.call("server.connection.identify", ident)
        except RpcError as e:
            log.warning("identify failed: %s", e)
        self._set_link("online")
        if self.webcam_enabled:
            asyncio.ensure_future(self._load_webcam())
        await self._wait_klippy_and_subscribe()

    async def _wait_klippy_and_subscribe(self):
        while self._ws is not None and not self._stop.is_set():
            info = await self.call("server.info")
            self.klippy = info.get("klippy_state", "unknown")
            self.klippy_message = ""
            if self.klippy == "ready":
                break
            self.on_change()
            await self._sleep(2.0)
        else:
            return
        res = await self.call("printer.objects.subscribe", {"objects": SUBSCRIBE})
        self.objects = res.get("status", {})
        wh = self.objects.get("webhooks", {})
        self.klippy_message = wh.get("state_message", "") if wh.get("state") != "ready" else ""
        self.on_change()
        await self._check_metadata()

    async def _notify(self, method, params):
        if method == "notify_status_update" and params:
            for obj, diff in params[0].items():
                self.objects.setdefault(obj, {}).update(diff)
            self.on_change()
            if "print_stats" in params[0] and "filename" in params[0]["print_stats"]:
                asyncio.ensure_future(self._check_metadata())
        elif method == "notify_klippy_ready":
            asyncio.ensure_future(self._resubscribe())
        elif method in ("notify_klippy_shutdown", "notify_klippy_disconnected"):
            self.klippy = "shutdown" if method.endswith("shutdown") else "disconnected"
            self.on_change()
            if method.endswith("disconnected"):
                asyncio.ensure_future(self._resubscribe())
        elif method == "notify_webcams_changed" and self.webcam_enabled:
            asyncio.ensure_future(self._load_webcam())

    async def _resubscribe(self):
        try:
            await self._wait_klippy_and_subscribe()
        except (RpcError, asyncio.TimeoutError, ConnectionError) as e:
            log.warning("resubscribe failed: %s", e)

    async def _check_metadata(self):
        fname = self.objects.get("print_stats", {}).get("filename") or ""
        if fname == self._meta_for:
            return
        self._meta_for = fname
        md = {}
        if fname:
            try:
                md = await self.call("server.files.metadata", {"filename": fname}) or {}
            except (RpcError, asyncio.TimeoutError) as e:
                log.info("no metadata for %s: %s", fname, e)
        if self._meta_for == fname:
            self.metadata = md
            self.on_change()

    async def _load_webcam(self):
        try:
            res = await self.call("server.webcams.list")
        except (RpcError, asyncio.TimeoutError) as e:
            log.info("no webcams: %s", e)
            return
        cams = [c for c in (res or {}).get("webcams", []) if c.get("enabled", True)]
        cam = None
        if cams:
            c = cams[0]
            snap = c.get("snapshot_url") or ""
            if snap:
                cam = {
                    "name": c.get("name", "webcam"),
                    "snapshot_url": urljoin(self.http_base(), snap),
                    "flip_h": bool(c.get("flip_horizontal")),
                    "flip_v": bool(c.get("flip_vertical")),
                    "rotation": int(c.get("rotation") or 0),
                }
        self.webcam = cam
        self.on_change()

    async def _sleep(self, s):
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=s)
        except asyncio.TimeoutError:
            pass


class RpcError(Exception):
    pass


def _heater(h):
    if not h:
        return None
    return {"temp": round(h.get("temperature") or 0.0, 1), "target": round(h.get("target") or 0.0, 1),
            "power": round(h.get("power") or 0.0, 3)}


def _file_progress(vsd, md):
    """Progress through the G-code body, the way Mainsail's "file" estimate works."""
    pos = vsd.get("file_position")
    start, end = md.get("gcode_start_byte"), md.get("gcode_end_byte")
    if pos is None or not start or not end or end <= start:
        return None
    return min(1.0, max(0.0, (pos - start) / (end - start)))


def _why(e):
    s = str(e) or type(e).__name__
    return s if len(s) < 80 else s[:77] + "..."
