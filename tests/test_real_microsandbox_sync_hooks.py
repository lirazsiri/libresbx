"""Opt-in proof for the real Microsandbox synchronous hook-provider seam."""

from __future__ import annotations

import json
import os
import re
import selectors
import signal
import stat
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Callable, NoReturn

import pytest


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
    timeout: float = COMMAND_TIMEOUT,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        argv,
        env=environment,
        input=input_bytes,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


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
    except (OSError, subprocess.SubprocessError) as error:
        problems.append(f"exact-sandbox removal raised {error!r}")

    try:
        listing = _run(
            (str(msb), "list", "--format", "json"),
            environment=environment,
            timeout=120.0,
        )
    except (OSError, subprocess.SubprocessError) as error:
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
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _readline(
    process: subprocess.Popen[bytes], *, timeout: float
) -> bytes:
    assert process.stdout is not None
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        ready = selector.select(timeout)
    assert ready, "timed out waiting for the guest command readiness line"
    line = process.stdout.readline()
    assert line, (
        "guest command exited before its readiness line: "
        f"returncode={process.poll()}"
    )
    return line


def _stop_local_client(
    process: subprocess.Popen[bytes], *, label: str
) -> str | None:
    problems: list[str] = []
    try:
        if process.poll() is not None:
            return None
        process.terminate()
        try:
            process.communicate(timeout=10.0)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.communicate(timeout=10.0)
            except subprocess.TimeoutExpired as error:
                problems.append(
                    f"{label} client remained alive after terminate/kill "
                    f"timeouts: {error!r}"
                )
    except (OSError, subprocess.SubprocessError) as error:
        problems.append(f"{label} client cleanup raised {error!r}")
    return "; ".join(problems) or None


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
    workload_lock: threading.Lock,
    supervisor_cleanup: Callable[[], None],
    events: list[str],
) -> tuple[int, bytes, bytes]:
    """Cancel one local helper without releasing its supervisor exclusion early."""

    assert workload_lock.locked()
    events.append("cancel-requested")
    helper.send_signal(signal.SIGTERM)
    try:
        helper_stdout, helper_stderr = helper.communicate(timeout=COMMAND_TIMEOUT)
        events.append("helper-client-reaped")
        observer_stdout, observer_stderr = observer.communicate(
            timeout=COMMAND_TIMEOUT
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


def test_provider_contract_cleanup_attempts_exact_removal_after_second_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DoubleTimeout:
        returncode = None

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            pass

        def kill(self) -> None:
            pass

        def communicate(self, timeout: float) -> tuple[bytes, bytes]:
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
    assert "helper client remained alive after terminate/kill timeouts" in (
        cleanup_problem
    )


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
        readiness = _readline(helper, timeout=COMMAND_TIMEOUT)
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
        rendered_version = ".".join(str(part) for part in parsed_version)
        record_property(
            "microsandbox_minimum_evidence",
            (
                "hook-specific minimum 0.6.6 proven; existing admitted "
                "minimum 0.5.3 is insufficient"
                if parsed_version == PROVEN_HOOK_SPECIFIC_MINIMUM
                else (
                    f"runtime {rendered_version} admits proven hook-specific "
                    "minimum 0.6.6; existing admitted minimum 0.5.3 is "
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
            cleanup_note = f"cleanup also failed: {cleanup_problem}"
            add_note = getattr(primary_error, "add_note", None)
            if add_note is None:
                primary_error.args = (*primary_error.args, cleanup_note)
            else:
                add_note(cleanup_note)
        raise primary_error.with_traceback(primary_traceback)
    assert cleanup_problem is None, cleanup_problem
