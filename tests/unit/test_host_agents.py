"""Host-native Codex and Claude payload resolution contracts."""

import json
import os
import signal
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import libresbx.host_agents as host_agents
from libresbx.host_agents import (
    BoundedOutputExceeded,
    HostAgentDependencies,
    HostAgentVersion,
    VERSION_OUTPUT_LIMIT,
    _fingerprint,
    _probe_version,
    _run_with_bounded_output,
    resolve_host_agent,
)


def _elf(path):
    header = bytearray(64)
    header[:7] = b"\x7fELF\x02\x01\x01"
    header[18:20] = (62).to_bytes(2, "little")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header)
    path.chmod(0o755)
    return path


def _official_codex_install(tmp_path):
    root = tmp_path / "lib" / "node_modules" / "@openai" / "codex"
    launcher = root / "bin" / "codex.js"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/usr/bin/env node\n")
    launcher.chmod(0o755)
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "@openai/codex",
                "optionalDependencies": {"@openai/codex-linux-x64": "1.2.3"},
            }
        )
    )
    platform_root = root / "node_modules" / "@openai" / "codex-linux-x64"
    platform_root.mkdir(parents=True)
    (platform_root / "package.json").write_text(
        json.dumps({"name": "@openai/codex-linux-x64"})
    )
    target = platform_root / "vendor" / "x86_64-unknown-linux-musl"
    command = _elf(target / "bin" / "codex")
    support = target / "codex-package.json"
    support.write_text("{}")
    return launcher, target, command, support


def _dependencies(
    command,
    *,
    version_status=0,
    version_output=None,
    version_error=b"",
    **overrides,
):
    def bounded_run(argv, **kwargs):
        assert tuple(argv) == (str(argv[0]), "--version")
        assert kwargs["timeout"] == 10
        assert kwargs["output_limit"] == VERSION_OUTPUT_LIMIT
        marker = (
            version_output
            if version_output is not None
            else f"{command.name} 1.2.3".encode()
        )
        return subprocess.CompletedProcess(
            argv, version_status, marker, version_error
        )

    values = {
        "which": lambda _name, _path: str(command),
        "bounded_run": bounded_run,
        "system": lambda: "Linux",
        "machine": lambda: "x86_64",
    }
    values.update(overrides)
    return HostAgentDependencies(**values)


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_direct_elf_resolves_only_the_canonical_executable(tmp_path, agent):
    command = _elf(tmp_path / "install" / agent)
    alias = tmp_path / "bin" / agent
    alias.parent.mkdir()
    alias.symlink_to(command)

    payload = resolve_host_agent(
        agent,
        environment={"PATH": str(alias.parent)},
        dependencies=_dependencies(alias),
    )

    assert payload is not None
    assert payload.source == str(command)
    assert payload.directory is False
    destination = {
        "codex": "/opt/libresbx/host-tools/codex/bin/codex",
        "claude": "/opt/libresbx/host-tools/claude/claude",
    }[agent]
    assert payload.guest_source == destination
    assert payload.executable == payload.guest_source
    assert payload.mount_specification == (
        f"{command}:{destination}:ro"
    )
    assert payload.script == (
        f'{agent}=exec {destination} "$@"'
    )
    assert payload.version == HostAgentVersion(
        0, f"{alias.name} 1.2.3".encode(), b""
    )


def test_official_codex_npm_layout_mounts_only_the_bounded_musl_target(tmp_path):
    launcher, target, command, _support = _official_codex_install(tmp_path)
    platform_root = target.parents[1]
    sibling = platform_root / "vendor" / "aarch64-unknown-linux-musl" / "secret"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("not exposed")

    payload = resolve_host_agent(
        "codex",
        environment={"PATH": "/unused"},
        dependencies=_dependencies(launcher, version_output=b"codex-cli 1.2.3"),
    )

    assert payload is not None
    assert payload.source == str(target)
    assert payload.directory is True
    assert payload.executable == "/opt/libresbx/host-tools/codex/bin/codex"
    assert payload.mount_specification == (
        f"{target}:/opt/libresbx/host-tools/codex:ro"
    )
    assert str(sibling) not in payload.mount_specification
    assert command.exists()


def test_payload_retains_byte_exact_host_status_stdout_and_stderr(tmp_path):
    command = _elf(tmp_path / "claude")
    payload = resolve_host_agent(
        "claude",
        environment={},
        dependencies=_dependencies(
            command,
            version_output=b"claude-cli 1.2.3\x00\n",
            version_error=b"diagnostic:\xff\n",
        ),
    )

    assert payload is not None
    assert payload.version == HostAgentVersion(
        0, b"claude-cli 1.2.3\x00\n", b"diagnostic:\xff\n"
    )


def test_directory_fingerprint_is_traversal_order_independent(tmp_path):
    launcher, _target, _command, _support = _official_codex_install(tmp_path)
    dependencies = _dependencies(launcher, version_output=b"codex-cli 1.2.3")
    first = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert first is not None

    reverse = HostAgentDependencies(
        **{
            **dependencies.__dict__,
            "listdir": lambda path: list(reversed(os.listdir(path))),
        }
    )
    second = resolve_host_agent("codex", environment={}, dependencies=reverse)

    assert second is not None
    assert second.fingerprint == first.fingerprint


def test_directory_fingerprint_detects_entry_type_change(tmp_path):
    launcher, _target, _command, support = _official_codex_install(tmp_path)
    dependencies = _dependencies(launcher, version_output=b"codex-cli 1.2.3")
    first = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert first is not None

    support.unlink()
    support.mkdir()
    second = resolve_host_agent("codex", environment={}, dependencies=dependencies)

    assert second is not None
    assert second.fingerprint != first.fingerprint


def test_directory_fingerprint_detects_relative_path_change_alone(tmp_path):
    launcher, target, _command, support = _official_codex_install(tmp_path)
    dependencies = _dependencies(launcher, version_output=b"codex-cli 1.2.3")
    first = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert first is not None
    target_metadata = target.stat()
    support.rename(target / "renamed-package.json")
    os.utime(
        target,
        ns=(target_metadata.st_atime_ns, target_metadata.st_mtime_ns),
    )

    second = resolve_host_agent("codex", environment={}, dependencies=dependencies)

    assert second is not None
    assert second.fingerprint != first.fingerprint


@pytest.mark.parametrize("entry_kind", ["symlink", "fifo"])
def test_directory_payload_rejects_symlink_and_special_entries(tmp_path, entry_kind):
    launcher, target, _command, _support = _official_codex_install(tmp_path)
    entry = target / "unsafe"
    if entry_kind == "symlink":
        entry.symlink_to(target / "codex-package.json")
    else:
        os.mkfifo(entry)

    assert (
        resolve_host_agent(
            "codex",
            environment={},
            dependencies=_dependencies(
                launcher, version_output=b"codex-cli 1.2.3"
            ),
        )
        is None
    )


def test_directory_payload_rejects_traversal_names_from_enumerator(tmp_path):
    launcher, _target, _command, _support = _official_codex_install(tmp_path)
    dependencies = _dependencies(
        launcher,
        version_output=b"codex-cli 1.2.3",
        listdir=lambda _path: [".."],
    )

    assert resolve_host_agent("codex", environment={}, dependencies=dependencies) is None


def test_fingerprint_is_stable_and_excludes_atime(tmp_path):
    command = _elf(tmp_path / "codex")
    dependencies = _dependencies(command, version_output=b"codex-cli 1.2.3")

    first = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert first is not None
    metadata = command.stat()
    os.utime(
        command,
        ns=(metadata.st_atime_ns + 10_000_000_000, metadata.st_mtime_ns),
    )
    second = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert second is not None
    os.utime(
        command,
        ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1),
    )
    third = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert third is not None

    assert first.fingerprint == second.fingerprint
    assert third.fingerprint != first.fingerprint


def test_fingerprint_changes_for_source_version_path_mode_size_and_mtime(tmp_path):
    first_command = _elf(tmp_path / "one" / "codex")
    second_command = _elf(tmp_path / "two" / "codex")
    first_stat = first_command.stat()
    os.chmod(second_command, first_stat.st_mode)
    os.utime(
        second_command,
        ns=(first_stat.st_atime_ns, first_stat.st_mtime_ns),
    )

    def resolve(command, output=b"codex-cli 1.2.3"):
        payload = resolve_host_agent(
            "codex",
            environment={},
            dependencies=_dependencies(command, version_output=output),
        )
        assert payload is not None
        return payload.fingerprint

    baseline = resolve(first_command)
    assert resolve(second_command) != baseline
    assert resolve(first_command, b"codex-cli 1.2.4") != baseline

    renamed = tmp_path / "one" / "renamed"
    first_command.rename(renamed)
    assert resolve(renamed) != baseline
    renamed.rename(first_command)

    first_command.chmod(0o700)
    mode_changed = resolve(first_command)
    assert mode_changed != baseline
    first_command.chmod(0o755)

    first_command.write_bytes(first_command.read_bytes() + b"x")
    first_command.chmod(0o755)
    size_changed = resolve(first_command)
    assert size_changed != baseline

    metadata = first_command.stat()
    os.utime(
        first_command,
        ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1),
    )
    assert resolve(first_command) != size_changed


@pytest.mark.parametrize("changed_field", ["path", "type", "mode", "size", "mtime"])
def test_fingerprint_detects_each_entry_field_independently(changed_field):
    root = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o755,
        st_size=20,
        st_mtime_ns=30,
    )
    entry = {
        "kind": "file",
        "mode": 0o755,
        "size": 40,
        "mtime": 50,
    }
    name = "entry"

    def fingerprint():
        def lstat(path):
            if path == "/payload":
                return root
            file_type = (
                stat.S_IFDIR if entry["kind"] == "directory" else stat.S_IFREG
            )
            return SimpleNamespace(
                st_mode=file_type | entry["mode"],
                st_size=entry["size"],
                st_mtime_ns=entry["mtime"],
            )

        return _fingerprint(
            "/payload",
            directory=True,
            version=HostAgentVersion(0, b"codex-cli 1.2.3\n", b""),
            dependencies=HostAgentDependencies(
                lstat=lstat,
                listdir=lambda path: [name] if path == "/payload" else [],
            ),
        )

    baseline = fingerprint()
    if changed_field == "path":
        name = "renamed"
    elif changed_field == "type":
        entry["kind"] = "directory"
    elif changed_field == "mode":
        entry["mode"] = 0o700
    elif changed_field == "size":
        entry["size"] = 41
    else:
        entry["mtime"] = 51

    assert fingerprint() != baseline


@pytest.mark.parametrize(
    "dependencies",
    [
        HostAgentDependencies(which=lambda _name, _path: None),
        HostAgentDependencies(
            which=lambda _name, _path: "/missing",
            system=lambda: "Darwin",
            machine=lambda: "x86_64",
        ),
    ],
)
def test_absence_or_incompatible_platform_chooses_fallback(dependencies):
    assert resolve_host_agent("codex", environment={}, dependencies=dependencies) is None


def test_invalid_elf_or_version_error_chooses_fallback(tmp_path):
    command = tmp_path / "claude"
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    assert (
        resolve_host_agent(
            "claude",
            environment={},
            dependencies=_dependencies(command),
        )
        is None
    )
    _elf(command)
    assert (
        resolve_host_agent(
            "claude",
            environment={},
            dependencies=_dependencies(command, version_status=2),
        )
        is None
    )


@pytest.mark.parametrize(
    ("stdout", "stderr"),
    [
        (b"codex " + b"x" * VERSION_OUTPUT_LIMIT, b""),
        (b"codex", b"x" * (VERSION_OUTPUT_LIMIT + 1)),
    ],
)
def test_oversized_host_version_output_chooses_fallback(tmp_path, stdout, stderr):
    command = _elf(tmp_path / "codex")

    assert (
        resolve_host_agent(
            "codex",
            environment={},
            dependencies=_dependencies(
                command,
                version_output=stdout,
                version_error=stderr,
            ),
        )
        is None
    )


def test_host_version_probe_rejects_aggregate_output_overflow():
    command = "/fixture/codex"
    calls = []

    def bounded_run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        half = kwargs["output_limit"] // 2
        return subprocess.CompletedProcess(
            argv,
            0,
            b"codex " + b"o" * (half - 6),
            b"e" * (half + 1),
        )

    assert (
        _probe_version(
            "codex",
            command,
            HostAgentDependencies(bounded_run=bounded_run),
        )
        is None
    )
    assert len(calls) == 1


def test_bounded_probe_overflow_fails_when_sigterm_handler_exits_zero(tmp_path):
    pid_file = tmp_path / "overflow-zero-pid"
    output_limit = 4096
    command = (
        sys.executable,
        "-c",
        "import os,pathlib,signal,time;"
        "signal.signal(signal.SIGTERM, lambda *_: os._exit(0));"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        "os.write(1,b'o'*3000);"
        "os.write(2,b'e'*3000);"
        "time.sleep(60)",
    )

    with pytest.raises(BoundedOutputExceeded) as raised:
        _run_with_bounded_output(
            command,
            timeout=5,
            output_limit=output_limit,
        )

    pid = int(pid_file.read_text())
    assert raised.value.cmd == command
    assert raised.value.limit == output_limit
    assert raised.value.returncode == 0
    assert len(raised.value.output) + len(raised.value.stderr) == output_limit
    assert b"o" in raised.value.output
    assert b"e" in raised.value.stderr
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


def test_bounded_probe_timeout_kills_and_reaps_the_real_child(tmp_path):
    pid_file = tmp_path / "pid"
    command = (
        sys.executable,
        "-c",
        "import os,time,pathlib;"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        "time.sleep(60)",
    )

    with pytest.raises(subprocess.TimeoutExpired):
        _run_with_bounded_output(
            command,
            timeout=0.5,
            output_limit=VERSION_OUTPUT_LIMIT,
        )

    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.parametrize("trigger", ("overflow", "timeout"))
def test_bounded_probe_escalates_ignored_term_closes_readers_and_reaps(
    tmp_path, monkeypatch, trigger
):
    pid_file = tmp_path / f"{trigger}-pid"
    if trigger == "overflow":
        writes = (
            f"os.write(1, b'o' * {VERSION_OUTPUT_LIMIT // 2 + 1});"
            f"os.write(2, b'e' * {VERSION_OUTPUT_LIMIT // 2 + 1});"
        )
        timeout = 5.0
    else:
        writes = "os.write(1,b'out');os.write(2,b'err');"
        timeout = 0.25
    command = (
        sys.executable,
        "-c",
        "import os,pathlib,signal,time;"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        f"{writes}"
        "time.sleep(60)",
    )
    real_popen = subprocess.Popen
    real_killpg = os.killpg
    tracked_streams = []
    signals = []

    class TrackedStream:
        def __init__(self, stream):
            self._stream = stream
            self.closed_by_runner = False

        def read(self, size):
            return self._stream.read(size)

        def close(self):
            self.closed_by_runner = True
            self._stream.close()

    def tracked_popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        assert process.stdout is not None
        assert process.stderr is not None
        process.stdout = TrackedStream(process.stdout)
        process.stderr = TrackedStream(process.stderr)
        tracked_streams.extend((process.stdout, process.stderr))
        return process

    def record_signal(process_group, signum):
        signals.append((process_group, signum))
        real_killpg(process_group, signum)

    monkeypatch.setattr(host_agents, "_READER_CLEANUP_TIMEOUT", 0.1)
    monkeypatch.setattr(host_agents.subprocess, "Popen", tracked_popen)
    monkeypatch.setattr(host_agents.os, "killpg", record_signal)

    pid = None
    try:
        if trigger == "overflow":
            with pytest.raises(BoundedOutputExceeded) as raised:
                _run_with_bounded_output(
                    command,
                    timeout=timeout,
                    output_limit=VERSION_OUTPUT_LIMIT,
                )
            assert len(raised.value.output) + len(raised.value.stderr) == (
                VERSION_OUTPUT_LIMIT
            )
        else:
            with pytest.raises(subprocess.TimeoutExpired) as raised:
                _run_with_bounded_output(
                    command,
                    timeout=timeout,
                    output_limit=VERSION_OUTPUT_LIMIT,
                )
            assert raised.value.output == b"out"
            assert raised.value.stderr == b"err"

        pid = int(pid_file.read_text())
        assert signals == [(pid, signal.SIGTERM), (pid, signal.SIGKILL)]
        assert len(tracked_streams) == 2
        assert all(stream.closed_by_runner for stream in tracked_streams)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)
    finally:
        if pid is None and pid_file.exists():
            pid = int(pid_file.read_text())
        if pid is not None:
            try:
                real_killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass


def test_bounded_probe_reaps_descendant_that_inherits_output_pipes(tmp_path):
    pid_file = tmp_path / "descendant-pid"
    descendant = "import time;time.sleep(60)"
    child = (
        "import os,pathlib,subprocess,sys;"
        f"process=subprocess.Popen([sys.executable,'-c',{descendant!r}]);"
        f"pathlib.Path({str(pid_file)!r}).write_text("
        "f'{os.getpid()} {os.getpgrp()} {process.pid} "
        "{os.getpgid(process.pid)}');"
        "os.write(1,b'complete')"
    )
    started = time.monotonic()

    completed = _run_with_bounded_output(
        [sys.executable, "-c", child],
        timeout=0.5,
        output_limit=VERSION_OUTPUT_LIMIT,
    )

    assert time.monotonic() - started < 2
    assert completed.returncode == 0
    assert completed.stdout == b"complete"
    assert completed.stderr == b""
    direct_pid, process_group, pid, descendant_group = map(
        int, pid_file.read_text().split()
    )
    assert process_group == direct_pid
    assert descendant_group == process_group
    reap_deadline = time.monotonic() + 1
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        if time.monotonic() >= reap_deadline:
            pytest.fail("bounded probe descendant was not reaped")
        time.sleep(0.01)


@pytest.mark.parametrize("interruption", (KeyboardInterrupt, SystemExit))
def test_bounded_probe_escalates_ignored_term_and_reaps_before_interrupt(
    tmp_path, monkeypatch, interruption
):
    pid_file = tmp_path / f"interrupted-{interruption.__name__}.pid"
    command = (
        sys.executable,
        "-c",
        "import os,pathlib,signal,time;"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        "time.sleep(60)",
    )
    real_sleep = time.sleep
    real_killpg = os.killpg
    sleep_calls = 0
    signals = []

    def interrupt_after_start(duration):
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 1:
            deadline = time.monotonic() + 2
            while not pid_file.exists() and time.monotonic() < deadline:
                real_sleep(0.01)
            raise interruption()
        real_sleep(duration)

    def record_signal(process_group, signum):
        signals.append((process_group, signum))
        real_killpg(process_group, signum)

    monkeypatch.setattr(host_agents, "_READER_CLEANUP_TIMEOUT", 0.1)
    monkeypatch.setattr(host_agents.time, "sleep", interrupt_after_start)
    monkeypatch.setattr(host_agents.os, "killpg", record_signal)

    pid = None
    try:
        with pytest.raises(interruption):
            _run_with_bounded_output(
                command,
                timeout=float("inf"),
                output_limit=VERSION_OUTPUT_LIMIT,
            )

        pid = int(pid_file.read_text())
        assert signals == [(pid, signal.SIGTERM), (pid, signal.SIGKILL)]
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)
    finally:
        if pid is None and pid_file.exists():
            pid = int(pid_file.read_text())
        if pid is not None:
            try:
                real_killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass


def test_bounded_probe_signals_owned_group_before_reaping_leader(monkeypatch):
    events = []

    class Stream:
        def read(self, _size):
            return b""

        def close(self):
            pass

    class Process:
        pid = 4242
        stdout = Stream()
        stderr = Stream()

        def wait(self, timeout=None):
            events.append(("reap", timeout))
            return 7

    def waitid(idtype, pid, options):
        assert idtype == os.P_PID
        assert pid == Process.pid
        assert options & os.WNOWAIT
        events.append(("observe-unreaped",))
        return SimpleNamespace(si_pid=pid)

    def killpg(pid, signum):
        assert pid == Process.pid
        assert not any(event[0] == "reap" for event in events)
        events.append(("signal-group", signum))

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: Process())
    if sys.platform == "darwin":
        import libresbx.darwin_processes as darwin_processes
        def observe(pid):
            assert pid == Process.pid
            events.append(("observe-unreaped",))
            return True
        monkeypatch.setattr(darwin_processes, "child_exited", observe)
    else:
        monkeypatch.setattr(os, "waitid", waitid)
    monkeypatch.setattr(os, "killpg", killpg)

    completed = _run_with_bounded_output(
        ["fixture"],
        timeout=1,
        output_limit=VERSION_OUTPUT_LIMIT,
    )

    assert completed.returncode == 7
    assert events == [
        ("observe-unreaped",),
        ("signal-group", signal.SIGKILL),
        ("reap", None),
    ]


def test_programming_defects_in_discovery_dependencies_surface():
    def broken_system():
        raise RuntimeError("fixture programming defect")

    with pytest.raises(RuntimeError, match="programming defect"):
        resolve_host_agent(
            "codex",
            environment={},
            dependencies=HostAgentDependencies(system=broken_system),
        )
