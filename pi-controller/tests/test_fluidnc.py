"""The Pi controller with FluidNC on the DLC32.

FluidNCReal runs against the real FluidNC with our config and patches, built for a PC
(../fluidnc/build.sh sim). It is skipped if that program isn't there. FLUIDNC_SIM can name it.
"""
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FLUID = os.path.join(HERE, "..", "..", "fluidnc")
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(FLUID, "sim"))
os.environ["SDL_VIDEODRIVER"] = "dummy"

from cncui import fluidnc  # noqa: E402
from cncui import gcode  # noqa: E402
from cncui import grbl as G  # noqa: E402

PROGRAM = os.environ.get("FLUIDNC_SIM") or os.path.join(FLUID, "out", "fluidnc-sim")
BANNER = "Grbl 4.1 [FluidNC v4.1.1-dlc32-1 (esp32-wifi) '$' for help]"


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Parsing(unittest.TestCase):
    def test_version(self):
        self.assertEqual(fluidnc.version(BANNER), "FluidNC v4.1.1-dlc32-1")
        self.assertEqual(fluidnc.version("[VER:4.1 FluidNC v4.1.1 (esp32-wifi) :]"), "FluidNC v4.1.1")
        self.assertEqual(fluidnc.version("Grbl 1.3a ['$' for help]"), "")

    def test_escape(self):
        self.assertEqual(fluidnc.escape("50% off! ok?~"), "50%25 off%21 ok%3F%7E")

    def test_sd_listing(self):
        d = fluidnc.SdListing()
        for s in ("[FILE: top.nc|SIZE:12]", "[DIR:sub]", "[FILE:  in side.gcode|SIZE:34]", "[DIR: deep]",
                  "[FILE:   x.nc|SIZE:5]", "[FILE:  photo.jpg|SIZE:9]", "[FILE: last.nc|SIZE:1]"):
            d.line(s)
        self.assertEqual(d.files, [("/top.nc", 12), ("/sub/in side.gcode", 34), ("/sub/deep/x.nc", 5),
                                   ("/last.nc", 1)])

    def test_wifi_status(self):
        net = fluidnc.parse_wifi_status([
            "Web port: 80", "Hostname: fluidnc", "Current WiFi Mode: STA (AA:BB:CC:DD:EE:FF)",
            "Connected to: My Net: 2", "Signal: 64%", "Channel: 6", "IP Mode: DHCP", "IP: 192.168.1.9",
            "Gateway: 192.168.1.1", "Disabled Mode: AP (AA:BB:CC:DD:EE:FF)"])
        self.assertEqual(net, {"mode": "STA", "state": "connected", "signal": 64, "ip": "192.168.1.9",
                               "ssid": "My Net: 2"})
        self.assertEqual(fluidnc.parse_wifi_status(["Current WiFi Mode: STA (x)"])["state"], "not connected")
        ap = fluidnc.parse_wifi_status(["Current WiFi Mode: AP (x)", "SSID: FluidNC", "IP: 192.168.0.1"])
        self.assertEqual((ap["mode"], ap["state"], ap["ssid"]), ("AP", "ap", "FluidNC"))
        self.assertEqual(fluidnc.parse_wifi_status(["Current WiFi Mode: Off"])["mode"], "OFF")

    def test_network_list(self):
        text = ['{"AP_LIST":[', '{"SSID":"Home","SIGNAL":"40","IS_PROTECTED":"1"},', '{"SSID":"Work \\"shop\\"","SIG',
                'NAL":"80","IS_PROTECTED":"0"},', '{"SSID":"Home","SIGNAL":"70","IS_PROTECTED":"1"}]}']
        want = [("Work \"shop\"", 80, False), ("Home", 70, True)]
        for lines in (text, [f"[MSG:JSON:{s}]" for s in text]):
            self.assertEqual([(a["ssid"], a["signal"], a["locked"]) for a in fluidnc.parse_aps(lines)], want)
        self.assertEqual(fluidnc.parse_aps(['{"AP_LIST":[', "]}"]), [])
        self.assertEqual(fluidnc.parse_aps(["noise"]), [])


class Scripted:
    """A link that records what is sent; the test plays the controller."""
    name, is_open, port_open = "test", True, ""

    def __init__(self):
        self.sent = b""

    def write(self, data):
        self.sent += data

    def close(self):
        pass


class Protocol(unittest.TestCase):
    def setUp(self):
        self.link = Scripted()
        self.g = G.Grbl(self.link)
        self.say(BANNER, "<Idle|MPos:0.000,0.000,0.000|FS:0,0>")
        self.answer("ok", 3)  # $I $$ $G
        self.link.sent = b""

    def say(self, *lines):
        for s in lines:
            self.g.handle_line(s)
            self.g._service()

    def answer(self, line, n=1):
        for _ in range(n):
            self.g._service()
            self.say(line)

    def sent(self):
        self.g._service()
        s, self.link.sent = self.link.sent.replace(b"?", b""), b""
        return s

    def test_version_and_texts(self):
        self.assertEqual(self.g.version, "FluidNC v4.1.1-dlc32-1")
        self.say("ALARM:14")
        self.assertIn("home the machine", self.g.msg)
        self.say("error:162")
        self.assertIn("config.yaml", self.g.msg)

    def test_unlock_after_limit_alarm(self):
        self.say("ALARM:1", "<Alarm|MPos:0.000,0.000,0.000|FS:0,0>")
        self.g.unlock()
        self.assertEqual(self.sent(), b"\x18")
        self.say("ALARM:14", BANNER)
        self.assertEqual(self.sent(), b"$X\n")

    def test_unlock_when_only_unhomed(self):
        self.say("ALARM:14", "<Alarm|MPos:0.000,0.000,0.000|FS:0,0>")
        self.g.unlock()
        self.assertEqual(self.sent(), b"$X\n")

    def test_e_stop_drops_a_waiting_home(self):
        self.say("ALARM:2", "<Alarm|MPos:0.000,0.000,0.000|FS:0,0>")
        self.g.home()
        self.assertEqual(self.sent(), b"\x18")
        self.say("<Alarm|MPos:0.000,0.000,0.000|FS:0,0|Pn:E|ES:1>", BANNER)
        self.assertNotIn(b"$H", self.sent())

    def test_restart_is_noticed(self):
        self.say("[MSG:RST]")
        self.assertEqual(self.g.estop, "released")
        self.assertTrue(self.g.estop_restarted)

    def test_join_and_expected_restart(self):
        g = self.g
        self.assertEqual(g.net_join("My Net", "pass!word"), "restart")
        for want in (b"$Sta/SSID=My Net\n", b"$Sta/Password=pass%21word\n", b"$WiFi/Mode=STA\n",
                     b"$System/Control=RESTART\n"):
            self.assertEqual(self.sent(), want)
            self.say("ok")
        self.assertNotIn("pass%21", " ".join(t for _, t in g.log))
        g._last_rx -= 5  # silent while it starts
        g._service()
        self.say("[MSG:RST]", BANNER)
        self.assertIsNone(g.estop)
        self.say("[MSG:RST]")  # but the next one was not asked for
        self.assertIsNotNone(g.estop)

    def test_wifi_answers(self):
        g = self.g
        g.net_status()
        self.assertEqual(self.sent(), b"$WiFi/Status\n")
        self.say("Current WiFi Mode: STA (x)", "Connected to: Home", "<Idle|MPos:0,0,0|FS:0,0>", "IP: 10.0.0.5",
                 "ok")
        self.assertEqual((g.net["ssid"], g.ip), ("Home", "10.0.0.5"))
        g.net_scan()
        self.assertEqual(self.sent(), b"$WiFi/ListAPs\n")
        self.say('{"AP_LIST":[', "]}", "ok")
        self.assertTrue(g.scan_busy)  # so the screen asks again
        g.net_scan()
        self.sent()
        self.say('{"AP_LIST":[', '{"SSID":"Home","SIGNAL":"40","IS_PROTECTED":"1"}]}', "ok")
        self.assertFalse(g.scan_busy)
        self.assertEqual(g.aps[0]["ssid"], "Home")

    def test_info_lines_stay_in_the_log(self):
        self.say("[MSG:Homed:Z]", "[MSG:INFO: Connecting to STA]")
        self.assertEqual(self.g.msg, "Homed:Z")
        self.say("[MSG:ERR: SD card not mounted]")
        self.assertTrue(self.g.msg_err)

    def test_other_firmware_unchanged(self):
        g = self.g
        self.say("Grbl 1.3a ['$' for help]", "ALARM:1", "<Alarm|MPos:0.000,0.000,0.000|FS:0,0>")
        self.assertFalse(g.fluidnc)
        self.answer("ok", 3)
        self.link.sent = b""
        g.unlock()
        self.assertEqual(self.sent(), b"$X\n")
        self.say("ok")
        self.answer("ok")  # $G
        self.link.sent = b""
        g.net_status()
        self.assertEqual(self.sent(), b"$Net/Status\n")


class HostLink:
    """The PC build of FluidNC as a link."""
    name, port, port_open = "FluidNC", "sim", "sim"

    def __init__(self, host):
        self.h = host
        self.is_open = False

    def open(self):
        self.is_open = True
        return True

    def close(self):
        self.is_open = False

    def write(self, data):
        self.h.write(data)

    def readline(self, timeout):
        import queue
        try:
            return self.h.lines.get(timeout=timeout) if timeout else self.h.lines.get_nowait()
        except queue.Empty:
            return None


@unittest.skipUnless(os.path.exists(PROGRAM), "the PC build of FluidNC is missing (fluidnc/build.sh sim)")
class FluidNCReal(unittest.TestCase):
    def setUp(self):
        from host import Host
        self.h = Host(PROGRAM, tempfile.mkdtemp(prefix="fluidnc-pi-"))
        self.addCleanup(self.h.close)
        self.h.wait("Grbl ")
        self.g = G.Grbl(HostLink(self.h))
        self.g.start()
        self.addCleanup(self.g.shutdown)
        self.until(lambda g: g.connected and g.settings and g.queue_idle())

    def until(self, cond, timeout=10):
        self.assertTrue(wait(lambda: cond(self.g), timeout), f"{self.g.state_text} {list(self.g.log)[-12:]}")

    def home(self):
        self.g.home()
        self.until(lambda g: g.state == G.ST_HOME)
        self.until(lambda g: g.state == G.ST_IDLE and g.queue_idle(), 40)

    def job(self, lines):
        path = os.path.join(self.h.dir, "job.nc")
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        return gcode.load(path)

    def test_connect_home_and_jog(self):
        g = self.g
        self.assertTrue(g.version.startswith("FluidNC v4.1.1"), g.version)
        self.assertEqual(g.state, G.ST_ALARM)
        self.assertFalse(g.can_move)
        self.assertEqual(g.spindle_max, 12000)
        self.home()
        self.assertEqual(g.mpos, (0, 0, 0))
        g.send("$J=G91 G21 X-5 F1500")
        self.until(lambda g: g.state == G.ST_JOG)
        self.until(lambda g: g.state == G.ST_IDLE)
        self.assertAlmostEqual(g.mpos[0], -5, places=2)
        g.send("$J=G91 G21 X-100 F1000")
        self.until(lambda g: g.state == G.ST_JOG)
        g.jog_cancel()
        self.until(lambda g: g.state == G.ST_IDLE, 3)
        self.assertGreater(g.mpos[0], -20)

    def test_every_screen_draws(self):
        from cncui.app import App, load_config
        self.g.shutdown()
        app = App(load_config(None), link=HostLink(self.h), headless=True)
        self.g = app.grbl
        self.g.start()
        self.addCleanup(self.g.shutdown)
        self.until(lambda g: g.connected and g.fluidnc and g.queue_idle())
        for scr in app.screens:
            app.show(scr)
            app.screen.update()
            app.draw()

    def test_machine_test_script_refuses(self):
        sys.path.insert(0, os.path.join(HERE, "..", "tools"))
        from test_machine_test import QuietConsole, mt
        self.g.shutdown()
        con = QuietConsole()
        m = mt.Machine(HostLink(self.h), con)
        self.assertTrue(m.open())
        self.addCleanup(m.close)
        with self.assertRaises(mt.Quit):
            mt.Tester(m, con, None).stage_link()
        self.assertTrue(any("FluidNC" in s for s in con.lines))

    def test_home_one_axis(self):
        for a in "ZXY":
            self.g.home(a)
            self.until(lambda g: g.state == G.ST_HOME)
            self.until(lambda g: g.state != G.ST_HOME and g.queue_idle(), 40)
        self.assertEqual(self.g.state, G.ST_IDLE)

    def test_run_a_job(self):
        g = self.g
        self.home()
        g.send("G10 L20 P0 X0 Y0 Z0")
        lines = ["G21 G90 G17", "M3 S6000", "G0 X-1 Y-1"]
        for i in range(60):
            lines += [f"G1 X{-1 - i % 3} Y-{1 + i % 2} F1000"]
        lines += ["G2 X-3 Y-4 I0 J-1", "M5", "G0 X0 Y0", "M30"]
        self.until(lambda g: g.can_move and g.queue_idle())
        self.assertTrue(g.start_job(self.job(lines)))
        self.until(lambda g: g.spindle_on, 5)
        self.until(lambda g: g.job.state == g.job.DONE, 60)
        self.assertEqual(g.job.errors, 0)
        self.assertEqual(self.h.pwm(), 0)

    def test_stop_a_job(self):
        g = self.g
        self.home()
        self.until(lambda g: g.can_move and g.queue_idle())
        g.start_job(self.job(["M3 S6000", "G53 G1 X-200 F1000"]))
        self.until(lambda g: g.state == G.ST_RUN and self.h.pwm() > 0.4)
        g.stop_job()
        self.until(lambda g: g.job.state == g.job.ABORTED)
        self.until(lambda g: g.state == G.ST_IDLE)
        self.assertEqual(self.h.pwm(), 0)
        self.until(lambda g: g.can_move)

    def test_limit_switch_then_unlock(self):
        g = self.g
        self.home()
        g.send("$J=G91 G21 X-50 F1000")
        self.until(lambda g: g.state == G.ST_JOG)
        self.h.pins("x")
        self.until(lambda g: g.state == G.ST_ALARM and g.alarm_code == 1)
        time.sleep(0.6)
        g.unlock()  # still on the switch: this is how you get off it
        self.until(lambda g: g.state == G.ST_IDLE and g.queue_idle())
        x = g.mpos[0]
        g.send("$J=G91 G21 X2 F500")
        self.until(lambda g: g.state == G.ST_IDLE and abs(g.mpos[0] - x - 2) < 0.01)
        self.h.pins("")
        self.home()

    def test_probe(self):
        g = self.g
        self.home()
        self.h.pins("plate=-8")
        for c in ("G38.2 G91 Z-15 F200", "G10 L20 P0 Z19.25", "G91 G0 Z5", "G90"):
            g.send(c)
        self.until(lambda g: g.queue_idle() and g.state == G.ST_IDLE and abs(g.wpos[2] - 24.25) < 0.02, 20)

    def test_estop(self):
        g = self.g
        self.home()
        self.until(lambda g: g.can_move and g.queue_idle())
        g.start_job(self.job(["M3 S6000", "G53 G1 X-200 F1000"]))
        self.until(lambda g: g.state == G.ST_RUN and self.h.pwm() > 0.4)
        self.h.pins("estop")
        self.until(lambda g: g.estop == "active" and g.estop_dlc, 3)
        self.assertEqual(self.h.pwm(), 0)
        self.assertEqual(g.job.state, g.job.ABORTED)
        self.assertFalse(g.send("$X"))
        time.sleep(1.5)
        self.assertEqual(g.estop, "active")
        self.h.pins("")
        self.until(lambda g: g.estop == "released", 3)
        g.clear_estop()
        self.until(lambda g: g.estop is None, 5)
        self.until(lambda g: g.queue_idle())
        self.assertEqual(g.state, G.ST_ALARM)
        self.home()
        self.assertTrue(g.can_move)

    def test_sd_card(self):
        g = self.g
        sd = os.path.join(self.h.dir, "native_sd")
        os.makedirs(os.path.join(sd, "parts"))
        with open(os.path.join(sd, "parts", "a b.nc"), "w") as f:
            f.write("G21 G90\n" + "".join(f"G53 G1 X-{i} F1500\n" for i in range(1, 60)))
        self.home()
        g.send("$SD/List")
        self.until(lambda g: g.sd_files and not g.sd_files_loading)
        self.assertEqual([n for n, _ in g.sd_files], ["/parts/a b.nc"])
        self.until(lambda g: g.can_move and g.queue_idle())
        g.OK_TIMEOUT = 0.5  # the answer only comes at the end of the file
        g.send("$SD/Run=/parts/a b.nc")
        self.until(lambda g: g.sd_running and g.sd_pct > 0)
        time.sleep(1)
        self.assertFalse(g.queue_idle())
        g.stop_job()
        self.until(lambda g: g.state == G.ST_IDLE and not g.sd_running)
        self.until(lambda g: g.can_move)


if __name__ == "__main__":
    unittest.main()
