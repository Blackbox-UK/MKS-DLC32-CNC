"""Checksums on job lines, so that noise on the wire can't change what is cut.

The DLC32 side, and the full description, is LinkCheck.h in the firmware. In short: every line
gets a counter and a CRC-16 (G1X10Y5*0A3F7C). The controller runs only undamaged lines, in
order, and asks for the rest again with [RESEND:hh].

With an SD card in the DLC32, the same lines can be copied to it first and run from there, so
that nothing but the status and the buttons depends on the wire during the job (CardJob.h).
"""
import binascii
import re

START, STOP = "@S", "@E"
COPY, RUN = "@F", "@R"     # copy the lines to the SD card; the copy is complete: run it
FIRST_RELEASE = (1, 1, 5)  # DLC32 firmware that understands it
CARD_RELEASE = (1, 2, 0)   # and with jobs from the SD card


def _release(version):
    m = re.search(r"2022042101-v(\d+)\.(\d+)\.(\d+)", version)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def supported(version):
    return _release(version) >= FIRST_RELEASE


def card_supported(version):
    return _release(version) >= CARD_RELEASE


def crc(data):
    return binascii.crc_hqx(data, 0xFFFF)  # CRC-16/CCITT-FALSE


def frame(text, counter):
    """The bytes to send for one line. Spaces are dropped: G-code doesn't need them."""
    if not text.startswith(("$", "[")):
        text = re.sub(r"\s", "", text)
    data = f"{text}*{counter & 0xFF:02X}".encode("utf-8", "replace")
    return data + b"%04X\n" % crc(data)


class Receiver:
    """The controller's side, for the simulator (LinkCheck in LinkCheck.h)."""

    def __init__(self):
        self.next = 0
        self.error = 0
        self.stop()

    def stop(self):
        self.active = self.copying = self.locked = False

    def line(self, text):
        """(action, text to run): plain, run, ok, refuse, line, resend, copy, store or start."""
        m = re.fullmatch(r"(.*)\*([0-9A-F]{2})([0-9A-F]{4})", text)
        if not m or crc(text[:-4].encode("utf-8", "replace")) != int(m.group(3), 16):
            return ("plain" if not self.active else "resend" if text else "line"), text
        body, counter = m.group(1), int(m.group(2), 16)
        if body in (START, COPY) and not self.locked:
            self.next, self.error, self.active = (counter + 1) & 0xFF, 0, True
            self.copying = body == COPY
            return ("copy" if self.copying else "ok"), ""
        if not self.active:
            return "plain", text
        if counter != self.next or self.locked:
            return ("line" if (counter - self.next) & 0x80 else "resend"), ""
        if self.error:
            return "refuse", ""
        self.next = (self.next + 1) & 0xFF
        if body == STOP:
            self.active = False
            return "ok", ""
        if self.copying:
            return ("start" if body == RUN else "store"), body
        return "run", body
