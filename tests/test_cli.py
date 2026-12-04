import builtins
import contextlib
import io
import json
import logging
import os
import pathlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tuxgear import __version__, cli
from tuxgear.headsetcontrol import HC
from tuxgear.hidraw import list_hidraw
from tuxgear.model import Battery, Reading, Tier
from tuxgear.probe import probe_text
from tests.test_core import add_a50x, add_hidraw


def run(argv, readings):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch("tuxgear.core.scan", return_value=readings) as scan, \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue(), scan


A50X = Reading("A50 X", 0x046D, 0x0B0B, Tier.VERIFIED, "astro_a50x", "ok", Battery(94, False))


class CliTest(unittest.TestCase):
    def test_json_empty_list(self):
        code, out, _, _ = run(["--json"], [])
        self.assertEqual((code, json.loads(out)), (0, []))

    def test_json_a50x(self):
        _, out, _, _ = run(["--json"], [A50X])
        self.assertEqual(json.loads(out), [A50X.to_dict()])

    def test_json_has_no_unit_id(self):
        r = Reading("M", 1, 2, Tier.REPORTED, "hidpp", "ok", Battery(50, True), "1A2B3C4D")
        _, out, _, _ = run(["--json"], [r])
        self.assertNotIn("1A2B3C4D", out)
        self.assertNotIn("unit_id", out)

    def test_text_line_format(self):
        _, out, _, _ = run([], [A50X])
        self.assertEqual(out, "A50 X: 94 % (verified, astro_a50x)\n")

    def test_text_charging_and_approximate(self):
        r = Reading("M", 1, 2, Tier.REPORTED, "hidpp", "ok", Battery(50, True, True))
        _, out, _, _ = run([], [r])
        self.assertEqual(out, "M: ~50 % (charging) (reported, hidpp)\n")

    def test_status_text_when_no_response(self):
        r = Reading("A50 X", 1, 2, Tier.VERIFIED, "astro_a50x", "no_response", None)
        _, out, _, _ = run([], [r])
        self.assertEqual(out, "A50 X: no response (verified, astro_a50x)\n")

    def test_status_text_for_headsetcontrol_states(self):
        for status, text in (("no_battery", "no battery reported"), ("charging", "charging (level not reported)")):
            r = Reading("G535", 1, 2, Tier.DOCUMENTED, "headsetcontrol", status, None)
            _, out, _, _ = run([], [r])
            self.assertEqual(out, f"G535: {text} (documented, headsetcontrol)\n")

    def test_experimental_flag_passed(self):
        *_, scan = run(["--experimental"], [])
        scan.assert_called_once_with(experimental=True, hc=HC)

    def test_experimental_help_names_mouse_settings(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["--help"])
        self.assertIn("changing settings on mice not yet verified", " ".join(out.getvalue().split()))

    def test_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            cli.main(["--version"])
        self.assertEqual((cm.exception.code, out.getvalue()), (0, f"tuxgear {__version__}\n"))

    def test_debug_log_enabled_by_env(self):
        with mock.patch.dict(os.environ, {"TUXGEAR_DEBUG": "1"}), \
                mock.patch("logging.basicConfig") as basic:
            run([], [])
        basic.assert_called_once_with(level=logging.DEBUG)

    def test_debug_log_off_by_default(self):
        env = {k: v for k, v in os.environ.items() if k != "TUXGEAR_DEBUG"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("logging.basicConfig") as basic:
            run([], [])
        basic.assert_not_called()

    def test_tray_and_app_missing_return_1(self):
        for command in ("tray", "app"):
            err = io.StringIO()
            with self.subTest(command=command), mock.patch.dict(sys.modules, {"tuxgear.app": None}), \
                    contextlib.redirect_stderr(err):
                self.assertEqual(cli.main([command]), 1)
                self.assertIn("tuxgear: the tray needs PyQt6 (pip install 'tuxgear[tray]')", err.getvalue())

    def test_tray_calls_run_app_without_window(self):
        fake = mock.MagicMock()
        fake.run_app.return_value = 0
        with mock.patch.dict(sys.modules, {"tuxgear.app": fake}):
            self.assertEqual(cli.main(["--experimental", "tray"]), 0)
        fake.run_app.assert_called_once_with(True, show_window=False)

    def test_app_calls_run_app_with_window(self):
        fake = mock.MagicMock()
        fake.run_app.return_value = 0
        with mock.patch.dict(sys.modules, {"tuxgear.app": fake}):
            self.assertEqual(cli.main(["app"]), 0)
        fake.run_app.assert_called_once_with(False, show_window=True)


class ProbeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        add_a50x(self.root)
        add_hidraw(self.root, 1, "usb1/1-3/0003:1234:0001.0001", 0x1234, 0x1, "Other")

    def test_probe_text_contains_ids_and_descriptor_hex(self):
        text = probe_text(list_hidraw(self.root))
        for part in ("/dev/hidraw0", "046d:0b0b", "Logitech A50 X", "0xff32", "[2]",
                     "06 32 ff 85 02"):
            self.assertIn(part, text)
        self.assertNotIn("Other", text)
        self.assertTrue(text.rstrip().endswith("Paste this output into a GitHub issue to get your device supported."))

    def test_probe_names_headsetcontrol(self):
        infos = list_hidraw(self.root)
        self.assertIn("HeadsetControl: not installed", probe_text(infos, headsetcontrol="not installed"))
        self.assertNotIn("HeadsetControl", probe_text(infos))

    def test_probe_opens_no_device_node_and_only_reads(self):
        infos = list_hidraw(self.root)
        opened = []  # (path, mode or flags) of every open, whichever API probe uses
        real_open, real_os_open = builtins.open, os.open
        real_path_open, real_read_bytes = pathlib.Path.open, pathlib.Path.read_bytes

        def record(path, mode):
            opened.append((str(path), mode))
            if str(path).startswith("/dev/"):  # never touch real hardware from a test
                raise PermissionError(f"test refused to open {path}")

        def rec_open(file, mode="r", *a, **k):
            record(file, mode)
            return real_open(file, mode, *a, **k)

        def rec_os_open(path, flags, *a, **k):
            record(path, flags)
            return real_os_open(path, flags, *a, **k)

        def rec_path_open(self, mode="r", *a, **k):
            record(self, mode)
            return real_path_open(self, mode, *a, **k)

        def rec_read_bytes(self):
            record(self, "rb")
            return real_read_bytes(self)

        with mock.patch("builtins.open", rec_open), mock.patch("io.open", rec_open), \
                mock.patch("os.open", rec_os_open), mock.patch.object(pathlib.Path, "open", rec_path_open), \
                mock.patch.object(pathlib.Path, "read_bytes", rec_read_bytes):
            probe_text(infos)
        self.assertTrue(opened)  # the recorder sees the descriptor reads
        for path, mode in opened:
            self.assertFalse(path.startswith("/dev/"), path)
            if isinstance(mode, int):
                self.assertFalse(mode & (os.O_WRONLY | os.O_RDWR), path)
            else:
                self.assertFalse(set(mode) & set("wax+"), path)


if __name__ == "__main__":
    unittest.main()
