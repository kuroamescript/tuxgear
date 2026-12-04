"""One device's page: a header with battery and status, notes, the profile row (mice), the settings as plain
sections, and the Technical details at the bottom."""
from dataclasses import replace

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from tuxgear import theme
from tuxgear.controls.hidpp_mouse import LOD_CHOICES, VERIFIED_MICE
from tuxgear.headset_service import HeadsetState
from tuxgear.headset_tabs import build_headset_settings
from tuxgear.i18n import tr
from tuxgear.model import Reading, Tier
from tuxgear.mouse_service import MouseState
from tuxgear.mouse_tabs import build_mouse_settings
from tuxgear.pages import ProfileRow, action_button
from tuxgear.sound_config import Target
from tuxgear.sound_tab import outputs
from tuxgear.tray import status_label, tier_label, battery_text
from tuxgear.widgets import control, focus_stops, new_form, plain_tip, tone, wrapping_label

STATUS_COLOURS = {"ok": theme.OK, "charging": theme.OK, "no_response": theme.WARN, "no_permission": theme.ERROR, "disabled": theme.DISABLED}


def untested_note() -> str:
    return tr("This model has not been tested with TuxGear. Changes are blocked until you allow them.")


def status_text(r: Reading) -> str:
    """The status word beside the dot, also read out for a sidebar entry without a battery."""
    return tr("Connected") if r.status == "ok" else status_label(r.status)


def status_hint(r: Reading) -> str:
    if r.status == "no_permission":
        return tr("No permission to open the device. Install the udev rule, see README.")
    if r.status == "no_response":
        return tr("The device did not answer. Switch it on, wake it and search again.")
    if r.status == "disabled":
        return untested_note()
    return ""


def detail_rows(r: Reading, mouse: MouseState | None = None) -> list[tuple[str, str]]:
    """The Technical details: what a bug report needs, not what a user needs every day."""
    source = "HeadsetControl" if r.source == "headsetcontrol" else r.source
    rows = [(tr("Verification"), tier_label(r.tier)), (tr("Source"), source),
            (tr("USB ID"), f"{r.vid:04x}:{r.pid:04x}")]
    if mouse is not None:
        rows.append((tr("Settings verification"), tr("verified") if mouse.ref.model in VERIFIED_MICE
                     else tr("untested")))
        if mouse.rate_hz:  # read-only: the mouse keeps its rate on writes
            rows.append((tr("Report rate"), f"{mouse.rate_hz} Hz"))
    return rows


# shortcut: the kind comes from the driver id or a matching mouse; upgrade when a Reading carries its kind.
HEADSET_SOURCES = {"astro_a50x", "pipewire", "headsetcontrol"}


def mouse_controls(mouse: MouseState) -> tuple[bool, bool, bool]:
    """What decides which controls a mouse's settings have and whether they work: a change rebuilds its page."""
    return mouse.writable, mouse.answering, mouse.lod in LOD_CHOICES  # a level not offered has no lift-off row


def device_kind(reading: Reading, mouse: MouseState | None, headset: HeadsetState | None = None,
                sound: bool = False) -> str:
    """sound: the page owns the Sound section, which only a headset has."""
    return ("mouse" if mouse is not None
            else "headset" if headset is not None or sound or reading.source in HEADSET_SOURCES else "")


def device_key(reading: Reading, mouse: MouseState | None) -> str:
    return mouse.ref.unit_id if mouse is not None else reading.unit_id or reading.name


def placeholder(mouse: MouseState) -> Reading:
    """The reading of a mouse that has no battery reading (wired, or not found by the kernel)."""
    try:
        pid = int(mouse.ref.model, 16)
    except ValueError:
        pid = 0
    return Reading(mouse.ref.name, 0x046D, pid, Tier.DOCUMENTED, "hidpp", "no_battery", None, mouse.ref.unit_id)


def sound_placeholder(target: Target) -> Reading:
    """The reading of a headset that only shows up as an audio output: no battery, only the Sound section."""
    return Reading(target.label, target.vid, target.pid, Tier.DOCUMENTED, "pipewire", "no_battery", None)


def pair(readings: list[Reading], mice: list[MouseState]) -> list[tuple[Reading, MouseState | None]]:
    """Each reading with its mouse: by unit id first, then by name (a reading without unit id; one whose unit id no
    mouse has only if exactly one mouse left has its name); a mouse left over gets a placeholder reading. Sorted by name, then unit id, so the order is the same on every scan."""
    free, out = list(mice), []
    for r in readings:
        m = next((m for m in free if r.unit_id and m.ref.unit_id == r.unit_id), None)
        if m is not None:
            free.remove(m)
        out.append([r, m])
    for pr in out:
        if pr[1] is not None:
            continue
        same = [m for m in free if m.ref.name == pr[0].name]
        # a unit id no mouse knows pairs by name only when that name is unambiguous
        if same and (not pr[0].unit_id or (len(same) == 1 and all(m.ref.unit_id != pr[0].unit_id for m in mice))):
            pr[1] = same[0]
            free.remove(same[0])
    out += [[placeholder(m), m] for m in free]
    out.sort(key=lambda pr: (pr[0].name, (pr[1].ref.unit_id if pr[1] else pr[0].unit_id) or ""))
    return [tuple(pr) for pr in out]


def display_names(names: list[str]) -> list[str]:
    """Equal names get a number from the second on, so the sidebar tells them apart."""
    seen: dict[str, int] = {}
    out = []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return out


def untested(reading: Reading, mouse: MouseState | None, headset: HeadsetState | None = None) -> bool:
    return (reading.status == "disabled" or (mouse is not None and not mouse.writable)
            or (headset is not None and not headset.writable))


class DeviceHeader(QFrame):
    """Drawing of the device kind, name, status and battery glyph."""

    def __init__(self, reading: Reading, kind: str) -> None:
        super().__init__()
        self.setObjectName("card")
        self.reading = reading
        self.setToolTip(plain_tip(reading.name))
        self.setAccessibleName(reading.name)  # the visible name may be elided
        top = QHBoxLayout(self)
        top.setContentsMargins(20, 20, 20, 20)
        top.setSpacing(20)
        # unknown kind: no picture rather than a wrong one
        self.icon = theme.illustration(kind)
        if self.icon is not None:
            top.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(6)
        self.name = QLabel(reading.name)
        self.name.setObjectName("deviceName")
        self.name.setTextFormat(Qt.TextFormat.PlainText)  # a name from firmware may hold markup
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # elides, never widens
        info.addWidget(self.name)
        status = QHBoxLayout()
        status.setSpacing(8)
        status.addWidget(theme.StatusDot(STATUS_COLOURS.get(reading.status, theme.MUTED)))
        self.status = wrapping_label(status_text(reading))
        status.addWidget(self.status, 1)
        info.addLayout(status)
        if reading.battery is not None:
            info.addLayout(self._battery_row())
        if reading.status != "disabled" and (hint := status_hint(reading)):  # "disabled": the page's note says it
            info.addWidget(tone(wrapping_label(hint), "muted"))  # the next step, under the status
        info.addStretch()  # a header stretched to its neighbour's height keeps its content at the top
        top.addLayout(info, 1)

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


class DevicePage(QWidget):
    """One device: header, notes, profile row (mice), settings as sections (a mouse, or an A50 X base or its sound),
    then the Technical details.

    audio: the surround outputs of the Sound section (the headset sound plays into, while sound is available), else None; a change rebuilds the
    page, as a change of `controls` (mouse) or `node` and `writable` (headset) does.
    """

    def __init__(self, reading: Reading, mouse: MouseState | None = None, mice=None,
                 headset: HeadsetState | None = None, headsets=None, sound_state=None, sound=None, scan=None,
                 on_setup_surround=None, details_open: bool = False) -> None:
        super().__init__()
        self.reading, self.scan = reading, scan
        self.key = device_key(reading, mouse)
        self.kind = device_kind(reading, mouse, headset, sound_state is not None)
        self.unit_id = mouse.ref.unit_id if mouse is not None else None
        self.node = headset.ref.node if headset is not None else None
        self.writable = headset.writable if headset is not None else None
        self.audio = outputs(sound_state) if sound_state is not None else None
        self.controls = mouse_controls(mouse) if mouse is not None else None
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(theme.GAP)
        self.header = DeviceHeader(reading, self.kind)
        self._box.addWidget(self.header)
        if mouse is not None and not mouse.answering:
            self._box.addWidget(tone(wrapping_label(tr("The mouse does not answer. Switch it on or move it.")),
                                     "warn"))
        self._notes = QVBoxLayout()
        self._notes.setSpacing(8)
        self._box.addLayout(self._notes)
        self.untested_note = self.allow_button = None
        self._show_untested(untested(reading, mouse, headset))
        # Outside the header, which a rescan swaps: the row may have a dialog open.
        self.profile_row = ProfileRow(mouse, mice) if mouse is not None else None
        if self.profile_row is not None:
            self._box.addWidget(self.profile_row)
        self.settings = None
        if mouse is not None:
            self.settings = build_mouse_settings(mouse, mice)
            self.settings.setEnabled(mouse.answering)
            # a profile created, renamed, duplicated or deleted: the stages follow at once
            self.profile_row.changed.connect(lambda _uid: self.settings._refresh())
        elif headset is not None or sound_state is not None:
            self.settings = build_headset_settings(headset, headsets, sound_state, sound, on_setup_surround)
        if self.settings is not None:
            self._box.addWidget(self.settings)
        self._box.addStretch(1)  # the details toggle sits at the bottom of the page, however short the page
        self.details_button = control(QToolButton(), tr("Technical details"))
        self.details_button.setText(tr("Technical details"))
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setCheckable(True)
        self.details_button.setChecked(details_open)
        self.details_button.toggled.connect(self._show_details)
        self.details = QWidget()
        self._form = new_form()
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setVerticalSpacing(2)
        self.details.setLayout(self._form)
        self._rows: list[tuple[str, str]] = []
        self._fill_details(detail_rows(reading, mouse))
        self._show_details(details_open)
        self._box.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._box.addWidget(self.details)

    def tab_chain(self) -> list[QWidget]:
        """The page's Tab stops in reading order. The note's button and the profile row are named: a button made
        later (a rescan brings the note back) comes last in the widget tree."""
        chain = [self.allow_button] if self.allow_button is not None else []
        if self.profile_row is not None:  # named: the row's own chain does not start at the row
            chain += [self.profile_row.combo, self.profile_row.menu_button]
        if self.settings is not None:
            chain += focus_stops(self.settings)
        return chain + [self.details_button]

    def title(self) -> str:
        return self.header.name.text()

    def details_open(self) -> bool:
        return self.details_button.isChecked()

    def set_reading(self, reading: Reading, mouse: MouseState | None, headset: HeadsetState | None = None) -> None:
        """New values from a rescan: swap only the header and update the details, so the profile row and the
        settings keep their state and focus."""
        if mouse is not None or headset is not None:
            self.settings.show_state(mouse or headset)
        self._fill_details(detail_rows(reading, mouse))
        if reading == self.reading:
            return
        header = DeviceHeader(reading, self.kind)
        self._box.replaceWidget(self.header, header)
        self.header.setParent(None)  # out of the tree now, so lookups and the focus chain never see it
        self.header.deleteLater()
        self.header, self.reading = header, reading
        self._show_untested(untested(reading, mouse, headset))

    def _show_untested(self, on: bool) -> None:
        """The note and "Allow changes" come and go with the device's state; kept in between, so a focused button
        stays focused through a rescan."""
        if on == (self.untested_note is not None):
            return
        if not on:
            for w in (self.untested_note, self.allow_button):
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
            self.untested_note = self.allow_button = None
            return
        self.untested_note = tone(wrapping_label(untested_note()), "warn")
        self._notes.addWidget(self.untested_note)
        if self.scan is not None:  # the existing experimental switch: the next scan reads and rebuilds the page
            self.allow_button = action_button("object-unlocked", tr("Allow changes"), self._allow)
            self._notes.addWidget(self.allow_button, 0, Qt.AlignmentFlag.AlignLeft)

    def _allow(self) -> None:
        if self.scan.experimental:  # on already, the device was still locked at the last scan: look again
            self.scan.refresh()
        else:
            self.scan.set_experimental(True)

    def _show_details(self, on: bool) -> None:
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.details.setVisible(on)

    def _fill_details(self, rows: list[tuple[str, str]]) -> None:
        if rows == self._rows:
            return  # untouched, so a selection for a bug report survives a rescan
        self._rows = rows
        while self._form.rowCount():
            self._form.removeRow(0)
        for label_text, value_text in rows:
            label, value = tone(QLabel(label_text), "small"), tone(wrapping_label(value_text), "small")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setBuddy(value)  # labelled-by relation; an accessible name would hide the value
            self._form.addRow(label, value)
