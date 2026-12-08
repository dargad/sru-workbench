from dataclasses import replace

import pytest

from sru_workbench.errors import ConfigError, ValidationError
from sru_workbench.resolve import resolve_lp_bug, resolve_owner, resolve_package, resolve_releases
from sru_workbench.workspace import Workspace


@pytest.fixture
def ws(workspace, catalog):
    return Workspace.require(workspace, catalog)


def test_cli_overrides_config(ws):
    assert resolve_package("glibc", ws).value == "glibc"
    assert resolve_package("glibc", ws).from_cli
    assert resolve_package(None, ws).value == "systemd"
    assert resolve_lp_bug(99, ws).value == 99
    assert resolve_lp_bug(None, ws).origin == "workspace"


def test_missing_values_are_reported(ws):
    empty = replace(ws, config=replace(ws.config, package=None, lp_bug=None, owner=None))
    with pytest.raises(ConfigError, match="No source package"):
        resolve_package(None, empty)
    with pytest.raises(ConfigError, match="No Launchpad bug"):
        resolve_lp_bug(None, None)
    with pytest.raises(ConfigError, match="owner") as e:
        resolve_owner(None, empty)
    assert "launchpad.owner" in e.value.hint


def test_owner_precedence(ws):
    def infer():
        raise AssertionError("must not log in when the owner is known")

    assert resolve_owner("cli-team", ws, infer).value == "cli-team"
    assert resolve_owner(None, ws, infer).value == "tester"
    no_owner = replace(ws, config=replace(ws.config, owner=None))
    recorded = replace(
        no_owner,
        config=replace(no_owner.config, ppas={"noble": {"updates": "ppa:rec-team/x-updates"}}),
    )
    assert resolve_owner(None, recorded, infer).origin == "recorded PPAs"
    assert resolve_owner(None, no_owner, lambda: "me").origin == "Launchpad login"


def test_conflicting_recorded_owners(ws):
    cfg = replace(
        ws.config,
        owner=None,
        ppas={"noble": {"updates": "ppa:aa/x-updates"}, "jammy": {"updates": "ppa:bb/y-updates"}},
    )
    with pytest.raises(ConfigError, match="different owners"):
        resolve_owner(None, replace(ws, config=cfg))


def test_release_selection(ws, catalog):
    assert [s.release.codename for s in resolve_releases((), ws, catalog)] == ["jammy", "noble"]
    [only] = resolve_releases(("n",), ws, catalog)
    assert only.release.codename == "noble" and only.in_workspace
    [outside] = resolve_releases(("stonking",), ws, catalog)
    assert not outside.in_workspace
    with pytest.raises(ValidationError, match="more than once"):
        resolve_releases(("n", "noble"), ws, catalog)
    with pytest.raises(ValidationError, match="end of life"):
        resolve_releases(("k",), ws, catalog)
    with pytest.raises(ConfigError, match="No releases"):
        resolve_releases((), None, catalog)
