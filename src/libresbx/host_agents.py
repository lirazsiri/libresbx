"""Resolve compatible host-native agent payloads for read-only guest reuse."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import platform
import signal
import shutil
import stat
import subprocess
import threading
import time
from base64 import b64encode
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


_CODEX_TARGET = "x86_64-unknown-linux-musl"
_CODEX_PLATFORM_PACKAGE = "@openai/codex-linux-x64"
_GUEST_ROOT = "/opt/libresbx/host-tools"
_READER_CLEANUP_TIMEOUT = 1.0
_WAIT_POLL_INTERVAL = 0.01
VERSION_OUTPUT_LIMIT = 64 * 1024


class BoundedOutputExceeded(subprocess.SubprocessError):
    """One bounded subprocess exceeded its aggregate output allowance."""

    def __init__(
        self,
        cmd: Sequence[str],
        limit: int,
        *,
        returncode: int,
        output: bytes,
        stderr: bytes,
    ) -> None:
        self.cmd = tuple(cmd)
        self.limit = limit
        self.returncode = returncode
        self.output = output
        self.stderr = stderr
        super().__init__(
            f"command output exceeded the aggregate {limit}-byte limit"
        )


def _validate_bounded_output(
    completed: subprocess.CompletedProcess[bytes],
    output_limit: int,
) -> subprocess.CompletedProcess[bytes]:
    """Reject a bounded runner result that exceeds its aggregate contract."""

    streams: list[bytes] = []
    for value in (completed.stdout or b"", completed.stderr or b""):
        if isinstance(value, bytes):
            streams.append(value)
        elif isinstance(value, str):
            streams.append(value.encode("utf-8", "replace"))
        else:
            raise ValueError("bounded subprocess returned non-text output")
    stdout, stderr = streams
    if len(stdout) + len(stderr) <= output_limit:
        return completed
    bounded_stdout = stdout[:output_limit]
    bounded_stderr = stderr[: max(0, output_limit - len(bounded_stdout))]
    raise BoundedOutputExceeded(
        completed.args,
        output_limit,
        returncode=completed.returncode,
        output=bounded_stdout,
        stderr=bounded_stderr,
    )


def _which(command: str, path: str | None) -> str | None:
    if os.name == "nt":
        from .windows_host import find_program

        return find_program(command, path)
    return shutil.which(command, path=path)


def _read_bytes(path: str, limit: int | None = None) -> bytes:
    with open(path, "rb") as stream:
        return stream.read() if limit is None else stream.read(limit)


def _run_with_bounded_output(
    argv: Sequence[str],
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float,
    output_limit: int,
) -> subprocess.CompletedProcess[bytes]:
    """Run one probe without retaining more than its declared output limit."""

    if output_limit <= 0:
        raise ValueError("output limit must be positive")
    if os.name == "nt":
        from .windows_host import capture

        return _validate_bounded_output(
            capture(argv, cwd=cwd, env=env, timeout=timeout,
                    stdout_limit=output_limit, stderr_limit=output_limit),
            output_limit,
        )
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
    capture_lock = threading.Lock()
    captured = [bytearray(), bytearray()]
    readers: list[threading.Thread] = []
    reaped = False
    returncode: int | None = None

    def signal_group(signum: int) -> None:
        if sys.platform == "darwin":
            from .darwin_processes import signal_group as signal_darwin_group

            signal_darwin_group(process.pid, signum)
            return
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            pass

    def read(stream, destination: bytearray) -> None:
        while True:
            try:
                chunk = stream.read(8192)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            with capture_lock:
                remaining = output_limit + 1 - sum(map(len, captured))
                if remaining <= 0:
                    overflow.set()
                    return
                destination.extend(chunk[:remaining])
                if sum(map(len, captured)) > output_limit:
                    overflow.set()
                    return

    def captured_bytes() -> tuple[bytes, bytes]:
        with capture_lock:
            return bytes(captured[0]), bytes(captured[1])

    def finish_readers() -> bool:
        deadline = time.monotonic() + _READER_CLEANUP_TIMEOUT
        for reader in readers:
            reader.join(timeout=max(0.0, deadline - time.monotonic()))
        finished = not any(reader.is_alive() for reader in readers)
        process.stdout.close()
        process.stderr.close()
        return finished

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

    def group_has_live_members() -> bool:
        """Inspect the owned group while its unreaped leader pins the PGID."""

        if sys.platform == "darwin":
            from .darwin_processes import live_group_members

            try:
                return bool(live_group_members(process.pid))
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
                try:
                    with open(f"{entry.path}/stat") as stream:
                        stat_text = stream.read()
                    fields = stat_text.rsplit(")", 1)[1].split()
                    state = fields[0]
                    process_group = int(fields[2])
                except (IndexError, OSError, ValueError):
                    continue
                if process_group == process.pid and state != "Z":
                    return True
        return False

    def wait_for_group() -> bool:
        deadline = time.monotonic() + _READER_CLEANUP_TIMEOUT
        while group_has_live_members():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(_WAIT_POLL_INTERVAL, remaining))
        return True

    def terminate_and_reap() -> None:
        nonlocal reaped, returncode
        if reaped:
            return
        group_finished = not group_has_live_members()
        if not group_finished:
            signal_group(signal.SIGTERM)
            group_finished = wait_for_group()
        if not group_finished:
            signal_group(signal.SIGKILL)
            group_finished = wait_for_group()
        try:
            returncode = process.wait(timeout=_READER_CLEANUP_TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            returncode = process.wait(timeout=_READER_CLEANUP_TIMEOUT)
        reaped = True
        if not group_finished:
            raise subprocess.SubprocessError(
                "bounded process group remained alive after terminate/kill"
            )

    try:
        pending_readers = (
            threading.Thread(
                target=read,
                args=(process.stdout, captured[0]),
                daemon=True,
            ),
            threading.Thread(
                target=read,
                args=(process.stderr, captured[1]),
                daemon=True,
            ),
        )
        for reader in pending_readers:
            reader.start()
            readers.append(reader)

        deadline = time.monotonic() + timeout
        timed_out = False
        while not leader_exited():
            if overflow.is_set():
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            time.sleep(min(_WAIT_POLL_INTERVAL, remaining))

        if overflow.is_set() or timed_out:
            terminate_and_reap()
        else:
            # A new session makes this the only owned process group. Keep its
            # leader unreaped as the PGID anchor while clearing descendants.
            signal_group(signal.SIGKILL)
            returncode = process.wait()
            reaped = True
        readers_finished = finish_readers()
    except BaseException as primary:
        cleanup_error: BaseException | None = None
        try:
            terminate_and_reap()
        except BaseException as error:
            cleanup_error = error
        try:
            finish_readers()
        except BaseException as error:
            if cleanup_error is None:
                cleanup_error = error
        if cleanup_error is not None:
            raise primary.with_traceback(
                primary.__traceback__
            ) from cleanup_error
        raise

    assert returncode is not None
    stdout, stderr = captured_bytes()
    if timed_out or not readers_finished:
        raise subprocess.TimeoutExpired(
            argv,
            timeout,
            output=stdout,
            stderr=stderr,
        )
    return _validate_bounded_output(
        subprocess.CompletedProcess(argv, returncode, stdout, stderr),
        output_limit,
    )


@dataclass(frozen=True)
class HostAgentDependencies:
    """Injected filesystem, platform, discovery, and process seams."""

    which: Callable[[str, str | None], str | None] = _which
    realpath: Callable[[str], str] = os.path.realpath
    lstat: Callable[[str], os.stat_result] = os.lstat
    listdir: Callable[[str], list[str]] = os.listdir
    read_bytes: Callable[[str, int | None], bytes] = _read_bytes
    bounded_run: Callable[
        ..., subprocess.CompletedProcess[bytes]
    ] = _run_with_bounded_output
    system: Callable[[], str] = platform.system
    machine: Callable[[], str] = platform.machine


@dataclass(frozen=True)
class HostAgentVersion:
    """The bounded, byte-exact result of one host ``--version`` probe."""

    status: int
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True)
class HostAgentPayload:
    """One exact, compatible host payload and its guest projection contract."""

    agent: Literal["codex", "claude", "opencode"]
    source: str
    directory: bool
    executable: str
    guest_source: str
    version: HostAgentVersion
    fingerprint: str

    @property
    def compatibility(self) -> tuple[str, str, str]:
        return (self.agent, "local", self.fingerprint)

    @property
    def mount_option(self) -> str:
        return "--mount-dir" if self.directory else "--mount-file"

    @property
    def mount_specification(self) -> str:
        return f"{self.source}:{self.guest_source}:ro"

    @property
    def script(self) -> str:
        return f'{self.agent}=exec {self.executable} "$@"'


def resolve_host_agent(
    agent: str,
    *,
    environment: Mapping[str, str],
    dependencies: HostAgentDependencies | None = None,
) -> HostAgentPayload | None:
    """Return a compatible local payload, or choose the network fallback."""

    if agent not in {"codex", "claude"}:
        return None
    deps = dependencies or HostAgentDependencies()
    try:
        if deps.system() != "Linux" or deps.machine() not in {"x86_64", "amd64"}:
            return None
        discovered = deps.which(agent, environment.get("PATH"))
        if not discovered:
            return None
        command = deps.realpath(discovered)
        if not os.path.isabs(command):
            return None

        if _is_linux_x86_64_elf(command, deps):
            source = command
            directory = False
            guest_source = (
                f"{_GUEST_ROOT}/codex/bin/codex"
                if agent == "codex"
                else f"{_GUEST_ROOT}/claude/claude"
            )
            guest_executable = guest_source
            version_executable = command
        elif agent == "codex":
            target = _official_codex_target(command, deps)
            if target is None:
                return None
            source = target
            directory = True
            guest_source = f"{_GUEST_ROOT}/codex"
            guest_executable = f"{guest_source}/bin/codex"
            version_executable = os.path.join(target, "bin", "codex")
            if not _is_linux_x86_64_elf(version_executable, deps):
                return None
        else:
            return None

        version = _probe_version(agent, version_executable, deps)
        if version is None:
            return None
        fingerprint = _fingerprint(
            source,
            directory=directory,
            version=version,
            dependencies=deps,
        )
        return HostAgentPayload(
            agent=agent,
            source=source,
            directory=directory,
            executable=guest_executable,
            guest_source=guest_source,
            version=version,
            fingerprint=fingerprint,
        )
    # Host reuse is an optional fast path. Any discovery or validation failure
    # deliberately leaves the existing network preparation plan in place.
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        return None


def _official_codex_target(
    launcher: str, dependencies: HostAgentDependencies
) -> str | None:
    if os.path.basename(launcher) != "codex.js":
        return None
    package_root = dependencies.realpath(os.path.dirname(os.path.dirname(launcher)))
    package = _read_json(os.path.join(package_root, "package.json"), dependencies)
    if not isinstance(package, dict) or package.get("name") != "@openai/codex":
        return None
    optional = package.get("optionalDependencies")
    declares_platform = (
        isinstance(optional, dict) and _CODEX_PLATFORM_PACKAGE in optional
    )

    platform_root = os.path.join(
        package_root, "node_modules", *_CODEX_PLATFORM_PACKAGE.split("/")
    )
    platform_package = _read_json(
        os.path.join(platform_root, "package.json"), dependencies
    )
    candidates = []
    if isinstance(platform_package, dict) and declares_platform and (
        platform_package.get("name") == _CODEX_PLATFORM_PACKAGE
        or (
            platform_package.get("name") == "@openai/codex"
            and platform_package.get("os") == ["linux"]
            and platform_package.get("cpu") == ["x64"]
        )
    ):
        candidates.append(os.path.join(platform_root, "vendor", _CODEX_TARGET))
    candidates.append(os.path.join(package_root, "vendor", _CODEX_TARGET))

    for candidate in candidates:
        canonical = dependencies.realpath(candidate)
        vendor = dependencies.realpath(os.path.dirname(candidate))
        try:
            bounded = os.path.commonpath((canonical, vendor)) == vendor
            target_stat = dependencies.lstat(canonical)
        except (OSError, ValueError):
            continue
        if (
            bounded
            and os.path.basename(canonical) == _CODEX_TARGET
            and stat.S_ISDIR(target_stat.st_mode)
        ):
            return canonical
    return None


def _read_json(path: str, dependencies: HostAgentDependencies) -> object | None:
    try:
        return json.loads(dependencies.read_bytes(path, None).decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _is_linux_x86_64_elf(
    path: str, dependencies: HostAgentDependencies
) -> bool:
    try:
        metadata = dependencies.lstat(path)
        header = dependencies.read_bytes(path, 20)
    except OSError:
        return False
    return (
        stat.S_ISREG(metadata.st_mode)
        and bool(metadata.st_mode & 0o111)
        and len(header) >= 20
        and header[:7] == b"\x7fELF\x02\x01\x01"
        and int.from_bytes(header[18:20], "little") == 62
    )


def _probe_version(
    agent: str, executable: str, dependencies: HostAgentDependencies
) -> HostAgentVersion | None:
    try:
        completed = dependencies.bounded_run(
            (executable, "--version"),
            timeout=10,
            output_limit=VERSION_OUTPUT_LIMIT,
        )
        completed = _validate_bounded_output(completed, VERSION_OUTPUT_LIMIT)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    stdout = completed.stdout or b""
    stderr = completed.stderr or b""
    if not isinstance(stdout, bytes) or not isinstance(stderr, bytes):
        return None
    if len(stdout) > VERSION_OUTPUT_LIMIT or len(stderr) > VERSION_OUTPUT_LIMIT:
        return None
    marker = agent.encode("ascii")
    if completed.returncode != 0 or marker not in (stdout + b"\n" + stderr).lower():
        return None
    return HostAgentVersion(completed.returncode, stdout, stderr)


def _fingerprint(
    source: str,
    *,
    directory: bool,
    version: HostAgentVersion,
    dependencies: HostAgentDependencies,
) -> str:
    entries: list[tuple[str, str, int, int, int]] = []

    def visit(path: str, relative: str) -> None:
        metadata = dependencies.lstat(path)
        if stat.S_ISDIR(metadata.st_mode):
            kind = "directory"
        elif stat.S_ISREG(metadata.st_mode):
            kind = "file"
        else:
            raise ValueError("payload contains a symlink or special entry")
        entries.append(
            (
                relative,
                kind,
                stat.S_IMODE(metadata.st_mode),
                metadata.st_size,
                metadata.st_mtime_ns,
            )
        )
        if kind == "directory":
            for name in sorted(dependencies.listdir(path)):
                if (
                    not name
                    or name in {".", ".."}
                    or os.path.basename(name) != name
                    or "/" in name
                ):
                    raise ValueError("payload traversal returned an invalid entry")
                visit(
                    os.path.join(path, name),
                    name if relative == "." else f"{relative}/{name}",
                )

    visit(source, ".")
    if not directory and entries[0][1] != "file":
        raise ValueError("direct payload is not a regular file")
    entries.sort(key=lambda item: (item[0], item[1]))
    encoded = json.dumps(
        {
            "source": source,
            "version": {
                "status": version.status,
                "stdout": b64encode(version.stdout).decode("ascii"),
                "stderr": b64encode(version.stderr).decode("ascii"),
            },
            "entries": entries,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def fallback_compatibility(
    agent: str, *, recipe: str, image: str
) -> tuple[str, str, str]:
    """Return the compatibility identity for the existing npm fallback."""

    if agent not in {"codex", "claude", "opencode"}:
        raise ValueError("unknown built-in agent")
    if not recipe or not image:
        raise ValueError("fallback recipe and image must not be empty")
    encoded = json.dumps(
        {
            "version": 1,
            "agent": agent,
            "recipe": recipe,
            "image": image,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return (agent, "fallback", hashlib.sha256(encoded).hexdigest())
