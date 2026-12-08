import tomllib

import pytest

from sru_workbench.config import (
    Config,
    find_config,
    load_config,
    parse_config,
    set_value,
    write_config,
)
from sru_workbench.errors import ConfigError, ExitCode, ValidationError
from sru_workbench.workspace import Workspace

from .conftest import make_catalog

SPEC_EXAMPLE = """\
schema_version = 1

[workspace]
package = "systemd"
releases = ["j", "n"]
lp_bug = 1234567
source = "git"
"""


def test_spec_example_parses_and_aliases_resolve(tmp_path, catalog):
    (tmp_path / ".sru.toml").write_text(SPEC_EXAMPLE)
    ws = Workspace.require(tmp_path, catalog)
    assert [r.codename for r in ws.releases] == ["jammy", "noble"]
    assert ws.config.lp_bug == 1234567


def test_invalid_alias_in_config_is_reported_as_config_error(tmp_path, catalog):
    (tmp_path / ".sru.toml").write_text(SPEC_EXAMPLE.replace('"n"]', '"n", "k"]'))
    with pytest.raises(ConfigError, match="kinetic"):
        Workspace.require(tmp_path, catalog)


def test_recorded_release_map_wins_over_new_ambiguity(tmp_path):
    text = SPEC_EXAMPLE + '\n[releases]\nj = "jammy"\nn = "noble"\n'
    (tmp_path / ".sru.toml").write_text(text)
    ambiguous = make_catalog("26.04 LTS,Nimble Newt,nimble,2025-10-09,2026-04-23,2031-05-29\n")
    ws = Workspace.require(tmp_path, ambiguous)
    assert ws.find_release("n").codename == "noble"


def test_discovery_from_nested_directories(tmp_path, catalog):
    (tmp_path / ".sru.toml").write_text(SPEC_EXAMPLE)
    deep = tmp_path / "n" / "systemd" / "debian"
    deep.mkdir(parents=True)
    ws = Workspace.require(deep, catalog)
    assert ws.root == tmp_path.resolve()
    assert ws.release_dir(ws.find_release("n")) == tmp_path.resolve() / "n"


def test_nearest_config_wins(tmp_path):
    (tmp_path / ".sru.toml").write_text(SPEC_EXAMPLE)
    inner = tmp_path / "other"
    inner.mkdir()
    (inner / ".sru.toml").write_text(SPEC_EXAMPLE.replace("systemd", "glibc"))
    nested = inner / "x"
    nested.mkdir()
    found = find_config(nested)
    assert found == (inner / ".sru.toml").resolve()
    assert load_config(found).package == "glibc"


def test_missing_workspace(tmp_path, catalog):
    with pytest.raises(ConfigError, match="No .sru.toml found") as e:
        Workspace.require(tmp_path, catalog)
    assert "sru init" in e.value.hint


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[workspace]\n", "missing schema_version"),
        ("schema_version = 2\n", "unsupported schema_version 2"),
        ("schema_version = 1\nextra = 1\n", "unknown top-level"),
        ("schema_version = 1\n[workspace]\nlp-bug = 1\n", "unknown key"),
        ("schema_version = 1\n[workspace]\nlp_bug = -3\n", "Invalid Launchpad bug"),
        ("schema_version = 1\n[workspace]\nsource = 'svn'\n", "Invalid source method"),
        ("schema_version = 1\n[workspace]\nreleases = 'n'\n", "must be a list"),
        ("schema_version = 1\n[releases]\nn = 'jammy'\n", "is invalid"),
        ("schema_version = 1\n[ppas.noble]\nupdates = 'nope'\n", "invalid address"),
    ],
)
def test_invalid_configs(tmp_path, text, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(tomllib.loads(text), tmp_path / ".sru.toml")


def test_invalid_toml(tmp_path):
    path = tmp_path / ".sru.toml"
    path.write_text("schema_version = = 1")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(path)


def test_round_trip_and_atomic_write(tmp_path):
    cfg = Config(
        package="systemd",
        releases=("n",),
        lp_bug=42,
        release_map={"n": "noble"},
        owner="team",
        ppas={"noble": {"updates": "ppa:team/upd-ppa", "proposed": "ppa:team/prop-ppa"}},
    )
    path = tmp_path / ".sru.toml"
    write_config(path, cfg)
    assert load_config(path) == cfg
    assert sorted(p.name for p in tmp_path.iterdir()) == [".sru.toml"]  # no temp files left


def test_set_value_validates(catalog):
    cfg = Config(package="systemd", releases=("n",), lp_bug=1, release_map={"n": "noble"})
    assert set_value(cfg, "workspace.lp_bug", "1234568", catalog).lp_bug == 1234568
    assert set_value(cfg, "launchpad.owner", "team", catalog).owner == "team"
    assert (
        set_value(
            set_value(cfg, "launchpad.owner", "team", catalog), "launchpad.owner", "", catalog
        ).owner
        is None
    )
    updated = set_value(cfg, "workspace.releases", "jammy,n", catalog)
    assert updated.releases == ("j", "n") and updated.release_map["j"] == "jammy"
    for key, value in [
        ("workspace.lp_bug", "abc"),
        ("workspace.lp_bug", "0"),
        ("workspace.source", "svn"),
        ("workspace.package", "Bad_Name"),
        ("workspace.releases", "k"),
        ("ppas.noble.release", "x"),
        ("schema_version", "2"),
    ]:
        with pytest.raises(ValidationError):
            set_value(cfg, key, value, catalog)


def test_cli_config_set(workspace, invoke):
    before = (workspace / ".sru.toml").read_text()
    result = invoke(["config", "set", "workspace.lp_bug", "1234568"], workspace / "n")
    assert result.exit_code == 0, result.output
    assert load_config(workspace / ".sru.toml").lp_bug == 1234568

    bad = invoke(["config", "set", "workspace.lp_bug", "nope"], workspace)
    assert bad.exit_code == ExitCode.VALIDATION
    assert "Invalid Launchpad bug" in bad.output
    assert load_config(workspace / ".sru.toml").lp_bug == 1234568
    assert before != (workspace / ".sru.toml").read_text()


def test_cli_config_show(workspace, invoke):
    result = invoke(["config", "show"], workspace)
    assert result.exit_code == 0
    assert 'package = "systemd"' in result.output
