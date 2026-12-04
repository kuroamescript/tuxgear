import os
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QAbstractButton, QApplication, QListWidget, QMessageBox
except ImportError:
    sound_page = None
else:
    from tuxgear import sound_page, sound_service as ss
    from tests.test_sound_tab import GERMAN, add_atmos, refreshed, sound_service, wait_for

from tuxgear.profiles import ProfileStore, ProfileStoreError
from tuxgear.sound_config import EQ_NODE, SurroundProfile, node_name
from tests.test_hidpp_mouse import ENGLISH
from tests.test_sound_config import wav
from tests.test_sound_service import RESTART, FakeAudio

YES, NO = (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No) if sound_page else (None, None)
DISCORD = "The sound stops for a moment. Restart Discord afterwards."


@unittest.skipIf(sound_page is None, "PyQt6 not installed")
class SoundPageTest(unittest.TestCase):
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
        self.problems = []  # what the Audio tab would show
        self.svc.problem.connect(self.problems.append)

    def stored(self, settings):
        """Start over with these settings stored, as when TuxGear starts with them."""
        self.store.set_sound(settings)
        self.svc = sound_service(self, self.store, self.audio)
        self.svc.problem.connect(self.problems.append)

    def build(self):
        page = sound_page.SoundPage(self.svc)
        self.addCleanup(page.deleteLater)
        page.resize(700, 600)
        page.show()
        refreshed(self.app, self.svc)
        return page

    def texts(self, items: "QListWidget"):
        return [items.item(i).text() for i in range(items.count())]

    def names(self):
        return [p.name for p in self.store.sound().profiles]

    def entry(self, name, path, *more):
        """A profile's list text: name, path as the page shows it, and any line about the file."""
        return "\n".join((name, sound_page.home_path(Path(path)), *more))

    def line(self, page):
        return page.message.text() if not page.message.isHidden() else ""

    def new_wav(self, name, channels=14):
        path = self.wav.with_name(name)
        path.write_bytes(wav(channels=channels))
        return str(path)

    def name_typed(self, text, ok=True):
        return mock.patch.object(sound_page.QInputDialog, "getText", return_value=(text, ok))

    def file_picked(self, path):
        return mock.patch.object(sound_page.QFileDialog, "getOpenFileName", return_value=(path, ""))

    def answered(self, answer):
        return mock.patch.object(sound_page.QMessageBox, "question", return_value=answer)

    # --- surround profiles -----------------------------------------------------------------------

    def test_add_change_and_remove_a_profile(self):
        page = self.build()
        self.assertEqual(self.texts(page.profiles), [self.entry("Dolby Atmos", self.wav)])
        sonic = self.new_wav("second.wav")
        with self.name_typed("  Windows Sonic "), self.file_picked(sonic) as pick:
            page.add_button.click()
        self.assertEqual(self.names(), ["Dolby Atmos", "Windows Sonic"])
        self.assertIn("*.wav", pick.call_args.args[3])
        self.assertEqual(self.texts(page.profiles),
                         [self.entry("Dolby Atmos", self.wav), self.entry("Windows Sonic", sonic)])
        self.assertFalse(page.change_button.isEnabled())
        self.assertFalse(page.remove_button.isEnabled())

        page.profiles.setCurrentRow(1)
        other = self.new_wav("other.wav")
        with self.file_picked(other) as pick:
            page.change_button.click()
        self.assertEqual(pick.call_args.args[2], sonic)  # the dialog opens at the file in use
        self.assertEqual(self.store.sound().profiles[1], SurroundProfile("Windows Sonic", other))
        self.assertEqual(page.profiles.currentItem().text(), self.entry("Windows Sonic", other))  # still selected

        page.profiles.setCurrentRow(0)
        with self.answered(NO) as ask:
            page.remove_button.click()
        self.assertEqual(ask.call_args.args[2], 'Remove the surround profile "Dolby Atmos"? The WAV file stays.')
        self.assertEqual(ask.call_args.args[4], NO)  # No is the default
        self.assertEqual(self.names(), ["Dolby Atmos", "Windows Sonic"])
        with self.answered(YES):
            page.remove_button.click()
        self.assertEqual(self.names(), ["Windows Sonic"])
        self.assertTrue(self.wav.exists())
        self.assertEqual(self.problems, [])
        self.assertEqual(self.line(page), "")

    def test_a_name_that_cannot_be_used_is_a_page_line_and_never_reaches_the_service(self):
        page = self.build()
        sonic = self.new_wav("second.wav")
        cases = [("   ", "The name must not be empty."),
                 (" dolby ATMOS ", 'There is already a surround profile "dolby ATMOS".'),
                 ("x" * 33, "The name can have at most 32 characters.")]
        with mock.patch.object(self.svc, "add_profile") as add, self.file_picked(sonic) as pick:
            for typed, line in cases:
                with self.subTest(typed=typed), self.name_typed(typed):
                    page.add_button.click()
                    self.assertEqual(self.line(page), line)
            with self.name_typed("Sonic", ok=False):  # Cancel
                page.add_button.click()
            self.assertEqual(self.line(page), "")
        add.assert_not_called()
        pick.assert_not_called()  # no file is asked for a name that cannot be used
        self.assertEqual(self.problems, [])
        with self.name_typed("y" * 32), self.file_picked(sonic):
            page.add_button.click()
        self.assertEqual(self.names(), ["Dolby Atmos", "y" * 32])

    def test_an_unusable_wav_is_a_page_line_and_never_reaches_the_service(self):
        page = self.build()
        stereo = self.new_wav("stereo.wav", channels=2)
        page.profiles.setCurrentRow(0)
        with mock.patch.object(self.svc, "add_profile") as add:
            with self.name_typed("Stereo"), self.file_picked(stereo):
                page.add_button.click()
            self.assertEqual(self.line(page), "stereo.wav: The WAV file has 2 channels. A HeSuVi file has 14.")
            with self.file_picked(stereo):
                page.change_button.click()
            self.assertEqual(self.line(page), "stereo.wav: The WAV file has 2 channels. A HeSuVi file has 14.")
            with self.name_typed("Stereo"), self.file_picked(""):  # Cancel in the file dialog
                page.add_button.click()
            self.assertEqual(self.line(page), "")
        add.assert_not_called()
        self.assertEqual(self.problems, [])
        self.assertEqual(self.names(), ["Dolby Atmos"])

    def test_a_name_taken_while_the_file_dialog_was_open_is_refused(self):
        page = self.build()
        sonic = self.new_wav("second.wav")

        def meanwhile(*_):
            self.svc.add_profile("Sonic", sonic)
            return sonic, ""
        with self.name_typed("Sonic"), mock.patch.object(sound_page.QFileDialog, "getOpenFileName",
                                                         side_effect=meanwhile):
            page.add_button.click()
        self.assertEqual(self.line(page), 'There is already a surround profile "Sonic".')

        page.profiles.setCurrentRow(1)

        def removed(*_):
            self.svc.remove_profile("Sonic")
            return sonic, ""
        with mock.patch.object(sound_page.QFileDialog, "getOpenFileName", side_effect=removed), \
                mock.patch.object(self.svc, "add_profile") as add:
            page.change_button.click()
        add.assert_not_called()  # it would add the removed profile again
        self.assertEqual(self.line(page), 'The surround profile "Sonic" was removed meanwhile. Nothing was changed.')

    def test_a_profile_whose_file_cannot_be_used_says_why_in_the_list(self):
        page = self.build()
        self.wav.unlink()
        refreshed(self.app, self.svc)
        self.assertEqual(self.texts(page.profiles),
                         [self.entry("Dolby Atmos", self.wav, "The WAV file is missing or cannot be read.")])
        self.assertEqual(page.profiles.item(0).toolTip(), str(self.wav))

    def test_empty_lists_say_so_and_offer_only_adding(self):
        self.stored(replace(ss.DEFAULT, exceptions=()))
        self.audio.nodes = {EQ_NODE: 71}  # PipeWire runs what the conf holds: no restart is due
        page = self.build()
        for items, empty in ((page.profiles, page.profiles_empty), (page.exceptions, page.exceptions_empty)):
            self.assertEqual(items.count(), 0)
            self.assertFalse(empty.isHidden())
        self.assertEqual(page.profiles_empty.text(),
                         "No surround profile yet. Add one with a HeSuVi WAV file (14 channels).")
        self.assertEqual(page.exceptions_empty.text(), "No exceptions.")
        self.assertEqual([b.text() for b in page.findChildren(QAbstractButton) if b.isVisible() and b.isEnabled()],
                         ["Add profile", "Add"])
        with self.name_typed("OBS"):
            page.add_exception_button.click()
        self.assertTrue(page.exceptions_empty.isHidden())

    def test_a_store_that_cannot_save_is_a_line_with_its_path(self):
        page = self.build()
        sonic = self.new_wav("second.wav")
        with mock.patch.object(self.store, "_save", side_effect=ProfileStoreError("/x/profiles.json: read-only")), \
                self.name_typed("Sonic"), self.file_picked(sonic):
            page.add_button.click()
        self.assertIn("/x/profiles.json: read-only", self.line(page))
        self.assertEqual(self.names(), ["Dolby Atmos"])
        self.assertEqual(self.texts(page.profiles), [self.entry("Dolby Atmos", self.wav)])

    def test_a_broken_store_says_so_and_refuses_changes(self):
        self.store.path.write_text('{"version": 1, "sound": "x"}')
        with self.assertRaises(ProfileStoreError) as failed:
            self.store.load()
        self.svc = sound_service(self, self.store, self.audio)
        page = self.build()
        page.store_failed(str(failed.exception))
        self.assertFalse(page.store_error.isHidden())
        self.assertTrue(page.store_error.text().startswith(f"Profiles cannot be read: {self.store.path}: "))
        self.assertTrue(page.profiles_empty.isHidden())  # the stored profiles are unknown, not missing
        self.assertTrue(page.exceptions_empty.isHidden())
        page.exceptions.setCurrentRow(0)
        for b in (page.add_button, page.change_button, page.remove_button, page.add_exception_button,
                  page.remove_exception_button):
            self.assertFalse(b.isEnabled(), b.text())
        self.assertTrue(page.restart_button.isEnabled())
        page.add_button.click()  # still refused when clicked anyway
        self.assertFalse(page.store_error.isHidden())  # the line stays

    def test_a_profile_removed_while_the_question_was_open_is_not_removed_twice(self):
        page = self.build()
        page.profiles.setCurrentRow(0)

        def meanwhile(*_):
            self.svc.remove_profile("Dolby Atmos")
            return YES
        with mock.patch.object(sound_page.QMessageBox, "question", side_effect=meanwhile), \
                mock.patch.object(self.svc, "remove_profile", wraps=self.svc.remove_profile) as remove:
            page.remove_button.click()
        self.assertEqual(remove.call_count, 1)  # only the one made meanwhile
        self.assertEqual(self.line(page),
                         'The surround profile "Dolby Atmos" was removed meanwhile. Nothing was changed.')

    # --- exceptions ------------------------------------------------------------------------------

    def test_exceptions_add_and_remove(self):
        page = self.build()
        self.assertEqual(self.texts(page.exceptions), ["WEBRTC VoiceEngine", "discord"])
        with self.name_typed("  OBS "):
            page.add_exception_button.click()
        self.assertEqual(self.store.sound().exceptions, ("WEBRTC VoiceEngine", "discord", "OBS"))
        with mock.patch.object(self.svc, "set_exceptions") as change:
            for typed, line in (("  ", "The name must not be empty."),
                                ("DISCORD", '"DISCORD" is already in the list.')):
                with self.subTest(typed=typed), self.name_typed(typed):
                    page.add_exception_button.click()
                    self.assertEqual(self.line(page), line)
            with self.name_typed("Zoom", ok=False):
                page.add_exception_button.click()
        change.assert_not_called()
        self.assertFalse(page.remove_exception_button.isEnabled())
        page.exceptions.setCurrentRow(1)
        page.remove_exception_button.click()
        self.assertEqual(self.store.sound().exceptions, ("WEBRTC VoiceEngine", "OBS"))
        self.assertEqual(self.problems, [])

    def test_a_path_in_the_home_folder_is_shown_with_a_tilde(self):
        self.assertEqual(sound_page.home_path(Path.home() / ".config" / "x.conf"), "~/.config/x.conf")
        self.assertEqual(sound_page.home_path(Path("/etc/x.conf")), "/etc/x.conf")

    # --- restart ---------------------------------------------------------------------------------

    def test_restart_audio_only_when_needed_and_only_after_confirmation(self):
        page = self.build()
        self.assertTrue(page.restart_row.isHidden())
        second = SurroundProfile("Windows Sonic", self.new_wav("second.wav"))
        self.svc.add_profile(second.name, second.wav)  # a new output: PipeWire loads it on a restart
        self.assertFalse(page.restart_row.isHidden())
        self.assertEqual(page.restart_text.text(), "Changes take effect after restarting the audio.")

        with self.answered(NO) as ask:
            page.restart_button.click()
        self.assertEqual(ask.call_args.args[1], "Restart audio")
        self.assertIn(DISCORD, ask.call_args.args[2])
        refreshed(self.app, self.svc)
        self.assertEqual(self.audio.named("systemctl"), [])

        gate = threading.Event()
        answer = self.audio.answer
        self.audio.answer = lambda argv: (gate.wait(3) if argv[0] == "systemctl" else None, answer(argv))[1]
        with self.answered(YES):
            page.restart_button.click()
        self.assertEqual(page.restart_text.text(), "Restarting the audio …")
        self.assertFalse(page.restart_button.isEnabled())  # one restart at a time
        self.audio.nodes[node_name(second)] = 73  # what PipeWire runs after the restart
        gate.set()
        self.assertTrue(wait_for(self.app, lambda: page.restart_row.isHidden()))
        self.assertEqual(self.audio.named("systemctl"), [RESTART])

    # --- lines, keys, names, language ------------------------------------------------------------

    def test_service_problems_show_here_and_the_next_action_clears_them(self):
        page = self.build()
        self.svc.problem.emit("The audio system did not answer in time.")
        self.assertEqual(self.line(page), "The audio system did not answer in time.")
        with self.name_typed("", ok=False):
            page.add_button.click()
        self.assertEqual(self.line(page), "")

    def test_every_control_is_named_and_reachable_in_visual_order(self):
        page = self.build()
        self.svc.add_profile("Sonic", self.new_wav("second.wav"))  # needs a restart
        page.profiles.setCurrentRow(0)
        page.exceptions.setCurrentRow(0)
        for b in page.findChildren(QAbstractButton):
            self.assertEqual(b.accessibleName(), b.text())
            self.assertEqual(b.cursor().shape(), Qt.CursorShape.PointingHandCursor, b.text())
        self.assertEqual(page.profiles.accessibleName(), "Surround profiles")
        self.assertEqual(page.exceptions.accessibleName(), "Exceptions")
        chain, w = [], page.restart_button
        for _ in range(100):
            if (w.focusPolicy() & Qt.FocusPolicy.TabFocus and w.isVisible() and w.isEnabled()
                    and page.isAncestorOf(w)):
                chain.append(w)
            w = w.nextInFocusChain()
            if w is page.restart_button:
                break
        self.assertEqual(chain, [page.restart_button, page.profiles,
                                 page.add_button, page.change_button, page.remove_button, page.exceptions,
                                 page.add_exception_button, page.remove_exception_button])

    def test_german_texts(self):
        os.environ.update(GERMAN)
        page = self.build()
        self.assertEqual([b.text() for b in page.findChildren(QAbstractButton)],
                         ["Audio neu starten", "Profil hinzufügen", "Datei ändern", "Entfernen", "Hinzufügen",
                          "Entfernen"])
        self.assertEqual([page.profiles_group.title(), page.exceptions_group.title()],
                         ["Raumklang-Profile", "Ausnahmen"])
        page.profiles.setCurrentRow(0)
        with self.answered(NO) as ask:
            page.remove_button.click()
        self.assertEqual(ask.call_args.args[1:3], ("Raumklang-Profil entfernen",
                                                   "Raumklang-Profil „Dolby Atmos“ entfernen? Die WAV-Datei bleibt "
                                                   "erhalten."))
        self.svc.add_profile("Sonic", self.new_wav("second.wav"))
        self.assertEqual(page.restart_text.text(), "Änderungen wirken nach dem Neustart des Audios.")
        with self.answered(NO) as ask:
            page.restart_button.click()
        self.assertIn("Der Ton setzt kurz aus. Discord danach neu starten.", ask.call_args.args[2])
        with self.name_typed("x" * 33):
            page.add_button.click()
        self.assertEqual(self.line(page), "Der Name darf höchstens 32 Zeichen haben.")
        for text in [b.text() for b in page.findChildren(QAbstractButton)] + [page.restart_text.text()]:
            self.assertNotIn("—", text)


if __name__ == "__main__":
    unittest.main()
