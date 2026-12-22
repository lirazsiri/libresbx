import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import libresbx.synchronization as synchronization
from libresbx.errors import InfrastructureFailure
from libresbx.models import ProjectionMode, SyncHook, SyncHookSource
from libresbx.sync_client import copy_from, copy_to, popen, run
from libresbx.synchronization import (
    SyncHookDriverBinding,
    SyncHookDependencies,
    reject_guest_writable_paths,
    run_sync_hooks,
    writable_host_exposures,
)


def _executable(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> str:
    path.write_text(body)
    path.chmod(0o700)
    return str(path)


def _hook(
    tmp_path: Path,
    name: str,
    *,
    line: int = 1,
    body: str = "#!/bin/sh\nexit 0\n",
) -> SyncHook:
    config = tmp_path / f"{name}.config"
    config.write_text(f"sync-hook {name} {tmp_path / name}\n")
    executable = _executable(tmp_path / name, body)
    return SyncHook(name, executable, str(config), line)


def _dependencies(tmp_path: Path, bounded_run) -> SyncHookDependencies:
    return SyncHookDependencies(
        bounded_run=bounded_run,
        make_tempdir=lambda **kwargs: tempfile.mkdtemp(dir=tmp_path, **kwargs),
    )


def _materialize(private_directory: str) -> str:
    return _executable(Path(private_directory) / "guest-exec")


def test_no_hook_fast_path_creates_no_temp_or_wrapper_or_process(tmp_path):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("no-hook path must perform no work")

    outcome = run_sync_hooks(
        (),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        driver=SyncHookDriverBinding(unexpected),
        dependencies=SyncHookDependencies(
            bounded_run=unexpected,
            make_tempdir=unexpected,
            remove_tree=unexpected,
        ),
    )

    assert outcome.succeeded
    assert outcome.hooks == ()
    assert not outcome.host_may_have_changed


def test_no_hook_validates_suppression_source_without_starting_work(tmp_path):
    exposed = tmp_path / "exposed"
    exposed.mkdir()
    config = exposed / "config"
    config.write_text("no-sync-hook global\n")

    def unexpected(*_args, **_kwargs):
        raise AssertionError("no-hook path must not create or start work")

    outcome = run_sync_hooks(
        (),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(str(exposed),),
        driver=SyncHookDriverBinding(unexpected),
        hook_config_sources=(SyncHookSource(str(config), 1),),
        dependencies=SyncHookDependencies(
            bounded_run=unexpected,
            make_tempdir=unexpected,
            remove_tree=unexpected,
        ),
    )

    assert not outcome.succeeded
    assert outcome.hooks == ()
    assert not outcome.host_may_have_changed
    assert f"{config}:1" in outcome.failure
    assert "guest-writable" in outcome.failure


def test_unproven_hard_kill_driver_is_rejected_before_hook_start(tmp_path):
    hook = _hook(tmp_path, "unproven")

    def unexpected(*_args, **_kwargs):
        raise AssertionError("unproven driver must not start hook work")

    outcome = run_sync_hooks(
        (hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        dependencies=SyncHookDependencies(
            bounded_run=unexpected,
            make_tempdir=unexpected,
            remove_tree=unexpected,
        ),
    )

    assert not outcome.succeeded
    assert outcome.hooks == ()
    assert not outcome.host_may_have_changed
    assert not outcome.cleanup_failed
    assert "no proven hard-kill guest-termination contract" in outcome.failure


def test_writable_exposure_selection_uses_only_read_write_host_sources():
    projections = (
        SimpleNamespace(source="/writable", mode=ProjectionMode.READ_WRITE),
        SimpleNamespace(source="/copied", mode=ProjectionMode.READ_ONLY),
    )

    assert writable_host_exposures(projections) == ("/writable",)


def test_hooks_run_in_order_with_exact_argv_cwd_and_reserved_environment(tmp_path):
    hooks = (_hook(tmp_path, "first"), _hook(tmp_path, "second"))
    calls = []

    def bounded_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(
            argv,
            0,
            f"{kwargs['env']['LIBRESBX_SYNC_HOOK']}-out".encode(),
            b"diagnostic",
        )

    outcome = run_sync_hooks(
        hooks,
        reason="post-exec",
        host_project=str(tmp_path / "."),
        guest_root="/managed/workspace",
        host_environment={
            "PATH": "/trusted/bin",
            "CUSTOM": "kept",
            "LIBRESBX_SYNC_REASON": "caller-value",
            "LIBRESBX_SYNC_UNKNOWN": "removed",
            "LIBRESBX_GUEST_EXEC": "/caller/wrapper",
        },
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=_dependencies(tmp_path, bounded_run),
    )

    assert outcome.succeeded
    assert [item.hook.name for item in outcome.hooks] == ["first", "second"]
    assert [item.stdout for item in outcome.hooks] == [b"first-out", b"second-out"]
    assert outcome.host_may_have_changed
    assert [call[0] for call in calls] == [
        (hooks[0].executable, "post-exec"),
        (hooks[1].executable, "post-exec"),
    ]
    for index, (_argv, options) in enumerate(calls):
        environment = options["env"]
        assert options["cwd"] == str(tmp_path.resolve())
        assert environment["CUSTOM"] == "kept"
        assert "LIBRESBX_SYNC_REASON" not in environment
        assert environment["LIBRESBX_SYNC_HOOK"] == hooks[index].name
        assert environment["LIBRESBX_SYNC_HOST_PROJECT"] == str(tmp_path.resolve())
        assert environment["LIBRESBX_SYNC_GUEST_ROOT"] == "/managed/workspace"
        assert Path(environment["LIBRESBX_SYNC_TMPDIR"]).is_absolute()
        assert Path(environment["LIBRESBX_GUEST_EXEC"]).name == "guest-exec"
        assert "LIBRESBX_SYNC_UNKNOWN" not in environment
        assert not Path(environment["LIBRESBX_SYNC_TMPDIR"]).exists()


def test_first_nonzero_hook_stops_later_hooks_and_is_partial(tmp_path):
    hooks = tuple(_hook(tmp_path, name) for name in ("first", "fails", "skipped"))
    calls = []

    def bounded_run(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv,
            9 if Path(argv[0]).name == "fails" else 0,
            b"out",
            b"err",
        )

    outcome = run_sync_hooks(
        hooks,
        reason="pre-stop",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=_dependencies(tmp_path, bounded_run),
    )

    assert not outcome.succeeded
    assert outcome.host_may_have_changed
    assert not outcome.cleanup_failed
    assert [item.hook.name for item in outcome.hooks] == ["first", "fails"]
    assert outcome.hooks[-1].command.exit_code == 9
    assert "exited with status 9" in outcome.failure
    assert len(calls) == 2


@pytest.mark.parametrize("kind", ("overflow", "timeout", "cleanup"))
def test_post_start_limits_and_cleanup_failures_are_partial(tmp_path, kind):
    hook = _hook(tmp_path, "bounded")

    def bounded_run(argv, **_kwargs):
        if kind == "overflow":
            return subprocess.CompletedProcess(argv, -15, b"x" * 9, b"")
        if kind == "timeout":
            raise subprocess.TimeoutExpired(argv, 1)
        raise subprocess.SubprocessError("owned group uncertain")

    outcome = run_sync_hooks(
        (hook,),
        reason="pre-remove",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=_dependencies(tmp_path, bounded_run),
        diagnostic_limit=8,
    )

    assert not outcome.succeeded
    assert outcome.host_may_have_changed
    assert outcome.cleanup_failed is (kind == "cleanup")
    if kind == "overflow":
        assert outcome.hooks[0].diagnostic_overflow
        assert outcome.hooks[0].stdout == b"x" * 8
    else:
        assert outcome.hooks == ()


def test_pre_start_failure_reports_host_unchanged(tmp_path):
    hook = _hook(tmp_path, "missing")
    Path(hook.executable).unlink()

    outcome = run_sync_hooks(
        (hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        driver=SyncHookDriverBinding(
            lambda _path: pytest.fail("must not materialize")
        ),
    )

    assert not outcome.succeeded
    assert outcome.hooks == ()
    assert not outcome.host_may_have_changed
    assert "No such file" in outcome.failure


def test_private_wrapper_cleanup_failure_after_hook_is_partial(tmp_path):
    hook = _hook(tmp_path, "cleanup")
    outcome = run_sync_hooks(
        (hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=SyncHookDependencies(
            bounded_run=lambda argv, **_kwargs: subprocess.CompletedProcess(
                argv, 0, b"", b""
            ),
            make_tempdir=lambda **kwargs: tempfile.mkdtemp(
                dir=tmp_path, **kwargs
            ),
            remove_tree=lambda _path: (_ for _ in ()).throw(
                OSError("cleanup denied")
            ),
        ),
    )

    assert not outcome.succeeded
    assert outcome.host_may_have_changed
    assert outcome.cleanup_failed
    assert outcome.hooks[0].succeeded
    assert "cleanup denied" in outcome.failure


def test_rejects_config_hook_temp_and_wrapper_inside_writable_exposure(tmp_path):
    exposed = tmp_path / "exposed"
    safe = tmp_path / "safe"
    exposed.mkdir()
    safe.mkdir()

    config_hook = _hook(exposed, "config")
    config_outcome = run_sync_hooks(
        (config_hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(str(exposed),),
        driver=SyncHookDriverBinding(
            lambda _path: pytest.fail("must not materialize")
        ),
    )
    assert "guest-writable" in config_outcome.failure

    safe_hook = _hook(safe, "safe")
    temp_outcome = run_sync_hooks(
        (safe_hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(str(exposed),),
        driver=SyncHookDriverBinding(
            lambda _path: pytest.fail("must not materialize")
        ),
        dependencies=SyncHookDependencies(
            bounded_run=lambda *_a, **_k: pytest.fail("must not run"),
            make_tempdir=lambda **_kwargs: str(exposed),
            remove_tree=lambda _path: None,
        ),
    )
    assert "guest-writable" in temp_outcome.failure

    wrapper_outcome = run_sync_hooks(
        (safe_hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(str(exposed),),
        driver=SyncHookDriverBinding(
            lambda _path: _executable(exposed / "wrapper")
        ),
        dependencies=_dependencies(
            tmp_path, lambda *_a, **_k: pytest.fail("must not run")
        ),
    )
    assert "guest-writable" in wrapper_outcome.failure


def test_hook_authority_checks_directory_identity(tmp_path):
    shared = tmp_path / "Shared"
    shared.mkdir()
    hook = _executable(shared / "hook")
    other = tmp_path / "shared"
    if not other.exists():
        # On case-sensitive systems two distinct directories are valid.
        other.mkdir()
        assert reject_guest_writable_paths((hook,), (str(other),)) == (os.path.realpath(hook),)
    else:
        with pytest.raises(ValueError, match="guest-writable"):
            reject_guest_writable_paths((hook,), (str(other),))


def test_hook_authority_rejects_hard_link_aliases(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    hook = _executable(tmp_path / "hook")
    alias = shared / "other-name"
    alias.hardlink_to(hook)
    for exposure in (alias, shared):
        with pytest.raises(ValueError, match="guest-writable"):
            reject_guest_writable_paths((hook,), (str(exposure),))
    assert reject_guest_writable_paths((hook,), ()) == (os.path.realpath(hook),)
    alias.unlink()
    assert reject_guest_writable_paths((hook,), (str(shared),)) == (os.path.realpath(hook),)


def test_symlink_resolution_into_writable_exposure_is_rejected(tmp_path):
    exposed = tmp_path / "exposed"
    exposed.mkdir()
    actual = Path(_executable(exposed / "hook"))
    config = tmp_path / "config"
    config.write_text("sync-hook linked /linked/hook\n")
    linked = tmp_path / "linked"
    linked.symlink_to(exposed, target_is_directory=True)
    hook = SyncHook("linked", str(linked / actual.name), str(config), 1)

    with pytest.raises(ValueError, match="guest-writable"):
        reject_guest_writable_paths((hook.executable,), (str(exposed),))


@pytest.mark.parametrize("chain_kind", ("lexical-symlink-out", "parent-chain"))
def test_symlink_chains_cannot_enter_and_then_leave_writable_exposure(
    tmp_path, chain_kind
):
    exposed = tmp_path / "exposed"
    safe = tmp_path / "safe"
    outside = tmp_path / "outside"
    exposed.mkdir()
    safe.mkdir()
    outside.mkdir()
    (safe / "hook").write_text("safe")
    outward = exposed / "outward"
    outward.symlink_to(safe, target_is_directory=True)
    if chain_kind == "lexical-symlink-out":
        candidate = outward / "hook"
    else:
        entering = outside / "entering"
        entering.symlink_to(outward, target_is_directory=True)
        candidate = entering / "hook"

    assert candidate.resolve() == safe / "hook"
    with pytest.raises(ValueError, match="guest-writable"):
        reject_guest_writable_paths((str(candidate),), (str(exposed),))


@pytest.mark.parametrize("failure", ("overflow", "timeout"))
def test_default_supervisor_gracefully_terminates_and_reaps_group(
    tmp_path, failure
):
    child_stopped = tmp_path / "child-stopped"
    child_ready = tmp_path / "child-ready"
    child_source = (
        "import pathlib, signal, time\n"
        f"marker = pathlib.Path({str(child_stopped)!r})\n"
        f"ready = pathlib.Path({str(child_ready)!r})\n"
        "def stop(*_args):\n"
        "    time.sleep(0.1)\n"
        "    marker.write_text('stopped')\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "ready.write_text('ready')\n"
        "time.sleep(60)\n"
    )
    hook = _hook(
        tmp_path,
        "noisy",
        body=(
            f"#!{sys.executable}\n"
            "import pathlib, signal, subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {child_source!r}])\n"
            "signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))\n"
            f"ready = pathlib.Path({str(child_ready)!r})\n"
            "while not ready.exists(): time.sleep(0.01)\n"
            + (
                "sys.stdout.buffer.write(b'x' * 4096); sys.stdout.flush()\n"
                if failure == "overflow"
                else ""
            )
            + "time.sleep(60)\n"
        ),
    )
    started = time.monotonic()

    outcome = run_sync_hooks(
        (hook,),
        reason="post-run",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment=dict(os.environ),
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=SyncHookDependencies(
            make_tempdir=lambda **kwargs: tempfile.mkdtemp(dir=tmp_path, **kwargs)
        ),
        diagnostic_limit=128,
        timeout=1.0 if sys.platform == "darwin" else 0.2,
    )

    assert time.monotonic() - started < 5
    assert not outcome.succeeded
    assert child_stopped.read_text() == "stopped"
    if failure == "overflow":
        assert outcome.hooks[0].diagnostic_overflow
        assert len(outcome.hooks[0].stdout) == 128
    else:
        assert outcome.hooks == ()
        assert "timed out" in outcome.failure


def test_default_supervisor_kills_with_unreaped_group_leader_anchor(
    tmp_path, monkeypatch
):
    child_ready = tmp_path / "kill-child-ready"
    child_pid = tmp_path / "kill-child-pid"
    leader_pid = tmp_path / "kill-leader-pid"
    child_source = (
        "import os, pathlib, signal, time\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(os.getpid()))\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(child_ready)!r}).write_text('ready')\n"
        "time.sleep(60)\n"
    )
    hook = _hook(
        tmp_path,
        "kill-escalation",
        body=(
            f"#!{sys.executable}\n"
            "import os, pathlib, subprocess, sys, time\n"
            f"pathlib.Path({str(leader_pid)!r}).write_text(str(os.getpid()))\n"
            f"subprocess.Popen([sys.executable, '-c', {child_source!r}])\n"
            f"ready = pathlib.Path({str(child_ready)!r})\n"
            "while not ready.exists(): time.sleep(0.01)\n"
            "time.sleep(60)\n"
        ),
    )
    real_killpg = os.killpg
    signals: list[tuple[int, int, bool]] = []

    def anchored_killpg(process_group: int, signum: int) -> None:
        signals.append(
            (
                process_group,
                signum,
                (__import__("psutil").pid_exists(process_group) if sys.platform == "darwin"
                 else Path(f"/proc/{process_group}/stat").exists()),
            )
        )
        real_killpg(process_group, signum)

    monkeypatch.setattr(synchronization, "_PROCESS_CLEANUP_SECONDS", 0.1)
    monkeypatch.setattr(synchronization.os, "killpg", anchored_killpg)
    started = time.monotonic()

    outcome = run_sync_hooks(
        (hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment=dict(os.environ),
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=SyncHookDependencies(
            make_tempdir=lambda **kwargs: tempfile.mkdtemp(dir=tmp_path, **kwargs)
        ),
        timeout=1.0 if sys.platform == "darwin" else 0.1,
    )

    assert time.monotonic() - started < 2
    assert not outcome.succeeded
    assert not outcome.cleanup_failed
    assert "timed out" in outcome.failure
    observed_leader = int(leader_pid.read_text())
    assert signals == [
        (observed_leader, signal.SIGTERM, True),
        (observed_leader, signal.SIGKILL, True),
    ]
    assert not Path(f"/proc/{observed_leader}").exists()
    child_stat = Path(f"/proc/{int(child_pid.read_text())}/stat")
    if child_stat.exists():
        assert child_stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


def test_default_supervisor_reports_uncertain_group_cleanup(
    tmp_path, monkeypatch
):
    hook = _hook(
        tmp_path,
        "uncertain-group",
        body=f"#!{sys.executable}\nimport time\ntime.sleep(60)\n",
    )
    real_scandir = os.scandir

    def uncertain_proc(path):
        if not isinstance(path, int) and os.fspath(path) == "/proc":
            raise OSError("process group inventory unavailable")
        return real_scandir(path)

    monkeypatch.setattr(synchronization, "_PROCESS_CLEANUP_SECONDS", 0.05)
    monkeypatch.setattr(synchronization.os, "scandir", uncertain_proc)
    if sys.platform == "darwin":
        import libresbx.darwin_processes as darwin_processes
        def unavailable_group(*_args, **_kwargs):
            raise OSError("process group inventory unavailable")
        monkeypatch.setattr(darwin_processes, "live_group_members", unavailable_group)


    outcome = run_sync_hooks(
        (hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment=dict(os.environ),
        writable_exposures=(),
        driver=SyncHookDriverBinding(_materialize),
        dependencies=SyncHookDependencies(
            make_tempdir=lambda **kwargs: tempfile.mkdtemp(dir=tmp_path, **kwargs)
        ),
        timeout=0.05,
    )

    assert not outcome.succeeded
    assert outcome.host_may_have_changed
    assert outcome.cleanup_failed
    assert outcome.hooks == ()
    assert "process cleanup failed" in outcome.failure
    assert "remained alive after terminate/kill" in outcome.failure
    assert not tuple(tmp_path.glob("libresbx-sync-*"))


def test_sync_client_run_popen_and_copy_use_only_environment_helper(tmp_path):
    calls = tmp_path / "calls.jsonl"
    helper = _executable(
        tmp_path / "driver-neutral-helper",
        body=(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            f"calls = pathlib.Path({str(calls)!r})\n"
            "with calls.open('a') as stream:\n"
            "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "if sys.argv[1:3] == ['cat', '--']:\n"
            "    sys.stdout.buffer.write(pathlib.Path(sys.argv[3]).read_bytes())\n"
            "elif sys.argv[1:3] == ['tee', '--']:\n"
            "    pathlib.Path(sys.argv[3]).write_bytes(sys.stdin.buffer.read())\n"
            "elif sys.argv[1:] == ['duplex']:\n"
            "    sys.stdout.buffer.write(sys.stdin.buffer.read().upper())\n"
            "elif sys.argv[1:] == ['fail']:\n"
            "    raise SystemExit(7)\n"
        ),
    )
    environment = {**os.environ, "LIBRESBX_GUEST_EXEC": helper}

    completed = run(
        ("duplex",), input=b"one", stdout=subprocess.PIPE, env=environment
    )
    assert completed.stdout == b"ONE"
    process = popen(
        ("duplex",),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=environment,
    )
    assert process.communicate(b"two") == (b"TWO", None)
    assert process.returncode == 0
    with pytest.raises(subprocess.CalledProcessError):
        run(("fail",), env=environment)

    guest_source = tmp_path / "guest-source"
    host_copy = tmp_path / "host-copy"
    guest_copy = tmp_path / "guest-copy"
    guest_source.write_bytes(b"from guest")
    copy_from(str(guest_source), host_copy, env=environment)
    assert host_copy.read_bytes() == b"from guest"
    host_copy.write_bytes(b"to guest")
    copy_to(host_copy, str(guest_copy), env=environment)
    assert guest_copy.read_bytes() == b"to guest"

    recorded = [json.loads(line) for line in calls.read_text().splitlines()]
    assert recorded == [
        ["duplex"],
        ["duplex"],
        ["fail"],
        ["cat", "--", str(guest_source)],
        ["tee", "--", str(guest_copy)],
    ]
    assert "microsandbox" not in Path(helper).read_text().lower()


@pytest.mark.parametrize("client", (run, popen))
@pytest.mark.parametrize(
    ("keyword", "value"),
    (("executable", "/bin/true"), ("shell", True)),
)
def test_sync_client_rejects_subprocess_wrapper_bypass(client, keyword, value):
    with pytest.raises(TypeError, match=keyword):
        client(
            ("ignored",),
            env={"LIBRESBX_GUEST_EXEC": "/bin/false"},
            **{keyword: value},
        )


@pytest.mark.parametrize("client", (run, popen))
@pytest.mark.parametrize("argv", ("command", b"command"))
def test_sync_client_rejects_string_and_bytes_argv(client, argv):
    with pytest.raises(TypeError, match="sequence"):
        client(argv, env={"LIBRESBX_GUEST_EXEC": "/bin/false"})


def test_materialization_infrastructure_failure_is_pre_start_outcome(tmp_path):
    hook = _hook(tmp_path, "version-gated")

    def materialize(_private_directory):
        raise InfrastructureFailure(
            "Synchronization hooks require Microsandbox 0.6.6 or newer"
        )

    outcome = run_sync_hooks(
        (hook,),
        reason="sync",
        host_project=str(tmp_path),
        guest_root="/workspace",
        host_environment={},
        writable_exposures=(),
        driver=SyncHookDriverBinding(materialize),
        dependencies=_dependencies(
            tmp_path, lambda *_args, **_kwargs: pytest.fail("must not run")
        ),
    )

    assert not outcome.succeeded
    assert outcome.hooks == ()
    assert not outcome.host_may_have_changed
    assert not outcome.cleanup_failed
    assert "Microsandbox 0.6.6" in outcome.failure
    assert not tuple(tmp_path.glob("libresbx-sync-*"))
