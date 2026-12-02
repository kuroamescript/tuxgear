"""Background device scan shared by the tray and the window. The GUI thread never touches devices."""
import logging

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtSignal

from tuxgear import core
from tuxgear.model import Reading

log = logging.getLogger(__name__)


class SingleFlight:
    """Allows one scan at a time; a request made meanwhile is remembered and runs afterwards."""

    def __init__(self) -> None:
        self.is_running = False
        self.pending = False

    def request(self) -> bool:
        """True if the caller may start a scan now; otherwise the request is queued."""
        if self.is_running:
            self.pending = True
            return False
        self.is_running = True
        return True

    def finish(self) -> bool:
        """Mark the scan done; True if a queued request should start a new one."""
        self.is_running = False
        again, self.pending = self.pending, False
        return again


class _Worker(QRunnable):
    def __init__(self, scan, experimental: bool, ok, failed) -> None:
        super().__init__()
        self._scan, self._experimental, self._ok, self._failed = scan, experimental, ok, failed

    def run(self) -> None:
        try:
            readings = self._scan(experimental=self._experimental)
        except Exception as exc:  # a failing scan must not leave the service stuck in "running"
            log.debug("scan failed", exc_info=True)
            self._failed.emit(str(exc) or type(exc).__name__)  # queued to the GUI thread; never empty
            return
        self._ok.emit(readings)


class ScanService(QObject):
    scanned = pyqtSignal(object)  # list[Reading]
    failed = pyqtSignal(str)  # reason
    experimental_changed = pyqtSignal(bool)  # keeps the tray toggle and the Settings page in step
    _ok = pyqtSignal(object)
    _err = pyqtSignal(str)

    def __init__(self, experimental: bool = False, scan=core.scan) -> None:
        super().__init__()
        self.experimental = experimental
        self._scan = scan
        self.flight = SingleFlight()
        self.last: list[Reading] | None = None
        self._timer = QTimer(self)
        # The timer must not queue scans behind a slow device: skip a tick while one is running.
        # Connected here, not in start_polling, so a second start_polling never doubles each tick.
        self._timer.timeout.connect(lambda: None if self.flight.is_running else self.refresh())
        self._ok.connect(self._on_ok)
        self._err.connect(self._on_err)

    def refresh(self) -> None:
        # A request during a running scan is queued and runs once it finishes (see SingleFlight).
        if self.flight.request():
            QThreadPool.globalInstance().start(_Worker(self._scan, self.experimental, self._ok, self._err))

    def set_experimental(self, value: bool) -> None:
        if value == self.experimental:
            return  # also ends the echo when a listener sets its own toggle to the new value
        self.experimental = value
        self.experimental_changed.emit(value)
        self.refresh()

    def start_polling(self, interval_ms: int = 60_000) -> None:
        self._timer.start(interval_ms)

    def _on_ok(self, readings: list[Reading]) -> None:
        self.last = readings
        self.scanned.emit(readings)
        self._finish()

    def _on_err(self, reason: str) -> None:
        self.failed.emit(reason)
        self._finish()

    def _finish(self) -> None:
        if self.flight.finish():
            self.refresh()
