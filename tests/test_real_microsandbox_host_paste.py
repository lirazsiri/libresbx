"""Explicit opt-in proof for host paste through a real Microsandbox workload."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import signal
import stat
import struct
import subprocess
import termios
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import NoReturn

import pytest

import libresbx.host_paste as host_paste_module
from libresbx.host_paste import (
    BRACKETED_PASTE_END,
    BRACKETED_PASTE_START,
    CTRL_V,
    HostPasteDependencies,
    run_input_pty,
)
from libresbx.microsandbox_backend import (
    MicrosandboxDependencies,
    MicrosandboxPlan,
    MicrosandboxSession,
)


REAL_MODE = "LIBRESBX_REAL_HOST_PASTE"
MSB_EXECUTABLE = "LIBRESBX_TEST_MSB"
MSB_HOME = "LIBRESBX_TEST_MSB_HOME"
MSB_IMAGE = "LIBRESBX_TEST_MSB_IMAGE"
INITIAL_SIZE = (31, 91)
RESIZED_SIZE = (47, 123)
GUEST_PATHS = (
    "/tmp/libresbx-paste-realhostpaste-1-first_payload.txt",
    "/tmp/libresbx-paste-realhostpaste-2-second_fixture_.txt",
)
PROVIDER = "/fixture/wl-paste"
WAIT_SECONDS = 300.0


def _fail(message: str) -> NoReturn:
    pytest.fail(message)


def _required_resolved_path(variable: str, *, directory: bool) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        _fail(f"{variable} is required when {REAL_MODE}=1")
    path = Path(raw)
    if not path.is_absolute():
        _fail(f"{variable} must be an absolute path: {raw!r}")
    try:
        resolved = path.resolve(strict=True)
        observed = path.stat()
    except OSError as error:
        _fail(f"{variable} is unavailable: {raw!r}: {error}")
    if resolved != path:
        _fail(f"{variable} must already be resolved: {path} -> {resolved}")
    expected = (
        stat.S_ISDIR(observed.st_mode)
        if directory
        else stat.S_ISREG(observed.st_mode)
    )
    if not expected:
        kind = "directory" if directory else "regular file"
        _fail(f"{variable} must name a {kind}: {path}")
    if not directory and not os.access(path, os.X_OK):
        _fail(f"{variable} must name an executable regular file: {path}")
    return path


def _runtime_inputs() -> tuple[Path, Path, str]:
    if os.environ.get(REAL_MODE) != "1":
        pytest.skip(f"real host-paste proof requires {REAL_MODE}=1")
    msb = _required_resolved_path(MSB_EXECUTABLE, directory=False)
    msb_home = _required_resolved_path(MSB_HOME, directory=True)
    image = os.environ.get(MSB_IMAGE)
    if image is None or not image.strip():
        _fail(f"{MSB_IMAGE} is required when {REAL_MODE}=1")
    if image != image.strip() or "\0" in image:
        _fail(f"{MSB_IMAGE} must be a nonempty normalized image reference")
    return msb, msb_home, image


def _run(
    argv: tuple[str, ...],
    *,
    environment: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _require_success(
    result: subprocess.CompletedProcess[str], operation: str
) -> None:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )


def _preflight(
    msb: Path,
    *,
    environment: dict[str, str],
    sandbox_name: str,
) -> None:
    """Fail, never skip, after explicit real mode has been selected."""

    doctor = _run((str(msb), "doctor"), environment=environment, timeout=120)
    _require_success(doctor, "real Microsandbox doctor preflight")
    listing = _run(
        (str(msb), "list", "--format", "json"),
        environment=environment,
        timeout=120,
    )
    _require_success(listing, "real Microsandbox list preflight")
    try:
        records = json.loads(listing.stdout)
    except json.JSONDecodeError as error:
        pytest.fail(f"real Microsandbox list returned invalid JSON: {error}")
    assert isinstance(records, list), "real Microsandbox list must return a JSON list"
    names = {
        item.get("name") for item in records if isinstance(item, dict)
    }
    assert sandbox_name not in names, (
        "refusing to reuse or remove a pre-existing real-test sandbox",
        sandbox_name,
    )


def _cleanup_exact_sandbox(
    msb: Path,
    *,
    environment: dict[str, str],
    sandbox_name: str,
) -> str | None:
    try:
        removal = _run(
            (str(msb), "rm", "--force", "--quiet", sandbox_name),
            environment=environment,
            timeout=180,
        )
        listing = _run(
            (str(msb), "list", "--format", "json"),
            environment=environment,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return f"exact-sandbox cleanup raised {error!r}"
    if listing.returncode != 0:
        return (
            "exact-sandbox cleanup could not list final state: "
            f"rm-exit={removal.returncode}, list-exit={listing.returncode}, "
            f"rm-stderr={removal.stderr!r}, list-stderr={listing.stderr!r}"
        )
    try:
        records = json.loads(listing.stdout)
    except json.JSONDecodeError as error:
        return f"exact-sandbox cleanup list returned invalid JSON: {error}"
    if not isinstance(records, list):
        return "exact-sandbox cleanup list returned a non-list document"
    names = {
        item.get("name") for item in records if isinstance(item, dict)
    }
    if sandbox_name in names:
        return (
            f"sandbox {sandbox_name!r} remains after rm exit={removal.returncode}; "
            f"rm-stderr={removal.stderr!r}"
        )
    return None


def _raise_primary_or_cleanup(
    primary: BaseException | None,
    traceback,
    cleanup_problem: str | None,
) -> None:
    """Preserve both failures without Python 3.11-only exception notes."""

    if primary is not None:
        if cleanup_problem is not None:
            combined = AssertionError(
                f"primary failure: {primary!r}; cleanup also failed: "
                f"{cleanup_problem}"
            )
            raise combined from primary.with_traceback(traceback)
        raise primary.with_traceback(traceback)
    assert cleanup_problem is None, cleanup_problem


def _set_winsize(descriptor: int, size: tuple[int, int]) -> None:
    rows, columns = size
    fcntl.ioctl(
        descriptor,
        termios.TIOCSWINSZ,
        struct.pack("HHHH", rows, columns, 0, 0),
    )


def _wait_for(path: Path, stop: threading.Event) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not path.exists():
        if stop.is_set():
            raise RuntimeError(f"real host-paste driver stopped before {path.name}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"timed out waiting for guest evidence {path.name}")
        time.sleep(0.01)


def _guest_agent_source() -> str:
    """Return a dependency-free guest probe named like the managed agent."""

    return f"""#!/usr/bin/env python3
import errno
import fcntl
import json
import os
import signal
import struct
import sys
import termios
import time
import tty
from pathlib import Path

root = Path(sys.argv[1])
mode = sys.argv[2]
paths = {GUEST_PATHS!r}

def window_size():
    return list(struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, b"\\0" * 8))[:2])

topology = {{
    "stdin_tty": os.isatty(0),
    "fd0_tty": os.ttyname(0),
    "session_leader": os.getsid(0) == os.getpid(),
    "fd0_foreground": os.tcgetpgrp(0) == os.getpgrp(),
    "initial_size": window_size(),
}}
terminal = os.open("/dev/tty", os.O_RDWR)
try:
    topology.update({{
        "dev_tty_open": True,
        "dev_tty_foreground": os.tcgetpgrp(terminal) == os.getpgrp(),
        "same_foreground_group": os.tcgetpgrp(terminal) == os.tcgetpgrp(0),
        "same_terminal_mode": termios.tcgetattr(terminal) == termios.tcgetattr(0),
    }})
finally:
    os.close(terminal)
(root / f"{{mode}}-topology.json").write_text(json.dumps(topology))
print(f"direct-stdout-{{mode}}", flush=True)
os.write(2, f"direct-stderr-{{mode}}\\n".encode())

if mode == "eof":
    tty.setraw(0)
    sighup_seen = False
    def hungup(_received, _frame):
        global sighup_seen
        sighup_seen = True
    signal.signal(signal.SIGHUP, hungup)
    eof_terminal = os.isatty(0)
    eof_attributes = termios.tcgetattr(0)
    eof_raw = not bool(eof_attributes[3] & (termios.ICANON | termios.ECHO))
    (root / "eof-ready").write_text("ready")
    try:
        payload = os.read(0, 1)
        error_number = None
        payload_hex = payload.hex()
    except OSError as error:
        error_number = error.errno
        payload_hex = None
    hangup = payload_hex == "" or error_number == errno.EIO
    (root / "eof-result.json").write_text(json.dumps({{
        "terminal": eof_terminal,
        "raw_mode": eof_raw,
        "payload": payload_hex,
        "errno": error_number,
        "sighup_seen": sighup_seen,
        "hangup": hangup,
    }}))
    raise SystemExit(41 if hangup else 42)

signal_seen = False
def interrupted(_received, _frame):
    global signal_seen
    signal_seen = True
    (root / "external-signal").write_text("SIGINT")

signal.signal(signal.SIGINT, interrupted)
expected = b"ordinary-input"
for path in paths:
    expected += b"\\x1b[200~" + path.encode() + b"\\x1b[201~"
expected += b"\\x03"
tty.setraw(0)
(root / "active").write_text("ready")
received = b""
while len(received) < len(expected):
    chunk = os.read(0, len(expected) - len(received))
    if not chunk:
        raise RuntimeError("stdin closed before the injected paths arrived")
    received += chunk
if received != expected:
    raise RuntimeError(f"unexpected PTY input: {{received!r}}")
contents = [Path(path).read_text() for path in paths]
(root / "input-result.json").write_text(json.dumps({{
    "input_hex": received.hex(),
    "paths": list(paths),
    "contents": contents,
    "ctrl_c_byte": received.endswith(b"\\x03"),
}}))
while not signal_seen:
    signal.pause()
deadline = time.monotonic() + 30
while window_size() != {list(RESIZED_SIZE)!r}:
    if time.monotonic() >= deadline:
        raise RuntimeError(f"resize was not propagated: {{window_size()!r}}")
    time.sleep(0.01)
(root / "resized.json").write_text(json.dumps(window_size()))
while os.read(0, 1) != b"q":
    pass
raise SystemExit(37)
"""


def test_real_host_paste_uses_active_guest_pty_and_only_named_sandbox(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    msb, msb_home, image = _runtime_inputs()
    project = tmp_path / "live host-paste project"
    isolated_home = tmp_path / "isolated-home"
    clipboard_root = tmp_path / "clipboard sources"
    project.mkdir()
    isolated_home.mkdir()
    clipboard_root.mkdir()
    agent = project / "codex"
    agent.write_text(_guest_agent_source())
    agent.chmod(0o700)
    sources = (
        clipboard_root / "first payload.txt",
        clipboard_root / "second [fixture].txt",
    )
    contents = ("first real payload\n", "second real payload\n")
    for source, content in zip(sources, contents):
        source.write_text(content)

    environment = os.environ.copy()
    environment.update(
        {
            "HOME": str(isolated_home),
            "MSB_HOME": str(msb_home),
            "PATH": "/usr/bin:/bin",
            "SBX_DEFAULT_IMAGE": image,
        }
    )
    monkeypatch.setenv("MSB_HOME", str(msb_home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    plan = MicrosandboxPlan.build(
        str(project),
        command=(str(agent), str(project), "paste"),
        image=image,
        agent="codex",
        tty=True,
        host_environment=environment,
    )
    _preflight(
        msb,
        environment=environment,
        sandbox_name=plan.sandbox_name,
    )

    provider_calls: list[tuple[str, ...]] = []
    copy_calls: list[tuple[str, ...]] = []
    real_bounded_run = HostPasteDependencies().run_bounded

    def which(command: str) -> str | None:
        return PROVIDER if command == "wl-paste" else None

    def run_bounded(
        argv: tuple[str, ...] | list[str],
        *,
        timeout: float | None,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]:
        command = tuple(argv)
        if command[0] == PROVIDER:
            provider_calls.append(command)
            if command == (PROVIDER, "--list-types"):
                stdout = b"text/uri-list\nimage/png\n"
            elif command == (PROVIDER, "--type", "text/uri-list"):
                stdout = (
                    "\r\n".join(source.as_uri() for source in sources) + "\r\n"
                ).encode()
            else:
                raise AssertionError(f"unexpected fake provider argv: {command!r}")
            return subprocess.CompletedProcess(command, 0, stdout, b"")

        assert command[0] == str(msb), command
        assert command[1] == "copy", command
        assert (project / "active").is_file(), (
            "msb copy was not concurrent with the active guest workload",
            command,
        )
        assert command[3].startswith(f"{plan.sandbox_name}:"), command
        copy_calls.append(command)
        return real_bounded_run(
            command,
            timeout=timeout,
            output_limit=output_limit,
        )

    paste_dependencies = HostPasteDependencies(
        which=which,
        run_bounded=run_bounded,
        token=lambda: "realhostpaste",
    )
    exec_popen_calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_popen = host_paste_module.subprocess.Popen

    def recording_popen(argv, *args, **kwargs):
        command = (argv,) if isinstance(argv, str) else tuple(argv)
        if len(command) > 1 and command[:2] == (str(msb), "exec"):
            assert "stdout" not in kwargs
            assert "stderr" not in kwargs
            exec_popen_calls.append((command, dict(kwargs)))
        return real_popen(argv, *args, **kwargs)

    monkeypatch.setattr(host_paste_module.subprocess, "Popen", recording_popen)
    baseline_descriptors = len(os.listdir("/proc/self/fd"))
    primary_error: BaseException | None = None
    primary_traceback = None
    cleanup_problem: str | None = None
    try:
        for mode, expected_status in (("paste", 37), ("eof", 41)):
            active_plan = replace(
                plan,
                command=(str(agent), str(project), mode),
            )
            host_master, host_slave = os.openpty()
            host_master_open = True
            stop = threading.Event()
            driver_errors: list[BaseException] = []
            driver: threading.Thread | None = None
            driver_started = False
            session: MicrosandboxSession | None = None

            def close_host_master() -> None:
                nonlocal host_master_open
                if host_master_open:
                    host_master_open = False
                    try:
                        os.close(host_master)
                    except OSError:
                        pass

            def drive() -> None:
                try:
                    _wait_for(project / f"{mode}-topology.json", stop)
                    if mode == "eof":
                        _wait_for(project / "eof-ready", stop)
                        close_host_master()
                        _wait_for(project / "eof-result.json", stop)
                        return
                    _wait_for(project / "active", stop)
                    os.write(host_master, b"ordinary-input" + CTRL_V + b"\x03")
                    _wait_for(project / "input-result.json", stop)
                    _set_winsize(host_slave, RESIZED_SIZE)
                    os.kill(os.getpid(), signal.SIGWINCH)
                    os.kill(os.getpid(), signal.SIGINT)
                    _wait_for(project / "external-signal", stop)
                    _wait_for(project / "resized.json", stop)
                    os.write(host_master, b"q")
                except BaseException as error:
                    driver_errors.append(error)
                    if not stop.is_set():
                        close_host_master()

            def pty_run(
                argv: tuple[str, ...] | list[str],
                *,
                environment: dict[str, str],
                paste,
                input_fd: int | None = None,
            ) -> int:
                assert input_fd is None
                return run_input_pty(
                    argv,
                    environment=environment,
                    paste=paste,
                    input_fd=host_slave,
                )

            try:
                _set_winsize(host_slave, INITIAL_SIZE)
                original_mode = termios.tcgetattr(host_slave)
                driver = threading.Thread(
                    target=drive,
                    name=f"real-{mode}-driver",
                )
                driver.start()
                driver_started = True
                session = MicrosandboxSession(
                    active_plan,
                    executable=str(msb),
                    host_environment=environment,
                    dependencies=MicrosandboxDependencies(
                        pty_run=pty_run,
                        host_paste=paste_dependencies,
                    ),
                )
                try:
                    outcome = session.execute()
                finally:
                    session.close()
                stop.set()
                driver.join(timeout=5)
                assert not driver.is_alive(), f"{mode} driver did not stop"
                assert not driver_errors, driver_errors
                assert outcome.exit_code == expected_status
                if mode == "paste":
                    assert termios.tcgetattr(host_slave) == original_mode
                else:
                    with pytest.raises(termios.error) as hung_up:
                        termios.tcgetattr(host_slave)
                    assert hung_up.value.args[0] == errno.EIO
            finally:
                stop.set()
                close_host_master()
                if driver is not None and driver_started:
                    driver.join(timeout=5)
                if session is not None:
                    session.close()
                os.close(host_slave)

        assert len(os.listdir("/proc/self/fd")) == baseline_descriptors
        assert provider_calls == [
            (PROVIDER, "--list-types"),
            (PROVIDER, "--type", "text/uri-list"),
        ]
        assert copy_calls == [
            (
                str(msb),
                "copy",
                str(source),
                f"{plan.sandbox_name}:{guest_path}",
            )
            for source, guest_path in zip(sources, GUEST_PATHS)
        ]
        assert len(exec_popen_calls) == 2
        assert all(
            "stdout" not in options and "stderr" not in options
            for _command, options in exec_popen_calls
        )

        topology = json.loads((project / "paste-topology.json").read_text())
        assert topology == {
            "stdin_tty": True,
            "fd0_tty": topology["fd0_tty"],
            "session_leader": True,
            "fd0_foreground": True,
            "initial_size": list(INITIAL_SIZE),
            "dev_tty_open": True,
            "dev_tty_foreground": True,
            "same_foreground_group": True,
            "same_terminal_mode": True,
        }
        assert topology["fd0_tty"].startswith("/dev/")
        eof_topology = json.loads((project / "eof-topology.json").read_text())
        assert eof_topology["stdin_tty"] is True
        assert eof_topology["session_leader"] is True
        assert eof_topology["fd0_foreground"] is True
        assert eof_topology["dev_tty_open"] is True
        assert eof_topology["dev_tty_foreground"] is True
        assert eof_topology["same_foreground_group"] is True
        assert eof_topology["same_terminal_mode"] is True
        assert eof_topology["initial_size"] == list(INITIAL_SIZE)
        evidence = json.loads((project / "input-result.json").read_text())
        assert evidence["paths"] == list(GUEST_PATHS)
        assert evidence["contents"] == list(contents)
        assert evidence["ctrl_c_byte"] is True
        injected = bytes.fromhex(evidence["input_hex"])
        assert injected.startswith(b"ordinary-input")
        assert injected.endswith(b"\x03")
        for source in sources:
            assert os.fsencode(source) not in injected
        for path in GUEST_PATHS:
            encoded = path.encode()
            assert (
                BRACKETED_PASTE_START + encoded + BRACKETED_PASTE_END
                in injected
            )
        assert json.loads((project / "resized.json").read_text()) == list(
            RESIZED_SIZE
        )
        assert (project / "external-signal").read_text() == "SIGINT"
        eof_evidence = json.loads((project / "eof-result.json").read_text())
        assert eof_evidence["terminal"] is True
        assert eof_evidence["raw_mode"] is True
        assert isinstance(eof_evidence["sighup_seen"], bool)
        assert eof_evidence["hangup"] is True
        assert (
            eof_evidence["payload"] == "" and eof_evidence["errno"] is None
        ) or (
            eof_evidence["payload"] is None
            and eof_evidence["errno"] == errno.EIO
        )
        captured = capfd.readouterr()
        for marker in (
            "direct-stdout-paste",
            "direct-stdout-eof",
        ):
            assert marker in captured.out
        for marker in (
            "direct-stderr-paste",
            "direct-stderr-eof",
        ):
            assert marker in captured.err
        assert PROVIDER not in captured.out + captured.err
    except BaseException as error:
        primary_error = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problem = _cleanup_exact_sandbox(
            msb,
            environment=environment,
            sandbox_name=plan.sandbox_name,
        )

    _raise_primary_or_cleanup(primary_error, primary_traceback, cleanup_problem)
