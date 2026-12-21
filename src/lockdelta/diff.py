"""Diff engine for Python lockfile snapshots."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Iterable

from .parsers import LockFormat, LockSnapshot, PackageEntry, parse_lockfile
from .version import classify_bump, version_sort_key


class ChangeKind(StrEnum):
    """Classification of a package change between two lockfile snapshots."""

    ADDED = "added"
    REMOVED = "removed"
    MAJOR = "major"
    MINOR = "minor"
    PATCH = "patch"
    PRE = "pre"
    POST = "post"
    DOWNGRADE = "downgrade"
    SOURCE_CHANGED = "source_changed"
    OTHER = "other"
    UNCHANGED = "unchanged"


_SORT_ORDER: dict[ChangeKind, int] = {
    ChangeKind.MAJOR: 0,
    ChangeKind.DOWNGRADE: 1,
    ChangeKind.SOURCE_CHANGED: 2,
    ChangeKind.REMOVED: 3,
    ChangeKind.ADDED: 4,
    ChangeKind.MINOR: 5,
    ChangeKind.PATCH: 6,
    ChangeKind.PRE: 7,
    ChangeKind.POST: 8,
    ChangeKind.OTHER: 9,
    ChangeKind.UNCHANGED: 10,
}

# Severity ordering used by --fail-on checks.
_SEVERITY_RANK: dict[ChangeKind, int] = {
    ChangeKind.MAJOR: 3,
    ChangeKind.MINOR: 2,
    ChangeKind.PATCH: 1,
}


@dataclass(frozen=True)
class PackageChange:
    """Represents the diff of a single package (or version slot)."""

    name: str
    normalized_name: str
    kind: ChangeKind
    old_version: str | None = None
    new_version: str | None = None
    old_source: str = ""
    new_source: str = ""
    groups: frozenset[str] = frozenset()

    @property
    def is_changed(self) -> bool:
        return self.kind is not ChangeKind.UNCHANGED


@dataclass(frozen=True)
class LockDiff:
    """Structured result of diffing two lockfile snapshots."""

    format: LockFormat
    before_label: str | None
    after_label: str | None
    changes: tuple[PackageChange, ...]

    @property
    def changed(self) -> tuple[PackageChange, ...]:
        """Only entries whose state changed."""
        return tuple(c for c in self.changes if c.is_changed)

    @property
    def counts(self) -> dict[ChangeKind, int]:
        """Counts of each ChangeKind present in this diff."""
        tally: dict[ChangeKind, int] = {kind: 0 for kind in ChangeKind}
        for change in self.changes:
            tally[change.kind] += 1
        return tally

    @property
    def has_changes(self) -> bool:
        return any(c.is_changed for c in self.changes)

    def matches_fail_on(self, rules: Iterable[str]) -> list[PackageChange]:
        """Return changes that violate any of the supplied --fail-on rules."""
        normalized_rules = {r.strip().lower() for r in rules if r.strip()}
        if not normalized_rules or "none" in normalized_rules:
            return []

        matched: list[PackageChange] = []
        for change in self.changed:
            if "any" in normalized_rules:
                matched.append(change)
                continue
            if change.kind.value in normalized_rules:
                matched.append(change)
                continue
            # Hierarchical shorthand: --fail-on minor also matches major;
            # --fail-on patch also matches minor and major.
            if change.kind in _SEVERITY_RANK:
                rank = _SEVERITY_RANK[change.kind]
                if "patch" in normalized_rules and rank >= 1:
                    matched.append(change)
                elif "minor" in normalized_rules and rank >= 2:
                    matched.append(change)
                elif "major" in normalized_rules and rank >= 3:
                    matched.append(change)
        return matched

    def to_dict(self, *, include_unchanged: bool = False) -> dict[str, object]:
        """Serialize the diff to a JSON-compatible dictionary."""
        items = self.changes if include_unchanged else self.changed
        counts = self.counts
        return {
            "schema_version": 1,
            "format": self.format.value,
            "before": self.before_label,
            "after": self.after_label,
            "summary": {
                "total_changed": len(self.changed),
                **{
                    kind.value: counts[kind]
                    for kind in ChangeKind
                    if kind is not ChangeKind.UNCHANGED
                },
                "unchanged": counts[ChangeKind.UNCHANGED],
            },
            "changes": [
                {
                    "name": c.name,
                    "normalized_name": c.normalized_name,
                    "kind": c.kind.value,
                    "old_version": c.old_version,
                    "new_version": c.new_version,
                    "old_source": c.old_source or None,
                    "new_source": c.new_source or None,
                    "groups": sorted(c.groups),
                }
                for c in items
            ],
        }


def _dedupe_entries(entries: list[PackageEntry]) -> list[PackageEntry]:
    """Deduplicate identical (version, source) entries while merging groups."""
    merged: dict[tuple[str, str], PackageEntry] = {}
    for entry in entries:
        key = (entry.version, entry.source)
        if key in merged:
            existing = merged[key]
            merged[key] = PackageEntry(
                name=existing.name,
                normalized_name=existing.normalized_name,
                version=existing.version,
                source=existing.source,
                groups=existing.groups | entry.groups,
                dependencies=existing.dependencies | entry.dependencies,
                marker=existing.marker or entry.marker,
                extras=existing.extras | entry.extras,
            )
        else:
            merged[key] = entry
    return sorted(merged.values(), key=lambda e: (version_sort_key(e.version), e.source))


def _pair_entries(
    old_entries: list[PackageEntry],
    new_entries: list[PackageEntry],
) -> list[PackageChange]:
    """Pair old and new entries for the same normalized package name."""
    old_sorted = _dedupe_entries(old_entries)
    new_sorted = _dedupe_entries(new_entries)
    display_name = (new_sorted[0] if new_sorted else old_sorted[0]).name

    # Exact matches on (version, source) stay unchanged.
    old_remaining: list[PackageEntry] = []
    new_by_exact: dict[tuple[str, str], list[PackageEntry]] = defaultdict(list)
    for entry in new_sorted:
        new_by_exact[(entry.version, entry.source)].append(entry)

    changes: list[PackageChange] = []
    for entry in old_sorted:
        key = (entry.version, entry.source)
        if new_by_exact.get(key):
            matched_new = new_by_exact[key].pop(0)
            changes.append(
                PackageChange(
                    name=matched_new.name,
                    normalized_name=matched_new.normalized_name,
                    kind=ChangeKind.UNCHANGED,
                    old_version=entry.version,
                    new_version=matched_new.version,
                    old_source=entry.source,
                    new_source=matched_new.source,
                    groups=entry.groups | matched_new.groups,
                )
            )
        else:
            old_remaining.append(entry)

    new_remaining: list[PackageEntry] = []
    for bucket in new_by_exact.values():
        new_remaining.extend(bucket)
    new_remaining.sort(key=lambda e: (version_sort_key(e.version), e.source))

    # Pair same-version entries whose source changed.
    old_after_source: list[PackageEntry] = []
    new_by_ver: dict[str, list[PackageEntry]] = defaultdict(list)
    for entry in new_remaining:
        new_by_ver[entry.version].append(entry)

    for entry in old_remaining:
        if new_by_ver.get(entry.version):
            matched_new = new_by_ver[entry.version].pop(0)
            changes.append(
                PackageChange(
                    name=matched_new.name,
                    normalized_name=matched_new.normalized_name,
                    kind=ChangeKind.SOURCE_CHANGED,
                    old_version=entry.version,
                    new_version=matched_new.version,
                    old_source=entry.source,
                    new_source=matched_new.source,
                    groups=entry.groups | matched_new.groups,
                )
            )
        else:
            old_after_source.append(entry)

    new_after_source: list[PackageEntry] = []
    for bucket in new_by_ver.values():
        new_after_source.extend(bucket)
    new_after_source.sort(key=lambda e: (version_sort_key(e.version), e.source))

    # Pair remaining entries positionally as upgrades/downgrades.
    paired_count = min(len(old_after_source), len(new_after_source))
    for i in range(paired_count):
        old_e = old_after_source[i]
        new_e = new_after_source[i]
        bump = classify_bump(old_e.version, new_e.version)
        kind = ChangeKind(bump)
        changes.append(
            PackageChange(
                name=new_e.name,
                normalized_name=new_e.normalized_name,
                kind=kind,
                old_version=old_e.version,
                new_version=new_e.version,
                old_source=old_e.source,
                new_source=new_e.source,
                groups=old_e.groups | new_e.groups,
            )
        )

    for old_e in old_after_source[paired_count:]:
        changes.append(
            PackageChange(
                name=display_name,
                normalized_name=old_e.normalized_name,
                kind=ChangeKind.REMOVED,
                old_version=old_e.version,
                new_version=None,
                old_source=old_e.source,
                new_source="",
                groups=old_e.groups,
            )
        )

    for new_e in new_after_source[paired_count:]:
        changes.append(
            PackageChange(
                name=new_e.name,
                normalized_name=new_e.normalized_name,
                kind=ChangeKind.ADDED,
                old_version=None,
                new_version=new_e.version,
                old_source="",
                new_source=new_e.source,
                groups=new_e.groups,
            )
        )

    return changes


def diff_snapshots(before: LockSnapshot, after: LockSnapshot) -> LockDiff:
    """Compute a structured LockDiff between two parsed snapshots."""
    before_by_name: dict[str, list[PackageEntry]] = defaultdict(list)
    after_by_name: dict[str, list[PackageEntry]] = defaultdict(list)

    for entry in before.packages:
        before_by_name[entry.normalized_name].append(entry)
    for entry in after.packages:
        after_by_name[entry.normalized_name].append(entry)

    all_names = sorted(set(before_by_name) | set(after_by_name))
    changes: list[PackageChange] = []
    for norm_name in all_names:
        changes.extend(
            _pair_entries(before_by_name.get(norm_name, []), after_by_name.get(norm_name, []))
        )

    changes.sort(
        key=lambda c: (
            _SORT_ORDER[c.kind],
            c.normalized_name,
            c.old_version or "",
            c.new_version or "",
        )
    )

    return LockDiff(
        format=after.format,
        before_label=before.source_label,
        after_label=after.source_label,
        changes=tuple(changes),
    )


def diff_texts(
    before_text: str,
    after_text: str,
    *,
    format: LockFormat | str | None = None,
    filename: str | Path | None = None,
    before_label: str | None = "before",
    after_label: str | None = "after",
) -> LockDiff:
    """Parse two lockfile strings and return their LockDiff."""
    before_snap = parse_lockfile(
        before_text, format=format, filename=filename, source_label=before_label
    )
    after_snap = parse_lockfile(
        after_text, format=format or before_snap.format, filename=filename, source_label=after_label
    )
    return diff_snapshots(before_snap, after_snap)


def diff_files(
    before_path: str | Path,
    after_path: str | Path,
    *,
    format: LockFormat | str | None = None,
) -> LockDiff:
    """Read and diff two lockfile paths."""
    p_before = Path(before_path)
    p_after = Path(after_path)
    before_text = p_before.read_text(encoding="utf-8")
    after_text = p_after.read_text(encoding="utf-8")
    return diff_texts(
        before_text,
        after_text,
        format=format,
        filename=p_after,
        before_label=str(p_before),
        after_label=str(p_after),
    )
