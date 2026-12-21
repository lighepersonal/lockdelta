from __future__ import annotations

import json

from lockdelta import (
    ChangeKind,
    diff_texts,
    render_json,
    render_markdown,
    render_table,
)


def test_diff_classifies_all_change_kinds() -> None:
    before = """
alpha==1.0.0
beta==1.2.0
gamma==1.2.3
delta==2.0.0
epsilon==1.0.0
zeta==1.0.0
same==3.0.0
"""
    after = """
alpha==2.0.0
beta==1.3.0
gamma==1.2.4
delta==1.9.9
eta==0.5.0
zeta==1.0.0.post1
same==3.0.0
"""
    diff = diff_texts(before, after, filename="requirements.txt")
    by_name = {c.normalized_name: c for c in diff.changes}

    assert by_name["alpha"].kind is ChangeKind.MAJOR
    assert by_name["beta"].kind is ChangeKind.MINOR
    assert by_name["gamma"].kind is ChangeKind.PATCH
    assert by_name["delta"].kind is ChangeKind.DOWNGRADE
    assert by_name["epsilon"].kind is ChangeKind.REMOVED
    assert by_name["eta"].kind is ChangeKind.ADDED
    assert by_name["zeta"].kind is ChangeKind.POST
    assert by_name["same"].kind is ChangeKind.UNCHANGED

    assert len(diff.changed) == 7
    assert [c.normalized_name for c in diff.matches_fail_on(["major"])] == ["alpha"]
    assert {c.normalized_name for c in diff.matches_fail_on(["minor"])} == {"alpha", "beta"}
    assert {c.normalized_name for c in diff.matches_fail_on(["patch", "downgrade"])} == {
        "alpha",
        "beta",
        "gamma",
        "delta",
    }
    assert diff.matches_fail_on(["none"]) == []


def test_diff_handles_multiversion_and_source_change() -> None:
    before = """
[[package]]
name = "numpy"
version = "1.26.4"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "numpy"
version = "2.0.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "internal"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }
"""
    after = """
[[package]]
name = "numpy"
version = "1.26.4"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "numpy"
version = "2.1.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "internal"
version = "1.0.0"
source = { git = "https://example.com/internal.git" }
"""
    diff = diff_texts(before, after, filename="uv.lock")
    numpy_changes = [c for c in diff.changes if c.normalized_name == "numpy"]
    assert [(c.kind, c.old_version, c.new_version) for c in numpy_changes] == [
        (ChangeKind.MINOR, "2.0.0", "2.1.0"),
        (ChangeKind.UNCHANGED, "1.26.4", "1.26.4"),
    ]
    internal = next(c for c in diff.changes if c.normalized_name == "internal")
    assert internal.kind is ChangeKind.SOURCE_CHANGED


def test_renderers_table_markdown_json() -> None:
    diff = diff_texts(
        "requests==2.31.0\nurllib3==2.2.0\n",
        "requests==2.32.3\nurllib3==2.2.0\nhttpx==0.28.0\n",
        filename="requirements.txt",
        before_label="old.txt",
        after_label="new.txt",
    )

    table = render_table(diff, color=False)
    assert "old.txt -> new.txt [requirements]" in table
    assert "requests" in table
    assert "httpx" in table
    assert "urllib3" not in table
    assert "1 added, 1 minor" in table

    table_all = render_table(diff, color=False, show_unchanged=True)
    assert "urllib3" in table_all

    md = render_markdown(diff, details=True, title="PR Deps")
    assert "<details>" in md
    assert "PR Deps" in md
    assert "| `requests` | minor | `2.31.0` | `2.32.3` |" in md

    parsed = json.loads(render_json(diff))
    assert parsed["schema_version"] == 1
    assert parsed["format"] == "requirements"
    assert parsed["summary"]["total_changed"] == 2
    assert parsed["summary"]["minor"] == 1
    assert parsed["summary"]["added"] == 1
    assert len(parsed["changes"]) == 2
