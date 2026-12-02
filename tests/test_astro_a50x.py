import unittest

from tuxgear.drivers import astro_a50x
from tuxgear.hidraw import HidrawInfo
from tuxgear.model import Battery

REPLY = bytes.fromhex("020c0600060c5e5f00") + bytes(55)


def info(**kw):
    d = dict(node="/dev/hidraw3", vid=0x046D, pid=0x0B0B, name="A50 X",
             usage_page=0xFF32, report_ids=frozenset({1, 2}), interface=3, hid_path="")
    d.update(kw)
    return HidrawInfo(**d)


def fake(reply, seen=None):
    def transport(node, request, match, timeout=1.0):
        if seen is not None:
            seen.append((node, request, match))
        return reply
    return transport


class A50XTest(unittest.TestCase):
    def read(self, reply):
        return astro_a50x.DRIVER.read(info(), fake(reply))

    def test_reply_94_percent(self):
        self.assertEqual(self.read(REPLY), Battery(94, False))

    def test_charging_flag(self):
        self.assertEqual(self.read(REPLY[:8] + b"\x01" + REPLY[9:]), Battery(94, True))

    def test_percent_out_of_range_is_none(self):
        self.assertIsNone(self.read(REPLY[:6] + b"\xff" + REPLY[7:]))

    def test_short_frame_is_none(self):
        self.assertIsNone(self.read(REPLY[:8]))

    def test_no_reply_is_none(self):
        self.assertIsNone(self.read(None))

    def test_request_frame_exact(self):
        seen = []
        astro_a50x.DRIVER.read(info(), fake(REPLY, seen))
        node, request, match = seen[0]
        self.assertEqual(node, "/dev/hidraw3")
        self.assertEqual(request, bytes.fromhex("020c0300060c").ljust(64, b"\0"))
        self.assertTrue(match(REPLY))
        self.assertFalse(match(b"\x03" + REPLY[1:]))
        self.assertFalse(match(REPLY[:8]))

    def test_matches_only_a50x(self):
        m = astro_a50x.DRIVER.matches
        self.assertTrue(m(info()))
        self.assertFalse(m(info(pid=0x0B0C)))
        self.assertFalse(m(info(vid=0x1234)))
        self.assertFalse(m(info(usage_page=0xFF00)))
        self.assertFalse(m(info(report_ids=frozenset({1}))))


if __name__ == "__main__":
    unittest.main()
