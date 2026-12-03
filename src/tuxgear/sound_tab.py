"""The Sound section of the A50 X page: surround output, preset and equalizer. Edits go to SoundService.

A slider sends when it is let go (keys and the wheel send each step). The service's state moves every slider that
is not held to the values it shows, so a refused change snaps back on its own.
"""
from collections.abc import Callable

from PyQt6.QtCore import QPoint, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
                             QStyle, QStyleOptionSlider, QVBoxLayout, QWidget)

from tuxgear import theme
from tuxgear.i18n import tr
from tuxgear.sound_config import (EQ_NODE, FREQS, GAIN_RANGE, GAME_SINK, PREAMP_RANGE, PRESETS, STEP, node_name,
                                  wav_problem)
from tuxgear.widgets import OptionRow, control, option_button, tone, value_label, wheel_needs_focus, wrapping_label

PER_ROW = 3  # surround profiles per row when they do not fit in one
PRESETS_PER_ROW = 4
SCALE_DB = (12, 6, 0, -6, -12)  # the lines of the band graph


def db_text(db: float) -> str:
    """+2.5 dB, \u22120.5 dB (a real minus sign, never a hyphen) or 0.0 dB; German writes a decimal comma."""
    sign = "+" if db > 0 else "\u2212" if db < 0 else ""
    whole, tenth = divmod(round(abs(db) * 10), 10)
    return tr("{sign}{whole}.{tenth} dB").format(sign=sign, whole=whole, tenth=tenth)


def band_text(db: float) -> str:
    """db_text without the unit, for the row of values over the bands."""
    return db_text(db).removesuffix(" dB")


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


def scale_text(db: int) -> str:
    sign = "+" if db > 0 else "\u2212" if db < 0 else ""
    return f"{sign}{abs(db)}"


class _Bands(QWidget):
    """The band sliders in one row when the width allows, else in two: 32 Hz to 500 Hz above 1 kHz to 16 kHz.
    A dB scale on the left and a line per scale step run behind each row."""

    def __init__(self, columns: list[tuple[QLabel, QSlider, QLabel]]) -> None:
        super().__init__()
        self._columns, self._per_row = columns, 0
        self._grid = QGridLayout(self)
        self._scale = max(self.fontMetrics().horizontalAdvance(t) for t in (*map(scale_text, SCALE_DB), "dB")) + 12
        self._grid.setContentsMargins(self._scale, 0, 0, 0)
        self._grid.setHorizontalSpacing(6)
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
        # Two rows fit where one does not, so the page may be narrower than one row.
        return QSize(self._narrow, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place(len(self._columns) if self.width() >= self._wide else len(self._columns) // 2)

    def _line_y(self, slider: QSlider, db: int) -> int:
        """Where the middle of the handle sits at `db`, in this widget's coordinates."""
        opt = QStyleOptionSlider()
        slider.initStyleOption(opt)
        style, cc = slider.style(), QStyle.ComplexControl.CC_Slider
        groove = style.subControlRect(cc, opt, QStyle.SubControl.SC_SliderGroove, slider)
        handle = style.subControlRect(cc, opt, QStyle.SubControl.SC_SliderHandle, slider)
        span = groove.height() - handle.height()
        pos = QStyle.sliderPositionFromValue(slider.minimum(), slider.maximum(), round(db / STEP), span,
                                             opt.upsideDown)
        return slider.mapTo(self, QPoint(0, groove.top() + pos + handle.height() // 2)).y()

    def paintEvent(self, event) -> None:
        g = QPainter(self)
        text = QColor(theme.MUTED if self.isEnabled() else theme.DISABLED)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for start in range(0, len(self._columns), self._per_row):
            (value, first, _), last = self._columns[start], self._columns[start + self._per_row - 1][1]
            g.setPen(text)
            g.drawText(0, value.y(), self._scale - 10, value.height(), right, "dB")  # the unit of the row of values
            for db in SCALE_DB:
                y = self._line_y(first, db)
                g.setPen(QColor(theme.ACCENT_TINT if db == 0 else theme.RAISED))  # 0 dB is the reference
                g.drawLine(self._scale, y, last.geometry().right(), y)
                g.setPen(text)
                g.drawText(0, y - 10, self._scale - 10, 20, right, scale_text(db))


class SoundTab(QWidget):
    def __init__(self, state, service, on_setup_surround: Callable[[], None] | None = None) -> None:
        super().__init__()
        self.state, self.service = state, service
        self._own = False  # "Own values" was clicked: the sliders stay shown although a preset is set
        self._outputs = outputs(state)  # fixed: a changed profile list makes the window build the page again
        self._lines: list[str] = []
        self.outputs = QButtonGroup(self)
        self.values: dict[QSlider, QLabel] = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)  # under its heading like any section
        box.setSpacing(theme.GAP)
        self.problem = tone(value_label(), "error")  # the latest problem lines, above everything
        self.problem.hide()
        box.addWidget(self.problem)

        buttons = []
        for text in (text for _, text in self._outputs):
            buttons.append(option_button(text, f"{tr('Surround')} {text}"))
            self.outputs.addButton(buttons[-1], len(buttons) - 1)
        self.outputs.idClicked.connect(self._pick_output)
        field = QWidget()
        column = QVBoxLayout(field)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(OptionRow(buttons, PER_ROW, tail=2))  # EQ only and Off start their own row
        self.hint = tone(wrapping_label(tr("In games choose 7.1 or surround output, not headphones.")), "small")
        column.addWidget(self.hint)
        self.setup_button = None
        if on_setup_surround is not None:
            self.setup_button = control(QPushButton(tr("Set up surround")), tr("Set up surround"))
            self.setup_button.setObjectName("link")
            self.setup_button.setFlat(True)
            self.setup_button.clicked.connect(lambda: on_setup_surround())
            column.addWidget(self.setup_button, 0, Qt.AlignmentFlag.AlignLeft)
        label = QLabel(tr("Surround"))
        label.setBuddy(field)
        column.insertWidget(0, label)

        self.presets = QButtonGroup(self)
        names = [*_preset_texts(), tr("Own values")]
        buttons = []
        for text in names:
            buttons.append(option_button(text, f"{tr('Equalizer')} {text}", widest=max(names, key=len)))
            self.presets.addButton(buttons[-1], len(buttons) - 1)
        self.presets.idClicked.connect(self._pick_preset)
        presets = QWidget()
        column = QVBoxLayout(presets)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        label = QLabel(tr("Equalizer"))
        label.setBuddy(presets)
        column.addWidget(label)
        column.addWidget(OptionRow(buttons, PRESETS_PER_ROW))

        self.preamp = self._slider(Qt.Orientation.Horizontal, tr("Preamp"), PREAMP_RANGE, tick_db=3)  # 0 dB marked
        self.preamp.valueChanged.connect(lambda v: self._edit(self.service.set_preamp, v * STEP))
        preamp = QHBoxLayout()  # its own row: its range is not the bands' range, so it has no place on their scale
        label = QLabel(tr("Preamp"))
        label.setBuddy(self.preamp)
        preamp.addWidget(label)
        preamp.addWidget(self.preamp, 1)
        preamp.addWidget(self.values[self.preamp])

        self.bands: list[QSlider] = []
        columns = []
        fm = self.fontMetrics()
        small = QFont(self.font())
        small.setPixelSize(theme.SMALL_PX)  # what the stylesheet gives the value and frequency lines
        slot = max(QFontMetrics(small).horizontalAdvance(t) for t in (*map(freq_text, FREQS), band_text(GAIN_RANGE[0]),
                                                                     band_text(GAIN_RANGE[1]))) + 4
        for i, hz in enumerate(FREQS):
            slider = self._slider(Qt.Orientation.Vertical, freq_text(hz), GAIN_RANGE, tick_db=6)
            slider.setMinimumHeight(10 * fm.height())  # the style's ~84 px leave under 2 px per half dB
            slider.valueChanged.connect(lambda v, i=i: self._edit(self.service.set_gain, i, v * STEP))
            freq = tone(QLabel(freq_text(hz)), "small")
            freq.setBuddy(slider)
            for text in (tone(self.values[slider], "small"), freq):
                text.setAlignment(Qt.AlignmentFlag.AlignCenter)
                text.setMinimumWidth(slot)  # equal columns
            self.bands.append(slider)
            columns.append((self.values[slider], slider, freq))

        equalizer = QVBoxLayout()
        equalizer.setSpacing(12)
        equalizer.addLayout(preamp)
        equalizer.addWidget(_Bands(columns))
        self.custom_box = QWidget()
        self.custom_box.setLayout(equalizer)
        equalizer.setContentsMargins(0, 0, 0, 0)
        box.addWidget(field)
        box.addWidget(presets)
        box.addWidget(self.custom_box)
        box.addStretch()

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
        # A band's line has no unit, the scale beside it says dB; the preamp's line stands alone.
        self.values[slider].setText(text if slider is self.preamp else band_text(value * STEP))
        slider.setAccessibleDescription(text)  # the slider's own value is in half-dB steps
        slider.setToolTip(text)

    # --- showing --------------------------------------------------------------------------------

    def show_state(self, state) -> None:
        self.state = state
        self._refresh()

    def _refresh(self) -> None:
        """Show the service's values; signals are blocked so nothing is sent back."""
        s, active = self.state.settings, self.state.active
        targets, names = [t for t, _ in self._outputs], list(PRESETS)
        self._check(self.outputs, targets.index(active) if active in targets else -1)
        own = s.preset is None or self._own
        self._check(self.presets, len(names) if own else names.index(s.preset))
        self.custom_box.setVisible(own)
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
        self._own = index == len(names)  # own values: show the sliders, send nothing
        if not self._own and (names[index] != self.state.settings.preset or not self.custom_box.isHidden()):
            self._edit(self.service.apply_preset, names[index])
        self._refresh()


def build_sound_tab(state, service, on_setup_surround: Callable[[], None] | None = None) -> SoundTab:
    return SoundTab(state, service, on_setup_surround)
