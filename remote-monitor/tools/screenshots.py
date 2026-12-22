"""Render docs/screens/*.png from the demo machines (needs Playwright + Chromium).

    python3 tools/screenshots.py [outdir]
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from aiohttp import web  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

from rmon import config  # noqa: E402
from rmon.server import make_app  # noqa: E402
from rmon.sim import FakeDlc32, FakeMoonraker, FakePi  # noqa: E402


async def scene(name, pages, out, query="?view=all", dlc_scenario="job", dlc_at=0.3, mr_at=0.42, printer_down=False, cnc_down=False, pi_down=False, estop=None):
    dlc = await FakeDlc32(scenario=dlc_scenario, period=60).start()
    dlc.t0 -= dlc_at * 60
    dlc.estop = estop
    mr = await FakeMoonraker(period=600).start()
    mr.t0 -= mr_at * 600
    pi = await FakePi(dlc, camera_port=mr.port).start()
    pi.up = not pi_down
    cfg = config.Config()
    cfg.title = "Workshop monitor"
    cfg.machines = [
        {"kind": "cnc", "name": "3018 CNC", "host": "127.0.0.1", "port": 1 if cnc_down else dlc.port, "poll_ms": 250,
         "pi_url": f"http://127.0.0.1:{pi.port}",
         "webcam_url": f"http://127.0.0.1:{mr.port}/webcam/?action=snapshot&cam=cnc" if pi_down else ""},
        {"kind": "printer", "name": "3D printer", "url": f"http://127.0.0.1:{1 if printer_down else mr.port}",
         "api_key": "", "webcam": True, "web_url": f"http://127.0.0.1:{mr.port}"},
    ]
    runner = web.AppRunner(make_app(cfg))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    for fname, page in pages:
        await page.goto(f"http://127.0.0.1:{port}/{query}")
        await page.wait_for_timeout(4500)
        await page.screenshot(path=os.path.join(out, f"{fname}-{name}.png"), full_page=True)
    await runner.cleanup()
    await dlc.stop()
    await mr.stop()
    await pi.stop()


async def main(out):
    os.makedirs(out, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        desk = await b.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        phone = await (await b.new_context(**p.devices["iPhone 13"])).new_page()
        both = [("01-desktop", desk), ("02-phone", phone)]
        await scene("job", both, out)
        await scene("sd-job", [("03-desktop", desk)], out, dlc_scenario="sd")
        await scene("alarm-offline", [("04-desktop", desk)], out, dlc_scenario="alarm", printer_down=True)
        await scene("cnc-only", [("05-desktop", desk)], out, query="?view=cnc")
        await scene("printer-only", [("06-phone", phone)], out, query="?view=printer")
        await scene("estop", [("08-desktop", desk)], out, estop="active")
        await scene("estop-released", [("09-phone", phone)], out, query="?view=cnc", estop="released")
        await scene("pi-off-fallback", [("07-desktop", desk)], out, query="?view=cnc", pi_down=True)
        await b.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "docs", "screens")))
