# Setting up the remote monitor

About 15 minutes. The DLC32 firmware doesn't change; the Pi controller needs the version with the
status feed (step 2).

## 1. The machine it runs on

rmon runs on its own machine, separate from the CNC Pi and the printer's Klipper host: any
always-on Linux box or Raspberry Pi (Raspberry Pi OS / Debian), or a Windows PC
(`pip install aiohttp`, then `python -m rmon`). It is light: one Python process.

rmon listens on port **8090**. The other ports involved: Pi controller status feed 8081,
Pi camera 8080, Moonraker 7125.

## 2. CNC: the Pi controller's status feed (and the DLC32 fallback)

1. Update the Pi controller to a version with the status feed (`cncui/status.py`; on the
   Pi: `git pull` in the pi-controller folder, then `sudo ./install/install.sh`). It answers
   at `http://<CNC Pi IP>:8081/api/status`; open that in a browser to check.
2. Give the CNC Pi a fixed address (DHCP reservation in your router).
3. Optional fallback for when the Pi is off: put the DLC32 on your WiFi. On the Pi
   controller's **Network** tab pick your WiFi, enter the password, Join, note the DLC32's IP
   and reserve it in the router too. Check from a PC: `telnet <DLC32 IP> 23`, type `?` and
   Enter, you should see `<Idle|MPos:...>`. Close telnet afterwards (the DLC32 only allows
   one telnet client). Skip this step if you only want the Pi as the source.

## 3. Moonraker access

If rmon's machine has an address Moonraker already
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
* `[cnc] pi_url`: `http://<CNC Pi IP>:8081`.
* `[cnc] host`: the DLC32 address from step 2 (fallback), or empty for no fallback.
* `[cnc] webcam_url`: leave empty to use the Pi controller's USB webcam automatically. The
  Pi only switches its camera on while someone is watching, and rmon only asks for pictures
  while the monitor page is showing that machine in a browser tab you're looking at.
* `[printer] url`: `http://<Klipper host IP>:7125`.
* `[printer] webcam`: `yes` shows the first webcam from Mainsail's settings.
* `[server] password`: optional; the browser then asks for it (any user name).

Then `sudo systemctl restart rmon` and open **`http://<rmon machine IP>:8090`**. On a phone,
"Add to Home Screen" gives it its own icon. The buttons at the top switch between Both, the
CNC and the printer; `?view=cnc` or `?view=printer` on the address opens on one of them.

## 6. Day to day

```sh
journalctl -u rmon -f                    # live log
sudo systemctl restart rmon              # after changing settings
cd ~/rmon-src && git pull && sudo systemctl restart rmon   # update
```

## Troubleshooting

| What you see | Cause / fix |
|---|---|
| CNC "Pi controller not answering: reading the DLC32 over WiFi" | Pi off, rebooting, wrong `pi_url`, or a Pi controller without the status feed. The readout still works, without file/progress. |
| CNC "Offline: Pi controller: ...; DLC32: ..." | Neither source answers. Check step 2. |
| CNC "dropped the connection before answering: another telnet client..." | Something else holds the DLC32's single telnet slot (a telnet window, a PC sender connected to the DLC32 directly, LightBurn...). Close it. |
| CNC "No status for N s" | WiFi signal weak at the DLC32. |
| Printer "Moonraker refused the connection: 401" | See step 3. |
| Printer "Klipper shutdown/error" | Klipper itself has stopped; same message as in Mainsail. |
| No printer webcam | Webcam not set up in Mainsail, or Mainsail is not on port 80: set `web_url`. |
| CNC camera picture greyed out | The Pi isn't answering on 8080 (no webcam plugged in, or `stream_port = 0`). |

## Safety

The page has no controls. To stop a machine, use the machine: the Pi controller's Stop
button / the DLC32 reset for the CNC, and Mainsail or the printer's screen for the printer.
