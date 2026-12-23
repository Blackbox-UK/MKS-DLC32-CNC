# Putting FluidNC on the DLC32

Allow an hour. Do your first test cuts on the present firmware before you start, so there is something to compare with.
Everything here can be undone: step 2 makes the copy that takes you back.

You need PuTTY and PSFTP on the PC, a USB cable from the Pi to the DLC32, and
`fluidnc_v4.1.1-dlc32-1_full_flash_0x0.bin`.

**Spindle supply off and no tool in the spindle, until the spindle test at the end.**

## 1. Update the Pi first

Version 0.6.0 also works with the present firmware, so you can do this any time. In PuTTY:

```
cd ~/cnc
git remote set-branches --add origin fluidnc
git fetch --depth 1 origin fluidnc && git checkout -B fluidnc FETCH_HEAD
cd pi-controller && sudo ./install/install.sh
sudo systemctl restart cncui
```

Setup should say **Pi controller v0.6.0**. Check that jogging and the E-stop still work as before.

## 2. Copy everything that is on the DLC32 now

Plug the USB cable in (Pi to DLC32) and stop the screen program:

```
sudo systemctl stop cncui
python3 -m venv ~/esptool && ~/esptool/bin/pip install esptool
~/esptool/bin/esptool --port /dev/ttyUSB0 --baud 115200 flash-id
```

Look for **Detected flash size**. For 4MB:

```
~/esptool/bin/esptool --port /dev/ttyUSB0 --baud 115200 read-flash 0 0x400000 ~/dlc32-before-fluidnc.bin
ls -l ~/dlc32-before-fluidnc.bin
```

It takes about 7 minutes, and the file must be 4194304 bytes. For 8MB use `0x800000` (14 minutes, 8388608 bytes).
This copy holds the firmware, the settings and the WiFi password, so keep it to yourself. Fetch it to the PC with PSFTP too:
`get dlc32-before-fluidnc.bin`.

## 3. Flash FluidNC

In PSFTP, from the PC folder with the file: `put fluidnc_v4.1.1-dlc32-1_full_flash_0x0.bin`. Then in PuTTY:

```
~/esptool/bin/esptool --port /dev/ttyUSB0 --baud 115200 write-flash 0x0 ~/fluidnc_v4.1.1-dlc32-1_full_flash_0x0.bin
```

It must end with **Hash of data verified**. Unplug the USB cable, switch the machine off and on, then:

```
sudo systemctl start cncui
```

Setup should say **FluidNC v4.1.1-dlc32-1**, and the state is Alarm ("Not homed yet").

## 4. First tests, in this order

Stop at the first one that is wrong, and note what the Pi's Code page says.

1. **E-stop at rest.** Press: red page. Release: still stopped. Reset: it goes away, state Alarm. Nothing moves.
2. **Limit switches by hand.** Press Unlock, then push one X switch by hand: Alarm 1. Unlock again. Same for Y and Z.
   Do not go on to homing unless all three work. The axis
   that is pressed shows as X, Y or Z after "Pins" on the DRO page.
3. **Direction.** Start with every axis well away from its ends. Until it has been homed it won't go further
   right, up or Y+ than where it was switched on, so jog 10 mm the other way first: X left, Z down, Y-. Then jog
   back. Check that each one moves the way its arrow shows, and 10 mm on a ruler.
4. **Homing**, with a hand on the E-stop. Z goes up first, then X and Y together. The position reads 0, 0, 0.
5. **E-stop while moving.** Jog X 50 mm at 300 mm/min and press: it stops dead. Reset and home.
6. **Hold to jog.** Hold an arrow, let go: it stops at once.
7. **Far ends.** Jog Z slowly towards the bottom, with nothing under it. It must stop by itself at -41, before it reaches the
   lower switch. The same for X at -267 and Y at -309.
8. **Probe.** Touch the plate to the clip by hand first: P shows on the DRO page. Then probe as usual.
9. **Spindle supply on, still no tool, stand clear.** 25 %, then off: it must stop. Then 25 % and the E-stop: it must stop, and
   stay stopped after Reset. FluidNC starts the spindle without a slow run-up: if the supply trips or the start is
   rough, stop using it and say so.
10. **A short job in the air**, from the Pi, 5 mm above the work.

Then set the work zero again, and WiFi on the Network page if you use it (it is off after flashing).

## Changing a setting

Settings are in `config.yaml`. With WiFi on, open the controller's IP address in a browser, and edit the file there. Keep the copy in
this folder the same, or the next full flash puts the old value back. After a mistake in the file nothing
moves, and the Pi may have no link until it is put right. Correct it from the browser, or flash the full file again over USB.

## Going back to the present firmware

USB cable in, `sudo systemctl stop cncui`, then:

```
~/esptool/bin/esptool --port /dev/ttyUSB0 --baud 115200 write-flash 0x0 ~/dlc32-before-fluidnc.bin
sudo systemctl start cncui
```

Settings, work zeros and WiFi come back as they were. The Pi can stay on 0.6.0.
