# Wiring for FluidNC

**No wire has to move.** Every pin is the same as with the firmware on the board now.

| What | Connector | DLC32 pin | Change |
|---|---|---|---|
| Raspberry Pi: yellow, orange, red | EXP1 | IO25 (to Pi pin 10), IO33 (from Pi pin 8), GND (Pi pin 14) | None. Brown (5 V) stays taped off |
| X limit switches, MIN and MAX joined, NO | J9, S and G | IO36 | None |
| Y limit switches | J10, S and G | IO35 | None |
| Z limit switches | J11, S and G | IO34 | None |
| Z probe plate and clip | Probe | IO22 | None |
| E-stop button, NC contact | J2, SCL and G | IO4 | None. Needed: without it the machine starts stopped |
| Spindle speed, to the PWM-to-0-10V board | Spindle PWM | IO32 | None. Still 1920 Hz |
| X, Y, Z motor drivers (TMC2209) | Driver sockets | shift register | None. Jumpers and DIP switches stay as they are |
| SD card | On the board | IO12-IO15, IO39 | None |

## To check before you flash

1. **E-stop**: with the power off and the J2 plug pulled off, the meter shows a closed contact with the button out, and an
   open one with it in.
2. **Nothing on SDA (IO0)**, the pin next to SCL on J2. It decides how the board starts.
3. **USB cable** from the Pi to the DLC32, for the flashing only.

## No longer possible with FluidNC

- The **TS24 screen** and other MKS screens: FluidNC has no driver for them.
- The **TFT43** with our own firmware was not adapted. The Pi replaces it.

## Optional, not needed for FluidNC

- **A second NC contact on the E-stop button that cuts the spindle supply.** Today the button stops the spindle only
  through the DLC32's program. The 100 V supply stays on. A second contact in the supply's mains side, through a
  suitable contactor, would stop it whatever the program does. Have that part done by someone qualified for mains wiring.
- **TMC2209 serial wires**, to read driver faults and set the motor current from the config file. FluidNC supports
  this, the old firmware didn't. It is still on hold, and nothing here needs it.
