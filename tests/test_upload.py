import hashlib
import json
from dataclasses import replace

import pytest

from sru_workbench.changes import parse_changes
from sru_workbench.config import load_config, write_config
from sru_workbench.errors import ExitCode, ValidationError
from sru_workbench.upload import plan_upload, resolve_upload_release
from sru_workbench.workspace import Workspace

from .conftest import write_changes

NOBLE = ("sru-1234567-systemd-noble-updates", "sru-1234567-systemd-noble-proposed")


@pytest.fixture
def ws(workspace, catalog):
    return Workspace.require(workspace, catalog)


@pytest.fixture
def ready(lp):
    """Correctly configured PPAs for noble and jammy."""
    for codename in ("noble", "jammy"):
        lp.add("tester", f"sru-1234567-systemd-{codename}-updates", arches=("amd64",))
        lp.add(
            "tester",
            f"sru-1234567-systemd-{codename}-proposed",
            arches=("amd64",),
            pocket="Proposed",
        )
    return lp


# ---------------------------------------------------------- release mapping


def test_release_comes_from_distribution_not_location(ws, workspace):
    # A noble upload sitting in the jammy directory under a misleading name
    path = write_changes(workspace / "j", filename="glibc_1.0_jammy_source.changes")
    changes = parse_changes(path)
    assert resolve_upload_release(changes, ws, None).codename == "noble"


def test_release_override_must_agree(ws, workspace):
    changes = parse_changes(write_changes(workspace / "n"))
    assert resolve_upload_release(changes, ws, "n").codename == "noble"
    assert resolve_upload_release(changes, ws, "noble").codename == "noble"
    with pytest.raises(ValidationError, match="contradicts"):
        resolve_upload_release(changes, ws, "j")
    with pytest.raises(ValidationError, match="not a release of this workspace"):
        resolve_upload_release(changes, ws, "stonking")


@pytest.mark.parametrize(
    ("distribution", "message"),
    [
        ("noble-proposed", "release pocket"),
        ("UNRELEASED", "UNRELEASED"),
        ("stonking", "does not name a release of this workspace"),
        ("noble jammy", "more than one"),
    ],
)
def test_unroutable_distributions(ws, workspace, distribution, message):
    changes = parse_changes(write_changes(workspace / "n", distribution=distribution))
    with pytest.raises(ValidationError, match=message):
        resolve_upload_release(changes, ws, None)


# ----------------------------------------------------------- target selection


def test_targets_for_each_baseline(ws, workspace):
    path = write_changes(workspace / "n")
    both = plan_upload(path, ws, ("updates", "proposed"))
    assert [t.name for t in both.targets] == list(NOBLE)
    assert [t.baseline for t in plan_upload(path, ws, ("proposed",)).targets] == ["proposed"]
    assert both.lp_bug.origin == "workspace"


def test_lp_override_and_changes_bug_is_ignored(ws, workspace):
    path = write_changes(workspace / "n")  # its changelog closes LP: #1234567
    plan = plan_upload(path, ws, ("updates",), lp_cli=999)
    assert plan.targets[0].name == "sru-999-systemd-noble-updates"
    cfg = replace(ws.config, lp_bug=1111111)
    plan = plan_upload(path, replace(ws, config=cfg), ("updates",))
    assert plan.targets[0].name == "sru-1111111-systemd-noble-updates"


def test_package_must_match_workspace(ws, workspace):
    path = write_changes(workspace / "n", source="glibc", filename="systemd_1_source.changes")
    with pytest.raises(ValidationError, match="'glibc'.*'systemd'"):
        plan_upload(path, ws, ("release",))


def test_recorded_ppa_mismatch_is_rejected(ws, workspace):
    cfg = replace(ws.config, ppas={"noble": {"updates": "ppa:tester/sru-1-systemd-noble-updates"}})
    path = write_changes(workspace / "n")
    with pytest.raises(ValidationError, match="recorded") as e:
        plan_upload(path, replace(ws, config=cfg), ("updates",))
    assert "sru ppa create" in e.value.hint


def test_missing_artifacts_rejected(ws, workspace):
    path = write_changes(workspace / "n")
    (workspace / "n" / "systemd_257.9-0ubuntu1.dsc").unlink()
    with pytest.raises(ValidationError, match="missing"):
        plan_upload(path, ws, ("updates",))


# ------------------------------------------------------------------ CLI


def dput_targets(runner):
    return [a[2] for a in runner.commands("dput")]


def test_upload_both(workspace, invoke, runner, ready):
    path = write_changes(workspace / "n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = invoke(["ppa", "upload", "n/systemd_257.9-0ubuntu1_source.changes"], workspace)
    assert result.exit_code == 0, result.output
    assert dput_targets(runner) == [f"ppa:tester/{n}" for n in NOBLE]
    assert all(a[:2] == ("dput", "-f") and a[3] == str(path) for a in runner.commands("dput"))
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest  # never rewritten
    assert "does not mean the package built" in result.output
    ledger = json.loads((workspace / ".sru-state" / "uploads.json").read_text())
    assert len(ledger["uploads"]) == 2


def test_upload_from_source_directory(workspace, invoke, runner, ready):
    write_changes(workspace / "n")
    (workspace / "n" / "systemd").mkdir()
    result = invoke(
        ["ppa", "upload", "../systemd_257.9-0ubuntu1_source.changes"], workspace / "n" / "systemd"
    )
    assert result.exit_code == 0, result.output


def test_partial_failure_and_targeted_retry(workspace, invoke, runner, ready):
    path = write_changes(workspace / "n")
    runner.on(("dput", "-f", f"ppa:tester/{NOBLE[1]}"), lambda a, c: 1)
    result = invoke(["ppa", "upload", str(path)], workspace)
    assert result.exit_code == ExitCode.PARTIAL
    assert "Partial success" in result.output
    assert f"sru ppa upload {path} --baseline proposed" in result.output

    runner.handlers.clear()
    runner.calls.clear()
    result = invoke(["ppa", "upload", str(path), "--baseline", "proposed"], workspace)
    assert result.exit_code == 0, result.output
    assert dput_targets(runner) == [f"ppa:tester/{NOBLE[1]}"]


def test_rerun_skips_completed_targets(workspace, invoke, runner, ready):
    path = write_changes(workspace / "n")
    invoke(["ppa", "upload", str(path)], workspace)
    runner.calls.clear()
    result = invoke(["ppa", "upload", str(path)], workspace)
    assert result.exit_code == 0
    assert dput_targets(runner) == []
    assert result.output.count("skipped") == 2
    invoke(["ppa", "upload", str(path), "--force", "--baseline", "updates"], workspace)
    assert dput_targets(runner) == [f"ppa:tester/{NOBLE[0]}"]


def test_all_failed(workspace, invoke, runner, ready):
    path = write_changes(workspace / "n")
    runner.on(("dput",), lambda a, c: 2)
    assert invoke(["ppa", "upload", str(path)], workspace).exit_code == ExitCode.EXTERNAL
    assert not (workspace / ".sru-state" / "uploads.json").exists()


def test_missing_or_misconfigured_ppas_block_upload(workspace, invoke, runner, lp):
    path = write_changes(workspace / "n")
    lp.add("tester", NOBLE[0], arches=("amd64",))
    lp.add("tester", NOBLE[1], arches=("amd64",))  # no -proposed dependency
    result = invoke(["ppa", "upload", str(path)], workspace)
    assert result.exit_code == ExitCode.VALIDATION
    assert "expected Proposed" in result.output
    assert dput_targets(runner) == []
    del lp.ppas[("tester", NOBLE[1])]
    result = invoke(["ppa", "upload", str(path)], workspace)
    assert "does not exist" in result.output and "sru ppa create" in result.output


def test_dry_run(workspace, invoke, runner, ready):
    path = write_changes(workspace / "n")
    result = invoke(["ppa", "upload", str(path), "--dry-run"], workspace)
    assert result.exit_code == 0
    assert result.output.count("would run: dput -f") == 2
    assert dput_targets(runner) == []
    assert not (workspace / ".sru-state").exists()


def test_owner_from_recorded_ppas(workspace, invoke, runner, ready):
    cfg = load_config(workspace / ".sru.toml")
    write_config(
        workspace / ".sru.toml",
        replace(cfg, owner=None, ppas={"noble": {"updates": f"ppa:tester/{NOBLE[0]}"}}),
    )
    path = write_changes(workspace / "n")
    result = invoke(["ppa", "upload", str(path), "--baseline", "updates"], workspace)
    assert result.exit_code == 0, result.output
    assert "recorded PPAs" in result.output


def test_upload_requires_workspace(tmp_path, invoke):
    path = write_changes(tmp_path)
    result = invoke(["ppa", "upload", str(path)], tmp_path)
    assert result.exit_code == ExitCode.CONFIG


def test_missing_dput(workspace, invoke, runner, ready):
    runner.missing = {"dput"}
    path = write_changes(workspace / "n")
    result = invoke(["ppa", "upload", str(path)], workspace)
    assert result.exit_code == ExitCode.DEPENDENCY
