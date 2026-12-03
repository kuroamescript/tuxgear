"""The window's look: colour and size tokens, the stylesheet built from them, a dark palette, the device
illustrations and the battery glyph. One dark theme on Fusion, so the window looks the same on every desktop."""
from pathlib import Path

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPalette, QPen
from PyQt6.QtWidgets import QApplication, QProgressBar, QSizePolicy, QWidget

SIDEBAR = "#0A0D18"
WINDOW = "#0E1220"
SURFACE = "#151A2B"
RAISED = "#1C2338"
BORDER = "#283150"
TEXT = "#E8EBF5"
MUTED = "#9AA3BD"
DISABLED = "#7A82A0"
ACCENT = "#8B91FF"
ACCENT_TINT = "#2B3466"
OK = "#4ADE80"
WARN = "#F5B94A"
ERROR = "#FF7A7A"

FONT = "Fira Sans"
TITLE_PX, NAME_PX, SECTION_PX, BODY_PX, SMALL_PX = 22, 17, 14, 13, 12
SIDEBAR_WIDTH = 256  # room for a device name like "PRO X2 SUPERSTRIKE" beside its percent
PAD = 24  # outer padding of the main area
GAP = 16  # between panels
CONTROL_PAD_X = 12  # side padding of buttons and options; widgets.option_button sizes its minimum from it
LOW_BATTERY = 20  # percent; at or below it the glyph turns to the warning colour
SECTION_GAP = 8  # extra space above a section heading that follows another section
# A sidebar entry (device item or button): margin, border and padding around its content.
NAV_MARGIN, NAV_BORDER, NAV_PAD_Y, NAV_PAD_X = 2, 2, 8, 10
NAV_INSET = NAV_MARGIN + NAV_BORDER + NAV_PAD_Y  # above and below a device entry inside its item
NAV_RING = 2  # the device list's own focus ring, while no entry is current; reserved so nothing moves
# Chevrons for combo and spin boxes, drawn in MUTED and DISABLED: a styled drop-down gets no arrow from Fusion.
ASSETS = (Path(__file__).parent / "assets").as_posix()

STYLESHEET = f"""
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 8px; }}

#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
#wordmark {{ font-size: 20px; font-weight: 600; }}
#tagline, #version {{ color: {MUTED}; font-size: {SMALL_PX}px; }}
QListWidget#nav {{ background: transparent; border: {NAV_RING}px solid transparent; border-radius: 8px;
                   outline: none; padding: 0; }}
QListWidget#nav[noCurrent="true"]:focus {{ border-color: {ACCENT}; }}
QListWidget#nav::item {{ color: {TEXT}; padding: {NAV_PAD_Y}px {NAV_PAD_X - NAV_RING}px; margin: {NAV_MARGIN}px 0;
                        border: {NAV_BORDER}px solid transparent; border-radius: 8px; }}
QListWidget#nav::item:hover {{ background: {RAISED}; }}
QListWidget#nav::item:selected {{ background: {ACCENT_TINT}; color: {TEXT}; }}
QListWidget#nav::item:focus {{ border-color: {ACCENT}; }}
#sidebar QPushButton {{ background: transparent; color: {TEXT}; border: {NAV_BORDER}px solid transparent;
                       border-radius: 8px; padding: {NAV_PAD_Y}px {NAV_PAD_X}px; text-align: left; }}
#sidebar QPushButton:hover {{ background: {RAISED}; }}
#sidebar QPushButton:pressed, #sidebar QPushButton:checked {{ background: {ACCENT_TINT}; }}
#sidebar QPushButton:focus {{ border-color: {ACCENT}; padding: {NAV_PAD_Y}px {NAV_PAD_X}px; }}

#pageTitle {{ font-size: {TITLE_PX}px; font-weight: 600; }}
#pageLine {{ color: {MUTED}; }}
#deviceName {{ font-size: {NAME_PX}px; font-weight: 600; }}
#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
QLabel[role="section"] {{ font-size: {SECTION_PX}px; font-weight: 600; }}
QLabel:disabled {{ color: {DISABLED}; }}
QLabel[tone="muted"] {{ color: {MUTED}; }}
QLabel[tone="small"] {{ color: {MUTED}; font-size: {SMALL_PX}px; }}
QLabel[tone="warn"] {{ color: {WARN}; }}
QLabel[tone="error"] {{ color: {ERROR}; }}
QLabel[box="true"] {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; padding: 12px 16px; }}

QPushButton {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px;
              padding: 6px {CONTROL_PAD_X + 2}px; min-height: 20px; }}
QPushButton:hover {{ background: {BORDER}; }}
QPushButton:pressed {{ background: {ACCENT_TINT}; }}
QPushButton:focus {{ border: 2px solid {ACCENT}; padding: 5px {CONTROL_PAD_X + 1}px; }}
QPushButton:disabled {{ background: transparent; color: {DISABLED}; }}
QPushButton[option="true"] {{ padding: 6px {CONTROL_PAD_X}px; }}
QPushButton[option="true"]:focus {{ padding: 5px {CONTROL_PAD_X - 1}px; }}
QPushButton[option="true"]:checked {{ background: {ACCENT_TINT}; border-color: {ACCENT}; }}
QPushButton[option="true"]:checked:disabled {{ background: {RAISED}; border-color: {DISABLED}; }}

QPushButton#link {{ background: transparent; border: none; color: {ACCENT}; padding: 2px 0; min-height: 0;
                   text-decoration: underline; }}
QPushButton#link:hover {{ background: transparent; }}
QPushButton#link:focus {{ border: 1px solid {ACCENT}; padding: 1px 0; border-radius: 4px; }}

QToolButton {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px;
               padding: 5px 10px; }}
QToolButton:hover {{ background: {BORDER}; }}
QToolButton:pressed {{ background: {ACCENT_TINT}; }}
QToolButton:focus {{ border: 2px solid {ACCENT}; padding: 4px 9px; }}
QToolButton:disabled {{ background: transparent; color: {DISABLED}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QComboBox, QSpinBox, QLineEdit {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER};
                                 border-radius: 8px; padding: 5px 10px; min-height: 20px;
                                 selection-background-color: {ACCENT_TINT}; selection-color: {TEXT}; }}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover {{ border-color: {MUTED}; }}
QComboBox:focus, QSpinBox:focus, QLineEdit:focus {{ border: 2px solid {ACCENT}; padding: 4px 9px; }}
QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {{ background: transparent; color: {DISABLED}; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 16px; border: none; }}
QComboBox::down-arrow, QSpinBox::down-arrow {{ image: url("{ASSETS}/arrow-down.svg"); width: 10px; height: 6px; }}
QSpinBox::up-arrow {{ image: url("{ASSETS}/arrow-up.svg"); width: 10px; height: 6px; }}
QComboBox::down-arrow:disabled, QSpinBox::down-arrow:disabled {{ image: url("{ASSETS}/arrow-down-disabled.svg"); }}
QSpinBox::up-arrow:disabled {{ image: url("{ASSETS}/arrow-up-disabled.svg"); }}
QSpinBox {{ padding-right: 28px; }}
QSpinBox:focus {{ padding-right: 27px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 26px; border: none;
                                             background: transparent; }}
QSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 8px; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 8px; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {BORDER}; }}
QComboBox QAbstractItemView {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px;
                              selection-background-color: {ACCENT_TINT}; selection-color: {TEXT}; }}

QSlider:focus {{ border: 2px solid {ACCENT}; border-radius: 6px; }}
QSlider::groove:horizontal {{ height: 8px; border-radius: 4px; background: {RAISED}; }}
QSlider::sub-page:horizontal {{ border-radius: 4px; background: {ACCENT}; }}
QSlider::add-page:horizontal {{ border-radius: 4px; background: {RAISED}; }}
QSlider::handle:horizontal {{ width: 16px; margin: -4px 0; border-radius: 8px; background: {TEXT}; }}
QSlider::groove:vertical {{ width: 8px; border-radius: 4px; background: {RAISED}; }}
QSlider::add-page:vertical {{ border-radius: 4px; background: {ACCENT}; }}
QSlider::sub-page:vertical {{ border-radius: 4px; background: {RAISED}; }}
QSlider::handle:vertical {{ height: 16px; margin: 0 -4px; border-radius: 8px; background: {TEXT}; }}
QSlider::sub-page:disabled, QSlider::add-page:vertical:disabled {{ background: {BORDER}; }}
QSlider::handle:disabled {{ background: {DISABLED}; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 14px; margin-right: 4px;
               border: 2px solid transparent; border-bottom: 2px solid transparent;
               border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QTabBar::tab:hover {{ background: {RAISED}; color: {TEXT}; }}
QTabBar::tab:selected {{ background: {ACCENT_TINT}; color: {TEXT}; border-bottom-color: {ACCENT}; }}
QTabBar::tab:focus {{ border-color: {ACCENT}; }}
QTabBar::tab:disabled {{ color: {DISABLED}; }}
QTabBar::tab:selected:disabled {{ background: {RAISED}; border-bottom-color: {DISABLED}; }}

QGroupBox {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; margin-top: 28px;
            padding: 8px 12px 12px 12px; font-size: {SECTION_PX}px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 2px; padding: 0 0 6px 0; }}
DevicePage QGroupBox {{ background: transparent; border: none; margin-top: 24px; padding: 4px 0 0 0; }}
QListWidget {{ background: {SURFACE}; alternate-background-color: {RAISED}; border: 1px solid {BORDER};
              border-radius: 8px; padding: 4px; outline: none; }}
QListWidget:focus {{ border: 2px solid {ACCENT}; padding: 3px; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:hover {{ background: {BORDER}; }}
QListWidget::item:selected {{ background: {ACCENT_TINT}; color: {TEXT}; }}
QCheckBox {{ spacing: 8px; padding: 4px 6px; border: 2px solid transparent; border-radius: 8px; }}
QCheckBox:focus {{ border-color: {ACCENT}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {MUTED}; border-radius: 4px; background: {RAISED}; }}
QCheckBox::indicator:hover {{ border-color: {TEXT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{ASSETS}/check.svg"); }}
QCheckBox::indicator:disabled {{ border-color: {DISABLED}; background: transparent; }}
QCheckBox::indicator:checked:disabled {{ background: {DISABLED}; }}

QScrollArea, #scrollContent {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle {{ background: {DISABLED}; border-radius: 4px; margin: 2px; min-height: 32px; min-width: 32px; }}
QScrollBar::handle:hover {{ background: {MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QMenu {{ background: {RAISED}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 16px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT_TINT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
"""


def palette() -> QPalette:
    """Fusion's own drawing (check boxes, dialogs, text selection) and Qt's dialogs take their colours from here."""
    p = QPalette()
    roles = {QPalette.ColorRole.Window: WINDOW, QPalette.ColorRole.WindowText: TEXT, QPalette.ColorRole.Base: SURFACE,
             QPalette.ColorRole.AlternateBase: RAISED, QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.Button: RAISED,
             QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.BrightText: TEXT,
             QPalette.ColorRole.Highlight: ACCENT, QPalette.ColorRole.HighlightedText: WINDOW,
             QPalette.ColorRole.ToolTipBase: RAISED, QPalette.ColorRole.ToolTipText: TEXT,
             QPalette.ColorRole.PlaceholderText: MUTED, QPalette.ColorRole.Link: ACCENT,
             QPalette.ColorRole.LinkVisited: ACCENT, QPalette.ColorRole.Light: BORDER,
             QPalette.ColorRole.Midlight: BORDER, QPalette.ColorRole.Mid: BORDER, QPalette.ColorRole.Dark: SIDEBAR,
             QPalette.ColorRole.Shadow: SIDEBAR}
    for role, colour in roles.items():
        p.setColor(role, QColor(colour))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(DISABLED))
    return p


def ui_font() -> QFont:
    font = QFont()
    font.setFamilies([FONT, QApplication.font().family()])  # the system sans where Fira Sans is missing
    font.setPixelSize(BODY_PX)
    if hasattr(QFont, "Tag"):  # Qt 6.7+: tabular figures, so changing percent, DPI and dB values do not jitter
        font.setFeature(QFont.Tag("tnum"), 1)
    return font


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")  # draws the same everywhere; the native style would mix with the stylesheet
    app.setFont(ui_font())
    app.setPalette(palette())
    app.setStyleSheet(STYLESHEET)


# --- illustrations ---------------------------------------------------------------------------------
# Own line drawings of the two device kinds TuxGear has settings for: generic shapes, no product copies.

HEADSET_SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
<path d="M26 66 C26 22 94 22 94 66" fill="none" stroke="{TEXT}" stroke-width="6" stroke-linecap="round"/>
<path d="M34 58 C36 34 84 34 86 58" fill="none" stroke="{MUTED}" stroke-width="2" stroke-linecap="round"/>
<rect x="14" y="56" width="26" height="42" rx="12" fill="{RAISED}" stroke="{TEXT}" stroke-width="3"/>
<rect x="80" y="56" width="26" height="42" rx="12" fill="{RAISED}" stroke="{TEXT}" stroke-width="3"/>
<rect x="36" y="62" width="8" height="30" rx="4" fill="{SURFACE}" stroke="{MUTED}" stroke-width="2"/>
<rect x="76" y="62" width="8" height="30" rx="4" fill="{SURFACE}" stroke="{MUTED}" stroke-width="2"/>
<path d="M22 94 C22 110 38 112 52 108" fill="none" stroke="{MUTED}" stroke-width="3" stroke-linecap="round"/>
<circle cx="56" cy="107" r="5" fill="{ACCENT}"/>
</svg>"""

MOUSE_SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
<g transform="rotate(-14 60 62)">
<path d="M60 14 C38 14 32 34 32 56 L32 80 C32 100 44 110 60 110 C76 110 88 100 88 80 L88 56 C88 34 82 14 60 14 Z"
 fill="{RAISED}" stroke="{TEXT}" stroke-width="3"/>
<path d="M60 14 L60 52" stroke="{MUTED}" stroke-width="2"/>
<path d="M32.5 52 C46 57 74 57 87.5 52" fill="none" stroke="{MUTED}" stroke-width="2"/>
<rect x="56" y="24" width="8" height="16" rx="4" fill="{ACCENT}"/>
<path d="M28 62 L28 70 M28 76 L28 84" stroke="{MUTED}" stroke-width="3" stroke-linecap="round"/>
</g>
</svg>"""

ILLUSTRATIONS = {"headset": HEADSET_SVG, "mouse": MOUSE_SVG}
ILLUSTRATION_PX = 112


def illustration(kind: str) -> QWidget | None:
    """The drawing for "headset" or "mouse"; None for another kind or without Qt's SVG module."""
    try:
        from PyQt6.QtSvgWidgets import QSvgWidget
    except ImportError:  # distribution packages may ship PyQt6 without it; the card then has no picture
        return None
    if kind not in ILLUSTRATIONS:
        return None
    widget = QSvgWidget()
    widget.load(QByteArray(ILLUSTRATIONS[kind].encode()))
    widget.setFixedSize(ILLUSTRATION_PX, ILLUSTRATION_PX)
    return widget


# --- small painted widgets -------------------------------------------------------------------------

class BatteryGlyph(QProgressBar):
    """A small battery, filled to the percent, then the percent as text. Still a progress bar for screen readers
    (name, value and the shown text as description) and for the code that reads it."""
    BODY = QSize(28, 14)

    def __init__(self, charging: bool = False) -> None:
        super().__init__()
        self.charging = charging
        self.setRange(0, 100)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        font = self.font()
        font.setPixelSize(SECTION_PX + 1)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)

    def fill_colour(self) -> QColor:
        return QColor(WARN if self.value() <= LOW_BATTERY else OK)

    def _text_x(self) -> int:
        return self.BODY.width() + 4 + 8  # body, cap, gap

    def sizeHint(self) -> QSize:
        width = self._text_x() + self.fontMetrics().horizontalAdvance(self.text()) + (16 if self.charging else 0)
        return QSize(width, max(self.BODY.height(), self.fontMetrics().height()))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(0.75, (self.height() - self.BODY.height()) / 2, self.BODY.width(), self.BODY.height())
        outline = QColor(MUTED if self.isEnabled() else DISABLED)
        g.setPen(QPen(outline, 1.5))
        g.setBrush(Qt.BrushStyle.NoBrush)
        g.drawRoundedRect(body, 3, 3)
        g.setPen(Qt.PenStyle.NoPen)
        g.setBrush(outline)
        g.drawRoundedRect(QRectF(body.right() + 1, body.center().y() - 3, 2.5, 6), 1, 1)  # the cap
        inner = body.adjusted(2.5, 2.5, -2.5, -2.5)
        g.setBrush(self.fill_colour() if self.isEnabled() else QColor(DISABLED))
        g.drawRoundedRect(QRectF(inner.x(), inner.y(), inner.width() * self.value() / 100, inner.height()), 1.5, 1.5)
        text = QColor(TEXT if self.isEnabled() else DISABLED)
        g.setPen(text)
        text_width = self.fontMetrics().horizontalAdvance(self.text())
        g.drawText(self._text_x(), 0, text_width + 2, self.height(), Qt.AlignmentFlag.AlignVCenter, self.text())
        if self.charging:  # a bolt after the percent; the word "charging" beside the glyph says it too
            x, y = self._text_x() + text_width + 6, self.height() / 2
            bolt = QPainterPath()
            for i, (dx, dy) in enumerate(((5, -7), (0, 1), (3.5, 1), (2, 7), (8, -1.5), (4.5, -1.5), (7, -7))):
                (bolt.lineTo if i else bolt.moveTo)(x + dx, y + dy)
            bolt.closeSubpath()
            g.setPen(Qt.PenStyle.NoPen)
            g.setBrush(text)
            g.drawPath(bolt)


class StatusDot(QWidget):
    """The coloured dot before a status word; the word says the same, the dot only helps to scan."""

    def __init__(self, colour: str) -> None:
        super().__init__()
        self.colour = colour
        self.setFixedSize(10, 10)

    def paintEvent(self, event) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.RenderHint.Antialiasing)
        g.setPen(Qt.PenStyle.NoPen)
        g.setBrush(QColor(self.colour))
        g.drawEllipse(QRectF(1, 1, 8, 8))
