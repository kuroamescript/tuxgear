"""The profile row of a mouse's page and the Settings page of the main window."""
import os
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
                             QPushButton, QStyle, QStyleOptionButton, QToolButton, QVBoxLayout, QWidget)

from tuxgear.i18n import language, system_language, tr
from tuxgear.profiles import Profile, ProfileStoreError, store_problem
from tuxgear.widgets import (OptionRow, control, option_button, section_label, tone, value_label,
                             wheel_needs_focus, wrapping_label)

PROC = Path("/proc")
RULE_DIRS = (Path("/etc/udev/rules.d"), Path("/usr/lib/udev/rules.d"))
RULES = ("70-tuxgear.rules", "42-logitech-unify-permissions.rules")  # TuxGear's own, Solaar's
STORE_ERRORS = (ProfileStoreError, ValueError)


def solaar_running(proc: Path | None = None) -> bool:
    for cmdline in (proc or PROC).glob("[0-9]*/cmdline"):
        try:
            args = cmdline.read_bytes().split(b"\0")
        except OSError:  # gone meanwhile, or not ours to read
            continue
        # the program, or the interpreter and its script; Python's flags (python3 -sP) come in between.
        # shortcut: a flag with a separate value (python3 -X dev) hides the script, upgrade if Solaar starts so
        if os.path.basename(args[0]).startswith(b"python"):
            args = args[:1] + [a for a in args[1:] if not a.startswith(b"-")]
        args = args[:2]
        if any(os.path.basename(a) == b"solaar" for a in args):
            return True
    return False


def udev_rule_present(dirs: tuple[Path, ...] | None = None) -> bool:
    return any((d / name).exists() for d in dirs or RULE_DIRS for name in RULES)


def page_layout(page: QWidget) -> QVBoxLayout:
    box = QVBoxLayout(page)
    box.setContentsMargins(0, 0, 0, 0)  # same left edge as the device pages
    return box


def action_button(icon: str, text: str, slot) -> QPushButton:
    button = control(QPushButton(QIcon.fromTheme(icon), text), text)  # a theme without the icon shows text only
    button.setAutoDefault(True)  # Enter presses it too, like Space
    button.clicked.connect(slot)
    return button


class ProfileRow(QWidget):
    """The profile of one mouse: a combo that activates what is picked, and a menu to manage the saved profiles.
    "Mouse profile" comes first and is not in the menu's lists: it cannot be renamed or deleted."""
    changed = pyqtSignal(str)  # unit id, after a profile was created, renamed, duplicated or deleted
    gone = pyqtSignal(str, str)  # unit id and the line for the window: the mouse went while a dialog was open

    def __init__(self, state, mice) -> None:
        super().__init__()
        self.mice, self.store = mice, mice.store
        self.uid, self._name = state.ref.unit_id, state.ref.name
        self._state = state  # None while the mouse is gone
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.combo = wheel_needs_focus(control(QComboBox(), tr("Profile")))  # enabled even while the mouse is silent
        self.combo.activated.connect(self._activate)
        label = QLabel(tr("Profile"))
        label.setBuddy(self.combo)
        self.menu_button = control(QToolButton(), tr("Profile actions"))
        self.menu_button.setText("⋯")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.menu_button)
        self.menu_button.setMenu(menu)
        # "new" is an action; the others are submenus listing the saved profiles (their menuAction is the entry)
        self._lists = {key: QMenu(text, menu) for key, text in (
            ("rename", tr("Rename")), ("duplicate", tr("Duplicate")), ("delete", tr("Delete")))}
        self.actions = {"new": menu.addAction(tr("New profile"), self._new)}
        for key, sub in self._lists.items():
            self.actions[key] = menu.addMenu(sub)
            sub.aboutToShow.connect(lambda k=key: self._fill_list(k))
        row.addWidget(label)
        row.addWidget(self.combo, 2)
        row.addWidget(self.menu_button)
        row.addStretch(1)  # a combo as wide as the card reads like a text field
        box.addLayout(row)
        self.message = tone(value_label(), "error")  # the last action's line; store problems show in the window
        self.message.hide()
        box.addWidget(self.message)
        self.set_state(state)
        self.refill()
        mice.mice.connect(self._show_mice)
        mice.changed.connect(self._mouse_changed)
        mice.problem.connect(self._problem)
        mice.store_error.connect(self._update_actions)  # a broken file switches the menu off

    def set_state(self, state) -> None:
        self._state = state
        self._update_actions()

    def _active(self) -> str | None:
        profile = self.store.active(self.uid)
        return profile.name if profile else None

    def refill(self) -> None:
        # "Mouse profile" first: it is always there and is the way back to the mouse's own settings
        names = [p.name for p in self.store.profiles(self.uid)]
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(tr("Mouse profile"), None)
        for name in names:
            self.combo.addItem(name, name)
        self.combo.setCurrentIndex(max(0, self.combo.findData(self._active())))
        self.combo.blockSignals(False)
        self._update_actions()

    def _fill_list(self, key: str) -> None:
        """Filled when opened, never while an entry of it is being triggered (that would free the entry)."""
        sub, slot = self._lists[key], {"rename": self._rename, "duplicate": self._duplicate,
                                       "delete": self._delete}[key]
        sub.clear()
        for p in self.store.profiles(self.uid):
            sub.addAction(p.name.replace("&", "&&"),  # "&" would mark a shortcut letter
                          lambda _checked=False, n=p.name: slot(n))

    def _update_actions(self, *_) -> None:
        writable = not self.store.broken and self._state is not None
        self.actions["new"].setEnabled(writable)
        saved = writable and bool(self.store.profiles(self.uid))
        for key in self._lists:
            self.actions[key].setEnabled(saved)

    # --- mice -----------------------------------------------------------------------------------

    def _show_mice(self, states) -> None:
        self.set_state(next((s for s in states if s.ref.unit_id == self.uid), None))

    def _mouse_changed(self, state) -> None:
        if state.ref.unit_id == self.uid:
            self.set_state(state)
            self.refill()

    def _problem(self, uid: str, *_) -> None:
        if uid == self.uid:
            self.refill()  # a refused switch: back to the profile the store holds

    def _activate(self, index: int) -> None:
        self.message.hide()
        name = self.combo.itemData(index)
        if name != self._active():  # `activated` fires on a re-pick too
            self.mice.activate(self.uid, name)

    def _say(self, text: str, kind: str = "error") -> None:
        tone(self.message, kind)
        self.message.style().unpolish(self.message)  # the stylesheet colours by the tone property
        self.message.style().polish(self.message)
        self.message.setText(text)
        self.message.show()

    def _failed(self, e: Exception) -> None:
        if isinstance(e, ProfileStoreError):
            self.mice.store_error.emit(str(e))  # shown in the window, with the cause and the next step
            self._update_actions()
        else:  # the store refused the change (e.g. the profile was deleted meanwhile); its text is English
            self._say(tr("Nothing was changed: the profile was removed meanwhile or the name is taken."))

    def _done(self) -> None:
        self.refill()
        self.changed.emit(self.uid)

    # --- actions --------------------------------------------------------------------------------
    # A dialog runs its own event loop: a scan may drop the mouse or rebuild the page meanwhile. The dialogs hang
    # off the window, not this row, so a rebuild cannot delete them; after one closes, this row may be gone too.

    def _still_there(self) -> bool:
        if self._state is not None:
            return True
        # the window shows it: this row goes with its page right after
        self.gone.emit(self.uid,
                       tr("{mouse} was disconnected meanwhile. Nothing was changed.").format(mouse=self._name))
        return False

    def _ask_name(self, title: str, old: str | None = None) -> str | None:
        """The name typed in the dialog, or None after Cancel, a name that cannot be used or a vanished row."""
        text, ok = QInputDialog.getText(self.window(), title, tr("Name"), text=old or "")
        if sip.isdeleted(self) or not ok or not self._still_there():
            return None
        name = text.strip()
        if not name:
            self._say(tr("The name must not be empty."))
            return None
        if name.casefold() in {n.casefold() for n in ("Mouse profile", tr("Mouse profile", "de"))}:
            self._say(tr("The name \"{name}\" is reserved for the mouse's own settings.").format(name=name))
            return None
        if name != old and any(p.name == name for p in self.store.profiles(self.uid)):
            self._say(tr('There is already a profile "{name}".').format(name=name))
            return None
        return name

    def _new(self) -> None:
        self.message.hide()
        name = self._ask_name(tr("New profile"))
        if name is None:
            return
        s = self._state  # the mouse's current confirmed values; creating does not activate
        try:
            self.store.put(self.uid, Profile(name, (s.dpi,), 0, s.rate_hz, s.lod, s.analog))
        except STORE_ERRORS as e:
            self._failed(e)
            return
        self._done()
        self._say(tr('Saved as "{name}". Pick it under Profile to use it.').format(name=name), "muted")

    def _rename(self, old: str) -> None:
        self.message.hide()
        name = self._ask_name(tr("Rename profile"), old)
        if name is None or name == old:
            return
        try:
            self.store.rename(self.uid, old, name)  # an active profile stays active under its new name
        except STORE_ERRORS as e:
            self._failed(e)
            return
        self._done()

    def _duplicate(self, name: str) -> None:
        self.message.hide()
        try:
            self.store.duplicate(self.uid, name)
        except STORE_ERRORS as e:
            self._failed(e)
            return
        self._done()

    def _delete(self, name: str) -> None:
        self.message.hide()
        is_active = name == self._active()
        question = (tr('Delete the active profile "{name}"? The mouse goes back to its own settings '
                       '(Mouse profile).') if is_active else tr('Delete the profile "{name}"?')).format(name=name)
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        if QMessageBox.question(self.window(), tr("Delete profile"), question, yes | no, no) != yes:
            return
        if sip.isdeleted(self) or not self._still_there():
            return
        try:
            self.store.delete(self.uid, name)  # an active profile hands over to "Mouse profile"
        except STORE_ERRORS as e:
            self._failed(e)
            return
        if is_active:
            self.mice.activate(self.uid, None)  # the mouse itself returns to its own profile too
        self._done()


LANGUAGES = ((None, "System language"), ("de", "Deutsch"), ("en", "English"))  # language names are never translated
RESTART_CODE = 75  # exit code of the event loop that asks run_app to start TuxGear again


class SettingsPage(QWidget):
    """App-wide switches, and hints about what keeps profiles from working; a hint shows only while true."""

    def __init__(self, scan, mice, store) -> None:
        super().__init__()
        self.store, self.mice = store, mice
        box = page_layout(self)
        self.store_error = tone(value_label(), "error")  # the path is in the text: selectable, to fix or report it
        self.store_error.hide()
        self.udev_hint = tone(wrapping_label(
            tr("No permission rule for Logitech receivers is installed. Run install.sh, see README.")), "warn")
        text = tr("Allow changes on untested devices")
        self.experimental = control(QCheckBox(text), text)
        self.experimental.setChecked(scan.experimental)
        self.experimental.toggled.connect(scan.set_experimental)
        scan.experimental_changed.connect(self.experimental.setChecked)  # the tray's toggle; no echo, see service
        self.experimental_line = tone(wrapping_label(tr(
            "TuxGear changes settings only on devices that were tested. Turn this on to try it on other models.")),
            "muted")
        self.experimental.setAccessibleDescription(self.experimental_line.text())
        text = tr("Load the saved profile when the mouse connects")
        self.auto_apply = control(QCheckBox(text), text)
        self.auto_apply.toggled.connect(self._auto_apply)
        self.solaar_hint = tone(wrapping_label(
            tr("Solaar is running and resets the mouse to its own values when it connects.")), "warn")
        option = QStyleOptionButton()
        self.auto_apply.initStyleOption(option)
        # Lined up with the switch's text (where the style puts it, stylesheet included): each line explains the
        # switch above it.
        indent = self.auto_apply.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, option,
                                                        self.auto_apply).left()
        for line in (self.experimental_line, self.solaar_hint):
            line.setIndent(indent)
        self.language_group = QButtonGroup(self)  # button id = index in LANGUAGES
        buttons = []
        for i, (code, text) in enumerate(LANGUAGES):
            text = tr("System language") if code is None else text
            b = option_button(text, f"{tr('Language')} {text}")
            self.language_group.addButton(b, i)
            buttons.append(b)
        self.language_options = OptionRow(buttons, 3)
        self.language_group.idClicked.connect(self._language)
        self.restart_line = tone(wrapping_label(tr("The new language shows after TuxGear restarts.")), "muted")
        self.restart_button = action_button("view-refresh", tr("Restart TuxGear"),
                                            lambda: QApplication.exit(RESTART_CODE))
        for w in (self.store_error, self.udev_hint, self.experimental, self.experimental_line, self.auto_apply,
                  self.solaar_hint, section_label(tr("Language")), self.language_options, self.restart_line):
            box.addWidget(w)
        box.addWidget(self.restart_button, 0, Qt.AlignmentFlag.AlignLeft)
        box.addStretch()
        self._show_store()
        mice.store_error.connect(self._store_failed)

    def showEvent(self, event) -> None:
        # Checked on every visit: the user may have closed Solaar or installed the rule meanwhile.
        self.solaar_hint.setVisible(solaar_running())
        self.udev_hint.setVisible(not udev_rule_present())
        super().showEvent(event)

    def _show_store(self) -> None:
        self.auto_apply.blockSignals(True)
        self.auto_apply.setChecked(self.store.auto_apply)
        self.auto_apply.blockSignals(False)
        self.auto_apply.setEnabled(not self.store.broken)  # nothing can be saved to an unreadable file
        for b in self.language_options.buttons:
            b.setEnabled(not self.store.broken)
        self.language_group.button([c for c, _ in LANGUAGES].index(self.store.language)).setChecked(True)
        pending = (self.store.language or system_language()) != language()
        self.restart_line.setVisible(pending)
        self.restart_button.setVisible(pending)

    def _language(self, index: int) -> None:
        try:
            self.store.set_language(LANGUAGES[index][0])
        except ProfileStoreError as e:
            self._store_failed(str(e))
        self._show_store()  # a refused save leaves the options as they were

    def _auto_apply(self, value: bool) -> None:
        self.mice.set_auto_apply(value)
        self._show_store()  # a refused save leaves the store, and so the box, as it was

    def _store_failed(self, text: str) -> None:
        self.store_error.setText(store_problem(text, unreadable=self.store.broken))
        self.store_error.show()
        self._show_store()
