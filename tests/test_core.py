import errno
from concurrent.futures import Future
from unittest import mock
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tuxgear import core
from tuxgear.core import scan
from tuxgear.drivers import DRIVERS, Driver, NoBattery
from tuxgear.headsetcontrol import HcHeadset
from tuxgear.model import Battery, Tier

RECEIVER = "usb1/1-1/1-1:1.2/0003:046D:C54D.0009"
MOUSE = RECEIVER + "/0003:046D:40BD.000B"
A50X = "usb1/1-2/1-2:1.3/0003:046D:0B0B.0005"


def add_hidraw(root: Path, n: int, hid_rel: str, vid: int, pid: int, name: str,
               report_ids=(), usage_page: int | None = None, driver: str = "") -> None:
    hid = root / "devices" / hid_rel
    hid.mkdir(parents=True, exist_ok=True)
    drv = f"DRIVER={driver}\n" if driver else ""
    (hid / "uevent").write_text(f"{drv}HID_ID=0003:{vid:08X}:{pid:08X}\nHID_NAME={name}\n")
    desc = bytes([0x06]) + usage_page.to_bytes(2, "little") if usage_page else b""
    desc += b"".join(bytes([0x85, r]) for r in report_ids)
    (hid / "report_descriptor").write_bytes(desc)
    node = root / "class/hidraw" / f"hidraw{n}"
    node.mkdir(parents=True)
    (node / "device").symlink_to(hid)


def add_kernel(root: Path, hid_rel: str, model: str | None, capacity="80", status="Discharging",
               **extra) -> None:
    """Fake power_supply entry; a value of None leaves that attribute file out."""
    hid = root / "devices" / hid_rel
    hid.mkdir(parents=True, exist_ok=True)
    entry = root / "class/power_supply/hidpp_battery_0"
    entry.mkdir(parents=True)
    for attr, value in dict(model_name=model, capacity=capacity, status=status, **extra).items():
        if value is not None:
            (entry / attr).write_text(value + "\n")
    (entry / "device").symlink_to(hid)


def add_receiver_and_mouse(root: Path) -> None:
    add_hidraw(root, 1, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11))
    add_hidraw(root, 2, MOUSE, 0x046D, 0x40BD, "PRO X2 SUPERSTRIKE", (0x10, 0x11))


def add_a50x(root: Path, n: int = 0) -> None:
    add_hidraw(root, n, A50X, 0x046D, 0x0B0B, "Logitech A50 X", (2,), 0xFF32)


def recorder(reply=None, calls=None):
    def transport(node, request, match, timeout=1.0):
        if calls is not None:
            calls.append((node, timeout))
        return reply
    return transport


def raising(exc):
    def transport(node, request, match, timeout=1.0):
        raise exc
    return transport


def fake_driver(id_, pid, read, experimental=False):
    return Driver(id=id_, tier=Tier.REPORTED, experimental=experimental, usb_ids=((0x046D, pid),),
                  matches=lambda info: info.pid == pid, read=read)


class StubHc:
    def __init__(self, headsets):
        self.headsets = headsets

    def scan(self, infos):
        return self.headsets

    def owns(self, info):
        return any((info.vid, info.pid) == (h.vid, h.pid) for h in self.headsets)


class JustAddedTest(unittest.TestCase):
    def test_a_node_changed_just_now_is_new_an_old_or_missing_one_is_not(self):
        with tempfile.NamedTemporaryFile() as f:
            self.assertTrue(core._just_added(f.name))
            with mock.patch("tuxgear.core.time.time", return_value=time.time() + core.FRESH):
                self.assertFalse(core._just_added(f.name))
        self.assertFalse(core._just_added("/nonexistent/tuxgear-test-hidraw"))


class CoreScanTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.retry_delay(0)
        self.just_added(True)  # the test nodes under /dev are not real; each test says how old they are

    def tearDown(self):
        self._tmp.cleanup()

    def scan(self, **kw):
        return scan(sysfs=self.root, **kw)

    def retry_delay(self, seconds):
        patcher = mock.patch("tuxgear.core.RETRY_DELAY", seconds)
        patcher.start()
        self.addCleanup(patcher.stop)

    def just_added(self, value):
        patcher = mock.patch("tuxgear.core._just_added", lambda node: value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_kernel_wins_over_hidpp(self):
        add_receiver_and_mouse(self.root)
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "80")
        calls = []
        (r,) = self.scan(transport=recorder(calls=calls))
        self.assertEqual(calls, [])
        self.assertEqual((r.name, r.source, r.status, r.tier), ("PRO X2 SUPERSTRIKE", "kernel", "ok",
                                                                Tier.DOCUMENTED))
        self.assertEqual((r.vid, r.pid), (0x046D, 0x40BD))
        self.assertEqual(r.battery, Battery(80, False))

    def test_kernel_reading_carries_unit_id(self):
        add_receiver_and_mouse(self.root)
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "80", serial_number="1a-2b-3c-4d")
        (r,) = self.scan(transport=recorder())
        self.assertEqual(r.unit_id, "1A2B3C4D")

    def test_same_unit_id_gives_one_reading_kernel_first(self):
        # the mouse charges by cable: the kernel battery sits under the receiver, the cable node is separate
        add_hidraw(self.root, 1, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11))
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "80", serial_number="1a-2b-3c-4d")
        add_hidraw(self.root, 2, "usb1/1-3/1-3:1.2/0003:046D:C094.0011", 0x046D, 0xC094,
                   "PRO X2 SUPERSTRIKE", (0x10, 0x11))
        drv = Driver(id="hidpp", tier=Tier.DOCUMENTED, experimental=False, usb_ids=(),
                     matches=lambda info: info.pid == 0xC094, read=lambda info, t: Battery(70, True),
                     unit=lambda info, t: "1A2B3C4D")
        (r,) = self.scan(transport=recorder(), drivers=(drv,))
        self.assertEqual((r.source, r.battery), ("kernel", Battery(80, False)))

    def test_same_unit_id_prefers_the_readable_reading(self):
        # receiver offline (no answer) while the cable node still reads the same mouse
        add_hidraw(self.root, 1, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11))
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "999", serial_number="1a-2b-3c-4d")
        add_hidraw(self.root, 2, "usb1/1-3/1-3:1.2/0003:046D:C094.0011", 0x046D, 0xC094,
                   "PRO X2 SUPERSTRIKE", (0x10, 0x11))
        drv = Driver(id="hidpp", tier=Tier.DOCUMENTED, experimental=False, usb_ids=(),
                     matches=lambda info: info.pid == 0xC094, read=lambda info, t: Battery(70, True),
                     unit=lambda info, t: "1A2B3C4D")
        (r,) = self.scan(transport=recorder(), drivers=(drv,))
        self.assertEqual((r.status, r.battery), ("ok", Battery(70, True)))

    def test_driver_reading_carries_unit_id_and_failing_unit_is_none(self):
        add_a50x(self.root)
        for unit, want in ((lambda i, t: "11223344", "11223344"), (self.boom, None)):
            drv = Driver(id="x", tier=Tier.REPORTED, experimental=False, usb_ids=(),
                         matches=lambda info: True, read=lambda i, t: Battery(50, False), unit=unit)
            (r,) = self.scan(transport=recorder(), drivers=(drv,))
            self.assertEqual((r.status, r.unit_id), ("ok", want))

    @staticmethod
    def boom(info, transport):
        raise OSError("gone")

    def test_receiver_covered_when_kernel_battery_is_child(self):
        # only the receiver has a hidraw node; the kernel battery sits in a child HID device
        add_hidraw(self.root, 1, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11))
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "55", "Charging")
        calls = []
        (r,) = self.scan(transport=recorder(calls=calls))
        self.assertEqual(calls, [])
        self.assertEqual((r.source, r.vid, r.pid), ("kernel", 0x046D, 0))
        self.assertEqual(r.battery, Battery(55, True))

    def test_sibling_path_prefix_is_not_covered(self):
        add_hidraw(self.root, 1, "usb1/1-1/0003:046D:C54D.0009", 0x046D, 0x1234, "Other", (0x11,))
        add_kernel(self.root, "usb1/1-1/0003:046D:C54D.00091", "Mouse")
        r = {x.source: x for x in self.scan(transport=recorder(), drivers=(
            fake_driver("fake", 0x1234, lambda info, t: Battery(10, False)),))}
        self.assertEqual(r["fake"].status, "ok")

    def test_kernel_percent_out_of_range_is_no_response(self):
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "150")
        (r,) = self.scan(transport=recorder())
        self.assertEqual((r.source, r.status, r.battery), ("kernel", "no_response", None))

    def test_kernel_offline_is_no_response_and_still_covers(self):
        add_receiver_and_mouse(self.root)
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", "73", "Unknown", online="0")
        calls = []
        (r,) = self.scan(transport=recorder(calls=calls))
        self.assertEqual(calls, [])
        self.assertEqual((r.source, r.status, r.battery), ("kernel", "no_response", None))

    def test_kernel_level_only_is_approximate(self):
        add_receiver_and_mouse(self.root)
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", None, capacity_level="Normal")
        (r,) = self.scan(transport=recorder())
        self.assertEqual((r.status, r.battery), ("ok", Battery(50, False, approximate=True)))

    def test_kernel_unreadable_entry_still_covers(self):
        add_receiver_and_mouse(self.root)
        add_kernel(self.root, MOUSE, "PRO X2 SUPERSTRIKE", None)
        calls = []
        (r,) = self.scan(transport=recorder(calls=calls))
        self.assertEqual(calls, [])
        self.assertEqual((r.source, r.status), ("kernel", "no_response"))

    def test_kernel_missing_model_and_status(self):
        add_receiver_and_mouse(self.root)
        add_kernel(self.root, MOUSE, None, "64", None)
        (r,) = self.scan(transport=recorder())
        self.assertEqual((r.name, r.battery), ("PRO X2 SUPERSTRIKE", Battery(64, None)))

    def test_kernel_missing_model_without_hidraw_node(self):
        add_kernel(self.root, MOUSE, None, "64")
        (r,) = self.scan(transport=recorder())
        self.assertEqual(r.name, "Logitech device")

    def test_receiver_with_child_node_read_once_via_child(self):
        add_receiver_and_mouse(self.root)  # no kernel battery
        calls = []
        (r,) = self.scan(transport=recorder(calls=calls))
        self.assertEqual((r.name, r.source, r.pid), ("PRO X2 SUPERSTRIKE", "hidpp", 0x40BD))
        self.assertEqual({node for node, _ in calls}, {"/dev/hidraw2"})

    def test_no_battery_device_is_dropped(self):
        add_hidraw(self.root, 0, "usb1/1-3/0003:046D:0001.0001", 0x046D, 0x0001, "Wired")

        def read(info, transport):
            raise NoBattery

        self.assertEqual(self.scan(transport=recorder(), drivers=(fake_driver("f", 0x0001, read),)), [])

    def test_no_permission_outside_udev_scope_is_dropped(self):
        add_hidraw(self.root, 0, "usb1/1-3/0003:1B1C:C08B.0001", 0x1B1C, 0xC08B, "Other mouse", (0x11,))
        self.assertEqual(self.scan(transport=raising(PermissionError(errno.EACCES, "denied"))), [])

    def test_no_permission_on_other_vendor_stays_hidden(self):
        add_hidraw(self.root, 0, "usb1/1-3/0003:1B1C:0001.0001", 0x1B1C, 0x0001, "Other", (0x11,))
        self.assertEqual(self.scan(transport=raising(PermissionError(errno.EACCES, "denied"))), [])

    def test_no_permission_on_unlisted_logitech_usb_node_is_shown(self):
        add_hidraw(self.root, 0, "usb1/1-3/0003:046D:C08B.0001", 0x046D, 0xC08B, "Wired mouse", (0x11,))
        r = self.scan(transport=raising(PermissionError(errno.EACCES, "denied")))
        self.assertEqual([x.status for x in r], ["no_permission"])

    def test_no_permission_on_bluetooth_logitech_node_is_shown(self):
        add_hidraw(self.root, 0, "virtual/misc/uhid/0005:046D:B023.0001", 0x046D, 0xB023, "BT mouse", (0x11,))
        r = self.scan(transport=raising(PermissionError(errno.EACCES, "denied")))
        self.assertEqual([x.status for x in r], ["no_permission"])

    def test_no_permission_inside_udev_scope_is_shown(self):
        add_receiver_and_mouse(self.root)  # child of a listed receiver
        (r,) = self.scan(transport=raising(PermissionError(errno.EACCES, "denied")))
        self.assertEqual((r.name, r.source, r.status), ("PRO X2 SUPERSTRIKE", "hidpp", "no_permission"))

    def test_no_permission_is_tried_once_more_after_a_pause(self):
        # udev grants access a moment after the node appears: a device being plugged in must not flash "no permission"
        self.retry_delay(0.2)
        add_a50x(self.root)
        reply = bytes.fromhex("020c0600060c5e5f00") + bytes(55)
        calls = []

        def transport(node, request, match, timeout=1.0):
            calls.append(time.monotonic())
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, "denied")
            return reply

        (r,) = self.scan(transport=transport)
        self.assertEqual((r.status, r.battery), ("ok", Battery(94, False)))
        self.assertEqual(len(calls), 2)
        self.assertGreaterEqual(calls[1] - calls[0], 0.2)

    def test_no_permission_twice_is_shown_without_a_third_try(self):
        add_a50x(self.root)
        calls = []

        def transport(node, request, match, timeout=1.0):
            calls.append(node)
            raise PermissionError(errno.EACCES, "denied")

        (r,) = self.scan(transport=transport)
        self.assertEqual(r.status, "no_permission")
        self.assertEqual(len(calls), 2)

    def test_no_retry_for_a_node_that_was_not_just_added(self):
        # without the udev rule every node says "no permission": an old node gets no second try, so scans stay fast
        self.retry_delay(5)
        self.just_added(False)
        add_a50x(self.root)
        calls = []

        def transport(node, request, match, timeout=1.0):
            calls.append(node)
            raise PermissionError(errno.EACCES, "denied")

        start = time.monotonic()
        (r,) = self.scan(transport=transport)
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual((r.status, len(calls)), ("no_permission", 1))

    def test_no_retry_for_other_devices_or_outside_udev_scope(self):
        self.retry_delay(5)  # a retry would show as a long scan
        add_hidraw(self.root, 0, "usb1/1-3/0003:1B1C:C08B.0001", 0x1B1C, 0xC08B, "Other mouse", (0x11,))
        add_a50x(self.root, 1)
        reply = bytes.fromhex("020c0600060c5e5f00") + bytes(55)

        def transport(node, request, match, timeout=1.0):
            if node.endswith("hidraw0"):
                raise PermissionError(errno.EACCES, "denied")
            return reply

        start = time.monotonic()
        (r,) = self.scan(transport=transport)
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual((r.source, r.status), ("astro_a50x", "ok"))

    def test_permission_error_status(self):
        add_a50x(self.root)
        (r,) = self.scan(transport=raising(PermissionError(errno.EACCES, "denied")))
        self.assertEqual((r.source, r.status, r.battery), ("astro_a50x", "no_permission", None))

    def test_device_removed_mid_read_is_no_response(self):
        add_a50x(self.root)
        (r,) = self.scan(transport=raising(OSError(errno.ENODEV, "gone")))
        self.assertEqual((r.status, r.battery), ("no_response", None))

    def test_a50x_no_reply_is_no_response_not_zero(self):
        add_a50x(self.root)
        (r,) = self.scan(transport=recorder(None))
        self.assertEqual((r.name, r.source, r.tier), ("Logitech A50 X", "astro_a50x", Tier.VERIFIED))
        self.assertEqual((r.status, r.battery), ("no_response", None))

    def test_a50x_reply_ok(self):
        add_a50x(self.root)
        reply = bytes.fromhex("020c0600060c5e5f00") + bytes(55)
        (r,) = self.scan(transport=recorder(reply))
        self.assertEqual((r.status, r.battery, r.vid, r.pid), ("ok", Battery(94, False), 0x046D, 0x0B0B))

    def test_cancelled_future_is_no_response(self):
        add_a50x(self.root)
        class CancellingPool:
            def __init__(self, *a, **k): pass
            def submit(self, fn, *a):
                fut = Future()
                fut.cancel()
                return fut
            def shutdown(self, **k): pass
        with mock.patch("tuxgear.core.ThreadPoolExecutor", CancellingPool):
            (r,) = self.scan(transport=recorder(None))
        self.assertEqual((r.status, r.battery), ("no_response", None))

    def test_hanging_device_times_out_others_ok(self):
        release = threading.Event()
        self.addCleanup(release.set)
        add_hidraw(self.root, 0, "usb1/1-3/0003:046D:0001.0001", 0x046D, 0x0001, "Hang")
        add_hidraw(self.root, 1, "usb1/1-4/0003:046D:0002.0002", 0x046D, 0x0002, "Fine")
        drivers = (fake_driver("hang", 0x0001, lambda info, t: release.wait(5) and None),
                   fake_driver("fine", 0x0002, lambda info, t: Battery(42, False)))
        start = time.monotonic()
        result = self.scan(transport=recorder(), drivers=drivers, timeout=0.2)
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual([(r.name, r.status) for r in result], [("Fine", "ok"), ("Hang", "no_response")])

    def test_transport_capped_and_stopped_at_deadline(self):
        add_hidraw(self.root, 0, "usb1/1-3/0003:046D:0001.0001", 0x046D, 0x0001, "Slow")
        calls, results = [], []

        def read(info, transport):
            results.append(transport(info.node, b"", bool, timeout=5.0))
            time.sleep(0.35)
            results.append(transport(info.node, b"", bool))  # past the deadline
            return None

        transport = recorder(reply=b"x", calls=calls)
        (r,) = self.scan(transport=transport, drivers=(fake_driver("slow", 0x0001, read),), timeout=0.3)
        time.sleep(0.2)  # let the worker make its second call
        self.assertEqual(len(calls), 1)
        self.assertLessEqual(calls[0][1], 0.25)
        self.assertEqual(results, [b"x", None])
        self.assertEqual(r.status, "no_response")

    def test_experimental_driver_disabled_by_default(self):
        add_hidraw(self.root, 0, "usb1/1-3/0003:046D:0001.0001", 0x046D, 0x0001, "Exp")
        drivers = (fake_driver("exp", 0x0001, lambda info, t: Battery(70, None), experimental=True),)
        (r,) = self.scan(transport=recorder(), drivers=drivers)
        self.assertEqual((r.source, r.status, r.battery), ("exp", "disabled", None))
        (r,) = self.scan(transport=recorder(), drivers=drivers, experimental=True)
        self.assertEqual((r.status, r.battery), ("ok", Battery(70, None)))

    def test_one_reading_per_device(self):
        add_a50x(self.root, 0)
        add_a50x(self.root, 1)  # second node of the same HID device
        calls = []
        result = self.scan(transport=recorder(None, calls), drivers=DRIVERS)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(calls), 1)

    def test_sorted_by_name_and_hidpp_uses_hidraw_name(self):
        add_a50x(self.root, 0)
        add_hidraw(self.root, 1, "usb1/1-5/0003:046D:C548.0003", 0x046D, 0xC548, "Bolt Receiver", (0x11,))
        add_kernel(self.root, MOUSE, "Zeta Mouse")
        names = [(r.name, r.source) for r in self.scan(transport=recorder())]
        self.assertEqual(names, [("Bolt Receiver", "hidpp"), ("Logitech A50 X", "astro_a50x"),
                                 ("Zeta Mouse", "kernel")])

    def test_headsetcontrol_headset_becomes_reading_and_its_nodes_are_skipped(self):
        add_hidraw(self.root, 5, "usb1/1-4/0003:046D:0A66.0007", 0x046D, 0x0A66, "Logitech G533", (0x11,))
        calls = []
        (r,) = self.scan(transport=recorder(None, calls), hc=StubHc([HcHeadset(
            "Logitech G533", 0x046D, 0x0A66, frozenset(), "ok", Battery(64, False))]))
        self.assertEqual((r.name, r.source, r.status, r.battery, r.tier),
                         ("Logitech G533", "headsetcontrol", "ok", Battery(64, False), Tier.DOCUMENTED))
        self.assertEqual(calls, [])  # no HID++ fallback on the headset's own node

    def test_kernel_reading_wins_over_headsetcontrol_for_same_usb_id(self):
        hid_rel = "usb1/1-4/0003:046D:0A66.0007"
        add_hidraw(self.root, 5, hid_rel, 0x046D, 0x0A66, "Logitech G533", (0x11,))
        add_kernel(self.root, hid_rel, "G533 kernel")
        (r,) = self.scan(transport=recorder(None), hc=StubHc([HcHeadset(
            "Logitech G533", 0x046D, 0x0A66, frozenset(), "ok", Battery(64, False))]))
        self.assertEqual(r.source, "kernel")

    def test_no_devices(self):
        self.assertEqual(self.scan(), [])


if __name__ == "__main__":
    unittest.main()
