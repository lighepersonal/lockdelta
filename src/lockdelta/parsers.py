"""Parsers for Python lockfile formats."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any


class LockFormat(StrEnum):
    """Supported lockfile formats."""

    UV = "uv"
    POETRY = "poetry"
    PYLOCK = "pylock"
    PIPFILE = "pipfile"
    REQUIREMENTS = "requirements"


class LockParseError(ValueError):
    """Raised when a lockfile cannot be parsed or its format cannot be detected."""


@dataclass(frozen=True)
class PackageEntry:
    """Normalized representation of a locked package entry."""

    name: str
    normalized_name: str
    version: str
    source: str = ""
    groups: frozenset[str] = frozenset()
    dependencies: frozenset[str] = frozenset()
    marker: str | None = None
    extras: frozenset[str] = frozenset()

    def identity_key(self) -> tuple[str, str, str]:
        return (self.normalized_name, self.version, self.source)


@dataclass(frozen=True)
class LockSnapshot:
    """Parsed snapshot of a lockfile."""

    format: LockFormat
    packages: tuple[PackageEntry, ...]
    source_label: str | None = None


_NORMALIZE_RE = re.compile(r"[-_.]+")


def normalize_name(name: str) -> str:
    """Normalize a Python distribution name per PEP 503."""
    return _NORMALIZE_RE.sub("-", name).lower().strip("-")


def detect_format(
    text: str,
    *,
    filename: str | Path | None = None,
) -> LockFormat:
    """Detect the lockfile format from filename and/or file contents."""
    if filename is not None:
        base = Path(filename).name.lower()
        if base == "uv.lock" or base.endswith(".uv.lock"):
            return LockFormat.UV
        if base == "poetry.lock" or base.endswith(".poetry.lock"):
            return LockFormat.POETRY
        if base == "pylock.toml" or (base.startswith("pylock.") and base.endswith(".toml")):
            return LockFormat.PYLOCK
        if base == "pipfile.lock" or base.endswith(".pipfile.lock"):
            return LockFormat.PIPFILE
        if base.endswith(".txt") or base.endswith(".in") or "requirements" in base:
            return LockFormat.REQUIREMENTS

    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(data, dict) and (
                "_meta" in data or "default" in data or "develop" in data
            ):
                return LockFormat.PIPFILE

    if stripped:
        try:
            toml_data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            pass
        else:
            if "lock-version" in toml_data and "packages" in toml_data:
                return LockFormat.PYLOCK
            if "packages" in toml_data and isinstance(toml_data["packages"], list):
                return LockFormat.PYLOCK
            if "package" in toml_data and isinstance(toml_data["package"], list):
                metadata = toml_data.get("metadata")
                if isinstance(metadata, dict) and "lock-version" in metadata:
                    return LockFormat.POETRY
                return LockFormat.UV
            if "resolution-markers" in toml_data or "requires-python" in toml_data:
                return LockFormat.UV

    return LockFormat.REQUIREMENTS


def parse_lockfile(
    text: str,
    *,
    format: LockFormat | str | None = None,
    filename: str | Path | None = None,
    source_label: str | None = None,
) -> LockSnapshot:
    """Parse lockfile text into a LockSnapshot."""
    if format is None:
        resolved_format = detect_format(text, filename=filename)
    elif isinstance(format, LockFormat):
        resolved_format = format
    else:
        try:
            resolved_format = LockFormat(format.lower())
        except ValueError as exc:
            valid = ", ".join(f.value for f in LockFormat)
            raise LockParseError(
                f"Unsupported lockfile format {format!r}. Expected one of: {valid}."
            ) from exc

    if resolved_format is LockFormat.UV:
        packages = _parse_uv_lock(text)
    elif resolved_format is LockFormat.POETRY:
        packages = _parse_poetry_lock(text)
    elif resolved_format is LockFormat.PYLOCK:
        packages = _parse_pylock_toml(text)
    elif resolved_format is LockFormat.PIPFILE:
        packages = _parse_pipfile_lock(text)
    elif resolved_format is LockFormat.REQUIREMENTS:
        packages = _parse_requirements(text)
    else:  # pragma: no cover
        raise LockParseError(f"Unsupported lockfile format: {resolved_format!r}")

    return LockSnapshot(
        format=resolved_format,
        packages=tuple(packages),
        source_label=source_label or (str(filename) if filename is not None else None),
    )


def _format_uv_source(source: Any) -> str:
    if not isinstance(source, dict):
        return ""
    if "registry" in source:
        registry = str(source["registry"])
        if registry.rstrip("/") == "https://pypi.org/simple":
            return "pypi"
        return f"registry:{registry}"
    if "git" in source:
        return f"git:{source['git']}"
    if "directory" in source:
        return f"dir:{source['directory']}"
    if "editable" in source:
        return f"editable:{source['editable']}"
    if "virtual" in source:
        return f"virtual:{source['virtual']}"
    if "url" in source:
        return f"url:{source['url']}"
    if "path" in source:
        return f"path:{source['path']}"
    return ""


def _extract_dep_names(raw_deps: Any) -> frozenset[str]:
    names: set[str] = set()
    if isinstance(raw_deps, list):
        for item in raw_deps:
            if isinstance(item, str):
                names.add(normalize_name(item))
            elif isinstance(item, dict) and "name" in item:
                names.add(normalize_name(str(item["name"])))
    elif isinstance(raw_deps, dict):
        for key in raw_deps:
            names.add(normalize_name(str(key)))
    return frozenset(names)


def _load_toml(text: str, label: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise LockParseError(f"Invalid TOML in {label}: {exc}") from exc
    if not isinstance(data, dict):
        raise LockParseError(f"Expected TOML table at root of {label}.")
    return data


def _parse_uv_lock(text: str) -> list[PackageEntry]:
    data = _load_toml(text, "uv.lock")
    raw_packages = data.get("package", [])
    if not isinstance(raw_packages, list):
        raise LockParseError("Expected [[package]] array in uv.lock.")

    entries: list[PackageEntry] = []
    for pkg in raw_packages:
        if not isinstance(pkg, dict):
            continue
        name = pkg.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        version = str(pkg.get("version", "")).strip()
        source = _format_uv_source(pkg.get("source"))
        groups: set[str] = set()
        if source.startswith(("virtual:", "editable:")):
            groups.add("workspace")

        deps = set(_extract_dep_names(pkg.get("dependencies")))
        for field in ("optional-dependencies", "dev-dependencies"):
            group_map = pkg.get(field)
            if isinstance(group_map, dict):
                for group_deps in group_map.values():
                    deps.update(_extract_dep_names(group_deps))

        if not version and source:
            version = source

        entries.append(
            PackageEntry(
                name=name.strip(),
                normalized_name=normalize_name(name),
                version=version,
                source=source,
                groups=frozenset(groups),
                dependencies=frozenset(deps),
                marker=str(pkg["marker"]) if "marker" in pkg else None,
            )
        )
    return entries


def _format_poetry_source(source: Any) -> str:
    if not isinstance(source, dict):
        return ""
    src_type = str(source.get("type", "")).strip()
    url = str(source.get("url", "")).strip()
    ref = str(source.get("resolved_reference") or source.get("reference") or "").strip()
    if src_type == "git":
        return f"git:{url}#{ref}" if ref else f"git:{url}"
    if src_type and url:
        return f"{src_type}:{url}"
    return src_type


def _parse_poetry_lock(text: str) -> list[PackageEntry]:
    data = _load_toml(text, "poetry.lock")
    raw_packages = data.get("package", [])
    if not isinstance(raw_packages, list):
        raise LockParseError("Expected [[package]] array in poetry.lock.")

    entries: list[PackageEntry] = []
    for pkg in raw_packages:
        if not isinstance(pkg, dict):
            continue
        name = pkg.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        version = str(pkg.get("version", "")).strip()
        source = _format_poetry_source(pkg.get("source"))

        groups: set[str] = set()
        raw_groups = pkg.get("groups")
        if isinstance(raw_groups, list):
            groups.update(str(g) for g in raw_groups)
        elif isinstance(pkg.get("category"), str):
            groups.add(str(pkg["category"]))

        deps = _extract_dep_names(pkg.get("dependencies"))
        extras_raw = pkg.get("extras")
        extras = (
            frozenset(str(k) for k in extras_raw)
            if isinstance(extras_raw, dict)
            else frozenset()
        )

        entries.append(
            PackageEntry(
                name=name.strip(),
                normalized_name=normalize_name(name),
                version=version,
                source=source,
                groups=frozenset(groups),
                dependencies=deps,
                marker=str(pkg["markers"]) if "markers" in pkg else None,
                extras=extras,
            )
        )
    return entries


def _format_pylock_source(pkg: dict[str, Any]) -> str:
    if isinstance(pkg.get("vcs"), dict):
        vcs = pkg["vcs"]
        vcs_type = vcs.get("type", "vcs")
        url = vcs.get("url", "")
        commit = vcs.get("commit-id") or vcs.get("requested-revision") or ""
        return f"{vcs_type}:{url}#{commit}" if commit else f"{vcs_type}:{url}"
    if isinstance(pkg.get("directory"), dict):
        return f"dir:{pkg['directory'].get('path', '')}"
    if isinstance(pkg.get("archive"), dict):
        return f"archive:{pkg['archive'].get('url', '')}"
    if pkg.get("index"):
        index = str(pkg["index"])
        if index.rstrip("/") == "https://pypi.org/simple":
            return "pypi"
        return f"index:{index}"
    return ""


def _parse_pylock_toml(text: str) -> list[PackageEntry]:
    data = _load_toml(text, "pylock.toml")
    raw_packages = data.get("packages", [])
    if not isinstance(raw_packages, list):
        raise LockParseError("Expected [[packages]] array in pylock.toml.")

    entries: list[PackageEntry] = []
    for pkg in raw_packages:
        if not isinstance(pkg, dict):
            continue
        name = pkg.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        source = _format_pylock_source(pkg)
        version = str(pkg.get("version", "")).strip() or source
        marker = str(pkg["marker"]) if "marker" in pkg else None
        raw_groups = pkg.get("dependency-groups")
        groups = (
            frozenset(str(g) for g in raw_groups)
            if isinstance(raw_groups, list)
            else frozenset()
        )
        entries.append(
            PackageEntry(
                name=name.strip(),
                normalized_name=normalize_name(name),
                version=version,
                source=source,
                groups=groups,
                marker=marker,
            )
        )
    return entries


def _parse_pipfile_lock(text: str) -> list[PackageEntry]:
    if not text.strip():
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LockParseError(f"Invalid JSON in Pipfile.lock: {exc}") from exc
    if not isinstance(data, dict):
        raise LockParseError("Expected JSON object at root of Pipfile.lock.")

    entries: list[PackageEntry] = []
    for section, items in data.items():
        if section == "_meta" or not isinstance(items, dict):
            continue
        for name, spec in items.items():
            if not isinstance(spec, dict):
                continue
            raw_ver = str(spec.get("version", "")).strip()
            version = raw_ver.removeprefix("==").strip()
            source = ""
            if "git" in spec:
                ref = spec.get("ref", "")
                source = f"git:{spec['git']}#{ref}" if ref else f"git:{spec['git']}"
            elif "path" in spec:
                source = f"path:{spec['path']}"
            elif "file" in spec:
                source = f"file:{spec['file']}"
            elif "index" in spec:
                source = f"index:{spec['index']}"
            if not version and source:
                version = source

            raw_extras = spec.get("extras")
            extras = (
                frozenset(str(e) for e in raw_extras)
                if isinstance(raw_extras, list)
                else frozenset()
            )
            marker = str(spec["markers"]) if "markers" in spec else None

            entries.append(
                PackageEntry(
                    name=name.strip(),
                    normalized_name=normalize_name(name),
                    version=version,
                    source=source,
                    groups=frozenset({section}),
                    marker=marker,
                    extras=extras,
                )
            )
    return entries


_REQ_FLAG_WITH_ARG = frozenset(
    {
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "-i",
        "--index-url",
        "--extra-index-url",
        "-f",
        "--find-links",
        "--trusted-host",
        "--no-binary",
        "--only-binary",
        "--prefer-binary",
        "--hash",
    }
)

_REQ_NAME_RE = re.compile(
    r"""
    ^\s*
    (?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)
    (?:\[(?P<extras>[^\]]+)\])?
    \s*
    (?P<rest>.*?)
    \s*$
    """,
    re.VERBOSE,
)

_HASH_OPT_RE = re.compile(r"\s+--hash=\S+")


def _strip_comment(line: str) -> str:
    """Strip pip-style comments (whitespace followed by #) outside quotes."""
    in_quote: str | None = None
    for idx, ch in enumerate(line):
        if ch in ("'", '"'):
            if in_quote == ch:
                in_quote = None
            elif in_quote is None:
                in_quote = ch
        elif ch == "#" and in_quote is None:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _join_continuations(text: str) -> list[str]:
    lines: list[str] = []
    buffer = ""
    for raw_line in text.splitlines():
        line = _strip_comment(raw_line).rstrip()
        if line.endswith("\\"):
            buffer += line[:-1] + " "
        else:
            buffer += line
            if buffer.strip():
                lines.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        lines.append(buffer.strip())
    return lines


def _parse_requirements(text: str) -> list[PackageEntry]:
    entries: list[PackageEntry] = []
    for line in _join_continuations(text):
        cleaned = _HASH_OPT_RE.sub("", line).strip()
        if not cleaned:
            continue

        # Handle editable installs (-e / --editable) only if they contain #egg=
        if cleaned.startswith(("-e ", "--editable ")):
            target = cleaned.split(None, 1)[1].strip()
            egg_match = re.search(r"[#&]egg=([A-Za-z0-9._-]+)", target)
            if egg_match:
                name = egg_match.group(1)
                entries.append(
                    PackageEntry(
                        name=name,
                        normalized_name=normalize_name(name),
                        version=f"editable:{target}",
                        source=f"editable:{target}",
                    )
                )
            continue

        # Skip pip option lines (-r, -c, --index-url, --hash, etc.)
        if cleaned.startswith("-"):
            first = cleaned.split("=", 1)[0].split(None, 1)[0]
            if first in _REQ_FLAG_WITH_ARG or cleaned.startswith("--"):
                continue

        # Split environment marker outside quotes.
        marker: str | None = None
        spec_part = cleaned
        if ";" in cleaned:
            left, right = cleaned.split(";", 1)
            spec_part = left.strip()
            marker = right.strip() or None

        match = _REQ_NAME_RE.match(spec_part)
        if not match:
            continue
        name = match.group("name")
        extras_raw = match.group("extras")
        extras = (
            frozenset(e.strip() for e in extras_raw.split(",") if e.strip())
            if extras_raw
            else frozenset()
        )
        rest = match.group("rest").strip()

        source = ""
        version = ""
        if rest.startswith("@"):
            url = rest[1:].strip()
            source = url
            version = url
        elif rest.startswith("=="):
            version = rest[2:].strip()
            # Handle accidental trailing flags after version
            if " " in version:
                version = version.split()[0]
        elif rest:
            version = rest

        entries.append(
            PackageEntry(
                name=name,
                normalized_name=normalize_name(name),
                version=version,
                source=source,
                marker=marker,
                extras=extras,
            )
        )
    return entries
