"""The ``sru`` command line.

Handlers here only parse options, call into the library modules and print
results.  New workflows (build, status, test, verify, sponsor) are added as
further commands or groups on ``cli`` using the same ``Services`` object.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import click

from . import __version__
from .config import SETTABLE_KEYS, set_value, write_config
from .doctor import Status, run_checks
from .errors import ExitCode, SruError, ValidationError
from .initialize import InitRequest, plan_init, run_init
from .launchpad import LaunchpadClient, LaunchpadlibClient
from .locking import workspace_lock
from .ppa_setup import PpaProvisioner, TargetOutcome, TargetStatus
from .ppa_targets import build_targets, select_baselines
from .ppadevtools import PpaDevTools
from .releases import ReleaseCatalog, split_release_tokens
from .resolve import Resolved, resolve_lp_bug, resolve_owner, resolve_package, resolve_releases
from .runner import Runner, require_tools
from .sources import FetchStatus, make_fetcher
from .upload import (
    LEDGER_RELPATH,
    UploadLedger,
    UploadStatus,
    check_targets,
    execute_upload,
    plan_upload,
)
from .workspace import Workspace, resolve_config_releases


@dataclass
class Services:
    """External collaborators, replaceable in tests."""

    cwd: Path = field(default_factory=Path.cwd)
    runner: Runner = field(default_factory=Runner)
    catalog_factory: Callable[[], ReleaseCatalog] = ReleaseCatalog.load
    launchpad_factory: Callable[[], LaunchpadClient] = LaunchpadlibClient
    _catalog: ReleaseCatalog | None = None
    _launchpad: LaunchpadClient | None = None

    def catalog(self) -> ReleaseCatalog:
        if self._catalog is None:
            self._catalog = self.catalog_factory()
        return self._catalog

    def launchpad(self) -> LaunchpadClient:
        if self._launchpad is None:
            self._launchpad = self.launchpad_factory()
        return self._launchpad


class SruGroup(click.Group):
    """Turns expected errors and interrupts into messages and exit codes."""

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except SruError as e:
            click.secho(f"error: {e.message}", fg="red", err=True)
            if e.hint:
                click.echo(f"hint: {e.hint}", err=True)
            ctx.exit(int(e.exit_code))
        except KeyboardInterrupt:
            click.echo(
                "\ninterrupted: completed steps are kept; rerun the command to resume", err=True
            )
            ctx.exit(int(ExitCode.INTERRUPTED))


def _services(ctx: click.Context) -> Services:
    return ctx.ensure_object(Services)


def _lock_workspace(ctx: click.Context, ws: Workspace, catalog: ReleaseCatalog) -> Workspace:
    """Hold the workspace lock until the command ends; return state read under it."""
    ctx.with_resource(workspace_lock(ws.root))
    return Workspace.load(ws.config_path, catalog)


def _heading(text: str) -> None:
    click.secho(text, bold=True)


def _field(label: str, value: object, origin: str | None = None) -> None:
    suffix = click.style(f"  ({origin})", dim=True) if origin else ""
    click.echo(f"  {label + ':':<10} {value}{suffix}")


def _exit_for(failed: int, total: int) -> None:
    if failed:
        raise click.exceptions.Exit(int(ExitCode.EXTERNAL if failed == total else ExitCode.PARTIAL))


@click.group(cls=SruGroup)
@click.version_option(__version__, prog_name="sru")
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Ubuntu SRU workbench: workspaces, testing PPAs and uploads."""
    ctx.ensure_object(Services)


# --------------------------------------------------------------------- init


@cli.command()
@click.option(
    "--releases", "-r", "releases", multiple=True, help="Releases, e.g. noble,jammy or n,j."
)
@click.option("--package", "-p", help="Source package name.")
@click.option("--lp", "lp_bug", type=click.IntRange(min=1), help="Launchpad bug number.")
@click.option(
    "--source",
    type=click.Choice(["git", "archive"]),
    help="git: git ubuntu clone (default); archive: pull-lp-source.",
)
@click.option("--dry-run", is_flag=True, help="Show what would be done without changing anything.")
@click.pass_context
def init(ctx, releases, package, lp_bug, source, dry_run):
    """Create (or resume) a workspace in the current directory and fetch sources."""
    svc = _services(ctx)
    request = InitRequest(package, tuple(split_release_tokens(list(releases))), lp_bug, source)
    plan = plan_init(svc.cwd, request, svc.catalog())
    fetcher = make_fetcher(plan.config.source, svc.runner)
    require_tools(svc.runner, fetcher.tools)
    fetcher.preflight()
    if not dry_run:
        # Nothing is created before the checks pass; re-plan with the lock held.
        ctx.with_resource(workspace_lock(plan.root))
        plan = plan_init(svc.cwd, request, svc.catalog())

    _heading("Resuming workspace" if plan.existing else "Creating workspace")
    _field("root", plan.root)
    _field("package", plan.config.package)
    _field("lp bug", plan.config.lp_bug)
    _field("source", plan.config.source)
    _field("releases", ", ".join(str(r) for r in plan.releases))
    if plan.existing and plan.added:
        _field("adding", ", ".join(r.codename for r in plan.added))
    if dry_run:
        click.echo("\nDry run: .sru.toml would contain:\n")
        click.echo(plan.config.to_toml())

    results = run_init(plan, fetcher, dry_run)
    _heading("\nSources")
    for r in results:
        colour = None if r.status.ok else "red"
        click.echo(
            f"  {r.release.codename:<10} "
            + click.style(f"{r.status.value:<16}", fg=colour)
            + f" {r.path.relative_to(plan.root) if r.path.is_relative_to(plan.root) else r.path}"
        )
        if r.message:
            click.echo(f"  {'':<10} {r.message}")
    failed = [r for r in results if not r.status.ok]
    if failed:
        click.echo("\nRerun 'sru init' to retry; completed releases are skipped.", err=True)
    elif not dry_run:
        click.echo("\nNext: build a source package, then 'sru ppa create' and 'sru ppa upload'.")
    if any(r.status is FetchStatus.BLOCKED for r in failed):
        click.echo("Blocked paths were left untouched; resolve them manually.", err=True)
    _exit_for(len(failed), len(results))


# ------------------------------------------------------------------- doctor


@cli.command()
@click.pass_context
def doctor(ctx):
    """Check the host for the tools, settings and login sru needs."""
    svc = _services(ctx)
    checks = run_checks(svc.runner, svc.catalog_factory)
    for c in checks:
        colour = {Status.OK: "green", Status.WARN: "yellow", Status.FAIL: "red"}[c.status]
        click.echo(click.style(f"{c.status.value:<5}", fg=colour) + f" {c.name:<18} {c.detail}")
        if c.hint and c.status is not Status.OK:
            click.echo(f"      {'':<18} {c.hint}")
    if any(c.status is Status.FAIL for c in checks):
        raise click.exceptions.Exit(int(ExitCode.DEPENDENCY))


# ------------------------------------------------------------------- config


@cli.group(cls=SruGroup)
def config():
    """Show or change the workspace configuration."""


@config.command("show")
@click.pass_context
def config_show(ctx):
    """Print the effective configuration from the nearest .sru.toml."""
    svc = _services(ctx)
    ws = Workspace.require(svc.cwd, svc.catalog())
    click.echo(f"# {ws.config_path}")
    click.echo(ws.config.to_toml(), nl=False)


@config.command("set")
@click.argument("key", metavar="KEY")
@click.argument("value")
@click.pass_context
def config_set(ctx, key, value):
    """Set KEY to VALUE in .sru.toml (validated, written atomically).

    Settable keys: workspace.package, workspace.releases, workspace.lp_bug,
    workspace.source, launchpad.owner (an empty value unsets it).
    """
    svc = _services(ctx)
    catalog = svc.catalog()
    ws = _lock_workspace(ctx, Workspace.require(svc.cwd, catalog), catalog)
    if key not in SETTABLE_KEYS:
        raise ValidationError(
            f"Unknown or read-only key '{key}'", hint=f"Settable: {', '.join(SETTABLE_KEYS)}"
        )
    updated = set_value(ws.config, key, value, catalog)
    resolve_config_releases(updated, catalog, ws.config_path)
    write_config(ws.config_path, updated)
    click.echo(f"Set {key} in {ws.config_path}")


# ---------------------------------------------------------------------- ppa


@cli.group(cls=SruGroup)
def ppa():
    """Create testing PPAs and upload source packages to them."""


def _print_outcome(o: TargetOutcome) -> None:
    colour = "red" if o.status is TargetStatus.FAILED else None
    click.echo(
        f"  {o.target.codename:<10} {o.target.baseline:<9} "
        + click.style(f"{o.status.value:<19}", fg=colour)
        + f" {o.target.address}"
    )
    if o.status is TargetStatus.PLANNED:
        for action in o.actions:
            click.echo(f"  {'':<20} would run: {action}")
    if o.architectures and o.status is not TargetStatus.FAILED:
        click.echo(f"  {'':<20} architectures: {', '.join(o.architectures)}")
    if o.unavailable:
        click.secho(
            f"  {'':<20} cannot enable restricted architectures: {', '.join(o.unavailable)} "
            "(ask a Launchpad admin)",
            fg="yellow",
        )
    for p in o.problems:
        click.secho(f"  {'':<20} {p}", fg="red")


def _differs(value: Resolved, configured) -> bool:
    return value.from_cli and value.value != configured


@ppa.command("create")
@click.option("--package", "-p", help="Source package (default: workspace).")
@click.option(
    "--release", "-r", "releases", multiple=True, help="Release(s) (default: all configured)."
)
@click.option(
    "--lp", "lp_bug", type=click.IntRange(min=1), help="Launchpad bug (default: workspace)."
)
@click.option("--owner", help="Launchpad person or team owning the PPAs.")
@click.option("--dry-run", is_flag=True, help="Show what would be created or changed.")
@click.pass_context
def ppa_create(ctx, package, releases, lp_bug, owner, dry_run):
    """Create or reconcile release and proposed baseline PPAs for each release."""
    svc = _services(ctx)
    catalog = svc.catalog()
    ws = Workspace.discover(svc.cwd, catalog)
    if ws and not dry_run:
        ws = _lock_workspace(ctx, ws, catalog)
    pkg = resolve_package(package, ws)
    bug = resolve_lp_bug(lp_bug, ws)
    selected = resolve_releases(releases, ws, catalog)
    require_tools(svc.runner, ["ppa"])
    lp = svc.launchpad()
    own = resolve_owner(owner, ws, infer=lp.current_user)
    if not lp.person_exists(own.value):
        raise ValidationError(f"Launchpad person or team '{own.value}' does not exist")

    _heading("Testing PPAs")
    _field("package", pkg.value, pkg.origin)
    _field("lp bug", bug.value, bug.origin)
    _field("owner", own.value, own.origin)
    _field(
        "releases",
        ", ".join(s.release.codename for s in selected),
        "--release" if releases else "workspace",
    )
    for s in selected:
        info = catalog.get(s.release.codename)
        if info and not catalog.is_sru_target(info):
            click.secho(
                f"  warning: {info.describe(catalog.today)} no longer accepts SRUs", fg="yellow"
            )
        if ws and not s.in_workspace:
            click.secho(
                f"  note: {s.release.codename} is not a workspace release; not recorded",
                fg="yellow",
            )
    click.echo()

    provisioner = PpaProvisioner(lp, PpaDevTools(svc.runner, lp.credentials_text))
    outcomes = []
    for s in selected:
        for target in build_targets(own.value, bug.value, pkg.value, s.release.codename):
            outcome = provisioner.ensure(target, dry_run)
            _print_outcome(outcome)
            outcomes.append((s, outcome))

    if ws and not dry_run:
        _record_ppas(ws, pkg, bug, own, outcomes)
    failed = sum(1 for _, o in outcomes if not o.status.ok)
    if failed:
        click.echo("\nRerun 'sru ppa create' to retry; existing PPAs are reused.", err=True)
    _exit_for(failed, len(outcomes))


def _record_ppas(ws: Workspace, pkg, bug, own, outcomes) -> None:
    cfg = ws.config
    updated = cfg
    if own.origin == "Launchpad login" and cfg.owner is None:
        updated = replace(updated, owner=own.value)
        click.echo(f"\nRecorded launchpad.owner = {own.value} (from your Launchpad login).")
    if _differs(pkg, cfg.package) or _differs(bug, cfg.lp_bug) or _differs(own, cfg.owner):
        click.echo(
            "\nPPAs not recorded in .sru.toml because CLI options overrode the workspace "
            "configuration."
        )
    else:
        ppas = {k: dict(v) for k, v in cfg.ppas.items()}
        for s, o in outcomes:
            if s.in_workspace and o.status.ok:
                ppas.setdefault(o.target.codename, {})[o.target.baseline] = o.target.address
        updated = replace(updated, ppas=ppas)
    if updated != cfg:
        write_config(ws.config_path, updated)


@ppa.command("upload")
@click.argument("changes", type=click.Path(path_type=Path))
@click.option(
    "--baseline",
    type=click.Choice(["both", "updates", "proposed"]),
    default="both",
    show_default=True,
    help="Which testing PPA(s) to upload to.",
)
@click.option(
    "--lp", "lp_bug", type=click.IntRange(min=1), help="Launchpad bug (default: workspace)."
)
@click.option("--release", "-r", help="Confirm the target release (must agree with Distribution).")
@click.option("--owner", help="Launchpad owner of the PPAs (default: workspace).")
@click.option("--force", is_flag=True, help="Upload even if sru already uploaded this file there.")
@click.option("--dry-run", is_flag=True, help="Validate and show the dput commands only.")
@click.pass_context
def ppa_upload(ctx, changes, baseline, lp_bug, release, owner, force, dry_run):
    """Upload a signed source .changes file to the matching testing PPAs."""
    svc = _services(ctx)
    catalog = svc.catalog()
    ws = Workspace.require(svc.cwd, catalog)
    if not dry_run:
        ws = _lock_workspace(ctx, ws, catalog)
    changes_path = changes if changes.is_absolute() else svc.cwd / changes
    if not changes_path.is_file():
        raise ValidationError(f"{changes} is not a file")
    plan = plan_upload(changes_path, ws, select_baselines(baseline), lp_bug, release, owner)
    require_tools(svc.runner, ["dput"])

    _heading("Upload")
    _field("changes", changes_path)
    _field("source", f"{plan.changes.source} {plan.changes.version}", "Source/Version")
    _field("release", plan.release.codename, f"Distribution: {plan.changes.distribution}")
    _field("lp bug", plan.lp_bug.value, plan.lp_bug.origin)
    _field("owner", plan.owner.value, plan.owner.origin)
    check_targets(plan, svc.launchpad())
    click.echo()

    results = execute_upload(
        plan, svc.runner, UploadLedger(ws.root / LEDGER_RELPATH), dry_run, force
    )
    for r in results:
        colour = "red" if r.status is UploadStatus.FAILED else None
        click.echo(
            f"  {r.target.baseline:<9} "
            + click.style(f"{r.status.value:<9}", fg=colour)
            + f" {r.target.address}"
        )
        if r.message:
            click.echo(f"  {'':<9} {r.message}")

    uploaded = [r for r in results if r.status is UploadStatus.UPLOADED]
    failed = [r for r in results if r.status is UploadStatus.FAILED]
    if uploaded:
        click.echo(
            "\nLaunchpad received the upload(s). It will accept or reject them by e-mail, and "
            "builds happen afterwards; a successful upload does not mean the package built."
        )
        for r in uploaded:
            click.echo(f"  {r.target.web_url}/+packages")
    if failed:
        if len(failed) < len(results):
            click.secho("\nPartial success: some uploads failed.", fg="yellow", err=True)
        for r in failed:
            click.echo(
                f"Retry with: sru ppa upload {changes} --baseline {r.target.baseline}", err=True
            )
    _exit_for(len(failed), len(results))


@ppa.command("clean")
@click.option("--package", "-p", help="Source package (default: workspace).")
@click.option(
    "--release", "-r", "releases", multiple=True, help="Release(s) (default: all configured)."
)
@click.option(
    "--lp", "lp_bug", type=click.IntRange(min=1), help="Launchpad bug (default: workspace)."
)
@click.option("--owner", help="Launchpad person or team owning the PPAs.")
@click.option("--dry-run", is_flag=True, help="Show what would be deleted without deleting.")
@click.pass_context
def ppa_clean(ctx, package, releases, lp_bug, owner, dry_run):
    """Remove release and proposed baseline PPAs for each release.
    
    This permanently deletes the PPAs from Launchpad. Use with caution.
    """
    svc = _services(ctx)
    catalog = svc.catalog()
    ws = Workspace.discover(svc.cwd, catalog)
    if ws and not dry_run:
        ws = _lock_workspace(ctx, ws, catalog)
    pkg = resolve_package(package, ws)
    bug = resolve_lp_bug(lp_bug, ws)
    selected = resolve_releases(releases, ws, catalog)
    require_tools(svc.runner, ["ppa"])
    lp = svc.launchpad()
    own = resolve_owner(owner, ws, infer=lp.current_user)
    if not lp.person_exists(own.value):
        raise ValidationError(f"Launchpad person or team '{own.value}' does not exist")

    _heading("Removing Testing PPAs")
    _field("package", pkg.value, pkg.origin)
    _field("lp bug", bug.value, bug.origin)
    _field("owner", own.value, own.origin)
    _field(
        "releases",
        ", ".join(s.release.codename for s in selected),
        "--release" if releases else "workspace",
    )
    if not dry_run:
        click.secho(
            "  WARNING: PPAs will be PERMANENTLY DELETED from Launchpad.",
            fg="red",
            bold=True,
        )
    click.echo()

    provisioner = PpaProvisioner(lp, PpaDevTools(svc.runner, lp.credentials_text))
    outcomes = []
    for s in selected:
        for target in build_targets(own.value, bug.value, pkg.value, s.release.codename):
            outcome = provisioner.destroy(target, dry_run)
            _print_outcome(outcome)
            outcomes.append((s, outcome))

    failed = sum(1 for _, o in outcomes if not o.status.ok)
    if failed:
        click.echo("\nSome PPAs could not be deleted. Rerun the command to retry.", err=True)
    _exit_for(failed, len(outcomes))


def main() -> None:
    cli(prog_name="sru")
