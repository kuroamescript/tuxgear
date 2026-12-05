import logging
import os
import select
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_FRAME_MAX = 64
log = logging.getLogger(__name__)
_busy: dict[str, threading.Lock] = {}  # node -> held while one request of this process waits for its reply


@dataclass(frozen=True)
class HidrawInfo:
    node: str
    vid: int
    pid: int
    name: str
    usage_page: int | None
    report_ids: frozenset[int]
    interface: int | None
    hid_path: str
    driver: str = ""  # kernel driver bound to the HID device, e.g. "logitech-djreceiver"


def parse_descriptor(data: bytes) -> tuple[int | None, frozenset[int]]:
    """Return the first Usage Page and all Report IDs of a HID report descriptor."""
    usage_page: int | None = None
    report_ids: set[int] = set()
    i = 0
    while i < len(data):
        prefix = data[i]
        if prefix == 0xFE:  # long item: skip header + payload
            i += 3 + (data[i + 1] if i + 1 < len(data) else 0)
            continue
        size = (0, 1, 2, 4)[prefix & 3]
        value = int.from_bytes(data[i + 1 : i + 1 + size], "little")
        tag = prefix & 0xFC
        if tag == 0x04 and usage_page is None:
            usage_page = value
        elif tag == 0x84:
            report_ids.add(value)
        i += 1 + size
    return usage_page, frozenset(report_ids)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None


def list_hidraw(sysfs: Path = Path("/sys")) -> list[HidrawInfo]:
    result = []
    for entry in sorted((sysfs / "class/hidraw").glob("hidraw*")):
        hid_dir = Path(os.path.realpath(entry / "device"))
        uevent = _read_text(hid_dir / "uevent")
        if uevent is None:
            continue
        props = dict(line.split("=", 1) for line in uevent.splitlines() if "=" in line)
        try:
            _, vid, pid = props["HID_ID"].split(":")
            vid_i, pid_i = int(vid, 16), int(pid, 16)
        except (KeyError, ValueError):
            continue
        try:
            desc = (hid_dir / "report_descriptor").read_bytes()
        except OSError:
            desc = b""
        usage_page, report_ids = parse_descriptor(desc)
        iface = _read_text(hid_dir.parent / "bInterfaceNumber")
        try:
            interface = int(iface, 16) if iface else None
        except ValueError:
            interface = None
        result.append(
            HidrawInfo(
                node=f"/dev/{entry.name}",
                vid=vid_i,
                pid=pid_i,
                name=props.get("HID_NAME", ""),
                usage_page=usage_page,
                report_ids=report_ids,
                interface=interface,
                hid_path=str(hid_dir),
                driver=props.get("DRIVER", ""),
            )
        )
    return result


def transact(
    node: str,
    request: bytes,
    match: Callable[[bytes], bool],
    timeout: float = 1.0,
) -> bytes | None:
    """Write request, then return the first frame accepted by match, or None on timeout or a refused write.

    Every open fd of a node sees every frame, so this process sends one request per node path at a time: two
    callers on the same path never take each other's replies. Other paths to the same device (a receiver and a
    paired device's own node) and other processes are not covered. Waiting for the path counts as its own
    timeout; a caller that waits too long gives up without sending.
    """
    lock = _busy.setdefault(node, threading.Lock())  # setdefault is atomic: one lock per node, any thread
    if not lock.acquire(timeout=max(timeout, 0)):
        return None
    try:
        fd = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        try:
            try:
                os.write(fd, request)
            except BrokenPipeError:
                # A Logitech receiver now and then refuses a report (USB stall) and takes the next one
                log.warning("%s refused a request (broken pipe), treated as no answer", node)
                return None
            deadline = time.monotonic() + timeout
            while (left := deadline - time.monotonic()) > 0:
                if not select.select([fd], [], [], left)[0]:
                    break
                frame = os.read(fd, _FRAME_MAX)
                if not frame:  # device gone
                    break
                if match(frame):
                    return frame
            return None
        finally:
            os.close(fd)
    finally:
        lock.release()
