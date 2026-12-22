# Emergency stop

## What J5 is

J5 (silkscreen **RESET**, bottom edge, beside the SD slot) is the ESP32's reset line, not a Grbl
input (V2.1_003 schematic, sheet 2):

| J5 pin | Net |
|---|---|
| 1 (G) | GND |
| 2 (S) | ESP32 `EN`, pulled up to 3.3 V by R1, C2 to GND |

Joining the two pins holds the processor in reset. So:

- **An NC button can't go straight on J5.** The DLC32 would be dead until you press the button.
- An NO button straight on J5 works, but a broken wire looks exactly like "not pressed".
- **An NC button with a relay** (next section) works and is fail-safe. This is the way to wire it.

| When pressed | Why |
|---|---|
| Motion stops at once, no ramp | nothing sends steps any more. The motors can stay energised: U3 (74HC595) keeps its last outputs |
| Spindle command drops to 0 | the PWM pin (IO32) goes open, R39 pulls it low, so the 0-10 V converter should give 0 V. The spindle coasts down |
| **Supplies stay live** | reset cuts no power: 12/24 V, the 100 V spindle supply and the Pi stay on |
| The DLC32 can't report it | no processor, no status. The screen takes the silence for the stop |

When released, the DLC32 restarts and calls the place it is standing machine position 0. The work zero
is wrong until you home or zero again.

## Wiring: NC button and a relay

The button keeps a relay pulled in. Pressing it, or a broken button wire, or a lost supply, drops the relay
out, and the relay's own contacts do the stopping. No firmware change.

**Relay:** 2 or more changeover poles (a 4-pole plug-in relay with a socket is handy), a DC coil of the same
voltage as the machine supply (12 or 24 V), and gold-plated contacts, because J5 carries only a tiny
current. **Button:** latching, one NC contact.

```
 J13 +12/24V ----[ E-stop NC ]----+----( relay coil )----+---- J13 -
                                  |                      |
                                  +----|<|---------------+   diode, e.g. 1N4007,
                                    band on the + side       if the relay has none

 pole 1:  COM -- J5 pin 1 (G)     NC -- J5 pin 2 (S)     closes when the relay drops: DLC32 in reset
 pole 2:  COM, NO -- in place of the bridge on the spindle supply's ON/OFF terminals
 pole 3:  COM -- Pi GND (pin 20)  NO -- Pi GPIO23 (pin 16)     optional, see below
```

"NC" and "NO" at the relay mean with the coil **off**. J13 is the +12/24V- output at the top edge (J6
at the left edge is the same supply). Check + and - with a meter.

**Pole 2 cuts the spindle.** J5 alone only takes its speed signal to 0. First check in the
spindle supply's manual that opening ON/OFF switches the output off, and measure the voltage across the
terminals: it must be within the relay's contact rating. If ON/OFF isn't suitable, have pole 2
switch a contactor in the spindle supply's input. Keep any mains wiring away from the J5 and Pi wires.

**Flashing the DLC32 over USB with the machine supply off:** the relay is out, so the board stays in reset.
Unplug J5 while you flash, and plug it back in afterwards.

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

Relay pole 3, or a spare volt-free NC contact on the button, between **GPIO23 (pin 16)** and **GND (pin 20)** makes the page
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

**Power off, everything unplugged, J5 plug off the board.** Meter on continuity:

1. Across the button: closed when out, open when pressed. Across the J5 plug: closed (the relay is out).

**Power on, spindle supply off, no tool in the spindle, J5 plug still off.** The relay clicks in, and the J5
plug now reads open. Press: it reads closed. Power off, plug J5 in, power on.

2. Button out: the screen shows Idle.
3. Press: the red page within about 3 s, and it stays for as long as the button is in.
4. Release: the orange page a few seconds later. Press OK.
   Then, power off, take one wire off the button, power on: the DLC32 must stay dead. Put it back.
5. Jog X 50 mm at 300 mm/min and press while it moves: it stops dead.
6. Start a short job in the air, press, release, press OK: nothing starts to move by itself, and the job
   shows as ended.

**Spindle supply on, still no tool, stand clear.**

7. Spindle at 25 %, press: it must slow down and stop, and stay stopped after the release. Meter on
   the converter's output: 0 V while pressed. If not, don't rely on J5 for the spindle.
