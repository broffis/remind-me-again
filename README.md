# remind-me-again

The `remind-me-again` skill saves and retrieves session summaries locally:

```text
<repository>/.remind-me-again/
  raw summaries/
    2026-10-23.md
  rollup/
    2026-10-23.md
```

The default is shared by the repository and its subdirectories and is Git-ignored.
You can choose an absolute storage directory per repository. Outside Git, set
`REMIND_ME_AGAIN_STORAGE` to an absolute directory. See
[storage configuration and migration](docs/installation.md#summary-storage).

- **Raw summaries**: each session has one block (with its UUID and
  `copilot --resume=<sessionId>`) in the session start date's file. Saving again
  replaces that session's block with a new cumulative summary; other sessions are untouched.
- **Rollups**: summarize only raw session blocks not yet covered by earlier rollups
  (a replaced block counts as new again), named by the local date of creation. Repeating one on the same day refreshes it;
  earlier days' rollups stay unchanged. Each lists its related session IDs, dates, and resume commands.
- **Division of work**: the agent writes the synthesis; the Python helper selects
  new input, generates session references, and tracks which session blocks
  were consumed by hash in hidden Markdown metadata. Don't remove that metadata
  or edit raw files by hand; files without session headers cause an explicit error.

## Quick start

Requires **Python 3.9+ on macOS or Linux** and Copilot CLI. With Node.js 22+,
install using:

```sh
npx remind-me-again install
```

No `@latest` suffix is required. Alternatively, download the ZIP from
[GitHub Releases](https://github.com/broffis/remind-me-again/releases),
unzip it, and run:

```sh
python3 install.py
```

Then in Copilot CLI run `/skills reload` and `/skills info remind-me-again`.
Manual save and read are ready; autosave and autoread remain off.

To enable automation, choose **one** setup:

- **Temporary plugin:** follow the [launcher setup](docs/mcp-setup.md#launcher-managed-automation).
  Start each automated session with the launcher or its optional
  [`copilot --rma=on` shortcut](docs/mcp-setup.md#optional-copilot---rmaon-shortcut).
- **Persistent project setup:** follow the [MCP setup](docs/mcp-setup.md#persistent-project-setup)
  to start ordinary `copilot` sessions with project registrations instead.

These approaches conflict; switching to the launcher requires the documented
migration. Both are optional.

| Prompt                                         | Result                                                  |
| ---------------------------------------------- | ------------------------------------------------------- |
| `Use the /remind-me-again skill: save`         | Save current session progress.                          |
| `Use the /remind-me-again skill: read`         | Retrieve the latest rollup plus uncovered raw progress. |
| `Use the /remind-me-again skill: review --all` | Review every rollup plus uncovered raw progress.        |
| `Use the /remind-me-again skill: rollup`       | Create or refresh today's rollup.                       |

## Documentation

- [Installation, update, and uninstall](docs/installation.md): ZIP, npm/npx, and development installs.
- [Using the skill](docs/usage.md): commands, manual retrieval, and full-project review.
- [Autoread and autosave](docs/automation.md): opt-in automation, overrides, and hook behavior.
- [Project-bound MCP writer](docs/mcp-setup.md): optional narrower-permission autosave transport.
- [Maintainer guide](docs/maintainers.md): scripts, releases, CI, and tests. See also [RELEASE_FLOW.md](RELEASE_FLOW.md).

## Feature TODOs

- [x] Add guided viewing and changing of settings through the skill's `configure` operation (v0.4.0).
- [x] Add a standalone terminal `settings` command for viewing automation and MCP settings.
- [x] Improve resilience when the runtime session ID is missing, without guessing an ID or saving to the wrong session.
- [x] Remove references to the skill's old names and unnecessary installation/setup migration support.
- [ ] Select necessary CI checks/jobs based on changed files while preserving required status checks.
