import json
from pathlib import Path

import pytest

from bwrapwrap.models import CommandOutcome, Invocation, IsolationPolicy
from bwrapwrap.runner import RunSession, RunSessionDependencies


def executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


@pytest.mark.parametrize(
    ("returncode", "exit_code", "signal"),
    ((0, 0, None), (23, 23, None), (-15, None, 15)),
)
def test_real_staging_composes_with_concrete_bwrap_plan_and_normal_outcome(
    tmp_path, returncode, exit_code, signal
):
    helper = executable(tmp_path / "trusted" / "bwrap")
    cwd = tmp_path / "project"
    cwd.mkdir()
    command = executable(tmp_path / "outside" / "agent")
    staging_root = tmp_path / "staging"
    staging_root.mkdir()
    events = []

    class Session:
        def __init__(self, plan):
            self.plan = plan
            staged = Path(plan.argv[-2])
            assert staged.is_file()
            events.append(("start", staged))

        def wait(self):
            events.append(("wait", None))
            return CommandOutcome.from_returncode(returncode)

        def close(self):
            events.append(("backend-close", None))

    result = RunSession.from_environment(
        Invocation(("agent", "argument"), str(cwd)),
        IsolationPolicy(network=True, ptrace=True),
        environment={
            "HOME": str(tmp_path / "home"),
            "PATH": str(command.parent),
            "TMPDIR": str(staging_root),
        },
        dependencies=RunSessionDependencies(
            bwrap_executable=str(helper),
            session_factory=Session,
        ),
        notices=("notice one", "notice two"),
    ).execute()

    assert (result.outcome.exit_code, result.outcome.signal) == (exit_code, signal)
    assert result.notices == ("notice one", "notice two")
    assert result.plan.argv[0] == str(helper)
    assert "--share-net" in result.plan.argv
    assert "CAP_SYS_PTRACE" in result.plan.argv
    assert [name for name, _path in events] == ["start", "wait", "backend-close"]
    staged = events[0][1]
    assert staged is not None and not staged.exists()
    assert list(staging_root.iterdir()) == []


def test_explicit_dependency_seam_launches_characterization_recorder(tmp_path):
    cwd = tmp_path / "project"
    command = executable(cwd / "bin" / "agent")
    record = tmp_path / "record.json"
    helper = executable(tmp_path / "fixtures" / "recording-bwrap")
    helper.write_text(
        "#!/usr/bin/python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path({str(record)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        "raise SystemExit(19)\n"
    )

    result = RunSession.from_environment(
        Invocation(("agent", "argument"), str(cwd)),
        IsolationPolicy(),
        environment={
            "HOME": str(tmp_path / "home"),
            "PATH": str(command.parent),
        },
        dependencies=RunSessionDependencies(bwrap_executable=str(helper)),
    ).execute()

    assert result.outcome.exit_code == 19
    recorded = json.loads(record.read_text())
    assert recorded[-2:] == ["agent", "argument"]
    assert recorded[0:3] == ["--ro-bind", "/usr", "/usr"]
