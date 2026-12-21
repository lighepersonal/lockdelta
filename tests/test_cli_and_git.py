from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from lockdelta.cli import main
from lockdelta.git import diff_git, list_changed_lockfiles


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    return repo


def test_cli_two_file_diff_and_fail_on(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old_file = tmp_path / "old.txt"
    new_file = tmp_path / "new.txt"
    old_file.write_text("pydantic==2.9.0\n", encoding="utf-8")
    new_file.write_text("pydantic==3.0.0\n", encoding="utf-8")

    code = main([str(old_file), str(new_file), "--output", "json", "--fail-on", "major"])
    assert code == 1
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["major"] == 1

    code_ok = main([str(old_file), str(new_file), "--fail-on", "removed"])
    assert code_ok == 0


def test_cli_stdin_diff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import io

    new_file = tmp_path / "requirements.txt"
    new_file.write_text("click==8.1.7\n", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO("click==8.1.6\n"))

    code = main(["-", str(new_file), "--no-color"])
    assert code == 0
    out = capsys.readouterr().out
    assert "patch" in out
    assert "8.1.6" in out
    assert "8.1.7" in out


def test_cli_invalid_fail_on_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--fail-on", "bogus"])
    assert code == 2
    assert "Unknown --fail-on" in capsys.readouterr().err


def test_cli_package_filter_scopes_output_and_fail_rules(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    before = tmp_path / "requirements-old.txt"
    after = tmp_path / "requirements-new.txt"
    before.write_text("my_app==1.0\nclick==8.1\nhttpx==0.28.0\n", encoding="utf-8")
    after.write_text("my_app==1.1\nclick==9.0\nhttpx==0.28.1\n", encoding="utf-8")
    args = [str(before), str(after), "--output", "json", "--fail-on", "major"]

    assert main([*args, "--package", "My.App,missing", "--package", "HTTPX"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert {change["normalized_name"] for change in report["changes"]} == {"my-app", "httpx"}
    assert report["summary"]["total_changed"] == 2
    assert report["summary"]["major"] == 0

    assert main([*args, "--package", "CLICK"]) == 1
    assert json.loads(capsys.readouterr().out)["summary"]["major"] == 1


def test_cli_package_filter_rejects_version_constraints(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--package", "click>=8"]) == 2
    assert "Invalid --package name" in capsys.readouterr().err


def test_git_diff_working_tree_staged_and_range(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    lock = repo / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "httpx"\nversion = "0.27.0"\n',
        encoding="utf-8",
    )
    _git(repo, "add", "uv.lock")
    _git(repo, "commit", "-m", "initial lock")

    # Modify working tree
    lock.write_text(
        '[[package]]\nname = "httpx"\nversion = "0.28.0"\n',
        encoding="utf-8",
    )
    assert list_changed_lockfiles(cwd=repo) == ["uv.lock"]
    diff_wt = diff_git("uv.lock", cwd=repo)
    assert diff_wt.counts["minor"] == 1  # type: ignore[index]

    # Stage change and commit on branch
    _git(repo, "add", "uv.lock")
    diff_staged = diff_git("uv.lock", staged=True, cwd=repo)
    assert diff_staged.changed[0].new_version == "0.28.0"

    _git(repo, "commit", "-m", "bump httpx")

    # Add a brand-new requirements.txt (untracked)
    req = repo / "requirements.txt"
    req.write_text("rich==13.9.4\n", encoding="utf-8")
    assert list_changed_lockfiles(cwd=repo) == ["requirements.txt"]

    monkeypatch.chdir(repo)
    code = main(["--ref", "HEAD~1..HEAD", "--output", "markdown"])
    assert code == 0
    md = capsys.readouterr().out
    assert "`httpx`" in md
    assert "0.27.0" in md
    assert "0.28.0" in md


def test_cli_three_dot_uses_merge_base_on_diverged_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    lock = repo / "requirements.txt"
    lock.write_text("click==8.1.0\n", encoding="utf-8")
    _git(repo, "add", lock.name)
    _git(repo, "commit", "-m", "Add lockfile")
    _git(repo, "branch", "feature")
    lock.write_text("click==9.0.0\n", encoding="utf-8")
    _git(repo, "commit", "-am", "Update Click on main")
    _git(repo, "switch", "feature")
    lock.write_text("click==8.1.1\n", encoding="utf-8")
    _git(repo, "commit", "-am", "Patch Click on feature")

    monkeypatch.chdir(repo)
    assert main(["--ref", "main...HEAD", "--output", "json", "--fail-on", "downgrade"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["patch"] == 1
    assert main(["--ref", "main..HEAD", "--output", "json", "--fail-on", "downgrade"]) == 1
    assert json.loads(capsys.readouterr().out)["summary"]["downgrade"] == 1


def test_cli_discovers_lockfiles_from_a_subdirectory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    lock = repo / " dependencies ☃" / "requirements.txt"
    lock.parent.mkdir()
    lock.write_text("click==8.1.0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "Add lockfile")
    lock.write_text("click==8.1.1\n", encoding="utf-8")
    nested = repo / "app"
    nested.mkdir()

    monkeypatch.chdir(nested)
    assert main(["--output", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["patch"] == 1
