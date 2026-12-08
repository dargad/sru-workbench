"""Running external commands and checking that they are installed.

Commands are always passed as argument lists; nothing goes through a shell.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import click

from .errors import DependencyError


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True)
class Tool:
    executable: str
    hint: str
    required: bool = True  # False: only one of several workflows needs it
    version_args: tuple[str, ...] | None = None  # None: the tool has no reliable version flag
    minimum: tuple[int, ...] | None = None  # oldest version sru was verified against


TOOLS: dict[str, Tool] = {
    "git": Tool("git", "Install git: sudo apt install git", version_args=("--version",)),
    "git-ubuntu": Tool("git-ubuntu", "Install git-ubuntu: sudo snap install --classic git-ubuntu"),
    "pull-lp-source": Tool(
        "pull-lp-source",
        "Install ubuntu-dev-tools: sudo apt install ubuntu-dev-tools",
        required=False,
    ),
    "ppa": Tool(
        "ppa",
        "Install ppa-dev-tools: sudo snap install ppa-dev-tools",
        version_args=("--version",),
        minimum=(0, 8, 1),
    ),
    "dput": Tool("dput", "Install dput-ng: sudo apt install dput-ng"),
}


def format_command(args: Sequence[str], cwd: Path | None = None) -> str:
    line = shlex.join(args)
    return f"(cd {shlex.quote(str(cwd))} && {line})" if cwd else line


class Runner:
    """Thin wrapper around subprocess so that tests can substitute a fake."""

    def which(self, executable: str) -> str | None:
        return shutil.which(executable)

    def run(
        self,
        args: Sequence[str],
        cwd: Path | None = None,
        capture: bool = False,
        echo: bool = True,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        """Run a command, streaming its output unless `capture` is set.

        `env` adds to the inherited environment and is never echoed, so it can
        carry secrets. A missing executable is reported as returncode 127, like
        a shell would.
        """
        if echo:
            click.echo(f"$ {format_command(args, cwd)}", err=True)
        try:
            proc = subprocess.run(
                list(args),
                cwd=cwd,
                capture_output=capture,
                text=True,
                check=False,
                env={**os.environ, **env} if env else None,
            )
        except FileNotFoundError as e:
            return CommandResult(tuple(args), 127, "", str(e))
        return CommandResult(tuple(args), proc.returncode, proc.stdout or "", proc.stderr or "")


def require_tools(runner: Runner, names: Sequence[str]) -> None:
    """Fail with installation guidance if any named tool is missing."""
    missing = [TOOLS[n] for n in names if runner.which(TOOLS[n].executable) is None]
    if missing:
        names_list = ", ".join(t.executable for t in missing)
        hints = "\n".join(t.hint for t in missing)
        raise DependencyError(f"Required tool(s) not found on PATH: {names_list}", hint=hints)
