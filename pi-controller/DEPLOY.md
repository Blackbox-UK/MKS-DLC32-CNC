# Deploying the Pi controller: from a bare Pi to a running machine

This guide takes a new Raspberry Pi 3B and a Raspberry Pi Touch Display 2 (7") to a working
touchscreen controller for the 3018, connected to the MKS DLC32 by the same direct serial
link the TFT43 used. Allow about an hour.

Steps:

1. [Parts and tools](#1-parts-and-tools)
2. [Check the DLC32 firmware](#2-check-the-dlc32-firmware)
3. [Flash Raspberry Pi OS](#3-flash-raspberry-pi-os)
4. [Assemble the Pi and the display](#4-assemble-the-pi-and-the-display)
5. [First boot and SSH](#5-first-boot-and-ssh)
6. [Install the controller software](#6-install-the-controller-software)
7. [Wire the Pi to the DLC32](#7-wire-the-pi-to-the-dlc32)
8. [First start and test checklist](#8-first-start-and-test-checklist)
9. [Using a PC program over the network](#9-using-a-pc-program-over-the-network)
10. [Day-to-day: updates, settings, backup](#10-day-to-day-updates-settings-backup)
11. [Troubleshooting](#11-troubleshooting)
12. [What the install script changes](#12-what-the-install-script-changes)
13. [Going back to the TFT43](#13-going-back-to-the-tft43)

---

## 1. Parts and tools

| Item | Notes |
|---|---|
| Raspberry Pi 3 Model B (or 3B+) | |
| Raspberry Pi Touch Display 2, 7" | comes with two ribbon cables, a 3-wire power lead and 8 M2.5 screws |
| Power supply for the Pi | **5.1 V, 2.5 A micro-USB** (the official Pi 3 supply). The display is powered from the Pi, so a weak phone charger causes resets and a lightning-bolt icon |
| microSD card | 16 GB or more, class A1 |
| Your existing EXP1 ribbon from the TFT43 | uses 3 of its wires: yellow, orange, red |
| 3 female-female jumper wires | if the ribbon's wires don't plug onto Pi header pins directly |
| A PC with an SD card reader | to flash the card and SSH in |
| Multimeter | to double-check GND before connecting |
| Optional: KY-040 rotary encoder + 5 jumper wires | see [encoder](#optional-rotary-encoder) |

## 2. Check the DLC32 firmware

The Pi uses the DLC32's **screen port** on EXP1, which only exists in our `mks_dlc32_v2_1_tft43`
firmware build. The board is already running it for the TFT43 (flashed 2026-11-29), so
**nothing needs flashing on the DLC32**. It must be the build that receives on **IO33**
(commit `bd4cb17` or later); that is the build the TFT43 got its first working link on.

If the DLC32 has been reflashed with stock firmware since then, flash the tft43 build again
with [tft43-firmware/flashing/FLASH_DLC32.md](../tft43-firmware/flashing/FLASH_DLC32.md)
(back up `$$` first, as described there).

## 3. Flash Raspberry Pi OS

1. On the PC, install **Raspberry Pi Imager** from <https://www.raspberrypi.com/software/>.
2. Choose:
   - Device: **Raspberry Pi 3**
   - OS: **Raspberry Pi OS (other) → Raspberry Pi OS Lite (64-bit)**. Lite has no desktop,
     which is what we want: the controller draws straight to the screen.
   - Storage: the microSD card.
3. When asked **"Would you like to apply OS customisation settings?"**, choose **Edit settings**:
   - **General**: hostname `cnc-pi`; username `cnc` and a password (write it down); your
     WiFi network name and password; WiFi country **GB**; time zone **Europe/London**,
     keyboard layout **gb**.
   - **Services**: tick **Enable SSH**, "Use password authentication".
4. Save, then **Yes** to write. Wait for it to write and verify.

> The guide uses the username `cnc` and hostname `cnc-pi`. If you choose others, change them in
> the commands below.

## 4. Assemble the Pi and the display

Do this with **everything unplugged**.

1. **Ribbon cable.** Use the **15-way to 15-way** cable (the 22-way one is for a Pi 5).
   - Display end: contacts facing up, away from the display board.
   - Pi end: into the connector marked **DISPLAY** (at the SD card end of the board),
     metal contacts facing **towards the USB and Ethernet ports**. Lift the latch, push the
     cable fully in, press the latch down.
2. **Display power.** The 3-wire lead goes from the display's power socket to the Pi's GPIO
   header: **red to pin 2 (5 V)**, **black to pin 6 (GND)**.
3. Screw the Pi onto the back of the display (M2.5 screws).
4. Put the flashed microSD card in the Pi.

Pi GPIO header, seen from above with the USB/Ethernet ports pointing down. Pin 1 is at the
top (the end away from the USB ports), in the inner row; the even pins are on the board edge:

```
                 3V3  (1) (2)  5V    <- display red
                      (3) (4)  5V
                      (5) (6)  GND   <- display black
                      (7) (8)  TXD   <- orange (DLC32 IO33)
                 GND  (9) (10) RXD   <- yellow (DLC32 IO25)
                     (11) (12)
                     (13) (14) GND   <- red (DLC32 GND)
                     (15) (16)
                      ...   ...
```

Leave the DLC32 unplugged from the Pi for now; it's wired in [step 7](#7-wire-the-pi-to-the-dlc32)
after the software is in.

## 5. First boot and SSH

1. Plug in the Pi's power. The first boot takes a few minutes (it expands the file system and
   restarts once). The display may take up to a minute to come on. You should see boot text and
   then a `cnc-pi login:` prompt on the screen.
   - If the screen stays **black** after 3 minutes, carry on anyway: step 6 fixes the most
     common cause. See also [Troubleshooting](#blank-screen).
2. From the PC (Windows Terminal / PowerShell, or a Mac/Linux terminal):
   ```sh
   ssh cnc@cnc-pi.local
   ```
   Answer `yes` to the fingerprint question, then enter the password.
   If `cnc-pi.local` isn't found, look up the Pi's IP address in your router's device list and
   use `ssh cnc@<ip address>`.
3. Bring the system up to date:
   ```sh
   sudo apt update && sudo apt full-upgrade -y
   sudo reboot
   ```
   Wait a minute and SSH in again.

## 6. Install the controller software

The code is in the GitHub repository `Blackbox-UK/MKS-DLC32-CNC`, folder `pi-controller`. The
repository also holds ~500 MB of Makerbase files, so fetch only that folder:

```sh
sudo apt install -y git
cd ~
git clone --depth 1 --filter=blob:none --sparse \
    -b main https://github.com/Blackbox-UK/MKS-DLC32-CNC.git cnc
cd cnc
git sparse-checkout set pi-controller
cd pi-controller
```

Run the installer:

```sh
sudo ./install/install.sh
```

It installs `python3-pygame`, `python3-serial`, `python3-gpiozero` and the DejaVu fonts, copies
the app to `/opt/cncui`, frees the Pi's UART for the DLC32, sets up the display, the kiosk boot,
permissions and the start-up service. [Section 12](#12-what-the-install-script-changes) lists
every change. When it says **Done**:

```sh
sudo poweroff
```

Wait for the green light on the Pi to stop flashing, then **unplug the Pi's power**.

## 7. Wire the Pi to the DLC32

Power off **both** the Pi and the DLC32 (machine PSU off, USB unplugged).

The TFT43's ribbon in EXP1 stays as it is. Take its wires off the TFT43 and put them on the Pi:

| Ribbon wire | DLC32 EXP1 signal | Pi header pin | Pi signal |
|---|---|---|---|
| yellow | IO25 = DLC32 **TX** | **pin 10** | GPIO15 RXD (Pi receives) |
| orange | IO33 = DLC32 **RX** | **pin 8** | GPIO14 TXD (Pi sends) |
| red | GND | **pin 14** | GND |
| brown | 5 V | **not connected**: tape the end | |
| blue | IO26 | not connected | |

Notes:

- **TX goes to RX** in both directions. If the screen later says "No link", the first thing to
  try is swapping yellow and orange.
- **Both sides are 3.3 V logic**, so the wires connect directly; no level shifter.
- **Never connect the DLC32's 5 V to the Pi.** The Pi (and its display) run from the Pi's own
  supply. The DLC32 can't supply a Pi 3B plus a 7" display, and joining two 5 V supplies makes
  them fight. Only GND is shared.
- Pin 6 is taken by the display's black lead, so the DLC32 GND goes to **pin 14** (any Pi GND
  pin works: 9, 14, 20, 25, 30, 34, 39).
- Before connecting, check with the multimeter that red really is GND: continuity between the
  red wire and the DLC32's GND (e.g. the power input's minus terminal), with the board off.
- Keep the wires short-ish (under 1 m) and away from the spindle and stepper motor cables.

## 8. First start and test checklist

Power on the **DLC32** (machine PSU), then the **Pi**. After about 30 seconds the controller
appears on the touchscreen. Work down this list:

| # | Check | Expected |
|---|---|---|
| 1 | Screen | dark controller UI in portrait, seven tabs along the bottom, no boot text or login prompt |
| 2 | Touch | tap **Jog**: the Jog tab highlights where you touched. Tap **DRO** to go back |
| 3 | Link | top-right says **UART** with a **green** dot; the state pill shows **Idle** or **Alarm**, and the bar shows `Grbl 1.3a…` |
| 4 | Settings read | **Tool** tab shows "max 12000 rpm ($30)" (or your `$30`) |
| 5 | Unlock / home | if in Alarm: **DRO → Home** (or Unlock). Pill turns green **Idle** |
| 6 | Jog | **Jog**, step **1 mm**, speed **500**: tap X→ once. The machine moves 1 mm and the X readout changes by 1.000 |
| 7 | Hold to jog | select **Hold**, press and hold Y↓ for a second, let go: the bed comes towards you while held, stops on release |
| 8 | Zero | Jog tab **Ø XY** and **Ø Z**: the readouts go to 0.000 |
| 9 | Spindle | with the tool clear of everything: **Tool → 25%**, spindle runs; **Off** stops it |
| 10 | Probe (optional) | plate under the bit, clip on: **Jog → Probe**, confirm: moves down, stops on contact, Z set, lifts 5 mm. Set your plate thickness first in **Setup → Probe → Plate** |
| 11 | Files on the Pi | **Files → Pi**: `demo-engrave.nc` is listed with a preview. *Air cut first*: zero Z 10 mm above the work, then **Run** |
| 12 | During the job | DRO shows the file, % done, time left, the line being cut, and the tool moving on the preview; **Pause / Resume** work; **F- / F+** change the feed override |
| 13 | Stop | **Stop → Stop** (asks first): the machine decelerates, then resets; no alarm |
| 14 | SD card | **Files → SD card** lists the DLC32's card; running one shows its progress on the DRO |
| 15 | Network tab | shows the DLC32's WiFi status and nearby networks |
| 16 | Setup | the Pi's IP address is under **System**; **Shut down** powers the Pi off cleanly |

To send a G-code file from a PC or phone, open **`http://cnc-pi.local`** in a browser (or
`http://<Pi IP>`, the address is on the Files tab), and drop the file on the page (or use
**G-code files → Upload**). It then shows
up in **Files → Pi**. The page can't start a job: that is done on the touchscreen, after you have
checked the preview. Anyone on your network can use the page; `port = 0` under `[web]` in the
settings file turns it off.

The same page shows the running job live: progress, time left, line, position, feed, spindle and
alarms. It is view only, and works for jobs run from the Pi, from the DLC32's SD card and from a PC
program. With a webcam plugged in it shows the picture too: about 5 pictures a second, and 1 a second
while the Pi is sending a job, so that the camera can't hold the job up. **Webcam → Full speed video**
opens the smooth stream.

**G-code viewer** shows the program with the line being run, next to the toolpath with the tool on it: green is cut,
blue is still to cut. **Top** is the outline from above, **3D** shows the depth too. A file opened on the
touchscreen appears there before you press Run. The position is the one the controller reports, so it doesn't
show lost steps.

USB sticks appear in **Files → Pi** as "USB: …" when plugged in. The files themselves are in
`/home/cnc/gcode`, so PSFTP, WinSCP or `scp` work too.

### Optional: rotary encoder

A KY-040 style encoder works like the TFT43's knob: on Jog it jogs the selected axis (press to
pick X/Y/Z, up to 1 mm per click), on DRO during a job it changes the feed override 1% per click,
elsewhere it scrolls.

| Encoder pin | Pi pin |
|---|---|
| CLK (A) | pin 11 (GPIO17) |
| DT (B) | pin 13 (GPIO27) |
| SW (button) | pin 15 (GPIO22) |
| + | pin 1 (3.3 V), **not 5 V** |
| GND | pin 9 |

Then turn it on and restart the app:

```sh
sed -i '/^\[encoder\]/,/^\[/ s/^enabled = no/enabled = yes/' ~/.config/cncui/cncui.ini
sudo systemctl restart cncui
```

(Or edit `~/.config/cncui/cncui.ini` with `nano` and set `enabled = yes` under `[encoder]`.)

## 9. Using a PC program over the network

The Pi is also a network bridge: a G-code sender on a PC connects to the **Pi's IP address,
port 23** and talks plain Grbl. The Pi passes it to the DLC32 and the touchscreen keeps the live
readout, with Pause, Stop and overrides still working on the screen. The Pi's IP is on
**Setup → System**. Give the Pi a fixed address in your router (DHCP reservation for `cnc-pi`)
so it doesn't change.

| Program | How to connect |
|---|---|
| gSender | Connect to CNC → **Ethernet** → Pi's IP. Sienci documents this for their grblHAL boards; not yet tried with this bridge |
| ioSender (Windows) | connection dialog → **Network** tab → Pi's IP, port 23 |
| bCNC | port `socket://<Pi IP>:23` |
| UGS | Options → Sender Options → driver **TCP**; Host = Pi's IP, Port 23 |
| Candle and other serial-only programs | make a virtual COM port on the PC forwarding to `<Pi IP>:23` as **raw TCP** (e.g. HW Virtual Serial Port), then pick that COM port at 115200 |

One PC at a time. While the Pi itself runs a job, the PC's commands are refused, and the other
way round. Anyone on your network can drive the machine through the bridge; to turn it off set
`enabled = no` under `[bridge]` in `~/.config/cncui/cncui.ini` and restart the app.

### Webcam

Plug a USB webcam (any UVC camera, e.g. Logitech C270 / C920) into the Pi and restart the app
(`sudo systemctl restart cncui`) or reboot. A **Camera** tab appears between Code and Setup with
the live picture, X/Y/Z and the job controls. Check the Pi has found the camera:
```sh
ls /dev/video*                          # the webcam is usually /dev/video0
journalctl -u cncui -b | grep camera    # "camera: /dev/video0 (...) 640x480" once the tab is opened
```
To watch from a PC or phone, open **`http://<Pi IP>:8080`** in a browser (the address is on
the Camera tab). `http://<Pi IP>:8080/stream` works in VLC or OBS, and
`http://<Pi IP>:8080/snapshot.jpg` gives one picture. The camera only runs while the tab is open
or someone is watching. Settings are under `[camera]` in the settings file (size, fps,
`rotate = 180` for a camera mounted upside down, `stream_port = 0` to turn the stream off).
Anyone on your network can watch the stream.

The Pi 3B's USB is shared with the network, so keep to 640x480 at 15 fps. The Raspberry Pi
camera module (ribbon cable) isn't supported, only USB webcams.

### Status feed for the remote monitor

The Pi also serves its readout and job progress as JSON at
`http://<Pi IP>:8081/api/status`, for the remote monitor. It is read-only (nothing can be sent
to the machine through it). Turn it off with `port = 0` under `[status]`.

## 10. Day-to-day: updates, settings, backup

**Logs** (live):
```sh
journalctl -u cncui -f
```

**Restart / stop / start the app:**
```sh
sudo systemctl restart cncui
sudo systemctl stop cncui      # e.g. before using the serial port by hand
sudo systemctl start cncui
```

**Update to the latest software:**
```sh
cd ~/cnc
git remote set-branches origin main
git fetch --depth 1 origin main && git checkout -B main FETCH_HEAD
cd pi-controller && sudo ./install/install.sh
sudo systemctl restart cncui
```
The installer keeps your settings file and G-code.

**Settings file:** `~/.config/cncui/cncui.ini` (link, jog steps and speeds, probe, screen saver,
encoder, bridge). The touchscreen's Setup tab changes some of these itself. All options with
explanations: [install/cncui.ini.example](install/cncui.ini.example).

**Backup** (from the PC):
```sh
scp -r cnc@cnc-pi.local:.config/cncui ./cncui-settings
scp -r cnc@cnc-pi.local:gcode ./gcode-backup
```

**Switching off:** **Setup → Shut down**, wait for the Pi's green light to stop, then power off.
Cutting power while it runs is usually fine (nothing is written during normal use), but a clean
shutdown protects the SD card.

## 11. Troubleshooting

### Blank screen
- Give it a minute after power-on; the display can be slow to start.
- Check the ribbon at both ends (contacts the right way round, latches closed) and the red/black
  power lead on pins 2 and 6.
- Over SSH, see whether the Pi found the display:
  ```sh
  cat /sys/class/drm/card*-DSI-*/status
  ```
  `connected` = found. Anything else: add the overlay and reboot:
  ```sh
  echo 'dtoverlay=vc4-kms-dsi-ili9881-7inch' | sudo tee -a /boot/firmware/config.txt
  sudo reboot
  ```
- Screen on but the app isn't showing: `journalctl -u cncui -b` shows why.
- The app draws straight into the Linux framebuffer (`/dev/fb0`) and reads touch straight from
  the touchscreen device, so it doesn't depend on the GPU. (SDL's own KMS/EGL output showed
  nothing at all on a Pi 3B with Touch Display 2, even with the Mesa EGL libraries installed.)
  `ls -l /dev/fb0` should show group `video`; `cat /sys/class/graphics/fb0/virtual_size` should
  say `720,1280`.

### Touch is in the wrong place or mirrored
The app runs in the panel's own portrait orientation, so touch should line up.

### Display mounted upside down (turn it 180°)
Turn the boot text and the app in the kernel, then turn only the touch in the app. This
survives reboots and costs no CPU:
```sh
grep -q 'rotate=180' /boot/firmware/cmdline.txt || \
  sudo sed -i '1 s/$/ video=DSI-1:720x1280@60,rotate=180/' /boot/firmware/cmdline.txt
nano ~/.config/cncui/cncui.ini   # under [display]: rotate = 0 and touch_rotate = 180
sudo reboot
```
Don't set `rotate = 180` in the app as well: the kernel and the app would each turn the picture,
the two turns cancel out, so the picture is back to how it was while the touch stays turned. Without the cmdline.txt
change, `rotate = 180` on its own turns the app's picture and touch together (but not the boot
text).

### Touch does nothing at all
`journalctl -u cncui -b | grep -i touch` says `no touchscreen found`, and
`sudo dmesg | grep -i goodix` shows `I2C communication failure: -5`: the touch chip wasn't
powered yet when its driver started. The installer's `cncui-touch` service retries it at boot;
check it with `journalctl -u cncui-touch -b`, or run `sudo /usr/local/sbin/cncui-touch` by
hand. The app picks the touchscreen up by itself within 2 seconds once it appears.

### Touch alone is mirrored
If touch alone is mirrored, add touch options to the display
overlay line in `/boot/firmware/config.txt`, e.g.
`dtoverlay=vc4-kms-dsi-ili9881-7inch,invx,invy`, and reboot.

### "No link" (red dot) or "No reply" (yellow dot)
1. Is the DLC32 powered and running the tft43 build (step 2)?
2. Swap yellow and orange (TX/RX crossed the wrong way).
3. Check the GND wire (red to pin 14).
4. Check the UART settings took effect:
   ```sh
   ls -l /dev/serial0          # must point to ttyAMA0
   grep -E 'enable_uart|disable-bt' /boot/firmware/config.txt
   cat /boot/firmware/cmdline.txt   # must NOT contain console=serial0
   ```
5. Talk to the DLC32 by hand (app stopped first):
   ```sh
   sudo systemctl stop cncui
   python3 -m serial.tools.miniterm /dev/serial0 115200
   ```
   Type `$I` and Enter: it should answer `[VER:1.3a…]` and `ok`. Type `?` for a status line.
   Exit with **Ctrl+]**. Then `sudo systemctl start cncui`.
   - Nothing at all: wiring, or the DLC32 isn't running the tft43 build.
   - Garbage characters: wrong port, or Bluetooth still owns the UART (`disable-bt` missing).

### "Permission denied" on /dev/serial0, backlight or GPIO in the log
The `cnc` user's group changes need a reboot: `sudo reboot`.

### Commands answered with "error 120"
The DLC32 is running an SD-card job of its own (or another client is). It refuses other
commands until the job ends; pause, stop and overrides still work.

### Brightness buttons do nothing
`ls -l /sys/class/backlight/*/brightness` should show group `video` with write access. Reboot
once after install for the udev rule to apply.

### PC program can't connect
- `ping cnc-pi.local` from the PC; use the IP from **Setup** if the name doesn't resolve.
- The bridge needs `[bridge] enabled = yes` and the app running with the **Direct** (UART) link.
- `journalctl -u cncui | grep -i bridge` shows a "port 23" error if something else uses it.

### Getting a terminal on the Pi without the network
Plug in a USB keyboard and press **Ctrl+Alt+F2** for a login prompt (**Ctrl+Alt+F1** goes
back). If the app stays on screen, plug a monitor into the Pi's HDMI port instead, or take the
SD card out and edit its files on the PC.

## 12. What the install script changes

`install/install.sh` does only these things, in order, so they can be done or undone by hand:

1. `apt install python3-pygame python3-serial python3-gpiozero fonts-dejavu-core` (plus the Mesa
   EGL/GBM libraries, only used if `backend = sdl`)
2. Copies `cncui/` to `/opt/cncui`; creates `~/.config/cncui/cncui.ini` (only if missing) and
   `~/gcode` with the demo file.
3. **UART for the DLC32**, in `/boot/firmware/config.txt`:
   ```ini
   enable_uart=1
   dtoverlay=disable-bt      # the Pi 3B's full UART moves from Bluetooth to GPIO14/15
   ```
   disables `hciuart`, removes `console=serial0,115200` from `cmdline.txt` and disables the
   serial login (`serial-getty@ttyAMA0`), so Linux doesn't talk to the DLC32.
4. **Display**: adds `dtoverlay=vc4-kms-dsi-ili9881-7inch` only if no DSI display is detected.
5. **Kiosk boot**: `disable_splash=1` in `config.txt`; adds
   `quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0` to `cmdline.txt`;
   disables the login prompt on the screen (`getty@tty1`); boots to console (`multi-user.target`).
6. **Permissions**: adds the user to `dialout video input render gpio`; a udev rule letting the
   `video` group set the backlight; sudoers entry allowing only `systemctl poweroff` and
   `systemctl reboot` (for the Shut down button); a udev rule that mounts USB sticks read-only
   under `/media`.
7. **Service** `/etc/systemd/system/cncui.service`, enabled at boot:
   ```ini
   [Service]
   User=cnc
   WorkingDirectory=/opt/cncui
   ExecStartPre=+…  # unbinds the text console from /dev/fb0 while the app runs (rebound on stop)
   AmbientCapabilities=CAP_NET_BIND_SERVICE    # network bridge on port 23 without root
   ExecStart=/usr/bin/python3 -m cncui --config /home/cnc/.config/cncui/cncui.ini
   Restart=always
   ```
8. **Touch start-up retry** `cncui-touch.service` (runs `/usr/local/sbin/cncui-touch` once at
   boot). The Touch Display 2's touch chip is powered through the panel, and if its driver
   starts first it fails with `Goodix-TS ... I2C communication failure: -5` and gives up. The
   script retries it for up to a minute, and does nothing if touch already works.

To remove it: `sudo systemctl disable --now cncui cncui-touch && sudo rm -r /opt/cncui
/usr/local/sbin/cncui-touch /etc/systemd/system/cncui-touch.service
/etc/systemd/system/cncui.service /etc/sudoers.d/cncui /etc/udev/rules.d/9?-cncui-*.rules`, and
take the lines above back out of `config.txt` / `cmdline.txt`.

## 13. Going back to the TFT43

Nothing on the DLC32 changes, so going back is just wiring: power everything off, put the
yellow, orange, red and brown wires back on the TFT43's header (yellow → RX2, orange → TX2,
red → −, brown → +) as in [tft43-firmware/DEPLOY.md](../tft43-firmware/DEPLOY.md).
