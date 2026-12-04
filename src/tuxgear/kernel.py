"""Battery levels exported by the kernel's hidpp driver (power_supply class)."""
import os
from dataclasses import dataclass
from pathlib import Path

# Level-only devices expose capacity_level instead of capacity: approximate percent per level.
LEVEL_PERCENT = {"Full": 100, "High": 80, "Normal": 50, "Low": 20, "Critical": 5}


@dataclass(frozen=True)
class KernelBattery:
    name: str | None  # None: no model_name, the caller picks a name
    percent: int | None  # None: offline or unreadable; the entry still covers its device
    charging: bool | None
    hid_path: str
    approximate: bool = False
    serial: str | None = None  # 8 upper-case hex digits


def _attr(entry: Path, name: str) -> str | None:
    try:
        return (entry / name).read_text().strip()
    except OSError:
        return None


def _percent(entry: Path) -> tuple[int | None, bool]:
    if _attr(entry, "online") == "0":  # out of range or off: capacity is the last stale value
        return None, False
    try:
        return int(_attr(entry, "capacity") or ""), False
    except ValueError:
        pass
    level = LEVEL_PERCENT.get(_attr(entry, "capacity_level") or "")
    return level, level is not None


def _serial(entry: Path) -> str | None:
    raw = (_attr(entry, "serial_number") or "").replace("-", "")
    return raw.upper() if len(raw) == 8 and all(c in "0123456789abcdefABCDEF" for c in raw) else None


def read_kernel_batteries(sysfs: Path = Path("/sys")) -> list[KernelBattery]:
    result = []
    for entry in sorted((sysfs / "class/power_supply").glob("hidpp_battery_*")):
        percent, approximate = _percent(entry)
        status = _attr(entry, "status")
        result.append(KernelBattery(_attr(entry, "model_name") or None, percent,
                                    None if status is None else status == "Charging",
                                    os.path.realpath(entry / "device"), approximate,
                                    _serial(entry)))
    return result
