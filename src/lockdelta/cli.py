"""Command-line interface for lockdelta."""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from . import __version__
from .diff import LockDiff, diff_texts
from .git import GitError, diff_git, get_merge_base, get_repo_root, list_changed_lockfiles
from .parsers import LockFormat, LockParseError, normalize_name
from .render import render_json, render_markdown, render_table

_VALID_FAIL_ON = frozenset(
    {
        "none",
        "any",
        "major",
        "minor",
        "patch",
        "pre",
        "post",
        "downgrade",
        "source_changed",
        "removed",
        "added",
        "other",
    }
)
_PACKAGE_NAME = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9._-]*[a-zA-Z0-9])?")


def _parse_ref_spec(ref: str) -> tuple[str, str | None]:
    """Parse a ref or range into the comparison's base and target."""
    if "..." in ref:
        base, target = ref.split("...", 1)
        target = target or "HEAD"
        return get_merge_base(base or "HEAD", target), target
    if ".." in ref:
        base, target = ref.split("..", 1)
        return (base or "HEAD", target or None)
    return (ref, None)


def _parse_fail_on(raw_values: list[str] | None) -> list[str]:
    if not raw_values:
        return []
    rules: list[str] = []
    for raw in raw_values:
        for item in raw.split(","):
            rule = item.strip().lower()
            if not rule:
                continue
            if rule not in _VALID_FAIL_ON:
                valid = ", ".join(sorted(_VALID_FAIL_ON))
                raise ValueError(
                    f"Unknown --fail-on value {rule!r}. Expected one of: {valid}."
                )
            rules.append(rule)
    return rules


def _parse_packages(raw_values: list[str]) -> set[str]:
    packages: set[str] = set()
    for raw in raw_values:
        for item in raw.split(","):
            name = item.strip()
            if not _PACKAGE_NAME.fullmatch(name):
                raise ValueError(
                    f"Invalid --package name {name!r}. "
                    "Use distribution names without extras or version constraints."
                )
            packages.add(normalize_name(name))
    return packages


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lockdelta",
        description=(
            "Readable, CI-ready diffs for Python lockfiles "
            "(uv.lock, poetry.lock, pylock.toml, Pipfile.lock, requirements.txt)."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="PATH",
        help=(
            "Either two lockfiles (OLD NEW, use '-' for stdin) "
            "or one lockfile path to diff via git. "
            "With no paths, auto-detects changed lockfiles in the git repo."
        ),
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Diff all changed lockfiles detected in the current git repository.",
    )
    parser.add_argument(
        "--ref",
        default="HEAD",
        metavar="REF",
        help="Git ref or range (e.g. main, main..HEAD, main...HEAD). Default: HEAD.",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Compare staged (index) lockfile against --ref.",
    )
    parser.add_argument(
        "-o",
        "--output",
        choices=("table", "markdown", "json"),
        default="table",
        help="Output format. Default: table.",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=tuple(f.value for f in LockFormat),
        default=None,
        help="Override lockfile format auto-detection.",
    )
    parser.add_argument(
        "--fail-on",
        action="append",
        metavar="RULE",
        help=(
            "Exit with code 1 when matching changes occur "
            "(e.g. major, minor, patch, downgrade, removed, added, any). "
            "Repeatable or comma-separated."
        ),
    )
    parser.add_argument(
        "--package",
        action="append",
        default=[],
        metavar="NAME",
        help="Limit output and --fail-on checks to these packages. Repeatable or comma-separated.",
    )
    parser.add_argument(
        "--show-unchanged",
        action="store_true",
        help="Include unchanged packages in the output.",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="Wrap Markdown output in a collapsible <details> block.",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="Custom heading for Markdown output.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress output for lockfiles with no package changes.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color codes in table output.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _read_path_or_stdin(spec: str) -> str:
    if spec == "-":
        return sys.stdin.read()
    return Path(spec).read_text(encoding="utf-8")


def _use_color(no_color_flag: bool) -> bool:
    if no_color_flag or os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def _render_diff(diff: LockDiff, args: argparse.Namespace) -> str:
    if args.output == "json":
        return render_json(diff, show_unchanged=args.show_unchanged)
    if args.output == "markdown":
        return render_markdown(
            diff,
            show_unchanged=args.show_unchanged,
            details=args.details,
            title=args.title,
        )
    return render_table(
        diff,
        color=_use_color(args.no_color),
        show_unchanged=args.show_unchanged,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the lockdelta CLI."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        fail_rules = _parse_fail_on(args.fail_on)
        packages = _parse_packages(args.package)
    except ValueError as exc:
        print(f"lockdelta: {exc}", file=sys.stderr)
        return 2

    diffs: list[LockDiff] = []
    try:
        base_ref, target_ref = _parse_ref_spec(args.ref)
        if args.staged and target_ref is not None:
            raise ValueError("cannot combine --staged with a ref range.")

        if len(args.paths) == 2 and not args.all:
            old_spec, new_spec = args.paths
            if old_spec == "-" and new_spec == "-":
                raise ValueError("Cannot read both OLD and NEW from stdin.")
            before_text = _read_path_or_stdin(old_spec)
            after_text = _read_path_or_stdin(new_spec)
            hint = new_spec if new_spec != "-" else old_spec
            diffs.append(
                diff_texts(
                    before_text,
                    after_text,
                    format=args.format,
                    filename=None if hint == "-" else hint,
                    before_label="stdin" if old_spec == "-" else old_spec,
                    after_label="stdin" if new_spec == "-" else new_spec,
                )
            )
        elif len(args.paths) == 1 and not args.all:
            diffs.append(
                diff_git(
                    args.paths[0],
                    base=base_ref,
                    target=target_ref,
                    staged=args.staged,
                    format=args.format,
                )
            )
        elif len(args.paths) == 0 or args.all:
            diff_cwd = None
            targets = args.paths
            if not targets:
                diff_cwd = get_repo_root()
                targets = list_changed_lockfiles(
                    base=base_ref,
                    target=target_ref,
                    staged=args.staged,
                    cwd=diff_cwd,
                )
            if not targets:
                if not args.quiet:
                    if args.output == "json":
                        print("[]")
                    else:
                        print("No changed lockfiles found.")
                return 0
            for rel_path in targets:
                diffs.append(
                    diff_git(
                        rel_path,
                        base=base_ref,
                        target=target_ref,
                        staged=args.staged,
                        format=args.format,
                        cwd=diff_cwd,
                    )
                )
        else:
            # Multiple explicit paths passed without --all: diff each via git.
            for path_spec in args.paths:
                diffs.append(
                    diff_git(
                        path_spec,
                        base=base_ref,
                        target=target_ref,
                        staged=args.staged,
                        format=args.format,
                    )
                )
    except (FileNotFoundError, GitError, LockParseError, OSError, ValueError) as exc:
        print(f"lockdelta: {exc}", file=sys.stderr)
        return 2

    if packages:
        diffs = [
            replace(
                diff,
                changes=tuple(change for change in diff.changes if change.normalized_name in packages),
            )
            for diff in diffs
        ]

    visible_diffs = [d for d in diffs if (d.has_changes or not args.quiet or args.show_unchanged)]

    if args.output == "json" and len(diffs) > 1:
        import json

        payload = [d.to_dict(include_unchanged=args.show_unchanged) for d in visible_diffs]
        print(json.dumps(payload, indent=2))
    elif visible_diffs:
        rendered = [_render_diff(d, args) for d in visible_diffs]
        separator = "\n\n"
        print(separator.join(rendered))

    if fail_rules:
        violations = [
            change
            for diff in diffs
            for change in diff.matches_fail_on(fail_rules)
        ]
        if violations:
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
