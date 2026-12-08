"""Creating testing PPAs and reconciling their configuration.

Desired state for every testing PPA:

* processors include every architecture the series offers on PPA builders,
  whether unrestricted or restricted;
* ``proposed`` baseline: main-archive dependency on the ``Proposed`` pocket;
* ``updates`` baseline: no main-archive override (Launchpad's default,
  ``Updates``), or an explicit ``Updates`` dependency.

If a restricted architecture (e.g. amd64v3) has not been granted to the PPA
by Launchpad admins, it will be listed as unavailable and the configuration
will be reported as a failure. Only Launchpad admins can enable restricted
processors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .errors import SruError
from .launchpad import (
    MAIN_ARCHIVE_COMPONENT,
    Architecture,
    LaunchpadClient,
    PpaState,
)
from .ppa_targets import PpaTarget
from .ppadevtools import EX_CANTCREAT, PpaDevTools
from .runner import format_command

DESIRED_POCKET = {"updates": "Updates", "proposed": "Proposed"}


class TargetStatus(Enum):
    CREATED = "created"
    RECONCILED = "reconciled"
    UNCHANGED = "already configured"
    PLANNED = "planned"
    FAILED = "failed"

    @property
    def ok(self) -> bool:
        return self is not TargetStatus.FAILED


@dataclass(frozen=True)
class ReconcilePlan:
    create: bool
    architectures: tuple[str, ...]
    set_architectures: bool
    remove_dependency: bool
    add_pocket: str | None
    unavailable: tuple[str, ...]

    @property
    def has_changes(self) -> bool:
        return (
            self.create or self.set_architectures or self.remove_dependency or bool(self.add_pocket)
        )


def _dependency_ok(baseline: str, state: PpaState) -> bool:
    dep = state.main_dependency
    if dep is None:
        return baseline == "updates"
    return dep.pocket == DESIRED_POCKET[baseline] and dep.component in (
        None,
        MAIN_ARCHIVE_COMPONENT,
    )


def plan_reconcile(
    target: PpaTarget, state: PpaState | None, available: list[Architecture]
) -> ReconcilePlan:
    pocket = "proposed" if target.baseline == "proposed" else None
    if state is None:
        return ReconcilePlan(
            create=True,
            architectures=tuple(a.name for a in available),
            set_architectures=False,
            remove_dependency=False,
            add_pocket=pocket,
            unavailable=tuple(a.name for a in available if a.restricted),
        )
    wanted = {a.name for a in available}
    unavailable = tuple(
        a.name for a in available if a.restricted and a.name not in state.enabled_restricted
    )
    missing = wanted - state.processors
    dep_ok = _dependency_ok(target.baseline, state)
    return ReconcilePlan(
        create=False,
        # setProcessors replaces the whole set; keep what is already enabled.
        architectures=tuple(sorted(wanted | state.processors)),
        set_architectures=bool(missing),
        remove_dependency=not dep_ok and state.main_dependency is not None,
        add_pocket=pocket if not dep_ok else None,
        unavailable=unavailable,
    )


def verify_state(target: PpaTarget, state: PpaState, available: list[Architecture]) -> list[str]:
    """Problems that remain with a PPA's configuration."""
    problems = []
    wanted = {a.name for a in available}
    missing = sorted(wanted - state.processors)
    if missing:
        problems.append(f"architectures not enabled: {', '.join(missing)}")
    if not _dependency_ok(target.baseline, state):
        dep = state.main_dependency
        actual = f"{dep.pocket} ({dep.component})" if dep else "default (Updates)"
        problems.append(
            f"main archive dependency is {actual}, expected {DESIRED_POCKET[target.baseline]}"
        )
    return problems


@dataclass
class TargetOutcome:
    target: PpaTarget
    status: TargetStatus
    architectures: tuple[str, ...] = ()
    unavailable: tuple[str, ...] = ()
    actions: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


class PpaProvisioner:
    def __init__(self, lp: LaunchpadClient, tools: PpaDevTools):
        self.lp = lp
        self.tools = tools
        self._arch_cache: dict[str, list[Architecture]] = {}

    def architectures(self, codename: str) -> list[Architecture]:
        if codename not in self._arch_cache:
            self._arch_cache[codename] = self.lp.ppa_architectures(codename)
        return self._arch_cache[codename]

    def _describe(self, target: PpaTarget, plan: ReconcilePlan) -> list[str]:
        actions = []
        if plan.create:
            actions.append(
                format_command(
                    self.tools.create_command(target, plan.architectures, plan.add_pocket)
                )
            )
            return actions
        if plan.set_architectures:
            actions.append(
                format_command(self.tools.set_architectures_command(target, plan.architectures))
            )
        if plan.remove_dependency:
            actions.append(f"remove main-archive dependency from {target.address} (launchpadlib)")
        if plan.add_pocket:
            actions.append(format_command(self.tools.set_pocket_command(target, plan.add_pocket)))
        return actions

    def ensure(self, target: PpaTarget, dry_run: bool = False) -> TargetOutcome:
        try:
            return self._ensure(target, dry_run)
        except SruError as e:
            return TargetOutcome(target, TargetStatus.FAILED, problems=[e.message])

    def _ensure(self, target: PpaTarget, dry_run: bool) -> TargetOutcome:
        available = self.architectures(target.codename)
        state = self.lp.get_ppa(target.owner, target.name)
        plan = plan_reconcile(target, state, available)
        outcome = TargetOutcome(
            target,
            TargetStatus.UNCHANGED,
            architectures=plan.architectures,
            unavailable=plan.unavailable,
            actions=self._describe(target, plan),
        )
        if dry_run:
            outcome.status = TargetStatus.PLANNED if plan.has_changes else TargetStatus.UNCHANGED
            return outcome
        if not plan.has_changes:
            return outcome

        created = False
        if plan.create:
            res = self.tools.run(
                self.tools.create_command(target, plan.architectures, plan.add_pocket)
            )
            created = res.ok
            if not res.ok and res.returncode != EX_CANTCREAT:
                outcome.problems.append(f"ppa create exited with {res.returncode}")
            state = self.lp.get_ppa(target.owner, target.name)
            if state is None:
                outcome.status = TargetStatus.FAILED
                return outcome
            # Finish anything a partly failed or pre-existing create left undone.
            plan = plan_reconcile(target, state, available)
            outcome.problems.clear()

        if plan.set_architectures:
            res = self.tools.run(self.tools.set_architectures_command(target, plan.architectures))
            if not res.ok:
                outcome.problems.append(f"ppa set --arches exited with {res.returncode}")
        if plan.remove_dependency:
            self.lp.remove_main_archive_dependency(target.owner, target.name)
        if plan.add_pocket:
            res = self.tools.run(self.tools.set_pocket_command(target, plan.add_pocket))
            if not res.ok:
                outcome.problems.append(f"ppa set --pocket exited with {res.returncode}")

        final = self.lp.get_ppa(target.owner, target.name)
        if final is None:
            outcome.problems.append("PPA disappeared during configuration")
        else:
            outcome.architectures = tuple(sorted(final.processors))
            outcome.problems.extend(verify_state(target, final, available))
        if outcome.problems:
            outcome.status = TargetStatus.FAILED
        else:
            outcome.status = TargetStatus.CREATED if created else TargetStatus.RECONCILED
        return outcome

    def destroy(self, target: PpaTarget, dry_run: bool = False) -> TargetOutcome:
        """Remove a PPA from Launchpad.
        
        Args:
            target: The PPA to destroy
            dry_run: If True, show what would be done without doing it
            
        Returns:
            TargetOutcome with status of the destruction attempt
        """
        try:
            return self._destroy(target, dry_run)
        except SruError as e:
            return TargetOutcome(target, TargetStatus.FAILED, problems=[e.message])

    def _destroy(self, target: PpaTarget, dry_run: bool) -> TargetOutcome:
        """Implementation of destroy operation."""
        state = self.lp.get_ppa(target.owner, target.name)
        
        outcome = TargetOutcome(
            target,
            TargetStatus.UNCHANGED,
            actions=[format_command(self.tools.destroy_command(target))],
        )
        
        if state is None:
            outcome.status = TargetStatus.UNCHANGED
            outcome.problems = ["PPA does not exist"]
            return outcome
        
        if dry_run:
            outcome.status = TargetStatus.PLANNED
            return outcome
        
        res = self.tools.run(self.tools.destroy_command(target))
        if not res.ok:
            outcome.status = TargetStatus.FAILED
            outcome.problems = [f"ppa destroy exited with {res.returncode}"]
            return outcome
        
        final = self.lp.get_ppa(target.owner, target.name)
        if final is not None:
            outcome.status = TargetStatus.FAILED
            outcome.problems = ["PPA still exists after destroy"]
        else:
            outcome.status = TargetStatus.UNCHANGED  # Destroyed
        
        return outcome
