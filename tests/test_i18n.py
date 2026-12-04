import ast
import unittest
from pathlib import Path

from tuxgear.i18n import STRINGS, tr

SRC = Path(__file__).resolve().parent.parent / "src"


class I18nTest(unittest.TestCase):
    def test_every_ui_string_has_german(self):
        keys = set()
        for path in SRC.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr"
                        and node.args and isinstance(node.args[0], ast.Constant)):
                    keys.add(node.args[0].value)
        self.assertTrue(keys)
        self.assertEqual(sorted(k for k in keys if k not in STRINGS), [])

    def test_old_wording_is_gone(self):
        # the window, the tray and the mouse lines say "Allow changes on untested devices" and "Search again", and
        # the problem lines use the labels' words ("Abhebehöhe", "Tasten")
        for english, german in STRINGS.items():
            self.assertNotIn("Experimental drivers", english)
            self.assertNotIn("Experimentelle Treiber", german)
            self.assertNotEqual(english, "Refresh")
            self.assertNotIn("Aktualisieren", german)
            self.assertNotIn("Lift-off", german)
            self.assertNotIn("Analog-Tasten", german)
            self.assertNotIn("Analog buttons", english)
        self.assertEqual(tr('Changing settings on this mouse needs "Allow changes on untested devices".', "de"),
                         "Zum Ändern der Einstellungen dieser Maus „Ungetestete Geräte ändern erlauben“ einschalten.")

    def test_german_and_fallbacks(self):
        self.assertEqual(tr("Quit", "de"), "Beenden")
        self.assertEqual(tr("Quit", "en"), "Quit")
        self.assertEqual(tr("unknown text", "de"), "unknown text")

    def test_language_from_environment(self):
        from unittest import mock
        with mock.patch.dict("os.environ", {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "de_DE.UTF-8"}):
            self.assertEqual(tr("Quit"), "Beenden")
        with mock.patch.dict("os.environ", {"LC_ALL": "en_US.UTF-8", "LANG": "de_DE.UTF-8"}):
            self.assertEqual(tr("Quit"), "Quit")

    def test_set_language_overrides_environment(self):
        from unittest import mock
        from tuxgear import i18n
        self.addCleanup(i18n.set_language, None)
        with mock.patch.dict("os.environ", {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "de_DE.UTF-8"}):
            i18n.set_language("en")
            self.assertEqual(tr("Quit"), "Quit")
            self.assertEqual(i18n.language(), "en")
            i18n.set_language(None)
            self.assertEqual(tr("Quit"), "Beenden")

    def test_system_language_reads_environment(self):
        from unittest import mock
        from tuxgear import i18n
        with mock.patch.dict("os.environ", {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "en_US.UTF-8"}):
            self.assertEqual(i18n.system_language(), "en")
        with mock.patch.dict("os.environ", {"LC_ALL": "fr_FR.UTF-8"}):
            self.assertEqual(i18n.system_language(), "en")  # no French: English is what shows
        with mock.patch.dict("os.environ", {"LC_ALL": "de_AT.UTF-8"}):
            self.assertEqual(i18n.system_language(), "de")
