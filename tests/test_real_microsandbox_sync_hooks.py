"""Opt-in proof for the real Microsandbox synchronous hook-provider seam."""

from __future__ import annotations

import json
import os
import re
import selectors
import shlex
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, NoReturn

import pytest

from libresbx.config import ConfigStore


REAL_MODE = "LIBRESBX_REAL_MSB_SYNC_HOOKS"
MSB_EXECUTABLE = "LIBRESBX_TEST_MSB"
MSB_HOME = "LIBRESBX_TEST_MSB_HOME"
MSB_IMAGE = "LIBRESBX_TEST_MSB_IMAGE"
CANONICAL_VERSION = re.compile(r"msb (\d+)\.(\d+)\.(\d+)\n\Z")
EXISTING_ADMITTED_MINIMUM = (0, 5, 3)
PROVEN_HOOK_SPECIFIC_MINIMUM = (0, 6, 6)
COMMAND_TIMEOUT = 300.0
CREATE_TIMEOUT = 10 * 60.0
PUMP_LINES = 4096
PUMP_VALUE = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
CONTROL_STDOUT_LIMIT = 64 * 1024
CONTROL_STDERR_LIMIT = 64 * 1024
FULL_DUPLEX_STDOUT_LIMIT = 300 * 1024
FULL_DUPLEX_STDERR_LIMIT = 300 * 1024
CANCELLATION_STDOUT_LIMIT = 64
CANCELLATION_STDERR_LIMIT = 4 * 1024
OBSERVER_STDOUT_LIMIT = 64
OBSERVER_STDERR_LIMIT = 4 * 1024
PIPE_CHUNK = 64 * 1024
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
SYNC_HOOK_FIXTURES = Path(__file__).parent / "fixtures" / "sync_hooks"


class _OutputLimitExceeded(AssertionError):
    pass


def _add_exception_note(error: BaseException, note: str) -> None:
    add_note = getattr(error, "add_note", None)
    if add_note is None:
        error.args = (*error.args, note)
    else:
        add_note(note)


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
        observed = resolved.stat()
    except OSError as error:
        _fail(f"{variable} is unavailable: {raw!r}: {error}")
    valid_kind = (
        stat.S_ISDIR(observed.st_mode)
        if directory
        else stat.S_ISREG(observed.st_mode)
    )
    if not valid_kind:
        kind = "directory" if directory else "regular file"
        _fail(f"{variable} must resolve to a {kind}: {path} -> {resolved}")
    if not directory and not os.access(resolved, os.X_OK):
        _fail(
            f"{variable} must resolve to an executable regular file: "
            f"{path} -> {resolved}"
        )
    return path


def _runtime_inputs() -> tuple[Path, Path, str]:
    mode = os.environ.get(REAL_MODE)
    if mode is None:
        pytest.skip(f"real sync-hook provider proof requires {REAL_MODE}=1")
    if mode != "1":
        _fail(f"{REAL_MODE} must be exactly '1' when it is set")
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
    cwd: Path | None = None,
    timeout: float = COMMAND_TIMEOUT,
    input_bytes: bytes | None = None,
    stdout_limit: int = CONTROL_STDOUT_LIMIT,
    stderr_limit: int = CONTROL_STDERR_LIMIT,
) -> subprocess.CompletedProcess[bytes]:
    process = subprocess.Popen(
        argv,
        env=environment,
        cwd=cwd,
        stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout, stderr = _communicate_bounded(
        process,
        timeout=timeout,
        stdout_limit=stdout_limit,
        stderr_limit=stderr_limit,
        input_bytes=input_bytes,
    )
    return subprocess.CompletedProcess(
        argv,
        process.returncode,
        stdout,
        stderr,
    )


def _close_process_pipes(process: subprocess.Popen[bytes]) -> None:
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe is not None and not pipe.closed:
            try:
                pipe.close()
            except OSError:
                pass


def _terminate_and_reap(process: subprocess.Popen[bytes]) -> str | None:
    problems: list[str] = []
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=10.0)
                except subprocess.TimeoutExpired as error:
                    problems.append(
                        "local client remained alive after terminate/kill "
                        f"timeouts: {error!r}"
                    )
    except (OSError, subprocess.SubprocessError) as error:
        problems.append(f"local client termination raised {error!r}")
    finally:
        _close_process_pipes(process)
    return "; ".join(problems) or None


def _raise_output_limit(
    process: subprocess.Popen[bytes],
    *,
    stream_name: str,
    limit: int,
) -> NoReturn:
    cleanup_problem = _terminate_and_reap(process)
    message = f"{stream_name} exceeded the {limit}-byte capture limit"
    if cleanup_problem is not None:
        message += f"; {cleanup_problem}"
    raise _OutputLimitExceeded(message)


def _communicate_bounded(
    process: subprocess.Popen[bytes],
    *,
    timeout: float,
    stdout_limit: int,
    stderr_limit: int,
    input_bytes: bytes | None = None,
    initial_stdout: bytes = b"",
    initial_stderr: bytes = b"",
) -> tuple[bytes, bytes]:
    stdout = bytearray(initial_stdout)
    stderr = bytearray(initial_stderr)
    if len(stdout) > stdout_limit:
        _raise_output_limit(
            process,
            stream_name="stdout",
            limit=stdout_limit,
        )
    if len(stderr) > stderr_limit:
        _raise_output_limit(
            process,
            stream_name="stderr",
            limit=stderr_limit,
        )
    deadline = time.monotonic() + timeout
    input_view = memoryview(input_bytes or b"")
    input_offset = 0
    with selectors.DefaultSelector() as selector:
        assert process.stdout is not None
        assert process.stderr is not None
        os.set_blocking(process.stdout.fileno(), False)
        os.set_blocking(process.stderr.fileno(), False)
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")
        if process.stdin is not None:
            os.set_blocking(process.stdin.fileno(), False)
            if input_view:
                selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
            else:
                process.stdin.close()

        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                cleanup_problem = _terminate_and_reap(process)
                error = subprocess.TimeoutExpired(
                    process.args,
                    timeout,
                    output=bytes(stdout),
                    stderr=bytes(stderr),
                )
                if cleanup_problem is not None:
                    _add_exception_note(error, cleanup_problem)
                raise error
            ready = selector.select(remaining)
            if not ready:
                continue
            for key, _events in ready:
                pipe = key.fileobj
                if key.data == "stdin":
                    try:
                        written = os.write(
                            key.fd,
                            input_view[
                                input_offset : input_offset + PIPE_CHUNK
                            ],
                        )
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        selector.unregister(pipe)
                        pipe.close()
                        continue
                    input_offset += written
                    if input_offset == len(input_view):
                        selector.unregister(pipe)
                        pipe.close()
                    continue

                output = stdout if key.data == "stdout" else stderr
                limit = (
                    stdout_limit if key.data == "stdout" else stderr_limit
                )
                read_size = min(PIPE_CHUNK, limit - len(output) + 1)
                try:
                    chunk = os.read(key.fd, read_size)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    selector.unregister(pipe)
                    pipe.close()
                    continue
                available = limit - len(output)
                output.extend(chunk[:available])
                if len(chunk) > available:
                    _raise_output_limit(
                        process,
                        stream_name=key.data,
                        limit=limit,
                    )

    remaining = deadline - time.monotonic()
    try:
        process.wait(timeout=max(0.0, remaining))
    except subprocess.TimeoutExpired:
        cleanup_problem = _terminate_and_reap(process)
        error = subprocess.TimeoutExpired(
            process.args,
            timeout,
            output=bytes(stdout),
            stderr=bytes(stderr),
        )
        if cleanup_problem is not None:
            _add_exception_note(error, cleanup_problem)
        raise error
    finally:
        _close_process_pipes(process)
    return bytes(stdout), bytes(stderr)


def _require_success(
    result: subprocess.CompletedProcess[bytes], operation: str
) -> None:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )


def _list_sandboxes(
    msb: Path, *, environment: dict[str, str]
) -> list[dict[str, object]]:
    listing = _run(
        (str(msb), "list", "--format", "json"),
        environment=environment,
        timeout=120.0,
    )
    _require_success(listing, "real Microsandbox list")
    try:
        records = json.loads(listing.stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        pytest.fail(f"real Microsandbox list returned invalid JSON: {error}")
    assert isinstance(records, list), "real Microsandbox list must return a JSON list"
    return [record for record in records if isinstance(record, dict)]


def _preflight(
    msb: Path,
    *,
    environment: dict[str, str],
    sandbox_name: str,
) -> tuple[str, tuple[int, int, int]]:
    doctor = _run(
        (str(msb), "doctor"),
        environment=environment,
        timeout=120.0,
    )
    _require_success(doctor, "real Microsandbox doctor preflight")
    version = _run(
        (str(msb), "--version"),
        environment=environment,
        timeout=120.0,
    )
    _require_success(version, "real Microsandbox version preflight")
    assert version.stderr == b"", (
        "real Microsandbox --version must have empty stderr: "
        f"{version.stderr!r}"
    )
    try:
        canonical = version.stdout.decode("ascii")
    except UnicodeDecodeError as error:
        pytest.fail(f"real Microsandbox --version was not ASCII: {error}")
    match = CANONICAL_VERSION.fullmatch(canonical)
    assert match is not None, (
        "real Microsandbox --version must be canonical "
        f"'msb MAJOR.MINOR.PATCH\\n', observed {canonical!r}"
    )
    parsed = tuple(int(part) for part in match.groups())
    assert parsed >= PROVEN_HOOK_SPECIFIC_MINIMUM, (
        "real Microsandbox sync-hook proof requires the proven hook-specific "
        f"minimum {PROVEN_HOOK_SPECIFIC_MINIMUM}, observed {parsed}; the "
        f"existing admitted minimum {EXISTING_ADMITTED_MINIMUM} lacks "
        "'exec --stream'"
    )
    names = {
        record.get("name")
        for record in _list_sandboxes(msb, environment=environment)
    }
    assert sandbox_name not in names, (
        "refusing to reuse or remove a pre-existing real-test sandbox",
        sandbox_name,
    )
    return canonical, parsed


def _create_sandbox(
    msb: Path,
    *,
    environment: dict[str, str],
    sandbox_name: str,
    image: str,
) -> None:
    creation = _run(
        (
            str(msb),
            "create",
            "--name",
            sandbox_name,
            "--label",
            "sbx.managed=true",
            "--pull",
            "if-missing",
            image,
        ),
        environment=environment,
        timeout=CREATE_TIMEOUT,
    )
    _require_success(creation, "create disposable managed sandbox")
    names = {
        record.get("name")
        for record in _list_sandboxes(msb, environment=environment)
    }
    assert sandbox_name in names


def _production_environment(
    root: Path,
    *,
    msb: Path,
    msb_home: Path,
    image: str,
) -> dict[str, str]:
    home = root / "home"
    exposed_msb = home / ".local" / "bin" / "msb"
    exposed_msb.parent.mkdir(parents=True, mode=0o700)
    exposed_msb.symlink_to(msb)
    values = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(root / "xdg-config"),
        "XDG_CACHE_HOME": str(root / "xdg-cache"),
        "XDG_DATA_HOME": str(root / "xdg-data"),
        "XDG_STATE_HOME": str(root / "xdg-state"),
        "MSB_HOME": str(msb_home),
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(SOURCE_ROOT),
        "SBX_DEFAULT_IMAGE": image,
    }
    for variable in (
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    ):
        Path(values[variable]).mkdir(parents=True, mode=0o700)
    environment = os.environ.copy()
    environment.update(values)
    return environment


def _production_cli(
    project: Path,
    environment: dict[str, str],
    *arguments: str,
    timeout: float = CREATE_TIMEOUT,
) -> subprocess.CompletedProcess[bytes]:
    return _run(
        (sys.executable, "-m", "libresbx.cli", *arguments),
        environment=environment,
        cwd=project,
        timeout=timeout,
    )


def _production_sandbox_name(preview: subprocess.CompletedProcess[bytes]) -> str:
    _require_success(preview, "production dry-run")
    output = preview.stdout.decode()
    create_line = output.split("# create-if-missing\n", 1)[1].split(
        "\n\n", 1
    )[0]
    arguments = shlex.split(create_line)
    return arguments[arguments.index("--name") + 1]


def _git(project: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ("git", "-C", str(project), *arguments),
        check=False,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(project),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _cleanup_exact_sandbox(
    msb: Path,
    *,
    environment: dict[str, str],
    sandbox_name: str,
) -> str | None:
    problems: list[str] = []
    removal: subprocess.CompletedProcess[bytes] | None = None
    try:
        removal = _run(
            (str(msb), "rm", "--force", "--quiet", sandbox_name),
            environment=environment,
            timeout=180.0,
        )
    except (OSError, subprocess.SubprocessError, _OutputLimitExceeded) as error:
        problems.append(f"exact-sandbox removal raised {error!r}")

    try:
        listing = _run(
            (str(msb), "list", "--format", "json"),
            environment=environment,
            timeout=120.0,
        )
    except (OSError, subprocess.SubprocessError, _OutputLimitExceeded) as error:
        problems.append(f"post-cleanup sandbox list raised {error!r}")
        return "; ".join(problems)
    if listing.returncode != 0:
        problems.append(
            "post-cleanup sandbox list failed: "
            f"exit={listing.returncode}, stderr={listing.stderr[:512]!r}"
        )
        return "; ".join(problems)
    try:
        records = json.loads(listing.stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        problems.append(f"post-cleanup sandbox list returned invalid JSON: {error}")
        return "; ".join(problems)
    if not isinstance(records, list):
        problems.append("post-cleanup sandbox list was not a JSON list")
        return "; ".join(problems)
    names = {
        record.get("name") for record in records if isinstance(record, dict)
    }
    if sandbox_name in names:
        removal_status = (
            "not started" if removal is None else str(removal.returncode)
        )
        removal_stderr = b"" if removal is None else removal.stderr[:512]
        problems.append(
            f"sandbox {sandbox_name!r} remains after exact removal; "
            f"rm-status={removal_status}; rm-stderr={removal_stderr!r}"
        )
    return "; ".join(problems) or None


def _stream_command(
    msb: Path, sandbox_name: str, guest_argv: tuple[str, ...]
) -> tuple[str, ...]:
    return (
        str(msb),
        "exec",
        "--stream",
        "--quiet",
        sandbox_name,
        "--",
        *guest_argv,
    )


def _start_stream(
    command: tuple[str, ...], *, environment: dict[str, str]
) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        command,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _readline_bounded(
    process: subprocess.Popen[bytes],
    *,
    timeout: float,
    stdout_limit: int,
    stderr_limit: int,
) -> tuple[bytes, bytes]:
    assert process.stdout is not None
    assert process.stderr is not None
    stdout = bytearray()
    stderr = bytearray()
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        selector.register(process.stderr, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_and_reap(process)
                raise subprocess.TimeoutExpired(process.args, timeout)
            ready = selector.select(remaining)
            if not ready:
                continue
            for key, _events in ready:
                if key.fileobj is process.stdout:
                    chunk = os.read(key.fd, 1)
                    if not chunk:
                        return bytes(stdout), bytes(stderr)
                    stdout.extend(chunk)
                    if len(stdout) > stdout_limit:
                        _raise_output_limit(
                            process,
                            stream_name="readiness stdout",
                            limit=stdout_limit,
                        )
                    if chunk == b"\n":
                        return bytes(stdout), bytes(stderr)
                    continue

                read_size = min(
                    PIPE_CHUNK,
                    stderr_limit - len(stderr) + 1,
                )
                chunk = os.read(key.fd, read_size)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                available = stderr_limit - len(stderr)
                stderr.extend(chunk[:available])
                if len(chunk) > available:
                    _raise_output_limit(
                        process,
                        stream_name="readiness stderr",
                        limit=stderr_limit,
                    )


def _stop_local_client(
    process: subprocess.Popen[bytes], *, label: str
) -> str | None:
    problem = _terminate_and_reap(process)
    if problem is None:
        return None
    return f"{label} client cleanup failed: {problem}"


def _cleanup_provider_resources(
    helper: subprocess.Popen[bytes] | None,
    observer: subprocess.Popen[bytes] | None,
    *,
    msb: Path,
    environment: dict[str, str],
    sandbox_name: str,
    cleanup_owned: bool,
) -> str | None:
    problems: list[str] = []
    try:
        for label, process in (("helper", helper), ("observer", observer)):
            if process is None:
                continue
            try:
                problem = _stop_local_client(process, label=label)
            except BaseException as error:
                problem = f"{label} client cleanup raised {error!r}"
            if problem is not None:
                problems.append(problem)
    finally:
        if cleanup_owned:
            try:
                problem = _cleanup_exact_sandbox(
                    msb,
                    environment=environment,
                    sandbox_name=sandbox_name,
                )
            except BaseException as error:
                problem = f"exact-sandbox cleanup raised {error!r}"
            if problem is not None:
                problems.append(problem)
    return "; ".join(problems) or None


def _expected_full_duplex_stdout(arbitrary_argv: tuple[str, ...]) -> bytes:
    rendered = "".join(
        f"OUT:{index}:{PUMP_VALUE}\n" for index in range(PUMP_LINES)
    )
    rendered += f"STDIN-LINES={PUMP_LINES}\n"
    rendered += "".join(f"ARG=<{argument}>\n" for argument in arbitrary_argv)
    rendered += "STDOUT-DONE\n"
    return rendered.encode()


def _expected_full_duplex_stderr() -> bytes:
    rendered = "".join(
        f"ERR:{index}:{PUMP_VALUE}\n" for index in range(PUMP_LINES)
    )
    rendered += "STDERR-DONE\n"
    return rendered.encode()


def _assert_full_duplex_output(
    stdout: bytes,
    stderr: bytes,
    arbitrary_argv: tuple[str, ...],
) -> None:
    assert stdout == _expected_full_duplex_stdout(arbitrary_argv)
    assert stderr == _expected_full_duplex_stderr()


def _assert_guest_termination_observed(
    *,
    target_pid: str,
    returncode: int | None,
    stdout: bytes,
    stderr: bytes,
) -> None:
    assert returncode == 0, (
        "independent guest observer failed to prove target termination: "
        f"exit={returncode}, stdout={stdout!r}, stderr={stderr!r}"
    )
    assert stdout == f"TARGET-STOPPED={target_pid}\n".encode("ascii"), stdout
    assert stderr == b"", stderr


def _cancel_synchronously(
    helper: subprocess.Popen[bytes],
    observer: subprocess.Popen[bytes],
    *,
    target_pid: str,
    helper_initial_stderr: bytes,
    workload_lock: threading.Lock,
    supervisor_cleanup: Callable[[], None],
    events: list[str],
) -> tuple[int, bytes, bytes]:
    """Cancel one local helper without releasing its supervisor exclusion early."""

    assert workload_lock.locked()
    events.append("cancel-requested")
    helper.send_signal(signal.SIGTERM)
    try:
        readiness_size = len(f"TARGET-PID={target_pid}\n".encode("ascii"))
        helper_stdout, helper_stderr = _communicate_bounded(
            helper,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=CANCELLATION_STDOUT_LIMIT - readiness_size,
            stderr_limit=CANCELLATION_STDERR_LIMIT,
            initial_stderr=helper_initial_stderr,
        )
        events.append("helper-client-reaped")
        observer_stdout, observer_stderr = _communicate_bounded(
            observer,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=OBSERVER_STDOUT_LIMIT,
            stderr_limit=OBSERVER_STDERR_LIMIT,
        )
        _assert_guest_termination_observed(
            target_pid=target_pid,
            returncode=observer.returncode,
            stdout=observer_stdout,
            stderr=observer_stderr,
        )
        events.append("guest-termination-observed")
        assert workload_lock.locked()
        supervisor_cleanup()
        events.append("supervisor-cleanup-complete")
        return helper.returncode, helper_stdout, helper_stderr
    finally:
        workload_lock.release()
        events.append("workload-lock-released")


def _full_duplex_guest_source() -> str:
    return f"""
if [ "$#" -ne 5 ]; then
    printf 'unexpected argument count: %s\\n' "$#" >&2
    exit 91
fi
i=0
while [ "$i" -lt {PUMP_LINES} ]; do
    printf 'OUT:%s:{PUMP_VALUE}\\n' "$i"
    printf 'ERR:%s:{PUMP_VALUE}\\n' "$i" >&2
    i=$((i + 1))
done
input_lines=0
while IFS= read -r input_line; do
    input_lines=$((input_lines + 1))
done
printf 'STDIN-LINES=%s\\n' "$input_lines"
printf 'ARG=<%s>\\n' "$@"
printf 'STDOUT-DONE\\n'
printf 'STDERR-DONE\\n' >&2
exit 37
"""


def _cancellable_guest_source() -> str:
    return """
trap 'exit 143' HUP INT TERM
printf 'TARGET-PID=%s\\n' "$$"
while :; do
    sleep 1
done
"""


def _observer_guest_source() -> str:
    return """
target_pid=$1
while kill -0 "$target_pid" 2>/dev/null; do
    sleep 0.05
done
printf 'TARGET-STOPPED=%s\\n' "$target_pid"
"""


def test_provider_contract_rejects_reversed_arbitrary_argv() -> None:
    arbitrary_argv = (
        "space value",
        "",
        "--option-looking",
        "semi;dollar$glob*",
        "single'and\"double",
    )
    reversed_stdout = _expected_full_duplex_stdout(
        tuple(reversed(arbitrary_argv))
    )

    with pytest.raises(AssertionError):
        _assert_full_duplex_output(
            reversed_stdout,
            _expected_full_duplex_stderr(),
            arbitrary_argv,
        )


def test_provider_contract_rejects_wrong_observer_pid() -> None:
    with pytest.raises(AssertionError):
        _assert_guest_termination_observed(
            target_pid="123",
            returncode=0,
            stdout=b"TARGET-STOPPED=999\n",
            stderr=b"",
        )


@pytest.mark.parametrize(
    "missing",
    (MSB_EXECUTABLE, MSB_HOME, MSB_IMAGE),
)
def test_enabled_mode_fails_closed_without_each_required_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
) -> None:
    executable = tmp_path / "msb"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)
    home = tmp_path / "msb-home"
    home.mkdir()
    monkeypatch.setenv(REAL_MODE, "1")
    monkeypatch.setenv(MSB_EXECUTABLE, str(executable))
    monkeypatch.setenv(MSB_HOME, str(home))
    monkeypatch.setenv(MSB_IMAGE, "test/image:exact")
    monkeypatch.delenv(missing)

    with pytest.raises(pytest.fail.Exception, match=rf"{missing} is required"):
        _runtime_inputs()


def test_enabled_mode_rejects_invalid_noncanonical_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "msb-home"
    home.mkdir()
    monkeypatch.setenv(REAL_MODE, "1")
    monkeypatch.setenv(MSB_EXECUTABLE, "relative-msb")
    monkeypatch.setenv(MSB_HOME, str(home))
    monkeypatch.setenv(MSB_IMAGE, "test/image:exact")

    with pytest.raises(
        pytest.fail.Exception,
        match=rf"{MSB_EXECUTABLE} must be an absolute path",
    ):
        _runtime_inputs()


def test_provider_contract_cleanup_attempts_exact_removal_after_second_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DoubleTimeout:
        returncode = None
        stdin = None
        stdout = None
        stderr = None

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            pass

        def kill(self) -> None:
            pass

        def wait(self, timeout: float) -> None:
            raise subprocess.TimeoutExpired(("fake-client",), timeout)

    removal_attempts: list[str] = []

    def record_removal(
        msb: Path,
        *,
        environment: dict[str, str],
        sandbox_name: str,
    ) -> None:
        removal_attempts.append(sandbox_name)

    monkeypatch.setitem(globals(), "_cleanup_exact_sandbox", record_removal)
    cleanup_problem = _cleanup_provider_resources(
        DoubleTimeout(),  # type: ignore[arg-type]
        None,
        msb=Path("/fake/msb"),
        environment={},
        sandbox_name="exact-sandbox",
        cleanup_owned=True,
    )

    assert removal_attempts == ["exact-sandbox"]
    assert cleanup_problem is not None
    assert "local client remained alive after terminate/kill timeouts" in (
        cleanup_problem
    )


@pytest.mark.parametrize(
    ("output_fd", "stream_name"),
    ((1, "stdout"), (2, "stderr")),
)
def test_provider_contract_output_overflow_terminates_and_removes_exact_sandbox(
    monkeypatch: pytest.MonkeyPatch,
    output_fd: int,
    stream_name: str,
) -> None:
    source = (
        "import os,time;"
        f"os.write({output_fd}, b'x' * 4097);"
        "time.sleep(60)"
    )
    process = subprocess.Popen(
        ("/usr/bin/python3", "-c", source),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    removal_attempts: list[str] = []

    def record_removal(
        msb: Path,
        *,
        environment: dict[str, str],
        sandbox_name: str,
    ) -> None:
        removal_attempts.append(sandbox_name)

    monkeypatch.setitem(globals(), "_cleanup_exact_sandbox", record_removal)
    try:
        with pytest.raises(
            _OutputLimitExceeded,
            match=rf"{stream_name} exceeded the 4096-byte capture limit",
        ):
            _communicate_bounded(
                process,
                timeout=10.0,
                stdout_limit=4096,
                stderr_limit=4096,
            )
    finally:
        cleanup_problem = _cleanup_provider_resources(
            process,
            None,
            msb=Path("/fake/msb"),
            environment={},
            sandbox_name="exact-overflow-sandbox",
            cleanup_owned=True,
        )

    assert process.poll() is not None
    assert removal_attempts == ["exact-overflow-sandbox"]
    assert cleanup_problem is None


def test_real_microsandbox_provider_contract(
    record_property: Callable[[str, object], None],
) -> None:
    msb, msb_home, image = _runtime_inputs()
    sandbox_name = f"sbx-sync-proof-{uuid.uuid4().hex[:12]}"
    environment = os.environ.copy()
    environment.update(
        {
            "MSB_HOME": str(msb_home),
            "PATH": "/usr/bin:/bin",
        }
    )
    version_output, parsed_version = _preflight(
        msb,
        environment=environment,
        sandbox_name=sandbox_name,
    )
    record_property("microsandbox_executable", str(msb))
    record_property("microsandbox_executable_resolved", str(msb.resolve()))
    record_property("microsandbox_home", str(msb_home))
    record_property("microsandbox_image", image)
    record_property("microsandbox_version_output", version_output)
    record_property(
        "microsandbox_parsed_version",
        ".".join(str(part) for part in parsed_version),
    )

    primary_error: BaseException | None = None
    primary_traceback = None
    cleanup_problem: str | None = None
    helper: subprocess.Popen[bytes] | None = None
    observer: subprocess.Popen[bytes] | None = None
    cleanup_owned = True
    try:
        _create_sandbox(
            msb,
            environment=environment,
            sandbox_name=sandbox_name,
            image=image,
        )

        arbitrary_argv = (
            "space value",
            "",
            "--option-looking",
            "semi;dollar$glob*",
            "single'and\"double",
        )
        full_duplex_command = _stream_command(
            msb,
            sandbox_name,
            ("/bin/sh", "-c", _full_duplex_guest_source(), "hook", *arbitrary_argv),
        )
        assert full_duplex_command == (
            str(msb),
            "exec",
            "--stream",
            "--quiet",
            sandbox_name,
            "--",
            "/bin/sh",
            "-c",
            _full_duplex_guest_source(),
            "hook",
            *arbitrary_argv,
        )
        input_bytes = "".join(
            f"INPUT:{index}:{PUMP_VALUE}\n" for index in range(PUMP_LINES)
        ).encode()
        full_duplex = _run(
            full_duplex_command,
            environment=environment,
            input_bytes=input_bytes,
            stdout_limit=FULL_DUPLEX_STDOUT_LIMIT,
            stderr_limit=FULL_DUPLEX_STDERR_LIMIT,
        )
        assert full_duplex.returncode == 37
        _assert_full_duplex_output(
            full_duplex.stdout,
            full_duplex.stderr,
            arbitrary_argv,
        )

        cancellation_command = _stream_command(
            msb,
            sandbox_name,
            ("/bin/sh", "-c", _cancellable_guest_source(), "hook"),
        )
        helper = _start_stream(cancellation_command, environment=environment)
        readiness, helper_initial_stderr = _readline_bounded(
            helper,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=CANCELLATION_STDOUT_LIMIT,
            stderr_limit=CANCELLATION_STDERR_LIMIT,
        )
        match = re.fullmatch(rb"TARGET-PID=([1-9][0-9]*)\n", readiness)
        assert match is not None, readiness
        target_pid = match.group(1).decode("ascii")

        observer_command = _stream_command(
            msb,
            sandbox_name,
            (
                "/bin/sh",
                "-c",
                _observer_guest_source(),
                "observer",
                target_pid,
            ),
        )
        observer = _start_stream(observer_command, environment=environment)
        workload_lock = threading.Lock()
        workload_lock.acquire()
        events: list[str] = []

        def supervisor_cleanup() -> None:
            assert workload_lock.locked()
            names = {
                record.get("name")
                for record in _list_sandboxes(msb, environment=environment)
            }
            assert sandbox_name in names

        cancelled_status, cancelled_stdout, _cancelled_stderr = (
            _cancel_synchronously(
                helper,
                observer,
                target_pid=target_pid,
                helper_initial_stderr=helper_initial_stderr,
                workload_lock=workload_lock,
                supervisor_cleanup=supervisor_cleanup,
                events=events,
            )
        )
        helper = None
        observer = None
        events.append("helper-returned")
        assert cancelled_status != 0
        assert cancelled_stdout == b""
        assert not workload_lock.locked()
        assert events == [
            "cancel-requested",
            "helper-client-reaped",
            "guest-termination-observed",
            "supervisor-cleanup-complete",
            "workload-lock-released",
            "helper-returned",
        ]

        helper = _start_stream(cancellation_command, environment=environment)
        readiness, helper_initial_stderr = _readline_bounded(
            helper,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=CANCELLATION_STDOUT_LIMIT,
            stderr_limit=CANCELLATION_STDERR_LIMIT,
        )
        match = re.fullmatch(rb"TARGET-PID=([1-9][0-9]*)\n", readiness)
        assert match is not None, readiness
        hard_kill_target_pid = match.group(1).decode("ascii")
        workload_lock.acquire()
        hard_kill_events = ["hard-kill-requested"]
        helper.send_signal(signal.SIGKILL)
        hard_kill_stdout, _hard_kill_stderr = _communicate_bounded(
            helper,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=CANCELLATION_STDOUT_LIMIT - len(readiness),
            stderr_limit=CANCELLATION_STDERR_LIMIT,
            initial_stderr=helper_initial_stderr,
        )
        hard_kill_events.append("hard-killed-helper-reaped")
        assert helper.returncode == -signal.SIGKILL
        assert hard_kill_stdout == b""
        helper = None
        assert workload_lock.locked()

        hard_kill_observation = _run(
            _stream_command(
                msb,
                sandbox_name,
                (
                    "sh",
                    "-c",
                    "if kill -0 \"$1\" 2>/dev/null; then exit 91; fi; "
                    "printf 'TARGET-STOPPED=%s\\n' \"$1\"",
                    "hard-kill-observer",
                    hard_kill_target_pid,
                ),
            ),
            environment=environment,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=OBSERVER_STDOUT_LIMIT,
            stderr_limit=OBSERVER_STDERR_LIMIT,
        )
        _require_success(
            hard_kill_observation,
            "fresh hard-kill guest termination observation",
        )
        assert hard_kill_observation.stdout == (
            f"TARGET-STOPPED={hard_kill_target_pid}\n".encode("ascii")
        )
        assert hard_kill_observation.stderr == b""
        hard_kill_events.append("hard-kill-guest-termination-observed")
        supervisor_cleanup()
        hard_kill_events.append("hard-kill-supervisor-cleanup-complete")
        workload_lock.release()
        hard_kill_events.append("hard-kill-workload-lock-released")
        assert hard_kill_events == [
            "hard-kill-requested",
            "hard-killed-helper-reaped",
            "hard-kill-guest-termination-observed",
            "hard-kill-supervisor-cleanup-complete",
            "hard-kill-workload-lock-released",
        ]
        record_property(
            "microsandbox_hard_kill_evidence",
            (
                "SIGKILLed provider helper was reaped; fresh provider "
                "observation proved its active guest PID stopped before "
                "supervisor continuation and workload-lock release"
            ),
        )

        rendered_version = ".".join(str(part) for part in parsed_version)
        record_property(
            "microsandbox_minimum_evidence",
            (
                "hook-specific minimum 0.6.6 proven for graceful and "
                "hard-kill guest termination; existing admitted minimum "
                "0.5.3 is insufficient"
                if parsed_version == PROVEN_HOOK_SPECIFIC_MINIMUM
                else (
                    f"runtime {rendered_version} admits proven hook-specific "
                    "minimum 0.6.6 for graceful and hard-kill guest "
                    "termination; existing admitted minimum 0.5.3 is "
                    "insufficient"
                )
            ),
        )
    except BaseException as error:
        primary_error = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problem = _cleanup_provider_resources(
            helper,
            observer,
            msb=msb,
            environment=environment,
            sandbox_name=sandbox_name,
            cleanup_owned=cleanup_owned,
        )

    if primary_error is not None:
        if cleanup_problem is not None:
            _add_exception_note(
                primary_error,
                f"cleanup also failed: {cleanup_problem}",
            )
        raise primary_error.with_traceback(primary_traceback)
    assert cleanup_problem is None, cleanup_problem


def test_production_hook_end_to_end(
    tmp_path: Path,
    record_property: Callable[[str, object], None],
) -> None:
    """Prove configured hooks through production CLI routing and its wrapper."""

    msb, msb_home, image = _runtime_inputs()
    environment = _production_environment(
        tmp_path / "production-runtime",
        msb=msb,
        msb_home=msb_home,
        image=image,
    )
    project = tmp_path / "production-project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    _git(project, "config", "user.name", "Host Test")
    _git(project, "config", "user.email", "host@example.invalid")
    (project / "tracked").write_text("production seed\n")
    _git(project, "add", "tracked")
    _git(project, "commit", "-qm", "seed")

    preview = _production_cli(
        project,
        environment,
        "--dry-run",
        "--no-net",
        "/bin/true",
    )
    sandbox_name = _production_sandbox_name(preview)
    canonical_version, parsed_version = _preflight(
        msb,
        environment=environment,
        sandbox_name=sandbox_name,
    )
    record_property("microsandbox_version_output", canonical_version)
    record_property(
        "microsandbox_parsed_version",
        ".".join(str(part) for part in parsed_version),
    )
    record_property("production_sandbox_name", sandbox_name)

    hook_events = project / ".libresbx-hook-events"

    def fixture_wrapper(name: str, fixture: Path) -> Path:
        wrapper = tmp_path / f"{name}_wrapper.sh"
        wrapper.write_text(
            "#!/bin/sh\n"
            "set -eu\n"
            f"printf '{name}|%s\\n' \"$LIBRESBX_SYNC_TMPDIR\" "
            f">>{shlex.quote(str(hook_events))}\n"
            f"exec {shlex.quote(str(fixture))} \"$@\"\n"
        )
        wrapper.chmod(0o700)
        return wrapper

    shell_hook = fixture_wrapper("shell", SYNC_HOOK_FIXTURES / "shell_hook.sh")
    python_hook = fixture_wrapper(
        "python", SYNC_HOOK_FIXTURES / "python_hook.py"
    )
    cancellation_state = project / ".libresbx-cancellation-state"
    cancellation_hook = tmp_path / "cancellation_hook.py"
    cancellation_hook.write_text(
        """#!/usr/bin/env python3
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from libresbx.sync_client import popen

if len(sys.argv) != 2 or sys.argv[1] not in {
    "explicit", "post-run", "post-exec", "pre-stop", "pre-remove"
}:
    raise SystemExit(64)
target = popen(
    (
        "sh",
        "-c",
        "trap 'exit 143' HUP INT TERM; "
        "printf 'TARGET-PID=%s\\\\n' \\\"$$\\\"; "
        "while :; do sleep 1; done",
    ),
    stdout=subprocess.PIPE,
    text=True,
)
assert target.stdout is not None
readiness = target.stdout.readline()
match = re.fullmatch(r"TARGET-PID=([1-9][0-9]*)\\n", readiness)
if match is None:
    raise RuntimeError(f"bad target readiness: {readiness!r}")
target_pid = match.group(1)
project = Path(os.environ["LIBRESBX_SYNC_HOST_PROJECT"])
with (project / ".libresbx-hook-events").open("a") as stream:
    stream.write(
        "cancellation|"
        + os.environ["LIBRESBX_SYNC_TMPDIR"]
        + "\\n"
    )
with (project / ".libresbx-cancellation-state").open("w") as stream:
    stream.write(
        target_pid
        + "|"
        + os.environ["LIBRESBX_SYNC_TMPDIR"]
        + "|cwd="
        + os.getcwd()
        + "\\n"
    )
release_gate = project / ".libresbx-cancellation-release"
while not release_gate.exists():
    time.sleep(0.01)
sys.stdout.buffer.write(b"x" * (64 * 1024 + 1))
sys.stdout.flush()
while True:
    time.sleep(1)
"""
    )
    cancellation_hook.chmod(0o700)
    release_probe = project / ".libresbx-release-probe"
    contender_queued = project / ".libresbx-contender-queued"
    contender_acquired = project / ".libresbx-contender-acquired"
    release_gate = project / ".libresbx-cancellation-release"
    release_launcher = tmp_path / "release_probe_cli.py"
    release_launcher.write_text(
        """#!/usr/bin/env python3
import os
import subprocess
import sys
from pathlib import Path
from libresbx.git_return import SandboxLock

original_release = SandboxLock.release

def release_with_guest_probe(lock):
    probe = Path(os.environ["LIBRESBX_TEST_RELEASE_PROBE"])
    state = Path(os.environ["LIBRESBX_TEST_CANCELLATION_STATE"])
    if (
        lock.path.endswith("/workload.lock")
        and state.exists()
        and not probe.exists()
    ):
        target_pid = state.read_text().split("|", 1)[0]
        completed = subprocess.run(
            (
                os.environ["LIBRESBX_TEST_MSB"],
                "exec",
                "--stream",
                "--quiet",
                os.environ["LIBRESBX_TEST_SANDBOX"],
                "--",
                "sh",
                "-c",
                "if kill -0 \\\"$1\\\" 2>/dev/null; then exit 91; fi; "
                "printf 'TARGET-STOPPED=%s\\\\n' \\\"$1\\\"",
                "release-observer",
                target_pid,
            ),
            env=os.environ,
            check=False,
            capture_output=True,
            timeout=30,
        )
        if completed.returncode != 0 or completed.stderr:
            raise RuntimeError(
                "guest PID remained active before production lock release: "
                + repr((completed.returncode, completed.stdout, completed.stderr))
            )
        probe.write_bytes(
            b"before-release|" + target_pid.encode() + b"|"
            + completed.stdout
        )
    return original_release(lock)

SandboxLock.release = release_with_guest_probe
from libresbx.cli import main
raise SystemExit(main(sys.argv[1:]))
"""
    )
    contender = tmp_path / "production_lock_contender.py"
    contender.write_text(
        """#!/usr/bin/env python3
import os
import subprocess
import sys
from pathlib import Path
from libresbx.git_return import (
    StateLayout,
    acquire_workload_exclusive,
)

queued = Path(os.environ["LIBRESBX_TEST_CONTENDER_QUEUED"])
acquired = Path(os.environ["LIBRESBX_TEST_CONTENDER_ACQUIRED"])
state = Path(os.environ["LIBRESBX_TEST_CANCELLATION_STATE"])
target_pid = state.read_text().split("|", 1)[0]
queued.write_text("queued|" + target_pid + "\\n")
lock = acquire_workload_exclusive(
    StateLayout.from_environment(os.environ),
    os.environ["LIBRESBX_TEST_SANDBOX"],
)
try:
    completed = subprocess.run(
        (
            os.environ["LIBRESBX_TEST_MSB"],
            "exec",
            "--stream",
            "--quiet",
            os.environ["LIBRESBX_TEST_SANDBOX"],
            "--",
            "sh",
            "-c",
            "if kill -0 \\\"$1\\\" 2>/dev/null; then exit 91; fi; "
            "printf 'TARGET-STOPPED=%s\\\\n' \\\"$1\\\"",
            "contender-observer",
            target_pid,
        ),
        env=os.environ,
        check=False,
        capture_output=True,
        timeout=30,
    )
    if completed.returncode != 0 or completed.stderr:
        raise RuntimeError(
            "guest PID remained active when production contender acquired: "
            + repr((completed.returncode, completed.stdout, completed.stderr))
        )
    acquired.write_bytes(
        b"acquired|" + target_pid.encode() + b"|" + completed.stdout
    )
finally:
    lock.release()
"""
    )
    later_hook = tmp_path / "later_hook.sh"
    later_hook.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        f"printf 'later|%s\\n' \"$LIBRESBX_SYNC_TMPDIR\" "
        f">>{shlex.quote(str(hook_events))}\n"
        f": >{shlex.quote(str(project / '.libresbx-later-hook'))}\n"
    )
    later_hook.chmod(0o700)
    config_store = ConfigStore(
        str(project),
        home=environment["HOME"],
        xdg_config_home=environment["XDG_CONFIG_HOME"],
    )

    primary_error: BaseException | None = None
    primary_traceback = None
    cleanup_problem: str | None = None
    cancellation_process: subprocess.Popen[bytes] | None = None
    contender_process: subprocess.Popen[bytes] | None = None
    try:
        created = _production_cli(
            project,
            environment,
            "--no-net",
            "/bin/true",
        )
        _require_success(created, "production managed isolated launch")

        config_path = Path(config_store.global_path)
        config_path.parent.mkdir(parents=True)
        config_path.write_text(
            f"sync-hook shell {shell_hook}\n"
            f"sync-hook python {python_hook}\n"
            f"sync-hook cancellation {cancellation_hook}\n"
            f"sync-hook later {later_hook}\n"
        )

        proof_environment = dict(environment)
        proof_environment.update(
            {
                "LIBRESBX_TEST_RELEASE_PROBE": str(release_probe),
                "LIBRESBX_TEST_CANCELLATION_STATE": str(cancellation_state),
                "LIBRESBX_TEST_CONTENDER_QUEUED": str(contender_queued),
                "LIBRESBX_TEST_CONTENDER_ACQUIRED": str(contender_acquired),
                "LIBRESBX_TEST_SANDBOX": sandbox_name,
                "LIBRESBX_TEST_MSB": str(msb),
            }
        )
        cancellation_process = subprocess.Popen(
            (
                sys.executable,
                str(release_launcher),
                "sync",
                sandbox_name,
            ),
            cwd=project,
            env=proof_environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + COMMAND_TIMEOUT
        while not cancellation_state.exists():
            if cancellation_process.poll() is not None:
                stdout, stderr = _communicate_bounded(
                    cancellation_process,
                    timeout=COMMAND_TIMEOUT,
                    stdout_limit=CONTROL_STDOUT_LIMIT,
                    stderr_limit=CONTROL_STDERR_LIMIT,
                )
                raise AssertionError(
                    "production sync exited before cancellation readiness: "
                    f"status={cancellation_process.returncode}; "
                    f"stdout={stdout!r}; stderr={stderr!r}"
                )
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(
                    cancellation_process.args,
                    COMMAND_TIMEOUT,
                )
            time.sleep(0.01)

        contender_process = subprocess.Popen(
            (sys.executable, str(contender)),
            cwd=project,
            env=proof_environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        while not contender_queued.exists():
            if contender_process.poll() is not None:
                stdout, stderr = _communicate_bounded(
                    contender_process,
                    timeout=COMMAND_TIMEOUT,
                    stdout_limit=CONTROL_STDOUT_LIMIT,
                    stderr_limit=CONTROL_STDERR_LIMIT,
                )
                raise AssertionError(
                    "production lock contender exited before queue evidence: "
                    f"status={contender_process.returncode}; "
                    f"stdout={stdout!r}; stderr={stderr!r}"
                )
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(
                    contender_process.args,
                    COMMAND_TIMEOUT,
                )
            time.sleep(0.01)
        release_gate.write_text("release\n")

        cancelled_stdout, cancelled_stderr = _communicate_bounded(
            cancellation_process,
            timeout=CREATE_TIMEOUT,
            stdout_limit=CONTROL_STDOUT_LIMIT,
            stderr_limit=CONTROL_STDERR_LIMIT,
        )
        cancelled = subprocess.CompletedProcess(
            cancellation_process.args,
            cancellation_process.returncode,
            cancelled_stdout,
            cancelled_stderr,
        )
        cancellation_process = None
        contender_stdout, contender_stderr = _communicate_bounded(
            contender_process,
            timeout=COMMAND_TIMEOUT,
            stdout_limit=CONTROL_STDOUT_LIMIT,
            stderr_limit=CONTROL_STDERR_LIMIT,
        )
        assert contender_process.returncode == 0, (
            contender_process.returncode,
            contender_stdout,
            contender_stderr,
        )
        contender_process = None
        assert cancelled.returncode == 1, (
            f"production cancellation sync unexpectedly returned "
            f"{cancelled.returncode}: stdout={cancelled.stdout!r}, "
            f"stderr={cancelled.stderr!r}"
        )
        expected_failure = (
            "Synchronization hooks failed: sync hook 'cancellation' exceeded "
            "the 65536-byte diagnostic limit. Synchronization hook effects "
            "may have been retained. Retry after repairing the hook."
        )
        assert expected_failure.encode() in cancelled.stderr
        shell_dialogue = (
            "guest-three:host-three:guest-two:host-two:"
            "guest-one:host-one:shell:explicit\n"
        )
        assert (project / ".libresbx-shell-sync").read_text() == shell_dialogue
        assert (project / ".libresbx-python-sync").read_text() == (
            "python:explicit\n"
        )
        assert not (project / ".libresbx-later-hook").exists()

        target_pid, first_private, cwd = (
            cancellation_state.read_text().rstrip("\n").split("|", 2)
        )
        assert re.fullmatch(r"[1-9][0-9]*", target_pid)
        assert cwd == f"cwd={project.resolve()}"
        first_private_directory = Path(first_private)
        assert not first_private_directory.exists()
        assert not (first_private_directory / "guest-exec").exists()
        assert hook_events.read_text().splitlines() == [
            f"shell|{first_private}",
            f"python|{first_private}",
            f"cancellation|{first_private}",
        ]
        assert contender_queued.read_text() == f"queued|{target_pid}\n"
        assert release_probe.read_text() == (
            f"before-release|{target_pid}|TARGET-STOPPED={target_pid}\n"
        )
        assert contender_acquired.read_text() == (
            f"acquired|{target_pid}|TARGET-STOPPED={target_pid}\n"
        )

        fresh_observation = _run(
            _stream_command(
                msb,
                sandbox_name,
                (
                    "sh",
                    "-c",
                    "if kill -0 \"$1\" 2>/dev/null; then exit 91; fi; "
                    "printf 'TARGET-STOPPED=%s\\n' \"$1\"",
                    "fresh-observer",
                    target_pid,
                ),
            ),
            environment=environment,
            timeout=COMMAND_TIMEOUT,
        )
        _require_success(
            fresh_observation,
            "fresh production guest cancellation observation",
        )
        assert fresh_observation.stdout == (
            f"TARGET-STOPPED={target_pid}\n".encode("ascii")
        )
        assert fresh_observation.stderr == b""

        config_path.write_text(
            f"sync-hook shell {shell_hook}\n"
            f"sync-hook python {python_hook}\n"
        )
        synchronized = _production_cli(
            project,
            environment,
            "sync",
            sandbox_name,
        )
        _require_success(
            synchronized,
            "production configured sync after cancellation",
        )
        all_events = hook_events.read_text().splitlines()
        assert len(all_events) == 5
        second_private = all_events[3].split("|", 1)[1]
        assert all_events == [
            f"shell|{first_private}",
            f"python|{first_private}",
            f"cancellation|{first_private}",
            f"shell|{second_private}",
            f"python|{second_private}",
        ]
        assert second_private != first_private
        second_private_directory = Path(second_private)
        assert not second_private_directory.exists()
        assert not (second_private_directory / "guest-exec").exists()
        assert (project / ".libresbx-shell-sync").read_text() == shell_dialogue
        assert (project / ".libresbx-python-sync").read_text() == (
            "python:explicit\n"
        )
        assert not (project / ".libresbx-later-hook").exists()
        record_property(
            "termination_cleanup_lock_evidence",
            (
                "production overflow cancelled an active configured guest "
                "helper; the actual production workload-lock release path "
                "observed its PID stopped immediately before unlock, and a "
                "contender queued before cancellation independently observed "
                "the PID stopped at exact lock acquisition; "
                "exact hook order, later-hook skipping, partial reporting, "
                "and private wrapper cleanup were verified"
            ),
        )
    except BaseException as error:
        primary_error = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problems = [
            problem
            for process in (contender_process, cancellation_process)
            if process is not None
            for problem in (_terminate_and_reap(process),)
            if problem is not None
        ]
        sandbox_cleanup = _cleanup_exact_sandbox(
            msb,
            environment=environment,
            sandbox_name=sandbox_name,
        )
        if sandbox_cleanup is not None:
            cleanup_problems.append(sandbox_cleanup)
        cleanup_problem = "; ".join(cleanup_problems) or None

    if primary_error is not None:
        if cleanup_problem is not None:
            _add_exception_note(
                primary_error,
                f"cleanup also failed: {cleanup_problem}",
            )
        raise primary_error.with_traceback(primary_traceback)
    assert cleanup_problem is None, cleanup_problem
