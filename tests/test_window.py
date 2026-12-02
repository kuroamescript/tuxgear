import os
import subprocess
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
    from PyQt6.QtGui import QCloseEvent, QKeyEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtGui import QFont, QWheelEvent
    from PyQt6.QtWidgets import (QAbstractButton, QApplication, QLabel, QMessageBox, QProgressBar, QStyleFactory,
                                 QWidget)
    from tuxgear import headset_service, headset_tabs, i18n, pages, service, sound_page, window
    from tuxgear.mouse_tabs import MouseSettings
    from tests.test_headset_tabs import wait_for
    from tests.test_mouse_tabs import FakeMice, make_store, state
    from tests.test_sound_tab import add_atmos, refreshed, sound_service
except ImportError:
    window = None

from tuxgear.profiles import ProfileStoreError
from tests.test_headset_service import REF as BASE, FakeBase
from tests.test_device_page import reading
from tests.test_hidpp_mouse import REF, profile
from tests.test_sound_config import wav
from tests.test_sound_service import FakeAudio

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

    def go(self, w, text):
        """Pick a sidebar entry by its text; returns the page it shows."""
        w.nav.setCurrentItem(w.nav.findItems(text, Qt.MatchFlag.MatchExactly)[0])
        return w.sections.currentWidget()

    def nav_texts(self, w):
        return [w.nav.item(i).text() for i in range(w.nav.count()) if not w.nav.isRowHidden(i)]

    def page_text(self, w):
        return "\n".join(l.text() for l in w.pages.currentWidget().findChildren(QLabel) if l.text())

    def shown(self, w, readings, width=1100, height=600):
        w.resize(width, height)
        w.show()
        w.show_readings(readings)
        self.app.processEvents()
        return w.columns()

    def rows(self, page):
        """The Technical details' rows (also while closed)."""
        return {l.text(): l.buddy() for l in page.details.findChildren(QLabel) if l.buddy() is not None}

    def per_row(self, w):
        columns = w.columns()
        return sum(1 for c in columns if c.y() == columns[0].y())

    def test_one_column_per_reading_in_order(self):
        w = self.make()
        names = ["Headset", "Keyboard", "Mouse"]
        w.show_readings([reading(n, 10 * i, pid=i) for i, n in enumerate(names)])
        self.assertEqual([c.title() for c in w.columns()], names)
        self.assertEqual([c.header.accessibleName() for c in w.columns()], names)
        self.assertEqual(w.pages.currentWidget(), w.overview)
        w.show_readings([reading("Mouse", 20)])
        self.assertEqual(len(w.columns()), 1)

    def test_two_devices_side_by_side_at_wide_width(self):
        w = self.make()
        a, b = self.shown(w, [reading("A50 X", 70, pid=1), reading("MX Master 3S", 94, pid=2)])
        self.assertEqual(a.y(), b.y())
        self.assertLess(a.geometry().right(), b.x())
        self.assertEqual(a.width(), b.width())

    def test_columns_reflow_when_narrow(self):
        w = self.make()
        narrowest = window.MIN_WIDTH
        self.shown(w, [reading(f"Device {i}", i, pid=i) for i in range(6)], width=narrowest)
        for width, columns in ((narrowest, 1), (1100, 2), (1500, 3), (narrowest, 1)):
            w.resize(width, 520)
            self.app.processEvents()
            self.assertEqual(self.per_row(w), columns, width)
            self.assertEqual(len(w.columns()), 6)
        self.assertEqual(w.minimumSize().width(), window.MIN_WIDTH)
        self.assertEqual(w.minimumSize().height(), window.MIN_HEIGHT)
        # the sidebar, the padding and one column of the narrowest width fit the smallest window
        self.assertGreaterEqual(window.MIN_WIDTH, window.theme.SIDEBAR_WIDTH + 2 * window.theme.PAD
                                + window.PANEL_MIN_WIDTH)
        # two devices fill the row instead of leaving empty columns beside them
        w.resize(1200, 520)
        w.show_readings([reading("A", 1, pid=1), reading("B", 2, pid=2)])
        self.app.processEvents()
        self.assertEqual(self.per_row(w), 2)
        self.assertGreater(w.columns()[0].width(), 400)

    def test_long_name_does_not_widen_window(self):
        w = self.make()
        w.resize(window.MIN_WIDTH, window.MIN_HEIGHT)
        w.show()
        self.app.processEvents()
        size = w.size()
        long_name = "Logitech " + "Very Long Wireless Device Name " * 10 + "X" * 120
        (panel,) = self.shown(w, [reading(long_name, 60)], width=window.MIN_WIDTH, height=window.MIN_HEIGHT)
        self.assertEqual(w.size(), size)
        self.assertLessEqual(panel.width(), w.overview.viewport().width())
        self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
        self.assertLess(panel.fontMetrics().horizontalAdvance(panel.title()), panel.width())
        self.assertEqual(panel.header.toolTip(), long_name)

    def test_fifty_panels_scroll(self):
        w = self.make()
        w.resize(window.MIN_WIDTH, window.MIN_HEIGHT)
        w.show()
        self.app.processEvents()
        height = w.height()
        panels = self.shown(w, [reading(f"Device {i}", i, pid=i) for i in range(50)], width=window.MIN_WIDTH,
                            height=window.MIN_HEIGHT)
        self.assertEqual(len(panels), 50)
        self.assertGreater(w.overview.verticalScrollBar().maximum(), 0)
        self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
        self.assertEqual(w.height(), height)

    def test_states_loading_empty_error_still_work_and_german(self):
        w = self.make()
        w.show_loading()
        self.assertEqual(self.page_text(w), "Reading devices …")
        w.show_readings([reading()])
        w.show_readings([])
        self.assertEqual(w.columns(), [])
        self.assertEqual(self.page_text(w), NO_DEVICE)
        w.show_error("boom")
        self.assertEqual(self.page_text(w), "Scan failed: boom\nTry again with Refresh.")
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
        self.assertEqual(self.page_text(w), "Suche fehlgeschlagen: boom\nMit Aktualisieren erneut versuchen.")
        self.assertEqual(w.refresh_button.text(), "Aktualisieren")
        (panel,) = self.shown(w, [reading(percent=None, status="no_permission")])
        self.assertEqual(sorted(self.rows(panel)), ["Prüfstufe", "Quelle", "USB-ID"])
        self.assertEqual(panel.header.status.text(), "keine Berechtigung")

    def test_refresh_keeps_panels_visible(self):
        w = self.make()
        with mock.patch.object(w.service, "refresh") as refresh:
            w.show()
            w.refresh_button.click()
            QTest.keyClick(w.refresh_button, Qt.Key.Key_Return)
            QTest.keyClick(w.refresh_button, Qt.Key.Key_Space)
            self.assertEqual(refresh.call_count, 3)
            self.assertEqual(self.page_text(w), "Reading devices …")
            w.show_error("boom")
            w.refresh_button.click()
            self.assertEqual(self.page_text(w), "Reading devices …")  # retry from the error page shows progress
            w.show_readings([reading("Headset", 33)])
            panel = w.columns()[0]
            w.refresh_button.click()
            self.assertEqual(w.pages.currentWidget(), w.overview)
            self.assertEqual(w.columns(), [panel])
            self.assertTrue(panel.isVisible())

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

    def test_panels_not_clipped_under_breeze(self):
        if "Breeze" not in QStyleFactory.keys():
            self.skipTest("Breeze style not installed")
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        QApplication.setStyle("Breeze")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        panels = self.shown(w, [reading("A50 X", None, status="no_response", pid=1),
                                reading("MX Master 3S", 94, charging=True, pid=2)], width=window.MIN_WIDTH,
                            height=window.MIN_HEIGHT)
        self.assertEqual(self.per_row(w), 1)
        for p in panels:
            p.details_button.click()
        self.app.processEvents()
        hint = next(l for l in panels[0].findChildren(QLabel) if l.text().startswith("Das Gerät"))
        values = [hint] + [p.header.status for p in panels]
        values += [v for p in panels for v in self.rows(p).values() if isinstance(v, QLabel)]
        for value in values:
            longest = max(value.text().split(), key=value.fontMetrics().horizontalAdvance)
            self.assertGreaterEqual(value.width(), value.fontMetrics().horizontalAdvance(longest), value.text())
            self.assertLessEqual(value.heightForWidth(value.width()), value.height(), value.text())
        bar = panels[1].findChild(QProgressBar)
        self.assertGreaterEqual(bar.width(), bar.minimumSizeHint().width())
        for p in panels:
            form = p.details.layout()
            self.assertEqual(form.fieldGrowthPolicy(), form.FieldGrowthPolicy.AllNonFixedFieldsGrow)

    def test_refresh_button_has_accessible_name_and_pointer(self):
        # the page's own part (glyph, detail values) is in tests/test_device_page.py
        w = self.make()
        (panel,) = self.shown(w, [reading("Mouse", 50)])
        self.assertEqual(set(w.sections.widget(0).findChildren(QAbstractButton)),
                         {panel.details_button, w.refresh_button})
        self.assertEqual(w.refresh_button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(w.refresh_button.accessibleName(), "Refresh")

    def test_error_text_can_be_selected_for_a_bug_report(self):
        w = self.make()
        for label in (w._scan_error, w._error):
            self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
            self.assertTrue(label.wordWrap())

    def test_keyboard_path_tab_to_refresh_and_scroll_overview(self):
        w = self.make()
        self.shown(w, [reading()])
        chain, widget = [], w.refresh_button
        for _ in range(100):
            widget = widget.nextInFocusChain()
            if widget is w.refresh_button:
                break
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isEnabled() and widget.isVisible():
                chain.append(widget)
        self.assertEqual(chain, [w.nav, w.columns()[0].details_button])  # without a mouse: only the details toggle
        self.assertTrue(w.refresh_button.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.assertEqual(w.overview.accessibleName(), "Devices")

        w = self.make()
        self.shown(w, [reading(f"Device {i}", i, pid=i) for i in range(50)], width=window.MIN_WIDTH,
                   height=window.MIN_HEIGHT)
        bar = w.overview.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        QTest.keyClick(w.refresh_button, Qt.Key.Key_PageDown)
        self.assertGreater(bar.value(), 0)
        down = bar.value()
        QTest.keyClick(w.refresh_button, Qt.Key.Key_PageDown)
        QTest.keyClick(w.refresh_button, Qt.Key.Key_PageUp)
        self.assertEqual(bar.value(), down)
        QTest.keyClick(w.refresh_button, Qt.Key.Key_End)
        self.assertEqual(bar.value(), bar.maximum())
        QTest.keyClick(w.refresh_button, Qt.Key.Key_Home)
        self.assertEqual(bar.value(), 0)
        QTest.keyClick(w, Qt.Key.Key_End)  # also without focus on the button
        self.assertEqual(bar.value(), bar.maximum())

    def test_other_keys_are_not_swallowed(self):
        w = self.make()
        for key in (Qt.Key.Key_PageDown, Qt.Key.Key_A):
            event = QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
            w.keyPressEvent(event)
            self.assertEqual(event.isAccepted(), key == Qt.Key.Key_PageDown, key)

    def test_failed_scan_keeps_panels_visible_with_error_above(self):
        w = self.make()
        panels = self.shown(w, [reading("Mouse", 40, pid=1), reading("Headset", 70, pid=2)])
        self.assertEqual(w.columns(), panels)
        w.service.failed.emit("timeout")
        self.app.processEvents()
        self.assertEqual(w.pages.currentWidget(), w.overview)
        self.assertTrue(all(p.isVisible() for p in panels))
        self.assertTrue(w._scan_error.isVisible())
        self.assertEqual(w._scan_error.text(), "Scan failed: timeout\nTry again with Refresh.")
        with mock.patch.object(w.service, "refresh"):
            w.refresh_button.click()
        self.assertEqual(w.pages.currentWidget(), w.overview)  # retry keeps the panels
        w.show_readings([reading("Mouse", 41, pid=1)])
        self.assertFalse(w._scan_error.isVisible())
        w.show_error("x" * 500)  # a long reason wraps instead of widening the window
        self.app.processEvents()
        self.assertEqual(w.width(), 1100)

        w = self.make()
        w.show()
        w.service.failed.emit("timeout")  # first scan failed: nothing to keep, the error page explains
        self.assertEqual(self.page_text(w), "Scan failed: timeout\nTry again with Refresh.")
        self.assertFalse(w._scan_error.isVisible())

        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        self.shown(w, [reading("Mouse", 40)])
        w.show_error("timeout")
        self.assertEqual(w._scan_error.text(), "Suche fehlgeschlagen: timeout\nMit Aktualisieren erneut versuchen.")
        self.assertEqual(w.pages.currentWidget(), w.overview)

    def test_scanned_signal_shows_readings(self):
        w = self.make()
        w.service.scanned.emit([reading("Headset", 33)])
        self.assertEqual(w.columns()[0].findChild(QProgressBar).text(), "33 %")

    # --- sidebar, device pages, mouse settings --------------------------------------------------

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

    def tab_stops(self, w):
        chain, widget = [], w.nav
        for _ in range(300):
            if (widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isEnabled() and widget.isVisible()
                    and widget.focusProxy() is None):  # Qt's Tab skips a widget that forwards its focus
                chain.append(widget)
            widget = widget.nextInFocusChain()
            if widget is w.nav:
                return chain
        self.fail("focus chain does not cycle")

    def test_nav_has_overview_settings_and_switches_pages(self):
        w = self.make()
        w.show()
        self.assertEqual([w.nav.item(i).text() for i in range(w.nav.count())], ["Overview", "Settings"])
        self.assertEqual(w.nav.currentRow(), 0)
        self.assertEqual(w.sections.currentIndex(), 0)
        self.assertTrue(w.pages.isVisible())
        w.nav.setFocus()
        QTest.keyClick(w.nav, Qt.Key.Key_Down)
        self.assertEqual(w.sections.currentIndex(), 1)
        self.assertFalse(w.pages.isVisible())
        self.assertTrue(w.sections.currentWidget().isVisible())
        self.assertIs(self.go(w, "Settings"), w.settings_page)
        self.assertEqual(w.nav.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertTrue(w.nav.accessibleName())
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        self.assertEqual([w.nav.item(i).text() for i in range(w.nav.count())],
                         ["Übersicht", "Einstellungen"])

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

    def test_page_header_and_nav_mark_follow_the_page(self):
        w = self.make()
        w.show()
        self.assertEqual((w.page_title.text(), w.page_line.text()),
                         ("Overview", "Battery, status and settings of each connected device."))
        self.go(w, "Settings")
        self.assertEqual((w.page_title.text(), w.page_line.text()),
                         ("Settings", "Driver options and when profiles are applied."))
        # the current entry is marked by weight as well as by its fill: not by colour alone
        weights = [w.nav.item(i).font().weight() for i in range(w.nav.count())]
        self.assertEqual(weights, [QFont.Weight.Normal, QFont.Weight.DemiBold])
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        w = self.make()
        self.assertEqual((w.page_title.text(), w.page_line.text()),
                         ("Übersicht", "Akku, Status und Einstellungen jedes verbundenen Geräts."))

    def test_with_the_theme_two_devices_fit_side_by_side_at_1280x720(self):
        from tuxgear import theme
        app = self.app
        before = (app.style().name(), app.font(), app.palette(), app.styleSheet())
        self.addCleanup(lambda: (app.setStyleSheet(before[3]), app.setPalette(before[2]), app.setFont(before[1]),
                                 QApplication.setStyle(before[0])))
        theme.apply(app)
        for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
            with self.subTest(lang=lang):
                os.environ["LC_ALL"] = lang
                w = self.audio_window(1280, 720)
                for _ in range(20):  # a rearranged option row reaches the outer layouts one pass per level
                    self.app.processEvents()
                headset, mouse = w.columns()
                self.assertEqual(self.per_row(w), 2)
                self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
                self.assertEqual(headset.header.height(), mouse.header.height())  # the sections start on one line
                for page in (headset, mouse):
                    page.details_button.click()
                for _ in range(20):
                    self.app.processEvents()
                for page in (headset, mouse):
                    for child in page.findChildren(QWidget):
                        if child.isVisible():
                            need = child.minimumWidth() or child.minimumSizeHint().width()
                            self.assertGreaterEqual(child.width(), need, (child, getattr(child, "text", lambda: "")()))

    def test_profiles_page_gone(self):
        w, _ = self.mouse_window(store_profiles=[profile(name="Game")])
        self.assertEqual(w.nav.findItems("Profiles", Qt.MatchFlag.MatchExactly), [])
        self.assertFalse(hasattr(w, "profiles_page"))
        self.assertIsInstance(self.go(w, "Settings"), pages.SettingsPage)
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
        row = w.columns()[1].profile_row
        old_header = w.columns()[1].header
        self.answer_dialog(lambda: self.swap_readings(w), lambda d: d.button(QMessageBox.StandardButton.Yes).click())
        row.actions["delete"].menu().aboutToShow.emit()
        row.actions["delete"].menu().actions()[1].trigger()  # Work
        self.app.processEvents()
        self.assertIsNot(w.columns()[1].header, old_header)  # the header really was swapped
        self.assertIs(w.columns()[1].profile_row, row)
        self.assertEqual([p.name for p in mice.store.profiles(REF.unit_id)], ["Game"])

    def test_a_rescan_while_the_name_dialog_is_open_still_saves_the_profile(self):
        w, mice = self.mouse_window([profile(name="Game")])
        row = w.columns()[1].profile_row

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
        row = w.columns()[1].profile_row
        before = mice.store.path.read_text()
        self.answer_dialog(lambda: mice.mice.emit([]), lambda d: d.button(QMessageBox.StandardButton.Yes).click())
        row.actions["delete"].menu().aboutToShow.emit()
        row.actions["delete"].menu().actions()[1].trigger()
        self.wait_rebuilt(w, lambda: w.columns()[1].profile_row is None)  # the column goes after the dialog
        self.assertEqual(mice.store.path.read_text(), before)
        self.assertEqual(mice.calls, [])

    def wait_rebuilt(self, w, done):
        self.assertTrue(wait_for(self.app, done))

    def type_night(self, dialog):
        dialog.setTextValue("Night")
        dialog.accept()

    def test_the_mouse_falling_silent_while_the_name_dialog_is_open_keeps_the_name(self):
        w, mice = self.mouse_window([profile(name="Game")])
        row = w.columns()[1].profile_row
        column = w.columns()[1]
        self.answer_dialog(lambda: mice.mice.emit([state(answering=False)]), self.type_night)
        row.actions["new"].trigger()
        self.assertEqual([p.name for p in mice.store.profiles(REF.unit_id)], ["Game", "Night"])
        self.assertTrue(wait_for(self.app, lambda: w.columns()[1] is not column))  # rebuilt once the dialog closed
        self.assertFalse(w.columns()[1].settings.isEnabled())

    def test_the_mouse_unplugged_while_the_name_dialog_is_open_saves_nothing(self):
        w, mice = self.mouse_window([profile(name="Game")])
        row = w.columns()[1].profile_row
        before = mice.store.path.read_text()
        self.answer_dialog(lambda: mice.mice.emit([]), self.type_night)
        row.actions["new"].trigger()
        self.assertEqual(row.message.text(), f"{REF.name} was disconnected meanwhile. Nothing was changed.")
        self.assertEqual(mice.store.path.read_text(), before)
        self.assertTrue(wait_for(self.app, lambda: w.columns()[1].profile_row is None))

    def test_mouse_page_has_settings_headset_without_base_header_only(self):
        # the page's own layout is in tests/test_device_page.py; here: which reading gets the mouse, and rescans
        w, mice = self.mouse_window()
        headset, mouse = w.columns()
        self.assertIsInstance(headset, window.DevicePage)
        self.assertIsNone(headset.settings)
        self.assertIsNone(headset.profile_row)
        self.assertIsInstance(mouse.settings, MouseSettings)
        self.assertTrue(mouse.settings.isVisible())
        self.assertEqual(headset.y(), mouse.y())
        self.assertEqual(mouse.header.findChild(QProgressBar).text(), "98 %")
        # a rescan with new values keeps the columns instead of rebuilding them
        w.show_readings([reading("A50 X", 81, pid=0x0B0B, source="astro_a50x"),
                         reading(REF.name, 97, pid=0xC54D, source="hidpp")])
        mice.mice.emit([state(dpi=800)])
        self.assertEqual(w.columns(), [headset, mouse])
        self.assertEqual(mouse.header.findChild(QProgressBar).text(), "97 %")
        self.assertEqual(mouse.settings.stage_group.buttons()[0].text(), "800 DPI")
        mice.mice.emit([])  # mouse gone: its page keeps the header only
        self.assertIsNone(w.columns()[1].settings)

    def test_keyboard_order_nav_profile_row_settings_details_refresh(self):
        w, _ = self.mouse_window()
        headset, mouse = w.columns()
        chain, widget = [], w.nav
        for _ in range(200):
            if (widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isEnabled() and widget.isVisible()
                    and widget.focusProxy() is None):  # Qt's Tab skips a widget that forwards its focus
                chain.append(widget)
            widget = widget.nextInFocusChain()
            if widget is w.nav:
                break
        self.assertEqual(chain[:5], [w.nav, headset.details_button, mouse.profile_row.combo,
                                     mouse.profile_row.menu_button, mouse.settings.stage_group.buttons()[0]])
        self.assertEqual(chain[-2:], [mouse.details_button, w.refresh_button])
        self.assertNotIn(w.overview, chain)
        # still true after a rescan swaps a header for new values
        w.show_readings([reading("A50 X", 80, pid=0x0B0B, source="astro_a50x"),
                         reading(REF.name, 90, pid=0xC54D, source="hidpp")])
        order = [x for x in self.focus_chain(w) if x in (w.nav, w.columns()[1].profile_row.combo, w.refresh_button)]
        self.assertEqual(order, [w.nav, w.columns()[1].profile_row.combo, w.refresh_button])

    def focus_chain(self, w):
        chain, widget = [], w.nav
        for _ in range(300):
            chain.append(widget)
            widget = widget.nextInFocusChain()
            if widget is w.nav:
                return chain
        self.fail("focus chain does not cycle")

    def test_mouse_errors_show_above_the_overview(self):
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
        mouse = w.columns()[1]
        self.assertIsInstance(mouse.settings, MouseSettings)
        mice.discover_failed.emit("The mouse is not reachable ([Errno 32] Broken pipe).")
        self.app.processEvents()
        mouse = w.columns()[1]
        self.assertIsInstance(mouse.settings, MouseSettings)
        self.assertIsNotNone(mouse.profile_row.combo)
        self.assertTrue(w.mouse_error.isVisible())
        self.assertIn("Broken pipe", w.mouse_error.text())
        self.assertLess(w.mouse_error.y(), w.pages.y())

    def test_mouse_column_not_clipped_at_minimum_size_under_both_styles(self):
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
                    self.assertEqual(w.width(), window.MIN_WIDTH)
                    self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
                    mouse = w.columns()[1]
                    self.assertLessEqual(mouse.geometry().right(), w.overview.viewport().width())
                    # the narrowest column the reflow hands out still holds the settings
                    self.assertLessEqual(mouse.minimumSizeHint().width(), window.PANEL_MIN_WIDTH)
                    self.app.processEvents()
                    for child in mouse.settings.findChildren(QWidget):
                        if child.isVisible():  # a set minimum width replaces the hint, as in Qt's layouts
                            need = child.minimumWidth() or child.minimumSizeHint().width()
                            self.assertGreaterEqual(child.width(), need,
                                                    (child, getattr(child, "text", lambda: "")()))

    def test_rebuilt_columns_no_longer_listen_to_the_mouse_service(self):
        w, mice = self.mouse_window()
        old = w.columns()[1]
        settings, header = old.settings, old.header
        mice.mice.emit([])  # the mouse is gone: its page is rebuilt without settings
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(settings) and sip.isdeleted(header))
        # a slot on a deleted widget would raise (and abort the app under PyQt6)
        mice.changed.emit(state())
        mice.problem.emit(REF.unit_id, "late line")
        self.assertIsNone(w.columns()[1].settings)

    def test_experimental_flip_rebuilds_the_mouse_column_both_ways(self):
        errors = []
        hook = mock.patch("sys.excepthook", lambda *exc: errors.append(exc[1]))  # PyQt6 would abort instead
        hook.start()
        self.addCleanup(hook.stop)
        w, mice = self.mouse_window()
        for writable, signal in ((False, "mice"), (True, "mice"), (False, "changed"), (True, "changed")):
            with self.subTest(writable=writable, signal=signal):
                before = w.columns()[1]
                if signal == "mice":  # discovery after a rescan
                    mice.mice.emit([state(writable=writable)])
                else:  # read back after a write
                    mice.changed.emit(state(writable=writable))
                page = w.columns()[1]
                self.assertIsNot(page, before)  # a different set of controls needs a new page
                self.assertEqual(page.settings.add_button is not None, writable)
                self.assertEqual(page.untested_note is not None, not writable)  # the page says why, once
                self.assertEqual(page.allow_button is not None, not writable)
        self.assertEqual(errors, [])

    def test_allow_changes_turns_on_the_experimental_switch(self):
        w, mice = self.mouse_window()
        mice.mice.emit([state(writable=False)])
        self.app.processEvents()
        page = w.columns()[1]
        self.assertLess(self.tab_stops(w).index(page.allow_button), self.tab_stops(w).index(page.profile_row.combo))
        with mock.patch.object(w.service, "refresh") as refresh:  # the next scan finds the mouse writable
            page.allow_button.click()
        self.assertTrue(w.service.experimental)
        refresh.assert_called_once_with()
        self.assertTrue(w.settings_page.experimental.isChecked())  # the Settings page follows

    def test_a_rebuilt_page_keeps_its_details_open(self):
        w, mice = self.mouse_window()
        headset, mouse = w.columns()
        mouse.details_button.click()
        mice.mice.emit([state(writable=False)])  # a structural change: every page is built again
        headset_now, mouse_now = w.columns()
        self.assertIsNot(mouse_now, mouse)
        self.assertTrue(mouse_now.details_open())
        self.assertFalse(headset_now.details_open())

    def test_a_lift_off_level_without_a_choice_hides_the_row_and_back(self):
        w, mice = self.mouse_window()  # lift-off high
        self.assertTrue(w.columns()[1].settings.lod_group.buttons())
        for lod, signal in ((0, "changed"), (1, "changed"), (0, "mice"), (2, "mice")):
            with self.subTest(lod=lod, signal=signal):
                if signal == "mice":  # discovery after a rescan
                    mice.mice.emit([state(lod=lod)])
                else:  # read back after a write
                    mice.changed.emit(state(lod=lod))
                group = w.columns()[1].settings.lod_group
                if lod == 0:  # not offered: no row showing "medium" for it
                    self.assertEqual(group.buttons(), [])
                else:
                    self.assertEqual(group.checkedId(), lod)
        mice.changed.emit(state(lod=2, writable=False))
        self.assertEqual(w.columns()[1].settings._values["lod"].text(), "high")
        mice.changed.emit(state(lod=0, writable=False))  # read-only: no "low" value row either
        self.assertNotIn("lod", w.columns()[1].settings._values)

    def test_a_mouse_that_does_not_answer_keeps_its_page_with_controls_off(self):
        # the page's own part (line, disabled settings, German) is test_not_answering in tests/test_device_page.py
        w, mice = self.mouse_window([profile(name="Game")])
        hint = "The mouse does not answer. Switch it on or move it."
        mice.mice.emit([state(answering=False)])
        self.app.processEvents()
        mouse = w.columns()[1]
        self.assertIsNotNone(mouse.settings)
        self.assertFalse(mouse.settings.isEnabled())
        self.assertTrue(mouse.profile_row.combo.isEnabled())  # "Mouse profile" stays reachable
        self.assertIn(hint, [l.text() for l in mouse.findChildren(QLabel) if l.isVisibleTo(mouse)])
        mice.mice.emit([state()])  # back
        mouse = w.columns()[1]
        self.assertTrue(mouse.settings.isEnabled() and mouse.profile_row.combo.isEnabled())
        self.assertNotIn(hint, [l.text() for l in mouse.findChildren(QLabel)])

    def test_picking_the_active_profile_again_sends_nothing(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Work")
        box = w.columns()[1].profile_row.combo
        box.activated.emit(box.findText("Work"))  # `activated` fires on a re-pick too
        self.assertEqual(mice.calls, [])
        mice.store.set_active(REF.unit_id, None)
        box.activated.emit(0)  # "Mouse profile" again
        self.assertEqual(mice.calls, [])
        box.activated.emit(box.findText("Game"))
        self.assertEqual(mice.calls, [("activate", REF.unit_id, "Game")])

    def test_refused_profile_switch_puts_the_profile_combo_back(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Work")
        box = w.columns()[1].profile_row.combo
        box.setCurrentIndex(1)
        box.activated.emit(1)
        mice.problem.emit(REF.unit_id, "Changing settings needs Experimental drivers for this mouse.")
        self.assertEqual(box.currentText(), "Work")  # the store still says Work; nothing was switched

    def test_wheel_over_the_profile_combo_scrolls_instead_of_switching_profiles(self):
        w, mice = self.mouse_window([profile(name="Game"), profile(name="Work")], active="Game")
        box = w.columns()[1].profile_row.combo
        w.refresh_button.setFocus()
        self.assertEqual(box.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        event = QWheelEvent(QPointF(5, 5), QPointF(box.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                            False)
        QApplication.sendEvent(box, event)
        self.assertEqual(box.currentText(), "Game")
        self.assertEqual(mice.calls, [])

    # --- headset settings -----------------------------------------------------------------------

    def test_headset_tabs_only_in_the_a50x_column_and_only_while_the_base_is_found(self):
        w, mice = self.headset_window()
        headset, mouse = w.columns()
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
        self.assertIs(w.columns()[0].settings, settings)
        # another device of another source never gets them
        w.show_readings([readings[0], reading("Keyboard", 50, pid=1, source="kernel"), readings[1]])
        self.assertIsInstance(w.columns()[0].settings, headset_tabs.HeadsetSettings)
        self.assertIsNone(w.columns()[1].settings)
        # the base is gone: its page keeps the header only, and gets the settings back with the base
        self.discover_bases([])
        self.assertIsNone(w.columns()[0].settings)
        self.discover_bases([BASE])
        self.assertIsInstance(w.columns()[0].settings, headset_tabs.HeadsetSettings)

    def test_headset_tabs_show_the_stored_value(self):
        w = self.make()
        self.headsets.store.set_headset_value(headset_service.HEADSET_KEY, "brightness", 75)
        self.shown(w, [reading("A50 X", 82, pid=0x0B0B, source="astro_a50x")])
        self.discover_bases([BASE])
        settings = w.columns()[0].settings
        self.assertEqual(settings.groups["brightness"].checkedId(), 75)
        self.assertEqual(settings.groups["sidetone"].checkedId(), -1)

    def test_a_rebuilt_headset_column_starts_from_the_confirmed_value(self):
        w, mice = self.headset_window()
        settings = w.columns()[0].settings
        answers = []
        self.headsets.changed.connect(answers.append)
        settings.groups["sidetone"].button(2).click()
        self.assertTrue(wait_for(self.app, lambda: answers))
        mice.mice.emit([])  # the mouse is gone: every column is built again
        settings = w.columns()[0].settings
        self.assertEqual(settings.groups["sidetone"].checkedId(), 2)
        self.assertEqual(settings.values["sidetone"].text(),
                         "The base station does not report this value. Shown is the value last set in TuxGear.")

    def test_keyboard_order_nav_headset_tabs_mouse_refresh(self):
        w, _ = self.headset_window()
        headset, mouse = w.columns()
        headset_stops = [b for g in ("sidetone", "noise_gate", "brightness")
                         for b in headset.settings.groups[g].buttons()]
        chain = self.tab_stops(w)
        self.assertEqual(chain[0], w.nav)
        n = len(headset_stops)  # one section after the other in the same page
        self.assertEqual(chain[1:1 + n], headset_stops)
        self.assertEqual(chain[1 + n:5 + n], [headset.details_button, mouse.profile_row.combo,
                                              mouse.profile_row.menu_button, mouse.settings.stage_group.buttons()[0]])
        self.assertEqual(chain[-2:], [mouse.details_button, w.refresh_button])

    def test_headset_column_not_clipped_at_minimum_size_under_both_styles(self):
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
                    self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
                    headset = w.columns()[0]
                    self.assertLessEqual(headset.geometry().right(), w.overview.viewport().width())
                    self.assertLessEqual(headset.minimumSizeHint().width(), window.PANEL_MIN_WIDTH)
                    for child in headset.settings.findChildren(QWidget):
                        if child.isVisible():  # a set minimum width replaces the hint, as in Qt's layouts
                            need = child.minimumWidth() or child.minimumSizeHint().width()
                            self.assertGreaterEqual(child.width(), need,
                                                    (child, getattr(child, "text", lambda: "")()))

    def test_rebuilt_columns_no_longer_listen_to_the_headset_service(self):
        w, _ = self.headset_window()
        settings = w.columns()[0].settings
        self.discover_bases([])  # the base is gone: its column is rebuilt without settings
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(settings))
        # a slot on a deleted widget would raise (and abort the app under PyQt6)
        self.headsets.changed.emit(headset_service.HeadsetState(BASE, 3, 50))
        self.headsets.problem.emit(BASE.node, "late line")
        self.assertIsNone(w.columns()[0].settings)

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

    def test_audio_tab_comes_first_in_the_a50x_column_while_sound_is_available(self):
        w = self.audio_window()
        headset, mouse = w.columns()
        self.assertEqual(self.section_texts(headset.settings), ["Sound", "Microphone", "Lighting"])
        self.assertNotIn("Sound", self.section_texts(mouse.settings))
        settings = headset.settings
        self.sound.set_gain(0, 1.0)  # a new state with the same outputs keeps the column
        self.app.processEvents()
        self.assertIs(w.columns()[0].settings, settings)
        self.audio.tools.discard("pactl")  # no longer available: the page is built without the section
        refreshed(self.app, self.sound)
        self.assertEqual(self.section_texts(w.columns()[0].settings), ["Microphone", "Lighting"])
        self.audio.tools.add("pactl")
        refreshed(self.app, self.sound)
        self.assertEqual(self.section_texts(w.columns()[0].settings), ["Sound", "Microphone", "Lighting"])
        self.discover_bases([])  # the base is gone, the sound still works
        self.assertEqual(self.section_texts(w.columns()[0].settings), ["Sound"])
        self.assertNotIn("Sound", self.section_texts(w.columns()[1].settings))

    def test_a_changed_profile_list_rebuilds_the_surround_row(self):
        w = self.audio_window()
        sonic = self.wav.with_name("second.wav")
        sonic.write_bytes(wav())
        self.sound.add_profile("Windows Sonic", str(sonic))
        self.app.processEvents()
        tab = w.columns()[0].settings.sound_tab
        self.assertEqual([b.text() for b in tab.outputs.buttons()], ["Dolby Atmos", "Windows Sonic", "EQ only", "Off"])

    def test_keyboard_order_nav_audio_tab_controls(self):
        w = self.audio_window()
        settings = w.columns()[0].settings
        tab, chain = settings.sound_tab, self.tab_stops(w)
        outputs = [b for b in tab.outputs.buttons() if b in chain]  # an exclusive group is one Tab stop or more
        self.assertTrue(outputs)
        expected = [w.nav, *outputs, tab.presets.checkedButton()]
        self.assertEqual(chain[:len(expected)], expected)

    def test_audio_column_not_clipped_under_both_styles(self):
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
                        self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
                        for column in w.columns():
                            self.assertLessEqual(column.geometry().right(), w.overview.viewport().width())
                            self.assertGreaterEqual(column.width(), column.minimumSizeHint().width())
                        page = w.columns()[0].settings.sound_tab
                        for child in page.findChildren(QWidget):
                            if child.isVisible():  # a set minimum width replaces the hint, as in Qt's layouts
                                need = child.minimumWidth() or child.minimumSizeHint().width()
                                self.assertGreaterEqual(child.width(), need,
                                                        (child, getattr(child, "text", lambda: "")()))

    def test_many_surround_profiles_fit_the_column(self):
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
                            self.assertEqual(len(w.columns()[0].settings.sound_tab.outputs.buttons()), profiles + 2)
                            self.assertEqual(w.overview.horizontalScrollBar().maximum(), 0)
                            for column in w.columns():
                                self.assertLessEqual(column.geometry().right(), w.overview.viewport().width())
                            if size == (1100, 600):
                                self.assertEqual(self.per_row(w), 2)  # the mouse stays beside the headset

    # --- Audio page ---------------------------------------------------------------------------

    def test_audio_entry_sits_between_overview_and_settings_while_sound_is_available(self):
        w = self.audio_window()
        self.assertEqual(self.nav_texts(w), ["Overview", "Audio", "Settings"])
        self.assertIs(self.go(w, "Audio").widget(), w.sound_page)  # in a scroll area
        self.audio.errors["pactl"] = subprocess.CalledProcessError(1, ["pactl"], "", "Connection refused\n")
        refreshed(self.app, self.sound)  # a failed refresh is no answer: the entry and the page stay
        self.assertEqual(self.nav_texts(w), ["Overview", "Audio", "Settings"])
        self.assertIs(w.sections.currentWidget().widget(), w.sound_page)
        del self.audio.errors["pactl"]
        self.audio.tools.discard("pactl")  # no longer available: the entry goes, the overview comes back
        refreshed(self.app, self.sound)
        self.assertEqual(self.nav_texts(w), ["Overview", "Settings"])
        self.assertIs(w.sections.currentWidget(), w.sections.widget(0))
        w.nav.setFocus()
        QTest.keyClick(w.nav, Qt.Key.Key_Down)  # the hidden entry is skipped
        self.assertIs(w.sections.currentWidget(), w.settings_page)
        self.audio.tools.add("pactl")
        refreshed(self.app, self.sound)
        self.assertEqual(self.nav_texts(w), ["Overview", "Audio", "Settings"])
        self.assertIs(w.sections.currentWidget(), w.settings_page)  # coming back does not switch pages

    def test_no_audio_entry_before_the_first_answer_or_without_a_sound_service(self):
        self.assertEqual(self.nav_texts(self.make()), ["Overview", "Settings"])
        store = make_store(self)
        sound = sound_service(self, store, FakeAudio())
        self.assertEqual(self.nav_texts(self.make(FakeMice(store), sound)), ["Overview", "Settings"])

    def test_tab_reaches_the_audio_page_controls_after_the_nav(self):
        w = self.audio_window()
        self.go(w, "Audio")
        page, chain = w.sound_page, self.tab_stops(w)
        self.assertEqual(chain[0], w.nav)
        self.assertEqual(chain[1], page.profiles)
        self.assertTrue(set(chain[1:]) <= set(page.findChildren(QWidget)))

    def test_audio_page_not_clipped_under_both_styles(self):
        previous = self.app.style().name()
        self.addCleanup(QApplication.setStyle, previous)
        for style in ("Fusion", "Breeze"):
            if style not in QStyleFactory.keys():
                continue
            for lang in ("en_US.UTF-8", "de_DE.UTF-8"):
                for size in ((window.MIN_WIDTH, window.MIN_HEIGHT), (900, 600)):
                    with self.subTest(style=style, lang=lang, size=size):
                        QApplication.setStyle(style)
                        os.environ["LC_ALL"] = lang
                        w = self.audio_window(*size)
                        w.sound.add_profile("Windows Sonic", str(self.wav))  # every group and line shown
                        refreshed(self.app, self.sound)
                        area = self.go(w, "Audio")
                        for _ in range(3):
                            self.app.processEvents()
                        page = w.sound_page
                        self.assertLessEqual(page.width(), area.viewport().width())
                        self.assertGreaterEqual(page.height(), page.minimumSizeHint().height())  # scrolls instead
                        for child in page.findChildren(QWidget):
                            if child.isVisible():
                                need = child.minimumWidth() or child.minimumSizeHint().width()
                                self.assertGreaterEqual(child.width(), need,
                                                        (child, getattr(child, "text", lambda: "")()))

    def test_a_broken_profile_file_is_named_on_the_audio_page(self):
        w = self.audio_window()
        w.mice.store_error.emit("/x/profiles.json: invalid sound")
        page = w.sound_page
        self.assertFalse(page.store_error.isHidden())
        self.assertIn("/x/profiles.json: invalid sound", page.store_error.text())
