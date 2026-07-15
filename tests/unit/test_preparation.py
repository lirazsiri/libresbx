import os
from dataclasses import replace
from pathlib import Path

import pytest

from bwrapwrap.errors import InfrastructureFailure
from bwrapwrap.models import (
    CoverageBehavior,
    ExistenceBehavior,
    Invocation,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)
from bwrapwrap.preparation import CommandPreparer


def _executable(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o700)
    return path


def _preparer(tmp_path, command, **overrides):
    environment = {
        "PATH": str(command.parent),
        "TMPDIR": str(tmp_path / "staging"),
    }
    defaults = {
        "canonicalize": lambda path: path,
        "is_covered": lambda _path: False,
        "environment": environment,
        "token_factory": lambda: "preview-token",
    }
    defaults.update(overrides)
    return CommandPreparer(**defaults)


def test_preview_is_effect_free_and_returns_exact_intended_recipe(tmp_path):
    command = _executable(tmp_path / "commands" / "agent")
    staging_parent = tmp_path / "staging"
    staging_parent.mkdir()
    before = staging_parent.stat().st_mtime_ns
    effects = []
    preparer = _preparer(
        tmp_path,
        command,
        create_directory=lambda *_args: effects.append("directory"),
        copy_file=lambda *_args: effects.append("copy"),
        set_mode=lambda *_args: effects.append("chmod"),
        after_effect=lambda effect, _path: effects.append(effect),
    )
    invocation = Invocation(("agent", "argument with spaces", ""), str(tmp_path))

    recipe = preparer.preview(invocation)

    intended_directory = staging_parent / "sandbox-staging.preview-token"
    intended_command = intended_directory / "agent"
    assert recipe.resolved_executable == str(command)
    assert recipe.invocation == Invocation(
        (str(intended_command), "argument with spaces", ""), str(tmp_path)
    )
    assert len(recipe.projections) == 1
    projection = recipe.projections[0]
    assert (projection.source, projection.destination) == (
        str(intended_directory),
        str(intended_directory),
    )
    assert projection.mode is ProjectionMode.READ_ONLY
    assert projection.layer is ProjectionLayer.COMMAND
    assert effects == []
    assert not intended_directory.exists()
    assert staging_parent.stat().st_mtime_ns == before


def test_preview_uses_supplied_canonicalization_and_coverage(tmp_path):
    command = _executable(tmp_path / "commands" / "agent")
    canonical = tmp_path / "canonical" / "agent"
    seen = []
    preparer = _preparer(
        tmp_path,
        command,
        canonicalize=lambda path: seen.append(path) or str(canonical),
        is_covered=lambda path: path == str(canonical),
    )
    invocation = Invocation(("agent", "--version"), str(tmp_path))

    recipe = preparer.preview(invocation)

    assert seen == [str(command)]
    assert recipe.resolved_executable == str(canonical)
    assert recipe.invocation is invocation
    assert recipe.projections == ()


def test_preview_resolves_a_relative_executable_from_invocation_cwd(tmp_path):
    cwd = tmp_path / "project"
    command = _executable(cwd / "tools" / "agent")
    preparer = CommandPreparer(
        canonicalize=lambda path: path,
        is_covered=lambda _path: True,
        environment={"PATH": "/usr/bin:/bin"},
    )
    invocation = Invocation(("tools/agent",), str(cwd))

    recipe = preparer.preview(invocation)

    assert recipe.resolved_executable == str(command)
    assert recipe.invocation is invocation


def test_missing_command_is_inert_in_preview_and_rejected_on_acquire(tmp_path):
    invocation = Invocation(("absent-agent",), str(tmp_path))
    preparer = CommandPreparer(
        canonicalize=lambda path: path,
        is_covered=lambda _path: False,
        environment={"PATH": str(tmp_path / "empty")},
        token_factory=lambda: "unused",
    )

    recipe = preparer.preview(invocation)

    assert recipe.invocation is invocation
    assert recipe.resolved_executable == ""
    assert recipe.projections == ()
    with pytest.raises(InfrastructureFailure) as caught:
        preparer.acquire(recipe)
    assert caught.value.message == (
        "Error: 'absent-agent' is not an executable command or file."
    )


def test_unstaged_acquisition_has_no_filesystem_lifecycle(tmp_path):
    command = _executable(tmp_path / "commands" / "agent")
    removed = []
    preparer = _preparer(
        tmp_path,
        command,
        is_covered=lambda _path: True,
        remove_directory=removed.append,
    )
    recipe = preparer.preview(Invocation(("agent",), str(tmp_path)))

    lease = preparer.acquire(recipe)
    lease.close()
    lease.close()

    assert lease.invocation == recipe.invocation
    assert lease.projections == ()
    assert removed == []


def test_default_temporary_root_selection_does_not_probe_the_filesystem(tmp_path):
    command = _executable(tmp_path / "commands" / "agent")
    environment = {"PATH": str(command.parent), "TEMP": str(tmp_path / "chosen")}
    preparer = CommandPreparer(
        canonicalize=lambda path: path,
        is_covered=lambda _path: False,
        environment=environment,
        token_factory=lambda: "known",
    )

    recipe = preparer.preview(Invocation(("agent",), str(tmp_path)))

    assert recipe.projections[0].source == os.path.join(
        environment["TEMP"], "sandbox-staging.known"
    )
    assert not Path(environment["TEMP"]).exists()


def test_acquire_rejects_parent_traversal_staged_executable_before_effects(tmp_path):
    command = _executable(tmp_path / "commands" / "agent")
    effects = []
    preparer = _preparer(
        tmp_path,
        command,
        create_directory=lambda *_args: effects.append("directory"),
        copy_file=lambda *_args: effects.append("copy"),
        set_mode=lambda *_args: effects.append("chmod"),
    )
    recipe = preparer.preview(Invocation(("agent",), str(tmp_path)))
    source = recipe.projections[0].source
    forged = replace(
        recipe,
        invocation=Invocation((os.path.join(source, "..", "victim"),), str(tmp_path)),
    )

    with pytest.raises(InfrastructureFailure, match="invalid command-staging recipe"):
        preparer.acquire(forged)

    assert effects == []


@pytest.mark.parametrize(
    "forge",
    [
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                invocation=Invocation(
                    (os.path.join(projection.source, "nested", "agent"),),
                    recipe.invocation.cwd,
                ),
            ),
            id="staged-executable-is-not-direct-child",
        ),
        pytest.param(
            lambda recipe, _projection: replace(
                recipe,
                invocation=Invocation(
                    (recipe.invocation.argv[0] + "-other",),
                    recipe.invocation.cwd,
                ),
            ),
            id="staged-basename-does-not-match-resolved-basename",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                projections=(
                    replace(projection, destination=projection.source + "-other"),
                ),
            ),
            id="destination",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                projections=(
                    replace(projection, mode=ProjectionMode.READ_WRITE),
                ),
            ),
            id="mode",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                projections=(
                    replace(projection, layer=ProjectionLayer.AGENT),
                ),
            ),
            id="layer",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                projections=(
                    replace(
                        projection,
                        origin=ProjectionOrigin("command-staging", position=0),
                    ),
                ),
            ),
            id="origin",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                projections=(
                    replace(projection, existence=ExistenceBehavior.OMIT),
                ),
            ),
            id="existence",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe,
                projections=(
                    replace(
                        projection,
                        coverage=CoverageBehavior.OMIT_IF_COVERED,
                    ),
                ),
            ),
            id="coverage",
        ),
        pytest.param(
            lambda recipe, projection: replace(
                recipe, projections=(projection, projection)
            ),
            id="projection-count",
        ),
    ],
)
def test_acquire_rejects_forged_staging_contract_before_effects(tmp_path, forge):
    command = _executable(tmp_path / "commands" / "agent")
    effects = []
    preparer = _preparer(
        tmp_path,
        command,
        create_directory=lambda *_args: effects.append("directory"),
        copy_file=lambda *_args: effects.append("copy"),
        set_mode=lambda *_args: effects.append("chmod"),
    )
    recipe = preparer.preview(Invocation(("agent",), str(tmp_path)))
    forged = forge(recipe, recipe.projections[0])

    with pytest.raises(InfrastructureFailure, match="invalid command-staging recipe"):
        preparer.acquire(forged)

    assert effects == []
