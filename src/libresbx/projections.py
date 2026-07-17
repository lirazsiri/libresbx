"""Generic normalization and ordering for runtime filesystem projections."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import replace

from .errors import InfrastructureFailure, OutputStream
from .models import (
    CoverageBehavior,
    ExistenceBehavior,
    ProjectionIntent,
    ProjectionPlan,
)


class ProjectionPlanner:
    """Turn producer intents into a normalized, stable runtime plan.

    Origins are retained for diagnostics only.  All decisions are driven by
    explicit intent fields, so adding another producer cannot create a hidden
    producer-specific policy branch.
    """

    def __init__(
        self,
        cwd: str,
        *,
        covered_roots: Iterable[str] = (),
        path_exists: Callable[[str], bool] = os.path.exists,
    ) -> None:
        if not os.path.isabs(cwd):
            raise ValueError("projection cwd must be absolute")
        self._cwd = cwd
        roots = tuple(covered_roots)
        self._covered_roots = tuple(
            self.normalize_runtime_path(root) for root in roots
        )
        self._covered_destinations = tuple(
            self.normalize_destination_path(root) for root in roots
        )
        self._path_exists = path_exists

    def normalize_runtime_path(self, value: str) -> str:
        """Canonicalize a host runtime identity independently of config identity."""

        expanded = os.path.expanduser(value)
        if not os.path.isabs(expanded):
            expanded = os.path.join(self._cwd, expanded)
        return os.path.realpath(expanded)

    def normalize_destination_path(self, value: str) -> str:
        """Normalize a guest-visible path without following host symlinks."""

        expanded = os.path.expanduser(value)
        if not os.path.isabs(expanded):
            expanded = os.path.join(self._cwd, expanded)
        return os.path.normpath(expanded)

    def plan(self, intents: Iterable[ProjectionIntent]) -> ProjectionPlan:
        ordered = sorted(enumerate(intents), key=lambda item: (item[1].layer, item[0]))
        projections: list[ProjectionIntent] = []
        prior_by_destination: dict[str, ProjectionIntent] = {}
        conflicts: list[tuple[ProjectionIntent, ProjectionIntent]] = []
        for _, intent in ordered:
            source = self.normalize_runtime_path(intent.source)
            destination = self.normalize_destination_path(intent.destination)
            normalized = replace(intent, source=source, destination=destination)

            if not self._path_exists(source):
                if intent.existence is ExistenceBehavior.OMIT:
                    continue
                if intent.existence is ExistenceBehavior.REQUIRE:
                    raise InfrastructureFailure(
                        f"Required projection source does not exist: {source}",
                        stream=OutputStream.STDERR,
                    )

            if (
                intent.coverage is CoverageBehavior.OMIT_IF_COVERED
                and self._is_destination_covered(destination)
            ):
                continue
            previous = prior_by_destination.get(destination)
            if previous is not None and previous.mode is not normalized.mode:
                conflicts.append((previous, normalized))
            prior_by_destination[destination] = normalized
            projections.append(normalized)
        return ProjectionPlan(tuple(projections), tuple(conflicts))

    def is_covered(self, path: str) -> bool:
        """Return whether a canonical host identity is supplied by a covered root."""

        normalized = self.normalize_runtime_path(path)
        return any(_within(normalized, root) for root in self._covered_roots)

    def _is_destination_covered(self, path: str) -> bool:
        normalized = self.normalize_destination_path(path)
        return any(_within(normalized, root) for root in self._covered_destinations)


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False
