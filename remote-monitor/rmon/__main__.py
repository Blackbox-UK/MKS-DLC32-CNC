"""python3 -m rmon [--config FILE] [--demo] [--port N]"""
import argparse
import asyncio
import logging
import signal
import sys

from aiohttp import web

from . import __version__, config
from .server import make_app


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rmon", description="Remote monitor for the CNC and the 3D printer")
    ap.add_argument("--config", help="INI file (default ~/.config/rmon/rmon.ini or /etc/rmon/rmon.ini)")
    ap.add_argument("--demo", nargs="?", const="job", metavar="SCENARIO",
                    help="run against built-in simulated machines (job, idle, alarm, sd)")
    ap.add_argument("--bind", help="address to listen on")
    ap.add_argument("--port", type=int, help="port to listen on")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log = logging.getLogger("rmon")

    if args.demo:
        cfg = config.Config()
        used = "demo"
    else:
        try:
            cfg, used = config.load(args.config)
        except FileNotFoundError as e:
            ap.error(f"config file not found: {e}")
        if used is None:
            ap.error("no config file; copy install/rmon.ini.example to ~/.config/rmon/rmon.ini, or use --demo")
    if args.bind:
        cfg.bind = args.bind
    if args.port:
        cfg.port = args.port

    async def run():
        sims = ()
        if args.demo:
            from .sim import start_demo
            sims = await start_demo(cfg, args.demo)
        if not cfg.machines:
            log.error("no [cnc] or [printer] sections in %s", used)
            return 2
        app = make_app(cfg)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, cfg.bind, cfg.port).start()
        log.info("rmon %s on http://%s:%d (%s)", __version__, cfg.bind, cfg.port, used)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):   # Windows
                pass
        try:
            await stop.wait()
        finally:
            await runner.cleanup()
            for s in sims:
                await s.stop()
        return 0

    try:
        return asyncio.run(run())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
