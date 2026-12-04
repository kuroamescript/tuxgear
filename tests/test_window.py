import os
import subprocess
import unittest
from dataclasses import replace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
    from PyQt6.QtGui import QCloseEvent, QKeyEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtGui import QFont, QWheelEvent
    from PyQt6.QtWidgets import (QAbstractButton, QApplication, QDialog, QLabel, QMessageBox, QProgressBar,
                                 QScrollArea, QStyleFactory, QWidget)
    from tuxgear import headset_service, headset_tabs, i18n, pages, service, window
    from tuxgear.device_page import status_text
    from tuxgear.mouse_tabs import MouseSettings
    from tests.test_headset_tabs import wait_for
    from tests.test_mouse_tabs import FakeMice, make_store, state
    from tests.test_sound_tab import add_atmos, refreshed, sound_service
except ImportError:
    window = None

from tuxgear.profiles import ProfileStoreError
from tests.test_headset_service import HC_REF, REF as BASE, FakeBase
from tests.test_device_page import reading
from tests.test_hidpp_mouse import REF, profile
from tests.test_sound_config import wav
from tuxgear.sound_config import EQ_NODE
from tests.test_sound_service import G535, SPEAKERS, FakeAudio

NO_DEVICE = 'No Logitech device found. Connect a device or run "tuxgear probe".'


@unittest.skipIf(window is None, "PyQt6 not installed")
class WindowTest(unittest.TestCase):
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

    def make(self, mice=None, sound=None):
        mice = mice or FakeMice(make_store(self))
        self.bases = []  # what headset discovery finds; the fake base answers instead of a device
        self.headsets = headset_service.HeadsetService(mice.store, find=lambda: list(self.bases),
                                                       transport=FakeBase())
        self.addCleanup(self.headsets.stop)
        w = window.MainWindow(service.ScanService(scan=lambda experimental: []), mice, self.headsets, sound)
        self.addCleanup(w.deleteLater)
        return w

    def with_mouse(self):
        store = make_store(self)
        mice = FakeMice(store)
        w = self.make(mice)
        return w, mice

    def entry(self, w, row):
        """The sidebar entry of the device in `row`."""
        return w.nav.itemWidget(w.nav.item(row))

    def entries(self, w):
        """Per entry the full name (the shown one may be elided) and the percent."""
        return [(self.entry(w, i).toolTip(), self.entry(w, i).percent.text()) for i in range(w.nav.count())]

    def select(self, w, row):
        w.nav.setCurrentRow(row)
        self.app.processEvents()
        return w.current_page()

    def area(self, w):
        """The scroll area of the shown device page."""
        area = w.pages.currentWidget()
        self.assertIsInstance(area, QScrollArea)
        return area

    def page_text(self, w):
        return "\n".join(l.text() for l in w.pages.currentWidget().findChildren(QLabel) if l.text())

    def shown(self, w, readings, width=1100, height=600):
        w.resize(width, height)
        w.show()
        w.show_readings(readings)
        self.app.processEvents()
        return w.device_pages()

    def rows(self, page):
        """The Technical details' rows (also while closed)."""
        return {l.text(): l.buddy() for l in page.details.findChildren(QLabel) if l.buddy() is not None}

    def fits(self, part):
        """Every shown child of `part` has the width it needs."""
        for child in part.findChildren(QWidget):
            if child.isVisible():  # a set minimum width replaces the hint, as in Qt's layouts
                need = child.minimumWidth() or child.minimumSizeHint().width()
                self.assertGreaterEqual(child.width(), need, (child, getattr(child, "text", lambda: "")()))

    def test_one_page_per_reading_in_order(self):
        w = self.make()
        names = ["Headset", "Keyboard", "Mouse"]
        w.show_readings([reading(n, 10 * i, pid=i) for i, n in enumerate(names)])
        self.assertEqual([p.reading.name for p in w.device_pages()], names)
        self.assertEqual([p.header.accessibleName() for p in w.device_pages()], names)
        self.assertEqual(w.nav.count(), 3)
        self.assertIs(w.current_page(), w.device_pages()[0])  # the first device is selected
        w.show_readings([reading("Mouse", 20)])
        self.assertEqual(len(w.device_pages()), 1)
        self.assertEqual(w.nav.count(), 1)

    def test_one_entry_per_device(self):
        icons, real = [], window.theme_icon
        with mock.patch.object(window, "theme_icon", side_effect=lambda name: icons.append(name) or real(name)):
            w, mice = self.mouse_window()
            self.assertEqual(self.entries(w), [("A50 X", "82 %"), (REF.name, "98 %")])
            self.assertEqual(icons[-2:], ["audio-headset", "input-mouse"])
            mice.mice.emit([])  # the mouse is gone, so only the two readings are listed
            asked = len(icons)
            w.show_readings([reading("Keyboard", None, status="no_response"), reading("Mouse", 15, pid=2)])
            self.assertEqual(len(icons), asked)  # an unknown kind gets no icon rather than a wrong one
        # no icon theme here: the entries still show name and percent
        self.assertEqual(self.entries(w), [("Keyboard", "–"), ("Mouse", "15 %")])
        for i in range(2):  # an empty slot of the icon's width: the names stay in line
            self.assertTrue(self.entry(w, i).icon.pixmap().isNull())
            self.assertEqual(self.entry(w, i).icon.width(), window.ICON_PX)
        self.assertEqual(w.nav.item(1).data(Qt.ItemDataRole.AccessibleTextRole), "Mouse, 15 %")
        # without a battery a screen reader hears the status, not a dash
        self.assertEqual(w.nav.item(0).data(Qt.ItemDataRole.AccessibleTextRole), "Keyboard, no response")
        w.show_readings([reading("Keyboard", None), reading("Mouse", 15, pid=2)])
        self.assertEqual(w.nav.item(0).data(Qt.ItemDataRole.AccessibleTextRole), "Keyboard, Connected")
        self.assertEqual(self.entry(w, 1).percent.property("tone"), "warn")  # low: the glyph's warning colour
        self.assertIsNone(self.entry(w, 0).percent.property("tone"))
        w.show_readings([reading("Keyboard", 21), reading("Mouse", 20, pid=2)])
        self.assertEqual([self.entry(w, i).percent.property("tone") for i in range(2)], [None, "warn"])

    def test_selecting_entry_shows_its_page(self):
        w, _ = self.mouse_window()
        headset, mouse = w.device_pages()
        self.assertIs(w.current_page(), headset)
        w.nav.setFocus()
        QTest.keyClick(w.nav, Qt.Key.Key_Down)
        self.assertIs(w.current_page(), mouse)
        self.assertTrue(mouse.isVisible())
        self.assertFalse(headset.isVisible())
        self.assertFalse(w.page_title.isVisible())  # a device page has its own header
        self.assertFalse(w.page_line.isVisible())
        # the current entry is marked by weight as well as by its fill: not by colour alone
        weights = [self.entry(w, i).name.font().weight() for i in range(2)]
        self.assertEqual(weights, [QFont.Weight.Normal, QFont.Weight.DemiBold])
        name = self.entry(w, 0).name  # a click on the entry's text selects it too
        QTest.mouseClick(name, Qt.MouseButton.LeftButton, pos=name.rect().center())
        self.assertIs(w.current_page(), headset)
        self.assertEqual(w.nav.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(w.nav.accessibleName(), "Devices")

    def test_settings_button_selects_settings(self):
        w, _ = self.mouse_window()
        self.select(w, 1)
        w.settings_button.click()
        self.assertTrue(w.settings_button.isChecked())
        self.assertIs(w.current_page(), w.settings_page)
        self.assertTrue(w.settings_page.isVisible())
        self.assertEqual((w.nav.currentRow(), w.nav.selectedItems()), (-1, []))  # one entry is marked
        self.assertTrue(w.page_title.isVisible())
        self.assertEqual((w.page_title.text(), w.page_line.text()),
                         ("Settings", "What TuxGear may change, when your profile loads, and the language."))
        self.assertEqual(w.settings_button.font().weight(), QFont.Weight.DemiBold)
        self.assertEqual({self.entry(w, i).name.font().weight() for i in range(2)}, {QFont.Weight.Normal})
        self.assertIs(self.select(w, 0), w.device_pages()[0])  # a device entry takes the mark back
        self.assertFalse(w.settings_button.isChecked())
        self.assertEqual(w.settings_button.font().weight(), QFont.Weight.Normal)
        self.assertFalse(w.page_title.isVisible())
        w.settings_button.click()
        w.settings_button.click()  # again: Settings stays, the button is not a toggle
        self.assertIs(w.current_page(), w.settings_page)
        self.assertTrue(w.settings_button.isChecked())
        with mock.patch.object(w.service, "refresh"):
            w.search_button.click()  # back to the device shown before
        self.assertIs(w.current_page(), w.device_pages()[0])
        self.assertEqual(w.nav.currentRow(), 0)
        self.assertFalse(w.settings_button.isChecked())
        self.assertEqual(w.settings_button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(w.settings_button.accessibleName(), "Settings")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        self.assertEqual((w.settings_button.text(), w.search_button.text()), ("Einstellungen", "Neu suchen"))
        w.settings_button.click()
        self.assertEqual((w.page_title.text(), w.page_line.text()),
                         ("Einstellungen", "Was TuxGear ändern darf, wann dein Profil geladen wird und welche Sprache gilt."))

    def test_settings_is_not_a_toggle(self):
        w, _ = self.mouse_window()
        self.select(w, 1)
        # A real double click: press and release, then the double click (a second press for a button), release.
        QTest.mouseClick(w.settings_button, Qt.MouseButton.LeftButton)
        QTest.mouseDClick(w.settings_button, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(w.settings_button, Qt.MouseButton.LeftButton)
        self.assertIs(w.current_page(), w.settings_page)
        self.assertTrue(w.settings_button.isChecked())
        rect = w.nav.visualItemRect(w.nav.item(1))
        QTest.mouseClick(w.nav.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())  # a device leaves Settings
        self.assertIs(w.current_page(), w.device_pages()[1])
        self.assertFalse(w.settings_button.isChecked())
        w.settings_button.click()
        with mock.patch.object(w.service, "refresh") as refresh:
            w.search_button.click()  # so does Search again: back to the selected device
        refresh.assert_called_once_with()
        self.assertIs(w.current_page(), w.device_pages()[1])
        self.assertEqual(w.nav.currentRow(), 1)
        self.assertFalse(w.settings_button.isChecked())
        w = self.make()
        w.show_readings([])
        w.settings_button.click()
        with mock.patch.object(w.service, "refresh"):
            w.search_button.click()  # no device: the search shows
        self.assertEqual(self.page_text(w), "Reading devices …")
        self.assertFalse(w.settings_button.isChecked())

    def test_tab_into_the_list_keeps_settings_open(self):
        w, _ = self.mouse_window()
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w))
        w.settings_button.click()
        for start, key, modifier in ((w.settings_button, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier),
                                     (w.settings_page.experimental, Qt.Key.Key_Backtab,
                                      Qt.KeyboardModifier.ShiftModifier)):
            with self.subTest(key=key):
                start.setFocus()
                QTest.keyClick(start, key, modifier)  # round to the device list
                self.assertIs(QApplication.focusWidget(), w.nav)
                self.assertIs(w.current_page(), w.settings_page)
                self.assertTrue(w.settings_button.isChecked())
                self.assertEqual(w.nav.selectedItems(), [])
        QTest.keyClick(w.nav, Qt.Key.Key_Down)  # an arrow key picks a device
        self.assertIs(w.current_page(), w.device_pages()[0])
        self.assertFalse(w.settings_button.isChecked())

    def themed(self):
        """TuxGear's look for this test; the app's own comes back afterwards."""
        from tuxgear import theme
        app = self.app
        before = (app.style().name(), app.font(), app.palette(), app.styleSheet())
        self.addCleanup(lambda: (app.setStyleSheet(before[3]), app.setPalette(before[2]), app.setFont(before[1]),
                                 QApplication.setStyle(before[0])))
        theme.apply(app)
        return theme

    def ring(self, w):
        """The colour in the middle of the list's top edge, where its ring is straight."""
        from PyQt6.QtGui import QColor
        return QColor(w.nav.grab().toImage().pixel(w.nav.width() // 2, 0)).name()

    def test_focus_ring_on_the_list_while_settings_is_open(self):
        theme = self.themed()
        w, _ = self.mouse_window()
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w))
        w.settings_button.click()
        w.settings_button.setFocus()
        colour = lambda: self.ring(w)
        unfocused = colour()
        QTest.keyClick(w.settings_button, Qt.Key.Key_Tab)  # round to the list: no entry is current
        self.assertIs(QApplication.focusWidget(), w.nav)
        self.assertTrue(w.nav.property("noCurrent"))
        self.assertEqual(colour(), theme.ACCENT.lower())  # the list itself shows where the focus is
        self.assertNotEqual(unfocused, theme.ACCENT.lower())
        QTest.keyClick(w.nav, Qt.Key.Key_Down)  # an arrow key picks a device, whose entry draws the ring
        self.assertIs(w.current_page(), w.device_pages()[0])
        self.assertFalse(w.nav.property("noCurrent"))
        self.assertEqual(colour(), unfocused)  # no second ring around the list

    def test_an_empty_device_list_takes_no_focus_and_draws_no_ring(self):
        theme = self.themed()
        w = self.make()  # "Reading devices …", as at every start
        w.resize(1100, 600)
        w.show()
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w))
        for name, show in (("loading", lambda: None), ("empty", lambda: w.show_readings([])),
                           ("error", lambda: w.show_error("boom"))):
            with self.subTest(name):
                show()
                self.app.processEvents()
                self.assertIsNot(QApplication.focusWidget(), w.nav)
                self.assertEqual(w.nav.focusPolicy(), Qt.FocusPolicy.NoFocus)
                self.assertNotIn(w.nav, self.tab_stops(w, w.search_button))
                self.assertNotEqual(self.ring(w), theme.ACCENT.lower())
        w.show_readings([reading()])
        self.assertIn(w.nav, self.tab_stops(w, w.search_button))  # entries again: a Tab stop again
        w.nav.setFocus()
        w.show_readings([])  # the list had the focus when it emptied
        self.assertIs(QApplication.focusWidget(), w.search_button)
        self.assertNotEqual(self.ring(w), theme.ACCENT.lower())
        w.show_readings([reading()])
        self.assertEqual(w.nav.focusPolicy(), Qt.FocusPolicy.StrongFocus)

    def space_above(self, settings, heading):
        """The extra space right above a section heading of `settings` (0 without a spacer)."""
        box = settings.layout()
        label = next(l for l in settings.findChildren(QLabel)
                     if l.property("role") == "section" and l.text() == heading)
        item = box.itemAt(box.indexOf(label) - 1)
        return item.spacerItem().sizeHint().height() if item.spacerItem() is not None else 0

    def test_sections_read_as_groups(self):
        w = self.audio_window()
        headset, mouse = w.device_pages()
        gap = window.theme.SECTION_GAP
        self.assertEqual([self.space_above(headset.settings, h) for h in ("Sound", "Microphone", "Lighting")],
                         [0, gap, gap])  # extra space above every section but the first
        self.assertEqual([self.space_above(mouse.settings, h) for h in ("Sensitivity (DPI)", "Buttons")], [0, gap])
        self.select(w, 0)
        settings = headset.settings

        def under(heading, label):  # from the bottom of a heading to the top of the first label under it
            find = lambda text: next(l for l in settings.findChildren(QLabel) if l.text() == text)
            top = find(label).mapTo(settings, QPoint()).y()
            return top - find(heading).mapTo(settings, QPoint(0, find(heading).height())).y()
        self.assertEqual(under("Sound", "Surround"), under("Microphone", "Hear your own voice"))
        self.discover_bases([])  # the base is gone: Sound is the only section, without space above it
        self.assertEqual(self.space_above(w.device_pages()[0].settings, "Sound"), 0)

    def test_sidebar_texts_line_up(self):
        from tuxgear import theme
        app = self.app
        before = (app.style().name(), app.font(), app.palette(), app.styleSheet())
        self.addCleanup(lambda: (app.setStyleSheet(before[3]), app.setPalette(before[2]), app.setFont(before[1]),
                                 QApplication.setStyle(before[0])))
        theme.apply(app)
        w, _ = self.mouse_window()
        sidebar = w.nav.parentWidget()
        x = lambda widget: widget.mapTo(sidebar, QPoint()).x()
        # a button draws its icon inside its border and padding, then its text after Qt's 4 px icon gap
        text_x = x(w.search_button) + theme.NAV_BORDER + theme.NAV_PAD_X + window.ICON_PX + window.ICON_GAP
        for row in range(w.nav.count()):
            entry = self.entry(w, row)
            self.assertEqual(x(entry.icon), x(w.search_button) + theme.NAV_BORDER + theme.NAV_PAD_X)
            self.assertEqual(x(entry.name), text_x)
        self.assertEqual(x(w.search_button), x(w.settings_button))

    def test_rescan_keeps_page_selection_and_details(self):
        w, mice = self.mouse_window()
        headset, mouse = w.device_pages()
        self.select(w, 1)
        mouse.details_button.click()
        spin, held = mouse.settings.dpi_box, mouse.settings.sliders[0][0]
        spin.setFocus()
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "12")  # typed, not sent yet
        held.setSliderDown(True)  # being dragged
        held_value = held.value()
        readings = [reading("A50 X", 82, charging=True, pid=0x0B0B, source="astro_a50x"),
                    reading(REF.name, 98, pid=0xC54D, source="hidpp")]
        for battery in (98, 91):  # the same readings, then new values
            with self.subTest(battery=battery):
                readings[1] = reading(REF.name, battery, pid=0xC54D, source="hidpp")
                w.show_readings(list(readings))
                mice.mice.emit([state(dpi=800, analog=profile().analog)])
                self.app.processEvents()
                self.assertEqual(w.device_pages(), [headset, mouse])
                self.assertIs(w.current_page(), mouse)
                self.assertEqual(w.nav.currentRow(), 1)
                self.assertTrue(mouse.details_open())
                self.assertEqual(self.entry(w, 1).percent.text(), f"{battery} %")
                self.assertEqual(spin.lineEdit().text(), "12")
                self.assertTrue(held.isSliderDown())
                self.assertEqual(held.value(), held_value)
        held.setSliderDown(False)

    def test_selected_device_removed(self):
        w = self.make()
        a, b = reading("A", 1, pid=1), reading("B", 2, pid=2)
        self.shown(w, [a, b])
        self.select(w, 1)
        w.show_readings([a])
        self.assertIs(w.current_page(), w.device_pages()[0])
        self.assertEqual(w.nav.currentRow(), 0)
        w.show_readings([])
        self.assertEqual(w.nav.count(), 0)
        self.assertEqual(self.page_text(w), NO_DEVICE)
        w.show_readings([a, b])
        self.assertIs(w.current_page(), w.device_pages()[0])
        w.settings_button.click()
        w.show_readings([b])  # a selected Settings entry stays selected
        self.assertIs(w.current_page(), w.settings_page)
        self.assertEqual((w.nav.currentRow(), w.nav.selectedItems()), (-1, []))
        w.show_readings([])
        self.assertIs(w.current_page(), w.settings_page)
        self.assertTrue(w.settings_button.isChecked())

    def test_same_name_two_entries(self):
        w, mice = self.with_mouse()
        two = [reading(REF.name, 50, pid=0xC54D, source="hidpp"), reading(REF.name, 60, pid=0xC54D, source="hidpp")]
        self.shown(w, two)
        mice.mice.emit([state(), state(ref=replace(REF, unit_id="other", dev=2))])
        self.assertEqual(self.entries(w), [(REF.name, "50 %"), (f"{REF.name} (2)", "60 %")])
        first, second = w.device_pages()
        self.assertIs(self.select(w, 1), second)
        w.show_readings(two)  # a rescan keeps both pages and the selection
        self.assertEqual(w.device_pages(), [first, second])
        self.assertEqual(w.nav.currentRow(), 1)

    def test_long_name_keeps_percent_visible(self):
        w = self.make()
        name = ("Logitech Very Long Wireless Device Name " * 4)[:120]
        self.shown(w, [reading(name, 60)], width=window.MIN_WIDTH, height=window.MIN_HEIGHT)
        entry = self.entry(w, 0)
        self.assertEqual(entry.percent.text(), "60 %")
        self.assertGreaterEqual(entry.percent.width(), entry.percent.sizeHint().width())
        self.assertTrue(entry.name.text().endswith("…"))
        self.assertLessEqual(entry.name.fontMetrics().horizontalAdvance(entry.name.text()), entry.name.width())
        self.assertEqual(entry.toolTip(), name)
        self.assertEqual(w.nav.horizontalScrollBar().maximum(), 0)
        self.assertEqual(w.width(), window.MIN_WIDTH)

    def test_long_name_does_not_widen_window(self):
        w = self.make()
        w.resize(window.MIN_WIDTH, window.MIN_HEIGHT)
        w.show()
        self.app.processEvents()
        size = w.size()
        long_name = "Logitech " + "Very Long Wireless Device Name " * 10 + "X" * 120
        (page,) = self.shown(w, [reading(long_name, 60)], width=window.MIN_WIDTH, height=window.MIN_HEIGHT)
        self.assertEqual(w.size(), size)
        area = self.area(w)
        self.assertLessEqual(page.width(), area.viewport().width())
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
        self.assertLess(page.fontMetrics().horizontalAdvance(page.title()), page.width())
        self.assertEqual(page.header.toolTip(), long_name)

    def test_fifty_devices_scroll_in_the_sidebar(self):
        w = self.make()
        w.resize(window.MIN_WIDTH, window.MIN_HEIGHT)
        w.show()
        self.app.processEvents()
        height = w.height()
        pages_ = self.shown(w, [reading(f"Device {i}", i, pid=i) for i in range(50)], width=window.MIN_WIDTH,
                            height=window.MIN_HEIGHT)
        self.assertEqual(len(pages_), 50)
        self.assertGreater(w.nav.verticalScrollBar().maximum(), 0)
        self.assertEqual(w.nav.horizontalScrollBar().maximum(), 0)
        self.assertEqual(w.height(), height)
        self.assertTrue(w.search_button.isVisible() and w.settings_button.isVisible())  # below the list, not pushed out

    def test_minimum_size_holds_the_sidebar_and_one_page(self):
        w = self.make()
        self.shown(w, [reading("A", 1, pid=1)], width=window.MIN_WIDTH, height=window.MIN_HEIGHT)
        self.assertEqual(w.minimumSize().width(), window.MIN_WIDTH)
        self.assertEqual(w.minimumSize().height(), window.MIN_HEIGHT)
        self.assertEqual(window.MIN_WIDTH, window.theme.SIDEBAR_WIDTH + 2 * window.theme.PAD + 440)
        self.assertGreaterEqual(self.area(w).width(), 440)

    def test_states_loading_empty_error_still_work_and_german(self):
        w = self.make()
        w.show_loading()
        self.assertEqual(self.page_text(w), "Reading devices …")
        w.show_readings([reading()])
        w.show_readings([])
        self.assertEqual(w.device_pages(), [])
        self.assertEqual(self.page_text(w), NO_DEVICE)
        w.show_error("boom")
        self.assertEqual(self.page_text(w), "Scan failed: boom\nTry again with Search again.")
        self.assertNotIn("No data", self.page_text(w))

        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        self.assertEqual(w.windowTitle(), "TuxGear")
        w.show_loading()
        self.assertEqual(self.page_text(w), "Lese Geräte …")
        w.show_readings([])
        self.assertEqual(self.page_text(w),
                         "Kein Logitech-Gerät gefunden. Gerät anschließen oder „tuxgear probe“ ausführen.")
        w.show_error("boom")
        self.assertEqual(self.page_text(w), "Suche fehlgeschlagen: boom\nMit Neu suchen erneut versuchen.")
        (page,) = self.shown(w, [reading(percent=None, status="no_permission")])
        self.assertEqual(sorted(self.rows(page)), ["Prüfstufe", "Quelle", "USB-ID"])
        self.assertEqual(page.header.status.text(), "keine Berechtigung")
        for text in ("Overview", "Audio", "Pages", "Status", "Battery, status and settings of each connected device.",
                     "Surround profiles of the A50 X and programs that keep their output.",
                     "Try again with Refresh.", "Apply the profile when the mouse connects"):
            self.assertNotIn(text, i18n.STRINGS)  # texts of the removed pages and buttons are gone

    def test_search_again_refreshes(self):
        w = self.make()
        with mock.patch.object(w.service, "refresh") as refresh:
            w.show()
            w.search_button.click()
            QTest.keyClick(w.search_button, Qt.Key.Key_Return)
            QTest.keyClick(w.search_button, Qt.Key.Key_Space)
            self.assertEqual(refresh.call_count, 3)
            self.assertEqual(self.page_text(w), "Reading devices …")
            w.show_error("boom")
            w.search_button.click()
            self.assertEqual(self.page_text(w), "Reading devices …")  # retry from the error page shows progress
            w.show_readings([reading("Headset", 33)])
            page = w.device_pages()[0]
            w.search_button.click()
            self.assertIs(w.current_page(), page)  # pages stay visible while searching
            self.assertEqual(w.device_pages(), [page])
            self.assertTrue(page.isVisible())
        self.assertEqual(w.search_button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(w.search_button.accessibleName(), "Search again")
        self.assertEqual(w.search_button.text(), "Search again")

    def test_close_hides_instead_of_quitting(self):
        w = self.make()
        w.show()
        event = QCloseEvent()
        w.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertFalse(w.isVisible())
        w.show()
        w.quitting = True
        event = QCloseEvent()
        event.ignore()
        w.closeEvent(event)
        self.assertTrue(event.isAccepted())

    def test_pages_not_clipped_under_breeze(self):
        if "Breeze" not in QStyleFactory.keys():
            self.skipTest("Breeze style not installed")
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        QApplication.setStyle("Breeze")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        pages_ = self.shown(w, [reading("A50 X", None, status="no_response", pid=1),
                                reading("MX Master 3S", 94, charging=True, pid=2)], width=window.MIN_WIDTH,
                            height=window.MIN_HEIGHT)
        for row, p in enumerate(pages_):
            self.select(w, row)
            p.details_button.click()
            self.app.processEvents()
            values = [p.header.status] + [v for v in self.rows(p).values() if isinstance(v, QLabel)]
            if row == 0:
                values.append(next(l for l in p.findChildren(QLabel) if l.text().startswith("Das Gerät")))
            for value in values:
                longest = max(value.text().split(), key=value.fontMetrics().horizontalAdvance)
                self.assertGreaterEqual(value.width(), value.fontMetrics().horizontalAdvance(longest), value.text())
                self.assertLessEqual(value.heightForWidth(value.width()), value.height(), value.text())
            form = p.details.layout()
            self.assertEqual(form.fieldGrowthPolicy(), form.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        bar = pages_[1].findChild(QProgressBar)
        self.assertGreaterEqual(bar.width(), bar.minimumSizeHint().width())

    def test_sidebar_buttons_and_page_buttons(self):
        # the page's own part (glyph, detail values) is in tests/test_device_page.py
        w = self.make()
        (page,) = self.shown(w, [reading("Mouse", 50)])
        self.assertEqual(set(self.area(w).findChildren(QAbstractButton)), {page.details_button})
        for button in (w.search_button, w.settings_button):
            self.assertIs(button.window(), w)
            self.assertTrue(button.focusPolicy() & Qt.FocusPolicy.TabFocus)
            self.assertGreater(button.y(), w.nav.y())  # under the device list

    def test_error_text_can_be_selected_for_a_bug_report(self):
        w = self.make()
        for label in (w._scan_error, w._error):
            self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
            self.assertTrue(label.wordWrap())

    def tab_stops(self, w, start=None):
        """The Tab order from `start` (the nav) round to it, as Qt's Tab walks it."""
        start = start or w.nav
        chain, widget = [], start
        for _ in range(300):
            if (widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isEnabled() and widget.isVisible()
                    and widget.focusProxy() is None):  # Qt's Tab skips a widget that forwards its focus
                chain.append(widget)
            widget = widget.nextInFocusChain()
            if widget is start:
                return chain
        self.fail("focus chain does not cycle")

    def test_keyboard_path_and_page_keys_scroll_the_page(self):
        w = self.make()
        (page,) = self.shown(w, [reading()])
        # without a mouse: only the details toggle; then the sidebar's buttons
        self.assertEqual(self.tab_stops(w), [w.nav, page.details_button, w.search_button, w.settings_button])
        w.settings_button.click()
        self.assertEqual(self.tab_stops(w)[:2], [w.nav, w.settings_page.experimental])
        self.assertEqual(self.tab_stops(w)[-2:], [w.search_button, w.settings_button])

        w = self.make()
        (page,) = self.shown(w, [reading("Mouse", 40)], width=window.MIN_WIDTH, height=window.MIN_HEIGHT)
        page.setMinimumHeight(2000)  # taller than the window
        self.app.processEvents()
        bar = self.area(w).verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        QTest.keyClick(w.search_button, Qt.Key.Key_PageDown)
        self.assertGreater(bar.value(), 0)
        down = bar.value()
        QTest.keyClick(w.search_button, Qt.Key.Key_PageDown)
        QTest.keyClick(w.search_button, Qt.Key.Key_PageUp)
        self.assertEqual(bar.value(), down)
        QTest.keyClick(w.search_button, Qt.Key.Key_End)
        self.assertEqual(bar.value(), bar.maximum())
        QTest.keyClick(w.search_button, Qt.Key.Key_Home)
        self.assertEqual(bar.value(), 0)
        QTest.keyClick(w, Qt.Key.Key_End)  # also without focus on the button
        self.assertEqual(bar.value(), bar.maximum())

    def test_other_keys_are_not_swallowed(self):
        w = self.make()
        self.shown(w, [reading()])
        for key in (Qt.Key.Key_PageDown, Qt.Key.Key_A):
            event = QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
            w.keyPressEvent(event)
            self.assertEqual(event.isAccepted(), key == Qt.Key.Key_PageDown, key)
        w.settings_button.click()  # the Settings page does not scroll: the key goes on
        event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_PageDown, Qt.KeyboardModifier.NoModifier)
        w.keyPressEvent(event)
        self.assertFalse(event.isAccepted())

    def test_failed_scan_keeps_pages_visible_with_error_above(self):
        w = self.make()
        pages_ = self.shown(w, [reading("Mouse", 40, pid=1), reading("Headset", 70, pid=2)])
        w.service.failed.emit("timeout")
        self.app.processEvents()
        self.assertEqual(w.device_pages(), pages_)
        self.assertIs(w.current_page(), pages_[0])
        self.assertTrue(pages_[0].isVisible())
        self.assertTrue(w._scan_error.isVisible())
        self.assertEqual(w._scan_error.text(), "Scan failed: timeout\nTry again with Search again.")
        with mock.patch.object(w.service, "refresh"):
            w.search_button.click()
        self.assertIs(w.current_page(), pages_[0])  # retry keeps the pages
        w.show_readings([reading("Mouse", 41, pid=1)])
        self.assertFalse(w._scan_error.isVisible())
        w.show_error("x" * 500)  # a long reason wraps instead of widening the window
        self.app.processEvents()
        self.assertEqual(w.width(), 1100)

        w = self.make()
        w.show()
        w.service.failed.emit("timeout")  # first scan failed: nothing to keep, the error page explains
        self.assertEqual(self.page_text(w), "Scan failed: timeout\nTry again with Search again.")
        self.assertFalse(w._scan_error.isVisible())

        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        self.shown(w, [reading("Mouse", 40)])
        w.show_error("timeout")
        self.assertEqual(w._scan_error.text(), "Suche fehlgeschlagen: timeout\nMit Neu suchen erneut versuchen.")
        self.assertIs(w.current_page(), w.device_pages()[0])

    def test_a_failed_scan_without_devices_shows_wherever_the_error_page_is_not_shown(self):
        w = self.make()
        w.resize(1100, 600)
        w.show()
        w.show_readings([])
        w.settings_button.click()
        w.service.failed.emit("timeout")  # Settings open, no device: the strip says it
        self.app.processEvents()
        self.assertIs(w.current_page(), w.settings_page)
        self.assertTrue(w._scan_error.isVisible())
        self.assertEqual(w._scan_error.text(), "Scan failed: timeout\nTry again with Search again.")
        with mock.patch.object(w.service, "refresh"):
            w.search_button.click()  # a new search: the old failure goes
        self.assertEqual(self.page_text(w), "Reading devices …")
        self.assertFalse(w._scan_error.isVisible())
        w.service.failed.emit("timeout")
        self.assertEqual(self.page_text(w), "Scan failed: timeout\nTry again with Search again.")
        self.assertFalse(w._scan_error.isVisible())  # the error page says it, once
        w.settings_button.click()
        self.assertTrue(w._scan_error.isVisible())
        w.show_readings([])
        self.assertFalse(w._scan_error.isVisible())

    def test_errors_above_pages(self):
        w, mice = self.mouse_window()
        w.service.failed.emit("timeout")
        mice.discover_failed.emit("The mouse is not reachable ([Errno 32] Broken pipe).")
        self.app.processEvents()
        for pick in (lambda: self.select(w, 0), lambda: self.select(w, 1), w.settings_button.click):
            pick()
            self.app.processEvents()
            for strip in (w._scan_error, w.mouse_error):
                self.assertTrue(strip.isVisible())
                self.assertLess(strip.y(), w.pages.y())

    def test_scanned_signal_shows_readings(self):
        w = self.make()
        w.service.scanned.emit([reading("Headset", 33)])
        self.assertEqual(w.device_pages()[0].findChild(QProgressBar).text(), "33 %")
        self.assertEqual(self.entry(w, 0).percent.text(), "33 %")

    # --- sidebar, device pages, mouse settings --------------------------------------------------

    def test_mouse_without_reading_gets_own_page(self):
        w, mice = self.with_mouse()
        self.shown(w, [])
        mice.mice.emit([state()])
        self.assertEqual(self.entries(w), [(REF.name, "–")])
        self.assertEqual(w.nav.item(0).data(Qt.ItemDataRole.AccessibleTextRole), f"{REF.name}, No battery reported")
        self.assertEqual(w.current_page().kind, "mouse")

    def test_two_mice_same_name_two_pages(self):
        w, mice = self.with_mouse()
        other = replace(REF, unit_id="11223344")
        self.shown(w, [])
        mice.mice.emit([state(), state(ref=other)])
        self.assertEqual([t for t, _ in self.entries(w)], [REF.name, f"{REF.name} (2)"])
        pages = w.device_pages()
        self.select(w, 1)
        w.show_readings([])
        self.assertEqual(w.device_pages(), pages)
        self.assertIs(w.current_page(), pages[1])

    def test_mouse_matched_by_unit_id_not_name(self):
        w, mice = self.with_mouse()
        r = replace(reading("PRO X2 SUPERSTRIKE", 80, source="hidpp"), unit_id=REF.unit_id)
        self.shown(w, [r])
        mice.mice.emit([state(ref=replace(REF, name="Logitech X2 SUPERSTRIKE"))])
        pages = w.device_pages()
        self.assertEqual(len(pages), 1)
        self.assertEqual((pages[0].kind, pages[0].key), ("mouse", REF.unit_id))
        self.assertEqual(self.entries(w), [("PRO X2 SUPERSTRIKE", "80 %")])

    def test_device_name_markup_shown_literally(self):
        w = self.make()
        self.shown(w, [reading("<b>G&amp;</b>", 50)])
        self.assertEqual(self.entry(w, 0).name.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(self.entry(w, 0).name.text(), "<b>G&amp;</b>")
        self.assertEqual(w.current_page().header.name.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(w.current_page().header.name.text(), "<b>G&amp;</b>")

    def mouse_window(self, store_profiles=(), active=None, width=1100, height=600):
        w, mice = self.with_mouse()
        for p in store_profiles:
            mice.store.put(REF.unit_id, p)
        if active:
            mice.store.set_active(REF.unit_id, active)
        self.shown(w, [reading("A50 X", 82, charging=True, pid=0x0B0B, source="astro_a50x"),
                       reading(REF.name, 98, pid=0xC54D, source="hidpp")], width=width, height=height)
        mice.mice.emit([state()])
        self.app.processEvents()
        return w, mice

    def discover_bases(self, bases):
        self.bases[:] = bases
        found = []
        self.headsets.headsets.connect(found.append)
        self.headsets.discover()
        self.assertTrue(wait_for(self.app, lambda: found))
        self.headsets.headsets.disconnect(found.append)
        self.app.processEvents()

    def headset_window(self, width=1100, height=600):
        w, mice = self.mouse_window(width=width, height=height)
        self.discover_bases([BASE])
        return w, mice

    def test_sidebar_shows_the_product_name_and_the_real_version(self):
        from tuxgear import __version__
        w = self.make()
        texts = {l.objectName(): l.text() for l in w.findChildren(QLabel) if l.objectName()}
        self.assertEqual(texts["wordmark"], "TuxGear")
        self.assertEqual(texts["tagline"], "Logitech devices on Linux")
        self.assertEqual(texts["version"], f"Version {__version__}")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        texts = {l.objectName(): l.text() for l in self.make().findChildren(QLabel) if l.objectName()}
        self.assertEqual(texts["tagline"], "Logitech-Geräte unter Linux")

    def test_with_the_theme_each_page_fits_at_1280x720_and_the_smallest_size(self):
        self.themed()
        for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
            for size in ((1280, 720), (window.MIN_WIDTH, window.MIN_HEIGHT)):
                with self.subTest(lang=lang, size=size):
                    os.environ["LC_ALL"] = lang
                    w = self.audio_window(*size)
                    for row, page in enumerate(w.device_pages()):
                        self.select(w, row)
                        page.details_button.click()
                        for _ in range(20):  # a rearranged option row reaches the outer layouts one pass per level
                            self.app.processEvents()
                        self.assertEqual(self.area(w).horizontalScrollBar().maximum(), 0)
                        self.fits(page)
                    self.fits(w.nav)

    def test_profiles_page_gone(self):
        w, _ = self.mouse_window(store_profiles=[profile(name="Game")])
        self.assertFalse(hasattr(w, "profiles_page"))
        self.assertNotIn("Profiles", [b.text() for b in w.findChildren(QAbstractButton)])
        w.settings_button.click()
        self.assertIsInstance(w.current_page(), pages.SettingsPage)
        self.assertNotIn("Not available yet.", i18n.STRINGS)

    def swap_readings(self, w, battery=91):
        w.show_readings([reading("A50 X", 80, pid=0x0B0B, source="astro_a50x"),
                         reading(REF.name, battery, pid=0xC54D, source="hidpp")])

    def answer_dialog(self, during, finish):
        """Runs `during` once a modal dialog is open (inside its own event loop), then `finish(dialog)`."""
        def step():
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(10, step)
                return
            during()
            QTimer.singleShot(0, lambda: finish(QApplication.activeModalWidget() or dialog))
        QTimer.singleShot(10, step)

    def test_a_rescan_while_the_delete_question_is_open_changes_nothing_but_the_header(self):
        # the real nested event loop: the old header is deleted inside it; the dialog must survive
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Game")
        row = w.device_pages()[1].profile_row
        old_header = w.device_pages()[1].header
        self.answer_dialog(lambda: self.swap_readings(w), lambda d: d.button(QMessageBox.StandardButton.Yes).click())
        row.actions["delete"].menu().aboutToShow.emit()
        row.actions["delete"].menu().actions()[1].trigger()  # Work
        self.app.processEvents()
        self.assertIsNot(w.device_pages()[1].header, old_header)  # the header really was swapped
        self.assertIs(w.device_pages()[1].profile_row, row)
        self.assertEqual([p.name for p in mice.store.profiles(REF.unit_id)], ["Game"])

    def test_a_rescan_while_the_name_dialog_is_open_still_saves_the_profile(self):
        w, mice = self.mouse_window([profile(name="Game")])
        row = w.device_pages()[1].profile_row

        def type_name(dialog):
            dialog.setTextValue("Night")
            dialog.accept()
        self.answer_dialog(lambda: self.swap_readings(w), type_name)
        row.actions["new"].trigger()
        self.app.processEvents()
        self.assertEqual([p.name for p in mice.store.profiles(REF.unit_id)], ["Game", "Night"])
        self.assertEqual(row.message.text(), 'Saved as "Night". Pick it under Profile to use it.')

    def test_the_mouse_going_while_a_dialog_is_open_changes_nothing(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Game")
        row = w.device_pages()[1].profile_row
        before = mice.store.path.read_text()
        self.answer_dialog(lambda: mice.mice.emit([]), lambda d: d.button(QMessageBox.StandardButton.Yes).click())
        row.actions["delete"].menu().aboutToShow.emit()
        row.actions["delete"].menu().actions()[1].trigger()
        self.wait_rebuilt(w, lambda: w.device_pages()[1].profile_row is None)  # the page goes after the dialog
        self.assertEqual(mice.store.path.read_text(), before)
        self.assertEqual(mice.calls, [])

    def wait_rebuilt(self, w, done):
        self.assertTrue(wait_for(self.app, done))

    def type_night(self, dialog):
        dialog.setTextValue("Night")
        dialog.accept()

    def test_the_mouse_falling_silent_while_the_name_dialog_is_open_keeps_the_name(self):
        w, mice = self.mouse_window([profile(name="Game")])
        row = w.device_pages()[1].profile_row
        page = w.device_pages()[1]
        self.answer_dialog(lambda: mice.mice.emit([state(answering=False)]), self.type_night)
        row.actions["new"].trigger()
        self.assertEqual([p.name for p in mice.store.profiles(REF.unit_id)], ["Game", "Night"])
        self.assertTrue(wait_for(self.app, lambda: w.device_pages()[1] is not page))  # rebuilt once the dialog closed
        self.assertFalse(w.device_pages()[1].settings.isEnabled())

    def test_the_mouse_unplugged_while_the_name_dialog_is_open_saves_nothing(self):
        w, mice = self.mouse_window([profile(name="Game")])
        row = w.device_pages()[1].profile_row
        before = mice.store.path.read_text()
        self.answer_dialog(lambda: mice.mice.emit([]), self.type_night)
        row.actions["new"].trigger()
        self.assertFalse(row.message.isVisible())  # the row goes with its page: the window says it
        self.assertEqual(mice.store.path.read_text(), before)
        self.assertTrue(wait_for(self.app, lambda: w.device_pages()[1].profile_row is None))
        self.assertTrue(w.mouse_error.isVisible())  # still there after the page was built again
        self.assertEqual(w.mouse_error.text(), f"{REF.name} was disconnected meanwhile. Nothing was changed.")
        mice.mice.emit([state()])  # the mouse is back: the line is old news
        self.assertFalse(w.mouse_error.isVisible())

    def test_mouse_page_has_settings_headset_without_base_header_only(self):
        # the page's own layout is in tests/test_device_page.py; here: which reading gets the mouse, and rescans
        w, mice = self.mouse_window()
        headset, mouse = w.device_pages()
        self.assertIsInstance(headset, window.DevicePage)
        self.assertIsNone(headset.settings)
        self.assertIsNone(headset.profile_row)
        self.assertIsInstance(mouse.settings, MouseSettings)
        self.select(w, 1)
        self.assertTrue(mouse.settings.isVisible())
        self.assertEqual(mouse.header.findChild(QProgressBar).text(), "98 %")
        # a rescan with new values keeps the pages instead of rebuilding them
        w.show_readings([reading("A50 X", 81, pid=0x0B0B, source="astro_a50x"),
                         reading(REF.name, 97, pid=0xC54D, source="hidpp")])
        mice.mice.emit([state(dpi=800)])
        self.assertEqual(w.device_pages(), [headset, mouse])
        self.assertEqual(mouse.header.findChild(QProgressBar).text(), "97 %")
        self.assertEqual(mouse.settings.stage_group.buttons()[0].text(), "800 DPI")
        mice.mice.emit([])  # mouse gone: its page keeps the header only, and stays selected
        self.assertIsNone(w.device_pages()[1].settings)
        self.assertIs(w.current_page(), w.device_pages()[1])

    def test_keyboard_order_nav_profile_row_settings_details_search_settings(self):
        w, _ = self.mouse_window()
        headset, mouse = w.device_pages()
        self.assertEqual(self.tab_stops(w), [w.nav, headset.details_button, w.search_button, w.settings_button])
        self.select(w, 1)
        s = mouse.settings
        stops = [*s.stage_group.buttons(), s.add_button, s.remove_button, s.dpi_box, *s.lod_group.buttons(),
                 *(slider for sliders in s.sliders for slider in sliders)]
        stops = [x for x in stops if x.isVisible() and x.isEnabled()]  # hidden stages and Remove with one stage
        self.assertEqual(self.tab_stops(w), [w.nav, mouse.profile_row.combo, mouse.profile_row.menu_button, *stops,
                                             mouse.details_button, w.search_button, w.settings_button])
        self.assertIn(s.sliders[1][2], stops)  # down to the last slider of the second button
        # still true after a rescan swaps a header for new values
        w.show_readings([reading("A50 X", 80, pid=0x0B0B, source="astro_a50x"),
                         reading(REF.name, 90, pid=0xC54D, source="hidpp")])
        chain = self.tab_stops(w)
        self.assertEqual([x for x in chain if x in (w.nav, mouse.profile_row.combo, w.search_button)],
                         [w.nav, mouse.profile_row.combo, w.search_button])

    def test_mouse_errors_show_above_the_pages(self):
        w, mice = self.mouse_window()
        mice.discover_failed.emit("No permission to open the device. Install the udev rule, see README.")
        mice.store.path.write_text("[")
        with self.assertRaises(ProfileStoreError):
            mice.store.load()
        mice.store_error.emit("/home/u/.config/tuxgear/profiles.json: bad JSON")  # the load error at start
        label = w.mouse_error
        self.assertTrue(label.isVisible())
        self.assertTrue(label.wordWrap())
        self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
        self.assertIn("udev rule", label.text())
        self.assertIn("Profiles cannot be read: /home/u/.config/tuxgear/profiles.json: bad JSON.", label.text())
        self.assertLess(label.y(), w.pages.y())
        mice.mice.emit([state()])  # discovery worked again; the broken file is still broken
        self.assertNotIn("udev rule", label.text())
        self.assertIn("bad JSON", label.text())

    def test_failed_discovery_keeps_the_mouse_controls_and_shows_the_cause(self):
        w, mice = self.mouse_window()
        mouse = w.device_pages()[1]
        self.assertIsInstance(mouse.settings, MouseSettings)
        mice.discover_failed.emit("The mouse is not reachable ([Errno 32] Broken pipe).")
        self.app.processEvents()
        mouse = w.device_pages()[1]
        self.assertIsInstance(mouse.settings, MouseSettings)
        self.assertIsNotNone(mouse.profile_row.combo)
        self.assertTrue(w.mouse_error.isVisible())
        self.assertIn("Broken pipe", w.mouse_error.text())
        self.assertLess(w.mouse_error.y(), w.pages.y())

    def test_mouse_page_not_clipped_at_minimum_size_under_both_styles(self):
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        for style in ("Fusion", "Breeze"):
            if style not in QStyleFactory.keys():
                continue
            for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
                with self.subTest(style=style, lang=lang):
                    QApplication.setStyle(style)
                    os.environ["LC_ALL"] = lang
                    five = profile(dpi_stages=(400, 800, 1600, 3200, 25600), active_stage=0)
                    w, _ = self.mouse_window([five], active="Game", width=window.MIN_WIDTH,
                                             height=window.MIN_HEIGHT)
                    mouse = self.select(w, 1)
                    self.assertEqual(w.width(), window.MIN_WIDTH)
                    area = self.area(w)
                    self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                    self.assertLessEqual(mouse.geometry().right(), area.viewport().width())
                    self.assertGreaterEqual(mouse.width(), mouse.minimumSizeHint().width())
                    self.fits(mouse.settings)

    def test_rebuilt_pages_no_longer_listen_to_the_mouse_service(self):
        w, mice = self.mouse_window()
        old = w.device_pages()[1]
        settings, header = old.settings, old.header
        mice.mice.emit([])  # the mouse is gone: its page is rebuilt without settings
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(settings) and sip.isdeleted(header))
        # a slot on a deleted widget would raise (and abort the app under PyQt6)
        mice.changed.emit(state())
        mice.problem.emit(REF.unit_id, "late line")
        self.assertIsNone(w.device_pages()[1].settings)

    def test_experimental_flip_rebuilds_the_mouse_page_both_ways(self):
        errors = []
        hook = mock.patch("sys.excepthook", lambda *exc: errors.append(exc[1]))  # PyQt6 would abort instead
        hook.start()
        self.addCleanup(hook.stop)
        w, mice = self.mouse_window()
        for writable, signal in ((False, "mice"), (True, "mice"), (False, "changed"), (True, "changed")):
            with self.subTest(writable=writable, signal=signal):
                before = w.device_pages()[1]
                if signal == "mice":  # discovery after a rescan
                    mice.mice.emit([state(writable=writable)])
                else:  # read back after a write
                    mice.changed.emit(state(writable=writable))
                page = w.device_pages()[1]
                self.assertIsNot(page, before)  # a different set of controls needs a new page
                self.assertEqual(page.settings.add_button is not None, writable)
                self.assertEqual(page.untested_note is not None, not writable)  # the page says why, once
                self.assertEqual(page.allow_button is not None, not writable)
        self.assertEqual(errors, [])

    def test_allow_changes_turns_on_the_experimental_switch(self):
        w, mice = self.mouse_window()
        mice.mice.emit([state(writable=False)])
        page = self.select(w, 1)
        self.assertLess(self.tab_stops(w).index(page.allow_button), self.tab_stops(w).index(page.profile_row.combo))
        with mock.patch.object(w.service, "refresh") as refresh:  # the next scan finds the mouse writable
            page.allow_button.click()
        self.assertTrue(w.service.experimental)
        refresh.assert_called_once_with()
        self.assertTrue(w.settings_page.experimental.isChecked())  # the Settings page follows

    def test_allow_changes_rebuilds_with_selection(self):
        w, mice = self.mouse_window()
        mice.mice.emit([state(writable=False)])
        before = self.select(w, 1)
        with mock.patch.object(w.service, "refresh"):
            before.allow_button.click()
        mice.mice.emit([state()])  # discovery after the scan: the mouse is writable now
        self.app.processEvents()
        page = w.current_page()
        self.assertIsNot(page, before)
        self.assertIs(page, w.device_pages()[1])
        self.assertEqual(w.nav.currentRow(), 1)
        self.assertIsNone(page.allow_button)
        self.assertIsNotNone(page.settings.add_button)

    def test_allow_changes_by_keyboard_keeps_the_focus_on_the_rebuilt_page(self):
        w, mice = self.mouse_window()
        mice.mice.emit([state(writable=False)])
        before = self.select(w, 1)
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w))
        before.allow_button.setFocus()
        with mock.patch.object(w.service, "refresh"):
            QTest.keyClick(before.allow_button, Qt.Key.Key_Space)
        mice.mice.emit([state()])  # discovery after the scan: the mouse is writable, its page is built again
        self.app.processEvents()
        page = w.current_page()
        self.assertIsNot(page, before)
        self.assertIs(QApplication.focusWidget(), page.tab_chain()[0])  # not Search again
        self.assertIs(page.tab_chain()[0], page.profile_row.combo)

    def test_a_rebuilt_page_keeps_its_details_open_and_its_scroll_position(self):
        w, mice = self.mouse_window(height=window.MIN_HEIGHT)
        headset, mouse = w.device_pages()
        self.select(w, 1)
        mouse.details_button.click()
        self.app.processEvents()
        bar = self.area(w).verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        down = bar.value()
        mice.mice.emit([state(writable=False)])  # a structural change: the mouse page is built again
        self.app.processEvents()
        headset_now, mouse_now = w.device_pages()
        self.assertIsNot(mouse_now, mouse)
        self.assertIs(headset_now, headset)  # the other page was not touched
        self.assertTrue(mouse_now.details_open())
        self.assertFalse(headset_now.details_open())
        self.assertIs(w.current_page(), mouse_now)
        bar = self.area(w).verticalScrollBar()
        self.assertGreater(bar.value(), 0)
        self.assertEqual(bar.value(), min(down, bar.maximum()))  # the read-only page may be shorter

    def test_a_lift_off_level_without_a_choice_hides_the_row_and_back(self):
        w, mice = self.mouse_window()  # lift-off high
        self.assertTrue(w.device_pages()[1].settings.lod_group.buttons())
        for lod, signal in ((0, "changed"), (1, "changed"), (0, "mice"), (2, "mice")):
            with self.subTest(lod=lod, signal=signal):
                if signal == "mice":  # discovery after a rescan
                    mice.mice.emit([state(lod=lod)])
                else:  # read back after a write
                    mice.changed.emit(state(lod=lod))
                group = w.device_pages()[1].settings.lod_group
                if lod == 0:  # not offered: no row showing "medium" for it
                    self.assertEqual(group.buttons(), [])
                else:
                    self.assertEqual(group.checkedId(), lod)
        mice.changed.emit(state(lod=2, writable=False))
        self.assertEqual(w.device_pages()[1].settings._values["lod"].text(), "high")
        mice.changed.emit(state(lod=0, writable=False))  # read-only: no "low" value row either
        self.assertNotIn("lod", w.device_pages()[1].settings._values)

    def test_a_mouse_that_does_not_answer_keeps_its_page_with_controls_off(self):
        # the page's own part (line, disabled settings, German) is test_not_answering in tests/test_device_page.py
        w, mice = self.mouse_window([profile(name="Game")])
        hint = "The mouse does not answer. Switch it on or move it."
        mice.mice.emit([state(answering=False)])
        self.app.processEvents()
        mouse = w.device_pages()[1]
        self.assertIsNotNone(mouse.settings)
        self.assertFalse(mouse.settings.isEnabled())
        self.assertTrue(mouse.profile_row.combo.isEnabled())  # "Mouse profile" stays reachable
        self.assertIn(hint, [l.text() for l in mouse.findChildren(QLabel) if l.isVisibleTo(mouse)])
        mice.mice.emit([state()])  # back
        mouse = w.device_pages()[1]
        self.assertTrue(mouse.settings.isEnabled() and mouse.profile_row.combo.isEnabled())
        self.assertNotIn(hint, [l.text() for l in mouse.findChildren(QLabel)])

    def test_picking_the_active_profile_again_sends_nothing(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Work")
        box = w.device_pages()[1].profile_row.combo
        box.activated.emit(box.findText("Work"))  # `activated` fires on a re-pick too
        self.assertEqual(mice.calls, [])
        mice.store.set_active(REF.unit_id, None)
        box.activated.emit(0)  # "Mouse profile" again
        self.assertEqual(mice.calls, [])
        box.activated.emit(box.findText("Game"))
        self.assertEqual(mice.calls, [("activate", REF.unit_id, "Game")])

    def test_refused_profile_switch_puts_the_profile_combo_back(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Work")
        box = w.device_pages()[1].profile_row.combo
        box.setCurrentIndex(1)
        box.activated.emit(1)
        mice.problem.emit(REF.unit_id, 'Changing settings on this mouse needs "Allow changes on untested devices".')
        self.assertEqual(box.currentText(), "Work")  # the store still says Work; nothing was switched

    def test_wheel_over_the_profile_combo_scrolls_instead_of_switching_profiles(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Game")
        box = self.select(w, 1).profile_row.combo
        w.search_button.setFocus()
        self.assertEqual(box.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        event = QWheelEvent(QPointF(5, 5), QPointF(box.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                            False)
        QApplication.sendEvent(box, event)
        self.assertEqual(box.currentText(), "Game")
        self.assertEqual(mice.calls, [])

    # --- headset settings -----------------------------------------------------------------------

    def test_headset_sections_only_on_the_a50x_page_and_only_while_the_base_is_found(self):
        w, mice = self.headset_window()
        headset, mouse = w.device_pages()
        self.assertIsInstance(headset.settings, headset_tabs.HeadsetSettings)
        self.assertNotIsInstance(mouse.settings, headset_tabs.HeadsetSettings)
        self.assertTrue(headset.settings.isVisible())
        self.assertGreater(headset.settings.y(), headset.header.y())  # the sections sit below the header
        self.assertIsNone(headset.profile_row)
        # a rescan and a new discovery keep the settings
        settings = headset.settings
        readings = [reading("A50 X", 81, pid=0x0B0B, source="astro_a50x"),
                    reading(REF.name, 97, pid=0xC54D, source="hidpp")]
        w.show_readings(readings)
        self.discover_bases([BASE])
        self.assertIs(w.device_pages()[0].settings, settings)
        # another device of another source never gets them
        w.show_readings([readings[0], reading("Keyboard", 50, pid=1, source="kernel"), readings[1]])
        self.assertIsInstance(w.device_pages()[0].settings, headset_tabs.HeadsetSettings)
        self.assertIsNone(w.device_pages()[1].settings)
        # the base is gone: its page keeps the header only, and gets the settings back with the base
        self.discover_bases([])
        self.assertIsNone(w.device_pages()[0].settings)
        self.discover_bases([BASE])
        self.assertIsInstance(w.device_pages()[0].settings, headset_tabs.HeadsetSettings)

    def hc_window(self, source="headsetcontrol", pid=0x0A66):
        """One HeadsetControl headset (lights only) that is not allowed to change yet."""
        self.allowed = False
        w = self.make()
        self.headsets._experimental = lambda: self.allowed
        self.shown(w, [reading("G535", 80, pid=pid, source=source)])
        self.discover_bases(HC_REF)
        return w

    def test_headset_page_enables_when_changes_allowed(self):
        w = self.hc_window()
        before = self.select(w, 0)
        self.assertIsNotNone(before.allow_button)
        buttons = [b for g in before.settings.groups.values() for b in g.buttons()]
        self.assertTrue(buttons and not any(b.isEnabled() for b in buttons))
        with mock.patch.object(w.service, "refresh"):
            before.allow_button.click()
        self.allowed = True  # the next scan finds the headset allowed
        self.discover_bases(HC_REF)
        page = w.current_page()
        self.assertIsNot(page, before)
        self.assertEqual((w.nav.currentRow(), len(w.device_pages())), (0, 1))
        self.assertIsNone(page.allow_button)
        self.assertTrue(all(b.isEnabled() for g in page.settings.groups.values() for b in g.buttons()))

    def test_headset_state_attached_by_usb_id(self):
        w = self.hc_window(source="kernel", pid=0x0A66)
        (page,) = w.device_pages()
        self.assertIsInstance(page.settings, headset_tabs.HeadsetSettings)
        self.assertEqual(page.kind, "headset")

    def test_headset_sections_show_the_stored_value(self):
        w = self.make()
        self.headsets.store.set_headset_value(headset_service.HEADSET_KEY, "brightness", 75)
        self.shown(w, [reading("A50 X", 82, pid=0x0B0B, source="astro_a50x")])
        self.discover_bases([BASE])
        settings = w.device_pages()[0].settings
        self.assertEqual(settings.groups["brightness"].checkedId(), 75)
        self.assertEqual(settings.groups["sidetone"].checkedId(), -1)

    def test_a_rebuilt_headset_page_starts_from_the_confirmed_value(self):
        w = self.audio_window()
        settings = w.device_pages()[0].settings
        answers = []
        self.headsets.changed.connect(answers.append)
        settings.groups["sidetone"].button(2).click()
        self.assertTrue(wait_for(self.app, lambda: answers))
        self.audio.tools.discard("pactl")  # the Sound section goes: the page is built again, the base stays
        refreshed(self.app, self.sound)
        self.assertIsNot(w.device_pages()[0].settings, settings)
        settings = w.device_pages()[0].settings
        self.assertEqual(settings.groups["sidetone"].checkedId(), 2)
        self.assertEqual(settings.values["sidetone"].text(),
                         "The base station does not report this value. Shown is the value last set in TuxGear.")

    def test_keyboard_order_nav_headset_sections_details_search_settings(self):
        w, _ = self.headset_window()
        headset, mouse = w.device_pages()
        headset_stops = [b for g in ("sidetone", "noise_gate", "brightness")
                         for b in headset.settings.groups[g].buttons()]
        chain = self.tab_stops(w)
        # one section after the other in the same page, then the sidebar's buttons
        self.assertEqual(chain, [w.nav, *headset_stops, headset.details_button, w.search_button, w.settings_button])

    def test_headset_page_not_clipped_at_minimum_size_under_both_styles(self):
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        for style in ("Fusion", "Breeze"):
            if style not in QStyleFactory.keys():
                continue
            for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
                with self.subTest(style=style, lang=lang):
                    QApplication.setStyle(style)
                    os.environ["LC_ALL"] = lang
                    w, _ = self.headset_window(width=window.MIN_WIDTH, height=window.MIN_HEIGHT)
                    self.headsets.store.set_headset_value(headset_service.HEADSET_KEY, "sidetone", 3)
                    self.discover_bases([BASE])  # one value known (with the hint), one unknown
                    self.assertEqual(w.width(), window.MIN_WIDTH)
                    area = self.area(w)
                    self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                    headset = w.device_pages()[0]
                    self.assertLessEqual(headset.geometry().right(), area.viewport().width())
                    self.assertGreaterEqual(headset.width(), headset.minimumSizeHint().width())
                    self.fits(headset.settings)

    def test_rebuilt_pages_no_longer_listen_to_the_headset_service(self):
        w, _ = self.headset_window()
        settings = w.device_pages()[0].settings
        self.discover_bases([])  # the base is gone: its page is rebuilt without settings
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(settings))
        # a slot on a deleted widget would raise (and abort the app under PyQt6)
        self.headsets.changed.emit(headset_service.HeadsetState(BASE, 3, 50))
        self.headsets.problem.emit(BASE.node, "late line")
        self.assertIsNone(w.device_pages()[0].settings)

    # --- Sound section ------------------------------------------------------------------------

    def audio_window(self, width=1100, height=600, profiles=1):
        """A50 X (base found, sound available with `profiles` surround profiles, Atmos first) and a mouse."""
        store = make_store(self)
        self.wav = add_atmos(self, store, profiles)
        self.audio = FakeAudio()
        self.sound = sound_service(self, store, self.audio)
        mice = FakeMice(store)
        w = self.make(mice, self.sound)
        self.shown(w, [reading("A50 X", 82, charging=True, pid=0x0B0B, source="astro_a50x"),
                       reading(REF.name, 98, pid=0xC54D, source="hidpp")], width=width, height=height)
        mice.mice.emit([state()])
        self.discover_bases([BASE])
        refreshed(self.app, self.sound)
        for _ in range(3):  # the bands go to one row after the first layout pass, then the scroll bar may go
            self.app.processEvents()
        return w

    def section_texts(self, settings):
        return [l.text() for l in settings.findChildren(QLabel) if l.property("role") == "section"] if settings else []

    def g535_window(self, readings):
        """Only a G535 plugged in (sound available for it) with the given readings."""
        store = make_store(self)
        add_atmos(self, store)
        self.audio = FakeAudio()
        self.audio.sinks = [G535, EQ_NODE, SPEAKERS]
        self.sound = sound_service(self, store, self.audio)
        w = self.make(FakeMice(store), self.sound)
        self.shown(w, readings)
        refreshed(self.app, self.sound)
        self.app.processEvents()
        return w

    def test_sound_section_on_page_with_target_ids(self):
        w = self.g535_window([reading("G535 Gaming Headset", 70, pid=0x0A87, source="headsetcontrol"),
                              reading("Other", 50, pid=0xC54D, source="hidpp")])
        pages = {p.reading.name: p for p in w.device_pages()}
        self.assertEqual(len(pages), 2)
        self.assertEqual(self.section_texts(pages["G535 Gaming Headset"].settings)[:1], ["Sound"])
        self.assertNotIn("Sound", self.section_texts(pages["Other"].settings))

    def test_sound_page_for_headset_without_reading(self):
        w = self.g535_window([])
        (page,) = w.device_pages()
        self.assertEqual((page.reading.name, page.kind, status_text(page.reading)), ("G535", "headset",
                                                                                     "No battery reported"))
        self.assertEqual(self.section_texts(page.settings), ["Sound"])

    def test_sound_page_kept_on_rescan(self):
        w = self.g535_window([])
        page, area = w.device_pages()[0], w.pages.currentWidget()
        refreshed(self.app, self.sound)
        self.app.processEvents()
        self.assertIs(w.device_pages()[0], page)
        self.assertIs(w.pages.currentWidget(), area)
        self.assertEqual(len(w.device_pages()), 1)

    def test_a50x_sound_needs_no_placeholder_page(self):
        w = self.audio_window()
        self.assertEqual(len(w.device_pages()), 2)

    def test_sound_section_comes_first_on_the_a50x_page_while_sound_is_available(self):
        w = self.audio_window()
        headset, mouse = w.device_pages()
        self.assertEqual(self.section_texts(headset.settings), ["Sound", "Microphone", "Lighting"])
        self.assertNotIn("Sound", self.section_texts(mouse.settings))
        settings = headset.settings
        self.sound.set_gain(0, 1.0)  # a new state with the same outputs keeps the page
        self.app.processEvents()
        self.assertIs(w.device_pages()[0].settings, settings)
        self.audio.tools.discard("pactl")  # no longer available: the page is built without the section
        refreshed(self.app, self.sound)
        self.assertEqual(self.section_texts(w.device_pages()[0].settings), ["Microphone", "Lighting"])
        self.audio.tools.add("pactl")
        refreshed(self.app, self.sound)
        self.assertEqual(self.section_texts(w.device_pages()[0].settings), ["Sound", "Microphone", "Lighting"])
        self.discover_bases([])  # the base is gone, the sound still works
        self.assertEqual(self.section_texts(w.device_pages()[0].settings), ["Sound"])
        self.assertNotIn("Sound", self.section_texts(w.device_pages()[1].settings))

    def test_a_changed_profile_list_rebuilds_the_surround_row(self):
        w = self.audio_window()
        sonic = self.wav.with_name("second.wav")
        sonic.write_bytes(wav())
        self.sound.add_profile("Windows Sonic", str(sonic))
        self.app.processEvents()
        tab = w.device_pages()[0].settings.sound_tab
        self.assertEqual([b.text() for b in tab.outputs.buttons()], ["Dolby Atmos", "Windows Sonic", "EQ only", "Off"])

    def test_keyboard_order_nav_sound_section_controls(self):
        w = self.audio_window()
        settings = w.device_pages()[0].settings
        tab, chain = settings.sound_tab, self.tab_stops(w)
        outputs = [b for b in tab.outputs.buttons() if b in chain]  # an exclusive group is one Tab stop or more
        self.assertTrue(outputs)
        expected = [w.nav, *outputs, tab.setup_button, tab.presets.checkedButton()]
        self.assertEqual(chain[:len(expected)], expected)

    def test_sound_section_not_clipped_under_both_styles(self):
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        for style in ("Fusion", "Breeze"):
            if style not in QStyleFactory.keys():
                continue
            for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
                for size in ((window.MIN_WIDTH, window.MIN_HEIGHT), (900, 600), (1400, 800)):
                    with self.subTest(style=style, lang=lang, size=size):
                        QApplication.setStyle(style)
                        os.environ["LC_ALL"] = lang
                        w = self.audio_window(*size)
                        self.assertEqual(w.width(), size[0])
                        area = self.area(w)
                        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                        page = w.current_page()
                        self.assertLessEqual(page.geometry().right(), area.viewport().width())
                        self.assertGreaterEqual(page.width(), page.minimumSizeHint().width())
                        self.fits(page.settings.sound_tab)

    def test_many_surround_profiles_fit_the_page(self):
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        for style in ("Fusion", "Breeze"):
            if style not in QStyleFactory.keys():
                continue
            for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
                for profiles in (4, 5):
                    for size in ((window.MIN_WIDTH, window.MIN_HEIGHT), (1100, 600)):
                        with self.subTest(style=style, lang=lang, profiles=profiles, size=size):
                            QApplication.setStyle(style)
                            os.environ["LC_ALL"] = lang
                            w = self.audio_window(*size, profiles=profiles)
                            page = w.current_page()
                            self.assertEqual(len(page.settings.sound_tab.outputs.buttons()), profiles + 2)
                            area = self.area(w)
                            self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                            self.assertLessEqual(page.geometry().right(), area.viewport().width())

    # --- "Set up surround" dialog ---------------------------------------------------------------

    def test_setup_surround_opens_dialog(self):
        w = self.audio_window()
        tab = w.device_pages()[0].settings.sound_tab
        dialog = w.surround_dialog
        self.assertFalse(dialog.isVisible())
        tab.setup_button.click()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.isModal())  # the window stays usable beside it
        self.assertEqual(dialog.windowTitle(), "Set up surround")
        self.assertIs(dialog.findChild(QScrollArea).widget(), w.sound_page)  # it scrolls when small
        dialog.hide()
        tab.setup_button.click()  # shown again: the same dialog, not a second one
        self.assertIs(w.surround_dialog, dialog)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(len(w.findChildren(QDialog)), 1)
        w.close()  # to the tray: the dialog goes with the window
        self.assertFalse(dialog.isVisible())
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        self.assertEqual(self.audio_window().surround_dialog.windowTitle(), "Raumklang einrichten")

    def test_surround_dialog_cannot_be_narrowed_below_its_content(self):
        w = self.audio_window()
        w.show_surround_setup()
        dialog, page = w.surround_dialog, w.sound_page
        dialog.resize(100, 300)
        for _ in range(3):
            self.app.processEvents()
        self.assertGreater(dialog.width(), 100)
        self.assertGreaterEqual(page.width(), page.minimumSizeHint().width())
        self.fits(page)

    def test_surround_dialog_hides_when_sound_goes(self):
        errors = []
        hook = mock.patch("sys.excepthook", lambda *exc: errors.append(exc[1]))  # PyQt6 would abort instead
        hook.start()
        self.addCleanup(hook.stop)
        w = self.audio_window()
        w.show_surround_setup()
        self.assertTrue(w.surround_dialog.isVisible())
        self.audio.errors["pactl"] = subprocess.CalledProcessError(1, ["pactl"], "", "Connection refused\n")
        refreshed(self.app, self.sound)  # a failed refresh is no answer: the dialog stays
        self.assertTrue(w.surround_dialog.isVisible())
        del self.audio.errors["pactl"]
        self.audio.tools.discard("pactl")  # no longer available: the dialog and the Sound section go
        refreshed(self.app, self.sound)
        self.assertFalse(w.surround_dialog.isVisible())
        self.assertEqual(self.section_texts(w.device_pages()[0].settings), ["Microphone", "Lighting"])
        self.audio.tools.add("pactl")
        refreshed(self.app, self.sound)  # back: the dialog does not open by itself
        self.assertFalse(w.surround_dialog.isVisible())
        self.assertIsNotNone(w.device_pages()[0].settings.sound_tab.setup_button)
        self.assertEqual(errors, [])

    def test_no_surround_dialog_without_a_sound_service(self):
        w = self.make()
        self.assertIsNone(w.surround_dialog)
        self.shown(w, [reading("A50 X", 82, pid=0x0B0B, source="astro_a50x")])
        self.discover_bases([BASE])
        self.assertIsNone(w.device_pages()[0].settings.sound_tab)  # no Sound section, so no button to open it
        store = make_store(self)
        w = self.make(FakeMice(store), sound_service(self, store, FakeAudio()))
        self.assertFalse(w.surround_dialog.isVisible())  # before the first answer: built, not shown

    def test_tab_reaches_the_surround_dialog_controls(self):
        w = self.audio_window()
        w.show_surround_setup()
        page = w.sound_page
        chain = self.tab_stops(w, start=page.profiles)
        self.assertEqual(chain[0], page.profiles)
        self.assertTrue(set(chain) <= set(page.findChildren(QWidget)))

    def test_surround_dialog_not_clipped_under_both_styles(self):
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        for style in ("Fusion", "Breeze"):
            if style not in QStyleFactory.keys():
                continue
            for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
                with self.subTest(style=style, lang=lang):
                    QApplication.setStyle(style)
                    os.environ["LC_ALL"] = lang
                    w = self.audio_window()
                    w.sound.add_profile("Windows Sonic", str(self.wav))  # every group and line shown
                    refreshed(self.app, self.sound)
                    w.show_surround_setup()
                    for _ in range(3):
                        self.app.processEvents()
                    area, page = w.surround_dialog.findChild(QScrollArea), w.sound_page
                    self.assertLessEqual(page.width(), area.viewport().width())
                    self.assertGreaterEqual(page.height(), page.minimumSizeHint().height())  # scrolls instead
                    self.fits(page)

    def test_a_broken_profile_file_is_named_in_the_surround_dialog(self):
        w = self.audio_window()
        w.mice.store_error.emit("/x/profiles.json: invalid sound")
        page = w.sound_page
        self.assertFalse(page.store_error.isHidden())
        self.assertIn("/x/profiles.json: invalid sound", page.store_error.text())
