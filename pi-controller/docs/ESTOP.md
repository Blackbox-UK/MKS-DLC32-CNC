# Emergency stop

## What J5 is

J5 (silkscreen **RESET**, bottom edge, beside the SD slot) is the ESP32's reset line, not a Grbl
input (V2.1_003 schematic, sheet 2):

| J5 pin | Net |
|---|---|
| 1 (G) | GND |
| 2 (S) | ESP32 `EN`, pulled up to 3.3 V by R1, C2 to GND |

Joining the two pins holds the processor in reset. So:

- **The button needs a contact that closes when pressed (NO).** With an NC contact the DLC32 is
  dead until you press the button.
- **It is not fail-safe.** A broken or unplugged J5 wire looks exactly like "not pressed".

| When pressed | Why |
|---|---|
| Motion stops at once, no ramp | nothing sends steps any more. The motors can stay energised: U3 (74HC595) keeps its last outputs |
| Spindle command drops to 0 | the PWM pin (IO32) goes open, R39 pulls it low, so the 0-10 V converter should give 0 V. The spindle coasts down |
| **Supplies stay live** | reset cuts no power: 12/24 V, the 100 V spindle supply and the Pi stay on |
| The DLC32 can't report it | no processor, no status. The screen takes the silence for the stop |

When released, the DLC32 restarts and calls the place it is standing machine position 0. The work zero
is wrong until you home or zero again.

## Recommended: also cut the spindle power

J5 depends on the converter doing the right thing. For a stop that doesn't, use a second **NC**
contact on the button to cut the supply of the spindle (and motors), directly if the contact is
rated for it, otherwise through a contactor. The spindle supply's ON/OFF terminals (bridged now)
may do for this: check in its manual what they switch, and measure their voltage, first.

Don't use the DLC32's J3 (SWITCH) for this as it is: on the schematic it is in parallel with
fuse F1, so opening it cuts nothing while the fuse is fitted.

## On the screen

| | |
|---|---|
| ![](screens/20-estop.png) | ![](screens/21-estop-released.png) |

- **Pressed**: the red page appears about 3 seconds after the controller goes silent. The job is ended and
  everything queued, from the screen or a PC, is thrown away.
- **Released**: the orange page appears. Nothing can move, from the screen or a PC through the
  Pi, until you press OK. A PC can only read settings until then.
- With J5 alone the Pi can't tell a pressed button from a DLC32 without power or a loose cable,
  and the red page says so. It also shows if you switch off the DLC32 and leave the Pi on.
- If the Pi starts while the button is already in, there is only "No reply" in the top bar.

## Optional: a contact to the Pi

A spare, volt-free NC contact between **GPIO23 (pin 16)** and **GND (pin 20)** makes the page
appear at once and name the button for certain. The Pi then also sends a reset itself, which stops
the machine even if the J5 wire is broken. Nothing else may be connected to this contact. In
`~/.config/cncui/cncui.ini`:

```ini
[estop]
enabled = yes
pin = 23
contact = nc
```

Then `sudo systemctl restart cncui`. With `nc`, a broken wire shows as pressed.

## Test

**Power off, everything unplugged, J5 plug off the board.** Meter on continuity, on the two wires of the plug:

1. Button out: open. Button in: closed. The other way round means it is on the NC contact.

**Power on, spindle supply off, no tool in the spindle.**

2. Button out: the screen shows Idle.
3. Press: the red page within about 3 s, and it stays for as long as the button is in.
4. Release: the orange page a few seconds later. Press OK.
5. Jog X 50 mm at 300 mm/min and press while it moves: it stops dead.
6. Start a short job in the air, press, release, press OK: nothing starts to move by itself, and the job
   shows as ended.

**Spindle supply on, still no tool, stand clear.**

7. Spindle at 25 %, press: it must slow down and stop, and stay stopped after the release. Meter on
   the converter's output: 0 V while pressed. If not, don't rely on J5 for the spindle.
