"""The ``.sru.toml`` workspace configuration file.

Schema (version 1)::

    schema_version = 1

    [workspace]
    package = "systemd"          # source package name
    releases = ["j", "n"]        # release directories (or full codenames)
    lp_bug = 1234567             # Launchpad bug number
    source = "git"               # "git" (git-ubuntu) or "archive" (pull-lp-source)

    [releases]                   # written by `sru init`: directory -> codename
    j = "jammy"
    n = "noble"

    [launchpad]
    owner = "some-team"          # optional: person or team that owns the PPAs

    [ppas.noble]                 # written by `sru ppa create`
    updates = "ppa:some-team/sru-1234567-systemd-noble-updates"
    proposed = "ppa:some-team/sru-1234567-systemd-noble-proposed"

Only ``schema_version`` and ``[workspace]`` are required.  Credentials are
never stored here.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .errors import ConfigError, ValidationError
from .releases import ReleaseCatalog, check_unique_directories, split_release_tokens

CONFIG_FILENAME = ".sru.toml"
SCHEMA_VERSION = 1
SOURCE_METHODS = ("git", "archive")
BASELINES = ("updates", "proposed")

_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]+$")
_LP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]+$")
_PPA_ADDRESS_RE = re.compile(r"^ppa:([a-z0-9][a-z0-9+.-]+)/([a-z0-9][a-z0-9+.-]+)$")

_TABLE_KEYS = {
    "workspace": {"package", "releases", "lp_bug", "source"},
    "launchpad": {"owner"},
}
_TOP_LEVEL_KEYS = {"schema_version", "workspace", "releases", "launchpad", "ppas"}
SETTABLE_KEYS = (
    "workspace.package",
    "workspace.releases",
    "workspace.lp_bug",
    "workspace.source",
    "launchpad.owner",
)


def validate_package(value: Any) -> str:
    if not isinstance(value, str) or not _PACKAGE_RE.match(value):
        raise ValidationError(
            f"Invalid source package name {value!r}",
            hint="Source package names use lowercase letters, digits, '+', '-' and '.'.",
        )
    return value


def validate_lp_bug(value: Any) -> int:
    if isinstance(value, bool):
        raise ValidationError(f"Invalid Launchpad bug number {value!r}")
    if isinstance(value, str):
        text = value.strip().removeprefix("LP:").strip().removeprefix("#")
        if not text.isdigit():
            raise ValidationError(f"Invalid Launchpad bug number {value!r}")
        value = int(text)
    if not isinstance(value, int) or value <= 0:
        raise ValidationError(f"Invalid Launchpad bug number {value!r}")
    return value


def validate_source(value: Any) -> str:
    if value not in SOURCE_METHODS:
        raise ValidationError(
            f"Invalid source method {value!r}", hint=f"Use one of: {', '.join(SOURCE_METHODS)}"
        )
    return value


def validate_owner(value: Any) -> str:
    if not isinstance(value, str) or not _LP_NAME_RE.match(value):
        raise ValidationError(f"Invalid Launchpad person or team name {value!r}")
    return value


def parse_ppa_address(value: str) -> tuple[str, str]:
    m = _PPA_ADDRESS_RE.match(value)
    if not m:
        raise ValidationError(f"Invalid PPA address {value!r}", hint="Expected ppa:OWNER/NAME")
    return m.group(1), m.group(2)


@dataclass(frozen=True)
class Config:
    package: str | None = None
    releases: tuple[str, ...] = ()
    lp_bug: int | None = None
    source: str = "git"
    release_map: dict[str, str] = field(default_factory=dict)
    owner: str | None = None
    ppas: dict[str, dict[str, str]] = field(default_factory=dict)

    def to_toml(self) -> str:
        lines = [f"schema_version = {SCHEMA_VERSION}", "", "[workspace]"]
        if self.package is not None:
            lines.append(f"package = {_toml_str(self.package)}")
        lines.append("releases = [" + ", ".join(_toml_str(r) for r in self.releases) + "]")
        if self.lp_bug is not None:
            lines.append(f"lp_bug = {self.lp_bug}")
        lines.append(f"source = {_toml_str(self.source)}")
        if self.release_map:
            lines += ["", "[releases]"]
            lines += [f"{k} = {_toml_str(v)}" for k, v in sorted(self.release_map.items())]
        if self.owner is not None:
            lines += ["", "[launchpad]", f"owner = {_toml_str(self.owner)}"]
        for codename in sorted(self.ppas):
            lines += ["", f"[ppas.{codename}]"]
            for baseline in BASELINES:
                if baseline in self.ppas[codename]:
                    lines.append(f"{baseline} = {_toml_str(self.ppas[codename][baseline])}")
        return "\n".join(lines) + "\n"


def _toml_str(value: str) -> str:
    # JSON string escapes are a subset of TOML basic-string escapes.
    return json.dumps(value, ensure_ascii=True)


def _table(data: dict, name: str, path: Path) -> dict:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: '{name}' must be a table")
    allowed = _TABLE_KEYS.get(name)
    if allowed is not None:
        unknown = set(value) - allowed
        if unknown:
            raise ConfigError(
                f"{path}: unknown key(s) in [{name}]: {', '.join(sorted(unknown))}",
                hint=f"Supported keys: {', '.join(sorted(allowed))}",
            )
    return value


def parse_config(data: dict[str, Any], path: Path) -> Config:
    version = data.get("schema_version")
    if version is None:
        raise ConfigError(f"{path}: missing schema_version")
    if version != SCHEMA_VERSION:
        raise ConfigError(
            f"{path}: unsupported schema_version {version!r}; this sru supports "
            f"schema_version {SCHEMA_VERSION}",
            hint="Upgrade sru-workbench, or recreate the workspace.",
        )
    unknown = set(data) - _TOP_LEVEL_KEYS
    if unknown:
        raise ConfigError(f"{path}: unknown top-level key(s): {', '.join(sorted(unknown))}")

    ws = _table(data, "workspace", path)
    lp = _table(data, "launchpad", path)
    release_map = _table(data, "releases", path)
    ppas = _table(data, "ppas", path)

    try:
        package = validate_package(ws["package"]) if "package" in ws else None
        lp_bug = validate_lp_bug(ws["lp_bug"]) if "lp_bug" in ws else None
        source = validate_source(ws.get("source", "git"))
        owner = validate_owner(lp["owner"]) if "owner" in lp else None
    except ValidationError as e:
        raise ConfigError(f"{path}: {e.message}", hint=e.hint) from None

    releases = ws.get("releases", [])
    if not isinstance(releases, list) or not all(
        isinstance(r, str) and r.strip() for r in releases
    ):
        raise ConfigError(f"{path}: workspace.releases must be a list of release names")

    for key, codename in release_map.items():
        if not isinstance(codename, str) or not codename or codename[0] != key:
            raise ConfigError(
                f"{path}: [releases] entry {key} = {codename!r} is invalid",
                hint="Each key is the release directory: the first letter of its codename.",
            )

    parsed_ppas: dict[str, dict[str, str]] = {}
    for codename, entry in ppas.items():
        if not isinstance(entry, dict) or set(entry) - set(BASELINES):
            raise ConfigError(f"{path}: [ppas.{codename}] may only contain updates/proposed")
        for address in entry.values():
            try:
                parse_ppa_address(address)
            except (ValidationError, TypeError):
                raise ConfigError(
                    f"{path}: [ppas.{codename}] has invalid address {address!r}"
                ) from None
        parsed_ppas[codename] = dict(entry)

    return Config(
        package=package,
        releases=tuple(r.strip() for r in releases),
        lp_bug=lp_bug,
        source=source,
        release_map=dict(release_map),
        owner=owner,
        ppas=parsed_ppas,
    )


def load_config(path: Path) -> Config:
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: invalid TOML: {e}") from None
    except OSError as e:
        raise ConfigError(f"Cannot read {path}: {e.strerror}") from None
    return parse_config(data, path)


def find_config(start: Path) -> Path | None:
    """Return the nearest ``.sru.toml`` in ``start`` or its parents."""
    start = start.resolve()
    for directory in (start, *start.parents):
        candidate = directory / CONFIG_FILENAME
        if candidate.is_file():
            return candidate
    return None


def write_config(path: Path, config: Config) -> None:
    """Write the configuration atomically (temporary file + rename)."""
    text = config.to_toml()
    parse_config(tomllib.loads(text), path)  # never write something we can't read back
    fd, tmp = tempfile.mkstemp(prefix=".sru.toml.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def set_value(config: Config, key: str, raw: str, catalog: ReleaseCatalog) -> Config:
    """Return a copy of ``config`` with ``key`` set to the validated ``raw`` value."""
    if key == "workspace.package":
        return replace(config, package=validate_package(raw))
    if key == "workspace.lp_bug":
        return replace(config, lp_bug=validate_lp_bug(raw))
    if key == "workspace.source":
        return replace(config, source=validate_source(raw))
    if key == "launchpad.owner":
        return replace(config, owner=validate_owner(raw) if raw else None)
    if key == "workspace.releases":
        resolved = []
        for token in split_release_tokens(raw):
            known = config.release_map.get(token)
            resolved.append((known and catalog.get(known)) or catalog.resolve(known or token))
        if not resolved:
            raise ValidationError("workspace.releases cannot be empty")
        check_unique_directories(resolved)
        release_map = dict(config.release_map)
        release_map.update({r.initial: r.codename for r in resolved})
        return replace(config, releases=tuple(r.initial for r in resolved), release_map=release_map)
    raise ValidationError(
        f"Unknown or read-only configuration key '{key}'",
        hint=f"Settable keys: {', '.join(SETTABLE_KEYS)}",
    )
