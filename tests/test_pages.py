import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import Qt, QThreadPool
    from PyQt6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QLabel, QListWidget,
                                 QMessageBox)
    from tuxgear import pages, service, tray
    from tests.test_mouse_tabs import FakeMice, make_store, state
except ImportError:
    pages = None

from dataclasses import replace

from tuxgear.profiles import ProfileStore, ProfileStoreError
from tests.test_hidpp_mouse import REF, profile

UID = REF.unit_id
YES, NO = (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No) if pages else (None, None)

if pages:
    class PageMice(FakeMice):
        def set_auto_apply(self, value):
            self.calls.append(("set_auto_apply", value))
            try:
                self.store.set_auto_apply(value)
            except ProfileStoreError as e:
                self.store_error.emit(str(e))


@unittest.skipIf(pages is None, "PyQt6 not installed")
class ProfilesPageTest(unittest.TestCase):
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

    def make(self, *states, names=("Game",), active=None):
        store = make_store(self)
        for name in names:
            store.put(UID, profile(name=name))
        if active:
            store.set_active(UID, active)
        mice = PageMice(store)
        page = pages.ProfilesPage(store, mice)
        self.addCleanup(page.deleteLater)
        self.changed = []
        page.profiles_changed.connect(self.changed.append)
        page.show()
        if states:
            mice.mice.emit(list(states))
        return page, mice, store

    def texts(self, page):
        return [page.list.item(i).text() for i in range(page.list.count())]

    def select(self, page, text):
        page.list.setCurrentRow(self.texts(page).index(text))

    def enabled(self, page):
        return {b.text(): b.isEnabled() for b in page.buttons}

    def test_mouse_profile_entry_cannot_be_deleted_or_renamed(self):
        page, _, _ = self.make(state())
        self.assertEqual(self.texts(page), ["Mouse profile (active)", "Game"])
        self.select(page, "Mouse profile (active)")
        self.assertEqual(self.enabled(page), {"New profile": True, "Rename": False, "Duplicate": False,
                                              "Delete": False, "Activate": False})
        self.select(page, "Game")
        self.assertEqual(self.enabled(page), {"New profile": True, "Rename": True, "Duplicate": True,
                                              "Delete": True, "Activate": True})

    def test_new_rename_duplicate_delete_update_list_and_store(self):
        page, mice, store = self.make(state(dpi=1200, lod=1, rate_hz=500))
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("  Night ", True)):
            page.new_button.click()
        night = next(p for p in store.profiles(UID) if p.name == "Night")
        self.assertEqual((night.dpi_stages, night.active_stage, night.lod, night.rate_hz, night.analog),
                         ((1200,), 0, 1, 500, state().analog))
        self.assertIsNone(store.active(UID))  # creating does not activate
        self.assertIn("Night", self.texts(page))
        self.assertEqual(page.list.currentItem().text(), "Night")
        page.duplicate_button.click()
        self.assertIn("Night 2", [p.name for p in store.profiles(UID)])
        self.assertEqual(page.list.currentItem().text(), "Night 2")
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Calm", True)) as ask:
            page.rename_button.click()
        self.assertEqual(ask.call_args.kwargs.get("text"), "Night 2")  # the dialog starts with the old name
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game", "Night", "Calm"])
        with mock.patch.object(pages.QMessageBox, "question", return_value=YES):
            page.delete_button.click()
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game", "Night"])
        self.assertEqual(self.texts(page), ["Mouse profile (active)", "Game", "Night"])
        self.assertEqual(self.changed, [UID] * 4)
        self.assertEqual(mice.calls, [])  # nothing of this touches the mouse
        # a taken or empty name is a line on the page, never an exception or an overwrite
        for answer, line in ((("Game", True), 'There is already a profile "Game".'),
                             (("  ", True), "The name must not be empty.")):
            with mock.patch.object(pages.QInputDialog, "getText", return_value=answer):
                page.new_button.click()
            self.assertTrue(page.message.isVisible())
            self.assertEqual(page.message.text(), line)
        self.assertEqual(store.profiles(UID)[0], profile(name="Game"))
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Ignored", False)):
            page.new_button.click()  # Cancel
        self.assertEqual(len(store.profiles(UID)), 2)
        self.assertEqual(len(self.changed), 4)

    def test_mouse_profile_name_is_refused_in_both_languages(self):
        page, _, store = self.make(state())
        for typed in ("Mouse profile", " mouse PROFILE ", "Profil der Maus", "profil der maus"):
            with mock.patch.object(pages.QInputDialog, "getText", return_value=(typed, True)):
                page.new_button.click()
            self.assertEqual(page.message.text(),
                             f'The name "{typed.strip()}" is reserved for the mouse\'s own settings.')
        self.select(page, "Game")
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Mouse profile", True)):
            page.rename_button.click()
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game"])
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Mouse profile", True)):
            page.new_button.click()
        self.assertEqual(page.message.text(),
                         "Der Name „Mouse profile“ ist für die eigenen Einstellungen der Maus reserviert.")

    def test_a_refused_change_is_a_translated_line_not_the_raw_error(self):
        page, _, store = self.make(state())
        self.select(page, "Game")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        with mock.patch.object(store, "duplicate", side_effect=ValueError("no profile 'Game'")):
            page.duplicate_button.click()
        self.assertEqual(page.message.text(), "Es wurde nichts geändert: Das Profil wurde inzwischen entfernt "
                                              "oder der Name ist vergeben.")

    def test_store_errors_show_cause_and_next_step(self):
        page, mice, store = self.make(state())
        self.select(page, "Game")
        with mock.patch.object(store, "duplicate", side_effect=ProfileStoreError("/x/profiles.json: disk full")):
            page.duplicate_button.click()
        self.assertTrue(page.store_error.isVisible())
        self.assertEqual(page.store_error.text(), "Profiles cannot be saved: /x/profiles.json: disk full. "
                         "TuxGear does not change this file. Fix or remove it, then restart TuxGear.")
        mice.store_error.emit("/y/profiles.json: bad JSON")  # e.g. saving an Activate failed in MouseService
        self.assertTrue(page.store_error.text().startswith("Profiles cannot be saved: /y/profiles.json: bad JSON."))
        self.select(page, "Game")
        page.activate_button.click()  # a new action clears action lines, not the store's problem
        self.assertTrue(page.store_error.isVisible())

    def test_a_file_that_failed_to_load_cannot_be_read(self):
        page, mice, store = self.make(state())
        store.path.write_text("[")
        with self.assertRaises(ProfileStoreError):
            store.load()
        mice.store_error.emit(f"{store.path}: bad JSON")  # the load error at start
        self.assertEqual(page.store_error.text(), f"Profiles cannot be read: {store.path}: bad JSON. "
                         "TuxGear does not change this file. Fix or remove it, then restart TuxGear.")

    def test_mouse_gone_while_a_dialog_is_open_changes_nothing(self):
        page, mice, store = self.make(state(), names=("Game", "Work"))
        before = store.path.read_text()

        def vanish(answer):
            def dialog(*_, **__):
                mice.mice.emit([])  # a scan finished while the dialog was open and found no mouse
                return answer
            return dialog
        gone = f"{REF.name} was disconnected meanwhile. Nothing was changed."
        # Called directly, not via click(): an exception inside a Qt slot would abort the whole test run.
        with mock.patch.object(pages.QInputDialog, "getText", side_effect=vanish(("Night", True))):
            page._new()
        self.assertEqual(page.message.text(), gone)
        self.assertTrue(page.message.isVisible())
        for act, patch in ((page._rename, mock.patch.object(pages.QInputDialog, "getText",
                                                            side_effect=vanish(("Calm", True)))),
                           (page._delete, mock.patch.object(pages.QMessageBox, "question", side_effect=vanish(YES)))):
            mice.mice.emit([state()])
            self.select(page, "Work")
            with patch:
                act()
            self.assertEqual(page.message.text(), gone)
        self.assertEqual(store.path.read_text(), before)  # no profile changed, no entry for a missing mouse
        self.assertEqual((mice.calls, self.changed), ([], []))

    def test_activate_calls_mice_activate(self):
        page, mice, store = self.make(state(), names=("Game", "Work"), active="Game")
        self.assertEqual(self.texts(page), ["Mouse profile", "Game (active)", "Work"])
        self.assertEqual(page.list.currentItem().text(), "Game (active)")  # starts on the active one
        self.assertFalse(page.activate_button.isEnabled())
        self.select(page, "Work")
        page.activate_button.click()
        self.assertEqual(mice.calls, [("activate", UID, "Work")])
        self.assertEqual(self.changed, [UID])
        self.select(page, "Mouse profile")
        page.activate_button.click()
        self.assertEqual(mice.calls[-1], ("activate", UID, None))
        # the overview card switched the profile: the list follows
        store.set_active(UID, "Work")
        mice.changed.emit(state())
        self.assertEqual(self.texts(page), ["Mouse profile", "Game", "Work (active)"])
        # without write access a saved profile cannot be activated; Mouse profile always can
        page, mice, _ = self.make(state(writable=False), active="Game")
        self.select(page, "Mouse profile")
        self.assertTrue(page.activate_button.isEnabled())
        self.select(page, "Game (active)")
        self.assertFalse(page.activate_button.isEnabled())

    def test_a_mouse_that_does_not_answer_keeps_its_profiles_editable(self):
        page, mice, store = self.make(state(answering=False), names=("Game", "Work"), active="Game")
        self.assertFalse(page.status.isVisible())
        self.select(page, "Work")
        self.assertEqual(self.enabled(page), {"New profile": True, "Rename": True, "Duplicate": True,
                                              "Delete": True, "Activate": False})
        self.select(page, "Mouse profile")
        self.assertTrue(page.activate_button.isEnabled())  # the way back; MouseService reports no answer
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Night", True)):
            page.new_button.click()
        self.assertIn("Night", [p.name for p in store.profiles(UID)])

    def test_delete_asks_first_and_names_profile(self):
        page, mice, store = self.make(state(), names=("Game", "Work"), active="Game")
        self.select(page, "Work")
        with mock.patch.object(pages.QMessageBox, "question", return_value=NO) as ask:
            page.delete_button.click()
        self.assertIn('"Work"', ask.call_args.args[2])
        self.assertEqual(len(store.profiles(UID)), 2)
        self.select(page, "Game (active)")
        with mock.patch.object(pages.QMessageBox, "question", return_value=YES) as ask:
            page.delete_button.click()
        text = ask.call_args.args[2]
        self.assertIn('"Game"', text)
        self.assertIn("Mouse profile", text)  # deleting the active one says where the mouse goes
        self.assertEqual([p.name for p in store.profiles(UID)], ["Work"])
        self.assertIsNone(store.active(UID))
        self.assertEqual(mice.calls, [("activate", UID, None)])  # the mouse really returns to its own profile
        self.assertEqual(self.texts(page), ["Mouse profile (active)", "Work"])

    def test_empty_state_without_mouse(self):
        page, mice, _ = self.make()
        self.assertEqual(page.status.text(), "Reading devices …")
        mice.mice.emit([])
        self.assertTrue(page.status.isVisible())
        self.assertEqual(page.status.text(), "No configurable mouse found.")
        self.assertFalse(page.list.isVisible())
        self.assertFalse(any(b.isVisible() for b in page.buttons))
        mice.discover_failed.emit("No permission to open the device.")
        self.assertEqual(page.status.text(), "No permission to open the device.")
        mice.mice.emit([state()])
        self.assertFalse(page.status.isVisible())
        self.assertTrue(page.list.isVisible())

    def test_mouse_picker_only_with_two_mice(self):
        other = state(ref=replace(REF, name="Other mouse", unit_id="other", dev=2))
        page, mice, store = self.make(state())
        self.assertFalse(page.mouse_box.isVisible())
        self.assertIn(REF.name, page.list_label.text())  # one mouse: the label names it instead
        mice.mice.emit([state(), other])
        self.assertTrue(page.mouse_box.isVisible())
        self.assertEqual([page.mouse_box.itemText(i) for i in range(2)], [REF.name, "Other mouse"])
        page.mouse_box.setCurrentIndex(1)
        self.assertEqual(self.texts(page), ["Mouse profile (active)"])  # no profiles for the other one
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Mine", True)):
            page.new_button.click()
        self.assertEqual([p.name for p in store.profiles("other")], ["Mine"])
        self.assertEqual(self.changed, ["other"])

    def test_broken_store_disables_changes(self):
        store = ProfileStore(Path(tempfile.mkdtemp()) / "profiles.json")
        store.path.write_text("{")
        with self.assertRaises(ProfileStoreError):
            store.load()
        mice = PageMice(store)
        page = pages.ProfilesPage(store, mice)
        self.addCleanup(page.deleteLater)
        page.show()
        mice.mice.emit([state()])
        self.assertFalse(page.new_button.isEnabled())
        self.assertFalse(any(b.isEnabled() for b in (page.rename_button, page.duplicate_button,
                                                    page.delete_button)))
        mice.store_error.emit(f"{store.path}: Expecting value")  # what app.py emits after a failed load
        self.assertTrue(page.store_error.isVisible())  # the reason the buttons are off
        self.assertIn(str(store.path), page.store_error.text())


@unittest.skipIf(pages is None, "PyQt6 not installed")
class SettingsPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._lang = os.environ.get("LC_ALL")
        os.environ["LC_ALL"] = "en_US.UTF-8"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.proc, self.rules = self.root / "proc", (self.root / "etc", self.root / "lib")
        self.proc.mkdir()
        for d in self.rules:
            d.mkdir()
        for name, value in (("PROC", self.proc), ("RULE_DIRS", self.rules)):
            patcher = mock.patch.object(pages, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        QThreadPool.globalInstance().waitForDone()  # set_experimental starts a scan
        if self._lang is None:
            os.environ.pop("LC_ALL", None)
        else:
            os.environ["LC_ALL"] = self._lang

    def process(self, pid, *argv):
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")

    def make(self, scan=None, store=None):
        scan = scan or service.ScanService(scan=lambda experimental: [])
        store = store or make_store(self)
        mice = PageMice(store)
        page = pages.SettingsPage(scan, mice, store)
        self.addCleanup(page.deleteLater)
        page.show()
        return page, mice, scan

    def test_experimental_checkbox_and_tray_stay_in_sync(self):
        scan = service.ScanService(scan=lambda experimental: [])
        t = tray.Tray(scan)
        page, _, _ = self.make(scan)
        action = next(a for a in t.menu.actions() if a.text() == "Experimental drivers")
        self.assertFalse(page.experimental.isChecked())
        page.experimental.click()
        self.assertTrue(scan.experimental)
        self.assertTrue(action.isChecked())
        action.trigger()
        self.assertFalse(scan.experimental)
        self.assertFalse(page.experimental.isChecked())
        # the tray menu is rebuilt after every scan; the new entry still follows the page
        t.apply([])
        page.experimental.click()
        action = next(a for a in t.menu.actions() if a.text() == "Experimental drivers")
        self.assertTrue(action.isChecked())

    def test_set_experimental_emits_only_on_change(self):
        scan = service.ScanService(scan=lambda experimental: [])
        seen = []
        scan.experimental_changed.connect(seen.append)
        scan.set_experimental(True)
        scan.set_experimental(True)
        scan.set_experimental(False)
        self.assertEqual(seen, [True, False])

    def test_auto_apply_checkbox_calls_service(self):
        page, mice, _ = self.make()
        self.assertTrue(page.auto_apply.isChecked())
        page.auto_apply.click()
        self.assertEqual(mice.calls, [("set_auto_apply", False)])
        self.assertFalse(mice.store.auto_apply)
        # a refused write leaves the box at what the store holds
        with mock.patch.object(mice.store, "_save", side_effect=ProfileStoreError("/x/profiles.json: read-only")):
            page.auto_apply.click()
        self.assertFalse(page.auto_apply.isChecked())
        self.assertIn("read-only", page.store_error.text())

    def test_solaar_hint_from_fake_proc(self):
        self.process(1, "/usr/lib/systemd/systemd")
        self.process(2, "/usr/bin/zsh", "-c", "grep solaar notes.txt")  # mentions solaar, is not Solaar
        self.assertFalse(pages.solaar_running())
        page, _, _ = self.make()
        self.assertFalse(page.solaar_hint.isVisible())
        self.process(3, "/usr/bin/python", "/usr/bin/solaar", "--window=hide")
        self.assertTrue(pages.solaar_running())
        page.hide()
        page.show()  # checked again each time the page is shown
        self.assertTrue(page.solaar_hint.isVisible())
        self.assertEqual(page.solaar_hint.text(),
                         "Solaar is running and resets the mouse to its own values when it connects.")
        (self.proc / "3" / "cmdline").write_bytes(b"solaar\0")
        self.assertTrue(pages.solaar_running())

    def test_solaar_started_with_interpreter_flags_is_found(self):
        self.process(5, "/usr/bin/python3", "-sP", "/usr/bin/solaar", "--window", "hide")  # Arch's shebang
        self.assertTrue(pages.solaar_running())
        (self.proc / "5" / "cmdline").write_bytes(b"/usr/bin/python3\0-s\0-P\0/usr/bin/solaar\0")
        self.assertTrue(pages.solaar_running())
        (self.proc / "5" / "cmdline").write_bytes(b"/usr/bin/zsh\0")
        for argv in (("/usr/bin/git", "-C", "solaar", "status"), ("/usr/bin/less", "-N", "solaar"),
                     ("/usr/bin/code", "-n", "solaar")):  # flags are skipped only for an interpreter
            with self.subTest(argv=argv):
                (self.proc / "6" / "cmdline").parent.mkdir(exist_ok=True)
                (self.proc / "6" / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
                self.assertFalse(pages.solaar_running())

    def test_udev_hint_from_fake_dirs(self):
        self.assertFalse(pages.udev_rule_present())
        page, _, _ = self.make()
        self.assertTrue(page.udev_hint.isVisible())
        self.assertEqual(page.udev_hint.text(),
                         "No permission rule for Logitech receivers is installed. Run install.sh, see README.")
        for d, name in ((self.rules[0], "70-tuxgear.rules"), (self.rules[1], "42-logitech-unify-permissions.rules")):
            (d / name).write_text("")
            self.assertTrue(pages.udev_rule_present())
            page.hide()
            page.show()
            self.assertFalse(page.udev_hint.isVisible())
            (d / name).unlink()

    def test_store_error_is_shown_with_path(self):
        page, mice, _ = self.make()
        self.assertFalse(page.store_error.isVisible())
        mice.store_error.emit("/home/u/.config/tuxgear/profiles.json: bad JSON")
        self.assertTrue(page.store_error.isVisible())
        self.assertEqual(page.store_error.text(), "Profiles cannot be saved: /home/u/.config/tuxgear/profiles.json: "
                         "bad JSON. TuxGear does not change this file. Fix or remove it, then restart TuxGear.")
        self.assertTrue(page.store_error.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
        broken = ProfileStore(self.root / "broken.json")
        broken.path.write_text("[")
        with self.assertRaises(ProfileStoreError):
            broken.load()
        page, mice, _ = self.make(store=broken)
        self.assertFalse(page.auto_apply.isEnabled())  # nothing can be saved to an unreadable file
        mice.store_error.emit(f"{broken.path}: bad JSON")  # the load error at start
        self.assertEqual(page.store_error.text(), f"Profiles cannot be read: {broken.path}: bad JSON. "
                         "TuxGear does not change this file. Fix or remove it, then restart TuxGear.")


@unittest.skipIf(pages is None, "PyQt6 not installed")
class PagesAccessibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._lang = os.environ.get("LC_ALL")

    def tearDown(self):
        if self._lang is None:
            os.environ.pop("LC_ALL", None)
        else:
            os.environ["LC_ALL"] = self._lang

    def build(self):
        store = make_store(self)
        store.put(UID, profile(name="Game"))
        mice = PageMice(store)
        other = state(ref=replace(REF, name="Other mouse", unit_id="other", dev=2))
        profiles = pages.ProfilesPage(store, mice)
        settings = pages.SettingsPage(service.ScanService(scan=lambda experimental: []), mice, store)
        for p in (profiles, settings):
            self.addCleanup(p.deleteLater)
            p.show()
        mice.mice.emit([state(), other])
        return profiles, settings

    def test_accessibility_and_german_texts(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        profiles, settings = self.build()
        controls = [w for p in (profiles, settings) for w in p.findChildren((QAbstractButton, QComboBox, QListWidget))]
        self.assertGreaterEqual(len(controls), 9)
        for w in controls:
            self.assertTrue(w.accessibleName(), w)
            self.assertTrue(w.focusPolicy() & Qt.FocusPolicy.TabFocus, w.accessibleName())
            cursor = w.viewport().cursor() if isinstance(w, QListWidget) else w.cursor()
            self.assertEqual(cursor.shape(), Qt.CursorShape.PointingHandCursor, w.accessibleName())
        for b in profiles.buttons:
            self.assertTrue(b.autoDefault(), b.text())  # Enter presses it, like Space
        buddies = {l.buddy() for p in (profiles, settings) for l in p.findChildren(QLabel) if l.buddy()}
        self.assertTrue({profiles.mouse_box, profiles.list} <= buddies)
        # a hint must not be read as the control's name
        for label in (settings.solaar_hint, settings.udev_hint, settings.store_error, profiles.message,
                      profiles.store_error):
            self.assertTrue(label.wordWrap())

        os.environ["LC_ALL"] = "de_DE.UTF-8"
        profiles, settings = self.build()
        self.assertEqual([b.text() for b in profiles.buttons],
                         ["Neues Profil", "Umbenennen", "Duplizieren", "Löschen", "Aktivieren"])
        self.assertEqual(profiles.list.item(0).text(), "Profil der Maus (aktiv)")
        self.assertEqual(settings.experimental.text(), "Experimentelle Treiber")
        self.assertEqual(settings.auto_apply.text(), "Profil beim Verbinden anwenden")
        self.assertEqual(pages.store_problem("/p.json: kaputt", unreadable=False),
                         "Profile können nicht gespeichert werden: /p.json: kaputt. TuxGear ändert diese Datei "
                         "nicht. Datei reparieren oder entfernen, dann TuxGear neu starten.")
        self.assertEqual(pages.store_problem("/p.json: kaputt", unreadable=True),
                         "Profile können nicht gelesen werden: /p.json: kaputt. TuxGear ändert diese Datei "
                         "nicht. Datei reparieren oder entfernen, dann TuxGear neu starten.")
        for text in ("No configurable mouse found.",
                     "Solaar is running and resets the mouse to its own values when it connects.",
                     "No permission rule for Logitech receivers is installed. Run install.sh, see README.",
                     'Delete the profile "{name}"?', "The name must not be empty.",
                     "{mouse} was disconnected meanwhile. Nothing was changed."):
            self.assertNotEqual(pages.tr(text), text)


if __name__ == "__main__":
    unittest.main()
