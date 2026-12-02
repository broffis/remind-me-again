from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_autosave
import autosave
import setup_mcp


class SetupMCPTests(unittest.TestCase):
    def setUp(self):
        test_autosave.AutosaveTests.setUp(self)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def test_setup_is_idempotent_and_preserves_unrelated_configuration(self):
        mcp_path = self.repo / ".mcp.json"
        other = {"type": "stdio", "command": "other", "tools": ["read"]}
        mcp_path.write_text(json.dumps({"mcpServers": {"other": other}}))
        config_path = self.repo / ".github/session-info.json"
        config_path.parent.mkdir()
        config_path.write_text('{"version":1,"autoread":false,"autosave":false}')
        setup_mcp.setup(self.cwd)
        paths = setup_mcp.setup(self.cwd)
        self.assertEqual(len(paths), 3)
        servers = json.loads(mcp_path.read_text())["mcpServers"]
        self.assertEqual(servers["other"], other)
        self.assertEqual(servers["remind-me-again"]["tools"],
                         ["get_checkpoint_context", "save_checkpoint", "get_settings"])
        self.assertEqual(servers["remind-me-again"]["args"][-1], str(self.cwd))
        self.assertTrue(autosave.enabled(self.cwd))
        self.assertFalse(autosave.enabled(self.cwd, "autoread"))
        self.assertEqual(autosave.checkpoint_transport(self.cwd), "mcp")
        self.assertFalse((autosave.copilot_home() / "permissions-config.json").exists())

    def test_repository_ignore_rules_keep_generated_configuration_local(self):
        project_root = Path(__file__).resolve().parents[1]
        shutil.copyfile(project_root / ".gitignore", self.repo / ".gitignore")
        setup_mcp.setup(self.cwd)
        paths = [
            ".mcp.json", ".github/session-info.json",
            ".github/hooks/session-info.json",
        ]
        tracked = subprocess.run(
            ["git", "-C", str(project_root), "ls-files", "-z", "--", *paths],
            check=True, capture_output=True,
        )
        self.assertEqual(tracked.stdout, b"")
        result = subprocess.run(
            ["git", "-C", str(self.repo), "check-ignore", "--", *paths],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(set(result.stdout.splitlines()), set(paths))
        unrelated = self.repo / ".github/hooks/other.json"
        unrelated.write_text("{}")
        result = subprocess.run(
            ["git", "-C", str(self.repo), "check-ignore", "--", str(unrelated)],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)

    def test_explicit_approval_is_narrow_and_preserves_other_permissions(self):
        permission_path = autosave.copilot_home() / "permissions-config.json"
        permission_path.parent.mkdir(parents=True)
        other = {"kind": "commands", "commandIdentifiers": ["git status"]}
        permission_path.write_text(json.dumps({"locations": {
            str(self.repo): {"tool_approvals": [other], "allowed_directories": [str(self.home)]},
            "/other/project": {"tool_approvals": [{"kind": "read"}]},
        }}))
        setup_mcp.setup(self.cwd, approve=True)
        setup_mcp.setup(self.cwd, approve=True)
        locations = json.loads(permission_path.read_text())["locations"]
        self.assertEqual(locations[str(self.repo)]["tool_approvals"],
                         [other, setup_mcp.APPROVAL, setup_mcp.CONTEXT_APPROVAL,
                          setup_mcp.SETTINGS_APPROVAL])
        self.assertEqual(locations[str(self.repo)]["allowed_directories"], [str(self.home)])
        self.assertEqual(locations["/other/project"], {"tool_approvals": [{"kind": "read"}]})

    def test_dry_run_does_not_write_and_conflicts_fail_before_changes(self):
        setup_mcp.setup(self.cwd, approve=True, dry_run=True)
        self.assertFalse((self.repo / ".mcp.json").exists())
        self.assertFalse((self.repo / ".github").exists())
        self.assertFalse(autosave.copilot_home().exists())
        path = self.repo / ".mcp.json"
        path.write_text('{"mcpServers":{"remind-me-again":{"command":"unrelated"}}}')
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "replace"):
            setup_mcp.setup(self.cwd, approve=True)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.repo / ".github").exists())

    def test_invalid_or_legacy_permissions_are_not_overwritten(self):
        path = autosave.copilot_home() / "permissions-config.json"
        path.parent.mkdir(parents=True)
        for content in ("not JSON", '{"locations":[]}', '{"locations":{' +
                        json.dumps(str(self.repo)) + ':{"tool_approvals":{}}}}'):
            path.write_text(content)
            with self.assertRaises(ValueError):
                setup_mcp.setup(self.cwd, approve=True)
            self.assertEqual(path.read_text(), content)
            self.assertFalse((self.repo / ".mcp.json").exists())
        path.unlink()
        path.with_suffix("").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Legacy"):
            setup_mcp.setup(self.cwd, approve=True)

    def test_linked_worktree_permissions_use_main_repository_location(self):
        subprocess.run(
            ["git", "-C", str(self.repo), "-c", "user.name=Test",
             "-c", "user.email=test@example.invalid", "commit",
             "--allow-empty", "-qm", "Initial"],
            check=True,
        )
        worktree = self.home / "linked"
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-qb", "linked", str(worktree)],
            check=True,
        )
        setup_mcp.setup(worktree, approve=True)
        permissions = autosave.read_json(autosave.copilot_home() / "permissions-config.json")
        self.assertEqual(set(permissions["locations"]), {str(self.repo)})
        setup_mcp.remove_setup(setup_mcp.plan_removal(
            worktree, Path(setup_mcp.__file__).resolve().parents[1]
        ))
        permissions = autosave.read_json(autosave.copilot_home() / "permissions-config.json")
        self.assertEqual(permissions["locations"][str(self.repo)]["tool_approvals"], [])

    def test_existing_hook_conflict_prevents_all_writes(self):
        hook = self.repo / ".github/hooks/session-info.json"
        hook.parent.mkdir(parents=True)
        hook.write_text('{"unrelated":true}')
        with self.assertRaisesRegex(ValueError, "overwrite"):
            setup_mcp.setup(self.cwd, approve=True)
        self.assertFalse((self.repo / ".mcp.json").exists())
        self.assertEqual(hook.read_text(), '{"unrelated":true}')

    def test_setup_refuses_incomplete_tool_registration_without_changes(self):
        setup_mcp.setup(self.cwd)
        path = self.repo / ".mcp.json"
        config = json.loads(path.read_text())
        config["mcpServers"]["remind-me-again"]["tools"] = ["save_checkpoint"]
        path.write_text(json.dumps(config))
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "replace"):
            setup_mcp.setup(self.cwd)
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            setup_mcp.plan_removal(self.cwd, Path(setup_mcp.__file__).resolve().parents[1])
        self.assertEqual(path.read_bytes(), original)

    def test_setup_upgrades_only_exact_previous_registration(self):
        setup_mcp.setup(self.cwd)
        path = self.repo / ".mcp.json"
        previous = json.loads(path.read_text())
        previous["mcpServers"]["remind-me-again"]["tools"] = list(setup_mcp.CHECKPOINT_TOOLS)
        autosave.write_json(path, previous)
        setup_mcp.setup(self.cwd)
        self.assertEqual(autosave.read_json(path)["mcpServers"]["remind-me-again"]["tools"],
                         setup_mcp.TOOLS)

        previous["mcpServers"]["remind-me-again"]["args"][-1] = str(self.repo)
        autosave.write_json(path, previous)
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "replace"):
            setup_mcp.setup(self.cwd)
        self.assertEqual(path.read_bytes(), original)

    def test_launcher_migration_preserves_settings_approvals_and_unrelated_entries(self):
        setup_mcp.setup(self.cwd, approve=True)
        mcp_path = self.repo / ".mcp.json"
        mcp = autosave.read_json(mcp_path)
        mcp["mcpServers"]["other"] = {"command": "keep"}
        autosave.write_json(mcp_path, mcp)
        hook_path = self.repo / ".github/hooks/session-info.json"
        hooks = autosave.read_json(hook_path)
        hooks["hooks"]["agentStop"].append({"type": "command", "command": "keep"})
        autosave.write_json(hook_path, hooks)
        settings_path = self.repo / ".github/session-info.json"
        permissions_path = autosave.copilot_home() / "permissions-config.json"
        settings_before = settings_path.read_bytes()
        permissions_before = permissions_path.read_bytes()

        changes = setup_mcp.plan_launcher_migration(
            self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
        )
        self.assertIn("remind-me-again", autosave.read_json(mcp_path)["mcpServers"])
        setup_mcp.remove_setup(changes)
        self.assertEqual(autosave.read_json(mcp_path)["mcpServers"], {"other": {"command": "keep"}})
        self.assertEqual(autosave.read_json(hook_path)["hooks"]["agentStop"],
                         [{"type": "command", "command": "keep"}])
        self.assertEqual(settings_path.read_bytes(), settings_before)
        self.assertEqual(permissions_path.read_bytes(), permissions_before)

    def test_launcher_migration_rejects_conflict_without_changes(self):
        setup_mcp.setup(self.cwd)
        mcp = self.repo / ".mcp.json"
        original_mcp = mcp.read_bytes()
        hook = self.repo / ".github/hooks/session-info.json"
        hook.write_text('{"unrelated":true}')
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            setup_mcp.plan_launcher_migration(
                self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
            )
        self.assertEqual(mcp.read_bytes(), original_mcp)
        self.assertEqual(hook.read_text(), '{"unrelated":true}')

    def test_launcher_migration_only_removes_global_hooks_when_requested(self):
        autosave.configure("global", "on", self.cwd)
        global_settings = autosave.copilot_home() / "session-info-settings.json"
        global_hook = autosave.copilot_home() / "hooks/session-info.json"
        before = global_settings.read_bytes()
        installation = Path(setup_mcp.__file__).resolve().parents[1]
        setup_mcp.remove_setup(setup_mcp.plan_launcher_migration(self.cwd, installation))
        self.assertTrue(global_hook.exists())
        setup_mcp.remove_setup(
            setup_mcp.plan_launcher_migration(self.cwd, installation, global_cleanup=True)
        )
        self.assertFalse(global_hook.exists())
        self.assertEqual(global_settings.read_bytes(), before)

    def test_launcher_migration_is_idempotent_with_unrelated_hooks(self):
        setup_mcp.setup(self.cwd)
        hook = self.repo / ".github/hooks/session-info.json"
        value = autosave.read_json(hook)
        value["hooks"]["agentStop"].append({"type": "command", "command": "keep"})
        autosave.write_json(hook, value)
        installation = Path(setup_mcp.__file__).resolve().parents[1]
        setup_mcp.remove_setup(setup_mcp.plan_launcher_migration(self.cwd, installation))
        before = hook.read_bytes()
        self.assertEqual(setup_mcp.plan_launcher_migration(self.cwd, installation), [])
        self.assertEqual(hook.read_bytes(), before)

    def test_launcher_migration_rejects_modified_managed_hook(self):
        setup_mcp.setup(self.cwd)
        hook = self.repo / ".github/hooks/session-info.json"
        value = autosave.read_json(hook)
        value["hooks"]["agentStop"][0]["timeoutSec"] = 20
        autosave.write_json(hook, value)
        original_hook = hook.read_bytes()
        mcp = self.repo / ".mcp.json"
        original_mcp = mcp.read_bytes()
        with self.assertRaisesRegex(ValueError, "unrecognized hook"):
            setup_mcp.plan_launcher_migration(
                self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
            )
        self.assertEqual(hook.read_bytes(), original_hook)
        self.assertEqual(mcp.read_bytes(), original_mcp)

    def test_launcher_migration_rejects_command_wrapped_managed_hook(self):
        setup_mcp.setup(self.cwd)
        hook = self.repo / ".github/hooks/session-info.json"
        value = autosave.read_json(hook)
        script = str(Path(autosave.__file__).resolve())
        value["hooks"]["agentStop"].append({"type": "command", "command": f"python3 {script}"})
        autosave.write_json(hook, value)
        with self.assertRaisesRegex(ValueError, "unrecognized hook"):
            setup_mcp.plan_launcher_migration(
                self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
            )

    def test_launcher_migration_rejects_modified_server(self):
        setup_mcp.setup(self.cwd)
        mcp = self.repo / ".mcp.json"
        original = autosave.read_json(mcp)
        for field, value in (("command", "/unrecognized/python"),
                             ("env", {"CUSTOM": "keep"})):
            with self.subTest(field=field):
                config = json.loads(json.dumps(original))
                config["mcpServers"]["remind-me-again"][field] = value
                autosave.write_json(mcp, config)
                before = mcp.read_bytes()
                with self.assertRaisesRegex(ValueError, "unrecognized MCP"):
                    setup_mcp.plan_launcher_migration(
                        self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
                    )
                self.assertEqual(mcp.read_bytes(), before)

    def test_launcher_migration_rejects_symlinked_hook_directory(self):
        setup_mcp.setup(self.cwd)
        mcp = self.repo / ".mcp.json"
        original_mcp = mcp.read_bytes()
        hooks = self.repo / ".github/hooks"
        target = self.home / "external-hooks"
        hooks.rename(target)
        hooks.symlink_to(target, target_is_directory=True)
        original_hook = (target / "session-info.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            setup_mcp.plan_launcher_migration(
                self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
            )
        self.assertEqual(mcp.read_bytes(), original_mcp)
        self.assertEqual((target / "session-info.json").read_bytes(), original_hook)

    def test_launcher_migration_helper_previews_blocks_and_applies_safely(self):
        setup_mcp.setup(self.cwd)
        autosave.configure("global", "on", self.cwd)
        mcp = self.repo / ".mcp.json"
        project_hook = self.repo / ".github/hooks/session-info.json"
        global_hook = autosave.copilot_home() / "hooks/session-info.json"
        args = ["setup_mcp.py", "--migrate-launcher", "--cwd", str(self.cwd)]

        with patch.object(sys, "argv", args + ["--dry-run"]), redirect_stdout(io.StringIO()) as output:
            setup_mcp.main()
        self.assertIn("Would remove/update", output.getvalue())
        self.assertIn(str(mcp), output.getvalue())
        self.assertTrue(project_hook.exists())

        with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as result:
            setup_mcp.main()
        self.assertEqual(result.exception.code, 1)
        self.assertIn("launcher is not installed", error.getvalue())
        self.assertTrue(mcp.exists())

        launcher = Path(setup_mcp.__file__).resolve().parents[1] / "scripts/launcher.py"
        real_is_file = Path.is_file

        def launcher_installed(path):
            return path == launcher or real_is_file(path)

        with patch.object(Path, "is_file", launcher_installed), \
                patch.object(sys, "argv", args + ["--global"]), \
                redirect_stdout(io.StringIO()) as output:
            setup_mcp.main()
        self.assertIn("affects all projects", output.getvalue())
        self.assertFalse(mcp.exists())
        self.assertFalse(project_hook.exists())
        self.assertFalse(global_hook.exists())

    def test_removal_recognizes_previous_registration(self):
        setup_mcp.setup(self.cwd)
        path = self.repo / ".mcp.json"
        previous = autosave.read_json(path)
        previous["mcpServers"]["remind-me-again"]["tools"] = list(setup_mcp.CHECKPOINT_TOOLS)
        autosave.write_json(path, previous)
        setup_mcp.remove_setup(setup_mcp.plan_removal(
            self.cwd, Path(setup_mcp.__file__).resolve().parents[1]
        ))
        self.assertFalse(path.exists())

    def test_removal_preserves_unrelated_entries_and_other_project_permissions(self):
        setup_mcp.setup(self.cwd, approve=True)
        installation = Path(setup_mcp.__file__).resolve().parents[1]
        mcp_path = self.repo / ".mcp.json"
        mcp = autosave.read_json(mcp_path)
        mcp["mcpServers"]["other"] = {"command": "keep"}
        autosave.write_json(mcp_path, mcp)
        hook_path = self.repo / ".github/hooks/session-info.json"
        hooks = autosave.read_json(hook_path)
        hooks["hooks"]["agentStop"].append({"type": "command", "command": "keep"})
        autosave.write_json(hook_path, hooks)
        config_path = self.repo / ".github/session-info.json"
        autosave.write_json(config_path, dict(autosave.settings(config_path), custom="keep"))
        permission_path = autosave.copilot_home() / "permissions-config.json"
        permissions = autosave.read_json(permission_path)
        other = {"kind": "mcp", "serverName": "other", "toolName": None}
        permissions["locations"][str(self.repo)]["tool_approvals"].append(other)
        permissions["locations"][str(self.repo)]["allowed_directories"] = [str(self.home)]
        permissions["locations"]["/other"] = {"tool_approvals": [setup_mcp.APPROVAL]}
        autosave.write_json(permission_path, permissions)
        changes = setup_mcp.plan_removal(self.cwd, installation)
        setup_mcp.remove_setup(changes)
        self.assertEqual(autosave.read_json(mcp_path), {"mcpServers": {"other": {"command": "keep"}}})
        self.assertEqual(autosave.read_json(hook_path)["hooks"],
                         {"agentStop": [{"type": "command", "command": "keep"}]})
        self.assertEqual(autosave.read_json(config_path), {"version": 1, "custom": "keep"})
        locations = autosave.read_json(permission_path)["locations"]
        self.assertEqual(locations[str(self.repo)]["tool_approvals"], [other])
        self.assertEqual(locations[str(self.repo)]["allowed_directories"], [str(self.home)])
        self.assertEqual(locations["/other"]["tool_approvals"], [setup_mcp.APPROVAL])

    def test_global_removal_requires_flag_and_retains_other_global_servers(self):
        installation = Path(setup_mcp.__file__).resolve().parents[1]
        autosave.configure("global", "on", self.cwd)
        setup_mcp.setup(self.cwd)
        global_mcp = autosave.copilot_home() / "mcp-config.json"
        server = autosave.read_json(self.repo / ".mcp.json")["mcpServers"]["remind-me-again"]
        autosave.write_json(global_mcp, {"mcpServers": {
            "remind-me-again": server, "other": {"command": "keep"},
        }})
        setup_mcp.remove_setup(setup_mcp.plan_removal(self.cwd, installation))
        self.assertTrue(global_mcp.exists())
        self.assertTrue((autosave.copilot_home() / "hooks/session-info.json").exists())
        setup_mcp.remove_setup(setup_mcp.plan_removal(self.cwd, installation, True))
        self.assertEqual(autosave.read_json(global_mcp), {"mcpServers": {"other": {"command": "keep"}}})
        self.assertFalse((autosave.copilot_home() / "hooks/session-info.json").exists())
        self.assertFalse((autosave.copilot_home() / "session-info-settings.json").exists())
        self.assertEqual(setup_mcp.plan_removal(self.cwd, installation, True), [])

    def test_removal_preflights_conflicting_hooks_and_invalid_permissions(self):
        setup_mcp.setup(self.cwd, approve=True)
        installation = Path(setup_mcp.__file__).resolve().parents[1]
        mcp_path = self.repo / ".mcp.json"
        original = mcp_path.read_bytes()
        permission_path = autosave.copilot_home() / "permissions-config.json"
        permissions = permission_path.read_bytes()
        permission_path.write_text('{"locations":[]}')
        with self.assertRaisesRegex(ValueError, "locations"):
            setup_mcp.plan_removal(self.cwd, installation)
        self.assertEqual(mcp_path.read_bytes(), original)
        permission_path.write_bytes(permissions)
        hook = self.repo / ".github/hooks/session-info.json"
        hook.write_text('{"version":1,"hooks":{"agentStop":[{"command":"unrelated"}]}}')
        with self.assertRaisesRegex(ValueError, "unrecognized hook"):
            setup_mcp.plan_removal(self.cwd, installation)
        self.assertEqual(mcp_path.read_bytes(), original)

    def test_removal_rejects_other_installation_and_symlink_registration(self):
        setup_mcp.setup(self.cwd)
        installation = Path(setup_mcp.__file__).resolve().parents[1]
        mcp_path = self.repo / ".mcp.json"
        original = mcp_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "unrecognized MCP"):
            setup_mcp.plan_removal(self.cwd, self.home / "different-install")
        self.assertEqual(mcp_path.read_bytes(), original)
        target = self.home / "mcp-backup.json"
        mcp_path.rename(target)
        mcp_path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            setup_mcp.plan_removal(self.cwd, installation)
        self.assertEqual(target.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
