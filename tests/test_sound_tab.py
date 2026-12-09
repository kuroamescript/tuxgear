import os
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QSlider
except ImportError:
    sound_tab = None
else:
    from tuxgear import sound_service as ss, sound_tab

from tuxgear.profiles import ProfileStore
from tuxgear.sound_config import EQ_NODE, GAME_SINK, PRESETS, SurroundProfile, Target, write_conf
from tests.test_headset_tabs import check_group_keyboard
from tests.test_hidpp_mouse import ENGLISH
from tests.test_sound_config import wav
from tests.test_sound_service import ATMOS, SPEAKERS, FakeAudio

GERMAN = {"LC_ALL": "de_DE.UTF-8"}
HINT = "In games choose 7.1 or surround output, not headphones."
FREQ_TEXTS = ["32 Hz", "64 Hz", "125 Hz", "250 Hz", "500 Hz", "1 kHz", "2 kHz", "4 kHz", "8 kHz", "16 kHz"]


def wait_for(app, cond, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def sound_service(test, store, audio):
    """A real SoundService on `audio` (a FakeAudio) with every path in a temporary directory. Stored settings are
    in the conf already and running, as after a restart."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    d = Path(tmp.name)
    conf = d / "61-tuxgear-sound.conf"
    if store.sound() is not None:
        write_conf(store.sound(), path=conf)
    svc = ss.SoundService(store, run=audio, which=audio.which, conf=conf)
    test.addCleanup(svc.stop)
    return svc


PROFILES = ("Dolby Atmos", "DTS Headphone:X", "Windows Sonic", "Creative SXFI", "OOYH 7.1")


def add_atmos(test, store, count=1):
    """Store the first `count` PROFILES (Dolby Atmos first), each with a valid WAV; returns the Atmos WAV path."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    paths = [Path(tmp.name) / f"{i}.wav" for i in range(count)]
    for path in paths:
        path.write_bytes(wav())
    store.set_sound(replace(ss.DEFAULT, profiles=tuple(SurroundProfile(n, str(p)) for n, p in zip(PROFILES, paths))))
    return paths[0]


def refreshed(app, svc):
    got = []
    svc.state.connect(got.append)
    svc.refresh()
    assert wait_for(app, lambda: got)
    svc.state.disconnect(got.append)
    return got[-1]


@unittest.skipIf(sound_tab is None, "PyQt6 not installed")
class SoundTabTest(unittest.TestCase):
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
        self.audio = FakeAudio()
        self.wav = add_atmos(self, self.store)
        self.svc = sound_service(self, self.store, self.audio)
        self.problems = []
        self.svc.problem.connect(self.problems.append)

    def build(self, width=420):
        state = refreshed(self.app, self.svc)
        tab = sound_tab.build_sound_tab(state, self.svc)
        self.addCleanup(tab.deleteLater)
        tab.resize(width, 700)
        tab.show()
        self.app.processEvents()
        self.audio.calls.clear()
        return tab

    def texts(self, group):
        return [b.text() for b in group.buttons()]

    def checked(self, group):
        b = group.checkedButton()
        return b.text() if b else None

    def presets(self, tab):
        return [b.text() for b in tab.presets.buttons()]

    def pick_preset(self, tab, index):
        tab.presets.button(index).click()

    def pw_cli(self):
        return self.audio.named("pw-cli")

    def drag(self, slider, value, release=True):
        """What a mouse drag does to the slider: held, moved, released."""
        slider.setSliderDown(True)
        step = 1 if value >= slider.value() else -1
        for v in range(slider.value() + step, value + step, step):
            slider.setSliderPosition(v)
        if release:
            slider.setSliderDown(False)

    def problem_text(self, tab):
        return tab.problem.text() if not tab.problem.isHidden() else ""

    def wheel(self, widget):
        event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                            False)
        QApplication.sendEvent(widget, event)
        return event

    # --- building --------------------------------------------------------------------------------

    def test_rows_options_and_values(self):
        tab = self.build()
        self.assertEqual(self.texts(tab.outputs), ["Dolby Atmos", "EQ only", "Off"])
        self.assertEqual(self.presets(tab), ["Neutral", "Game", "Movie", "Music", "Voice", "Bass", "Own values"])
        self.assertEqual([s.accessibleName() for s in tab.bands], FREQ_TEXTS)
        self.assertEqual(tab.preamp.accessibleName(), "Preamp")
        self.assertEqual([tab.values[s].text() for s in tab.bands], ["0.0"] * 10)  # Neutral; the scale says dB
        self.assertEqual({(s.accessibleDescription(), s.toolTip()) for s in tab.bands}, {("0.0 dB", "0.0 dB")})
        self.assertEqual(tab.values[tab.preamp].text(), "\u22123.0 dB")  # a real minus sign
        self.assertEqual(tab.preamp.accessibleDescription(), "\u22123.0 dB")  # the slider's own value is in steps
        for s in tab.bands:
            self.assertEqual(s.orientation(), Qt.Orientation.Vertical)
            self.assertEqual((s.minimum(), s.maximum(), s.tickInterval()), (-24, 24, 12))  # 0.5 dB steps, ticks 6 dB
            self.assertFalse(s.hasTracking())
        self.assertEqual((tab.preamp.minimum(), tab.preamp.maximum(), tab.preamp.tickInterval()), (-30, 6, 6))  # 0 dB too
        self.assertFalse(tab.preamp.hasTracking())
        self.assertEqual(self.checked(tab.outputs), "Off")  # the Game sink is the default sink
        self.assertEqual(self.checked(tab.presets), "Neutral")
        self.assertTrue(tab.hint.isHidden())
        self.assertTrue(tab.problem.isHidden())

    def test_db_text(self):
        self.assertEqual([sound_tab.db_text(v) for v in (2.5, -0.5, 0.0, 12.0, -15.0)],
                         ["+2.5 dB", "\u22120.5 dB", "0.0 dB", "+12.0 dB", "\u221215.0 dB"])
        with mock.patch.dict(os.environ, GERMAN):
            self.assertEqual(sound_tab.db_text(-0.5), "\u22120,5 dB")
        for v in range(-30, 25):
            self.assertNotIn("\u2014", sound_tab.db_text(v / 2))
            self.assertNotIn("-", sound_tab.db_text(v / 2))  # one minus sign everywhere, never a hyphen

    def test_outputs_leave_out_profiles_whose_file_cannot_run(self):
        state = refreshed(self.app, self.svc)
        self.assertEqual(sound_tab.outputs(state), ((ATMOS, "Dolby Atmos"), (EQ_NODE, "EQ only"), (GAME_SINK, "Off")))
        self.wav.unlink()
        self.assertEqual([t for t, _ in sound_tab.outputs(state)], [EQ_NODE, GAME_SINK])

    def test_off_option_is_target_sink(self):
        state = replace(refreshed(self.app, self.svc), target=Target("g535-sink", "G535", 0x046D, 0x0A87))
        self.assertEqual(sound_tab.outputs(state)[-1], ("g535-sink", "Off"))

    def test_every_control_is_named_labelled_and_reachable(self):
        tab = self.build()
        buddies = {l.buddy() for l in tab.findChildren(QLabel)}
        for s in tab.findChildren(QSlider):
            self.assertIn(s, buddies, s.accessibleName())  # a visible label names it
            self.assertEqual(s.focusPolicy(), Qt.FocusPolicy.StrongFocus)  # the wheel does not take focus
        for w in (*tab.findChildren(QPushButton), *tab.findChildren(QSlider)):
            self.assertEqual(w.cursor().shape(), Qt.CursorShape.PointingHandCursor, w.accessibleName())
            self.assertTrue(w.accessibleName(), w)
        for s in tab.findChildren(QSlider):
            self.assertTrue(s.focusPolicy() & Qt.FocusPolicy.TabFocus, s.accessibleName())
        # an exclusive group is one Tab stop, arrows move inside it
        self.assertTrue(any(b.focusPolicy() & Qt.FocusPolicy.TabFocus for b in tab.outputs.buttons()))
        self.assertEqual(tab.outputs.button(0).accessibleName(), "Surround Dolby Atmos")
        self.assertEqual(tab.presets.button(1).accessibleName(), "Equalizer Game")
        labels = {l.text(): l.buddy() for l in tab.findChildren(QLabel) if l.buddy() is not None}
        self.assertIs(labels["32 Hz"], tab.bands[0])
        self.assertIs(labels["16 kHz"], tab.bands[9])
        self.assertIs(labels["Preamp"], tab.preamp)
        self.assertTrue(labels["Surround"].isAncestorOf(tab.outputs.button(0)))
        self.assertTrue(labels["Equalizer"].isAncestorOf(tab.presets.button(0)))
        self.assertTrue(all(l.property("role") != "section" for l in tab.findChildren(QLabel)))

    def test_german_texts(self):
        os.environ.update(GERMAN)
        self.audio.default = ATMOS
        tab = self.build()
        self.assertEqual(self.texts(tab.outputs), ["Dolby Atmos", "Nur Equalizer", "Aus"])
        self.assertEqual(self.presets(tab), ["Neutral", "Spiel", "Film", "Musik", "Stimme", "Bass", "Eigene Werte"])
        texts = [l.text() for l in tab.findChildren(QLabel)]
        for text in ("Raumklang", "Vorverstärkung", "Equalizer", "32 Hz", "1 kHz"):
            self.assertIn(text, texts)
        self.assertEqual(tab.preamp.accessibleName(), "Vorverstärkung")
        self.assertEqual(tab.values[tab.preamp].text(), "\u22123,0 dB")
        self.assertEqual(tab.outputs.button(2).accessibleName(), "Raumklang Aus")
        self.assertEqual(tab.hint.text(), "Im Spiel 7.1 oder Surround als Ausgabe wählen, nicht Kopfhörer.")
        self.assertFalse(tab.hint.isHidden())

    # --- surround ------------------------------------------------------------------------------

    def test_buttons_follow_the_active_sink_and_the_hint_follows_surround(self):
        tab = self.build()
        for sink, text in ((ATMOS, "Dolby Atmos"), (EQ_NODE, "EQ only"), (GAME_SINK, "Off"), (SPEAKERS, None)):
            with self.subTest(sink=sink):
                self.svc.state.emit(replace(tab.state, active=sink))
                self.assertEqual(self.checked(tab.outputs), text)
                self.assertEqual(tab.hint.isHidden(), sink != ATMOS)
        self.svc.state.emit(replace(tab.state, active=ATMOS))
        self.assertEqual(tab.hint.text(), HINT)

    def test_a_click_switches_once_and_the_shown_output_sends_nothing(self):
        tab = self.build()
        tab.outputs.button(0).click()
        self.assertTrue(wait_for(self.app, lambda: tab.state.active == ATMOS))
        self.assertEqual(self.audio.named("pactl", "set-default-sink"), [["pactl", "set-default-sink", ATMOS]])
        self.assertEqual(self.checked(tab.outputs), "Dolby Atmos")
        self.assertFalse(tab.hint.isHidden())
        tab.outputs.button(0).click()
        self.app.processEvents()
        time.sleep(0.05)
        self.app.processEvents()
        self.assertEqual(len(self.audio.named("pactl", "set-default-sink")), 1)

    def test_a_failed_switch_goes_back_and_says_why(self):
        self.audio.sinks.remove(ATMOS)  # in the conf, not running yet
        tab = self.build()
        tab.outputs.button(0).click()
        self.assertTrue(wait_for(self.app, lambda: self.problems))
        self.assertEqual(self.checked(tab.outputs), "Off")
        self.assertEqual(self.problem_text(tab), 'This output is not running yet. Click "Set up surround", then "Restart audio".')

    # --- equalizer -----------------------------------------------------------------------------

    def test_a_slider_sends_once_when_it_is_let_go_and_shows_custom(self):
        tab = self.build()
        band = tab.bands[0]
        self.drag(band, 5, release=False)
        self.assertEqual(tab.values[band].text(), "+2.5")  # the line follows the handle
        self.app.processEvents()
        self.assertEqual(self.pw_cli(), [])  # nothing while held
        band.setSliderDown(False)
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().gains[0] == 2.5))
        self.assertEqual(len(self.pw_cli()), 2)  # one request, on each running filter sink (EQ only and Atmos)
        self.assertEqual(self.checked(tab.presets), "Own values")
        self.assertEqual(band.accessibleDescription(), "+2.5 dB")

    def test_the_preamp_sends_on_release_too(self):
        tab = self.build()
        self.drag(tab.preamp, -10)
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().preamp == -5.0))
        self.assertEqual(len(self.pw_cli()), 2)
        self.assertEqual(tab.values[tab.preamp].text(), "\u22125.0 dB")

    def test_keyboard_steps_half_a_db(self):
        tab = self.build()
        band = tab.bands[4]
        band.setFocus()
        QTest.keyClick(band, Qt.Key.Key_Up)
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().gains[4] == 0.5))
        self.assertEqual(tab.values[band].text(), "+0.5")

    def test_a_preset_sets_every_slider_and_sends_once(self):
        tab = self.build()
        self.pick_preset(tab, 5)  # Bass
        gains, preamp = PRESETS["Bass"]
        self.assertEqual([s.value() for s in tab.bands], [round(g * 2) for g in gains])
        self.assertEqual(tab.preamp.value(), round(preamp * 2))
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().preset == "Bass"))
        self.app.processEvents()
        self.assertEqual(len(self.pw_cli()), 2)  # one request for all eleven values
        self.assertEqual(self.checked(tab.presets), "Bass")
        self.assertEqual(tab.values[tab.bands[0]].text(), "+6.0")
        self.pick_preset(tab, 5)  # the shown preset again
        self.app.processEvents()
        self.assertEqual(len(self.pw_cli()), 2)

    def test_a_held_slider_is_not_moved_by_a_new_state(self):
        tab = self.build()
        held = tab.bands[3]
        self.drag(held, 6, release=False)
        self.svc.apply_preset("Bass")  # from somewhere else while the handle is held
        gains = PRESETS["Bass"][0]
        self.assertEqual(held.sliderPosition(), 6)
        self.assertEqual(tab.values[held].text(), "+3.0")
        self.assertEqual(tab.bands[0].value(), round(gains[0] * 2))  # the others follow
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().preset == "Bass"))
        held.setSliderDown(False)
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().gains[3] == 3.0))
        self.assertEqual(self.store.sound().gains[:3], gains[:3])  # built on the preset
        self.assertEqual(held.value(), 6)

    def test_a_refused_change_snaps_back_and_says_why(self):
        tab = self.build()
        self.audio.errors["pw-cli"] = subprocess.CalledProcessError(1, ["pw-cli"], "", "Error: unknown object 71\n")
        band = tab.bands[2]
        self.drag(band, 8)
        self.assertTrue(wait_for(self.app, lambda: self.problems))
        self.assertTrue(wait_for(self.app, lambda: band.value() == 0))
        self.assertEqual(tab.values[band].text(), "0.0")
        self.assertEqual(self.checked(tab.presets), "Neutral")
        self.assertEqual(self.problem_text(tab),
                         "The audio system refused the change (Error: unknown object 71).")
        del self.audio.errors["pw-cli"]
        self.drag(band, 2)  # a new edit clears the line of the previous one
        self.assertEqual(self.problem_text(tab), "")

    def test_problem_lines_keep_the_last_three(self):
        tab = self.build()
        for i in range(5):
            self.svc.problem.emit(f"line {i}")
        self.assertEqual(self.problem_text(tab), "line 2\nline 3\nline 4")

    def test_the_wheel_changes_a_slider_only_with_focus(self):
        tab = self.build()
        self.pick_preset(tab, len(PRESETS))
        tab.presets.button(len(PRESETS)).setFocus()
        for s in (tab.preamp, tab.bands[0]):
            self.assertFalse(self.wheel(s).isAccepted())  # left to the scrolling overview
            self.assertEqual(s.value(), round(-3 * 2) if s is tab.preamp else 0)
        self.app.processEvents()
        self.assertEqual(self.pw_cli(), [])
        tab.bands[0].setFocus()
        self.wheel(tab.bands[0])
        self.assertGreater(tab.bands[0].value(), 0)  # with focus the wheel steps as usual

    def test_surround_options_in_rows_of_at_most_three_with_eq_only_and_off_last(self):
        store = ProfileStore(self.store.path.with_name("five.json"))
        store.load()
        add_atmos(self, store, count=5)
        svc = sound_service(self, store, FakeAudio())
        tab = sound_tab.build_sound_tab(refreshed(self.app, svc), svc)
        self.addCleanup(tab.deleteLater)
        self.assertEqual(self.texts(tab.outputs), [*PROFILES, "EQ only", "Off"])
        grid = tab.outputs.button(0).parentWidget().layout()
        cells = [grid.getItemPosition(grid.indexOf(b))[:2] for b in tab.outputs.buttons()]
        self.assertEqual(cells, [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (2, 0), (2, 1)])

    def test_a_slider_let_go_where_it_was_shows_what_the_service_has(self):
        tab = self.build()
        band = tab.bands[1]
        self.audio.gate = threading.Event()  # PipeWire takes its time with the first change
        self.addCleanup(self.audio.gate.set)
        self.audio.errors["pw-cli"] = subprocess.CalledProcessError(1, ["pw-cli"], "", "Error: unknown object 71\n")
        self.drag(band, 4)
        self.assertTrue(self.audio.entered.wait(3))
        band.setSliderDown(True)  # grabbed again at +2.0 dB while the change is on its way
        self.audio.gate.set()
        self.assertTrue(wait_for(self.app, lambda: self.problems))  # refused: the service shows 0.0 dB again
        self.assertEqual(band.sliderPosition(), 4)  # held: not moved
        band.setSliderDown(False)  # let go where it was: no new value to send
        self.assertTrue(wait_for(self.app, lambda: band.value() == 0))
        self.assertEqual(tab.values[band].text(), "0.0")
        self.assertEqual(len(self.pw_cli()), 1)

    def test_preset_options(self):
        tab = self.build()
        self.assertEqual(self.presets(tab), ["Neutral", "Game", "Movie", "Music", "Voice", "Bass", "Own values"])
        self.assertEqual([tab.presets.id(b) for b in tab.presets.buttons()], list(range(len(PRESETS) + 1)))
        self.assertEqual(self.checked(tab.presets), "Neutral")
        with mock.patch.dict(os.environ, GERMAN):
            self.assertEqual(self.presets(self.build())[-1], "Eigene Werte")

    def test_preset_options_are_reachable_with_the_keyboard(self):
        tab = self.build()
        check_group_keyboard(self, tab.presets)

    def test_sliders_hidden_for_a_preset(self):
        tab = self.build()
        self.assertTrue(tab.custom_box.isHidden())

    def test_sliders_shown_for_custom(self):
        self.svc.set_gain(0, 1.0)  # a moved slider leaves no preset
        refreshed(self.app, self.svc)
        tab = self.build()
        self.assertIsNone(tab.state.settings.preset)
        self.assertFalse(tab.custom_box.isHidden())
        self.assertEqual(self.checked(tab.presets), "Own values")

    def test_own_values_shows_sliders_and_sends_nothing(self):
        tab = self.build()
        self.pick_preset(tab, len(PRESETS))
        self.assertFalse(tab.custom_box.isHidden())
        self.assertEqual(self.checked(tab.presets), "Own values")
        self.svc.state.emit(tab.state)  # the same state again
        self.assertFalse(tab.custom_box.isHidden())
        self.assertEqual(self.checked(tab.presets), "Own values")
        self.app.processEvents()
        self.assertEqual(self.pw_cli(), [])
        self.assertEqual(self.store.sound().preset, "Neutral")

    def test_preset_click_applies_and_hides(self):
        tab = self.build()
        self.pick_preset(tab, len(PRESETS))
        self.pick_preset(tab, 1)  # Game
        self.assertTrue(tab.custom_box.isHidden())
        self.assertTrue(wait_for(self.app, lambda: self.store.sound().preset == "Game"))
        self.assertEqual(self.checked(tab.presets), "Game")

    def test_setup_button(self):
        self.assertIsNone(self.build().setup_button)
        calls = []
        state = refreshed(self.app, self.svc)
        tab = sound_tab.build_sound_tab(state, self.svc, on_setup_surround=lambda: calls.append(1))
        self.addCleanup(tab.deleteLater)
        self.assertEqual(tab.setup_button.text(), "Set up surround")
        tab.setup_button.click()
        tab.setup_button.click()
        self.assertEqual(calls, [1, 1])
        with mock.patch.dict(os.environ, GERMAN):
            tab = sound_tab.build_sound_tab(state, self.svc, on_setup_surround=lambda: None)
        self.assertEqual(tab.setup_button.text(), "Raumklang einrichten")
        self.addCleanup(tab.deleteLater)

    def test_bands_wrap_into_two_rows_when_narrow(self):
        tab = self.build(width=900)
        self.pick_preset(tab, len(PRESETS))
        self.app.processEvents()
        first, high = tab.bands[0], tab.bands[5]
        self.assertEqual(first.y(), high.y())  # one row: 32 Hz to 16 kHz
        self.assertGreater(high.x(), first.x())
        tab.resize(300, 700)
        self.app.processEvents()
        self.assertGreater(high.y(), first.y() + first.height())  # 1 kHz to 16 kHz below 32 Hz to 500 Hz
        self.assertEqual(high.x(), first.x())
        self.assertLessEqual(tab.minimumSizeHint().width(), 300)
        tab.resize(900, 700)
        self.app.processEvents()
        self.assertEqual(first.y(), high.y())

    def test_the_service_signals_end_with_the_tab(self):
        from PyQt6 import sip
        from PyQt6.QtCore import QEvent
        tab = sound_tab.build_sound_tab(refreshed(self.app, self.svc), self.svc)
        tab.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.assertTrue(sip.isdeleted(tab))
        # a slot on a deleted widget would raise (and abort the app under PyQt6)
        self.svc.state.emit(refreshed(self.app, self.svc))
        self.svc.problem.emit("late line")


if __name__ == "__main__":
    unittest.main()
