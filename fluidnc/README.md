# FluidNC on the 3018's DLC32

[FluidNC](http://wiki.fluidnc.com) in place of the Grbl_Esp32 firmware in `../firmware-src`, for the MKS DLC32
V2.1/V2.2 with the Raspberry Pi screen.

**Not tried on the machine yet.** It is tested in a simulator that runs the real FluidNC with this configuration.

- [INSTALL.md](INSTALL.md): back up, flash, first tests, and how to go back
- [WIRING.md](WIRING.md): what changes in the wiring (nothing has to move)
- [config/config.yaml](config/config.yaml): every machine setting, with the old `$` number beside each one
- The Pi needs version **0.6.0** or later (`../pi-controller`). It works with both firmwares.

## What is different from the old firmware

| | Old firmware | FluidNC |
|---|---|---|
| Settings | `$100=800` and so on, kept in the board | `config.yaml`. `$$` still lists the main ones, but a change to `$100`-`$132` is lost at the next restart |
| After switching on | Can be unlocked and jogged | Same, but it says "Not homed yet" until all three axes are homed |
| Machine position after homing | -1, -1, -1 | 0, 0, 0 (the same place, 1 mm off the switches) |
| `G28` before `G28.1` is ever sent | Drives onto the limit switches | Goes to the homed position, so Fusion's Z lift is safe as it is |
| Spindle start | Speeds up over about 2 s | Goes straight to the speed asked for, then waits up to 2 s before cutting |
| After an E-stop reset | Idle | Locked: home it, or unlock it if you are sure of the position |
| Homing while on a limit switch | Starts anyway | Refused (alarm 12): unlock, jog off the switch, home |
| Changing WiFi network | At once | The controller restarts, so home again afterwards |
| Jogging past the end of the travel | Refused (error 15) | Goes as far as it can and stops |
| WiFi when new | | Off, until it is set on the Pi's Network page |
| Updating later | USB cable | The board has room for updates over WiFi |

Work zeros, `G28.1` and the WiFi password are in the part of the memory that the first flash wipes. Set them again.

## Our changes to FluidNC (`patches/`)

FluidNC itself is downloaded at the version in `FLUIDNC_VERSION` when building, then patched:

1. **Compiler version.** FluidNC 4.1.1 asks for "the newest" ESP32 platform, and today's no longer builds it.
2. **Latching E-stop.** FluidNC's own E-stop input can be cleared while the button is still pressed, doesn't
   block an unlock, and does nothing if the machine is already in Alarm. With the patch it behaves like our
   old firmware: it stops in every state and stays stopped until the button is out *and* Reset is pressed on the
   Pi (`$EStop/Reset`). It reports `|ES:1` pressed, `|ES:0` released but not reset. G-code is also refused
   after a limit alarm until the controller is reset.
3. **WiFi off until set up.** FluidNC otherwise starts a hotspot with a well-known password, from which anyone
   nearby could move the machine.

`s0_with_disable: true` in `config.yaml` matters too: without it `M5` would leave the spindle running, because
the DLC32 has no separate on/off wire for it.

The E-stop and the limit switches are read by the program, every few milliseconds. It is not a safety relay, and it
does not cut the spindle's 100 V supply.

## Building and testing

```sh
pip install platformio esptool pygame pyserial
./build.sh                                  # out/: files for the board, and the simulator
python3 -m unittest discover -s tests       # FluidNC, our config and the E-stop
cd ../pi-controller && python3 -m unittest discover -s tests
```

The simulator opens ports 80 and 23, so as a normal user first run
`sudo sysctl -w net.ipv4.ip_unprivileged_port_start=23`.

GitHub Actions does the same on every push (workflow "FluidNC build", files under Artifacts).

The simulator (`sim/`) is FluidNC's own PC build with pretend pins: it counts the step pulses, works out where the
machine would be, and closes the limit switches there. Not covered: the board's shift register outputs, the real serial
port, WiFi and the SD card hardware. Those are what the first tests in INSTALL.md are for.

FluidNC is GPLv3, and so are the patches.
