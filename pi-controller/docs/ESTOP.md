# Emergency stop

A latching button with one **normally closed (NC)** contact, wired to an input of the DLC32. Its firmware
(`mks_dlc32_v2_1_tft43` build) does the stopping; the Pi's screen shows it and resets it.

| | |
|---|---|
| Pressed, or a wire breaks or comes off | steppers and spindle signal off within a few milliseconds, SD or Pi job ended. The stop latches |
| While stopped | G-code, jog, home and unlock are refused, whoever sends them |
| Button released | still stopped, until **Reset** on the screen (or `$EStop/Reset` from a terminal) |
| Reset | refused while the button is in. Nothing moves; the machine is ready again |
| Power-up with the button in, or not wired | starts stopped |

## What it does not do

- **It doesn't cut any power.** The 100 V spindle supply stays live, and the spindle stops because its
  speed signal goes to 0, so it coasts down. Switch the supply off before touching the tool.
- **It depends on the DLC32's firmware running.** If the processor hangs, the button does nothing. Keep
  the machine's power switch within reach.
- A short circuit between the two button wires looks like "not pressed". Test it regularly.

A second NC contact on the button that cuts the spindle supply's power, directly if it is rated
for it or through a contactor, covers the first two for the spindle.

## Wiring

**Flash the new firmware first.** In the old one, SCL is the flood coolant output, and the button would
short it to GND.

Power off. Take the button off **J5**, and leave J5 empty: it is the processor's reset line, and an NC
contact there keeps the DLC32 off. Wire the NC contact to the 4-pin **I2C** header **J2**, at the top right of
the board, just left of the Probe plug:

| J2 pin (as printed) | Connect |
|---|---|
| 3V3 | **nothing** |
| G | one side of the NC contact |
| SDA | **nothing** (IO0: held low at power-up, it stops the DLC32 from starting) |
| SCL (IO4) | the other side of the NC contact |

Either way round. Volt-free contact only, with nothing else on it. Keep the wires away from the spindle and
motor cables, twisted together. Flood coolant (`M8`) has no output any more in this build.

## Flashing the DLC32

This updates only the program, and **keeps your `$$` settings**. Save a copy of them first anyway.

1. Machine power off, USB to the PC, everything that uses the COM port closed.
2. In the folder with `dlc32_estop_app_0x10000.bin` (COM13 was the port last time):
   ```
   esptool --chip esp32 --port COM13 --baud 460800 write_flash 0x10000 dlc32_estop_app_0x10000.bin
   ```
   The address must be `0x10000`. If it fails, use `--baud 115200`.
3. Unplug USB, wire the button, power on.

To go back to the version before: `write_flash 0x0 dlc32_tft43_full_flash_0x0.bin` (in the project
files, `tft43-firmware/`). That one wipes the settings. **Take the button off J2 first.**

## The screen

| Pressed | Released | Controller silent | Controller restarted |
|---|---|---|---|
| ![](screens/20-estop.png) | ![](screens/21-estop-released.png) | ![](screens/22-controller-stopped.png) | ![](screens/23-controller-back.png) |

The last two are not the button: the DLC32 has lost its power or its cable. After a restart its
position is wrong until you home or zero again.

## Test

**Power off, J2 plug off the board**, meter on continuity across the plug: closed with the button out,
open with it in.

**Plug on, spindle supply off, no tool in the spindle:**

1. Power on with the button out: Idle.
2. Press: the red page at once, with "Release the button first" greyed out.
3. Release: still stopped, and the green Reset appears. Press it: Idle, and nothing moves.
4. Pull the J2 plug: same as pressed. Plug it back in with the power off.
5. Power on with the button in: it starts on the red page.
6. Jog X 50 mm at 300 mm/min and press while it moves: it stops dead.
7. Start a short job in the air, press, release, Reset: the job shows as ended, and nothing carries on.

**Spindle supply on, still no tool, stand clear:**

8. Spindle at 25 %, press: it slows down and stops, and stays stopped after Reset. Meter on the 0-10 V
   converter's output: 0 V while pressed.

Do steps 2 and 3 again before each day's work.
