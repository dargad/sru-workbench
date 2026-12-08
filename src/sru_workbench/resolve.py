"""Resolving effective settings: CLI argument first, then workspace configuration.

CLI values apply to the current invocation only; nothing here writes the
configuration.  Each resolved value remembers where it came from so commands
can show it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar

from .config import parse_ppa_address, validate_lp_bug, validate_owner, validate_package
from .errors import ConfigError, ValidationError
from .releases import ReleaseCatalog, check_unique_directories, split_release_tokens
from .workspace import Workspace, WorkspaceRelease

T = TypeVar("T")


@dataclass(frozen=True)
class Resolved(Generic[T]):
    value: T
    origin: str  # e.g. "--lp", "workspace", "Launchpad login"

    @property
    def from_cli(self) -> bool:
        return self.origin.startswith("--")


def resolve_package(cli: str | None, ws: Workspace | None) -> Resolved[str]:
    if cli is not None:
        return Resolved(validate_package(cli), "--package")
    if ws and ws.config.package:
        return Resolved(ws.config.package, "workspace")
    raise ConfigError(
        "No source package configured",
        hint="Pass --package or run 'sru config set workspace.package NAME'.",
    )


def resolve_lp_bug(cli: int | str | None, ws: Workspace | None) -> Resolved[int]:
    if cli is not None:
        return Resolved(validate_lp_bug(cli), "--lp")
    if ws and ws.config.lp_bug:
        return Resolved(ws.config.lp_bug, "workspace")
    raise ConfigError(
        "No Launchpad bug number configured",
        hint="Pass --lp or run 'sru config set workspace.lp_bug N'.",
    )


def recorded_owner(ws: Workspace | None) -> str | None:
    """The owner of PPAs recorded in the workspace, if they all agree."""
    if ws is None:
        return None
    owners = {
        parse_ppa_address(address)[0]
        for entry in ws.config.ppas.values()
        for address in entry.values()
    }
    if len(owners) > 1:
        raise ConfigError(
            f"Recorded PPAs in {ws.config_path} have different owners: {', '.join(sorted(owners))}",
            hint="Set launchpad.owner or pass --owner.",
        )
    return owners.pop() if owners else None


def resolve_owner(
    cli: str | None,
    ws: Workspace | None,
    infer: Callable[[], str] | None = None,
) -> Resolved[str]:
    """--owner, then launchpad.owner, then recorded PPAs, then the Launchpad login."""
    if cli is not None:
        return Resolved(validate_owner(cli), "--owner")
    if ws and ws.config.owner:
        return Resolved(ws.config.owner, "workspace")
    owner = recorded_owner(ws)
    if owner:
        return Resolved(owner, "recorded PPAs")
    if infer is not None:
        return Resolved(validate_owner(infer()), "Launchpad login")
    raise ConfigError(
        "Cannot determine the Launchpad owner of the PPAs",
        hint="Pass --owner or run 'sru config set launchpad.owner NAME'.",
    )


@dataclass(frozen=True)
class SelectedRelease:
    release: WorkspaceRelease
    in_workspace: bool


def resolve_releases(
    cli_tokens: Sequence[str], ws: Workspace | None, catalog: ReleaseCatalog
) -> list[SelectedRelease]:
    """Explicit --release values, otherwise every configured release.

    Tokens are looked up in the workspace first, so they mean the same
    release as in ``.sru.toml``; others are resolved against release metadata.
    """
    tokens = split_release_tokens(list(cli_tokens))
    if not tokens:
        if ws is None or not ws.releases:
            raise ConfigError("No releases configured", hint="Pass --release.")
        return [SelectedRelease(r, True) for r in ws.releases]
    selected: list[SelectedRelease] = []
    for token in tokens:
        known = ws.find_release(token) if ws else None
        if known:
            selected.append(SelectedRelease(known, True))
        else:
            selected.append(
                SelectedRelease(WorkspaceRelease(catalog.resolve(token).codename), False)
            )
    codenames = [s.release.codename for s in selected]
    dupes = {c for c in codenames if codenames.count(c) > 1}
    if dupes:
        raise ValidationError(f"Release(s) given more than once: {', '.join(sorted(dupes))}")
    check_unique_directories([catalog.get(c) for c in codenames if catalog.get(c)])
    return selected
