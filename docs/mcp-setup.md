# Project-bound MCP writer

Back to the [README](../README.md). This is an optional part of
[autosave](automation.md). Shell checkpoint commands remain the default.

`scripts/checkpoint_mcp.py` is a local stdio MCP server (no dependencies, no
network listener) with three tools:

- `get_checkpoint_context(session_id)`: read-only lookup of that session's pending checkpoint.
- `save_checkpoint(session_id, token, summary)`: reuses the normal checkpoint writer.
- `get_settings()`: reads automation and MCP configuration without running shell
  commands or changing files; works even with autosave disabled and no session state.

It accepts no commands, working-directory overrides, or output paths, and can
only write for its configured directory, subject to autosave opt-in and current
tokens. It cannot enable automation, register itself, or grant approvals.

## Persistent project setup

This is an alternative to the [launcher](#launcher-managed-automation), not a
prerequisite for it. It registers project hooks and an MCP server for normal
`copilot` sessions; those registrations conflict with the launcher.

Close Copilot for this project, then run from the directory you'll use it in:

```sh
npx remind-me-again setup-mcp --cwd "$PWD" --approve --dry-run
```

After reviewing the preview, apply setup:

```sh
npx remind-me-again setup-mcp --cwd "$PWD" --approve
```

Omit `--approve` from both to approve tools interactively instead. Without npm,
replace `npx remind-me-again setup-mcp` with
`python3 "$HOME/.copilot/skills/remind-me-again/scripts/setup_mcp.py"`.

Setup registers the writer in `.mcp.json`, installs repo hooks, enables repo
autosave, and selects MCP transport. It preserves unrelated configuration,
rejects conflicting definitions, and is safe to rerun.

- `--cwd /path/to/project` selects another directory.
- `--skills-dir /path/to/skills` (npm command) supports custom installs.
- `--dry-run` previews changes without writing.
- Keep `.mcp.json`, `.github/hooks/session-info.json`, and
  `.github/session-info.json` local; they contain personal paths.

**`--approve` is a separate permission grant.** It saves only approvals for
`remind-me-again/get_checkpoint_context`, `remind-me-again/save_checkpoint`,
and `remind-me-again/get_settings`
for this repository in Copilot's `permissions-config.json`, keeping all other
approvals and directory grants. It never approves Python, shell commands, all
MCP tools, or general filesystem access. Linked worktrees use the main
repository's scope.

- Omit it to leave approval to Copilot's prompts.
- Close Copilot first; it manages this file and edits during a session can be lost.
- Legacy permission files must be migrated by Copilot first.
- Older CLIs without saved MCP approvals may still prompt; setup never weakens permissions.
- CLI deny rules and organization policies stay authoritative.

Afterward start Copilot normally from the exact setup directory, including any
subdirectory. With `--approve`, no `--allow-tool` flag is needed. This is a
persistent registration, not the launcher plugin; do not use `launch` until
you have migrated the registrations.

To revoke, use Copilot's permission controls, or with Copilot closed remove only
the matching approvals from this repo's entry. Uninstall also removes them
(see [installation.md](installation.md#uninstall)).

## Launcher-managed automation

Use this path to start Copilot with temporary hooks and a project-bound MCP
server, including from repository subdirectories. The launcher creates a
temporary plugin for each session; you do not need to register the server with
`/mcp add` or install a separate plugin. It requires a Git repository.

### Set up and launch

1. Install or update to v0.8.0 or newer (see
   [installation](installation.md)), and make sure `copilot` is on your PATH.
   Run the following commands in a regular terminal from the repository or
   subdirectory where you will start Copilot. For a custom skill directory,
   substitute its path for the default below. Close existing Copilot sessions
   for this project before changing its settings or registrations.

   ```sh
   S="$HOME/.copilot/skills/remind-me-again/scripts"
   ```

   The steps below write `.github/session-info.json` and may temporarily create
   `.github/hooks/session-info.json`. Keep local configuration out of Git:
   inspect existing and tracked files first, then use an appropriate local
   exclusion such as `.git/info/exclude`. Do not hide or remove tracked files
   without reviewing them. See [automation](automation.md#autosave).

2. Choose which features to enable. Both are off by default; existing global
   or repository settings continue to apply. Check effective settings with:

   ```sh
   python3 "$S/autosave.py" status --cwd "$PWD"
   ```

   To enable autosave for this repository, run the first command below. To
   enable autoread too, run the second. These commands also install regular
   repo hooks; the migration in step 4 removes those hooks while preserving
   your settings.

   ```sh
   python3 "$S/autosave.py" configure --cwd "$PWD" --feature autosave --scope repo --mode on
   python3 "$S/autosave.py" configure --cwd "$PWD" --feature autoread --scope repo --mode on
   ```

   Repository settings live in `.github/session-info.json`; keep this file
   local and Git-ignored. See [automation](automation.md#settings-and-precedence)
   for overrides and global settings.

3. If autosave is enabled, select MCP transport for **each repository** you
   launch, including repositories that inherit a global autosave setting:

   ```sh
   python3 "$S/autosave.py" configure-transport --cwd "$PWD" --mode mcp
   ```

   This only selects transport; it does not enable autosave. The launcher
   rejects enabled autosave with shell transport without changing settings.

4. Preview removal of existing recognized project hooks and MCP registrations:

   ```sh
   python3 "$S/setup_mcp.py" --migrate-launcher --cwd "$PWD" --dry-run
   # or, with the npm package
   npx remind-me-again migrate-launcher --cwd "$PWD" --dry-run
   ```

   Close Copilot sessions for this project, review the preview, and apply it:

   ```sh
   python3 "$S/setup_mcp.py" --migrate-launcher --cwd "$PWD"
   ```

   Migration preserves unrelated entries, settings,
   approvals, and saved summaries; it refuses unrecognized or modified managed
   definitions. Re-running it is safe.

   The launcher also refuses recognized **global** registrations. If present,
   preview them by adding `--global` to the migration command:

   ```sh
   python3 "$S/setup_mcp.py" --migrate-launcher --cwd "$PWD" --global --dry-run
   ```

   After reviewing the preview, close all affected Copilot sessions and apply:

   ```sh
   python3 "$S/setup_mcp.py" --migrate-launcher --cwd "$PWD" --global
   ```

   Global migration affects **all projects**. After migration, normal Copilot
   sessions may no longer run autosave or autoread or have the MCP writer, even
   though settings still show enabled. Use the launcher instead.

5. Start a new session from the repository or subdirectory:

   ```sh
   npx remind-me-again launch
   ```

   To resume instead, replace the example ID with the actual session ID:

   ```sh
   SESSION_ID="12345678-1234-1234-1234-123456789abc"
   npx remind-me-again launch -- "--resume=$SESSION_ID"
   ```

   If the npm command is installed globally, use `remind-me-again launch`.
   Without npm, use `python3 "$S/launcher.py"`. Copilot options are forwarded;
   the npm command accepts `--skills-dir <directory>` before `--` for a custom
   skill installation. Approve the three MCP tools through Copilot's controls.
   Alternatively, pass narrow permissions for this launch only:

   ```sh
   npx remind-me-again launch -- \
     --allow-tool='remind-me-again(get_checkpoint_context)' \
     --allow-tool='remind-me-again(save_checkpoint)' \
     --allow-tool='remind-me-again(get_settings)'
   ```

### Optional `copilot --rma=on` shortcut

After installing v0.9.0 or newer, opt in by sourcing the shell wrapper:

```sh
. "$HOME/.copilot/skills/remind-me-again/scripts/copilot-wrapper.sh"
copilot --rma=on
```

To resume, replace the example ID with the actual session ID:

```sh
SESSION_ID="12345678-1234-1234-1234-123456789abc"
copilot --rma=on "--resume=$SESSION_ID"
```

Put the source line in your shell startup file (such as `~/.zshrc` or
`~/.bashrc`) to enable it in future shells; the installer does not change
shell configuration. Remove an existing `copilot` alias before sourcing it.
This defines a shell function named `copilot`, replacing any existing function
with that name. To stop using it, remove the source line and open a new shell.

The flag must be the **first** argument. It launches the same temporary plugin
and still requires the setup and migration steps above. Without the flag, the
function runs the `copilot` executable normally, even outside Git. Only shells
that source the wrapper recognize the flag; scripts and other applications
calling the executable directly do not. Other options are forwarded unchanged;
as with the launcher, a forwarded `--` option terminator is rejected.

For a custom skill installation, source `scripts/copilot-wrapper.sh` from that
installation and set `REMIND_ME_AGAIN_LAUNCHER` to the absolute path of its
`scripts/launcher.py` before invoking the function.

### Verify and troubleshoot

In the launched session, use `/mcp list` to check the server's live status and
`/mcp get remind-me-again` to inspect its tools. With autosave enabled, complete
a turn and look for the short “Remind-me-again autosave requested” message and
then “Remind-me-again autosave executed.” Check the saved session block in
`.remind-me-again/raw summaries/` (or your configured storage). Settings alone
do not prove that the server connected or a checkpoint was saved.

If resuming a session that started before autosave was enabled or whose
autosave state was not migrated, a missing-state error requires initialization
with the **original session ID and start date** before resuming; see
[enabling for an existing session](automation.md#enabling-for-an-existing-session).
If a tool is unavailable, denied, or fails, the agent reports the error rather
than falling back to shell.

**Isolation limitations:** Update or migrate every older hook installation that
may run in another project after `/cwd`. An old separately installed copy can
still write to that project's state; the launcher cannot enforce its behavior.
Current hooks inherit a project guard. The launcher rejects file-based additional
MCP configurations, a `remind-me-again` server in inline additional MCP JSON,
and a forwarded Copilot `--` option terminator. Other inline MCP configuration
is allowed. The launcher plugin is loaded last to avoid shadowing by explicitly
supplied plugins, based on testing with Copilot CLI 1.0.118; precedence of
globally installed plugins or future CLI versions is not guaranteed. Treat this
as a defense in depth, not an unconditional isolation or security boundary.

## Manual setup

1. In Copilot, run `/mcp add` with name **remind-me-again**, type **STDIO**, and command:

   ```sh
   python3 -B /absolute/path/to/.copilot/skills/remind-me-again/scripts/checkpoint_mcp.py --cwd /absolute/path/to/project
   ```

2. Enable only `get_checkpoint_context`, `save_checkpoint`, and `get_settings`.
3. Use the exact working directory of your Copilot session, including any
   subdirectory. Repository subdirectories share history, but the server remains
   bound to the exact configured working directory; don't reuse it for other projects.
4. If you use `COPILOT_HOME`, pass it in the server's environment so the writer
   reads the same global settings as your hooks.
5. Approve through the CLI's controls, or start with:

   ```sh
   copilot --allow-tool='remind-me-again(get_checkpoint_context)' \
     --allow-tool='remind-me-again(save_checkpoint)' \
     --allow-tool='remind-me-again(get_settings)'
   ```

   This allows checkpoint operations and settings reads only, not arbitrary Python or
   shell. Approve only servers you trust.
6. Select MCP transport (this does not enable autosave):

   ```sh
   python3 "$HOME/.copilot/skills/remind-me-again/scripts/autosave.py" \
     configure-transport --cwd "$PWD" --mode mcp
   ```

To restore the default, use `--mode shell`. The choice is stored per repo as
`checkpoint_transport` in `.github/session-info.json` (missing means `shell`).

## How MCP checkpoints behave

- The hook message says "Remind-me-again autosave requested" followed by
  `session_id: <UUID>`, using the exact ID from the hook event.
- The agent uses that ID to look up the pending checkpoint, composes the summary,
  then saves with the returned token. Runtime session metadata is a fallback
  only when the hook omits the ID. A malformed hook ID, conflicting IDs, or no
  ID from either source stops the save with an explicit error. No session is
  chosen by recency or scanning.
- A new user turn invalidates the token; the agent must not refresh it to retry
  an outdated summary.
- Session IDs appear in the hook message and tool details; tokens appear only
  in tool details. Neither is a secret or authentication.
- If a tool is unavailable, denied, or fails, the agent reports it without
  falling back to shell or changing permissions.
- Existing two-tool registrations can add settings by updating the installed
  skill, then rerunning setup with Copilot closed if using `--approve`.
  Setup adds `get_settings` only when the previous registration otherwise matches
  exactly; conflicting registrations are rejected. Reload the server and skill
  afterward. `/remind-me-again settings` prefers the MCP tool when available,
  avoiding shell prompts once its narrow approval is saved. CLI deny rules and
  organization policies can still require approval or block the call.

Installing or updating never registers the server, selects MCP mode, or
pre-approves tools. Uninstall cleans recognized project registration; global
registration needs `--global`; custom definitions need manual cleanup.
