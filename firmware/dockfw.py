#!/usr/bin/env python3
"""Experimental: make the NanoKVM Go/Go+ dock chip treat display off and on like a real dock.

Not needed for normal use; the README says what it does and does not change.

Input is Sipeed's own lt7911exc_fw.bin, taken from your device or from
github.com/sipeed/NanoKVM-Go. No vendor code is included here.

  dockfw.py build lt7911exc_fw.bin patched.bin
  dockfw.py check any.bin

Three changes, all inside existing code:

1. Leaving display mode clears the "signal is high" flag. The stock code keeps it, so
   after sleep it believes the console already knows about the screen.
2. Every time the console configures the display link, the screen is announced again.
   The official dock does this about 0.1 s after the configuration.
3. Command 0x23 (display off/on) lowers and raises the signal, as the official dock
   does. The stock code only acknowledges it. The signal is never raised before the
   link is configured: that leaves the screen black.

The new code sets the two request flags the stock main loop already handles. It lives
where 0x44, 0x41, 0x49 and 0x23 had four copies of the default reply; the first three
now reach the default reply itself.
"""
import hashlib
import sys

STOCK_SHA256 = "ace1c812895b12e147d88e0c0a3f39772300629edce9f9782baada8acaf662f4"
HANDLER, NEXT_COMMAND, DEFAULT_REPLY = 0x2498, 0x24EF, 0x2560

EXIT_MASK = 0x2175                     # operand of ANL A,#0xC7 in "exit mode"
CONFIGURE = 0x21C9                     # state |= 0x20 in "configure"
CONFIGURE_STOCK = bytes.fromhex("900767e04420f0")

# XDATA used by the stock firmware
COMMAND, ARGUMENT = 0x078C, 0x0790     # first bytes of the console's message
STATE = 0x0767                         # bit 5: link configured, bit 6: display signal high
ASK_LOW, ASK_HIGH = 0x0745, 0x0746     # picked up by the stock main loop


def dptr(a):
    return bytes([0x90, a >> 8, a & 255])


def command_23():
    code = (
        dptr(COMMAND) + b"\xe0"        # 00 A = command
        + b"\xb4\x23\x50"              # 04 not 0x23: on to the next command
        + dptr(STATE) + b"\xe0\xff"    # 07 R7 = state
        + dptr(ARGUMENT) + b"\xe0"     # 0c A = argument
        + b"\xb4\x01\x09"              # 10 not 1: go to 1c
        + b"\xef\x30\xe6\x13"          # 13 already low: reply
        + dptr(ASK_LOW) + b"\x80\x0b"  # 17 go to 27
        + b"\x70\x0c"                  # 1c neither 0 nor 1: reply
        + b"\xef\x54\x60\xb4\x20\x06"  # 1e not (configured and low): reply
        + dptr(ASK_HIGH)               # 24
        + b"\x74\x01\xf0"              # 27 flag = 1
        + bytes([0x02, DEFAULT_REPLY >> 8, DEFAULT_REPLY & 255])  # 2a reply
    )
    return code


def configured():
    """Replaces the 7 stock bytes at CONFIGURE, then asks for the signal if it is low."""
    return (CONFIGURE_STOCK
            + b"\x20\xe6\x06"              # already high: done
            + dptr(ASK_HIGH) + b"\x74\x01\xf0"
            + b"\x22")


CONFIGURED = HANDLER + len(command_23())


def handler():
    """New code for HANDLER..NEXT_COMMAND."""
    return (command_23() + configured()).ljust(NEXT_COMMAND - HANDLER, b"\0")


def build(stock):
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("this is not the stock firmware this patch was made for")
    out = bytearray(stock)
    assert out[EXIT_MASK - 1:EXIT_MASK + 1] == b"\x54\xc7"
    assert out[CONFIGURE:CONFIGURE + 7] == CONFIGURE_STOCK
    out[HANDLER:NEXT_COMMAND] = handler()
    out[EXIT_MASK] = 0x87                  # also clear bit 6
    out[CONFIGURE:CONFIGURE + 7] = bytes([0x12, CONFIGURED >> 8, CONFIGURED & 255]) + bytes(4)
    return bytes(out)


def crc(image):
    """Checksum the chip reports after an update (Sipeed's lt7911exc_fw_update.c)."""
    data = image.ljust(65532, b"\xff")
    c = 0xFFFFFFFF
    for i in range(0, len(data), 4):
        for v in reversed(data[i:i + 4]):
            c ^= v << 24
            for _ in range(8):
                c = (c << 1 ^ 0x04C11DB7 if c & 0x80000000 else c << 1) & 0xFFFFFFFF
    return c


def main(argv):
    if len(argv) == 3 and argv[0] == "build":
        with open(argv[1], "rb") as f:
            image = build(f.read())
        with open(argv[2], "xb") as f:
            f.write(image)
    elif len(argv) == 2 and argv[0] == "check":
        with open(argv[1], "rb") as f:
            image = f.read()
    else:
        raise SystemExit(__doc__)
    digest = hashlib.sha256(image).hexdigest()
    kind = ("stock" if digest == STOCK_SHA256
            else "patched" if image[HANDLER:NEXT_COMMAND] == handler() else "unknown")
    print(f"{kind} sha256={digest} crc={crc(image):08x}")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError) as e:
        raise SystemExit(f"dockfw: {e}")
