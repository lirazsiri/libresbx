from pathlib import Path

import pytest

from bwrapwrap.errors import InfrastructureFailure, OutputStream
from bwrapwrap.models import CommandOutcome, Invocation, IsolationPolicy
from bwrapwrap.preparation import CommandPreparer
from bwrapwrap.projections import ProjectionPlanner
from bwrapwrap.runner import RunSession


def executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


class Lease:
    def __init__(self, invocation, events):
        self._invocation = invocation
        self._events = events
        self._closed = False

    @property
    def invocation(self):
        return self._invocation

    @property
    def projections(self):
        return ()

    def close(self):
        if not self._closed:
            self._events.append("staging-close")
            self._closed = True


class Preparer:
    def __init__(self, invocation, events):
        self._invocation = invocation
        self._events = events

    def preview(self, invocation):
        self._events.append("preview")
        return type(
            "Recipe",
            (),
            {"invocation": invocation, "projections": ()},
        )()

    def acquire(self, _recipe):
        self._events.append("acquire")
        return Lease(self._invocation, self._events)


def test_acquired_owners_close_backend_then_staging_and_repeated_close_is_inert(
    tmp_path,
):
    helper = executable(tmp_path / "bwrap")
    invocation = Invocation((str(helper),), str(tmp_path))
    events = []

    class Session:
        def __init__(self, _plan):
            events.append("start")
            self.closed = False

        def wait(self):
            events.append("wait")
            return CommandOutcome(exit_code=0)

        def close(self):
            if not self.closed:
                events.append("backend-close")
                self.closed = True

    runner = RunSession(
        invocation,
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        preparer=Preparer(invocation, events),
        session_factory=Session,
    )

    runner.execute()
    runner.close()
    runner.close()

    assert events == [
        "preview",
        "acquire",
        "start",
        "wait",
        "backend-close",
        "staging-close",
    ]


def test_child_start_failure_is_structured_and_rolls_back_staging(tmp_path):
    helper = executable(tmp_path / "bwrap")
    invocation = Invocation((str(helper),), str(tmp_path))
    events = []

    def fail_start(_plan):
        events.append("start")
        raise OSError("start fault")

    runner = RunSession(
        invocation,
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        preparer=Preparer(invocation, events),
        session_factory=fail_start,
    )

    with pytest.raises(InfrastructureFailure, match="failed to start.*start fault"):
        runner.execute()

    assert events == ["preview", "acquire", "start", "staging-close"]


def test_wait_failure_is_structured_and_closes_backend_before_staging(tmp_path):
    helper = executable(tmp_path / "bwrap")
    invocation = Invocation((str(helper),), str(tmp_path))
    events = []

    class Session:
        def __init__(self, _plan):
            events.append("start")

        def wait(self):
            events.append("wait")
            raise OSError("wait fault")

        def close(self):
            events.append("backend-close")

    runner = RunSession(
        invocation,
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        preparer=Preparer(invocation, events),
        session_factory=Session,
    )

    with pytest.raises(InfrastructureFailure, match="execution failed.*wait fault"):
        runner.execute()

    assert events == [
        "preview",
        "acquire",
        "start",
        "wait",
        "backend-close",
        "staging-close",
    ]


def test_existing_structured_backend_failure_is_preserved(tmp_path):
    helper = executable(tmp_path / "bwrap")
    invocation = Invocation((str(helper),), str(tmp_path))
    events = []
    expected = InfrastructureFailure(
        "backend supplied detail",
        stream=OutputStream.STDERR,
        exit_code=7,
    )

    class Session:
        def __init__(self, _plan):
            events.append("start")

        def wait(self):
            raise expected

        def close(self):
            events.append("backend-close")

    runner = RunSession(
        invocation,
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        preparer=Preparer(invocation, events),
        session_factory=Session,
    )

    with pytest.raises(InfrastructureFailure) as caught:
        runner.execute()

    assert caught.value is expected
    assert (caught.value.stream, caught.value.exit_code) == (
        OutputStream.STDERR,
        7,
    )
    assert events[-2:] == ["backend-close", "staging-close"]


def test_primary_wait_failure_survives_cleanup_failure_and_close_can_retry(tmp_path):
    helper = executable(tmp_path / "bwrap")
    invocation = Invocation((str(helper),), str(tmp_path))
    events = []

    class Session:
        def __init__(self, _plan):
            self.close_attempts = 0

        def wait(self):
            raise OSError("primary wait fault")

        def close(self):
            self.close_attempts += 1
            events.append(f"backend-close-{self.close_attempts}")
            if self.close_attempts == 1:
                raise OSError("cleanup fault")

    runner = RunSession(
        invocation,
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        preparer=Preparer(invocation, events),
        session_factory=Session,
    )

    with pytest.raises(InfrastructureFailure, match="primary wait fault") as caught:
        runner.execute()

    assert isinstance(caught.value.__cause__, InfrastructureFailure)
    assert "cleanup fault" in caught.value.__cause__.message
    assert "staging-close" not in events

    runner.close()
    runner.close()

    assert events[-2:] == ["backend-close-2", "staging-close"]


def test_post_effect_pre_registration_failure_rolls_back_without_start(tmp_path):
    helper = executable(tmp_path / "trusted" / "bwrap")
    command = executable(tmp_path / "commands" / "agent")
    staging_root = tmp_path / "staging"
    staging_root.mkdir()
    starts = []
    planner = ProjectionPlanner(str(tmp_path))

    def fail_after_copy(effect, _path):
        if effect == "copy":
            raise RuntimeError("post-copy registration fault")

    preparer = CommandPreparer(
        canonicalize=planner.normalize_runtime_path,
        is_covered=planner.is_covered,
        environment={"PATH": str(command.parent), "TMPDIR": str(staging_root)},
        token_factory=lambda: "fault-window",
        after_effect=fail_after_copy,
    )
    runner = RunSession(
        Invocation(("agent",), str(tmp_path)),
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        planner=planner,
        preparer=preparer,
        session_factory=lambda plan: starts.append(plan),
    )

    with pytest.raises(InfrastructureFailure, match="registration fault"):
        runner.execute()

    assert starts == []
    assert list(staging_root.iterdir()) == []
