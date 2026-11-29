# Flash the BTT TFT43 V3.0 (screen)

File: **`BIGTREE_TFT43_V3.0.grbl-0.3.0.bin`**. For the **STM32F207** TFT43 V3.0 (yours is
confirmed). Time: about 5 minutes. You need a microSD card (32 GB or smaller).

## 1. Prepare the card

1. Format the microSD card as **FAT32**.
2. Copy `BIGTREE_TFT43_V3.0.grbl-0.3.0.bin` to the **root** of the card (not in a folder).
   **Don't rename it**: the screen's bootloader only takes files that start with
   `BIGTREE_TFT43_V3.0` and end in `.bin`.
3. Nothing else is needed on the card (no `TFT43` folder, no `config.ini`).

## 2. Flash

1. With the TFT43 **unpowered**, push the card into its microSD slot.
2. Power the TFT43 (from the DLC32 once wired, or any 5 V supply). The red D6 LED is power,
   the red D4 LED means it sees the card.
3. A progress bar shows for about 10 seconds, then the new firmware starts with a
   "TFT43 Grbl" splash. If nothing happens (no progress bar, the old BTT screen starts), power off, push the
   card out and back in firmly, and power on again. On Paul's TFT43 the first try was missed
   and a re-seat fixed it.
4. Optional check: put the card in the PC. The file is now `...bin.CUR`, which means it was
   flashed. If it still ends in `.bin`, it wasn't (re-check FAT32, root folder, name).
5. Take the card out; it isn't needed to run.

## 3. First start

- **Touch calibration:** if the screen was calibrated before, that is reused. Otherwise tap
  the three crosses, then the check cross. To redo it any time, hold a finger on the screen
  during the splash, or use **Setup → Calibrate touch**.
- **Link:** with the DLC32 flashed (see FLASH_DLC32.md) and wired, the dot at the top right
  turns green and the state shows `Idle` or `Alarm` within about 2 seconds. "No link" means
  check the wiring: DLC32 IO25 to RX2, DLC32 IO33 to TX2 (never IO26), then try swapping the two data wires.
- **Version:** Setup → About shows "TFT43 Grbl v0.3.0".

## Going back to stock

Copy BTT's `BIGTREE_TFT43_V3.0.28.x.bin`, its `TFT43` folder and `config.ini` (from
BIGTREETECH-TouchScreenFirmware, "Copy to SD Card root directory to update") to a FAT32 card
and power on. The bootloader is never touched, so this always works.

Wiring, verification checklist and troubleshooting: see DEPLOY.md.
