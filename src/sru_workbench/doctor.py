"""``sru doctor``: check that the host can run every sru workflow.

sru drives tools installed on the host, so most "sru is broken" reports are a
missing tool, an old ppa-dev-tools, a ``PATH`` without ``/snap/bin`` or no way
to store Launchpad credentials.  These checks find that before a real run.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum

from .errors import SruError
from .launchpad import CREDENTIALS_ENV
from .releases import ReleaseCatalog
from .runner import TOOLS, Runner, Tool

MIN_PYTHON = (3, 11)
SNAP_BIN = "/snap/bin"
_VERSION_RE = re.compile(r"\d+(?:\.\d+)+")


class Status(Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "FAIL"


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str
    hint: str | None = None


def parse_version(text: str) -> tuple[int, ...] | None:
    m = _VERSION_RE.search(text)
    return tuple(int(p) for p in m.group().split(".")) if m else None


def keyring_problem() -> str | None:
    """Why launchpadlib cannot store credentials, or None if it can."""
    try:
        import keyring
        from keyring.backends import fail
    except ImportError as e:
        return f"keyring is not installed ({e})"
    backend = keyring.get_keyring()
    if isinstance(backend, fail.Keyring) or backend.priority <= 0:
        return "no usable keyring backend (no desktop session or Secret Service)"
    return None


def _check_tool(runner: Runner, tool: Tool) -> Check:
    path = runner.which(tool.executable)
    if path is None:
        return Check(
            tool.executable,
            Status.FAIL if tool.required else Status.WARN,
            "not found on PATH",
            tool.hint,
        )
    if tool.version_args is None:
        return Check(tool.executable, Status.OK, path)
    res = runner.run([tool.executable, *tool.version_args], capture=True, echo=False)
    version = parse_version(res.stdout + res.stderr) if res.ok else None
    if version is None:
        return Check(tool.executable, Status.WARN, f"{path}; version could not be determined")
    text = ".".join(map(str, version))
    if tool.minimum and version < tool.minimum:
        wanted = ".".join(map(str, tool.minimum))
        return Check(
            tool.executable,
            Status.WARN,
            f"{text} at {path}; sru was verified with {wanted} or newer",
            tool.hint.replace("Install", "Update", 1),
        )
    return Check(tool.executable, Status.OK, f"{text} at {path}")


def run_checks(
    runner: Runner,
    catalog_factory: Callable[[], ReleaseCatalog],
    environ: Mapping[str, str] | None = None,
    keyring_check: Callable[[], str | None] = keyring_problem,
) -> list[Check]:
    environ = os.environ if environ is None else environ
    checks = []

    if sys.version_info >= MIN_PYTHON:
        checks.append(Check("python", Status.OK, sys.version.split()[0]))
    else:
        want = ".".join(map(str, MIN_PYTHON))
        checks.append(Check("python", Status.FAIL, f"Python {want} or newer is required"))

    checks += [_check_tool(runner, tool) for tool in TOOLS.values()]

    if SNAP_BIN not in environ.get("PATH", "").split(os.pathsep):
        checks.append(
            Check(
                "PATH",
                Status.WARN,
                f"{SNAP_BIN} is not on PATH",
                "git-ubuntu and ppa-dev-tools are snaps; add /snap/bin to PATH.",
            )
        )

    if runner.which("git"):
        res = runner.run(["git", "config", "--get", "gitubuntu.lpuser"], capture=True, echo=False)
        if res.ok and res.stdout.strip():
            checks.append(Check("gitubuntu.lpuser", Status.OK, res.stdout.strip()))
        else:
            checks.append(
                Check(
                    "gitubuntu.lpuser",
                    Status.FAIL,
                    "not set (needed by 'sru init --source git')",
                    "Run: git config --global gitubuntu.lpuser <launchpad-username>",
                )
            )

    try:
        catalog_factory()
        checks.append(Check("distro-info", Status.OK, "release data loaded"))
    except SruError as e:
        checks.append(Check("distro-info", Status.FAIL, e.message, e.hint))

    if environ.get(CREDENTIALS_ENV):
        checks.append(Check("launchpad login", Status.OK, f"using {CREDENTIALS_ENV}"))
    elif (problem := keyring_check()) is None:
        checks.append(Check("launchpad login", Status.OK, "credentials can be stored in keyring"))
    else:
        checks.append(
            Check(
                "launchpad login",
                Status.WARN,
                problem,
                f"On a desktop session run 'ppa credentials' (writes credentials.oauth), "
                f"then 'chmod 600' it and export {CREDENTIALS_ENV}=\"$(cat credentials.oauth)\"; "
                "sru and ppa will both use it.",
            )
        )
    return checks
