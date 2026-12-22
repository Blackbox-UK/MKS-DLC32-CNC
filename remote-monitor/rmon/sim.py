"""Stand-ins for the DLC32 telnet server and Moonraker, for --demo, tests and screenshots.

They speak the same wire protocols as the real things, so the monitors run their real
code paths against them.
"""
import asyncio
import json
import math
import time

from aiohttp import web


# --------------------------------------------------------------------------------------
# DLC32 (Grbl_Esp32 telnet)
# --------------------------------------------------------------------------------------
class FakeDlc32:
    """Telnet server answering "?" with a status report. Records every byte it receives,
    so tests can check the monitor only ever sends "?".

    scenario: "job" (cycles idle -> a Pi-streamed job -> idle), "idle", "alarm", "sd" (SD job)
    estop: None, "active" (button in) or "released" (out, not yet reset), like our DLC32 build
    """

    def __init__(self, scenario="job", period=60.0):
        self.scenario = scenario
        self.period = period
        self.received = bytearray()
        self.t0 = time.monotonic()
        self.server = None
        self.port = None
        self.clients = 0
        self.wco = (-150.0, -90.0, -5.0)
        self.estop = None
        self._n = 0

    async def start(self, host="127.0.0.1", port=0):
        self.server = await asyncio.start_server(self._client, host, port)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _client(self, reader, writer):
        if self.clients >= 1:   # Grbl_Esp32: one telnet client at a time
            writer.close()
            return
        self.clients += 1
        try:
            writer.write(b"\r\nGrbl 1.1.2022042101 ['$' for help]\r\n")
            await writer.drain()
            while True:
                data = await reader.read(64)
                if not data:
                    break
                self.received += data
                for c in data:
                    if c == ord("?"):
                        writer.write((self.report() + "\r\n").encode())
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            self.clients -= 1
            writer.close()

    def report(self):
        self._n += 1
        t = (time.monotonic() - self.t0) % self.period
        sc = self.scenario
        if self.estop:
            state, (x, y, z), fs = "Alarm", (22.5, 17.0, 2.0), "0,0"
        elif sc == "alarm":
            state, (x, y, z), fs = "Alarm", (0.0, 0.0, 0.0), "0,0"
        elif sc == "idle" or (sc == "job" and t > self.period * 0.85):
            state, (x, y, z), fs = "Idle", (0.0, 0.0, 5.0), "0,0"
        else:
            p = t / (self.period * 0.85)
            a = p * 2 * math.pi * 3
            x = 30 + 20 * math.cos(a)
            y = 20 + 14 * math.sin(a * 1.5)
            z = -0.5 if 0.05 < p < 0.95 else 3.0
            state = "Hold:0" if 0.62 < p < 0.68 else "Run"
            fs = "600,10000" if state == "Run" else "0,10000"
        mpos = (x + self.wco[0], y + self.wco[1], z + self.wco[2])
        fields = [state, "MPos:%.3f,%.3f,%.3f" % mpos, "FS:" + fs]
        if self._n % 10 == 1:
            fields.append("WCO:%.3f,%.3f,%.3f" % self.wco)
        elif self._n % 10 == 2:
            fields.append("Ov:100,100,100")
            if state.startswith(("Run", "Hold")):
                fields.append("A:S")
        if self.estop:
            fields.append("ES:1" if self.estop == "active" else "ES:0")
        if sc == "sd" and state not in ("Idle", "Alarm"):
            pct = (t / (self.period * 0.85)) * 100
            fields.append("SD:%.2f,/sd/demo-engrave.nc" % pct)
            fields.append("SDLn:%d:G1 X%.3f Y%.3f F600" % (int(pct * 3), x, y))
        return "<" + "|".join(fields) + ">"


# --------------------------------------------------------------------------------------
# Pi controller status feed (docs/PI_STATUS_FEED.md)
# --------------------------------------------------------------------------------------
class FakePi:
    """The Pi controller's GET /api/status, driven by a FakeDlc32's motion so both sources
    agree. link_ok=False pretends the Pi has lost its serial link to the DLC32;
    up=False makes it stop answering (Pi switched off)."""

    LINES = 48

    def __init__(self, dlc, camera_port=None):
        self.dlc = dlc
        self.camera_port = camera_port
        self.link_ok = True
        self.up = True
        self.requests = 0
        self.runner = None
        self.port = None

    async def start(self, host="127.0.0.1", port=0):
        app = web.Application()
        app.router.add_get("/api/status", self._status)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host, port)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        await self.runner.cleanup()

    def status(self):
        from .grbl_status import Status
        st = Status()
        st.parse("<Idle|MPos:0,0,0|WCO:%.3f,%.3f,%.3f>" % self.dlc.wco)
        st.parse(self.dlc.report())
        d = st.as_dict()
        d.pop("sd")
        t = (time.monotonic() - self.dlc.t0) % self.dlc.period
        run_t = self.dlc.period * 0.85
        job = None
        if st.state == "Alarm":
            d["alarm"] = ({"code": 20, "text": "Emergency stop"} if self.dlc.estop
                          else {"code": None, "text": "Unlock or home"})
        d["estop"] = self.dlc.estop
        if self.dlc.scenario == "sd" and st.state not in ("Idle", "Alarm"):
            p = min(1.0, t / run_t)
            job = {"source": "dlc32-sd", "state": "paused" if st.state == "Hold" else "running",
                   "file": "demo-engrave.nc", "line": int(p * 300), "lines": None,
                   "text": "G1 X%.3f Y%.3f F600" % tuple(d["wpos"][:2]), "pct": round(p * 100, 1),
                   "elapsed": round(t, 1), "remaining": None, "errors": 0, "peer": None}
        if self.dlc.scenario == "job" and not self.dlc.estop:
            p = min(1.0, t / run_t)
            line = max(1, int(p * self.LINES))
            job = {"source": "pi", "state": "done" if t > run_t else "paused" if st.state == "Hold" else "running",
                   "file": "demo-engrave.nc", "line": line, "lines": self.LINES,
                   "text": "G2 X18.000 Y28.000 I-6.000 J0 F600" if line % 2 else "G1 X%.3f Y%.3f F600" % tuple(d["wpos"][:2]),
                   "pct": round(p * 100, 1), "elapsed": round(min(t, run_t), 1),
                   "remaining": round(max(0.0, run_t - t), 1), "errors": 0, "peer": None}
        d.update({"app": "cncui", "version": "0.2.0", "time": time.time(),
                  "link": "online" if self.link_ok else "offline", "firmware": "Grbl 1.1.2022042101",
                  "job": job,
                  "camera": {"snapshot_port": self.camera_port, "snapshot_path": "/webcam/?action=snapshot&cam=cnc"}
                  if self.camera_port else None})
        return d

    async def _status(self, request):
        self.requests += 1
        if not self.up:
            await asyncio.sleep(5)   # like a host that doesn't answer
            raise web.HTTPServiceUnavailable()
        return web.json_response(self.status(), headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------------------
# Moonraker
# --------------------------------------------------------------------------------------
THUMB_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">
<rect width="300" height="300" fill="#20252e"/>
<ellipse cx="150" cy="235" rx="95" ry="26" fill="#13161c"/>
<path d="M70 230 L95 90 Q150 55 205 90 L230 230 Q150 262 70 230 Z" fill="#e8762c"/>
<path d="M95 90 Q150 55 205 90 Q150 125 95 90 Z" fill="#f59a54"/>
<path d="M120 150 h60 M115 185 h70" stroke="#b8561a" stroke-width="6"/>
</svg>"""

CAM_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480">
<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a414d"/>
<stop offset="1" stop-color="#15181d"/></linearGradient></defs>
<rect width="640" height="480" fill="url(#g)"/>
<polygon points="60,420 580,420 520,300 120,300" fill="#2b2f36" stroke="#555" />
<rect x="270" y="{top}" width="100" height="{h}" rx="6" fill="#e8762c"/>
<rect x="250" y="{nozzle}" width="140" height="40" rx="4" fill="#9aa3b0"/>
<rect x="312" y="{tip}" width="16" height="18" fill="#c9a227"/>
<text x="16" y="30" font-family="monospace" font-size="18" fill="#ddd">demo webcam {clock}</text>
</svg>"""


CNC_CAM_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480">
<rect width="640" height="480" fill="#1b1e23"/>
<polygon points="40,440 600,440 540,250 100,250" fill="#8a6a43" stroke="#5b4429"/>
<path d="M200 360 q60 -70 120 0 t120 0" stroke="#3d2c18" stroke-width="4" fill="none"/>
<rect x="{x}" y="40" width="70" height="210" rx="8" fill="#9aa3b0"/>
<rect x="{xb}" y="250" width="10" height="60" fill="#d8dde4"/>
<text x="16" y="30" font-family="monospace" font-size="18" fill="#ddd">CNC camera {clock}</text>
</svg>"""


class FakeMoonraker:
    """A Klipper printer behind Moonraker: websocket JSON-RPC, thumbnails and a webcam.

    Records every method called, so tests can check the monitor stays read-only.
    """

    def __init__(self, period=600.0, api_key=""):
        self.period = period
        self.api_key = api_key
        self.calls = []
        self.t0 = time.monotonic()
        self.runner = None
        self.port = None
        self.sockets = set()
        self.klippy = "ready"
        self.file = "benchy/3DBenchy_PLA_0.2mm.gcode"
        self.start_byte, self.end_byte = 2000, 2_002_000

    async def start(self, host="127.0.0.1", port=0):
        app = web.Application()
        app.router.add_get("/websocket", self._ws)
        app.router.add_get("/server/files/gcodes/{path:.*}", self._file)
        app.router.add_get("/webcam/", self._cam)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host, port)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        self._push = asyncio.ensure_future(self._pusher())
        return self

    async def stop(self):
        self._push.cancel()
        for ws in list(self.sockets):
            await ws.close()
        await self.runner.cleanup()

    # -- simulated printer -------------------------------------------------------
    def phase(self):
        return ((time.monotonic() - self.t0) % self.period) / self.period

    def status(self):
        p = self.phase()
        printing = p < 0.9
        prog = min(1.0, p / 0.9)
        heat = min(1.0, p / 0.03) if printing else max(0.0, 1 - (p - 0.9) / 0.1)
        dur = prog * self.period * 0.9 * 20   # pretend the job is 20x longer than the demo cycle
        z = 0.2 + prog * 48
        a = time.monotonic() * 1.7
        return {
            "webhooks": {"state": self.klippy, "state_message": "Printer is ready"},
            "print_stats": {
                "filename": self.file if printing else "",
                "state": "printing" if printing else "standby",
                "print_duration": dur, "total_duration": dur + 95,
                "filament_used": prog * 5100.0, "message": "",
                "info": {"total_layer": 240, "current_layer": int(prog * 240) + 1 if printing else None},
            },
            "virtual_sdcard": {"progress": prog, "is_active": printing,
                               "file_position": int(self.start_byte + prog * (self.end_byte - self.start_byte))},
            "display_status": {"progress": prog, "message": None},
            "toolhead": {"position": [110 + 30 * math.cos(a), 110 + 30 * math.sin(a), z, 1234.5],
                         "homed_axes": "xyz", "max_velocity": 300},
            "gcode_move": {"gcode_position": [110 + 30 * math.cos(a), 110 + 30 * math.sin(a), z, 1.2],
                           "speed_factor": 1.0, "extrude_factor": 1.0, "speed": 3000.0},
            "extruder": {"temperature": 22 + 188 * heat + (0.4 * math.sin(a) if heat > 0.99 else 0),
                         "target": 210.0 if printing else 0.0, "power": 0.45 if printing else 0.0},
            "heater_bed": {"temperature": 21 + 39 * heat, "target": 60.0 if printing else 0.0,
                           "power": 0.3 if printing else 0.0},
            "fan": {"speed": 1.0 if printing and p > 0.02 else 0.0},
        }

    # -- handlers ----------------------------------------------------------------
    async def _ws(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.add(ws)
        try:
            async for msg in ws:
                req = json.loads(msg.data)
                method, rid, params = req.get("method"), req.get("id"), req.get("params") or {}
                self.calls.append(method)
                try:
                    result = self._handle(method, params)
                    await ws.send_json({"jsonrpc": "2.0", "id": rid, "result": result})
                except KeyError as e:
                    await ws.send_json({"jsonrpc": "2.0", "id": rid,
                                        "error": {"code": -32601, "message": f"Method not found {e}"}})
        finally:
            self.sockets.discard(ws)
        return ws

    def _handle(self, method, params):
        if method == "server.connection.identify":
            if self.api_key and params.get("api_key") != self.api_key:
                raise KeyError("unauthorized")
            return {"connection_id": 1}
        if method == "server.info":
            return {"klippy_connected": True, "klippy_state": self.klippy}
        if method == "printer.objects.subscribe":
            st = self.status()
            return {"eventtime": time.monotonic(), "status": {k: st.get(k, {}) for k in params["objects"]}}
        if method == "server.files.metadata":
            if params.get("filename") != self.file:
                raise KeyError(params.get("filename"))
            return {"filename": self.file, "estimated_time": self.period * 0.9 * 20 * 1.05,
                    "filament_total": 5100.0, "layer_count": 240, "object_height": 48.0,
                    "gcode_start_byte": self.start_byte, "gcode_end_byte": self.end_byte,
                    "thumbnails": [{"width": 32, "height": 32, "relative_path": ".thumbs/benchy-32x32.svg"},
                                   {"width": 300, "height": 300, "relative_path": ".thumbs/benchy-300x300.svg"}]}
        if method == "server.webcams.list":
            return {"webcams": [{"name": "printer", "enabled": True, "service": "mjpegstreamer-adaptive",
                                 "stream_url": "/webcam/?action=stream",
                                 "snapshot_url": "/webcam/?action=snapshot",
                                 "flip_horizontal": False, "flip_vertical": False, "rotation": 0}]}
        raise KeyError(method)

    async def _pusher(self):
        while True:
            await asyncio.sleep(1.0)
            st = self.status()
            msg = {"jsonrpc": "2.0", "method": "notify_status_update", "params": [st, time.monotonic()]}
            for ws in list(self.sockets):
                try:
                    await ws.send_json(msg)
                except (ConnectionError, RuntimeError):
                    pass

    async def _file(self, request):
        if self.api_key and request.headers.get("X-Api-Key") != self.api_key:
            raise web.HTTPUnauthorized()
        if request.match_info["path"].endswith(".svg"):
            return web.Response(text=THUMB_SVG, content_type="image/svg+xml")
        raise web.HTTPNotFound()

    async def _cam(self, request):
        if request.query.get("cam") == "cnc":
            x = int(285 + 120 * math.sin(time.monotonic() * 0.8))
            return web.Response(text=CNC_CAM_SVG.format(x=x, xb=x + 30, clock=time.strftime("%H:%M:%S")),
                                content_type="image/svg+xml")
        prog = min(1.0, self.phase() / 0.9)
        h = int(10 + prog * 110)
        a = time.monotonic() * 1.7
        nz = 300 - 10 - h - 50
        svg = CAM_SVG.format(top=300 - 10 - h, h=h, nozzle=nz + int(6 * math.sin(a)), tip=nz + 40,
                             clock=time.strftime("%H:%M:%S"))
        return web.Response(text=svg, content_type="image/svg+xml")


async def start_demo(cfg, scenario="job"):
    """Start the fake machines and point the config at them."""
    from .config import Config  # noqa: F401  (cfg is a Config)
    dlc = await FakeDlc32(scenario=scenario).start()
    mr = await FakeMoonraker().start()
    pi = await FakePi(dlc, camera_port=mr.port).start()
    cfg.machines = [
        {"kind": "cnc", "name": "3018 CNC", "host": "127.0.0.1", "port": dlc.port, "poll_ms": 250,
         "pi_url": f"http://127.0.0.1:{pi.port}"},
        {"kind": "printer", "name": "3D printer", "url": f"http://127.0.0.1:{mr.port}", "api_key": "",
         "webcam": True, "web_url": f"http://127.0.0.1:{mr.port}"},
    ]
    return dlc, mr, pi
