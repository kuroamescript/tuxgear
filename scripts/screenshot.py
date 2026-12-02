"""Dev only: renders the window's main states to PNG files, for review and for the README.

Fake services from the tests stand in for the mouse, the headset base and PipeWire: nothing is sent to a device,
no audio command runs and the profile file lives in a temporary folder. Runs offscreen.

    python3 scripts/screenshot.py OUTDIR [--lang de|en]
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
os.environ["QT_QPA_PLATFORM"] = "offscreen"


class Cleanup:
    """The part of a TestCase the test helpers use."""

    def __init__(self) -> None:
        self.calls = []

    def addCleanup(self, fn, *args) -> None:
        self.calls.append((fn, args))

    def run(self) -> None:
        for fn, args in reversed(self.calls):
            fn(*args)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("outdir", type=Path)
    parser.add_argument("--lang", choices=("de", "en"), default="de")
    args = parser.parse_args()
    os.environ["LC_ALL"] = "de_DE.UTF-8" if args.lang == "de" else "en_US.UTF-8"
    args.outdir.mkdir(parents=True, exist_ok=True)

    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    # Offscreen Qt has no desktop icon theme; a desktop session would bring its own.
    QIcon.setThemeSearchPaths([*QIcon.themeSearchPaths(), "/usr/share/icons"])
    QIcon.setThemeName("breeze-dark")

    from tuxgear import headset_service, service, theme, window
    from tuxgear.model import Battery, Reading, Tier
    from tuxgear.profiles import ProfileStore
    from tests.test_headset_service import KEY, REF as BASE, FakeBase
    from tests.test_hidpp_mouse import REF, profile
    from tests.test_mouse_tabs import FakeMice, state
    from tests.test_sound_service import ATMOS, FakeAudio
    from tests.test_sound_tab import add_atmos, refreshed, sound_service, wait_for

    theme.apply(app)
    keep = Cleanup()
    tmp = tempfile.TemporaryDirectory()
    keep.addCleanup(tmp.cleanup)

    def settle(rounds: int = 20) -> None:
        for _ in range(rounds):  # a rearranged row reaches the outer layouts one pass per level
            app.processEvents()

    def headset_reading(percent=82, charging=True) -> Reading:
        return Reading("Logitech A50 X", 0x046D, 0x0B0B, Tier.VERIFIED, "astro_a50x", "ok",
                       Battery(percent, charging, False))

    def mouse_reading(percent=98) -> Reading:
        return Reading(REF.name, 0x046D, 0xC54D, Tier.VERIFIED, "hidpp", "ok", Battery(percent, False, False))

    def build(name: str, *, readings=(), mouse=None, base=True, sound=True, size=(1440, 900)):
        """A window with fake services; returns it with its fakes after the first state arrived."""
        store = ProfileStore(Path(tmp.name) / name / "profiles.json")
        store.path.parent.mkdir()
        store.load()
        store.put(REF.unit_id, profile(name="Spiel", dpi_stages=(400, 800, 1600, 3200, 6400), active_stage=2, lod=2))
        store.put(REF.unit_id, profile(name="Arbeit", dpi_stages=(800, 1600), active_stage=0))
        store.set_active(REF.unit_id, "Spiel")
        store.set_headset_value(KEY, "sidetone", 2)
        store.set_headset_value(KEY, "brightness", 50)
        mice = FakeMice(store)
        sound_svc = None
        if sound:
            add_atmos(keep, store, count=2)
            audio = FakeAudio()
            audio.default = ATMOS
            sound_svc = sound_service(keep, store, audio)
        headsets = headset_service.HeadsetService(store, find=lambda: [BASE] if base else [], transport=FakeBase())
        keep.addCleanup(headsets.stop)
        scan = service.ScanService(scan=lambda experimental: list(readings))
        w = window.MainWindow(scan, mice, headsets, sound_svc)
        keep.addCleanup(w.deleteLater)
        w.resize(*size)
        w.show()
        w.show_readings(list(readings))
        if mouse is not None:
            mice.mice.emit([mouse])
        found = []
        headsets.headsets.connect(found.append)
        headsets.discover()
        wait_for(app, lambda: found)
        if sound_svc is not None:
            refreshed(app, sound_svc)
        settle()
        return w, mice

    def shot(w, name: str) -> None:
        settle()
        path = args.outdir / f"{name}.png"
        w.grab().save(str(path))
        print(path)

    both = (headset_reading(), mouse_reading())
    w, mice = build("both", readings=both, mouse=state())
    headset, mouse = w.columns()
    shot(w, "overview")
    headset.tabs.setCurrentIndex(1)
    shot(w, "headset-microphone")
    headset.tabs.setCurrentIndex(2)
    shot(w, "headset-lighting")
    headset.tabs.setCurrentIndex(0)
    mouse.tabs.setCurrentIndex(1)
    shot(w, "mouse-analog")
    mouse.tabs.setCurrentIndex(0)
    for text, page in ((window.tr("Profiles"), "profiles"), (window.tr("Settings"), "settings"),
                       (window.tr("Audio"), "audio")):
        w.nav.setCurrentRow(next(i for i in range(w.nav.count()) if w.nav.item(i).text() == text))
        shot(w, page)
    w.nav.setCurrentRow(0)
    w.resize(1280, 720)
    shot(w, "overview-1280x720")

    w, _ = build("empty", base=False, sound=False)
    shot(w, "empty")
    w.show_loading()
    shot(w, "loading")
    w.show_error("[Errno 5] Input/output error")
    shot(w, "scan-failed")

    w, mice = build("error", readings=(headset_reading(15, False), mouse_reading(64)), mouse=state(answering=False),
                    sound=False)
    mice.problem.emit(REF.unit_id, window.tr("The mouse did not answer."))
    w.show_error("[Errno 5] Input/output error")
    shot(w, "error-and-mouse-not-answering")

    keep.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
