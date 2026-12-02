"""A50 X settings tabs below the headset's card. Clicks go to HeadsetService; its signals update the options.
The Audio tab (sound_tab) comes first while the sound service finds the A50 X Game sink.

The base station reports none of these values, so an option is checked only for a value TuxGear set (or is
setting).
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QButtonGroup, QGridLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget

from tuxgear.controls.astro_a50x import BRIGHTNESS_LEVELS, NOISE_GATE_LEVELS, SIDETONE_LEVELS
from tuxgear.i18n import tr
from tuxgear.sound_tab import build_sound_tab
from tuxgear.widgets import add_row, control, new_form, value_label, wrapping_label


class HeadsetTabs(QTabWidget):
    """state None: the base is not found, the column has only the Audio tab."""

    def __init__(self, state, service, sound_state=None, sound=None) -> None:
        super().__init__()
        self.state, self.service, self.node = state, service, state and state.ref.node
        self.problem_labels: list[QLabel] = []
        self._lines: list[str] = []
        self.groups: dict[str, QButtonGroup] = {}  # setting -> its options, button id = value
        self.values: dict[str, QLabel] = {}  # setting -> "unknown", the hint, or empty while a first value is pending
        self._send = {"sidetone": service.set_sidetone, "noise_gate": service.set_noise_gate,
                      "brightness": service.set_brightness}
        self.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        self.sound_tab = None
        if sound_state is not None:
            self.sound_tab = build_sound_tab(sound_state, sound)
            self.addTab(self.sound_tab, tr("Audio"))
        if state is not None:
            off = tr("Off")
            gates = list(zip(NOISE_GATE_LEVELS, (off, tr("Night"), tr("Home"), tr("Tournament"))))
            self.addTab(self._page(
                ("sidetone", tr("Sidetone"), tr("Sidetone"), [(v, str(v) if v else off) for v in SIDETONE_LEVELS]),
                ("noise_gate", tr("Noise filter"), tr("Noise filter"), gates)), tr("Microphone"))
            self.addTab(self._page(("brightness", tr("Base station brightness"), tr("Brightness"),
                                    [(v, f"{v} %" if v else off) for v in BRIGHTNESS_LEVELS])), tr("Lighting"))
            self._refresh()
        service.changed.connect(self.show_state)
        service.problem.connect(self._problem)

    def _page(self, *rows: tuple[str, str, str, list[tuple[int, str]]]) -> QWidget:
        """One tab: the problem line, then one row of options per (key, label, name, options)."""
        page = QWidget()
        box = QVBoxLayout(page)
        problem = value_label()  # the latest problem lines for this base, at the top of every tab
        problem.hide()
        self.problem_labels.append(problem)
        box.addWidget(problem)
        form = new_form()
        for key, label, name, options in rows:
            add_row(form, label, self._options(key, name, options))
        box.addLayout(form)
        box.addStretch()
        return page

    def _options(self, key: str, name: str, options: list[tuple[int, str]]) -> QWidget:
        group = self.groups[key] = QButtonGroup(self)
        grid = QGridLayout()
        per_row = (len(options) + 1) // 2  # two rows: seven options in one row do not fit the narrowest column
        for i, (value, text) in enumerate(options):
            b = control(QPushButton(text), f"{name} {text}")
            b.setCheckable(True)
            b.setAutoDefault(True)  # Enter presses it too, like Space
            # Styles give text buttons a ~80 px floor; these short texts need less, so a row fits a narrow column.
            margin = b.style().pixelMetric(b.style().PixelMetric.PM_ButtonMargin)
            b.setMinimumWidth(max(b.fontMetrics().horizontalAdvance(t) for _, t in options) + 2 * margin)
            group.addButton(b, value)
            grid.addWidget(b, i // per_row, i % per_row)
        grid.setColumnStretch(per_row, 1)  # buttons keep their own width in a wide column
        group.idClicked.connect(lambda value: self._pick(key, value))
        field = QWidget()
        column = QVBoxLayout(field)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(grid)
        self.values[key] = wrapping_label()
        column.addWidget(self.values[key])
        return field

    def show_state(self, state) -> None:
        if state.ref.node == self.node:
            self.state = state
            self._refresh()

    def _refresh(self) -> None:
        # What was clicked, not only what the base confirmed: a value still on its way stays checked.
        shown = self.service.requested(self.node) or self.state  # None: the service never found this base
        for key, group in self.groups.items():
            value = getattr(shown, key)
            group.setExclusive(False)  # an exclusive group cannot uncheck its last button, and unknown checks none
            for b in group.buttons():
                b.setChecked(group.id(b) == value)
            group.setExclusive(True)
            if getattr(self.state, key) is not None:
                line = tr("The base station does not report this value. Shown is the value last set in TuxGear.")
            else:  # empty only while a first value is on its way
                line = "" if value is not None else tr("unknown")
            self.values[key].setText(line)
            for b in group.buttons():
                b.setAccessibleDescription(line)

    def _problem(self, node: str, text: str) -> None:
        if node == self.node:
            self._lines.append(text)
            del self._lines[:-3]
            self._show_lines()
            self._refresh()  # an unconfirmed click comes without `changed`: back to the stored value

    def _show_lines(self) -> None:
        for label in self.problem_labels:
            label.setText("\n".join(self._lines))
            label.setVisible(bool(self._lines))

    def _pick(self, key: str, value: int) -> None:
        shown = self.service.requested(self.node) or self.state
        if value != getattr(shown, key):  # clicking the checked option again changes nothing
            self._lines.clear()  # lines belong to the previous click
            self._show_lines()
            self._send[key](self.node, value)
        self._refresh()  # the clicked value while it is on its way, or the old one if nothing was sent


def build_headset_tabs(state, service, sound_state=None, sound=None) -> HeadsetTabs:
    return HeadsetTabs(state, service, sound_state, sound)
