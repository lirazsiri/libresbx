"""Driver-neutral, bounded staging for one-file host synchronization adapters."""

from __future__ import annotations

import os
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .config import SyncHook, validate_guest_relative_file
from .models import (
    ManagedSyncTarget,
    PreparedSyncSession,
    SyncReason,
    SyncStepOutcome,
    SyncStepState,
)

DEFAULT_FILE_BYTES = 64 * 1024 * 1024
DEFAULT_DIAGNOSTIC_BYTES = 64 * 1024
DEFAULT_WALL_SECONDS = 30.0


@dataclass(frozen=True)
class StagingLimits:
    """Resource bounds for one staged-file adapter invocation."""

    input_bytes: int = DEFAULT_FILE_BYTES
    output_bytes: int = DEFAULT_FILE_BYTES
    diagnostic_bytes: int = DEFAULT_DIAGNOSTIC_BYTES
    wall_seconds: float = DEFAULT_WALL_SECONDS
    term_seconds: float = 0.5
    kill_seconds: float = 0.5

    def __post_init__(self) -> None:
        if (
            self.input_bytes <= 0
            or self.output_bytes <= 0
            or self.diagnostic_bytes <= 0
            or self.wall_seconds <= 0
            or self.term_seconds < 0
            or self.kill_seconds < 0
        ):
            raise ValueError("staging limits must be positive")


def run_staged_sync_hooks(
    hooks: tuple[SyncHook, ...],
    reason: SyncReason,
    target: ManagedSyncTarget,
    session: PreparedSyncSession,
    *,
    limits: StagingLimits | None = None,
) -> tuple[SyncStepOutcome, ...]:
    """Run hooks in order and truthfully skip everything after the first failure."""

    outcomes: list[SyncStepOutcome] = []
    stopped = False
    for hook in hooks:
        if stopped:
            outcomes.append(
                SyncStepOutcome(
                    hook.name,
                    SyncStepState.SKIPPED,
                    "skipped after an earlier synchronization failure",
                )
            )
            continue
        outcome = run_staged_sync_hook(
            hook,
            reason,
            target,
            session,
            limits=limits,
        )
        outcomes.append(outcome)
        stopped = not outcome.succeeded
    return tuple(outcomes)


def run_staged_sync_hook(
    hook: SyncHook,
    reason: SyncReason,
    target: ManagedSyncTarget,
    session: PreparedSyncSession,
    *,
    limits: StagingLimits | None = None,
) -> SyncStepOutcome:
    """Stage one guest file, invoke one trusted adapter, and replace that file."""

    active = limits or StagingLimits()
    try:
        relative_file = validate_guest_relative_file(hook.guest_relative_file)
        _validate_executable(hook.executable)
    except (OSError, ValueError) as error:
        return _failed(hook, f"invalid adapter configuration: {_safe_error(error)}")

    try:
        staging = tempfile.mkdtemp(prefix="libresbx-sync-")
    except (OSError, ValueError) as error:
        return _failed(hook, f"staging could not be created: {_safe_error(error)}")
    try:
        outcome, started = _run_in_staging(
            hook,
            reason,
            target,
            session,
            relative_file,
            staging,
            active,
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    try:
        shutil.rmtree(staging)
    except FileNotFoundError:
        pass
    except OSError as error:
        message = f"staging cleanup failed: {_safe_error(error)}"
        return _partial(hook, message) if started else _failed(hook, message)
    return outcome


def _run_in_staging(
    hook: SyncHook,
    reason: SyncReason,
    target: ManagedSyncTarget,
    session: PreparedSyncSession,
    relative_file: str,
    staging: str,
    limits: StagingLimits,
) -> tuple[SyncStepOutcome, bool]:
    input_path = os.path.join(staging, "input")
    output_path = os.path.join(staging, "output")
    try:
        os.chmod(staging, 0o700)
        session.copy_from_guest(
            relative_file,
            input_path,
            max_bytes=limits.input_bytes,
        )
        _validate_regular_file(input_path, limits.input_bytes, label="staged input")
        if os.path.lexists(output_path):
            raise ValueError("staged output must be absent before adapter start")
    except Exception as error:
        return _failed(hook, f"input staging failed: {_safe_error(error)}"), False

    environment = {
        "PATH": os.defpath,
        "LANG": "C",
        "LC_ALL": "C",
        "LIBRESBX_SYNC_REASON": reason.value,
        "LIBRESBX_HOST_PROJECT": target.source_root,
        "LIBRESBX_SYNC_INPUT": input_path,
        "LIBRESBX_SYNC_OUTPUT": output_path,
    }
    try:
        process = subprocess.Popen(
            [hook.executable, "sync"],
            cwd=staging,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except (OSError, ValueError) as error:
        return _failed(
            hook, f"adapter could not be started: {_safe_error(error)}"
        ), False
    try:
        try:
            returncode, stdout, stderr, supervision_failure = _collect_bounded(
                process, limits
            )
        except Exception as error:
            return (
                _partial(
                    hook,
                    f"adapter supervision failed: {_safe_error(error)}",
                    returncode=process.returncode,
                ),
                True,
            )
    finally:
        _terminate_process_group(process, limits)
        try:
            process.wait(timeout=0)
        except subprocess.TimeoutExpired:
            pass
    if supervision_failure is not None:
        if process.returncode is not None:
            returncode = process.returncode
        return (
            _partial(
                hook,
                supervision_failure,
                stdout=stdout,
                stderr=stderr,
                returncode=returncode,
            ),
            True,
        )
    if returncode != 0:
        return (
            _partial(
                hook,
                (
                    f"adapter terminated by signal {-returncode}"
                    if returncode < 0
                    else f"adapter exited with status {returncode}"
                ),
                stdout=stdout,
                stderr=stderr,
                returncode=returncode,
            ),
            True,
        )
    try:
        _validate_regular_file(
            output_path,
            limits.output_bytes,
            label="adapter output",
        )
        session.copy_to_guest(
            output_path,
            relative_file,
            max_bytes=limits.output_bytes,
        )
    except Exception as error:
        return (
            _partial(
                hook,
                f"adapter output could not be installed: {_safe_error(error)}",
                stdout=stdout,
                stderr=stderr,
                returncode=returncode,
            ),
            True,
        )
    return (
        SyncStepOutcome(
            hook.name,
            SyncStepState.COMPLETED,
            stdout=stdout,
            stderr=stderr,
            returncode=0,
        ),
        True,
    )


def _validate_executable(path: str) -> None:
    if not path or not os.path.isabs(path):
        raise ValueError("adapter executable must be absolute")
    metadata = os.stat(path)
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError("adapter executable must be a regular file")
    if not os.access(path, os.X_OK):
        raise ValueError("adapter executable must be executable")


def _validate_regular_file(path: str, maximum: int, *, label: str) -> None:
    try:
        metadata = os.lstat(path)
    except FileNotFoundError as error:
        raise ValueError(f"{label} was not created") from error
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"{label} must be a non-symlink regular file")
    if metadata.st_size > maximum:
        raise ValueError(f"{label} exceeds {maximum} bytes")


def _collect_bounded(
    process: subprocess.Popen[bytes],
    limits: StagingLimits,
) -> tuple[int, bytes, bytes, str | None]:
    assert process.stdout is not None
    assert process.stderr is not None
    streams = {
        process.stdout.fileno(): ("stdout", bytearray()),
        process.stderr.fileno(): ("stderr", bytearray()),
    }
    selector = selectors.DefaultSelector()
    for descriptor in streams:
        os.set_blocking(descriptor, False)
        selector.register(descriptor, selectors.EVENT_READ)
    deadline = time.monotonic() + limits.wall_seconds
    failure: str | None = None
    try:
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failure = f"adapter exceeded {limits.wall_seconds:g} seconds"
                break
            events = selector.select(min(remaining, 0.05))
            for key, _mask in events:
                descriptor = key.fd
                _name, output = streams[descriptor]
                try:
                    chunk = os.read(
                        descriptor,
                        min(65_536, limits.diagnostic_bytes - len(output) + 1),
                    )
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(descriptor)
                    continue
                remaining_capacity = limits.diagnostic_bytes - len(output)
                output.extend(chunk[:remaining_capacity])
                if len(chunk) > remaining_capacity:
                    failure = (
                        f"adapter diagnostics exceed "
                        f"{limits.diagnostic_bytes} bytes"
                    )
                    break
            if failure is not None:
                break
        if failure is None:
            returncode = _wait_for_unreaped_leader(process, deadline)
            if returncode is not None:
                return (
                    returncode,
                    bytes(streams[process.stdout.fileno()][1]),
                    bytes(streams[process.stderr.fileno()][1]),
                    None,
                )
            failure = f"adapter exceeded {limits.wall_seconds:g} seconds"
        return (
            process.returncode if process.returncode is not None else -signal.SIGKILL,
            bytes(streams[process.stdout.fileno()][1]),
            bytes(streams[process.stderr.fileno()][1]),
            failure,
        )
    finally:
        selector.close()


def _wait_for_unreaped_leader(
    process: subprocess.Popen[bytes], deadline: float
) -> int | None:
    while True:
        observed = os.waitid(
            os.P_PID,
            process.pid,
            os.WEXITED | os.WNOHANG | os.WNOWAIT,
        )
        if observed is not None:
            if observed.si_code == os.CLD_EXITED:
                return observed.si_status
            return -observed.si_status
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(0.01, remaining))


def _terminate_process_group(
    process: subprocess.Popen[bytes], limits: StagingLimits
) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    if _wait_for_process_group_exit(process, limits.term_seconds):
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    _wait_for_process_group_exit(process, limits.kill_seconds)


def _wait_for_process_group_exit(
    process: subprocess.Popen[bytes], timeout: float
) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if not _process_group_has_live_members(process.pid):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.01, remaining))


def _process_group_has_live_members(process_group: int) -> bool:
    try:
        entries = os.scandir("/proc")
    except OSError:
        return True
    with entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                status = Path(entry.path, "stat").read_text()
                closing = status.rfind(")")
                if closing < 0:
                    continue
                fields = status[closing + 2 :].split()
                if (
                    len(fields) > 2
                    and int(fields[2]) == process_group
                    and fields[0] != "Z"
                ):
                    return True
            except (FileNotFoundError, PermissionError, OSError, ValueError):
                continue
    return False


def _failed(hook: SyncHook, message: str) -> SyncStepOutcome:
    return SyncStepOutcome(hook.name, SyncStepState.FAILED, message)


def _partial(
    hook: SyncHook,
    message: str,
    *,
    stdout: bytes = b"",
    stderr: bytes = b"",
    returncode: int | None = None,
) -> SyncStepOutcome:
    return SyncStepOutcome(
        hook.name,
        SyncStepState.PARTIAL,
        message,
        stdout,
        stderr,
        returncode,
    )


def _safe_error(error: BaseException) -> str:
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error)
