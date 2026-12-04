#!/usr/bin/env python3
"""Generate packaging/70-tuxgear.rules."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "packaging" / "70-tuxgear.rules"
HEADER = (
    "# TuxGear: give the logged-in user read and write access (needed to send the battery query, the mouse\n"
    "# settings and the headset settings) to the hidraw nodes of EVERY Logitech USB and Bluetooth device.\n"
    "# That covers every hidraw interface of a device and of everything paired to a receiver, including the\n"
    "# input interfaces of keyboards and mice. Any process of the logged-in user can then read raw input (for\n"
    "# example keystrokes from a Logitech keyboard) and send HID++ or vendor commands, including commands\n"
    "# that change device settings.\n"
)
RULES = (
    'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="046d", TAG+="uaccess"',
    'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", KERNELS=="0005:046D:*", TAG+="uaccess"',
)


def render() -> str:
    return HEADER + "\n".join(RULES) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv[1:]:
        if OUTPUT.read_text() != text:
            print(f"{OUTPUT} is out of date; run scripts/gen_udev.py", file=sys.stderr)
            return 1
        return 0
    OUTPUT.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
