"""Small immutable values passed between sandbox capabilities."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class ProjectionMode(Enum):
    """Access granted to a projected host path."""

    READ_ONLY = "read-only"
    READ_WRITE = "read-write"


@dataclass(frozen=True)
class CommandOutcome:
    """A normal workload completion, including signal termination."""

    exit_code: int | None = None
    signal: int | None = None

    def __post_init__(self) -> None:
        if (self.exit_code is None) == (self.signal is None):
            raise ValueError("exactly one of exit_code or signal is required")
        if self.exit_code is not None and self.exit_code < 0:
            raise ValueError("exit_code must not be negative")
        if self.signal is not None and self.signal <= 0:
            raise ValueError("signal must be positive")

    @classmethod
    def from_returncode(cls, returncode: int) -> "CommandOutcome":
        if returncode < 0:
            return cls(signal=-returncode)
        return cls(exit_code=returncode)

    @property
    def returncode(self) -> int:
        if self.signal is not None:
            return -self.signal
        assert self.exit_code is not None
        return self.exit_code


class SyncReason(str, Enum):
    """A fixed boundary that requested synchronization."""

    EXPLICIT = "explicit"
    POST_RUN = "post-run"
    POST_EXEC = "post-exec"
    PRE_STOP = "pre-stop"
    PRE_REMOVE = "pre-remove"


class PreparationState(str, Enum):
    """Whether a driver session is ready for synchronization."""

    READY = "ready"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class PreparationOutcome:
    """One driver preparation fact."""

    state: PreparationState
    message: str = ""

    @property
    def succeeded(self) -> bool:
        return self.state is PreparationState.READY


class SyncStepState(str, Enum):
    """Truthful completion state for one ordered synchronization step."""

    COMPLETED = "completed"
    FAILED = "failed"
    PARTIAL = "partial"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class SyncStepOutcome:
    """One built-in or external synchronization step."""

    name: str
    state: SyncStepState
    message: str = ""
    stdout: bytes = b""
    stderr: bytes = b""
    returncode: int | None = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("sync step name must not be empty")
        if self.state in {SyncStepState.COMPLETED, SyncStepState.SKIPPED}:
            if self.returncode not in {None, 0}:
                raise ValueError(
                    "successful or skipped step cannot have a failure status"
                )

    @property
    def succeeded(self) -> bool:
        return self.state is SyncStepState.COMPLETED

    @property
    def host_may_have_changed(self) -> bool:
        return self.state is SyncStepState.PARTIAL


class RestorationState(str, Enum):
    """Whether a prepared driver session was restored."""

    NOT_REQUIRED = "not-required"
    RESTORED = "restored"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class RestorationOutcome:
    """One attempted or unnecessary restoration fact."""

    state: RestorationState
    message: str = ""

    @property
    def succeeded(self) -> bool:
        return self.state in {
            RestorationState.NOT_REQUIRED,
            RestorationState.RESTORED,
        }


@dataclass(frozen=True)
class ManagedSyncTarget:
    """Driver-neutral identity and roots for one durable managed target."""

    name: str
    source_root: str
    guest_workspace: str

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("managed sync target name must not be empty")
        if not os.path.isabs(self.source_root):
            raise ValueError("managed sync target source_root must be absolute")
        if not os.path.isabs(self.guest_workspace):
            raise ValueError("managed sync target guest_workspace must be absolute")


@dataclass(frozen=True)
class TargetSyncOutcome:
    """All immutable facts for one selected target."""

    target: ManagedSyncTarget
    preparation: PreparationOutcome
    steps: tuple[SyncStepOutcome, ...]
    restoration: RestorationOutcome

    @property
    def converged(self) -> bool:
        return (
            self.preparation.succeeded
            and bool(self.steps)
            and all(step.succeeded for step in self.steps)
            and self.restoration.succeeded
        )


@dataclass(frozen=True)
class AggregateSyncOutcome:
    """Ordered synchronization facts for one requested boundary."""

    reason: SyncReason
    targets: tuple[TargetSyncOutcome, ...]

    @property
    def converged(self) -> bool:
        return bool(self.targets) and all(target.converged for target in self.targets)


@dataclass(frozen=True)
class GuestExecutionOutcome:
    """Bounded guest command output returned by a prepared session."""

    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""


class GitByteTransport(Protocol):
    """Bounded full-duplex byte seam used by the existing Git synchronizer."""

    def send(self, data: bytes) -> None: ...

    def receive(self, limit: int, timeout: float) -> bytes: ...

    def finish(self, timeout: float) -> GuestExecutionOutcome: ...

    def close(self) -> None: ...


class PreparedSyncSession(Protocol):
    """Only provider capabilities needed by the fixed synchronization pipeline."""

    def inspect_writable_exposures(self) -> tuple[str, ...]: ...

    def prepare(self) -> PreparationOutcome: ...

    def restore(self) -> RestorationOutcome: ...

    def open_git_transport(self, argv: tuple[str, ...]) -> GitByteTransport: ...

    def execute_guest(
        self,
        argv: tuple[str, ...],
        *,
        stdin: bytes,
        timeout: float,
        output_limit: int,
    ) -> GuestExecutionOutcome: ...

    def copy_from_guest(
        self,
        guest_relative_path: str,
        host_path: str,
        *,
        max_bytes: int,
    ) -> None:
        """Copy a bounded file without following the final guest component."""
        ...

    def copy_to_guest(
        self,
        host_path: str,
        guest_relative_path: str,
        *,
        max_bytes: int,
    ) -> None:
        """Replace the final guest component through a sibling temporary file."""
        ...

    def remove_guest(self, guest_relative_path: str) -> None:
        """Remove the final guest component without following it."""
        ...
