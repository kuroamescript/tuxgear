"""One scan: kernel batteries first, then per-device drivers for everything the kernel does not cover."""
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

from tuxgear.drivers import DRIVERS, Driver, NoBattery
from tuxgear.hidraw import HidrawInfo, list_hidraw, transact
from tuxgear.kernel import read_kernel_batteries
from tuxgear.model import Battery, Reading, Tier

LOGITECH_VID = 0x046D
CALL_CAP = 0.25  # seconds per transport call, so one silent request cannot eat the whole budget
GRACE = 0.05  # lets a driver that gave up exactly at the deadline still report
RETRY_DELAY = 1.0  # udev grants access a moment after a node appears: a device being plugged in gets one more try
FRESH = 10.0  # seconds; udev sets access right after a node appears, so an older node gets no second try


def _budgeted(transport, deadline: float):
    """Same signature as transact; caps each call and refuses calls once the deadline passed."""
    def call(node, request, match, timeout=CALL_CAP):
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        return transport(node, request, match, timeout=min(timeout, CALL_CAP, left))
    return call


def _read(driver: Driver, info: HidrawInfo, transport) -> tuple[str, Battery | None, str | None]:
    try:
        battery = driver.read(info, transport)
    except NoBattery:
        return "no_battery", None, None
    except PermissionError:
        return "no_permission", None, None
    except Exception:  # device unplugged mid-read (OSError) or a malformed reply: only this device fails
        logging.getLogger(__name__).debug("driver read failed", exc_info=True)
        return "no_response", None, None
    if not battery:
        return "no_response", None, None
    unit_id = None
    if driver.unit:
        try:
            unit_id = driver.unit(info, transport)  # same budgeted transport: cannot outlast the scan
        except Exception:
            logging.getLogger(__name__).debug("unit read failed", exc_info=True)
    return "ok", battery, unit_id


def _read_all(jobs: list, transport, timeout: float) -> list[tuple[str, Battery | None, str | None]]:
    """Reads all jobs at once within one deadline; a driver that has not finished by then counts as no response."""
    deadline = time.monotonic() + timeout
    limited = _budgeted(transport, deadline)
    pool = ThreadPoolExecutor(max_workers=len(jobs))
    futures = [pool.submit(_read, d, info, limited) for d, info in jobs]
    wait(futures, timeout=max(0.0, deadline - time.monotonic()) + GRACE)
    pool.shutdown(wait=False, cancel_futures=True)  # never wait for a hung driver
    return [fut.result() if fut.done() and not fut.cancelled() else ("no_response", None, None) for fut in futures]


def _covered(info: HidrawInfo, kernel_paths: list[str]) -> bool:
    # A receiver is covered when the kernel battery lives in one of its child HID devices.
    return any(p == info.hid_path or p.startswith(info.hid_path + "/") for p in kernel_paths)


def _just_added(node: str) -> bool:
    """Created or given access moments ago (the node's ctime): a device still being plugged in."""
    try:
        return time.time() - os.stat(node).st_ctime < FRESH
    except OSError:
        return False


def _in_udev_scope(info: HidrawInfo, prefixes: tuple[str, ...] = ("0003:046D:", "0005:046D:")) -> bool:
    # The shipped udev rule covers Logitech USB devices (by USB parent, so a receiver's paired-device nodes too)
    # and Logitech Bluetooth HID devices.
    return any(part.startswith(prefixes) for part in info.hid_path.upper().split("/"))


def scan(*, experimental: bool = False, sysfs: Path = Path("/sys"), transport=transact,
         drivers: tuple[Driver, ...] = DRIVERS, timeout: float = 1.0, hc=None) -> list[Reading]:
    infos = list_hidraw(sysfs)
    by_path = {}
    for info in infos:
        by_path.setdefault(info.hid_path, info)

    readings, kernel_paths = [], []
    for kb in read_kernel_batteries(sysfs):
        info = by_path.get(kb.hid_path)
        vid, pid = (info.vid, info.pid) if info else (LOGITECH_VID, 0)
        name = kb.name or (info.name if info else "Logitech device")
        valid = kb.percent is not None and 0 <= kb.percent <= 100
        readings.append(Reading(name, vid, pid, Tier.DOCUMENTED, "kernel",
                                "ok" if valid else "no_response",
                                Battery(kb.percent, kb.charging, kb.approximate) if valid else None,
                                kb.serial))
        kernel_paths.append(kb.hid_path)  # covered even when offline or unreadable

    for h in hc.scan(infos) if hc else ():  # a kernel reading of the same USB id wins
        if not any((r.vid, r.pid) == (h.vid, h.pid) for r in readings):
            readings.append(Reading(h.name, h.vid, h.pid, Tier.DOCUMENTED, "headsetcontrol", h.status, h.battery))

    # hid-logitech-dj gives each paired device its own child node; query those, not the receiver.
    parents = {p for p in by_path for q in by_path if q.startswith(p + "/")}

    jobs = []
    for info in by_path.values():  # one entry per HID device, even with several hidraw nodes
        if info.hid_path in parents or _covered(info, kernel_paths) or (hc and hc.owns(info)):
            continue
        matching = [d for d in drivers if d.matches(info)]
        usable = [d for d in matching if experimental or not d.experimental]
        if usable:
            jobs.append((usable[0], info))
        elif matching:
            readings.append(Reading(info.name, info.vid, info.pid, matching[0].tier,
                                    matching[0].id, "disabled", None))

    if jobs:
        results = _read_all(jobs, transport, timeout)
        retry = [i for i, ((d, info), (status, _, _)) in enumerate(zip(jobs, results))
                 if status == "no_permission" and _in_udev_scope(info) and _just_added(info.node)]
        if retry:  # one more round at most, so a scan takes at most 2 * timeout + RETRY_DELAY
            time.sleep(RETRY_DELAY)
            for i, result in zip(retry, _read_all([jobs[i] for i in retry], transport, timeout)):
                results[i] = result
        for (d, info), (status, battery, unit_id) in zip(jobs, results):
            if status == "no_battery" or (status == "no_permission" and not _in_udev_scope(info)):
                continue  # nothing to show, or a node the shipped udev rule cannot open anyway
            readings.append(Reading(info.name, info.vid, info.pid, d.tier, d.id, status, battery, unit_id))

    unique, by_unit = [], {}
    for r in readings:  # kernel readings come first; of one unit the first "ok" wins, else the first
        first = by_unit.get(r.unit_id) if r.unit_id is not None else None
        if first is None:
            unique.append(r)
            if r.unit_id is not None:
                by_unit[r.unit_id] = r
        elif first.status != "ok" and r.status == "ok":
            unique[unique.index(first)] = by_unit[r.unit_id] = r
    return sorted(unique, key=lambda r: r.name)
