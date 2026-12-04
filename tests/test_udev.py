import importlib.util
import unittest
from pathlib import Path

from tuxgear.drivers import DRIVERS

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("gen_udev", ROOT / "scripts" / "gen_udev.py")
gen_udev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen_udev)


class UdevTests(unittest.TestCase):
    def test_rule_lines(self):
        rules = [l for l in gen_udev.render().splitlines() if l and not l.startswith("#")]
        self.assertEqual(rules, [
            'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="046d", TAG+="uaccess"',
            'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", KERNELS=="0005:046D:*", TAG+="uaccess"'])

    def test_committed_rules_up_to_date(self):
        committed = (ROOT / "packaging" / "70-tuxgear.rules").read_text()
        self.assertEqual(committed, gen_udev.render())

    def test_readme_lists_every_driver(self):
        section = (ROOT / "README.md").read_text().split("## Supported devices", 1)[1].split("\n## ", 1)[0]
        table = "\n".join(l for l in section.splitlines() if l.startswith("|"))
        for driver in DRIVERS:
            self.assertIn(driver.id, table)


if __name__ == "__main__":
    unittest.main()
