"""Protocol, streaming and UI tests against the simulated controller.

Run:  python3 -m unittest discover -s tests   (from the pi-controller folder)
"""
import os
import random
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
os.environ["SDL_VIDEODRIVER"] = "dummy"

from cncui import gcode  # noqa: E402
from cncui import grbl as G  # noqa: E402
from cncui import linkcheck  # noqa: E402
from cncui.app import App, load_config  # noqa: E402
from cncui.check import LineChecker  # noqa: E402
from cncui.link import SimLink, _LineBuffer  # noqa: E402
from cncui.screens.jog import auto_feeds  # noqa: E402
from cncui.sim import SimGrbl, demo_program  # noqa: E402


def wait(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def make_job(lines):
    with tempfile.NamedTemporaryFile("w", suffix=".nc", delete=False) as f:
        f.write("\n".join(lines))
    job = gcode.load(f.name)
    os.unlink(f.name)
    return job


class GrblTest(unittest.TestCase):
    def setUp(self):
        self.sim = SimGrbl(speed=20.0)
        self.g = G.Grbl(SimLink(self.sim))
        self.g.start()
        self.assertTrue(wait(lambda: self.g.connected and self.g.settings))

    def tearDown(self):
        self.g.shutdown()

    def unlock(self):
        self.g.send("$X")
        self.assertTrue(wait(lambda: self.g.state == G.ST_IDLE))

    def test_startup_reads_version_settings_modal(self):
        g = self.g
        self.assertEqual(g.state, G.ST_ALARM)
        self.assertTrue(g.version.startswith("Grbl 1.3a"))
        self.assertEqual(g.spindle_max, 12000.0)
        self.assertTrue(wait(lambda: g.modal.startswith("G0 G54")))

    def test_status_parsing_wco(self):
        g = self.g
        g.handle_line("<Idle|MPos:-10.000,-20.000,-3.000|FS:0,0|WCO:-11.000,-22.000,-4.000|Ov:110,100,90|A:SF>")
        self.assertEqual(g.wpos, (1.0, 2.0, 1.0))
        self.assertEqual(g.ov, (110, 100, 90))
        self.assertTrue(g.spindle_on and g.flood and not g.mist)
        g.handle_line("<Run|WPos:5.000,6.000,7.000|FS:500,8000|SD:12.50,/a.nc|SDLn:42:G1 X1>")
        self.assertEqual(g.mpos, (-6.0, -16.0, 3.0))
        self.assertTrue(g.sd_running)
        self.assertEqual(g.sd_line, 42)
        self.assertEqual(g.sd_line_text, "G1 X1")
        self.assertTrue(g.spindle_on and g.flood)  # no Ov: this report says nothing about them
        g.handle_line("<Run|WPos:5.000,6.000,7.000|FS:500,0|Ov:100,100,100>")
        self.assertFalse(g.spindle_on or g.flood)

    def test_spindle_state_does_not_flicker(self):
        self.unlock()
        g = self.g
        g.send("M3 S6000")
        self.assertTrue(wait(lambda: g.spindle_on))
        seen = set()
        end = time.time() + 3.0
        while time.time() < end:
            seen.add(g.spindle_on)
            time.sleep(0.01)
        self.assertEqual(seen, {True})
        g.send("M5")
        self.assertTrue(wait(lambda: not g.spindle_on, 2))

    def test_stream_job_completes_without_overflow(self):
        self.unlock()
        g = self.g
        with tempfile.NamedTemporaryFile("w", suffix=".nc", delete=False) as f:
            f.write("\n".join(demo_program() * 3))
        job = gcode.load(f.name)
        os.unlink(f.name)
        self.assertTrue(g.start_job(job))
        self.assertTrue(wait(lambda: g.job.state == G.PiJob.DONE, 60))
        self.assertEqual(g.job.acked, job.total)
        self.assertFalse(self.sim.overflow)
        self.assertLessEqual(self.sim.rx_peak, 127)
        # every line arrived, in order
        self.assertEqual([x for x in self.sim.received if x in job.lines][-job.total:], job.lines)
        # UI commands are refused while streaming
        g.job.state = G.PiJob.RUNNING
        self.assertFalse(g.send("G0 X0", quiet=True))

    def test_stop_job_holds_then_resets(self):
        self.unlock()
        g = self.g
        self.sim.speed = 1.0
        job = gcode.Job("x")
        job.lines = ["G1 X50 F300"] * 3
        job.src_line = [1, 2, 3]
        job.seg_end = [1, 2, 3]
        job.t_end = [10, 20, 30]
        job.segs = [(0, 0, 0, 50, 0, 0, 1)] * 3
        job.est_seconds = 30
        g.start_job(job)
        self.assertTrue(wait(lambda: g.state == G.ST_RUN))
        g.stop_job()
        self.assertTrue(wait(lambda: g.job.state == G.PiJob.ABORTED, 8))
        self.assertTrue(wait(lambda: g.state == G.ST_IDLE, 5), g.state_text)  # no alarm: reset at rest

    def test_error_pauses_job(self):
        self.unlock()
        g = self.g
        job = gcode.Job("x")
        job.lines = ["G0 X1", "G1 X2", "G1 X3 F100"]
        job.src_line = [1, 2, 3]
        job.seg_end = [1, 2, 3]
        job.t_end = [1, 2, 3]
        job.segs = [(0, 0, 0, 1, 0, 0, 0)] * 3
        job.est_seconds = 3
        g.start_job(job)
        # "G1 X2" without any feed rate set: Grbl error 22 (the sim is lenient, so inject it)
        self.assertTrue(wait(lambda: g.job.acked >= 1))
        g._inflight.appendleft((6, "job", 1))
        g.handle_line("error:22")
        self.assertEqual(g.job.state, G.PiJob.PAUSED)
        self.assertIn("error 22", g.job.error_msg)
        self.assertIn("line 2: G1 X2", [t for _, t in g.log])
        g.resume_job()  # the controller skipped that line: going on would cut in the wrong place
        time.sleep(0.2)
        self.assertEqual(g.job.state, G.PiJob.PAUSED)
        self.assertNotIn("[resume]", [t for _, t in g.log])
        g.stop_job()
        self.assertTrue(wait(lambda: g.job.state == G.PiJob.ABORTED, 8))

    def test_line_damaged_on_the_wire_stops_the_job(self):
        self.unlock()
        g = self.g
        lines = ["G21 G90 G17", "G0 X0 Y0", "F600"] + ["G2 X2 Y0 I1 J0", "G2 X0 Y0 I-1 J0"] * 30
        job = make_job(lines)
        self.assertIsNone(job.reject)
        # one flipped bit: G2 arrives as W2
        self.sim.noise = lambda data: data.replace(b"G2", b"W2") if g.job.sent == 20 else data
        self.assertTrue(g.start_job(job))
        self.assertTrue(wait(lambda: g.job.state == G.PiJob.PAUSED, 20))
        self.assertIn("error 20", g.job.error_msg)
        self.assertLess(g.job.sent, job.total)

    def test_bad_file_is_not_started(self):
        self.unlock()
        job = make_job(["G21 G90", "G0 X0 Y0", "G2 X5 Y0 I1 J0 F100"])
        self.assertEqual(job.reject, (2, 33))
        self.assertFalse(self.g.start_job(job))
        self.assertIn("Line 3: error 33", self.g.msg)

    def test_alarm_clears_queue(self):
        g = self.g
        self.unlock()
        g.send("G38.2 G91 Z-1 F2000")  # fails: no contact within 1 mm -> ALARM:5
        g.send("G10 L20 P0 Z0")
        g.send("G91 G0 Z5")
        self.assertTrue(wait(lambda: g.state == G.ST_ALARM))
        time.sleep(0.3)
        self.assertNotIn("G10 L20 P0 Z0", self.sim.received)

    def test_probe_sequence_sets_z(self):
        g = self.g
        self.unlock()
        for c in ("G38.2 G91 Z-50 F600", "G10 L20 P0 Z1.5", "G91 G0 Z5", "G90"):
            g.send(c)
        self.assertTrue(wait(lambda: g.probe is not None and g.queue_idle() and g.state == G.ST_IDLE, 15))
        self.assertTrue(wait(lambda: abs(g.wpos[2] - 6.5) < 0.01, 5), g.wpos)

    def test_jog_cancel_before_sent(self):
        g = self.g
        self.unlock()
        g._lock.acquire()
        g._cmdq.append("$J=G91 G21 X100 F1000")
        g._lock.release()
        g.jog_cancel()
        time.sleep(0.2)
        self.assertNotIn("$J=G91 G21 X100 F1000", self.sim.received)

    def test_net_and_sd(self):
        g = self.g
        g.send("$SD/List")
        g.send("$Net/Status")
        g.send("$Net/Scan")
        self.assertTrue(wait(lambda: g.aps and g.net and g.sd_files))
        self.assertEqual(g.net["ssid"], "HomeNet")
        self.assertEqual(len(g.aps), 4)
        self.assertIn("/test-square.nc", [n for n, _ in g.sd_files])

    def test_password_not_logged(self):
        g = self.g
        g.send("$Net/Pass=hunter2")
        self.assertTrue(wait(lambda: g.queue_idle()))
        self.assertFalse(any("hunter2" in t for _, t in g.log))


class LinkCheckTest(unittest.TestCase):
    """Job lines with a counter and checksum, as with DLC32 1.1.5."""

    def setUp(self):
        self.sim = SimGrbl(speed=200.0, start_in_alarm=False)
        self.sim.link = linkcheck.Receiver()
        self.ran = []
        command = self.sim._command

        def record(line):
            if self.sim.link.active:
                self.ran.append(line)
            command(line)
        self.sim._command = record
        self.g = G.Grbl(SimLink(self.sim), status_ms=50)
        self.g.start()
        self.assertTrue(wait(lambda: self.g.modal and self.g.queue_idle() and self.g.state == G.ST_IDLE))

    def tearDown(self):
        self.g.shutdown()

    def finish(self, lines, noise=None, timeout=60):
        job = make_job(lines)
        self.sim.noise = noise
        self.assertTrue(self.g.start_job(job))
        self.assertTrue(wait(lambda: not self.g.job.active, timeout), (self.g.job.sent, list(self.g.log)[-5:]))
        self.sim.noise = None
        self.assertEqual(self.g.job.state, G.PiJob.DONE, self.g.job.error_msg)
        self.assertEqual(self.ran, [x.replace(" ", "") for x in job.lines])  # all, once, in order
        self.assertFalse(self.sim.link.active)

    def test_supported(self):
        for v, ok in (("Grbl 1.1.2022042101-v1.1.4", False), ("Grbl 1.1.2022042101-v1.1.5", True),
                      ("Grbl 1.1.2022042101-v1.10.0", True), ("Grbl 1.1.2022042101", False), ("Grbl 4.1.1", False)):
            self.assertEqual(linkcheck.supported(v), ok, v)

    def test_clean_wire(self):
        self.finish(demo_program() * 6)  # the counter wraps
        self.assertEqual(self.g.job.resent, 0)
        self.assertFalse(self.sim.overflow)
        self.g.send("G0 X1")  # plain lines work again
        self.assertTrue(wait(lambda: "G0 X1" in self.sim.received))

    def test_noisy_wire_runs_every_line_once(self):
        rng = random.Random(3)

        def noise(data):
            return bytes(b ^ (1 << rng.randrange(8)) if rng.random() < 1 / 400 else b for b in data)
        self.finish(demo_program() * 3, noise)
        self.assertGreater(self.g.job.resent, 3)
        self.assertNotIn("Controller reset", self.g.job.error_msg)

    def test_lost_line_end_and_start(self):
        n = [0]

        def noise(data):
            n[0] += data.endswith(b"\n") and len(data) > 1
            return data.replace(b"\n", b"K") if n[0] in (1, 9) else data
        self.finish(demo_program(), noise)

    def test_rejected_line_stops_everything_after_it(self):
        job = make_job(["G21 G90", "G0 X0 Y0", "F600"] + ["G1 X1", "G1 X0"] * 40)
        job.lines[10] = "G1 X1 J3"  # as if the file check had missed it
        self.g.start_job(job)
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.PAUSED, 10))
        time.sleep(0.3)
        self.assertEqual(self.ran[-1], "G1X1J3")
        self.assertIn("Line 11: error 36", self.g.job.error_msg)
        self.g.stop_job()
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.ABORTED, 8))
        self.assertTrue(wait(lambda: self.g.state == G.ST_IDLE, 5))

    def test_stop_works_after_a_lost_line_end(self):
        self.sim.speed = 1.0
        self.g.start_job(make_job(["G21 G90", "F60"] + ["G1 X50", "G1 X0"] * 40))
        self.assertTrue(wait(lambda: self.g.state == G.ST_RUN))
        self.sim.receive(b"G1X")
        self.g.stop_job()
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.ABORTED, 3))
        self.assertTrue(wait(lambda: not self.sim.moves and self.sim.state == "Idle", 2))

    def test_hopeless_wire_gives_up(self):
        self.g.LINK_QUIET = 0.02
        self.g.start_job(make_job(demo_program()))
        self.assertTrue(wait(lambda: self.g.job.accepted > 5))
        self.sim.noise = lambda data: data.replace(b"*", b"+")
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.PAUSED, 20))
        self.assertIn("too noisy", self.g.job.error_msg)


class CardJobTest(unittest.TestCase):
    """Jobs run from the SD card in the DLC32, as with DLC32 1.2.0."""

    def setUp(self):
        self.sim = SimGrbl(speed=200.0, start_in_alarm=False)
        self.sim.link = linkcheck.Receiver()
        self.sim.card = True
        self.sim.card_delay = 0.002
        self.ran = []
        command = self.sim._command

        def record(line):
            if self.sim.card_job and self.sim.card_job["state"] == "R":
                self.ran.append(line)
            command(line)
        self.sim._command = record
        self.g = G.Grbl(SimLink(self.sim), status_ms=50)
        self.g.start()
        self.assertTrue(self.settled())

    def tearDown(self):
        self.g.shutdown()

    def settled(self):
        return wait(lambda: self.g.modal and self.g.queue_idle() and self.g.state == G.ST_IDLE)

    def finish(self, lines, noise=None):
        job = make_job(lines)
        self.sim.noise = noise
        self.assertTrue(self.g.start_job(job))
        self.assertTrue(wait(lambda: not self.g.job.active, 60), (self.g.job.sent, list(self.g.log)[-5:]))
        self.sim.noise = None
        self.assertEqual(self.g.job.state, G.PiJob.DONE, self.g.job.error_msg)
        self.assertEqual(self.ran, [x.replace(" ", "") for x in job.lines])  # all, once, in order

    def start_slow(self):
        """A long move, running from the card."""
        self.sim.speed = 1.0
        self.assertTrue(self.g.start_job(make_job(["G21 G90", "M3 S1000", "F60"] + ["G1 X50", "G1 X0"] * 40)))
        self.assertTrue(wait(lambda: self.g.job.card == "run" and self.g.state == G.ST_RUN))

    def stopped(self):
        return wait(lambda: self.g.job.state == G.PiJob.ABORTED, 8) and \
            wait(lambda: self.g.card is None and self.sim.card_job is None and not self.sim.moves, 5)

    def test_runs_from_the_card(self):
        states = []
        track = self.g._track_job

        def watch():
            track()
            j = self.g.job
            if j is not None:
                states.append((j.card, j.progress))
        self.g._track_job = watch
        self.finish(demo_program() * 6)
        self.assertEqual(self.g.job.card, "run")
        self.assertFalse(self.sim.overflow)
        for phase in ("copy", "run"):
            p = [x for c, x in states if c == phase]
            self.assertEqual(p, sorted(p))
            self.assertTrue(any(0.2 < x < 0.9 for x in p), phase)
        self.g.send("G0 X1")  # plain lines work again, and so does the next job
        self.assertTrue(wait(lambda: "G0 X1" in self.sim.received))
        self.assertTrue(self.settled())
        self.ran.clear()
        self.finish(demo_program())

    def test_nothing_moves_during_the_copy(self):
        self.assertTrue(self.g.start_job(make_job(demo_program() * 6)))
        while self.g.job.copying:
            self.assertFalse(self.sim.moves or self.sim.cur or self.sim.spindle_on)
            time.sleep(0.002)
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.DONE, 30))

    def test_noisy_wire(self):
        rng = random.Random(5)

        def noise(data):
            return bytes(b ^ (1 << rng.randrange(8)) if rng.random() < 1 / 400 else b for b in data)
        self.finish(demo_program() * 3, noise)
        self.assertGreater(self.g.job.resent, 3)

    def test_noise_while_running_changes_nothing(self):
        """Any single character that noise makes up during the run, except a hold."""
        self.start_slow()
        for b in set(range(256)) - {0x21}:
            self.sim.receive(bytes([b]))
        time.sleep(0.3)
        self.assertEqual((self.sim.state, self.sim.ov), ("Run", [100, 100, 100]))
        self.assertEqual(self.g.job.state, G.PiJob.RUNNING)
        for text in (b"G0 X99\n", b"$H\n", b"$X\n", linkcheck.frame("G0X99", 3), linkcheck.frame("@F", 0)):
            self.sim.receive(text)
        time.sleep(0.2)
        self.assertNotIn("G0X99", self.ran)
        self.assertEqual(self.g.job.state, G.PiJob.RUNNING)

    def test_pause_resume_and_override(self):
        self.start_slow()
        self.g.realtime(G.RT_HOLD)
        self.assertTrue(wait(lambda: self.g.state_text == "Hold:0"))
        self.sim.receive(b"~")
        time.sleep(0.2)
        self.assertEqual(self.sim.state, "Hold")  # a single one doesn't resume
        self.g.resume_job()
        self.assertTrue(wait(lambda: self.g.state == G.ST_RUN, 2))
        self.g.realtime(G.RT_FEED_PLUS10)
        self.g.realtime(G.RT_FEED_PLUS10)
        self.assertTrue(wait(lambda: self.sim.ov[0] == 120, 2))

    def test_stop(self):
        self.start_slow()
        self.g.stop_job()
        self.assertTrue(self.stopped())
        self.assertEqual((self.sim.state, self.sim.spindle_on), ("Idle", False))

    def test_stop_gets_through_when_the_first_tries_are_lost(self):
        self.start_slow()
        lost = {b"!": 2, b"\x18": 1}

        def noise(data):
            for b in lost:
                if b in data and lost[b]:
                    lost[b] -= 1
                    return data.replace(b, b"")
            return data
        self.sim.noise = noise
        self.g.stop_job()
        self.assertTrue(self.stopped())
        self.assertEqual((sum(lost.values()), self.sim.state), (0, "Idle"))

    def test_stop_during_the_copy(self):
        self.assertTrue(self.g.start_job(make_job(demo_program() * 20)))
        self.assertTrue(wait(lambda: self.g.job.accepted > 20))
        self.g.stop_job()
        self.assertTrue(self.stopped())
        self.assertEqual(self.ran, [])
        self.assertTrue(self.settled())
        self.finish(demo_program())

    def test_rejected_line(self):
        job = make_job(["G21 G90", "G0 X0 Y0", "F600"] + ["G1 X1", "G1 X0"] * 40)
        job.lines[10] = "G1 X1 J3"  # as if the file check had missed it
        self.g.start_job(job)
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.PAUSED, 10))
        self.assertIn("Line 11: error 36", self.g.job.error_msg)
        self.assertTrue(wait(lambda: self.g.state == G.ST_HOLD, 2))
        self.g.resume_job()
        time.sleep(0.3)
        self.assertEqual((self.ran[-1], self.sim.state), ("G1X1J3", "Hold"))
        self.g.stop_job()
        self.assertTrue(self.stopped())
        self.assertTrue(self.settled())

    def test_no_card(self):
        self.sim.card = False
        ran = []
        command = self.sim._command
        self.sim._command = lambda line: (ran.append(line) if self.sim.link.active else None, command(line))
        job = make_job(demo_program())
        self.assertTrue(self.g.start_job(job))
        self.assertTrue(wait(lambda: self.g.job.state == G.PiJob.DONE, 20), self.g.job.error_msg)
        self.assertIsNone(self.g.job.card)
        self.assertEqual(ran, [x.replace(" ", "") for x in job.lines])

    def test_bad_card(self):
        self.sim.card_bad = 61
        self.g.start_job(make_job(demo_program()))
        self.assertTrue(wait(lambda: not self.g.job.active))
        self.assertEqual(self.g.job.state, G.PiJob.ABORTED)
        self.assertIn("SD card", self.g.job.error_msg)
        self.assertEqual(self.ran, [])
        self.sim.card_bad = None
        time.sleep(0.2)
        self.assertTrue(self.settled())
        self.finish(demo_program())

    def test_emergency_stop(self):
        self.start_slow()
        self.sim.press_estop()
        self.assertTrue(wait(lambda: self.g.estop == "active", 2))
        self.assertTrue(self.stopped())
        self.sim.release_estop()
        self.assertTrue(wait(lambda: self.g.estop == "released", 2))
        self.g.clear_estop()
        self.assertTrue(wait(lambda: self.g.estop is None, 2))
        self.assertTrue(self.settled())
        self.assertFalse(self.sim.moves)

    def test_wire_comes_off(self):
        self.start_slow()
        self.sim.noise = lambda data: b""  # nothing gets to the DLC32 any more
        self.assertTrue(wait(lambda: self.sim.state == "Hold", 5))
        self.assertTrue(wait(lambda: self.g.estop is not None, 5))
        self.assertEqual(self.g.job.state, G.PiJob.ABORTED)
        self.sim.noise = None
        self.assertTrue(self.stopped())  # the job has ended here, so there too

    def test_pi_restarts(self):
        self.start_slow()
        self.g.shutdown()
        self.assertTrue(wait(lambda: self.sim.readline(0) is None and self.sim.state == "Hold", 5))
        self.g = G.Grbl(SimLink(self.sim), status_ms=50)
        boot, self.sim.boot = self.sim.boot, lambda: None
        self.g.start()
        self.assertTrue(wait(lambda: self.g.sd_running and self.g.state == G.ST_HOLD))
        self.sim.boot = boot
        self.assertTrue(self.g.job_active and not self.g.can_move)
        self.assertFalse(self.g.send("G0 X1", quiet=True))
        self.g.realtime(G.RT_RESUME)
        self.assertTrue(wait(lambda: self.g.state == G.ST_RUN, 2))
        self.g.stop_job()
        self.assertTrue(wait(lambda: self.g.card is None and self.settled(), 8))

    def test_status_feed(self):
        from cncui import status
        app = type("A", (), {"grbl": self.g, "loaded": None})()
        self.assertTrue(self.g.start_job(make_job(demo_program() * 10)))
        self.assertTrue(wait(lambda: self.g.job.accepted > 20))
        j = status.status(app)["job"]
        self.assertEqual((j["source"], j["state"], j["line"], j["remaining"]), ("dlc32-sd", "sending", None, None))
        self.assertGreater(j["pct"], 0)
        self.assertTrue(wait(lambda: self.g.job.card == "run" and self.g.job.exec_line > 3))
        j = status.status(app)["job"]
        self.assertEqual((j["source"], j["state"]), ("dlc32-sd", "running"))
        self.assertTrue(j["line"] and j["text"])


class LineCheckTest(unittest.TestCase):
    def codes(self, *lines):
        c = LineChecker()
        return [c.check(x) for x in lines]

    def test_good_lines(self):
        for prog in (demo_program(), [
                "G91.1", "G54", "G04 P3", "M03 S8000", "T1 M6", "N10 G0 X0 Y0", "G2 X1 Y1 R1", "G3 Y0 I0 J-.5 Z-1",
                "G18", "G2 X2 Z-1 I.5 K0", "G17", "G53 G0 Z-2", "G28 G91 Z0", "G90", "G2 X9 Y9 I1 J0",
                "G43.1 Z1", "$H", "G38.2 Z-5 F50", "G10 L20 P0 X0"]):
            self.assertEqual(set(self.codes(*[x for x in map(gcode.clean_line, prog) if x])), {None}, prog)

    def test_errors(self):
        self.assertEqual(self.codes("3 X1", "GX1", "G5 X1", "G0 G1 X1", "G1 X1 X2", "F-1", "G1 X1 I2 J0", "H1"),
                         [1, 2, 20, 21, 25, 4, 36, 20])
        self.assertEqual(self.codes("G0 X0 Y0", "G2 X9 Y0 R1", "G2 X0 Y0 R1", "G2 X1 Y0", "G2 Z1 I1"),
                         [None, 34, 33, 35, 32])

    def test_one_bad_arc_spoils_the_ones_after_it(self):
        self.assertEqual(self.codes("G0 X0 Y0", "G2 X2 Y0 I1 J0", "G2 X4Y0II1", "G2 X6 Y0 I1 J0", "G2 X8 Y0 I1 J0",
                                    "G0 X0 Y0", "G2 X2 Y0 I1 J0"), [None, None, 2, 33, 33, None, None])


class GcodeTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(gcode.clean_line("G1 X1 (move) ; comment"), "G1 X1")
        self.assertEqual(gcode.clean_line("%"), "")

    def test_arc_and_bounds(self):
        segs = []
        it = gcode.Interpreter()
        it.execute("G0 X10 Y0", segs)
        it.execute("G2 X-10 Y0 I-10 J0 F600", segs)
        ys = [s[4] for s in segs[1:]]
        self.assertLess(min(ys), -9.9)  # clockwise from (10,0) goes below the X axis
        it.execute("G20", segs)
        it.execute("G91 G1 X1", segs)
        self.assertAlmostEqual(it.pos[0], -10 + 25.4)

    def test_r_arc(self):
        segs = []
        it = gcode.Interpreter()
        it.execute("G0 X0 Y0", segs)
        it.execute("G3 X10 Y0 R5 F100", segs)
        self.assertLess(min(s[4] for s in segs), -4.9)  # CCW half circle from (0,0) to (10,0) dips below

    def test_line_buffer(self):
        b = _LineBuffer()
        b.feed(b"ok\r\n<Idle|MPos")
        self.assertEqual(b.pop(), "ok")
        self.assertEqual(b.pop(), "")
        self.assertIsNone(b.pop())
        b.feed(b":0,0,0>\n")
        self.assertEqual(b.pop(), "<Idle|MPos:0,0,0>")


class UITest(unittest.TestCase):
    """Draw every screen and press every enabled button: nothing may crash."""

    def test_press_everything(self):
        from cncui.app import App, load_config

        cfg = load_config(None)
        cfg.set("files", "dir", os.path.join(HERE, "..", "samples"))
        sim = SimGrbl(speed=20.0, start_in_alarm=False)
        app = App(cfg, link=SimLink(sim), headless=True)
        app.grbl.start()
        try:
            self.assertTrue(wait(lambda: app.grbl.connected))
            for scr in app.screens:
                app.show(scr)
                app.draw()
                keys = [b.key for b in app.ui.buttons if b.enabled and not b.key.startswith("nav_")]
                for key in keys:
                    if key in ("restart", "shutdown") or key.startswith("link_"):
                        continue
                    app.show(scr)
                    app.draw()
                    b = next((b for b in app.ui.buttons if b.key == key), None)
                    if b is None or not b.enabled:
                        continue
                    app.ui.touch_down(*b.rect.center)
                    app.ui.touch_up(*b.rect.center)
                    app.draw()
                    if app.overlay is not None:
                        app.close_overlay()
                    app.screen.update()
            self.assertTrue(app.running)
        finally:
            app.grbl.shutdown()


class ProbeSoftLimitTest(unittest.TestCase):
    """With soft limits on, the probe search must end inside the Z travel."""

    def setUp(self):
        from cncui.app import App, load_config

        self.sim = SimGrbl(speed=20.0, start_in_alarm=False)
        self.sim.settings.update({"20": "1", "23": "0", "132": "40.000"})
        self.sim.surface_mz = -33.0
        self.app = App(load_config(None), link=SimLink(self.sim), headless=True)
        self.app.cfg.set("probe", "distance", "15")
        self.g = self.app.grbl
        self.g.start()
        self.assertTrue(wait(lambda: self.g.connected and self.g.settings.get("132") and self.g.queue_idle()))

    def tearDown(self):
        self.g.shutdown()

    def at(self, z):
        self.sim.mpos[2] = z
        self.assertTrue(wait(lambda: abs(self.g.mpos[2] - z) < 0.01))

    def probe(self):
        self.app.show_name("jog")
        self.app.screen.ask_probe()
        if self.app.overlay is None:
            return None
        self.app.draw()
        b = next(b for b in self.app.ui.buttons if b.key == "cf_ok")
        self.app.ui.touch_down(*b.rect.center)
        self.app.ui.touch_up(*b.rect.center)
        self.assertTrue(wait(lambda: any(c.startswith("G38.2") for c in self.sim.received)))
        return next(c for c in self.sim.received if c.startswith("G38.2"))

    def test_too_far_alarms(self):
        self.at(-30.0)
        self.g.send("G38.2 G91 Z-15 F80")
        self.assertTrue(wait(lambda: self.g.state == G.ST_ALARM and self.g.alarm_code == 2))

    def test_search_is_shortened(self):
        self.at(-30.0)
        self.assertIn("Z-9.8", self.probe())
        # touches at -33, then lifts 5
        self.assertTrue(wait(lambda: self.g.probe is not None and abs(self.g.mpos[2] + 28.0) < 0.05, 15), self.g.mpos)
        self.assertNotEqual(self.g.state, G.ST_ALARM)

    def test_enough_room_is_left_alone(self):
        self.at(-20.0)
        self.assertIn("Z-15", self.probe())

    def test_no_room(self):
        self.at(-39.5)
        self.assertIsNone(self.probe())
        self.assertTrue(self.g.msg_err)


class YJogButtonsTest(unittest.TestCase):
    """The Y arrows follow the bed: down brings it towards the operator, which is Y+."""

    def start(self, follows_bed=None):
        from cncui.app import App, load_config

        self.sim = SimGrbl(speed=20.0, start_in_alarm=False)
        cfg = load_config(None)
        if follows_bed:
            cfg.set("jog", "y_follows_bed", follows_bed)
        self.app = App(cfg, link=SimLink(self.sim), headless=True)
        self.g = self.app.grbl
        self.addCleanup(self.g.shutdown)
        self.g.start()
        self.assertTrue(wait(lambda: self.g.connected and self.g.settings.get("132") and self.g.queue_idle()))
        self.sim.mpos[:] = [-100.0, -100.0, -20.0]
        self.assertTrue(wait(lambda: abs(self.g.mpos[1] + 100) < 0.01))
        self.app.show_name("jog")

    def press(self, key, hold=False):
        """Press an arrow, return the jog line the controller got."""
        self.assertTrue(wait(lambda: self.g.state == G.ST_IDLE and self.g.queue_idle()))
        self.app.draw()
        n = len(self.sim.received)
        jogs = lambda: [c for c in self.sim.received[n:] if c.startswith("$J=")]  # noqa: E731
        b = next(b for b in self.app.ui.buttons if b.key == key)
        self.app.ui.touch_down(*b.rect.center)
        if hold:
            self.assertTrue(wait(jogs))
        self.app.ui.touch_up(*b.rect.center)
        self.assertTrue(wait(jogs))
        return jogs()[0]

    def test_step(self):
        self.start()
        self.assertIn(" Y1.000 ", self.press("y_down"))
        self.assertIn(" Y-1.000 ", self.press("y_up"))
        self.assertIn(" X1.000 ", self.press("xp"))
        self.assertIn(" Z1.000 ", self.press("zp"))

    def test_hold_uses_the_room_on_that_side(self):
        self.start()
        self.app.screen.hold_mode = True
        self.g.settings.update({"20": "1", "23": "0", "131": "310"})
        self.assertIn(" Y99.800 ", self.press("y_down", hold=True))
        self.assertTrue(wait(lambda: self.g.state == G.ST_IDLE))
        self.assertIn(" Y-", self.press("y_up", hold=True))

    def test_can_be_turned_off(self):
        self.start("no")
        self.assertIn(" Y1.000 ", self.press("y_up"))
        self.assertIn(" Y-1.000 ", self.press("y_down"))


class JogSpeedTest(unittest.TestCase):
    """The speed buttons follow $110-$112 (here X 1500, Y 1000, Z 600)."""

    def start(self, feeds=None):
        cfg = load_config(None)
        if feeds:
            cfg.set("jog", "feeds", feeds)
        self.sim = SimGrbl(speed=20.0)
        self.sim.settings.update({"110": "1500.000", "111": "1000.000", "112": "600.000"})
        self.app = App(cfg, link=SimLink(self.sim), headless=True)
        self.addCleanup(self.app.grbl.shutdown)
        self.g = self.app.grbl
        self.g.start()
        self.assertTrue(wait(lambda: self.g.connected and "132" in self.g.settings))
        self.app.show_name("jog")
        self.jog = self.app.screen

    def speeds(self):
        out = []
        for i in range(len(self.jog.feeds)):
            self.jog.feed_i = i
            out.append(tuple(int(self.jog.feed_for(a)) for a in range(3)))
        return out

    def test_every_button_differs_on_every_axis(self):
        self.start()
        self.assertEqual(self.speeds(), [(300, 300, 300), (500, 500, 500), (1500, 1000, 600)])
        self.app.draw()

    def test_old_saved_default_is_auto(self):
        self.start("300, 1000, 2500")
        self.assertEqual(self.jog.feeds, [300, 500, None])

    def test_own_list_is_kept_but_capped(self):
        self.start("200, 1200")
        self.assertEqual(self.speeds(), [(200, 200, 200), (1200, 1000, 600)])

    def test_follows_a_changed_setting(self):
        self.start()
        self.g.send("$111=1500")
        self.assertTrue(wait(lambda: self.jog.max_rate(1) == 1500))
        self.assertEqual(self.speeds(), [(300, 300, 300), (750, 750, 600), (1500, 1500, 600)])

    def test_refused_setting_is_ignored(self):
        self.start()
        self.g._inflight.append((10, "cmd", "$111=9000"))
        self.g._reply(3)
        self.assertEqual(self.jog.max_rate(1), 1000)

    def test_sent_to_the_controller(self):
        self.start()
        self.g.send("$X")
        self.assertTrue(wait(lambda: self.g.can_move))
        self.jog.feed_i = 2
        self.jog.jog_step(1, 1)
        self.assertTrue(wait(lambda: "$J=G91 G21 Y1.000 F1000" in self.sim.received))

    def test_slow_machines_still_get_three_speeds(self):
        for limit in (50, 120, 400, 500, 600, 650, 700, 1000, 6000):
            low, mid, _ = auto_feeds(limit)
            self.assertTrue(0 < low < mid < limit, (limit, low, mid))


class IdleTest(unittest.TestCase):
    """Screen saver after 10 minutes, screen off after 30, and never while something runs."""

    def setUp(self):
        from cncui.app import App, load_config

        self.sim = SimGrbl(speed=20.0, start_in_alarm=False)
        self.app = App(load_config(None), link=SimLink(self.sim), headless=True)
        self.light = []
        self.app.backlight.set_pct = lambda pct: self.light.append(pct) or True
        self.app.backlight.off = lambda: self.light.append(0) or True
        self.g = self.app.grbl
        self.g.start()
        self.assertTrue(wait(lambda: self.g.connected and self.g.settings and self.g.queue_idle()))
        self.app._check_idle()

    def tearDown(self):
        self.g.shutdown()

    def after(self, minutes):
        self.app.last_touch = time.monotonic() - minutes * 60
        self.app._check_idle()
        return self.app.idle

    def test_saver_then_off_then_touch(self):
        import pygame

        app = self.app
        self.assertIsNone(self.after(9.9))
        self.assertEqual(self.after(10.1), "saver")
        self.assertEqual(self.light[-1], 40)
        app.saver.draw(app.canvas, time.monotonic())
        self.assertEqual(self.after(30.1), "blank")
        self.assertEqual(self.light[-1], 0)
        self.assertEqual(app.canvas.get_at((360, 640))[:3], (0, 0, 0))
        app.draw()
        zero = next(b for b in app.ui.buttons if b.key == "nav_setup")
        app._touch(pygame.FINGERDOWN, *zero.rect.center)
        app._touch(pygame.FINGERUP, *zero.rect.center)
        self.assertIsNone(app.idle)
        self.assertEqual(self.light[-1], 100)
        self.assertEqual(app.screen.name, "dro")  # the waking touch presses nothing
        app._touch(pygame.FINGERDOWN, *zero.rect.center)
        app._touch(pygame.FINGERUP, *zero.rect.center)
        self.assertEqual(app.screen.name, "setup")

    def test_never(self):
        self.app.cfg.set("display", "saver_minutes", "0")
        self.assertIsNone(self.after(29))
        self.app.cfg.set("display", "blank_minutes", "0")
        self.assertIsNone(self.after(1000))

    def test_not_while_running(self):
        g = self.g
        g.send("M3 S3000")
        self.assertTrue(wait(lambda: g.spindle_on))
        self.assertIsNone(self.after(1000))
        g.send("M5")
        self.assertTrue(wait(lambda: not g.spindle_on))
        self.assertEqual(self.after(1000), "blank")
        g.send("G1 X100 F500")  # e.g. started from the PC
        self.assertTrue(wait(lambda: g.state == G.ST_RUN))
        self.app._check_idle()
        self.assertIsNone(self.app.idle)

    def test_emergency_stop_wakes_the_screen(self):
        self.assertEqual(self.after(31), "blank")
        self.sim.es = "1"
        self.assertTrue(wait(lambda: self.g.estop == "active"))
        self.app._check_idle()
        self.assertIsNone(self.app.idle)
        self.app.draw()
        self.assertTrue(self.app.estop_overlay.visible)
        self.assertIsNone(self.after(20))  # no screen saver over a stop
        self.assertEqual(self.after(31), "blank")

    def test_every_pattern_fits(self):
        from cncui import saver

        for make in saver.PATTERNS:
            for _ in range(20):
                far = max((x * x + y * y) ** 0.5 for path in make() for x, y in path)
                self.assertLess(far, 1.03, make.__name__)
                self.assertGreater(far, 0.95, make.__name__)


class RotateTest(unittest.TestCase):
    def test_touch_rotate(self):
        from cncui.app import App, load_config

        for rot, trot, want in (("180", "", (712, 1267)), ("0", "180", (712, 1267)), ("0", "", (7, 12))):
            cfg = load_config(None)
            cfg.set("display", "rotate", rot)
            cfg.set("display", "touch_rotate", trot)
            app = App(cfg, link=SimLink(SimGrbl()), headless=True)
            self.assertEqual(app.to_canvas(0.01, 0.01), want)
            self.assertEqual(app.rotate, int(rot))


    def test_touch_found_late(self):
        from cncui.app import App, load_config

        app = App(load_config(None), link=SimLink(SimGrbl()), headless=True)
        tries = []

        class LateTouch:
            def __init__(self, path):
                tries.append(path)
                if len(tries) < 2:
                    raise RuntimeError("no touchscreen found in /dev/input")
                self.path, self.dead = "/dev/input/event4", False

        app._touch_class, app._next_touch_try = LateTouch, 0.0
        app._open_touch()
        self.assertIsNone(app.touch)
        app._open_touch()  # too soon: waits 2 s between tries
        self.assertEqual(len(tries), 1)
        app._next_touch_try = 0.0
        app._open_touch()
        self.assertEqual(app.touch.path, "/dev/input/event4")


class FakeCam:
    def __init__(self, dev, size):
        self.size, self.n = size, 0

    def get_size(self):
        return self.size

    def query_image(self):
        return True

    def get_image(self):
        import pygame

        self.n += 1
        s = pygame.Surface(self.size)
        s.fill((40, 90, 160))
        s.fill((230, 200, 40), (self.n % 600, 200, 40, 40))
        return s

    def stop(self):
        pass


class CameraTest(unittest.TestCase):
    def test_camera_tab_and_stream(self):
        import socket
        import urllib.request

        from cncui import camera as C
        from cncui.app import App, load_config

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        old = C._open_pygame_camera
        C._open_pygame_camera = FakeCam
        try:
            cfg = load_config(None)
            cfg.set("camera", "enabled", "yes")
            cfg.set("camera", "device", "/dev/null")
            cfg.set("camera", "stream_port", str(port))
            app = App(cfg, link=SimLink(SimGrbl(start_in_alarm=False)), headless=True)
            app.grbl.start()
            try:
                self.assertIn("camera", [s.name for s in app.screens])
                app.show_name("camera")
                self.assertTrue(wait(lambda: (app.screen.update(), app.camera.frame is not None)[1]))
                app.draw()
                self.assertEqual(app.canvas.get_at((360, 300))[:3], (40, 90, 160))
                data = urllib.request.urlopen(f"http://127.0.0.1:{port}/snapshot.jpg", timeout=5).read()
                self.assertEqual(data[:2], b"\xff\xd8")   # JPEG
                r = urllib.request.urlopen(f"http://127.0.0.1:{port}/stream", timeout=5)
                self.assertIn("multipart/x-mixed-replace", r.headers["Content-Type"])
                self.assertTrue(r.read(20).startswith(b"--frame"))
                r.close()
                # nobody looking: the camera closes again
                app.show_name("dro")
                self.assertTrue(wait(lambda: app.camera.clients == 0 and app.camera.status == "off", 8))
            finally:
                app.grbl.shutdown()
                app.camera.close()
                app.camera_server.close()
        finally:
            C._open_pygame_camera = old

    def test_snapshots_are_slow_while_sending_a_job(self):
        from cncui import camera as C

        class RealisticCam(FakeCam):
            """Keeps two frames for the reader, like the driver, and drops the rest."""
            def __init__(self, dev, size):
                super().__init__(dev, size)
                self.kept, self.last, self.raws = [], time.monotonic(), 0

            def query_image(self):
                now = time.monotonic()
                if now - self.last > 0.03 and len(self.kept) < 2:
                    self.kept.append(now)
                    self.last = now
                return bool(self.kept)

            def get_image(self):
                self.taken = self.kept.pop(0)
                return super().get_image()

            def get_raw(self):
                self.kept.pop(0)
                self.raws += 1

        cams = []
        cam = C.Camera("/dev/null", opener=lambda *a: cams.append(RealisticCam(*a)) or cams[-1])
        self.addCleanup(cam.close)

        def frames(seconds):
            start, end = cam.seq, time.monotonic() + seconds
            while time.monotonic() < end:
                cam.want_snapshot()
                time.sleep(0.02)
            return cam.seq - start

        frames(0.5)
        self.assertIn(frames(2.0), range(7, 12))       # 5 a second
        cam.busy = lambda: True
        frames(1.0)
        self.assertIn(frames(3.0), range(2, 5))        # 1 a second
        seq = cam.seq
        cam.want_snapshot()
        cam.wait_frame(seq, 2.0)
        self.assertLess(time.monotonic() - cams[0].taken, 0.3)   # and not an old one
        cam.want(3.0)                                  # the Camera tab still gets full speed
        time.sleep(0.3)
        seq = cam.seq
        time.sleep(1.0)
        self.assertGreater(cam.seq - seq, 9)

    def test_no_camera_no_tab(self):
        from cncui.app import App, load_config

        app = App(load_config(None), link=SimLink(SimGrbl()), headless=True)
        self.assertNotIn("camera", [s.name for s in app.screens])


class StatusFeedTest(unittest.TestCase):
    def test_status_json_and_http(self):
        import json
        import socket
        import urllib.error
        import urllib.request

        from cncui.app import App, load_config
        from cncui.status import StatusServer, status

        cfg = load_config(None)
        cfg.set("files", "dir", os.path.join(HERE, "..", "samples"))
        app = App(cfg, link=SimLink(SimGrbl(speed=2.0, start_in_alarm=False)), headless=True)
        g = app.grbl
        g.start()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        srv = StatusServer(app, port)
        try:
            self.assertTrue(wait(lambda: g.connected and g.state_text == "Idle"))
            d = status(app)
            self.assertEqual((d["link"], d["state"], d["job"], d["alarm"], d["camera"]),
                             ("online", "Idle", None, None, None))
            job = gcode.load(os.path.join(HERE, "..", "samples", "demo-engrave.nc"))
            g.start_job(job)
            self.assertTrue(wait(lambda: g.job is not None and g.job.progress > 0.1, 20))
            d = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
            j = d["job"]
            self.assertEqual((j["source"], j["state"], j["file"]), ("pi", "running", "demo-engrave.nc"))
            self.assertGreater(j["pct"], 0)
            self.assertIsInstance(j["line"], int)
            self.assertEqual(len(d["wpos"]), 3)
            for k in ("version", "time", "firmware", "substate", "mpos", "feed", "spindle", "ov", "spindle_on",
                      "spindle_ccw", "flood", "mist", "pins", "message"):
                self.assertIn(k, d)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(f"http://127.0.0.1:{port}/other", timeout=5)
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/status", data=b"x", method="POST")
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(req, timeout=5)
            g.stop_job()
        finally:
            srv.close()
            g.shutdown()


class UploadPageTest(unittest.TestCase):
    """The web page that puts G-code on the Pi."""

    def setUp(self):
        from cncui.status import program, status
        from cncui.webfiles import FileServer

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, "gcode")
        os.mkdir(self.dir)
        with open(os.path.join(self.dir, ".upload-old"), "w") as f:   # left by a power cut
            f.write("G0")
        cfg = load_config(None)
        cfg.set("files", "dir", self.dir)
        self.app = App(cfg, link=SimLink(SimGrbl(speed=20.0, start_in_alarm=False)), headless=True)
        self.app.grbl.start()
        self.addCleanup(self.app.grbl.shutdown)
        self.srv = FileServer(self.dir, 0, "127.0.0.1", on_file=self.app.uploads.append,
                              status=lambda: status(self.app), program=lambda: (program(self.app) or (None,))[0])
        self.addCleanup(self.srv.close)
        self.port = self.srv.httpd.server_address[1]
        self.files = next(s for s in self.app.screens if s.name == "files")

    def request(self, method, path, body=None, headers=None):
        import http.client

        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request(method, path, body, headers or {})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def put(self, name, body, query=""):
        from urllib.parse import quote

        return self.request("PUT", "/api/files/" + quote(name, safe="") + query, body)[0]

    def test_upload_shows_on_the_screen(self):
        import json

        self.assertEqual(os.listdir(self.dir), [])
        self.app.show_name("files")
        self.assertIn(b"G-code files", self.request("GET", "/")[1])
        self.assertEqual(self.put("test pi\u00e8ce #1.nc", b"G21\nG1 X5 F300\n"), 200)
        self.app.check_uploads()
        self.assertEqual([e[1] for e in self.files.entries], ["test pi\u00e8ce #1.nc"])
        self.assertEqual([(f["name"], f["size"]) for f in json.loads(self.request("GET", "/api/files")[1])],
                         [("test pi\u00e8ce #1.nc", 15)])

    def job_status(self):
        import json

        return json.loads(self.request("GET", "/api/status")[1])["job"]

    def test_program_for_the_viewer(self):
        import json

        def prog():
            return json.loads(self.request("GET", "/api/status")[1])["program"]

        g = self.app.grbl
        self.assertTrue(wait(lambda: g.connected and g.settings and g.can_move))
        self.assertIsNone(prog())
        self.assertEqual(self.request("GET", "/api/program/1")[0], 404)
        self.put("a.nc", b"(first)\n\nG21 (mm)\nG1 X5 F300\n; end\nG0 X0\n")
        self.files.select_file(os.path.join(self.dir, "a.nc"))
        self.assertTrue(wait(lambda: self.app.loaded is not None))
        p = prog()
        self.assertEqual((p["name"], p["line"], p["done"]), ("a.nc", None, False))
        self.assertEqual(self.request("GET", "/api/program/" + p["id"]), (200, b"\n\nG21\nG1 X5 F300\n\nG0 X0"))
        g.start_job(self.app.loaded)
        self.assertIn(prog()["line"], (3, 4, 6))
        self.assertTrue(wait(lambda: prog()["done"]))
        self.assertEqual(prog()["id"], p["id"])
        g.handle_line("<Run|WPos:5.000,6.000,7.000|FS:500,8000|SD:12.50,/b.nc|SDLn:42:G1 X1>")
        g.job = None
        self.assertIsNone(prog())      # another program, which the Pi doesn't have

    def test_viewer_reads_gcode_like_the_pi(self):
        import json
        import random
        import shutil
        import subprocess

        if not shutil.which("node"):
            self.skipTest("needs node")
        rnd = random.Random(1)
        own = ["G20", "G1 X1 Y.5 F10", "G91 G2 X1 Y1 R1", "G3 X-1 Y0 R-2", "G90 G21", "G2 X3 Y3 I1", "X4 Z-1", "G3 I2 J0",
               "G18 G2 X9 Z1 I2 K1", "G17", "G53 G0 X0", "G28", "G80", "g1x5y5", "$H", "G2 X8 Y8 K1", "G38.2 Z-5", "G0 Z5"]
        for _ in range(500):
            own.append(rnd.choice(["G0", "G1", "G2", "G3", "", "G91", "G90"]) + "".join(
                f" {a}{rnd.uniform(-9, 9):.3f}" for a in "XYZIJR" if rnd.random() < 0.5))
        with open(os.path.join(self.dir, "own.nc"), "w") as f:
            f.write("\n(note)\n".join(own))
        web = os.path.join(HERE, "..", "cncui", "web", "viewer.js")
        for path in (os.path.join(self.dir, "own.nc"), os.path.join(HERE, "..", "samples", "demo-engrave.nc")):
            job = gcode.load(path)
            out = subprocess.run(["node", "-e", "const p=require(process.argv[1]).parseGcode(require('fs').readFileSync(0,"
                                  "'utf8'));console.log(JSON.stringify(p))", os.path.abspath(web)],
                                 input=job.text(), capture_output=True, text=True, check=True).stdout
            p = json.loads(out)
            self.assertEqual((p["lines"], p["num"], p["end"]), (job.lines, job.src_line, job.seg_end))
            self.assertEqual(p["kind"], [s[6] for s in job.segs])
            for a, b in zip(p["seg"], [v for s in job.segs for v in s[:6]]):
                self.assertAlmostEqual(a, b, 6)

    def test_progress_of_pi_and_sd_jobs(self):
        g = self.app.grbl
        self.assertTrue(wait(lambda: g.connected and g.settings and g.can_move))
        self.assertIsNone(self.job_status())
        g.start_job(gcode.load(os.path.join(HERE, "..", "samples", "demo-engrave.nc")))
        self.assertTrue(wait(lambda: 0 < (self.job_status()["pct"] or 0) < 100))
        self.assertEqual((self.job_status()["state"], self.job_status()["error"]), ("running", ""))
        self.assertTrue(wait(lambda: self.job_status()["state"] == "done", 20))
        g.job = None
        g.handle_line("<Run|WPos:5.000,6.000,7.000|FS:500,8000|SD:12.50,/a.nc|SDLn:42:G1 X1>")
        j = self.job_status()
        self.assertEqual((j["source"], j["file"], j["line"], j["pct"], j["error"]), ("dlc32-sd", "a.nc", 42, 12.5, ""))

    def test_refused(self):
        for name in ("../x.nc", "..\\x.nc", "/etc/x.nc", ".x.nc", "x.exe", "x", "", "a\nb.nc"):
            self.assertEqual(self.put(name, b"G0"), 400, name)
        self.assertEqual(self.put("a.nc", b"G0\0\1"), 400)
        self.assertEqual(self.put("a.nc", b""), 400)
        for method in ("POST", "DELETE", "OPTIONS"):
            self.assertEqual(self.request(method, "/api/files/a.nc", b"G0")[0], 501)
        self.assertEqual(self.request("GET", "/../../etc/passwd")[0], 404)
        self.assertEqual(os.listdir(self.dir), [])
        self.assertFalse(self.app.uploads)

    def test_too_big_or_no_room(self):
        from unittest import mock

        with mock.patch("cncui.webfiles.MAX_SIZE", 3):
            self.assertEqual(self.put("a.nc", b"G0 X1"), 413)
        with mock.patch("cncui.webfiles.KEEP_FREE", 1 << 60):
            self.assertEqual(self.put("a.nc", b"G0 X1"), 507)
        self.assertEqual(os.listdir(self.dir), [])

    def test_cut_off_upload_leaves_nothing(self):
        import socket

        with socket.create_connection(("127.0.0.1", self.port)) as s:
            s.sendall(b"PUT /api/files/a.nc HTTP/1.1\r\nContent-Length: 1000\r\n\r\nG0 X1\n")
            self.assertTrue(wait(lambda: os.listdir(self.dir), 3))
        self.assertTrue(wait(lambda: not os.listdir(self.dir), 3))

    def test_replaced_file_is_read_again(self):
        self.assertEqual(self.put("a.nc", b"G1 X5 F300\n"), 200)
        self.assertEqual(self.put("a.nc", b"G1 X9 F300\n"), 409)
        path = os.path.join(self.dir, "a.nc")
        self.files.select_file(path)
        self.assertTrue(wait(lambda: self.app.loaded is not None))
        self.assertEqual(self.app.loaded.lines, ["G1 X5 F300"])
        self.assertEqual(self.put("a.nc", b"G1 X9 F300\n", "?replace=1"), 200)
        self.app.check_uploads()
        self.assertTrue(wait(lambda: self.app.loaded is not None))
        self.assertEqual(self.app.loaded.lines, ["G1 X9 F300"])

    def test_replaced_file_is_not_run_unseen(self):
        """However it was replaced (upload page, PSFTP): the old contents never run."""
        path = os.path.join(self.dir, "a.nc")
        g = self.app.grbl
        self.assertTrue(wait(lambda: g.connected and g.settings and g.can_move))
        self.put("a.nc", b"G1 X5 F300\n")
        self.files.select_file(path)
        self.assertTrue(wait(lambda: self.app.loaded is not None))
        self.files.ask_run()
        go = self.app.overlay
        self.assertIsNotNone(go)
        with open(path, "w") as f:
            f.write("G1 X123 F300\n")
        self.app.draw()
        b = next(b for b in self.app.ui.buttons if b.key == "cf_ok")
        self.app.ui.touch_down(*b.rect.center)
        self.app.ui.touch_up(*b.rect.center)
        self.assertIsNone(g.job)
        self.assertTrue(wait(lambda: self.app.loaded is not None))
        self.assertEqual(self.app.loaded.lines, ["G1 X123 F300"])


class BridgeTest(unittest.TestCase):
    """A PC sender connected over TCP streams a file through the Pi."""

    def setUp(self):
        import socket

        from cncui.bridge import Bridge

        self.sim = SimGrbl(speed=30.0, start_in_alarm=False)
        self.g = G.Grbl(SimLink(self.sim))
        self.g.start()
        self.assertTrue(wait(lambda: self.g.connected and self.g.settings))
        self.bridge = Bridge(self.g, port=0, host="127.0.0.1")
        self.assertTrue(self.bridge.start())
        port = self.bridge.sock.getsockname()[1]
        self.c = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.buf = b""

    def tearDown(self):
        self.c.close()
        self.bridge.close()
        self.g.shutdown()

    def readline(self, timeout=5.0):
        import socket

        end = time.time() + timeout
        while b"\n" not in self.buf:
            self.c.settimeout(max(0.01, end - time.time()))
            try:
                d = self.c.recv(4096)
            except socket.timeout:
                return None
            if not d:
                return None
            self.buf += d
        line, _, self.buf = self.buf.partition(b"\n")
        return line.decode().strip()

    def test_banner_status_and_settings(self):
        self.assertTrue(self.readline().startswith("Grbl 1.3a"))
        self.assertTrue(wait(lambda: self.g.remote is not None))
        self.c.sendall(b"?")
        self.assertTrue(self.readline().startswith("<Idle|MPos:"))
        self.c.sendall(b"$$\n")
        lines = []
        while True:
            ln = self.readline()
            lines.append(ln)
            if ln == "ok" or ln is None:
                break
        self.assertIn("$30=12000", lines)
        self.assertEqual(lines[-1], "ok")

    def test_char_counting_stream(self):
        self.readline()
        prog = [gcode.clean_line(x) for x in demo_program() * 2]
        prog = [x for x in prog if x]
        inflight, i, oks = [], 0, 0
        statuses = 0
        while oks < len(prog):
            while i < len(prog) and sum(inflight) + len(prog[i]) + 1 <= 127:
                self.c.sendall((prog[i] + "\n").encode())
                inflight.append(len(prog[i]) + 1)
                i += 1
            self.c.sendall(b"?")
            ln = self.readline()
            self.assertIsNotNone(ln)
            if ln.startswith("<"):
                statuses += 1
                continue
            self.assertEqual(ln, "ok")
            inflight.pop(0)
            oks += 1
        self.assertGreater(statuses, 0)
        self.assertTrue(wait(lambda: self.g.state == G.ST_IDLE, 20))
        self.assertFalse(self.sim.overflow)
        self.assertEqual([x for x in self.sim.received if x in prog][-len(prog):], prog)
        self.assertEqual(self.g.remote.acked, len(prog))
        # the Pi's own job is refused while the PC has lines waiting
        self.g._remoteq.append("G0 X1")
        job = gcode.Job("x")
        job.lines = ["G0 X1"]
        self.assertFalse(self.g.start_job(job))
        self.g._remoteq.clear()

    def test_pi_job_blocks_pc_lines(self):
        self.readline()
        self.g.job = G.PiJob(gcode.Job("x"))
        self.c.sendall(b"G0 X5\n")
        self.assertEqual(self.readline(), "error:8")
        self.g.job = None

    def test_disconnect(self):
        self.readline()
        self.assertTrue(wait(lambda: self.g.remote is not None))
        self.c.close()
        self.assertTrue(wait(lambda: self.g.remote is None))


class FbdevTest(unittest.TestCase):
    def test_framebuffer_copy_and_touch_parser(self):
        import pygame

        from cncui import fbdev

        pygame.display.init()
        pygame.display.set_mode((1, 1))
        for bpp, stride in ((32, 720 * 4), (16, 720 * 2), (32, 3000)):
            with tempfile.NamedTemporaryFile(delete=False) as f:
                f.write(bytes(stride * 1280))
            fb = fbdev.FrameBuffer(f.name, size=(720, 1280), bpp=bpp, stride=stride)
            s = fb.make_surface()
            s.fill((255, 0, 0))
            s.fill((0, 0, 255), (10, 20, 1, 1))
            fb.show(s)
            fb.close()
            data = open(f.name, "rb").read()
            os.unlink(f.name)
            px = 20 * stride + 10 * bpp // 8
            if bpp == 32:
                self.assertEqual(data[0:4], b"\x00\x00\xff\x00")      # red, XRGB8888 little-endian
                self.assertEqual(data[px:px + 4], b"\xff\x00\x00\x00")  # blue
            else:
                self.assertEqual(data[0:2], b"\x00\xf8")
                self.assertEqual(data[px:px + 2], b"\x1f\x00")
        p = fbdev.TouchParser(719, 1279)
        E = fbdev
        seq = [(E.EV_ABS, E.ABS_MT_SLOT, 0), (E.EV_ABS, E.ABS_MT_TRACKING_ID, 5),
               (E.EV_ABS, E.ABS_MT_POSITION_X, 360), (E.EV_ABS, E.ABS_MT_POSITION_Y, 640),
               (E.EV_KEY, E.BTN_TOUCH, 1), (E.EV_SYN, E.SYN_REPORT, 0),
               (E.EV_ABS, E.ABS_MT_POSITION_X, 400), (E.EV_SYN, E.SYN_REPORT, 0),
               (E.EV_ABS, E.ABS_MT_TRACKING_ID, -1), (E.EV_KEY, E.BTN_TOUCH, 0), (E.EV_SYN, E.SYN_REPORT, 0)]
        out = [x for x in (p.feed(*e) for e in seq) if x]
        self.assertEqual([o[0] for o in out], ["down", "move", "up"])
        self.assertAlmostEqual(out[0][1], 360 / 719)
        self.assertAlmostEqual(out[1][1], 400 / 719)


class EstopTest(unittest.TestCase):
    """The DLC32's own E-stop input, and a controller that goes silent and restarts at position 0."""

    def setUp(self):
        self.sim = SimGrbl(speed=1.0, start_in_alarm=False)
        self.g = G.Grbl(SimLink(self.sim))
        self.g.LINK_TIMEOUT = 0.8
        self.g.REBOOT_GAP = 0.4
        self.g.start()
        self.assertTrue(wait(lambda: self.g.can_move and self.g.settings and self.g.queue_idle()))

    def tearDown(self):
        self.g.shutdown()

    def run_job(self):
        self.g.start_job(gcode.load(os.path.join(HERE, "..", "samples", "demo-engrave.nc")))
        self.assertTrue(wait(lambda: self.g.state == G.ST_RUN))

    def test_controller_lost_during_job(self):
        g = self.g
        self.run_job()
        self.sim.controller_off()
        self.assertTrue(wait(lambda: g.estop == "active", 3))
        self.assertEqual(g.job.state, G.PiJob.ABORTED)
        n = len(self.sim.received)
        self.sim.controller_on()
        self.assertTrue(wait(lambda: g.estop == "released" and g.state == G.ST_IDLE, 3))
        self.assertTrue(g.estop_restarted)
        # nothing moves until the message is cleared
        self.assertFalse(g.can_move)
        self.assertFalse(g.send("$J=G91 G21 X1 F100"))
        self.assertEqual(g.remote_line("G0 X1"), "error:9")
        self.assertIsNone(g.remote_line("$$"))
        self.assertTrue(wait(lambda: g.queue_idle() and not g._remoteq))
        self.assertTrue(all(x in ("$I", "$$", "$G") for x in self.sim.received[n:]), self.sim.received[n:])
        g.clear_estop()
        self.assertTrue(g.can_move)

    def test_short_press(self):
        g = self.g
        self.sim.controller_off()
        time.sleep(0.55)  # shorter than the link timeout
        self.sim.controller_on()
        self.assertTrue(wait(lambda: g.estop == "released", 3))
        self.assertTrue(g.estop_restarted)

    def test_soft_reset_is_not_an_estop(self):
        self.g.realtime(G.RT_RESET)
        self.assertTrue(wait(lambda: any("[reset]" in t for _, t in self.g.log)))
        time.sleep(1.0)
        self.assertIsNone(self.g.estop)

    def test_noise_while_in_reset(self):
        g = self.g
        self.sim.controller_off()
        end = time.time() + 1.5
        while time.time() < end:
            self.sim.out.append("\x00\ufffd~x")
            time.sleep(0.05)
        self.assertEqual(g.estop, "active")
        self.assertFalse(g.connected)

    def test_queued_pc_lines_are_dropped(self):
        g = self.g
        self.sim.controller_off()
        for _ in range(40):
            g.remote_line("G1 X50 F300")
        self.assertTrue(wait(lambda: g.estop == "active", 3))
        self.sim.controller_on()
        self.assertTrue(wait(lambda: g.estop == "released", 3))
        time.sleep(0.4)
        self.assertNotIn("G1 X50 F300", self.sim.received)

    def test_dlc32_estop(self):
        """Pressed, released, reset: the DLC32 holds the stop until the screen resets it."""
        g = self.g
        self.run_job()
        self.sim.press_estop()
        self.assertTrue(wait(lambda: g.estop == "active", 0.7))  # reported, not guessed from silence
        self.assertTrue(g.estop_dlc and g.connected)
        self.assertEqual(g.job.state, G.PiJob.ABORTED)
        g.clear_estop()  # the button is still in: nothing is sent
        time.sleep(0.3)
        self.assertNotIn(G.ESTOP_RESET, self.sim.received)
        self.sim.release_estop()
        self.assertTrue(wait(lambda: g.estop == "released", 1))
        time.sleep(1.0)
        self.assertEqual((g.estop, g.can_move), ("released", False))  # stays stopped by itself
        self.assertFalse(g.send("$X"))
        self.assertEqual(g.remote_line("G0 X1"), "error:9")
        g.clear_estop()
        self.assertTrue(wait(lambda: g.estop is None and g.can_move, 2))
        self.assertFalse(g.estop_dlc)
        self.assertFalse(self.sim.moves)

    def test_dlc32_estop_pressed_again_before_reset(self):
        g = self.g
        self.sim.press_estop()
        self.sim.release_estop()
        self.assertTrue(wait(lambda: g.estop == "released", 1))
        self.sim.press_estop()
        g.clear_estop()
        self.assertTrue(wait(lambda: g.estop == "active", 1))
        time.sleep(0.4)
        self.assertEqual(g.estop, "active")
        self.assertEqual(self.sim.es, "1")

    def test_controller_restarts_with_the_button_in(self):
        g = self.g
        self.sim.controller_off()
        self.assertTrue(wait(lambda: g.estop == "active" and not g.estop_dlc, 3))
        self.sim.controller_on()
        self.sim.press_estop()
        self.assertTrue(wait(lambda: g.estop == "active" and g.estop_dlc, 2))
        self.assertTrue(g.estop_restarted)  # the page must still say that the position is lost
        self.sim.release_estop()
        self.assertTrue(wait(lambda: g.estop == "released", 1))
        self.assertTrue(g.estop_restarted)

    def test_screen(self):
        from cncui.app import App, load_config

        app = App(load_config(None), link=SimLink(SimGrbl(start_in_alarm=False)), headless=True)
        g = app.grbl
        app.confirm("Run?", "x", "Run", (0, 0, 0), lambda: self.fail("ran"))
        for dlc, state, key, enabled in ((False, "active", "estop_hide", True), (True, "active", "estop_reset", False),
                                         (True, "released", "estop_reset", True), (False, "released", "estop_ok", True)):
            g.estop, g.estop_dlc = state, dlc
            app.draw()
            self.assertIsNone(app.overlay)
            self.assertEqual([(b.key, b.enabled) for b in app.ui.buttons], [(key, enabled)])
        b = app.ui.buttons[0]
        app.ui.touch_down(*b.rect.center)
        app.ui.touch_up(*b.rect.center)
        app.draw()
        self.assertIsNone(g.estop)
        self.assertIn("nav_dro", [b.key for b in app.ui.buttons])


if __name__ == "__main__":
    unittest.main()
