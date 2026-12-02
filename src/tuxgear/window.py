"""Main window: sidebar, page header and an overview with a device page per device. Driven by the scan, mouse
and headset services."""
from PyQt6.QtCore import QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (QAbstractSlider, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QMainWindow, QPushButton, QScrollArea,
                             QStackedWidget, QVBoxLayout, QWidget)

from tuxgear import __version__, theme
from tuxgear.device_page import HEADSET_SOURCES, DevicePage, device_key, mouse_controls
from tuxgear.headset_service import HeadsetState
from tuxgear.i18n import tr
from tuxgear.model import Reading
from tuxgear.mouse_service import MouseState
from tuxgear.pages import SettingsPage, store_problem
from tuxgear.service import ScanService
from tuxgear.sound_page import SoundPage
from tuxgear.sound_tab import outputs
from tuxgear.widgets import theme_icon, tone, wrapping_label

LOADING, EMPTY, ERROR, OVERVIEW = range(4)
AUDIO_ROW = 1  # the sidebar entry of the Audio page, right after Overview
PANEL_MIN_WIDTH = 340  # the A50 X page with its equalizer in two rows
COLUMN_WIDTH = PANEL_MIN_WIDTH + 24  # room for a vertical scroll bar (Breeze's is 21 px)
# One column always fits: the sidebar, the main area's padding and the narrowest column.
MIN_WIDTH, MIN_HEIGHT = theme.SIDEBAR_WIDTH + 2 * theme.PAD + COLUMN_WIDTH, 420
SCROLL_KEYS = {Qt.Key.Key_PageUp: QAbstractSlider.SliderAction.SliderPageStepSub,
               Qt.Key.Key_PageDown: QAbstractSlider.SliderAction.SliderPageStepAdd,
               Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
               Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum}


def state_page(label: QLabel) -> QWidget:
    """Loading, empty or error: the line in a box at the top of the overview, where the pages would be."""
    label.setProperty("box", True)
    page = QWidget()
    box = QVBoxLayout(page)
    box.setContentsMargins(0, 0, 0, 0)  # same left edge as the device pages
    box.addWidget(label)
    box.addStretch()
    return page


def scroll_area(content: QWidget) -> QScrollArea:
    """Scrolls vertically only. No Tab stop: neither Breeze nor Fusion draws focus on a scroll area, so it would be
    an invisible one."""
    area = QScrollArea()
    content.setObjectName("scrollContent")
    area.setWidget(content)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFrameShape(QScrollArea.Shape.NoFrame)  # content lines up with the page header
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return area


class MainWindow(QMainWindow):
    # The look comes from theme.apply() on the application, so Qt's dialogs follow it too.
    def __init__(self, service: ScanService, mice, headsets, sound=None) -> None:
        super().__init__()
        self.service, self.mice, self.headsets, self.sound = service, mice, headsets, sound
        self._sound_state = None  # the last SoundState; the Sound section exists only while it says available
        self.quitting = False
        self._columns: list[DevicePage] = []
        self._readings: list[Reading] = []
        self._mouse_states: list[MouseState] = []
        self._headset_states: list[HeadsetState] = []
        self._mouse_notes: dict[str, str] = {}  # "discover" or "store" -> message
        self.setWindowTitle(tr("TuxGear"))
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        # A column per device page: every battery is visible at a glance, the settings right under it.
        self._grid = QGridLayout()
        self._grid.setSpacing(theme.GAP)
        content = QWidget()
        box = QVBoxLayout(content)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(self._grid)
        box.addStretch()
        self.overview = scroll_area(content)
        self.overview.setAccessibleName(tr("Devices"))  # names the region for screen readers; it has no visible label

        self._loading = tone(wrapping_label(tr("Reading devices …")), "muted")
        self._empty = wrapping_label(tr("No Logitech device found. Connect a device or run \"tuxgear probe\"."))
        self._error = tone(wrapping_label(), "error")
        self._scan_error = tone(wrapping_label(), "error")  # a failed refresh while pages are shown; they stay below
        self.mouse_error = tone(wrapping_label(), "error")  # mouse discovery or profile file problems
        for label in (self._error, self._scan_error, self.mouse_error):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # copy into a bug report
        for label in (self._scan_error, self.mouse_error):
            label.setProperty("box", True)
            label.hide()
        self.pages = QStackedWidget()
        for label in (self._loading, self._empty, self._error):
            self.pages.addWidget(state_page(label))
        self.pages.addWidget(self.overview)

        self.refresh_button = QPushButton(QIcon.fromTheme("view-refresh"), tr("Refresh"))
        self.refresh_button.setAccessibleName(tr("Refresh"))
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setAutoDefault(True)  # Enter activates it too; outside a dialog Qt only maps Space
        self.refresh_button.clicked.connect(self._refresh)

        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(self.refresh_button)
        overview_section = QWidget()
        outer = QVBoxLayout(overview_section)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(theme.GAP)
        outer.addWidget(self._scan_error)
        outer.addWidget(self.mouse_error)
        outer.addWidget(self.pages, 1)
        outer.addLayout(bottom)

        self.settings_page = SettingsPage(service, mice, mice.store)
        self.sound_page = SoundPage(sound) if sound is not None else None
        # scrolls: at the smallest window size its groups do not fit
        audio_section = scroll_area(self.sound_page) if self.sound_page is not None else None
        self.sections = QStackedWidget()
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.ensurePolished()  # setCurrentRow lays the entries out now: with the stylesheet's padding, not without
        self.nav.setAccessibleName(tr("Pages"))
        self.nav.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.nav.setIconSize(QSize(20, 20))
        self._headers: list[tuple[str, str]] = []  # page title and the line under it, per section
        for text, icon, line, page in (
                (tr("Overview"), "go-home", tr("Battery, status and settings of each connected device."),
                 overview_section),
                (tr("Audio"), "audio-volume-high",
                 tr("Surround profiles of the A50 X and programs that keep their output."), audio_section),
                (tr("Settings"), "configure", tr("Driver options and when profiles are applied."),
                 self.settings_page)):
            if page is not None:
                self.nav.addItem(QListWidgetItem(theme_icon(icon), text))
                self.sections.addWidget(page)
                self._headers.append((text, line))
        if self.sound_page is not None:
            self.nav.setRowHidden(AUDIO_ROW, True)  # until the sound service finds the A50 X Game sink
        self.page_title = QLabel()
        self.page_title.setObjectName("pageTitle")
        self.page_line = wrapping_label()
        self.page_line.setObjectName("pageLine")
        self.nav.currentRowChanged.connect(self._page_changed)
        self.nav.setCurrentRow(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(theme.SIDEBAR_WIDTH)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, theme.PAD, 16, 16)
        side.setSpacing(2)
        wordmark = QLabel(tr("TuxGear"))  # the product name in the UI font: there is no logo
        wordmark.setObjectName("wordmark")
        tagline = wrapping_label(tr("Logitech devices on Linux"))
        tagline.setObjectName("tagline")
        version = QLabel(tr("Version {version}").format(version=__version__))
        version.setObjectName("version")
        side.addWidget(wordmark)
        side.addWidget(tagline)
        side.addSpacing(theme.PAD)
        side.addWidget(self.nav, 1)
        side.addWidget(version)

        main = QWidget()
        column = QVBoxLayout(main)
        column.setContentsMargins(theme.PAD, theme.PAD, theme.PAD, theme.PAD)
        column.setSpacing(4)
        column.addWidget(self.page_title)
        column.addWidget(self.page_line)
        column.addSpacing(theme.GAP + 4)
        column.addWidget(self.sections, 1)
        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(sidebar)
        row.addWidget(main, 1)
        self.sections.installEventFilter(self)
        self.setCentralWidget(central)
        self.connect_service()
        self._tab_order()

    def _page_changed(self, row: int) -> None:
        self.sections.setCurrentIndex(row)
        self.page_title.setText(self._headers[row][0])
        self.page_line.setText(self._headers[row][1])
        for i in range(self.nav.count()):  # the current entry is marked by weight as well as by its fill
            font = self.nav.item(i).font()
            font.setWeight(QFont.Weight.DemiBold if i == row else QFont.Weight.Normal)
            self.nav.item(i).setFont(font)

    def connect_service(self) -> None:
        self.service.scanned.connect(self.show_readings)
        self.service.failed.connect(self.show_error)
        self.mice.mice.connect(self._show_mice)
        self.mice.changed.connect(self._mouse_changed)
        self.mice.discover_failed.connect(lambda text: self._note("discover", text))
        self.mice.store_error.connect(
            lambda text: self._note("store", store_problem(text, unreadable=self.mice.store.broken)))
        self.headsets.headsets.connect(self._show_headsets)
        self.headsets.changed.connect(self._headset_changed)
        if self.sound is not None:
            self.sound.state.connect(self._sound_changed)
            self.mice.store_error.connect(self.sound_page.store_failed)  # one file holds profiles and sound
        if self.service.last is None:
            self.show_loading()
        else:
            self.show_readings(self.service.last)

    def columns(self) -> list[DevicePage]:
        return list(self._columns)

    def show_loading(self) -> None:
        self.pages.setCurrentIndex(LOADING)

    def show_error(self, reason: str) -> None:
        text = f"{tr('Scan failed')}: {reason}\n{tr('Try again with Refresh.')}"
        if self._columns:  # the last good readings stay visible; the failure is reported above them
            self._scan_error.setText(text)
            self._scan_error.show()
            return
        self._error.setText(text)
        self.pages.setCurrentIndex(ERROR)

    def show_readings(self, readings: list[Reading]) -> None:
        self._scan_error.hide()
        self._readings = readings  # core already sorts by name
        self._show_columns()
        self.pages.setCurrentIndex(OVERVIEW if self._columns else EMPTY)

    def _show_mice(self, states: list[MouseState]) -> None:
        self._mouse_states = states
        self._note("discover", "")
        self._show_columns()

    def _mouse_changed(self, state: MouseState) -> None:
        uid = state.ref.unit_id
        self._mouse_states = [state if m.ref.unit_id == uid else m for m in self._mouse_states]
        self._show_columns()

    def _show_headsets(self, states: list[HeadsetState]) -> None:
        self._headset_states = states  # a base missing here loses its sections: its node may be another device's
        self._show_columns()

    def _headset_changed(self, state: HeadsetState) -> None:
        # the sections follow on their own; kept here so a rebuilt page starts from the confirmed values
        self._headset_states = [state if h.ref.node == state.ref.node else h for h in self._headset_states]

    def _sound_changed(self, state) -> None:
        # The Sound section and the Audio page follow on their own; the device page is built again only when its
        # surround outputs change.
        self._sound_state = state
        self.nav.setRowHidden(AUDIO_ROW, not state.available)
        if not state.available and self.nav.currentRow() == AUDIO_ROW:
            self.nav.setCurrentRow(0)  # its page would show controls for an audio setup that is gone
        audio = self._audio()
        if any(c.audio != audio for c in self._columns if c.reading.source in HEADSET_SOURCES):
            self._show_columns()

    def _audio(self):
        s = self._sound_state
        return outputs(s) if s is not None and s.available else None

    def _note(self, kind: str, text: str) -> None:
        self._mouse_notes[kind] = text
        lines = [t for t in self._mouse_notes.values() if t]
        self.mouse_error.setText("\n".join(lines))
        self.mouse_error.setVisible(bool(lines))

    def _mouse_for(self, reading: Reading) -> MouseState | None:
        # shortcut: matched by name, so two identical mice show the first one's controls; upgrade when a
        # Reading carries the unit id.
        return next((m for m in self._mouse_states if m.ref.name == reading.name), None)

    def _headset_for(self, reading: Reading) -> HeadsetState | None:
        # shortcut: one base per user, so the A50 X reading gets the first base found; upgrade when a Reading
        # carries its hidraw node.
        return self._headset_states[0] if reading.source in HEADSET_SOURCES and self._headset_states else None

    _rebuild_waits = False

    def _rebuild_later(self) -> None:
        self._rebuild_waits = False
        self._show_columns()

    def _show_columns(self) -> None:
        rows = [(r, self._mouse_for(r), self._headset_for(r)) for r in self._readings]
        audio = self._audio()
        audio_of = [audio if r.source in HEADSET_SOURCES else None for r in self._readings]
        layout = [(r.name, m and m.ref.unit_id, m and mouse_controls(m), h and h.ref.node, a)
                  for (r, m, h), a in zip(rows, audio_of)]
        if layout == [(c.reading.name, c.unit_id, c.controls, c.node, c.audio) for c in self._columns]:
            # Same devices as shown: update in place, so a rescan never resets open details or the focus.
            for column, (r, m, h) in zip(self._columns, rows):
                column.set_reading(r, m, h)
        elif QApplication.activeModalWidget() is not None:
            # A profile dialog is open and its row lives in a page: rebuild after it closes, or what the user typed
            # would be lost. shortcut: polls every 250 ms, upgrade if more dialogs ever need this.
            if not self._rebuild_waits:
                self._rebuild_waits = True
                QTimer.singleShot(250, self._rebuild_later)
            return
        else:
            for column in self._columns:
                self._grid.removeWidget(column)
                column.setParent(None)
                column.deleteLater()
            opened = {c.unit_id or c.reading.name for c in self._columns if c.details_open()}  # their device_key
            self._columns = [DevicePage(r, m, self.mice, h, self.headsets, a and self._sound_state, self.sound,
                                        scan=self.service, details_open=device_key(r, m) in opened)
                             for (r, m, h), a in zip(rows, audio_of)]
        self._reflow()
        self._tab_order()

    def _tab_order(self) -> None:
        # Device pages are built after the refresh button and would follow it; keep nav, each page's controls,
        # Refresh, then the other pages (Tab skips whatever is hidden, so only the shown page is reached after the
        # nav). A part made later (a note's button) joins the chain at its end, so each part is placed on its own.
        chain = [self.nav]

        def walk(part: QWidget) -> None:
            w = part.nextInFocusChain()
            while part.isAncestorOf(w):
                if w.focusPolicy() & Qt.FocusPolicy.TabFocus and w.focusProxy() is None:  # Qt skips proxies
                    chain.append(w)
                w = w.nextInFocusChain()
        for c in self._columns:
            if c.allow_button is not None:
                chain.append(c.allow_button)
            if c.profile_row is not None:  # named: the row's own chain does not start at the row
                chain += [c.profile_row.combo, c.profile_row.menu_button]
            if c.settings is not None:
                walk(c.settings)
            chain.append(c.details_button)
        chain.append(self.refresh_button)
        if self.sound_page is not None:
            walk(self.sound_page)
        walk(self.settings_page)
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def _reflow(self) -> None:
        # The sections stack, not the viewport: a hidden overview keeps a stale size. Each column has 24 px to
        # spare, enough for a vertical scroll bar. Never more columns than devices, so two devices share the width.
        # A column that needs more (the Sound section) widens them all.
        available = self.sections.width() - 2 * self.overview.frameWidth()
        widest = max((c.minimumSizeHint().width() for c in self._columns), default=0)
        columns = max(1, min(len(self._columns), available // max(COLUMN_WIDTH, widest + 24)))
        for i in range(max(columns, self._grid.columnCount())):
            self._grid.setColumnStretch(i, 1 if i < columns else 0)  # equal widths across rows
        for column in self._columns:
            self._grid.removeWidget(column)
        for i, column in enumerate(self._columns):
            self._grid.addWidget(column, i // columns, i % columns)
        # Headers side by side get one height, so the sections under them start on one line. The width each
        # column will get, less a scroll bar: a slightly low guess only makes the headers a little taller.
        width = (available - theme.GAP * (columns - 1)) // columns - 12
        for start in range(0, len(self._columns), columns):
            cards = [c.header for c in self._columns[start:start + columns]]
            for card in cards:
                card.setMinimumHeight(0)
            tallest = max(card.heightForWidth(width) if card.hasHeightForWidth() else card.sizeHint().height()
                          for card in cards)
            for card in cards:
                card.setMinimumHeight(tallest)

    def eventFilter(self, watched, event) -> bool:
        # The stack's own resize, not the window's: the window's resize event comes before its layout has run.
        if watched is self.sections and event.type() == QEvent.Type.Resize:
            self._reflow()
        return False

    def keyPressEvent(self, event) -> None:
        # The overview takes no focus (no visible focus mark), so the window scrolls it; buttons ignore these keys.
        action = SCROLL_KEYS.get(event.key())
        if action is None:
            super().keyPressEvent(event)
            return
        self.overview.verticalScrollBar().triggerAction(action)
        event.accept()

    def _refresh(self) -> None:
        # Columns stay visible while refreshing; only the error or empty page gives way to "Reading devices …".
        if self.pages.currentIndex() != OVERVIEW:
            self.show_loading()
        self.service.refresh()

    def closeEvent(self, event) -> None:
        # Closing only hides the window; the tray keeps running and its Quit sets `quitting`.
        if self.quitting:
            event.accept()
        else:
            event.ignore()
            self.hide()
