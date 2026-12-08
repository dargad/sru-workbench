"""Ubuntu release metadata and release-token resolution.

Release data comes from distro-info-data (``/usr/share/distro-info/ubuntu.csv``),
the same source used by ``ubuntu-distro-info``.  ``SRU_DISTRO_INFO_CSV`` points
at an alternative file.

A release token is either a full codename (``noble``) or a single-letter alias
(``n``).  Aliases are matched only against releases that can currently receive
SRUs (released and still in standard support), so an alias such as ``j`` means
``jammy`` rather than the long-EOL ``jaunty``.
"""

from __future__ import annotations

import csv
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path

from .errors import DependencyError, ValidationError

DEFAULT_DISTRO_INFO_CSV = Path("/usr/share/distro-info/ubuntu.csv")


class Support(Enum):
    DEVEL = "development"
    SUPPORTED = "supported"
    ESM = "ESM only"
    EOL = "end of life"


@dataclass(frozen=True)
class UbuntuRelease:
    version: str
    codename: str
    fullname: str
    release: date | None
    eol: date | None
    eol_server: date | None = None
    eol_esm: date | None = None

    @property
    def initial(self) -> str:
        return self.codename[0]

    def support(self, today: date) -> Support:
        if self.release is None or self.release > today:
            return Support.DEVEL
        ends = [d for d in (self.eol, self.eol_server) if d is not None]
        if not ends or max(ends) >= today:
            return Support.SUPPORTED
        if self.eol_esm is not None and self.eol_esm >= today:
            return Support.ESM
        return Support.EOL

    def describe(self, today: date) -> str:
        return f"{self.codename} ({self.version}, {self.support(today).value})"


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def parse_distro_info_csv(lines: Iterable[str]) -> list[UbuntuRelease]:
    releases = []
    for row in csv.DictReader(lines):
        releases.append(
            UbuntuRelease(
                version=row["version"],
                codename=row["series"].strip().lower(),
                fullname=row["codename"],
                release=_date(row.get("release")),
                eol=_date(row.get("eol")),
                eol_server=_date(row.get("eol-server")),
                eol_esm=_date(row.get("eol-esm")),
            )
        )
    return releases


class ReleaseCatalog:
    """All known Ubuntu releases, evaluated against a fixed date."""

    def __init__(self, releases: Iterable[UbuntuRelease], today: date | None = None):
        self.today = today or date.today()
        self._by_codename = {r.codename: r for r in releases}

    @classmethod
    def load(cls, path: Path | None = None, today: date | None = None) -> ReleaseCatalog:
        path = path or Path(os.environ.get("SRU_DISTRO_INFO_CSV", DEFAULT_DISTRO_INFO_CSV))
        try:
            with open(path, encoding="utf-8") as f:
                releases = parse_distro_info_csv(f)
        except FileNotFoundError:
            raise DependencyError(
                f"Ubuntu release metadata not found at {path}",
                hint="Install it with: sudo apt install distro-info-data",
            ) from None
        return cls(releases, today)

    def get(self, codename: str) -> UbuntuRelease | None:
        return self._by_codename.get(codename.lower())

    def sru_targets(self) -> list[UbuntuRelease]:
        return [r for r in self._by_codename.values() if self.is_sru_target(r)]

    def is_sru_target(self, release: UbuntuRelease) -> bool:
        return release.support(self.today) is Support.SUPPORTED

    def _targets_hint(self) -> str:
        names = ", ".join(f"{r.codename} ({r.initial})" for r in self.sru_targets())
        return f"Releases currently accepting SRUs: {names or 'none'}"

    def resolve(self, token: str) -> UbuntuRelease:
        """Resolve a codename or single-letter alias to an SRU-eligible release."""
        key = token.strip().lower()
        if not key:
            raise ValidationError("Empty release name")
        exact = self.get(key)
        if exact is not None:
            self._require_target(exact)
            return exact
        if len(key) != 1:
            raise ValidationError(
                f"Unknown Ubuntu release '{token}'",
                hint=f"{self._targets_hint()}. If this is a newly added release, "
                "update distro-info-data.",
            )
        matches = [r for r in self.sru_targets() if r.initial == key]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(r.codename for r in matches)
            raise ValidationError(
                f"Release alias '{token}' is ambiguous: {names}",
                hint="Use the full codename instead.",
            )
        stale = [r for r in self._by_codename.values() if r.initial == key]
        if stale:
            latest = max(stale, key=lambda r: r.release or date.min)
            raise ValidationError(
                f"Release alias '{token}' matches no release accepting SRUs "
                f"(most recent '{key}' release: {latest.describe(self.today)})",
                hint=self._targets_hint(),
            )
        raise ValidationError(f"Unknown release alias '{token}'", hint=self._targets_hint())

    def _require_target(self, release: UbuntuRelease) -> None:
        support = release.support(self.today)
        if support is Support.SUPPORTED:
            return
        reason = {
            Support.DEVEL: "is the development release; SRUs target stable releases",
            Support.ESM: "is past standard support (ESM only); SRUs no longer apply",
            Support.EOL: "has reached end of life",
        }[support]
        raise ValidationError(f"Release '{release.codename}' {reason}", hint=self._targets_hint())


def split_release_tokens(values: str | Sequence[str]) -> list[str]:
    """Split ``"j,n"`` or ``["j", "n,k"]`` into individual tokens."""
    if isinstance(values, str):
        values = [values]
    return [t.strip() for v in values for t in v.split(",") if t.strip()]


def check_unique_directories(releases: Sequence[UbuntuRelease]) -> None:
    """Reject duplicate releases and releases that would share a directory."""
    seen: dict[str, UbuntuRelease] = {}
    for r in releases:
        other = seen.get(r.initial)
        if other is None:
            seen[r.initial] = r
        elif other.codename == r.codename:
            raise ValidationError(f"Release '{r.codename}' was given more than once")
        else:
            raise ValidationError(
                f"Releases '{other.codename}' and '{r.codename}' would both use "
                f"directory '{r.initial}/'",
                hint="Use separate workspaces for releases that share an initial.",
            )


def resolve_release_tokens(tokens: Sequence[str], catalog: ReleaseCatalog) -> list[UbuntuRelease]:
    if not tokens:
        raise ValidationError("No releases given")
    releases = [catalog.resolve(t) for t in tokens]
    check_unique_directories(releases)
    return releases
