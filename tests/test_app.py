import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import QDir, QLockFile
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket
    from PyQt6.QtWidgets import QApplication, QSystemTrayIcon
    from tuxgear import app, i18n, headset_service, mouse_service, profiles, service, tray, window
except ImportError:
    app = None


def _forbidden(*args, **kwargs):
    raise AssertionError("a second start must not create Qt objects")


@unittest.skipIf(app is None, "PyQt6 not installed")
class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def setUp(self):
        self._lang = os.environ.get("LC_ALL")
        os.environ["LC_ALL"] = "en_US.UTF-8"
        self.addCleanup(i18n.set_language, None)  # run_app sets the language override
        before = os.environ.get("LANGUAGE")  # and the LANGUAGE variable
        self.addCleanup(lambda: os.environ.pop("LANGUAGE", None) if before is None
                        else os.environ.__setitem__("LANGUAGE", before))
        self.name = f"tuxgear-test-{os.getpid()}-{id(self)}"
        self.addCleanup(QLocalServer.removeServer, self.name)
        self.lock_path = os.path.join(QDir.tempPath(), self.name + ".lock")
        self.addCleanup(lambda: os.path.exists(self.lock_path) and os.remove(self.lock_path))

    def tearDown(self):
        if self._lang is None:
            os.environ.pop("LC_ALL", None)
        else:
            os.environ["LC_ALL"] = self._lang

    def wait_until(self, cond, timeout=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.qapp.processEvents()
            if cond():
                return
            time.sleep(0.01)
        self.fail("condition not reached")

    def parts(self):
        svc = service.ScanService(scan=lambda experimental: [])
        store = profiles.ProfileStore(Path(tempfile.mkdtemp()) / "profiles.json")
        w = window.MainWindow(svc, mouse_service.MouseService(store, experimental=lambda: False),
                              headset_service.HeadsetService(store, find=lambda: []))
        t = tray.Tray(svc)
        server = app.InstanceServer(self.name)
        app.wire(w, t, server)
        self.addCleanup(w.deleteLater)
        return w, t, server

    def action(self, t, text):
        return next(a for a in t.menu.actions() if a.text() == text)

    def test_qt_translator_installed_for_german(self):
        os.environ["LC_ALL"] = "de_DE.UTF-8"
        fake = mock.Mock()
        fake.load.return_value = True
        with mock.patch.object(app, "QTranslator", return_value=fake), \
                mock.patch.object(self.qapp, "installTranslator") as install:
            self.assertIs(app.install_qt_translator(self.qapp), fake)
        fake.load.assert_called_once()
        self.assertEqual(fake.load.call_args.args[0], "qtbase_de")
        install.assert_called_once_with(fake)

    def test_qt_translator_skipped_for_english_and_on_failed_load(self):
        fake = mock.Mock()
        with mock.patch.object(app, "QTranslator", return_value=fake), \
                mock.patch.object(self.qapp, "installTranslator") as install:
            self.assertIsNone(app.install_qt_translator(self.qapp))
            os.environ["LC_ALL"] = "de_DE.UTF-8"
            fake.load.return_value = False
            self.assertIsNone(app.install_qt_translator(self.qapp))
        install.assert_not_called()

    def test_instance_name_uses_runtime_dir_when_available(self):
        own = f"tuxgear-{os.getuid()}"
        with tempfile.TemporaryDirectory() as runtime:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": runtime}):
                self.assertEqual(app.instance_name(), os.path.join(runtime, own))
                self.assertTrue(os.path.isabs(app.instance_name()))
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": os.path.join(runtime, "missing")}):
                self.assertEqual(app.instance_name(), own)
        env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(app.instance_name(), own)

    def test_listen_happens_before_window_and_tray_are_built(self):
        calls = []

        def fake(label, **attrs):
            def make(*args, **kwargs):
                calls.append(label)
                return mock.MagicMock(**attrs)
            return make

        server = mock.MagicMock()
        server.listen.side_effect = lambda: calls.append("listen") or True
        with mock.patch.object(app, "instance_name", return_value=self.name), \
                mock.patch.object(app, "signal_running_instance", return_value=False), \
                mock.patch.object(app, "QApplication", fake("QApplication")), \
                mock.patch.object(app, "InstanceServer", lambda name: calls.append("InstanceServer") or server), \
                mock.patch.object(app, "ScanService", fake("ScanService")), \
                mock.patch.object(app, "MainWindow", fake("MainWindow")), \
                mock.patch.object(app, "Tray", fake("Tray")):
            app.run_app()
        self.assertLess(calls.index("listen"), calls.index("ScanService"))
        self.assertLess(calls.index("listen"), calls.index("MainWindow"))
        self.assertLess(calls.index("listen"), calls.index("Tray"))
        self.assertLess(calls.index("QApplication"), calls.index("InstanceServer"))

    def test_restart_argv_keeps_experimental(self):
        self.assertEqual(app.restart_argv("/x/bin/tuxgear", True),
                         [sys.executable, "/x/bin/tuxgear", "app", "--experimental"])
        self.assertEqual(app.restart_argv("/x/bin/tuxgear", False), [sys.executable, "/x/bin/tuxgear", "app"])

    def test_saved_language_set_before_qt_translator(self):
        calls = []
        server = mock.MagicMock()
        store = mock.MagicMock(language="en")
        store.load.side_effect = lambda: calls.append("load")
        with mock.patch.object(app, "instance_name", return_value=self.name), \
                mock.patch.object(app, "signal_running_instance", return_value=False), \
                mock.patch.object(app, "QApplication",
                                  lambda argv: calls.append(("qt", os.environ.get("LANGUAGE"))) or mock.MagicMock()), \
                mock.patch.object(app, "InstanceServer", lambda name: server), \
                mock.patch.object(app, "ProfileStore", lambda: store), \
                mock.patch.object(app, "ScanService", mock.MagicMock()), \
                mock.patch.object(app, "MainWindow", mock.MagicMock()), \
                mock.patch.object(app, "Tray", mock.MagicMock()), \
                mock.patch.object(app, "install_qt_translator", lambda a: calls.append("translator")), \
                mock.patch.object(app.i18n, "set_language", lambda c: calls.append(("set", c))), \
                mock.patch.object(app.os, "execv") as execv:
            app.run_app()
        # set_language is mocked here, so the language is the system one from setUp (en_US)
        self.assertEqual(calls[:4], ["load", ("set", "en"), ("qt", "en"), "translator"])
        execv.assert_not_called()

    def test_second_start_after_lock_resignals_instead_of_removing_live_socket(self):
        # Start A holds the lock and has just begun listening; start B checked before A listened.
        other = QLockFile(self.lock_path)
        self.assertTrue(other.tryLock(0))
        live = app.InstanceServer(self.name)
        self.assertTrue(live.listen())
        hits = []
        live.activated.connect(lambda: hits.append(1))
        releaser = threading.Timer(0.3, other.unlock)
        self.addCleanup(releaser.cancel)
        real_signal, checks = app.signal_running_instance, []

        def signal(name, *args):
            checks.append(name)
            return False if len(checks) == 1 else real_signal(name, *args)  # B's lock-free check came too early

        releaser.start()
        with mock.patch.object(app, "instance_name", return_value=self.name), \
                mock.patch.object(app, "signal_running_instance", side_effect=signal), \
                mock.patch.object(app, "QApplication"), \
                mock.patch.object(app, "ScanService", _forbidden), \
                mock.patch.object(app, "MainWindow", _forbidden), \
                mock.patch.object(app, "Tray", _forbidden), \
                mock.patch.object(QLocalServer, "removeServer") as remove:
            self.assertEqual(app.run_app(), 0)
        remove.assert_not_called()
        self.wait_until(lambda: hits)  # A, still alive and reachable, was asked to show its window
        self.assertTrue(os.path.exists(live._server.fullServerName()))

    def test_lock_timeout_continues_with_warning(self):
        other = QLockFile(self.lock_path)
        self.assertTrue(other.tryLock(0))
        self.addCleanup(other.unlock)
        with mock.patch.object(app, "LOCK_TIMEOUT_MS", 50), self.assertLogs(app.log, "WARNING") as logs:
            server = app.claim_instance(self.name)
        self.assertIsNotNone(server)
        self.assertIn("lock", logs.output[0])
        self.assertTrue(app.signal_running_instance(self.name, 200))  # it listens anyway
        self.assertTrue(os.path.exists(self.lock_path))  # the other holder's lock is left alone

    def test_claim_releases_lock_after_listen(self):
        server = app.claim_instance(self.name)
        self.assertIsNotNone(server)
        self.assertFalse(os.path.exists(self.lock_path))

    def test_signal_running_instance_false_when_nobody_listens(self):
        self.assertFalse(app.signal_running_instance(self.name, 100))

    def test_activation_message_emits_activated(self):
        server = app.InstanceServer(self.name)
        self.assertTrue(server.listen())
        hits = []
        server.activated.connect(lambda: hits.append(1))
        sock = QLocalSocket()
        sock.connectToServer(self.name)
        self.assertTrue(sock.waitForConnected(500))
        sock.write(b"show")
        sock.flush()
        self.wait_until(lambda: hits)
        self.assertEqual(hits, [1])

    def test_second_start_signals_first_and_creates_nothing(self):
        first = app.InstanceServer(self.name)
        self.assertTrue(first.listen())
        hits = []
        first.activated.connect(lambda: hits.append(1))
        with mock.patch.object(app, "instance_name", return_value=self.name), \
                mock.patch.object(app, "QApplication", _forbidden), \
                mock.patch.object(app, "MainWindow", _forbidden), \
                mock.patch.object(app, "Tray", _forbidden), \
                mock.patch.object(app, "ScanService", _forbidden):
            self.assertEqual(app.run_app(), 0)
        self.wait_until(lambda: hits)  # the first instance received b"show"

    def test_stale_socket_does_not_block_listen(self):
        path = os.path.join(QDir.tempPath(), self.name)
        stale = socket.socket(socket.AF_UNIX)
        stale.bind(path)  # socket file of a crashed run: exists, nobody listens
        stale.close()
        self.assertTrue(os.path.exists(path))
        self.assertTrue(app.InstanceServer(self.name).listen())

    def test_activated_shows_raises_and_unminimizes_window(self):
        w, _, server = self.parts()
        w.showMinimized()
        server.activated.emit()
        self.assertTrue(w.isVisible())
        self.assertFalse(w.isMinimized())

    def test_tray_open_window_action_shows_window(self):
        w, t, _ = self.parts()
        texts = [a.text() for a in t.menu.actions() if not a.isSeparator()]
        self.assertEqual(texts[1:], ["Open window", "Allow changes on untested devices", "Search again", "Quit"])
        self.assertFalse(w.isVisible())
        self.action(t, "Open window").trigger()
        self.assertTrue(w.isVisible())

    def test_tray_icon_click_shows_window_but_context_click_does_not(self):
        w, t, _ = self.parts()
        t.icon.activated.emit(QSystemTrayIcon.ActivationReason.Context)
        self.assertFalse(w.isVisible())
        t.icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        self.assertTrue(w.isVisible())
        w.hide()
        t.icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
        self.assertTrue(w.isVisible())

    def test_open_window_survives_menu_rebuild(self):
        w, t, _ = self.parts()
        t.apply([])  # the menu is rebuilt on every scan
        self.action(t, "Open window").trigger()
        self.assertTrue(w.isVisible())

    def test_quit_sets_quitting_flag_so_close_is_accepted(self):
        w, t, _ = self.parts()
        w.show()
        with mock.patch.object(app.QApplication, "quit") as quit_:
            self.action(t, "Quit").trigger()
        quit_.assert_called_once_with()
        self.assertTrue(w.quitting)
        self.assertTrue(w.close())  # accepted, not just hidden

    def test_run_app_starts_service_and_shows_window_only_when_asked(self):
        for show_window in (True, False):
            with self.subTest(show_window=show_window), \
                    mock.patch.object(app, "instance_name", return_value=self.name), \
                    mock.patch.object(app, "signal_running_instance", return_value=False), \
                    mock.patch.object(app.QSystemTrayIcon, "isSystemTrayAvailable", return_value=True), \
                    mock.patch.object(app, "QApplication") as qa, \
                    mock.patch.object(app, "ScanService") as svc, \
                    mock.patch.object(app, "MainWindow") as mw, \
                    mock.patch.object(app, "Tray") as tr_, \
                    mock.patch.object(app, "ProfileStore") as store, \
                    mock.patch.object(app, "MouseService") as mice, \
                    mock.patch.object(app, "HeadsetService") as headsets, \
                    mock.patch.object(app, "SoundService") as sound, \
                    mock.patch.object(app, "InstanceServer") as srv:
                qa.return_value.exec.return_value = 7
                store.return_value.language = None
                self.assertEqual(app.run_app(True, show_window=show_window), 7)
                qa.return_value.setQuitOnLastWindowClosed.assert_called_once_with(False)
                svc.assert_called_once_with(True, scan=mock.ANY)
                srv.return_value.listen.assert_called_once_with()
                mw.return_value.show_loading.assert_called_once_with()
                svc.return_value.start_polling.assert_called_once()
                svc.return_value.refresh.assert_called_once_with()
                tr_.return_value.icon.show.assert_called_once_with()
                self.assertEqual(mw.return_value.show.called, show_window)
                store.return_value.load.assert_called_once_with()
                self.assertIs(mice.call_args.args[0], store.return_value)
                headsets.assert_called_once()
                self.assertIs(headsets.call_args.args[0], store.return_value)
                sound.assert_called_once_with(store.return_value)
                mw.assert_called_once_with(svc.return_value, mice.return_value, headsets.return_value,
                                           sound.return_value)
                tr_.assert_called_once_with(svc.return_value, mice.return_value)  # mouse problems reach the tooltip
                svc.return_value.experimental = "on"
                self.assertEqual(mice.call_args.kwargs["experimental"](), "on")  # follows the tray toggle
                (on_scan,), _ = svc.return_value.scanned.connect.call_args
                mice.return_value.discover.assert_not_called()
                headsets.return_value.discover.assert_not_called()
                sound.return_value.refresh.assert_not_called()
                on_scan([])
                mice.return_value.discover.assert_called_once_with()  # every successful scan looks for mice
                headsets.return_value.discover.assert_called_once_with()  # and for A50 X bases
                sound.return_value.refresh.assert_called_once_with()  # and reads the audio state
                mice.return_value.stop.assert_called_once_with()
                headsets.return_value.stop.assert_called_once_with()
                sound.return_value.stop.assert_called_once_with()
                mice.return_value.store_error.emit.assert_not_called()

    def run_app_mocked(self, tray_available=True, load_error=None, rc=3, execv_error=None):
        with mock.patch.object(app, "instance_name", return_value=self.name), \
                mock.patch.object(app, "signal_running_instance", return_value=False), \
                mock.patch.object(app, "QApplication") as qa, \
                mock.patch.object(app, "QThreadPool") as pool, \
                mock.patch.object(app.QSystemTrayIcon, "isSystemTrayAvailable", return_value=tray_available), \
                mock.patch.object(app, "ScanService") as svc, \
                mock.patch.object(app, "MainWindow") as mw, \
                mock.patch.object(app, "Tray") as tray_cls, \
                mock.patch.object(app.os, "execv", side_effect=execv_error) as execv, \
                mock.patch.object(app, "ProfileStore") as store, \
                mock.patch.object(app, "MouseService") as mice, \
                mock.patch.object(app, "HeadsetService") as headsets, \
                mock.patch.object(app, "SoundService") as sound, \
                mock.patch.object(app, "InstanceServer"):
            mw.return_value.quitting = False
            store.return_value.language = None  # a real store holds "de", "en" or None
            if load_error:
                store.return_value.load.side_effect = load_error
            events = []
            mice.return_value.stop.side_effect = lambda: events.append("stop")
            headsets.return_value.stop.side_effect = lambda: events.append("headsets stop")
            sound.return_value.stop.side_effect = lambda: events.append("sound stop")
            qa.return_value.exec.side_effect = lambda: events.append("exec") or rc
            pool.globalInstance.return_value.waitForDone.side_effect = lambda *a: events.append("waitForDone")
            mw.return_value.hide.side_effect = lambda: events.append("hide window")
            tray_cls.return_value.icon.hide.side_effect = lambda: events.append("hide tray")
            execv.side_effect = (lambda *a: events.append("execv") or None) if execv_error is None else execv_error
            svc.return_value.experimental = True
            result = app.run_app()
        self.mice, self.execv = mice, execv
        return result, events, qa, mw

    def test_run_app_applies_the_theme_before_any_window(self):
        seen = []  # (the application it styled, whether the window existed already)
        with mock.patch.object(app.theme, "apply", side_effect=lambda qapp: seen.append((qapp, app.MainWindow.called))):
            _, _, qa, _ = self.run_app_mocked()
        self.assertEqual(seen, [(qa.return_value, False)])

    def test_run_app_waits_for_running_scans_after_the_event_loop(self):
        rc, events, _, _ = self.run_app_mocked()
        self.assertEqual(rc, 3)
        self.assertEqual(events, ["exec", "stop", "headsets stop", "sound stop", "waitForDone"])

    def test_restart_code_restarts_after_cleanup_with_the_live_experimental_flag(self):
        rc, events, _, _ = self.run_app_mocked(rc=app.RESTART_CODE)
        self.assertEqual(events, ["exec", "hide window", "hide tray", "stop", "headsets stop", "sound stop",
                                  "waitForDone", "execv"])
        self.execv.assert_called_once_with(sys.executable, [sys.executable, sys.argv[0], "app", "--experimental"])

    def test_failed_restart_is_logged_and_returns_one(self):
        with self.assertLogs(app.log, "ERROR"):
            rc, _, _, _ = self.run_app_mocked(rc=app.RESTART_CODE, execv_error=OSError("no such file"))
        self.assertEqual(rc, 1)

    def test_other_exit_codes_do_not_restart(self):
        rc, events, _, _ = self.run_app_mocked()
        self.assertNotIn("execv", events)
        self.assertNotIn("hide window", events)

    def test_broken_profile_file_is_reported_and_the_app_still_starts(self):
        rc, events, _, mw = self.run_app_mocked(load_error=profiles.ProfileStoreError("/x/profiles.json: bad JSON"))
        self.assertEqual(rc, 3)
        mw.assert_called_once()
        self.mice.return_value.store_error.emit.assert_called_once_with("/x/profiles.json: bad JSON")

    def test_without_tray_host_closing_the_window_quits(self):
        _, _, qa, mw = self.run_app_mocked(tray_available=False)
        self.assertIs(mw.return_value.quitting, True)
        qa.return_value.setQuitOnLastWindowClosed.assert_called_with(True)
        _, _, qa, mw = self.run_app_mocked(tray_available=True)
        self.assertIs(mw.return_value.quitting, False)
        qa.return_value.setQuitOnLastWindowClosed.assert_called_once_with(False)

    def test_app_identity_for_the_compositor(self):
        _, _, qa, _ = self.run_app_mocked()
        qa.return_value.setDesktopFileName.assert_called_once_with("tuxgear")
        qa.return_value.setWindowIcon.assert_called_once()

    def test_quit_during_running_scan_exits_cleanly(self):
        # Real run_app in a child process: a slow scan is still running when Quit arrives.
        script = (
            "import sys, time\n"
            "from PyQt6.QtCore import QTimer\n"
            "from tuxgear import app, service\n"
            "def slow(experimental):\n"
            "    time.sleep(1.0)\n"
            "    return []\n"
            "real_wire = app.wire\n"
            "def wire(window, tray, server):\n"
            "    real_wire(window, tray, server)\n"
            "    QTimer.singleShot(100, tray.quit_requested.emit)\n"
            "app.wire = wire\n"
            "app.instance_name = lambda: sys.argv[1]\n"
            "app.ScanService = lambda experimental, scan: service.ScanService(experimental, scan=slow)\n"
            "real_mice = app.MouseService\n"  # never looks for real mice
            "app.MouseService = lambda store, experimental, find: real_mice(store, experimental, find=lambda transport: [])\n"
            "real_headsets = app.HeadsetService\n"  # never looks for a real base
            "app.HeadsetService = lambda store, **kw: real_headsets(store, find=lambda: [])\n"
            "real_sound = app.SoundService\n"  # never runs an audio tool
            "app.SoundService = lambda store: real_sound(store, which=lambda tool: None)\n"
            "sys.exit(app.run_app(show_window=False))\n")
        config = tempfile.TemporaryDirectory()  # the profile file of the test, not the user's
        self.addCleanup(config.cleanup)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=os.pathsep.join(sys.path),
                   XDG_CONFIG_HOME=config.name)
        done = subprocess.run([sys.executable, "-c", script, self.name], env=env, capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))
