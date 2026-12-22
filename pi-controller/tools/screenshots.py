#!/usr/bin/env python3
"""Render every screen against the simulated controller into docs/screens/*.png.

Runs headless (no display needed):  python3 tools/screenshots.py [outdir]
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from cncui import gcode  # noqa: E402
from cncui.app import App, load_config  # noqa: E402
from cncui.link import SimLink  # noqa: E402
from cncui.sim import SimGrbl  # noqa: E402


def wait(app, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.screen.update()
        if cond():
            return True
        time.sleep(0.02)
    raise SystemExit("timed out waiting")


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "docs", "screens")
    os.makedirs(out, exist_ok=True)
    cfg = load_config(None)
    cfg.set("files", "dir", os.path.join(HERE, "..", "samples"))
    sim = SimGrbl(speed=1.0)
    app = App(cfg, link=SimLink(sim), headless=True)
    g = app.grbl
    shots = []

    def shot(name):
        p = os.path.join(out, name + ".png")
        app.screenshot(p)
        shots.append(p)

    def tap_key(key):
        app.draw()
        b = next(b for b in app.ui.buttons if b.key == key)
        app.ui.touch_down(*b.rect.center)
        app.ui.touch_up(*b.rect.center)

    g.start()
    shot("00-no-link") if False else None
    wait(app, lambda: g.connected and g.settings)
    time.sleep(0.3)
    shot("01-dro-alarm")
    g.send("$X")
    wait(app, lambda: g.state_text == "Idle")
    g.send("G10 L20 P0 X0 Y0 Z0")
    time.sleep(0.4)
    g.send("$J=G91 G21 X17.5 Y8.25 Z5 F3000")
    wait(app, lambda: g.state_text == "Idle" and abs(g.wpos[2] - 5) < 0.01, 5)
    time.sleep(0.3)
    shot("02-dro-idle")
    app.show_name("jog")
    shot("03-jog")
    tap_key("probe")
    shot("04-confirm-probe")
    app.close_overlay()
    app.show_name("files")
    files = app.screen
    files.select_file(os.path.join(cfg.get("files", "dir"), "demo-engrave.nc"))
    wait(app, lambda: app.loaded is not None)
    shot("05-files")
    tap_key("run")
    shot("06-confirm-run")
    tap_key("cf_ok")
    sim.speed = 4.0
    wait(app, lambda: g.job is not None and g.job.progress > 0.4, 20)
    shot("07-dro-job")
    g.realtime(b"!")
    wait(app, lambda: g.state_text.startswith("Hold:0"))
    shot("08-dro-hold")
    app.show_name("code")
    shot("09-code")
    g.resume_job()
    wait(app, lambda: g.job is not None and not g.job.active, 30)
    app.show_name("dro")
    time.sleep(0.3)
    shot("10-dro-done")
    g.dismiss_job()
    app.show_name("tool")
    g.send("M3 S9000")
    g.send("M8")
    time.sleep(0.6)
    shot("11-tool")
    g.send("M5")
    g.send("M9")
    app.show_name("code")
    tap_key("kbd")
    for ch in "G0 X10":
        app.overlay._type(ch)
    shot("12-keyboard")
    app.close_overlay()
    app.show_name("setup")
    shot("13-setup")
    tap_key("pr_thickness")
    shot("14-numpad")
    app.close_overlay()
    app.show_name("net")
    wait(app, lambda: g.aps and g.net)
    time.sleep(0.3)
    shot("15-network")
    app.screen.pick(g.aps[1])
    for ch in "secret12":
        app.overlay._type(ch)
    shot("16-net-password")
    app.close_overlay()
    files.source = "sd"
    app.show_name("files")
    wait(app, lambda: g.sd_files)
    app.draw()
    files.sel = g.sd_files[0][0]
    shot("17-files-sd")
    # a PC sender streaming through the network bridge
    import socket

    from cncui.bridge import Bridge
    from cncui.sim import demo_program

    br = Bridge(g, port=0, host="127.0.0.1")
    br.start()
    pc = socket.create_connection(("127.0.0.1", br.sock.getsockname()[1]))
    pc.settimeout(0.05)
    wait(app, lambda: g.remote is not None)
    g.remote.peer = "192.168.1.20"
    sim.speed = 3.0
    for ln in demo_program():
        ln = gcode.clean_line(ln)
        if ln:
            pc.sendall((ln + "\n").encode())
            time.sleep(0.02)
    wait(app, lambda: g.remote.stream_lines > 25, 20)
    try:
        pc.recv(65536)
    except OSError:
        pass
    app.show_name("dro")
    shot("18-dro-pc-job")
    pc.close()
    br.close()
    # E-stop: pressed, released, then a controller that lost its power
    sim.press_estop()
    wait(app, lambda: g.estop == "active")
    shot("20-estop")
    sim.release_estop()
    wait(app, lambda: g.estop == "released")
    shot("21-estop-released")
    tap_key("estop_reset")
    wait(app, lambda: g.estop is None)
    sim.controller_off()
    wait(app, lambda: g.estop == "active")
    shot("22-controller-stopped")
    sim.controller_on()
    wait(app, lambda: g.estop == "released" and g.connected)
    shot("23-controller-back")
    # the screen saver, part way through a pattern
    app.saver.start()
    for i in range(400):
        app.saver.draw(app.canvas, i * 0.05)
    pygame.image.save(app.canvas, os.path.join(out, "24-screen-saver.png"))
    shots.append("24-screen-saver.png")
    g.shutdown()
    print("\n".join(shots))


if __name__ == "__main__":
    main()
