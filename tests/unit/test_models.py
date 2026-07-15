from dataclasses import FrozenInstanceError

import pytest

from bwrapwrap.models import (
    CommandOutcome,
    CommandStagingRecipe,
    CoverageBehavior,
    ExistenceBehavior,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
    ProjectionPlan,
)


def intent(path, mode=ProjectionMode.READ_ONLY):
    return ProjectionIntent(
        source=str(path),
        destination=str(path),
        mode=mode,
        layer=ProjectionLayer.TOOLCHAIN,
        origin=ProjectionOrigin("test", location="fixture", position=3),
        existence=ExistenceBehavior.OMIT,
        coverage=CoverageBehavior.PRESERVE,
    )


def test_core_values_are_immutable_and_tuple_backed(tmp_path):
    invocation = Invocation(("echo", "hello world"), str(tmp_path))
    projection = intent(tmp_path)
    policy = IsolationPolicy(network=True, projections=(projection,))
    recipe = CommandStagingRecipe(invocation, "/usr/bin/echo", (projection,))

    assert recipe.invocation is invocation
    assert recipe.projections == (projection,)
    assert recipe.requires_staging
    assert policy.projections == (projection,)
    with pytest.raises(FrozenInstanceError):
        projection.source = "/changed"


def test_staging_recipe_is_the_exact_intended_rewrite_and_projection_preview(tmp_path):
    staged_executable = tmp_path / "sandbox-staging.known" / "agent"
    invocation = Invocation((str(staged_executable), "--version"), str(tmp_path))
    projection = intent(staged_executable.parent)

    recipe = CommandStagingRecipe(
        invocation=invocation,
        resolved_executable="/opt/agent/bin/agent",
        projections=(projection,),
    )

    assert recipe.invocation.argv == (str(staged_executable), "--version")
    assert recipe.resolved_executable == "/opt/agent/bin/agent"
    assert recipe.projections == (projection,)
    assert recipe.requires_staging


def test_staging_requirement_has_no_independent_contradictory_boolean(tmp_path):
    invocation = Invocation(("echo",), str(tmp_path))
    projection = intent(tmp_path)

    assert not CommandStagingRecipe(invocation, "/usr/bin/echo").requires_staging
    assert CommandStagingRecipe(
        invocation, "/usr/bin/echo", (projection,)
    ).requires_staging
    with pytest.raises(TypeError, match="requires_staging"):
        CommandStagingRecipe(
            invocation,
            "/usr/bin/echo",
            (),
            requires_staging=True,
        )
    with pytest.raises(TypeError, match="requires_staging"):
        CommandStagingRecipe(
            invocation,
            "/usr/bin/echo",
            (projection,),
            requires_staging=False,
        )


def test_invocation_requires_command_and_absolute_cwd(tmp_path):
    with pytest.raises(ValueError, match="argv"):
        Invocation((), str(tmp_path))
    with pytest.raises(ValueError, match="absolute"):
        Invocation(("echo",), "relative")


@pytest.mark.parametrize(
    ("returncode", "exit_code", "signal"),
    [(0, 0, None), (31, 31, None), (-9, None, 9)],
)
def test_command_outcome_preserves_normal_exit_and_signal(
    returncode, exit_code, signal
):
    outcome = CommandOutcome.from_returncode(returncode)
    assert (outcome.exit_code, outcome.signal) == (exit_code, signal)
    assert outcome.returncode == returncode


@pytest.mark.parametrize(
    "kwargs",
    [{}, {"exit_code": 0, "signal": 9}, {"exit_code": -1}, {"signal": 0}],
)
def test_command_outcome_rejects_ambiguous_or_invalid_values(kwargs):
    with pytest.raises(ValueError):
        CommandOutcome(**kwargs)


def test_projection_plan_keeps_planner_supplied_conflicts_as_inert_data(tmp_path):
    read_write = intent(tmp_path, ProjectionMode.READ_WRITE)
    read_only = intent(tmp_path, ProjectionMode.READ_ONLY)
    plan = ProjectionPlan(
        (read_write, read_only),
        ((read_write, read_only),),
    )

    assert plan.projections == (read_write, read_only)
    assert plan.conflicts == ((read_write, read_only),)


def test_projection_plan_does_not_infer_conflicts(tmp_path):
    read_write = intent(tmp_path, ProjectionMode.READ_WRITE)
    read_only = intent(tmp_path, ProjectionMode.READ_ONLY)

    assert ProjectionPlan((read_write, read_only)).conflicts == ()
