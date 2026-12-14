#!/bin/bash
# Install the CNC touchscreen on Raspberry Pi OS Lite (Bookworm or later), Pi 3B + Touch Display 2.
# Run from the pi-controller folder:  sudo ./install/install.sh
set -e
if [ "$(id -u)" != 0 ]; then echo "Run with sudo"; exit 1; fi
USER_NAME=${SUDO_USER:-pi}
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
SRC=$(cd "$(dirname "$0")/.." && pwd)
BOOT=/boot/firmware; [ -d $BOOT ] || BOOT=/boot
CONFIG=$BOOT/config.txt
CMDLINE=$BOOT/cmdline.txt

echo "== Packages"
apt-get update
# SDL draws to the display through KMS + EGL (Mesa), which Pi OS Lite does not install by itself
apt-get install -y python3-pygame python3-serial python3-gpiozero fonts-dejavu-core \
    libegl1 libgles2 libegl-mesa0 libgl1-mesa-dri libgbm1

echo "== App to /opt/cncui"
rm -rf /opt/cncui
mkdir -p /opt/cncui
cp -r "$SRC/cncui" /opt/cncui/
mkdir -p "$USER_HOME/.config/cncui" "$USER_HOME/gcode"
[ -f "$USER_HOME/.config/cncui/cncui.ini" ] || cp "$SRC/install/cncui.ini.example" "$USER_HOME/.config/cncui/cncui.ini"
cp -n "$SRC"/samples/*.nc "$USER_HOME/gcode/" 2>/dev/null || true
chown -R "$USER_NAME:$USER_NAME" "$USER_HOME/.config/cncui" "$USER_HOME/gcode"

echo "== GPIO UART for the DLC32 link (GPIO14 TXD pin 8, GPIO15 RXD pin 10)"
# The Pi 3B's good UART (PL011) normally drives Bluetooth; move it to the GPIO pins.
grep -q '^enable_uart=1' $CONFIG || echo 'enable_uart=1' >> $CONFIG
grep -q '^dtoverlay=disable-bt' $CONFIG || echo 'dtoverlay=disable-bt' >> $CONFIG
systemctl disable --now hciuart 2>/dev/null || true
# No Linux login console on the UART: it would talk to the controller.
sed -i -e 's/console=serial0,[0-9]* //' -e 's/console=ttyAMA0,[0-9]* //' $CMDLINE
systemctl disable --now serial-getty@ttyAMA0.service serial-getty@serial0.service 2>/dev/null || true

echo "== Display (Touch Display 2, portrait 720x1280)"
# Most Pis find the display by themselves. If no DSI display is connected now, add its overlay.
if grep -qs '^connected' /sys/class/drm/card*-DSI-*/status; then
  echo "DSI display found"
elif ! grep -q '^dtoverlay=vc4-kms-dsi-ili9881-7inch' $CONFIG; then
  echo "No DSI display seen yet: adding dtoverlay=vc4-kms-dsi-ili9881-7inch"
  echo 'dtoverlay=vc4-kms-dsi-ili9881-7inch' >> $CONFIG
fi

echo "== Kiosk boot (no rainbow splash, no boot text, no login prompt on the screen)"
grep -q '^disable_splash=1' $CONFIG || echo 'disable_splash=1' >> $CONFIG
for opt in quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0; do
  grep -qw -- "$opt" $CMDLINE || sed -i "1 s/\$/ $opt/" $CMDLINE
done
# The app owns the screen. SSH still works; a USB keyboard can still use tty2 (Ctrl+Alt+F2).
systemctl disable getty@tty1.service 2>/dev/null || true

echo "== Permissions"
usermod -aG dialout,video,input,render,gpio "$USER_NAME" 2>/dev/null || usermod -aG dialout,video,input,render "$USER_NAME"
# backlight brightness from the app
cat > /etc/udev/rules.d/90-cncui-backlight.rules <<'R'
SUBSYSTEM=="backlight", RUN+="/bin/chgrp video /sys%p/brightness", RUN+="/bin/chmod g+w /sys%p/brightness"
R
# "Shut down" button
echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot" > /etc/sudoers.d/cncui
chmod 440 /etc/sudoers.d/cncui
# USB sticks mount themselves under /media (Lite has no desktop automounter)
cat > /etc/udev/rules.d/91-cncui-usb.rules <<'R'
ACTION=="add", SUBSYSTEMS=="usb", SUBSYSTEM=="block", ENV{ID_FS_USAGE}=="filesystem", RUN{program}+="/usr/bin/systemd-mount --no-block --automount=yes --collect -o ro $devnode /media/usb-%k"
R
udevadm control --reload-rules || true

echo "== Service"
sed -e "s#@USER@#$USER_NAME#" -e "s#@HOME@#$USER_HOME#" "$SRC/install/cncui.service" > /etc/systemd/system/cncui.service
install -m 755 "$SRC/install/cncui-touch.sh" /usr/local/sbin/cncui-touch
install -m 644 "$SRC/install/cncui-touch.service" /etc/systemd/system/cncui-touch.service
systemctl daemon-reload
systemctl enable cncui.service cncui-touch.service
# boot to the console, not a desktop (the app draws straight to the display)
systemctl set-default multi-user.target

echo
echo "Done. Reboot to start:  sudo reboot"
echo "Logs: journalctl -u cncui -f    Settings: $USER_HOME/.config/cncui/cncui.ini"
