from pathlib import Path

import pytest

from bwrapwrap.errors import InfrastructureFailure
from bwrapwrap.models import Invocation, IsolationPolicy
from bwrapwrap.runner import RunSession, RunSessionDependencies


def executable(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o700)
    return path


def test_hostile_path_cannot_substitute_the_trusted_bwrap_helper(
    monkeypatch, tmp_path
):
    trusted = executable(tmp_path / "trusted" / "bwrap")
    hostile = executable(tmp_path / "hostile" / "bwrap")
    command = executable(tmp_path / "project" / "agent")
    monkeypatch.setenv("PATH", str(hostile.parent))
    plans = []

    class Session:
        def __init__(self, plan):
            plans.append(plan)

        def wait(self):
            from bwrapwrap.models import CommandOutcome

            return CommandOutcome(exit_code=0)

        def close(self):
            pass

    RunSession.from_environment(
        Invocation((str(command),), str(command.parent)),
        IsolationPolicy(),
        environment={"HOME": str(tmp_path), "PATH": str(hostile.parent)},
        dependencies=RunSessionDependencies(
            bwrap_candidates=(str(trusted),),
            session_factory=Session,
        ),
    ).execute()

    assert plans[0].argv[0] == str(trusted)
    assert str(hostile) not in plans[0].argv


def test_environment_cannot_select_a_bwrap_launcher(tmp_path):
    hostile = executable(tmp_path / "hostile" / "bwrap")

    with pytest.raises(InfrastructureFailure, match="not installed"):
        RunSession.from_environment(
            Invocation(("agent",), str(tmp_path)),
            IsolationPolicy(),
            environment={
                "HOME": str(tmp_path),
                "PATH": str(hostile.parent),
                "BWW_BWRAP": str(hostile),
            },
            dependencies=RunSessionDependencies(
                bwrap_candidates=(str(tmp_path / "missing-bwrap"),),
            ),
        )


def test_untrusted_helper_fails_before_preview_acquisition_or_child_start(tmp_path):
    effects = []

    class Preparer:
        def preview(self, _invocation):
            effects.append("preview")

        def acquire(self, _recipe):
            effects.append("acquire")

    with pytest.raises(InfrastructureFailure, match="trusted absolute path"):
        RunSession(
            Invocation(("agent",), str(tmp_path)),
            IsolationPolicy(),
            home=str(tmp_path),
            sandbox_path="/usr/bin:/bin",
            bwrap_executable="bwrap",
            preparer=Preparer(),
            session_factory=lambda _plan: effects.append("start"),
        )

    assert effects == []


def test_missing_fixed_helper_fails_before_staging(tmp_path):
    effects = []

    class Preparer:
        def preview(self, _invocation):
            effects.append("preview")

    with pytest.raises(InfrastructureFailure, match="not installed"):
        RunSession(
            Invocation(("agent",), str(tmp_path)),
            IsolationPolicy(),
            home=str(tmp_path),
            sandbox_path="/usr/bin:/bin",
            bwrap_candidates=(str(tmp_path / "missing-bwrap"),),
            preparer=Preparer(),
        )

    assert effects == []
