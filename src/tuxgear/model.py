from dataclasses import asdict, dataclass
from enum import Enum


class Tier(str, Enum):
    VERIFIED = "verified"
    DOCUMENTED = "documented"
    REPORTED = "reported"


@dataclass(frozen=True)
class Battery:
    percent: int
    charging: bool | None
    approximate: bool = False


@dataclass(frozen=True)
class Reading:
    name: str
    vid: int
    pid: int
    tier: Tier
    source: str  # "kernel" or a driver id
    status: str  # "ok" | "charging" | "no_response" | "no_permission" | "disabled" | "no_battery"
    battery: Battery | None
    unit_id: str | None = None  # internal serial number, never exported: it is personal data

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "vid": f"{self.vid:04x}",
            "pid": f"{self.pid:04x}",
            "tier": self.tier.value,
            "source": self.source,
            "status": self.status,
            "battery": asdict(self.battery) if self.battery else None,
        }
