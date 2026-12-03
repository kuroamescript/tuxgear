import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6 import sip
    from PyQt6.QtCore import QObject, QPoint, QPointF, Qt, pyqtSignal
    from PyQt6.QtGui import QValidator, QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QGroupBox, QLabel, QPushButton, QSlider,
                                 QSpinBox, QStyle, QStyleOptionSlider, QWidget)
    from tuxgear import mouse_tabs
    from tuxgear.mouse_service import MouseState
except ImportError:
    mouse_tabs = None

from tuxgear.profiles import Analog, ProfileStore
from tests.test_headset_tabs import check_group_keyboard
from tests.test_hidpp_mouse import REF, profile

UID = REF.unit_id
# Shape of the list the real PRO X2 SUPERSTRIKE reports: 957 values, steps of 1 from 100, coarser above,
# ending 43600, 43800, 44000. The exact middle is not recorded; this one keeps 1600 and 1200 valid.
REAL_CHOICES = (*range(100, 1001), *range(1100, 2001, 100), *range(35000, 44001, 200))
assert len(REAL_CHOICES) == 957 and REAL_CHOICES[:3] == (100, 101, 102) and REAL_CHOICES[-3:] == (43600, 43800, 44000)
CONTROLS = (QAbstractButton, QSpinBox, QComboBox, QSlider) if mouse_tabs else ()


def state(**kw):
    d = dict(ref=REF, onboard=False, dpi=1600, lod=2, rate_hz=1000, dpi_choices=tuple(range(100, 4001, 50)),
             rate_choices=(125, 250, 500, 1000), analog=(Analog(5, 3, 2), Analog(4, 1, 0)), analog_limits=(10, 5, 5),
             writable=True)
    d.update(kw)
    return MouseState(**d)


if mouse_tabs:
    class FakeMice(QObject):
        """MouseService's signals and the user actions, recorded instead of sent."""
        mice = pyqtSignal(object)
        changed = pyqtSignal(object)
        problem = pyqtSignal(str, str)
        store_error = pyqtSignal(str)
        discover_failed = pyqtSignal(str)

        def __init__(self, store):
            super().__init__()
            self.store = store
            self.calls = []
            self.pending = None  # (stages, active) asked for and not confirmed, like MouseService's
            # connected first, so the tabs see it cleared: a confirmation or a refusal ends the request
            self.changed.connect(lambda *a: setattr(self, "pending", None))
            self.problem.connect(lambda *a: setattr(self, "pending", None))

        def set_stage(self, uid, index):
            self.calls.append(("set_stage", uid, index))
            if (p := self.requested(uid)) is not None:
                self.pending = (p.dpi_stages, index)

        def set_stages(self, uid, stages, active):
            self.calls.append(("set_stages", uid, stages, active))
            self.pending = (stages, active)

        def set_lod(self, *a):
            self.calls.append(("set_lod", *a))

        def set_analog(self, *a):
            self.calls.append(("set_analog", *a))

        def activate(self, *a):
            self.calls.append(("activate", *a))

        def requested(self, uid):
            p = self.store.active(uid)
            if self.pending is None:
                return p
            return replace(p or profile(name="Own profile"), dpi_stages=self.pending[0], active_stage=self.pending[1])


def make_store(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    store = ProfileStore(Path(tmp.name) / "profiles.json")
    store.load()
    return store


@unittest.skipIf(mouse_tabs is None, "PyQt6 not installed")
class MouseTabsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"})
        env.start()
        self.addCleanup(env.stop)
        self.store = make_store(self)
        self.mice = FakeMice(self.store)

    def active(self, **kw):
        p = profile(**kw)
        self.store.put(UID, p)
        self.store.set_active(UID, p.name)

    def build(self, s=None):
        tabs = mouse_tabs.build_mouse_settings(s or state(), self.mice)
        self.addCleanup(tabs.deleteLater)
        tabs.resize(300, 500)
        tabs.show()
        self.app.processEvents()
        return tabs

    def stages(self, tabs):
        return [b for b in tabs.stage_group.buttons() if not b.isHidden()]

    def lod(self, tabs):
        b = tabs.lod_group.checkedButton()
        return b.text() if b else None

    def buddy(self, tabs, text):
        return next(l.buddy() for l in tabs.findChildren(QLabel) if l.text() == text)

    def visible_texts(self, tabs):
        return [l.text() for l in tabs.findChildren(QLabel) if l.isVisibleTo(tabs) and l.text()]

    def test_stage_click_calls_set_stage(self):
        self.active(dpi_stages=(400, 800, 1600, 3200), active_stage=2)
        tabs = self.build()
        buttons = self.stages(tabs)
        self.assertEqual([b.text() for b in buttons], ["400 DPI", "800 DPI", "1600 DPI", "3200 DPI"])
        self.assertEqual([b.isChecked() for b in buttons], [False, False, True, False])
        self.assertTrue(tabs.stage_group.exclusive())
        self.assertEqual(buttons[1].accessibleName(), "800 DPI")
        buttons[1].click()
        buttons[3].setFocus()
        QTest.keyClick(buttons[3], Qt.Key.Key_Space)
        self.assertEqual(self.mice.calls, [("set_stage", UID, 1), ("set_stage", UID, 3)])
        self.assertEqual(self.buddy(tabs, "DPI of this stage").value(), 3200)  # the picked stage, before it is confirmed

    def test_add_stage_disabled_at_five_remove_disabled_at_one(self):
        tabs = self.build()  # "Mouse profile": the mouse's current DPI is the only stage
        self.assertEqual([b.text() for b in self.stages(tabs)], ["1600 DPI"])
        self.assertFalse(tabs.remove_button.isEnabled())
        tabs.add_button.click()
        self.assertEqual(self.mice.calls, [("set_stages", UID, (1600, 3200), 0)])  # double the highest stage

        self.active(dpi_stages=(400, 800, 1600, 2400, 3200), active_stage=4)
        self.mice.changed.emit(state(dpi=3200))
        self.assertFalse(tabs.add_button.isEnabled())
        self.assertTrue(tabs.remove_button.isEnabled())
        tabs.remove_button.click()  # removes the selected stage; the one before it becomes active
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (400, 800, 1600, 2400), 3))

        self.active(dpi_stages=(400, 4000), active_stage=0)
        self.mice.changed.emit(state(dpi=400))
        self.assertFalse(tabs.add_button.isEnabled())  # no device choice above 4000
        tabs.remove_button.click()
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (4000,), 0))

    def test_add_stage_doubles_the_highest_stage_within_the_device_list(self):
        tabs = self.build(state(dpi=800, dpi_choices=REAL_CHOICES))
        tabs.add_button.click()
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (800, 1600), 0))  # not 801
        for stages, expected in (((400, 1001), 35000),  # 2002 is not offered: the next value up
                                 ((400, 30000), 44000),  # 60000 is above the list: capped at its top
                                 ((100, 43800), 44000)):
            self.active(dpi_stages=stages, active_stage=0)
            self.mice.changed.emit(state(dpi=stages[0], dpi_choices=REAL_CHOICES))
            self.assertTrue(tabs.add_button.isEnabled(), stages)
            tabs.add_button.click()
            self.assertEqual(self.mice.calls[-1], ("set_stages", UID, stages + (expected,), 0))
        self.active(dpi_stages=(400, 44000), active_stage=0)
        self.mice.changed.emit(state(dpi=400, dpi_choices=REAL_CHOICES))
        self.assertFalse(tabs.add_button.isEnabled())  # nothing above the top of the list

    def test_a_confirmation_while_typing_does_not_change_the_typed_value(self):
        tabs = self.build(state(dpi=800, dpi_choices=REAL_CHOICES))
        spin = tabs.dpi_box
        spin.setFocus()
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "16")
        self.mice.changed.emit(state(dpi=800, dpi_choices=REAL_CHOICES))  # a slow mouse confirms an earlier edit
        QTest.keyClicks(spin, "00")
        QTest.keyClick(spin, Qt.Key.Key_Return)
        self.assertEqual(self.mice.calls, [("set_stages", UID, (1600,), 0)])
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "1655")  # not offered: snaps to the nearest value
        QTest.keyClick(spin, Qt.Key.Key_Return)
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (1700,), 0))
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "1800")
        tabs.add_button.setFocus()  # leaving the field commits the value; later confirmations show again
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (1800,), 0))
        self.active(dpi_stages=(900, 2000), active_stage=1)
        self.mice.changed.emit(state(dpi=2000, dpi_choices=REAL_CHOICES))
        self.assertEqual(spin.value(), 2000)

    def test_a_value_sent_by_leaving_the_field_snaps_back_when_refused(self):
        tabs = self.build(state(dpi=1600, dpi_choices=REAL_CHOICES))  # "Mouse profile": confirmed is 1600
        tabs.activateWindow()
        QTest.qWaitForWindowActive(tabs)
        spin = tabs.dpi_box
        # Tab away, come back without typing, then the refusal arrives
        spin.setFocus()
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "1800")
        tabs.add_button.setFocus()
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (1800,), 0))  # leaving the field sent it
        spin.setFocus()
        self.mice.problem.emit(UID, "The mouse did not answer.")
        self.assertEqual(spin.value(), 1600)
        self.assertEqual(spin.text(), "1600")
        # switch to another window (sends it), the refusal arrives while away
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "2000")
        other = QWidget()
        self.addCleanup(other.deleteLater)
        other.show()
        other.activateWindow()
        QTest.qWaitForWindowActive(other)
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (2000,), 0))
        self.mice.problem.emit(UID, "The mouse did not answer.")
        self.assertEqual(spin.text(), "1600")

    def test_edits_that_change_nothing_send_nothing(self):
        tabs = self.build()  # "Mouse profile": one stage, 1600, lift-off high
        self.stages(tabs)[0].click()  # the active stage again
        tabs.lod_group.button(2).click()  # the level that is already set
        slider = tabs.sliders[0][0]
        slider.valueChanged.emit(slider.value())  # a drag that ends where it started
        self.assertEqual(self.mice.calls, [])

    def wheel(self, widget):
        event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                            False)
        QApplication.sendEvent(widget, event)
        return event

    def test_wheel_changes_a_setting_only_when_the_control_has_focus(self):
        tabs = self.build()
        tabs.add_button.setFocus()
        spin, level = tabs.dpi_box, tabs.lod_group.button(1)
        slider = tabs.sliders[0][0]
        before = (spin.value(), tabs.lod_group.checkedId(), slider.value())
        for widget in (spin, level, slider):
            self.assertEqual(widget.focusPolicy(), Qt.FocusPolicy.StrongFocus)  # the wheel does not take focus
            self.assertFalse(self.wheel(widget).isAccepted())  # left to the scrolling overview
        self.assertEqual((spin.value(), tabs.lod_group.checkedId(), slider.value()), before)
        self.assertEqual(self.mice.calls, [])
        spin.setFocus()
        self.wheel(spin)
        self.assertEqual(spin.value(), 1550)  # with focus the wheel steps as usual (down: one value lower)
        self.assertEqual(self.mice.calls, [("set_stages", UID, (1550,), 0)])

    def test_spinbox_only_accepts_device_choices(self):
        self.active(dpi_stages=(150, 400), active_stage=0)
        tabs = self.build(state(dpi=150, dpi_choices=(100, 150, 200, 400, 800)))
        spin = self.buddy(tabs, "DPI of this stage")
        self.assertIsInstance(spin, QSpinBox)
        self.assertEqual((spin.minimum(), spin.maximum(), spin.value()), (100, 800, 150))
        Acceptable, Intermediate = QValidator.State.Acceptable, QValidator.State.Intermediate
        self.assertEqual(spin.validate("200", 3)[0], Acceptable)
        self.assertEqual(spin.validate("300", 3)[0], Intermediate)
        spin.stepBy(2)  # steps through the device list, not by a fixed amount
        self.assertEqual(spin.value(), 400)
        self.assertEqual(self.mice.calls, [("set_stages", UID, (400, 400), 0)])
        spin.setFocus()
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, "700")
        QTest.keyClick(spin, Qt.Key.Key_Return)
        self.assertEqual(spin.value(), 800)  # the nearest value the mouse offers
        self.assertEqual(self.mice.calls[-1], ("set_stages", UID, (800, 400), 0))

    def test_lod_offers_only_measured_levels(self):
        tabs = self.build(state(ref=replace(REF, model="0000")))  # an unverified model
        self.assertEqual([b.text() for b in tabs.lod_group.buttons()], ["medium", "high"])
        self.assertEqual([tabs.lod_group.id(b) for b in tabs.lod_group.buttons()], [1, 2])
        self.assertTrue(tabs.lod_group.exclusive())
        self.assertTrue(self.buddy(tabs, "Lift-off height").isAncestorOf(tabs.lod_group.button(1)))
        self.assertEqual(tabs.lod_group.button(1).accessibleName(), "Lift-off height medium")
        self.assertEqual(self.lod(tabs), "high")
        tabs.lod_group.button(1).click()
        self.assertEqual(self.mice.calls, [("set_lod", UID, 1)])

        tabs = self.build(state(lod=0))  # an unmeasured level is not shown
        self.assertEqual(tabs.lod_group.buttons(), [])
        self.assertNotIn("Lift-off height", self.visible_texts(tabs))
        self.assertNotIn("How high you can lift the mouse before it stops tracking.", self.visible_texts(tabs))

    def headings(self, tabs):
        return [l.text() for l in tabs.findChildren(QLabel) if l.property("role") == "section"]

    def test_sections_in_order(self):
        self.assertEqual(self.headings(self.build()), ["Sensitivity (DPI)", "Buttons"])
        tabs = self.build(state(analog=()))
        self.assertEqual(self.headings(tabs), ["Sensitivity (DPI)"])
        self.assertEqual(tabs.findChildren(QSlider), [])

    def test_no_report_rate_or_verification_row(self):
        for s in (state(), state(writable=False)):
            texts = self.visible_texts(self.build(s))
            self.assertNotIn("Report rate", texts)
            self.assertNotIn("Settings verification", texts)

    def test_lift_off_label_and_line(self):
        tabs = self.build()
        self.assertTrue(self.buddy(tabs, "Lift-off height").isAncestorOf(tabs.lod_group.button(1)))
        self.assertIn("How high you can lift the mouse before it stops tracking.", self.visible_texts(tabs))

    def test_stage_dpi_label(self):
        tabs = self.build()
        self.assertIs(self.buddy(tabs, "DPI of this stage"), tabs.dpi_box)

    def test_analog_lines(self):
        texts = self.visible_texts(self.build())
        for line in ("How far you press the button before it clicks.",
                     "How far the button rises before it can click again.", "How strong the click feels."):
            self.assertEqual(texts.count(line), 2, line)  # one per button

    def test_one_problem_label(self):
        tabs = self.build()
        self.assertTrue(tabs.problem_label.isHidden())
        self.mice.problem.emit(UID, "The mouse did not answer.")
        self.assertEqual(tabs.problem_label.text(), "The mouse did not answer.")
        self.assertFalse(tabs.problem_label.isHidden())

    def test_analog_sliders(self):
        tabs = self.build()
        left, right = tabs.sliders
        self.assertEqual([(s.minimum(), s.maximum(), s.value()) for s in left], [(1, 10, 5), (1, 5, 3), (0, 5, 2)])
        self.assertEqual([s.value() for s in right], [4, 1, 0])
        self.assertEqual([g.title() for g in tabs.findChildren(QGroupBox)], ["Left button", "Right button"])
        left[0].setFocus()
        QTest.keyClick(left[0], Qt.Key.Key_Right)
        self.assertEqual(self.mice.calls, [("set_analog", UID, 0, Analog(6, 3, 2))])
        self.assertIn("6", self.visible_texts(tabs))  # the value beside the slider follows it

    def test_changed_signal_updates_without_echo(self):
        tabs = self.build()
        self.active(dpi_stages=(800, 2400), active_stage=1, lod=1, analog=(Analog(9, 2, 1), Analog(4, 1, 0)))
        self.mice.changed.emit(replace(state(dpi=2400, lod=1, analog=(Analog(9, 2, 1), Analog(4, 1, 0))),
                                       ref=replace(REF, unit_id="OTHER")))
        self.assertEqual([b.text() for b in self.stages(tabs)], ["1600 DPI"])  # another mouse's change is ignored
        self.mice.changed.emit(state(dpi=2400, lod=1, analog=(Analog(9, 2, 1), Analog(4, 1, 0))))
        self.assertEqual([b.text() for b in self.stages(tabs)], ["800 DPI", "2400 DPI"])
        self.assertTrue(self.stages(tabs)[1].isChecked())
        self.assertEqual(self.buddy(tabs, "DPI of this stage").value(), 2400)
        self.assertEqual(self.lod(tabs), "medium")
        self.assertEqual([s.value() for s in tabs.sliders[0]], [9, 2, 1])
        self.assertTrue(tabs.add_button.isEnabled())
        self.assertEqual(self.mice.calls, [])

    def test_a_refresh_with_the_shown_values_keeps_a_pick_on_its_way(self):
        tabs = self.build()  # "Mouse profile", lift-off high
        tabs.lod_group.button(1).click()  # medium, not confirmed yet
        self.assertEqual(self.mice.calls, [("set_lod", UID, 1)])
        tabs.show_state(state())  # the regular refresh: the same confirmed values again
        self.assertEqual(self.lod(tabs), "medium")
        self.active(dpi_stages=(800, 1600), active_stage=1)  # a profile switch with the same confirmed values
        tabs.show_state(state())
        self.assertEqual([b.text() for b in self.stages(tabs)], ["800 DPI", "1600 DPI"])
        self.assertEqual(self.mice.calls, [("set_lod", UID, 1)])

    def test_a_pick_the_store_refuses_snaps_back(self):
        errors = self.slot_errors()
        tabs = self.build()  # "Mouse profile": a first edit would create a profile, which a broken file refuses
        tabs.lod_group.button(1).click()
        self.mice.store_error.emit("profiles.json: cannot be written")  # the only answer to that edit
        self.assertEqual(self.lod(tabs), "high")
        sip.delete(mouse_tabs.build_mouse_settings(state(), self.mice))  # tabs of a rebuilt column no longer listen
        self.mice.store_error.emit("profiles.json: cannot be written")
        self.assertEqual(errors, [])

    def slot_errors(self):
        # PyQt6 aborts the process on an exception in a slot unless an excepthook is set; record them instead
        errors = []
        hook = mock.patch("sys.excepthook", lambda *exc: errors.append(exc[1]))
        hook.start()
        self.addCleanup(hook.stop)
        return errors

    def test_no_answer_snaps_the_controls_back_to_the_confirmed_values(self):
        self.active(dpi_stages=(400, 1600), active_stage=1, lod=2, analog=state().analog)  # as the mouse reports
        tabs = self.build()
        self.stages(tabs)[0].click()
        tabs.lod_group.button(1).click()
        tabs.sliders[0][0].setValue(9)
        tabs.dpi_box.setValue(3000)
        self.assertEqual(len(self.mice.calls), 4)
        self.mice.problem.emit(UID, "The mouse did not answer.")  # no changed follows: nothing was confirmed
        self.assertEqual([b.isChecked() for b in self.stages(tabs)], [False, True])
        self.assertEqual(self.lod(tabs), "high")
        self.assertEqual(tabs.sliders[0][0].value(), 5)
        self.assertEqual(tabs.dpi_box.value(), 1600)
        self.assertIn("The mouse did not answer.", self.visible_texts(tabs))
        self.assertEqual(len(self.mice.calls), 4)  # snapping back sends nothing

    def test_writable_flip_in_changed_does_not_break_the_tabs(self):
        errors = self.slot_errors()
        tabs = self.build(state(writable=False))
        self.mice.changed.emit(state(writable=True, dpi=800))
        self.mice.problem.emit(UID, "x")
        tabs = self.build()
        self.mice.changed.emit(state(writable=False, dpi=800))
        self.mice.problem.emit(UID, "x")
        self.assertEqual(errors, [])

    def test_problem_text_is_shown(self):
        tabs = self.build()
        self.mice.problem.emit("OTHER", "not for this mouse")
        self.assertNotIn("not for this mouse", self.visible_texts(tabs))
        self.mice.problem.emit(UID, "DPI and lift-off distance: the mouse reports 800 DPI.")
        self.mice.problem.emit(UID, "The mouse did not answer.")
        line = next(l for l in tabs.findChildren(QLabel) if l.isVisibleTo(tabs) and "did not answer" in l.text())
        self.assertTrue(line.wordWrap())
        self.assertIn("reports 800 DPI", line.text())  # both lines of one burst stay
        tabs.add_button.click()  # the next edit starts with a clean slate
        self.assertFalse(any("did not answer" in t for t in self.visible_texts(tabs)))

    def test_only_the_last_three_problem_lines_stay(self):
        tabs = self.build()
        for i in range(5):
            self.mice.problem.emit(UID, f"line {i}")
        label = next(l for l in tabs.findChildren(QLabel) if l.isVisibleTo(tabs) and "line" in l.text())
        self.assertEqual(label.text(), "line 2\nline 3\nline 4")

    def test_read_only_when_not_writable(self):
        tabs = self.build(state(writable=False))
        for kind in CONTROLS:
            self.assertEqual(tabs.findChildren(kind), [], kind)
        # the page says why, with its "Allow changes" button (tests/test_device_page.py)
        self.assertNotIn('Changing settings on this mouse needs "Allow changes on untested devices".',
                         self.visible_texts(tabs))
        self.assertEqual(self.buddy(tabs, "DPI").text(), "1600")
        self.assertEqual(self.buddy(tabs, "Lift-off height").text(), "high")
        self.mice.changed.emit(state(writable=False, dpi=800))
        self.assertEqual(self.buddy(tabs, "DPI").text(), "800")
        self.assertEqual([l.text() for l in tabs.findChildren(QLabel) if l.text() == "Actuation point"],
                         ["Actuation point", "Actuation point"])
        self.assertEqual(self.buddy(tabs, "Actuation point").text(), "5")

    def test_option_groups_are_reachable_by_keyboard(self):
        self.active(dpi_stages=(400, 1600), active_stage=1)
        tabs = self.build()
        for group in (tabs.stage_group, tabs.lod_group):
            check_group_keyboard(self, group)

    def test_every_control_has_accessible_name_label_buddy_and_pointer_cursor(self):
        self.active(dpi_stages=(400, 1600), active_stage=1)
        tabs = self.build()
        controls = [w for kind in CONTROLS for w in tabs.findChildren(kind) if not w.isHidden()]
        buddies = {l.buddy() for l in tabs.findChildren(QLabel)}
        self.assertGreaterEqual(len(controls), 2 + 2 + 1 + 1 + 6)  # stages, add/remove, spin, lift-off, sliders
        for w in controls:
            self.assertTrue(w.accessibleName(), w)
            self.assertEqual(w.cursor().shape(), Qt.CursorShape.PointingHandCursor, w.accessibleName())
            if not (isinstance(w, QAbstractButton) and w.group()):  # options: see check_group_keyboard
                self.assertTrue(w.focusPolicy() & Qt.FocusPolicy.TabFocus, w.accessibleName())
            if not isinstance(w, QAbstractButton):
                self.assertIn(w, buddies, w.accessibleName())  # a visible label names it
        self.assertEqual(tabs.remove_button.accessibleName(), "Remove stage")
        for b in (tabs.add_button, tabs.remove_button, *self.stages(tabs)):
            self.assertIsInstance(b, QPushButton)
        self.assertEqual(tabs.sliders[1][2].accessibleName(), "Right button: Haptics")

    def test_german_texts(self):
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        tabs = self.build(state(ref=replace(REF, model="0000")))  # an unverified model
        self.assertEqual(self.headings(tabs), ["Empfindlichkeit (DPI)", "Tasten"])
        self.assertEqual((tabs.add_button.text(), tabs.remove_button.text()), ("Stufe hinzufügen", "Stufe entfernen"))
        for text in ("DPI dieser Stufe", "Abhebehöhe",
                     "Wie hoch du die Maus anheben kannst, bevor sie nicht mehr reagiert."):
            self.assertIn(text, self.visible_texts(tabs))
        self.assertEqual([b.text() for b in tabs.lod_group.buttons()], ["mittel", "hoch"])
        self.assertEqual(tabs.lod_group.button(2).accessibleName(), "Abhebehöhe hoch")
        self.assertEqual([g.title() for g in tabs.findChildren(QGroupBox)], ["Linke Taste", "Rechte Taste"])
        for text in ("Auslösepunkt", "Rapid Trigger", "Haptik", "Wie weit du die Taste drückst, bis sie klickt.",
                     "Wie weit die Taste zurückgeht, bis sie wieder klicken kann.",
                     "Wie stark sich der Klick anfühlt."):
            self.assertIn(text, self.visible_texts(tabs))
        tabs = self.build(state(writable=False))
        self.assertEqual(self.buddy(tabs, "Abhebehöhe").text(), "hoch")  # the read-only rows; the page says why



@unittest.skipIf(mouse_tabs is None, "PyQt6 not installed")
class UserSequenceTest(unittest.TestCase):
    """The real MouseService and the measured-mouse fake transport; no hidraw node is opened."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from tuxgear import mouse_service as ms
        from tests.test_mouse_service import ConnMouse, TREF
        for patch in (mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"}),
                      mock.patch.object(ms, "dpi_choices", lambda link: list(REAL_CHOICES))):
            patch.start()
            self.addCleanup(patch.stop)
        self.store = make_store(self)
        self.fake = ConnMouse()
        self.svc = ms.MouseService(self.store, lambda: True, find=lambda transport: [TREF], transport=self.fake,
                                   opener=lambda node, flags: os.open(os.devnull, os.O_RDONLY))
        self.addCleanup(self.svc.stop)
        self.uid = TREF.unit_id
        found = []
        self.svc.mice.connect(found.append)
        self.svc.discover()
        self.wait(lambda: found)
        self.tabs = mouse_tabs.build_mouse_settings(found[-1][0], self.svc)  # "Mouse profile", onboard, 800 DPI
        self.addCleanup(self.tabs.deleteLater)
        self.tabs.show()

    def wait(self, cond, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.app.processEvents()
            if cond():
                return
            time.sleep(0.005)
        self.fail("condition not met")

    def settled(self, stages, active):
        p = self.store.active(self.uid)
        return p is not None and (p.dpi_stages, p.active_stage) == (stages, active) and not self.svc._wanted

    def buttons(self):
        return [b for b in self.tabs.stage_group.buttons() if not b.isHidden()]

    def user_sequence(self, typed, confirm_while_typing):
        # No event processing between the steps: the mouse has confirmed nothing yet, like the slow real one.
        self.tabs.add_button.click()
        self.assertEqual([b.text() for b in self.buttons()], ["800 DPI", "1600 DPI"])  # shown at once, as requested
        self.buttons()[1].click()
        spin = self.tabs.dpi_box
        self.assertEqual(spin.value(), 1600)
        spin.setFocus()
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin, typed[:2])
        if confirm_while_typing:
            self.wait(lambda: self.settled((800, 1600), 1))
        QTest.keyClicks(spin, typed[2:])
        QTest.keyClick(spin, Qt.Key.Key_Return)

    def test_add_select_type_1600_enter_from_mouse_profile(self):
        self.user_sequence("1600", confirm_while_typing=False)
        self.wait(lambda: self.settled((800, 1600), 1))
        self.assertEqual(self.store.active(self.uid).name, "Own profile")
        self.assertEqual(self.fake.dpi, (1600, 1600))
        self.assertEqual([(b.text(), b.isChecked()) for b in self.buttons()], [("800 DPI", False), ("1600 DPI", True)])

    def quick_edits(self, confirm_while_typing):
        self.user_sequence("1200", confirm_while_typing)
        self.wait(lambda: self.settled((800, 1200), 1))
        self.assertEqual(self.fake.dpi, (1200, 1200))
        self.assertEqual([b.text() for b in self.buttons()], ["800 DPI", "1200 DPI"])
        self.assertEqual(self.tabs.dpi_box.value(), 1200)

    def test_quick_edits_keep_every_stage_and_send_the_typed_value(self):
        self.quick_edits(confirm_while_typing=False)

    def test_a_confirmation_while_typing_keeps_the_typed_value(self):
        self.quick_edits(confirm_while_typing=True)


def _slider_point(slider, value=None):
    """Where the handle is (value None) or would be for `value`, in slider coordinates."""
    opt = QStyleOptionSlider()
    slider.initStyleOption(opt)
    style, cc = slider.style(), QStyle.ComplexControl.CC_Slider
    handle = style.subControlRect(cc, opt, QStyle.SubControl.SC_SliderHandle, slider)
    if value is None:
        return handle.center()
    groove = style.subControlRect(cc, opt, QStyle.SubControl.SC_SliderGroove, slider)
    span = groove.width() - handle.width()
    x = groove.x() + QStyle.sliderPositionFromValue(slider.minimum(), slider.maximum(), value, span)
    return QPoint(x + handle.width() // 2, handle.center().y())


@unittest.skipIf(mouse_tabs is None, "PyQt6 not installed")
class AnalogDragTest(unittest.TestCase):
    """Real drags on the analog sliders, the real MouseService and the measured-mouse fake (no hidraw node)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from tuxgear import mouse_service as ms
        from tuxgear.profiles import Profile
        from tests.test_mouse_service import ConnMouse, TREF
        env = mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"})
        env.start()
        self.addCleanup(env.stop)
        self.store = make_store(self)
        self.uid = TREF.unit_id
        own = Profile("Own profile", (800, 1600), 1, 1000, 2, (Analog(5, 2, 3), Analog(5, 2, 3)))
        self.store.put(self.uid, own)
        self.store.set_active(self.uid, own.name)
        self.fake = ConnMouse()
        self.fake.mode, self.fake.dpi = 2, (1600, 1600)  # host mode with the profile applied
        self.gate = None  # (analog value, threading.Event): that write waits until the event is set

        def transport(node, request, match, timeout=1.0):
            if self.gate and request[3] >> 4 == 1 and request[2] == ConnMouse.INDEX[0x1B0C] \
                    and Analog(request[5] >> 2, request[6] >> 2, request[7] >> 2) == self.gate[0]:
                self.gate[1].wait(5)
            return self.fake(node, request, match, timeout)
        self.svc = ms.MouseService(self.store, lambda: True, find=lambda transport: [TREF], transport=transport,
                                   opener=lambda node, flags: os.open(os.devnull, os.O_RDONLY))
        self.addCleanup(self.svc.stop)
        found = []
        self.svc.mice.connect(found.append)
        self.svc.discover()
        self.wait(lambda: found)
        self.tabs = mouse_tabs.build_mouse_settings(found[-1][0], self.svc)
        self.addCleanup(self.tabs.deleteLater)
        self.tabs.resize(400, 600)
        self.tabs.show()
        self.act, self.rt, self.hap = self.tabs.sliders[0]

    def wait(self, cond, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.app.processEvents()
            if cond():
                return
            time.sleep(0.005)
        self.fail("condition not met")

    def press_and_move(self, slider, value):
        start = _slider_point(slider)
        QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        for step in range(1, 5):
            QTest.mouseMove(slider, start + (_slider_point(slider, value) - start) * step / 4)

    def release(self, slider, value):
        QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           _slider_point(slider, value))

    def drag(self, slider, value):
        self.press_and_move(slider, value)
        self.release(slider, value)

    def saved(self):
        return self.store.active(self.uid).analog[0]

    def test_a_confirmation_while_the_handle_is_held_does_not_lose_the_drag(self):
        self.drag(self.act, 7)
        self.press_and_move(self.hap, 5)  # no keyboard focus before: the press itself gives it
        self.wait(lambda: self.saved() == Analog(7, 2, 3))  # actuation confirmed while haptics is held at 5
        self.assertEqual(self.hap.sliderPosition(), 5)  # the held handle did not jump back
        self.release(self.hap, 5)
        self.wait(lambda: self.saved() == Analog(7, 2, 5))
        self.assertEqual(self.fake.analog[0][:3], [7, 2, 5])
        self.assertEqual([s.value() for s in (self.act, self.rt, self.hap)], [7, 2, 5])

    def test_quick_edits_to_one_button_keep_every_field(self):
        held = threading.Event()
        self.addCleanup(held.set)
        self.gate = (Analog(7, 2, 5), held)  # the mouse takes its time with the haptics write
        self.drag(self.act, 7)
        self.wait(lambda: self.saved() == Analog(7, 2, 3))
        self.drag(self.hap, 5)
        self.wait(lambda: self.svc.requested(self.uid).analog[0] == Analog(7, 2, 5))
        self.svc.changed.emit(self.svc._states[self.uid])  # a late confirmation of the actuation edit
        self.assertEqual(self.hap.value(), 5)  # shows what was asked for, not the older confirmation
        self.drag(self.rt, 4)  # built on the pending haptics value
        held.set()
        self.wait(lambda: self.saved() == Analog(7, 4, 5))
        self.assertEqual(self.fake.analog[0][:3], [7, 4, 5])


if __name__ == "__main__":
    unittest.main()
