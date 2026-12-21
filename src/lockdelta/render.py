"""Renderers for LockDiff objects (terminal table, Markdown, JSON)."""

from __future__ import annotations

import json

from .diff import ChangeKind, LockDiff, PackageChange

_ANSI_RESET = "\033[0m"
_ANSI_BOLD = "\033[1m"
_ANSI_DIM = "\033[2m"

_ANSI_COLORS: dict[ChangeKind, str] = {
    ChangeKind.MAJOR: "\033[1;31m",         # bold red
    ChangeKind.DOWNGRADE: "\033[1;35m",     # bold magenta
    ChangeKind.SOURCE_CHANGED: "\033[33m",  # yellow
    ChangeKind.REMOVED: "\033[31m",         # red
    ChangeKind.ADDED: "\033[32m",           # green
    ChangeKind.MINOR: "\033[36m",           # cyan
    ChangeKind.PATCH: "\033[34m",           # blue
    ChangeKind.PRE: "\033[33m",             # yellow
    ChangeKind.POST: "\033[34m",            # blue
    ChangeKind.OTHER: "\033[33m",           # yellow
    ChangeKind.UNCHANGED: "\033[2m",        # dim
}

_LABELS: dict[ChangeKind, str] = {
    ChangeKind.MAJOR: "major",
    ChangeKind.MINOR: "minor",
    ChangeKind.PATCH: "patch",
    ChangeKind.PRE: "pre",
    ChangeKind.POST: "post",
    ChangeKind.DOWNGRADE: "downgrade",
    ChangeKind.SOURCE_CHANGED: "source",
    ChangeKind.ADDED: "added",
    ChangeKind.REMOVED: "removed",
    ChangeKind.OTHER: "changed",
    ChangeKind.UNCHANGED: "unchanged",
}


def _colorize(text: str, code: str, enabled: bool) -> str:
    if not enabled:
        return text
    return f"{code}{text}{_ANSI_RESET}"


def _format_summary(diff: LockDiff) -> str:
    counts = diff.counts
    order = (
        ChangeKind.ADDED,
        ChangeKind.REMOVED,
        ChangeKind.MAJOR,
        ChangeKind.MINOR,
        ChangeKind.PATCH,
        ChangeKind.PRE,
        ChangeKind.POST,
        ChangeKind.DOWNGRADE,
        ChangeKind.SOURCE_CHANGED,
        ChangeKind.OTHER,
    )
    parts = [f"{counts[k]} {_LABELS[k]}" for k in order if counts[k] > 0]
    if not parts:
        return "No package changes."
    return ", ".join(parts)


def _format_change_cells(change: PackageChange) -> tuple[str, str, str, str]:
    old_val = change.old_version or "—"
    new_val = change.new_version or "—"
    if change.kind is ChangeKind.SOURCE_CHANGED:
        old_val = f"{old_val} ({change.old_source or 'default'})"
        new_val = f"{new_val} ({change.new_source or 'default'})"
    return (change.name, _LABELS[change.kind], old_val, new_val)


def render_table(
    diff: LockDiff,
    *,
    color: bool = False,
    show_unchanged: bool = False,
) -> str:
    """Render a LockDiff as an aligned terminal table."""
    rows_src = diff.changes if show_unchanged else diff.changed
    summary = _format_summary(diff)

    header_parts: list[str] = []
    if diff.before_label and diff.after_label:
        header_parts.append(f"{diff.before_label} -> {diff.after_label}")
    header_parts.append(f"[{diff.format.value}]")
    header = _colorize(" ".join(header_parts), _ANSI_BOLD, color)

    if not rows_src:
        return f"{header}\n{summary}"

    raw_rows = [_format_change_cells(c) for c in rows_src]
    col_names = ("Package", "Change", "From", "To")
    widths = [
        max(len(col_names[i]), *(len(r[i]) for r in raw_rows))
        for i in range(4)
    ]

    def fmt_line(cells: tuple[str, str, str, str]) -> str:
        return "  ".join(cells[i].ljust(widths[i]) for i in range(4)).rstrip()

    lines = [
        header,
        "",
        _colorize(fmt_line(col_names), _ANSI_DIM, color),
        _colorize("  ".join("-" * w for w in widths), _ANSI_DIM, color),
    ]

    for change, cells in zip(rows_src, raw_rows):
        padded_kind = cells[1].ljust(widths[1])
        colored_kind = _colorize(padded_kind, _ANSI_COLORS[change.kind], color)
        line = (
            f"{cells[0].ljust(widths[0])}  "
            f"{colored_kind}  "
            f"{cells[2].ljust(widths[2])}  "
            f"{cells[3]}"
        ).rstrip()
        lines.append(line)

    lines.append("")
    lines.append(summary)
    return "\n".join(lines)


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(
    diff: LockDiff,
    *,
    show_unchanged: bool = False,
    details: bool = False,
    title: str | None = None,
) -> str:
    """Render a LockDiff as GitHub-flavored Markdown."""
    rows_src = diff.changes if show_unchanged else diff.changed
    summary = _format_summary(diff)
    heading = title or (
        f"Dependency changes ({diff.after_label or diff.format.value})"
    )

    if not rows_src:
        return f"### {_escape_md(heading)}\n\n{summary}"

    table_lines = [
        "| Package | Change | From | To |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for change in rows_src:
        name, kind_label, old_val, new_val = _format_change_cells(change)
        old_cell = f"`{_escape_md(old_val)}`" if old_val != "—" else "—"
        new_cell = f"`{_escape_md(new_val)}`" if new_val != "—" else "—"
        table_lines.append(
            f"| `{_escape_md(name)}` | {kind_label} | {old_cell} | {new_cell} |"
        )

    body = "\n".join(table_lines)
    if details:
        return (
            f"<details>\n"
            f"<summary><strong>{_escape_md(heading)}</strong> — {summary}</summary>\n\n"
            f"{body}\n\n"
            f"</details>"
        )
    return f"### {_escape_md(heading)}\n\n{summary}\n\n{body}"


def render_json(
    diff: LockDiff,
    *,
    show_unchanged: bool = False,
    indent: int | None = 2,
) -> str:
    """Render a LockDiff as JSON."""
    payload = diff.to_dict(include_unchanged=show_unchanged)
    return json.dumps(payload, indent=indent, sort_keys=False)
