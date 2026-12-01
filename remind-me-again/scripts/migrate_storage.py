"""Merge legacy home-relative histories into the configured repository storage."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from rollup import BODY_MARKER, covered_hashes, digest, read_metadata, render_rollup
from storage import (
    BLOCK_SEPARATOR, block_session_id, prepare_storage, project_directory, repository,
    split_blocks, validate_date,
)


def legacy_sources(root):
    """Find old storage projects whose working directories belong to this repo."""
    home = Path.home().resolve()
    try:
        relative = root.relative_to(home)
    except ValueError:
        return []
    base = home / ".copilot" / "session-info" / relative
    if base.is_symlink():
        raise ValueError(f"Legacy storage is a symbolic link: {base}")
    if not base.exists():
        return []
    if not base.is_dir():
        raise ValueError(f"Legacy storage is not a directory: {base}")
    legacy_root = home / ".copilot" / "session-info"
    if not base.resolve().is_relative_to(legacy_root.resolve()):
        raise ValueError(f"Legacy storage escapes its root: {base}")
    sources = []
    def report_walk_error(error):
        raise error

    for current, dirs, files in os.walk(base, followlinks=False, onerror=report_walk_error):
        path = Path(current)
        if any((path / name).is_symlink() for name in dirs):
            raise ValueError(f"Legacy storage contains a symbolic link: {path}")
        if "raw summaries" in files or "rollup" in files:
            raise ValueError(f"History path is not a directory: {path}")
        if "raw summaries" not in dirs and "rollup" not in dirs:
            continue
        working = root / path.relative_to(base)
        if not working.is_dir():
            raise ValueError(
                f"Cannot determine the repository for a missing legacy working directory: {working}"
            )
        if repository(working) == root:
            sources.append(path)
        dirs[:] = [name for name in dirs if name not in (
            "raw summaries", "rollup", ".autosave", ".autoread"
        )]
    return sorted(sources)


def markdown_files(source, folder):
    directory = source / folder
    if directory.is_symlink():
        raise ValueError(f"History directory is a symbolic link: {directory}")
    if directory.exists() and not directory.is_dir():
        raise ValueError(f"History path is not a directory: {directory}")
    files = {}
    for path in sorted(directory.glob("*.md")):
        validate_date(path.stem)
        if path.is_symlink():
            raise ValueError(f"History file is a symbolic link: {path}")
        files[path.name] = path.read_bytes()
    return files


def saved_timestamp(block):
    for line in block.splitlines():
        if line.startswith("- Saved: "):
            try:
                stamp = datetime.fromisoformat(line[len("- Saved: "):])
                if stamp.utcoffset() is None:
                    raise ValueError("Timezone is missing.")
                return stamp.timestamp()
            except ValueError as error:
                raise ValueError("Conflicting session blocks need valid save timestamps.") from error
    raise ValueError("Conflicting session blocks need valid save timestamps.")


def merge_histories(histories):
    """Build raw and rollup files without changing any source."""
    raw = {}
    for _, files, _ in histories:
        for name, content in files.items():
            for block in split_blocks(content.decode("utf-8")):
                key = (name, block_session_id(block))
                previous = raw.get(key)
                if previous is not None and previous != block:
                    older, newer = saved_timestamp(previous), saved_timestamp(block)
                    if older == newer:
                        raise ValueError(f"Conflicting session blocks have equal timestamps: {key}")
                    if older > newer:
                        continue
                raw[key] = block
    merged_raw = {}
    for (name, _), block in sorted(raw.items()):
        merged_raw.setdefault(name, []).append(block)
    merged_raw = {
        name: BLOCK_SEPARATOR.join(blocks).encode("utf-8")
        for name, blocks in merged_raw.items()
    }

    states = [{} for _ in histories]
    dates = sorted({name for _, _, rolls in histories for name in rolls})
    merged_rollups = {}
    for name in dates:
        sessions = set()
        summaries = []
        for index, (source, files, rolls) in enumerate(histories):
            if name not in rolls:
                continue
            text = rolls[name].decode("utf-8")
            metadata = read_metadata(text, source / "rollup" / name)
            for filename, checkpoint in metadata["sources"].items():
                if filename not in files:
                    raise ValueError(f"Previously summarized raw file is missing: {source / filename}")
                states[index][filename] = covered_hashes(checkpoint, files[filename])
            sessions.update((item["date"], item["id"]) for item in metadata["sessions"])
            summaries.append(f"### History from {source}\n\n{text.split(BODY_MARKER, 1)[1].strip()}")
        coverage = {}
        for state in states:
            for filename, hashes in state.items():
                coverage.setdefault(filename, set()).update(hashes)
        plan = {
            "date": Path(name).stem,
            "sources": {key: {"blocks": sorted(value)} for key, value in coverage.items()},
            "sessions": [{"date": day, "id": session} for day, session in sorted(sessions)],
        }
        merged_rollups[name] = render_rollup(plan, "\n\n".join(summaries)).encode("utf-8")
    return merged_raw, merged_rollups


def migrate(cwd, confirm_offline=False):
    if not confirm_offline:
        raise ValueError("Stop all writers for this repository and pass --confirm-offline.")
    root = repository(cwd)
    if root is None:
        raise ValueError("Legacy migration requires a Git repository.")
    _, project = project_directory(cwd)
    sources = legacy_sources(root)
    if not sources:
        return 0
    home = Path.home().resolve()
    legacy_base = home / ".copilot" / "session-info" / root.relative_to(home)
    if project.is_relative_to(legacy_base.resolve()):
        raise ValueError("Destination must not be inside legacy storage.")
    marker = project / ".migration.json"
    if marker.is_symlink():
        raise ValueError(f"Migration record is a symbolic link: {marker}")
    previous = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else {}
    if not isinstance(previous, dict):
        raise ValueError("Invalid migration record.")
    histories = []
    fingerprints = {}
    for source in sources:
        raw = markdown_files(source, "raw summaries")
        rolls = markdown_files(source, "rollup")
        fingerprint = digest(json.dumps({
            "raw": {name: digest(value) for name, value in raw.items()},
            "rollup": {name: digest(value) for name, value in rolls.items()},
        }, sort_keys=True).encode("utf-8"))
        key = str(source)
        fingerprints[key] = fingerprint
        if key in previous:
            if previous[key] != fingerprint:
                raise ValueError(f"Previously migrated history has changed: {source}")
        else:
            histories.append((source, raw, rolls))
    if not histories:
        return 0
    if project.exists():
        histories.insert(0, (project, markdown_files(project, "raw summaries"),
                             markdown_files(project, "rollup")))
    raw, rolls = merge_histories(histories)
    prepare_storage(cwd)
    project.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".migration-", dir=project) as temp:
        stage = Path(temp)
        outputs = {
            **{Path("raw summaries") / name: content for name, content in raw.items()},
            **{Path("rollup") / name: content for name, content in rolls.items()},
            Path(".migration.json"): (json.dumps({**previous, **fingerprints}, indent=2) + "\n").encode(),
        }
        for relative, content in outputs.items():
            target = project / relative
            if target.is_symlink() or target.parent.is_symlink():
                raise ValueError(f"Migration target is a symbolic link: {target}")
            staged = stage / "new" / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(content)
        backup_root = project / ".migration-backups"
        if backup_root.is_symlink():
            raise ValueError(f"Migration backup directory is a symbolic link: {backup_root}")
        backup = backup_root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup.mkdir(parents=True)
        for relative in outputs:
            target = project / relative
            if target.exists():
                saved = backup / relative
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
        changed = []
        try:
            for relative in outputs:
                target = project / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(stage / "new" / relative, target)
                changed.append(relative)
        except OSError as error:
            rollback_errors = []
            for relative in reversed(changed):
                target = project / relative
                saved = backup / relative
                try:
                    if saved.exists():
                        restore = stage / "restore" / relative
                        restore.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(saved, restore)
                        os.replace(restore, target)
                    else:
                        target.unlink()
                except OSError as rollback_error:
                    rollback_errors.append(f"{target}: {rollback_error}")
            raise OSError(
                f"Migration incomplete: {error}. Backup: {backup}. "
                f"Rollback errors: {rollback_errors or 'none'}; legacy sources remain unchanged."
            ) from error
    return len(histories) - (1 if histories[0][0] == project else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--confirm-offline", action="store_true")
    args = parser.parse_args()
    try:
        count = migrate(args.cwd, args.confirm_offline)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Cannot migrate history: {error}\n")
    print(f"Migrated {count} legacy histories; originals were preserved.")


if __name__ == "__main__":
    main()
