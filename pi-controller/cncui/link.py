"""Byte links to the controller: USB serial, WiFi telnet, or the built-in simulator.

Every link has the same small interface, used only from the Grbl thread:
    open() -> bool          try to connect (returns False if not possible right now)
    close()
    is_open -> bool
    write(data: bytes)
    readline(timeout) -> str | None   one received line without line ending
    name -> str             short label for the top bar ("USB", "WiFi", "Demo")
"""
import glob
import os
import socket
import time


class LinkError(Exception):
    pass


class _LineBuffer:
    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf.extend(data)

    def pop(self):
        for i, b in enumerate(self.buf):
            if b in (10, 13):
                line = bytes(self.buf[:i])
                del self.buf[:i + 1]
                if line:
                    return line.decode("utf-8", "replace")
                return ""
        if len(self.buf) > 4096:  # junk without line endings (e.g. ESP32 boot noise at another baud)
            self.buf.clear()
        return None


def find_serial_ports():
    """Candidate serial ports, most likely first: the Pi's GPIO UART (wired to the DLC32's
    EXP1 screen port), then USB (the DLC32's own USB port has a CH340 chip)."""
    ports = []
    for pattern in ("/dev/serial0", "/dev/ttyAMA0", "/dev/serial/by-id/*1a86*", "/dev/serial/by-id/*CH34*", "/dev/serial/by-id/*",
                    "/dev/ttyUSB*", "/dev/ttyACM*"):
        for p in sorted(glob.glob(pattern)):
            real = os.path.realpath(p)
            if real not in [os.path.realpath(q) for q in ports]:
                ports.append(p)
    return ports


class SerialLink:
    """The DLC32 tft43 build's screen port (EXP1: IO25 = DLC32 TX, IO33 = DLC32 RX, 115200)
    wired to the Pi's GPIO UART (/dev/serial0), or the DLC32's USB port."""

    def __init__(self, port="/dev/serial0", baud=115200):
        self.port = port
        self.baud = baud
        self.ser = None
        self.lines = _LineBuffer()
        self.name = "UART"
        self.port_open = ""

    @property
    def is_open(self):
        return self.ser is not None

    def open(self):
        import serial  # python3-serial

        ports = find_serial_ports() if self.port in ("", "auto") else [self.port]
        for p in ports:
            try:
                # Leave DTR/RTS as the kernel sets them on open (both asserted). Changing only
                # one of them drives the DLC32's auto-reset circuit and restarts the ESP32.
                s = serial.Serial(p, self.baud, timeout=0, write_timeout=2)
                self.ser = s
                self.port_open = p
                self.name = "USB" if ("USB" in os.path.realpath(p) or "ACM" in os.path.realpath(p)) else "UART"
                return True
            except (OSError, serial.SerialException):
                continue
        return False

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except OSError:
                pass
        self.ser = None

    def write(self, data):
        if not self.ser:
            raise LinkError("not open")
        try:
            self.ser.write(data)
        except Exception as e:  # noqa: BLE001 - any serial failure means the link is gone
            self.close()
            raise LinkError(str(e))

    def readline(self, timeout):
        line = self.lines.pop()
        if line is not None:
            return line
        if not self.ser:
            raise LinkError("not open")
        end = time.monotonic() + timeout
        while True:
            try:
                self.ser.timeout = max(0.0, min(timeout, end - time.monotonic()))
                data = self.ser.read(max(1, self.ser.in_waiting))
            except Exception as e:  # noqa: BLE001
                self.close()
                raise LinkError(str(e))
            if data:
                self.lines.feed(data)
                line = self.lines.pop()
                if line is not None:
                    return line
            if time.monotonic() >= end:
                return None


class TelnetLink:
    """Grbl_Esp32 telnet server (port 23). Same protocol as the serial port."""

    def __init__(self, host, port=23):
        self.host = host
        self.port = port
        self.sock = None
        self.lines = _LineBuffer()
        self.name = "WiFi"
        self.port_open = ""

    @property
    def is_open(self):
        return self.sock is not None

    def open(self):
        if not self.host:
            return False
        try:
            s = socket.create_connection((self.host, self.port), timeout=3)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock = s
            self.port_open = f"{self.host}:{self.port}"
            return True
        except OSError:
            return False

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def write(self, data):
        if not self.sock:
            raise LinkError("not open")
        try:
            self.sock.settimeout(3)
            self.sock.sendall(data)
        except OSError as e:
            self.close()
            raise LinkError(str(e))

    def readline(self, timeout):
        line = self.lines.pop()
        if line is not None:
            return line
        if not self.sock:
            raise LinkError("not open")
        end = time.monotonic() + timeout
        while True:
            try:
                self.sock.settimeout(max(0.001, end - time.monotonic()))
                data = self.sock.recv(4096)
            except socket.timeout:
                return None
            except OSError as e:
                self.close()
                raise LinkError(str(e))
            if not data:
                self.close()
                raise LinkError("closed by controller")
            # strip telnet IAC negotiation (Grbl_Esp32 sends none, but be safe)
            data = bytes(b for b in data if b < 0xF0)
            self.lines.feed(data)
            line = self.lines.pop()
            if line is not None:
                return line
            if time.monotonic() >= end:
                return None


class SimLink:
    """In-process simulated controller (demo mode and tests)."""

    def __init__(self, sim=None):
        from .sim import SimGrbl

        self.sim = sim or SimGrbl()
        self.name = "Demo"
        self.port_open = "simulator"
        self._open = False

    @property
    def is_open(self):
        return self._open

    def open(self):
        self._open = True
        self.sim.boot()
        return True

    def close(self):
        self._open = False

    def write(self, data):
        self.sim.receive(data)

    def readline(self, timeout):
        return self.sim.readline(timeout)


def make_link(cfg):
    kind = cfg.get("link", "type", fallback="serial").lower()
    if kind in ("demo", "sim", "simulator"):
        return SimLink()
    if kind in ("wifi", "telnet", "tcp"):
        return TelnetLink(cfg.get("link", "host", fallback=""), cfg.getint("link", "telnet_port", fallback=23))
    return SerialLink(cfg.get("link", "port", fallback="/dev/serial0"), cfg.getint("link", "baud", fallback=115200))
