import re
import unittest
from pathlib import Path

from tuxgear.controls.astro_a50x import WRITE_ALLOWED as HEADSET_WRITE_ALLOWED
from tuxgear.controls.hidpp_mouse import WRITE_ALLOWED

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class DocsTest(unittest.TestCase):
    def test_security_lists_every_allowed_write(self):
        text = read("SECURITY.md")
        for feature in {f for f, _ in WRITE_ALLOWED}:
            self.assertIn(f"0x{feature:04X}", text)

    def test_security_table_lists_exactly_the_allowed_writes(self):
        rows = re.findall(r"^\| (0x[0-9A-F]{4}) \|", read("SECURITY.md"), re.M)
        self.assertEqual(sorted(rows), sorted({f"0x{f:04X}" for f, _ in WRITE_ALLOWED}))

    def test_security_lists_every_headset_command(self):
        text = read("SECURITY.md")
        for cmd in HEADSET_WRITE_ALLOWED:
            self.assertIn(f"`0x{cmd:02X}`", text)

    def test_security_headset_never_written_in_background(self):
        self.assertIn("The headset is never written in the background", read("SECURITY.md"))

    def test_security_no_longer_claims_read_only(self):
        old = ("read-only by design", "read only for now", "only reads", "never changes a setting",
               "changes no device setting")
        for name in ("SECURITY.md", "README.md"):
            text = read(name).lower()
            for phrase in old:
                self.assertNotIn(phrase, text, name)

    def test_security_states_when_it_writes(self):
        text = read("SECURITY.md")
        self.assertIn("when the mouse connects or TuxGear starts", text)
        self.assertIn("0x8100", text)
        self.assertIn("never written", text.lower())
        self.assertIn("0x1802", text)
        self.assertRegex(text, r"0x8100 functions 6, 7 and 8")

    def test_readme_mentions_mouse_profile_way_back(self):
        text = read("README.md")
        self.assertIn("Mouse profile", text)
        self.assertIn("Solaar", text)
        self.assertIn("profiles.json", text)

    def test_changelog_first_release_lists_writes_and_security(self):
        text = read("CHANGELOG.md")
        first = re.search(r"## \[0\.1\.0\][^\n]*\n(.*?)(?=\n## \[|\Z)", text, re.S).group(1)
        self.assertIn("### Changed", first)
        self.assertIn("### Security", first)

    def test_security_names_sound_conf_and_restart_command(self):
        text = read("SECURITY.md")
        self.assertIn("61-tuxgear-sound.conf", text)
        self.assertIn("systemctl --user restart pipewire pipewire-pulse wireplumber", text)

    def test_docs_have_no_em_dash(self):
        for name in ("SECURITY.md", "README.md", "CHANGELOG.md"):
            self.assertNotIn("—", read(name), name)


if __name__ == "__main__":
    unittest.main()
