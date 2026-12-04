"""A50 X headset settings: lighting brightness, sidetone and microphone noise gate, written to the base station.

Protocol facts (frame `02 0c LEN 00 CMD HANDLE payload`, LEN = 3 + payload length, no checksum,
acknowledgement `02 0c 03 00 CMD HANDLE`) come from the A50 Gen 5 notes in HeadsetControl
(Sapd/HeadsetControl, GPL-3) and from measurements on the A50 X base; no code was copied.
The noise gate levels (Off 0, Night 1, Home 2, Tournament 4) are documented only for the A50 Gen 5
(HeadsetControl, HeadsetControlA50Gui). The A50 X base acknowledges `0x14` with handle 0x1C, but it
acknowledges any value, so the ack does not prove the level; the undocumented 3 is never sent.
The base keeps these values itself, so they are written only on request. HeadsetLink.send refuses
any (command, value) outside WRITE_ALLOWED before anything is sent.
"""
from dataclasses import dataclass
from pathlib import Path

from tuxgear.drivers.astro_a50x import matches
from tuxgear.hidraw import list_hidraw, transact

BRIGHTNESS, SIDETONE, NOISE_GATE = 0x0F, 0x09, 0x14
NOISE_GATE_LEVELS = (0, 1, 2, 4)  # Off, Night, Home, Tournament
WRITE_ALLOWED = {BRIGHTNESS: range(0, 101), SIDETONE: range(0, 7), NOISE_GATE: NOISE_GATE_LEVELS}
SIDETONE_LEVELS = tuple(range(7))
BRIGHTNESS_LEVELS = (0, 25, 50, 75, 100)
_HANDLE = 0x1C


class NoAck(Exception):
    """The base did not acknowledge the command."""


class CommandRefused(Exception):
    """The command or value is outside the allow list; nothing was sent."""


@dataclass(frozen=True)
class HeadsetRef:
    name: str
    node: str  # hidraw node; "headsetcontrol:046d:0a66" for a HeadsetControl headset
    key: str = "046d:0b0b"  # profiles.json "headsets" key, "vid:pid"
    settings: tuple[str, ...] = ("sidetone", "noise_gate", "brightness")
    brightness_levels: tuple[int, ...] = BRIGHTNESS_LEVELS
    via: str = "hidraw"  # or "headsetcontrol"


def find_headsets(sysfs: Path = Path("/sys")) -> list[HeadsetRef]:
    return [HeadsetRef(i.name, i.node) for i in list_hidraw(sysfs) if matches(i)]


class HeadsetLink:
    def __init__(self, ref: HeadsetRef, transport=transact):
        self.ref, self._transport = ref, transport

    def send(self, cmd: int, value: int) -> None:
        if (type(cmd) is not int or cmd not in WRITE_ALLOWED
                or type(value) is not int or value not in WRITE_ALLOWED[cmd]):
            raise CommandRefused(f"headset command {cmd!r} value {value!r} is not allowed")
        payload = bytes([0x01, 0xFF, value]) if cmd == SIDETONE else bytes([value])
        request = bytes([0x02, 0x0C, 3 + len(payload), 0x00, cmd, _HANDLE]) + payload

        def is_ack(f: bytes) -> bool:  # the base also pushes battery and volume frames
            return len(f) >= 6 and f[:3] == b"\x02\x0c\x03" and f[4] == cmd

        if self._transport(self.ref.node, request.ljust(64, b"\0"), is_ack) is None:
            raise NoAck(f"no acknowledgement from {self.ref.node}")


def set_brightness(link: HeadsetLink, v: int) -> None:
    link.send(BRIGHTNESS, v)


def set_sidetone(link: HeadsetLink, v: int) -> None:
    link.send(SIDETONE, v)


def set_noise_gate(link: HeadsetLink, v: int) -> None:
    link.send(NOISE_GATE, v)
