# Flash the DLC32 (controller) for the TFT43 screen

File: **`dlc32_tft43_full_flash_0x0.bin`** (exactly 4 MB, written at address 0x0).
This is the `mks_dlc32_v2_1_tft43` build: Grbl_Esp32 with a serial port for the TFT43 on
EXP1 and the `$Net/...` WiFi commands the Network tab uses. It does not drive the TS24.

**This build needs an emergency stop button** (NC contact between SCL and G on J2). Without it the
DLC32 starts in emergency stop and stays there: see
[pi-controller/docs/ESTOP.md](../../pi-controller/docs/ESTOP.md), which also has a quicker way to
update that keeps your settings.

Time: about 15 minutes. You need a PC, the DLC32's USB cable and a serial terminal
(LaserGRBL, UGS, or the Arduino serial monitor at 115200 baud).

## 1. Back up your settings (flashing wipes them)

1. Machine power (12/24 V) off. Plug the DLC32 into the PC by USB.
2. Open the serial terminal at **115200** baud and connect.
3. Send `$$`. Copy every line starting with `$` (e.g. `$100=800.000`) into a text file and
   save it as `dlc32-settings-backup.txt`.
4. Send `$#` and note the `G54:` line if you use a saved work offset.

## 2. Flash

Unplug the TS24 screen from EXP1/EXP2 (it won't work with this build). Close the serial
terminal so the COM port is free.

**Windows, MKS Laser Tool** (installers in the repo: `MKS-DLC32-main/firmware/tool/`):
1. Install the CH340 USB driver and MKS Laser Tool if needed.
2. Find the DLC32's COM port (Device Manager → Ports (COM & LPT) → USB-SERIAL CH340).
3. In MKS Laser Tool set **SPI speed 80 MHz**, **flash size 8 MB**, **baud 115200**, the COM
   port, and pick `dlc32_tft43_full_flash_0x0.bin`.
4. Click download/start and wait for the success message (about a minute). Unplug USB.

**Any OS, esptool** (`pip install esptool`):
```sh
esptool --chip esp32 --port COM5 --baud 460800 write_flash 0x0 dlc32_tft43_full_flash_0x0.bin
```
Use your port (`/dev/ttyUSB0` on Linux, `/dev/cu.wchusbserial*` on macOS). If it fails,
retry with `--baud 115200`.

## 3. Check it and restore settings

1. Plug USB back in and open the terminal at 115200. You should see
   `Grbl 1.3a ['$' for help]` (if you missed it, unplug and replug USB).
2. Send `?` → a status line such as `<Idle|MPos:0.000,0.000,0.000|FS:0,0>` (or `<Alarm|...>`,
   which is normal until you home or unlock).
3. Send `$Net/Status` → a line starting `[NET:`. This proves you have the TFT43 build.
4. Paste your backup lines **one at a time**, waiting for `ok` after each. Then `$$` again
   and compare.
5. Put back a saved work offset if you had one: `G10 L2 P1 X.. Y.. Z..`.

## 4. Wire the screen (power off)

| DLC32 EXP1 | TFT43 RS232 header | Paul's ribbon |
|---|---|---|
| GND (board-centre end, ESP32-side row) | − | red |
| 5V (board-centre end, other row) | + | brown |
| IO25, next to GND (DLC32 TX) | RX2 | yellow |
| IO33, next to 5V (DLC32 RX) | TX2 | orange |

Leave every other EXP1 pin unconnected, **especially IO26** (blue): it is a buffered output
and cannot receive. Full details in DEPLOY.md section 7.

## Going back to stock

Flash `MKS-DLC32-main/firmware/TS24/CNC/Normal/Board_V2.0/V2.1.0_H24_20220511_01_N_CNC.bin`
the same way, restore your settings, and reconnect the TS24. The bootloader is never
touched, so this always works.
