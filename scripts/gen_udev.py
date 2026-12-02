#!/usr/bin/env python3
"""Generate packaging/70-tuxgear.rules from the built-in drivers' USB IDs."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tuxgear.drivers import DRIVERS  # noqa: E402

OUTPUT = ROOT / "packaging" / "70-tuxgear.rules"
HEADER = (
    "# TuxGear: give the logged-in user read and write access (needed to send the battery query)\n"
    "# to the hidraw nodes of the listed Logitech USB devices.\n"
    "# ATTRS matches the USB parent device, so this covers EVERY hidraw interface of a listed receiver\n"
    "# and of every device paired to it, including the keyboard and mouse input interfaces. Any process\n"
    "# of the logged-in user can then read raw input (for example keystrokes from a wireless keyboard)\n"
    "# and send HID++ or vendor commands, including commands that change device settings.\n"
)


def render(drivers=DRIVERS) -> str:
    pairs = sorted({pair for d in drivers for pair in d.usb_ids})
    lines = (
        f'KERNEL=="hidraw*", ATTRS{{idVendor}}=="{vid:04x}", ATTRS{{idProduct}}=="{pid:04x}", TAG+="uaccess"'
        for vid, pid in pairs
    )
    return HEADER + "\n".join(lines) + "\n"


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
