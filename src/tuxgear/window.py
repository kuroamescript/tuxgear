"""Main window: sidebar, page header and an overview with a column per device. Driven by the scan, mouse and
headset services."""
from dataclasses import replace

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (QAbstractSlider, QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QMainWindow, QPushButton, QScrollArea, QSizePolicy,
                             QStackedWidget, QVBoxLayout, QWidget)

from tuxgear import __version__, theme
from tuxgear.controls.hidpp_mouse import LOD_CHOICES
from tuxgear.headset_service import HeadsetState
from tuxgear.headset_tabs import build_headset_settings
from tuxgear.i18n import tr
from tuxgear.model import Reading
from tuxgear.mouse_service import MouseState
from tuxgear.mouse_tabs import build_mouse_settings
from tuxgear.pages import ProfilesPage, SettingsPage, store_problem
from tuxgear.service import ScanService
from tuxgear.sound_page import SoundPage
from tuxgear.sound_tab import outputs
from tuxgear.tray import status_label, tier_label, battery_text
from tuxgear.widgets import control, new_form, theme_icon, tone, wheel_needs_focus, wrapping_label

LOADING, EMPTY, ERROR, OVERVIEW = range(4)
AUDIO_ROW = 1  # the sidebar entry of the Audio page, right after Overview
PANEL_MIN_WIDTH = 340  # the A50 X column with its equalizer in two rows
COLUMN_WIDTH = PANEL_MIN_WIDTH + 24  # room for a vertical scroll bar (Breeze's is 21 px)
# One column always fits: the sidebar, the main area's padding and the narrowest column.
MIN_WIDTH, MIN_HEIGHT = theme.SIDEBAR_WIDTH + 2 * theme.PAD + COLUMN_WIDTH, 420
SCROLL_KEYS = {Qt.Key.Key_PageUp: QAbstractSlider.SliderAction.SliderPageStepSub,
               Qt.Key.Key_PageDown: QAbstractSlider.SliderAction.SliderPageStepAdd,
               Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
               Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum}
STATUS_COLOURS = {"ok": theme.OK, "no_response": theme.WARN, "no_permission": theme.ERROR, "disabled": theme.DISABLED}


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


def device_kind(reading: Reading, mouse: MouseState | None) -> str:
    return "mouse" if mouse is not None else "headset" if reading.source in HEADSET_SOURCES else ""


class DeviceCard(QFrame):
    """Drawing of the device kind, name, status, battery glyph and details; a mouse adds its profile."""

    def __init__(self, reading: Reading, mouse: MouseState | None = None, mice=None) -> None:
        super().__init__()
        self.setObjectName("card")
        self.reading, self.mice = reading, mice
        self.uid = mouse.ref.unit_id if mouse is not None else None
        self.setToolTip(reading.name)
        self.setAccessibleName(reading.name)  # the visible name may be elided
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(20)
        self.icon = theme.illustration(device_kind(reading, mouse))  # unknown kind: no picture rather than a wrong one
        if self.icon is not None:
            top.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(6)
        self.name = QLabel(reading.name)
        self.name.setObjectName("deviceName")
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # elides, never widens
        info.addWidget(self.name)
        status = QHBoxLayout()
        status.setSpacing(8)
        status.addWidget(theme.StatusDot(STATUS_COLOURS.get(reading.status, theme.MUTED)))
        self.status = wrapping_label(tr("Connected") if reading.status == "ok" else status_label(reading.status))
        status.addWidget(self.status, 1)
        info.addLayout(status)
        details = new_form()
        details.setVerticalSpacing(2)
        for label_text, value_text in detail_rows(reading):
            if label_text == tr("Status"):
                continue  # shown beside the dot
            if not label_text:
                info.addWidget(tone(wrapping_label(value_text), "muted"))  # the next step, under the status
            elif label_text == tr("Battery"):
                info.addLayout(self._battery_row())
            else:
                label, value = tone(QLabel(label_text), "small"), tone(wrapping_label(value_text), "small")
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                label.setBuddy(value)  # labelled-by relation; an accessible name would hide the value
                details.addRow(label, value)
        info.addSpacing(4)
        info.addLayout(details)
        info.addStretch()
        top.addLayout(info, 1)
        outer.addLayout(top)
        self.profile_box = None
        if mouse is not None and not mouse.answering:
            outer.addWidget(tone(wrapping_label(tr("The mouse does not answer. Switch it on or move it.")), "warn"))
        if mouse is not None:
            self.profile_box = wheel_needs_focus(control(QComboBox(), tr("Profile")))
            self.profile_box.setEnabled(mouse.answering)
            self.profile_box.activated.connect(self._activate)
            row = QHBoxLayout()
            label = QLabel(tr("Profile"))
            label.setBuddy(self.profile_box)
            row.addWidget(label)
            row.addWidget(self.profile_box, 2)
            row.addStretch(1)  # a combo as wide as the card reads like a text field
            outer.addLayout(row)
            self._fill_profiles()
            mice.changed.connect(self._changed)
            mice.problem.connect(self._changed)  # a refused switch: back to the profile the store holds
        outer.addStretch()  # a card stretched to its neighbour's height keeps its content at the top

    def title(self) -> str:
        return self.name.text()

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

    def _battery_row(self) -> QHBoxLayout:
        battery = self.reading.battery
        glyph = theme.BatteryGlyph(bool(battery.charging))
        glyph.setValue(battery.percent)
        glyph.setFormat(battery_text(replace(battery, charging=False)))  # "charging" is its own word beside it
        glyph.setAccessibleName(tr("Battery"))
        glyph.setAccessibleDescription(glyph.text())  # the shown text, so an approximate value keeps its "~"
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(glyph)
        if battery.charging:
            row.addWidget(tone(QLabel(tr("charging")), "muted"))
        row.addStretch()
        return row

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)  # the layout has placed the name already
        self.name.setText(self.name.fontMetrics().elidedText(self.reading.name, Qt.TextElideMode.ElideRight,
                                                             self.name.width()))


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
        self._box.setSpacing(theme.GAP)
        self.card = DeviceCard(reading, mouse, mice)
        self._box.addWidget(self.card)
        self.tabs = None
        if mouse is not None:
            self.tabs = build_mouse_settings(mouse, mice)
            self.tabs.setEnabled(mouse.answering)
        elif headset is not None or sound_state is not None:
            self.tabs = build_headset_settings(headset, headsets, sound_state, sound)
        if self.tabs is not None:
            panel = QFrame()  # the tabs sit inside a panel, their bar on top of it
            panel.setObjectName("panel")
            box = QVBoxLayout(panel)
            box.setContentsMargins(16, 12, 16, 16)
            box.addWidget(self.tabs)
            self._box.addWidget(panel)
        self._box.addStretch(1)  # a short column (card only) stays at the top; the card keeps its height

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


def state_page(label: QLabel) -> QWidget:
    """Loading, empty or error: the line in a panel at the top of the overview, where the cards would be."""
    label.setProperty("box", True)
    page = QWidget()
    box = QVBoxLayout(page)
    box.setContentsMargins(0, 0, 0, 0)  # same left edge as the cards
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
        self._sound_state = None  # the last SoundState; the Audio tab exists only while it says available
        self.quitting = False
        self._columns: list[DeviceColumn] = []
        self._readings: list[Reading] = []
        self._mouse_states: list[MouseState] = []
        self._headset_states: list[HeadsetState] = []
        self._mouse_notes: dict[str, str] = {}  # "discover" or "store" -> message
        self.setWindowTitle(tr("TuxGear"))
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        # A column per device: every battery is visible at a glance, and a mouse's settings sit right under it.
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
        self._scan_error = tone(wrapping_label(), "error")  # a failed refresh while columns are shown; they stay below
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

        self.profiles_page = ProfilesPage(mice.store, mice)
        self.profiles_page.profiles_changed.connect(self._profiles_changed)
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
                (tr("Profiles"), "bookmarks", tr("Saved DPI stages, lift-off and button settings for each mouse."),
                 self.profiles_page),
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
        # The sections stack, not the viewport: a hidden overview keeps a stale size. Each column has 24 px to
        # spare, enough for a vertical scroll bar. Never more columns than devices, so two devices share the width.
        # A column that needs more (the Audio tab) widens them all.
        available = self.sections.width() - 2 * self.overview.frameWidth()
        widest = max((c.minimumSizeHint().width() for c in self._columns), default=0)
        columns = max(1, min(len(self._columns), available // max(COLUMN_WIDTH, widest + 24)))
        for i in range(max(columns, self._grid.columnCount())):
            self._grid.setColumnStretch(i, 1 if i < columns else 0)  # equal widths across rows
        for column in self._columns:
            self._grid.removeWidget(column)
        for i, column in enumerate(self._columns):
            self._grid.addWidget(column, i // columns, i % columns)
        # Cards side by side get one height, so the tab panels under them start on one line. The width each
        # column will get, less a scroll bar: a slightly low guess only makes the cards a little taller.
        width = (available - theme.GAP * (columns - 1)) // columns - 12
        for start in range(0, len(self._columns), columns):
            cards = [c.card for c in self._columns[start:start + columns]]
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
