import unittest

from tuxgear.drivers import DRIVERS, NoBattery, hidpp
from tuxgear.drivers.hidpp import build_request as req
from tuxgear.hidraw import HidrawInfo
from tuxgear.model import Battery, Tier


def info(**kw):
    d = dict(node="/dev/hidraw5", vid=0x046D, pid=0xC54D, name="USB Receiver",
             usage_page=0xFF00, report_ids=frozenset({16, 17}), interface=2, hid_path="")
    d.update(kw)
    return HidrawInfo(**d)


def err(dev, fidx, fn, code=0x02):
    return bytes([0x11, dev, 0xFF, fidx, (fn << 4) | 0x0A, code]).ljust(20, b"\0")


def fake(script, seen=None):
    """Scripted transport: request bytes -> reply bytes, filtered through match like the real one."""
    def transport(node, request, match, timeout=1.0):
        if seen is not None:
            seen.append(request)
        reply = script.get(request)
        return reply if reply is not None and match(reply) else None
    return transport


def device(dev, features, extra=None):
    """Script for a HID++ 4.2 device at index dev; features maps feature id -> (index, reply params)."""
    script = {req(dev, 0, 1): req(dev, 0, 1, b"\x04\x02")}
    for fid in (0x1004, 0x1000, 0x1001):
        fidx, _ = features.get(fid, (0, None))
        script[req(dev, 0, 0, fid.to_bytes(2, "big"))] = req(dev, 0, 0, bytes([fidx]))
    fn = {0x1004: 1, 0x1000: 0, 0x1001: 0}
    for fid, (fidx, params) in features.items():
        if params is not None:
            script[req(dev, fidx, fn[fid])] = req(dev, fidx, fn[fid], params)
    script.update(extra or {})
    return script


def read(script):
    return hidpp.DRIVER.read(info(), fake(script))


class HidppTest(unittest.TestCase):
    def test_build_request_layout(self):
        r = req(0xFF, 0x05, 1, b"\x10\x04")
        self.assertEqual(len(r), 20)
        self.assertEqual(r[:6], bytes([0x11, 0xFF, 0x05, 0x1A, 0x10, 0x04]))
        self.assertEqual(r[6:], bytes(14))

    def test_unified_battery_percent(self):
        script = device(0xFF, {0x1004: (5, bytes([80, 0x08, 0]))})
        self.assertEqual(read(script), Battery(80, False))

    def test_unified_battery_level_only(self):
        p = hidpp.parse_battery
        self.assertEqual(p(0x1004, bytes([0, 0x08, 3])), Battery(100, False, approximate=True))
        self.assertEqual(p(0x1004, bytes([0, 0x0C, 1])), Battery(100, True, approximate=True))
        self.assertEqual(p(0x1004, bytes([0, 0x04, 0])), Battery(50, False, approximate=True))
        self.assertEqual(p(0x1004, bytes([0, 0x02, 0])), Battery(20, False, approximate=True))
        self.assertEqual(p(0x1004, bytes([0, 0x01, 0])), Battery(5, False, approximate=True))
        self.assertEqual(p(0x1004, bytes([0, 0x00, 0])), Battery(0, False))  # no level: as reported
        self.assertEqual(p(0x1004, bytes([80, 0x08, 0])), Battery(80, False))  # real SoC wins

    def test_battery_status_charging(self):
        script = device(0xFF, {0x1000: (6, bytes([50, 30, 1]))})
        self.assertEqual(read(script), Battery(50, True))

    def test_voltage_is_approximate(self):
        script = device(0xFF, {0x1001: (7, bytes([0x0F, 0xA0, 0x80]))})  # 4000 mV, charging
        self.assertEqual(read(script), Battery(80, True, approximate=True))
        self.assertEqual(hidpp.parse_battery(0x1001, bytes([0x0C, 0x1C, 0])).percent, 0)  # 3100 mV clamps
        self.assertEqual(hidpp.parse_battery(0x1001, bytes([0x11, 0x94, 0])).percent, 100)  # 4500 mV clamps

    def test_receiver_index_scan(self):
        seen = []
        script = device(1, {0x1004: (5, bytes([42, 0x04, 2]))})
        self.assertEqual(hidpp.DRIVER.read(info(), fake(script, seen)), Battery(42, True))
        self.assertEqual(seen[0], req(0xFF, 0, 1))
        self.assertEqual(seen[1], req(1, 0, 1))

    def test_hidpp10_error_on_index_moves_on(self):
        script = device(2, {0x1004: (5, bytes([60, 0x04, 0]))})
        script[req(0xFF, 0, 1)] = bytes([0x10, 0xFF, 0x8F, 0x00, 0x1A, 0x01, 0x00])
        self.assertEqual(read(script), Battery(60, False))

    def test_error_reply_falls_through_to_next_feature(self):
        script = device(0xFF, {0x1000: (6, bytes([50, 30, 1]))},
                        extra={req(0xFF, 0, 0, b"\x10\x04"): err(0xFF, 0, 0)})
        self.assertEqual(read(script), Battery(50, True))
        script = device(0xFF, {0x1004: (5, None), 0x1000: (6, bytes([70, 30, 0]))},
                        extra={req(0xFF, 5, 1): err(0xFF, 5, 1)})
        self.assertEqual(read(script), Battery(70, False))

    def test_garbage_reply_is_none(self):
        self.assertIsNone(read({}))
        self.assertIsNone(read({req(0xFF, 0, 1): b"\x11\xff"}))  # truncated
        self.assertIsNone(read({req(0xFF, 0, 1): req(0xFF, 0, 1, b"\x01\x00")}))  # HID++ 1.0
        self.assertIsNone(read(device(0xFF, {0x1004: (5, bytes([200, 0, 0]))})))
        self.assertIsNone(read({req(0xFF, 0, 1): req(0xFF, 3, 1, b"\x04\x02")}))  # foreign reply
        self.assertIsNone(hidpp.parse_battery(0x1004, b"\x50"))
        self.assertIsNone(hidpp.parse_battery(0x2201, bytes(3)))

    def test_answering_device_without_battery_feature_raises(self):
        with self.assertRaises(NoBattery):
            read(device(0xFF, {}))  # every GetFeature answers index 0
        script = device(0xFF, {})  # an error reply for GetFeature also means "not supported"
        script[req(0xFF, 0, 0, b"\x10\x04")] = err(0xFF, 0, 0)
        with self.assertRaises(NoBattery):
            read(script)

    def test_silent_feature_lookup_is_not_no_battery(self):
        script = device(0xFF, {})
        del script[req(0xFF, 0, 0, b"\x10\x00")]  # one lookup times out
        self.assertIsNone(read(script))

    def test_battery_feature_with_failing_getter_is_not_no_battery(self):
        self.assertIsNone(read(device(0xFF, {0x1004: (5, None)})))

    def test_read_unit_returns_device_info_unit_id(self):
        script = {req(0xFF, 0, 1): req(0xFF, 0, 1, b"\x04\x02"),
                  req(0xFF, 0, 0, b"\x00\x03"): req(0xFF, 0, 0, b"\x02"),
                  req(0xFF, 2, 0): req(0xFF, 2, 0, bytes.fromhex("001A2B3C4D004040BD")[:9])}
        self.assertEqual(hidpp.read_unit(info(), fake(script)), "1A2B3C4D")
        self.assertIs(hidpp.DRIVER.unit, hidpp.read_unit)

    def test_read_unit_none_when_silent_or_no_device_info(self):
        self.assertIsNone(hidpp.read_unit(info(), fake({})))
        script = {req(0xFF, 0, 1): req(0xFF, 0, 1, b"\x04\x02"),
                  req(0xFF, 0, 0, b"\x00\x03"): req(0xFF, 0, 0, b"\x00")}
        self.assertIsNone(hidpp.read_unit(info(), fake(script)))

    def test_driver_registration(self):
        d = hidpp.DRIVER
        self.assertIs(DRIVERS[-1], d)
        self.assertEqual((d.id, d.tier, d.experimental), ("hidpp", Tier.DOCUMENTED, False))
        self.assertIn((0x046D, 0xC54D), d.usb_ids)
        self.assertTrue(d.matches(info()))
        self.assertFalse(d.matches(info(report_ids=frozenset({1, 2}))))
        self.assertFalse(d.matches(info(vid=0x1234)))


if __name__ == "__main__":
    unittest.main()
