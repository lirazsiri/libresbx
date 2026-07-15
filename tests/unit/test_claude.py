import os
from pathlib import Path

import pytest

from bwrapwrap.claude import ClaudeProjectionProducer, encode_project_path
from bwrapwrap.models import Invocation, ProjectionLayer, ProjectionMode


def _state_fixture(tmp_path):
    home = tmp_path / "home"
    cwd = tmp_path / "project.with-dot"
    claude = home / ".claude"
    current = claude / "projects" / encode_project_path(str(cwd))
    unrelated = claude / "projects" / "-unrelated"
    for path in (cwd, current, unrelated, claude / "statsig", claude / "skills"):
        path.mkdir(parents=True, exist_ok=True)
    claude_json = home / ".claude.json"
    claude_json.write_text("{}\n")
    for name in (".credentials.json", "settings.json", "CLAUDE.md"):
        (claude / name).write_text(f"{name}\n")
    return home, cwd, claude, current, unrelated, claude_json


def test_direct_claude_intents_are_complete_ordered_and_session_scoped(tmp_path):
    home, cwd, claude, current, unrelated, claude_json = _state_fixture(tmp_path)
    producer = ClaudeProjectionProducer()

    intents = producer.intents(
        Invocation(("claude", "--version"), str(cwd)), home=str(home)
    )

    assert [intent.source for intent in intents] == [
        str(current),
        str(claude_json),
        str(claude / ".credentials.json"),
        str(claude / "settings.json"),
        str(claude / "CLAUDE.md"),
        str(claude / "statsig"),
        str(claude / "skills"),
    ]
    assert [intent.mode for intent in intents] == [
        ProjectionMode.READ_WRITE,
        ProjectionMode.READ_WRITE,
        *([ProjectionMode.READ_ONLY] * 5),
    ]
    assert all(intent.destination == intent.source for intent in intents)
    assert all(intent.layer is ProjectionLayer.AGENT for intent in intents)
    assert [intent.origin.position for intent in intents] == list(range(7))
    assert str(unrelated) not in [intent.source for intent in intents]


def test_direct_claude_omits_only_missing_supported_paths(tmp_path):
    home, cwd, claude, current, _unrelated, _claude_json = _state_fixture(tmp_path)
    (home / ".claude.json").unlink()
    (claude / "settings.json").unlink()
    (claude / "statsig").rmdir()

    intents = ClaudeProjectionProducer().intents(
        Invocation(("claude-code",), str(cwd)), home=str(home)
    )

    assert [intent.source for intent in intents] == [
        str(current),
        str(claude / ".credentials.json"),
        str(claude / "CLAUDE.md"),
        str(claude / "skills"),
    ]
    assert [intent.origin.position for intent in intents] == [0, 2, 4, 6]


@pytest.mark.parametrize(
    ("candidate_kind", "project_is_projected", "json_is_projected"),
    [
        ("file", False, True),
        ("directory", True, False),
        ("symlink-to-file", False, True),
        ("symlink-to-directory", True, False),
        ("broken-symlink", False, False),
    ],
)
def test_read_write_candidates_retain_their_candidate_specific_path_predicates(
    tmp_path, candidate_kind, project_is_projected, json_is_projected
):
    """RW scope remains limited to a directory project and file global state."""

    home = tmp_path / "read-write-home"
    cwd = tmp_path / "project"
    claude = home / ".claude"
    claude.mkdir(parents=True)
    cwd.mkdir()
    project = claude / "projects" / encode_project_path(str(cwd))
    claude_json = home / ".claude.json"
    _make_candidate(project, candidate_kind)
    _make_candidate(claude_json, candidate_kind)

    intents = ClaudeProjectionProducer().intents(
        Invocation(("claude",), str(cwd)), home=str(home)
    )
    read_write_sources = {
        intent.source
        for intent in intents
        if intent.mode is ProjectionMode.READ_WRITE
    }

    expected = set()
    if project_is_projected:
        expected.add(str(project))
    if json_is_projected:
        expected.add(str(claude_json))
    assert read_write_sources == expected


@pytest.mark.parametrize(
    ("candidate_kind", "is_projected"),
    [
        ("file", True),
        ("directory", True),
        ("symlink-to-file", True),
        ("symlink-to-directory", True),
        ("broken-symlink", False),
    ],
)
def test_shared_read_only_candidates_retain_exists_and_follow_symlinks_behavior(
    tmp_path, candidate_kind, is_projected
):
    """Characterize inherited `exists`: it follows usable symlink targets."""

    home = tmp_path / "read-only-home"
    cwd = tmp_path / "project"
    claude = home / ".claude"
    claude.mkdir(parents=True)
    cwd.mkdir()
    candidate = claude / "settings.json"
    _make_candidate(candidate, candidate_kind)

    intents = ClaudeProjectionProducer().intents(
        Invocation(("claude",), str(cwd)), home=str(home)
    )

    assert (str(candidate) in {intent.source for intent in intents}) is is_projected


def test_unrelated_project_exclusion_is_by_sibling_name_not_symlink_target(tmp_path):
    """Qualify scope: only the encoded entry is selected, but isdir follows it."""

    home = tmp_path / "symlink-scope-home"
    cwd = tmp_path / "project"
    claude = home / ".claude"
    projects = claude / "projects"
    unrelated = projects / "-unrelated"
    current = projects / encode_project_path(str(cwd))
    unrelated.mkdir(parents=True)
    cwd.mkdir()
    current.symlink_to(unrelated, target_is_directory=True)

    intents = ClaudeProjectionProducer().intents(
        Invocation(("claude",), str(cwd)), home=str(home)
    )

    assert [intent.source for intent in intents] == [str(current)]
    assert os.path.realpath(intents[0].source) == str(unrelated)
    assert str(unrelated) not in [intent.source for intent in intents]


def test_non_claude_and_absent_state_root_are_pure_noops(tmp_path):
    home = tmp_path / "absent-home"
    cwd = tmp_path / "project"
    cwd.mkdir()
    producer = ClaudeProjectionProducer()

    assert producer.intents(Invocation(("python3",), str(cwd)), home=str(home)) == ()
    assert producer.intents(Invocation(("claude",), str(cwd)), home=str(home)) == ()
    assert not home.exists()


def test_detection_uses_the_command_basename(tmp_path):
    home, cwd, _claude, current, _unrelated, _claude_json = _state_fixture(tmp_path)

    intents = ClaudeProjectionProducer().intents(
        Invocation(("/opt/vendor/claude-tool",), str(cwd)), home=str(home)
    )

    assert intents[0].source == str(current)


def test_claude_producer_has_no_resource_lifecycle_surface():
    producer = ClaudeProjectionProducer()

    for name in ("recipe", "acquire", "lease", "close"):
        assert not hasattr(producer, name)


def _make_candidate(path: Path, kind: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "file":
        path.write_text("state\n")
    elif kind == "directory":
        path.mkdir()
    elif kind == "symlink-to-file":
        target = path.parent / f"{path.name}-target-file"
        target.write_text("state\n")
        path.symlink_to(target)
    elif kind == "symlink-to-directory":
        target = path.parent / f"{path.name}-target-directory"
        target.mkdir()
        path.symlink_to(target, target_is_directory=True)
    elif kind == "broken-symlink":
        path.symlink_to(path.parent / f"{path.name}-absent")
    else:  # pragma: no cover - the parametrization is the closed input set
        raise AssertionError(f"unknown candidate kind: {kind}")
