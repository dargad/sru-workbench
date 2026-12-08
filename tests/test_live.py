"""Opt-in tests against the real tools and Launchpad.

Everything else in the suite uses fakes.  These catch drift in git-ubuntu,
ppa-dev-tools, pull-lp-source and Launchpad itself.  They are skipped unless
``SRU_LIVE=1``::

    SRU_LIVE=1 poetry run pytest -m live

The PPA test creates real PPAs, which sru never deletes, so it also needs
``SRU_LIVE_CREATE_PPAS=1`` and ``SRU_LIVE_OWNER`` (a person or team you control).
"""

from __future__ import annotations

import os

import pytest
from click.testing import CliRunner

from sru_workbench.cli import Services, cli
from sru_workbench.doctor import Status, run_checks
from sru_workbench.launchpad import LaunchpadlibClient
from sru_workbench.releases import ReleaseCatalog
from sru_workbench.runner import Runner

pytestmark = pytest.mark.live


def _run(args, cwd):
    result = CliRunner().invoke(cli, args, obj=Services(cwd=cwd), catch_exceptions=False)
    print(result.output)
    return result


def test_doctor_finds_no_blocking_problem():
    checks = run_checks(Runner(), ReleaseCatalog.load)
    failed = [f"{c.name}: {c.detail}" for c in checks if c.status is Status.FAIL]
    assert not failed, failed


def test_launchpad_anonymous_reads():
    lp = LaunchpadlibClient()
    assert "amd64" in {a.name for a in lp.ppa_architectures("noble")}
    assert lp.person_exists("ubuntu-core-dev")
    assert not lp.person_exists("sru-workbench-no-such-person")


def test_init_archive_fetches_real_source(tmp_path):
    result = _run(
        ["init", "-r", "noble", "-p", "hello", "--lp", "1", "--source", "archive"], tmp_path
    )
    assert result.exit_code == 0
    assert list((tmp_path / "n").glob("hello-*/debian/changelog"))
    assert (
        _run(
            ["init", "-r", "noble", "-p", "hello", "--lp", "1", "--source", "archive"], tmp_path
        ).exit_code
        == 0
    )


@pytest.mark.skipif(
    not (os.environ.get("SRU_LIVE_CREATE_PPAS") and os.environ.get("SRU_LIVE_OWNER")),
    reason="creates real PPAs: set SRU_LIVE_CREATE_PPAS=1 and SRU_LIVE_OWNER",
)
def test_ppa_create_is_repeatable(tmp_path):
    bug = os.environ.get("SRU_LIVE_BUG", "1")
    owner = os.environ["SRU_LIVE_OWNER"]
    args = ["ppa", "create", "-p", "hello", "-r", "noble", "--lp", bug, "--owner", owner]
    first = _run(args, tmp_path)
    assert first.exit_code == 0
    second = _run(args, tmp_path)
    assert second.exit_code == 0
    assert "already configured" in second.output
