"""Web server: the page, a websocket that pushes machine state, and image proxies.

Browsers only ever talk to this server, so the DLC32 and Moonraker don't need CORS or
to be reachable from the browser, and Moonraker's API key never leaves this machine.
"""
import asyncio
import base64
import hmac
import json
import logging
import os
import time
import weakref

import aiohttp
from aiohttp import web

from . import __version__
from .cnc import CncMonitor
from .printer import PrinterMonitor

log = logging.getLogger("rmon.server")

WEB_DIR = os.path.join(os.path.dirname(__file__), "web")
PUSH_MIN_INTERVAL = 0.2   # seconds between pushes to browsers
CAM_TIMEOUT = 8   # the Pi controller camera may need a few seconds to open


class Hub:
    """Owns the monitors and fans their state out to browser websockets."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.monitors = []
        self.clients = weakref.WeakSet()
        self._dirty = asyncio.Event()
        self._task = None
        for m in cfg.machines:
            if m["kind"] == "cnc":
                self.monitors.append(CncMonitor(m["name"], m["host"], m["port"], m["poll_ms"],
                                                webcam_url=m.get("webcam_url", ""),
                                                webcam_rotation=m.get("webcam_rotation", 0),
                                                pi_url=m.get("pi_url", ""),
                                                on_change=self.changed))
            else:
                self.monitors.append(PrinterMonitor(m["name"], m["url"], m["api_key"], m["webcam"],
                                                    m.get("web_url", ""), on_change=self.changed))

    def changed(self):
        self._dirty.set()

    def state(self):
        machines = []
        for i, m in enumerate(self.monitors):
            d = m.snapshot()
            d["id"] = i
            machines.append(d)
        return {"type": "state", "title": self.cfg.title, "version": __version__,
                "time": time.time(), "machines": machines}

    async def start(self):
        for m in self.monitors:
            m.start()
        self._task = asyncio.ensure_future(self._pusher())

    async def stop(self):
        if self._task:
            self._task.cancel()
        for m in self.monitors:
            await m.stop()
        for ws in list(self.clients):
            await ws.close()

    async def _pusher(self):
        while True:
            await self._dirty.wait()
            self._dirty.clear()
            if self.clients:
                msg = json.dumps(self.state())
                for ws in list(self.clients):
                    try:
                        await ws.send_str(msg)
                    except (ConnectionError, RuntimeError):
                        self.clients.discard(ws)
            await asyncio.sleep(PUSH_MIN_INTERVAL)


def _auth_middleware(password):
    @web.middleware
    async def mw(request, handler):
        if password:
            hdr = request.headers.get("Authorization", "")
            ok = False
            if hdr.startswith("Basic "):
                try:
                    _, _, pw = base64.b64decode(hdr[6:]).decode("utf-8").partition(":")
                    ok = hmac.compare_digest(pw.encode(), password.encode())
                except (ValueError, UnicodeDecodeError):
                    ok = False
            if not ok:
                return web.Response(status=401, text="Password needed",
                                    headers={"WWW-Authenticate": 'Basic realm="rmon"'})
        return await handler(request)
    return mw


def make_app(cfg):
    hub = Hub(cfg)
    app = web.Application(middlewares=[_auth_middleware(cfg.password)])
    app["hub"] = hub
    app["http"] = None

    async def on_startup(app):
        app["http"] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=CAM_TIMEOUT))
        await hub.start()

    async def on_cleanup(app):
        await hub.stop()
        await app["http"].close()

    async def on_shutdown(app):
        for ws in list(hub.clients):
            await ws.close(code=aiohttp.WSCloseCode.GOING_AWAY, message=b"server shutdown")

    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)

    async def index(request):
        return web.FileResponse(os.path.join(WEB_DIR, "index.html"), headers={"Cache-Control": "no-cache"})

    async def api_state(request):
        return web.json_response(hub.state())

    async def ws_handler(request):
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        hub.clients.add(ws)
        await ws.send_str(json.dumps(hub.state()))
        async for _ in ws:   # view-only: anything the browser sends is ignored
            pass
        hub.clients.discard(ws)
        return ws

    def _monitor(request, kind=None):
        try:
            m = hub.monitors[int(request.match_info["id"])]
        except (ValueError, IndexError):
            raise web.HTTPNotFound()
        if kind and not isinstance(m, kind):
            raise web.HTTPNotFound()
        return m

    async def _proxy_image(url, headers=None):
        try:
            async with app["http"].get(url, headers=headers or {}) as r:
                if r.status != 200:
                    raise web.HTTPBadGateway(text=f"upstream {r.status}")
                body = await r.read()
                ctype = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise web.HTTPBadGateway(text=str(e) or "timeout")
        if not ctype.startswith("image/"):
            raise web.HTTPBadGateway(text="not an image")
        return web.Response(body=body, content_type=ctype, headers={"Cache-Control": "no-store"})

    async def cam(request):
        m = _monitor(request)
        if not m.webcam:
            raise web.HTTPNotFound()
        return await _proxy_image(m.webcam["snapshot_url"])

    async def thumb(request):
        m = _monitor(request, PrinterMonitor)
        url = m.thumbnail_url()
        if not url:
            raise web.HTTPNotFound()
        return await _proxy_image(url, m.headers())

    app.router.add_get("/", index)
    app.router.add_get("/api/state", api_state)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/cam/{id}", cam)
    app.router.add_get("/thumb/{id}", thumb)
    app.router.add_static("/static/", WEB_DIR)
    return app
