# Copilot Instructions

## Commands

- Full Python suite: `python3 -B -m unittest discover -s tests -v`
- Full Node suite: `npm test`
- One Python test: `python3 -B -m unittest tests.test_save_summary.SaveSummaryTests.test_replaces_same_session_block_and_keeps_other_sessions`
- One Node test file: `node --test tests/npm-installer.test.cjs`
- Coverage, after installing development dependencies (`python3 -m pip install -r requirements-dev.txt` and `npm ci`): `python3 -m coverage erase && python3 -B -m coverage run -m unittest discover -s tests -v && python3 -m coverage combine && python3 -m coverage report`; `npm run test:coverage`.
- Release ZIP: `python3 build_release.py --version vX.Y.Z`
- npm package preview: `npm pack --dry-run --ignore-scripts`
- Workflow syntax lint: `go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12`

CI enforces at least 90.01% line coverage separately for Python and JavaScript. Python 3.9+ and Node 22+ are supported; CI tests Ubuntu and macOS.

## Architecture

- `remind-me-again/SKILL.md` is the agent-facing operation contract and is copied into installed skill directories. It orchestrates saving, reading, rollups, and configuration; Python helpers implement the filesystem operations.
- `storage.py` resolves shared repository storage, or an explicitly configured location outside Git. `save_summary.py` writes or replaces daily per-session blocks; `rollup.py` prepares and validates incremental rollups; `retrieval.py` reads rollups and uncovered raw blocks. `migrate_storage.py` merges legacy histories offline.
- `autosave.py` manages opt-in repo/global hooks and checkpoint deduplication. `checkpoint_mcp.py` exposes a project-bound stdio MCP writer and settings reader; `setup_mcp.py` registers or removes MCP/hook configuration.
- `install.py` and `bin/remind-me-again.cjs` are distribution entry points. The Node CLI forwards actions to the Python installer; the npm package has no runtime dependencies or install lifecycle scripts.
- `build_release.py` packages the skill, helpers, installer, README, and license into a versioned ZIP plus checksum. `.github/workflows/verify.yml` is the CI release gate; `release.yml` publishes npm and ZIP assets.

## Repository Conventions

- Keep helpers standard-library-only and compatible with Python 3.9 on macOS/Linux. Tests isolate `Path.home()` using temporary homes rather than writing real session data.
- Repository subdirectories share history in `.remind-me-again` by default; custom paths use the repository setting, or `REMIND_ME_AGAIN_STORAGE` outside Git. Preserve Git-ignore safeguards and never silently hide existing unignored files.
- Legacy migration requires all writers stopped; preserve originals, rollup coverage, and destination backups. Existing autosave state is not migrated.
- Raw Markdown is structured: blocks start with `## Session <UUID>` and are separated only before another session header. Saves replace a session's cumulative block; checkpoint markers make retries idempotent.
- Rollups are incremental and only the same day's rollup is refreshed. Replaced raw blocks become pending again. Preserve v2 block SHA-256 metadata and legacy metadata reading. `rollup save` must reject stale prepared plans.
- Persisted state uses locks, symlink checks, and temporary files plus atomic replacement; preserve validation and concurrency protections.
- Installation does not enable automation. Explicit MCP setup enables repo autosave and selects MCP transport; permission approval is a separate opt-in. Preserve unrelated configuration and refuse conflicting or modified managed setup.
- This repository ignores its generated `.github/session-info.json`, `.github/hooks/session-info.json`, and `.mcp.json`; do not commit local settings or absolute paths from them.
- Update distribution payloads when adding helpers: check `install.py`, `build_release.py`, npm packaging, and their tests. Keep `package.json` and `.release-please-manifest.json` versions consistent.
