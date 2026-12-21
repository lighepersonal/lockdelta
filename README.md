# lockdelta

Zero-dependency Python CLI and library for readable, CI-ready diffs of Python lockfiles.

Supports:
- **`uv.lock`**
- **`poetry.lock`** (Poetry 1.x & 2.x)
- **`pylock.toml`** (PEP 751)
- **`Pipfile.lock`**
- **`requirements.txt`** (pins, extras, markers, `--hash`, line continuations, direct URLs, editables)

Built entirely on the Python 3.11+ standard library (`tomllib`, `json`, `argparse`, `subprocess`) — no runtime dependencies.

## Install

```bash
pip install 'git+https://github.com/lighepersonal/lockdelta.git'
```

For local development:

```bash
git clone https://github.com/lighepersonal/lockdelta.git
cd lockdelta
pip install -e ".[dev]"
pytest
```

## CLI Usage

```bash
# Auto-detect and diff all changed lockfiles in the current git repo
lockdelta

# Diff a specific lockfile against HEAD
lockdelta uv.lock

# Compare staged changes or a git ref range
lockdelta uv.lock --staged
lockdelta uv.lock --ref main..HEAD

# Show the changes introduced on this branch since it diverged from main
lockdelta --ref main...HEAD

# Diff two files directly (supports '-' for stdin)
lockdelta old.lock new.lock

# Output formats: table (default), markdown, json
lockdelta uv.lock --output markdown --details
lockdelta uv.lock --output json

# Fail CI when breaking/matching changes happen (exit code 1)
lockdelta --ref origin/main..HEAD --fail-on major,downgrade,removed
```

### Example output

```text
HEAD:uv.lock -> uv.lock [uv]

Package   Change   From    To
--------  -------  ------  ------
pydantic  major    2.9.2   3.0.0
httpx     minor    0.27.2  0.28.0
certifi   patch    2024.8  2024.12
anyio     added    —       4.7.0

1 added, 1 major, 1 minor, 1 patch
```

### GitHub Actions Step Summary

In a `pull_request` workflow, fetch the branch history so Git can find the common ancestor. The summary then shows only the lockfile changes introduced by the pull request.

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
    ref: ${{ github.event.pull_request.head.sha }}
- uses: actions/setup-python@v5
  with:
    python-version: '3.12'
- name: Install lockdelta
  run: python -m pip install 'git+https://github.com/lighepersonal/lockdelta.git'
- name: Summarize dependency changes
  env:
    BASE_REF: ${{ github.base_ref }}
  run: |
    lockdelta --ref "origin/${BASE_REF}...HEAD" \
      --output markdown --details --quiet >> "$GITHUB_STEP_SUMMARY"
```

## Python API

```python
from lockdelta import diff_files, diff_git, diff_texts, render_json, render_markdown

diff = diff_git("uv.lock", base="main", target="HEAD")
print(render_markdown(diff, details=True))

# Or diff raw strings directly
diff = diff_texts(old_text, new_text, filename="requirements.txt")
if diff.matches_fail_on(["major", "downgrade"]):
    print("Breaking dependency change detected!")
print(render_json(diff))
```

## Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Success (no `--fail-on` rule triggered) |
| `1` | One or more `--fail-on` rules matched |
| `2` | Usage, git, file, or lockfile parse error |

## License

MIT
