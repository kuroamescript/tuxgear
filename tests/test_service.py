import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import QThreadPool
    from PyQt6.QtWidgets import QApplication
    from tuxgear import service
except ImportError:
    service = None

from tuxgear.model import Battery, Reading, Tier


def reading(percent=50):
    return Reading("Mouse", 0x046D, 0xC52B, Tier.VERIFIED, "kernel", "ok", Battery(percent, False))


class SingleFlightTest(unittest.TestCase):
    @unittest.skipIf(service is None, "PyQt6 not installed")
    def test_single_flight(self):
        f = service.SingleFlight()
        self.assertTrue(f.request())
        self.assertFalse(f.request())  # skipped, queued
        self.assertTrue(f.finish())  # queued request should run
        self.assertTrue(f.request())
        self.assertFalse(f.finish())
        self.assertFalse(f.is_running)


@unittest.skipIf(service is None, "PyQt6 not installed")
class ScanServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def settle(self, svc):
        deadline = time.time() + 3
        while time.time() < deadline:
            QThreadPool.globalInstance().waitForDone(50)
            self.app.processEvents()
            if not svc.flight.is_running:
                return
        self.fail("scan did not finish")

    def test_scanned_signal_delivers_readings_on_gui_thread(self):
        threads, got = [], []
        svc = service.ScanService(scan=lambda experimental: threads.append(threading.current_thread()) or [reading(33)])
        svc.scanned.connect(lambda rs: got.append((rs, threading.current_thread())))
        svc.refresh()
        self.settle(svc)
        self.assertEqual(got[0][0][0].battery.percent, 33)
        self.assertEqual(got[0][1], threading.main_thread())
        self.assertNotEqual(threads[0], threading.main_thread())
        self.assertEqual(svc.last, got[0][0])

    def test_failing_scan_emits_failed_and_releases_flight(self):
        outcome = [[reading(60)]]

        def scan(experimental):
            r = outcome[0]
            if r is None:
                raise RuntimeError("boom")
            return r

        svc = service.ScanService(scan=scan)
        failed, scanned = [], []
        svc.failed.connect(failed.append)
        svc.refresh()
        self.settle(svc)
        previous = svc.last
        svc.scanned.connect(scanned.append)
        outcome[0] = None
        svc.refresh()
        self.settle(svc)
        self.assertEqual(len(failed), 1)
        self.assertIn("boom", failed[0])
        self.assertEqual(scanned, [])  # an error is never an empty result
        self.assertFalse(svc.flight.is_running)
        self.assertIs(svc.last, previous)
        svc.refresh()
        self.settle(svc)
        self.assertEqual(len(failed), 2)

    def test_refresh_during_scan_is_queued_once(self):
        gate, calls = threading.Event(), []

        def scan(experimental):
            calls.append(1)
            gate.wait(3)
            return []

        svc = service.ScanService(scan=scan)
        svc.refresh()
        svc.refresh()
        svc.refresh()
        self.assertTrue(svc.flight.pending)
        gate.set()
        self.settle(svc)
        QThreadPool.globalInstance().waitForDone(1000)
        self.app.processEvents()
        self.settle(svc)
        self.assertEqual(len(calls), 2)

    def test_polling_skips_tick_while_running(self):
        calls = []
        svc = service.ScanService(scan=lambda experimental: calls.append(1) or [])
        svc.flight.is_running = True
        svc.start_polling(10)
        deadline = time.time() + 0.15
        while time.time() < deadline:
            self.app.processEvents()
        svc._timer.stop()
        self.assertEqual(calls, [])
        self.assertFalse(svc.flight.pending)

    def test_start_polling_twice_connects_timer_once(self):
        svc = service.ScanService(scan=lambda experimental: [])
        svc.start_polling(60_000)
        svc.start_polling(60_000)
        svc._timer.stop()
        self.assertEqual(svc._timer.receivers(svc._timer.timeout), 1)

    def test_exception_without_message_still_gives_a_reason(self):
        def scan(experimental):
            raise OSError()

        svc = service.ScanService(scan=scan)
        failed = []
        svc.failed.connect(failed.append)
        svc.refresh()
        self.settle(svc)
        self.assertEqual(failed, ["OSError"])

    def test_set_experimental_triggers_refresh_with_new_value(self):
        seen = []
        svc = service.ScanService(scan=lambda experimental: seen.append(experimental) or [])
        svc.set_experimental(True)
        self.settle(svc)
        self.assertEqual(seen, [True])
        self.assertTrue(svc.experimental)
