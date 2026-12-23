"""Tests for tools/machine_test.py (the first power-up test) against the simulator.

Run:  python3 -m unittest discover -s tests   (from the pi-controller folder)
"""
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))

import machine_test as mt  # noqa: E402
from cncui.link import SimLink  # noqa: E402
from cncui.sim import SimGrbl  # noqa: E402


class QuietConsole(mt.Console):
    def __init__(self):
        super().__init__(None)
        self.color = False
        self.lines = []

    def say(self, s=""):
        self.lines.append(s)

    def key_pressed(self):
        return None


class MachineTest(unittest.TestCase):
    def setUp(self):
        self.con = QuietConsole()
        self.m = mt.Machine(SimLink(SimGrbl(speed=20.0)), self.con)
        self.assertTrue(self.m.open())
        self.assertIsNotNone(self.m.fresh_status(3))

    def tearDown(self):
        self.m.close()

    def test_status_parse_wpos_and_pins(self):
        self.m.handle("<Idle|MPos:1.000,2.000,3.000|FS:0,0|WCO:1.000,1.000,1.000|Pn:XP>")
        self.assertEqual(self.m.pos, (1.0, 2.0, 3.0))
        self.assertEqual(self.m.status["pins"], "XP")
        self.m.handle("<Run|WPos:5.000,6.000,7.000|FS:500,3000>")
        self.assertEqual(self.m.pos, (6.0, 7.0, 8.0))
        self.assertEqual(self.m.status["rpm"], 3000.0)

    def test_settings_and_jog(self):
        settings, lines = self.m.read_settings()
        self.assertEqual(settings["30"], "12000")
        self.assertTrue(any(ln.startswith("$33=") for ln in lines))
        ok, err, _ = self.m.cmd("$J=G91 X1 F300")
        self.assertFalse(ok)
        self.assertEqual(err, "9")  # locked in Alarm at power-up
        self.assertTrue(self.m.cmd("$X")[0])
        before = self.m.fresh_status()["pos"]
        self.assertTrue(self.m.cmd("$J=G91 G21 X2 F300")[0])
        self.assertTrue(self.m.wait_motion(10, watch=False))
        self.m.fresh_status()
        self.assertAlmostEqual(self.m.pos[0] - before[0], 2.0, places=3)

    def test_stop_resets_and_raises(self):
        self.m.cmd("$X")
        self.m.cmd("M3 S3000")
        self.assertEqual(self.m.fresh_status()["rpm"], 3000)  # A isn't in every report
        with self.assertRaises(mt.Stop):
            self.m.stop("test")
        self.assertEqual(self.m.fresh_status()["rpm"], 0)

    def wire(self, noise=None):
        args = types.SimpleNamespace(wire_seconds=0.7, wire_rpm=8000.0)
        sim = self.m.link.sim
        self.con.yes = lambda prompt, default=False: True
        self.m.cmd("$X")
        before = self.m.fresh_status()["pos"]
        self.spindle_seen = False

        def damage(data):
            self.spindle_seen |= sim.spindle_on
            return noise(data, sim) if noise else data
        sim.noise = damage
        t = mt.Tester(self.m, self.con, args)
        t.run_stage("wire")
        sim.noise = None
        st = self.m.fresh_status()
        self.assertTrue(self.spindle_seen, self.con.lines)
        self.assertEqual((st["pos"], st["state"], st["rpm"]), (before, "Idle", 0))
        return t.results[-1]

    def test_wire_clean(self):
        self.assertEqual(self.wire()[1:], ("PASS", "0 damaged with spindle off, 0 damaged with spindle on"))

    def test_wire_damage_with_the_spindle_on(self):
        n = [0]

        def noise(data, sim):
            if sim.state == "Check" and sim.spindle_on and data.startswith(b"G2 "):
                n[0] += 1
                if n[0] == 5:
                    return data.replace(b"J", b"K")
                if n[0] == 9:
                    return data.replace(b"\n", b"J")  # lost line end: one answer fewer
            return data
        res = self.wire(noise)
        self.assertEqual(res[1], "FAIL")
        self.assertRegex(res[2], r"^0 damaged with spindle off, [2-9] damaged with spindle on$")

    def test_wire_reset_by_damage(self):
        def noise(data, sim):
            return b"\x18" if sim.state == "Check" and data.startswith(b"G2 ") else data
        self.assertEqual(self.wire(noise)[1], "FAIL")


if __name__ == "__main__":
    unittest.main()
