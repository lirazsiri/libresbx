"""Pure projection intents for supported direct Claude state."""

from __future__ import annotations

import os

from .models import (
    CoverageBehavior,
    ExistenceBehavior,
    Invocation,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)


CLAUDE_READ_ONLY_NAMES = (
    ".credentials.json",
    "settings.json",
    "CLAUDE.md",
    "statsig",
    "skills",
)


class ClaudeProjectionProducer:
    """Select the existing Claude paths used by a direct Claude command."""

    def intents(
        self,
        invocation: Invocation,
        *,
        home: str,
    ) -> tuple[ProjectionIntent, ...]:
        if "claude" not in os.path.basename(invocation.argv[0]):
            return ()

        state_root = os.path.join(home, ".claude")
        if not os.path.isdir(state_root):
            return ()

        candidates = (
            (
                os.path.join(
                    state_root,
                    "projects",
                    encode_project_path(invocation.cwd),
                ),
                ProjectionMode.READ_WRITE,
                os.path.isdir,
            ),
            (
                os.path.join(home, ".claude.json"),
                ProjectionMode.READ_WRITE,
                os.path.isfile,
            ),
            *(
                (
                    os.path.join(state_root, name),
                    ProjectionMode.READ_ONLY,
                    os.path.exists,
                )
                for name in CLAUDE_READ_ONLY_NAMES
            ),
        )
        return tuple(
            _intent(path, mode, position)
            for position, (path, mode, predicate) in enumerate(candidates)
            if predicate(path)
        )


def encode_project_path(path: str) -> str:
    """Encode a working directory using Claude Code's project-state naming."""

    return path.replace("/", "-").replace(".", "-")


def _intent(
    path: str,
    mode: ProjectionMode,
    position: int,
) -> ProjectionIntent:
    return ProjectionIntent(
        source=path,
        destination=path,
        mode=mode,
        layer=ProjectionLayer.AGENT,
        origin=ProjectionOrigin("claude", position=position),
        existence=ExistenceBehavior.OMIT,
        coverage=CoverageBehavior.PRESERVE,
    )
