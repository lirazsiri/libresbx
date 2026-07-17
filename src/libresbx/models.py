"""Small immutable values passed between sandbox capabilities."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Protocol, runtime_checkable


class ProjectionMode(Enum):
    """Access granted to a projected host path."""

    READ_ONLY = "read-only"
    READ_WRITE = "read-write"


class ProjectionLayer(IntEnum):
    """Current projection precedence, from earliest to latest."""

    AGENT = 10
    TOOLCHAIN = 20
    ENVIRONMENT_PATH = 30
    COMMAND = 40
    USER_READ_WRITE = 50
    USER_READ_ONLY = 60
    HIDDEN = 70


class ExistenceBehavior(Enum):
    """How planning handles a projection whose source is absent."""

    OMIT = "omit"
    REQUIRE = "require"
    KEEP = "keep"


class CoverageBehavior(Enum):
    """Whether a projection already supplied by a broader root is omitted."""

    PRESERVE = "preserve"
    OMIT_IF_COVERED = "omit-if-covered"


@dataclass(frozen=True)
class ProjectionOrigin:
    """Diagnostic provenance that never controls planning behavior."""

    kind: str
    location: str | None = None
    position: int | None = None


@dataclass(frozen=True)
class ProjectionIntent:
    """A producer's request to expose one host path in the sandbox."""

    source: str
    destination: str
    mode: ProjectionMode
    layer: ProjectionLayer
    origin: ProjectionOrigin
    existence: ExistenceBehavior = ExistenceBehavior.OMIT
    coverage: CoverageBehavior = CoverageBehavior.PRESERVE


@dataclass(frozen=True)
class ProjectionPlan:
    """Normalized, ordered runtime projections and inert conflict diagnostics."""

    projections: tuple[ProjectionIntent, ...] = ()
    conflicts: tuple[tuple[ProjectionIntent, ProjectionIntent], ...] = ()


@dataclass(frozen=True)
class Invocation:
    """An exact command and the directory from which it is launched."""

    argv: tuple[str, ...]
    cwd: str

    def __post_init__(self) -> None:
        if not self.argv:
            raise ValueError("invocation argv must not be empty")
        if not os.path.isabs(self.cwd):
            raise ValueError("invocation cwd must be absolute")


@dataclass(frozen=True)
class IsolationPolicy:
    """Current user-selected isolation behavior."""

    network: bool = False
    ptrace: bool = False
    projections: tuple[ProjectionIntent, ...] = ()


@dataclass(frozen=True)
class CommandStagingRecipe:
    """Pure preview and acquisition recipe for command staging.

    ``invocation`` and ``projections`` are the exact intended post-staging
    values.  Acquisition can therefore realize this same recipe without
    inventing a second preview representation.
    """

    invocation: Invocation
    resolved_executable: str
    projections: tuple[ProjectionIntent, ...] = ()

    @property
    def requires_staging(self) -> bool:
        """Whether realizing this recipe requires its concrete projections."""

        return bool(self.projections)


@runtime_checkable
class CommandStagingLease(Protocol):
    """The acquired staging resource owned by the application run session."""

    @property
    def invocation(self) -> Invocation: ...

    @property
    def projections(self) -> tuple[ProjectionIntent, ...]: ...

    def close(self) -> None: ...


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
