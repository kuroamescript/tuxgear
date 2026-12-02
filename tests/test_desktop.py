import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN_CATEGORIES = {"AudioVideo", "Audio", "Video", "Development", "Education", "Game",
                   "Graphics", "Network", "Office", "Science", "Settings", "System", "Utility"}


class DesktopTests(unittest.TestCase):
    def test_template_has_app_exec_and_single_main_category(self):
        lines = (ROOT / "packaging" / "tuxgear.desktop").read_text().splitlines()
        self.assertIn("Exec=tuxgear app", lines)
        cats = [c for c in dict(l.split("=", 1) for l in lines if "=" in l)["Categories"].split(";") if c]
        self.assertEqual(len([c for c in cats if c in MAIN_CATEGORIES]), 1)

    def test_install_script_writes_menu_entry_and_uninstall_removes_it(self):
        text = (ROOT / "install.sh").read_text()
        self.assertIn("applications/tuxgear.desktop", text)
        self.assertIn("packaging/tuxgear.desktop", text)
        self.assertIn('rm -f "$MENU"', text)
        self.assertFalse([l for l in text.splitlines() if "MENU" in l and "sudo" in l])
        self.assertEqual(subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode, 0)

    def test_readme_documents_app_command(self):
        self.assertIn("tuxgear app", (ROOT / "README.md").read_text())


# python3 makes a venv with a pip that does nothing; sudo does nothing. No pipx: the installer takes the venv path.
STUBS = {"sudo": "", "python3": 'if [ "$1" = -m ]; then mkdir -p "$3/bin" && printf "#!/bin/sh\\n" > "$3/bin/pip" '
                                '&& chmod +x "$3/bin/pip"; fi'}
TOOLS = ("cat", "chmod", "dirname", "grep", "ln", "mkdir", "readlink", "rm")


@unittest.skipIf(os.geteuid() == 0, "the installer refuses to run as root")
class InstallScriptTest(unittest.TestCase):
    """install.sh in a temporary HOME; PATH holds only the stubs and the few tools it needs."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.bin = Path(tmp.name) / "home", Path(tmp.name) / "bin"
        self.bin.mkdir()
        for name, body in STUBS.items():
            (self.bin / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.bin / name).chmod(0o755)
        for tool in TOOLS:
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.venv = self.home / ".local/share/tuxgear"
        self.link = self.home / ".local/bin/tuxgear"
        self.conf = self.home / ".config/pipewire/pipewire.conf.d/61-tuxgear-sound.conf"
        self.link.parent.mkdir(parents=True)

    def run_script(self, answers: str, *args: str) -> str:
        return subprocess.run([shutil.which("bash"), str(ROOT / "install.sh"), *args], input=answers, text=True,
                              capture_output=True, check=True,
                              env={"HOME": str(self.home), "PATH": str(self.bin)}).stdout

    def our_link(self):
        self.link.symlink_to(self.venv / "bin" / "tuxgear")

    def test_uninstall_removes_our_link_and_the_sound_setup(self):
        (self.venv / "bin").mkdir(parents=True)
        self.our_link()
        self.conf.parent.mkdir(parents=True)
        self.conf.write_text("conf")
        out = self.run_script("y\n" * 9, "--uninstall")
        self.assertTrue(out.startswith("Quit TuxGear first"))
        self.assertFalse(self.venv.exists() or self.link.is_symlink() or self.conf.exists())

    def test_uninstall_keeps_a_foreign_link_and_offers_our_dangling_one(self):
        self.venv.mkdir(parents=True)
        self.link.symlink_to(self.home / ".local/pipx/venvs/tuxgear/bin/tuxgear")
        self.run_script("y\n" * 9, "--uninstall")
        self.assertFalse(self.venv.exists())
        self.assertTrue(self.link.is_symlink())  # pipx's, not ours
        self.link.unlink()
        self.our_link()  # its venv is gone already
        self.run_script("y\n" * 9, "--uninstall")
        self.assertFalse(self.link.is_symlink())

    def test_install_replaces_a_foreign_tuxgear_only_after_asking(self):
        self.link.write_text("mine")
        self.run_script("n\n" * 9)
        self.assertEqual(self.link.read_text(), "mine")
        self.run_script("y\n" + "n\n" * 9)
        self.assertEqual(os.readlink(self.link), str(self.venv / "bin" / "tuxgear"))
        self.link.unlink()
        self.run_script("n\n" * 9)  # no link yet: made without a question
        self.assertEqual(os.readlink(self.link), str(self.venv / "bin" / "tuxgear"))


if __name__ == "__main__":
    unittest.main()
