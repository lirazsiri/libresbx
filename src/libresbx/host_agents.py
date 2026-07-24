"""Resolve compatible host-native agent payloads for read-only guest reuse."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal


_CODEX_TARGET = "x86_64-unknown-linux-musl"
_CODEX_PLATFORM_PACKAGE = "@openai/codex-linux-x64"
_GUEST_ROOT = "/opt/libresbx/host-tools"


def _which(command: str, path: str | None) -> str | None:
    return shutil.which(command, path=path)


def _read_bytes(path: str, limit: int | None = None) -> bytes:
    with open(path, "rb") as stream:
        return stream.read() if limit is None else stream.read(limit)


@dataclass(frozen=True)
class HostAgentDependencies:
    """Injected filesystem, platform, discovery, and process seams."""

    which: Callable[[str, str | None], str | None] = _which
    realpath: Callable[[str], str] = os.path.realpath
    lstat: Callable[[str], os.stat_result] = os.lstat
    listdir: Callable[[str], list[str]] = os.listdir
    read_bytes: Callable[[str, int | None], bytes] = _read_bytes
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    system: Callable[[], str] = platform.system
    machine: Callable[[], str] = platform.machine


@dataclass(frozen=True)
class HostAgentPayload:
    """One exact, compatible host payload and its guest projection contract."""

    agent: Literal["codex", "claude"]
    source: str
    directory: bool
    executable: str
    guest_source: str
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
            guest_source = f"{_GUEST_ROOT}/{agent}"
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

        if not _valid_version(agent, version_executable, deps):
            return None
        fingerprint = _fingerprint(source, directory=directory, dependencies=deps)
        return HostAgentPayload(
            agent=agent,
            source=source,
            directory=directory,
            executable=guest_executable,
            guest_source=guest_source,
            fingerprint=fingerprint,
        )
    # Host reuse is an optional fast path. Any discovery or validation failure
    # deliberately leaves the existing network preparation plan in place.
    except Exception:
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


def _valid_version(
    agent: str, executable: str, dependencies: HostAgentDependencies
) -> bool:
    try:
        completed = dependencies.run(
            (executable, "--version"),
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    output = f"{completed.stdout or ''}\n{completed.stderr or ''}".lower()
    marker = "claude" if agent == "claude" else "codex"
    return completed.returncode == 0 and marker in output


def _fingerprint(
    source: str,
    *,
    directory: bool,
    dependencies: HostAgentDependencies,
) -> str:
    entries: list[tuple[str, str, int, int, int]] = []

    def visit(path: str, relative: str) -> None:
        metadata = dependencies.lstat(path)
        kind = (
            "directory"
            if stat.S_ISDIR(metadata.st_mode)
            else "file"
            if stat.S_ISREG(metadata.st_mode)
            else "symlink"
            if stat.S_ISLNK(metadata.st_mode)
            else "other"
        )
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
                visit(os.path.join(path, name), name if relative == "." else f"{relative}/{name}")

    visit(source, ".")
    if not directory and entries[0][1] != "file":
        raise ValueError("direct payload is not a regular file")
    encoded = json.dumps(entries, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def fallback_compatibility(agent: str) -> tuple[str, str, str]:
    """Return the compatibility identity for the existing npm fallback."""

    if agent not in {"codex", "claude"}:
        raise ValueError("unknown built-in agent")
    return (agent, "fallback", "")
