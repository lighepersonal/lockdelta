"""Zero-dependency PEP 440 version parsing and bump classification."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

VersionBump = Literal[
    "unchanged",
    "major",
    "minor",
    "patch",
    "pre",
    "post",
    "downgrade",
    "other",
]

# Official PEP 440 canonical regex (case-insensitive, verbose).
_PEP440_RE = re.compile(
    r"""
    ^\s*
    v?
    (?:(?P<epoch>[0-9]+)!)?
    (?P<release>[0-9]+(?:\.[0-9]+)*)
    (?:
        [-_.]?
        (?P<pre_l>alpha|a|beta|b|preview|pre|c|rc)
        [-_.]?
        (?P<pre_n>[0-9]+)?
    )?
    (?:
        [-_.]?
        (?P<post_l>post|rev|r)
        [-_.]?
        (?P<post_n>[0-9]+)?
        |
        -(?P<post_n1>[0-9]+)
    )?
    (?:
        [-_.]?
        (?P<dev_l>dev)
        [-_.]?
        (?P<dev_n>[0-9]+)?
    )?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    \s*$
    """,
    re.VERBOSE | re.IGNORECASE,
)

_PRE_MAP = {
    "a": "a",
    "alpha": "a",
    "b": "b",
    "beta": "b",
    "c": "rc",
    "rc": "rc",
    "pre": "rc",
    "preview": "rc",
}


def _normalize_pre(label: str | None, number: str | None) -> tuple[str, int] | None:
    if label is None:
        return None
    norm_label = _PRE_MAP[label.lower()]
    return (norm_label, int(number) if number is not None else 0)


def _normalize_post(
    label: str | None, number: str | None, implicit_number: str | None
) -> tuple[str, int] | None:
    if implicit_number is not None:
        return ("post", int(implicit_number))
    if label is None:
        return None
    return ("post", int(number) if number is not None else 0)


def _normalize_dev(label: str | None, number: str | None) -> tuple[str, int] | None:
    if label is None:
        return None
    return ("dev", int(number) if number is not None else 0)


def _parse_local(local: str | None) -> tuple[int | str, ...] | None:
    if not local:
        return None
    parts: list[int | str] = []
    for token in re.split(r"[-_.]", local.lower()):
        if token.isdigit():
            parts.append(int(token))
        else:
            parts.append(token)
    return tuple(parts)


class _Infinity:
    """Sentinel that compares greater than any object."""

    def __lt__(self, other: object) -> bool:
        return False

    def __le__(self, other: object) -> bool:
        return isinstance(other, _Infinity)

    def __gt__(self, other: object) -> bool:
        return not isinstance(other, _Infinity)

    def __ge__(self, other: object) -> bool:
        return True

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Infinity)

    def __hash__(self) -> int:
        return hash("_Infinity")


class _NegativeInfinity:
    """Sentinel that compares less than any object."""

    def __lt__(self, other: object) -> bool:
        return not isinstance(other, _NegativeInfinity)

    def __le__(self, other: object) -> bool:
        return True

    def __gt__(self, other: object) -> bool:
        return False

    def __ge__(self, other: object) -> bool:
        return isinstance(other, _NegativeInfinity)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _NegativeInfinity)

    def __hash__(self) -> int:
        return hash("_NegativeInfinity")


_INF = _Infinity()
_NEG_INF = _NegativeInfinity()


def _compare_local(
    left: tuple[int | str, ...] | None, right: tuple[int | str, ...] | None
) -> int:
    if left is None and right is None:
        return 0
    if left is None:
        return -1
    if right is None:
        return 1
    for a, b in zip(left, right):
        if a == b:
            continue
        if isinstance(a, int) and isinstance(b, int):
            return -1 if a < b else 1
        if isinstance(a, int):
            # Per PEP 440, numeric local segments sort greater than string segments.
            return 1
        if isinstance(b, int):
            return -1
        return -1 if a < b else 1
    if len(left) == len(right):
        return 0
    return -1 if len(left) < len(right) else 1


@dataclass(frozen=True)
class ParsedVersion:
    """Structured PEP 440 version."""

    raw: str
    epoch: int
    release: tuple[int, ...]
    pre: tuple[str, int] | None = None
    post: tuple[str, int] | None = None
    dev: tuple[str, int] | None = None
    local: tuple[int | str, ...] | None = None

    @property
    def canonical_release(self) -> tuple[int, ...]:
        """Release segments with trailing zeros stripped (at least one element)."""
        parts = list(self.release)
        while len(parts) > 1 and parts[-1] == 0:
            parts.pop()
        return tuple(parts)

    def _base_sort_key(self) -> tuple[object, ...]:
        # Per PEP 440:
        #   epoch
        #   release (trailing zeros stripped)
        #   pre/dev/post ordering:
        #     - pure dev release (no pre, no post): sorts before alpha
        #     - pre release (with optional dev): sorts before final
        #     - final release (no pre, no post, no dev)
        #     - post release (with optional dev)
        if self.pre is None and self.post is None and self.dev is not None:
            pre_key: object = _NEG_INF
        elif self.pre is None:
            pre_key = _INF
        else:
            pre_key = self.pre

        post_key: object = _NEG_INF if self.post is None else self.post
        dev_key: object = _INF if self.dev is None else self.dev
        return (self.epoch, self.canonical_release, pre_key, post_key, dev_key)

    def compare(self, other: ParsedVersion) -> int:
        left = self._base_sort_key()
        right = other._base_sort_key()
        if left != right:
            return -1 if left < right else 1  # type: ignore[operator]
        return _compare_local(self.local, other.local)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self.compare(other) == 0

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self.compare(other) < 0

    def __le__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self.compare(other) <= 0

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self.compare(other) > 0

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self.compare(other) >= 0

    @property
    def is_prerelease(self) -> bool:
        return self.pre is not None or self.dev is not None


def parse_version(raw: str) -> ParsedVersion | None:
    """Parse a PEP 440 version string, returning None if invalid."""
    if not raw:
        return None
    match = _PEP440_RE.match(raw)
    if not match:
        return None
    epoch = int(match.group("epoch")) if match.group("epoch") else 0
    release = tuple(int(p) for p in match.group("release").split("."))
    pre = _normalize_pre(match.group("pre_l"), match.group("pre_n"))
    post = _normalize_post(
        match.group("post_l"), match.group("post_n"), match.group("post_n1")
    )
    dev = _normalize_dev(match.group("dev_l"), match.group("dev_n"))
    local = _parse_local(match.group("local"))
    return ParsedVersion(
        raw=raw.strip(),
        epoch=epoch,
        release=release,
        pre=pre,
        post=post,
        dev=dev,
        local=local,
    )


def version_sort_key(raw: str) -> tuple[int, object, str]:
    """Sort key that orders valid PEP 440 versions ahead of unparseable strings."""
    parsed = parse_version(raw)
    if parsed is not None:
        return (0, parsed, raw)
    return (1, "", raw)


def classify_bump(old_version: str, new_version: str) -> VersionBump:
    """Classify the change from old_version to new_version."""
    if old_version == new_version:
        return "unchanged"

    old = parse_version(old_version)
    new = parse_version(new_version)
    if old is None or new is None:
        return "other"

    cmp_result = old.compare(new)
    if cmp_result == 0:
        return "unchanged"
    if cmp_result > 0:
        return "downgrade"

    if new.epoch > old.epoch:
        return "major"

    old_rel = old.release + (0,) * max(0, 3 - len(old.release))
    new_rel = new.release + (0,) * max(0, 3 - len(new.release))

    # If release tuples match (ignoring trailing zeros), it's pre/post/dev/local.
    if old.canonical_release == new.canonical_release:
        if new.post is not None and old.post != new.post:
            return "post"
        if new.is_prerelease or old.is_prerelease:
            return "pre"
        return "other"

    # Moving to a pre-release of a newer release series is still a pre bump.
    if new.is_prerelease:
        return "pre"

    if new_rel[0] != old_rel[0]:
        return "major"
    if new_rel[1] != old_rel[1]:
        return "minor"
    if new_rel[2] != old_rel[2]:
        return "patch"
    # Fourth+ release segment bump counts as patch.
    return "patch"
