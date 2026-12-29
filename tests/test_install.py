"""Exercise installer behavior against disposable homes, never the user's skills."""

import json
import shutil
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
            command = self.home / ".claude/commands" / f"{alias}.md"
            self.assertIn(f"`{target}`", command.read_text())
            self.assertIn("$ARGUMENTS", command.read_text())
            self.assertFalse((self.home / ".claude/skills" / alias).exists())
        self.assert_targets(".claude")
        self.run_installer("--agent", "claude", "--claude-aliases")
        self.run_installer("--agent", "claude", "--claude-aliases", "--install")

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_legacy_alias_is_reported_and_preserved(self):
        self.run_installer("--agent", "claude", "--install")
        old = self.home / ".claude/skills" / "audit"
        old.symlink_to(SOURCES["delivery-audit"], target_is_directory=True)
        self.assertIn("LEGACY ALIAS", self.run_installer("--agent", "claude", expected=1))
        self.run_installer("--agent", "claude", "--claude-aliases", "--install", expected=1)
        self.assertTrue(old.is_symlink())
        self.assertFalse((self.home / ".claude/commands/audit.md").exists())

    def test_existing_alias_command_is_preserved(self):
        command = self.home / ".claude/commands/backlog.md"
        command.parent.mkdir(parents=True)
        command.write_text("Personal command")
        self.run_installer("--agent", "claude", "--claude-aliases", "--install", expected=1)
        self.assertEqual(command.read_text(), "Personal command")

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

    def old_install(self, *names):
        """Link an earlier checkout the way earlier installs did, including ~/.codex/skills."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        old = Path(temp.name).resolve()
        shutil.copytree(ROOT / "skills", old / "skills")
        shutil.copytree(ROOT / "scripts", old / "scripts")
        # A 3.x copy also ships a skill this version dropped; upgrades must take its links away.
        (old / "skills/delivery-promote").mkdir()
        (old / "skills/delivery-promote/SKILL.md").write_text("---\nname: delivery-promote\n---\n")
        for folder in (".agents/skills", ".claude/skills", ".codex/skills"):
            (self.home / folder).mkdir(parents=True)
            for name in [*(names or SOURCES), "delivery-promote"]:
                (self.home / folder / name).symlink_to(old / "skills" / name, target_is_directory=True)
        return old

    def snapshot(self):
        found = {}
        for path in sorted(self.home.rglob("*")):
            name = path.relative_to(self.home).as_posix()
            if path.is_symlink():
                found[name] = ("link", str(path.readlink()))
            elif path.is_file() and not name.startswith(".adl/"):
                found[name] = ("file", path.read_text())
        return found

    def record(self):
        records = list((self.home / ".adl").glob("upgrade-*.json"))
        self.assertEqual(len(records), 1)
        return str(records[0])

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_moves_every_adl_link_and_alias_then_rolls_back(self):
        old = self.old_install("delivery-setup", "delivery-loop", "delivery-audit")
        skills = self.home / ".claude/skills"
        (skills / "audit").symlink_to(old / "skills/delivery-audit", target_is_directory=True)
        (skills / "mine").symlink_to(old / "skills/delivery-loop", target_is_directory=True)
        (skills / "unrelated").mkdir()
        custom = self.home / ".claude/commands/backlog.md"
        custom.parent.mkdir(parents=True)
        custom.write_text("Personal command")
        before = self.snapshot()
        self.run_installer("--upgrade", expected=1)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("REMOVE RETIRED", self.run_installer("--upgrade", "--install"))
        for folder in (".agents/skills", ".claude/skills", ".codex/skills"):
            self.assertFalse((self.home / folder / "delivery-promote").is_symlink(), folder)
            for path in (self.home / folder).iterdir():
                if path.is_symlink():
                    self.assertTrue(path.resolve().is_relative_to(ROOT), path)
        self.assertEqual(len(list((self.home / ".agents/skills").iterdir())), len(SOURCES))
        self.assertFalse((skills / "audit").is_symlink())
        self.assertIn("delivery-audit", (self.home / ".claude/commands/audit.md").read_text())
        self.assertEqual(custom.read_text(), "Personal command")
        self.assertTrue((skills / "unrelated").is_dir())
        self.assertIn("Upgrade complete", self.run_installer("--upgrade"))
        record = self.record()
        self.run_installer("--rollback", record, expected=1)
        self.run_installer("--rollback", record, "--install")
        self.assertEqual(self.snapshot(), before)

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_drops_a_retired_antigravity_entry_and_keeps_a_users_own_skill_of_that_name(self):
        old = self.old_install("delivery-setup")
        own = self.home / ".agents/skills/delivery-promote"
        own.unlink()
        own.mkdir()
        manifest = self.home / ".gemini/config/skills.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"entries": [{"path": str(old / "skills/delivery-promote")}]}))
        self.run_installer("--upgrade", "--install")
        self.assertTrue(own.is_dir() and not own.is_symlink())
        self.assertEqual(json.loads(manifest.read_text())["entries"], [])

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_removes_what_points_at_a_retired_skill_after_an_in_place_update(self):
        old = self.old_install("delivery-setup")
        manifest = self.home / ".gemini/config/skills.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"entries": [{"path": str(old / "skills/delivery-promote")}]}))
        shutil.rmtree(old / "skills/delivery-promote")  # what pulling or merging 4.0.0 does to the checkout
        elsewhere = self.home / ".agents/skills/mine"
        elsewhere.symlink_to(self.home / "gone/skills/delivery-promote", target_is_directory=True)
        before = self.snapshot()
        self.assertIn("REMOVE RETIRED", self.run_installer("--upgrade", expected=1))
        self.run_installer("--upgrade", "--install")
        for folder in (".agents/skills", ".claude/skills", ".codex/skills"):
            self.assertFalse((self.home / folder / "delivery-promote").is_symlink(), folder)
        self.assertEqual(json.loads(manifest.read_text())["entries"], [])
        self.assertTrue(elsewhere.is_symlink())  # nothing shows that a link outside any ADL checkout is ADL's
        self.run_installer("--rollback", self.record(), "--install")
        self.assertEqual(self.snapshot(), before)

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_changes_nothing_when_a_skill_slot_is_not_adl(self):
        self.old_install("delivery-setup")
        (self.home / ".agents/skills/delivery-docs").mkdir()
        (self.home / ".claude/skills/delivery-evals").symlink_to(self.home / "gone", target_is_directory=True)
        before = self.snapshot()
        output = self.run_installer("--upgrade", "--install", expected=1)
        self.assertEqual(output.count("BLOCKED "), 3)  # two entries and the closing instruction
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / ".adl").exists())

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_reports_unverified_old_codex_link_and_rollback_refuses_later_edits(self):
        self.old_install("delivery-setup")
        stray = self.home / ".codex/skills/delivery-audit"
        stray.symlink_to(self.home / "gone", target_is_directory=True)
        self.assertIn("Incomplete", self.run_installer("--upgrade", "--install", expected=1))
        self.assertEqual(stray.readlink(), self.home / "gone")
        changed = self.home / ".claude/skills/delivery-setup"
        changed.unlink()
        changed.write_text("edited later")
        before = self.snapshot()
        self.assertIn("CHANGED SINCE", self.run_installer("--rollback", self.record(), "--install", expected=1))
        self.assertEqual(self.snapshot(), before)

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_covers_antigravity_other_agents_and_new_folders(self):
        old = self.old_install("delivery-setup")
        folders = (".gemini/config/skills", ".gemini/antigravity/skills", ".futureagent/skills", ".config/newer/skills")
        for folder in folders:
            (self.home / folder).mkdir(parents=True)
            (self.home / folder / "delivery-loop").symlink_to(old / "skills/delivery-loop", target_is_directory=True)
        manifest = self.home / ".gemini/config/skills.json"
        manifest.write_text('{"entries": [{"path": "%s"}, {"path": "~/mine", "exclude": ["x"]}], "exclude": ["y"]}'
                            % (old / "skills").as_posix())
        (self.home / "mine").mkdir()
        before = self.snapshot()
        new_agent = self.home / "later/agent"
        output = self.run_installer("--upgrade", "--skills-dir", str(new_agent), "--install")
        self.assertIn("REWRITE", output)
        for folder in folders:
            self.assertEqual((self.home / folder / "delivery-loop").resolve(), SOURCES["delivery-loop"].resolve())
        self.assertEqual({p.name for p in new_agent.iterdir()}, set(SOURCES))
        data = json.loads(manifest.read_text())
        self.assertEqual(Path(data["entries"][0]["path"]), ROOT / "skills")
        self.assertEqual(data["entries"][1], {"path": "~/mine", "exclude": ["x"]})
        self.assertEqual(data["exclude"], ["y"])
        self.run_installer("--skills-dir", str(new_agent))
        self.run_installer("--rollback", self.record(), "--install")
        self.assertEqual(self.snapshot(), before)

    def run_stopped(self, victim, *args):
        """Run the installer, stopping it as it is about to rename the new entry over `victim`."""
        code = ("import os, runpy, sys\n"
                "script, victim = sys.argv[1:3]\n"
                "real = os.replace\n"
                "def stop(source, target):\n"
                "    if str(target).replace(os.sep, '/').endswith(victim): os._exit(99)\n"
                "    real(source, target)\n"
                "os.replace = stop\n"
                "sys.argv = [script, *sys.argv[3:]]\n"
                "runpy.run_path(script, run_name='__main__')\n")
        result = subprocess.run([sys.executable, "-c", code, str(INSTALLER), victim, "--home", str(self.home), *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 99, result.stdout + result.stderr)

    def stopped_setup(self):
        old = self.old_install("delivery-setup", "delivery-loop")
        manifest = self.home / ".gemini/config/skills.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"entries": [{"path": "%s"}]}' % (old / "skills").as_posix())
        return manifest

    def kept(self):
        return {name: value for name, value in self.snapshot().items() if not name.endswith(".adl-tmp")}

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_interrupted_upgrade_blocks_rerun_and_rolls_back(self):
        self.stopped_setup()
        before = self.snapshot()
        for victim in (".codex/skills/delivery-loop", ".gemini/config/skills.json"):
            with self.subTest(victim=victim):
                self.run_stopped(victim, "--upgrade", "--install")
                self.assertTrue((self.home / victim).exists(), "the old entry must survive the stop")
                record = max((self.home / ".adl").glob("upgrade-*.json"))
                self.assertIn("INTERRUPTED", self.run_installer("--upgrade", "--install", expected=1))
                self.run_installer("--rollback", str(record), "--install")
                self.assertEqual(self.kept(), before)

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_missing_entries_and_interrupted_rollback_are_recoverable(self):
        manifest = self.stopped_setup()
        before = self.snapshot()
        self.run_stopped(".codex/skills/delivery-loop", "--upgrade", "--install")
        (self.home / ".codex/skills/delivery-loop").unlink()  # the gap an older or Windows stop can leave
        manifest.unlink()
        record = self.record()
        self.assertIn("INTERRUPTED", self.run_installer("--upgrade", "--install", expected=1))
        self.run_stopped(".agents/skills/delivery-setup", "--rollback", record, "--install")
        self.assertIn("INTERRUPTED", self.run_installer("--upgrade", expected=1))
        self.run_installer("--rollback", record, "--install")
        self.assertEqual(self.kept(), before)
        self.assertIn("Upgrade complete", self.run_installer("--upgrade", "--install"))

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_moves_whole_folder_links_without_touching_the_old_copy(self):
        old = self.old_install()
        folders = [".agents/skills", ".claude/skills", ".codex/skills", ".gemini/config/skills", ".futureagent/skills"]
        later = self.home / "later/skills"
        for path in [*(self.home / f for f in folders), later]:
            if path.is_dir():
                shutil.rmtree(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(old / "skills", target_is_directory=True)
        before = self.snapshot()
        old_files = sorted(p.relative_to(old) for p in old.rglob("*"))
        output = self.run_installer("--upgrade", "--skills-dir", str(later), "--install")
        self.assertEqual(output.count("REPOINT FOLDER"), 6)
        for path in [*(self.home / f for f in folders), later]:
            self.assertEqual(path.resolve(), (ROOT / "skills").resolve(), path)
        self.assertEqual(sorted(p.relative_to(old) for p in old.rglob("*")), old_files)
        self.assertNotIn("BLOCKED", self.run_installer("--upgrade", "--skills-dir", str(later)))
        self.run_installer("--rollback", self.record(), "--install")
        self.assertEqual(self.snapshot(), before)

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_blocks_a_broken_skills_folder_link(self):
        folder = self.home / ".agents/skills"
        folder.parent.mkdir(parents=True)
        folder.symlink_to(self.home / "gone", target_is_directory=True)
        self.assertIn("BLOCKED", self.run_installer("--upgrade", "--install", expected=1))
        self.assertEqual(folder.readlink(), self.home / "gone")
        self.assertFalse((self.home / ".claude").exists())

    @unittest.skipIf(sys.platform == "win32", "Creating test symlinks may require Windows privileges")
    def test_upgrade_blocks_a_folder_link_that_holds_other_skills(self):
        old = self.old_install()
        (old / "skills/my-skill").mkdir()
        (old / "skills/my-skill/SKILL.md").write_text("mine")
        folder = self.home / ".claude/skills"
        shutil.rmtree(folder)
        folder.symlink_to(old / "skills", target_is_directory=True)
        before = self.snapshot()
        output = self.run_installer("--upgrade", "--install", expected=1)
        self.assertIn("also holds: my-skill", output)
        self.assertIn("Nothing changed", output)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((folder / "my-skill/SKILL.md").read_text(), "mine")
        folder.unlink()
        shutil.copytree(old / "skills/my-skill", folder / "my-skill")
        self.assertIn("Upgrade complete", self.run_installer("--upgrade", "--install"))
        self.assertEqual((folder / "my-skill/SKILL.md").read_text(), "mine")


if __name__ == "__main__":
    unittest.main()
