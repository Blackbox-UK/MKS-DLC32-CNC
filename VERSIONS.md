# Versions

`main` holds the current version of everything. Work happens on a branch, and gets into `main` through a
pull request.

| Part | Version number is in | Release tag | Where the machine shows it |
|---|---|---|---|
| DLC32 firmware | `DLC32_RELEASE` in `firmware-src/Firmware/Grbl_Esp32/src/Grbl.h` | `dlc32-vX.Y.Z` | `$I`, and Controller on the Pi's Setup page |
| Pi controller | `pi-controller/cncui/__init__.py` | `pi-vX.Y.Z` | Screen on the Setup page |
| Remote monitor | `remote-monitor/rmon/__init__.py` | `rmon-vX.Y.Z` | `python3 -m rmon --version` |
| TFT43 firmware | `FW_VERSION` in `tft43-firmware/Makefile` | `tft43-vX.Y.Z` | Start-up screen |

- Last number up for a fix, middle number up for a new feature, first number up when something else has to
  change with it (wiring, settings, or the other part).
- Change the number in the pull request that makes the change. Tag `main` once it has been tested on the machine.
- Pushing a `dlc32-v` tag builds that firmware and publishes it as a GitHub release.

## DLC32 firmware

| Version | Commit | What changed |
|---|---|---|
| 1.2.0 | not tagged yet | Jobs from the Pi run from the SD card in the DLC32: copied first with every line checked, checked again before and during the run (`CardJob.h`). Goes on hold if the Pi is silent for 3 seconds. Needs Pi 0.5.6 and a FAT32 card, works as before without them |
| 1.1.6 | not tagged yet | Waits 25 ms instead of 10 before acting on a stop or hold character in the middle of a job line, because the serial driver can pass on the rest of the line 10.4 ms later |
| 1.1.5 | not tagged yet | Job lines from the Pi carry a checksum: damaged ones are refused and asked for again, and nothing runs after a rejected line (`LinkCheck.h`). Needs Pi 0.5.4, works as before with older ones |
| 1.1.4 | not tagged yet | A limit switch trip is no longer reported as alarm 3, alarms name their cause, and brief noise on a limit switch wire is ignored |
| 1.1.3 | not tagged yet | Spindle speed follows `$30` (S1000 and above used to be full power), and a stop during speed-up holds |
| 1.1.2 | not tagged yet | A late jog stop no longer leaves the controller in Idle ignoring every command |
| 1.1.1 | not tagged yet | Hard and soft limit alarms no longer lock the controller up until it is power-cycled |
| 1.1.0 | not tagged yet | Emergency stop. Needs the button wired: without it the controller starts stopped |
| (1.0.0) | `bd4cb17` | Serial screen build: screen on IO25/IO33, network commands. Reports only `2022042101` |

The first E-stop file handed out (`dlc32_estop_app_0x10000.bin`, commit `6d8cb72`) is 1.1.0 without the number:
it also reports only `2022042101`.

## Pi controller

| Version | Commit | What changed |
|---|---|---|
| 0.5.7 | not tagged yet | G-code viewer on the web page: the program with the line being run, and the toolpath from the top or in 3D with the tool on it |
| 0.5.6 | not tagged yet | With DLC32 1.2.0 and an SD card in it, a job is copied to the card and run from there, and the Pi shows its progress. A pause or stop that gets lost on the wire is sent again. Without a card jobs are sent line by line as before |
| 0.5.5 | not tagged yet | The web page at `http://<Pi IP>/` is now a dashboard: live job progress, position and webcam, next to the upload |
| 0.5.4 | not tagged yet | With DLC32 1.1.5, every job line carries a counter and checksum, and lines damaged on the wire are sent again. Works as before with older firmware |
| 0.5.3 | not tagged yet | A job can't be resumed after the controller rejected a line, the Code tab shows that line, files are checked before Run, and `machine_test.py --only wire` counts lines damaged on the way to the DLC32 |
| 0.5.2 | not tagged yet | Upload page: send G-code to the Pi from a browser at `http://<Pi IP>/`. A file replaced after it was opened is read again before it can run. (0.6.0 is taken by the FluidNC version) |
| 0.5.1 | not tagged yet | Jog speed buttons follow the controller's limits (`$110`-`$112`), so each one is a different speed on X and Y |
| 0.5.0 | not tagged yet | Y jog arrows follow the bed: down brings it towards the operator (Y+), up sends it back (Y-) |
| 0.4.1 | not tagged yet | Probe search is shortened to the Z travel left, so it no longer trips the soft limit alarm |
| 0.4.0 | not tagged yet | Screen saver after 10 idle minutes, screen off after 30 (both set on Setup). Replaces the dimming |
| 0.3.1 | not tagged yet | Spindle and coolant no longer flash between on and off while running |
| 0.3.0 | not tagged yet | Emergency stop page and reset, machine test script |
| 0.1.0 | up to `6b2c23f` | Everything before that, including the webcam and the status feed |
