"""Runs the real FluidNC, with our config and patches, as a simulated 3018.

    ./build.sh sim && python3 -m unittest discover -s tests

FLUIDNC_SIM names the program if it is not where build.sh puts it.
"""
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sim"))
from host import Host  # noqa: E402

PROGRAM = os.environ.get("FLUIDNC_SIM") or os.path.join(HERE, "..", "out", "fluidnc-sim")


class Machine(unittest.TestCase):
    pins = ""

    def setUp(self):
        self.assertTrue(os.path.exists(PROGRAM), f"{PROGRAM} is missing: run ./build.sh sim")
        self.h = Host(PROGRAM, tempfile.mkdtemp(prefix="fluidnc-"), self.pins)
        self.addCleanup(self.h.close)
        self.boot = self.h.wait("Grbl ")
        self.h.until(lambda s: s["State"] == "Alarm")

    def ok(self, line, timeout=5):
        self.assertEqual(self.h.cmd(line, timeout)[0], "ok", line)

    def refused(self, line, error):
        self.assertEqual(self.h.cmd(line)[0], f"error:{error}", line)

    def home(self):
        self.ok("$H", 60)
        self.assertEqual(self.h.status()["State"], "Idle")

    def near(self, axis, value, tol=0.05):
        self.assertAlmostEqual(self.h.position()[axis], value, delta=tol)


class Basics(Machine):
    def test_config_loads_clean(self):
        self.assertEqual([x for x in self.boot if "ERR" in x or "WARN" in x], [])
        self.assertNotIn("ES", self.h.status())

    def test_starts_locked_until_homed(self):
        self.refused("G0 X-1", 9)
        self.home()
        # 1 mm off all three MAX switches, reading 0,0,0
        for a in range(3):
            self.near(a, -1)
        self.assertEqual(self.h.status()["MPos"], "0.000,0.000,0.000")

    def test_unlocked_without_homing(self):
        """Its start position counts as 0, so it can only be jogged away from the MAX ends."""
        self.ok("$X")
        self.ok("$J=G91 X1 F500")       # shortened to nothing, not refused
        time.sleep(0.5)
        self.near(0, -50)
        self.ok("$J=G91 X-3 F500")
        time.sleep(0.8)
        self.near(0, -53)

    def test_z_homes_first(self):
        self.h.write("$H\n")
        self.h.wait("[MSG:Homed:Z]", 30)
        x, y, _ = self.h.position()
        self.assertAlmostEqual(x, -50, delta=1)
        self.assertAlmostEqual(y, -60, delta=1)
        self.h.wait("ok", 60)

    def test_directions(self):
        self.home()
        self.ok("G53 G0 X-10 Y-11 Z-12")
        self.ok("G4 P0.1", 20)
        for a, want in enumerate((-11, -12, -13)):
            self.near(a, want)

    def test_g28_parks_off_the_switches(self):
        """Fusion's Grbl post lifts Z this way at the start and end of every job."""
        self.home()
        self.ok("G53 G0 X-10 Z-12")
        self.ok("G28 G91 Z0", 20)
        self.ok("G90")
        self.ok("G4 P0.1", 20)
        self.near(2, -1)
        self.near(0, -11)
        self.assertEqual(self.h.status()["State"], "Idle")

    def test_settings_match_the_old_ones(self):
        got = dict(x.split("=") for x in self.h.cmd("$$")[1] if x.startswith("$"))
        want = {"$100": 800, "$101": 800, "$102": 800, "$110": 1500, "$111": 1000, "$112": 600,
                "$120": 500, "$121": 500, "$122": 500, "$130": 267, "$131": 309, "$132": 41,
                "$20": 1, "$21": 1, "$22": 1, "$30": 12000, "$32": 0}
        self.assertEqual({k: float(got[k]) for k in want}, {k: float(v) for k, v in want.items()})

    def test_spindle_speed(self):
        self.home()
        for s, duty in ((6000, 0.5), (12000, 1.0), (1200, 0.1)):
            self.ok(f"M3 S{s}")
            self.ok("G4 P0.1")
            self.assertAlmostEqual(self.h.pwm(), duty, delta=0.01)
        self.ok("M5")
        self.ok("G4 P0.1")
        self.assertEqual(self.h.pwm(), 0)

    def test_soft_limit(self):
        self.home()
        self.h.write("G53 G0 Z-41.5\n")
        self.h.wait("ALARM:2")
        self.near(2, -1)

    def test_hard_limit(self):
        self.home()
        self.h.write("$J=G91 X-50 F1000\n")
        self.h.until(lambda s: s["State"] == "Jog")
        self.h.pins("x")
        self.h.wait("ALARM:1")
        x = self.h.position()[0]
        time.sleep(0.3)
        self.near(0, x)
        self.refused("G0 X-1", 9)       # patches/0002: stock FluidNC takes G-code here
        self.h.pins("")
        self.h.reset()
        self.ok("$X")
        self.assertEqual(self.h.status()["State"], "Idle")

    def test_jog_stop_and_overrides(self):
        """The single bytes the Pi sends while something moves."""
        self.home()
        self.ok("$J=G91 X-100 F1000")
        self.h.until(lambda s: s["State"] == "Jog")
        self.h.write(b"\x85")
        self.h.until(lambda s: s["State"] == "Idle", 1)
        self.assertGreater(self.h.position()[0], -20)
        self.ok("$J=G91 X-1 F1000")     # and it still takes commands
        self.h.write(b"\x91\x9a")
        self.h.until(lambda s: s.get("Ov") == "110,100,110", 5)

    def test_homing_refused_while_on_a_switch(self):
        self.h.pins("x")
        self.h.write("$H\n")
        self.h.wait("ALARM:12")
        self.assertEqual(self.h.status()["State"], "Alarm")

    def test_probe(self):
        self.home()
        self.h.pins("plate=-8")
        got = self.h.cmd("G38.2 G91 Z-15 F80", 20)
        self.assertEqual(got[0], "ok")
        prb = [x for x in got[1] if x.startswith("[PRB:")][0]
        self.assertTrue(prb.endswith(":1]"), prb)
        self.assertAlmostEqual(float(prb[5:-1].split(":")[0].split(",")[2]), -7, delta=0.05)

    def test_probe_not_found(self):
        self.home()
        self.h.write("G38.2 G91 Z-2 F200\n")
        self.h.wait("ALARM:5")


class EStop(Machine):
    def assert_latched(self, pressed):
        s = self.h.status()
        self.assertEqual(s["State"], "Alarm")
        self.assertEqual(s.get("ES"), "1" if pressed else "0")
        for line in ("$X", "$H", "$HZ"):
            self.refused(line, 140)
        self.refused("$J=G91 X-1 F100", 8)
        for line in ("G0 X-1", "M3 S1000"):
            self.refused(line, 9)
        self.assertEqual(self.h.pwm(), 0)

    def press_and_check(self):
        self.h.pins("estop")
        self.h.wait("ALARM:13")
        time.sleep(0.02)
        self.assertEqual(self.h.pwm(), 0)
        before = self.h.position()
        self.h.wait("Grbl ")
        time.sleep(0.3)
        self.assertEqual(before, self.h.position())
        self.assert_latched(True)
        self.refused("$EStop/Reset", 140)
        self.h.reset()                          # Ctrl-X does not clear it
        self.assert_latched(True)
        self.h.pins("")                         # nor does letting go
        self.assert_latched(False)
        self.h.reset()
        self.assert_latched(False)
        self.assertEqual(before, self.h.position())
        self.ok("$EStop/Reset")
        self.h.wait("Grbl ")
        s = self.h.until(lambda s: "ES" not in s)
        self.assertEqual(s["State"], "Alarm")   # must home
        self.refused("G0 X-1", 9)
        self.home()

    def test_idle(self):
        self.home()
        self.press_and_check()

    def test_cutting_with_spindle(self):
        self.home()
        self.ok("M3 S6000")
        self.ok("G53 G1 X-100 F1000")
        self.h.until(lambda s: s["State"] == "Run" and self.h.pwm() > 0.4)
        self.press_and_check()

    def test_jogging(self):
        self.home()
        self.ok("$J=G91 X-100 F1000")
        self.h.until(lambda s: s["State"] == "Jog")
        self.press_and_check()

    def test_homing(self):
        self.h.write("$H\n")
        time.sleep(1)
        self.assertEqual(self.h.status()["State"], "Home")
        self.press_and_check()

    def test_hold(self):
        self.home()
        self.ok("M3 S6000")
        self.ok("G53 G1 X-100 F1000")
        self.h.until(lambda s: s["State"] == "Run")
        self.h.write("!")
        self.h.until(lambda s: s["State"] == "Hold:0")
        self.press_and_check()

    def test_already_in_alarm(self):
        self.press_and_check()

    def test_check_mode(self):
        self.home()
        self.ok("$C")
        self.press_and_check()

    def test_spindle_starting(self):
        """Pressed during the 2 s wait after M3: the spindle must not come back on."""
        self.home()
        self.h.write("M3 S12000\n")
        time.sleep(0.5)
        self.press_and_check()

    def test_probing(self):
        self.home()
        self.h.write("G38.2 G91 Z-15 F80\n")
        time.sleep(1)
        self.press_and_check()

    def test_file_from_card(self):
        with open(os.path.join(self.h.dir, "native_sd", "job.nc"), "w") as f:
            f.write("G21 G90\nM3 S6000\n" + "".join(f"G53 G1 X-{i} F1000\n" for i in range(1, 100)))
        self.home()
        self.h.write("$SD/Run=job.nc\n")
        self.h.until(lambda s: s["State"] == "Run")
        self.press_and_check()

    def test_pressed_twice(self):
        self.home()
        self.h.pins("estop")
        self.h.wait("Grbl ")
        self.h.pins("")
        self.assert_latched(False)
        self.press_and_check()


class EStopAtPowerUp(Machine):
    """Button pressed, or not wired, when the board is switched on."""
    pins = "estop"

    def test_starts_stopped(self):
        s = self.h.until(lambda s: s.get("ES") == "1")
        self.assertEqual(s["State"], "Alarm")
        self.refused("$EStop/Reset", 140)
        self.refused("$X", 140)
        self.refused("$H", 140)
        self.h.pins("")
        self.refused("$X", 140)
        self.ok("$EStop/Reset")
        self.h.wait("Grbl ")
        self.home()


if __name__ == "__main__":
    unittest.main()
