import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtWidgets import QApplication
    from tuxgear import service, tray
    from tests.test_mouse_tabs import FakeMice, make_store, state
except ImportError:
    tray = None

from tuxgear.model import Battery, Reading, Tier
from tests.test_hidpp_mouse import REF


def reading(percent=None, status="ok", charging=False, tier=Tier.VERIFIED):
    b = None if percent is None else Battery(percent, charging)
    return Reading("Mouse", 0x046D, 0xC52B, tier, "kernel", status, b)


@unittest.skipIf(tray is None, "PyQt6 not installed")
class TrayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._lang = os.environ.get("LC_ALL")
        os.environ["LC_ALL"] = "en_US.UTF-8"

    def tearDown(self):
        if self._lang is None:
            os.environ.pop("LC_ALL", None)
        else:
            os.environ["LC_ALL"] = self._lang

    def test_format_reading_ok(self):
        self.assertEqual(tray.format_reading(reading(80, charging=True)), "Mouse: 80 % (charging) [verified]")

    def test_format_reading_no_response(self):
        r = reading(None, status="no_response", tier=Tier.REPORTED)
        self.assertEqual(tray.format_reading(r), "Mouse: no response [reported]")

    def test_format_reading_charging_without_percent(self):
        self.assertEqual(tray.format_reading(reading(None, status="charging")), "Mouse: charging [verified]")

    def test_lowest_percent_ignores_missing(self):
        rs = [reading(50), reading(None, "no_response"), reading(17)]
        self.assertEqual(tray.lowest_percent(rs), 17)
        self.assertIsNone(tray.lowest_percent([reading(None, "no_response")]))

    def test_empty_menu_says_no_devices_found(self):
        t = tray.Tray(service.ScanService())
        t.apply([])
        first = t.menu.actions()[0]
        self.assertEqual(first.text(), "No devices found")
        self.assertFalse(first.isEnabled())
        self.assertEqual(t.icon.toolTip(), "No devices found")

    def test_menu_lists_readings_and_actions(self):
        t = tray.Tray(service.ScanService(experimental=True))
        t.apply([reading(40)])
        texts = [a.text() for a in t.menu.actions() if not a.isSeparator()]
        self.assertEqual(texts, ["Mouse: 40 % [verified]", "Open window", "Allow changes on untested devices",
                                 "Search again", "Quit"])
        self.assertTrue(t.menu.actions()[3].isChecked())

    def test_tray_created_after_scan_shows_last_readings(self):
        svc = service.ScanService()
        svc.last = [reading(40)]
        t = tray.Tray(svc)
        self.assertEqual(t.icon.toolTip(), "Mouse: 40 % [verified]")

    def test_mouse_problem_stays_in_the_tooltip_until_the_mouse_confirms_a_change(self):
        svc = service.ScanService()
        svc.last = [reading(40)]
        mice = FakeMice(make_store(self))
        t = tray.Tray(svc, mice)
        mice.mice.emit([state()])
        mice.problem.emit("OTHER", "not a mouse shown anywhere")
        self.assertEqual(t.icon.toolTip(), "Mouse: 40 % [verified]")
        mice.problem.emit(REF.unit_id, "Host mode: the mouse refused the value (HID++ error 0x05).")
        mice.problem.emit(REF.unit_id, "The mouse did not answer.")
        line = f"{REF.name}: The mouse did not answer."
        self.assertEqual(t.icon.toolTip(), "Mouse: 40 % [verified]\n" + line)  # the last line only
        t.apply([reading(41)])  # a rescan keeps it
        self.assertEqual(t.icon.toolTip(), "Mouse: 41 % [verified]\n" + line)
        self.assertNotIn(line, [a.text() for a in t.menu.actions()])
        mice.changed.emit(state())
        self.assertEqual(t.icon.toolTip(), "Mouse: 41 % [verified]")

    def test_mouse_problem_goes_when_the_mouse_leaves_the_list(self):
        svc = service.ScanService()
        svc.last = [reading(40)]
        mice = FakeMice(make_store(self))
        t = tray.Tray(svc, mice)
        mice.mice.emit([state()])
        mice.problem.emit(REF.unit_id, "The mouse did not answer.")
        mice.mice.emit([state()])  # still there: the line stays
        self.assertEqual(t.icon.toolTip(), f"Mouse: 40 % [verified]\n{REF.name}: The mouse did not answer.")
        mice.mice.emit([])
        self.assertEqual(t.icon.toolTip(), "Mouse: 40 % [verified]")
        mice.problem.emit(REF.unit_id, "The mouse did not answer.")  # a late line of the dropped mouse
        self.assertEqual(t.icon.toolTip(), "Mouse: 40 % [verified]")

    def test_tray_builds_offscreen(self):
        t = tray.Tray(service.ScanService())
        self.assertFalse(t.icon.icon().isNull())

    def test_scan_error_keeps_previous_menu_and_shows_reason(self):
        svc = service.ScanService(scan=lambda experimental: [])
        t = tray.Tray(svc)
        svc.last = [reading(40)]
        t.show_error("boom")
        texts = [a.text() for a in t.menu.actions() if not a.isSeparator()]
        self.assertEqual(texts[:2], ["Scan failed: boom", "Mouse: 40 % [verified]"])
        self.assertFalse(t.menu.actions()[0].isEnabled())
        self.assertNotIn("No devices found", texts)

    def test_scanned_signal_updates_tray(self):
        svc = service.ScanService(scan=lambda experimental: [reading(33)])
        t = tray.Tray(svc)
        svc.refresh()
        deadline = time.time() + 3
        while svc.flight.is_running and time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertEqual(t.icon.toolTip(), "Mouse: 33 % [verified]")

    def test_failed_scan_through_service_keeps_readings_and_shows_error(self):
        outcome = [[reading(40)]]

        def scan(experimental):
            if outcome[0] is None:
                raise RuntimeError("boom")
            return outcome[0]

        svc = service.ScanService(scan=scan)
        t = tray.Tray(svc)

        def wait():
            deadline = time.time() + 3
            while time.time() < deadline:
                self.app.processEvents()
                if not svc.flight.is_running:
                    return
                time.sleep(0.01)
            self.fail("scan did not finish")

        svc.refresh()
        wait()
        outcome[0] = None
        svc.refresh()
        wait()
        self.assertEqual(t.menu.actions()[0].text(), "Scan failed: boom")
        self.assertIn("Mouse: 40 % [verified]", t.icon.toolTip())
        self.assertNotIn("No devices found", t.icon.toolTip())
