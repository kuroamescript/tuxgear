"""Read-only dump of Logitech HID devices for support requests. Opens only sysfs files, never /dev nodes."""
from pathlib import Path

from tuxgear.hidraw import HidrawInfo

LOGITECH_VID = 0x046D
HINT = "Paste this output into a GitHub issue to get your device supported."


def _descriptor_hex(info: HidrawInfo) -> str:
    try:
        return (Path(info.hid_path) / "report_descriptor").read_bytes().hex(" ")
    except OSError:
        return "(unreadable)"


def probe_text(infos: list[HidrawInfo], headsetcontrol: str = "") -> str:
    blocks = []
    for i in infos:
        if i.vid != LOGITECH_VID:
            continue
        page = f"0x{i.usage_page:04x}" if i.usage_page is not None else "-"
        iface = "-" if i.interface is None else i.interface
        blocks.append(
            f"{i.node}\n  id: {i.vid:04x}:{i.pid:04x}\n  name: {i.name}\n  interface: {iface}\n"
            f"  usage page: {page}\n  report ids: {sorted(i.report_ids)}\n"
            f"  descriptor: {_descriptor_hex(i)}\n")
    tail = [f"HeadsetControl: {headsetcontrol}\n"] if headsetcontrol else []
    return "\n".join(blocks + tail + [HINT]) + "\n"
