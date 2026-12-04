import os
import tempfile
import unittest
from pathlib import Path

from tuxgear.kernel import KernelBattery, read_kernel_batteries


def make_entry(root: Path, name="hidpp_battery_0", model="PRO X2 SUPERSTRIKE",
               capacity="100", status="Discharging", **extra) -> Path:
    """Fake power_supply entry; a value of None leaves that attribute file out."""
    hid = root / "devices/usb1/0003:046D:C54D.0009/0003:046D:40BD.000B"
    hid.mkdir(parents=True, exist_ok=True)
    entry = root / "class/power_supply" / name
    entry.mkdir(parents=True)
    for attr, value in dict(model_name=model, capacity=capacity, status=status, **extra).items():
        if value is not None:
            (entry / attr).write_text(value + "\n")
    (entry / "device").symlink_to(hid)
    return hid


class KernelBatteryTest(unittest.TestCase):
    def test_reads_mouse(self):
        with tempfile.TemporaryDirectory() as d:
            hid = make_entry(Path(d))
            self.assertEqual(
                read_kernel_batteries(Path(d)),
                [KernelBattery("PRO X2 SUPERSTRIKE", 100, False, os.path.realpath(hid))],
            )

    def test_serial_number_becomes_unit_id(self):
        with tempfile.TemporaryDirectory() as d:
            make_entry(Path(d), serial_number="1a-2b-3c-4d")
            self.assertEqual(read_kernel_batteries(Path(d))[0].serial, "1A2B3C4D")

    def test_serial_missing_or_malformed_is_none(self):
        for value in (None, "not-a-serial", "1a-2b-3c"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as d:
                make_entry(Path(d), serial_number=value)
                self.assertIsNone(read_kernel_batteries(Path(d))[0].serial)

    def test_charging_status(self):
        with tempfile.TemporaryDirectory() as d:
            make_entry(Path(d), status="Charging")
            (bat,) = read_kernel_batteries(Path(d))
            self.assertTrue(bat.charging)

    def test_garbage_capacity_kept_without_percent(self):
        with tempfile.TemporaryDirectory() as d:
            hid = make_entry(Path(d), capacity="n/a")
            self.assertEqual(read_kernel_batteries(Path(d)),
                             [KernelBattery("PRO X2 SUPERSTRIKE", None, False, os.path.realpath(hid))])

    def test_offline_device_has_no_percent(self):
        # out of range / switched off: the kernel keeps the last capacity but sets online=0
        with tempfile.TemporaryDirectory() as d:
            make_entry(Path(d), capacity="73", status="Unknown", online="0")
            (bat,) = read_kernel_batteries(Path(d))
            self.assertIsNone(bat.percent)

    def test_online_device_keeps_percent(self):
        with tempfile.TemporaryDirectory() as d:
            make_entry(Path(d), capacity="73", online="1")
            (bat,) = read_kernel_batteries(Path(d))
            self.assertEqual(bat.percent, 73)

    def test_capacity_level_is_approximate(self):
        levels = {"Full": 100, "High": 80, "Normal": 50, "Low": 20, "Critical": 5}
        for level, percent in levels.items():
            with self.subTest(level), tempfile.TemporaryDirectory() as d:
                make_entry(Path(d), capacity=None, capacity_level=level)
                (bat,) = read_kernel_batteries(Path(d))
                self.assertEqual((bat.percent, bat.approximate), (percent, True))

    def test_unknown_capacity_level_has_no_percent(self):
        with tempfile.TemporaryDirectory() as d:
            make_entry(Path(d), capacity=None, capacity_level="Unknown")
            (bat,) = read_kernel_batteries(Path(d))
            self.assertIsNone(bat.percent)

    def test_missing_status_and_model(self):
        with tempfile.TemporaryDirectory() as d:
            hid = make_entry(Path(d), model=None, status=None)
            self.assertEqual(read_kernel_batteries(Path(d)),
                             [KernelBattery(None, 100, None, os.path.realpath(hid))])


if __name__ == "__main__":
    unittest.main()
