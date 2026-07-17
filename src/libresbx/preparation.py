"""Pure command-staging previews and their concrete acquired resource."""

from __future__ import annotations

import os
import secrets
import shutil
from collections.abc import Callable, Mapping

from .errors import InfrastructureFailure
from .models import (
    CommandStagingLease,
    CommandStagingRecipe,
    CoverageBehavior,
    ExistenceBehavior,
    Invocation,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)


PathFunction = Callable[[str], str]
PathPredicate = Callable[[str], bool]
DirectoryCreator = Callable[[str, int], None]
FileCopier = Callable[[str, str], object]
ModeSetter = Callable[[str, int], None]
DirectoryRemover = Callable[[str], None]
EffectObserver = Callable[[str, str], None]
TokenFactory = Callable[[], str]


def _remove_directory(path: str) -> None:
    shutil.rmtree(path)


def _ignore_effect(_effect: str, _path: str) -> None:
    return None


class CommandPreparer:
    """Resolve an invocation and describe or acquire its executable staging.

    Runtime path canonicalization and coverage are supplied by the application
    planner.  This capability owns only command lookup and the staging effects.
    """

    def __init__(
        self,
        *,
        canonicalize: PathFunction,
        is_covered: PathPredicate,
        environment: Mapping[str, str] | None = None,
        token_factory: TokenFactory | None = None,
        create_directory: DirectoryCreator = os.mkdir,
        copy_file: FileCopier = shutil.copy2,
        set_mode: ModeSetter = os.chmod,
        remove_directory: DirectoryRemover = _remove_directory,
        after_effect: EffectObserver = _ignore_effect,
    ) -> None:
        self._canonicalize = canonicalize
        self._is_covered = is_covered
        self._environment = environment
        self._token_factory = token_factory or (lambda: secrets.token_hex(8))
        self._create_directory = create_directory
        self._copy_file = copy_file
        self._set_mode = set_mode
        self._remove_directory = remove_directory
        self._after_effect = after_effect

    def preview(self, invocation: Invocation) -> CommandStagingRecipe:
        """Return the exact intended invocation and projections without effects."""

        resolved = self._resolve(invocation)
        if resolved is None:
            return CommandStagingRecipe(invocation, "")
        if self._is_covered(resolved):
            return CommandStagingRecipe(invocation, resolved)

        staging_directory = os.path.join(
            self._temporary_root(),
            f"sandbox-staging.{self._token_factory()}",
        )
        staged_executable = os.path.join(
            staging_directory,
            os.path.basename(resolved),
        )
        rewritten = Invocation(
            (staged_executable, *invocation.argv[1:]),
            invocation.cwd,
        )
        projection = ProjectionIntent(
            source=staging_directory,
            destination=staging_directory,
            mode=ProjectionMode.READ_ONLY,
            layer=ProjectionLayer.COMMAND,
            origin=ProjectionOrigin("command-staging"),
            existence=ExistenceBehavior.KEEP,
            coverage=CoverageBehavior.PRESERVE,
        )
        return CommandStagingRecipe(rewritten, resolved, (projection,))

    def acquire(self, recipe: CommandStagingRecipe) -> CommandStagingLease:
        """Realize one previously previewed recipe and return its owner."""

        if not recipe.resolved_executable or not self._is_executable(
            recipe.resolved_executable
        ):
            command = recipe.invocation.argv[0]
            raise InfrastructureFailure(
                f"Error: '{command}' is not an executable command or file."
            )
        if not recipe.requires_staging:
            return _ConcreteStagingLease(
                recipe.invocation,
                recipe.projections,
                None,
                self._remove_directory,
            )

        staging_directory = _staging_directory(recipe)
        staged_executable = recipe.invocation.argv[0]
        directory_effected = False
        try:
            self._create_directory(staging_directory, 0o700)
            directory_effected = True
            self._after_effect("directory", staging_directory)

            self._copy_file(recipe.resolved_executable, staged_executable)
            self._after_effect("copy", staged_executable)

            self._set_mode(staged_executable, 0o755)
            self._after_effect("chmod", staged_executable)
        except Exception as error:
            if directory_effected:
                _suppress_cleanup(self._remove_directory, staging_directory)
            if isinstance(error, InfrastructureFailure):
                raise
            raise InfrastructureFailure(
                f"Error: failed to stage '{recipe.resolved_executable}': {error}"
            ) from error

        return _ConcreteStagingLease(
            recipe.invocation,
            recipe.projections,
            staging_directory,
            self._remove_directory,
        )

    def _resolve(self, invocation: Invocation) -> str | None:
        command = invocation.argv[0]
        environment = os.environ if self._environment is None else self._environment
        search_path = environment.get("PATH")
        candidate = command
        if os.sep in command and not os.path.isabs(command):
            candidate = os.path.join(invocation.cwd, command)
        found = shutil.which(candidate, path=search_path)
        if found is None:
            return None
        if not os.path.isabs(found):
            found = os.path.join(invocation.cwd, found)
        return self._canonicalize(found)

    def _temporary_root(self) -> str:
        environment = os.environ if self._environment is None else self._environment
        for name in ("TMPDIR", "TEMP", "TMP"):
            value = environment.get(name)
            if value:
                return value
        return "/tmp"

    @staticmethod
    def _is_executable(path: str) -> bool:
        return os.path.isfile(path) and os.access(path, os.X_OK)


class _ConcreteStagingLease:
    def __init__(
        self,
        invocation: Invocation,
        projections: tuple[ProjectionIntent, ...],
        staging_directory: str | None,
        remove_directory: DirectoryRemover,
    ) -> None:
        self._invocation = invocation
        self._projections = projections
        self._staging_directory = staging_directory
        self._remove_directory = remove_directory
        self._closed = False

    @property
    def invocation(self) -> Invocation:
        return self._invocation

    @property
    def projections(self) -> tuple[ProjectionIntent, ...]:
        return self._projections

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._staging_directory is not None:
            _suppress_cleanup(self._remove_directory, self._staging_directory)


def _staging_directory(recipe: CommandStagingRecipe) -> str:
    if len(recipe.projections) != 1:
        raise InfrastructureFailure("Error: invalid command-staging recipe.")
    projection = recipe.projections[0]
    staged_executable = recipe.invocation.argv[0]
    if (
        projection.source != projection.destination
        or projection.mode is not ProjectionMode.READ_ONLY
        or projection.layer is not ProjectionLayer.COMMAND
        or projection.origin != ProjectionOrigin("command-staging")
        or projection.existence is not ExistenceBehavior.KEEP
        or projection.coverage is not CoverageBehavior.PRESERVE
        or staged_executable
        != os.path.join(
            projection.source,
            os.path.basename(recipe.resolved_executable),
        )
    ):
        raise InfrastructureFailure("Error: invalid command-staging recipe.")
    return projection.source


def _suppress_cleanup(remove_directory: DirectoryRemover, path: str) -> None:
    try:
        remove_directory(path)
    except Exception:
        # Existing cleanup is best-effort.  The application must still be able
        # to close the same resource repeatedly after a cleanup failure.
        pass
