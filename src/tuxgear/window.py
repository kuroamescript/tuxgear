"""Main window: a sidebar listing the devices, with Search again and Settings under the list, and one page per device.
Driven by the scan, mouse and headset services."""
from dataclasses import replace

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (QAbstractSlider, QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QMainWindow, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                             QVBoxLayout, QWidget)

from tuxgear import __version__, theme
from tuxgear.device_page import (DevicePage, device_key, display_names, mouse_controls, pair, sound_placeholder,
                                 status_text)
from tuxgear.headset_service import HeadsetState
from tuxgear.i18n import tr
from tuxgear.model import Battery, Reading
from tuxgear.mouse_service import MouseState
from tuxgear.pages import SettingsPage, store_problem
from tuxgear.service import ScanService
from tuxgear.sound_page import SoundPage
from tuxgear.sound_tab import outputs
from tuxgear.tray import battery_text
from tuxgear.widgets import control, focus_stops, plain_tip, theme_icon, tone, wrapping_label

LOADING, EMPTY, ERROR, SETTINGS = range(4)  # the fixed pages of the stack; a scroll area per device follows
# The sidebar, the main area's padding and one page.
MIN_WIDTH, MIN_HEIGHT = theme.SIDEBAR_WIDTH + 2 * theme.PAD + 440, 420
KIND_ICONS = {"mouse": "input-mouse", "headset": "audio-headset"}  # any other kind: none rather than a wrong one
ICON_PX = 20
ICON_GAP = 4  # what Qt puts between a push button's icon and text: the names line up with the sidebar buttons
SCROLL_KEYS = {Qt.Key.Key_PageUp: QAbstractSlider.SliderAction.SliderPageStepSub,
               Qt.Key.Key_PageDown: QAbstractSlider.SliderAction.SliderPageStepAdd,
               Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
               Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum}


def state_page(label: QLabel) -> QWidget:
    """Loading, empty or error: the line in a box at the top, where a device page would be."""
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
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFrameShape(QScrollArea.Shape.NoFrame)  # content lines up with the page header
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    put(area, content)
    return area


def put(area: QScrollArea, content: QWidget) -> None:
    content.setObjectName("scrollContent")  # transparent, see theme
    area.setWidget(content)


def bold(widget: QWidget, on: bool) -> None:
    """The marked sidebar entry is set in a heavier weight as well as filled: not marked by colour alone."""
    font = widget.font()
    font.setWeight(QFont.Weight.DemiBold if on else QFont.Weight.Normal)
    widget.setFont(font)


def side_button(icon: str, text: str) -> QPushButton:
    button = control(QPushButton(theme_icon(icon), text), text)
    button.setIconSize(QSize(ICON_PX, ICON_PX))
    button.setAutoDefault(True)  # Enter presses it too; outside a dialog Qt only maps Space
    return button


class DeviceEntry(QWidget):
    """A sidebar entry: the kind's icon, the name (elided) and the battery percent, "–" without a reading. Draws no
    background and takes no clicks: the list's item under it shows the mark and gets selected."""

    def __init__(self, kind: str, name: str, battery: Battery | None) -> None:
        super().__init__()
        self._name = name
        self.setToolTip(plain_tip(name))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)  # the list puts it inside the item's margin, border and padding
        row.setSpacing(0)
        self.icon = QLabel()
        self.icon.setFixedSize(ICON_PX, ICON_PX)  # empty for another kind or a theme without the icon: names line up
        if kind in KIND_ICONS:
            self.icon.setPixmap(theme_icon(KIND_ICONS[kind]).pixmap(ICON_PX, ICON_PX))
        self.name = QLabel(name)
        self.name.setTextFormat(Qt.TextFormat.PlainText)  # a name from firmware may hold markup
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # elides, never widens
        self.percent = QLabel("–" if battery is None else battery_text(replace(battery, charging=False)))
        if battery is not None and battery.percent <= theme.LOW_BATTERY:
            tone(self.percent, "warn")  # the battery glyph's warning colour
        row.addWidget(self.icon)
        row.addSpacing(ICON_GAP)
        row.addWidget(self.name, 1)
        row.addSpacing(8)
        row.addWidget(self.percent)

    def mark(self, on: bool) -> None:
        bold(self.name, on)
        self._elide()  # the heavier weight is wider

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)  # the layout has placed the name already
        self._elide()

    def _elide(self) -> None:
        self.name.setText(self.name.fontMetrics().elidedText(self._name, Qt.TextElideMode.ElideRight,
                                                             self.name.width()))


class MainWindow(QMainWindow):
    # The look comes from theme.apply() on the application, so Qt's dialogs follow it too.
    def __init__(self, service: ScanService, mice, headsets, sound=None) -> None:
        super().__init__()
        self.service, self.mice, self.headsets, self.sound = service, mice, headsets, sound
        self._sound_seen = (None, None)  # (target, outputs) the pages were last built for
        self._sound_state = None  # the last SoundState; the Sound section exists only while it says available
        self.quitting = False
        self._areas: list[QScrollArea] = []  # one per device page, in reading order; a rebuilt page keeps its area
        self._selected: QScrollArea | None = None  # the device whose entry is marked while Settings is not
        self._state = LOADING  # the page shown while there is no device
        self._entries: list[tuple] = []  # what the sidebar entries show
        self._readings: list[Reading] = []
        self._mouse_states: list[MouseState] = []
        self._headset_states: list[HeadsetState] = []
        self._mouse_notes: dict[str | tuple[str, str], str] = {}  # "discover", "store" or ("gone", unit id) -> message
        self.setWindowTitle(tr("TuxGear"))
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        self._loading = tone(wrapping_label(tr("Reading devices …")), "muted")
        self._empty = wrapping_label(tr("No Logitech device found. Connect a device or run \"tuxgear probe\"."))
        self._error = tone(wrapping_label(), "error")
        self._scan_error = tone(wrapping_label(), "error")  # a failed search while pages are shown; they stay below
        self.mouse_error = tone(wrapping_label(), "error")  # mouse discovery or profile file problems
        for label in (self._error, self._scan_error, self.mouse_error):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # copy into a bug report
        for label in (self._scan_error, self.mouse_error):
            label.setProperty("box", True)
            label.hide()
        self.settings_page = SettingsPage(service, mice, mice.store)
        self.pages = QStackedWidget()
        for label in (self._loading, self._empty, self._error):
            self.pages.addWidget(state_page(label))
        self.pages.addWidget(self.settings_page)

        self.sound_page = self.surround_dialog = None
        if sound is not None:  # the surround profiles, exceptions and the audio restart, opened from the Sound section
            self.sound_page = SoundPage(sound)
            self.surround_dialog = QDialog(self)
            self.surround_dialog.setWindowTitle(tr("Set up surround"))
            box = QVBoxLayout(self.surround_dialog)
            box.setContentsMargins(theme.PAD, theme.PAD, theme.PAD, theme.PAD)
            area = scroll_area(self.sound_page)  # at a small height its groups do not fit
            # never narrower than its content: the area does not scroll sideways
            bar = area.verticalScrollBar().sizeHint().width()
            area.setMinimumWidth(self.sound_page.minimumSizeHint().width() + bar)
            box.addWidget(area)
            self.surround_dialog.resize(560, 640)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setAccessibleName(tr("Devices"))
        self.nav.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # names elide instead
        self.nav.currentRowChanged.connect(self._pick)
        self.search_button = side_button("view-refresh", tr("Search again"))
        self.search_button.clicked.connect(self._refresh)
        self.settings_button = side_button("configure", tr("Settings"))
        self.settings_button.setCheckable(True)  # shares the one mark with the device entries
        self.settings_button.clicked.connect(self._open_settings)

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
        side.addSpacing(8)
        side.addWidget(self.search_button)
        side.addWidget(self.settings_button)
        side.addSpacing(8)
        side.addWidget(version)

        self.page_title = QLabel(tr("Settings"))
        self.page_title.setObjectName("pageTitle")
        self.page_line = wrapping_label(tr("What TuxGear may change, when your profile loads, and the language."))
        self.page_line.setObjectName("pageLine")
        self._page_header = QWidget()  # Settings only: a device page starts with its device's own header
        head = QVBoxLayout(self._page_header)
        head.setContentsMargins(0, 0, 0, 4)
        head.setSpacing(4)
        head.addWidget(self.page_title)
        head.addWidget(self.page_line)
        main = QWidget()
        column = QVBoxLayout(main)
        column.setContentsMargins(theme.PAD, theme.PAD, theme.PAD, theme.PAD)
        column.setSpacing(theme.GAP)
        column.addWidget(self._page_header)
        column.addWidget(self._scan_error)  # the strip: above whatever page is shown
        column.addWidget(self.mouse_error)
        column.addWidget(self.pages, 1)
        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(sidebar)
        row.addWidget(main, 1)
        self.setCentralWidget(central)
        self.connect_service()  # shows the first state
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

    def device_pages(self) -> list[DevicePage]:
        return [area.widget() for area in self._areas]

    def current_page(self) -> QWidget:
        """The shown page: a device's page, Settings, or the loading, empty or error page."""
        page = self.pages.currentWidget()
        return page.widget() if page in self._areas else page

    def show_surround_setup(self) -> None:
        self.surround_dialog.show()
        self.surround_dialog.raise_()
        self.surround_dialog.activateWindow()

    def show_loading(self) -> None:
        self._state = LOADING
        self._show_selected()

    def show_error(self, reason: str) -> None:
        text = f"{tr('Scan failed')}: {reason}\n{tr('Try again with Search again.')}"
        self._error.setText(text)
        self._scan_error.setText(text)  # the strip, wherever the error page is not the one shown
        if not self._areas:  # else the last good readings stay visible below the strip
            self._state = ERROR
        self._show_selected()

    def show_readings(self, readings: list[Reading]) -> None:
        self._scan_error.clear()
        self._scan_error.hide()
        self._readings = readings  # core already sorts by name
        self._state = EMPTY  # shown only while no device is found
        self._show_pages()

    def _show_mice(self, states: list[MouseState]) -> None:
        self._mouse_states = states
        for m in states:  # a mouse that is back: its "disconnected meanwhile" line is old news
            self._mouse_notes.pop(("gone", m.ref.unit_id), None)
        self._note("discover", "")
        self._show_pages()

    def _mouse_changed(self, state: MouseState) -> None:
        uid = state.ref.unit_id
        self._mouse_states = [state if m.ref.unit_id == uid else m for m in self._mouse_states]
        self._show_pages()

    def _show_headsets(self, states: list[HeadsetState]) -> None:
        self._headset_states = states  # a base missing here loses its sections: its node may be another device's
        self._show_pages()

    def _headset_changed(self, state: HeadsetState) -> None:
        # the sections follow on their own; kept here so a rebuilt page starts from the confirmed values
        self._headset_states = [state if h.ref.node == state.ref.node else h for h in self._headset_states]

    def _sound_changed(self, state) -> None:
        # The Sound section and the dialog follow on their own; the headset page is built again only when its
        # surround outputs change.
        self._sound_state = state
        if not state.available and self.surround_dialog is not None:
            self.surround_dialog.hide()  # its controls would act on an audio setup that is gone
        sound = (self._target(), self._audio())
        if sound != self._sound_seen:  # a new headset, or other outputs: pages come, go or are built again
            self._sound_seen = sound
            self._show_pages()

    def _audio(self):
        s = self._sound_state
        return outputs(s) if s is not None and s.available else None

    def _target(self):
        s = self._sound_state
        return s.target if s is not None and s.available else None

    def _note(self, kind: str, text: str) -> None:
        self._mouse_notes[kind] = text
        lines = [t for t in self._mouse_notes.values() if t]
        self.mouse_error.setText("\n".join(lines))
        self.mouse_error.setVisible(bool(lines))

    def _headset_for(self, reading: Reading) -> HeadsetState | None:
        key = f"{reading.vid:04x}:{reading.pid:04x}"
        # shortcut: one base per user, so the A50 X reading gets the first base found; upgrade when a Reading
        # carries its hidraw node.
        return next((h for h in self._headset_states if h.ref.key == key), None)

    _rebuild_waits = False

    def _rebuild_later(self) -> None:
        self._rebuild_waits = False
        self._show_pages()

    def _show_pages(self) -> None:
        """A page per device (a reading, or a mouse without one). Values change in place, so a search never resets open details, focus or a dragged
        slider; a page whose controls change (see DevicePage) is built again in its old place."""
        audio, target, left, plan = self._audio(), self._target(), list(self._areas), []
        pairs = pair(self._readings, self._mouse_states)
        owner = next((i for i, (r, _) in enumerate(pairs) if target and (r.vid, r.pid) == (target.vid, target.pid)), None)
        if target and owner is None:  # a headset that is only an audio output gets its own page
            pairs.append((sound_placeholder(target), None))
            owner = len(pairs) - 1
        names = display_names([r.name for r, _ in pairs])
        for i, ((r, m), name) in enumerate(zip(pairs, names)):
            r, h = replace(r, name=name), self._headset_for(r)
            a = audio if i == owner else None
            area = self._take(left, device_key(r, m), r.name)
            p = area.widget() if area is not None else None
            same = p is not None and (p.unit_id, p.controls, p.node, p.writable, p.audio) == (
                m and m.ref.unit_id, m and mouse_controls(m), h and h.ref.node, h and h.writable, a)
            plan.append((area, same, r, m, h, a))
        if (left or not all(step[1] for step in plan)) and QApplication.activeModalWidget() is not None:
            # A profile dialog is open and its row lives in a page: rebuild after it closes, or what the user typed
            # would be lost. shortcut: polls every 250 ms, upgrade if more dialogs ever need this.
            if not self._rebuild_waits:
                self._rebuild_waits = True
                QTimer.singleShot(250, self._rebuild_later)
            return
        setup = self.show_surround_setup if self.surround_dialog is not None else None
        self._areas = []
        for area, same, r, m, h, a in plan:
            if same:
                area.widget().set_reading(r, m, h)
            else:
                page = DevicePage(r, m, self.mice, h, self.headsets, self._sound_state if a is not None else None,
                                  self.sound, scan=self.service, on_setup_surround=setup,
                                  details_open=area is not None and area.widget().details_open())
                area = self._place(area, page)
                if page.profile_row is not None:  # the row goes with its page: the line stays in the window
                    page.profile_row.gone.connect(lambda uid, text: self._note(("gone", uid), text))
            self._areas.append(area)
        for area in left:  # devices that are gone
            self.pages.removeWidget(area)
            area.deleteLater()
        self._fill_nav()
        self._show_selected()
        self._tab_order()

    @staticmethod
    def _take(areas: list[QScrollArea], key: str, name: str) -> QScrollArea | None:
        """The area that showed this device: by its key (a mouse by its unit id, any other device by its name), else
        by name (a mouse that gained or lost its state). Taken out of `areas`, so two of one name get one each."""
        area = (next((a for a in areas if a.widget().key == key), None)
                or next((a for a in areas if a.widget().reading.name == name), None))
        if area is not None:
            areas.remove(area)
        return area

    def _place(self, area: QScrollArea | None, page: DevicePage) -> QScrollArea:
        """The page in a new area, or in the area of the page it replaces, scrolled to where that one was."""
        if area is None:
            area = scroll_area(page)
            self.pages.addWidget(area)
            return area
        bar = area.verticalScrollBar()
        value = bar.value()
        held = area.widget().isAncestorOf(self.focusWidget())
        old = area.takeWidget()  # Qt hands its focus on to the next Tab stop, Search again
        old.deleteLater()
        put(area, page)  # resets the bar to the top
        bar.setValue(value)
        if held:
            page.tab_chain()[0].setFocus()
        return area

    def _fill_nav(self) -> None:
        """An entry per page, built again only when what they show changed."""
        entries = [(p.kind, p.reading.name, p.reading.battery, status_text(p.reading)) for p in self.device_pages()]
        if entries == self._entries:
            return
        self._entries = entries
        self.nav.blockSignals(True)  # the mark is put back by _show_selected
        self.nav.clear()
        for kind, name, battery, status in entries:
            entry = DeviceEntry(kind, name, battery)
            item = QListWidgetItem()
            # As wide as the list makes it; as high as the entry plus the item's margin, border and padding (theme).
            item.setSizeHint(QSize(0, entry.sizeHint().height() + 2 * theme.NAV_INSET))
            # read as the name and the percent, or the status where there is no reading
            item.setData(Qt.ItemDataRole.AccessibleTextRole,
                         f"{name}, {status if battery is None else entry.percent.text()}")
            self.nav.addItem(item)
            self.nav.setItemWidget(item, entry)
        self.nav.blockSignals(False)

    def _pick(self, row: int) -> None:
        if row < 0:  # cleared for Settings
            return
        self._selected = self._areas[row]
        self.settings_button.setChecked(False)
        self._show_selected()

    def _show_selected(self) -> None:
        """Shows the page of the one marked entry: Settings, the selected device (the first one when it is gone), or
        the loading, empty or error page while there is no device."""
        if self._selected not in self._areas:
            self._selected = self._areas[0] if self._areas else None
        settings = self.settings_button.isChecked()
        if settings:
            self.pages.setCurrentIndex(SETTINGS)
        elif self._selected is not None:
            self.pages.setCurrentWidget(self._selected)
        else:
            self.pages.setCurrentIndex(self._state)
        row = -1 if settings or self._selected is None else self._areas.index(self._selected)
        self.nav.blockSignals(True)
        # Through the view, not setCurrentRow: the view then knows a current entry was set on purpose (none, for
        # Settings), and Tab into the list does not make the first device current.
        self.nav.setCurrentIndex(self.nav.model().index(row, 0))
        self.nav.blockSignals(False)
        if self.nav.property("noCurrent") != (row < 0):  # no entry to draw the focus ring on: the list draws it
            self.nav.setProperty("noCurrent", row < 0)
            self.nav.style().unpolish(self.nav)
            self.nav.style().polish(self.nav)
        empty = self.nav.count() == 0  # nothing to pick: no Tab stop, and no focus ring around nothing
        if empty and self.focusWidget() is self.nav:
            self.search_button.setFocus()
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus if empty else Qt.FocusPolicy.StrongFocus)
        self._scan_error.setVisible(bool(self._scan_error.text()) and self.pages.currentIndex() != ERROR)
        self._page_header.setVisible(settings)
        bold(self.settings_button, settings)
        for i in range(self.nav.count()):
            self.nav.itemWidget(self.nav.item(i)).mark(i == row)

    def _tab_order(self) -> None:
        # Pages are built after the sidebar's buttons and would follow them: keep the nav, the pages' controls (Tab
        # skips hidden pages, so only the shown one is reached), then Search again and Settings.
        chain = [self.nav]
        for page in self.device_pages():
            chain += page.tab_chain()
        chain += [*focus_stops(self.settings_page), self.search_button, self.settings_button]
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def keyPressEvent(self, event) -> None:
        # A page takes no focus (no visible focus mark), so the window scrolls the shown one; buttons ignore these keys.
        action = SCROLL_KEYS.get(event.key())
        area = self.pages.currentWidget()
        if action is None or area not in self._areas:
            super().keyPressEvent(event)
            return
        area.verticalScrollBar().triggerAction(action)
        event.accept()

    def _open_settings(self) -> None:
        self.settings_button.setChecked(True)  # not a toggle: a second click keeps Settings open
        self._show_selected()

    def _refresh(self) -> None:
        # Back to the devices. Their pages stay visible while searching; only the error or empty page gives way to
        # "Reading devices …".
        self.settings_button.setChecked(False)
        if not self._areas:
            self._scan_error.clear()
            self._state = LOADING
        self._show_selected()
        self.service.refresh()

    def closeEvent(self, event) -> None:
        # Closing only hides the window; the tray keeps running and its Quit sets `quitting`.
        if self.quitting:
            event.accept()
        else:
            event.ignore()
            self.hide()
            if self.surround_dialog is not None:
                self.surround_dialog.hide()  # a window of its own: it would stay open without the main window
