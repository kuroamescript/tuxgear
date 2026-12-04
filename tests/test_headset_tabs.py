import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
except ImportError:
    headset_tabs = None
else:
    from tuxgear import headset_service as hs, headset_tabs

from tuxgear.controls.astro_a50x import HeadsetRef
from tuxgear.profiles import ProfileStore
from tests.test_headset_service import KEY, NODE, REF, FakeBase
from tests.test_hidpp_mouse import ENGLISH

HINT = "The base station does not report this value. Shown is the value last set in TuxGear."
NO_ACK = "The base station did not confirm the change."


def wait_for(app, cond, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def check_group_keyboard(test, group):
    """Qt's radio-group model: Tab reaches the group (some option is a Tab stop); once one option has focus it is
    the group's only Tab stop, and the arrow keys reach another option of the group."""
    buttons = [b for b in group.buttons() if not b.isHidden()]
    test.assertGreaterEqual(len(buttons), 2)
    entry = next((b for b in buttons if b.focusPolicy() & Qt.FocusPolicy.TabFocus), None)
    test.assertIsNotNone(entry, "no option can be reached with Tab")
    entry.window().activateWindow()
    entry.setFocus()
    test.assertTrue(entry.hasFocus())
    stops = [b for b in buttons if b.focusPolicy() & Qt.FocusPolicy.TabFocus]
    test.assertEqual(stops, [entry])
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
        QTest.keyClick(entry, key)
        focus = QApplication.focusWidget()
        if focus in buttons and focus is not entry:
            return
    test.fail("no arrow key moves focus to another option of the group")


def found_service(test, store, base, refs=(REF,)):
    """A real HeadsetService that has found `refs` (the fake base answers instead of a device)."""
    svc = hs.HeadsetService(store, find=lambda: list(refs), transport=base)
    test.addCleanup(svc.stop)
    if refs:
        svc.discover()
        test.assertTrue(wait_for(test.app, lambda: svc.requested(refs[0].node) is not None))
    return svc


@unittest.skipIf(headset_tabs is None, "PyQt6 not installed")
class HeadsetSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = mock.patch.dict(os.environ, ENGLISH)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ProfileStore(Path(tmp.name) / "profiles.json")
        self.store.load()
        self.base = FakeBase()

    def build(self, values=None):
        for name, value in (values or {}).items():
            self.store.set_headset_value(KEY, name, value)
        self.svc = found_service(self, self.store, self.base)
        self.answers = []  # each click ends in `changed` or `problem`
        self.svc.changed.connect(self.answers.append)
        self.svc.problem.connect(lambda node, text: self.answers.append(text))
        tabs = headset_tabs.build_headset_settings(self.svc.requested(NODE), self.svc)
        self.addCleanup(tabs.deleteLater)
        tabs.resize(320, 400)
        tabs.show()
        self.app.processEvents()
        return tabs

    def button(self, tabs, key, value):
        return tabs.groups[key].button(value)

    def problem_texts(self, tabs):
        return [] if tabs.problem_label.isHidden() else [tabs.problem_label.text()]

    def headings(self, tabs):
        return [l.text() for l in tabs.findChildren(QLabel) if l.property("role") == "section"]

    def settle(self, count):
        self.assertTrue(wait_for(self.app, lambda: len(self.answers) >= count))

    def sent(self):
        return [(f[4], f[8] if f[4] == 0x09 else f[6]) for f in self.base.sent]  # (command, value)

    def test_sections_in_order(self):
        self.assertEqual(self.headings(self.build()), ["Microphone", "Lighting"])
        with mock.patch.object(headset_tabs, "build_sound_tab", lambda *a: QWidget()):
            only = headset_tabs.HeadsetSettings(None, self.svc, object(), object())
            both = headset_tabs.HeadsetSettings(self.svc.requested(NODE), self.svc, object(), object())
        for w in (only, both):
            self.addCleanup(w.deleteLater)
        self.assertEqual(self.headings(only), ["Sound"])
        self.assertEqual(self.headings(both), ["Sound", "Microphone", "Lighting"])
        self.assertIsNotNone(both.sound_tab)

    def test_setup_surround_reaches_the_sound_tab(self):
        calls, got = [], []
        with mock.patch.object(headset_tabs, "build_sound_tab", lambda *a: got.append(a) or QWidget()):
            w = headset_tabs.build_headset_settings(None, mock.MagicMock(), object(), object(), lambda: calls.append(1))
        self.addCleanup(w.deleteLater)
        got[0][2]()
        self.assertEqual(calls, [1])

    def test_rows_and_options(self):
        tabs = self.build()
        self.assertEqual([b.text() for b in tabs.groups["sidetone"].buttons()], ["Off", "1", "2", "3", "4", "5", "6"])
        self.assertEqual([b.text() for b in tabs.groups["brightness"].buttons()],
                         ["Off", "25 %", "50 %", "75 %", "100 %"])
        self.assertEqual([tabs.groups["sidetone"].id(b) for b in tabs.groups["sidetone"].buttons()], list(range(7)))
        self.assertEqual([b.text() for b in tabs.groups["noise_gate"].buttons()], ["Off", "Night", "Home", "Tournament"])
        self.assertEqual([tabs.groups["noise_gate"].id(b) for b in tabs.groups["noise_gate"].buttons()], [0, 1, 2, 4])
        self.assertEqual(self.button(tabs, "sidetone", 3).accessibleName(), "Hear your own voice 3")
        self.assertEqual(self.button(tabs, "sidetone", 0).accessibleName(), "Hear your own voice Off")
        self.assertEqual(self.button(tabs, "noise_gate", 4).accessibleName(), "Noise filter Tournament")
        self.assertEqual(self.button(tabs, "brightness", 50).accessibleName(), "Brightness 50 %")
        buddies = {l.text(): l.buddy() for l in tabs.findChildren(QLabel) if l.buddy() is not None}
        self.assertEqual(set(buddies), {"Hear your own voice", "Noise filter", "Base station brightness"})
        self.assertTrue(buddies["Hear your own voice"].isAncestorOf(self.button(tabs, "sidetone", 3)))
        self.assertTrue(buddies["Noise filter"].isAncestorOf(self.button(tabs, "noise_gate", 1)))
        # the noise filter row sits under the sidetone row
        self.assertLess(buddies["Hear your own voice"].y(), buddies["Noise filter"].y())
        for b in tabs.findChildren(QPushButton):
            self.assertTrue(b.isCheckable())
            self.assertEqual(b.cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_option_groups_are_reachable_by_keyboard(self):
        tabs = self.build({"brightness": 50})
        for key, group in tabs.groups.items():
            with self.subTest(key=key):
                check_group_keyboard(self, group)

    def test_german_texts(self):
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        tabs = self.build({"brightness": 50})
        self.assertEqual(self.headings(tabs), ["Mikrofon", "Beleuchtung"])
        self.assertEqual(self.button(tabs, "sidetone", 0).text(), "Aus")
        self.assertEqual(self.button(tabs, "sidetone", 0).accessibleName(), "Eigene Stimme im Kopfhörer hören Aus")
        self.assertEqual(self.button(tabs, "sidetone", 3).accessibleName(), "Eigene Stimme im Kopfhörer hören 3")
        self.assertEqual(self.button(tabs, "brightness", 50).accessibleName(), "Helligkeit 50 %")
        self.assertEqual([b.text() for b in tabs.groups["noise_gate"].buttons()], ["Aus", "Nacht", "Zuhause", "Turnier"])
        self.assertEqual(self.button(tabs, "noise_gate", 2).accessibleName(), "Geräuschfilter Zuhause")
        self.assertEqual(tabs.values["noise_gate"].text(), "unbekannt")
        texts = [l.text() for l in tabs.findChildren(QLabel)]
        self.assertIn("Eigene Stimme im Kopfhörer hören", texts)
        self.assertIn("Geräuschfilter", texts)
        self.assertIn("Helligkeit der Basisstation", texts)
        self.assertEqual(tabs.values["sidetone"].text(), "unbekannt")
        self.assertEqual(tabs.values["brightness"].text(),
                         "Die Basisstation meldet diesen Wert nicht. Angezeigt wird der zuletzt in TuxGear gesetzte "
                         "Wert.")
        self.assertFalse(any("—" in t for t in texts))

    def test_unknown_values_check_nothing_and_read_unknown(self):
        tabs = self.build()
        for key in ("sidetone", "noise_gate", "brightness"):
            self.assertEqual(tabs.groups[key].checkedId(), -1, key)
            self.assertEqual(tabs.values[key].text(), "unknown")
            for b in tabs.groups[key].buttons():
                self.assertEqual(b.accessibleDescription(), "unknown")
        self.assertEqual(self.base.sent, [])  # showing the tabs writes nothing

    def test_options_carry_the_value_line_as_description(self):
        tabs = self.build({"brightness": 50})
        for b in tabs.groups["brightness"].buttons():
            self.assertEqual(b.accessibleDescription(), HINT)
        for b in tabs.groups["sidetone"].buttons():
            self.assertEqual(b.accessibleDescription(), "unknown")

    def test_stored_value_is_checked_with_the_hint(self):
        tabs = self.build({"brightness": 50, "sidetone": 0, "noise_gate": 4})
        self.assertEqual(tabs.groups["brightness"].checkedId(), 50)
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 0)
        self.assertEqual(tabs.groups["noise_gate"].checkedId(), 4)
        self.assertEqual(tabs.values["brightness"].text(), HINT)
        self.assertEqual(tabs.values["sidetone"].text(), HINT)
        self.assertEqual(tabs.values["noise_gate"].text(), HINT)
        self.assertEqual(self.base.sent, [])

    def test_click_sends_once_then_shows_the_confirmed_value(self):
        tabs = self.build()
        self.button(tabs, "sidetone", 3).click()
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 3)  # asked for, on its way
        self.assertEqual(tabs.values["sidetone"].text(), "")  # not confirmed yet
        self.settle(1)
        self.assertEqual(self.sent(), [(0x09, 3)])
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 3)
        self.assertEqual(tabs.values["sidetone"].text(), HINT)
        self.assertEqual(tabs.values["brightness"].text(), "unknown")
        self.assertEqual(self.store.headset(KEY), {"sidetone": 3})
        self.button(tabs, "brightness", 75).click()
        self.settle(2)
        self.assertEqual(self.sent(), [(0x09, 3), (0x0F, 75)])
        self.assertEqual(tabs.groups["brightness"].checkedId(), 75)
        self.assertEqual(self.problem_texts(tabs), [])
        self.button(tabs, "noise_gate", 2).click()
        self.assertEqual(tabs.values["noise_gate"].text(), "")  # not confirmed yet
        self.settle(3)
        self.assertEqual(self.sent(), [(0x09, 3), (0x0F, 75), (0x14, 2)])
        self.assertEqual(tabs.groups["noise_gate"].checkedId(), 2)
        self.assertEqual(tabs.values["noise_gate"].text(), HINT)
        self.assertEqual(self.store.headset(KEY), {"sidetone": 3, "brightness": 75, "noise_gate": 2})

    def test_clicking_the_shown_value_sends_nothing(self):
        tabs = self.build({"brightness": 50})
        self.button(tabs, "brightness", 50).click()
        self.app.processEvents()
        self.assertEqual(self.base.sent, [])
        self.assertEqual(tabs.groups["brightness"].checkedId(), 50)
        self.button(tabs, "sidetone", 2).click()
        self.settle(1)
        self.button(tabs, "sidetone", 2).click()  # the value just confirmed
        self.app.processEvents()
        self.assertEqual(self.sent(), [(0x09, 2)])

    def test_unconfirmed_click_snaps_back_and_says_why(self):
        tabs = self.build({"brightness": 50})
        self.base.silent = True
        self.button(tabs, "brightness", 100).click()
        self.assertEqual(tabs.groups["brightness"].checkedId(), 100)
        self.assertTrue(wait_for(self.app, lambda: self.problem_texts(tabs)))
        self.assertEqual(tabs.groups["brightness"].checkedId(), 50)  # the stored value, nothing was changed
        self.assertEqual(self.store.headset(KEY), {"brightness": 50})
        self.assertEqual(self.problem_texts(tabs), [NO_ACK])
        # a first value that is not confirmed goes back to none checked
        self.button(tabs, "sidetone", 4).click()
        self.assertTrue(wait_for(self.app, lambda: tabs.groups["sidetone"].checkedId() == -1))
        self.assertEqual(tabs.values["sidetone"].text(), "unknown")
        self.assertEqual(self.store.headset(KEY), {"brightness": 50})
        self.button(tabs, "noise_gate", 1).click()
        self.assertEqual(tabs.groups["noise_gate"].checkedId(), 1)
        self.assertTrue(wait_for(self.app, lambda: tabs.groups["noise_gate"].checkedId() == -1))
        self.assertEqual(tabs.values["noise_gate"].text(), "unknown")
        self.assertEqual(self.store.headset(KEY), {"brightness": 50})

    def test_problem_lines_keep_the_last_three_and_a_new_click_clears_them(self):
        tabs = self.build()
        for text in ("one", "two", "three", "four"):
            self.svc.problem.emit(NODE, text)
        self.svc.problem.emit("/nonexistent/other-node", "not ours")
        self.assertEqual(tabs.problem_label.text(), "two\nthree\nfour")
        self.answers.clear()
        self.button(tabs, "sidetone", 1).click()
        self.assertEqual(self.problem_texts(tabs), [])
        self.settle(1)
        self.assertEqual(self.problem_texts(tabs), [])

    def test_keyboard_space_and_enter_select_arrows_move(self):
        tabs = self.build()
        tabs.activateWindow()
        first = self.button(tabs, "sidetone", 0)
        first.setFocus()
        self.assertTrue(first.autoDefault())  # Enter presses it too, like Space
        # Qt's radio-group model: once inside, the options are one Tab stop and the arrows move between them
        stops = [b for b in tabs.groups["sidetone"].buttons() if b.focusPolicy() & Qt.FocusPolicy.TabFocus]
        self.assertEqual(stops, [first])
        QTest.keyClick(first, Qt.Key.Key_Right)
        self.assertTrue(self.button(tabs, "sidetone", 1).hasFocus())
        QTest.keyClick(self.button(tabs, "sidetone", 1), Qt.Key.Key_Space)
        self.settle(1)
        QTest.keyClick(self.button(tabs, "sidetone", 1), Qt.Key.Key_Left)
        self.assertTrue(first.hasFocus())
        self.settle(2)  # leaving a checked option by arrow selects the next one, like radio buttons
        self.button(tabs, "sidetone", 5).setFocus()
        QTest.keyClick(self.button(tabs, "sidetone", 5), Qt.Key.Key_Return)
        self.settle(3)
        self.assertEqual(self.sent(), [(0x09, 1), (0x09, 0), (0x09, 5)])
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 5)

    def test_a_base_the_service_does_not_know_shows_its_values_and_sends_nothing(self):
        svc = found_service(self, self.store, self.base, refs=())
        other = hs.HeadsetState(HeadsetRef("Logitech A50 X", "/nonexistent/tuxgear-other"), 3, None)
        tabs = headset_tabs.build_headset_settings(other, svc)
        self.addCleanup(tabs.deleteLater)
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 3)
        tabs.groups["sidetone"].button(5).click()
        self.app.processEvents()
        self.assertEqual(self.base.sent, [])
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 3)

    def test_changed_for_another_base_is_ignored(self):
        tabs = self.build({"sidetone": 2})
        other = hs.HeadsetState(HeadsetRef("Logitech A50 X", "/nonexistent/tuxgear-other"), 6, 100)
        self.svc.changed.emit(other)
        self.assertEqual(tabs.groups["sidetone"].checkedId(), 2)
        self.assertEqual(tabs.groups["brightness"].checkedId(), -1)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(headset_tabs is None, "PyQt6 not installed")
class HeadsetControlTabsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = mock.patch.dict(os.environ, ENGLISH)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ProfileStore(Path(tmp.name) / "profiles.json")
        self.store.load()

    def tabs(self, *, settings=("brightness",), writable=True, **values):
        ref = HeadsetRef("G535", "headsetcontrol:046d:0a66", "046d:0a66", settings, (0, 100), "headsetcontrol")
        state = hs.HeadsetState(ref, values.get("sidetone"), values.get("brightness"), None, writable)
        svc = hs.HeadsetService(self.store, find=lambda: [ref], experimental=lambda: writable)
        self.addCleanup(svc.stop)
        svc.discover()
        self.assertTrue(wait_for(self.app, lambda: svc.requested(ref.node) is not None))
        tabs = headset_tabs.build_headset_settings(state, svc)
        self.addCleanup(tabs.deleteLater)
        return tabs

    def test_headsetcontrol_headset_shows_only_its_settings(self):
        tabs = self.tabs()
        headings = [l.text() for l in tabs.findChildren(QLabel) if l.property("role") == "section"]
        self.assertEqual(headings, ["Lighting"])  # no "Microphone" without sidetone
        self.assertEqual(set(tabs.groups), {"brightness"})
        self.assertEqual([b.text() for b in tabs.groups["brightness"].buttons()], ["Off", "On"])

    def test_headsetcontrol_value_line_names_the_headset(self):
        tabs = self.tabs(brightness=100)
        self.assertEqual(tabs.values["brightness"].text(),
                         "The headset does not report this value. Shown is the value last set in TuxGear.")

    def test_untested_headset_options_disabled(self):
        for writable in (False, True):
            tabs = self.tabs(settings=("sidetone", "brightness"), writable=writable)
            self.assertEqual({b.isEnabled() for g in tabs.groups.values() for b in g.buttons()}, {writable})
