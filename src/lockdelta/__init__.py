"""Zero-dependency diffing for Python lockfiles."""

from __future__ import annotations

from .diff import (
    ChangeKind,
    LockDiff,
    PackageChange,
    diff_files,
    diff_snapshots,
    diff_texts,
)
from .git import GitError, diff_git, list_changed_lockfiles
from .parsers import (
    LockFormat,
    LockParseError,
    LockSnapshot,
    PackageEntry,
    detect_format,
    parse_lockfile,
)
from .render import render_json, render_markdown, render_table

__version__ = "0.3.0"

__all__ = [
    "ChangeKind",
    "GitError",
    "LockDiff",
    "LockFormat",
    "LockParseError",
    "LockSnapshot",
    "PackageChange",
    "PackageEntry",
    "__version__",
    "detect_format",
    "diff_files",
    "diff_git",
    "diff_snapshots",
    "diff_texts",
    "list_changed_lockfiles",
    "parse_lockfile",
    "render_json",
    "render_markdown",
    "render_table",
]
