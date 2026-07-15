from dataclasses import FrozenInstanceError

import pytest

from bwrapwrap.bwrap_backend import BwrapPlan, BwrapSession, format_dry_run
from bwrapwrap.models import Invocation, IsolationPolicy, ProjectionPlan


def simple_plan(tmp_path):
    return BwrapPlan.build(
        Invocation(("echo", "hello world", ""), str(tmp_path)),
        IsolationPolicy(),
        ProjectionPlan(),
        home="/home/test user",
        sandbox_path="/project/bin:/usr/bin:/bin",
        executable="/usr/bin/bwrap",
    )


def test_plan_is_immutable_and_rejects_empty_argv(tmp_path):
    plan = simple_plan(tmp_path)

    with pytest.raises(FrozenInstanceError):
        plan.argv = ("different",)
    with pytest.raises(ValueError, match="must not be empty"):
        BwrapPlan(())
    with pytest.raises(ValueError, match="must be an absolute path"):
        BwrapPlan(("bwrap",))


def test_planning_is_pure_and_does_not_start_a_process(monkeypatch, tmp_path):
    def unexpected_start(*args, **kwargs):
        raise AssertionError("planning must not start a process")

    monkeypatch.setattr("bwrapwrap.bwrap_backend.subprocess.Popen", unexpected_start)

    plan = simple_plan(tmp_path)

    assert plan.argv[0] == "/usr/bin/bwrap"


def test_build_requires_runner_supplied_absolute_helper_path(tmp_path):
    with pytest.raises(ValueError, match="must be an absolute path"):
        BwrapPlan.build(
            Invocation(("echo",), str(tmp_path)),
            IsolationPolicy(),
            ProjectionPlan(),
            home=str(tmp_path),
            sandbox_path="/usr/bin:/bin",
            executable="bwrap",
        )


def test_hostile_path_cannot_replace_absolute_launcher(monkeypatch, tmp_path):
    hostile_bin = tmp_path / "hostile-bin"
    hostile_bin.mkdir()
    marker = tmp_path / "fake-bwrap-ran"
    fake_bwrap = hostile_bin / "bwrap"
    fake_bwrap.write_text(f"#!/bin/sh\ntouch {marker}\nexit 99\n")
    fake_bwrap.chmod(0o755)
    monkeypatch.setenv("PATH", str(hostile_bin))

    session = BwrapSession(BwrapPlan(("/bin/true",)))

    assert session.wait().exit_code == 0
    assert not marker.exists()


def test_compatibility_formatter_preserves_unquoted_join_behavior(tmp_path):
    plan = simple_plan(tmp_path)

    assert format_dry_run(plan) == " ".join(plan.argv)
    assert format_dry_run(plan).endswith("echo hello world ")
    assert "/home/test user" in format_dry_run(plan)


class FakeProcess:
    def __init__(self, returncode, *, initially_running=False):
        self.returncode = returncode
        self.running = initially_running
        self.wait_calls = 0
        self.poll_calls = 0
        self.terminate_calls = 0

    def wait(self):
        self.wait_calls += 1
        self.running = False
        return self.returncode

    def poll(self):
        self.poll_calls += 1
        return None if self.running else self.returncode

    def terminate(self):
        self.terminate_calls += 1
        self.running = False


class FaultingProcess(FakeProcess):
    def __init__(self, returncode, *, terminate_failures=0, wait_failures=0):
        super().__init__(returncode, initially_running=True)
        self.terminate_failures = terminate_failures
        self.wait_failures = wait_failures

    def wait(self):
        self.wait_calls += 1
        if self.wait_failures:
            self.wait_failures -= 1
            raise RuntimeError("wait failed")
        self.running = False
        return self.returncode

    def terminate(self):
        self.terminate_calls += 1
        if self.terminate_failures:
            self.terminate_failures -= 1
            raise RuntimeError("terminate failed")
        # A successful terminate request does not itself reap the child.


@pytest.mark.parametrize(
    ("returncode", "exit_code", "signal"),
    [(0, 0, None), (31, 31, None), (-9, None, 9)],
)
def test_session_returns_normal_exit_and_signal_outcomes_unchanged(
    tmp_path, returncode, exit_code, signal
):
    process = FakeProcess(returncode)
    starts = []

    def start(argv):
        starts.append(argv)
        return process

    plan = simple_plan(tmp_path)
    session = BwrapSession(plan, popen=start)

    first = session.wait()
    second = session.wait()

    assert starts == [plan.argv]
    assert (first.exit_code, first.signal) == (exit_code, signal)
    assert second is first
    assert process.wait_calls == 1


def test_session_close_terminates_only_its_running_child_and_is_idempotent(tmp_path):
    process = FakeProcess(-15, initially_running=True)
    session = BwrapSession(simple_plan(tmp_path), popen=lambda argv: process)

    session.close()
    session.close()

    assert process.terminate_calls == 1
    assert process.wait_calls == 1
    assert session.wait().signal == 15


def test_session_close_after_wait_does_not_terminate_completed_child(tmp_path):
    process = FakeProcess(7)
    session = BwrapSession(simple_plan(tmp_path), popen=lambda argv: process)

    assert session.wait().exit_code == 7
    session.close()

    assert process.terminate_calls == 0
    assert process.wait_calls == 1


def test_session_close_preserves_retry_after_terminate_failure(tmp_path):
    process = FaultingProcess(-15, terminate_failures=1)
    session = BwrapSession(simple_plan(tmp_path), popen=lambda argv: process)

    with pytest.raises(RuntimeError, match="terminate failed"):
        session.close()

    session.close()
    session.close()

    assert process.terminate_calls == 2
    assert process.wait_calls == 1
    assert session.wait().signal == 15


def test_session_close_preserves_retry_after_wait_failure(tmp_path):
    process = FaultingProcess(-15, wait_failures=1)
    session = BwrapSession(simple_plan(tmp_path), popen=lambda argv: process)

    with pytest.raises(RuntimeError, match="wait failed"):
        session.close()

    session.close()
    session.close()

    assert process.terminate_calls == 2
    assert process.wait_calls == 2
    assert session.wait().signal == 15
