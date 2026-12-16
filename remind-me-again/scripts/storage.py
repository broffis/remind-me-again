"""Shared validation and location selection for session storage."""

from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


UUID_PATTERN = (
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
SESSION_HEADER = re.compile(rf"^## Session ({UUID_PATTERN})$", re.MULTILINE)
BLOCK_SEPARATOR = "\n\n---\n\n"
# A separator only counts when the next block starts with a session header.
_BLOCK_SPLIT = re.compile(rf"\n\n---\n\n(?=## Session {UUID_PATTERN}\n)")


@contextmanager
def atomic_text_writer(destination, prefix, mode=None):
    """Write beside the destination and replace it only after flushing successfully."""
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent,
            prefix=prefix, delete=False,
        ) as output:
            temporary_path = Path(output.name)
            yield output
            output.flush()
            os.fsync(output.fileno())
        if mode is not None:
            os.chmod(temporary_path, mode)
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def repository(cwd):
    """Find the nearest working tree, including linked worktrees."""
    directory = Path(cwd).expanduser().resolve(strict=True)
    for candidate in (directory, *directory.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def require_project(cwd, expected):
    """Reject a launcher invocation that resolved to a different project."""
    root = repository(cwd)
    expected = Path(expected).expanduser().resolve(strict=True)
    if root is None or root != expected:
        raise ValueError("Session directory does not match the launcher's project.")
    return root


def project_directory(cwd):
    """Return the working directory and its configured session storage."""
    working_directory = Path(cwd).expanduser().resolve(strict=True)
    if not working_directory.is_dir():
        raise ValueError("Working directory must be a directory.")
    root = repository(working_directory)
    if root is None:
        location = os.environ.get("REMIND_ME_AGAIN_STORAGE")
        if not location:
            raise ValueError(
                "Outside a Git repository, set REMIND_ME_AGAIN_STORAGE to an "
                "absolute storage directory."
            )
    else:
        settings_path = root / ".github" / "session-info.json"
        if settings_path.is_symlink():
            raise ValueError(f"Refusing symbolic link: {settings_path}")
        settings = {}
        if settings_path.exists():
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(settings, dict) or settings.get("version") != 1:
                raise ValueError(f"Invalid settings: {settings_path}")
        location = settings.get("storage_directory", str(root / ".remind-me-again"))
    if not isinstance(location, str) or not location.strip():
        raise ValueError("Storage directory must be a non-empty absolute path.")
    project = Path(location).expanduser()
    if not project.is_absolute():
        raise ValueError("Storage directory must be an absolute path.")
    if project.is_symlink():
        raise ValueError("Storage directory must not be a symbolic link.")
    project = project.resolve()
    if root is not None and (
        project == root or project == root / ".git" or project.is_relative_to(root / ".git")
    ):
        raise ValueError("Storage directory cannot be the repository root or Git metadata.")
    for directory in (project, project / "raw summaries", project / "rollup"):
        if not directory.resolve().is_relative_to(project):
            raise ValueError("Summary directories must remain inside storage.")
    return working_directory, project


def prepare_storage(cwd):
    """Make repository-local storage private before creating any state files."""
    working_directory, project = project_directory(cwd)
    root = repository(working_directory)
    if root is None or not project.is_relative_to(root):
        return project
    relative = project.relative_to(root)
    if relative == Path("."):
        raise ValueError("Storage directory must not be the repository root.")
    tracked = subprocess.run(
        ["git", "-C", str(root), "--literal-pathspecs", "ls-files", "-z", "--", str(relative)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if tracked.returncode:
        raise ValueError(f"Cannot inspect tracked files: {tracked.stderr.decode().strip()}")
    if tracked.stdout:
        raise ValueError(f"Storage directory contains tracked files: {project}")
    check = ["git", "-C", str(root), "check-ignore", "-q", "--no-index",
             "--", str(relative) + "/"]
    ignored = subprocess.run(check, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if ignored.returncode not in (0, 1):
        raise ValueError(f"Cannot check Git ignore rules: {ignored.stderr.decode().strip()}")
    if ignored.returncode == 0:
        return project
    ignore = project / ".gitignore"
    if project.exists() and any(project.iterdir()):
        if (
            ignore.is_symlink() or not ignore.is_file()
            or ignore.read_text(encoding="utf-8") != "*\n"
            or any(path != ignore for path in project.rglob(".gitignore"))
        ):
            raise ValueError(
                f"Storage directory is not Git-ignored and is not empty: {project}"
            )
        return project
    project.mkdir(parents=True, exist_ok=True)
    try:
        with ignore.open("x", encoding="utf-8") as file:
            file.write("*\n")
    except FileExistsError as error:
        raise ValueError(f"Cannot protect storage with Git ignore rules: {ignore}") from error
    return project


def validate_date(value):
    """Accept only a real calendar date spelled exactly as YYYY-MM-DD."""
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Date must use YYYY-MM-DD.")
    return value


def split_blocks(text):
    """Split a raw summary file into per-session blocks, preserving their bytes."""
    if not text:
        return []
    blocks = _BLOCK_SPLIT.split(text)
    for block in blocks:
        if not re.match(rf"## Session {UUID_PATTERN}\n", block):
            raise ValueError("Raw summary content has no session ID.")
    return blocks


def block_session_id(block):
    return SESSION_HEADER.match(block).group(1).lower()
