import os
import unittest
from dataclasses import replace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QIcon
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QProgressBar, QPushButton, QToolButton
    from tuxgear import device_page, i18n, pages, theme
    from tuxgear.headset_service import HeadsetState
    from tuxgear.headset_tabs import HeadsetSettings
    from tuxgear.mouse_tabs import MouseSettings
    from tests.test_headset_tabs import found_service
    from tests.test_mouse_tabs import FakeMice, make_store, state
except ImportError:
    device_page = None

from tuxgear.controls.astro_a50x import HeadsetRef
from tuxgear.model import Battery, Reading, Tier
from tests.test_headset_service import REF as BASE, FakeBase
from tests.test_hidpp_mouse import REF, profile

NOTE = "This model has not been tested with TuxGear. Changes are blocked until you allow them."
NOTE_DE = "Dieses Modell wurde mit TuxGear nicht getestet. Änderungen sind gesperrt, bis du sie erlaubst."
SILENT = "The mouse does not answer. Switch it on or move it."
TECHNICAL = ("Verification", "Source", "USB ID", "Settings verification", "Report rate")


def reading(name="Mouse", percent=50, status="ok", charging=False, approximate=False,
            pid=0xC52B, source="kernel", tier=Tier.VERIFIED):
    b = None if percent is None else Battery(percent, charging, approximate)
    return Reading(name, 0x046D, pid, tier, source, status, b)


def mouse_reading(percent=98):
    return reading(REF.name, percent, pid=0xC54D, source="hidpp")


@unittest.skipIf(device_page is None, "PyQt6 not installed")
class DevicePageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"})
        env.start()
        self.addCleanup(env.stop)
        self.mice = FakeMice(make_store(self))

    def page(self, r=None, mouse=None, **kw):
        page = device_page.DevicePage(r or reading(), mouse, self.mice, **kw)
        self.addCleanup(page.deleteLater)
        page.resize(500, 900)
        page.show()
        self.app.processEvents()
        return page

    def mouse_page(self, mouse=None, **kw):
        return self.page(mouse_reading(), mouse or state(), **kw)

    def new_values(self, page, r, mouse=None):
        page.set_reading(r, mouse)
        self.app.processEvents()  # a widget added to a shown page shows on the next pass

    def texts(self, page):
        return [l.text() for l in page.findChildren(QLabel) if l.isVisibleTo(page) and l.text()]

    def rows(self, page):
        return {l.text(): l.buddy() for l in page.details.findChildren(QLabel) if l.buddy() is not None}

    # --- helpers moved from the window ------------------------------------------------------------

    def test_detail_rows_for_reading_and_mouse(self):
        r = reading("MX Master 3S", 94, pid=0xB034, source="hidpp")
        self.assertEqual(device_page.detail_rows(r), [
            ("Verification", "verified"), ("Source", "hidpp"), ("USB ID", "046d:b034")])
        approx = device_page.detail_rows(reading(percent=50, charging=None, approximate=True, tier=Tier.REPORTED))
        self.assertIn(("Verification", "reported"), approx)
        no_resp = device_page.detail_rows(reading(percent=None, status="no_response", tier=Tier.DOCUMENTED))
        self.assertIn(("Verification", "documented"), no_resp)
        self.assertEqual(device_page.detail_rows(r, state())[3:], [("Settings verification", "verified"),
                                                                   ("Report rate", "1000 Hz")])
        untested = state(ref=replace(REF, model="0000"), rate_hz=0)  # no rate reported: no row for it
        self.assertEqual(device_page.detail_rows(r, untested)[3:], [("Settings verification", "untested")])
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        self.assertEqual(device_page.detail_rows(reading(percent=80, charging=True, pid=0x0B0B), state()), [
            ("Prüfstufe", "verifiziert"), ("Quelle", "kernel"), ("USB-ID", "046d:0b0b"),
            ("Prüfstufe Einstellungen", "verifiziert"), ("Abtastrate", "1000 Hz")])
        self.assertEqual(device_page.detail_rows(r, untested)[3], ("Prüfstufe Einstellungen", "ungetestet"))

    def test_pair_unknown_unit_id_by_name_only_when_unambiguous(self):
        r = replace(reading("G305", 50), unit_id="11223344")
        one = state(ref=replace(REF, name="G305", unit_id="0BADCAFE"))
        two = state(ref=replace(REF, name="G305", unit_id="1A2B3C4D"))
        self.assertEqual([(a.name, b is one) for a, b in device_page.pair([r], [one])], [("G305", True)])
        self.assertEqual(len(device_page.pair([r], [one, two])), 3)  # no merge: the reading and two placeholders

    def test_pair_by_unit_id_then_name_then_placeholder(self):
        x2 = replace(mouse_reading(), name="PRO X2 SUPERSTRIKE", unit_id=REF.unit_id)
        x2_mouse = state(ref=replace(REF, name="Logitech X2 SUPERSTRIKE"))
        g305 = reading("G305", 50)
        g305_mouse = state(ref=replace(REF, name="G305", unit_id="11223344"))
        g502_mouse = state(ref=replace(REF, name="G502 HERO", unit_id="0BADCAFE", model="C08B"))
        pairs = device_page.pair([x2, g305], [g502_mouse, g305_mouse, x2_mouse])
        self.assertEqual([(r.name, m and m.ref.unit_id) for r, m in pairs],
                         [("G305", "11223344"), ("G502 HERO", "0BADCAFE"), ("PRO X2 SUPERSTRIKE", REF.unit_id)])
        p = pairs[1][0]
        self.assertEqual((p.vid, p.pid, p.tier, p.source, p.status, p.battery, p.unit_id),
                         (0x046D, 0xC08B, Tier.DOCUMENTED, "hidpp", "no_battery", None, "0BADCAFE"))
        self.assertEqual(device_page.device_key(p, g502_mouse), "0BADCAFE")
        self.assertEqual(device_page.device_key(replace(g305, unit_id="1"), None), "1")

    def test_display_names_number_repeats(self):
        self.assertEqual(device_page.display_names(["G502 HERO", "G502 HERO", "MX"]),
                         ["G502 HERO", "G502 HERO (2)", "MX"])

    def test_no_battery_page_has_no_hint(self):
        mouse = state()
        page = self.page(device_page.placeholder(mouse), mouse)
        self.assertEqual(page.header.status.text(), "No battery reported")
        self.assertEqual(device_page.status_hint(page.reading), "")
        i18n.STRINGS["No battery reported"]  # has its German text

    def test_status_hint_for_each_status(self):
        def hint(status):
            return device_page.status_hint(reading(percent=None, status=status))
        self.assertEqual(hint("no_permission"), "No permission to open the device. Install the udev rule, see README.")
        self.assertEqual(hint("no_response"), "The device did not answer. Switch it on, wake it and search again.")
        self.assertEqual(hint("disabled"), NOTE)  # the tray-menu wording is gone
        self.assertNotIn("Disabled. Turn on experimental drivers in the tray menu.", i18n.STRINGS)
        self.assertEqual(device_page.status_hint(reading()), "")
        page = self.page(reading(percent=None, status="no_permission"))
        self.assertIn("Install the udev rule", "\n".join(self.texts(page)))
        self.assertEqual(page.header.status.text(), "no permission")
        english = {s: hint(s) for s in ("no_permission", "no_response", "disabled")}
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        for status, text in english.items():
            self.assertNotIn(hint(status), ("", text))
        self.assertEqual(hint("no_response"), "Das Gerät hat nicht geantwortet. Einschalten, aufwecken und neu suchen.")

    def test_device_kind_and_key(self):
        self.assertEqual(device_page.device_kind(reading(source="astro_a50x"), None), "headset")
        self.assertEqual(device_page.device_kind(reading(), state()), "mouse")
        self.assertEqual(device_page.device_kind(reading(), None), "")
        self.assertEqual(device_page.device_kind(reading(), None, sound=True), "headset")  # owns the Sound section
        self.assertEqual(device_page.device_kind(reading(), state(), sound=True), "mouse")
        self.assertEqual(device_page.device_key(mouse_reading(), state()), REF.unit_id)
        self.assertEqual(device_page.device_key(reading("A50 X"), None), "A50 X")
        page = self.mouse_page()
        self.assertEqual((page.key, page.kind), (REF.unit_id, "mouse"))
        page = self.page(reading("A50 X", source="astro_a50x"))
        self.assertEqual((page.key, page.kind), ("A50 X", "headset"))
        self.assertEqual(self.page(reading("Keyboard")).kind, "")

    # --- header ---------------------------------------------------------------------------------

    def test_header_shows_battery_with_percent_charging_and_approximate(self):
        for r, value, text in ((reading("A", 94), 94, "94 %"),
                               (reading("B", 50, charging=None, approximate=True), 50, "~50 %"),
                               (reading("C", 80, charging=True), 80, "80 %")):
            with self.subTest(text=text):
                page = self.page(r)
                bar = page.header.findChild(QProgressBar)
                self.assertEqual((bar.minimum(), bar.maximum(), bar.value(), bar.text()), (0, 100, value, text))
                self.assertTrue(bar.isVisible())
                self.assertEqual("charging" in self.texts(page.header), r.name == "C")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        page = self.page(reading("C", 80, charging=True))
        self.assertIn("lädt", self.texts(page.header))
        self.assertEqual(page.header.findChild(QProgressBar).accessibleName(), "Akku")

    def test_header_without_battery_shows_status_and_hint_no_progress_bar(self):
        page = self.page(reading("A50 X", None, status="no_response"))
        self.assertIsNone(page.findChild(QProgressBar))
        self.assertEqual(page.header.status.text(), "no response")  # beside the dot, under the name
        hint = "The device did not answer. Switch it on, wake it and search again."
        self.assertIn(hint, self.texts(page.header))
        self.assertNotIn(hint, self.texts(self.page(reading("Mouse", 60))))
        self.assertEqual(self.page(reading("A50 X", 70)).header.status.text(), "Connected")

    def test_header_drawing_by_device_kind(self):
        with mock.patch.object(QIcon, "fromTheme", return_value=QIcon()) as from_theme:
            headsets = found_service(self, self.mice.store, FakeBase())
            pages_ = [self.page(reading("A50 X", 82, pid=0x0B0B, source="astro_a50x"),
                                headset=HeadsetState(BASE, None, None), headsets=headsets),
                      self.mouse_page()]
            # TuxGear's own drawings, from the theme module, not looked up in the desktop's icon theme
            self.assertNotIn("audio-headset", {c.args[0] for c in from_theme.call_args_list})
            for page in pages_:
                self.assertIsNotNone(page.header.icon)
                self.assertEqual(page.header.icon.width(), theme.ILLUSTRATION_PX)
            self.assertIsNone(self.page(reading("Keyboard", 50)).header.icon)  # no picture rather than a wrong one

    def test_header_names_the_device_and_elides_a_long_name(self):
        page = self.page(reading("MX Master 3S", 60))
        self.assertEqual(page.title(), "MX Master 3S")
        long_name = "Logitech " + "Very Long Wireless Device Name " * 10 + "X" * 120
        page = self.page(reading(long_name, 60))
        self.assertLess(page.fontMetrics().horizontalAdvance(page.title()), page.width())
        self.assertEqual(page.header.toolTip(), long_name)
        self.assertEqual(page.header.accessibleName(), long_name)

    def test_header_has_no_technical_rows(self):
        for page in (self.mouse_page(), self.page(reading("A50 X", 82, source="astro_a50x"))):
            texts = self.texts(page)
            for label in TECHNICAL:
                self.assertNotIn(label, texts)
            self.assertFalse(page.details.isVisible())
            self.assertFalse(page.details_button.isChecked())
            self.assertEqual(page.details_button.text(), "Technical details")

    def test_battery_glyph_and_detail_values_for_screen_readers(self):
        exact, approx = self.page(reading("A", 94)), self.page(reading("B", 30, approximate=True))
        bar = exact.header.findChild(theme.BatteryGlyph)
        self.assertIsInstance(bar, QProgressBar)  # read as a progress bar, value included
        self.assertEqual(bar.accessibleName(), "Battery")
        self.assertEqual(bar.accessibleDescription(), "94 %")
        self.assertEqual(approx.header.findChild(QProgressBar).accessibleDescription(), "~30 %")
        exact.details_button.click()
        for value in self.rows(exact).values():
            # an accessible name on a QLabel replaces its text for screen readers: it must not hide the value
            self.assertIn(value.text(), value.accessibleName() or value.text())

    # --- notes ----------------------------------------------------------------------------------

    def test_untested_note_and_allow(self):
        scan = mock.Mock(experimental=False)
        page = self.mouse_page(state(writable=False), scan=scan)
        self.assertIn(NOTE, self.texts(page))
        self.assertNotIn('Changing settings on this mouse needs "Allow changes on untested devices".',
                         self.texts(page))
        button = page.allow_button
        self.assertIsInstance(button, QPushButton)
        self.assertEqual((button.text(), button.accessibleName()), ("Allow changes", "Allow changes"))
        self.assertEqual(button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertTrue(button.isVisible() and button.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.assertGreater(button.y(), page.header.y())
        self.assertLess(button.y(), page.profile_row.y())
        button.click()
        scan.set_experimental.assert_called_once_with(True)
        page = self.mouse_page(state(), scan=scan)
        self.assertNotIn(NOTE, self.texts(page))
        self.assertIsNone(page.allow_button)
        page = self.mouse_page(state(writable=False))  # no scan service to switch: the note alone
        self.assertIn(NOTE, self.texts(page))
        self.assertIsNone(page.allow_button)

    def test_allow_changes_again_searches_again(self):
        # the switch is on already (the mouse was still read-only at the last scan): a click looks again
        scan = mock.Mock(experimental=True)
        page = self.mouse_page(state(writable=False), scan=scan)
        page.allow_button.click()
        scan.refresh.assert_called_once_with()
        scan.set_experimental.assert_not_called()

    def test_disabled_reading_shows_note(self):
        page = self.page(reading("Keyboard", None, status="disabled"), scan=mock.Mock(experimental=False))
        self.assertEqual(self.texts(page).count(NOTE), 1)  # the status hint is the note: said once
        self.assertIsNotNone(page.allow_button)
        page.allow_button.click()
        self.new_values(page, reading("Keyboard", 40))  # read after the switch: the note goes
        self.assertIn("Keyboard", self.texts(page))
        self.assertNotIn(NOTE, self.texts(page))
        self.assertIsNone(page.allow_button)
        self.new_values(page, reading("Keyboard", None, status="disabled"))  # switched off again: it comes back
        self.assertIn(NOTE, self.texts(page))
        self.assertTrue(page.allow_button.isVisible())

    def test_untested_note_and_button_survive_a_new_value(self):
        page = self.mouse_page(state(writable=False), scan=mock.Mock())
        button = page.allow_button
        self.new_values(page, mouse_reading(97), state(writable=False))
        self.assertIs(page.allow_button, button)  # a focused button keeps its focus through a rescan
        self.assertEqual(self.texts(page).count(NOTE), 1)

    def test_not_answering(self):
        page = self.mouse_page(state(answering=False))
        self.assertIn(SILENT, self.texts(page))
        self.assertFalse(page.settings.isEnabled())
        self.assertTrue(page.profile_row.combo.isEnabled())  # "Mouse profile" stays reachable
        self.mice.problem.emit(REF.unit_id, "The mouse did not answer.")  # the cause reaches the settings
        self.assertIn("The mouse did not answer.", [l.text() for l in page.settings.findChildren(QLabel)])
        page = self.mouse_page()
        self.assertNotIn(SILENT, self.texts(page))
        self.assertTrue(page.settings.isEnabled())
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        self.assertIn("Die Maus antwortet nicht. Einschalten oder näher an den Empfänger bringen.",
                      self.texts(self.mouse_page(state(answering=False))))

    # --- sections -------------------------------------------------------------------------------

    def test_mouse_page_order_header_profile_row_settings_details(self):
        page = self.mouse_page()
        self.assertIsInstance(page.settings, MouseSettings)
        self.assertEqual((page.unit_id, page.node, page.audio), (REF.unit_id, None, None))
        self.assertEqual(page.controls, device_page.mouse_controls(state()))
        ys = [w.y() for w in (page.header, page.profile_row, page.settings, page.details_button)]
        self.assertEqual(ys, sorted(ys))
        self.assertEqual(len(set(ys)), 4)

    def test_headset_page_has_its_sections_and_no_profile_row(self):
        headsets = found_service(self, self.mice.store, FakeBase())
        page = self.page(reading("A50 X", 82, pid=0x0B0B, source="astro_a50x"),
                         headset=HeadsetState(BASE, None, None), headsets=headsets)
        self.assertIsInstance(page.settings, HeadsetSettings)
        self.assertIsNone(page.profile_row)
        self.assertEqual((page.unit_id, page.node, page.controls), (None, BASE.node, None))
        self.assertGreater(page.settings.y(), page.header.y())
        self.assertGreater(page.details_button.y(), page.settings.y())
        self.assertEqual(page.header.status.text(), "Connected")

    def test_headsetcontrol_reading_is_headset_kind_and_untested(self):
        r = reading("G535", 80, pid=0x0A66, source="headsetcontrol")
        ref = HeadsetRef("G535", "headsetcontrol:046d:0a66", "046d:0a66", ("brightness",), (0, 100), "headsetcontrol")
        self.assertEqual(device_page.device_kind(r, None, HeadsetState(ref, None, None)), "headset")
        self.assertEqual(device_page.device_kind(r, None), "headset")  # battery only: still a headset
        self.assertFalse(device_page.untested(r, None, HeadsetState(ref, None, None)))
        self.assertTrue(device_page.untested(r, None, HeadsetState(ref, None, None, writable=False)))
        self.assertIn(("Source", "HeadsetControl"), device_page.detail_rows(r))

    def test_mouse_without_state_header_only(self):
        page = self.page(mouse_reading())
        self.assertIsNone(page.profile_row)
        self.assertIsNone(page.settings)
        self.assertEqual((page.unit_id, page.controls), (None, None))
        self.assertIsNone(page.allow_button)
        self.assertTrue(page.details_button.isVisible())  # the Technical details are there for every device

    def test_set_reading_keeps_settings_object(self):
        page = self.mouse_page()
        settings, row, header, details = page.settings, page.profile_row, page.header, page.details
        self.new_values(page, mouse_reading(97), state(dpi=800))
        self.assertIs(page.settings, settings)
        self.assertIs(page.profile_row, row)  # it may have a dialog open
        self.assertIs(page.details, details)
        self.assertIsNot(page.header, header)
        self.assertIsNone(header.parent())  # out of the tree at once: lookups and the focus chain never see it
        self.assertEqual(page.header.findChild(QProgressBar).text(), "97 %")
        self.assertEqual(settings.stage_group.buttons()[0].text(), "800 DPI")
        header = page.header
        page.details_button.click()
        self.new_values(page, mouse_reading(97), state(rate_hz=500))  # same reading: the header stays
        self.assertIs(page.header, header)
        self.assertEqual(self.rows(page)["Report rate"].text(), "500 Hz")  # the details follow the mouse

    def test_the_profile_row_changes_show_in_the_stages_at_once(self):
        # deleting the active profile is where the refresh is visible: the stages fall back to the mouse's own
        self.mice.store.put(REF.unit_id, profile(name="Game"))
        self.mice.store.set_active(REF.unit_id, "Game")
        page = self.mouse_page()
        self.new_values(page, mouse_reading(91), state())  # a swapped header leaves the wiring alone
        shown = lambda: [b for b in page.settings.stage_group.buttons() if not b.isHidden()]
        self.assertEqual(len(shown()), 2)  # Game has two stages
        with mock.patch.object(pages.QMessageBox, "question", return_value=pages.QMessageBox.StandardButton.Yes):
            page.profile_row._delete("Game")
        self.assertEqual(page.profile_row.combo.currentText(), "Mouse profile")
        self.assertEqual(len(shown()), 1)  # the mouse's own profile has one stage

    def test_profile_combo_lists_mouse_profile_first(self):
        for name in ("Game", "Work"):
            self.mice.store.put(REF.unit_id, profile(name=name))
        self.mice.store.set_active(REF.unit_id, "Work")
        page = self.mouse_page()
        box = page.profile_row.combo
        self.assertIsInstance(box, QComboBox)
        self.assertEqual([box.itemText(i) for i in range(box.count())], ["Mouse profile", "Game", "Work"])
        self.assertEqual(box.currentText(), "Work")
        self.assertEqual(box.accessibleName(), "Profile")
        self.assertEqual(box.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertIn(box, [l.buddy() for l in page.profile_row.findChildren(QLabel)])
        box.activated.emit(0)
        box.activated.emit(1)
        self.assertEqual(self.mice.calls, [("activate", REF.unit_id, None), ("activate", REF.unit_id, "Game")])
        self.mice.store.put(REF.unit_id, profile(name="Own profile"))
        self.mice.store.set_active(REF.unit_id, "Own profile")
        self.mice.changed.emit(state())
        self.assertEqual([box.itemText(i) for i in range(box.count())], ["Mouse profile", "Game", "Work",
                                                                          "Own profile"])
        self.assertEqual(box.currentText(), "Own profile")
        self.assertEqual(len(self.mice.calls), 2)  # updating the list sends nothing

    # --- Technical details ----------------------------------------------------------------------

    def test_details_rows(self):
        page = self.page(reading("A50 X", 82, pid=0x0B0B, source="astro_a50x"))
        page.details_button.click()
        self.assertTrue(page.details.isVisible())
        self.assertTrue(page.details_open())
        rows = self.rows(page)
        self.assertEqual(sorted(rows), ["Source", "USB ID", "Verification"])
        self.assertEqual((rows["Verification"].text(), rows["Source"].text(), rows["USB ID"].text()),
                         ("verified", "astro_a50x", "046d:0b0b"))
        for value in rows.values():  # copied into a bug report
            self.assertTrue(value.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
            self.assertTrue(value.isVisible())
        page = self.mouse_page()
        page.details_button.click()
        rows = self.rows(page)
        self.assertEqual(list(rows), list(TECHNICAL))
        self.assertEqual(rows["Settings verification"].text(), "verified")
        self.assertEqual(rows["Report rate"].text(), "1000 Hz")
        self.assertGreater(page.details.y(), page.details_button.y())
        page.details_button.click()
        self.assertFalse(page.details.isVisible())
        self.assertFalse(page.details_open())

    def test_details_toggle_is_a_named_arrow_button_for_mouse_and_keyboard(self):
        page = self.page()
        button = page.details_button
        self.assertIsInstance(button, QToolButton)
        self.assertTrue(button.isCheckable())
        self.assertEqual(button.accessibleName(), "Technical details")
        self.assertEqual(button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(button.toolButtonStyle(), Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.assertEqual(button.arrowType(), Qt.ArrowType.RightArrow)
        self.assertTrue(button.focusPolicy() & Qt.FocusPolicy.TabFocus)
        button.setFocus()
        QTest.keyClick(button, Qt.Key.Key_Space)
        self.assertTrue(page.details.isVisible())
        self.assertEqual(button.arrowType(), Qt.ArrowType.DownArrow)

    def test_details_open_kept(self):
        page = self.page(reading(), details_open=True)
        self.assertTrue(page.details.isVisible())
        self.assertTrue(page.details_open())
        self.assertEqual(page.details_button.arrowType(), Qt.ArrowType.DownArrow)
        self.new_values(page, reading(percent=40))  # a rescan with a new value keeps them open
        self.assertTrue(page.details.isVisible())
        self.assertFalse(self.page(reading()).details_open())

    def test_german_texts(self):
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        page = self.mouse_page(state(writable=False, ref=replace(REF, model="0000")), scan=mock.Mock())
        page.details_button.click()
        self.assertIn(NOTE_DE, self.texts(page))
        self.assertEqual(page.allow_button.text(), "Änderungen erlauben")
        self.assertEqual(page.details_button.text(), "Technische Details")
        rows = self.rows(page)
        self.assertEqual(rows["Prüfstufe Einstellungen"].text(), "ungetestet")
        self.assertEqual(rows["Abtastrate"].text(), "1000 Hz")
