"""Workspace discovery and the release-directory layout.

A workspace is a directory containing ``.sru.toml``.  Each release gets a
directory named after the first letter of its codename::

    <root>/.sru.toml
    <root>/n/            # noble
    <root>/j/            # jammy
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import CONFIG_FILENAME, Config, find_config, load_config
from .errors import ConfigError, ValidationError
from .releases import ReleaseCatalog


@dataclass(frozen=True)
class WorkspaceRelease:
    codename: str

    @property
    def directory(self) -> str:
        return self.codename[0]

    def __str__(self) -> str:
        return f"{self.codename} ({self.directory}/)"


def resolve_config_releases(
    config: Config, catalog: ReleaseCatalog, path: Path
) -> list[WorkspaceRelease]:
    """Map ``workspace.releases`` entries to canonical codenames.

    Entries recorded in ``[releases]`` are trusted as written, so a workspace
    keeps meaning the same releases even if a later Ubuntu release makes a
    single-letter alias ambiguous.  Other entries are resolved like CLI input.
    """
    result: list[WorkspaceRelease] = []
    for token in config.releases:
        codename = config.release_map.get(token)
        if codename is None:
            if token in config.release_map.values():
                codename = token
            else:
                try:
                    codename = catalog.resolve(token).codename
                except ValidationError as e:
                    raise ConfigError(f"{path}: workspace.releases: {e.message}", e.hint) from None
        release = WorkspaceRelease(codename)
        clash = next((r for r in result if r.directory == release.directory), None)
        if clash is not None:
            raise ConfigError(
                f"{path}: releases '{clash.codename}' and '{codename}' both map to "
                f"directory '{release.directory}/'"
            )
        result.append(release)
    return result


@dataclass(frozen=True)
class Workspace:
    root: Path
    config: Config
    releases: tuple[WorkspaceRelease, ...]

    @property
    def config_path(self) -> Path:
        return self.root / CONFIG_FILENAME

    def release_dir(self, release: WorkspaceRelease) -> Path:
        return self.root / release.directory

    def find_release(self, token: str) -> WorkspaceRelease | None:
        key = token.strip().lower()
        return next((r for r in self.releases if key in (r.codename, r.directory)), None)

    @classmethod
    def load(cls, config_path: Path, catalog: ReleaseCatalog) -> Workspace:
        config = load_config(config_path)
        releases = resolve_config_releases(config, catalog, config_path)
        return cls(config_path.parent.resolve(), config, tuple(releases))

    @classmethod
    def discover(cls, start: Path, catalog: ReleaseCatalog) -> Workspace | None:
        path = find_config(start)
        return cls.load(path, catalog) if path else None

    @classmethod
    def require(cls, start: Path, catalog: ReleaseCatalog) -> Workspace:
        ws = cls.discover(start, catalog)
        if ws is None:
            raise ConfigError(
                f"No {CONFIG_FILENAME} found in {start.resolve()} or any parent directory",
                hint="Run 'sru init' to create a workspace.",
            )
        return ws
