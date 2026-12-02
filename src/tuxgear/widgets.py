"""Small widget helpers shared by the window, its pages and the device tabs."""
from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QFormLayout, QLabel, QWidget


def wrapping_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    # Long unbroken text (a device name, an error path) may clip but must never widen the window.
    label.setMinimumWidth(1)
    return label


def control(widget, name: str):
    widget.setAccessibleName(name)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


class _WheelNeedsFocus(QObject):
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
            event.ignore()  # handled here, not accepted: Qt passes it on to the scrolling overview
            return True
        return False


def wheel_needs_focus(widget):
    """Scrolling the overview over a setting must not change it: the wheel acts only after a click or Tab."""
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget.installEventFilter(_WheelNeedsFocus(widget))
    return widget


def add_row(form: QFormLayout, text: str, field: QWidget) -> None:
    label = QLabel(text)
    label.setBuddy(field)  # labelled-by relation for screen readers
    form.addRow(label, field)


def new_form() -> QFormLayout:
    form = QFormLayout()
    # Breeze keeps fields at their size hint by default, which cuts wrapped values; long rows wrap in narrow columns.
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    return form


def value_label() -> QLabel:
    label = wrapping_label()
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label
