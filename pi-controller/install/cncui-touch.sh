#!/bin/sh
# Touch Display 2: the Goodix touch chip is powered through the display panel. If the touch
# driver starts before the panel is up, the chip doesn't answer ("I2C communication failure:
# -5"), the driver gives up and there is no touchscreen until the next boot. This retries it
# for up to a minute after boot, and does nothing when touch is already working.
for i in $(seq 1 30); do
  if grep -qi goodix /sys/class/input/event*/device/name 2>/dev/null; then
    [ "$i" -gt 1 ] && echo "touchscreen started"
    exit 0
  fi
  for d in /sys/bus/i2c/devices/*-005d /sys/bus/i2c/devices/*-0014; do
    [ -e "$d" ] && [ ! -e "$d/driver" ] || continue
    for drv in /sys/bus/i2c/drivers/Goodix-TS /sys/bus/i2c/drivers/goodix*; do
      [ -e "$drv/bind" ] && echo "$(basename "$d")" > "$drv/bind" 2>/dev/null && break
    done
  done
  sleep 2
done
echo "no touchscreen after 60 s (check: sudo dmesg | grep -i goodix)"
exit 0
