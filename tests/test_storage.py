import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "remind-me-again/scripts"))
import autosave
import migrate_storage
import retrieval
import rollup
from save_summary import save_summary
from storage import project_directory


SESSION = "12345678-1234-1234-1234-123456789abc"


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name).resolve()
        self.repo = self.home / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.nested = self.repo / "nested"
        self.nested.mkdir()
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        environment = patch.dict(os.environ, {"COPILOT_HOME": str(self.home / ".copilot")})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("REMIND_ME_AGAIN_STORAGE", None)

    def test_default_is_shared_and_git_ignored(self):
        destination = save_summary(self.nested, SESSION, "2026-10-23", "Progress.")
        self.assertEqual(destination, self.repo / ".remind-me-again/raw summaries/2026-10-23.md")
        self.assertEqual(project_directory(self.repo)[1], project_directory(self.nested)[1])
        ignored = subprocess.run(
            ["git", "-C", str(self.repo), "check-ignore", "-q", str(destination)],
        )
        self.assertEqual(ignored.returncode, 0)
        status = subprocess.run(
            ["git", "-C", str(self.repo), "status", "--porcelain"],
            text=True, capture_output=True, check=True,
        )
        self.assertNotIn(".remind-me-again", status.stdout)

    def test_repository_configuration_is_used_by_nested_directories(self):
        location = self.home / "custom"
        autosave.configure_storage(self.repo, str(location))
        destination = save_summary(self.nested, SESSION, "2026-10-23", "Custom.")
        self.assertEqual(destination.parent.parent, location)
        config = json.loads((self.repo / ".github/session-info.json").read_text())
        self.assertEqual(config["storage_directory"], str(location))

    def test_nonrepository_requires_explicit_location(self):
        with self.assertRaisesRegex(ValueError, "REMIND_ME_AGAIN_STORAGE"):
            project_directory(self.home)
        with patch.dict(os.environ, {"REMIND_ME_AGAIN_STORAGE": str(self.home / "custom")}):
            self.assertEqual(project_directory(self.home)[1], self.home / "custom")

    def test_existing_unignored_files_are_not_silently_hidden(self):
        directory = self.repo / ".remind-me-again"
        directory.mkdir()
        (directory / "user-file").write_text("Leave visible.")
        with self.assertRaisesRegex(ValueError, "not Git-ignored"):
            save_summary(self.repo, SESSION, "2026-10-23", "Progress.")
        self.assertFalse((directory / ".gitignore").exists())

    def test_migration_combines_histories_and_coverage_without_touching_originals(self):
        first = self.home / ".copilot/session-info/repo"
        second = first / "nested"
        other = "87654321-4321-4321-4321-cba987654321"

        def block(session, saved, body):
            return (f"## Session {session}\n\n- Saved: {saved}\n"
                    f"- Session ID: `{session}`\n- Resume: `copilot --resume={session}`\n\n"
                    f"{body}\n")

        old = block(SESSION, "2026-10-23T10:00:00+00:00", "Older version.")
        new = block(SESSION, "2026-10-23T11:00:00+00:00", "Newer version.")
        extra = block(other, "2026-10-23T11:00:00+00:00", "Other session.")
        for source, text, summary in (
            (first, old, "First synthesis."),
            (second, new + "\n---\n\n" + extra, "Second synthesis."),
        ):
            raw_dir = source / "raw summaries"
            raw_dir.mkdir(parents=True)
            (raw_dir / "2026-10-23.md").write_text(text)
            blocks = text.split("\n\n---\n\n")
            plan = {
                "date": "2026-10-24",
                "sources": {"2026-10-23.md": {
                    "blocks": [rollup.digest(b.encode()) for b in blocks],
                }},
                "sessions": [{"date": "2026-10-23", "id": SESSION}],
            }
            (source / "rollup").mkdir()
            (source / "rollup/2026-10-24.md").write_text(rollup.render_rollup(plan, summary))
        originals = {p: p.read_bytes() for p in first.rglob("*.md")}
        with self.assertRaisesRegex(ValueError, "Stop all writers"):
            migrate_storage.migrate(self.repo)
        self.assertEqual(migrate_storage.migrate(self.repo, True), 2)
        output = retrieval.retrieve(self.repo, all_history=True)
        self.assertIn("First synthesis.", output)
        self.assertIn("Second synthesis.", output)
        merged = self.repo / ".remind-me-again/raw summaries/2026-10-23.md"
        self.assertIn("Newer version.", merged.read_text())
        self.assertIn("Other session.", merged.read_text())
        self.assertNotIn("Older version.", merged.read_text())
        self.assertEqual(rollup.prepare(self.repo, "2026-10-25")["pending"], [])
        self.assertEqual(migrate_storage.migrate(self.repo, True), 0)
        self.assertEqual(originals, {p: p.read_bytes() for p in first.rglob("*.md")})

        (first / "raw summaries/2026-10-23.md").write_text(old + "Changed.")
        with self.assertRaisesRegex(ValueError, "Previously migrated history has changed"):
            migrate_storage.migrate(self.repo, True)

    def test_conflicting_equal_timestamp_stops_without_writing(self):
        first = self.home / ".copilot/session-info/repo"
        second = first / "nested"
        for source, body in ((first, "first"), (second, "second")):
            (source / "raw summaries").mkdir(parents=True)
            (source / "raw summaries/2026-10-23.md").write_text(
                f"## Session {SESSION}\n\n- Saved: 2026-10-23T10:00:00+00:00\n\n{body}\n"
            )
        with self.assertRaisesRegex(ValueError, "equal timestamps"):
            migrate_storage.migrate(self.repo, True)
        self.assertFalse((self.repo / ".remind-me-again").exists())

    def test_migration_rolls_back_existing_destination_on_write_failure(self):
        destination = save_summary(self.repo, SESSION, "2026-10-23", "Existing.")
        original = destination.read_bytes()
        source = self.home / ".copilot/session-info/repo"
        raw = source / "raw summaries/2026-10-23.md"
        raw.parent.mkdir(parents=True)
        raw.write_text(
            "## Session 87654321-4321-4321-4321-cba987654321\n\n"
            "- Saved: 2026-10-23T10:00:00+00:00\n\nLegacy.\n"
        )
        real_replace = os.replace
        calls = 0

        def fail_second(source_path, target_path):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated failure")
            return real_replace(source_path, target_path)

        with patch.object(migrate_storage.os, "replace", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "Rollback errors: none"):
                migrate_storage.migrate(self.repo, True)
        self.assertEqual(destination.read_bytes(), original)
        self.assertTrue(raw.exists())
        self.assertFalse((self.repo / ".remind-me-again/.migration.json").exists())

    def test_migration_merges_with_existing_destination_and_leaves_new_raw_uncovered(self):
        destination = save_summary(self.repo, SESSION, "2026-10-23", "Existing.")
        source = self.home / ".copilot/session-info/repo"
        raw = source / "raw summaries/2026-10-23.md"
        raw.parent.mkdir(parents=True)
        raw.write_text(
            "## Session 87654321-4321-4321-4321-cba987654321\n\n"
            "- Saved: 2026-10-23T10:00:00+00:00\n\nLegacy.\n"
        )
        self.assertEqual(migrate_storage.migrate(self.repo, True), 1)
        self.assertIn("Existing.", destination.read_text())
        self.assertIn("Legacy.", destination.read_text())
        pending = rollup.prepare(self.repo, "2026-10-25")["pending"]
        self.assertIn("Legacy.", pending[0]["text"])
        self.assertIn("Existing.", pending[0]["text"])
        backups = list((self.repo / ".remind-me-again/.migration-backups").glob("*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("Existing.", (backups[0] / "raw summaries/2026-10-23.md").read_text())

    def test_migration_keeps_unrolled_other_project_block_uncovered(self):
        first = self.home / ".copilot/session-info/repo"
        second = first / "nested"
        covered = f"## Session {SESSION}\n\n- Saved: 2026-10-23T10:00:00+00:00\n\nCovered.\n"
        pending = (
            "## Session 87654321-4321-4321-4321-cba987654321\n\n"
            "- Saved: 2026-10-23T11:00:00+00:00\n\nStill pending.\n"
        )
        for source, text in ((first, covered), (second, pending)):
            (source / "raw summaries").mkdir(parents=True)
            (source / "raw summaries/2026-10-23.md").write_text(text)
        (first / "rollup").mkdir()
        plan = {
            "date": "2026-10-24",
            "sources": {"2026-10-23.md": {"blocks": [rollup.digest(covered.encode())]}},
            "sessions": [{"date": "2026-10-23", "id": SESSION}],
        }
        (first / "rollup/2026-10-24.md").write_text(rollup.render_rollup(plan, "Synthesis."))
        migrate_storage.migrate(self.repo, True)
        uncovered = rollup.prepare(self.repo, "2026-10-25")["pending"]
        self.assertIn("Still pending.", uncovered[0]["text"])
        self.assertNotIn("Covered.", uncovered[0]["text"])

    def test_migration_cli_requires_offline_confirmation(self):
        result = subprocess.run(
            [sys.executable, "-B", migrate_storage.__file__, "--cwd", str(self.repo)],
            text=True, capture_output=True, env=dict(os.environ, HOME=str(self.home)),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Stop all writers", result.stderr)
        result = subprocess.run(
            [sys.executable, "-B", migrate_storage.__file__, "--cwd", str(self.repo),
             "--confirm-offline"],
            text=True, capture_output=True, env=dict(os.environ, HOME=str(self.home)),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Migrated 0", result.stdout)

    def test_missing_legacy_directory_is_reported_without_moving_data(self):
        source = self.home / ".copilot/session-info/repo/deleted"
        (source / "raw summaries").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "missing legacy working directory"):
            migrate_storage.migrate(self.repo, True)
        self.assertTrue(source.exists())

    def test_inaccessible_legacy_tree_is_an_explicit_failure(self):
        source = self.home / ".copilot/session-info/repo"
        source.mkdir(parents=True)

        def inaccessible(base, *, followlinks, onerror):
            onerror(PermissionError("cannot read legacy history"))
            return iter(())

        with patch.object(migrate_storage.os, "walk", side_effect=inaccessible):
            with self.assertRaisesRegex(PermissionError, "cannot read legacy history"):
                migrate_storage.migrate(self.repo, True)
        self.assertFalse((self.repo / ".remind-me-again").exists())

    def test_invalid_legacy_paths_are_reported(self):
        source = self.home / ".copilot/session-info/repo"
        source.parent.mkdir(parents=True)
        source.symlink_to(self.home / "missing", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            migrate_storage.migrate(self.repo, True)
        source.unlink()
        source.write_text("not a directory")
        with self.assertRaisesRegex(ValueError, "not a directory"):
            migrate_storage.migrate(self.repo, True)
        source.unlink()
        source.mkdir()
        (source / "raw summaries").write_text("not a directory")
        with self.assertRaisesRegex(ValueError, "not a directory"):
            migrate_storage.migrate(self.repo, True)

    def test_migration_rejects_destination_inside_legacy_tree(self):
        source = self.home / ".copilot/session-info/repo"
        (source / "raw summaries").mkdir(parents=True)
        autosave.configure_storage(self.repo, source / "other")
        with self.assertRaisesRegex(ValueError, "inside legacy storage"):
            migrate_storage.migrate(self.repo, True)
        self.assertFalse((source / "other").exists())

    def test_legacy_rollup_with_missing_raw_file_is_rejected(self):
        source = self.home / ".copilot/session-info/repo"
        (source / "rollup").mkdir(parents=True)
        plan = {
            "date": "2026-10-24",
            "sources": {"2026-10-23.md": {"blocks": ["a" * 64]}},
            "sessions": [],
        }
        (source / "rollup/2026-10-24.md").write_text(
            rollup.render_rollup(plan, "Synthesis.")
        )
        with self.assertRaisesRegex(ValueError, "raw file is missing"):
            migrate_storage.migrate(self.repo, True)
        self.assertFalse((self.repo / ".remind-me-again").exists())

    def test_existing_tracked_storage_is_not_used(self):
        directory = self.repo / ".remind-me-again"
        directory.mkdir()
        (directory / "tracked").write_text("tracked")
        subprocess.run(["git", "-C", str(self.repo), "add", ".remind-me-again/tracked"], check=True)
        with self.assertRaisesRegex(ValueError, "tracked files"):
            save_summary(self.repo, SESSION, "2026-10-23", "Progress.")
        self.assertFalse((directory / "raw summaries").exists())

    def test_invalid_configuration_does_not_change_existing_settings(self):
        path = self.repo / ".github/session-info.json"
        autosave.configure("repo", "on", self.repo)
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "absolute"):
            autosave.configure_storage(self.repo, "relative")
        for unsafe in (self.repo, self.repo / ".git", self.repo / ".git/notes"):
            with self.subTest(path=unsafe):
                with self.assertRaisesRegex(ValueError, "repository root or Git metadata"):
                    autosave.configure_storage(self.repo, unsafe)
        self.assertEqual(path.read_bytes(), original)
        path.write_text('{"version":1,"storage_directory":123}')
        with self.assertRaisesRegex(ValueError, "non-empty absolute"):
            project_directory(self.repo)
