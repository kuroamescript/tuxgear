"""Mouse settings tabs below a mouse's card. Edits go to MouseService; its signals update the controls."""
from bisect import bisect_left

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QValidator
from PyQt6.QtWidgets import (QButtonGroup, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSlider,
                             QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from tuxgear.controls.hidpp_mouse import LOD_CHOICES, VERIFIED_MICE, lod_name
from tuxgear.i18n import tr
from tuxgear.profiles import MAX_STAGES, Analog
from tuxgear.theme import GAP
from tuxgear.widgets import (OptionRow, add_row, control, new_form, option_button, section_label, theme_icon, tone,
                             value_label, wheel_needs_focus, wrapping_label)

STAGES_PER_ROW = 3  # when five stages in one row do not fit the column


class ChoiceSpinBox(QSpinBox):
    """Takes only values from the mouse's DPI list; the arrows step through that list."""

    def __init__(self, choices: tuple[int, ...]) -> None:
        super().__init__()
        self.choices = sorted(choices)
        self.setRange(self.choices[0], self.choices[-1])
        self.setKeyboardTracking(False)  # one edit per finished value, not per typed digit

    def stepBy(self, steps: int) -> None:
        i = bisect_left(self.choices, self.value()) + steps
        self.setValue(self.choices[max(0, min(len(self.choices) - 1, i))])

    def validate(self, text: str, pos: int):
        result, text, pos = super().validate(text, pos)
        if result == QValidator.State.Acceptable and self.valueFromText(text) not in self.choices:
            result = QValidator.State.Intermediate  # Enter or leaving the field snaps it via fixup
        return result, text, pos

    def fixup(self, text: str) -> str:
        try:
            v = int(text)
        except ValueError:
            return text
        return self.textFromValue(min(self.choices, key=lambda c: abs(c - v)))


class MouseTabs(QTabWidget):
    """Only settings that work on the device get a tab (DPI always, analog buttons when the mouse has them)."""

    def __init__(self, state, mice) -> None:
        super().__init__()
        self.state, self.mice, self.uid = state, mice, state.ref.unit_id
        # Fixed at build: a flip of "Experimental drivers" makes the window build a new column.
        self.writable = state.writable
        self._problem_labels: list[QLabel] = []
        self._lines: list[str] = []
        self._values: dict[str, QLabel] = {}  # read-only mode: setting -> value label
        self.stage_group = QButtonGroup(self)
        self.lod_group = QButtonGroup(self)  # lift-off levels, button id = level
        self.add_button = self.remove_button = self.dpi_box = self.stage_row = None
        self.sliders: list[tuple[QSlider, QSlider, QSlider]] = []
        self._slider_values: list[tuple[QLabel, QLabel, QLabel]] = []
        self.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        self.addTab(self._page(self._dpi_form()), theme_icon("speedometer"), tr("DPI"))
        if state.analog:
            self.addTab(self._page(self._analog_box()), theme_icon("input-mouse"), tr("Analog buttons"))
        self._refresh()
        mice.changed.connect(self.show_state)
        mice.problem.connect(self._problem)
        mice.store_error.connect(self._store_failed)

    # --- building -------------------------------------------------------------------------------

    def _page(self, content) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, GAP, 0, 0)
        box.setSpacing(GAP)
        problem = tone(value_label(), "error")  # the latest problem lines for this mouse, at the top of every tab
        problem.hide()
        self._problem_labels.append(problem)
        box.addWidget(problem)
        if not self.writable:
            box.addWidget(tone(wrapping_label(tr("Changing settings needs Experimental drivers for this mouse.")),
                               "warn"))
        box.addLayout(content)
        box.addStretch()
        return page

    def _value_row(self, form: QFormLayout, key: str, text: str) -> None:
        self._values[key] = value_label()
        add_row(form, text, self._values[key])

    def _dpi_form(self) -> QFormLayout:
        s, form = self.state, new_form()
        if not self.writable:
            self._value_row(form, "dpi", tr("DPI"))
        else:
            form.addRow(section_label(tr("DPI stages")))
            # All created up front, extra ones hidden: the Tab order stays put. The list owns them until the row does.
            chips = [option_button("", "", widest="00000 DPI") for _ in range(MAX_STAGES)]
            for i, chip in enumerate(chips):
                self.stage_group.addButton(chip, i)
            self.stage_row = OptionRow(chips, STAGES_PER_ROW)
            self.stage_group.idClicked.connect(self._pick_stage)
            form.addRow(self.stage_row)
            buttons = QHBoxLayout()
            buttons.setSpacing(8)  # a nested layout in a form with two spacings would get none
            self.add_button = control(QPushButton(tr("Add stage")), tr("Add stage"))
            self.remove_button = control(QPushButton(tr("Remove stage")), tr("Remove stage"))
            for b, slot in ((self.add_button, self._add_stage), (self.remove_button, self._remove_stage)):
                b.setAutoDefault(True)
                b.clicked.connect(slot)
                buttons.addWidget(b)
            buttons.addStretch()
            form.addRow(buttons)
            if s.dpi_choices:
                self.dpi_box = wheel_needs_focus(control(ChoiceSpinBox(s.dpi_choices), tr("Stage DPI")))
                self.dpi_box.setMaximumWidth(200)  # five digits; a wider field reads like a text field
                self.dpi_box.valueChanged.connect(self._dpi_changed)
                # Leaving the field commits like Enter but Qt keeps the "modified" flag; the typing guard in
                # _show_stages must protect only text not sent yet.
                self.dpi_box.editingFinished.connect(lambda: self.dpi_box.lineEdit().setModified(False))
                add_row(form, tr("Stage DPI"), self.dpi_box)
        if s.rate_hz:
            self._value_row(form, "rate", tr("Report rate"))  # read-only: the mouse keeps its rate on writes
        # shortcut: MouseState has no lift-off capability flag; upgrade when the device reports its levels.
        if s.lod in LOD_CHOICES:
            if self.writable:
                levels = [option_button(lod_name(lod), f"{tr('Lift-off distance')} {lod_name(lod)}")
                          for lod in LOD_CHOICES]
                for lod, b in zip(LOD_CHOICES, levels):
                    self.lod_group.addButton(b, lod)
                self.lod_group.idClicked.connect(self._lod_picked)
                add_row(form, tr("Lift-off distance"), OptionRow(levels, len(levels)))
            else:
                self._value_row(form, "lod", tr("Lift-off distance"))
        self._value_row(form, "verification", tr("Settings verification"))  # the card has the battery one
        return form

    def _analog_box(self) -> QVBoxLayout:
        box = QVBoxLayout()
        names = (tr("Actuation point"), tr("Rapid trigger"), tr("Haptics"))
        for b in range(len(self.state.analog)):
            button = (tr("Left button"), tr("Right button"))[b]
            group, form = QGroupBox(button), new_form()
            group.setLayout(form)
            box.addWidget(group)
            if not self.writable:
                for i, name in enumerate(names):
                    self._value_row(form, f"analog{b}.{i}", name)
                continue
            sliders, values = [], []
            for i, (name, lowest, top) in enumerate(zip(names, (1, 1, 0), self.state.analog_limits)):
                slider = control(QSlider(Qt.Orientation.Horizontal), f"{button}: {name}")
                slider.setRange(lowest, top)
                slider.setPageStep(1)
                slider.setTracking(False)  # one write when the drag ends, not one per pixel
                wheel_needs_focus(slider)
                value = QLabel()
                value.setMinimumWidth(value.fontMetrics().horizontalAdvance(str(top)))  # no jump at "10"
                slider.sliderMoved.connect(value.setNum)
                slider.valueChanged.connect(value.setNum)
                slider.valueChanged.connect(lambda _, b=b: self._analog_changed(b))
                field = QHBoxLayout()
                field.addWidget(slider, 1)
                field.addWidget(value)
                label = QLabel(name)
                label.setBuddy(slider)
                form.addRow(label, field)
                sliders.append(slider)
                values.append(value)
            self.sliders.append(tuple(sliders))
            self._slider_values.append(tuple(values))
        return box

    # --- showing --------------------------------------------------------------------------------

    def _stages(self) -> tuple[tuple[int, ...], int]:
        # What was asked for, not only what the mouse confirmed: the next quick edit builds on it, so it never
        # replaces a stage that is still on its way (the slow real mouse confirms seconds later).
        p = self.mice.requested(self.uid)
        if p is None:  # "Mouse profile": the mouse's current DPI is the one stage
            return (self.state.dpi,), 0
        return p.dpi_stages, max(0, min(p.active_stage, len(p.dpi_stages) - 1))

    def show_state(self, state) -> None:
        # The regular refresh brings the shown values again: drawing them anew would undo a pick still on its way.
        if state.ref.unit_id == self.uid and (state, self.mice.requested(self.uid)) != self._shown:
            self.state = state
            self._refresh()

    def _refresh(self) -> None:
        """Show the confirmed values; signals are blocked so nothing is sent back to the mouse."""
        s = self.state
        self._shown = (s, self.mice.requested(self.uid))
        verification = tr("verified") if s.ref.model in VERIFIED_MICE else tr("experimental")
        texts = {"dpi": str(s.dpi), "rate": f"{s.rate_hz} Hz", "lod": lod_name(s.lod), "verification": verification}
        texts.update({f"analog{b}.{i}": str(v) for b, a in enumerate(s.analog)
                      for i, v in enumerate((a.actuation, a.rapid_trigger, a.haptics))})
        for key, label in self._values.items():
            label.setText(texts[key])
        if not self.writable:
            return
        self._show_stages()
        for b in self.lod_group.buttons():
            b.setChecked(self.lod_group.id(b) == s.lod)  # the group never empties: s.lod is always offered here
        # What was asked for, like the stages: an older confirmation must not undo a newer pending field, or the
        # next drag on the same button would send that old value back.
        p = self.mice.requested(self.uid)
        analog = p.analog if p is not None and len(p.analog) == len(s.analog) else s.analog
        for sliders, values, a in zip(self.sliders, self._slider_values, analog):
            for slider, value, v in zip(sliders, values, (a.actuation, a.rapid_trigger, a.haptics)):
                if slider.isSliderDown():
                    continue  # held: setValue would move the handle back and the release would send nothing
                slider.blockSignals(True)
                slider.setValue(v)
                slider.blockSignals(False)
                value.setNum(slider.value())

    def _show_stages(self) -> None:
        stages, active = self._stages()
        for i, b in enumerate(self.stage_group.buttons()):
            b.setVisible(i < len(stages))
            if i < len(stages):
                b.setText(f"{stages[i]} DPI")
                b.setAccessibleName(b.text())
                b.setChecked(i == active)
        self.stage_row.relayout()  # hidden stages leave no gap
        self.add_button.setEnabled(len(stages) < MAX_STAGES and self._next_choice(stages) is not None)
        self.remove_button.setEnabled(len(stages) > 1)
        # Never over text the user is typing: a late confirmation would mix its digits into the typed ones.
        # The window's focus widget, not hasFocus(): typing stays protected while another window is active.
        spin = self.dpi_box
        typing = spin is not None and spin.window().focusWidget() in (spin, spin.lineEdit()) \
            and spin.lineEdit().isModified()
        if spin is not None and not typing:
            spin.blockSignals(True)
            spin.setValue(stages[active])
            spin.blockSignals(False)

    def _problem(self, uid: str, text: str) -> None:
        if uid == self.uid:
            self._lines.append(text)
            del self._lines[:-3]  # background applies add lines without an edit to clear them
            self._show_lines()
            # A refused or unanswered edit comes without `changed`: show the confirmed values again.
            self._refresh()

    def _store_failed(self, _text: str) -> None:
        self._refresh()  # an edit the store refused (no "Own profile" file) was never sent: show the confirmed values

    def _show_lines(self) -> None:
        for label in self._problem_labels:
            label.setText("\n".join(self._lines))
            label.setVisible(bool(self._lines))

    # --- edits ----------------------------------------------------------------------------------

    def _edit(self, action, *args) -> None:
        self._lines.clear()  # lines belong to the previous edit
        self._show_lines()
        action(self.uid, *args)
        self._shown = (self.state, self.mice.requested(self.uid))  # the controls show the edit already

    def _next_choice(self, stages: tuple[int, ...]) -> int | None:
        # A useful new stage: double the highest one (the next value the mouse offers), capped at its top.
        top = max(stages)
        target = min(2 * top, max(self.state.dpi_choices, default=0))
        return next((c for c in sorted(self.state.dpi_choices) if c >= target and c > top), None)

    def _edit_stages(self, action, *args) -> None:
        self._edit(action, *args)
        self._show_stages()  # the requested stages right away; a refusal puts the confirmed ones back

    def _pick_stage(self, index: int) -> None:
        if index != self._stages()[1]:  # clicking the active stage again changes nothing
            self._edit_stages(self.mice.set_stage, index)

    def _add_stage(self) -> None:
        stages, active = self._stages()
        self._edit_stages(self.mice.set_stages, stages + (self._next_choice(stages),), active)

    def _remove_stage(self) -> None:
        stages, active = self._stages()
        rest = stages[:active] + stages[active + 1:]
        self._edit_stages(self.mice.set_stages, rest, min(active, len(rest) - 1))

    def _dpi_changed(self, value: int) -> None:
        stages, active = self._stages()
        if stages[active] != value:
            self._edit_stages(self.mice.set_stages, stages[:active] + (value,) + stages[active + 1:], active)

    def _lod_picked(self, lod: int) -> None:
        p = self.mice.requested(self.uid)
        if lod != (p.lod if p else self.state.lod):  # clicking the shown level again changes nothing
            self._edit(self.mice.set_lod, lod)

    def _analog_changed(self, button: int) -> None:
        value = Analog(*(s.value() for s in self.sliders[button]))
        p = self.mice.requested(self.uid)
        if value != (p.analog if p and len(p.analog) > button else self.state.analog)[button]:
            self._edit(self.mice.set_analog, button, value)


def build_tabs(state, mice) -> MouseTabs:
    return MouseTabs(state, mice)
