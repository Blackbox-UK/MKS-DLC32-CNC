"""Run the controller UI:  python3 -m cncui [--demo] [--window 0.6] [--config PATH]"""
import argparse
import os
import signal
import subprocess
import sys

from .app import App, load_config


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cncui", description=__doc__)
    ap.add_argument("--config", default=os.path.expanduser("~/.config/cncui/cncui.ini"),
                    help="settings file (created when you change something in Setup)")
    ap.add_argument("--demo", action="store_true", help="use the built-in simulated controller")
    ap.add_argument("--window", type=float, metavar="SCALE", help="run in a window at this scale (for a PC)")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    if args.demo:
        cfg.set("link", "type", "demo")
        cfg.path = None  # demo settings are not saved
        cfg.set("bridge", "port", "2323")  # port 23 needs privileges on a PC
    backend = cfg.get("display", "backend", fallback="auto").lower()
    no_desktop = not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")
    framebuffer = None
    if args.window is None and no_desktop:
        if backend in ("auto", "fbdev") and os.path.exists(cfg.get("display", "fbdev", fallback="/dev/fb0")):
            # draw straight into the Linux framebuffer (no GPU / EGL needed): see fbdev.py
            framebuffer = cfg.get("display", "fbdev", fallback="/dev/fb0")
            os.environ["SDL_VIDEODRIVER"] = "dummy"
        else:
            os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
    # systemctl stop / restart: exit cleanly so the backlight is restored and the link closed
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    app = App(cfg, window_scale=args.window, framebuffer=framebuffer)
    action = app.run()
    if action == "shutdown":
        subprocess.call(["sudo", "-n", "/usr/bin/systemctl", "poweroff"])
    elif action == "restart":
        sys.exit(3)  # systemd restarts the service (Restart=always)
    return 0


if __name__ == "__main__":
    sys.exit(main())
