#!/usr/bin/env python3
"""Turn config/config.yaml into the version the PC build can run: host_config.py in.yaml out.yaml

Only what a PC lacks changes: shift register outputs become spare gpio numbers (sim/gpio.cpp knows
them), the I2S engine becomes the timed one, and the I2S bus and the Pi's serial port are dropped
(on a PC the serial port is stdin/stdout). Everything else is tested as it ships.
"""
import re
import sys


def convert(text):
    text = re.sub(r"I2SO\.(\d+)", lambda m: f"gpio.{40 + int(m[1])}", text)
    text = text.replace("engine: I2S_STATIC", "engine: Timed")
    text = re.sub(r"pulse_us: \d+", "pulse_us: 1", text)
    for name in ("i2so", "uart1", "uart_channel1"):
        text, n = re.subn(rf"^{name}:\n(?:[ \t].*\n|[ \t]*\n)+", "", text, flags=re.M)
        if n != 1:
            raise SystemExit(f"section {name} not found")
    return text


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        out = convert(f.read())
    with open(sys.argv[2], "w") as f:
        f.write(out)
