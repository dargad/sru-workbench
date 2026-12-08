"""Shared fakes: no test touches Launchpad, git-ubuntu, ppa-dev-tools or dput."""

from __future__ import annotations

import hashlib
import io
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from sru_workbench.cli import Services, cli
from sru_workbench.config import Config, write_config
from sru_workbench.launchpad import Architecture, MainArchiveDependency, PpaState
from sru_workbench.releases import ReleaseCatalog, parse_distro_info_csv
from sru_workbench.runner import CommandResult, Runner

TODAY = date(2026, 10, 26)
FAKE_CREDENTIALS = (
    "[1]\nconsumer_key = sru-test\nconsumer_secret = \n"
    "access_token = secret-token\naccess_secret = secret-value\n"
)


def pytest_collection_modifyitems(config, items):
    if os.environ.get("SRU_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="live test: set SRU_LIVE=1 to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


DISTRO_INFO = """\
version,codename,series,created,release,eol,eol-server,eol-esm
9.04,Jaunty Jackalope,jaunty,2008-10-30,2009-04-23,2010-10-23
20.04 LTS,Focal Fossa,focal,2019-10-17,2020-04-23,2025-05-29,2025-05-29,2030-04-23
22.04 LTS,Jammy Jellyfish,jammy,2021-10-14,2022-04-21,2027-06-01,2027-06-01,2032-04-21
22.10,Kinetic Kudu,kinetic,2022-04-21,2022-10-20,2023-07-20
24.04 LTS,Noble Numbat,noble,2023-10-12,2024-04-25,2029-05-31,2029-05-31,2034-04-25
26.10,Stonking Stingray,stonking,2026-04-24,2026-10-15,2027-07-15
27.04,Tenacious T-Rex,tenacious,2026-10-16,2027-04-22,2028-01-20
"""


def make_catalog(extra: str = "") -> ReleaseCatalog:
    return ReleaseCatalog(parse_distro_info_csv(io.StringIO(DISTRO_INFO + extra)), TODAY)


@pytest.fixture
def catalog() -> ReleaseCatalog:
    return make_catalog()


Handler = Callable[[tuple[str, ...], Path | None], "CommandResult | int | None"]


class FakeRunner(Runner):
    """Records commands; handlers matched by argument prefix supply results."""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], Path | None]] = []
        self.envs: list[dict[str, str] | None] = []
        self.handlers: list[tuple[tuple[str, ...], Handler]] = []
        self.missing: set[str] = set()

    def on(self, prefix: tuple[str, ...], handler: Handler) -> None:
        self.handlers.insert(0, (prefix, handler))

    def which(self, executable: str) -> str | None:
        return None if executable in self.missing else f"/usr/bin/{executable}"

    def run(self, args, cwd=None, capture=False, echo=True, env=None) -> CommandResult:
        args = tuple(args)
        self.calls.append((args, cwd))
        self.envs.append(dict(env) if env else None)
        for prefix, handler in self.handlers:
            if args[: len(prefix)] == prefix:
                res = handler(args, cwd)
                if isinstance(res, CommandResult):
                    return res
                return CommandResult(args, res or 0)
        return CommandResult(args, 0)

    def commands(self, first: str | None = None) -> list[tuple[str, ...]]:
        return [a for a, _ in self.calls if first is None or a[0] == first]


ARCHES = [
    Architecture(a) for a in ("amd64", "arm64", "armhf", "i386", "ppc64el", "riscv64", "s390x")
]


class FakeLaunchpad:
    """In-memory Launchpad, mutated by the fake ``ppa`` command below."""

    def __init__(self, user: str = "tester") -> None:
        self.user = user
        self.people = {"tester", "team"}
        self.ppas: dict[tuple[str, str], PpaState] = {}
        self.archs: dict[str, list[Architecture]] = {}
        self.ignore_arches: set[str] = set()  # simulate arches Launchpad refuses
        self.removed: list[tuple[str, str]] = []
        self.logins = 0

    def _authorize(self) -> None:
        # The real client keeps one authorized session, so only the first call logs in.
        if not self.logins:
            self.logins = 1

    def current_user(self) -> str:
        self._authorize()
        return self.user

    def credentials_text(self) -> str:
        self._authorize()
        return FAKE_CREDENTIALS

    def person_exists(self, name: str) -> bool:
        return name in self.people

    def ppa_architectures(self, codename: str) -> list[Architecture]:
        return self.archs.get(codename, ARCHES)

    def get_ppa(self, owner: str, name: str) -> PpaState | None:
        return self.ppas.get((owner, name))

    def remove_main_archive_dependency(self, owner: str, name: str) -> None:
        self.removed.append((owner, name))
        self.ppas[(owner, name)] = replace(self.ppas[(owner, name)], main_dependency=None)

    def add(self, owner, name, arches=(), pocket=None, component="multiverse") -> None:
        dep = MainArchiveDependency(pocket, component) if pocket else None
        self.ppas[(owner, name)] = PpaState(owner, name, frozenset(arches), main_dependency=dep)

    # -- simulate ppa-dev-tools on top of this state --------------------
    def install_ppa_tool(self, runner: FakeRunner, fail: set[str] | None = None) -> None:
        fail = fail or set()

        def opt(args, flag):
            return args[args.index(flag) + 1] if flag in args else None

        def handle(args, cwd):
            sub, ident = args[1], args[2]
            if ident in fail or (sub, ident) in fail:
                return 1
            if sub == "create":
                owner, name = opt(args, "--owner"), ident
                if (owner, name) in self.ppas:
                    return 73
                self.add(owner, name)
            elif sub == "destroy":
                owner, name = ident.removeprefix("ppa:").split("/")
                if (owner, name) not in self.ppas:
                    return 1  # PPA does not exist
                del self.ppas[(owner, name)]
            else:
                owner, name = ident.removeprefix("ppa:").split("/")
            state = self.ppas.get((owner, name))
            if state is None:
                return 0  # Destroyed
            arches = opt(args, "--arches")
            if arches:
                procs = frozenset(arches.split(",")) - self.ignore_arches
                state = replace(state, processors=procs)
            pocket = opt(args, "--pocket")
            if pocket:
                if state.main_dependency is not None:
                    return 1  # Launchpad: dependency already registered
                state = replace(
                    state, main_dependency=MainArchiveDependency(pocket.title(), "multiverse")
                )
            self.ppas[(owner, name)] = state
            return 0

        runner.on(("ppa",), handle)


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def lp() -> FakeLaunchpad:
    return FakeLaunchpad()


@pytest.fixture
def invoke(runner, lp, catalog):
    """Run the CLI in a directory with fake services; returns the Click result."""

    def _invoke(args: list[str], cwd: Path):
        services = Services(
            cwd=cwd, runner=runner, catalog_factory=lambda: catalog, launchpad_factory=lambda: lp
        )
        return CliRunner().invoke(cli, args, obj=services, catch_exceptions=False)

    return _invoke


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A workspace for systemd on jammy and noble, bug 1234567, owner 'tester'."""
    cfg = Config(
        package="systemd",
        releases=("j", "n"),
        lp_bug=1234567,
        source="git",
        release_map={"j": "jammy", "n": "noble"},
        owner="tester",
    )
    write_config(tmp_path / ".sru.toml", cfg)
    (tmp_path / "j").mkdir()
    (tmp_path / "n").mkdir()
    return tmp_path


def write_changes(
    directory: Path,
    source: str = "systemd",
    version: str = "257.9-0ubuntu1",
    distribution: str = "noble",
    architecture: str = "source",
    signed: bool = True,
    filename: str | None = None,
    extra_files: tuple[str, ...] = (),
) -> Path:
    """Write a .changes file plus the artifacts it references."""
    directory.mkdir(parents=True, exist_ok=True)
    names = [f"{source}_{version}.dsc", f"{source}_{version}.debian.tar.xz", *extra_files]
    sha_lines, file_lines = [], []
    for name in names:
        data = f"contents of {name}\n".encode()
        (directory / name).write_bytes(data)
        sha_lines.append(f" {hashlib.sha256(data).hexdigest()} {len(data)} {name}")
        file_lines.append(f" {hashlib.md5(data).hexdigest()} {len(data)} admin optional {name}")
    body = "\n".join(
        [
            "Format: 1.8",
            "Date: Mon, 26 Oct 2026 10:00:00 +0000",
            f"Source: {source}",
            f"Architecture: {architecture}",
            f"Version: {version}",
            f"Distribution: {distribution}",
            "Maintainer: Ubuntu Developers <ubuntu-devel-discuss@lists.ubuntu.com>",
            "Changes:",
            f" {source} ({version}) {distribution}; urgency=medium",
            " .",
            "   * Fix a bug (LP: #1234567)",
            "Checksums-Sha256:",
            *sha_lines,
            "Files:",
            *file_lines,
        ]
    )
    if signed:
        body = (
            "-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n"
            + body
            + "\n-----BEGIN PGP SIGNATURE-----\n\niQIzBAEBCgAdFiEE\n-----END PGP SIGNATURE-----\n"
        )
    path = directory / (filename or f"{source}_{version}_source.changes")
    path.write_text(body + "\n")
    return path
