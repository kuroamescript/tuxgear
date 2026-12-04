"""Logitech headsets through the optional HeadsetControl program (reading and two settings).

Protocol facts come from HeadsetControl 4.3.0's JSON output (`headsetcontrol --test-device -o json`) and its
README and source; no code is copied. TuxGear starts the program with an argument list, never through a shell,
and only parses its JSON.
"""
import json
import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass, replace
from pathlib import Path

from tuxgear.core import _in_udev_scope
from tuxgear.drivers.hidpp import is_receiver
from tuxgear.hidraw import HidrawInfo
from tuxgear.model import Battery

TIMEOUT = 5.0
CAP_SIDETONE, CAP_LIGHTS, CAP_BATTERY = "CAP_SIDETONE", "CAP_LIGHTS", "CAP_BATTERY_STATUS"
LOCK = threading.Lock()  # held by every call: a scan's read and a click's write never overlap
LOGITECH_VID, A50X = 0x046D, (0x046D, 0x0B0B)  # the A50 X has its own driver
_FLAG_CAP = {"-s": CAP_SIDETONE, "-l": CAP_LIGHTS}
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HcHeadset:
    name: str
    vid: int
    pid: int
    caps: frozenset[str]  # only CAP_SIDETONE / CAP_LIGHTS are kept
    status: str  # "ok" | "charging" | "no_battery" | "no_response"
    battery: Battery | None


class NotConfirmed(Exception):
    """HeadsetControl did not report success for a write."""


def program() -> str | None:
    return shutil.which("headsetcontrol")


def run(args: list[str], timeout: float = TIMEOUT) -> str | None:
    """stdout of one call, also on exit code 1 (no device); None when the program is missing, times out or fails."""
    prog = program()
    if prog is None:
        return None
    try:
        with LOCK:
            done = subprocess.run([prog, *args], capture_output=True, text=True, errors="replace", timeout=timeout,
                                  stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        log.debug("headsetcontrol call failed", exc_info=True)
        return None
    return done.stdout


def _load(text: str | None) -> dict | None:
    try:
        data = json.loads(text or "")
    except ValueError:
        log.debug("headsetcontrol answered no JSON: %.80r", text)
        return None
    return data if isinstance(data, dict) else None


def _modern(text: str | None) -> dict | None:
    """The answer of a HeadsetControl that states an API version and is 4.x or newer; others are not understood."""
    data = _load(text)
    major = str(data.get("version", "")).split(".")[0] if data else ""
    return data if data is not None and "api_version" in data and major.isdigit() and int(major) >= 4 else None


def _hex(value) -> int | None:
    try:
        return int(str(value), 16)
    except ValueError:
        return None


def parse_status(text: str, vid: int, pid: int) -> HcHeadset | None:
    data = _modern(text)
    devices = data.get("devices") if data else None
    if not isinstance(devices, list):
        return None
    for dev in devices:
        if not isinstance(dev, dict) or (_hex(dev.get("id_vendor")), _hex(dev.get("id_product"))) != (vid, pid):
            continue
        raw = dev.get("capabilities")
        raw = raw if isinstance(raw, list) else []
        caps = frozenset(c for c in raw if c in (CAP_SIDETONE, CAP_LIGHTS))
        bat = dev.get("battery") if isinstance(dev.get("battery"), dict) else {}
        level = bat.get("level")
        state = bat.get("status")
        status, battery = "no_response", None
        if CAP_BATTERY not in raw:
            status = "no_battery"
        elif dev.get("status") == "success" and state in ("BATTERY_AVAILABLE", "BATTERY_CHARGING"):
            charging = state == "BATTERY_CHARGING"
            if isinstance(level, int) and 0 <= level <= 100:
                status, battery = "ok", Battery(level, charging)
            elif charging:
                status = "charging"  # level not reported
        return HcHeadset(str(dev.get("device") or "Headset"), vid, pid, caps, status, battery)
    return None


def parse_action(text: str, cap: str) -> bool:
    data = _modern(text)
    actions = data.get("actions") if data else None
    return isinstance(actions, list) and any(
        isinstance(a, dict) and a.get("capability") == cap and a.get("status") == "success" for a in actions)


def write(vid: int, pid: int, flag: str, value: int, run=run) -> None:
    """Sets sidetone ("-s") or lights ("-l"); raises NotConfirmed unless HeadsetControl reports success."""
    text = run(["-d", f"{vid:04x}:{pid:04x}", flag, str(value), "-o", "json"])
    if text is None or not parse_action(text, _FLAG_CAP[flag]):
        raise NotConfirmed(flag)


def version_line(run=run, find_program=program) -> str:
    if find_program() is None:
        return "not installed"
    data = _modern(run(["--test-device", "-o", "json"]))  # the mock device touches no hardware
    if data and "version" in data:
        return str(data["version"])
    words = (run(["--version"]) or "").split()  # "HeadsetControl 4.0.0"
    return f"{words[-1] if words else 'unknown'} (too old)"


class HcSource:
    def __init__(self, run=run, find_program=program) -> None:
        self._run, self._find = run, find_program
        self._unsupported: set[tuple[int, int]] = set()
        self._known: dict[tuple[int, int], HcHeadset] = {}  # replaced as a whole, read from other threads

    def known(self) -> list[HcHeadset]:
        return list(self._known.values())

    def owns(self, info: HidrawInfo) -> bool:
        return (info.vid, info.pid) in self._known

    @staticmethod
    def _candidates(infos: list[HidrawInfo]) -> list[tuple[int, int]]:
        paths = {i.hid_path for i in infos}
        return sorted({(i.vid, i.pid) for i in infos
                       if i.vid == LOGITECH_VID and (i.vid, i.pid) != A50X and not is_receiver(i)
                       and _in_udev_scope(i, ("0003:046D:",))  # a Logitech USB device
                       and str(Path(i.hid_path).parent) not in paths})  # not a receiver's paired-device node

    def scan(self, infos: list[HidrawInfo]) -> list[HcHeadset]:
        if self._find() is None:
            self._known = {}
            return []
        known = {}
        for key in self._candidates(infos):
            if key in self._unsupported:
                continue
            text = self._run(["-d", f"{key[0]:04x}:{key[1]:04x}", "-o", "json"])
            headset = parse_status(text, *key) if text is not None else None
            data = _load(text) if text is not None else None
            if headset:
                known[key] = headset
            elif data is not None and (_modern(text) is None or data.get("device_count") == 0):
                self._unsupported.add(key)  # an old HeadsetControl or no such headset: not asked again this session
            elif key in self._known:
                known[key] = replace(self._known[key], status="no_response", battery=None)
        self._known = known
        return list(known.values())


HC = HcSource()
