# Remote monitor (rmon)

A web page that shows the 3018 CNC and the Klipper 3D printer, live, on a dedicated screen
or any PC, tablet or phone on the home network. It runs on its own machine, separate from
the CNC Pi and the printer's Klipper host. It is **view-only**: there are no buttons, and it
never sends anything that could move or change either machine. Same look as the Pi
controller and the TFT43 screen.

![Desktop](docs/screens/01-desktop-job.png)

| Phone | CNC only | Printer only (phone) | Pi off: DLC32 fallback | Alarm / printer offline |
|---|---|---|---|---|
| <img src="docs/screens/02-phone-job.png" width="150"> | <img src="docs/screens/05-desktop-cnc-only.png" width="220"> | <img src="docs/screens/06-phone-printer-only.png" width="150"> | <img src="docs/screens/07-desktop-pi-off-fallback.png" width="220"> | <img src="docs/screens/04-desktop-alarm-offline.png" width="250"> |

The bar at the top switches between **Both** and either machine on its own; the choice is
remembered in that browser. For a dedicated screen, open `http://<rmon>:8090/?view=cnc` or
`?view=printer` to start on one machine.

## What it shows

**CNC (MKS DLC32)**: state (Idle / Running / Paused / Alarm / Door...), X/Y/Z work and
machine positions, feed, spindle speed and on/off, feed/rapid/spindle overrides, coolant,
limit/probe inputs, alarm and Grbl messages, and the job: file, %, current line, elapsed,
time left and finish time (for jobs the Pi streams, a PC sender through the Pi, or the
DLC32's SD card). Emergency stop (our DLC32 build with the E-stop on J2): a big red
EMERGENCY STOP banner while the button is in, orange once it is released but not yet reset
on the Pi, from either source (Pi feed `estop`, or the DLC32's `|ES:1` / `|ES:0` status
field). The Pi controller's USB webcam picture when it has one.

**3D printer (Klipper via Moonraker)**: state (Standby / Printing / Paused / Complete /
Error), file with its slicer thumbnail, progress, elapsed, time left and finish time, layer,
filament used, nozzle and bed temperature/target/heater power, toolhead position,
speed/flow factors, part fan, Klipper errors, and the webcam set up in Mainsail.

## How it gets the data

```
 browser (PC / phone / own screen) ── http/ws ──▶ rmon ──┬── http :8081 ──▶ Pi controller status feed (read-only)
                                                        ├── telnet :23 ──▶ DLC32 WiFi, only while the Pi is off ("?" only)
                                                        ├── websocket :7125 ──▶ Moonraker (read-only methods)
                                                        └── http ──▶ cameras (snapshots, proxied)
```

* **CNC, normally**: rmon polls the Pi controller's read-only status feed
  (`GET http://<Pi>:8081/api/status`, spec in [docs/PI_STATUS_FEED.md](docs/PI_STATUS_FEED.md)).
  The Pi answers from what it already knows, so there's no extra traffic to the DLC32, and
  it includes the file the Pi is streaming, its progress and the current line.
* **CNC, fallback**: if the Pi doesn't answer for 3 s (off, rebooting) or has lost its link to
  the DLC32, rmon talks to the DLC32's own WiFi (Grbl_Esp32 telnet, port 23) and sends only
  the Grbl real-time status query `?`, which Grbl_Esp32 answers to the asker only. It checks
  for the Pi every 5 s and hangs up the DLC32 as soon as the Pi is back (the DLC32 allows only
  one telnet client). In this mode the card shows position and state, but no file name or
  progress for jobs the Pi streams.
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

* `rmon/cnc.py`: CNC readout: Pi status feed first, DLC32 telnet fallback (status queries only).
* `rmon/grbl_status.py`: Grbl status report parser (WCO cache, SD fields of our DLC32 build).
* `rmon/printer.py`: Moonraker websocket JSON-RPC client.
* `rmon/server.py`: aiohttp web server: page, `/ws` state push, `/api/state`, `/cam/<n>`, `/thumb/<n>`.
* `rmon/web/`: the page (plain HTML/CSS/JS, no build step; DejaVu Sans Mono Bold like the Pi UI).
* `rmon/sim.py`: fake DLC32, fake Pi status feed and fake Moonraker speaking the real protocols, for `--demo` and tests.
* `tests/`: `python3 -m unittest discover -s tests` (checks, among others, that only `?` is
  ever sent to the DLC32 and only read-only Moonraker methods are called).
* `tools/screenshots.py`: renders `docs/screens/` (needs Python Playwright).
