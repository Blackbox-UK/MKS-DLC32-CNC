"""Network bridge: lets a G-code sender on a PC (UGS, bCNC, LightBurn, …) drive the DLC32
through the Pi, while the screen keeps showing the readout.

The Pi listens on TCP (default port 23, like Grbl_Esp32's own telnet server) and speaks
plain Grbl. One PC at a time. Its command lines share the controller's receive buffer
with the Pi (character counting), and each "ok" / "error" goes back to whoever sent the
line. Real-time bytes are passed straight through, except "?", which is answered with
the Pi's latest status report so the controller isn't polled twice.
"""
import socket
import threading

from . import grbl as G

REALTIME = {0x3F, 0x21, 0x7E, 0x18}


class Bridge:
    def __init__(self, grbl, port=23, host=""):
        self.grbl = grbl
        self.port = port
        self.host = host
        self.sock = None
        self.client = None
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self.error = ""
        grbl.bridge = self

    def start(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((self.host, self.port))
            s.listen(1)
            s.settimeout(0.5)
            self.sock = s
        except OSError as e:
            self.error = f"Network bridge: port {self.port}: {e.strerror or e}"
            self.grbl.set_msg(self.error, True)
            return False
        threading.Thread(target=self._accept_loop, name="bridge", daemon=True).start()
        return True

    def close(self):
        self._stop.set()
        self._drop()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass

    def send_line(self, line):
        c = self.client
        if c is None:
            return
        with self._send_lock:
            try:
                c.sendall((line + "\r\n").encode("utf-8", "replace"))
            except OSError:
                self._drop()

    def _drop(self):
        c = self.client
        self.client = None
        if c is not None:
            try:
                c.close()
            except OSError:
                pass
            self.grbl.remote_disconnected()

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if self.client is not None:
                # one PC at a time: the newest connection wins (an old one is often stale)
                self._drop()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            self.client = conn
            self.grbl.remote_connected(addr[0])
            threading.Thread(target=self._client_loop, args=(conn,), name="bridge-client", daemon=True).start()

    def _client_loop(self, conn):
        g = self.grbl
        # senders look for the start-up banner after connecting
        if g.connected:
            self.send_line(g.banner or f"{g.version or 'Grbl 1.1'} ['$' for help]")
        buf = bytearray()
        iac = 0
        conn.settimeout(1.0)
        while not self._stop.is_set() and self.client is conn:
            try:
                data = conn.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            for b in data:
                # telnet negotiation (IAC WILL/WONT/DO/DONT option, IAC cmd) from virtual COM
                # port tools with telnet/NVT mode on: skip it
                if iac:
                    iac = 2 if (iac == 1 and 0xFB <= b <= 0xFE) else 0
                    continue
                if b == 0xFF:
                    iac = 1
                    continue
                if b in REALTIME or b >= 0x80:
                    reply = g.remote_realtime(bytes([b]))
                    if reply:
                        self.send_line(reply)
                elif b in (10, 13):
                    if buf:
                        line = buf.decode("utf-8", "replace").strip()
                        buf.clear()
                        if line:
                            err = g.remote_line(line)
                            if err:
                                self.send_line(err)
                elif len(buf) < 255:
                    buf.append(b)
        if self.client is conn:
            self._drop()


def start_bridge(app):
    cfg = app.cfg
    if not cfg.getboolean("bridge", "enabled", fallback=True):
        return None
    if cfg.get("link", "type", fallback="serial") in ("wifi", "telnet", "tcp"):
        return None  # this copy is itself a network client (e.g. the app on a PC talking to the Pi)
    b = Bridge(app.grbl, cfg.getint("bridge", "port", fallback=23))
    b.start()
    return b


__all__ = ["Bridge", "start_bridge", "G"]
