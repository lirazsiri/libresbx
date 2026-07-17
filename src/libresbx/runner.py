"""Application lifecycle for one concrete bubblewrap run."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .bwrap_backend import BwrapPlan, BwrapSession, format_dry_run
from .claude import ClaudeProjectionProducer
from .errors import InfrastructureFailure
from .models import (
    CommandOutcome,
    CommandStagingLease,
    CoverageBehavior,
    ExistenceBehavior,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)
from .preparation import CommandPreparer
from .projections import ProjectionPlanner


DEFAULT_BWRAP_CANDIDATES = ("/usr/bin/bwrap", "/bin/bwrap")
STATIC_COVERED_ROOTS = ("/usr", "/lib", "/lib64", "/bin", "/sbin")


@dataclass(frozen=True)
class RunResult:
    """The plan and user-facing result of a dry or executed run."""

    plan: BwrapPlan
    outcome: CommandOutcome | None = None
    presentation: str | None = None
    notices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.outcome is None) == (self.presentation is None):
            raise ValueError("exactly one of outcome or presentation is required")


@dataclass(frozen=True)
class RunSessionDependencies:
    """Explicit fixture seam for launcher/session substitution.

    Production callers omit this value.  In particular, no environment key or
    ``PATH`` entry can select the bubblewrap launcher; characterization tests
    must inject their recorder deliberately through this object.
    """

    bwrap_executable: str | None = None
    bwrap_candidates: tuple[str, ...] = DEFAULT_BWRAP_CANDIDATES
    session_factory: Callable[[BwrapPlan], BwrapSession] | None = None


def resolve_bwrap_executable(
    executable: str | None = None,
    *,
    candidates: Sequence[str] = DEFAULT_BWRAP_CANDIDATES,
    is_file: Callable[[str], bool] = os.path.isfile,
    is_executable: Callable[[str, int], bool] = os.access,
) -> str:
    """Select a validated absolute host helper without consulting ``PATH``.

    An explicitly supplied path is the caller's trust decision.  Otherwise
    only the fixed host locations are considered.  A relative candidate is
    never accepted or passed to a subprocess.
    """

    if executable is not None:
        if not os.path.isabs(executable):
            raise InfrastructureFailure(
                "Error: bwrap executable must be a trusted absolute path."
            )
        choices: Sequence[str] = (executable,)
    else:
        choices = candidates

    for candidate in choices:
        if not os.path.isabs(candidate):
            continue
        if is_file(candidate) and is_executable(candidate, os.X_OK):
            return candidate

    if executable is not None:
        raise InfrastructureFailure(
            f"Error: bwrap executable is unavailable or not executable: {executable}"
        )
    raise InfrastructureFailure(
        "Error: bubblewrap is not installed. Run: sudo apt install bubblewrap"
    )


def map_infrastructure_failure(operation: str, error: Exception) -> InfrastructureFailure:
    """Map one concrete external-operation boundary to a handled failure."""

    if isinstance(error, InfrastructureFailure):
        return error
    return InfrastructureFailure(f"Error: {operation}: {error}")


class RunSession:
    """Plan, acquire, execute, and close one concrete bubblewrap invocation.

    Projection planning and command preview are pure.  Execution owns exactly
    one command-staging lease and one bubblewrap child; they are closed in
    reverse acquisition order.
    """

    @classmethod
    def from_environment(
        cls,
        invocation: Invocation,
        policy: IsolationPolicy,
        *,
        environment: Mapping[str, str] | None = None,
        dependencies: RunSessionDependencies | None = None,
        notices: Iterable[str] = (),
    ) -> "RunSession":
        """Prepare legacy toolchain and ``PATH`` behavior from raw inputs.

        This is the CLI-facing construction path.  It snapshots the invocation
        environment, creates the sole projection planner, and uses that planner
        for coverage, normalization, command staging, and external ``PATH``
        projections.
        """

        snapshot = dict(os.environ if environment is None else environment)
        home = snapshot.get("HOME")
        if home is None:
            home = str(Path.home())
        toolchain, toolchain_roots = _toolchain_intents(home)
        covered_roots = (
            *STATIC_COVERED_ROOTS,
            invocation.cwd,
            *toolchain_roots,
            os.path.join(home, ".claude"),
        )
        planner = ProjectionPlanner(invocation.cwd, covered_roots=covered_roots)
        environment_path, sandbox_path = _environment_path_intents(
            invocation,
            home,
            snapshot,
            planner,
        )
        preparer = CommandPreparer(
            canonicalize=planner.normalize_runtime_path,
            is_covered=planner.is_covered,
            environment=snapshot,
        )
        selected = dependencies or RunSessionDependencies()
        return cls(
            invocation,
            policy,
            home=home,
            sandbox_path=sandbox_path,
            environment=snapshot,
            bwrap_executable=selected.bwrap_executable,
            bwrap_candidates=selected.bwrap_candidates,
            planner=planner,
            preparer=preparer,
            session_factory=selected.session_factory,
            notices=notices,
            environment_projections=(*toolchain, *environment_path),
        )

    def __init__(
        self,
        invocation: Invocation,
        policy: IsolationPolicy,
        *,
        home: str,
        sandbox_path: str,
        covered_roots: Iterable[str] = (),
        environment: Mapping[str, str] | None = None,
        bwrap_executable: str | None = None,
        bwrap_candidates: Sequence[str] = DEFAULT_BWRAP_CANDIDATES,
        planner: ProjectionPlanner | None = None,
        preparer: CommandPreparer | None = None,
        claude_producer: ClaudeProjectionProducer | None = None,
        session_factory: Callable[[BwrapPlan], BwrapSession] | None = None,
        notices: Iterable[str] = (),
        environment_projections: Iterable[ProjectionIntent] = (),
    ) -> None:
        self._invocation = invocation
        self._policy = policy
        self._home = home
        self._sandbox_path = sandbox_path
        self._bwrap_executable = resolve_bwrap_executable(
            bwrap_executable,
            candidates=bwrap_candidates,
        )
        self._planner = planner or ProjectionPlanner(
            invocation.cwd,
            covered_roots=covered_roots,
        )
        self._preparer = preparer or CommandPreparer(
            canonicalize=self._planner.normalize_runtime_path,
            is_covered=self._planner.is_covered,
            environment=environment,
        )
        self._claude = claude_producer or ClaudeProjectionProducer()
        self._session_factory = session_factory or BwrapSession
        self._notices = tuple(notices)
        self._environment_projections = tuple(environment_projections)
        self._staging: CommandStagingLease | None = None
        self._backend: BwrapSession | None = None
        self._execution_started = False

    def dry_run(self) -> RunResult:
        """Format the intended plan without acquiring or starting anything."""

        recipe = self._preparer.preview(self._invocation)
        plan = self._build_plan(recipe.invocation, recipe.projections)
        return RunResult(
            plan=plan,
            presentation=format_dry_run(plan),
            notices=self._notices,
        )

    def execute(self) -> RunResult:
        """Acquire staging, run bubblewrap, and release both resources."""

        if self._execution_started:
            raise RuntimeError("run session execution has already started")
        self._execution_started = True

        recipe = self._preparer.preview(self._invocation)
        try:
            # Acquisition is responsible for rolling back faults before it can
            # return.  Register its lease immediately, before the next effect.
            self._staging = self._preparer.acquire(recipe)
            plan = self._build_plan(
                self._staging.invocation,
                self._staging.projections,
            )
            try:
                self._backend = self._session_factory(plan)
            except InfrastructureFailure:
                raise
            except Exception as error:
                raise map_infrastructure_failure(
                    "failed to start bubblewrap", error
                ) from error
            try:
                outcome = self._backend.wait()
            except InfrastructureFailure:
                raise
            except Exception as error:
                raise map_infrastructure_failure(
                    "bubblewrap execution failed", error
                ) from error
            result = RunResult(
                plan=plan,
                outcome=outcome,
                notices=self._notices,
            )
        except BaseException as primary:
            try:
                self.close()
            except BaseException as cleanup:
                # Keep the operation failure primary while retaining the
                # cleanup failure as actionable chained context.
                raise primary from cleanup
            raise
        else:
            self.close()
            return result

    def close(self) -> None:
        """Close backend then staging; every successfully closed owner is inert."""

        backend = self._backend
        if backend is not None:
            try:
                backend.close()
            except InfrastructureFailure:
                raise
            except Exception as error:
                raise map_infrastructure_failure(
                    "failed to close bubblewrap", error
                ) from error
            else:
                self._backend = None

        staging = self._staging
        if staging is not None:
            staging.close()
            self._staging = None

    def _build_plan(
        self,
        invocation: Invocation,
        staging: tuple[ProjectionIntent, ...],
    ) -> BwrapPlan:
        claude = self._claude.intents(self._invocation, home=self._home)
        projections = self._planner.plan(
            (
                *self._policy.projections,
                *claude,
                *self._environment_projections,
                *staging,
            )
        )
        return BwrapPlan.build(
            invocation,
            self._policy,
            projections,
            home=self._home,
            sandbox_path=self._sandbox_path,
            executable=self._bwrap_executable,
        )


def _toolchain_intents(
    home: str,
) -> tuple[tuple[ProjectionIntent, ...], tuple[str, ...]]:
    intents = []
    roots = []
    for position, name in enumerate((".cargo", ".rustup")):
        path = os.path.join(home, name)
        if not os.path.isdir(path):
            continue
        roots.append(path)
        intents.append(
            ProjectionIntent(
                source=path,
                destination=path,
                mode=ProjectionMode.READ_ONLY,
                layer=ProjectionLayer.TOOLCHAIN,
                origin=ProjectionOrigin("toolchain", position=position),
                existence=ExistenceBehavior.OMIT,
                coverage=CoverageBehavior.PRESERVE,
            )
        )
    return tuple(intents), tuple(roots)


def _environment_path_intents(
    invocation: Invocation,
    home: str,
    environment: Mapping[str, str],
    planner: ProjectionPlanner,
) -> tuple[tuple[ProjectionIntent, ...], str]:
    sandbox_entries = [
        os.path.join(invocation.cwd, "bin"),
        os.path.join(home, ".cargo", "bin"),
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    intents = []
    seen = set()
    for position, value in enumerate(environment.get("PATH", "").split(os.pathsep)):
        try:
            normalized = planner.normalize_runtime_path(value)
        except (OSError, ValueError):
            continue
        if not normalized or not os.path.isdir(normalized) or normalized in seen:
            continue
        seen.add(normalized)
        if planner.is_covered(normalized):
            continue
        intents.append(
            ProjectionIntent(
                source=normalized,
                destination=normalized,
                mode=ProjectionMode.READ_ONLY,
                layer=ProjectionLayer.ENVIRONMENT_PATH,
                origin=ProjectionOrigin("environment-path", position=position),
                existence=ExistenceBehavior.KEEP,
                coverage=CoverageBehavior.PRESERVE,
            )
        )
        sandbox_entries.append(normalized)
    return tuple(intents), os.pathsep.join(sandbox_entries)
