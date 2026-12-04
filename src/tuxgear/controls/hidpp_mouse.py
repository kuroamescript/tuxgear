"""HID++ 2.0 mouse settings: DPI and lift-off, report rate, onboard/host mode, analog buttons.

Protocol facts (features 0x0003 DEVICE_INFO, 0x0005 DEVICE_NAME, 0x2202 EXTENDED_DPI, 0x8061
REPORT_RATE, 0x8100 ONBOARD_PROFILES, 0x1B0C analog buttons, error report 0xFF) come from Logitech's
public HID++ 2.0 documentation and from behaviour observed on the device. The 0x2201 ADJUSTABLE_DPI facts
(older mice, sensor 0 only) come from libratbag's src/hidpp20.c (MIT licence). Protocol facts only: no code
was copied from libratbag or from Solaar (GPL). Every request goes through MouseLink.call, which refuses any (feature, function) pair
outside READ_ALLOWED | WRITE_ALLOWED before anything is sent.
"""
import itertools
import threading
from dataclasses import dataclass
from pathlib import Path

from tuxgear.drivers.hidpp import LONG, SHORT, VID, build_request, is_receiver, matcher
from tuxgear.hidraw import list_hidraw, transact
from tuxgear.i18n import tr
from tuxgear.profiles import Analog, Profile

RATES_HZ = (125, 250, 500, 1000, 2000, 4000, 8000)  # index = 0x8061 rate index
# shortcut: LOD 0 (low) is rejected by the PRO X2 SUPERSTRIKE (0x02) and there is no query for supported levels; upgrade when a device reports them.
LOD_CHOICES = (1, 2)
READ_ALLOWED = {(0x0000, 0), (0x0000, 1), (0x0003, 0), (0x0005, 0), (0x0005, 1), (0x2201, 0), (0x2201, 1),
                (0x2201, 2), (0x2202, 1),
                (0x2202, 2), (0x2202, 5), (0x8061, 1), (0x8061, 2), (0x8100, 0), (0x8100, 2),
                (0x8100, 4), (0x1B0C, 0), (0x1B0C, 2)}
# The report rate (0x8061 fn 3) is not here: the measured mouse acknowledges it and keeps its rate.
WRITE_ALLOWED = {(0x2201, 3), (0x2202, 6), (0x8100, 1), (0x8100, 3), (0x1B0C, 1)}
# PRO X2 SUPERSTRIKE, settings tested on the device.
VERIFIED_MICE: frozenset[str] = frozenset({"40BD"})
ERROR_NAMES = {0x02: "invalid argument", 0x03: "out of range", 0x05: "rejected by the device",
               0x08: "busy", 0x09: "unsupported"}
ADJ_DPI = 0x2201
DPI, RATE, ONBOARD, ANALOG = 0x2202, 0x8061, 0x8100, 0x1B0C
# Replies are matched by device, feature, function and SWID. Not the battery driver's 0x0A, so neither takes the
# other's replies; and the next one per request, so a reply that comes after its request timed out is not taken
# by any of the next four requests (a late root getFeature reply would store a wrong feature index).
SWIDS = range(0x0B, 0x10)
_swids, _swid_lock = itertools.cycle(SWIDS), threading.Lock()
MODE_ONBOARD, MODE_HOST = 1, 2


class HidppError(Exception):
    def __init__(self, code: int):
        self.code = code
        super().__init__(f"HID++ error 0x{code:02X}: {ERROR_NAMES.get(code, 'unknown')}")


class NoAnswer(Exception):
    pass


class CommandRefused(Exception):
    """The (feature, function) pair is outside the allow list; nothing was sent."""


class UnusableValue(ValueError):
    """A value from the mouse, or one for it, that the protocol cannot carry or TuxGear cannot use."""


class Mismatch(UnusableValue):
    """The read-back differs from the written value; value is what the device reports."""
    def __init__(self, value):
        self.value = value
        super().__init__(f"device reports {value}")


@dataclass(frozen=True)
class MouseRef:
    name: str
    unit_id: str
    model: str
    node: str
    dev: int


class MouseLink:
    def __init__(self, ref: MouseRef, transport=transact):
        self.ref, self._transport = ref, transport
        self._index = {0x0000: 0}

    def _index_of(self, feature: int) -> int:
        if feature not in self._index:
            try:
                self._index[feature] = self.call(0x0000, 0, feature.to_bytes(2, "big"))[0]
            except HidppError as e:
                if e.code == 0x08:
                    raise  # busy: the feature may well be there, ask again next time
                self._index[feature] = 0
        return self._index[feature]

    def has(self, feature: int) -> bool:
        return self._index_of(feature) != 0

    def call(self, feature: int, fn: int, params: bytes = b"") -> bytes:
        if (feature, fn) not in READ_ALLOWED | WRITE_ALLOWED:
            raise CommandRefused(f"HID++ request 0x{feature:04X} fn {fn} is not allowed")
        fidx = self._index_of(feature)
        if feature and not fidx:
            raise HidppError(0x09)
        with _swid_lock:
            swid = next(_swids)
        request = build_request(self.ref.dev, fidx, fn, params, swid)
        f = self._transport(self.ref.node, request, matcher(request))
        if f is None:
            raise NoAnswer(f"no answer from {self.ref.node} device {self.ref.dev}")
        if f[0] == SHORT and f[2] == 0x8F:  # HID++ 1.0 error: the receiver answers for a mouse that is off
            raise NoAnswer(f"receiver error 0x{f[5] if len(f) > 5 else 0:02X} for device {self.ref.dev}")
        if f[0] == LONG and f[2] == 0xFF:
            raise HidppError(f[5] if len(f) > 5 else 0)
        if len(f) < 20:
            raise NoAnswer(f"truncated reply from {self.ref.node}")
        return f[4:]


def parse_dpi_list(data: bytes) -> list[int]:
    words = [int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data) - 1, 2)]
    result: list[int] = []
    for i, w in enumerate(words):
        if w == 0:
            break
        if w >> 13 == 0b111:  # step marker: range from the previous value up to the next word
            if not result or i + 1 >= len(words) or not w & 0x1FFF:
                raise UnusableValue(f"malformed DPI list at word {i}")
            result.extend(range(result[-1] + (w & 0x1FFF), words[i + 1], w & 0x1FFF))
        else:
            result.append(w)
    return result


def rate_list(flags: int) -> list[int]:
    return [hz for i, hz in enumerate(RATES_HZ) if flags >> i & 1]


def dpi_choices(link: MouseLink) -> list[int]:
    if not link.has(DPI):  # 0x2201 fn 1: sensor | dpi words, one reply is enough for the old mice
        return parse_dpi_list(link.call(ADJ_DPI, 1, b"\0")[1:])
    data = b""
    for page in range(32):  # shortcut: hard page cap, real lists fit in a few pages
        data += link.call(DPI, 2, bytes([0, 0, page]))[3:]
        if data.endswith(b"\0\0"):
            break
    return parse_dpi_list(data)


def read_dpi(link: MouseLink) -> tuple[int, int, int]:
    if not link.has(DPI):  # 0x2201 fn 2: sensor | dpi | default dpi; it has no lift-off
        dpi = int.from_bytes(link.call(ADJ_DPI, 2, b"\0")[1:3], "big")
        return dpi, dpi, 0
    r = link.call(DPI, 5, b"\0")
    x = int.from_bytes(r[1:3], "big") or int.from_bytes(r[3:5], "big")
    y = int.from_bytes(r[5:7], "big") or int.from_bytes(r[7:9], "big")
    return x, y, r[9]


def default_dpi(link: MouseLink) -> int:
    if not link.has(DPI):
        return int.from_bytes(link.call(ADJ_DPI, 2, b"\0")[3:5], "big")
    return int.from_bytes(link.call(DPI, 5, b"\0")[3:5], "big")


def lod_supported(link: MouseLink) -> bool:
    return link.has(DPI) and bool(link.call(DPI, 1, b"\0")[2] & 0x02)


def write_dpi(link: MouseLink, dpi: int, lod: int) -> None:
    """Without LOD support the LOD byte is sent as 0 and not compared; Mismatch then reports LOD None.
    A level outside LOD_CHOICES is sent only when the mouse already reports it."""
    if not link.has(DPI):  # lod is ignored: the mouse has no lift-off
        link.call(ADJ_DPI, 3, b"\0" + dpi.to_bytes(2, "big"))
        x, y, _ = read_dpi(link)
        if (x, y) != (dpi, dpi):
            raise Mismatch((x, y, None))
        return
    has_lod = lod_supported(link)
    if has_lod and lod not in LOD_CHOICES and lod != read_dpi(link)[2]:
        raise UnusableValue(f"lift-off level {lod} is not one of {LOD_CHOICES}")
    v = dpi.to_bytes(2, "big")
    link.call(DPI, 6, b"\0" + v + v + bytes([lod if has_lod else 0]))
    x, y, got_lod = read_dpi(link)
    if (x, y) != (dpi, dpi) or (has_lod and got_lod != lod):
        raise Mismatch((x, y, got_lod if has_lod else None))


def rate_choices(link: MouseLink) -> list[int]:
    return rate_list(int.from_bytes(link.call(RATE, 1)[:2], "big"))


def read_rate(link: MouseLink) -> int:
    i = link.call(RATE, 2)[0]
    if i >= len(RATES_HZ):
        raise UnusableValue(f"unknown report rate index {i}")
    return RATES_HZ[i]


def analog_caps(link: MouseLink) -> tuple[int, int, int, int]:
    r = link.call(ANALOG, 0)
    return min(r[1], 2), r[2] >> 2 or 10, r[3] >> 2 or 5, r[4] >> 2 or 5


def _analog(r: bytes) -> Analog:
    return Analog(r[1] >> 2, r[2] >> 2, r[3] >> 2)


def read_analog(link: MouseLink, button: int) -> Analog:
    return _analog(link.call(ANALOG, 2, bytes([button])))


def write_analog(link: MouseLink, button: int, value: Analog) -> None:
    flag = link.call(ANALOG, 2, bytes([button]))[2] & 1  # firmware-managed bit, must survive the write
    link.call(ANALOG, 1, bytes([button, value.actuation << 2, value.rapid_trigger << 2 | flag,
                                value.haptics << 2]))
    if (got := read_analog(link, button)) != value:
        raise Mismatch(got)


def _mode(link: MouseLink) -> int:
    return link.call(ONBOARD, 2)[0]


def onboard(link: MouseLink) -> bool:
    return _mode(link) == MODE_ONBOARD


def set_host(link: MouseLink) -> None:
    link.call(ONBOARD, 1, bytes([MODE_HOST]))
    if (got := _mode(link)) != MODE_HOST:
        raise Mismatch(got)


def restore_mouse_profile(link: MouseLink, snapshot: tuple[Analog, ...] | None) -> None:
    """Write the snapshot analog values, then return to onboard mode and profile 1.
    A mouse without 0x8100 gets its default DPI instead.

    A snapshot value the device rejects is skipped. Mode and profile are always restored first;
    then a mode/profile read-back mismatch, or else the first analog read-back mismatch, is raised.
    """
    analog_mismatch = None
    for button, value in enumerate(snapshot or ()):
        try:
            write_analog(link, button, value)
        except Mismatch as e:
            analog_mismatch = analog_mismatch or e
        except (HidppError, ValueError):
            pass  # rejected or not encodable: the onboard profile below is what matters
    if link.has(ONBOARD):
        link.call(ONBOARD, 1, bytes([MODE_ONBOARD]))
        link.call(ONBOARD, 3, b"\x00\x01")
        got = (_mode(link), int.from_bytes(link.call(ONBOARD, 4)[:2], "big"))
        if got != (MODE_ONBOARD, 1):
            raise Mismatch(got)
    elif dpi := default_dpi(link):  # no onboard memory: the mouse's own setting is its default DPI (0: unknown, keep)
        write_dpi(link, dpi, read_dpi(link)[2])
    if analog_mismatch:
        raise analog_mismatch


def lod_name(lod: int) -> str:
    return (tr("low"), tr("medium"), tr("high"))[lod] if 0 <= lod < 3 else str(lod)


def dpi_text(v: tuple[int, int, int | None]) -> str:
    x = v[0] if v[0] == v[1] else f"{v[0]}x{v[1]}"
    return f"{x} DPI" if v[2] is None else tr("{x} DPI, lift-off height {lod}").format(x=x, lod=lod_name(v[2]))


def analog_text(v: Analog) -> str:
    return tr("actuation {a}, rapid trigger {r}, haptics {h}").format(a=v.actuation, r=v.rapid_trigger, h=v.haptics)


def _mode_text(mode: int) -> str:
    return tr("onboard mode") if mode == MODE_ONBOARD else tr("host mode") if mode == MODE_HOST else str(mode)


def value_text(v) -> str:
    """A Mismatch value in words: analog values, or the (mode, onboard profile) restore_mouse_profile reads."""
    if isinstance(v, Analog):
        return analog_text(v)
    if isinstance(v, tuple) and len(v) == 2:
        return tr("{mode}, onboard profile {n}").format(mode=_mode_text(v[0]), n=v[1])
    return str(v)


def dpi_setting(lift_off: bool) -> str:
    """The name of the DPI write in a problem line; a mouse with only 0x2201 has no lift-off height."""
    return tr("DPI and lift-off height") if lift_off else tr("DPI")


def attempt(problems: list[str], setting: str, write, show) -> bool:
    """Run one write; on failure add a problem line. NoAnswer propagates (the mouse is gone)."""
    try:
        write()
        return True
    except Mismatch as e:
        problems.append(tr("{setting}: the mouse reports {value}.").format(setting=setting, value=show(e.value)))
    except HidppError as e:
        problems.append(tr("{setting}: the mouse refused the value (HID++ error 0x{code:02X}).")
                        .format(setting=setting, code=e.code))
    except (ValueError, OverflowError):  # the profile holds a value that does not fit the protocol
        problems.append(tr("{setting}: the mouse does not support this value.").format(setting=setting))
    return False


def apply_profile(link: MouseLink, p: Profile) -> list[str]:
    problems: list[str] = []
    dpi = p.dpi_stages[p.active_stage]
    try:
        # a mouse without onboard profiles has no mode to leave: its settings are written directly
        if link.has(ONBOARD) and not attempt(problems, tr("Host mode"), lambda: set_host(link), _mode_text):
            return problems  # onboard mode rejects every other write
        attempt(problems, dpi_setting(link.has(DPI)), lambda: write_dpi(link, dpi, p.lod),
                lambda v: dpi_text(v))
        # The report rate is not written: the measured mouse acknowledges 0x8061 fn 3 but keeps its rate.
        try:
            buttons = analog_caps(link)[0] if link.has(ANALOG) else 0
        except HidppError as e:
            buttons = 0
            problems.append(tr("{setting}: the mouse could not be read (HID++ error 0x{code:02X}).")
                            .format(setting=tr("Buttons"), code=e.code))
        for i, (value, setting) in enumerate(zip(p.analog[:buttons], (tr("Left button"), tr("Right button")))):
            attempt(problems, setting, lambda: write_analog(link, i, value), analog_text)
    except NoAnswer:
        problems.append(tr("The mouse did not answer."))
    except OSError as e:  # node gone or not accessible (unplugged mid-apply, no permission)
        problems.append(tr("The mouse is not reachable ({error}).").format(error=e))
    return problems


def _unit(info: bytes) -> tuple[str, str]:
    """Unit id and model id from a DEVICE_INFO (0x0003 fn 0) reply."""
    return info[1:5].hex().upper(), info[7:9].hex().upper()


def check_unit(link: MouseLink) -> None:
    """Raise NoAnswer when another device answers at the mouse's node and slot (it took over the number)."""
    if _unit(link.call(0x0003, 0)) != (link.ref.unit_id, link.ref.model):
        raise NoAnswer(f"another device answers at {link.ref.node} device {link.ref.dev}")


def _probe(transport, node: str, dev: int) -> MouseRef | None:
    link = MouseLink(MouseRef("", "", "", node, dev), transport)
    try:
        if link.call(0x0000, 1)[0] < 2 or not (link.has(DPI) or link.has(ADJ_DPI)):
            return None
        unit_id, model = _unit(link.call(0x0003, 0))
        name = ""
        if link.has(0x0005):
            length = link.call(0x0005, 0)[0]
            raw = b""
            while len(raw) < length:
                raw += link.call(0x0005, 1, bytes([len(raw)]))
            name = raw[:length].decode("ascii", "replace").strip("\0 ")
    except (NoAnswer, HidppError):
        return None
    return MouseRef(name or f"Logitech {model}", unit_id, model, node, dev)


def find_mice(sysfs: Path = Path("/sys"), transport=transact, skip=lambda info: False) -> list[MouseRef]:
    """Mice with HID++ DPI support. A slot that fails (broken pipe, I/O error) is skipped, a node that is gone
    too; PermissionError is raised only when no node could be used at all."""
    # Receiver slots first: connect events arrive on the receiver node, and a paired mouse's own
    # hid-logitech-dj node can refuse writes (EPIPE) while the slot still answers.
    infos = sorted((i for i in list_hidraw(sysfs) if i.vid == VID and LONG in i.report_ids and not skip(i)),
                   key=lambda i: not is_receiver(i))
    mice: dict[tuple[str, str], MouseRef] = {}
    denied, usable = None, False
    for info in infos:
        for dev in range(1, 7) if is_receiver(info) else (0xFF,):
            try:
                ref = _probe(transport, info.node, dev)
            except PermissionError as e:
                denied = e
                break  # the node does not open: neither would its other slots
            except FileNotFoundError:
                break  # the node is gone
            except OSError:
                usable = True  # the node opened but this slot failed; the other slots are still worth probing
                continue
            usable = True
            if ref is not None:  # the same mouse through its own node: keep the receiver slot
                mice.setdefault((ref.unit_id, ref.model), ref)
    if denied is not None and not usable:
        raise denied
    return list(mice.values())
