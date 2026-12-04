import unittest

from tuxgear.model import Battery, Reading, Tier


class ReadingTest(unittest.TestCase):
    def test_reading_to_dict(self):
        r = Reading("A50 X", 0x046D, 0x0B0B, Tier.VERIFIED, "astro_a50x", "ok", Battery(94, False))
        self.assertEqual(r.to_dict(), {
            "name": "A50 X", "vid": "046d", "pid": "0b0b", "tier": "verified",
            "source": "astro_a50x", "status": "ok",
            "battery": {"percent": 94, "charging": False, "approximate": False},
        })

    def test_no_battery_serialises_null(self):
        r = Reading("M", 0x046D, 0xC52B, Tier.REPORTED, "kernel", "no_response", None)
        self.assertIsNone(r.to_dict()["battery"])

    def test_to_dict_has_no_unit_id(self):
        r = Reading("M", 0x46D, 1, Tier.DOCUMENTED, "kernel", "ok", None, "1A2B3C4D")
        self.assertNotIn("unit_id", r.to_dict())
