import importlib
import json
import os
import shutil
import sys

import pytest

from sru_workbench.runner import Runner


def test_launchpadlib_can_store_credentials():
    """launchpadlib imports keyring lazily on login and only lists it as an extra.

    The rest of the suite uses a fake Launchpad, so a missing keyring would
    otherwise go unnoticed until a real `sru ppa create` after installation.
    """
    from launchpadlib.credentials import KeyringCredentialStore

    importlib.import_module("keyring")
    KeyringCredentialStore._ensure_keyring_imported()


@pytest.mark.parametrize("tool", ["git-ubuntu", "pull-lp-source", "ppa", "dput"])
def test_runner_uses_host_tools_and_environment(tmp_path, monkeypatch, tool):
    host_bin = tmp_path / "host bin"
    host_bin.mkdir()
    executable = host_bin / tool
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "print(json.dumps([sys.argv[1:], os.getcwd(), os.environ['SSH_AUTH_SOCK']]))\n"
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(host_bin) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "host agent"))
    runner = Runner()

    assert runner.which(tool) == str(executable)
    result = runner.run([tool, "argument with spaces", "; not a shell"], cwd=tmp_path, capture=True)

    assert result.ok, result.stderr
    assert json.loads(result.stdout) == [
        ["argument with spaces", "; not a shell"],
        str(tmp_path),
        str(tmp_path / "host agent"),
    ]


def test_git_dispatches_to_host_git_ubuntu(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("host git is not installed")
    executable = tmp_path / "git-ubuntu"
    executable.write_text(
        f"#!{sys.executable}\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n"
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    result = Runner().run(["git", "ubuntu", "clone", "hello"], cwd=tmp_path, capture=True)

    assert result.ok, result.stderr
    assert json.loads(result.stdout) == ["clone", "hello"]
