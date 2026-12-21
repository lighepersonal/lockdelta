from __future__ import annotations

import json

import pytest

from lockdelta.parsers import LockFormat, LockParseError, detect_format, parse_lockfile


def test_parse_uv_lock() -> None:
    text = """
version = 1
requires-python = ">=3.11"

[[package]]
name = "my_app"
version = "0.1.0"
source = { virtual = "." }
dependencies = [{ name = "requests" }]

[[package]]
name = "Requests"
version = "2.32.3"
source = { registry = "https://pypi.org/simple" }
dependencies = [{ name = "urllib3" }, { name = "certifi" }]

[[package]]
name = "custom-lib"
version = "1.0.0"
source = { git = "https://github.com/example/custom-lib.git" }
"""
    snap = parse_lockfile(text, filename="uv.lock")
    assert snap.format is LockFormat.UV
    by_name = {p.normalized_name: p for p in snap.packages}
    assert by_name["my-app"].groups == frozenset({"workspace"})
    assert by_name["requests"].version == "2.32.3"
    assert by_name["requests"].source == "pypi"
    assert by_name["requests"].dependencies == frozenset({"urllib3", "certifi"})
    assert by_name["custom-lib"].source.startswith("git:")


def test_parse_poetry_lock_v1_and_v2() -> None:
    text = """
[[package]]
name = "pytest"
version = "8.3.3"
category = "dev"

[package.dependencies]
iniconfig = "*"
pluggy = ">=1.5,<2"

[[package]]
name = "httpx"
version = "0.28.0"
groups = ["main", "docs"]

[package.source]
type = "git"
url = "https://github.com/encode/httpx.git"
resolved_reference = "abcdef123"

[metadata]
lock-version = "2.0"
"""
    snap = parse_lockfile(text)
    assert snap.format is LockFormat.POETRY
    by_name = {p.normalized_name: p for p in snap.packages}
    assert by_name["pytest"].groups == frozenset({"dev"})
    assert by_name["pytest"].dependencies == frozenset({"iniconfig", "pluggy"})
    assert by_name["httpx"].groups == frozenset({"main", "docs"})
    assert by_name["httpx"].source == "git:https://github.com/encode/httpx.git#abcdef123"


def test_parse_pylock_toml_pep751() -> None:
    text = """
lock-version = "1.0"
created-by = "uv"

[[packages]]
name = "click"
version = "8.1.7"
index = "https://pypi.org/simple"

[[packages]]
name = "local_pkg"
directory = { path = "./packages/local_pkg" }

[[packages]]
name = "vcs_pkg"
vcs = { type = "git", url = "https://github.com/org/repo.git", commit-id = "deadbeef" }
"""
    snap = parse_lockfile(text)
    assert snap.format is LockFormat.PYLOCK
    by_name = {p.normalized_name: p for p in snap.packages}
    assert by_name["click"].version == "8.1.7"
    assert by_name["click"].source == "pypi"
    assert by_name["local-pkg"].source == "dir:./packages/local_pkg"
    assert by_name["vcs-pkg"].source == "git:https://github.com/org/repo.git#deadbeef"


def test_parse_pipfile_lock() -> None:
    payload = {
        "_meta": {"hash": {"sha256": "abc"}},
        "default": {
            "Django": {"version": "==5.1.2", "extras": ["argon2"]},
            "private-lib": {"git": "https://example.com/lib.git", "ref": "v2"},
        },
        "develop": {
            "pytest": {"version": "==8.3.3", "markers": "python_version >= '3.11'"},
        },
    }
    snap = parse_lockfile(json.dumps(payload), filename="Pipfile.lock")
    assert snap.format is LockFormat.PIPFILE
    by_name = {p.normalized_name: p for p in snap.packages}
    assert by_name["django"].version == "5.1.2"
    assert by_name["django"].groups == frozenset({"default"})
    assert by_name["django"].extras == frozenset({"argon2"})
    assert by_name["private-lib"].source == "git:https://example.com/lib.git#v2"
    assert by_name["pytest"].groups == frozenset({"develop"})
    assert by_name["pytest"].marker == "python_version >= '3.11'"


def test_parse_requirements_txt_features() -> None:
    text = """
# Top comment
--index-url https://pypi.org/simple
-r base.txt

requests[security, socks]==2.32.3 \\
    --hash=sha256:aaaa \\
    --hash=sha256:bbbb  # inline comment
colorama==0.4.6 ; sys_platform == "win32"
my-tool @ git+https://github.com/org/my-tool.git@main
-e git+https://github.com/org/editable.git#egg=editable_pkg
urllib3>=2.0,<3.0
"""
    snap = parse_lockfile(text, filename="requirements.txt")
    assert snap.format is LockFormat.REQUIREMENTS
    by_name = {p.normalized_name: p for p in snap.packages}
    assert by_name["requests"].version == "2.32.3"
    assert by_name["requests"].extras == frozenset({"security", "socks"})
    assert by_name["colorama"].marker == 'sys_platform == "win32"'
    assert by_name["my-tool"].source == "git+https://github.com/org/my-tool.git@main"
    assert by_name["editable-pkg"].source.startswith("editable:")
    assert by_name["urllib3"].version == ">=2.0,<3.0"


def test_detect_format_fallback_and_errors() -> None:
    assert detect_format("requests==2.32.3\n") is LockFormat.REQUIREMENTS
    assert detect_format("{}", filename="Pipfile.lock") is LockFormat.PIPFILE
    assert detect_format("", filename="pylock.prod.toml") is LockFormat.PYLOCK

    with pytest.raises(LockParseError):
        parse_lockfile("not valid toml = [", format="uv")

    with pytest.raises(LockParseError):
        parse_lockfile("{not json", format="pipfile")

    with pytest.raises(LockParseError):
        parse_lockfile("", format="unknown_fmt")
