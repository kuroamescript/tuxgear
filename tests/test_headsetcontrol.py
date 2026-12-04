import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_core import add_a50x, add_hidraw
from tuxgear import headsetcontrol as hc
from tuxgear.headsetcontrol import HcHeadset, HcSource, NotConfirmed, parse_action, parse_status, write
from tuxgear.hidraw import list_hidraw
from tuxgear.model import Battery

G533 = "usb1/1-4/1-4:1.3/0003:046D:0A66.0007"
RECEIVER = "usb1/1-1/1-1:1.2/0003:046D:C54D.0009"
PAIRED = RECEIVER + "/0003:046D:0A66.000B"
OTHER_BRAND = "usb1/1-5/0003:1B1C:0C1C.0002"


def status_json(level=64, state="BATTERY_AVAILABLE", caps=("CAP_SIDETONE", "CAP_BATTERY_STATUS", "CAP_LIGHTS", "CAP_ANC"),
                vid="0x046d", pid="0x0a66", api=True, device_status="success", version="4.3.0"):
    d = {"name": "HeadsetControl", "version": version, "device_count": 1, "devices": [{
        "status": device_status, "device": "Logitech G533", "id_vendor": vid, "id_product": pid,
        "capabilities": caps if not isinstance(caps, tuple) else list(caps), "battery": {"status": state, "level": level}}]}
    if api:
        d["api_version"] = "1.9"
    return json.dumps(d)


NO_DEVICE = '{"name":"HeadsetControl","version":"4.3.0","api_version":"1.9","device_count":0,"devices":[]}'


def action_json(status, cap="CAP_SIDETONE"):
    return json.dumps({"version": "4.3.0", "api_version": "1.9", "actions": [{"capability": cap, "status": status}], "devices": []})


class Rec:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    @property
    def args(self):
        return self.calls[-1]

    def __call__(self, args, timeout=hc.TIMEOUT):
        self.calls.append(args)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class ParseTest(unittest.TestCase):
    def test_parse_status_available(self):
        h = parse_status(status_json(64), 0x046D, 0x0A66)
        self.assertEqual(h.battery, Battery(64, False))
        self.assertEqual((h.status, h.name), ("ok", "Logitech G533"))
        self.assertEqual(h.caps, frozenset({"CAP_SIDETONE", "CAP_LIGHTS"}))

    def test_parse_status_charging(self):
        self.assertEqual(parse_status(status_json(50, "BATTERY_CHARGING"), 0x046D, 0x0A66).battery, Battery(50, True))

    def test_parse_status_charging_without_level(self):
        h = parse_status(status_json(-1, "BATTERY_CHARGING"), 0x046D, 0x0A66)
        self.assertEqual((h.status, h.battery), ("charging", None))

    def test_parse_status_odd_field_types_do_not_raise(self):
        for odd in (5, "CAP_SIDETONE", {"a": 1}, None):
            h = parse_status(status_json(caps=odd), 0x046D, 0x0A66)
            self.assertEqual(h.caps, frozenset(), odd)

    def test_parse_status_without_battery_capability_is_no_battery(self):
        h = parse_status(status_json(-1, "BATTERY_UNAVAILABLE", caps=("CAP_SIDETONE",)), 0x046D, 0x0A66)
        self.assertEqual((h.status, h.battery, h.caps), ("no_battery", None, frozenset({"CAP_SIDETONE"})))

    def test_parse_status_too_old_version_is_not_understood(self):
        for version in ("3.9.0", "", None):
            self.assertIsNone(parse_status(status_json(version=version), 0x046D, 0x0A66), version)

    def test_parse_status_unavailable(self):
        h = parse_status(status_json(-1, "BATTERY_UNAVAILABLE"), 0x046D, 0x0A66)
        self.assertEqual((h.status, h.battery), ("no_response", None))

    def test_parse_status_no_device_other_id_bad_json_or_no_api_version(self):
        for text in (NO_DEVICE, "not json", "[1]", "", status_json(api=False)):
            self.assertIsNone(parse_status(text, 0x046D, 0x0A66), text)
        self.assertIsNone(parse_status(status_json(), 0x046D, 0x0A67))

    def test_parse_action(self):
        self.assertTrue(parse_action(action_json("success"), "CAP_SIDETONE"))
        self.assertFalse(parse_action(action_json("failure"), "CAP_SIDETONE"))
        self.assertFalse(parse_action(action_json("success", "CAP_LIGHTS"), "CAP_SIDETONE"))
        self.assertFalse(parse_action(NO_DEVICE, "CAP_SIDETONE"))
        self.assertFalse(parse_action("garbage", "CAP_SIDETONE"))


class WriteTest(unittest.TestCase):
    def test_write_sends_device_and_flag(self):
        rec = Rec(action_json("success"))
        write(0x046D, 0x0A66, "-s", 64, run=rec)
        self.assertEqual(rec.args, ["-d", "046d:0a66", "-s", "64", "-o", "json"])

    def test_write_lights_checks_the_lights_action(self):
        write(0x046D, 0x0A66, "-l", 1, run=Rec(action_json("success", "CAP_LIGHTS")))
        with self.assertRaises(NotConfirmed):
            write(0x046D, 0x0A66, "-l", 1, run=Rec(action_json("success", "CAP_SIDETONE")))

    def test_write_failure_with_exit_zero_raises(self):
        with self.assertRaises(NotConfirmed):
            write(0x046D, 0x0A66, "-s", 64, run=Rec(action_json("failure")))

    def test_write_without_answer_raises(self):
        with self.assertRaises(NotConfirmed):
            write(0x046D, 0x0A66, "-s", 64, run=Rec(None))


class RunTest(unittest.TestCase):
    def test_undecodable_output_does_not_raise(self):
        with mock.patch.object(hc, "program", return_value=sys.executable):
            text = hc.run(["-c", "import sys; sys.stdout.buffer.write(b'{\\xff}')"])
        self.assertIn("{", text)
        self.assertIsNone(parse_status(text, 0x046D, 0x0A66))


class VersionLineTest(unittest.TestCase):
    def line(self, *answers, program="/usr/bin/headsetcontrol"):
        return hc.version_line(run=Rec(*answers), find_program=lambda: program)

    def test_current_version(self):
        self.assertEqual(self.line(status_json(vid="0xf00b", pid="0xa00c")), "4.3.0")

    def test_old_version_with_api_version(self):
        self.assertEqual(self.line(status_json(version="3.9.0"), "HeadsetControl 3.9.0\n"), "3.9.0 (too old)")

    def test_not_installed(self):
        self.assertEqual(self.line("x", program=None), "not installed")

    def test_old_version(self):
        self.assertEqual(self.line("Unknown option", "HeadsetControl 4.0.0\n"), "4.0.0 (too old)")
        self.assertEqual(self.line(None, None), "unknown (too old)")


class SourceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def infos(self):
        return list_hidraw(self.root)

    def source(self, *answers):
        self.rec = Rec(*answers)
        return HcSource(run=self.rec, find_program=lambda: "/usr/bin/headsetcontrol")

    def add_headset(self):
        add_hidraw(self.root, 5, G533, 0x046D, 0x0A66, "Logitech G533", (0x11,))

    def test_source_asks_only_logitech_usb_devices(self):
        add_a50x(self.root, 0)
        add_hidraw(self.root, 1, RECEIVER, 0x046D, 0xC54D, "Logitech USB Receiver", (0x10, 0x11),
                   driver="logitech-djreceiver")
        add_hidraw(self.root, 2, PAIRED, 0x046D, 0x4082, "Paired", (0x11,))
        self.add_headset()
        add_hidraw(self.root, 6, OTHER_BRAND, 0x1B1C, 0x0C1C, "Corsair", ())
        add_hidraw(self.root, 7, "bt/0005:046D:B02A.0001", 0x046D, 0xB02A, "Bluetooth mouse", ())
        (h,) = self.source(status_json()).scan(self.infos())
        self.assertEqual(self.rec.calls, [["-d", "046d:0a66", "-o", "json"]])
        self.assertEqual((h.vid, h.pid), (0x046D, 0x0A66))

    def test_source_remembers_unsupported(self):
        self.add_headset()
        src = self.source(NO_DEVICE)
        self.assertEqual(src.scan(self.infos()), [])
        self.assertEqual(src.scan(self.infos()), [])
        self.assertEqual(len(self.rec.calls), 1)

    def test_source_remembers_unsupported_for_old_headsetcontrol(self):
        self.add_headset()
        src = self.source(status_json(api=False))
        src.scan(self.infos())
        src.scan(self.infos())
        self.assertEqual(len(self.rec.calls), 1)

    def test_source_keeps_known_headset_when_call_fails(self):
        self.add_headset()
        src = self.source(status_json(64), None)
        self.assertEqual(src.scan(self.infos())[0].battery, Battery(64, False))
        (h,) = src.scan(self.infos())
        self.assertEqual((h.status, h.battery, h.name), ("no_response", None, "Logitech G533"))
        src.scan(self.infos())
        self.assertEqual(len(self.rec.calls), 3)  # a failed call never marks the device unsupported

    def test_source_drops_headset_when_gone(self):
        self.add_headset()
        src = self.source(status_json(64))
        src.scan(self.infos())
        self.assertEqual(len(src.known()), 1)
        src.scan([])
        self.assertEqual(src.known(), [])

    def test_source_without_program_returns_nothing(self):
        self.add_headset()
        src = HcSource(run=Rec(status_json()), find_program=lambda: None)
        self.assertEqual(src.scan(self.infos()), [])
        self.assertEqual(src.known(), [])

    def test_malformed_answer_does_not_raise(self):
        self.add_headset()
        self.assertEqual(self.source("not json").scan(self.infos()), [])

    def test_owns_known_headset_nodes(self):
        self.add_headset()
        add_a50x(self.root, 0)
        src = self.source(status_json())
        before = self.infos()
        self.assertFalse(src.owns(before[0]))
        src.scan(before)
        owned = {i.node for i in before if src.owns(i)}
        self.assertEqual(owned, {"/dev/hidraw5"})


@unittest.skipUnless(shutil.which("headsetcontrol"), "HeadsetControl not installed")
class RealMockTest(unittest.TestCase):
    def test_real_mock_device(self):
        text = hc.run(["--test-device", "3", "-o", "json"])
        self.assertEqual(parse_status(text, 0xF00B, 0xA00C).battery.percent, 64)


if __name__ == "__main__":
    unittest.main()
