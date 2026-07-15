"""Concrete bubblewrap planning, presentation, and child execution."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Callable

from .models import (
    CommandOutcome,
    ExistenceBehavior,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionPlan,
)


STATIC_BWRAP_ARGS = (
    "--ro-bind", "/usr", "/usr",
    "--ro-bind", "/lib", "/lib",
    "--ro-bind", "/lib64", "/lib64",
    "--ro-bind", "/bin", "/bin",
    "--ro-bind", "/sbin", "/sbin",
    "--ro-bind", "/etc/alternatives", "/etc/alternatives",
    "--ro-bind", "/etc/fonts", "/etc/fonts",
    "--ro-bind", "/etc/ssl", "/etc/ssl",
    "--ro-bind", "/etc/ca-certificates", "/etc/ca-certificates",
    "--ro-bind-try", "/etc/resolv.conf", "/etc/resolv.conf",
    "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve",
    "--ro-bind-try", "/var/run/NetworkManager", "/var/run/NetworkManager",
    "--ro-bind-try", "/etc/hosts", "/etc/hosts",
    "--proc", "/proc",
    "--dev", "/dev",
    "--tmpfs", "/tmp",
)


@dataclass(frozen=True)
class BwrapPlan:
    """Exact immutable argv passed to bubblewrap."""

    argv: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.argv:
            raise ValueError("bwrap argv must not be empty")
        if not os.path.isabs(self.argv[0]):
            raise ValueError("bwrap executable must be an absolute path")

    @classmethod
    def build(
        cls,
        invocation: Invocation,
        policy: IsolationPolicy,
        projections: ProjectionPlan,
        *,
        home: str,
        sandbox_path: str,
        executable: str,
    ) -> "BwrapPlan":
        """Render supplied policy data without consulting or acquiring resources."""

        by_layer: dict[ProjectionLayer, list[ProjectionIntent]] = {
            layer: [] for layer in ProjectionLayer
        }
        for projection in projections.projections:
            by_layer[projection.layer].append(projection)

        argv = [executable, *STATIC_BWRAP_ARGS]
        if policy.ptrace:
            argv.extend(("--cap-add", "CAP_SYS_PTRACE"))
        argv.extend(
            (
                "--unshare-all",
                "--share-net" if policy.network else "--unshare-net",
                "--hostname",
                "sandbox",
                "--bind",
                invocation.cwd,
                invocation.cwd,
                "--chdir",
                invocation.cwd,
            )
        )

        _append_layers(argv, by_layer, ProjectionLayer.AGENT, ProjectionLayer.TOOLCHAIN)
        argv.extend(("--setenv", "HOME", home))
        _append_layers(
            argv,
            by_layer,
            ProjectionLayer.ENVIRONMENT_PATH,
            ProjectionLayer.COMMAND,
        )
        argv.extend(("--setenv", "PATH", sandbox_path))
        _append_layers(
            argv,
            by_layer,
            ProjectionLayer.USER_READ_WRITE,
            ProjectionLayer.USER_READ_ONLY,
            ProjectionLayer.HIDDEN,
        )
        argv.extend(invocation.argv)
        return cls(tuple(argv))


def format_dry_run(plan: BwrapPlan) -> str:
    """Reproduce the established, deliberately unquoted dry-run display."""

    return " ".join(plan.argv)


class BwrapSession:
    """Own one launched bubblewrap child and its normal completion outcome."""

    def __init__(
        self,
        plan: BwrapPlan,
        *,
        popen: Callable[..., subprocess.Popen] | None = None,
    ) -> None:
        if not os.path.isabs(plan.argv[0]):
            # Keep the subprocess boundary defensive even if a caller bypasses
            # BwrapPlan's normal construction.  The application runner owns
            # trusted helper resolution and must supply that absolute path.
            raise ValueError("bwrap executable must be an absolute path")
        start = subprocess.Popen if popen is None else popen
        self._process = start(plan.argv)
        self._outcome: CommandOutcome | None = None
        self._closed = False

    def wait(self) -> CommandOutcome:
        """Wait for the child and preserve exit or signal termination exactly."""

        if self._outcome is None:
            self._outcome = CommandOutcome.from_returncode(self._process.wait())
        return self._outcome

    def close(self) -> None:
        """Stop an unwaited child; repeated cleanup is harmless."""

        if self._closed:
            return
        if self._outcome is not None:
            self._closed = True
            return

        returncode = self._process.poll()
        if returncode is None:
            self._process.terminate()
            returncode = self._process.wait()

        # Do not mark the session closed until the child has been reaped and
        # its outcome recorded.  A terminate/wait failure remains visible and
        # leaves close() retryable.
        self._outcome = CommandOutcome.from_returncode(returncode)
        self._closed = True


def _append_layers(
    argv: list[str],
    by_layer: dict[ProjectionLayer, list[ProjectionIntent]],
    *layers: ProjectionLayer,
) -> None:
    for layer in layers:
        for projection in by_layer[layer]:
            argv.extend(_projection_args(projection))


def _projection_args(projection: ProjectionIntent) -> tuple[str, str, str]:
    optional = projection.existence is ExistenceBehavior.KEEP
    if projection.mode is ProjectionMode.READ_WRITE:
        operation = "--bind-try" if optional else "--bind"
    else:
        operation = "--ro-bind-try" if optional else "--ro-bind"
    return operation, projection.source, projection.destination
