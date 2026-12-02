"""Profiles and Settings pages of the main window."""
import os
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                             QMessageBox, QPushButton, QStyle, QVBoxLayout, QWidget)

from tuxgear.i18n import tr
from tuxgear.profiles import Profile, ProfileStoreError, store_problem
from tuxgear.widgets import control, tone, value_label, wrapping_label

PROC = Path("/proc")
RULE_DIRS = (Path("/etc/udev/rules.d"), Path("/usr/lib/udev/rules.d"))
RULES = ("70-tuxgear.rules", "42-logitech-unify-permissions.rules")  # TuxGear's own, Solaar's
NAME = Qt.ItemDataRole.UserRole  # profile name of a list entry; None is "Mouse profile"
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
    box.setContentsMargins(0, 0, 0, 0)  # same left edge as the overview's cards
    return box


def action_button(icon: str, text: str, slot) -> QPushButton:
    button = control(QPushButton(QIcon.fromTheme(icon), text), text)  # a theme without the icon shows text only
    button.setAutoDefault(True)  # Enter presses it too, like Space
    button.clicked.connect(slot)
    return button


class ProfilesPage(QWidget):
    """The saved profiles of one mouse. "Mouse profile" is listed first and can only be activated."""
    profiles_changed = pyqtSignal(str)  # unit id, after any change to its profiles or the active one

    def __init__(self, store, mice) -> None:
        super().__init__()
        self.store, self.mice = store, mice
        self.uid: str | None = None
        self._states = {}  # unit id -> MouseState, in discovery order
        box = page_layout(self)
        self.store_error = tone(value_label(), "error")  # stays: it is why the buttons are off while unreadable
        self.store_error.hide()
        self.status = wrapping_label(tr("Reading devices …"))  # also the empty state and a failed discovery
        self.message = tone(value_label(), "error")  # the last refused action or problem line for this mouse
        self.message.hide()
        box.addWidget(self.store_error)
        box.addWidget(self.status)
        box.addWidget(self.message)

        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        self.mouse_row = QWidget()  # only with two or more mice; with one, the list label names it
        row = QHBoxLayout(self.mouse_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.mouse_box = control(QComboBox(), tr("Mouse"))
        self.mouse_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)  # names arrive later
        self.mouse_box.currentIndexChanged.connect(self._mouse_picked)
        label = QLabel(tr("Mouse"))
        label.setBuddy(self.mouse_box)
        row.addWidget(label)
        row.addWidget(self.mouse_box)
        row.addStretch()  # a combo as wide as the page reads like a text field
        body.addWidget(self.mouse_row)
        self.list_label = QLabel()
        body.addWidget(self.list_label)
        lists = QHBoxLayout()
        self.list = control(QListWidget(), tr("Profiles"))
        self.list.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.list_label.setBuddy(self.list)
        self.list.currentItemChanged.connect(self._update_buttons)
        lists.addWidget(self.list, 1)
        buttons = QVBoxLayout()
        self.new_button = action_button("document-new", tr("New profile"), self._new)
        self.rename_button = action_button("edit-rename", tr("Rename"), self._rename)
        self.duplicate_button = action_button("edit-copy", tr("Duplicate"), self._duplicate)
        self.delete_button = action_button("edit-delete", tr("Delete"), self._delete)
        self.activate_button = action_button("dialog-ok-apply", tr("Activate"), self._activate)
        self.buttons = (self.new_button, self.rename_button, self.duplicate_button, self.delete_button,
                        self.activate_button)
        for b in self.buttons:
            buttons.addWidget(b)
        buttons.addStretch()
        lists.addLayout(buttons)
        body.addLayout(lists, 1)
        box.addWidget(self.body, 1)
        self.body.hide()
        box.addStretch()

        mice.mice.connect(self._show_mice)
        mice.changed.connect(self._mouse_changed)
        mice.problem.connect(self._problem)
        mice.discover_failed.connect(self._discover_failed)
        mice.store_error.connect(self._store_failed)

    # --- mice -----------------------------------------------------------------------------------

    def _show_mice(self, states) -> None:
        self._states = {s.ref.unit_id: s for s in states}
        self.mouse_box.blockSignals(True)
        self.mouse_box.clear()
        for s in states:
            self.mouse_box.addItem(s.ref.name, s.ref.unit_id)
        self.mouse_box.setCurrentIndex(max(0, self.mouse_box.findData(self.uid)))
        self.mouse_box.blockSignals(False)
        self.mouse_row.setVisible(len(states) > 1)
        self.status.setText(tr("No configurable mouse found."))
        self.status.setVisible(not states)
        self.body.setVisible(bool(states))
        self._mouse_picked()

    def _mouse_picked(self) -> None:
        uid = self.mouse_box.currentData()
        if uid != self.uid:
            self.message.hide()  # it was about the other mouse
        self.uid = uid
        self.list_label.setText(tr("Profiles of {mouse}").format(mouse=self.mouse_box.currentText()))
        self._fill(self._active())

    def _mouse_changed(self, state) -> None:
        uid = state.ref.unit_id
        if uid in self._states:
            self._states[uid] = state  # writable may have changed
        if uid == self.uid:
            self._fill()  # the overview card may have switched the profile

    def _problem(self, uid: str, text: str) -> None:
        if uid == self.uid:
            self._say(text)
            self._fill()

    def _discover_failed(self, text: str) -> None:
        if not self._states:
            self.status.setText(text)

    # --- list -----------------------------------------------------------------------------------

    def _active(self) -> str | None:
        active = self.store.active(self.uid) if self.uid else None
        return active.name if active else None

    def _selected(self) -> str | None:
        item = self.list.currentItem()
        return item.data(NAME) if item else None

    def _fill(self, keep=...) -> None:
        """Rebuild the list; select `keep`, else the entry selected before, else the active one."""
        if keep is ...:
            keep = self._selected() if self.list.currentItem() else self._active()
        active = self._active()
        names = [None] + [p.name for p in self.store.profiles(self.uid)] if self.uid else []
        self.list.blockSignals(True)
        self.list.clear()
        for name in names:
            text = tr("Mouse profile") if name is None else name
            item = QListWidgetItem(tr("{name} (active)").format(name=text) if name == active else text)
            item.setData(NAME, name)
            self.list.addItem(item)
        if names:
            self.list.setCurrentRow(names.index(keep) if keep in names else names.index(active))
        self.list.blockSignals(False)
        self._update_buttons()

    def _update_buttons(self) -> None:
        state = self._states.get(self.uid)
        name, picked = self._selected(), self.list.currentItem() is not None
        saved = picked and name is not None
        writable = not self.store.broken
        self.new_button.setEnabled(writable and state is not None)
        for b in (self.rename_button, self.duplicate_button, self.delete_button):
            b.setEnabled(writable and saved)
        # "Mouse profile" is the way back and always works; a saved one needs write access to the mouse
        can_apply = name is None or (writable and state is not None and state.writable and state.answering)
        self.activate_button.setEnabled(picked and name != self._active() and can_apply)

    def _say(self, text: str) -> None:
        self.message.setText(text)
        self.message.show()

    def _store_failed(self, text: str) -> None:
        self.store_error.setText(store_problem(text, unreadable=self.store.broken))
        self.store_error.show()

    def _failed(self, e: Exception) -> None:
        if isinstance(e, ProfileStoreError):
            self._store_failed(str(e))
        else:  # the store refused the change (e.g. the profile was deleted meanwhile); its text is English
            self._say(tr("Nothing was changed: the profile was removed meanwhile or the name is taken."))

    def _done(self, uid: str, keep: str | None) -> None:
        if uid == self.uid:
            self._fill(keep)
        self.profiles_changed.emit(uid)

    # --- actions --------------------------------------------------------------------------------
    # A dialog runs its own event loop: a scan may drop the mouse meanwhile, so the unit id is taken before
    # the dialog opens and checked again after it closes.

    def _still_there(self, uid: str, mouse: str) -> bool:
        if uid in self._states:
            return True
        self._say(tr("{mouse} was disconnected meanwhile. Nothing was changed.").format(mouse=mouse))
        return False

    def _ask_name(self, title: str, uid: str, old: str | None = None) -> str | None:
        """The name typed in the dialog, or None after Cancel or a name that cannot be used."""
        mouse = self._states[uid].ref.name
        text, ok = QInputDialog.getText(self, title, tr("Name"), text=old or "")
        if not ok or not self._still_there(uid, mouse):
            return None
        name = text.strip()
        if not name:
            self._say(tr("The name must not be empty."))
            return None
        if name.casefold() in {n.casefold() for n in ("Mouse profile", tr("Mouse profile", "de"))}:
            self._say(tr("The name \"{name}\" is reserved for the mouse's own settings.").format(name=name))
            return None
        if name != old and any(p.name == name for p in self.store.profiles(uid)):
            self._say(tr('There is already a profile "{name}".').format(name=name))
            return None
        return name

    def _new(self) -> None:
        self.message.hide()
        uid = self.uid
        name = self._ask_name(tr("New profile"), uid)
        if name is None:
            return
        s = self._states[uid]  # the mouse's current confirmed values; creating does not activate
        try:
            self.store.put(uid, Profile(name, (s.dpi,), 0, s.rate_hz, s.lod, s.analog))
        except STORE_ERRORS as e:
            self._failed(e)
            return
        self._done(uid, name)

    def _rename(self) -> None:
        self.message.hide()
        uid, old = self.uid, self._selected()
        name = self._ask_name(tr("Rename profile"), uid, old)
        if name is None or name == old:
            return
        try:
            self.store.rename(uid, old, name)  # an active profile stays active under its new name
        except STORE_ERRORS as e:
            self._failed(e)
            return
        self._done(uid, name)

    def _duplicate(self) -> None:
        self.message.hide()
        try:
            copy = self.store.duplicate(self.uid, self._selected())
        except STORE_ERRORS as e:
            self._failed(e)
            return
        self._done(self.uid, copy.name)

    def _delete(self) -> None:
        self.message.hide()
        uid, name = self.uid, self._selected()
        mouse, active = self._states[uid].ref.name, name == self._active()
        question = (tr('Delete the active profile "{name}"? The mouse goes back to its own settings '
                       '(Mouse profile).') if active else tr('Delete the profile "{name}"?')).format(name=name)
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        if QMessageBox.question(self, tr("Delete profile"), question, yes | no, no) != yes:
            return
        if not self._still_there(uid, mouse):
            return
        try:
            self.store.delete(uid, name)  # an active profile hands over to "Mouse profile"
        except STORE_ERRORS as e:
            self._failed(e)
            return
        if active:
            self.mice.activate(uid, None)  # the mouse itself returns to its own profile too
        self._done(uid, self._active())

    def _activate(self) -> None:
        self.message.hide()
        name = self._selected()
        self.mice.activate(self.uid, name)  # saves the choice at once; refusals come back as problem lines
        self._done(self.uid, name)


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
        self.experimental = control(QCheckBox(tr("Experimental drivers")), tr("Experimental drivers"))
        self.experimental.setChecked(scan.experimental)
        self.experimental.toggled.connect(scan.set_experimental)
        scan.experimental_changed.connect(self.experimental.setChecked)  # the tray's toggle; no echo, see service
        self.auto_apply = control(QCheckBox(tr("Apply the profile when the mouse connects")),
                                  tr("Apply the profile when the mouse connects"))
        self.auto_apply.toggled.connect(self._auto_apply)
        self.solaar_hint = tone(wrapping_label(
            tr("Solaar is running and resets the mouse to its own values when it connects.")), "warn")
        style = self.auto_apply.style()
        # Lined up with the option's text: it explains why that option may not hold.
        self.solaar_hint.setIndent(style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
                                   + style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing))
        for w in (self.store_error, self.udev_hint, self.experimental, self.auto_apply, self.solaar_hint):
            box.addWidget(w)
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

    def _auto_apply(self, value: bool) -> None:
        self.mice.set_auto_apply(value)
        self._show_store()  # a refused save leaves the store, and so the box, as it was

    def _store_failed(self, text: str) -> None:
        self.store_error.setText(store_problem(text, unreadable=self.store.broken))
        self.store_error.show()
        self._show_store()
