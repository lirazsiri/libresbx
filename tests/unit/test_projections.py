from dataclasses import replace

import pytest

from bwrapwrap.errors import InfrastructureFailure, OutputStream
from bwrapwrap.models import (
    CoverageBehavior,
    ExistenceBehavior,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)
from bwrapwrap.projections import ProjectionPlanner


def make_intent(
    path,
    *,
    layer=ProjectionLayer.TOOLCHAIN,
    mode=ProjectionMode.READ_ONLY,
    kind="test",
    existence=ExistenceBehavior.OMIT,
    coverage=CoverageBehavior.PRESERVE,
    destination=None,
):
    return ProjectionIntent(
        source=str(path),
        destination=str(path if destination is None else destination),
        mode=mode,
        layer=layer,
        origin=ProjectionOrigin(kind),
        existence=existence,
        coverage=coverage,
    )


def test_planner_normalizes_runtime_paths_and_stably_orders_by_layer(tmp_path):
    early = tmp_path / "early"
    first_late = tmp_path / "late-one"
    second_late = tmp_path / "late-two"
    for path in (early, first_late, second_late):
        path.mkdir()
    intents = (
        make_intent(first_late, layer=ProjectionLayer.USER_READ_ONLY),
        make_intent("early/../early", layer=ProjectionLayer.AGENT),
        make_intent(second_late, layer=ProjectionLayer.USER_READ_ONLY),
    )

    plan = ProjectionPlanner(str(tmp_path)).plan(intents)

    assert tuple(item.source for item in plan.projections) == (
        str(early),
        str(first_late),
        str(second_late),
    )


def test_planner_canonicalizes_symlink_source_but_preserves_guest_destination(
    tmp_path, monkeypatch
):
    home = tmp_path / "symlink-home"
    external = tmp_path / "external" / "cargo"
    external.mkdir(parents=True)
    home.mkdir(exist_ok=True)
    (home / ".cargo").symlink_to(external, target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))
    intent = make_intent(
        "~/.cargo",
        destination="~/.cargo/../.cargo",
        existence=ExistenceBehavior.REQUIRE,
    )

    plan = ProjectionPlanner(str(tmp_path)).plan((intent,))

    assert plan.projections == (
        replace(intent, source=str(external), destination=str(home / ".cargo")),
    )


def test_distinct_guest_destinations_do_not_conflict_when_sources_canonicalize_equal(
    tmp_path,
):
    external = tmp_path / "external"
    alias = tmp_path / "alias"
    external.mkdir()
    alias.symlink_to(external, target_is_directory=True)
    through_alias = make_intent(
        alias,
        destination=alias,
        mode=ProjectionMode.READ_WRITE,
        layer=ProjectionLayer.USER_READ_WRITE,
    )
    through_target = make_intent(
        external,
        destination=external,
        mode=ProjectionMode.READ_ONLY,
        layer=ProjectionLayer.USER_READ_ONLY,
    )

    plan = ProjectionPlanner(str(tmp_path)).plan((through_target, through_alias))

    assert tuple(item.source for item in plan.projections) == (str(external),) * 2
    assert tuple(item.destination for item in plan.projections) == (
        str(alias),
        str(external),
    )
    assert plan.conflicts == ()


def test_planner_preserves_duplicates_and_read_write_conflicts(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    read_write = make_intent(
        shared,
        mode=ProjectionMode.READ_WRITE,
        layer=ProjectionLayer.USER_READ_WRITE,
    )
    duplicate = replace(read_write, origin=ProjectionOrigin("different producer"))
    read_only = make_intent(
        shared,
        mode=ProjectionMode.READ_ONLY,
        layer=ProjectionLayer.USER_READ_ONLY,
    )

    plan = ProjectionPlanner(str(tmp_path)).plan((read_only, read_write, duplicate))

    assert plan.projections == (read_write, duplicate, read_only)
    assert plan.conflicts[-1] == (duplicate, read_only)


def test_planner_computes_conflicts_after_normalization_and_omission(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    missing = tmp_path / "missing"
    read_write = make_intent(
        "shared/../shared",
        mode=ProjectionMode.READ_WRITE,
        layer=ProjectionLayer.USER_READ_WRITE,
    )
    omitted = make_intent(
        missing,
        mode=ProjectionMode.READ_ONLY,
        layer=ProjectionLayer.USER_READ_ONLY,
        destination=shared,
    )
    read_only = make_intent(
        shared,
        mode=ProjectionMode.READ_ONLY,
        layer=ProjectionLayer.USER_READ_ONLY,
    )

    plan = ProjectionPlanner(str(tmp_path)).plan((read_only, omitted, read_write))

    assert plan.projections == (
        replace(read_write, source=str(shared), destination=str(shared)),
        read_only,
    )
    assert plan.conflicts == ((plan.projections[0], read_only),)


def test_missing_behavior_is_explicit_and_origin_independent(tmp_path):
    missing = tmp_path / "missing"
    omit = make_intent(missing, kind="cli", existence=ExistenceBehavior.OMIT)
    keep = make_intent(missing, kind="config", existence=ExistenceBehavior.KEEP)
    required = make_intent(
        missing, kind="agent", existence=ExistenceBehavior.REQUIRE
    )
    planner = ProjectionPlanner(str(tmp_path))

    assert planner.plan((omit,)).projections == ()
    assert planner.plan((keep,)).projections == (keep,)
    with pytest.raises(InfrastructureFailure) as caught:
        planner.plan((required,))
    assert caught.value.stream is OutputStream.STDERR
    assert str(missing) in caught.value.message


@pytest.mark.parametrize("kind", ["cli", "config", "claude", "future-producer"])
def test_coverage_is_controlled_by_intent_not_origin_kind(tmp_path, kind):
    root = tmp_path / "root"
    child = root / "child"
    child.mkdir(parents=True)
    planner = ProjectionPlanner(str(tmp_path), covered_roots=(str(root),))
    intent = make_intent(
        child,
        kind=kind,
        coverage=CoverageBehavior.OMIT_IF_COVERED,
    )

    assert planner.plan((intent,)).projections == ()
    assert planner.plan((replace(intent, coverage=CoverageBehavior.PRESERVE),)).projections


def test_hidden_destination_uses_the_same_generic_planner_path(tmp_path):
    hidden = tmp_path / ".bwrapwrap"
    hidden.write_text("net\n")
    intent = make_intent(
        "/dev/null",
        destination=hidden,
        layer=ProjectionLayer.HIDDEN,
        existence=ExistenceBehavior.REQUIRE,
        kind="hidden-config",
    )

    plan = ProjectionPlanner(str(tmp_path)).plan((intent,))

    assert plan.projections == (intent,)


def test_covered_roots_are_path_aware_not_string_prefixes(tmp_path):
    root = tmp_path / "usr"
    sibling = tmp_path / "usr-local"
    root.mkdir()
    sibling.mkdir()
    planner = ProjectionPlanner(str(tmp_path), covered_roots=(str(root),))

    assert planner.is_covered(str(root))
    assert planner.is_covered(str(root / "bin"))
    assert not planner.is_covered(str(sibling))


def test_coverage_keeps_host_and_guest_symlink_identities_separate(tmp_path):
    external = tmp_path / "external"
    alias = tmp_path / "alias"
    child = external / "bin"
    child.mkdir(parents=True)
    alias.symlink_to(external, target_is_directory=True)
    planner = ProjectionPlanner(str(tmp_path), covered_roots=(str(alias),))
    guest_child = make_intent(
        child,
        destination=alias / "bin",
        coverage=CoverageBehavior.OMIT_IF_COVERED,
    )
    target_child = replace(guest_child, destination=str(child))

    assert planner.is_covered(str(child))
    assert planner.plan((guest_child,)).projections == ()
    assert planner.plan((target_child,)).projections == (
        replace(target_child, source=str(child), destination=str(child)),
    )
