# Setting up the remote monitor

About 15 minutes. Nothing on the Pi controller or the DLC32 firmware changes.

## 1. Pick the machine it runs on

rmon is a small Python web server and needs a machine that is on whenever you want to watch.
Good choices, best first:

1. **The printer's Klipper host** (the Pi or PC running Mainsail). It is on whenever the
   printer is, Moonraker is local, and Mainsail's webcam is right there.
2. **The CNC Pi**. It works, but it is a Pi 3B already drawing the touchscreen; rmon is light
   (one Python process, a few % CPU), so this is fine if the Klipper host isn't an option.
3. Any always-on Linux box, or a Windows PC (`pip install aiohttp`, then `python -m rmon`).

rmon listens on port **8090** (the Pi controller's camera uses 8080, Moonraker 7125).

## 2. Put the DLC32 on your WiFi

The DLC32's own WiFi must join your home network (it is separate from the Pi's network):

1. On the Pi controller, open the **Network** tab, pick your WiFi, enter the password, Join.
2. Note the DLC32's IP address shown there once it says Connected.
3. In your router, give that address a fixed reservation (DHCP reservation) so it never changes.

Check from any PC on the network: `telnet <DLC32 IP> 23`, then type `?` and Enter. You should
see a line like `<Idle|MPos:...>`. Close telnet afterwards (the DLC32 only allows one telnet
client, and rmon needs that slot).

## 3. Moonraker access

If rmon runs on the Klipper host itself, or on a machine whose address Moonraker already
trusts, nothing is needed. Moonraker's `trusted_clients` usually lists the whole home
network (e.g. `192.168.0.0/16`). If rmon shows **"Moonraker refused the connection: 401"**:

* either add rmon's machine to `[authorization] trusted_clients` in `moonraker.conf`
  (Mainsail: Machine > moonraker.conf), then restart Moonraker,
* or put Moonraker's API key in `api_key =` in rmon's settings. Get it on the Klipper host with
  `curl http://localhost:7125/access/api_key`.

## 4. Install

On the chosen machine (Raspberry Pi OS / Debian):
```sh
cd ~
git clone --depth 1 --filter=blob:none --sparse -b claude/project-thread-19lmsl \
    https://github.com/Blackbox-UK/MKS-DLC32-CNC.git rmon-src
cd rmon-src
git sparse-checkout set remote-monitor
cd remote-monitor
python3 -m rmon --demo          # optional: check it runs; open http://<this machine>:8090, Ctrl+C to stop
sudo ./install/install.sh
```
(Once the pull request is merged, use `-b main` instead.) `sudo apt install -y git` first if
git is missing.

## 5. Settings

```sh
sudo nano /etc/rmon/rmon.ini
```
* `[cnc] host`: the DLC32 address from step 2.
* `[cnc] webcam_url`: optional. For the Pi controller's USB webcam:
  `http://<CNC Pi IP>:8080/snapshot.jpg`. The Pi only switches its camera on while
  someone is watching, and rmon only asks for pictures while the monitor page is open in a
  browser tab you're looking at.
* `[printer] url`: `http://<Klipper host IP>:7125` (or `http://localhost:7125` if rmon runs
  on the Klipper host).
* `[printer] webcam`: `yes` shows the first webcam from Mainsail's settings.
* `[server] password`: optional; the browser then asks for it (any user name).

Then `sudo systemctl restart rmon` and open **`http://<rmon machine IP>:8090`**. On a phone,
"Add to Home Screen" gives it its own icon.

## 6. Day to day

```sh
journalctl -u rmon -f                    # live log
sudo systemctl restart rmon              # after changing settings
cd ~/rmon-src && git pull && sudo systemctl restart rmon   # update
```

## Troubleshooting

| What you see | Cause / fix |
|---|---|
| CNC "Offline: Can't reach ..." | DLC32 not on WiFi, wrong IP, or machine off. Check step 2. |
| CNC "dropped the connection before answering: another telnet client..." | Something else holds the DLC32's single telnet slot (a telnet window, a PC sender connected to the DLC32 directly, LightBurn...). Close it. |
| CNC "No status for N s" | WiFi signal weak at the DLC32. |
| Printer "Moonraker refused the connection: 401" | See step 3. |
| Printer "Klipper shutdown/error" | Klipper itself has stopped; same message as in Mainsail. |
| No printer webcam | Webcam not set up in Mainsail, or Mainsail is not on port 80: set `web_url`. |
| CNC camera picture greyed out | The Pi isn't answering on 8080 (no webcam plugged in, or `stream_port = 0`). |

## Safety

The page has no controls. To stop a machine, use the machine: the Pi controller's Stop
button / the DLC32 reset for the CNC, and Mainsail or the printer's screen for the printer.
