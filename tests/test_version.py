from __future__ import annotations

import pytest

from lockdelta.version import classify_bump, parse_version


def test_parse_valid_pep440_versions() -> None:
    v = parse_version("1!2.3.4rc2.post1.dev3+ubuntu.24")
    assert v is not None
    assert v.epoch == 1
    assert v.release == (2, 3, 4)
    assert v.pre == ("rc", 2)
    assert v.post == ("post", 1)
    assert v.dev == ("dev", 3)
    assert v.local == ("ubuntu", 24)


def test_parse_invalid_version_returns_none() -> None:
    assert parse_version("") is None
    assert parse_version("git+https://example.com/repo.git") is None
    assert parse_version("not-a-version") is None


def test_pep440_ordering() -> None:
    ordered = [
        "1.0.dev1",
        "1.0a1.dev1",
        "1.0a1",
        "1.0a2",
        "1.0b1",
        "1.0rc1",
        "1.0",
        "1.0+local.1",
        "1.0+local.2",
        "1.0+local.10",
        "1.0.post1.dev1",
        "1.0.post1",
        "1.0.1",
        "1.1.0",
        "2.0.0",
        "1!0.1.0",
    ]
    parsed = [parse_version(s) for s in ordered]
    assert all(p is not None for p in parsed)
    for left, right in zip(parsed, parsed[1:]):
        assert left < right, f"Expected {left.raw} < {right.raw}"


def test_trailing_zero_equality() -> None:
    assert parse_version("1.2") == parse_version("1.2.0")
    assert classify_bump("1.2", "1.2.0") == "unchanged"


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("1.2.3", "1.2.3", "unchanged"),
        ("1.2.3", "2.0.0", "major"),
        ("1.2.3", "1.3.0", "minor"),
        ("1.2.3", "1.2.4", "patch"),
        ("1.2.3", "1.2.3.1", "patch"),
        ("1.2.3", "1!0.1.0", "major"),
        ("1.2.3rc1", "1.2.3", "pre"),
        ("1.2.3", "2.0.0a1", "pre"),
        ("1.2.3", "1.2.3.post1", "post"),
        ("2.0.0", "1.9.9", "downgrade"),
        ("1.2.0", "1.2.0.dev1", "downgrade"),
        ("1.0.0", "git+https://example.com/a.git", "other"),
    ],
)
def test_classify_bump(old: str, new: str, expected: str) -> None:
    assert classify_bump(old, new) == expected
