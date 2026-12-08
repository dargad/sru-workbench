"""``sru ppa upload``: validate a source upload and send it to the testing PPAs.

Uploads use ``dput ppa:OWNER/NAME FILE.changes``.  dput (both dput-ng and
classic dput) records uploads in ``<changes>.ppa.upload``, a single log shared
by every ``ppa:`` target, so after the first PPA it would refuse the second.
sru therefore passes ``-f`` and keeps its own per-PPA record in
``.sru-state/uploads.json`` to avoid sending the same file to the same PPA twice.

A successful dput means Launchpad received the files.  Launchpad then accepts
or rejects the upload asynchronously (by e-mail), and builds happen later.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path

from .changes import (
    ChangesFile,
    parse_changes,
    split_distribution,
    validate_source_upload,
    verify_artifacts,
)
from .errors import ConfigError, ValidationError
from .launchpad import LaunchpadClient
from .ppa_setup import verify_state
from .ppa_targets import PpaTarget, build_targets
from .resolve import Resolved, resolve_lp_bug, resolve_owner
from .runner import Runner, format_command
from .workspace import Workspace, WorkspaceRelease

LEDGER_RELPATH = Path(".sru-state") / "uploads.json"


def resolve_upload_release(
    changes: ChangesFile, ws: Workspace, release_cli: str | None
) -> WorkspaceRelease:
    """Map the Distribution field to a workspace release.

    Launchpad builds an upload for the series named in its signed Distribution
    field, which sru never rewrites.  ``--release`` therefore confirms the
    target and is checked against Distribution; it cannot redirect an upload
    to another series.
    """
    override = None
    if release_cli:
        override = ws.find_release(release_cli)
        if override is None:
            names = ", ".join(str(r) for r in ws.releases)
            raise ValidationError(
                f"--release '{release_cli}' is not a release of this workspace ({names})"
            )
    series, pocket = split_distribution(changes.distribution)
    if series == "unreleased":
        raise ValidationError(
            f"{changes.path} has Distribution UNRELEASED, which Launchpad rejects",
            hint="Finalise the changelog entry (e.g. 'dch -r'), then rebuild and re-sign.",
        )
    from_dist = next((r for r in ws.releases if r.codename == series), None)
    if override and from_dist != override:
        raise ValidationError(
            f"--release {override.codename} contradicts Distribution '{changes.distribution}' "
            f"in {changes.path}",
            hint="Launchpad routes uploads by the Distribution field; rebuild the source "
            "package for the intended series instead.",
        )
    if from_dist is None:
        names = ", ".join(r.codename for r in ws.releases)
        raise ValidationError(
            f"Distribution '{changes.distribution}' does not name a release of this "
            f"workspace ({names})"
        )
    if pocket != "release":
        raise ValidationError(
            f"Distribution '{changes.distribution}' targets the {pocket} pocket; PPAs only "
            "accept uploads for the release pocket",
            hint=f"Set the changelog distribution to '{series}', then rebuild and re-sign. "
            "sru does not rewrite signed .changes files.",
        )
    return from_dist


@dataclass(frozen=True)
class UploadPlan:
    changes: ChangesFile
    digest: str
    release: WorkspaceRelease
    lp_bug: Resolved[int]
    owner: Resolved[str]
    targets: tuple[PpaTarget, ...]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan_upload(
    changes_path: Path,
    ws: Workspace,
    baselines: tuple[str, ...],
    lp_cli: int | None = None,
    release_cli: str | None = None,
    owner_cli: str | None = None,
) -> UploadPlan:
    changes = parse_changes(changes_path)
    validate_source_upload(changes)
    problems = verify_artifacts(changes)
    if problems:
        raise ValidationError(
            "Source artifacts referenced by the .changes are not usable:\n  "
            + "\n  ".join(problems)
        )
    if not ws.config.package:
        raise ConfigError("No source package configured for this workspace")
    if changes.source != ws.config.package:
        raise ValidationError(
            f"{changes_path} is for source package '{changes.source}', but this workspace "
            f"is for '{ws.config.package}'"
        )
    release = resolve_upload_release(changes, ws, release_cli)
    lp_bug = resolve_lp_bug(lp_cli, ws)
    owner = resolve_owner(owner_cli, ws)
    targets = build_targets(owner.value, lp_bug.value, changes.source, release.codename, baselines)

    if not (lp_bug.from_cli or owner.from_cli):
        recorded = ws.config.ppas.get(release.codename, {})
        for t in targets:
            address = recorded.get(t.baseline)
            if address and address != t.address:
                raise ValidationError(
                    f"The {t.baseline} PPA recorded for {release.codename} is {address}, but the "
                    f"configured bug and owner give {t.address}",
                    hint="If the bug number or owner changed, run 'sru ppa create' to create "
                    "and record the matching PPAs.",
                )
    return UploadPlan(changes, _sha256(changes_path), release, lp_bug, owner, tuple(targets))


def check_targets(plan: UploadPlan, lp: LaunchpadClient) -> None:
    """Require every target PPA to exist and be configured for its baseline."""
    available = lp.ppa_architectures(plan.release.codename)
    errors = []
    for t in plan.targets:
        state = lp.get_ppa(t.owner, t.name)
        if state is None:
            errors.append(f"{t.address} does not exist")
            continue
        for problem in verify_state(t, state, available):
            if not problem.startswith("architectures"):
                errors.append(f"{t.address}: {problem}")
    if errors:
        raise ValidationError(
            "Target PPAs are not ready:\n  " + "\n  ".join(errors),
            hint=f"Run 'sru ppa create --release {plan.release.codename}' to create or fix them.",
        )


class UploadLedger:
    """Uploads sru has handed to dput, keyed by .changes checksum and PPA."""

    def __init__(self, path: Path):
        self.path = path
        self.entries: list[dict] = []
        if path.exists():
            try:
                self.entries = json.loads(path.read_text())["uploads"]
            except (ValueError, KeyError, TypeError):
                raise ConfigError(
                    f"{path} is corrupt", hint="Move it aside; it only records past uploads."
                ) from None

    def find(self, digest: str, address: str) -> dict | None:
        return next(
            (e for e in self.entries if e["sha256"] == digest and e["ppa"] == address), None
        )

    def record(self, plan: UploadPlan, target: PpaTarget) -> None:
        self.entries.append(
            {
                "changes": plan.changes.path.name,
                "sha256": plan.digest,
                "source": plan.changes.source,
                "version": plan.changes.version,
                "ppa": target.address,
                "uploaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent)
        with os.fdopen(fd, "w") as f:
            json.dump({"uploads": self.entries}, f, indent=2)
        os.replace(tmp, self.path)


class UploadStatus(Enum):
    UPLOADED = "uploaded"
    SKIPPED = "skipped"
    PLANNED = "planned"
    FAILED = "failed"


@dataclass(frozen=True)
class UploadResult:
    target: PpaTarget
    status: UploadStatus
    message: str = ""


def dput_command(target: PpaTarget, changes_path: Path) -> list[str]:
    return ["dput", "-f", target.address, str(changes_path)]


def execute_upload(
    plan: UploadPlan, runner: Runner, ledger: UploadLedger, dry_run: bool, force: bool
) -> list[UploadResult]:
    results = []
    for t in plan.targets:
        previous = ledger.find(plan.digest, t.address)
        if previous and not force:
            results.append(
                UploadResult(
                    t,
                    UploadStatus.SKIPPED,
                    f"already uploaded by sru at {previous['uploaded_at']} (--force to resend)",
                )
            )
            continue
        cmd = dput_command(t, plan.changes.path.resolve())
        if dry_run:
            results.append(
                UploadResult(t, UploadStatus.PLANNED, f"would run: {format_command(cmd)}")
            )
            continue
        res = runner.run(cmd)
        if res.ok:
            ledger.record(plan, t)
            results.append(UploadResult(t, UploadStatus.UPLOADED))
        else:
            results.append(
                UploadResult(t, UploadStatus.FAILED, f"dput exited with {res.returncode}")
            )
    return results
