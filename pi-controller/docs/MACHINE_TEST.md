# First power-up machine test (over SSH on the Pi)

`tools/machine_test.py` walks the 3018 + MKS DLC32 through a staged, ask-before-every-step
test over the same direct UART link the touchscreen uses (`/dev/serial0`, EXP1 IO25/IO33,
115200). It stops the touchscreen app while it runs and starts it again afterwards.

## Stop

- **While anything moves or the spindle runs: press any key = STOP.** The script sends feed
  hold, then a Grbl soft reset (which also turns the spindle off).
- **Ctrl-C** does the same and quits. If the SSH connection drops, the script stops the machine
  the same way.
- Keep the machine's power switch / E-stop within reach anyway: software can't stop a machine
  whose link has failed.

## Get it onto the Pi

SSH in (`ssh cnc@cnc-pi.local`), then fetch just this script into the existing checkout:

```sh
cd ~/cnc
git fetch --depth 1 origin main
git checkout FETCH_HEAD -- pi-controller/tools/machine_test.py
```

(Or copy `machine_test.py` from the project files with
`scp machine_test.py cnc@cnc-pi.local:~/cnc/pi-controller/tools/`.)

## Run it

```sh
python3 ~/cnc/pi-controller/tools/machine_test.py
```

It asks for your sudo password once, to stop `cncui` (the touchscreen goes blank or shows
the console while the test runs). Each stage is offered first: **Enter** runs it, **s** skips,
**q** quits. Only the stages you name:

```sh
python3 ~/cnc/pi-controller/tools/machine_test.py --only jog,spindle
```

Jobs that stop with errors 1, 2, 20, 33 or 36 although the file is fine: the wire test. It sends
G-code in the DLC32's check mode, so the axes don't move, first with the spindle off and then with it
running, and counts the lines that arrive damaged. About 2.5 minutes. It only runs when named:

```sh
python3 ~/cnc/pi-controller/tools/machine_test.py --only wire
```

Damage only with the spindle on means its interference gets into the wire. A clean result doesn't
rule out interference while cutting: the motors stand still in this test. `--wire-rpm` sets the
spindle speed (8000), `--wire-seconds` the length of each part (60).

A plain Grbl prompt, for poking around by hand (`hold`, `resume`, `reset`, `?`, `quit`):

```sh
python3 ~/cnc/pi-controller/tools/machine_test.py --console
```

A dry run against the built-in simulator, no machine needed: add `--sim`.

Logs and a `$$` backup go to `~/machine-test/` (`test-<date>.log`, `settings-<date>.txt`).

## The stages

| # | Stage | What happens | Moves? |
|---|---|---|---|
| 1 | link | status reply, `$I` firmware version, state, any inputs already active | no |
| 2 | settings | `$$` saved to a file, shown with names; `$30=12000`, `$31=0`, `$32=0`, `$33=1000` must match and are offered for fixing one by one | no |
| 3 | inputs | you say which limit switches are fitted, then press each one and touch the probe clip to the plate; each input is ticked as seen. Inputs active at rest point to `$5`/`$6` and it offers to flip `$5` | no |
| 4 | jog | Z, then X, then Y: +2 mm at F150 (Z) / F300 (X, Y) and back. You confirm the direction; a wrong one offers the `$3` fix and jogs again. Optional 10 mm ruler check that works out new steps/mm (`$100-$102`) | yes, 2 mm |
| 5 | homing | only if `$22=1`: `$HZ`, `$HX`, `$HY` one at a time (falls back to `$H`). Refuses if a limit input is active beforehand | yes |
| 6 | probe | probe input by hand, then an optional `G38.2` down at most 10 mm at F60 onto the plate, lift 3 mm. Work zero is not changed | optional |
| 7 | spindle | 25 % (S3000, ~2.5 V) for 5 s, you confirm it ran clockwise; optional 50 % run held until you press Enter so you can meter the converter output (expect 5.0 V); optional 3 s at full speed | spindle |

Directions are the tool relative to the work on a 3018: **X+** spindle moves right, **Y+** the
bed moves towards you, **Z+** spindle moves up.

The machine is unlocked (`$X`) only after you say yes, and only for stages that need it.

## What a failure usually means

| Symptom | Look at |
|---|---|
| no status reply | DLC32 powered and running the tft43 build; yellow → Pi pin 10, orange → pin 8, red → pin 14; swap yellow/orange (power off first) |
| garbage bytes | wrong baud or wrong firmware on the DLC32 |
| Grbl moves, motor doesn't | machine PSU on (USB alone doesn't power the drivers), motor plug, `$4`; never hot-plug motors |
| axis runs backwards | flip that axis's bit in `$3` (X=1, Y=2, Z=4); the jog stage does it for you |
| limits read active at rest | `$5` (limit invert) or NC/NO switches; no switches fitted needs `$5=0`, and then `$21`/`$22` off |
| spindle doesn't run | PSU ON/OFF bridged, converter powered, PWM and GND from the DLC32 to the converter, converter 0-10V to the PSU speed terminals, `$32=0` |
| wrong voltage at 50 % | trim the converter's pot until 50 % reads 5.0 V (100 % = 10 V = 12000 rpm); 0 V means no PWM: `$33=1000`, PWM wire |

Options: `--port`, `--jog-mm`, `--measure-mm`, `--xy-feed`, `--z-feed`, `--probe-mm`,
`--probe-feed`, `--retract`, `--spindle-pct`, `--outdir`, `--keep-service-stopped`
(`--help` lists them).
