# Remote monitor (rmon)

A web page that shows the 3018 CNC and the Klipper 3D printer side by side, live, on any
PC, tablet or phone on the home network. It is **view-only**: there are no buttons, and it
never sends anything that could move or change either machine. Same look as the Pi
controller and the TFT43 screen.

![Desktop](docs/screens/01-desktop-job.png)

| Phone | CNC SD job | Alarm / printer offline |
|---|---|---|
| <img src="docs/screens/02-phone-job.png" width="200"> | <img src="docs/screens/03-desktop-sd-job.png" width="300"> | <img src="docs/screens/04-desktop-alarm-offline.png" width="300"> |

The bar at the top switches between **Both** and either machine on its own; the choice is
remembered in that browser. For a dedicated screen, open `http://<rmon>:8090/?view=cnc` or
`?view=printer` to start on one machine.

## What it shows

**CNC (MKS DLC32)**: state (Idle / Running / Paused / Alarm / Door...), X/Y/Z work and
machine positions, feed, spindle speed and on/off, feed/rapid/spindle overrides, coolant,
limit/probe inputs, alarm and Grbl messages, how long the current job has been running.
Jobs run from the DLC32's own SD card also show file, % and the current G-code line.
Optional camera picture (e.g. the Pi controller's USB webcam).

**3D printer (Klipper via Moonraker)**: state (Standby / Printing / Paused / Complete /
Error), file with its slicer thumbnail, progress, elapsed, time left and finish time, layer,
filament used, nozzle and bed temperature/target/heater power, toolhead position,
speed/flow factors, part fan, Klipper errors, and the webcam set up in Mainsail.

## How it gets the data

```
 browser (PC / phone) ── http/websocket ──▶ rmon ──┬── telnet :23 ──▶ DLC32 WiFi  (only "?" status queries)
                                                  ├── websocket :7125 ──▶ Moonraker (read-only methods)
                                                  └── http ──▶ cameras (snapshots, proxied)
```

* **CNC**: rmon connects to the DLC32's own WiFi (Grbl_Esp32 telnet server, port 23) and
  sends only the Grbl real-time status query `?`, twice a second by default. Grbl_Esp32
  answers `?` to the client that asked, so the Pi controller on the screen UART is not
  involved, and nothing on the Pi was changed.
  * The DLC32 allows **one** telnet client at a time; rmon holds it.
  * Grbl adds the work offset (`WCO`) and overrides (`Ov`) to only some status reports,
    counting reports from every client together. With rmon polling too, the Pi sees those
    two fields a little less often (it keeps the last value, so the DRO is unaffected; after
    zeroing an axis the Pi's display may take an extra second or so to catch up while a job
    runs). Raise `poll_ms` if that bothers you.
  * The DLC32 doesn't know the file name or progress of a job the **Pi** streams, so for those
    the card shows "Job running" and the elapsed time. Planned next step: a small read-only
    status feed from the Pi controller to fill this in.
* **Printer**: rmon talks to Moonraker over its websocket API, the same way Mainsail does,
  and subscribes to Klipper's status. It only calls read-only methods
  (`server.info`, `printer.objects.subscribe`, `server.files.metadata`, `server.webcams.list`).
* Browsers only talk to rmon, so the API key (if any) stays on the rmon machine, and camera
  pictures and thumbnails are fetched by rmon and passed on.

## Run it

```sh
sudo apt install python3-aiohttp            # or: pip install aiohttp  (Windows / macOS)
python3 -m rmon --demo                      # simulated CNC + printer, open http://localhost:8090
python3 -m rmon --config /etc/rmon/rmon.ini # real machines
```
Full install as a service on the printer's Klipper host or the CNC Pi: see [DEPLOY.md](DEPLOY.md).
Settings: [install/rmon.ini.example](install/rmon.ini.example).

## Code

* `rmon/cnc.py`: DLC32 telnet client (status queries only, reconnects on its own).
* `rmon/grbl_status.py`: Grbl status report parser (WCO cache, SD fields of our DLC32 build).
* `rmon/printer.py`: Moonraker websocket JSON-RPC client.
* `rmon/server.py`: aiohttp web server: page, `/ws` state push, `/api/state`, `/cam/<n>`, `/thumb/<n>`.
* `rmon/web/`: the page (plain HTML/CSS/JS, no build step; DejaVu Sans Mono Bold like the Pi UI).
* `rmon/sim.py`: fake DLC32 and fake Moonraker speaking the real protocols, for `--demo` and tests.
* `tests/`: `python3 -m unittest discover -s tests` (checks, among others, that only `?` is
  ever sent to the DLC32 and only read-only Moonraker methods are called).
* `tools/screenshots.py`: renders `docs/screens/` (needs Python Playwright).
