#!/bin/sh
# Install the remote monitor as a service on a Debian / Raspberry Pi OS machine
# (the printer's Klipper host, the CNC Pi, or any always-on Linux box).
#   sudo ./install/install.sh
set -e
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
DIR=$(cd "$(dirname "$0")/.." && pwd)
RUN_AS=${SUDO_USER:-root}

echo "== packages"
apt-get update -qq
apt-get install -y -qq python3 python3-aiohttp

echo "== settings"
mkdir -p /etc/rmon
if [ ! -f /etc/rmon/rmon.ini ]; then
    cp "$DIR/install/rmon.ini.example" /etc/rmon/rmon.ini
    echo "   created /etc/rmon/rmon.ini: set the DLC32 and printer addresses in it"
else
    echo "   keeping existing /etc/rmon/rmon.ini"
fi
chown "$RUN_AS" /etc/rmon/rmon.ini
chmod 600 /etc/rmon/rmon.ini   # may hold the Moonraker API key / page password

echo "== service (runs as $RUN_AS from $DIR)"
sed -e "s|@USER@|$RUN_AS|" -e "s|@DIR@|$DIR|" "$DIR/install/rmon.service" > /etc/systemd/system/rmon.service
systemctl daemon-reload
systemctl enable rmon.service
systemctl restart rmon.service
sleep 2
systemctl --no-pager --lines=5 status rmon.service || true
PORT=$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' /etc/rmon/rmon.ini | head -1)
echo
echo "Open http://$(hostname -I | awk '{print $1}'):${PORT:-8090} in a browser."
