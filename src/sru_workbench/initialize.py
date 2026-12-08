"""``sru init``: plan and create a workspace, then fetch sources."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .config import (
    CONFIG_FILENAME,
    Config,
    find_config,
    load_config,
    validate_lp_bug,
    validate_package,
    validate_source,
    write_config,
)
from .errors import ConfigError, ValidationError
from .releases import ReleaseCatalog
from .sources import FetchResult, SourceFetcher
from .workspace import WorkspaceRelease, resolve_config_releases


@dataclass(frozen=True)
class InitRequest:
    package: str | None
    release_tokens: tuple[str, ...]
    lp_bug: int | str | None
    source: str | None


@dataclass(frozen=True)
class InitPlan:
    root: Path
    config: Config
    releases: tuple[WorkspaceRelease, ...]
    added: tuple[WorkspaceRelease, ...]
    existing: bool


def _merge(name: str, requested, current, hint: str):
    if requested is not None and current is not None and requested != current:
        raise ValidationError(
            f"This workspace is configured with {name} {current!r}; --{name} gave {requested!r}",
            hint=hint,
        )
    return requested if requested is not None else current


def plan_init(cwd: Path, request: InitRequest, catalog: ReleaseCatalog) -> InitPlan:
    """Validate the request and work out the workspace configuration.

    Rerunning ``sru init`` in an existing workspace resumes it: settings must
    agree with the stored configuration, and new releases are added.
    """
    root = cwd.resolve()
    config_path = root / CONFIG_FILENAME
    enclosing = find_config(root)
    if enclosing is not None and enclosing.parent != root:
        raise ConfigError(
            f"{root} is inside the workspace at {enclosing.parent}",
            hint="Run 'sru init' in a directory outside existing workspaces.",
        )

    existing = load_config(config_path) if config_path.exists() else None
    base = existing or Config()

    package = _merge(
        "package",
        validate_package(request.package) if request.package else None,
        base.package,
        "Use a separate directory for each package.",
    )
    lp_bug = _merge(
        "lp",
        validate_lp_bug(request.lp_bug) if request.lp_bug is not None else None,
        base.lp_bug,
        "Use 'sru config set workspace.lp_bug N' to change it.",
    )
    source = (
        _merge(
            "source",
            validate_source(request.source) if request.source else None,
            existing.source if existing else None,
            "Mixing source layouts in one workspace is not supported.",
        )
        or "git"
    )
    if package is None:
        raise ConfigError("No package given", hint="Pass --package NAME.")
    if lp_bug is None:
        raise ConfigError("No Launchpad bug number given", hint="Pass --lp NUMBER.")

    releases = list(resolve_config_releases(existing, catalog, config_path)) if existing else []
    added: list[WorkspaceRelease] = []
    for token in request.release_tokens:
        known = next((r for r in releases if token.lower() in (r.codename, r.directory)), None)
        release = known or WorkspaceRelease(catalog.resolve(token).codename)
        clash = next((r for r in releases if r.directory == release.directory), None)
        if clash is not None and clash != release:
            raise ValidationError(
                f"Release '{release.codename}' would use directory '{release.directory}/', "
                f"which belongs to '{clash.codename}'",
                hint="Use separate workspaces for releases that share an initial.",
            )
        if release in added:
            raise ValidationError(f"Release '{release.codename}' was given more than once")
        if known is None:
            releases.append(release)
            added.append(release)
    if not releases:
        raise ConfigError("No releases given", hint="Pass --releases, e.g. --releases noble,jammy.")

    for r in releases:
        path = root / r.directory
        if path.exists() and not path.is_dir():
            raise ValidationError(f"{path} exists and is not a directory")

    config = replace(
        base,
        package=package,
        lp_bug=lp_bug,
        source=source,
        releases=tuple(r.directory for r in releases),
        release_map={r.directory: r.codename for r in releases},
    )
    return InitPlan(root, config, tuple(releases), tuple(added), existing is not None)


def run_init(plan: InitPlan, fetcher: SourceFetcher, dry_run: bool) -> list[FetchResult]:
    if not dry_run:
        write_config(plan.root / CONFIG_FILENAME, plan.config)
    results = []
    for release in plan.releases:
        release_dir = plan.root / release.directory
        if not dry_run:
            release_dir.mkdir(exist_ok=True)
        results.append(fetcher.fetch(plan.config.package, release, release_dir, dry_run))
    return results
