"""Small immutable values passed between sandbox capabilities."""

from __future__ import annotations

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
