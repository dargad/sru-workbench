import pytest
from launchpadlib.credentials import Credentials

from sru_workbench.errors import ExternalError
from sru_workbench.launchpad import CREDENTIALS_ENV, LaunchpadlibClient
from tests.conftest import FAKE_CREDENTIALS


def test_ppa_commands_get_credentials_by_environment_only(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create", "-r", "n"], workspace)
    assert result.exit_code == 0, result.output
    ppa_envs = [
        env for (args, _), env in zip(runner.calls, runner.envs, strict=True) if args[0] == "ppa"
    ]
    assert ppa_envs
    assert all(env == {CREDENTIALS_ENV: FAKE_CREDENTIALS} for env in ppa_envs)
    assert lp.logins == 1  # one authorization serves sru and ppa
    secret = "secret-token"
    assert secret not in result.output
    assert not any(secret in part for args, _ in runner.calls for part in args)


def test_other_tools_do_not_receive_credentials(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    invoke(["ppa", "create", "-r", "n"], workspace)
    assert all(
        env is None
        for (args, _), env in zip(runner.calls, runner.envs, strict=True)
        if args[0] != "ppa"
    )


def test_dry_run_does_not_authenticate(workspace, invoke, lp, runner):
    lp.install_ppa_tool(runner)
    result = invoke(["ppa", "create", "-r", "n", "--dry-run"], workspace)
    assert result.exit_code == 0, result.output
    assert lp.logins == 0
    assert all(env is None for env in runner.envs)


class FakeLaunchpad:
    """Stands in for launchpadlib.launchpad.Launchpad."""

    logins: list[dict] = []
    created: list[tuple] = []

    def __init__(self, credentials, *args, **kwargs):
        self.credentials = credentials
        type(self).created.append((credentials, kwargs))

    @classmethod
    def login_with(cls, *args, **kwargs):
        cls.logins.append({"args": args, **kwargs})
        return cls(Credentials.from_string(FAKE_CREDENTIALS), service_root=args[1])


@pytest.fixture
def fake_launchpadlib(monkeypatch):
    import launchpadlib.launchpad

    FakeLaunchpad.logins, FakeLaunchpad.created = [], []
    monkeypatch.setattr(launchpadlib.launchpad, "Launchpad", FakeLaunchpad)
    return FakeLaunchpad


def test_login_requests_the_access_level_ppa_needs(fake_launchpadlib, monkeypatch):
    monkeypatch.delenv(CREDENTIALS_ENV, raising=False)
    text = LaunchpadlibClient().credentials_text()
    assert "secret-token" in text
    assert fake_launchpadlib.logins[0]["allow_access_levels"] == ["WRITE_PRIVATE"]


def test_lp_credentials_replace_the_keyring_login(fake_launchpadlib, monkeypatch):
    monkeypatch.setenv(CREDENTIALS_ENV, FAKE_CREDENTIALS)
    client = LaunchpadlibClient()
    text = client.credentials_text()
    assert Credentials.from_string(text).access_token.key == "secret-token"
    assert fake_launchpadlib.logins == []
    assert len(fake_launchpadlib.created) == 1
    client.credentials_text()
    assert len(fake_launchpadlib.created) == 1  # authorized once, then reused


def test_authentication_failure_is_reported(monkeypatch):
    monkeypatch.setenv(CREDENTIALS_ENV, "not credentials")
    with pytest.raises(ExternalError, match="authentication failed"):
        LaunchpadlibClient().credentials_text()
