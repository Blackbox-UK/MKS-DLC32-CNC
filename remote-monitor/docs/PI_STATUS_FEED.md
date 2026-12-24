# Pi controller status feed (for the remote monitor)

A small **read-only** HTTP endpoint on the Pi controller (cncui) that the remote monitor
polls for the CNC readout. It replaces the monitor's direct telnet link to the DLC32 while
the Pi is running, and adds what only the Pi knows: the file it is streaming and its progress.

## Endpoint

```
GET http://<Pi IP>:8081/api/status      -> 200, application/json (schema below)
```

* Port **8081** by default (8080 is the camera stream), setting `[status] port = 8081`,
  `port = 0` turns it off.
* The Pi's own web page (`cncui/webfiles.py`, port 80) shows the same JSON, from its own `/api/status`.
* Read-only: GET only, no other paths needed (404 for anything else), no request ever
  reaches the DLC32. It serves the values the Pi already has from its own status polling,
  so it adds no traffic to the serial link.
* Cheap: the monitor polls about twice a second. Build the JSON from the cached fields; no
  locking beyond what the UI thread already does to read them.
* `Cache-Control: no-store`. No CORS headers needed (only the monitor's server calls it).

## JSON

Every field is always present; use `null` when unknown or not applicable.

```jsonc
{
  "app": "cncui",
  "version": "0.x.y",               // cncui version
  "time": 1797212033.67,            // Pi wall clock, seconds since epoch

  "link": "online",                 // Pi <-> DLC32 serial link: "online" | "offline"
  "firmware": "Grbl 1.1.2022042101",// last Grbl banner seen, or ""

  // Machine state, straight from the Pi's Grbl status parser
  "state": "Run",                   // Grbl state word: Idle Run Hold Jog Alarm Door Check Home Sleep, or "Unknown"
  "substate": "",                   // e.g. "0" from "Hold:0"
  "wpos": [12.345, 6.789, -0.5],    // work position X Y Z (mm)
  "mpos": [-137.655, -83.211, -5.5],// machine position X Y Z (mm)
  "feed": 600.0,                    // current feed (mm/min)
  "spindle": 10000.0,               // current spindle speed (rpm, the S value)
  "ov": [100, 100, 100],            // feed, rapid, spindle override (%)
  "spindle_on": true,
  "spindle_ccw": false,
  "flood": false,
  "mist": false,
  "pins": "",                       // Grbl Pn: field, e.g. "XZP", "" when none
  "alarm": null,                    // or {"code": 1, "text": "Hard limit"} while in Alarm
  "message": "",                    // last [MSG:...] or error text the Pi shows in its status bar

  // The job, or null when no job has been started since boot / it was dismissed
  "job": {
    "source": "pi",                 // "pi" = streamed by the Pi, "pc" = PC sender via the bridge,
                                    // "dlc32-sd" = from the DLC32's SD card
    "state": "running",             // "sending" (copy to the card, pct is the copy) | "running" | "paused" | "stopping" | "done" | "aborted"
    "file": "demo-engrave.nc",      // file name (no folders); "" for a PC sender
    "line": 20,                     // line number the machine is executing (1-based), or null
    "lines": 48,                    // total lines in the file, or null
    "text": "G2 X18 Y28 I-6 J0 F600", // that line's text, or ""
    "pct": 42.3,                    // progress 0..100 (PiJob.progress * 100), or null
    "elapsed": 5.2,                 // seconds since the job started
    "remaining": 25.0,              // seconds left (PiJob.remaining), or null
    "errors": 0,                    // error responses so far
    "error": "",                    // why the job stopped itself, or "" (Pi 0.5.5 and later)
    "peer": null                    // PC sender's IP for source "pc", else null
  },

  // The program the web page's G-code viewer shows, or null (Pi 0.5.7 and later). The running or last
  // job, or the file opened on the touchscreen. Its text is at port 80, /api/program/<id>.
  "program": {"id": "1798071000000000000", "name": "demo-engrave.nc",
              "line": 20,           // line number being run, or where it stopped; null = not started
              "done": false},       // true once it has finished

  // Optional: camera, so the monitor can find it without its own setting
  "camera": {"snapshot_port": 8080, "snapshot_path": "/snapshot.jpg"}   // or null when off / no webcam
}
```

## How the monitor uses it

* `[cnc] pi_url = http://<Pi IP>:8081` in the monitor settings.
* While the Pi answers, the monitor uses only the Pi feed and does **not** connect to the
  DLC32 (so the DLC32's single telnet slot stays free and there is no extra polling).
* If the Pi doesn't answer for 3 s (switched off, rebooting), the monitor falls back to the
  DLC32 over WiFi (`[cnc] host`, status queries only) and checks the Pi again every 5 s.
  When the Pi is back, it drops the DLC32 link.
* If the Pi answers but its own `link` is `"offline"` (Pi can't talk to the DLC32), the
  monitor shows that, and also tries the DLC32 directly.
