"""Trusted host synchronization hooks over one driver-generated executable."""

from __future__ import annotations

import os
import posixpath
import sys
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from .errors import InfrastructureFailure
from .models import (
    CommandOutcome,
    ProjectionMode,
    SyncHook,
    SyncHookDriverBinding,
    SyncHookOutcome,
    SyncHooksOutcome,
    SyncHookSource,
)


HOOK_DIAGNOSTIC_LIMIT = 64 * 1024
HOOK_TIMEOUT_SECONDS = 300.0
_PROCESS_CLEANUP_SECONDS = 10.0
_WAIT_INTERVAL = 0.01
_SYNC_REASONS = frozenset(
    {"sync", "post-run", "post-exec", "pre-stop", "pre-remove"}
)
_RESERVED_ENVIRONMENT = frozenset(
    {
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

    exposure_roots: list[str] = []
    for exposure in writable_exposures:
        if not os.path.isabs(exposure):
            raise ValueError("guest-writable host exposures must be absolute")
        exposure_roots.extend(
            (os.path.normpath(exposure), os.path.realpath(exposure))
        )

    # A lexical check alone misses different spellings of the same directory
    # on case-insensitive or Unicode-normalizing filesystems.
    roots = [os.stat(path) for path in writable_exposures]
    resolved_paths: list[str] = []
    for path in paths:
        if not os.path.isabs(path):
            raise ValueError("trusted synchronization paths must be absolute")
        resolved = os.path.realpath(path)
        for candidate in _path_authority_chain(path):
            exposed = any(
                _path_is_within(candidate, exposure)
                for exposure in exposure_roots
            )
            if roots and not exposed:
                try:
                    entry = os.lstat(candidate)
                except FileNotFoundError:
                    continue
                exposed = any(os.path.samestat(entry, root) for root in roots)
                # Other names of a hard-linked file cannot be enumerated
                # reliably. A writable directory on its device may hold one.
                if stat.S_ISREG(entry.st_mode) and entry.st_nlink > 1:
                    exposed |= any(
                        stat.S_ISDIR(root.st_mode) and root.st_dev == entry.st_dev
                        for root in roots
                    )
            if exposed:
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
    driver: SyncHookDriverBinding | None = None,
    hook_config_sources: Sequence[SyncHookSource] = (),
    dependencies: SyncHookDependencies | None = None,
    timeout: float = HOOK_TIMEOUT_SECONDS,
    diagnostic_limit: int = HOOK_DIAGNOSTIC_LIMIT,
) -> SyncHooksOutcome:
    """Run effective hooks sequentially and return bounded, immutable facts."""

    config_sources = list(hook_config_sources)
    known_sources = {
        (source.config_path, source.config_line) for source in config_sources
    }
    for hook in hooks:
        key = (hook.config_path, hook.config_line)
        if key not in known_sources:
            config_sources.append(SyncHookSource(*key))
            known_sources.add(key)
    try:
        _validate_hook_config_sources(config_sources, writable_exposures)
    except (OSError, ValueError) as error:
        return SyncHooksOutcome(failure=str(error))

    if not hooks:
        return SyncHooksOutcome()
    if driver is None:
        return SyncHooksOutcome(
            failure=(
                "synchronization hook driver has no proven hard-kill "
                "guest-termination contract"
            )
        )
    if reason not in _SYNC_REASONS:
        raise ValueError(f"unsupported synchronization reason: {reason!r}")
    if timeout <= 0:
        raise ValueError("sync hook timeout must be positive")
    if diagnostic_limit <= 0:
        raise ValueError("sync hook diagnostic limit must be positive")
    if not os.path.isabs(host_project) or not posixpath.isabs(guest_root):
        raise ValueError("sync hook project and guest root must be absolute")

    deps = dependencies or SyncHookDependencies()
    canonical_project = os.path.realpath(host_project)
    try:
        executable_paths = reject_guest_writable_paths(
            tuple(hook.executable for hook in hooks),
            writable_exposures,
        )
        for hook, executable in zip(hooks, executable_paths, strict=True):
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
            guest_exec = driver.materialize_guest_exec(private_directory)
            guest_exec = reject_guest_writable_paths(
                (guest_exec,), writable_exposures
            )[0]
            if not _path_is_within(guest_exec, private_directory):
                raise ValueError(
                    "driver guest-exec wrapper must be inside the private "
                    "sync directory"
                )
            _require_executable(guest_exec, "driver guest-exec wrapper")
        except (InfrastructureFailure, OSError, ValueError) as error:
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
                        (hook.executable, reason),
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
    if os.name == "nt":
        from .windows_host import private_directory

        if not private_directory(path):
            raise ValueError(f"sync directory must be private: {path}")
    elif stat.S_IMODE(observed.st_mode) != 0o700:
        raise ValueError(f"private sync directory is not mode 0700: {path}")


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.normcase(os.path.commonpath((path, root))) == os.path.normcase(root)
    except ValueError:
        return False


def _path_authority_chain(path: str) -> tuple[str, ...]:
    """Return lexical and each symlink-resolution path used by an authority."""

    candidates = [os.path.normpath(path)]
    drive, tail = os.path.splitdrive(path)
    pending = deque(tail.replace(os.altsep or os.sep, os.sep).split(os.sep))
    resolved = drive + os.sep
    symlinks = 0
    while pending:
        component = pending.popleft()
        if not component or component == ".":
            continue
        if component == "..":
            resolved = os.path.dirname(resolved)
            candidates.append(resolved)
            continue
        candidate = os.path.normpath(os.path.join(resolved, component))
        candidates.append(candidate)
        try:
            observed = os.lstat(candidate)
        except OSError:
            resolved = candidate
            continue
        if not stat.S_ISLNK(observed.st_mode):
            resolved = candidate
            continue

        symlinks += 1
        if symlinks > 40:
            raise ValueError(f"too many symbolic links in trusted path: {path}")
        target = os.readlink(candidate)
        target_path = os.path.normpath(
            target
            if os.path.isabs(target)
            else os.path.join(os.path.dirname(candidate), target)
        )
        candidates.append(target_path)
        drive, tail = os.path.splitdrive(target)
        resolved = drive + os.sep if os.path.isabs(target) else os.path.dirname(candidate)
        pending.extendleft(reversed(tail.split(os.sep)))

    candidates.append(os.path.realpath(path))
    return tuple(dict.fromkeys(candidates))


def _validate_hook_config_sources(
    sources: Sequence[SyncHookSource],
    writable_exposures: Sequence[str],
) -> None:
    for source in sources:
        try:
            resolved = reject_guest_writable_paths(
                (source.config_path,), writable_exposures
            )[0]
            _require_regular_file(resolved, "sync hook configuration")
        except (OSError, ValueError) as error:
            raise ValueError(
                f"{source.config_path}:{source.config_line}: {error}"
            ) from error


def _run_hook_bounded(
    argv: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    timeout: float,
    output_limit: int,
) -> subprocess.CompletedProcess[bytes]:
    """Capture bounded diagnostics and reap one owned hook process group."""

    if os.name == "nt":
        from .windows_host import capture, hook_command

        return capture(hook_command(argv), env=env, cwd=cwd, timeout=timeout,
                       stdout_limit=output_limit, stderr_limit=output_limit)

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
        if sys.platform == "darwin":
            from .darwin_processes import signal_group as signal_darwin_group

            try:
                signal_darwin_group(process.pid, signum)
            except OSError as error:
                return error
            return None
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            return None
        except OSError as error:
            return error
        return None

    def leader_exited() -> bool:
        if sys.platform == "darwin":
            from .darwin_processes import child_exited

            return child_exited(process.pid)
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

    def group_has_live_descendants() -> bool:
        """Inspect the owned Linux process group without reaping its leader."""

        if sys.platform == "darwin":
            from .darwin_processes import live_group_members

            try:
                return bool(live_group_members(process.pid, exclude=process.pid))
            except OSError:
                return True

        try:
            entries = os.scandir("/proc")
        except OSError:
            return True
        with entries:
            for entry in entries:
                if not entry.name.isdecimal():
                    continue
                pid = int(entry.name)
                if pid == process.pid:
                    continue
                try:
                    stat_fields = (
                        Path(entry.path, "stat")
                        .read_text()
                        .rsplit(")", 1)[1]
                        .split()
                    )
                    state = stat_fields[0]
                    process_group = int(stat_fields[2])
                except (IndexError, OSError, ValueError):
                    continue
                if process_group == process.pid and state != "Z":
                    return True
        return False

    def wait_for_group(duration: float) -> bool:
        deadline = time.monotonic() + duration
        while not leader_exited() or group_has_live_descendants():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(_WAIT_INTERVAL, remaining))
        return True

    deadline = time.monotonic() + timeout
    timed_out = False
    term_sent = False
    signal_problem: OSError | None = None
    while not leader_exited():
        if overflow.is_set():
            term_sent = True
            signal_problem = signal_group(signal.SIGTERM)
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            term_sent = True
            signal_problem = signal_group(signal.SIGTERM)
            break
        time.sleep(min(_WAIT_INTERVAL, remaining))

    group_finished = leader_exited() and not group_has_live_descendants()
    if not group_finished and not term_sent:
        signal_problem = signal_group(signal.SIGTERM)
    if not group_finished:
        group_finished = wait_for_group(_PROCESS_CLEANUP_SECONDS)
    if not group_finished:
        kill_problem = signal_group(signal.SIGKILL)
        signal_problem = signal_problem or kill_problem
        group_finished = wait_for_group(_PROCESS_CLEANUP_SECONDS)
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
    if not group_finished:
        raise subprocess.SubprocessError(
            "sync hook process group remained alive after terminate/kill"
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
