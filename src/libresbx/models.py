"""Small immutable values passed between sandbox capabilities."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum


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


@dataclass(frozen=True)
class SyncHookSource:
    """One hook-affecting configuration directive's provenance."""

    config_path: str
    config_line: int

    def __post_init__(self) -> None:
        if not os.path.isabs(self.config_path):
            raise ValueError("sync hook config path must be absolute")
        if self.config_line <= 0:
            raise ValueError("sync hook config line must be positive")


@dataclass(frozen=True)
class SyncHook:
    """One effective trusted host hook with configuration provenance."""

    name: str
    executable: str
    config_path: str
    config_line: int

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("sync hook name must not be empty")
        if not os.path.isabs(self.executable):
            raise ValueError("sync hook executable must be absolute")
        if not os.path.isabs(self.config_path):
            raise ValueError("sync hook config path must be absolute")
        if self.config_line <= 0:
            raise ValueError("sync hook config line must be positive")


@dataclass(frozen=True)
class SyncHookDriverBinding:
    """Pre-admitted synchronous guest-exec materializer for one target."""

    materialize_guest_exec: Callable[[str], str]


@dataclass(frozen=True)
class SyncHookOutcome:
    """Bounded facts from one hook that was actually started."""

    hook: SyncHook
    command: CommandOutcome
    stdout: bytes = b""
    stderr: bytes = b""
    diagnostic_overflow: bool = False

    @property
    def succeeded(self) -> bool:
        return (
            self.command.exit_code == 0
            and not self.diagnostic_overflow
        )


@dataclass(frozen=True)
class SyncHooksOutcome:
    """Ordered hook facts, including pre-start and post-start failure state."""

    hooks: tuple[SyncHookOutcome, ...] = ()
    failure: str | None = None
    host_may_have_changed: bool = False
    cleanup_failed: bool = False

    def __post_init__(self) -> None:
        if self.hooks and not self.host_may_have_changed:
            raise ValueError("started sync hooks may have changed host state")
        if any(not hook.succeeded for hook in self.hooks) and self.failure is None:
            raise ValueError("a failed sync hook requires a failure description")

    @property
    def succeeded(self) -> bool:
        return self.failure is None and all(hook.succeeded for hook in self.hooks)
