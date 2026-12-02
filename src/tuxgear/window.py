"""Main window: sidebar and an overview with a column per device. Driven by the scan, mouse and headset services."""
from dataclasses import replace

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QAbstractSlider, QApplication, QComboBox, QFormLayout, QGridLayout, QGroupBox,
                             QHBoxLayout, QLabel, QListWidget, QMainWindow, QProgressBar, QPushButton, QScrollArea,
                             QStackedWidget, QVBoxLayout, QWidget)

from tuxgear.controls.hidpp_mouse import LOD_CHOICES
from tuxgear.headset_service import HeadsetState
from tuxgear.headset_tabs import build_headset_tabs
from tuxgear.i18n import tr
from tuxgear.model import Reading
from tuxgear.mouse_service import MouseState
from tuxgear.mouse_tabs import build_tabs
from tuxgear.pages import ProfilesPage, SettingsPage, store_problem
from tuxgear.service import ScanService
from tuxgear.sound_page import SoundPage
from tuxgear.sound_tab import outputs
from tuxgear.tray import status_label, tier_label, battery_text
from tuxgear.widgets import add_row, control, wheel_needs_focus, wrapping_label

LOADING, EMPTY, ERROR, OVERVIEW = range(4)
AUDIO_ROW = 1  # the sidebar entry of the Audio page, right after Overview
PANEL_MIN_WIDTH = 260
SCROLL_KEYS = {Qt.Key.Key_PageUp: QAbstractSlider.SliderAction.SliderPageStepSub,
               Qt.Key.Key_PageDown: QAbstractSlider.SliderAction.SliderPageStepAdd,
               Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
               Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum}
COLUMN_WIDTH = 280  # panel minimum plus grid spacing


def status_hint(r: Reading) -> str:
    if r.status == "no_permission":
        return tr("No permission to open the device. Install the udev rule, see README.")
    if r.status == "no_response":
        return tr("The device did not answer. Switch it on, wake it and refresh.")
    if r.status == "disabled":
        return tr("Disabled. Turn on experimental drivers in the tray menu.")
    return ""


def detail_rows(r: Reading) -> list[tuple[str, str]]:
    rows = [(tr("Battery"), battery_text(r.battery))] if r.battery is not None else []
    rows.append((tr("Status"), status_label(r.status)))
    if hint := status_hint(r):
        rows.append(("", hint))  # sits under the status it explains
    return rows + [(tr("Verification"), tier_label(r.tier)), (tr("Source"), r.source),
                   (tr("USB ID"), f"{r.vid:04x}:{r.pid:04x}")]


# shortcut: the kind comes from the driver id or a matching mouse; upgrade when a Reading carries its kind.
HEADSET_SOURCES = {"astro_a50x"}


def mouse_controls(mouse: MouseState) -> tuple[bool, bool, bool]:
    """What decides which controls a mouse's tabs have and whether they work: a change rebuilds its column."""
    return mouse.writable, mouse.answering, mouse.lod in LOD_CHOICES  # a level not offered has no lift-off row


def kind_icon(reading: Reading, mouse: MouseState | None) -> QIcon:
    name = "input-mouse" if mouse is not None else "audio-headset" if reading.source in HEADSET_SOURCES else ""
    return QIcon.fromTheme(name) if name else QIcon()


class DeviceCard(QGroupBox):
    """Name, icon and status, battery bar (when it reports one), then details as a form; a mouse adds its profile."""

    def __init__(self, reading: Reading, mouse: MouseState | None = None, mice=None) -> None:
        super().__init__(reading.name)
        self.reading, self.mice = reading, mice
        self.uid = mouse.ref.unit_id if mouse is not None else None
        self.setToolTip(reading.name)
        self.setAccessibleName(reading.name)  # the visible title may be elided
        form = QFormLayout(self)
        # Breeze keeps fields at their size hint by default, which cuts wrapped values ("keine Antwort", hints).
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        header = QHBoxLayout()
        icon = kind_icon(reading, mouse)
        self.icon = None
        if not icon.isNull():  # no icon rather than a generic one when the theme lacks it
            self.icon = QLabel()
            size = self.style().pixelMetric(self.style().PixelMetric.PM_SmallIconSize)
            self.icon.setPixmap(icon.pixmap(size, size))
            header.addWidget(self.icon)
        self.status = wrapping_label(tr("Connected") if reading.status == "ok" else status_label(reading.status))
        header.addWidget(self.status, 1)
        form.addRow(header)
        for label_text, value_text in detail_rows(reading):
            if label_text == tr("Status"):
                continue  # shown beside the icon
            if not label_text:
                # Spans the card: in the narrow value column the form reserves far too much height for it.
                form.addRow(wrapping_label(value_text))
                continue
            label = QLabel(label_text)
            if label_text == tr("Battery"):
                bar, field = self._battery_field()
                label.setBuddy(bar)
                form.addRow(label, field)
            else:
                value = wrapping_label(value_text)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                label.setBuddy(value)  # labelled-by relation; an accessible name would hide the value
                form.addRow(label, value)
        self.profile_box = None
        if mouse is not None and not mouse.answering:
            form.addRow(wrapping_label(tr("The mouse does not answer. Switch it on or move it.")))
        if mouse is not None:
            self.profile_box = wheel_needs_focus(control(QComboBox(), tr("Profile")))
            self.profile_box.setEnabled(mouse.answering)
            self.profile_box.activated.connect(self._activate)
            add_row(form, tr("Profile"), self.profile_box)
            self._fill_profiles()
            mice.changed.connect(self._changed)
            mice.problem.connect(self._changed)  # a refused switch: back to the profile the store holds

    def _fill_profiles(self) -> None:
        # "Mouse profile" first: it is always there and is the way back to the mouse's own settings
        store = self.mice.store
        active = store.active(self.uid)
        self.profile_box.blockSignals(True)
        self.profile_box.clear()
        self.profile_box.addItem(tr("Mouse profile"), None)
        for p in store.profiles(self.uid):
            self.profile_box.addItem(p.name, p.name)
        self.profile_box.setCurrentIndex(max(0, self.profile_box.findData(active.name)) if active else 0)
        self.profile_box.blockSignals(False)

    def _changed(self, state: MouseState | str, *_) -> None:
        uid = state if isinstance(state, str) else state.ref.unit_id  # problem passes (unit id, text)
        if uid == self.uid:
            self._fill_profiles()

    def _activate(self, index: int) -> None:
        name, active = self.profile_box.itemData(index), self.mice.store.active(self.uid)
        if name != (active.name if active else None):  # `activated` fires on a re-pick too
            self.mice.activate(self.uid, name)

    def _battery_field(self) -> tuple[QProgressBar, QHBoxLayout]:
        battery = self.reading.battery
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(battery.percent)
        bar.setFormat(battery_text(replace(battery, charging=False)))  # "charging" is its own word beside the bar
        bar.setAccessibleName(tr("Battery"))
        bar.setAccessibleDescription(bar.text())  # the shown text, so an approximate value keeps its "~"
        field = QHBoxLayout()
        field.addWidget(bar, 1)
        if battery.charging:
            field.addWidget(QLabel(tr("charging")))
        return bar, field

    def minimumSizeHint(self) -> QSize:
        # QGroupBox adds the full title width; the title elides instead, so a long name never widens the window.
        return QSize(PANEL_MIN_WIDTH, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        margin = 2 * self.style().pixelMetric(self.style().PixelMetric.PM_LayoutLeftMargin)
        self.setTitle(self.fontMetrics().elidedText(self.reading.name, Qt.TextElideMode.ElideRight,
                                                    self.width() - margin))


class DeviceColumn(QWidget):
    """One device: its card on top and, for a mouse or an A50 X base with working settings, its tabs below.

    audio: the Surround row of the Audio tab (A50 X with sound available), else None; a change rebuilds the column.
    """

    def __init__(self, reading: Reading, mouse: MouseState | None = None, mice=None,
                 headset: HeadsetState | None = None, headsets=None, sound_state=None, sound=None) -> None:
        super().__init__()
        self.reading, self.mice = reading, mice
        self.unit_id = mouse.ref.unit_id if mouse is not None else None
        self.node = headset.ref.node if headset is not None else None
        self.audio = outputs(sound_state) if sound_state is not None else None
        self.controls = mouse_controls(mouse) if mouse is not None else None
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self.card = DeviceCard(reading, mouse, mice)
        self._box.addWidget(self.card)
        self.tabs = None
        if mouse is not None:
            self.tabs = build_tabs(mouse, mice)
            self.tabs.setEnabled(mouse.answering)
        elif headset is not None or sound_state is not None:
            self.tabs = build_headset_tabs(headset, headsets, sound_state, sound)
        if self.tabs is not None:
            self._box.addWidget(self.tabs)
        self._box.addStretch()  # a short column (card only) stays at the top next to a tall one

    def set_reading(self, reading: Reading, mouse: MouseState | None, headset: HeadsetState | None = None) -> None:
        """New values from a rescan: swap only the card, so the tabs keep their state and focus."""
        if mouse is not None or headset is not None:
            self.tabs.show_state(mouse or headset)
        if reading == self.reading:
            return
        had_focus = self.card.isAncestorOf(QApplication.focusWidget())
        card = DeviceCard(reading, mouse, self.mice)
        self._box.replaceWidget(self.card, card)
        self.card.setParent(None)  # out of the tree now, so lookups and the focus chain never see it
        self.card.deleteLater()
        self.card, self.reading = card, reading
        if had_focus and card.profile_box is not None:
            card.profile_box.setFocus()


class MainWindow(QMainWindow):
    # No stylesheet or palette changes anywhere: the window follows the system (KDE) theme and font.
    def __init__(self, service: ScanService, mice, headsets, sound=None) -> None:
        super().__init__()
        self.service, self.mice, self.headsets, self.sound = service, mice, headsets, sound
        self._sound_state = None  # the last SoundState; the Audio tab exists only while it says available
        self.quitting = False
        self._columns: list[DeviceColumn] = []
        self._readings: list[Reading] = []
        self._mouse_states: list[MouseState] = []
        self._headset_states: list[HeadsetState] = []
        self._mouse_notes: dict[str, str] = {}  # "discover" or "store" -> message
        self.setWindowTitle(tr("TuxGear"))
        self.setMinimumSize(520, 360)

        # A column per device: every battery is visible at a glance, and a mouse's settings sit right under it.
        self._grid = QGridLayout()
        content = QWidget()
        box = QVBoxLayout(content)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(self._grid)
        box.addStretch()
        self.overview = QScrollArea()
        self.overview.setWidget(content)
        self.overview.setWidgetResizable(True)
        self.overview.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.overview.setFrameShape(QScrollArea.Shape.NoFrame)  # cards line up with the window margins
        # Neither Breeze nor Fusion draws focus on a scroll area: as a Tab stop it would be an invisible one.
        self.overview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.overview.setAccessibleName(tr("Devices"))  # names the region for screen readers; it has no visible label

        self._loading = wrapping_label(tr("Reading devices …"))
        self._empty = wrapping_label(tr("No Logitech device found. Connect a device or run \"tuxgear probe\"."))
        self._error = wrapping_label()
        self._scan_error = wrapping_label()  # a failed refresh while columns are shown; they stay below it
        self.mouse_error = wrapping_label()  # mouse discovery or profile file problems
        for label in (self._error, self._scan_error, self.mouse_error):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # copy into a bug report
        self._scan_error.hide()
        self.mouse_error.hide()
        self.pages = QStackedWidget()
        for label in (self._loading, self._empty, self._error):
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)  # same left edge as the cards
            box.addWidget(label)
            box.addStretch()
            self.pages.addWidget(page)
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
        outer.addWidget(self._scan_error)
        outer.addWidget(self.mouse_error)
        outer.addWidget(self.pages, 1)
        outer.addLayout(bottom)

        self.profiles_page = ProfilesPage(mice.store, mice)
        self.profiles_page.profiles_changed.connect(self._profiles_changed)
        self.settings_page = SettingsPage(service, mice, mice.store)
        self.sound_page = SoundPage(sound) if sound is not None else None
        audio_section = None
        if self.sound_page is not None:  # scrolls: at the smallest window size its groups do not fit
            audio_section = QScrollArea()
            audio_section.setWidget(self.sound_page)
            audio_section.setWidgetResizable(True)
            audio_section.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            audio_section.setFrameShape(QScrollArea.Shape.NoFrame)
            audio_section.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # as the overview: no invisible Tab stop
        self.sections = QStackedWidget()
        self.nav = QListWidget()
        self.nav.setAccessibleName(tr("Pages"))
        self.nav.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        for text, page in ((tr("Overview"), overview_section), (tr("Audio"), audio_section),
                           (tr("Profiles"), self.profiles_page), (tr("Settings"), self.settings_page)):
            if page is not None:
                self.nav.addItem(text)
                self.sections.addWidget(page)
        self.nav.setFixedWidth(self.nav.sizeHintForColumn(0) + 2 * self.nav.frameWidth() + 24)  # 24: item padding
        if self.sound_page is not None:
            self.nav.setRowHidden(AUDIO_ROW, True)  # until the sound service finds the A50 X Game sink
        self.nav.currentRowChanged.connect(self.sections.setCurrentIndex)
        self.nav.setCurrentRow(0)

        central = QWidget()
        row = QHBoxLayout(central)
        row.addWidget(self.nav)
        row.addWidget(self.sections, 1)
        self.sections.installEventFilter(self)
        self.setCentralWidget(central)
        self.connect_service()
        self._tab_order()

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

    def columns(self) -> list[DeviceColumn]:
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
        self._headset_states = states  # a base missing here loses its tabs: its node may belong to another device
        self._show_columns()

    def _headset_changed(self, state: HeadsetState) -> None:
        # the tabs follow on their own; kept here so a rebuilt column starts from the confirmed values
        self._headset_states = [state if h.ref.node == state.ref.node else h for h in self._headset_states]

    def _sound_changed(self, state) -> None:
        # The Audio tab and page follow on their own; the column is built again only when its Surround row changes.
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

    def _profiles_changed(self, uid: str) -> None:
        # The Profiles page changed the store directly: the card's list and the tabs' stages follow at once.
        for column in self._columns:
            if column.unit_id == uid:
                column.card._fill_profiles()
                if column.tabs is not None:
                    column.tabs._refresh()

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

    def _show_columns(self) -> None:
        rows = [(r, self._mouse_for(r), self._headset_for(r)) for r in self._readings]
        audio = self._audio()
        audio_of = [audio if r.source in HEADSET_SOURCES else None for r in self._readings]
        layout = [(r.name, m and m.ref.unit_id, m and mouse_controls(m), h and h.ref.node, a)
                  for (r, m, h), a in zip(rows, audio_of)]
        if layout == [(c.reading.name, c.unit_id, c.controls, c.node, c.audio) for c in self._columns]:
            # Same devices as shown: update in place, so a rescan never resets an open tab or the focus.
            for column, (r, m, h) in zip(self._columns, rows):
                column.set_reading(r, m, h)
        else:
            for column in self._columns:
                self._grid.removeWidget(column)
                column.setParent(None)
                column.deleteLater()
            self._columns = [DeviceColumn(r, m, self.mice, h, self.headsets, a and self._sound_state, self.sound)
                             for (r, m, h), a in zip(rows, audio_of)]
        self._reflow()
        self._tab_order()

    def _tab_order(self) -> None:
        # Columns are built after the refresh button and would follow it; keep nav, cards and tabs, Refresh,
        # then the other pages (Tab skips whatever is hidden, so only the shown page is reached after the nav).
        # A swapped card joins the chain at its end, so each part is walked on its own (its own chain is intact).
        chain = [self.nav]

        def walk(part: QWidget) -> None:
            w = part.nextInFocusChain()
            while part.isAncestorOf(w):
                if w.focusPolicy() & Qt.FocusPolicy.TabFocus and w.focusProxy() is None:  # Qt skips proxies
                    chain.append(w)
                w = w.nextInFocusChain()
        for part in (p for c in self._columns for p in (c.card, c.tabs) if p is not None):
            walk(part)
        chain.append(self.refresh_button)
        if self.sound_page is not None:
            walk(self.sound_page)
        walk(self.profiles_page)
        walk(self.settings_page)
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def _reflow(self) -> None:
        # The sections stack, not the viewport: a hidden overview keeps a stale size. Each column has 20 px to
        # spare, enough for a vertical scroll bar. Never more columns than devices, so two devices share the width.
        # A column that needs more (the Audio tab) widens them all.
        available = self.sections.width() - 2 * self.overview.frameWidth()
        widest = max((c.minimumSizeHint().width() for c in self._columns), default=0)
        columns = max(1, min(len(self._columns), available // max(COLUMN_WIDTH, widest + 20)))
        for i in range(max(columns, self._grid.columnCount())):
            self._grid.setColumnStretch(i, 1 if i < columns else 0)  # equal widths across rows
        for column in self._columns:
            self._grid.removeWidget(column)
        for i, column in enumerate(self._columns):
            self._grid.addWidget(column, i // columns, i % columns)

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
