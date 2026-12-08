"""Naming and identity of the per-release testing PPAs.

Each release gets two PPAs:

* ``updates`` - builds against the regular archive (Launchpad's default
  dependency: release, security and updates pockets).
* ``proposed`` - additionally resolves build dependencies from ``-proposed``.

Both receive uploads whose Distribution is the plain series (e.g. ``noble``);
the ``-proposed`` part is a build-dependency setting on the PPA, not the
series or pocket an upload targets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import BASELINES
from .errors import ValidationError

# Launchpad's valid_name rule, which PPA names must satisfy.
_LP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]+$")

BASELINE_DESCRIPTIONS = {
    "updates": "regular archive (release, security, updates) for build dependencies",
    "proposed": "regular archive plus -proposed for build dependencies",
}


def ppa_name(lp_bug: int, package: str, codename: str, baseline: str) -> str:
    if baseline not in BASELINES:
        raise ValueError(baseline)
    name = f"sru-{lp_bug}-{package}-{codename}-{baseline}"
    if not _LP_NAME_RE.match(name):
        raise ValidationError(f"'{name}' is not a valid Launchpad PPA name")
    return name


@dataclass(frozen=True)
class PpaTarget:
    owner: str
    name: str
    codename: str
    baseline: str

    @property
    def address(self) -> str:
        return f"ppa:{self.owner}/{self.name}"

    @property
    def web_url(self) -> str:
        return f"https://launchpad.net/~{self.owner}/+archive/ubuntu/{self.name}"

    @property
    def description(self) -> str:
        return (
            f"SRU testing PPA for {self.codename}: {BASELINE_DESCRIPTIONS[self.baseline]}. "
            "Created by sru-workbench."
        )


def build_targets(
    owner: str, lp_bug: int, package: str, codename: str, baselines: tuple[str, ...] = BASELINES
) -> list[PpaTarget]:
    return [
        PpaTarget(owner, ppa_name(lp_bug, package, codename, b), codename, b) for b in baselines
    ]


def select_baselines(choice: str) -> tuple[str, ...]:
    if choice == "both":
        return BASELINES
    if choice in BASELINES:
        return (choice,)
    raise ValidationError(f"Unknown baseline '{choice}'", hint="Use updates, proposed or both.")
