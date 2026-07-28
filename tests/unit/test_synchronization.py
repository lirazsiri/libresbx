import json
import os
import shutil
import signal
import subprocess
import time
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import libresbx.synchronization as synchronization
from libresbx.config import SyncHook, SyncHookProvenance
from libresbx.models import (
    ManagedSyncTarget,
    SyncReason,
    SyncStepState,
)
from libresbx.synchronization import (
    StagingLimits,
    run_staged_sync_hook,
    run_staged_sync_hooks,
)


class FakeSession:
    def __init__(self, source: Path, *, input_kind="file", copy_to_error=None):
        self.source = source
        self.input_kind = input_kind
        self.copy_to_error = copy_to_error
        self.from_calls = []
        self.to_calls = []
        self.staging_dirs = []

    def copy_from_guest(
        self,
        guest_relative_path,
        host_path,
        *,
        max_bytes,
    ):
        self.from_calls.append((guest_relative_path, host_path, max_bytes))
        self.staging_dirs.append(str(Path(host_path).parent))
        destination = Path(host_path)
        if self.input_kind == "missing":
            return
        if self.input_kind == "directory":
            destination.mkdir()
            return
        if self.input_kind == "symlink":
            destination.symlink_to(self.source)
            return
        if self.input_kind == "oversized":
            destination.write_bytes(b"x" * (max_bytes + 1))
            return
        shutil.copyfile(self.source, destination)

    def copy_to_guest(
        self,
        host_path,
        guest_relative_path,
        *,
        max_bytes,
    ):
        self.to_calls.append(
            (
                host_path,
                guest_relative_path,
                max_bytes,
            )
        )
        if self.copy_to_error is not None:
            raise self.copy_to_error
        shutil.copyfile(host_path, self.source)


def _program(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/python3\n" + body)
    path.chmod(0o755)
    return path


def _hook(program: Path, guest_file=".genie/genie.db", name="fixture"):
    return SyncHook(
        name,
        str(program),
        guest_file,
        SyncHookProvenance("/host/config", 7),
    )


def _target(tmp_path):
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    return ManagedSyncTarget("box", str(project), "/home/agent/project")


def _copy_program(tmp_path):
    return _program(
        tmp_path / "adapter.py",
        "import os, shutil\n"
        "shutil.copyfile(os.environ['LIBRESBX_SYNC_INPUT'], "
        "os.environ['LIBRESBX_SYNC_OUTPUT'])\n",
    )


@pytest.mark.parametrize("reason", list(SyncReason))
def test_adapter_receives_exact_argv_private_cwd_environment_and_reason(
    tmp_path, monkeypatch, reason
):
    monkeypatch.setenv("LIBRESBX_CALLER_SECRET", "must-not-pass")
    target = _target(tmp_path)
    observed = Path(target.source_root) / f"{reason.value}.json"
    program = _program(
        tmp_path / "adapter.py",
        "import json, os, shutil, sys\n"
        "payload = {'argv': sys.argv, 'cwd': os.getcwd(), "
        "'environment': dict(os.environ)}\n"
        f"open({str(observed)!r}, 'w').write(json.dumps(payload))\n"
        "shutil.copyfile(os.environ['LIBRESBX_SYNC_INPUT'], "
        "os.environ['LIBRESBX_SYNC_OUTPUT'])\n",
    )
    guest = tmp_path / "guest.db"
    guest.write_bytes(b"guest")
    session = FakeSession(guest)

    outcome = run_staged_sync_hook(
        _hook(program), reason, target, session
    )

    assert outcome.state is SyncStepState.COMPLETED
    process = json.loads(observed.read_text())
    assert process["argv"] == [str(program), "sync"]
    assert process["cwd"] == str(
        Path(process["environment"]["LIBRESBX_SYNC_INPUT"]).parent
    )
    assert process["environment"] == {
        "PATH": os.defpath,
        "LANG": "C",
        "LC_ALL": "C",
        "LIBRESBX_SYNC_REASON": reason.value,
        "LIBRESBX_HOST_PROJECT": target.source_root,
        "LIBRESBX_SYNC_INPUT": str(
            Path(process["cwd"]) / "input"
        ),
        "LIBRESBX_SYNC_OUTPUT": str(
            Path(process["cwd"]) / "output"
        ),
    }
    assert all(os.path.isabs(process["environment"][name]) for name in (
        "LIBRESBX_HOST_PROJECT",
        "LIBRESBX_SYNC_INPUT",
        "LIBRESBX_SYNC_OUTPUT",
    ))
    assert session.from_calls[0][0] == ".genie/genie.db"
    assert session.to_calls[0][1:] == (
        ".genie/genie.db",
        StagingLimits().output_bytes,
    )
    assert guest.read_bytes() == b"guest"
    assert not Path(process["cwd"]).exists()


@pytest.mark.parametrize(
    "guest_file",
    ["", "/absolute", ".", "..", "a//b", "a/./b", "a/../b", "trailing/"],
)
def test_runner_rejects_non_normalized_guest_paths_before_staging(
    tmp_path, guest_file
):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)

    outcome = run_staged_sync_hook(
        _hook(_copy_program(tmp_path), guest_file),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.FAILED
    assert outcome.host_may_have_changed is False
    assert session.from_calls == []


@pytest.mark.parametrize(
    ("kind", "fragment"),
    [
        ("missing", "was not created"),
        ("directory", "non-symlink regular"),
        ("symlink", "non-symlink regular"),
        ("oversized", "exceeds"),
    ],
)
def test_input_must_be_one_bounded_regular_file_before_process_start(
    tmp_path, monkeypatch, kind, fragment
):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest, input_kind=kind)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: pytest.fail("invalid input must not start adapter"),
    )

    outcome = run_staged_sync_hook(
        _hook(_copy_program(tmp_path)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
        limits=StagingLimits(input_bytes=4),
    )

    assert outcome.state is SyncStepState.FAILED
    assert fragment in outcome.message
    assert all(not Path(path).exists() for path in session.staging_dirs)


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ("pass\n", "was not created"),
        (
            "import os\nos.symlink(os.environ['LIBRESBX_SYNC_INPUT'], "
            "os.environ['LIBRESBX_SYNC_OUTPUT'])\n",
            "non-symlink regular",
        ),
        (
            "import os\nos.mkdir(os.environ['LIBRESBX_SYNC_OUTPUT'])\n",
            "non-symlink regular",
        ),
        (
            "import os\n"
            "open(os.environ['LIBRESBX_SYNC_OUTPUT'], 'wb').write(b'12345')\n",
            "exceeds",
        ),
    ],
)
def test_exit_zero_requires_new_bounded_non_symlink_regular_output(
    tmp_path, body, fragment
):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)

    outcome = run_staged_sync_hook(
        _hook(_program(tmp_path / "adapter.py", body)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
        limits=StagingLimits(output_bytes=4),
    )

    assert outcome.state is SyncStepState.PARTIAL
    assert outcome.host_may_have_changed is True
    assert fragment in outcome.message
    assert session.to_calls == []
    assert guest.read_bytes() == b"input"
    assert all(not Path(path).exists() for path in session.staging_dirs)


def test_output_existing_before_start_is_a_pre_start_failure(tmp_path, monkeypatch):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")

    class OutputCreatingSession(FakeSession):
        def copy_from_guest(self, *args, **kwargs):
            super().copy_from_guest(*args, **kwargs)
            (Path(args[1]).parent / "output").write_bytes(b"old")

    session = OutputCreatingSession(guest)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: pytest.fail("preexisting output must not start"),
    )

    outcome = run_staged_sync_hook(
        _hook(_copy_program(tmp_path)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.FAILED
    assert "absent" in outcome.message


def test_timeout_is_bounded_and_partial(tmp_path):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    program = _program(
        tmp_path / "adapter.py",
        "import time\ntime.sleep(30)\n",
    )
    started = time.monotonic()

    outcome = run_staged_sync_hook(
        _hook(program),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
        limits=StagingLimits(
            wall_seconds=0.05,
            term_seconds=0.1,
            kill_seconds=0.1,
        ),
    )

    assert outcome.state is SyncStepState.PARTIAL
    assert "exceeded" in outcome.message
    assert time.monotonic() - started < 1
    assert all(not Path(path).exists() for path in session.staging_dirs)


def test_success_terminates_closed_stdio_descendant_before_install(tmp_path):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    marker = tmp_path / "descendant-mutated-host"
    program = _program(
        tmp_path / "adapter.py",
        "import os, shutil, time\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    os.close(1)\n"
        "    os.close(2)\n"
        "    time.sleep(0.2)\n"
        f"    open({str(marker)!r}, 'w').write('survived')\n"
        "    os._exit(0)\n"
        "shutil.copyfile(os.environ['LIBRESBX_SYNC_INPUT'], "
        "os.environ['LIBRESBX_SYNC_OUTPUT'])\n",
    )

    outcome = run_staged_sync_hook(
        _hook(program),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
        limits=StagingLimits(term_seconds=0.05, kill_seconds=0.1),
    )
    time.sleep(0.3)

    assert outcome.state is SyncStepState.COMPLETED
    assert not marker.exists()


def test_group_is_signaled_before_session_leader_is_reaped(tmp_path, monkeypatch):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    events = []
    real_popen = subprocess.Popen
    real_killpg = os.killpg

    def recording_popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        real_wait = process.wait

        def recording_wait(*wait_args, **wait_kwargs):
            events.append("reap")
            return real_wait(*wait_args, **wait_kwargs)

        process.wait = recording_wait
        return process

    def recording_killpg(process_group, requested_signal):
        if requested_signal != 0:
            events.append("signal")
        return real_killpg(process_group, requested_signal)

    monkeypatch.setattr(subprocess, "Popen", recording_popen)
    monkeypatch.setattr(os, "killpg", recording_killpg)

    outcome = run_staged_sync_hook(
        _hook(_copy_program(tmp_path)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.COMPLETED
    assert events[0] == "signal"
    assert events.count("reap") == 1


@pytest.mark.parametrize(
    "interruption",
    [KeyboardInterrupt("stop synchronization"), SystemExit(130)],
)
def test_base_exception_after_spawn_terminates_owned_process_group(
    tmp_path, monkeypatch, interruption
):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    process_group = None
    spawned = tmp_path / "spawned"
    descendant = tmp_path / "descendant"

    def interrupt_after_spawn(process, _limits):
        nonlocal process_group
        process_group = process.pid
        deadline = time.monotonic() + 1
        while not spawned.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert spawned.exists()
        raise interruption

    monkeypatch.setattr(synchronization, "_collect_bounded", interrupt_after_spawn)
    program = _program(
        tmp_path / "adapter.py",
        "import os, time\n"
        "child = os.fork()\n"
        "if child == 0:\n"
        "    time.sleep(30)\n"
        "    os._exit(0)\n"
        f"open({str(descendant)!r}, 'w').write(str(child))\n"
        f"open({str(spawned)!r}, 'w').write('ready')\n"
        "time.sleep(30)\n",
    )

    with pytest.raises(type(interruption)) as captured:
        run_staged_sync_hook(
            _hook(program),
            SyncReason.EXPLICIT,
            _target(tmp_path),
            session,
            limits=StagingLimits(term_seconds=0.05, kill_seconds=0.1),
        )

    assert captured.value is interruption
    assert process_group is not None
    descendant_status = Path(f"/proc/{descendant.read_text()}/stat")
    try:
        status = descendant_status.read_text()
    except FileNotFoundError:
        pass
    else:
        assert status.split(") ", 1)[1].startswith("Z ")
    assert all(not Path(path).exists() for path in session.staging_dirs)


@pytest.mark.parametrize("descriptor", [1, 2])
def test_each_diagnostic_stream_is_independently_bounded(tmp_path, descriptor):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    program = _program(
        tmp_path / "adapter.py",
        f"import os\nos.write({descriptor}, b'x' * 1000)\n",
    )

    outcome = run_staged_sync_hook(
        _hook(program),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
        limits=StagingLimits(diagnostic_bytes=32),
    )

    assert outcome.state is SyncStepState.PARTIAL
    assert "diagnostics exceed 32 bytes" in outcome.message
    assert len(outcome.stdout) <= 32
    assert len(outcome.stderr) <= 32


@pytest.mark.parametrize(
    "body",
    [
        "import sys\nsys.exit(23)\n",
        "import os, signal\nos.kill(os.getpid(), signal.SIGTERM)\n",
    ],
)
def test_nonzero_and_signal_failures_are_post_start_partial(tmp_path, body):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)

    outcome = run_staged_sync_hook(
        _hook(_program(tmp_path / "adapter.py", body)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.PARTIAL
    assert outcome.returncode not in {None, 0}
    assert session.to_calls == []


def test_spawn_failure_is_pre_start_failed(tmp_path, monkeypatch):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("spawn broke")),
    )

    outcome = run_staged_sync_hook(
        _hook(_copy_program(tmp_path)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.FAILED
    assert outcome.host_may_have_changed is False
    assert "spawn broke" in outcome.message


def test_copy_back_failure_is_partial(tmp_path):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest, copy_to_error=OSError("replace broke"))

    outcome = run_staged_sync_hook(
        _hook(_copy_program(tmp_path)),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.PARTIAL
    assert "replace broke" in outcome.message


def test_hooks_stop_after_first_failure_and_preserve_skipped_facts(tmp_path):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    failing = _program(tmp_path / "failing.py", "import sys\nsys.exit(7)\n")
    later = _copy_program(tmp_path)

    outcomes = run_staged_sync_hooks(
        (_hook(failing, name="first"), _hook(later, name="later")),
        SyncReason.PRE_REMOVE,
        _target(tmp_path),
        session,
    )

    assert [outcome.state for outcome in outcomes] == [
        SyncStepState.PARTIAL,
        SyncStepState.SKIPPED,
    ]
    assert [outcome.name for outcome in outcomes] == ["first", "later"]
    assert len(session.from_calls) == 1


def test_no_hooks_perform_no_staging_or_process_work(tmp_path, monkeypatch):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: pytest.fail("empty hook list must not spawn"),
    )

    assert run_staged_sync_hooks(
        (), SyncReason.EXPLICIT, _target(tmp_path), session
    ) == ()
    assert session.from_calls == []


def test_wrapper_resolves_non_default_genie_sync_by_absolute_path(tmp_path):
    guest = tmp_path / "guest"
    guest.write_bytes(b"input")
    session = FakeSession(guest)
    non_default = _program(
        tmp_path / "custom" / "genie-sync",
        "import shutil, sys\nshutil.copyfile(sys.argv[2], sys.argv[3])\n",
    )
    wrapper = _program(
        tmp_path / "wrapper.py",
        "import os, subprocess\n"
        f"subprocess.run([{str(non_default)!r}, "
        "os.environ['LIBRESBX_HOST_PROJECT'] + '/host.db', "
        "os.environ['LIBRESBX_SYNC_INPUT'], "
        "os.environ['LIBRESBX_SYNC_OUTPUT']], check=True)\n",
    )

    outcome = run_staged_sync_hook(
        _hook(wrapper),
        SyncReason.EXPLICIT,
        _target(tmp_path),
        session,
    )

    assert outcome.state is SyncStepState.COMPLETED


def test_sync_values_are_immutable(tmp_path):
    target = _target(tmp_path)
    with pytest.raises(FrozenInstanceError):
        target.source_root = "/changed"
