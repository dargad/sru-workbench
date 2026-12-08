from dataclasses import replace

import pytest

from sru_workbench.config import load_config, write_config
from sru_workbench.errors import ExitCode
from sru_workbench.launchpad import Architecture, MainArchiveDependency, PpaState
from sru_workbench.ppa_setup import PpaProvisioner, TargetStatus, plan_reconcile
from sru_workbench.ppa_targets import PpaTarget, build_targets, ppa_name
from sru_workbench.ppadevtools import PpaDevTools

from .conftest import ARCHES

ALL = tuple(a.name for a in ARCHES)


def target(baseline="proposed", codename="noble"):
    return PpaTarget("tester", ppa_name(1234567, "systemd", codename, baseline), codename, baseline)


def test_naming():
    assert ppa_name(1234567, "systemd", "noble", "updates") == "sru-1234567-systemd-noble-updates"
    assert [t.address for t in build_targets("team", 1, "glibc", "jammy")] == [
        "ppa:team/sru-1-glibc-jammy-updates",
        "ppa:team/sru-1-glibc-jammy-proposed",
    ]


def test_plan_new_ppa_reports_restricted_arches():
    available = [*ARCHES, Architecture("amd64v3", restricted=True)]
    plan = plan_reconcile(target(), None, available)
    assert plan.create and plan.add_pocket == "proposed"
    # All architectures including restricted ones are included in the PPA creation
    assert set(plan.architectures) == set(ALL) | {"amd64v3"}
    # But amd64v3 is reported as unavailable since the PPA hasn't been granted it yet
    assert plan.unavailable == ("amd64v3",)
    assert plan_reconcile(target("updates"), None, ARCHES).add_pocket is None


def test_plan_existing_ppa():
    good = PpaState(
        "tester",
        "x",
        frozenset(ALL),
        main_dependency=MainArchiveDependency("Proposed", "multiverse"),
    )
    assert not plan_reconcile(target(), good, ARCHES).has_changes

    partial = PpaState("tester", "x", frozenset({"amd64", "ia64"}))
    plan = plan_reconcile(target(), partial, ARCHES)
    assert plan.set_architectures
    assert set(plan.architectures) == set(ALL) | {"ia64"}  # never drops enabled processors
    assert plan.add_pocket == "proposed" and not plan.remove_dependency

    wrong = PpaState(
        "tester",
        "x",
        frozenset(ALL),
        main_dependency=MainArchiveDependency("Updates", "multiverse"),
    )
    plan = plan_reconcile(target(), wrong, ARCHES)
    assert plan.remove_dependency and plan.add_pocket == "proposed"

    proposed_on_updates = PpaState(
        "tester",
        "x",
        frozenset(ALL),
        main_dependency=MainArchiveDependency("Proposed", "multiverse"),
    )
    plan = plan_reconcile(target("updates"), proposed_on_updates, ARCHES)
    assert plan.remove_dependency and plan.add_pocket is None


@pytest.fixture
def provisioner(lp, runner):
    lp.install_ppa_tool(runner)
    return PpaProvisioner(lp, PpaDevTools(runner))


def test_create_new_proposed_ppa(provisioner, lp, runner):
    t = target()
    outcome = provisioner.ensure(t)
    assert outcome.status is TargetStatus.CREATED, outcome.problems
    [cmd] = runner.commands("ppa")
    assert cmd[:5] == ("ppa", "create", t.name, "--owner", "tester")
    assert cmd[cmd.index("--arches") + 1] == ",".join(ALL)
    assert cmd[-2:] == ("--pocket", "proposed")
    assert lp.get_ppa("tester", t.name).main_dependency.pocket == "Proposed"


def test_rerun_is_idempotent(provisioner, runner):
    provisioner.ensure(target())
    runner.calls.clear()
    assert provisioner.ensure(target()).status is TargetStatus.UNCHANGED
    assert runner.calls == []


def test_reconcile_existing_wrong_pocket(provisioner, lp, runner):
    t = target()
    lp.add("tester", t.name, arches=("amd64",), pocket="Updates")
    outcome = provisioner.ensure(t)
    assert outcome.status is TargetStatus.RECONCILED, outcome.problems
    assert lp.removed == [("tester", t.name)]
    assert [c[1:2] + c[3:4] for c in runner.commands("ppa")] == [
        ("set", "--arches"),
        ("set", "--pocket"),
    ]


def test_create_failure_after_registration_is_completed(provisioner, lp, runner):
    t = target()

    def half_create(args, cwd):  # PPA registered, then ppa-dev-tools crashed
        lp.add("tester", t.name)
        return 1

    runner.on(("ppa", "create"), half_create)
    outcome = provisioner.ensure(t)
    assert outcome.status is TargetStatus.RECONCILED, outcome.problems
    assert lp.get_ppa("tester", t.name).processors == frozenset(ALL)


def test_create_failure_without_ppa(provisioner, runner):
    runner.on(("ppa", "create"), lambda a, c: 1)
    outcome = provisioner.ensure(target())
    assert outcome.status is TargetStatus.FAILED
    assert "ppa create exited with 1" in outcome.problems


def test_architecture_that_cannot_be_enabled_is_reported(provisioner, lp):
    lp.ignore_arches = {"riscv64"}
    outcome = provisioner.ensure(target())
    assert outcome.status is TargetStatus.FAILED
    assert outcome.problems == ["architectures not enabled: riscv64"]


def test_dry_run_runs_nothing(provisioner, runner, lp):
    outcome = provisioner.ensure(target(), dry_run=True)
    assert outcome.status is TargetStatus.PLANNED
    assert runner.calls == [] and lp.ppas == {}
    assert "ppa create" in outcome.actions[0]


# ---------------------------------------------------------------- CLI


def test_cli_creates_both_ppas_per_release_and_records_them(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create"], workspace / "n")
    assert result.exit_code == 0, result.output
    names = {n for _, n in lp.ppas}
    assert names == {
        f"sru-1234567-systemd-{c}-{b}" for c in ("jammy", "noble") for b in ("updates", "proposed")
    }
    cfg = load_config(workspace / ".sru.toml")
    assert cfg.ppas["noble"]["proposed"] == "ppa:tester/sru-1234567-systemd-noble-proposed"

    runner.calls.clear()
    assert invoke(["ppa", "create"], workspace).exit_code == 0
    assert runner.commands("ppa") == []


def test_cli_single_release(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create", "--release", "n"], workspace)
    assert result.exit_code == 0, result.output
    assert {n for _, n in lp.ppas} == {
        "sru-1234567-systemd-noble-updates",
        "sru-1234567-systemd-noble-proposed",
    }


def test_cli_overrides_are_not_persisted(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    before = (workspace / ".sru.toml").read_text()
    result = invoke(
        ["ppa", "create", "--package", "systemd", "--release", "n", "--lp", "7654321"], workspace
    )
    assert result.exit_code == 0, result.output
    assert ("tester", "sru-7654321-systemd-noble-proposed") in lp.ppas
    assert "not recorded" in result.output
    assert (workspace / ".sru.toml").read_text() == before


def test_cli_infers_and_records_owner(workspace, invoke, lp, runner):
    cfg = load_config(workspace / ".sru.toml")
    write_config(workspace / ".sru.toml", replace(cfg, owner=None))
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create", "-r", "n"], workspace)
    assert result.exit_code == 0, result.output
    assert lp.logins == 1
    assert load_config(workspace / ".sru.toml").owner == "tester"


def test_cli_unknown_owner(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create", "--owner", "nobody-here"], workspace)
    assert result.exit_code == ExitCode.VALIDATION
    assert lp.ppas == {}


def test_cli_partial_failure(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner, fail={"sru-1234567-systemd-jammy-proposed"})
    result = invoke(["ppa", "create"], workspace)
    assert result.exit_code == ExitCode.PARTIAL
    cfg = load_config(workspace / ".sru.toml")
    assert "proposed" not in cfg.ppas["jammy"] and "proposed" in cfg.ppas["noble"]


def test_cli_without_workspace(tmp_path, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    args = [
        "ppa",
        "create",
        "--package",
        "systemd",
        "--release",
        "n",
        "--lp",
        "1234567",
        "--owner",
        "team",
    ]
    result = invoke(args, tmp_path)
    assert result.exit_code == 0, result.output
    assert ("team", "sru-1234567-systemd-noble-updates") in lp.ppas
    assert not (tmp_path / ".sru.toml").exists()


def test_cli_dry_run(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create", "--dry-run"], workspace)
    assert result.exit_code == 0
    assert lp.ppas == {} and runner.commands("ppa") == []
    assert result.output.count("would run: ppa create") == 4


def test_cli_missing_ppa_dev_tools(workspace, invoke, runner):
    runner.missing = {"ppa"}
    result = invoke(["ppa", "create"], workspace)
    assert result.exit_code == ExitCode.DEPENDENCY
    assert "snap install ppa-dev-tools" in result.output
