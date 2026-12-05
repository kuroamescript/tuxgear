"""One process for window and tray. A second start only asks the running one to show its window."""
import functools
import logging
import os
import sys

from PyQt6.QtCore import QDir, QLibraryInfo, QLockFile, QObject, Qt, QThreadPool, QTranslator, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from tuxgear import core, i18n, theme
from tuxgear.controls.astro_a50x import find_headsets
from tuxgear.controls.hidpp_mouse import find_mice
from tuxgear.headsetcontrol import HC
from tuxgear.headset_service import HeadsetService, headsetcontrol_refs
from tuxgear.i18n import language
from tuxgear.mouse_service import MouseService
from tuxgear.pages import RESTART_CODE
from tuxgear.profiles import ProfileStore, ProfileStoreError
from tuxgear.service import ScanService
from tuxgear.sound_service import SoundService
from tuxgear.tray import INTERVAL_MS, Tray
from tuxgear.window import MainWindow

log = logging.getLogger(__name__)
LOCK_TIMEOUT_MS = 2000


def instance_name() -> str:
    # The per-user runtime dir keeps other local users from occupying the socket; /tmp is the fallback.
    name, runtime = f"tuxgear-{os.getuid()}", os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(runtime, name) if runtime and os.path.isdir(runtime) else name


def signal_running_instance(name: str, timeout_ms: int = 500) -> bool:
    """True if a running instance accepted the request to show its window."""
    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(timeout_ms):
        return False
    sent = sock.write(b"show") == 4 and sock.flush()
    sock.disconnectFromServer()
    return sent


class InstanceServer(QObject):
    activated = pyqtSignal()

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)  # only this user may connect
        self._server.newConnection.connect(self._accept)

    def listen(self) -> bool:
        # Only called when nobody answered, so an existing socket file is left over from a crash.
        QLocalServer.removeServer(self.name)
        return self._server.listen(self.name)

    def close(self) -> None:
        self._server.close()

    def _accept(self) -> None:
        while (sock := self._server.nextPendingConnection()) is not None:
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)
            self._read(sock)  # data may already be buffered

    def _read(self, sock: QLocalSocket) -> None:
        # shortcut: no buffering across reads (4 bytes arrive at once), add a buffer for longer messages
        if b"show" in bytes(sock.readAll()):
            self.activated.emit()


def claim_instance(name: str) -> InstanceServer | None:
    """Listen as the only instance; None if another instance answered while we waited for the lock."""
    lock = QLockFile(os.path.join(QDir.tempPath(), name + ".lock"))  # join keeps an absolute name as is
    lock.setStaleLockTime(30_000)
    locked = lock.tryLock(LOCK_TIMEOUT_MS)
    if not locked:
        log.warning("could not take the start-up lock %s; starting without it", lock.fileName())
    try:
        # Ask again under the lock: a start that won the race may be listening now, and listen()
        # would otherwise remove its live socket.
        if signal_running_instance(name):
            return None
        server = InstanceServer(name)
        if not server.listen():
            log.warning("single-instance socket %s unavailable; a second start will open another window", name)
        return server
    finally:
        if locked:
            lock.unlock()


def raise_window(window: MainWindow) -> None:
    if window.isMinimized():
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


def quit_app(window: MainWindow) -> None:
    window.quitting = True  # lets closeEvent accept instead of hiding
    QApplication.quit()


def wire(window: MainWindow, tray: Tray, server: InstanceServer) -> None:
    server.activated.connect(lambda: raise_window(window))
    tray.open_requested.connect(lambda: raise_window(window))
    tray.quit_requested.connect(lambda: quit_app(window))


def install_qt_translator(app: QApplication) -> QTranslator | None:
    """Qt's own texts (dialog buttons) in German; a missing translation file is ignored."""
    if language() != "de":
        return None
    translator = QTranslator()
    if not translator.load("qtbase_de", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        return None
    app.installTranslator(translator)
    return translator


def restart_argv(argv0: str, experimental: bool) -> list[str]:
    # "app": the restart was asked from the window, so the window opens again, whatever started this process
    return [sys.executable, argv0, "app"] + (["--experimental"] if experimental else [])


def run_app(experimental: bool = False, show_window: bool = True) -> int:
    name = instance_name()
    if signal_running_instance(name):
        return 0
    store = ProfileStore()
    try:
        store.load()
        store_error = ""
    except ProfileStoreError as e:  # the store is now "broken": nothing is written or applied, the window says why
        store_error = str(e)
    i18n.set_language(store.language)  # before the Qt translator and the first tr()
    # KDE's platform theme names dialog buttons in the LANGUAGE language and reads it while QApplication starts
    os.environ["LANGUAGE"] = language()
    app = QApplication(sys.argv)
    app.setDesktopFileName("tuxgear")  # lets Wayland compositors match the window to the menu entry
    app.setWindowIcon(QIcon.fromTheme("battery"))
    app.setQuitOnLastWindowClosed(False)
    theme.apply(app)  # before any window: style, font, palette and stylesheet are read when a widget is polished
    qt_translator = install_qt_translator(app)  # noqa: F841 (kept alive for the whole run)
    # Listen before building the window and tray so the gap in which a second start sees nobody stays short.
    server = claim_instance(name)
    if server is None:
        return 0
    service = ScanService(experimental, scan=functools.partial(core.scan, hc=HC))
    mice = MouseService(store, experimental=lambda: service.experimental,
                        find=functools.partial(find_mice, skip=HC.owns))
    headsets = HeadsetService(store, find=lambda: find_headsets() + headsetcontrol_refs(HC.known()),
                              experimental=lambda: service.experimental)
    sound = SoundService(store)
    window = MainWindow(service, mice, headsets, sound)
    if store_error:
        mice.store_error.emit(store_error)
    # A mouse or a base may have connected since the last scan, the Game sink may have come or gone.
    service.scanned.connect(lambda readings: (mice.discover(), headsets.discover(), sound.refresh()))
    tray = Tray(service, mice)
    wire(window, tray, server)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        # No tray means no Quit entry: closing the window must end the process.
        window.quitting = True
        app.setQuitOnLastWindowClosed(True)
    window.show_loading()
    service.start_polling(INTERVAL_MS)
    service.refresh()
    if show_window:
        raise_window(window)
    tray.icon.show()
    rc = app.exec()
    if rc == RESTART_CODE:  # the window would stay frozen on screen while the threads are joined
        window.hide()
        tray.icon.hide()
    mice.stop()  # joins the mouse, headset and sound threads before their QObjects go away
    headsets.stop()
    sound.stop()  # also writes an equalizer change still waiting for its write
    # A scan still running would emit on the service after it is freed with this frame and crash the process.
    QThreadPool.globalInstance().waitForDone()
    if rc == RESTART_CODE:
        server.close()
        try:
            os.execv(sys.executable, restart_argv(sys.argv[0], service.experimental))
        except OSError as e:
            log.error("could not restart TuxGear: %s", e)
            return 1
    return rc
