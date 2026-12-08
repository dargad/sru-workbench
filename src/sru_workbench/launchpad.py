"""Read-mostly Launchpad access through launchpadlib.

PPA creation and configuration go through ppa-dev-tools (see ppadevtools.py).
This module covers what ppa-dev-tools does not expose:

* the architectures a series can build in PPAs,
* the current state of a PPA (processors, main-archive dependency),
* the authenticated user's name, for default PPA ownership,
* removing a conflicting main-archive dependency, since ppa-dev-tools can
  only add one and Launchpad refuses to add a second.

Reads use anonymous access.  Authentication is requested only for the last
two items, via launchpadlib's standard ``login_with`` flow (credentials are
kept in the system keyring or launchpadlib's own store, never by sru).

One authorization serves both sru and ppa-dev-tools: ``LP_CREDENTIALS`` (the
variable ppa-dev-tools also reads) is used when set, otherwise the keyring
login is used, and ``credentials_text`` hands the result to ``ppa`` so the
user is not asked to authorize twice.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol

from .errors import ExternalError, ValidationError

APP_NAME = "sru-workbench"
CREDENTIALS_ENV = "LP_CREDENTIALS"
MAIN_ARCHIVE_COMPONENT = "multiverse"  # all components, as the Launchpad web UI uses


@dataclass(frozen=True)
class Architecture:
    name: str
    restricted: bool = False


@dataclass(frozen=True)
class MainArchiveDependency:
    pocket: str  # Launchpad spelling: "Release", "Updates", "Proposed", ...
    component: str | None


@dataclass(frozen=True)
class PpaState:
    owner: str
    name: str
    processors: frozenset[str]
    enabled_restricted: frozenset[str] = field(default_factory=frozenset)
    main_dependency: MainArchiveDependency | None = None

    @property
    def effective_pocket(self) -> str:
        return self.main_dependency.pocket if self.main_dependency else "Updates"


class LaunchpadClient(Protocol):
    def current_user(self) -> str: ...

    def credentials_text(self) -> str: ...

    def person_exists(self, name: str) -> bool: ...

    def ppa_architectures(self, codename: str) -> list[Architecture]: ...

    def get_ppa(self, owner: str, name: str) -> PpaState | None: ...

    def remove_main_archive_dependency(self, owner: str, name: str) -> None: ...


class LaunchpadlibClient:
    """LaunchpadClient backed by the production Launchpad web service."""

    def __init__(self, service_root: str | None = None):
        self.service_root = service_root or os.environ.get("SRU_LP_SERVICE_ROOT", "production")
        self._anon = None
        self._auth = None

    def _anonymous(self):
        if self._anon is None:
            from launchpadlib.launchpad import Launchpad

            try:
                self._anon = Launchpad.login_anonymously(
                    APP_NAME, self.service_root, version="devel"
                )
            except Exception as e:  # network or service errors
                raise ExternalError(f"Cannot reach Launchpad: {e}") from e
        return self._anon

    def _authenticated(self):
        if self._auth is None:
            from launchpadlib.credentials import Credentials
            from launchpadlib.launchpad import Launchpad

            shared = os.environ.get(CREDENTIALS_ENV)
            try:
                if shared:
                    self._auth = Launchpad(
                        Credentials.from_string(shared),
                        None,
                        None,
                        service_root=self.service_root,
                        version="devel",
                    )
                else:
                    # Same access level as ppa-dev-tools, which needs to modify PPAs.
                    self._auth = Launchpad.login_with(
                        APP_NAME,
                        self.service_root,
                        version="devel",
                        allow_access_levels=["WRITE_PRIVATE"],
                    )
            except Exception as e:
                raise ExternalError(f"Launchpad authentication failed: {e}") from e
        return self._auth

    def credentials_text(self) -> str:
        return self._authenticated().credentials.serialize().decode()

    def current_user(self) -> str:
        return self._authenticated().me.name

    def person_exists(self, name: str) -> bool:
        try:
            self._anonymous().people[name]
        except KeyError:
            return False
        return True

    def ppa_architectures(self, codename: str) -> list[Architecture]:
        """Architectures enabled for the series and buildable on PPA (virtualized) builders."""
        lp = self._anonymous()
        series = lp.distributions["ubuntu"].getSeries(name_or_version=codename)
        archs = []
        for das in series.architectures:
            if not (das.enabled and das.supports_virtualized):
                continue
            proc = das.processor
            if proc is not None and proc.supports_virtualized:
                archs.append(Architecture(proc.name, bool(proc.restricted)))
        return sorted(archs, key=lambda a: a.name)

    def _archive(self, lp, owner: str, name: str):
        from lazr.restfulclient.errors import NotFound

        try:
            person = lp.people[owner]
        except KeyError:
            raise ValidationError(f"Launchpad person or team '{owner}' does not exist") from None
        try:
            return person.getPPAByName(name=name)
        except NotFound:
            return None

    def get_ppa(self, owner: str, name: str) -> PpaState | None:
        lp = self._anonymous()
        archive = self._archive(lp, owner, name)
        if archive is None:
            return None
        main_link = lp.distributions["ubuntu"].main_archive.self_link
        main_dep = None
        for dep in archive.dependencies:
            if dep.dependency_link == main_link:
                main_dep = MainArchiveDependency(dep.pocket, dep.component_name)
        return PpaState(
            owner=owner,
            name=name,
            processors=frozenset(p.name for p in archive.processors),
            enabled_restricted=frozenset(p.name for p in archive.enabled_restricted_processors),
            main_dependency=main_dep,
        )

    def remove_main_archive_dependency(self, owner: str, name: str) -> None:
        lp = self._authenticated()
        archive = self._archive(lp, owner, name)
        if archive is None:
            raise ExternalError(f"PPA ppa:{owner}/{name} not found")
        archive.removeArchiveDependency(dependency=lp.distributions["ubuntu"].main_archive)
