"""Run the PC build of FluidNC as a simulated 3018 and talk to it like a serial port."""
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from host_config import convert  # noqa: E402

CONFIG = os.path.join(HERE, "..", "config", "config.yaml")


class Host:
    """One running FluidNC. `pins` is the text for sim_pins.txt (see gpio.cpp)."""

    def __init__(self, program, workdir, pins="", config=CONFIG):
        self.dir = workdir
        for d in ("native_localfs", "native_sd"):
            os.makedirs(os.path.join(workdir, d), exist_ok=True)
        with open(config) as f:
            text = convert(f.read())
        with open(os.path.join(workdir, "native_localfs", "config.yaml"), "w") as f:
            f.write(text)
        self.pins(pins)
        self.program = os.path.abspath(program)
        self.start()

    def start(self):
        self.p = subprocess.Popen([self.program], cwd=self.dir, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self.lines, self.seen, self._tail = queue.Queue(), [], b""
        threading.Thread(target=self._read, args=(self.p,), daemon=True).start()

    def _read(self, p):
        buf = b""
        while True:
            data = p.stdout.read(4096)
            if not data:
                return
            buf += data
            *done, buf = buf.split(b"\n")
            for line in done:
                self.lines.put(line.decode("utf-8", "replace").strip("\r"))

    def stop(self):
        self.p.kill()
        self.p.wait()

    def close(self):
        self.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _path(self, name):
        return os.path.join(self.dir, name)

    def pins(self, text):
        with open(self._path("pins.tmp"), "w") as f:
            f.write(text + "\n")
        os.replace(self._path("pins.tmp"), self._path("sim_pins.txt"))
        time.sleep(0.05)

    def _floats(self, name):
        for _ in range(20):
            try:
                with open(self._path(name)) as f:
                    v = [float(x) for x in f.read().split()]
                if v:
                    return v
            except (OSError, ValueError):
                pass
            time.sleep(0.01)
        return [0.0]

    def position(self):
        """Where the machine physically is: X, Y, Z in mm from the MAX switches."""
        return self._floats("sim_out.txt")

    def pwm(self):
        """Spindle output, 0 to 1."""
        return self._floats("sim_pwm.txt")[0]

    # ---- protocol
    def write(self, data):
        self.p.stdin.write(data if isinstance(data, bytes) else data.encode())
        self.p.stdin.flush()

    def wait(self, test, timeout=5):
        """Lines up to and including the first one `test` (a function or a prefix) accepts."""
        want = test if callable(test) else (lambda s: s.startswith(test))
        got, end = [], time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.lines.get(timeout=max(0.001, end - time.monotonic()))
            except queue.Empty:
                break
            got.append(line)
            self.seen.append(line)
            if want(line):
                return got
        raise AssertionError(f"timed out; got {got[-15:]}")

    def cmd(self, line, timeout=5):
        """Send a line; returns 'ok' or 'error:N' and the lines before it."""
        self.write(line + "\n")
        got = self.wait(lambda s: s == "ok" or s.startswith("error:"), timeout)
        return got[-1], got[:-1]

    def status(self):
        self.write("?")
        s = self.wait("<")[-1]
        parts = s.strip("<>").split("|")
        d = {"State": parts[0]}
        for p in parts[1:]:
            k, _, v = p.partition(":")
            d[k] = v
        return d

    def until(self, test, timeout=30):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            s = self.status()
            if test(s):
                return s
            time.sleep(0.05)
        raise AssertionError(f"timed out, last status {s}")

    def reset(self):
        self.write("\x18")
        self.wait("Grbl ")
        time.sleep(0.1)
