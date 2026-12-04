import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import Qt, QThreadPool
    from PyQt6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QLabel, QMessageBox)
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
class ProfileRowTest(unittest.TestCase):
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

    def make(self, mouse=None, names=("Game",), active=None):
        store = make_store(self)
        for name in names:
            store.put(UID, profile(name=name))
        if active:
            store.set_active(UID, active)
        mice = PageMice(store)
        row = pages.ProfileRow(mouse or state(), mice)
        self.addCleanup(lambda: pages.sip.isdeleted(row) or row.deleteLater())
        self.changed = []
        row.changed.connect(self.changed.append)
        row.show()
        return row, mice, store

    def texts(self, row):
        return [row.combo.itemText(i) for i in range(row.combo.count())]

    def enabled(self, row):
        return {k: a.isEnabled() for k, a in row.actions.items()}

    def listed(self, row, key):
        """The profile names in the submenu of Rename, Duplicate or Delete."""
        row.actions[key].menu().aboutToShow.emit()  # the entries are filled when the submenu opens
        return [a.text() for a in row.actions[key].menu().actions()]

    def choose(self, row, key, name):
        names = self.listed(row, key)
        row.actions[key].menu().actions()[names.index(name.replace("&", "&&"))].trigger()

    def test_combo_lists_mouse_profile_first_and_shows_the_active_one(self):
        row, _, _ = self.make(names=("Game", "Work"), active="Work")
        self.assertEqual(self.texts(row), ["Mouse profile", "Game", "Work"])
        self.assertEqual(row.combo.currentText(), "Work")
        self.assertEqual(row.combo.accessibleName(), "Profile")
        self.assertEqual(row.menu_button.text(), "⋯")
        self.assertEqual(row.menu_button.accessibleName(), "Profile actions")
        self.assertEqual(row.menu_button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual([a.text() for a in row.actions.values()], ["New profile", "Rename", "Duplicate", "Delete"])
        self.assertFalse(row.message.isVisible())

    def test_submenus_list_the_saved_profiles_never_mouse_profile(self):
        row, _, store = self.make(names=("Game", "Work"))
        for key in ("rename", "duplicate", "delete"):
            self.assertEqual(self.listed(row, key), ["Game", "Work"])
        self.assertEqual(self.enabled(row), {"new": True, "rename": True, "duplicate": True, "delete": True})
        store.put(UID, profile(name="Night"))
        row.refill()
        self.assertEqual(self.listed(row, "delete"), ["Game", "Work", "Night"])
        with mock.patch.object(pages.QMessageBox, "question", return_value=YES):
            self.choose(row, "delete", "Work")
        self.assertEqual(self.listed(row, "rename"), ["Game", "Night"])

    def test_submenus_are_disabled_without_saved_profiles(self):
        row, _, _ = self.make(names=())
        self.assertEqual(self.enabled(row), {"new": True, "rename": False, "duplicate": False, "delete": False})

    def test_new_saves_without_activating(self):
        row, mice, store = self.make(state(dpi=1200, lod=1, rate_hz=500))
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("  Night ", True)):
            row.actions["new"].trigger()
        night = next(p for p in store.profiles(UID) if p.name == "Night")
        self.assertEqual((night.dpi_stages, night.active_stage, night.lod, night.rate_hz, night.analog),
                         ((1200,), 0, 1, 500, state().analog))
        self.assertIsNone(store.active(UID))
        self.assertEqual(mice.calls, [])
        self.assertEqual(row.combo.currentText(), "Mouse profile")  # not switched
        self.assertIn("Night", self.texts(row))
        self.assertTrue(row.message.isVisible())
        self.assertEqual(row.message.text(), 'Saved as "Night". Pick it under Profile to use it.')
        self.assertEqual(self.changed, [UID])
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Tag", True)):
            row.actions["new"].trigger()
        self.assertEqual(row.message.text(), "Als „Tag“ gespeichert. Unter Profil auswählen, um es zu benutzen.")

    def test_new_rename_duplicate_delete_update_combo_and_store(self):
        row, mice, store = self.make(names=("Game",), active="Game")
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Night", True)):
            row.actions["new"].trigger()
        self.assertEqual(self.texts(row), ["Mouse profile", "Game", "Night"])
        self.choose(row, "duplicate", "Game")
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game", "Night", "Game 2"])
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Calm", True)) as ask:
            self.choose(row, "rename", "Game")
        self.assertEqual(ask.call_args.kwargs.get("text"), "Game")  # the dialog starts with the old name
        self.assertEqual([p.name for p in store.profiles(UID)], ["Calm", "Night", "Game 2"])
        self.assertEqual(row.combo.currentText(), "Calm")  # an active profile stays active under its new name
        with mock.patch.object(pages.QMessageBox, "question", return_value=YES):
            self.choose(row, "delete", "Calm")
        self.assertEqual([p.name for p in store.profiles(UID)], ["Night", "Game 2"])
        self.assertEqual(self.changed, [UID] * 4)
        self.assertEqual(mice.calls, [("activate", UID, None)])  # only deleting the active one touches the mouse
        # a taken or empty name is a line on the row, never an exception or an overwrite
        before = store.path.read_text()
        for answer, line in ((("Night", True), 'There is already a profile "Night".'),
                             (("  ", True), "The name must not be empty.")):
            with mock.patch.object(pages.QInputDialog, "getText", return_value=answer):
                row.actions["new"].trigger()
            self.assertTrue(row.message.isVisible())
            self.assertEqual(row.message.text(), line)
        self.assertEqual(store.path.read_text(), before)  # the existing "Night" was not overwritten
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Ignored", False)):
            row.actions["new"].trigger()  # Cancel
        self.assertEqual(len(store.profiles(UID)), 2)
        self.assertEqual(len(self.changed), 4)

    def test_mouse_profile_name_is_refused_in_both_languages(self):
        row, _, store = self.make(active="Game")
        for typed in ("Mouse profile", " mouse PROFILE ", "Profil der Maus", "profil der maus"):
            with mock.patch.object(pages.QInputDialog, "getText", return_value=(typed, True)):
                row.actions["new"].trigger()
            self.assertEqual(row.message.text(),
                             f'The name "{typed.strip()}" is reserved for the mouse\'s own settings.')
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Mouse profile", True)):
            self.choose(row, "rename", "Game")
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game"])
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Mouse profile", True)):
            row.actions["new"].trigger()
        self.assertEqual(row.message.text(),
                         "Der Name „Mouse profile“ ist für die eigenen Einstellungen der Maus reserviert.")

    def test_a_refused_change_is_a_translated_line_not_the_raw_error(self):
        row, _, store = self.make(active="Game")
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        with mock.patch.object(store, "duplicate", side_effect=ValueError("no profile 'Game'")):
            self.choose(row, "duplicate", "Game")
        self.assertEqual(row.message.text(), "Es wurde nichts geändert: Das Profil wurde inzwischen entfernt "
                                             "oder der Name ist vergeben.")

    def test_store_errors_go_to_the_window_strip_not_the_row(self):
        row, mice, store = self.make(active="Game")
        seen = []
        mice.store_error.connect(seen.append)
        with mock.patch.object(store, "duplicate", side_effect=ProfileStoreError("/x/profiles.json: disk full")):
            self.choose(row, "duplicate", "Game")
        self.assertEqual(seen, ["/x/profiles.json: disk full"])
        self.assertFalse(row.message.isVisible())
        mice.store_error.emit("/y/profiles.json: bad JSON")  # from the service: the row adds no second line
        self.assertFalse(row.message.isVisible())

    def test_mouse_gone_while_a_dialog_is_open_changes_nothing(self):
        row, mice, store = self.make(names=("Game", "Work"), active="Work")
        before = store.path.read_text()

        def vanish(answer):
            def dialog(*_, **__):
                mice.mice.emit([])  # a scan finished while the dialog was open and found no mouse
                return answer
            return dialog
        gone, lines = (UID, f"{REF.name} was disconnected meanwhile. Nothing was changed."), []
        row.gone.connect(lambda *line: lines.append(line))
        # Called directly, not via trigger(): an exception inside a Qt slot would abort the whole test run.
        with mock.patch.object(pages.QInputDialog, "getText", side_effect=vanish(("Night", True))):
            row._new()
        self.assertEqual(lines, [gone])  # for the window: the row goes with its page
        self.assertFalse(row.message.isVisible())
        self.assertEqual(self.enabled(row), {"new": False, "rename": False, "duplicate": False, "delete": False})
        for act, patch in ((lambda: row._rename("Work"), mock.patch.object(pages.QInputDialog, "getText",
                                                                           side_effect=vanish(("Calm", True)))),
                           (lambda: row._delete("Work"),
                            mock.patch.object(pages.QMessageBox, "question", side_effect=vanish(YES)))):
            mice.mice.emit([state()])
            with patch:
                act()
            self.assertEqual(lines[-1], gone)
        self.assertEqual(len(lines), 3)
        self.assertEqual(store.path.read_text(), before)  # no profile changed, no entry for a missing mouse
        self.assertEqual((mice.calls, self.changed), ([], []))

    def test_picking_activates_and_a_re_pick_sends_nothing(self):
        # was: test_activate_calls_mice_activate (the page's Activate button is the combo now)
        row, mice, store = self.make(names=("Game", "Work"), active="Work")
        row.combo.activated.emit(row.combo.findText("Work"))
        self.assertEqual(mice.calls, [])
        row.combo.activated.emit(row.combo.findText("Game"))
        row.combo.activated.emit(0)
        self.assertEqual(mice.calls, [("activate", UID, "Game"), ("activate", UID, None)])
        self.assertEqual(self.changed, [])
        # another view switched the profile: the combo follows, and sends nothing
        store.set_active(UID, "Game")
        mice.changed.emit(state())
        self.assertEqual(row.combo.currentText(), "Game")
        self.assertEqual(len(mice.calls), 2)
        # a refused switch: back to the profile the store holds
        row.combo.setCurrentIndex(0)
        mice.problem.emit(UID, 'Changing settings on this mouse needs "Allow changes on untested devices".')
        self.assertEqual(row.combo.currentText(), "Game")

    def test_a_mouse_that_does_not_answer_keeps_its_profiles_editable(self):
        row, mice, store = self.make(state(answering=False), names=("Game", "Work"), active="Game")
        self.assertTrue(row.combo.isEnabled())
        self.assertEqual(self.enabled(row), {"new": True, "rename": True, "duplicate": True, "delete": True})
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("Calm", True)):
            self.choose(row, "rename", "Work")  # a saved profile that is not the active one
        with mock.patch.object(pages.QMessageBox, "question", return_value=YES):
            self.choose(row, "delete", "Calm")
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game"])

    def test_mouse_profile_can_be_picked_while_the_mouse_does_not_answer(self):
        row, mice, _ = self.make(state(answering=False), active="Game")
        row.combo.activated.emit(0)
        self.assertEqual(mice.calls, [("activate", UID, None)])

    def test_picking_hides_the_old_action_line(self):
        row, _, _ = self.make()
        with mock.patch.object(pages.QInputDialog, "getText", return_value=("  ", True)):
            row.actions["new"].trigger()
        self.assertTrue(row.message.isVisible())
        row.combo.activated.emit(0)
        self.assertFalse(row.message.isVisible())

    def test_delete_asks_first_and_names_profile(self):
        row, mice, store = self.make(names=("Game", "Work"), active="Work")
        with mock.patch.object(pages.QMessageBox, "question", return_value=NO) as ask:
            self.choose(row, "delete", "Work")
        self.assertIn('"Work"', ask.call_args.args[2])
        self.assertEqual(len(store.profiles(UID)), 2)
        self.assertEqual(self.changed, [])

    def test_delete_active_returns_to_mouse_profile(self):
        row, mice, store = self.make(names=("Game", "Work"), active="Game")
        with mock.patch.object(pages.QMessageBox, "question", return_value=YES) as ask:
            self.choose(row, "delete", "Game")
        text = ask.call_args.args[2]
        self.assertIn('"Game"', text)
        self.assertIn("Mouse profile", text)  # deleting the active one says where the mouse goes
        self.assertEqual([p.name for p in store.profiles(UID)], ["Work"])
        self.assertIsNone(store.active(UID))
        self.assertEqual(mice.calls, [("activate", UID, None)])  # the mouse really returns to its own profile
        self.assertEqual(self.texts(row), ["Mouse profile", "Work"])
        self.assertEqual(row.combo.currentText(), "Mouse profile")
        self.assertEqual(self.changed, [UID])

    def test_the_submenu_entry_survives_its_own_action(self):
        # the list is rebuilt only when opened: refilling inside the triggered slot would free the entry
        row, _, store = self.make(names=("Game", "Work"), active="Game")
        sub = row.actions["duplicate"].menu()
        self.listed(row, "duplicate")
        entry = sub.actions()[0]
        entry.trigger()
        self.assertIn(entry, sub.actions())
        self.assertEqual([p.name for p in store.profiles(UID)], ["Game", "Work", "Game 2"])

    def test_an_ampersand_in_a_name_is_shown_and_used_as_typed(self):
        row, _, store = self.make(names=("Fast & Loud",))
        self.assertEqual(self.listed(row, "rename"), ["Fast && Loud"])
        self.choose(row, "duplicate", "Fast & Loud")
        self.assertEqual([p.name for p in store.profiles(UID)], ["Fast & Loud", "Fast & Loud 2"])

    def test_a_row_deleted_while_the_dialog_is_open_saves_nothing(self):
        row, mice, store = self.make()
        before = store.path.read_text()

        def dialog(*_, **__):
            pages.sip.delete(row)  # the page was torn down while the dialog was open
            return ("Night", True)
        with mock.patch.object(pages.QInputDialog, "getText", side_effect=dialog):
            row._new()  # directly: a trigger on a deleted row would be a Qt slot error
        self.assertEqual(store.path.read_text(), before)

    def test_set_state_follows_the_mouse(self):
        # was: the page's empty state and presence handling
        row, mice, _ = self.make(active="Game")
        mice.mice.emit([])
        self.assertEqual(self.enabled(row), {"new": False, "rename": False, "duplicate": False, "delete": False})
        mice.mice.emit([state()])
        self.assertTrue(row.actions["new"].isEnabled())
        other = state(ref=replace(REF, name="Other mouse", unit_id="other", dev=2))
        mice.changed.emit(other)  # another mouse's news is not ours
        mice.mice.emit([other])
        self.assertFalse(row.actions["new"].isEnabled())

    def test_broken_store_disables_menu(self):
        store = ProfileStore(Path(tempfile.mkdtemp()) / "profiles.json")
        store.path.write_text("{")
        with self.assertRaises(ProfileStoreError):
            store.load()
        mice = PageMice(store)
        row = pages.ProfileRow(state(), mice)
        self.addCleanup(row.deleteLater)
        row.show()
        self.assertFalse(any(a.isEnabled() for a in row.actions.values()))
        mice.store_error.emit(f"{store.path}: Expecting value")  # what app.py emits after a failed load
        self.assertFalse(any(a.isEnabled() for a in row.actions.values()))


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
        action = next(a for a in t.menu.actions() if a.text() == "Allow changes on untested devices")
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
        action = next(a for a in t.menu.actions() if a.text() == "Allow changes on untested devices")
        self.assertTrue(action.isChecked())

    def test_switch_texts_and_the_line_under_the_untested_switch(self):
        page, _, _ = self.make()
        line = "TuxGear changes settings only on devices that were tested. Turn this on to try it on other models."
        self.assertEqual(page.experimental.text(), "Allow changes on untested devices")
        self.assertEqual(page.experimental.accessibleName(), "Allow changes on untested devices")
        self.assertEqual(page.experimental_line.text(), line)
        self.assertEqual(page.experimental.accessibleDescription(), line)  # read with the switch
        self.assertTrue(page.experimental_line.wordWrap())
        self.assertGreater(page.experimental_line.y(), page.experimental.y())  # right under its switch
        self.assertLess(page.experimental_line.y(), page.auto_apply.y())
        self.assertEqual(page.experimental_line.indent(), page.solaar_hint.indent())  # lined up with the text
        self.assertGreater(page.experimental_line.indent(), 0)
        self.assertEqual(page.auto_apply.text(), "Load the saved profile when the mouse connects")
        self.assertEqual(page.auto_apply.accessibleName(), "Load the saved profile when the mouse connects")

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

    def _language_button(self, page, text):
        return next(b for b in page.language_options.buttons if b.text() == text)

    def test_language_options_follow_store(self):
        store = make_store(self)
        store.language = "en"
        page, _, _ = self.make(store=store)
        self.assertEqual([b.text() for b in page.language_options.buttons], ["System language", "Deutsch", "English"])
        self.assertTrue(self._language_button(page, "English").isChecked())

    def test_choosing_language_saves_and_shows_restart(self):
        from tuxgear import i18n
        self.addCleanup(i18n.set_language, None)
        i18n.set_language("en")  # the running language, fixed at start
        store = make_store(self)
        page, _, _ = self.make(store=store)
        self.assertFalse(page.restart_button.isVisible())
        self._language_button(page, "Deutsch").click()
        self.assertEqual(store.language, "de")
        self.assertTrue(page.restart_line.isVisible())
        self.assertEqual(page.restart_line.text(), "The new language shows after TuxGear restarts.")
        self.assertEqual(page.restart_button.text(), "Restart TuxGear")
        self.assertTrue(page.restart_button.isVisible())
        self._language_button(page, "English").click()  # the language already shown: nothing to restart
        self.assertFalse(page.restart_line.isVisible())
        self.assertFalse(page.restart_button.isVisible())
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}):
            self._language_button(page, "System language").click()
            self.assertIsNone(store.language)
            self.assertTrue(page.restart_button.isVisible())  # the system says German, TuxGear shows English
        self._language_button(page, "System language").click()
        self.assertFalse(page.restart_button.isVisible())

    def test_unsupported_system_language_shows_english_so_nothing_to_restart(self):
        from tuxgear import i18n
        self.addCleanup(i18n.set_language, None)
        i18n.set_language(None)
        with mock.patch.dict(os.environ, {"LC_ALL": "fr_FR.UTF-8"}):
            page, _, _ = self.make()
            self._language_button(page, "English").click()
            self.assertFalse(page.restart_button.isVisible())

    def test_german_option_texts(self):
        from tuxgear import i18n
        self.addCleanup(i18n.set_language, None)
        i18n.set_language("de")
        page, _, _ = self.make()
        self.assertEqual([b.text() for b in page.language_options.buttons], ["Systemsprache", "Deutsch", "English"])

    def test_restart_button_exits_with_restart_code(self):
        page, _, _ = self.make()
        self._language_button(page, "Deutsch").click()
        with mock.patch.object(pages.QApplication, "exit") as leave:
            page.restart_button.click()
        leave.assert_called_once_with(pages.RESTART_CODE)

    def test_language_disabled_when_store_broken(self):
        broken = ProfileStore(self.root / "broken.json")
        broken.path.write_text("[")
        with self.assertRaises(ProfileStoreError):
            broken.load()
        page, _, _ = self.make(store=broken)
        self.assertFalse(any(b.isEnabled() for b in page.language_options.buttons))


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
        profiles = pages.ProfileRow(state(), mice)
        settings = pages.SettingsPage(service.ScanService(scan=lambda experimental: []), mice, store)
        for p in (profiles, settings):
            self.addCleanup(p.deleteLater)
            p.show()
        mice.mice.emit([state(), other])
        return profiles, settings

    def test_accessibility_and_german_texts(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        profiles, settings = self.build()
        controls = [w for p in (profiles, settings) for w in p.findChildren((QAbstractButton, QComboBox))]
        self.assertGreaterEqual(len(controls), 4)
        for w in controls:
            self.assertTrue(w.accessibleName(), w)
            self.assertTrue(w.focusPolicy() & Qt.FocusPolicy.TabFocus, w.accessibleName())
            self.assertEqual(w.cursor().shape(), Qt.CursorShape.PointingHandCursor, w.accessibleName())
        buddies = {l.buddy() for p in (profiles, settings) for l in p.findChildren(QLabel) if l.buddy()}
        self.assertIn(profiles.combo, buddies)
        # a hint must not be read as the control's name
        for label in (settings.solaar_hint, settings.udev_hint, settings.store_error, profiles.message):
            self.assertTrue(label.wordWrap())

        os.environ["LC_ALL"] = "de_DE.UTF-8"
        profiles, settings = self.build()
        self.assertEqual([a.text() for a in profiles.actions.values()],
                         ["Neues Profil", "Umbenennen", "Duplizieren", "Löschen"])

        self.assertEqual(profiles.menu_button.accessibleName(), "Profilaktionen")
        self.assertEqual(profiles.combo.itemText(0), "Profil der Maus")
        self.assertEqual(settings.experimental.text(), "Ungetestete Geräte ändern erlauben")
        self.assertEqual(settings.experimental_line.text(),
                         "TuxGear ändert Einstellungen nur an getesteten Geräten. Schalte das ein, um es mit anderen "
                         "Modellen zu versuchen.")
        self.assertEqual(settings.auto_apply.text(), "Gespeichertes Profil laden, wenn sich die Maus verbindet")
        self.assertEqual(pages.store_problem("/p.json: kaputt", unreadable=False),
                         "Profile können nicht gespeichert werden: /p.json: kaputt. TuxGear ändert diese Datei "
                         "nicht. Datei reparieren oder entfernen, dann TuxGear neu starten.")
        self.assertEqual(pages.store_problem("/p.json: kaputt", unreadable=True),
                         "Profile können nicht gelesen werden: /p.json: kaputt. TuxGear ändert diese Datei "
                         "nicht. Datei reparieren oder entfernen, dann TuxGear neu starten.")
        for text in ("Solaar is running and resets the mouse to its own values when it connects.",
                     "No permission rule for Logitech receivers is installed. Run install.sh, see README.",
                     'Delete the profile "{name}"?', "The name must not be empty.",
                     "{mouse} was disconnected meanwhile. Nothing was changed."):
            self.assertNotEqual(pages.tr(text), text)


if __name__ == "__main__":
    unittest.main()
