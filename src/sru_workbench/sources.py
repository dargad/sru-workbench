"""Fetching package sources into release directories.

Layouts produced (for package ``systemd`` and release ``noble``):

* ``git``:     ``n/systemd/``, a ``git ubuntu clone`` with local branch
  ``ubuntu/noble-devel`` tracking ``pkg/ubuntu/noble-devel``.
* ``archive``: ``n/systemd_<version>.dsc`` plus orig/debian tarballs, and the
  extracted tree ``n/systemd-<upstream version>/``.

Both fetchers are idempotent: anything already present is reported and left
alone, and nothing is ever deleted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from .errors import DependencyError
from .runner import Runner, format_command
from .workspace import WorkspaceRelease


class FetchStatus(Enum):
    FETCHED = "fetched"
    PRESENT = "already present"
    PLANNED = "planned"
    FAILED = "failed"
    BLOCKED = "blocked"

    @property
    def ok(self) -> bool:
        return self in (FetchStatus.FETCHED, FetchStatus.PRESENT, FetchStatus.PLANNED)


@dataclass(frozen=True)
class FetchResult:
    release: WorkspaceRelease
    status: FetchStatus
    path: Path
    message: str = ""


class SourceFetcher(Protocol):
    tools: tuple[str, ...]

    def preflight(self) -> None: ...

    def fetch(
        self, package: str, release: WorkspaceRelease, release_dir: Path, dry_run: bool
    ) -> FetchResult: ...


def devel_branch(codename: str) -> str:
    return f"ubuntu/{codename}-devel"


class GitUbuntuFetcher:
    """``git ubuntu clone`` plus a local ``ubuntu/<codename>-devel`` branch.

    ``git ubuntu clone`` only creates the local ``ubuntu/devel`` branch.  The
    per-series branches exist only as ``pkg/ubuntu/<codename>-devel``, and the
    clone also adds a remote named after your Launchpad user, which may carry
    branches of the same name.  The local branch is therefore created with an
    explicit ``--track pkg/...`` rather than relying on ``git checkout`` guessing.
    """

    tools = ("git", "git-ubuntu")

    def __init__(self, runner: Runner):
        self.runner = runner

    def preflight(self) -> None:
        # Without this, git-ubuntu prompts on a TTY or exits otherwise.
        res = self.runner.run(
            ["git", "config", "--get", "gitubuntu.lpuser"], capture=True, echo=False
        )
        if not res.ok or not res.stdout.strip():
            raise DependencyError(
                "git-ubuntu needs your Launchpad username in git configuration",
                hint="Run: git config --global gitubuntu.lpuser <launchpad-username>",
            )

    def _git(self, repo: Path, *args: str) -> tuple[bool, str]:
        res = self.runner.run(["git", "-C", str(repo), *args], capture=True, echo=False)
        return res.ok, res.stdout.strip()

    def fetch(
        self, package: str, release: WorkspaceRelease, release_dir: Path, dry_run: bool
    ) -> FetchResult:
        repo = release_dir / package
        branch = devel_branch(release.codename)
        track = ["git", "-C", str(repo), "checkout", "-b", branch, "--track", f"pkg/{branch}"]
        fresh = False

        def result(status: FetchStatus, message: str) -> FetchResult:
            return FetchResult(release, status, repo, message)

        if not repo.exists():
            clone = ["git", "ubuntu", "clone", package]
            if dry_run:
                return result(
                    FetchStatus.PLANNED,
                    f"would run: {format_command(clone, release_dir)}; {format_command(track)}",
                )
            res = self.runner.run(clone, cwd=release_dir)
            if not res.ok:
                leftover = (
                    " A partial clone was left behind; move it aside first."
                    if repo.exists()
                    else ""
                )
                return result(
                    FetchStatus.FAILED, f"git ubuntu clone exited with {res.returncode}.{leftover}"
                )
            fresh = True
        elif not (repo / ".git").exists():
            return result(
                FetchStatus.BLOCKED, f"{repo} exists but is not a git repository; left untouched"
            )

        if not self._git(repo, "remote", "get-url", "pkg")[0]:
            return result(
                FetchStatus.BLOCKED,
                f"{repo} has no 'pkg' remote, so it is not a complete git-ubuntu clone; "
                "move it aside and rerun 'sru init'",
            )
        if not self._git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/pkg/{branch}")[0]:
            return result(
                FetchStatus.FAILED,
                f"remote branch pkg/{branch} not found; the git-ubuntu import may not cover "
                f"{release.codename} (see 'git -C {repo} branch -r')",
            )

        _, current = self._git(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
        if current == branch:
            return result(
                FetchStatus.FETCHED if fresh else FetchStatus.PRESENT, f"on branch {branch}"
            )
        local_exists = self._git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")[
            0
        ]
        if local_exists and not fresh:
            return result(
                FetchStatus.PRESENT,
                f"branch {branch} exists; checkout is on {current or 'a detached HEAD'} and "
                "was left untouched",
            )
        if dry_run:
            return result(FetchStatus.PLANNED, f"would run: {format_command(track)}")

        clean = fresh or self._git(repo, "status", "--porcelain") == (True, "")
        if clean:
            res = self.runner.run(track)
            if not res.ok:
                return result(FetchStatus.FAILED, f"could not check out {branch}")
            return result(FetchStatus.FETCHED, f"on branch {branch}")
        res = self.runner.run(
            ["git", "-C", str(repo), "branch", "--track", branch, f"pkg/{branch}"]
        )
        if not res.ok:
            return result(FetchStatus.FAILED, f"could not create branch {branch}")
        return result(
            FetchStatus.FETCHED,
            f"created branch {branch} but did not switch to it: the working tree has "
            "uncommitted changes",
        )


class ArchiveFetcher:
    """``pull-lp-source <package> <codename>`` into the release directory.

    Without a version, pull-lp-source picks the newest Pending or Published
    source in any pocket of the series, which may be a -proposed upload.
    """

    tools = ("pull-lp-source",)

    def __init__(self, runner: Runner):
        self.runner = runner

    def preflight(self) -> None:
        pass

    @staticmethod
    def source_trees(release_dir: Path, package: str) -> list[Path]:
        pattern = re.compile(rf"^{re.escape(package)}-\d")
        if not release_dir.is_dir():
            return []
        return sorted(p for p in release_dir.iterdir() if p.is_dir() and pattern.match(p.name))

    def fetch(
        self, package: str, release: WorkspaceRelease, release_dir: Path, dry_run: bool
    ) -> FetchResult:
        trees = self.source_trees(release_dir, package)
        complete = [t for t in trees if (t / "debian" / "changelog").is_file()]
        if complete:
            return FetchResult(release, FetchStatus.PRESENT, complete[-1], "source tree present")
        if trees:
            names = ", ".join(t.name for t in trees)
            return FetchResult(
                release,
                FetchStatus.BLOCKED,
                trees[-1],
                f"incomplete source tree(s) {names}; move them aside and rerun 'sru init'",
            )
        cmd = ["pull-lp-source", package, release.codename]
        if dry_run:
            return FetchResult(
                release,
                FetchStatus.PLANNED,
                release_dir,
                f"would run: {format_command(cmd, release_dir)}",
            )
        res = self.runner.run(cmd, cwd=release_dir)
        if not res.ok:
            return FetchResult(
                release,
                FetchStatus.FAILED,
                release_dir,
                f"pull-lp-source exited with {res.returncode}",
            )
        complete = [
            t
            for t in self.source_trees(release_dir, package)
            if (t / "debian" / "changelog").is_file()
        ]
        if not complete:
            return FetchResult(
                release, FetchStatus.FAILED, release_dir, "pull-lp-source produced no source tree"
            )
        return FetchResult(release, FetchStatus.FETCHED, complete[-1], "source downloaded")


def make_fetcher(method: str, runner: Runner) -> SourceFetcher:
    return GitUbuntuFetcher(runner) if method == "git" else ArchiveFetcher(runner)
