"""Command line: print battery levels once and exit, dump device info (probe), or start the tray/window.

Note: a hung device may delay process exit by a few seconds, because worker threads are
joined at interpreter exit.
"""
import argparse
import importlib
import json
import logging
import os
import sys

from tuxgear import __version__, core
from tuxgear.headsetcontrol import HC, version_line
from tuxgear.hidraw import list_hidraw
from tuxgear.model import Reading
from tuxgear.probe import probe_text

_STATUS_TEXT = {
    "no_response": "no response",
    "no_permission": "no permission (see README: udev rule)",
    "disabled": "disabled (use --experimental)",
    "no_battery": "no battery reported",
    "charging": "charging (level not reported)",
}


def format_reading(r: Reading) -> str:
    tail = f"({r.tier.value}, {r.source})"
    if r.battery is None:
        return f"{r.name}: {_STATUS_TEXT.get(r.status, r.status)} {tail}"
    b = r.battery
    return f"{r.name}: {'~' if b.approximate else ''}{b.percent} %{' (charging)' if b.charging else ''} {tail}"


def _tray(experimental: bool, show_window: bool) -> int:
    try:
        # import_module (not "from tuxgear import app") so a blocked/missing module always raises
        app = importlib.import_module("tuxgear.app")
    except ImportError:  # module or PyQt6 missing
        print("tuxgear: the tray needs PyQt6 (pip install 'tuxgear[tray]')", file=sys.stderr)
        return 1
    return app.run_app(experimental, show_window=show_window)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tuxgear", description="Show battery levels of Logitech devices.")
    p.add_argument("--version", action="version", version=f"tuxgear {__version__}")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p.add_argument("--once", action="store_true", help="print once and exit (default)")
    p.add_argument("--experimental", action="store_true", help="also allow experimental drivers and changing settings on mice not yet verified")
    p.add_argument("command", nargs="?", choices=("probe", "tray", "app"))
    args = p.parse_args(argv)
    if os.environ.get("TUXGEAR_DEBUG") == "1":
        logging.basicConfig(level=logging.DEBUG)

    if args.command == "probe":
        print(probe_text(list_hidraw(), headsetcontrol=version_line()), end="")
        return 0
    if args.command in ("tray", "app"):
        return _tray(args.experimental, show_window=args.command == "app")
    readings = core.scan(experimental=args.experimental, hc=HC)
    if args.json:
        print(json.dumps([r.to_dict() for r in readings], indent=2))
    else:
        for r in readings:
            print(format_reading(r))
    return 0
