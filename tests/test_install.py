import importlib.util
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("installer", ROOT / "install.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.skills = Path(temporary.name) / "skills"

    def test_install_copies_all_helpers_without_enabling_hooks(self):
        destination = installer.install(ROOT, self.skills)
        for script in (ROOT / "remind-me-again/scripts").glob("*.py"):
            self.assertEqual(
                (destination / "scripts" / script.name).read_bytes(),
                script.read_bytes(),
            )
        self.assertTrue((destination / "SKILL.md").is_file())
        self.assertFalse((destination / ".DS_Store").exists())
        self.assertFalse((self.skills.parent / "hooks").exists())

    def test_existing_install_requires_explicit_update(self):
        destination = installer.install(ROOT, self.skills)
        with self.assertRaisesRegex(ValueError, "update"):
            installer.install(ROOT, self.skills)
        self.assertEqual(installer.install(ROOT, self.skills, update=True), destination)

    def test_update_accepts_previous_install_without_migration_helper(self):
        destination = installer.install(ROOT, self.skills)
        helper = destination / "scripts/migrate_storage.py"
        helper.unlink()
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        del manifest["files"]["scripts/migrate_storage.py"]
        manifest_path.write_text(json.dumps(manifest))
        installer.install(ROOT, self.skills, update=True)
        self.assertTrue(helper.is_file())

    def test_update_accepts_previous_install_without_shell_wrapper(self):
        destination = installer.install(ROOT, self.skills)
        helper = destination / "scripts/copilot-wrapper.sh"
        helper.unlink()
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        del manifest["files"]["scripts/copilot-wrapper.sh"]
        manifest_path.write_text(json.dumps(manifest))
        installer.install(ROOT, self.skills, update=True)
        self.assertTrue(helper.is_file())

    def test_update_accepts_previous_install_without_launcher_guard(self):
        destination = installer.install(ROOT, self.skills)
        helper = destination / "scripts/launcher_guard.py"
        helper.unlink()
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        del manifest["files"]["scripts/launcher_guard.py"]
        manifest_path.write_text(json.dumps(manifest))
        installer.install(ROOT, self.skills, update=True)
        self.assertTrue(helper.is_file())

    def test_update_accepts_previous_install_without_launcher(self):
        destination = installer.install(ROOT, self.skills)
        helper = destination / "scripts/launcher.py"
        helper.unlink()
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        del manifest["files"]["scripts/launcher.py"]
        manifest_path.write_text(json.dumps(manifest))
        installer.install(ROOT, self.skills, update=True)
        self.assertTrue(helper.is_file())

    def test_update_accepts_install_before_all_optional_helpers(self):
        destination = installer.install(ROOT, self.skills)
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        for name in (
            "scripts/migrate_storage.py", "scripts/launcher_guard.py",
            "scripts/launcher.py",
        ):
            (destination / name).unlink()
            del manifest["files"][name]
        manifest_path.write_text(json.dumps(manifest))
        installer.install(ROOT, self.skills, update=True)
        self.assertTrue((destination / "scripts/launcher.py").is_file())
        self.assertTrue((destination / "scripts/launcher_guard.py").is_file())
        self.assertTrue((destination / "scripts/migrate_storage.py").is_file())

    def test_update_accepts_older_install_without_either_helper(self):
        destination = installer.install(ROOT, self.skills)
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        for name in ("scripts/migrate_storage.py", "scripts/launcher_guard.py"):
            (destination / name).unlink()
            del manifest["files"][name]
        manifest_path.write_text(json.dumps(manifest))
        installer.install(ROOT, self.skills, update=True)
        self.assertTrue((destination / "scripts/migrate_storage.py").is_file())
        self.assertTrue((destination / "scripts/launcher_guard.py").is_file())

    def test_update_rejects_incomplete_manifest_without_modifying_install(self):
        destination = installer.install(ROOT, self.skills)
        (destination / "scripts/checkpoint_mcp.py").unlink()
        (destination / "scripts/setup_mcp.py").unlink()
        manifest_path = destination / installer.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        del manifest["files"]["scripts/checkpoint_mcp.py"]
        del manifest["files"]["scripts/setup_mcp.py"]
        manifest_path.write_text(json.dumps(manifest))
        original = manifest_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "invalid managed-install manifest"):
            installer.install(ROOT, self.skills, update=True)
        self.assertFalse((destination / "scripts/checkpoint_mcp.py").exists())
        self.assertEqual(manifest_path.read_bytes(), original)

    def test_update_and_uninstall_refuse_modified_or_unowned_install(self):
        destination = installer.install(ROOT, self.skills)
        script = destination / "scripts/storage.py"
        script.write_text("local changes")
        for action in (
            lambda: installer.install(ROOT, self.skills, update=True),
            lambda: installer.uninstall(self.skills),
        ):
            with self.assertRaisesRegex(ValueError, "changed"):
                action()
            self.assertEqual(script.read_text(), "local changes")
        (destination / installer.MANIFEST).unlink()
        with self.assertRaisesRegex(ValueError, "managed"):
            installer.uninstall(self.skills, cwd=self.skills.parent)

    def test_uninstall_removes_only_owned_skill_and_preserves_summaries(self):
        destination = installer.install(ROOT, self.skills)
        summaries = self.skills.parent / "session-info"
        summaries.mkdir()
        (summaries / "saved.md").write_text("Keep this.")
        installer.uninstall(self.skills, cwd=self.skills.parent)
        self.assertFalse(destination.exists())
        self.assertEqual((summaries / "saved.md").read_text(), "Keep this.")

    def test_symlink_install_is_not_replaced_or_deleted(self):
        self.skills.mkdir()
        destination = self.skills / "remind-me-again"
        destination.symlink_to(ROOT / "remind-me-again", target_is_directory=True)
        for action in (
            lambda: installer.install(ROOT, self.skills, update=True),
            lambda: installer.uninstall(self.skills),
        ):
            with self.assertRaisesRegex(ValueError, "symbolic"):
                action()
        self.assertTrue(destination.is_symlink())

    def test_cli_uninstall_cleans_setup_and_dry_run_preserves_install(self):
        repo = self.skills.parent / "project"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        destination = installer.install(ROOT, self.skills)
        environment = dict(os.environ, HOME=str(self.skills.parent),
                           COPILOT_HOME=str(self.skills.parent / ".copilot"),
                           PYTHONDONTWRITEBYTECODE="1")
        subprocess.run(
            [sys.executable, "-B", str(destination / "scripts/setup_mcp.py"),
             "--cwd", str(repo), "--approve"],
            env=environment, check=True, capture_output=True, text=True,
        )
        command = [
            sys.executable, "-B", str(ROOT / "install.py"), "--uninstall",
            "--skills-dir", str(self.skills), "--cwd", str(repo),
        ]
        mcp = (repo / ".mcp.json").read_bytes()
        subprocess.run(command + ["--dry-run"], env=environment, check=True, capture_output=True)
        self.assertTrue(destination.is_dir())
        self.assertEqual((repo / ".mcp.json").read_bytes(), mcp)
        subprocess.run(command, env=environment, check=True, capture_output=True)
        self.assertFalse(destination.exists())
        self.assertFalse((repo / ".mcp.json").exists())
        self.assertFalse((repo / ".github/hooks/session-info.json").exists())
        self.assertFalse((repo / ".github/session-info.json").exists())
        permissions = json.loads(
            (self.skills.parent / ".copilot/permissions-config.json").read_text()
        )
        self.assertEqual(permissions["locations"][str(repo.resolve())]["tool_approvals"], [])

    def test_cli_update_preserves_project_and_global_configuration(self):
        repo = self.skills.parent / "project"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        destination = installer.install(ROOT, self.skills)
        environment = dict(
            os.environ, HOME=str(self.skills.parent),
            COPILOT_HOME=str(self.skills.parent / ".copilot"),
            PYTHONDONTWRITEBYTECODE="1",
        )
        subprocess.run(
            [sys.executable, "-B", str(destination / "scripts/setup_mcp.py"),
             "--cwd", str(repo), "--approve"],
            env=environment, check=True, capture_output=True,
        )
        paths = (
            repo / ".mcp.json", repo / ".github/hooks/session-info.json",
            repo / ".github/session-info.json",
            self.skills.parent / ".copilot/permissions-config.json",
        )
        before = {path: path.read_bytes() for path in paths}
        subprocess.run(
            [sys.executable, "-B", str(ROOT / "install.py"), "--update",
             "--skills-dir", str(self.skills)],
            cwd=repo, env=environment, check=True, capture_output=True, text=True,
        )
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)

    def test_downloaded_archive_installs_updates_and_uninstalls_via_cli(self):
        output = self.skills.parent / "release"
        subprocess.run(
            [
                sys.executable, "-B", str(ROOT / "build_release.py"),
                "--version", "v0.1.0", "--output-dir", str(output),
            ],
            check=True, capture_output=True, text=True,
        )
        archive_path = output / "remind-me-again-v0.1.0.zip"
        checksum = archive_path.with_suffix(".zip.sha256").read_text().split()[0]
        self.assertEqual(checksum, hashlib.sha256(archive_path.read_bytes()).hexdigest())
        extracted = self.skills.parent / "download"
        with zipfile.ZipFile(archive_path) as archive:
            for guide in ("installation", "usage", "automation", "mcp-setup", "maintainers"):
                name = f"docs/{guide}.md"
                self.assertEqual(
                    archive.read(f"remind-me-again/{name}"),
                    (ROOT / name).read_bytes(),
                )
            self.assertEqual(
                archive.read("remind-me-again/RELEASE_FLOW.md"),
                (ROOT / "RELEASE_FLOW.md").read_bytes(),
            )
            archive.extractall(extracted)
        command = [
            sys.executable, "-B", str(extracted / "remind-me-again/install.py"),
            "--skills-dir", str(self.skills),
        ]
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        for arguments in ([], ["--update"]):
            subprocess.run(
                command + arguments, env=environment, check=True,
                capture_output=True, text=True,
            )
        for script in ("autosave.py", "save_summary.py", "retrieval.py", "rollup.py"):
            subprocess.run(
                [sys.executable, "-B", str(self.skills / "remind-me-again/scripts" / script), "--help"],
                check=True, capture_output=True, text=True,
            )
        subprocess.run(
            command + ["--uninstall", "--cwd", str(self.skills.parent)], env=environment, check=True,
            capture_output=True, text=True,
        )
        self.assertFalse((self.skills / "remind-me-again").exists())


if __name__ == "__main__":
    unittest.main()
