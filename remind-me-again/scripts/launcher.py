"""Launch Copilot with project-bound session automation."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from autosave import EVENTS, checkpoint_transport, enabled
from setup_mcp import SERVER, TOOLS, plan_launcher_migration
from storage import project_directory, repository


SCRIPTS = Path(__file__).resolve().parent


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def create_plugin(directory, root):
    plugin = directory / "plugin"
    proofs = directory / "proofs"
    proofs.mkdir(mode=0o700)
    write_json(plugin / ".claude-plugin/plugin.json", {
        "name": "remind-me-again", "version": "1.0.0",
    })
    hooks = {}
    for event in EVENTS:
        hooks[event] = [{
            "type": "command",
            "exec": sys.executable,
            "args": [
                "-B", str(SCRIPTS / "autosave.py"), "hook", event,
                "--expected-project", str(root), "--require-mcp",
            ],
            "timeoutSec": 10,
        }]
    hooks["preMcpToolCall"] = [{
        "type": "command",
        "exec": sys.executable,
        "args": [
            "-B", str(SCRIPTS / "autosave.py"), "hook", "preMcpToolCall",
            "--expected-project", str(root), "--proof-directory", str(proofs),
        ],
        "timeoutSec": 10,
    }]
    write_json(plugin / "hooks/hooks.json", {"hooks": hooks})
    write_json(plugin / ".mcp.json", {
        "mcpServers": {"remind-me-again": {
            "type": "stdio",
            "command": sys.executable,
            "args": [
                "-B", str(SCRIPTS / "checkpoint_mcp.py"),
                "--cwd", "${COPILOT_SESSION_CWD}",
                "--expected-project", str(root), "--proof-directory", str(proofs),
            ],
            "tools": list(TOOLS),
        }},
    })
    return plugin


def validate_arguments(arguments):
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--":
            raise ValueError("A Copilot option terminator would disable the launcher plugin.")
        if argument == "--additional-mcp-config":
            index += 1
            if index >= len(arguments):
                raise ValueError("--additional-mcp-config requires inline JSON.")
            value = arguments[index]
        elif argument.startswith("--additional-mcp-config="):
            value = argument.partition("=")[2]
        else:
            index += 1
            continue
        if value.startswith("@"):
            raise ValueError("Launcher requires inline JSON for additional MCP configuration.")
        try:
            config = json.loads(value)
        except ValueError as error:
            raise ValueError("Invalid additional MCP configuration JSON.") from error
        if not isinstance(config, dict):
            raise ValueError("Additional MCP configuration must be an object.")
        servers = config.get("mcpServers", config)
        if not isinstance(servers, dict):
            raise ValueError("Additional MCP server configuration must be an object.")
        if any(name.casefold() == SERVER for name in (*config, *servers)):
            raise ValueError("Additional MCP configuration conflicts with the launcher server.")
        index += 1


def launch(cwd, arguments):
    validate_arguments(arguments)
    cwd = Path(cwd).expanduser().resolve(strict=True)
    root = repository(cwd)
    if root is None:
        raise ValueError("The launcher requires a Git repository.")
    project_directory(cwd)
    if enabled(cwd) and checkpoint_transport(cwd) != "mcp":
        raise ValueError("Launcher autosave requires MCP checkpoint transport.")
    conflicts = plan_launcher_migration(cwd, SCRIPTS.parent, global_cleanup=True)
    if conflicts:
        raise ValueError(
            "Existing session-info registrations conflict with the launcher. "
            "Preview migration with remind-me-again migrate-launcher --dry-run. "
            "Global registrations require --global."
        )
    print(
        "Launcher isolation requires hooks in other projects to use the updated "
        "skill or be migrated; older copies cannot be guarded.",
        file=sys.stderr,
    )
    with tempfile.TemporaryDirectory(prefix="remind-me-again-launch-") as directory:
        plugin = create_plugin(Path(directory), root)
        env = dict(os.environ, REMIND_ME_AGAIN_LAUNCH_PROJECT=str(root))
        return subprocess.call(
            ["copilot", *arguments, "--plugin-dir", str(plugin)], cwd=str(cwd), env=env
        )


def main():
    try:
        result = launch(Path.cwd(), sys.argv[1:])
        return result if result >= 0 else 128 - result
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Cannot launch Copilot: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
