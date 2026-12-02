# Maintainer guide

Back to the [README](../README.md).

## Scripts

Helpers live in `remind-me-again/scripts/`.

| Script | Responsibility and reading order |
| --- | --- |
| `storage.py` | Validate dates and map a working directory to its project storage. |
| `save_summary.py` | Validate a summary, then write or replace the session's block atomically under a lock. |
| `rollup.py` | `prepare` reads rollup history and uncovered raw session blocks; `save` checks that snapshot, renders Markdown, and replaces the file atomically. |
| `retrieval.py` | `retrieve` combines rollup sections and uncovered raw sections, then applies the context limit. |
| `autosave.py` | `configure` installs settings/hooks; `handle` dispatches events; `checkpoint` writes the session block before recording success. |
| `launcher.py`, `launcher_guard.py` | Launch temporary project-bound automation and issue/consume per-call MCP proofs. |
| `checkpoint_mcp.py`, `setup_mcp.py` | Serve checkpoint tools and manage or migrate recognized MCP registrations. |

Persisted state details:

- Autosave keeps three turn hashes: `turn` (latest user prompt), `requested`
  (turn already given a save continuation), and `saved` (last successful
  checkpoint). They are hashes, not summary text.
- A failed state update can follow a successful raw write; the block's
  checkpoint marker makes retrying that write safe.
- Raw files hold one block per session ID, split on `---` only when followed by
  a `## Session <uuid>` header. Saves rewrite the file atomically (temp file +
  rename) under `raw summaries/.lock`.
- Rollup `sources` records per-block SHA-256 digests (metadata version 2; legacy
  byte-prefix checkpoints are still read, and fall back to re-rolling the file if
  their prefix was modified). A replaced block has a new digest, so it is pending
  again. `prepare` returns
  prospective checkpoints without persisting them; only `save` commits them.
  Retrieval reuses that logic but never advances it.

## Building a downloadable release

From the repository root, choose the intended release version:

```sh
python3 build_release.py --version v0.1.0
```

This creates `dist/remind-me-again-v0.1.0.zip` and its `.zip.sha256`
checksum. The ZIP contains only the skill, required helpers, installer, README,
and license; it excludes tests, local summaries, caches, and Git metadata.
Existing artifacts are not overwritten.

Publish those two files as assets on a GitHub Release for
`broffis/remind-me-again` after reviewing and merging the code.
Building locally does not push, tag, or publish anything. Users can verify a
download on macOS/Linux with `shasum -a 256 -c <archive>.zip.sha256`.

## Building the npm package

The npm entry point in `bin/remind-me-again.cjs` calls `install.py` with
argument arrays (no shell interpolation). The package has no npm dependencies
or install lifecycle scripts. `package.json` explicitly includes the skill
and Python helpers while excluding tests and local artifacts.

```sh
npm test
npm pack
```

`npm pack` creates `remind-me-again-<version>.tgz` locally.
To try it without publishing, use an isolated installation directory:

```sh
npm exec --package=./remind-me-again-<version>.tgz -- \
  remind-me-again install --skills-dir /path/to/temporary-skills
```

Publishing is a separate, explicit action requiring npm authorization for the
`remind-me-again` package. Neither building nor running tests publishes the package.
The package version is maintained in `package.json`; coordinate it with the
intended GitHub Release version.

## CI/CD and releases

See [RELEASE_FLOW.md](https://github.com/broffis/remind-me-again/blob/main/RELEASE_FLOW.md)
for verification, versioning, administrator setup, publishing, and recovery.

## Requirements and checks

- Python 3.9+ on macOS or Linux; no external dependencies.
- Git repositories use shared repository-local storage by default. Outside Git,
  `REMIND_ME_AGAIN_STORAGE` must name an absolute storage directory.
- Saves take a per-project lock and replace the daily file atomically.
  Rollups are replaced atomically under a separate lock and reject stale plans.
- Helpers use only local files and make no network or model calls. Autosave asks
  the existing Copilot agent to write the checkpoint; no separate CLI or SDK client runs.

```sh
python3 -B -m unittest discover -s tests -v
```

CI enforces **greater than 90% line coverage separately for Python and
JavaScript** (90.01% minimum). This does not measure adherence to conversational
skill instructions; guided choices and cancellation still need live acceptance
testing. Python coverage includes subprocesses and all project Python sources;
JavaScript coverage includes the CLI and publication helper, not test files.
Coverage tools are development-only dependencies.

The c8 dependency tree overrides `test-exclude`'s `glob` and `minimatch` to
newer major versions to address advisories. Revisit these overrides when
upstream supports patched versions directly; verify coverage filtering and
threshold enforcement when changing them.

```sh
python3 -m pip install -r requirements-dev.txt
npm ci
python3 -m coverage erase
python3 -B -m coverage run -m unittest discover -s tests -v
python3 -m coverage combine
python3 -m coverage report
npm run test:coverage
```
