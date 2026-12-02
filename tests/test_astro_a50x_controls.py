import tempfile
import unittest
from pathlib import Path

from tuxgear.controls import astro_a50x as c
from tests.test_hidraw import make_sysfs

BATTERY_PUSH = bytes.fromhex("020c06000601" "5a00").ljust(64, b"\0")


def ack(cmd):
    return bytes([0x02, 0x0C, 0x03, 0x00, cmd, 0x1C]).ljust(64, b"\0")


def link(*replies):
    sent = []

    def transport(node, request, match, timeout=1.0):
        sent.append(request)
        for r in replies:
            if match(r):
                return r
        return None
    return c.HeadsetLink(c.HeadsetRef("Logitech A50 X", "/dev/hidraw0"), transport), sent


class FrameTest(unittest.TestCase):
    def test_frames_byte_exact(self):
        cases = [
            (c.set_brightness, 0x0F, 0, "020c0400" "0f1c00"),
            (c.set_brightness, 0x0F, 50, "020c0400" "0f1c32"),
            (c.set_brightness, 0x0F, 100, "020c0400" "0f1c64"),
            (c.set_sidetone, 0x09, 0, "020c0600" "091c01ff00"),
            (c.set_sidetone, 0x09, 3, "020c0600" "091c01ff03"),
            (c.set_sidetone, 0x09, 6, "020c0600" "091c01ff06"),
            (c.set_noise_gate, 0x14, 0, "020c0400" "141c00"),
            (c.set_noise_gate, 0x14, 1, "020c0400" "141c01"),
            (c.set_noise_gate, 0x14, 2, "020c0400" "141c02"),
            (c.set_noise_gate, 0x14, 4, "020c0400" "141c04"),
        ]
        for fn, cmd, v, hexs in cases:
            with self.subTest(fn=fn.__name__, v=v):
                lk, sent = link(ack(cmd))
                fn(lk, v)
                self.assertEqual(sent, [bytes.fromhex(hexs).ljust(64, b"\0")])

    def test_levels(self):
        self.assertEqual(c.SIDETONE_LEVELS, (0, 1, 2, 3, 4, 5, 6))
        self.assertEqual(c.BRIGHTNESS_LEVELS, (0, 25, 50, 75, 100))
        self.assertEqual(c.NOISE_GATE_LEVELS, (0, 1, 2, 4))  # Off, Night, Home, Tournament
        self.assertEqual(tuple(c.WRITE_ALLOWED[c.NOISE_GATE]), c.NOISE_GATE_LEVELS)


class SafetyTest(unittest.TestCase):
    def test_refused_before_sending(self):
        # 0x14 3 is undocumented and 5 unknown; the base acknowledges both, so the allow list is the only guard
        for cmd, v in [(0x15, 1), (0x0F, 101), (0x09, 7), (0x09, -1), (0x0F, -1), (0x14, 3), (0x14, 5),
                        (0x14, -1), (0x14, True), (0x0F, 3.0), (0x09, True), (15.0, 50)]:
            with self.subTest(cmd=cmd, v=v):
                lk, sent = link(ack(0x0F))
                with self.assertRaises(c.CommandRefused):
                    lk.send(cmd, v)
                self.assertEqual(sent, [])

    def test_refused_is_not_oserror(self):
        self.assertFalse(issubclass(c.CommandRefused, OSError))

    def test_no_answer(self):
        lk, _ = link()
        with self.assertRaises(c.NoAck):
            c.set_brightness(lk, 50)

    def test_battery_push_is_no_ack(self):
        lk, _ = link(BATTERY_PUSH)
        with self.assertRaises(c.NoAck):
            c.set_sidetone(lk, 3)

    def test_ack_of_other_command_is_no_ack(self):
        lk, _ = link(ack(0x09))
        with self.assertRaises(c.NoAck):
            c.set_brightness(lk, 50)
        lk, _ = link(ack(0x0F))
        with self.assertRaises(c.NoAck):
            c.set_noise_gate(lk, 2)

    def test_ack_accepted_amid_pushes(self):
        # The fake transport applies the matcher, so a push before the ack is skipped like on the real node.
        lk, _ = link(BATTERY_PUSH, ack(0x0F))
        c.set_brightness(lk, 50)

    def test_oserror_propagates(self):
        def boom(*a, **k):
            raise OSError("gone")
        lk = c.HeadsetLink(c.HeadsetRef("x", "/dev/hidraw0"), boom)
        with self.assertRaises(OSError):
            c.set_brightness(lk, 50)


class FindTest(unittest.TestCase):
    def test_find_headsets(self):
        with tempfile.TemporaryDirectory() as d:
            make_sysfs(Path(d))
            self.assertEqual(c.find_headsets(Path(d)),
                             [c.HeadsetRef("Logitech A50 X", "/dev/hidraw4")])

    def test_none_without_device(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(c.find_headsets(Path(d)), [])
