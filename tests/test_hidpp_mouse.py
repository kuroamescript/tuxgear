import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tuxgear.controls import hidpp_mouse as hm
from tuxgear.controls.hidpp_mouse import (READ_ALLOWED, WRITE_ALLOWED, CommandRefused, HidppError, MouseLink,
                                          MouseRef, NoAnswer)
from tuxgear.drivers import hidpp
from tuxgear.drivers.hidpp import build_request as req
from tuxgear.profiles import Analog, Profile
from tests.test_core import MOUSE, RECEIVER, add_a50x, add_hidraw, add_receiver_and_mouse

REF = MouseRef("PRO X2 SUPERSTRIKE", "1A2B3C4D", "40BD", "/dev/hidraw1", 1)
# 100..4000 step 50, ..8000 step 100, ..12000 step 200, ..30000 step 400: spans two pages
DPI_LIST = bytes.fromhex("0064 e032 0fa0 e064 1f40 e0c8 2ee0 e190 7530 0000")
ENGLISH = {"LC_ALL": "en_US.UTF-8"}


class FakeMouse:
    """Transport answering like the measured PRO X2 SUPERSTRIKE behind a receiver.

    Measured: onboard mode rejects DPI writes (0x05); LOD 0 is rejected (0x02); analog writes work in both
    modes. Rate writes are not modelled: TuxGear never sends them.
    """
    INDEX = {0x0000: 0, 0x0003: 2, 0x0005: 3, 0x2202: 9, 0x1B0C: 12, 0x8061: 13, 0x8100: 14}

    def __init__(self, dev=1, missing=()):
        self.dev, self.index = dev, {f: i for f, i in self.INDEX.items() if f not in missing}
        self.mode, self.profile = 1, b"\x00\x01"
        self.dpi, self.lod, self.rate = (800, 800), 2, 3
        self.analog = [[5, 2, 3, 1], [5, 2, 3, 0]]  # actuation, rapid trigger, haptics, firmware flag
        self.max_dpi, self.lod_supported, self.max_actuation = 30000, True, 63
        self.silent_on, self.reject_on = set(), {}  # (feature, fn) -> timeout / error code
        self.info = bytes.fromhex("03 1A2B3C4D 0004 40BD 0000 0000")  # DEVICE_INFO: unit id 1A2B3C4D, model 40BD
        self.sent = []

    def pairs(self):
        by_index = {i: f for f, i in self.INDEX.items()}
        return [(by_index[r[2]], r[3] >> 4) for r in self.sent]

    def __call__(self, node, request, match, timeout=1.0):
        self.sent.append(request)
        reply = self.answer(request)
        return reply if reply is not None and match(reply) else None

    def answer(self, r):
        dev, fidx, fn, p = r[1], r[2], r[3] >> 4, r[4:]
        feature = next((f for f, i in self.index.items() if i == fidx), None)
        if dev != self.dev or feature is None or (feature, fn) in self.silent_on:
            return None
        code = self.reject_on.get((feature, fn))
        if code is None and (feature, fn) == (0x2202, 6):
            if self.mode == 1:
                code = 0x05  # onboard mode refuses host writes
            elif self.lod_supported and p[5] == 0:
                code = 0x02  # LOD low is rejected
        if code is None:
            out = self.handle(feature, fn, p)
            if out is not None:
                return r[:4] + out.ljust(16, b"\0")
            code = 0x09
        return bytes([0x11, dev, 0xFF, fidx, r[3], code]).ljust(20, b"\0")

    def handle(self, feature, fn, p):
        name = b"PRO X2 SUPERSTRIKE"
        a = self.analog[p[0]] if feature == 0x1B0C and fn in (1, 2) else None
        match feature, fn:
            case 0x0000, 0:
                return bytes([self.index.get(int.from_bytes(p[:2], "big"), 0)])
            case 0x0000, 1:
                return b"\x04\x02"
            case 0x0003, 0:
                return self.info
            case 0x0005, 0:
                return bytes([len(name)])
            case 0x0005, 1:
                return name[p[0]:p[0] + 16]
            case 0x2202, 1:
                return bytes([0, 0, 2 if self.lod_supported else 0])
            case 0x2202, 2:
                return bytes([0, 0, p[2]]) + DPI_LIST[p[2] * 13:p[2] * 13 + 13]
            case 0x2202, 5:
                x, y = (v.to_bytes(2, "big") for v in self.dpi)
                return b"\x00" + x + b"\0\0" + y + b"\0\0" + bytes([self.lod])
            case 0x2202, 6:
                clamp = lambda v: min(int.from_bytes(v, "big"), self.max_dpi)
                self.dpi, self.lod = (clamp(p[1:3]), clamp(p[3:5])), p[5]
                return b""
            case 0x8061, 1:
                return b"\x00\x7f"
            case 0x8061, 2:
                return bytes([self.rate])
            case 0x8100, 0:
                return b"\x01\x08"
            case 0x8100, 1:
                self.mode = p[0]
                return b""
            case 0x8100, 2:
                return bytes([self.mode])
            case 0x8100, 3:
                self.profile = p[:2]
                return b""
            case 0x8100, 4:
                return self.profile
            case 0x1B0C, 0:
                return bytes([0, 3, 10 << 2, 0, 5 << 2])
            case 0x1B0C, 1:
                a[:] = [min(p[1] >> 2, self.max_actuation), p[2] >> 2, p[3] >> 2, p[2] & 1]
                return b""
            case 0x1B0C, 2:
                return bytes([p[0], a[0] << 2, a[1] << 2 | a[3], a[2] << 2])
        return None


class OldMouse(FakeMouse):
    """A mouse with 0x2201 only: no 0x2202 and no onboard profiles."""
    INDEX = {0x0000: 0, 0x0003: 2, 0x0005: 3, 0x2201: 9}

    def __init__(self, **kw):
        super().__init__(**kw)
        self.default = 1000

    def handle(self, feature, fn, p):
        match feature, fn:
            case 0x2201, 1:
                return bytes.fromhex("00 00C8 E032 0C80 0000")
            case 0x2201, 2:
                return b"\x00" + self.dpi[0].to_bytes(2, "big") + self.default.to_bytes(2, "big")
            case 0x2201, 3:
                self.dpi = (int.from_bytes(p[1:3], "big"),) * 2
                return b""
        return super().handle(feature, fn, p)


def profile(**kw):
    d = dict(name="Game", dpi_stages=(400, 1600), active_stage=1, rate_hz=500, lod=1,
             analog=(Analog(6, 3, 4), Analog(7, 1, 2)))
    d.update(kw)
    return Profile(**d)


class PureHelpersTest(unittest.TestCase):
    def test_pro_x2_superstrike_is_verified(self):
        self.assertIn("40BD", hm.VERIFIED_MICE)

    def test_parse_dpi_list_plain_and_step_ranges(self):
        self.assertEqual(hm.parse_dpi_list(bytes.fromhex("0064 e032 0fa0 0000")), list(range(100, 4001, 50)))
        self.assertEqual(hm.parse_dpi_list(bytes.fromhex("0190 0320 0640 0000 1234")), [400, 800, 1600])
        with self.assertRaises(ValueError):
            hm.parse_dpi_list(bytes.fromhex("e032 0fa0 0000"))  # a step needs a start value

    def test_rate_list_from_flags(self):
        self.assertEqual(hm.rate_list(0x7F), [125, 250, 500, 1000, 2000, 4000, 8000])
        self.assertEqual(hm.rate_list(0b1001), [125, 1000])

    def test_hidpp_error_names_the_code(self):
        self.assertEqual(str(HidppError(0x05)), "HID++ error 0x05: rejected by the device")
        self.assertIn("0x03: out of range", str(HidppError(0x03)))
        self.assertEqual(HidppError(0x09).code, 0x09)


class MouseLinkTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMouse()
        self.link = MouseLink(REF, self.fake)

    def test_call_refuses_pairs_outside_allow_lists_before_sending(self):
        for feature, fn in ((0x8100, 6), (0x1802, 1), (0x0020, 1)):
            with self.assertRaises(CommandRefused) as cm:
                self.link.call(feature, fn)
            self.assertNotIsInstance(cm.exception, OSError)  # not confused with "cannot open the node"
        self.assertEqual(self.fake.sent, [])

    def test_feature_index_is_looked_up_once(self):
        self.link.call(0x2202, 5, b"\x00")
        self.link.call(0x2202, 5, b"\x00")
        self.assertEqual(self.fake.pairs(), [(0x0000, 0), (0x2202, 5), (0x2202, 5)])
        self.assertEqual(self.fake.sent[1][2], 9)
        self.assertTrue(self.link.has(0x1B0C))
        self.assertFalse(self.link.has(0x1B04))

    def test_a_reply_to_the_battery_driver_is_never_taken(self):
        def transport(node, request, match, timeout=1.0):  # both requests in flight on the same node and slot
            battery = request[3] & 0xF0 | hidpp.SWID
            frames = (request[:3] + bytes([battery, 9]),  # the battery driver's reply
                      bytes([0x11, request[1], 0xFF, request[2], battery, 0x08]),  # or its error
                      self.fake.answer(request))
            return next((f for f in (f.ljust(20, b"\0") for f in frames) if match(f)), None)
        self.assertEqual(MouseLink(REF, transport).call(0x0000, 1)[0], 4)
        self.assertNotIn(hidpp.SWID, hm.SWIDS)

    def test_a_late_reply_to_the_previous_request_is_not_taken(self):
        sent = []

        def transport(node, request, match, timeout=1.0):  # the reply to the request before arrives only now
            late = [request[:3] + bytes([request[3] & 0xF0 | sent[-1][3] & 0x0F, 9])] if sent else []
            sent.append(request)
            frames = (*late, self.fake.answer(request))
            return next((f for f in (f.ljust(20, b"\0") for f in frames) if match(f)), None)
        link = MouseLink(REF, transport)
        for _ in range(len(hm.SWIDS) + 1):
            self.assertEqual(link.call(0x0000, 1)[0], 4)
        self.assertEqual({r[3] & 0x0F for r in sent}, set(hm.SWIDS))

    def test_a_busy_feature_lookup_is_not_cached_as_absent(self):
        busy = [True]

        def transport(node, request, match, timeout=1.0):
            if request[2] == 0 and request[4:6] == b"\x1b\x0c" and busy:  # the first lookup of 0x1B0C
                busy.clear()
                reply = bytes([0x11, request[1], 0xFF, 0, request[3], 0x08]).ljust(20, b"\0")
                return reply if match(reply) else None
            return self.fake(node, request, match)
        link = MouseLink(REF, transport)
        with self.assertRaises(HidppError) as cm:
            link.has(0x1B0C)
        self.assertEqual(cm.exception.code, 0x08)
        self.assertTrue(link.has(0x1B0C))  # asked again, not remembered as absent

    def test_check_unit_refuses_another_device_at_the_slot(self):
        hm.check_unit(self.link)
        for info in ("03 11223344 0004 40BD", "03 1A2B3C4D 0004 40BE"):  # another unit, another model
            self.fake.info = bytes.fromhex(info + " 0000 0000")
            with self.assertRaises(NoAnswer):
                hm.check_unit(self.link)
        self.assertEqual({p for p in self.fake.pairs()} - READ_ALLOWED, set())

    def test_missing_feature_raises_unsupported(self):
        link = MouseLink(REF, FakeMouse(missing={0x1B0C}))
        with self.assertRaises(HidppError) as cm:
            link.call(0x1B0C, 0)
        self.assertEqual(cm.exception.code, 0x09)

    def test_hidpp10_error_from_the_receiver_is_no_answer(self):
        def transport(node, request, match, timeout=1.0):  # the receiver answers for a slot that is empty or off
            reply = bytes([0x10, request[1], 0x8F, request[2], request[3], 0x09, 0])
            return reply if match(reply) else None
        with self.assertRaises(NoAnswer):
            MouseLink(REF, transport).call(0x0000, 1)

    def test_no_answer_on_timeout(self):
        self.fake.silent_on.add((0x2202, 5))
        with self.assertRaises(NoAnswer):
            self.link.call(0x2202, 5, b"\x00")
        with self.assertRaises(NoAnswer):
            MouseLink(REF, lambda *a, **k: None).has(0x2202)

    def test_reads_match_the_measured_device(self):
        self.assertEqual(hm.read_dpi(self.link), (800, 800, 2))
        choices = hm.dpi_choices(self.link)
        self.assertEqual((choices[:3], choices[-2:], len(set(choices))), ([100, 150, 200], [29600, 30000], len(choices)))
        self.assertIn(4100, choices)
        self.assertEqual(hm.rate_choices(self.link), list(hm.RATES_HZ))
        self.assertEqual(hm.read_rate(self.link), 1000)
        self.assertEqual(hm.analog_caps(self.link), (2, 10, 5, 5))  # 3 buttons capped, 0 means default
        self.assertEqual(hm.read_analog(self.link, 0), Analog(5, 2, 3))
        self.assertTrue(hm.onboard(self.link))

    def test_onboard_dpi_write_raises_hidpp_error_05(self):
        with self.assertRaises(HidppError) as cm:
            hm.write_dpi(self.link, 1600, 2)
        self.assertEqual(cm.exception.code, 0x05)
        self.assertIn("0x05", str(cm.exception))
        self.assertEqual(self.fake.dpi, (800, 800))

    def test_writes_in_host_mode_read_back(self):
        hm.set_host(self.link)
        hm.write_dpi(self.link, 1600, 1)
        self.assertEqual((self.fake.dpi, self.fake.lod), ((1600, 1600), 1))
        self.fake.max_dpi = 1000
        with self.assertRaisesRegex(ValueError, "1000"):
            hm.write_dpi(self.link, 3200, 1)

    def test_write_dpi_refuses_lod_outside_choices_before_sending(self):
        hm.set_host(self.link)
        self.assertEqual(hm.LOD_CHOICES, (1, 2))
        for lod in (0, 3):
            with self.assertRaisesRegex(ValueError, "lift-off"):
                hm.write_dpi(self.link, 1600, lod)
        self.assertNotIn((0x2202, 6), self.fake.pairs())

    def test_write_dpi_keeps_a_lod_outside_choices_that_the_mouse_already_has(self):
        hm.set_host(self.link)
        self.fake.lod = 3  # e.g. an "Own profile" taken from a mouse that reports a level we do not offer
        hm.write_dpi(self.link, 1600, 3)
        self.assertEqual((self.fake.dpi, self.fake.lod), ((1600, 1600), 3))

    def test_report_rate_is_never_written(self):
        self.assertNotIn((0x8061, 3), WRITE_ALLOWED)
        self.assertFalse(hasattr(hm, "write_rate"))
        with self.assertRaises(CommandRefused):
            self.link.call(0x8061, 3, b"\x04")
        self.assertEqual(self.fake.sent, [])

    def test_lod_supported_from_caps(self):
        self.assertTrue(hm.lod_supported(self.link))
        self.fake.lod_supported = False
        self.assertFalse(hm.lod_supported(self.link))

    def test_write_dpi_without_lod_support_sends_zero_and_ignores_lod_on_read_back(self):
        hm.set_host(self.link)
        self.fake.lod_supported, self.fake.lod = False, 2
        hm.write_dpi(self.link, 1600, 2)  # device now reports LOD 0: not a mismatch
        write = next(r for r in self.fake.sent if r[2] == 9 and r[3] >> 4 == 6)
        self.assertEqual(write[4:10], bytes([0, 0x06, 0x40, 0x06, 0x40, 0]))
        self.assertEqual((self.fake.dpi, self.fake.lod), ((1600, 1600), 0))
        self.fake.max_dpi = 1000
        with self.assertRaisesRegex(ValueError, "1000"):
            hm.write_dpi(self.link, 1600, 2)

    def test_write_dpi_with_lod_support_compares_lod(self):
        hm.set_host(self.link)
        original = self.fake.handle

        def ignore_lod(feature, fn, p):
            out = original(feature, fn, p)
            if (feature, fn) == (0x2202, 6):
                self.fake.lod = 2
            return out
        self.fake.handle = ignore_lod
        with self.assertRaisesRegex(ValueError, "2"):
            hm.write_dpi(self.link, 1600, 1)

    def test_write_analog_keeps_rapid_trigger_flag_bit(self):
        self.assertTrue(hm.onboard(self.link))  # analog writes work in onboard mode
        hm.write_analog(self.link, 0, Analog(6, 3, 4))
        hm.write_analog(self.link, 1, Analog(7, 1, 2))
        self.assertEqual(self.fake.analog, [[6, 3, 4, 1], [7, 1, 2, 0]])
        write = next(r for r in self.fake.sent if r[2] == 12 and r[3] >> 4 == 1)
        self.assertEqual(write[4:8], bytes([0, 6 << 2, 3 << 2 | 1, 4 << 2]))

    def test_restore_mouse_profile_order_snapshot_then_mode_then_profile(self):
        hm.set_host(self.link)
        self.fake.analog = [[9, 4, 1, 1], [9, 4, 1, 0]]
        self.fake.profile = b"\x00\x02"
        self.fake.sent.clear()
        hm.restore_mouse_profile(self.link, (Analog(5, 2, 3), Analog(5, 2, 3)))
        writes = [(pair, r[4:6]) for pair, r in zip(self.fake.pairs(), self.fake.sent) if pair in WRITE_ALLOWED]
        self.assertEqual(writes, [((0x1B0C, 1), b"\x00\x14"), ((0x1B0C, 1), b"\x01\x14"),
                                  ((0x8100, 1), b"\x01\x00"), ((0x8100, 3), b"\x00\x01")])
        self.assertEqual((self.fake.mode, self.fake.profile), (1, b"\x00\x01"))
        self.assertEqual(self.fake.analog, [[5, 2, 3, 1], [5, 2, 3, 0]])

    def test_restore_reports_a_clamped_analog_value_after_returning_to_onboard(self):
        hm.set_host(self.link)
        self.fake.analog = [[9, 4, 1, 1], [9, 4, 1, 0]]
        self.fake.max_actuation = 4
        with self.assertRaises(hm.Mismatch) as cm:
            hm.restore_mouse_profile(self.link, (Analog(5, 2, 3), Analog(6, 2, 3)))
        self.assertEqual(cm.exception.value, Analog(4, 2, 3))  # the first mismatch, button 0
        self.assertEqual((self.fake.mode, self.fake.profile), (1, b"\x00\x01"))
        self.assertEqual(self.fake.analog, [[4, 2, 3, 1], [4, 2, 3, 0]])  # button 1 still written

    def test_restore_mismatch_names_mode_and_profile_number(self):
        hm.set_host(self.link)
        self.fake.reject_on = {(0x8100, 1): 0x05}  # stays in host mode
        self.fake.profile = b"\x00\x02"
        with self.assertRaises(HidppError):
            hm.restore_mouse_profile(self.link, None)
        self.fake.reject_on = {}
        original = self.fake.handle
        self.fake.handle = lambda f, fn, p: b"" if (f, fn) == (0x8100, 3) else original(f, fn, p)  # ignored
        with self.assertRaises(hm.Mismatch) as cm:
            hm.restore_mouse_profile(self.link, None)
        self.assertEqual(cm.exception.value, (1, 2))
        with mock.patch.dict("os.environ", ENGLISH):
            self.assertEqual(hm.value_text(cm.exception.value), "onboard mode, onboard profile 2")
            self.assertEqual(hm.value_text((2, 1)), "host mode, onboard profile 1")
            self.assertEqual(hm.value_text(Analog(4, 2, 3)), "actuation 4, rapid trigger 2, haptics 3")
        with mock.patch.dict("os.environ", {"LC_ALL": "de_DE.UTF-8"}):
            self.assertEqual(hm.value_text((2, 1)), "Host-Modus, Onboard-Profil 1")

    def test_restore_still_returns_to_onboard_when_analog_is_rejected_or_no_snapshot(self):
        for snapshot in ((Analog(5, 2, 3),), None):
            fake = FakeMouse()
            fake.mode, fake.reject_on = 2, {(0x1B0C, 1): 0x05}
            hm.restore_mouse_profile(MouseLink(REF, fake), snapshot)
            self.assertEqual((fake.mode, fake.profile), (1, b"\x00\x01"))


class ApplyProfileTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMouse()
        self.link = MouseLink(REF, self.fake)
        patcher = mock.patch.dict("os.environ", ENGLISH)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_apply_profile_switches_to_host_and_confirms_each_value(self):
        self.assertEqual(hm.apply_profile(self.link, profile()), [])
        f = self.fake
        self.assertEqual((f.mode, f.dpi, f.lod, f.rate), (2, (1600, 1600), 1, 3))
        self.assertEqual(f.analog, [[6, 3, 4, 1], [7, 1, 2, 0]])
        pairs = f.pairs()
        self.assertNotIn((0x8061, 3), pairs)  # the rate is not written: the mouse ignores it
        for write, read in (((0x8100, 1), (0x8100, 2)), ((0x2202, 6), (0x2202, 5)), ((0x1B0C, 1), (0x1B0C, 2))):
            i = pairs.index(write)
            self.assertEqual(pairs[i + 1], read, write)
        self.assertLess(pairs.index((0x8100, 1)), pairs.index((0x2202, 6)))

    def test_apply_profile_reports_mismatch_instead_of_hiding_it(self):
        self.fake.max_dpi = 1000
        problems = hm.apply_profile(self.link, profile())
        self.assertEqual(problems, ["DPI and lift-off height: the mouse reports 1000 DPI, lift-off height medium."])
        self.assertEqual(self.fake.analog[0][:3], [6, 3, 4])  # the other settings were still written
        with mock.patch.dict("os.environ", {"LC_ALL": "de_DE.UTF-8"}):
            (line,) = hm.apply_profile(self.link, profile())
        self.assertEqual(line, "DPI und Abhebehöhe: Die Maus meldet 1000 DPI, Abhebehöhe mittel.")

    def test_apply_profile_reports_rejected_and_unsupported_values(self):
        problems = hm.apply_profile(self.link, profile(lod=0, analog=(Analog(99, 0, 0), Analog(7, 1, 2))))
        self.assertEqual(problems, ["DPI and lift-off height: the mouse does not support this value.",
                                    "Left button: the mouse does not support this value."])
        self.assertEqual(self.fake.analog[1][:3], [7, 1, 2])
        self.fake.reject_on = {(0x1B0C, 1): 0x02}
        self.assertEqual(hm.apply_profile(self.link, profile(analog=(Analog(6, 3, 4),))),
                         ["Left button: the mouse refused the value (HID++ error 0x02)."])

    def test_apply_profile_turns_os_errors_into_a_line(self):
        for exc in (FileNotFoundError(2, "No such file or directory"), PermissionError(13, "Permission denied"),
                    OSError(19, "No such device")):
            def transport(node, request, match, timeout=1.0, exc=exc):
                if request[2] == 9:  # the mouse disappears at the first DPI request
                    raise exc
                return self.fake(node, request, match)
            problems = hm.apply_profile(MouseLink(REF, transport), profile())
            self.assertEqual(problems, [f"The mouse is not reachable ({exc})."])
        with mock.patch.dict("os.environ", {"LC_ALL": "de_DE.UTF-8"}):
            problems = hm.apply_profile(MouseLink(REF, transport), profile())
        self.assertEqual(problems, ["Die Maus ist nicht erreichbar ([Errno 19] No such device)."])

    def test_apply_profile_stops_when_the_mouse_goes_silent(self):
        self.fake.silent_on.add((0x2202, 6))
        self.assertEqual(hm.apply_profile(self.link, profile()), ["The mouse did not answer."])
        self.assertNotIn((0x1B0C, 1), self.fake.pairs())

    def test_apply_profile_without_lod_support_reports_dpi_only(self):
        self.fake.lod_supported, self.fake.max_dpi = False, 1000
        self.assertEqual(hm.apply_profile(self.link, profile()),
                         ["DPI and lift-off height: the mouse reports 1000 DPI."])
        self.fake.max_dpi = 30000
        self.assertEqual(hm.apply_profile(self.link, profile()), [])
        self.assertEqual(self.fake.lod, 0)

    def test_apply_profile_turns_a_failing_analog_caps_read_into_a_line(self):
        self.fake.reject_on = {(0x1B0C, 0): 0x08}
        self.assertEqual(hm.apply_profile(self.link, profile()),
                         ["Buttons: the mouse could not be read (HID++ error 0x08)."])
        self.assertEqual(self.fake.dpi, (1600, 1600))
        self.assertNotIn((0x1B0C, 1), self.fake.pairs())
        self.fake.reject_on, self.fake.silent_on = {}, {(0x1B0C, 0)}
        self.assertEqual(hm.apply_profile(self.link, profile()), ["The mouse did not answer."])

    def test_apply_profile_writes_nothing_more_when_host_mode_fails(self):
        self.fake.reject_on = {(0x8100, 1): 0x05}
        self.assertEqual(hm.apply_profile(self.link, profile()),
                         ["Host mode: the mouse refused the value (HID++ error 0x05)."])
        self.assertEqual([p for p in self.fake.pairs() if p in WRITE_ALLOWED], [(0x8100, 1)])

    def test_every_sent_request_is_in_an_allow_list(self):
        hm.apply_profile(self.link, profile())
        hm.restore_mouse_profile(self.link, (Analog(5, 2, 3), Analog(5, 2, 3)))
        for fn in (hm.dpi_choices, hm.read_dpi, hm.rate_choices, hm.read_rate, hm.analog_caps, hm.onboard):
            fn(self.link)
        pairs = self.fake.pairs()
        self.assertGreater(len(pairs), 20)
        self.assertEqual([p for p in pairs if p not in READ_ALLOWED | WRITE_ALLOWED], [])


class FindMiceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_find_mice_on_receiver_slot_and_skips_empty_slots(self):
        add_receiver_and_mouse(self.root)  # hidraw1 receiver C54D, hidraw2 the mouse's own node
        add_a50x(self.root, 3)
        slot1, child = FakeMouse(dev=1), FakeMouse(dev=0xFF)
        keyboard = FakeMouse(dev=3, missing={0x2202})
        nodes = []

        def transport(node, request, match, timeout=1.0):
            nodes.append(node)
            dev = request[1]
            if node == "/dev/hidraw2":
                return child(node, request, match)
            if dev == 2:  # empty slot: HID++ 1.0 error from the receiver
                reply = bytes([0x10, 2, 0x8F, request[2], request[3], 0x08, 0])
                return reply if match(reply) else None
            return (slot1 if dev == 1 else keyboard)(node, request, match)

        mice = hm.find_mice(self.root, transport)
        self.assertEqual(mice, [MouseRef("PRO X2 SUPERSTRIKE", "1A2B3C4D", "40BD", "/dev/hidraw1", 1)])
        self.assertNotIn("/dev/hidraw3", nodes)  # the A50 X has no HID++ long report
        self.assertEqual({r[1] for r in slot1.sent}, {1})
        self.assertTrue(any(r[2] == 0 and r[4:6] == b"\x22\x02" for r in keyboard.sent))
        self.assertEqual({p for p in slot1.pairs() + child.pairs()} - READ_ALLOWED, set())

    def test_find_mice_probes_slots_of_unknown_receiver(self):
        add_hidraw(self.root, 1, "usb1/1-1/1-1:1.2/0003:046D:C5FF.0009", 0x046D, 0xC5FF, "Future Receiver",
                   (0x10, 0x11), driver="logitech-djreceiver")
        seen_devs = set()

        def transport(node, request, match, timeout=1.0):
            seen_devs.add(request[1])
            return None

        hm.find_mice(self.root, transport)
        self.assertEqual(sorted(seen_devs), [1, 2, 3, 4, 5, 6])

    def test_find_mice_skips_nodes_owned_by_headsetcontrol(self):
        add_hidraw(self.root, 1, "usb1/1-1/1-1:1.2/0003:046D:0A66.0009", 0x046D, 0x0A66, "Headset", (0x10, 0x11))
        seen = []

        def transport(node, request, match, timeout=1.0):
            seen.append(node)
            return None

        hm.find_mice(self.root, transport, skip=lambda info: info.pid == 0x0A66)
        self.assertEqual(seen, [])
        hm.find_mice(self.root, transport)
        self.assertEqual(seen, ["/dev/hidraw1"])

    def real_layout(self, child):
        # as on a real PC: the mouse's dj child node sorts before the receiver ("hidraw12" < "hidraw8")
        add_hidraw(self.root, 8, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11))
        add_hidraw(self.root, 12, MOUSE, 0x046D, 0x40BD, "Logitech X2 SUPERSTRIKE", (0x10, 0x11))
        slot1 = FakeMouse(dev=1)

        def transport(node, request, match, timeout=1.0):
            if node == "/dev/hidraw12":
                return child(node, request, match)
            if request[1] != 1:  # empty slot
                reply = bytes([0x10, request[1], 0x8F, request[2], request[3], 0x08, 0])
                return reply if match(reply) else None
            return slot1(node, request, match)
        return transport

    def test_find_mice_skips_a_failing_node_and_still_finds_the_mouse_on_the_receiver(self):
        def broken(node, request, match):
            raise BrokenPipeError(32, "Broken pipe")
        self.assertEqual(hm.find_mice(self.root, self.real_layout(broken)), [replace(REF, node="/dev/hidraw8")])

    def test_find_mice_prefers_the_receiver_slot_over_the_child_node(self):
        mice = hm.find_mice(self.root, self.real_layout(FakeMouse(dev=0xFF)))
        self.assertEqual([(m.node, m.dev) for m in mice], [("/dev/hidraw8", 1)])

    def test_find_mice_keeps_probing_the_other_slots_after_a_failing_slot(self):
        add_hidraw(self.root, 8, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11))
        slot2 = FakeMouse(dev=2)

        def transport(node, request, match, timeout=1.0):
            if request[1] == 1:
                raise OSError(5, "Input/output error")
            return slot2(node, request, match)
        self.assertEqual(hm.find_mice(self.root, transport), [replace(REF, node="/dev/hidraw8", dev=2)])

    def test_find_mice_raises_permission_error_only_when_no_node_opens(self):
        add_receiver_and_mouse(self.root)

        def denied(node, request, match, timeout=1.0):
            raise PermissionError(13, "Permission denied", node)
        with self.assertRaises(PermissionError):
            hm.find_mice(self.root, denied)

        def child_denied(node, request, match, timeout=1.0):
            if node == "/dev/hidraw2":
                raise PermissionError(13, "Permission denied", node)
            reply = bytes([0x10, request[1], 0x8F, request[2], request[3], 0x08, 0])
            return reply if match(reply) else None
        self.assertEqual(hm.find_mice(self.root, child_denied), [])

        def child_gone(node, request, match, timeout=1.0):
            if node == "/dev/hidraw2":
                raise FileNotFoundError(2, "No such file or directory", node)
            raise PermissionError(13, "Permission denied", node)
        with self.assertRaises(PermissionError):  # a node that is gone was never usable
            hm.find_mice(self.root, child_gone)


if __name__ == "__main__":
    unittest.main()


class OldMouseTest(unittest.TestCase):
    def setUp(self):
        self.fake = OldMouse()
        self.link = MouseLink(REF, self.fake)

    def sent_params(self, feature, fn):
        return next(r[4:] for p, r in zip(self.fake.pairs(), self.fake.sent) if p == (feature, fn))

    def test_probe_accepts_mouse_with_only_adjustable_dpi(self):
        ref = hm._probe(self.fake, "/dev/hidraw1", 1)
        self.assertEqual((ref.model, ref.unit_id), ("40BD", "1A2B3C4D"))

    def test_dpi_choices_from_2201_list(self):
        c = hm.dpi_choices(self.link)
        self.assertEqual((c[0], c[-1], len(c)), (200, 3200, 61))

    def test_read_dpi_2201_has_no_lift_off(self):
        self.assertEqual(hm.read_dpi(self.link), (800, 800, 0))
        self.assertFalse(hm.lod_supported(self.link))

    def test_default_dpi_2201_and_2202(self):
        self.assertEqual(hm.default_dpi(self.link), 1000)
        fake = FakeMouse()
        fake.handle_orig = fake.handle
        fake.handle = lambda f, n, p: (b"\0\0\0\x03\xe8" if (f, n) == (0x2202, 5) else fake.handle_orig(f, n, p))
        self.assertEqual(hm.default_dpi(MouseLink(REF, fake)), 1000)

    def test_write_dpi_2201_sends_sensor_and_value(self):
        hm.write_dpi(self.link, 1600, 0)
        self.assertEqual(self.sent_params(0x2201, 3)[:3], bytes.fromhex("000640"))
        self.assertEqual(self.fake.dpi, (1600, 1600))

    def test_write_dpi_2201_mismatch(self):
        orig = self.fake.handle
        self.fake.handle = lambda f, n, p: (orig(f, n, p) if (f, n) != (0x2201, 3) else (setattr(self.fake, "dpi", (1200, 1200)) or b""))
        with self.assertRaises(hm.Mismatch) as cm:
            hm.write_dpi(self.link, 1600, 0)
        self.assertEqual(cm.exception.value, (1200, 1200, None))

    def test_apply_profile_without_onboard_feature_skips_host_mode(self):
        self.assertEqual(hm.apply_profile(self.link, profile(analog=())), [])
        self.assertEqual(self.fake.dpi, (1600, 1600))
        self.assertNotIn((0x8100, 1), self.fake.pairs())

    def test_restore_without_onboard_writes_default_dpi(self):
        hm.restore_mouse_profile(self.link, None)
        self.assertEqual(self.fake.dpi, (1000, 1000))
        self.assertFalse(any(f == 0x8100 for f, _ in self.fake.pairs()))

    def test_restore_keeps_dpi_when_the_default_is_zero(self):
        self.fake.default = 0
        hm.restore_mouse_profile(self.link, None)
        self.assertEqual(self.fake.dpi, (800, 800))
        self.assertNotIn((0x2201, 3), self.fake.pairs())

    def test_apply_for_2202_mouse_without_onboard_feature(self):
        fake = FakeMouse(missing=(0x8100,))
        link = MouseLink(REF, fake)
        fake.mode = 0  # nothing to leave: host writes are accepted
        self.assertEqual(hm.apply_profile(link, profile(analog=())), [])
        self.assertEqual(fake.dpi, (1600, 1600))
        self.assertFalse(any(f == 0x8100 for f, _ in fake.pairs()))

    def test_apply_problem_line_names_only_dpi_without_lift_off(self):
        orig = self.fake.handle
        self.fake.handle = lambda f, n, p: (orig(f, n, p) if (f, n) != (0x2201, 3) else (setattr(self.fake, "dpi", (1200, 1200)) or b""))
        with mock.patch.dict("os.environ", ENGLISH):
            self.assertEqual(hm.apply_profile(self.link, profile(analog=())), ["DPI: the mouse reports 1200 DPI."])
