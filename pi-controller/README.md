# Pi touchscreen controller

Our own touchscreen controller for the 3018 CNC: a **Raspberry Pi 3B** with the
**Raspberry Pi Touch Display 2** (7", 720 x 1280, used in portrait), talking **Grbl**
to the **MKS DLC32**. It replaces the TFT43 screen and keeps its look and its seven tabs,
using the extra room on the 7" display for larger readouts, a toolpath preview, and
running G-code straight from the Pi.

No third-party sender (CNCjs, bCNC, …): just Python 3, pygame for drawing (straight into
the Linux framebuffer on the Pi: no desktop or GPU needed), and pyserial. All come from the stock
Raspberry Pi OS packages.

Status: **not yet tested on the Pi or the machine.** The protocol, the job streaming and every
screen are tested against a built-in simulated controller (`tests/`, `tools/screenshots.py`).

| DRO (idle) | DRO (job running) | Jog | Files |
|---|---|---|---|
| ![](docs/screens/02-dro-idle.png) | ![](docs/screens/07-dro-job.png) | ![](docs/screens/03-jog.png) | ![](docs/screens/05-files.png) |

## Screens

| Tab | What it does |
|---|---|
| DRO | big live X/Y/Z work position + machine position; tap a number to type a position for that axis, Ø buttons zero it; feed, spindle, overrides, modal state, pins; Home, Unlock (in alarm), Zero XYZ, Go to 0. During a job: file, progress bar, elapsed and estimated time left, the line being cut, pause / resume, stop (asks first: feed hold, then reset once stopped), feed and spindle override. Toolpath preview with the part already cut in green and the tool position live |
| Jog | X/Y/Z arrows by step (0.1 / 1 / 10 / 50 mm) or **Hold to jog** (moves while your finger is down, stops on release, never past the soft limits), Y arrows follow the bed (down = towards you, Y+), speeds that follow the controller's own limits (two set speeds, and Max = each axis's top speed from `$110`-`$112`), home all / X / Y / Z, zero XY / Z, go to XY zero, probe Z (asks first), unlock |
| Files | **Pi**: G-code in `~/gcode` and on USB sticks, run from the SD card in the DLC32 (the Pi copies the job there first), or streamed from the Pi if there is no card (with preview, size, time estimate and live line tracking). **SD card**: files on the DLC32's card (`$SD/List`, `$SD/Run`). Run asks first |
| Tool | spindle off / 25 / 50 / 75 / 100 % of `$30` / any rpm, flood and mist, feed / spindle / rapid overrides |
| Code | console of what was sent and received, the job's current line, keyboard to send any command (with history), quick `$$ $# $G $I ?` |
| Camera | (when a USB webcam is plugged in) live picture of the machine with X/Y/Z, the job card, pause / resume, stop and feed override under it. The same picture streams to a browser on a PC or phone at `http://<Pi IP>:8080` |
| (all) | **Emergency stop**: a full-screen page while the DLC32 is stopped by its E-stop button, with a Reset button that works once the button is released. Also comes up when the controller stops answering. Wiring, flashing and test: [docs/ESTOP.md](docs/ESTOP.md) |
| (all) | **Web page** at `http://<Pi IP>/`: a dashboard with the running job live (progress, time left, line, X/Y/Z, feed, spindle, alarms) and the webcam, and a G-code viewer: the program with the line being run, and the toolpath from the top or in 3D with the tool on it. View only. And send G-code to the Pi from a PC or phone. The files show up under Files → Pi; jobs are still started on the touchscreen |
| (all) | **Network bridge**: a G-code sender on a PC drives the DLC32 through the Pi over the network while the screen keeps the live readout (see below) |
| Setup | link (direct UART, USB, WiFi, demo), probe settings (plate thickness, feed, distance, lift), brightness, screen saver and screen-off times, reset controller, controller settings, restart app, shut down the Pi, about |
| Network | the DLC32's WiFi: status, scan, join (password on the keyboard), hotspot, off. Same `$Net/...` commands as the TFT43 |

More screens in [docs/screens](docs/screens).

## Hardware and wiring

The Pi uses the **same direct serial link as the TFT43**: the DLC32's EXP1 screen port,
with the DLC32 running the `mks_dlc32_v2_1_tft43` firmware build (already on the board for
the TFT43; nothing changes on the DLC32). 115200 baud, 3.3 V logic on both sides, so no
level shifter.

| DLC32 EXP1 (Paul's ribbon colour) | Signal | Raspberry Pi header |
|---|---|---|
| IO25 (yellow) | DLC32 TX | pin 10, GPIO15 RXD |
| IO33 (orange) | DLC32 RX | pin 8, GPIO14 TXD |
| GND (red) | ground | pin 14 (any GND; pins 2/4/6 may be taken by the display's power lead) |
| 5V (brown) | | **not connected** |

**Do not connect the DLC32's 5V to the Pi.** The DLC32 can't power a Pi 3B plus a 7"
display, and two supplies joined would fight. Power the Pi from its own 5 V / 2.5 A
supply. Touch Display 2 connects with its ribbon cable to the Pi 3B's DISPLAY connector
and takes power from the Pi's GPIO 5V/GND pins (see the display's leaflet).

Optional rotary encoder (KY-040 style): A on GPIO17 (pin 11), B on GPIO27 (pin 13),
button on GPIO22 (pin 15), + to 3.3 V (pin 1), GND to pin 9. Turn it on in
`~/.config/cncui/cncui.ini` (`[encoder] enabled = yes`). On the Jog tab, turning it jogs the
selected axis (at most 1 mm per click) and pressing it picks the next axis. During a job
on the DRO tab it changes the feed override by 1 %. Elsewhere it scrolls lists.

## Installing on the Pi

**Full step-by-step guide (bare Pi to running machine, wiring, test checklist, troubleshooting): [DEPLOY.md](DEPLOY.md).** Short version:

1. Flash **Raspberry Pi OS Lite (64-bit)**, Bookworm or later, with Raspberry Pi Imager
   (set the user name, WiFi and SSH there).
2. Connect the display and boot. If the screen stays blank, add
   `dtoverlay=vc4-kms-dsi-ili9881-7inch` to `/boot/firmware/config.txt` and reboot.
3. Copy this folder to the Pi (or `git clone` the repository) and run:
   ```sh
   cd pi-controller
   sudo ./install/install.sh
   sudo reboot
   ```
   This installs the packages, puts the app in `/opt/cncui`, frees the Pi's UART for the
   DLC32 (`dtoverlay=disable-bt`, serial console off), sets up the backlight, shut-down and
   USB-stick permissions, and starts the app at boot (`cncui.service`).
4. Wire the DLC32 as above. The top bar turns green when Grbl answers.

Logs: `journalctl -u cncui -f`. Settings: `~/.config/cncui/cncui.ini` (see
[install/cncui.ini.example](install/cncui.ini.example)). Send G-code from a browser at
`http://<Pi IP>/`, or put it in `~/gcode` or on a USB stick.

## Using a PC program over the network

The Pi is also a network bridge: a G-code sender on a PC connects to the **Pi** (not the
DLC32) on **TCP port 23** and talks plain Grbl, exactly as if it were plugged into the
controller. The Pi passes its commands to the DLC32 over the same direct link and sends
the replies back, while the screen keeps the live readout. During a job from the PC
the DRO tab shows "PC sender" with the lines sent, the elapsed time and the last line,
and Pause, Stop and the feed and spindle overrides still work on the screen. The Pi's IP
address is in Setup → About.

- **Universal Gcode Sender (UGS Platform)**, recommended: Tools → Options → UGS → Sender
  Options → Connection driver **TCP**; then on the main screen Firmware **Grbl**, Host = the
  Pi's IP, Port **23**.
- **bCNC**: port `socket://<Pi IP>:23`.
- Other senders with a TCP / network connection for Grbl: the Pi's IP, port 23.
- Senders that only know serial ports (**Candle**, CNCjs…): on the PC, make a virtual COM
  port that forwards to `<Pi IP>:23` as raw TCP (e.g. HW Virtual Serial Port, or com0com +
  hub4com), then pick that COM port in the sender at 115200.

One PC at a time; a new connection replaces the old one. While the Pi runs a job itself,
the PC's command lines are refused (`error:8`), and the Pi won't start a job while the PC
is sending. The PC's `?` is answered from the Pi's own status polling, so the controller
isn't polled twice. Anyone on your network can control the machine through the bridge:
turn it off with `[bridge] enabled = no` in the settings file if that isn't wanted.

## Running on a PC (demo)

```sh
pip install pygame pyserial
python3 -m cncui --demo --window 0.6     # simulated controller, window at 60 % size
python3 -m unittest discover -s tests   # tests
python3 tools/screenshots.py            # regenerate docs/screens
```

## How it works

- `cncui/grbl.py`: Grbl protocol in its own thread. Status every 200 ms, UI commands one
  at a time (wait for `ok`), jobs from the Pi streamed with character counting (up to 127
  bytes waiting in the DLC32, whose screen port buffers 256). An error stops the job with
  feed hold and it can't be resumed, because the controller skipped that line; an alarm or controller reset ends it. Stop = feed hold, then soft reset once stopped
  (as on the TFT43). The line being cut is found by matching the reported position to the
  toolpath.
- `cncui/linkcheck.py`: with DLC32 1.1.5 or later, every job line carries a counter and a
  checksum. The DLC32 refuses a damaged line and the Pi sends it again; the job card shows how
  many times that happened. Commands sent by hand and jobs from a PC program don't have this.
  With DLC32 1.2.0 and a FAT32 SD card in it, the same checked lines are first copied to the card
  while the machine is at rest, and the DLC32 runs the job from there (`CardJob.h` in the firmware).
  The Pi then only asks for the status and sends the buttons, so noise on the wire can't change the
  cut. Resume, reset and the overrides are sent twice, because the DLC32 ignores a single one as
  noise during such a job, and a pause or stop is repeated until the machine reacts. If the Pi is
  silent for 3 seconds the DLC32 pauses the job. `[stream] sd_card = no` turns this off.
- `cncui/estop.py`: the emergency stop page.
- `cncui/bridge.py`: the network bridge (TCP server for a PC sender).
- `cncui/status.py`: read-only JSON status for the remote monitor,
  `http://<Pi IP>:8081/api/status` (`[status] port`, 0 = off). GET only.
- `cncui/webfiles.py`: the web page, `http://<Pi IP>/` (`[web] port`, 0 = off): job progress, webcam
  and G-code upload. The page is `cncui/web/index.html`, its G-code viewer
  `cncui/web/viewer.js` (the browser does the drawing). It can only show the status, list the G-code folder and add to it.
- `cncui/camera.py`: USB webcam (pygame.camera, V4L2) and its MJPEG stream on port 8080. The
  camera only runs while the Camera tab is open or a browser is watching.
- `cncui/link.py`: GPIO UART / USB serial, WiFi telnet (port 23), or the simulator.
- `cncui/gcode.py`: reads a file for streaming, the preview, the size and the time estimate.
- `cncui/sim.py`: simulated Grbl_Esp32 (motion over time, jog, home, probe, SD jobs,
  `$Net`), used by `--demo` and the tests.
- `cncui/app.py`, `ui.py`, `gfx.py`, `icons.py`, `preview.py`, `screens/`: the interface.
  The colours, shading and icons are the TFT43 firmware's.

Grbl_Esp32 refuses commands from the screen while the DLC32 runs an SD-card job itself
(`error 120`), except real-time ones (pause, resume, stop, overrides), which still work.
