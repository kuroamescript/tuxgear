import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tuxgear import hidraw

A50X_DESC = bytes.fromhex(
    "06 32 ff 09 74 a1 01 a1 03 85 02 75 08 15 00 26 ff 00 95 3f 09 75 81 02"
    " 75 08 15 00 26 ff 00 95 3f 09 76 91 02 c0 c0"
)


def make_sysfs(root: Path, desc: bytes = A50X_DESC, driver: str = "hid-generic") -> None:
    usb_if = root / "devices/usb1/1-1/1-1:1.3"
    hid = usb_if / "0003:046D:0B0B.0005"
    hid.mkdir(parents=True)
    (usb_if / "bInterfaceNumber").write_text("03\n")
    (hid / "uevent").write_text(
        f"{'DRIVER=' + driver + chr(10) if driver else ''}HID_ID=0003:0000046D:00000B0B\nHID_NAME=Logitech A50 X\n"
    )
    (hid / "report_descriptor").write_bytes(desc)
    cls = root / "class/hidraw"
    cls.mkdir(parents=True)
    (cls / "hidraw4").mkdir()
    (cls / "hidraw4/device").symlink_to(hid)


class DescriptorTest(unittest.TestCase):
    def test_parse_descriptor_a50x(self):
        self.assertEqual(hidraw.parse_descriptor(A50X_DESC), (0xFF32, frozenset({2})))

    def test_parse_descriptor_skips_long_items(self):
        data = bytes([0xFE, 2, 0x10, 0xAA, 0xBB, 0x85, 7])
        self.assertEqual(hidraw.parse_descriptor(data), (None, frozenset({7})))


class ListTest(unittest.TestCase):
    def test_list_hidraw_reads_bound_driver(self):
        with tempfile.TemporaryDirectory() as d:
            make_sysfs(Path(d), driver="logitech-djreceiver")
            self.assertEqual(hidraw.list_hidraw(Path(d))[0].driver, "logitech-djreceiver")

    def test_list_hidraw_driver_empty_without_line(self):
        with tempfile.TemporaryDirectory() as d:
            make_sysfs(Path(d), driver="")
            self.assertEqual(hidraw.list_hidraw(Path(d))[0].driver, "")

    def test_list_hidraw_reads_ids(self):
        with tempfile.TemporaryDirectory() as d:
            make_sysfs(Path(d))
            (info,) = hidraw.list_hidraw(Path(d))
            self.assertEqual(info.node, "/dev/hidraw4")
            self.assertEqual((info.vid, info.pid), (0x046D, 0x0B0B))
            self.assertEqual(info.name, "Logitech A50 X")
            self.assertEqual(info.usage_page, 0xFF32)
            self.assertEqual(info.report_ids, frozenset({2}))
            self.assertEqual(info.interface, 3)
            self.assertEqual(
                info.hid_path,
                os.path.realpath(Path(d) / "devices/usb1/1-1/1-1:1.3/0003:046D:0B0B.0005"),
            )


class TransactTest(unittest.TestCase):
    def _run(self, frames, timeout=1.0):
        mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        for f in frames:
            theirs.send(f)
        self.addCleanup(theirs.close)
        fd = mine.detach()
        with mock.patch("os.open", return_value=fd):
            result = hidraw.transact("/dev/hidrawX", b"\x10req", lambda b: b[0] == 0x11, timeout)
        with self.assertRaises(OSError):
            os.fstat(fd)  # closed by transact
        return result, theirs

    def test_transact_matches_reply(self):
        result, theirs = self._run([b"\x10skip", b"\x11ok"])
        self.assertEqual(result, b"\x11ok")
        self.assertEqual(theirs.recv(64), b"\x10req")

    def test_transact_timeout_returns_none(self):
        result, _ = self._run([b"\x10skip"], timeout=0.05)
        self.assertIsNone(result)

    def test_refused_write_is_no_answer_and_logged(self):
        with mock.patch("os.write", side_effect=BrokenPipeError(32, "Broken pipe")), \
                self.assertLogs("tuxgear.hidraw", "WARNING") as logs:
            result, _ = self._run([b"\x11ok"])
        self.assertIsNone(result)
        self.assertIn("/dev/hidrawX", logs.output[0])

    def test_one_request_per_node_at_a_time_in_this_process(self):
        pairs = [socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET) for _ in range(2)]
        for mine, theirs in pairs:
            theirs.settimeout(2)
            self.addCleanup(theirs.close)
        fds = [mine.detach() for mine, _ in pairs]
        results = {}

        def call(name, timeout=2.0):
            results[name] = hidraw.transact("/dev/hidrawX", b"\x10" + name, lambda f: f == b"\x11" + name, timeout)
        with mock.patch("os.open", side_effect=lambda *a: fds.pop(0)):
            a = threading.Thread(target=call, args=(b"a",))
            a.start()
            self.assertEqual(pairs[0][1].recv(64), b"\x10a")  # A waits for its reply
            call(b"c", timeout=0.05)  # gives up while A holds the node, without sending
            self.assertEqual((results[b"c"], len(fds)), (None, 1))
            b = threading.Thread(target=call, args=(b"b",))
            b.start()
            b.join(0.1)
            self.assertTrue(b.is_alive())  # B does not write before A has its answer
            pairs[0][1].send(b"\x11b")  # a frame B would take: nobody else reads it now
            pairs[0][1].send(b"\x11a")
            a.join(2)
            self.assertEqual(pairs[1][1].recv(64), b"\x10b")
            pairs[1][1].send(b"\x11b")
            b.join(2)
        self.assertEqual(results, {b"a": b"\x11a", b"c": None, b"b": b"\x11b"})


if __name__ == "__main__":
    unittest.main()
