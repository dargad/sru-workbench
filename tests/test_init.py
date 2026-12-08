from pathlib import Path

import pytest

from sru_workbench.config import load_config, write_config
from sru_workbench.errors import ConfigError, ExitCode, ValidationError
from sru_workbench.initialize import InitRequest, plan_init
from sru_workbench.runner import CommandResult

from .conftest import make_catalog


def request(releases=("j", "n"), package="systemd", lp=1234567, source=None):
    return InitRequest(package, tuple(releases), lp, source)


class FakeGitUbuntu:
    """Simulates git-ubuntu clones: only ubuntu/devel is created locally."""

    def __init__(self, runner, fail_in: set[str] = frozenset()):
        self.fail_in = fail_in
        self.heads: dict[Path, str] = {}
        self.local: dict[Path, set[str]] = {}
        runner.on(("git", "config"), lambda a, c: CommandResult(a, 0, "tester\n"))
        runner.on(("git", "ubuntu", "clone"), self.clone)
        runner.on(("git", "-C"), self.git)

    def clone(self, args, cwd):
        if cwd.name in self.fail_in:
            return 1
        repo = cwd / args[3]
        (repo / ".git").mkdir(parents=True)
        self.heads[repo] = "ubuntu/devel"
        self.local[repo] = {"ubuntu/devel"}
        return 0

    def git(self, args, cwd):
        repo, cmd = Path(args[2]), args[3:]
        if cmd[0] == "remote":
            return 0
        if cmd[:3] == ("rev-parse", "--verify", "--quiet"):
            ref = cmd[3]
            if ref.startswith("refs/remotes/pkg/"):
                return 0
            return 0 if ref.removeprefix("refs/heads/") in self.local.get(repo, ()) else 1
        if cmd[0] == "symbolic-ref":
            return CommandResult(args, 0, self.heads.get(repo, "") + "\n")
        if cmd[0] == "status":
            return CommandResult(args, 0, "")
        if cmd[:2] == ("checkout", "-b"):
            self.local[repo].add(cmd[2])
            self.heads[repo] = cmd[2]
            return 0
        raise AssertionError(f"unexpected git command {args}")


def test_plan_new_workspace(tmp_path, catalog):
    plan = plan_init(tmp_path, request(), catalog)
    assert [r.codename for r in plan.releases] == ["jammy", "noble"]
    assert plan.config.release_map == {"j": "jammy", "n": "noble"}
    assert plan.config.source == "git"
    assert not any(tmp_path.iterdir())  # planning never touches the filesystem


def test_collisions_detected_before_any_change(tmp_path):
    catalog = make_catalog("26.04 LTS,Nimble Newt,nimble,2025-10-09,2026-04-23,2031-05-29\n")
    with pytest.raises(ValidationError, match="directory 'n/'"):
        plan_init(tmp_path, request(("noble", "nimble")), catalog)
    assert not any(tmp_path.iterdir())


def test_collision_with_existing_workspace_release(tmp_path):
    catalog = make_catalog("26.04 LTS,Nimble Newt,nimble,2025-10-09,2026-04-23,2031-05-29\n")
    write_config(tmp_path / ".sru.toml", plan_init(tmp_path, request(("noble",)), catalog).config)
    with pytest.raises(ValidationError, match="belongs to 'noble'"):
        plan_init(tmp_path, request(("nimble",)), catalog)


def test_rerun_must_agree_with_stored_settings(tmp_path, catalog):
    write_config(tmp_path / ".sru.toml", plan_init(tmp_path, request(), catalog).config)
    with pytest.raises(ValidationError, match="package 'systemd'"):
        plan_init(tmp_path, request(package="glibc"), catalog)
    with pytest.raises(ValidationError, match="lp 1234567") as e:
        plan_init(tmp_path, request(lp=5), catalog)
    assert "config set" in e.value.hint
    with pytest.raises(ValidationError, match="source"):
        plan_init(tmp_path, request(source="archive"), catalog)
    resumed = plan_init(tmp_path, InitRequest(None, ("s",), None, None), catalog)
    assert [r.codename for r in resumed.added] == ["stonking"]
    assert resumed.config.releases == ("j", "n", "s")


def test_nested_workspace_and_missing_values(tmp_path, catalog):
    write_config(tmp_path / ".sru.toml", plan_init(tmp_path, request(), catalog).config)
    (tmp_path / "n").mkdir()
    with pytest.raises(ConfigError, match="inside the workspace"):
        plan_init(tmp_path / "n", request(), catalog)
    other = tmp_path.parent / (tmp_path.name + "-other")
    other.mkdir()
    with pytest.raises(ConfigError, match="No package") as e:
        plan_init(other, request(package=None), catalog)
    assert "--package" in e.value.hint
    with pytest.raises(ConfigError, match="No releases") as e:
        plan_init(other, request(releases=()), catalog)
    assert "--releases" in e.value.hint


def test_release_path_that_is_a_file(tmp_path, catalog):
    (tmp_path / "n").write_text("not a dir")
    with pytest.raises(ValidationError, match="not a directory"):
        plan_init(tmp_path, request(), catalog)


def test_init_git(tmp_path, runner, invoke):
    FakeGitUbuntu(runner)
    result = invoke(
        ["init", "--releases", "j,n", "--package", "systemd", "--lp", "1234567"], tmp_path
    )
    assert result.exit_code == 0, result.output
    clones = [(a, c) for a, c in runner.calls if a[:3] == ("git", "ubuntu", "clone")]
    assert clones == [
        (("git", "ubuntu", "clone", "systemd"), tmp_path / "j"),
        (("git", "ubuntu", "clone", "systemd"), tmp_path / "n"),
    ]
    assert (
        "git",
        "-C",
        str(tmp_path / "n" / "systemd"),
        "checkout",
        "-b",
        "ubuntu/noble-devel",
        "--track",
        "pkg/ubuntu/noble-devel",
    ) in runner.commands()
    cfg = load_config(tmp_path / ".sru.toml")
    assert cfg.releases == ("j", "n") and cfg.release_map["n"] == "noble"


def test_init_partial_failure_then_resume(tmp_path, runner, invoke):
    fake = FakeGitUbuntu(runner, fail_in={"j"})
    args = ["init", "-r", "j", "-r", "n", "-p", "systemd", "--lp", "1234567"]
    result = invoke(args, tmp_path)
    assert result.exit_code == ExitCode.PARTIAL
    assert "Rerun 'sru init'" in result.output
    assert load_config(tmp_path / ".sru.toml").releases == ("j", "n")  # saved for resuming

    fake.fail_in = set()
    runner.calls.clear()
    result = invoke(["init"], tmp_path)  # resume from the stored configuration
    assert result.exit_code == 0, result.output
    clones = [c for a, c in runner.calls if a[:3] == ("git", "ubuntu", "clone")]
    assert clones == [tmp_path / "j"]  # noble was already done
    assert "already present" in result.output


def test_init_leaves_unexpected_directories_alone(tmp_path, runner, invoke):
    FakeGitUbuntu(runner)
    (tmp_path / "n" / "systemd").mkdir(parents=True)
    (tmp_path / "n" / "systemd" / "notes.txt").write_text("mine")
    result = invoke(["init", "-r", "n", "-p", "systemd", "--lp", "1"], tmp_path)
    assert result.exit_code == ExitCode.EXTERNAL
    assert "not a git repository" in result.output
    assert (tmp_path / "n" / "systemd" / "notes.txt").read_text() == "mine"


def test_init_does_not_switch_existing_checkout(tmp_path, runner, invoke):
    fake = FakeGitUbuntu(runner)
    invoke(["init", "-r", "n", "-p", "systemd", "--lp", "1"], tmp_path)
    repo = tmp_path / "n" / "systemd"
    fake.heads[repo] = "my-fix"
    runner.calls.clear()
    result = invoke(["init"], tmp_path)
    assert result.exit_code == 0
    assert "left untouched" in result.output
    assert not [a for a in runner.commands() if "checkout" in a]


def test_init_archive(tmp_path, runner, invoke):
    def pull(args, cwd):
        (cwd / "systemd-257.9" / "debian").mkdir(parents=True)
        (cwd / "systemd-257.9" / "debian" / "changelog").write_text("x")
        (cwd / "systemd_257.9-0ubuntu1.dsc").write_text("x")

    runner.on(("pull-lp-source",), pull)
    args = ["init", "-r", "noble", "-p", "systemd", "--lp", "1", "--source", "archive"]
    result = invoke(args, tmp_path)
    assert result.exit_code == 0, result.output
    assert runner.calls == [(("pull-lp-source", "systemd", "noble"), tmp_path / "n")]
    runner.calls.clear()
    assert invoke(["init"], tmp_path).exit_code == 0
    assert runner.calls == []  # tree already present


def test_init_dry_run_changes_nothing(tmp_path, runner, invoke):
    FakeGitUbuntu(runner)
    result = invoke(["init", "-r", "j,n", "-p", "systemd", "--lp", "1", "--dry-run"], tmp_path)
    assert result.exit_code == 0, result.output
    assert "would run" in result.output
    assert not any(tmp_path.iterdir())
    assert not [a for a in runner.commands() if a[:2] == ("git", "ubuntu")]


def test_init_missing_tools(tmp_path, runner, invoke):
    runner.missing = {"git-ubuntu"}
    result = invoke(["init", "-r", "n", "-p", "systemd", "--lp", "1"], tmp_path)
    assert result.exit_code == ExitCode.DEPENDENCY
    assert "snap install --classic git-ubuntu" in result.output
    assert not any(tmp_path.iterdir())


def test_init_requires_gitubuntu_lpuser(tmp_path, runner, invoke):
    runner.on(("git", "config"), lambda a, c: 1)
    result = invoke(["init", "-r", "n", "-p", "systemd", "--lp", "1"], tmp_path)
    assert result.exit_code == ExitCode.DEPENDENCY
    assert "gitubuntu.lpuser" in result.output


def test_init_rejects_bad_release_without_side_effects(tmp_path, invoke):
    result = invoke(["init", "-r", "j,n,k", "-p", "systemd", "--lp", "1"], tmp_path)
    assert result.exit_code == ExitCode.VALIDATION
    assert "kinetic" in result.output
    assert not any(tmp_path.iterdir())


def test_interrupt_is_reported_and_resumable(tmp_path, runner, invoke):
    FakeGitUbuntu(runner)

    def interrupted(args, cwd):
        raise KeyboardInterrupt

    runner.on(("git", "ubuntu", "clone"), interrupted)
    result = invoke(["init", "-r", "n", "-p", "systemd", "--lp", "1"], tmp_path)
    assert result.exit_code == ExitCode.INTERRUPTED
    assert "rerun the command to resume" in result.output
    assert load_config(tmp_path / ".sru.toml").releases == ("n",)
