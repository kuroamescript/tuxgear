"""The Audio page of the window: surround profiles, stream exceptions and the audio restart.

Edits go to SoundService, which answers with a new state. Names and WAV files are checked here before a call, so a
refused name or file is a line on this page and never a problem line in the Audio tab. A dialog runs its own event
loop: what it acts on is taken before it opens and checked again after it closes.
"""
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QFileDialog, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                             QMessageBox, QVBoxLayout, QWidget)

from tuxgear.i18n import tr
from tuxgear.pages import action_button, page_layout
from tuxgear.profiles import store_problem
from tuxgear.sound_config import NAME_MAX, wav_problem
from tuxgear.widgets import control, tone, value_label, wrapping_label

KEY = Qt.ItemDataRole.UserRole  # the profile name or the exception a list entry stands for


def home_path(path: Path) -> str:
    """The path with ~ for the home folder, as file managers show it."""
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


def _ask(parent: QWidget, title: str, text: str) -> bool:
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    return QMessageBox.question(parent, title, text, yes | no, no) == yes


class SoundPage(QWidget):
    def __init__(self, service) -> None:
        super().__init__()
        self.service, self.state = service, None
        self._lines: list[str] = []
        self.setEnabled(False)  # nothing to act on before the service's first state
        box = page_layout(self)
        self.message = tone(value_label(), "error")  # the latest lines: refused names and files, service problems
        self.message.hide()
        self.store_error = tone(value_label(), "error")  # stays: it is why most buttons are off while unreadable
        self.store_error.hide()
        box.addWidget(self.store_error)
        box.addWidget(self.message)

        self.restart_row = QWidget()
        row = QHBoxLayout(self.restart_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.restart_text = wrapping_label()
        self.restart_button = action_button("view-refresh", tr("Restart audio"), self._restart)
        row.addWidget(self.restart_text, 1)
        row.addWidget(self.restart_button)
        box.addWidget(self.restart_row)

        self.profiles_group, self.profiles, self.profiles_empty, buttons = self._section(
            tr("Surround profiles"), tr("No surround profile yet. Add one with a HeSuVi WAV file (14 channels)."))
        self.profiles.setAlternatingRowColors(True)  # an entry has two or three lines: shows where each one starts
        self.add_button = action_button("list-add", tr("Add profile"), self._add)
        self.change_button = action_button("document-open", tr("Change file"), self._change_file)
        self.remove_button = action_button("list-remove", tr("Remove"), self._remove)
        for b in (self.add_button, self.change_button, self.remove_button):
            buttons.addWidget(b)
        buttons.addStretch()
        box.addWidget(self.profiles_group, 2)

        self.exceptions_group, self.exceptions, self.exceptions_empty, buttons = self._section(
            tr("Exceptions"), tr("No exceptions."),
            tr("Programs whose name contains one of these words keep their output when you switch the surround "
               "output."))
        self.add_exception_button = action_button("list-add", tr("Add"), self._add_exception)
        self.remove_exception_button = action_button("list-remove", tr("Remove"), self._remove_exception)
        buttons.addWidget(self.add_exception_button)
        buttons.addWidget(self.remove_exception_button)
        buttons.addStretch()
        box.addWidget(self.exceptions_group, 1)

        service.state.connect(self.show_state)
        service.problem.connect(self._say)

    def _section(self, title: str, empty_text: str, note: str = ""):
        """A titled group: an optional note, a line shown while the list is empty, the list and a button column."""
        group = QGroupBox(title)
        column = QVBoxLayout(group)
        if note:
            column.addWidget(tone(wrapping_label(note), "muted"))
        empty = tone(wrapping_label(empty_text), "muted")
        column.addWidget(empty)
        row = QHBoxLayout()
        items = control(QListWidget(), title)
        items.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        # As tall as its entries (the default asks for ~190 px, so the page would scroll at 900x600), and room for
        # three lines when the window is short or the list is empty.
        items.setSizeAdjustPolicy(QListWidget.SizeAdjustPolicy.AdjustToContents)
        items.setMinimumHeight(3 * items.fontMetrics().lineSpacing() + 2 * items.frameWidth())
        items.currentItemChanged.connect(self._update_buttons)
        row.addWidget(items, 1)
        buttons = QVBoxLayout()
        row.addLayout(buttons)
        column.addLayout(row, 1)
        return group, items, empty, buttons

    # --- showing --------------------------------------------------------------------------------

    def store_failed(self, text: str) -> None:
        self.store_error.setText(store_problem(text, unreadable=self.service.store.broken))
        self.store_error.show()

    def show_state(self, state) -> None:
        self.state = state
        self.setEnabled(True)
        # With an unreadable file the lists show defaults: nothing stored can be changed, and an empty list says
        # nothing. The restart does not touch the file.
        writable = not self.service.store.broken
        for b in (self.add_button, self.add_exception_button):
            b.setEnabled(writable)
        self.restart_row.setVisible(state.needs_restart or state.restarting)
        self.restart_text.setText(tr("Restarting the audio …") if state.restarting
                                  else tr("Changes take effect after restarting the audio."))
        self.restart_button.setEnabled(not state.restarting)
        profiles = []
        for p in state.settings.profiles:
            reason = wav_problem(p.wav)
            profiles.append(("\n".join(t for t in (p.name, home_path(Path(p.wav)), reason) if t), p.name, p.wav))
        self._fill(self.profiles, self.profiles_empty, profiles)
        self._fill(self.exceptions, self.exceptions_empty, [(x, x, "") for x in state.settings.exceptions])
        if not writable:
            self.profiles_empty.hide()
            self.exceptions_empty.hide()
        self._update_buttons()

    @staticmethod
    def _fill(items: QListWidget, empty: QLabel, entries: list[tuple[str, str, str]]) -> None:
        """(text, key, tooltip) per entry. Rebuilt only when a text changed, so selection and scrolling stay.

        An empty list stays: its buttons keep their place, and the line above says what to do.
        """
        if [items.item(i).text() for i in range(items.count())] != [text for text, _, _ in entries]:
            keep = items.currentItem().data(KEY) if items.currentItem() else None
            items.blockSignals(True)
            items.clear()
            for text, key, tip in entries:
                item = QListWidgetItem(text)
                item.setData(KEY, key)
                item.setToolTip(tip)
                items.addItem(item)
                if key == keep:
                    items.setCurrentItem(item)
            items.blockSignals(False)
        empty.setVisible(not entries)

    def _update_buttons(self) -> None:
        writable = not self.service.store.broken
        for button, items in ((self.change_button, self.profiles), (self.remove_button, self.profiles),
                              (self.remove_exception_button, self.exceptions)):
            button.setEnabled(writable and items.currentItem() is not None)

    def _say(self, text: str) -> None:
        self._lines.append(text)
        del self._lines[:-3]
        self._show_lines()

    def _clear(self) -> None:
        self._lines.clear()  # lines belong to the previous action
        self._show_lines()

    def _show_lines(self) -> None:
        self.message.setText("\n".join(self._lines))
        self.message.setVisible(bool(self._lines))

    # --- surround profiles ----------------------------------------------------------------------

    def _names(self) -> list[str]:
        return [p.name for p in self.state.settings.profiles]

    def _name_ok(self, name: str) -> bool:
        if not name:
            problem = tr("The name must not be empty.")
        elif len(name) > NAME_MAX:
            problem = tr("The name can have at most {n} characters.").format(n=NAME_MAX)
        elif name.casefold() in {n.casefold() for n in self._names()}:
            problem = tr('There is already a surround profile "{name}".').format(name=name)
        else:
            return True
        self._say(problem)
        return False

    def _pick_wav(self, start: str) -> str | None:
        """A WAV file picked in the file dialog that can be used; None after Cancel or with a line saying why not."""
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose a HeSuVi WAV file"), start, tr("WAV files (*.wav)"))
        if not path:
            return None
        if (reason := wav_problem(path)) is not None:
            self._say(f"{Path(path).name}: {reason}")
            return None
        return path

    def _add(self) -> None:
        self._clear()
        text, ok = QInputDialog.getText(self, tr("Add profile"), tr("Name"))
        name = text.strip()
        if not ok or not self._name_ok(name):
            return
        profiles = self.state.settings.profiles
        wav = self._pick_wav(str(Path(profiles[-1].wav).parent) if profiles else "")  # HeSuVi files sit together
        if wav is not None and self._name_ok(name):  # checked again: the state may have changed meanwhile
            self.service.add_profile(name, wav)

    def _still_there(self, name: str) -> bool:
        if name in self._names():
            return True
        self._say(tr('The surround profile "{name}" was removed meanwhile. Nothing was changed.').format(name=name))
        return False

    def _change_file(self) -> None:
        self._clear()
        name = self.profiles.currentItem().data(KEY)
        wav = self._pick_wav(next(p.wav for p in self.state.settings.profiles if p.name == name))
        if wav is not None and self._still_there(name):  # add_profile would add a removed one again
            self.service.add_profile(name, wav)  # an existing name gets the new file

    def _remove(self) -> None:
        self._clear()
        name = self.profiles.currentItem().data(KEY)
        if (_ask(self, tr("Remove surround profile"),
                 tr('Remove the surround profile "{name}"? The WAV file stays.').format(name=name))
                and self._still_there(name)):
            self.service.remove_profile(name)

    # --- exceptions -----------------------------------------------------------------------------

    def _add_exception(self) -> None:
        self._clear()
        text, ok = QInputDialog.getText(self, tr("Add exception"), tr("Program name or part of it"))
        word, current = text.strip(), list(self.state.settings.exceptions)
        if not ok:
            return
        if not word:
            self._say(tr("The name must not be empty."))
        elif word.casefold() in {x.casefold() for x in current}:  # streams are matched in any case
            self._say(tr('"{name}" is already in the list.').format(name=word))
        else:
            self.service.set_exceptions([*current, word])

    def _remove_exception(self) -> None:
        self._clear()
        word = self.exceptions.currentItem().data(KEY)
        self.service.set_exceptions([x for x in self.state.settings.exceptions if x != word])

    # --- restart --------------------------------------------------------------------------------

    def _restart(self) -> None:
        self._clear()
        if _ask(self, tr("Restart audio"),
                tr("Restart the audio now? The sound stops for a moment. Restart Discord afterwards.")):
            self.service.restart_audio()
