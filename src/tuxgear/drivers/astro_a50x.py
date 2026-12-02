"""Logitech A50 X headset (046d:0b0b), battery via vendor HID report 0x02.

Verified on real hardware (046d:0b0b). Protocol facts (request layout, reply
offsets) come from the A50 Gen 5 notes in HeadsetControl
(lib/devices/logitech_astro_a50.hpp, Sapd/HeadsetControl, GPL-3); no code was
copied, this implementation is independent.
"""
from collections.abc import Callable

from tuxgear.drivers import Driver
from tuxgear.hidraw import HidrawInfo, transact
from tuxgear.model import Battery, Tier

VID, PID = 0x046D, 0x0B0B
REQUEST = bytes.fromhex("020c0300060c").ljust(64, b"\0")


def _is_reply(f: bytes) -> bool:
    return len(f) >= 9 and f[0] == 0x02 and f[4] == 0x06


def matches(info: HidrawInfo) -> bool:
    return (info.vid == VID and info.pid == PID
            and info.usage_page == 0xFF32 and 2 in info.report_ids)


def _read(info: HidrawInfo, transport: Callable = transact) -> Battery | None:
    f = transport(info.node, REQUEST, _is_reply)
    if f is None or len(f) < 9 or f[6] > 100:
        return None
    return Battery(percent=f[6], charging=bool(f[8]))


DRIVER = Driver(
    id="astro_a50x",
    tier=Tier.VERIFIED,
    experimental=False,
    usb_ids=((VID, PID),),
    matches=matches,
    read=_read,
)
