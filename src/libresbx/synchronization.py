"""Trusted host synchronization hooks over one driver-generated executable."""

from __future__ import annotations

import os
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from .models import (
    CommandOutcome,
    ProjectionMode,
    SyncHook,
    SyncHookOutcome,
    SyncHooksOutcome,
)


HOOK_DIAGNOSTIC_LIMIT = 64 * 1024
HOOK_TIMEOUT_SECONDS = 300.0
_PROCESS_CLEANUP_SECONDS = 10.0
_WAIT_INTERVAL = 0.01
_SYNC_REASONS = frozenset(
    {"explicit", "post-run", "post-exec", "pre-stop", "pre-remove"}
)
_RESERVED_ENVIRONMENT = frozenset(
    {
        "LIBRESBX_SYNC_REASON",
        "LIBRESBX_SYNC_HOOK",
        "LIBRESBX_SYNC_HOST_PROJECT",
        "LIBRESBX_SYNC_GUEST_ROOT",
        "LIBRESBX_SYNC_TMPDIR",
        "LIBRESBX_GUEST_EXEC",
    }
)


@dataclass(frozen=True)
class SyncHookDependencies:
    """Focused seams for bounded host execution and private cleanup."""

    bounded_run: Callable[..., subprocess.CompletedProcess[bytes]] = (
        lambda argv, **kwargs: _run_hook_bounded(argv, **kwargs)
    )
    make_tempdir: Callable[..., str] = tempfile.mkdtemp
    remove_tree: Callable[[str], None] = shutil.rmtree


def writable_host_exposures(
    projections: Sequence[object],
) -> tuple[str, ...]:
    """Extract host sources from projection-like values writable by guests."""

    return tuple(
        str(projection.source)
        for projection in projections
        if getattr(projection, "mode", None) is ProjectionMode.READ_WRITE
    )


def reject_guest_writable_paths(
    paths: Sequence[str],
    writable_exposures: Sequence[str],
) -> tuple[str, ...]:
    """Resolve trusted paths and reject any path inside a guest-writable exposure."""

    resolved_exposures: list[str] = []
    for exposure in writable_exposures:
        if not os.path.isabs(exposure):
            raise ValueError("guest-writable host exposures must be absolute")
        resolved_exposures.append(os.path.realpath(exposure))

    resolved_paths: list[str] = []
    for path in paths:
        if not os.path.isabs(path):
            raise ValueError("trusted synchronization paths must be absolute")
        resolved = os.path.realpath(path)
        for exposure in resolved_exposures:
            if _path_is_within(resolved, exposure):
                raise ValueError(
                    f"trusted synchronization path enters guest-writable "
                    f"host exposure: {path}"
                )
        resolved_paths.append(resolved)
    return tuple(resolved_paths)


def run_sync_hooks(
    hooks: Sequence[SyncHook],
    *,
    reason: str,
    host_project: str,
    guest_root: str,
    host_environment: Mapping[str, str],
    writable_exposures: Sequence[str],
    materialize_guest_exec: Callable[[str], str],
    dependencies: SyncHookDependencies | None = None,
    timeout: float = HOOK_TIMEOUT_SECONDS,
    diagnostic_limit: int = HOOK_DIAGNOSTIC_LIMIT,
) -> SyncHooksOutcome:
    """Run effective hooks sequentially and return bounded, immutable facts."""

    if not hooks:
        return SyncHooksOutcome()
    if reason not in _SYNC_REASONS:
        raise ValueError(f"unsupported synchronization reason: {reason!r}")
    if timeout <= 0:
        raise ValueError("sync hook timeout must be positive")
    if diagnostic_limit <= 0:
        raise ValueError("sync hook diagnostic limit must be positive")
    if not os.path.isabs(host_project) or not os.path.isabs(guest_root):
        raise ValueError("sync hook project and guest root must be absolute")

    deps = dependencies or SyncHookDependencies()
    canonical_project = os.path.realpath(host_project)
    try:
        resolved = reject_guest_writable_paths(
            tuple(
                path
                for hook in hooks
                for path in (hook.config_path, hook.executable)
            ),
            writable_exposures,
        )
        executable_paths = resolved[1::2]
        for hook, config_path, executable in zip(
            hooks, resolved[0::2], executable_paths, strict=True
        ):
            _require_regular_file(config_path, "sync hook configuration")
            _require_executable(executable, hook.name)
    except (OSError, ValueError) as error:
        return SyncHooksOutcome(failure=str(error))

    effective_hooks = tuple(
        replace(hook, executable=executable)
        for hook, executable in zip(hooks, executable_paths, strict=True)
    )
    private_directory: str | None = None
    started_outcomes: list[SyncHookOutcome] = []
    failure: str | None = None
    host_may_have_changed = False
    cleanup_failed = False
    try:
        try:
            private_directory = deps.make_tempdir(prefix="libresbx-sync-")
            private_directory = reject_guest_writable_paths(
                (private_directory,), writable_exposures
            )[0]
            _require_private_directory(private_directory)
            guest_exec = materialize_guest_exec(private_directory)
            guest_exec = reject_guest_writable_paths(
                (guest_exec,), writable_exposures
            )[0]
            if not _path_is_within(guest_exec, private_directory):
                raise ValueError(
                    "driver guest-exec wrapper must be inside the private "
                    "sync directory"
                )
            _require_executable(guest_exec, "driver guest-exec wrapper")
        except (OSError, ValueError) as error:
            failure = str(error)
        else:
            base_environment = {
                name: value
                for name, value in host_environment.items()
                if name not in _RESERVED_ENVIRONMENT
                and not name.startswith("LIBRESBX_SYNC_")
            }
            base_environment.update(
                {
                    "LIBRESBX_SYNC_REASON": reason,
                    "LIBRESBX_SYNC_HOST_PROJECT": canonical_project,
                    "LIBRESBX_SYNC_GUEST_ROOT": guest_root,
                    "LIBRESBX_SYNC_TMPDIR": private_directory,
                    "LIBRESBX_GUEST_EXEC": guest_exec,
                }
            )
            for hook in effective_hooks:
                environment = dict(base_environment)
                environment["LIBRESBX_SYNC_HOOK"] = hook.name
                try:
                    completed = deps.bounded_run(
                        (hook.executable, "sync"),
                        cwd=canonical_project,
                        env=environment,
                        timeout=timeout,
                        output_limit=diagnostic_limit,
                    )
                except OSError as error:
                    failure = (
                        f"sync hook {hook.name!r} could not be started: {error}"
                    )
                    break
                except subprocess.TimeoutExpired:
                    host_may_have_changed = True
                    failure = f"sync hook {hook.name!r} timed out"
                    break
                except subprocess.SubprocessError as error:
                    host_may_have_changed = True
                    cleanup_failed = True
                    failure = (
                        f"sync hook {hook.name!r} process cleanup failed: {error}"
                    )
                    break

                host_may_have_changed = True
                stdout = bytes(completed.stdout or b"")
                stderr = bytes(completed.stderr or b"")
                overflow = (
                    len(stdout) > diagnostic_limit
                    or len(stderr) > diagnostic_limit
                )
                outcome = SyncHookOutcome(
                    hook=hook,
                    command=CommandOutcome.from_returncode(completed.returncode),
                    stdout=stdout[:diagnostic_limit],
                    stderr=stderr[:diagnostic_limit],
                    diagnostic_overflow=overflow,
                )
                started_outcomes.append(outcome)
                if overflow:
                    failure = (
                        f"sync hook {hook.name!r} exceeded the "
                        f"{diagnostic_limit}-byte diagnostic limit"
                    )
                    break
                if not outcome.succeeded:
                    failure = (
                        f"sync hook {hook.name!r} exited with status "
                        f"{completed.returncode}"
                    )
                    break
    finally:
        if private_directory is not None:
            try:
                deps.remove_tree(private_directory)
            except OSError as error:
                cleanup_failed = True
                if failure is None:
                    failure = f"could not remove private sync directory: {error}"
                else:
                    failure = (
                        f"{failure}; could not remove private sync directory: {error}"
                    )
                if started_outcomes:
                    host_may_have_changed = True

    return SyncHooksOutcome(
        hooks=tuple(started_outcomes),
        failure=failure,
        host_may_have_changed=host_may_have_changed,
        cleanup_failed=cleanup_failed,
    )


def _require_regular_file(path: str, description: str) -> None:
    observed = os.stat(path)
    if not stat.S_ISREG(observed.st_mode):
        raise ValueError(f"{description} is not a regular file: {path}")


def _require_executable(path: str, hook: str) -> None:
    _require_regular_file(path, f"sync hook {hook!r}")
    if not os.access(path, os.X_OK):
        raise ValueError(f"sync hook {hook!r} is not executable: {path}")


def _require_private_directory(path: str) -> None:
    observed = os.stat(path)
    if not stat.S_ISDIR(observed.st_mode):
        raise ValueError(f"private sync path is not a directory: {path}")
    if stat.S_IMODE(observed.st_mode) != 0o700:
        raise ValueError(f"private sync directory is not mode 0700: {path}")


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _run_hook_bounded(
    argv: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    timeout: float,
    output_limit: int,
) -> subprocess.CompletedProcess[bytes]:
    """Capture bounded diagnostics and reap one owned hook process group."""

    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        start_new_session=True,
    )
    assert process.stdout is not None
    assert process.stderr is not None
    overflow = threading.Event()
    captured = (bytearray(), bytearray())

    def read(stream, destination: bytearray) -> None:
        while True:
            try:
                chunk = stream.read(
                    min(8192, output_limit + 1 - len(destination))
                )
            except (OSError, ValueError):
                return
            if not chunk:
                return
            destination.extend(chunk)
            if len(destination) > output_limit:
                overflow.set()
                return

    readers = tuple(
        threading.Thread(target=read, args=item, daemon=True)
        for item in (
            (process.stdout, captured[0]),
            (process.stderr, captured[1]),
        )
    )
    for reader in readers:
        reader.start()

    def signal_group(signum: int) -> OSError | None:
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            return None
        except OSError as error:
            return error
        return None

    def leader_exited() -> bool:
        return (
            os.waitid(
                os.P_PID,
                process.pid,
                os.WEXITED | os.WNOHANG | os.WNOWAIT,
            )
            is not None
        )

    def wait_for_leader(duration: float) -> bool:
        deadline = time.monotonic() + duration
        while not leader_exited():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(_WAIT_INTERVAL, remaining))
        return True

    deadline = time.monotonic() + timeout
    timed_out = False
    signal_problem: OSError | None = None
    while not leader_exited():
        if overflow.is_set():
            signal_problem = signal_group(signal.SIGTERM)
            wait_for_leader(_PROCESS_CLEANUP_SECONDS)
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            signal_problem = signal_group(signal.SIGTERM)
            wait_for_leader(_PROCESS_CLEANUP_SECONDS)
            break
        time.sleep(min(_WAIT_INTERVAL, remaining))

    # Keep the unreaped group leader as the numeric identity anchor while
    # terminating unsupported background descendants.
    kill_problem = signal_group(signal.SIGKILL)
    signal_problem = signal_problem or kill_problem
    try:
        returncode = process.wait(timeout=_PROCESS_CLEANUP_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise subprocess.SubprocessError(
            "sync hook process group could not be reaped"
        ) from error

    deadline = time.monotonic() + _PROCESS_CLEANUP_SECONDS
    for reader in readers:
        reader.join(timeout=max(0.0, deadline - time.monotonic()))
    readers_finished = not any(reader.is_alive() for reader in readers)
    process.stdout.close()
    process.stderr.close()
    if not readers_finished:
        raise subprocess.SubprocessError(
            "sync hook diagnostic readers could not be cleaned up"
        )
    if signal_problem is not None:
        raise subprocess.SubprocessError(
            f"sync hook process group could not be signaled: {signal_problem}"
        )
    if timed_out:
        raise subprocess.TimeoutExpired(argv, timeout)
    return subprocess.CompletedProcess(
        argv,
        returncode,
        bytes(captured[0]),
        bytes(captured[1]),
    )
