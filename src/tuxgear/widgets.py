"""Small widget helpers shared by the window, its pages and the device tabs."""
import html

from PyQt6.QtCore import QEvent, QObject, QSize, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QFormLayout, QGridLayout, QLabel, QPushButton, QWidget

from tuxgear.theme import CONTROL_PAD_X

OPTION_SPACING = 6


def plain_tip(text: str) -> str:
    """A tooltip shows text that looks like markup as rich text; escaped, a device name appears literally."""
    return html.escape(text) if Qt.mightBeRichText(text) else text


def wrapping_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    # Long unbroken text (a device name, an error path) may clip but must never widen the window.
    label.setMinimumWidth(1)
    return label


def tone(label: QLabel, name: str) -> QLabel:
    """"muted", "small", "warn" or "error": the stylesheet colours the text by it. Set before the label is shown."""
    label.setProperty("tone", name)
    return label


def section_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "section")
    return label


def theme_icon(name: str) -> QIcon:
    return QIcon.fromTheme(name)  # null when the desktop's icon theme lacks it: the tab or entry shows text only


def option_button(text: str, name: str, widest: str = "") -> QPushButton:
    """A checkable option of an OptionRow; Enter presses it too, like Space."""
    b = control(QPushButton(text), name)
    b.setCheckable(True)
    b.setAutoDefault(True)
    b.setProperty("option", True)
    # Styles give text buttons a ~80 px floor; an option needs its text and the stylesheet's padding, no more.
    margin = max(b.style().pixelMetric(b.style().PixelMetric.PM_ButtonMargin), CONTROL_PAD_X + 1)
    b.setMinimumWidth(b.fontMetrics().horizontalAdvance(widest or text) + 2 * margin)
    return b


class OptionRow(QWidget):
    """Options side by side in equal columns, one row when the width allows. When it does not, rows of
    `per_row` (then fewer); `tail` last options always start a row of their own then. Hidden options take no
    place: call relayout() after showing or hiding one."""

    def __init__(self, buttons: list[QPushButton], per_row: int, tail: int = 0) -> None:
        super().__init__()
        self.buttons, self._per_row, self._tail = buttons, per_row, tail
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(OPTION_SPACING)
        self._shown: list[QPushButton] = []
        self._rows: list[int] | None = None
        self._place(self._split(per_row))  # until the first resize: the narrow rows

    def _visible(self) -> list[QPushButton]:
        # Hidden by the caller, not merely not shown yet: a new child is shown only once the event loop runs.
        explicit = Qt.WidgetAttribute.WA_WState_ExplicitShowHide
        return [b for b in self.buttons if not (b.isHidden() and b.testAttribute(explicit))]

    def _split(self, per_row: int) -> list[int]:
        """Row lengths: at most `per_row` options each, the tail in a row of its own."""
        shown = self._visible()
        head = len(shown) - self._tail if len(shown) > self._tail else len(shown)
        rows = [per_row] * (head // per_row) + ([head % per_row] if head % per_row else [])
        return rows + ([len(shown) - head] if len(shown) > head else [])

    def _width(self, rows: list[int]) -> int:
        """What the arrangement needs: a column is as wide as its widest option."""
        shown = iter(self._visible())
        columns = [0] * max(rows, default=0)
        for length in rows:
            for c in range(length):
                b = next(shown)
                columns[c] = max(columns[c], b.minimumWidth() or b.minimumSizeHint().width())
        return max(0, sum(columns) + OPTION_SPACING * (len(columns) - 1))

    def _choices(self) -> list[list[int]]:
        count = len(self._visible())
        return [[count]] + [self._split(n) for n in range(min(self._per_row, count), 0, -1)]

    def _place(self, rows: list[int]) -> None:
        shown = self._visible()
        if (rows, shown) == (self._rows, self._shown):
            return
        for b in self.buttons:
            self._grid.removeWidget(b)
        for c in range(self._grid.columnCount()):
            self._grid.setColumnStretch(c, 0)
        i = 0
        for r, length in enumerate(rows):
            for c in range(length):
                self._grid.addWidget(shown[i], r, c)
                self._grid.setColumnStretch(c, 1)  # equal widths, filling the row
                i += 1
        self._rows, self._shown = rows, shown
        if self.parentWidget() is not None:  # a parentless row is a window: activate() would fix its minimum size
            self._grid.activate()  # now, not on the next event pass: until then the old columns squeeze the options

    def relayout(self) -> None:
        if not self.testAttribute(Qt.WidgetAttribute.WA_Resized):  # no width yet
            self._place(self._split(self._per_row))
            return
        choices = self._choices()
        self._place(next((rows for rows in choices if self._width(rows) <= self.width()), choices[-1]))

    def minimumSizeHint(self) -> QSize:
        # The narrowest arrangement: the page may be narrower than one row.
        return QSize(self._width(self._choices()[-1]), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.relayout()


def control(widget, name: str):
    widget.setAccessibleName(name)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


class _WheelNeedsFocus(QObject):
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            event.ignore()  # handled here, not accepted: Qt passes it on to the scrolling page
            return True
        return False


def wheel_needs_focus(widget):
    """Scrolling the page over a setting must not change it: the wheel acts only after a click or Tab."""
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget.installEventFilter(_WheelNeedsFocus(widget))
    return widget


def focus_stops(part: QWidget) -> list[QWidget]:
    """The widgets inside `part` that Tab can reach, in layout order. Read from the widget tree, not the focus chain:
    setTabOrder moves a part's children away from the part, so a second walk along the chain would miss them."""
    return [w for w in part.findChildren(QWidget)  # depth first, each parent's children in the order they were added
            if w.focusPolicy() & Qt.FocusPolicy.TabFocus and w.focusProxy() is None]  # Qt's Tab skips proxies


def add_row(form: QFormLayout, text: str, field: QWidget) -> None:
    label = QLabel(text)
    label.setBuddy(field)  # labelled-by relation for screen readers
    form.addRow(label, field)


def new_form() -> QFormLayout:
    form = QFormLayout()
    # Breeze keeps fields at their size hint by default, which cuts wrapped values; long rows wrap in narrow columns.
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(10)
    return form


def value_label() -> QLabel:
    label = wrapping_label()
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label
