"""Adapter for the ppa-dev-tools ``ppa`` command (verified against 0.8.1).

Commands used::

    ppa create NAME --owner OWNER --arches A,B --description TEXT [--pocket proposed]
    ppa set ppa:OWNER/NAME --arches A,B
    ppa set ppa:OWNER/NAME --pocket proposed

Notes from the ppa-dev-tools source:

* ``create`` exits 73 (EX_CANTCREAT) when the PPA already exists.
* ``--pocket`` always calls Launchpad's addArchiveDependency, which fails if a
  main-archive dependency is already registered, so callers must remove a
  conflicting one first.
* ``--all-arches`` uses a hard-coded list, so explicit ``--arches`` computed
  from Launchpad is passed instead.
* ppa-dev-tools reads ``LP_CREDENTIALS`` or ``-A FILE`` (otherwise it opens its
  own login).  sru passes the credentials it already holds through
  ``LP_CREDENTIALS``, so one authorization serves both tools.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .launchpad import CREDENTIALS_ENV
from .ppa_targets import PpaTarget
from .runner import CommandResult, Runner

EX_CANTCREAT = 73


class PpaDevTools:
    def __init__(self, runner: Runner, credentials: Callable[[], str] | None = None):
        self.runner = runner
        self.credentials = credentials

    @staticmethod
    def create_command(
        target: PpaTarget, architectures: Sequence[str], pocket: str | None
    ) -> list[str]:
        cmd = [
            "ppa",
            "create",
            target.name,
            "--owner",
            target.owner,
            "--arches",
            ",".join(architectures),
            "--description",
            target.description,
        ]
        if pocket:
            cmd += ["--pocket", pocket]
        return cmd

    @staticmethod
    def set_architectures_command(target: PpaTarget, architectures: Sequence[str]) -> list[str]:
        return ["ppa", "set", target.address, "--arches", ",".join(architectures)]

    @staticmethod
    def set_pocket_command(target: PpaTarget, pocket: str) -> list[str]:
        return ["ppa", "set", target.address, "--pocket", pocket]

    @staticmethod
    def destroy_command(target: PpaTarget) -> list[str]:
        return ["ppa", "destroy", target.address]

    def run(self, cmd: Sequence[str]) -> CommandResult:
        # Passed by environment so the secret never appears on a command line.
        env = {CREDENTIALS_ENV: self.credentials()} if self.credentials else None
        return self.runner.run(cmd, env=env)
