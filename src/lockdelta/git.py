"""Git integration helpers for diffing lockfiles across refs, index, and working tree."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .diff import LockDiff, diff_texts
from .parsers import LockFormat


class GitError(RuntimeError):
    """Raised when a git command fails unexpectedly."""


_KNOWN_LOCKFILE_EXACT = frozenset(
    {
        "uv.lock",
        "poetry.lock",
        "pylock.toml",
        "pipfile.lock",
    }
)


def is_lockfile_path(path: str | Path) -> bool:
    """Return True if the filename matches a recognized Python lockfile."""
    name = Path(path).name.lower()
    if name in _KNOWN_LOCKFILE_EXACT:
        return True
    if name.startswith("pylock.") and name.endswith(".toml"):
        return True
    if name.startswith("requirements") and name.endswith(".txt"):
        return True
    return False


def _run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found on PATH.") from exc


def get_repo_root(cwd: str | Path | None = None) -> Path:
    """Return the root directory of the git repository containing cwd."""
    proc = _run_git(["rev-parse", "--show-toplevel"], cwd=Path(cwd) if cwd else None)
    if proc.returncode != 0:
        detail = os.fsdecode(proc.stderr).strip() or "Not a git repository."
        raise GitError(detail)
    return Path(os.fsdecode(proc.stdout.removesuffix(b"\n")))


def get_merge_base(base: str, target: str) -> str:
    """Return the common ancestor used by Git's three-dot diff."""
    proc = _run_git(["merge-base", "--", base, target])
    if proc.returncode != 0:
        detail = os.fsdecode(proc.stderr).strip() or "No common ancestor. Check that both refs have been fetched."
        raise GitError(f"Cannot find a merge base for {base!r} and {target!r}: {detail}")
    return proc.stdout.decode("ascii").strip()


def _read_git_object(spec: str, repo_root: Path) -> str | None:
    """Read a git object (e.g. 'HEAD:uv.lock' or ':uv.lock'), returning None if absent."""
    proc = _run_git(["show", spec], cwd=repo_root)
    if proc.returncode == 0:
        return proc.stdout.decode("utf-8")
    # git returns 128 when a path does not exist in the specified tree/index.
    stderr = os.fsdecode(proc.stderr).strip()
    stderr_lower = stderr.lower()
    if (
        "does not exist" in stderr_lower
        or "exists on disk, but not in" in stderr_lower
        or "path '" in stderr_lower
    ):
        return None
    raise GitError(f"git show {spec!r} failed: {stderr}")


def _to_repo_relative(path: str | Path, repo_root: Path, cwd: Path) -> str:
    p = Path(path)
    abs_path = p if p.is_absolute() else (cwd / p)
    try:
        rel = abs_path.resolve().relative_to(repo_root.resolve())
    except ValueError as exc:
        raise GitError(
            f"Path {path!r} is outside git repository {repo_root}."
        ) from exc
    return rel.as_posix()


def list_changed_lockfiles(
    *,
    base: str = "HEAD",
    target: str | None = None,
    staged: bool = False,
    cwd: str | Path | None = None,
) -> list[str]:
    """Return repo-relative paths of lockfiles changed relative to base."""
    start_dir = Path(cwd) if cwd else Path.cwd()
    repo_root = get_repo_root(start_dir)

    args = ["diff", "--name-only", "-z"]
    if staged:
        args.extend(["--cached", base])
    elif target is not None:
        args.extend([base, target])
    else:
        args.append(base)

    proc = _run_git(args, cwd=repo_root)
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {os.fsdecode(proc.stderr).strip()}")

    paths = set(os.fsdecode(proc.stdout).split("\0"))

    # Also include untracked lockfiles when comparing against working tree.
    if not staged and target is None:
        untracked = _run_git(
            ["ls-files", "-z", "--others", "--exclude-standard"], cwd=repo_root
        )
        if untracked.returncode == 0:
            paths.update(os.fsdecode(untracked.stdout).split("\0"))

    return sorted(path for path in paths if is_lockfile_path(path))


def diff_git(
    path: str | Path,
    *,
    base: str = "HEAD",
    target: str | None = None,
    staged: bool = False,
    format: LockFormat | str | None = None,
    cwd: str | Path | None = None,
) -> LockDiff:
    """Diff a lockfile against git history, staged index, or another ref."""
    if staged and target is not None:
        raise ValueError("Cannot specify both staged=True and target.")

    start_dir = Path(cwd) if cwd else Path.cwd()
    repo_root = get_repo_root(start_dir)
    rel_path = _to_repo_relative(path, repo_root, start_dir)

    before_text = _read_git_object(f"{base}:{rel_path}", repo_root)
    before_label = f"{base}:{rel_path}"

    if staged:
        after_text = _read_git_object(f":{rel_path}", repo_root)
        after_label = f"index:{rel_path}"
    elif target is not None:
        after_text = _read_git_object(f"{target}:{rel_path}", repo_root)
        after_label = f"{target}:{rel_path}"
    else:
        work_path = repo_root / rel_path
        after_text = work_path.read_text(encoding="utf-8") if work_path.exists() else None
        after_label = rel_path

    if before_text is None and after_text is None:
        raise GitError(f"Lockfile {rel_path!r} not found in {base!r} or target.")

    return diff_texts(
        before_text or "",
        after_text or "",
        format=format,
        filename=rel_path,
        before_label=before_label,
        after_label=after_label,
    )
