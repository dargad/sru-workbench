import pytest

from sru_workbench.doctor import Status, parse_version, run_checks
from sru_workbench.errors import DependencyError, ExitCode
from sru_workbench.runner import CommandResult

GOOD_PATH = {"PATH": "/usr/bin:/snap/bin"}


@pytest.fixture
def healthy(runner):
    runner.on(("git", "--version"), lambda a, c: CommandResult(a, 0, "git version 2.43.0\n"))
    runner.on(("ppa", "--version"), lambda a, c: CommandResult(a, 0, "ppa 0.8.1\n"))
    runner.on(("git", "config"), lambda a, c: CommandResult(a, 0, "lpname\n"))
    return runner


def checks(runner, catalog, environ=GOOD_PATH, keyring=lambda: None):
    result = run_checks(runner, lambda: catalog, environ, keyring)
    return {c.name: c for c in result}


def test_healthy_host_passes(healthy, catalog):
    assert {c.status for c in checks(healthy, catalog).values()} == {Status.OK}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("git version 2.43.0", (2, 43, 0)),
        ("ppa 0.8.1", (0, 8, 1)),
        ("dput-ng 1.40 (x)", (1, 40)),
        ("no digits", None),
    ],
)
def test_parse_version(text, expected):
    assert parse_version(text) == expected


def test_missing_required_tool_fails_and_optional_tool_warns(healthy, catalog):
    healthy.missing = {"git-ubuntu", "pull-lp-source"}
    result = checks(healthy, catalog)
    assert result["git-ubuntu"].status is Status.FAIL
    assert "snap install --classic git-ubuntu" in result["git-ubuntu"].hint
    assert result["pull-lp-source"].status is Status.WARN


def test_old_ppa_dev_tools_warns(healthy, catalog):
    healthy.on(("ppa", "--version"), lambda a, c: CommandResult(a, 0, "ppa 0.7.0\n"))
    result = checks(healthy, catalog)["ppa"]
    assert result.status is Status.WARN
    assert "0.7.0" in result.detail
    assert result.hint.startswith("Update ppa-dev-tools")


def test_undeterminable_version_warns(healthy, catalog):
    healthy.on(("ppa", "--version"), lambda a, c: CommandResult(a, 1))
    assert checks(healthy, catalog)["ppa"].status is Status.WARN


def test_missing_snap_bin_on_path_warns(healthy, catalog):
    result = checks(healthy, catalog, environ={"PATH": "/usr/bin"})
    assert result["PATH"].status is Status.WARN


def test_missing_launchpad_user_fails(healthy, catalog):
    healthy.on(("git", "config"), lambda a, c: 1)
    assert checks(healthy, catalog)["gitubuntu.lpuser"].status is Status.FAIL


def test_unreadable_distro_info_fails(healthy):
    def broken():
        raise DependencyError("no distro-info", hint="apt install distro-info-data")

    result = {c.name: c for c in run_checks(healthy, broken, GOOD_PATH, lambda: None)}
    assert result["distro-info"].status is Status.FAIL
    assert result["distro-info"].hint == "apt install distro-info-data"


def test_no_keyring_warns_unless_lp_credentials_is_set(healthy, catalog):
    problem = lambda: "no usable keyring backend"  # noqa: E731
    warned = checks(healthy, catalog, keyring=problem)["launchpad login"]
    assert warned.status is Status.WARN
    assert "LP_CREDENTIALS" in warned.hint
    env = {**GOOD_PATH, "LP_CREDENTIALS": "x"}
    assert checks(healthy, catalog, env, problem)["launchpad login"].status is Status.OK


def test_cli_exit_codes(healthy, invoke, tmp_path):
    result = invoke(["doctor"], tmp_path)
    assert result.exit_code == 0, result.output
    assert "git-ubuntu" in result.output
    healthy.missing = {"dput"}
    result = invoke(["doctor"], tmp_path)
    assert result.exit_code == ExitCode.DEPENDENCY
    assert "FAIL" in result.output
    assert "apt install dput-ng" in result.output
