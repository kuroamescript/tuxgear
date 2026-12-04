"""System tray icon showing the lowest battery level. Scans run in a worker thread."""
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from tuxgear.i18n import tr
from tuxgear.model import Battery, Reading, Tier
from tuxgear.service import ScanService

INTERVAL_MS = 60_000


def tier_label(tier: Tier) -> str:
    if tier is Tier.VERIFIED:
        return tr("verified")
    if tier is Tier.DOCUMENTED:
        return tr("documented")
    return tr("reported")


def status_label(status: str) -> str:
    if status == "no_response":
        return tr("no response")
    if status == "no_permission":
        return tr("no permission")
    if status == "disabled":
        return tr("disabled")
    if status == "no_battery":
        return tr("No battery reported")
    if status == "charging":
        return tr("charging")
    if status == "ok":
        return tr("OK")
    return status


def battery_text(b: Battery) -> str:
    return f"{'~' if b.approximate else ''}{b.percent} %{' (' + tr('charging') + ')' if b.charging else ''}"


def format_reading(r: Reading) -> str:
    tail = f"[{tier_label(r.tier)}]"
    if r.battery is None:
        return f"{r.name}: {status_label(r.status)} {tail}"
    return f"{r.name}: {battery_text(r.battery)} {tail}"


def lowest_percent(readings: list[Reading]) -> int | None:
    values = [r.battery.percent for r in readings if r.battery is not None]
    return min(values) if values else None


def make_icon(low: int | None) -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(QColor(0, 0, 0, 0))
    g = QPainter(pm)
    g.setRenderHint(QPainter.RenderHint.Antialiasing)
    g.setBrush(QColor("#d33" if low is not None and low < 20 else "#2a2a2e"))
    g.setPen(QColor("#ddd"))
    g.drawRoundedRect(2, 10, 60, 44, 10, 10)
    g.setPen(QColor("white"))
    g.setFont(QFont("sans", 24, QFont.Weight.Bold))
    g.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "?" if low is None else str(low))
    g.end()
    return QIcon(pm)


class Tray(QObject):
    open_requested = pyqtSignal()  # menu "Open window" or a click on the icon
    quit_requested = pyqtSignal()

    def __init__(self, service: ScanService, mice=None) -> None:
        super().__init__()
        self.service = service
        self._lines: list[str] = []
        self._names: dict[str, str] = {}  # unit id -> mouse name
        self._problems: dict[str, str] = {}  # unit id -> last problem line, until the mouse confirms a change
        self.icon = QSystemTrayIcon()
        self.menu = QMenu()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._on_activated)
        service.scanned.connect(self.apply)
        service.failed.connect(self.show_error)
        service.experimental_changed.connect(lambda value: self.experimental.setChecked(value))
        if mice is not None:
            mice.mice.connect(self._mice)
            mice.problem.connect(self._mouse_problem)
            mice.changed.connect(self._mouse_changed)
        self.apply(service.last or [])  # the window may have scanned already

    def apply(self, readings: list[Reading]) -> None:
        self._build([format_reading(r) for r in readings] or [tr("No devices found")], lowest_percent(readings))

    def show_error(self, reason: str) -> None:
        # Keep the previous readings; an error must never look like "No devices found".
        last = self.service.last or []
        self._build([f"{tr('Scan failed')}: {reason}"] + [format_reading(r) for r in last], lowest_percent(last))

    def _build(self, lines: list[str], low: int | None) -> None:
        self.menu.clear()
        for line in lines:
            self.menu.addAction(line).setEnabled(False)
        self.menu.addSeparator()
        self.menu.addAction(tr("Open window"), self.open_requested.emit)
        # The menu is rebuilt after every scan, so the signal above reaches the entry through this attribute.
        self.experimental = QAction(tr("Allow changes on untested devices"), self.menu)
        self.experimental.setCheckable(True)
        self.experimental.setChecked(self.service.experimental)
        self.experimental.toggled.connect(self.service.set_experimental)
        self.menu.addAction(self.experimental)
        self.menu.addAction(tr("Search again"), self.service.refresh)
        self.menu.addAction(tr("Quit"), self.quit_requested.emit)
        self.icon.setIcon(make_icon(low))
        self._lines = lines
        self._tooltip()

    def _tooltip(self) -> None:
        # A failed background apply has no window to show it in: the tooltip carries it.
        self.icon.setToolTip("\n".join(self._lines + list(self._problems.values())))

    def _mice(self, states) -> None:
        self._names = {s.ref.unit_id: s.ref.name for s in states}
        if self._problems.keys() - self._names.keys():  # a mouse that is gone has no problem to show
            self._problems = {uid: line for uid, line in self._problems.items() if uid in self._names}
            self._tooltip()

    def _mouse_problem(self, uid: str, text: str) -> None:
        if uid in self._names:
            self._problems[uid] = f"{self._names[uid]}: {text}"
            self._tooltip()

    def _mouse_changed(self, state) -> None:
        if self._problems.pop(state.ref.unit_id, None) is not None:
            self._tooltip()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.open_requested.emit()
