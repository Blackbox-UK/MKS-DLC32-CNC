"""python3 -m unittest discover -s tests   (from remote-monitor/)"""
import asyncio
import base64
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from rmon import config  # noqa: E402
from rmon import cnc as cnc_mod  # noqa: E402
from rmon.cnc import CncMonitor  # noqa: E402
from rmon.grbl_status import Status  # noqa: E402
from rmon.printer import PrinterMonitor  # noqa: E402
from rmon.server import make_app  # noqa: E402
from rmon.sim import FakeDlc32, FakeMoonraker, FakePi  # noqa: E402

READ_ONLY = {"server.connection.identify", "server.info", "printer.objects.subscribe",
             "server.files.metadata", "server.webcams.list"}


async def until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


class TestStatusParser(unittest.TestCase):
    def test_mpos_and_cached_wco(self):
        s = Status()
        self.assertTrue(s.parse("<Idle|MPos:-140.000,-80.000,-5.000|FS:0,0|WCO:-150.000,-90.000,-5.000>"))
        self.assertEqual(s.wpos, [10.0, 10.0, 0.0])
        s.parse("<Run|MPos:-139.000,-80.000,-6.000|FS:600,10000>")   # no WCO: cached one is used
        self.assertEqual(s.state, "Run")
        self.assertEqual(s.wpos, [11.0, 10.0, -1.0])
        self.assertEqual((s.feed, s.spindle), (600.0, 10000.0))

    def test_wpos_report(self):
        s = Status()
        s.parse("<Idle|WPos:1.000,2.000,3.000|FS:0,0|WCO:1.000,1.000,1.000>")
        s.parse("<Idle|WPos:1.000,2.000,3.000|FS:0,0>")
        self.assertEqual(s.mpos, [2.0, 3.0, 4.0])

    def test_accessories_and_pins(self):
        s = Status()
        s.parse("<Run|MPos:0,0,0|FS:500,8000|Ov:100,100,110|A:SF|Pn:XZ>")
        self.assertTrue(s.spindle_on and s.flood)
        self.assertEqual(s.ov, [100, 100, 110])
        self.assertEqual(s.pins, "XZ")
        s.parse("<Run|MPos:0,0,0|FS:500,8000>")             # A left out without Ov: unknown, keep
        self.assertTrue(s.spindle_on)
        self.assertEqual(s.pins, "")
        s.parse("<Idle|MPos:0,0,0|FS:0,0|Ov:100,100,100>")  # Ov without A: all off
        self.assertFalse(s.spindle_on or s.flood)

    def test_hold_substate_sd_and_alarm(self):
        s = Status()
        s.parse("<Hold:0|MPos:0,0,0|FS:0,0|SD:42.50,/sd/part.nc|SDLn:120:G1 X1 Y2>")
        self.assertEqual((s.state, s.substate), ("Hold", "0"))
        d = s.as_dict()
        self.assertEqual(d["sd"], {"file": "/sd/part.nc", "pct": 42.5, "line": 120, "text": "G1 X1 Y2"})
        self.assertTrue(s.other_line("ALARM:1"))
        self.assertEqual(s.alarm["text"], "Hard limit")
        s.parse("<Idle|MPos:0,0,0|FS:0,0>")
        self.assertIsNone(s.alarm)
        self.assertIsNone(s.as_dict()["sd"])

    def test_estop_field(self):
        s = Status()
        s.parse("<Alarm|MPos:0,0,0|FS:0,0|ES:1>")
        self.assertEqual(s.as_dict()["estop"], "active")
        s.parse("<Alarm|MPos:0,0,0|FS:0,0|ES:0>")
        self.assertEqual(s.estop, "released")
        self.assertTrue(s.other_line("ALARM:20"))
        self.assertEqual(s.alarm["text"], "Emergency stop")
        s.parse("<Idle|MPos:0,0,0|FS:0,0>")
        self.assertIsNone(s.estop)

    def test_not_status(self):
        self.assertFalse(Status().parse("ok"))


class TestCnc(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dlc = await FakeDlc32(scenario="job", period=60).start()

    async def asyncTearDown(self):
        await self.dlc.stop()

    async def test_reads_status_and_only_sends_status_queries(self):
        m = CncMonitor("CNC", "127.0.0.1", self.dlc.port, poll_ms=100)
        m.start()
        try:
            await until(lambda: m.link == "online" and m.status.wco != [0.0, 0.0, 0.0])
            await asyncio.sleep(0.5)
            snap = m.snapshot()
            self.assertEqual(snap["state"], "Run")
            self.assertTrue(snap["firmware"].startswith("Grbl 1.1"))
            # work = machine - WCO
            self.assertAlmostEqual(snap["wpos"][0], snap["mpos"][0] + 150.0, places=2)
            self.assertIsNotNone(snap["busy_since"])
            self.assertIsNone(snap["job"])   # Pi-streamed job: no file info from the DLC32
        finally:
            await m.stop()
        self.assertGreater(len(self.dlc.received), 3)
        self.assertEqual(set(bytes(self.dlc.received)), {ord("?")})

    async def test_sd_job_shows_progress(self):
        self.dlc.scenario = "sd"
        m = CncMonitor("CNC", "127.0.0.1", self.dlc.port, poll_ms=100)
        m.start()
        try:
            await until(lambda: m.snapshot()["job"] is not None)
            self.assertEqual(m.snapshot()["job"]["file"], "/sd/demo-engrave.nc")
        finally:
            await m.stop()

    async def test_offline_and_slot_taken(self):
        m = CncMonitor("CNC", "127.0.0.1", 1, poll_ms=100)
        m.start()
        try:
            await until(lambda: m.link == "offline")
            self.assertIn("Can't reach", m.error)
        finally:
            await m.stop()
        # another telnet client already has the DLC32's only slot
        r, w = await asyncio.open_connection("127.0.0.1", self.dlc.port)
        m = CncMonitor("CNC", "127.0.0.1", self.dlc.port, poll_ms=100)
        m.start()
        try:
            await until(lambda: "another telnet client" in m.error)
            self.assertNotEqual(m.link, "online")
        finally:
            await m.stop()
            w.close()


class TestPiFeed(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved = cnc_mod.PI_LOST_S, cnc_mod.PI_RETRY_S
        cnc_mod.PI_LOST_S, cnc_mod.PI_RETRY_S = 1.0, 1.0
        self.dlc = await FakeDlc32(scenario="job", period=60).start()
        self.dlc.t0 -= 20
        self.pi = await FakePi(self.dlc, camera_port=8080).start()
        self.m = CncMonitor("CNC", "127.0.0.1", self.dlc.port, poll_ms=100, pi_url=f"http://127.0.0.1:{self.pi.port}")
        self.m.start()

    async def asyncTearDown(self):
        await self.m.stop()
        await self.pi.stop()
        await self.dlc.stop()
        cnc_mod.PI_LOST_S, cnc_mod.PI_RETRY_S = self.saved

    async def test_pi_first_with_job_info_and_no_telnet(self):
        m = self.m
        await until(lambda: m.source == "pi")
        await asyncio.sleep(0.5)
        s = m.snapshot()
        self.assertEqual(s["link"], "online")
        self.assertEqual(s["state"], "Run")
        self.assertEqual(s["job"]["file"], "demo-engrave.nc")
        self.assertEqual(s["job"]["lines"], 48)
        self.assertAlmostEqual(s["job"]["pct"], 20 / 51 * 100, delta=3)
        self.assertAlmostEqual(s["wpos"][0], s["mpos"][0] + 150.0, places=2)
        self.assertEqual(m.webcam["snapshot_url"], "http://127.0.0.1:8080/webcam/?action=snapshot&cam=cnc")
        self.assertEqual(self.dlc.received, b"")       # DLC32 telnet slot left alone
        self.assertEqual(m.link, "idle")

    async def test_falls_back_to_dlc32_and_back(self):
        m = self.m
        await until(lambda: m.source == "pi")
        self.pi.up = False
        await until(lambda: m.source == "dlc32", timeout=8)
        s = m.snapshot()
        self.assertIn("not answering", s["note"])
        self.assertIsNone(s["job"])
        self.assertEqual(set(bytes(self.dlc.received)), {ord("?")})
        self.pi.up = True
        await until(lambda: m.source == "pi", timeout=8)
        await until(lambda: self.dlc.clients == 0)   # telnet hung up to free the slot
        n = len(self.dlc.received)
        await asyncio.sleep(0.5)
        self.assertEqual(len(self.dlc.received), n)

    async def test_estop_from_both_sources(self):
        m = self.m
        self.dlc.estop = "active"
        await until(lambda: m.source == "pi" and m.snapshot()["estop"] == "active")
        self.assertEqual(m.snapshot()["state"], "Alarm")
        self.assertIsNone(m.snapshot()["job"])
        self.pi.up = False
        await until(lambda: m.source == "dlc32", timeout=8)
        await until(lambda: m.snapshot()["estop"] == "active")
        self.dlc.estop = "released"
        await until(lambda: m.snapshot()["estop"] == "released")
        self.dlc.estop = None
        await until(lambda: m.snapshot()["estop"] is None)

    async def test_pi_without_dlc32_link(self):
        m = self.m
        self.pi.link_ok = False
        await until(lambda: m.source == "dlc32")
        self.assertIn("can't reach the DLC32", m.snapshot()["note"])

    async def test_everything_down(self):
        await self.dlc.stop()
        self.pi.link_ok = False
        m = CncMonitor("CNC", "127.0.0.1", 1, poll_ms=100, pi_url=f"http://127.0.0.1:{self.pi.port}")
        m.start()
        try:
            await until(lambda: m.snapshot()["link"] == "offline")
            err = m.snapshot()["error"]
            self.assertIn("Pi controller has no link", err)
            await until(lambda: "DLC32:" in m.snapshot()["error"])
        finally:
            await m.stop()


class TestPrinter(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mr = await FakeMoonraker(period=600).start()
        self.mr.t0 -= 0.45 * 600   # mid-print

    async def asyncTearDown(self):
        await self.mr.stop()

    def monitor(self, **kw):
        return PrinterMonitor("Printer", f"http://127.0.0.1:{self.mr.port}",
                              web_url=f"http://127.0.0.1:{self.mr.port}", **kw)

    async def test_print_status(self):
        m = self.monitor()
        m.start()
        try:
            await until(lambda: m.link == "online" and m.metadata and m.webcam)
            await asyncio.sleep(1.2)   # at least one notify_status_update
            s = m.snapshot()
            self.assertEqual(s["state"], "printing")
            self.assertEqual(s["klippy"], "ready")
            self.assertAlmostEqual(s["progress"], 0.5, delta=0.02)    # from file position
            self.assertGreater(s["extruder"]["temp"], 200)
            self.assertEqual(s["bed"]["target"], 60.0)
            self.assertEqual(s["layers"], 240)
            self.assertIsNotNone(s["left_slicer"])
            self.assertTrue(s["thumbnail"])
            self.assertIn("benchy-300x300", m.thumbnail_url())
            self.assertIn("/server/files/gcodes/benchy/.thumbs/", m.thumbnail_url())
            self.assertEqual(m.webcam["snapshot_url"], f"http://127.0.0.1:{self.mr.port}/webcam/?action=snapshot")
        finally:
            await m.stop()
        self.assertTrue(set(self.mr.calls) <= READ_ONLY, self.mr.calls)

    async def test_waits_for_klippy(self):
        self.mr.klippy = "startup"
        m = self.monitor()
        m.start()
        try:
            await until(lambda: m.link == "online" and m.klippy == "startup")
            self.assertNotIn("printer.objects.subscribe", self.mr.calls)
            self.mr.klippy = "ready"
            await until(lambda: m.klippy == "ready" and "print_stats" in m.objects, timeout=6)
        finally:
            await m.stop()

    async def test_offline(self):
        m = PrinterMonitor("Printer", "http://127.0.0.1:1")
        m.start()
        try:
            await until(lambda: m.link == "offline")
            self.assertIn("Can't reach Moonraker", m.error)
        finally:
            await m.stop()


class TestWebServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dlc = await FakeDlc32().start()
        self.mr = await FakeMoonraker().start()
        self.mr.t0 -= 0.3 * 600

    async def asyncTearDown(self):
        await self.dlc.stop()
        await self.mr.stop()

    def cfg(self, password=""):
        cp = config.configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
        cp.read_string(f"""
[server]
password = {password}
[cnc]
name = 3018
host = 127.0.0.1
port = {self.dlc.port}
poll_ms = 100
webcam_url = http://127.0.0.1:{self.mr.port}/webcam/?action=snapshot&cam=cnc
[printer]
url = 127.0.0.1:{self.mr.port}
web_url = http://127.0.0.1:{self.mr.port}
[printer2]
enabled = no
url = nowhere:7125
""")
        return config.from_parser(cp)

    async def test_end_to_end(self):
        async with TestClient(TestServer(make_app(self.cfg()))) as c:
            ws = await c.ws_connect("/ws")
            msg = await ws.receive_json(timeout=5)
            self.assertEqual([m["kind"] for m in msg["machines"]], ["cnc", "printer"])
            # wait until both machines report in over the websocket
            for _ in range(50):
                msg = await ws.receive_json(timeout=5)
                cnc, pr = msg["machines"]
                if cnc["link"] == "online" and pr["link"] == "online" and pr["thumbnail"] and pr["webcam"]:
                    break
            self.assertEqual(cnc["state"], "Run")
            self.assertEqual(pr["state"], "printing")
            await ws.close()
            r = await c.get("/api/state")
            self.assertEqual(r.status, 200)
            for path in ("/cam/0", "/cam/1", "/thumb/1"):
                r = await c.get(path)
                self.assertEqual(r.status, 200, path)
                self.assertTrue(r.headers["Content-Type"].startswith("image/"), path)
            self.assertEqual((await c.get("/thumb/0")).status, 404)
            self.assertEqual((await c.get("/cam/9")).status, 404)
            r = await c.get("/")
            self.assertIn("Workshop monitor", await r.text())
            self.assertEqual((await c.get("/static/app.js")).status, 200)
        self.assertEqual(set(bytes(self.dlc.received)), {ord("?")})

    async def test_password(self):
        async with TestClient(TestServer(make_app(self.cfg("s3cret")))) as c:
            self.assertEqual((await c.get("/api/state")).status, 401)
            bad = base64.b64encode(b"x:nope").decode()
            self.assertEqual((await c.get("/api/state", headers={"Authorization": "Basic " + bad})).status, 401)
            good = base64.b64encode(b"anyone:s3cret").decode()
            self.assertEqual((await c.get("/api/state", headers={"Authorization": "Basic " + good})).status, 200)


class TestConfig(unittest.TestCase):
    def test_example_parses(self):
        path = os.path.join(os.path.dirname(__file__), "..", "install", "rmon.ini.example")
        cfg, used = config.load(path)
        self.assertEqual(cfg.port, 8090)
        self.assertEqual([m["kind"] for m in cfg.machines], ["cnc", "printer"])
        self.assertTrue(cfg.machines[1]["url"].startswith("http://"))


if __name__ == "__main__":
    unittest.main()
