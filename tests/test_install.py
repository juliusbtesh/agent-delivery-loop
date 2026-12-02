"""Exercise installer behavior against disposable homes, never the user's skills."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install.py"
SOURCES = {p.name: p for p in (ROOT / "skills").iterdir() if (p / "SKILL.md").is_file()}


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def run_installer(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(INSTALLER), "--home", str(self.home), *args],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout

    def assert_targets(self, agent_path):
        folder = self.home / agent_path / "skills"
        self.assertEqual({p.name for p in folder.iterdir()}, set(SOURCES))
        for name, source in SOURCES.items():
            self.assertEqual((folder / name).resolve(), source.resolve())

    def test_check_does_not_create_and_install_is_idempotent(self):
        self.run_installer(expected=1)
        self.assertEqual(list(self.home.iterdir()), [])
        self.run_installer("--install")
        self.assert_targets(".agents")
        self.assert_targets(".claude")
        self.run_installer("--install")
        self.run_installer()
        self.assert_targets(".agents")
        self.assert_targets(".claude")

    def test_agent_selection_and_optional_aliases(self):
        self.run_installer("--agent", "claude", "--claude-aliases", "--install")
        self.assertFalse((self.home / ".agents").exists())
        for alias, target in {"backlog": "delivery-backlog", "implement": "delivery-implement", "audit": "delivery-audit"}.items():
            self.assertEqual((self.home / ".claude/skills" / alias).resolve(), SOURCES[target].resolve())

    def test_existing_directory_and_file_are_preserved(self):
        folder = self.home / ".agents/skills"
        existing = folder / "delivery-docs"
        existing.mkdir(parents=True)
        marker = existing / "owner.txt"
        marker.write_text("owner content")
        other = folder / "delivery-diagrams"
        other.write_text("existing file")
        self.run_installer("--agent", "codex", "--install", expected=1)
        self.assertEqual(marker.read_text(), "owner content")
        self.assertEqual(other.read_text(), "existing file")

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_wrong_and_broken_links_are_preserved(self):
        folder = self.home / ".agents/skills"
        folder.mkdir(parents=True)
        wrong = folder / "delivery-docs"
        wrong.symlink_to(SOURCES["delivery-audit"], target_is_directory=True)
        broken = folder / "delivery-diagrams"
        missing = self.home / "missing"
        broken.symlink_to(missing, target_is_directory=True)
        self.run_installer("--agent", "codex", "--install", expected=1)
        self.assertEqual(wrong.resolve(), SOURCES["delivery-audit"].resolve())
        self.assertEqual(broken.readlink(), missing)


if __name__ == "__main__":
    unittest.main()
