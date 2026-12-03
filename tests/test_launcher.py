import json
import io
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import test_autosave
import autosave
import install
import setup_mcp


class LauncherTests(unittest.TestCase):
    setUp = test_autosave.AutosaveTests.setUp

    def test_launch_uses_a_private_guarded_plugin_and_forwards_arguments(self):
        import launcher

        config = self.repo / ".github/session-info.json"
        autosave.write_json(config, {
            "version": 1, "autosave": True, "checkpoint_transport": "mcp",
        })
        before = config.read_bytes()
        observed = []

        def run(command, **kwargs):
            plugin = Path(command[command.index("--plugin-dir") + 1])
            manifest = autosave.read_json(plugin / ".claude-plugin/plugin.json")
            hooks = autosave.read_json(plugin / "hooks/hooks.json")["hooks"]
            mcp = autosave.read_json(plugin / ".mcp.json")["mcpServers"]["remind-me-again"]
            proof = Path(mcp["args"][mcp["args"].index("--proof-directory") + 1])
            observed.append((command, kwargs, plugin, manifest, hooks, mcp, proof))
            self.assertEqual(stat.S_IMODE(proof.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(plugin.parent.stat().st_mode), 0o700)
            return 7

        with patch.object(launcher.subprocess, "call", side_effect=run):
            self.assertEqual(launcher.launch(self.cwd, ["--model", "example"]), 7)
        command, kwargs, plugin, manifest, hooks, mcp, proof = observed[0]
        self.assertEqual(command[1:3], ["--model", "example"])
        self.assertEqual(command[-2:], ["--plugin-dir", str(plugin)])
        self.assertEqual(kwargs["cwd"], str(self.cwd))
        self.assertEqual(kwargs["env"]["REMIND_ME_AGAIN_LAUNCH_PROJECT"], str(self.repo))
        self.assertEqual(manifest["name"], "remind-me-again")
        self.assertEqual(set(hooks), {*autosave.EVENTS, "preMcpToolCall"})
        for event in autosave.EVENTS:
            args = hooks[event][0]["args"]
            self.assertIn("--expected-project", args)
            self.assertIn(str(self.repo), args)
            self.assertIn("--require-mcp", args)
        self.assertIn("--proof-directory", hooks["preMcpToolCall"][0]["args"])
        self.assertIn("${COPILOT_SESSION_CWD}", mcp["args"])
        self.assertIn(str(self.repo), mcp["args"])
        self.assertFalse(plugin.exists())
        self.assertFalse(proof.exists())
        self.assertEqual(config.read_bytes(), before)
        self.assertFalse((self.repo / ".remind-me-again").exists())

    def test_launch_rejects_shell_transport_without_changing_configuration(self):
        import launcher

        config = self.repo / ".github/session-info.json"
        autosave.write_json(config, {"version": 1, "autosave": True})
        before = config.read_bytes()
        with patch.object(launcher.subprocess, "call") as call:
            with self.assertRaisesRegex(ValueError, "MCP"):
                launcher.launch(self.cwd, [])
        call.assert_not_called()
        self.assertEqual(config.read_bytes(), before)

    def test_launch_refuses_existing_project_and_global_registrations(self):
        import launcher

        setup_mcp.setup(self.cwd)
        autosave.configure("global", "on", self.cwd)
        project_mcp = self.repo / ".mcp.json"
        project_hook = self.repo / ".github/hooks/session-info.json"
        global_hook = autosave.copilot_home() / "hooks/session-info.json"
        originals = [path.read_bytes() for path in (project_mcp, project_hook, global_hook)]
        with patch.object(launcher.subprocess, "call") as call:
            with self.assertRaisesRegex(ValueError, "migrat"):
                launcher.launch(self.cwd, [])
        call.assert_not_called()
        self.assertEqual(
            [path.read_bytes() for path in (project_mcp, project_hook, global_hook)],
            originals,
        )

    def test_explicit_migration_allows_launch_without_changing_settings(self):
        import launcher

        setup_mcp.setup(self.cwd)
        config = self.repo / ".github/session-info.json"
        before = config.read_bytes()
        changes = setup_mcp.plan_launcher_migration(self.cwd, launcher.SCRIPTS.parent)
        self.assertTrue(changes)
        setup_mcp.remove_setup(changes)
        with patch.object(launcher.subprocess, "call", return_value=0) as call:
            self.assertEqual(launcher.launch(self.cwd, []), 0)
        call.assert_called_once()
        self.assertEqual(config.read_bytes(), before)
        self.assertFalse((self.repo / ".github/hooks/session-info.json").exists())
        self.assertFalse((self.repo / ".mcp.json").exists())

    def test_launch_rejects_mcp_configuration_that_could_shadow_its_writer(self):
        import launcher

        for arguments in (
            ["--additional-mcp-config", '{"mcpServers":{"remind-me-again":{}}}'],
            ['--additional-mcp-config={"REMIND-ME-AGAIN":{}}'],
            ["--additional-mcp-config", "@servers.json"],
            ["--additional-mcp-config", "not-json"],
            ["--additional-mcp-config"],
            ["--additional-mcp-config", "[]"],
            ["--additional-mcp-config", '{"mcpServers":[]}'],
            ["--additional-mcp-config", '{"mcpServers":{}}',
             "--additional-mcp-config", '{"mcpServers":{"remind-me-again":{}}}'],
            ["--"],
        ):
            with self.subTest(arguments=arguments), \
                    patch.object(launcher.subprocess, "call") as call:
                with self.assertRaises(ValueError):
                    launcher.launch(self.cwd, arguments)
                call.assert_not_called()

    def test_launch_forwards_unrelated_inline_mcp_configuration(self):
        import launcher

        config = '{"mcpServers":{"other":{"command":"example"}}}'
        with patch.object(launcher.subprocess, "call", return_value=0) as call:
            launcher.launch(self.cwd, ["--additional-mcp-config", config])
        self.assertEqual(call.call_args.args[0][1:3],
                         ["--additional-mcp-config", config])
        self.assertFalse((self.repo / ".github/session-info.json").exists())
        self.assertFalse((self.repo / ".remind-me-again").exists())

    def test_launch_reports_missing_copilot_and_cleans_up_temporary_plugin(self):
        import launcher

        directories = []

        def missing(command, **kwargs):
            directories.append(Path(command[-1]).parent)
            raise FileNotFoundError("copilot not found")

        with patch.object(launcher.subprocess, "call", side_effect=missing), \
                patch.object(sys, "argv", ["launcher.py"]), \
                patch.object(launcher.Path, "cwd", return_value=self.cwd), \
                redirect_stderr(io.StringIO()) as output:
            self.assertEqual(launcher.main(), 1)
        self.assertIn("copilot not found", output.getvalue())
        self.assertEqual(len(directories), 1)
        self.assertFalse(directories[0].exists())

    def test_launch_propagates_child_signal_exit_status(self):
        import launcher

        with patch.object(launcher, "launch", return_value=-15), \
                patch.object(sys, "argv", ["launcher.py"]):
            self.assertEqual(launcher.main(), 143)


class ShellWrapperTests(unittest.TestCase):
    setUp = test_autosave.AutosaveTests.setUp

    def test_documented_fresh_launcher_setup(self):
        root = Path(__file__).resolve().parents[1]
        installed = install.install(root, self.home / ".copilot/skills")
        scripts = installed / "scripts"
        env = dict(os.environ, HOME=str(self.home))

        def helper(name, *args):
            return subprocess.run(
                [sys.executable, "-B", str(scripts / name), *args],
                cwd=self.cwd, env=env, capture_output=True, text=True, check=True,
            )

        helper("autosave.py", "status", "--cwd", str(self.cwd))
        for feature in ("autosave", "autoread"):
            helper(
                "autosave.py", "configure", "--cwd", str(self.cwd),
                "--feature", feature, "--scope", "repo", "--mode", "on",
            )
        helper("autosave.py", "configure-transport", "--cwd", str(self.cwd), "--mode", "mcp")
        settings = self.repo / ".github/session-info.json"
        original = settings.read_bytes()
        hook = self.repo / ".github/hooks/session-info.json"
        helper("setup_mcp.py", "--migrate-launcher", "--cwd", str(self.cwd), "--dry-run")
        self.assertTrue(hook.exists())
        helper("setup_mcp.py", "--migrate-launcher", "--cwd", str(self.cwd))
        self.assertFalse(hook.exists())
        self.assertEqual(settings.read_bytes(), original)

        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        executable = bin_dir / "copilot"
        executable.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        executable.chmod(0o755)
        env["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        result = helper("launcher.py")
        self.assertIn("--plugin-dir", result.stdout)

    def test_wrapper_routes_only_the_first_flag_and_preserves_arguments(self):
        root = Path(__file__).resolve().parents[1]
        installed = install.install(root, self.home / ".copilot/skills")
        wrapper = installed / "scripts/copilot-wrapper.sh"
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        executable = bin_dir / "copilot"
        executable.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "print(json.dumps({'args': sys.argv[1:], "
            "'project': os.environ.get('REMIND_ME_AGAIN_LAUNCH_PROJECT')}))\n"
            "sys.exit(23)\n"
        )
        executable.chmod(0o755)
        env = dict(os.environ, HOME=str(self.home), PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        env.pop("REMIND_ME_AGAIN_LAUNCHER", None)
        env.pop("REMIND_ME_AGAIN_LAUNCH_PROJECT", None)
        for shell in ("sh", "bash", "zsh"):
            executable_shell = shutil.which(shell)
            if not executable_shell:
                continue
            with self.subTest(shell=shell):
                def run(*args, cwd=self.cwd, environment=env):
                    return subprocess.run(
                        [executable_shell, "-c", '. "$1"; shift; copilot "$@"',
                         "wrapper-test", str(wrapper), *args],
                        cwd=cwd, env=environment, text=True, capture_output=True,
                    )

                plain = run("--model", "value with spaces", "", "--rma=on")
                self.assertEqual(plain.returncode, 23, plain.stderr)
                self.assertEqual(json.loads(plain.stdout), {
                    "args": ["--model", "value with spaces", "", "--rma=on"],
                    "project": None,
                })

                launched = run("--rma=on", "--model", "value with spaces", "--resume=abc")
                self.assertEqual(launched.returncode, 23, launched.stderr)
                result = json.loads(launched.stdout)
                self.assertEqual(result["args"][:3], ["--model", "value with spaces", "--resume=abc"])
                self.assertEqual(result["args"][3], "--plugin-dir")
                self.assertEqual(result["project"], str(self.repo))

                missing = run("--rma=on", cwd=self.home)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("requires a Git repository", missing.stderr)

                overridden = run(
                    "--rma=on",
                    environment=dict(env, REMIND_ME_AGAIN_LAUNCHER=str(self.home / "missing.py")),
                )
                self.assertNotEqual(overridden.returncode, 0)
                self.assertIn("missing.py", overridden.stderr)


if __name__ == "__main__":
    unittest.main()
