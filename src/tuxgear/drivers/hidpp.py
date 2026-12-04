"""Generic Logitech HID++ 2.0 battery driver (fallback for devices the kernel does not report).

Protocol facts (report layout, ROOT feature 0x0000, battery features 0x1004
UNIFIED_BATTERY, 0x1000 BATTERY_STATUS, 0x1001 BATTERY_VOLTAGE, error report
0xFF) follow Logitech's public HID++ 2.0 documentation
(Logitech/cpg-docs) and the Linux kernel driver hid-logitech-hidpp.c. No code
was copied. Only read-only getters are ever sent. Not verified on hardware.
"""
from collections.abc import Callable

from tuxgear.drivers import Driver, NoBattery
from tuxgear.hidraw import HidrawInfo, transact
from tuxgear.model import Battery, Tier

VID = 0x046D
SHORT, LONG = 0x10, 0x11
SWID = 0x0A
UNIFIED_BATTERY, BATTERY_STATUS, BATTERY_VOLTAGE = 0x1004, 0x1000, 0x1001
# feature id -> getter function number, in order of preference
BATTERY_FEATURES = ((UNIFIED_BATTERY, 1), (BATTERY_STATUS, 0), (BATTERY_VOLTAGE, 0))
DEVICE_INDICES = (0xFF, 1, 2, 3, 4, 5, 6)  # 0xFF = the device itself, 1..6 = receiver slots
# Coarse single-cell Li-ion discharge curve: (millivolts, percent).
VOLTAGE_CURVE = ((3300, 0), (3600, 10), (3700, 30), (3800, 50),
                 (3900, 65), (4000, 80), (4100, 90), (4200, 100))


def build_request(dev_index: int, feature_index: int, function: int, params: bytes = b"", swid: int = SWID) -> bytes:
    header = bytes([LONG, dev_index, feature_index, (function << 4) | swid])
    return (header + params).ljust(20, b"\0")


def matcher(request: bytes) -> Callable[[bytes], bool]:
    dev, fidx, fn = request[1], request[2], request[3]

    def match(f: bytes) -> bool:
        if len(f) < 5 or f[1] != dev:
            return False
        if f[0] in (SHORT, LONG) and f[2] == fidx and f[3] == fn:
            return True
        if f[0] == LONG and f[2] == 0xFF:  # HID++ 2.0 error
            return f[3] == fidx and f[4] == fn
        # HID++ 1.0 error (sub id 0x8F): a receiver's answer for an empty slot or a 1.0 device
        return f[0] == SHORT and f[2] == 0x8F and f[3] == fidx and f[4] == fn

    return match


def _call(transport: Callable, node: str, dev: int, fidx: int, fn: int,
          params: bytes = b"") -> bytes | None:
    """Send one getter; return the reply params, or None on timeout/error report."""
    request = build_request(dev, fidx, fn, params)
    f = transport(node, request, matcher(request))
    if f is None or len(f) < 5 or f[2] != fidx:  # error reports carry 0xFF/0x8F here
        return None
    return f[4:]


def _find_device(transport: Callable, node: str) -> int | None:
    for dev in DEVICE_INDICES:
        p = _call(transport, node, dev, 0, 1)  # ROOT.GetProtocolVersion
        if p and p[0] >= 2:
            return dev
    return None


def _feature_index(transport: Callable, node: str, dev: int, feature_id: int) -> int | None:
    """ROOT.GetFeature: the feature index, 0 if not supported (or an error reply), None if silent."""
    request = build_request(dev, 0, 0, feature_id.to_bytes(2, "big"))
    f = transport(node, request, matcher(request))
    if f is None:
        return None
    return f[4] if len(f) >= 5 and f[2] == 0 else 0


def _voltage_percent(mv: int) -> int:
    if mv <= VOLTAGE_CURVE[0][0]:
        return 0
    for (v0, p0), (v1, p1) in zip(VOLTAGE_CURVE, VOLTAGE_CURVE[1:]):
        if mv <= v1:
            return round(p0 + (p1 - p0) * (mv - v0) / (v1 - v0))
    return 100


def parse_battery(feature_id: int, params: bytes) -> Battery | None:
    if len(params) < 3:
        return None
    if feature_id == UNIFIED_BATTERY:
        percent, charging = params[0], params[2] in (1, 2)
        if percent == 0 and params[1] & 0x0F:  # no state-of-charge support: use level flags
            level = next(p for bit, p in ((8, 100), (4, 50), (2, 20), (1, 5)) if params[1] & bit)
            return Battery(level, charging, approximate=True)
    elif feature_id == BATTERY_STATUS:
        percent, charging = params[0], 1 <= params[2] <= 4
    elif feature_id == BATTERY_VOLTAGE:
        mv = int.from_bytes(params[0:2], "big")
        return Battery(_voltage_percent(mv), bool(params[2] & 0x80), approximate=True)
    else:
        return None
    return Battery(percent, charging) if percent <= 100 else None


def _read(info: HidrawInfo, transport: Callable = transact) -> Battery | None:
    dev = _find_device(transport, info.node)
    if dev is None:
        return None
    maybe_battery = False
    for feature_id, fn in BATTERY_FEATURES:
        fidx = _feature_index(transport, info.node, dev, feature_id)
        if fidx != 0:
            maybe_battery = True
        if not fidx:
            continue
        p = _call(transport, info.node, dev, fidx, fn)
        if p is not None:
            return parse_battery(feature_id, p)
    if not maybe_battery:  # every lookup answered "not supported", e.g. a wired device
        raise NoBattery
    return None


def read_unit(info: HidrawInfo, transport: Callable = transact) -> str | None:
    """Unit id from the DEVICE_INFO feature (0x0003, getDeviceInfo): bytes 1-4 of the reply."""
    dev = _find_device(transport, info.node)
    fidx = _feature_index(transport, info.node, dev, 0x0003) if dev is not None else None
    p = _call(transport, info.node, dev, fidx, 0) if fidx else None
    return p[1:5].hex().upper() if p and len(p) >= 5 else None


RECEIVERS = frozenset((VID, pid) for pid in (0xC52B, 0xC548, 0xC54D, 0xC539, 0xC53A))


def is_receiver(info: HidrawInfo) -> bool:
    # The bound driver also recognises receiver models that are not in the list yet.
    return info.driver == "logitech-djreceiver" or (info.vid, info.pid) in RECEIVERS


DRIVER = Driver(
    id="hidpp",
    tier=Tier.DOCUMENTED,
    experimental=False,
    usb_ids=tuple(sorted(RECEIVERS)),
    matches=lambda info: info.vid == VID and LONG in info.report_ids,
    read=_read,
    unit=read_unit,
)
