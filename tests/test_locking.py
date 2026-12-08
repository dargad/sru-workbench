import pytest

from sru_workbench.config import load_config
from sru_workbench.errors import BusyError, ExitCode
from sru_workbench.locking import workspace_lock
from tests.conftest import write_changes


def test_second_holder_is_refused_until_release(tmp_path):
    with workspace_lock(tmp_path):
        with pytest.raises(BusyError) as e, workspace_lock(tmp_path):
            pytest.fail("lock was granted twice")
        assert str(tmp_path) in e.value.message
    with workspace_lock(tmp_path):
        pass


def test_lock_is_released_after_an_error(tmp_path):
    with pytest.raises(RuntimeError), workspace_lock(tmp_path):
        raise RuntimeError("boom")
    with workspace_lock(tmp_path):
        pass


@pytest.mark.parametrize(
    "args",
    [["config", "set", "workspace.lp_bug", "7"], ["ppa", "create", "-r", "n"]],
)
def test_mutating_commands_refuse_a_busy_workspace(workspace, invoke, args):
    before = (workspace / ".sru.toml").read_text()
    with workspace_lock(workspace):
        result = invoke(args, workspace)
    assert result.exit_code == ExitCode.BUSY, result.output
    assert "already running" in result.output
    assert (workspace / ".sru.toml").read_text() == before


def test_upload_refuses_a_busy_workspace(workspace, invoke, runner):
    changes = write_changes(workspace / "n")
    with workspace_lock(workspace):
        result = invoke(["ppa", "upload", str(changes)], workspace)
    assert result.exit_code == ExitCode.BUSY, result.output
    assert not runner.commands("dput")


def test_read_only_and_dry_run_commands_ignore_the_lock(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    with workspace_lock(workspace):
        assert invoke(["config", "show"], workspace).exit_code == 0
        assert invoke(["ppa", "create", "-r", "n", "--dry-run"], workspace).exit_code == 0


def test_lock_is_freed_when_the_command_ends(workspace, invoke):
    assert invoke(["config", "set", "workspace.lp_bug", "7"], workspace).exit_code == 0
    assert invoke(["config", "set", "workspace.lp_bug", "8"], workspace).exit_code == 0
    assert load_config(workspace / ".sru.toml").lp_bug == 8
