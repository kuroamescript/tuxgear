"""The Audio tab of the A50 X column: surround output, preset and equalizer. Edits go to SoundService.

A slider sends when it is let go (keys and the wheel send each step). The service's state moves every slider that
is not held to the values it shows, so a refused change snaps back on its own.
"""
from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from tuxgear.i18n import tr
from tuxgear.sound_config import (EQ_NODE, FREQS, GAIN_RANGE, GAME_SINK, PREAMP_RANGE, PRESETS, STEP, node_name,
                                  wav_problem)
from tuxgear.widgets import add_row, control, new_form, value_label, wheel_needs_focus, wrapping_label

PER_ROW = 3  # surround profiles per row: more would widen the column past the window's minimum


def db_text(db: float) -> str:
    """+2.5 dB, \u22120.5 dB (a real minus sign, never a hyphen) or 0.0 dB; German writes a decimal comma."""
    sign = "+" if db > 0 else "\u2212" if db < 0 else ""
    whole, tenth = divmod(round(abs(db) * 10), 10)
    return tr("{sign}{whole}.{tenth} dB").format(sign=sign, whole=whole, tenth=tenth)


def freq_text(hz: int) -> str:
    return f"{hz // 1000} kHz" if hz >= 1000 else f"{hz} Hz"


def outputs(state) -> tuple[tuple[str, str], ...]:
    """(sink, button text) of the Surround row: profiles whose WAV can run, then EQ only and Off."""
    profiles = tuple((node_name(p), p.name) for p in state.settings.profiles if wav_problem(p.wav) is None)
    return (*profiles, (EQ_NODE, tr("EQ only")), (GAME_SINK, tr("Off")))


def _preset_texts() -> list[str]:
    texts = {"Neutral": tr("Neutral"), "Game": tr("Game"), "Movie": tr("Movie"), "Music": tr("Music"),
             "Voice": tr("Voice"), "Bass": tr("Bass")}
    return [texts[name] for name in PRESETS]


def _options(group: QButtonGroup, rows: list[list[str]], name: str) -> QWidget:
    """Exclusive buttons in rows, button id = position; each only as narrow as its text, so a row fits a column."""
    field = QWidget()
    grid = QGridLayout(field)
    grid.setContentsMargins(0, 0, 0, 0)
    for r, texts in enumerate(rows):
        for c, text in enumerate(texts):
            b = control(QPushButton(text), f"{name} {text}")
            b.setCheckable(True)
            b.setAutoDefault(True)  # Enter presses it too, like Space
            # Styles give text buttons a ~80 px floor; the text needs less, so the row can shrink in a narrow column.
            margin = b.style().pixelMetric(b.style().PixelMetric.PM_ButtonMargin)
            b.setMinimumWidth(b.fontMetrics().horizontalAdvance(text) + 2 * margin)
            group.addButton(b, len(group.buttons()))
            grid.addWidget(b, r, c)
    grid.setColumnStretch(max(map(len, rows)), 1)  # buttons keep their own width in a wide column
    return field


class _Bands(QWidget):
    """The band sliders in one row when the width allows, else in two: 32 Hz to 500 Hz above 1 kHz to 16 kHz."""

    def __init__(self, columns: list[tuple[QLabel, QSlider, QLabel]]) -> None:
        super().__init__()
        self._columns, self._per_row = columns, 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._place(len(columns))
        self._wide = self._grid.minimumSize().width()
        self._place(len(columns) // 2)
        self._narrow = self._grid.minimumSize().width()

    def _place(self, per_row: int) -> None:
        if per_row == self._per_row:
            return
        self._grid.setColumnStretch(self._per_row, 0)
        self._per_row = per_row
        for i, widgets in enumerate(self._columns):
            row, column = divmod(i, per_row)
            for k, w in enumerate(widgets):  # value above, slider, frequency below
                self._grid.removeWidget(w)
                self._grid.addWidget(w, 3 * row + k, column, Qt.AlignmentFlag.AlignHCenter)
        self._grid.setColumnStretch(per_row, 1)  # sliders keep their spacing in a wide column

    def minimumSizeHint(self) -> QSize:
        # Two rows fit where one does not, so the column may be narrower than one row.
        return QSize(self._narrow, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place(len(self._columns) if self.width() >= self._wide else len(self._columns) // 2)


class SoundTab(QWidget):
    def __init__(self, state, service) -> None:
        super().__init__()
        self.state, self.service = state, service
        self._outputs = outputs(state)  # fixed: a changed profile list makes the window build a new column
        self._lines: list[str] = []
        self.outputs, self.presets = QButtonGroup(self), QButtonGroup(self)
        self.values: dict[QSlider, QLabel] = {}
        box = QVBoxLayout(self)
        self.problem = value_label()  # the latest problem lines, above everything
        self.problem.hide()
        box.addWidget(self.problem)
        form = new_form()
        box.addLayout(form)
        box.addStretch()

        texts = [text for _, text in self._outputs]
        field = QWidget()
        column = QVBoxLayout(field)
        column.setContentsMargins(0, 0, 0, 0)
        names = texts[:-2]
        rows = [names[i:i + PER_ROW] for i in range(0, len(names), PER_ROW)]
        column.addWidget(_options(self.outputs, [*rows, texts[-2:]], tr("Surround")))  # EQ only and Off last
        self.hint = wrapping_label(tr("In games choose 7.1 or surround output, not headphones."))
        column.addWidget(self.hint)
        add_row(form, tr("Surround"), field)
        self.outputs.idClicked.connect(self._pick_output)

        presets = [*_preset_texts(), tr("Custom")]
        add_row(form, tr("Preset"), _options(self.presets, [presets[:4], presets[4:]], tr("Preset")))
        self.presets.button(len(presets) - 1).setAccessibleDescription(tr("Move a slider to set your own values."))
        self.presets.idClicked.connect(self._pick_preset)

        self.preamp = self._slider(Qt.Orientation.Horizontal, tr("Preamp"), PREAMP_RANGE, tick_db=3)  # 0 dB marked
        self.preamp.valueChanged.connect(lambda v: self._edit(self.service.set_preamp, v * STEP))
        row = QHBoxLayout()
        row.addWidget(self.preamp, 1)
        row.addWidget(self.values[self.preamp])
        label = QLabel(tr("Preamp"))
        label.setBuddy(self.preamp)
        form.addRow(label, row)

        form.addRow(QLabel(tr("Equalizer")))
        self.bands: list[QSlider] = []
        columns = []
        fm = self.fontMetrics()
        slot = max(fm.horizontalAdvance(t) for t in (*map(freq_text, FREQS), db_text(GAIN_RANGE[0]),
                                                      db_text(GAIN_RANGE[1])))
        for i, hz in enumerate(FREQS):
            slider = self._slider(Qt.Orientation.Vertical, freq_text(hz), GAIN_RANGE, tick_db=6)
            slider.setMinimumHeight(7 * fm.height())  # the style's ~84 px leave under 2 px per half dB
            slider.valueChanged.connect(lambda v, i=i: self._edit(self.service.set_gain, i, v * STEP))
            freq = QLabel(freq_text(hz))
            freq.setBuddy(slider)
            for text in (self.values[slider], freq):
                text.setAlignment(Qt.AlignmentFlag.AlignCenter)
                text.setMinimumWidth(slot)  # equal columns
            self.bands.append(slider)
            columns.append((self.values[slider], slider, freq))
        form.addRow(_Bands(columns))

        self._refresh()
        service.state.connect(self.show_state)
        service.problem.connect(self._problem)

    def _slider(self, orientation: Qt.Orientation, name: str, limits: tuple[float, float], tick_db: int) -> QSlider:
        slider = wheel_needs_focus(control(QSlider(orientation), name))
        slider.setRange(round(limits[0] / STEP), round(limits[1] / STEP))
        slider.setTickInterval(round(tick_db / STEP))
        slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
        slider.setTracking(False)  # one change when the drag ends, not one per pixel
        value = self.values[slider] = QLabel()
        value.setMinimumWidth(max(value.fontMetrics().horizontalAdvance(db_text(limit)) for limit in limits))
        slider.sliderMoved.connect(lambda v: self._show_value(slider, v))
        # Let go where it was, no value is sent, yet a state skipped while held may differ. Deferred: Qt emits
        # sliderReleased before it commits the new value.
        slider.sliderReleased.connect(lambda: QTimer.singleShot(0, self._refresh))
        return slider

    def _show_value(self, slider: QSlider, value: int) -> None:
        text = db_text(value * STEP)
        self.values[slider].setText(text)
        slider.setAccessibleDescription(text)  # the slider's own value is in half-dB steps

    # --- showing --------------------------------------------------------------------------------

    def show_state(self, state) -> None:
        self.state = state
        self._refresh()

    def _refresh(self) -> None:
        """Show the service's values; signals are blocked so nothing is sent back."""
        s, active = self.state.settings, self.state.active
        targets, names = [t for t, _ in self._outputs], list(PRESETS)
        self._check(self.outputs, targets.index(active) if active in targets else -1)
        self._check(self.presets, names.index(s.preset) if s.preset in names else len(names))
        self.presets.button(len(names)).setEnabled(s.preset is None)  # Custom is what moving a slider makes
        self.hint.setVisible(active in targets[:-2])
        for slider, db in zip((self.preamp, *self.bands), (s.preamp, *s.gains)):
            if slider.isSliderDown():
                continue  # held: setValue would move the handle back and the release would send nothing
            slider.blockSignals(True)
            slider.setValue(round(db / STEP))
            slider.blockSignals(False)
            self._show_value(slider, slider.value())

    @staticmethod
    def _check(group: QButtonGroup, checked: int) -> None:
        group.setExclusive(False)  # an exclusive group cannot uncheck its last button
        for b in group.buttons():
            b.setChecked(group.id(b) == checked)
        group.setExclusive(True)

    def _problem(self, text: str) -> None:
        self._lines.append(text)
        del self._lines[:-3]
        self._show_lines()

    def _show_lines(self) -> None:
        self.problem.setText("\n".join(self._lines))
        self.problem.setVisible(bool(self._lines))

    # --- edits ----------------------------------------------------------------------------------

    def _edit(self, action, *args) -> None:
        self._lines.clear()  # lines belong to the previous edit
        self._show_lines()
        action(*args)

    def _pick_output(self, index: int) -> None:
        target = self._outputs[index][0]
        if target != self.state.active:  # clicking the shown output again changes nothing
            self._edit(self.service.set_mode, target)

    def _pick_preset(self, index: int) -> None:
        names = list(PRESETS)
        if index < len(names) and names[index] != self.state.settings.preset:
            self._edit(self.service.apply_preset, names[index])
        self._refresh()  # Custom is not something to apply: a click on it changes nothing


def build_sound_tab(state, service) -> SoundTab:
    return SoundTab(state, service)
