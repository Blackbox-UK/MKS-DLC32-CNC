#!/usr/bin/env bash
# Build FluidNC for the 3018's DLC32: the release named in FLUIDNC_VERSION, plus patches/ and config/.
#
#   ./build.sh sim      out/fluidnc-sim, the PC version that tests/ runs
#   ./build.sh board    out/*.bin for the DLC32 (first run downloads the ESP32 compiler)
#   ./build.sh          both
#
# Needs git, a C++ compiler and PlatformIO (pip install platformio esptool).
set -euo pipefail
cd "$(dirname "$0")"
HERE=$PWD
. ./FLUIDNC_VERSION
VERSION="$TAG-dlc32-$BUILD"
WHAT="${1:-all}"
mkdir -p work out

# fetch DIR: a clean, patched copy of FluidNC in work/DIR. Downloaded libraries (.pio) are kept.
fetch() {
    local d="$HERE/work/$1"
    if [ ! -d "$d/.git" ]; then
        git clone -q --depth 1 --branch "$TAG" https://github.com/bdring/FluidNC.git "$d"
    fi
    git -C "$d" checkout -q -f "$COMMIT"  # fails if the tag no longer points to this commit
    git -C "$d" clean -q -fd
    for p in "$HERE"/patches/*.patch; do
        git -C "$d" apply --index "$p"
    done
    # The line check is shared with the Grbl_Esp32 firmware, so that the Pi can't meet two versions of it
    cp ../firmware-src/Firmware/Grbl_Esp32/src/LinkCheck.h "$d/FluidNC/src/"
    git -C "$d" add FluidNC/src/LinkCheck.h
    # FluidNC takes its version text from the nearest tag
    git -C "$d" -c user.name=build -c user.email=build@localhost commit -q -m "DLC32 build $BUILD"
    git -C "$d" tag -f "$VERSION" >/dev/null
}

if [ "$WHAT" = sim ] || [ "$WHAT" = all ]; then
    fetch sim
    cp sim/*.cpp work/sim/FluidNC/capture/
    # The PC console loses every byte from 0x80 up (jog stop, overrides); the ESP32 one does not
    sed -i 's/return ret == 1 ? c : -1;/return ret == 1 ? (unsigned char)c : -1;/' work/sim/FluidNC/posix/Console.cpp
    grep -q '(unsigned char)c : -1' work/sim/FluidNC/posix/Console.cpp
    # Newer Linux headers name a 10 Mbaud rate B10000000, which Arduino uses for a binary number
    sed -i 's/^#include "Serial.h".*/#undef B10000000\n&/' work/sim/FluidNC/posix/Console.cpp
    grep -q '^#undef B10000000' work/sim/FluidNC/posix/Console.cpp
    (cd work/sim && pio run -s -e linux_x86_64)
    cp work/sim/.pio/build/linux_x86_64/program out/fluidnc-sim
fi

if [ "$WHAT" = board ] || [ "$WHAT" = all ]; then
    fetch board
    cp config/config.yaml work/board/FluidNC/data/config.yaml
    # version.cpp must exist first: a new source file makes PlatformIO empty the build folder
    (cd work/board && python3 git-version.py && pio run -s -e wifi && pio run -s -e wifi -t buildfs)
    B=work/board/.pio/build/wifi
    BOOT_APP0=$(find "${PLATFORMIO_CORE_DIR:-$HOME/.platformio}/packages/framework-arduinoespressif32" -name boot_app0.bin | head -1)
    # Offsets are FluidNC's own (min_littlefs.csv). 4 MB fits either flash chip the DLC32 comes with.
    ESPTOOL=$(command -v esptool || command -v esptool.py)
    "$ESPTOOL" --chip esp32 merge-bin -o "out/fluidnc_${VERSION}_full_flash_0x0.bin" \
        --flash-mode dio --flash-size 4MB --pad-to-size 4MB \
        0x1000 $B/bootloader.bin 0x8000 $B/partitions.bin 0xe000 "$BOOT_APP0" \
        0x10000 $B/firmware.bin 0x3d0000 $B/littlefs.bin
    cp $B/firmware.bin "out/fluidnc_${VERSION}_app_0x10000.bin"
    cp config/config.yaml out/config.yaml
    (cd out && sha256sum ./*.bin config.yaml > SHA256SUMS.txt)
fi
ls -l out
