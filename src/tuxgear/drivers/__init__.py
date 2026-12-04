"""Driver registry. Vendor drivers come first; the generic HID++ driver goes last."""
from collections.abc import Callable
from dataclasses import dataclass

from tuxgear.hidraw import HidrawInfo
from tuxgear.model import Battery, Tier


class NoBattery(Exception):
    """The device answered but has no battery feature; core shows no reading for it."""


@dataclass(frozen=True)
class Driver:
    id: str
    tier: Tier
    experimental: bool
    usb_ids: tuple[tuple[int, int], ...]
    matches: Callable[[HidrawInfo], bool]
    # read(info, transport=transact) -> Battery | None; may raise NoBattery
    read: Callable[..., Battery | None]
    # unit(info, transport) -> internal serial number or None; lets core merge one device seen two ways
    unit: Callable[[HidrawInfo, Callable], str | None] | None = None


from tuxgear.drivers import astro_a50x, hidpp  # noqa: E402  (needs Driver defined first)

DRIVERS: tuple[Driver, ...] = (astro_a50x.DRIVER, hidpp.DRIVER)
