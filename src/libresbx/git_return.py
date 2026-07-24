"""Git-aware KVM workspace policy and isolated-workspace host state.

This module owns the trust decision made before the Microsandbox adapter sees a
workspace and the complete host-mediated Git return boundary.  The adapter only
supplies validated runtime identity and lifecycle moments.
"""

from __future__ import annotations

import argparse
import hashlib
import fcntl
import json
import os
import re
import resource
import secrets
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import BinaryIO, Callable, Iterator


SCHEMA_VERSION = 1
ISOLATED_GUEST_ROOT = "/workspace/project"
GENERATION_LABEL = "sbx.generation"
SESSION_LABEL = "sbx.git-session"
IDENTITY_LABEL = "sbx.identity"
MANAGED_LABEL = "sbx.managed"
WORKSPACE_MODE_LABEL = "sbx.workspace-mode"
CWD_LABEL = "sbx.cwd"
HOST_CWD_LABEL = "sbx.host-cwd"
_SAFE_REMOTE_COMMAND = re.compile(r"\A/[A-Za-z0-9_+./-]+\Z")
_SAFE_SANDBOX_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,254}\Z")


class GitWorkspaceError(ValueError):
    """A path is Git-shaped but cannot safely use isolated Git mode."""


class WorkspaceMode(Enum):
    ISOLATED_GIT = "isolated-git"
    LIVE_GIT = "live-git"
    LIVE_NON_GIT = "live-non-git"


class GitSeedMode(Enum):
    FAST = "fast"
    HARDENED = "hardened"


class MaskKind(Enum):
    FILE = "file"
    DIRECTORY = "directory"


@dataclass(frozen=True)
class LiveMask:
    relative_path: str
    kind: MaskKind


LIVE_MASKS = (
    LiveMask(".mcp.json", MaskKind.FILE),
    LiveMask(".git/config", MaskKind.FILE),
    LiveMask(".git/config.worktree", MaskKind.FILE),
    LiveMask(".git/hooks", MaskKind.DIRECTORY),
    LiveMask(".codex", MaskKind.DIRECTORY),
    LiveMask(".claude", MaskKind.DIRECTORY),
    LiveMask(".cursor", MaskKind.DIRECTORY),
    LiveMask(".warp", MaskKind.DIRECTORY),
    LiveMask(".vscode", MaskKind.DIRECTORY),
)


@dataclass(frozen=True)
class SeedHead:
    name: str
    oid: str


@dataclass(frozen=True)
class GitRepository:
    root: str
    launch_relative_cwd: str
    git_dir: str
    common_dir: str
    object_dir: str
    object_format: str
    seed_heads: tuple[SeedHead, ...]
    head_oid: str | None

    @property
    def seed_roots(self) -> tuple[str, ...]:
        roots = list(dict.fromkeys(head.oid for head in self.seed_heads))
        if self.head_oid is not None and self.head_oid not in roots:
            roots.append(self.head_oid)
        return tuple(roots)


@dataclass(frozen=True)
class WorkspacePolicy:
    mode: WorkspaceMode
    source_root: str
    guest_root: str
    guest_cwd: str
    repository: GitRepository | None
    masks: tuple[LiveMask, ...]
    live_mask_error: str | None = None
    skipped_masks: tuple[LiveMask, ...] = ()
    git_seed_mode: GitSeedMode = GitSeedMode.FAST

    @property
    def isolated(self) -> bool:
        return self.mode is WorkspaceMode.ISOLATED_GIT

    @property
    def warning(self) -> str | None:
        if self.mode is WorkspaceMode.ISOLATED_GIT:
            return None
        reason = (
            "--no-git-isolation was requested"
            if self.mode is WorkspaceMode.LIVE_GIT
            else "the launch directory is not a Git worktree"
        )
        protection = (
            "Existing known control-plane paths are masked"
            if self.masks
            else "No known control-plane paths currently exist to mask"
        )
        skipped = ""
        if self.skipped_masks:
            paths = ", ".join(mask.relative_path for mask in self.skipped_masks)
            skipped = f" Absent denylist paths are not protected: {paths}."
        return (
            f"Warning: {reason}; the guest can modify host files directly. "
            f"{protection}, but live mode is not a security boundary."
            f"{skipped}"
        )


@dataclass(frozen=True)
class StateLayout:
    root: str

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> "StateLayout":
        xdg = environment.get("XDG_STATE_HOME")
        if xdg:
            if not os.path.isabs(xdg):
                raise GitWorkspaceError("XDG_STATE_HOME must be an absolute path")
            base = xdg
        else:
            home = environment.get("HOME")
            if not home or not os.path.isabs(home):
                raise GitWorkspaceError(
                    "HOME is required to locate private LibreSBX state"
                )
            base = os.path.join(home, ".local", "state")
        return cls(os.path.join(os.path.normpath(base), "libresbx"))

    @property
    def sandboxes(self) -> str:
        return os.path.join(self.root, "sandboxes")

    @property
    def landings(self) -> str:
        return os.path.join(self.root, "landings")

    @property
    def mask_directory(self) -> str:
        return os.path.join(self.root, "masks", "empty-directory")

    @property
    def source_locks(self) -> str:
        return os.path.join(self.root, "locks", "sources")


@dataclass(frozen=True)
class RemoteTrackingPrefix:
    """One allocator-produced top-level name below ``refs/remotes``."""

    value: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"sbx(?:-[0-9a-f]{1,64})?", self.value):
            raise GitWorkspaceError("host remote-tracking prefix is invalid")

    @property
    def namespace(self) -> str:
        return f"refs/remotes/{self.value}"


@dataclass(frozen=True)
class GenerationManifest:
    sandbox_name: str
    identity: str
    generation: str
    session_id: str
    source_root: str
    guest_root: str
    relative_cwd: str
    object_format: str
    seed_heads: tuple[SeedHead, ...]
    seed_roots: tuple[str, ...]
    created_at: str
    landing_namespace: str
    landing_path: str
    git_seed_mode: GitSeedMode
    schema_version: int = SCHEMA_VERSION

    def to_document(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "sandbox_name": self.sandbox_name,
            "identity": self.identity,
            "generation": self.generation,
            "session_id": self.session_id,
            "source_root": self.source_root,
            "guest_root": self.guest_root,
            "relative_cwd": self.relative_cwd,
            "object_format": self.object_format,
            "seed_heads": [
                {"name": head.name, "oid": head.oid} for head in self.seed_heads
            ],
            "seed_roots": list(self.seed_roots),
            "created_at": self.created_at,
            "landing_namespace": self.landing_namespace,
            "landing_path": self.landing_path,
            "git_seed_mode": self.git_seed_mode.value,
        }


@dataclass(frozen=True)
class GenerationState:
    directory: str
    manifest_path: str
    seed_git_dir: str
    manifest: GenerationManifest

    @property
    def labels(self) -> tuple[tuple[str, str], ...]:
        return (
            (GENERATION_LABEL, self.manifest.generation),
            (SESSION_LABEL, self.manifest.session_id),
        )

    def validate_runtime_labels(self, labels: Mapping[str, object]) -> None:
        for name, expected in self.labels:
            if labels.get(name) != expected:
                raise GitWorkspaceError(
                    "Microsandbox generation labels do not match isolated host state"
                )


def _sandbox_state_directory(layout: StateLayout, sandbox_name: str) -> str:
    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    return os.path.join(layout.sandboxes, sandbox_name)


def _resolve_generation_directory(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    generation: str | None,
) -> str:
    """Resolve flat state while retaining read compatibility with legacy state."""

    _validate_state_directory_chain(layout, layout.sandboxes)
    sandbox_directory = _sandbox_state_directory(layout, sandbox_name)
    legacy_parent = os.path.join(layout.sandboxes, identity)
    flat_exists = os.path.lexists(sandbox_directory)
    legacy_exists = (
        legacy_parent != sandbox_directory and os.path.lexists(legacy_parent)
    )
    if flat_exists and legacy_exists:
        raise GitWorkspaceError("isolated sandbox has conflicting host state layouts")
    if flat_exists:
        return sandbox_directory
    if not legacy_exists:
        raise GitWorkspaceError("isolated sandbox has no host state")

    _validate_state_directory_chain(layout, legacy_parent)
    entries = [name for name in os.listdir(legacy_parent) if not name.startswith(".")]
    if generation is None:
        if len(entries) != 1 or not _valid_token(entries[0]):
            raise GitWorkspaceError(
                "isolated sandbox identity has no unique active generation"
            )
        generation = entries[0]
    elif entries != [generation]:
        raise GitWorkspaceError(
            "isolated sandbox identity has no unique active generation"
        )
    return os.path.join(legacy_parent, generation)


def load_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    dependencies: GitDependencies | None = None,
) -> GenerationState:
    """Load the sole active generation and validate its immutable binding."""

    state = _load_generation_at(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        generation=None,
        dependencies=dependencies,
    )
    manifest = state.manifest
    expected = {
        "sandbox_name": sandbox_name,
        "identity": identity,
        "generation": manifest.generation,
        "source_root": policy.source_root,
        "guest_root": policy.guest_root,
        "relative_cwd": (
            policy.repository.launch_relative_cwd if policy.repository else None
        ),
        "object_format": (
            policy.repository.object_format if policy.repository else None
        ),
        "git_seed_mode": policy.git_seed_mode,
    }
    actual = {
        "sandbox_name": manifest.sandbox_name,
        "identity": manifest.identity,
        "generation": manifest.generation,
        "source_root": manifest.source_root,
        "guest_root": manifest.guest_root,
        "relative_cwd": manifest.relative_cwd,
        "object_format": manifest.object_format,
        "git_seed_mode": manifest.git_seed_mode,
    }
    if actual != expected:
        raise GitWorkspaceError("isolated generation manifest does not match this launch")
    return state


def load_runtime_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    labels: Mapping[str, object],
    dependencies: GitDependencies | None = None,
) -> GenerationState | None:
    """Resolve isolated-workspace state from one inspected managed Microsandbox.

    An explicitly labeled live or unmanaged sandbox returns ``None``.  Missing,
    partial, unknown, or mismatched managed bindings fail closed so lifecycle
    commands cannot accidentally bypass synchronization.
    """

    managed = labels.get(MANAGED_LABEL)
    mode = labels.get(WORKSPACE_MODE_LABEL)
    generation = labels.get(GENERATION_LABEL)
    session_id = labels.get(SESSION_LABEL)
    isolated_markers = generation is not None or session_id is not None
    if managed != "true":
        if mode is not None or isolated_markers:
            raise GitWorkspaceError(
                "workspace-policy labels appear on an unmanaged sandbox"
            )
        return None
    if mode is None:
        raise GitWorkspaceError(
            "managed sandbox has no workspace-mode label; use native msb only "
            "to bypass managed lifecycle safeguards"
        )
    if mode not in {item.value for item in WorkspaceMode}:
        raise GitWorkspaceError("managed sandbox has an unknown workspace mode")
    identity = labels.get(IDENTITY_LABEL)
    if (
        not isinstance(identity, str)
        or len(identity) != 64
        or any(character not in "0123456789abcdef" for character in identity)
        or not isinstance(labels.get(CWD_LABEL), str)
        or not str(labels[CWD_LABEL]).startswith("/")
        or not isinstance(labels.get(HOST_CWD_LABEL), str)
        or not str(labels[HOST_CWD_LABEL]).startswith("/")
    ):
        raise GitWorkspaceError("managed workspace labels are incomplete or invalid")
    sandbox_state = _sandbox_state_directory(layout, sandbox_name)
    identity_state = os.path.join(layout.sandboxes, identity)
    if mode != WorkspaceMode.ISOLATED_GIT.value:
        if (
            isolated_markers
            or os.path.lexists(sandbox_state)
            or os.path.lexists(identity_state)
        ):
            raise GitWorkspaceError(
                "live workspace labels are inconsistent with isolated state"
            )
        return None
    if (
        not isinstance(generation, str)
        or not _valid_token(generation)
        or not isinstance(session_id, str)
        or not _valid_token(session_id)
    ):
        raise GitWorkspaceError("isolated Microsandbox labels are incomplete or invalid")
    state = _load_generation_at(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        generation=generation,
        dependencies=dependencies,
    )
    manifest = state.manifest
    if (
        manifest.sandbox_name != sandbox_name
        or manifest.identity != identity
        or manifest.generation != generation
        or manifest.session_id != session_id
    ):
        raise GitWorkspaceError(
            "Microsandbox labels do not match the isolated generation manifest"
        )
    expected_guest_cwd = posix_join(manifest.guest_root, manifest.relative_cwd)
    expected_host_cwd = (
        manifest.source_root
        if manifest.relative_cwd in {"", "."}
        else os.path.join(manifest.source_root, manifest.relative_cwd)
    )
    if (
        labels.get(CWD_LABEL) != expected_guest_cwd
        or labels.get(HOST_CWD_LABEL) != expected_host_cwd
    ):
        raise GitWorkspaceError(
            "Microsandbox workspace labels do not match the isolated manifest"
        )
    state.validate_runtime_labels(labels)
    return state


def _load_generation_at(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    generation: str | None,
    dependencies: GitDependencies | None,
) -> GenerationState:
    directory = _resolve_generation_directory(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        generation=generation,
    )
    _validate_state_directory_chain(layout, directory)
    manifest_path = os.path.join(directory, "manifest.json")
    info = os.lstat(manifest_path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise GitWorkspaceError("isolated generation manifest has unsafe ownership or type")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise GitWorkspaceError("isolated generation manifest has unsafe mode")
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, json.JSONDecodeError) as error:
        raise GitWorkspaceError("isolated generation manifest is unreadable") from error
    manifest = _manifest_from_document(document)
    if not _valid_token(manifest.generation) or not _valid_token(manifest.session_id):
        raise GitWorkspaceError("isolated generation manifest has invalid tokens")
    if (
        manifest.sandbox_name != sandbox_name
        or manifest.identity != identity
        or (generation is not None and manifest.generation != generation)
    ):
        raise GitWorkspaceError("isolated generation manifest does not match its path")
    if manifest.landing_namespace != f"refs/remotes/sbx-{manifest.session_id}":
        raise GitWorkspaceError("isolated generation manifest has an invalid namespace")
    if manifest.landing_path != os.path.join(
        layout.landings, manifest.session_id, "landing.git"
    ):
        raise GitWorkspaceError("isolated generation manifest has an invalid landing path")
    _validate_manifest_seeds(manifest)
    seed_git = os.path.join(directory, "seed.git")
    _validate_private_directory(seed_git)
    _validate_seed_snapshot(seed_git, manifest, dependencies)
    return GenerationState(directory, manifest_path, seed_git, manifest)


def discard_generation(state: GenerationState, layout: StateLayout) -> None:
    """Remove only a validated, unpublished active generation."""

    sandbox_directory = _sandbox_state_directory(
        layout, state.manifest.sandbox_name
    )
    legacy_parent = os.path.join(layout.sandboxes, state.manifest.identity)
    legacy_directory = os.path.join(legacy_parent, state.manifest.generation)
    _validate_state_directory_chain(layout, state.directory)
    if state.directory == sandbox_directory:
        shutil.rmtree(state.directory)
        _fsync_directory(layout.sandboxes)
        return
    if state.directory != legacy_directory:
        raise GitWorkspaceError("refusing cleanup outside the isolated sandbox directory")
    _validate_state_directory_chain(layout, legacy_parent)
    if os.listdir(legacy_parent) != [state.manifest.generation]:
        raise GitWorkspaceError(
            "refusing cleanup of an isolated identity with unexpected entries"
        )
    shutil.rmtree(state.directory)
    os.rmdir(legacy_parent)
    _fsync_directory(layout.sandboxes)


def recover_stale_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    runtime_labels: Sequence[Mapping[str, object]],
    dependencies: GitDependencies | None = None,
) -> None:
    """Remove one stale active generation only when no matching VM exists."""

    _validate_state_directory_chain(layout, layout.sandboxes)
    sandbox_directory = _sandbox_state_directory(layout, sandbox_name)
    identity_directory = os.path.join(layout.sandboxes, identity)
    if not os.path.lexists(sandbox_directory) and not os.path.lexists(
        identity_directory
    ):
        return
    state = load_generation(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        policy=policy,
        dependencies=dependencies,
    )
    if any(
        labels.get("sbx.identity") == identity
        or labels.get(GENERATION_LABEL) == state.manifest.generation
        or labels.get(SESSION_LABEL) == state.manifest.session_id
        for labels in runtime_labels
    ):
        raise GitWorkspaceError(
            "refusing stale-state recovery while a matching labeled sandbox exists"
        )
    discard_generation(state, layout)


@dataclass(frozen=True)
class GitDependencies:
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run


@dataclass(frozen=True)
class SyncLimits:
    """Conservative, internal-only synchronization resource limits."""

    advertisement_bytes: int = 1024 * 1024
    ref_count: int = 4096
    ref_name_bytes: int = 1024
    protocol_bytes: int = 64 * 1024 * 1024
    stderr_bytes: int = 256 * 1024
    staging_bytes: int = 1024 * 1024 * 1024
    landing_bytes: int = 2 * 1024 * 1024 * 1024
    wall_seconds: float = 180.0
    idle_seconds: float = 30.0
    child_cpu_seconds: int = 120
    child_memory_bytes: int = 2 * 1024 * 1024 * 1024
    child_file_bytes: int = 1024 * 1024 * 1024
    child_open_files: int = 128

    def validate(self) -> None:
        values = tuple(self.__dict__.values())
        if any(not isinstance(value, (int, float)) or value <= 0 for value in values):
            raise GitWorkspaceError("Git synchronization limits must be positive")


@dataclass(frozen=True)
class GuestGitTransport:
    """Manifest-derived endpoint for one guest upload-pack process."""

    msb_executable: str
    sandbox_name: str
    guest_root: str
    python_executable: str = sys.executable
    proxy_module: str = os.path.abspath(__file__)

    def validate(self) -> None:
        if not isinstance(self.python_executable, str) or not os.path.isabs(
            self.python_executable
        ) or not _SAFE_REMOTE_COMMAND.fullmatch(self.python_executable):
            raise GitWorkspaceError(
                "Python executable is not a shell-free absolute remote-ext command path"
            )
        for label, value in (
            ("Microsandbox executable", self.msb_executable),
            ("LibreSBX proxy module", self.proxy_module),
        ):
            if (
                not isinstance(value, str)
                or not os.path.isabs(value)
                or any(character in value for character in ("\0", "\r", "\n"))
            ):
                raise GitWorkspaceError(f"{label} is not a safe absolute argument path")
        if not isinstance(self.sandbox_name, str) or not _SAFE_SANDBOX_NAME.fullmatch(
            self.sandbox_name
        ):
            raise GitWorkspaceError("sandbox name is unsafe for Git transport")
        if (
            not isinstance(self.guest_root, str)
            or not self.guest_root.startswith("/")
            or "\0" in self.guest_root
            or "\n" in self.guest_root
            or "\r" in self.guest_root
        ):
            raise GitWorkspaceError("guest repository path is unsafe for Git transport")


@dataclass(frozen=True)
class SyncResult:
    changed: bool
    desired_heads: tuple[SeedHead, ...]
    landing_path: str | None
    transferred_guest_pack: bool


@dataclass(frozen=True)
class DirectSyncRef:
    """One raw destination ref transition with full object IDs."""

    name: bytes
    old_oid: str | None
    new_oid: str | None


@dataclass(frozen=True)
class DirectSyncResult:
    """Host refs changed by one direct guest-head synchronization."""

    prefix: RemoteTrackingPrefix
    updated: tuple[DirectSyncRef, ...]
    removed: tuple[DirectSyncRef, ...]


@dataclass(frozen=True)
class SyncDependencies:
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run


@dataclass(frozen=True)
class _ProcessGroupIdentity:
    process_group: int
    session: int
    leader_start_time: int
    pipe_inodes: frozenset[int]


def remote_ext_url(
    transport: GuestGitTransport, limits: SyncLimits | None = None
) -> str:
    """Build the generated ext transport without ever selecting a shell.

    Git's remote-ext parser does not itself invoke a shell, but Git's generic
    run-command layer may do so when argv[0] contains shell metacharacters.
    ``GuestGitTransport.validate`` therefore admits only a deliberately narrow
    executable-path alphabet.  Non-command arguments are still escaped for the
    remote-ext grammar.
    """

    active_limits = limits or SyncLimits()
    active_limits.validate()
    transport.validate()
    arguments = (
        transport.python_executable,
        transport.proxy_module,
        "proxy",
        "--msb",
        transport.msb_executable,
        "--sandbox",
        transport.sandbox_name,
        "--guest-root",
        transport.guest_root,
        "--protocol-bytes",
        str(active_limits.protocol_bytes),
        "--stderr-bytes",
        str(active_limits.stderr_bytes),
        "--wall-seconds",
        str(active_limits.wall_seconds),
        "--idle-seconds",
        str(active_limits.idle_seconds),
        "--cpu-seconds",
        str(active_limits.child_cpu_seconds),
        "--memory-bytes",
        str(active_limits.child_memory_bytes),
        "--file-bytes",
        str(active_limits.child_file_bytes),
        "--open-files",
        str(active_limits.child_open_files),
    )
    return "ext::" + " ".join(_remote_ext_escape(argument) for argument in arguments)


def direct_sync_guest_heads(
    source_root: str,
    prefix: RemoteTrackingPrefix,
    transport: GuestGitTransport,
    *,
    limits: SyncLimits | None = None,
    dependencies: SyncDependencies | None = None,
) -> DirectSyncResult:
    """Atomically mirror guest branches into one owned host ref namespace.

    Git's ordinary ref/object rules apply: a guest ``refs/heads`` target need
    not be a commit for the direct fetch to mirror it.
    """

    active_limits = limits or SyncLimits()
    active_limits.validate()
    if not isinstance(prefix, RemoteTrackingPrefix):
        raise GitWorkspaceError("direct synchronization prefix was not allocated")
    validated_prefix = RemoteTrackingPrefix(prefix.value)
    before = _read_direct_sync_refs(source_root, validated_prefix, active_limits)
    remote = remote_ext_url(transport, active_limits)
    refspec = f"+refs/heads/*:{validated_prefix.namespace}/*"
    _sync_git(
        dependencies or SyncDependencies(),
        source_root,
        (
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.ext.allow=always",
            "-c",
            "fetch.fsckObjects=true",
            "-c",
            "transfer.fsckObjects=true",
            "fetch",
            "--no-write-fetch-head",
            "--no-prune-tags",
            "--no-write-commit-graph",
            "--no-auto-maintenance",
            "--no-tags",
            "--no-recurse-submodules",
            "--atomic",
            "--prune",
            "--",
            remote,
            refspec,
        ),
        active_limits,
        "fetch guest branches directly",
    )
    after = _read_direct_sync_refs(source_root, validated_prefix, active_limits)
    updated = tuple(
        DirectSyncRef(name, before.get(name), new_oid)
        for name, new_oid in sorted(after.items())
        if before.get(name) != new_oid
    )
    removed = tuple(
        DirectSyncRef(name, old_oid, None)
        for name, old_oid in sorted(before.items())
        if name not in after
    )
    return DirectSyncResult(validated_prefix, updated, removed)


def parse_advertised_heads(
    payload: str,
    *,
    object_format: str,
    limits: SyncLimits | None = None,
    dependencies: GitDependencies | None = None,
) -> tuple[SeedHead, ...]:
    """Strictly parse one bounded ``ls-remote --heads --refs`` result."""

    active_limits = limits or SyncLimits()
    active_limits.validate()
    encoded = payload.encode("utf-8", "strict")
    if len(encoded) > active_limits.advertisement_bytes:
        raise GitWorkspaceError("guest ref advertisement exceeded its byte limit")
    oid_length = _oid_length(object_format)
    heads: list[SeedHead] = []
    names: set[str] = set()
    deps = dependencies or GitDependencies()
    for raw_line in payload.splitlines():
        if not raw_line:
            continue
        try:
            oid, name = raw_line.split("\t", 1)
        except ValueError as error:
            raise GitWorkspaceError("guest returned a malformed ref advertisement") from error
        if (
            not _valid_oid(oid, oid_length)
            or not name.startswith("refs/heads/")
            or len(name.encode("utf-8")) > active_limits.ref_name_bytes
            or any(character in name for character in ("\0", "\r", "\n"))
        ):
            raise GitWorkspaceError("guest returned an invalid branch ref or object ID")
        if name in names:
            raise GitWorkspaceError("guest branch advertisement contains duplicate refs")
        checked = _git(deps, ".", ("check-ref-format", name), check=False)
        if checked.returncode != 0:
            raise GitWorkspaceError("guest returned an invalid branch ref name")
        heads.append(SeedHead(name, oid))
        names.add(name)
        if len(heads) > active_limits.ref_count:
            raise GitWorkspaceError("guest ref advertisement exceeded its ref-count limit")
    return tuple(sorted(heads, key=lambda head: head.name))


def synchronize_generation(
    state: GenerationState,
    transport: GuestGitTransport,
    *,
    limits: SyncLimits | None = None,
    dependencies: SyncDependencies | None = None,
) -> SyncResult:
    """Reconcile one untrusted guest head set into its isolated landing.

    The guest is fetched only into a fresh disposable repository.  Publication
    is a separate local atomic push, so fetch fsck failures never contaminate the
    last-good landing object store.
    """

    active_limits = limits or SyncLimits()
    active_limits.validate()
    transport.validate()
    if transport.sandbox_name != state.manifest.sandbox_name:
        raise GitWorkspaceError("Git transport sandbox does not match isolated state")
    if transport.guest_root != state.manifest.guest_root:
        raise GitWorkspaceError("Git transport repository does not match isolated state")
    deps = dependencies or SyncDependencies()
    with _generation_lock(state):
        _validate_sync_state(state, active_limits, deps)
        seed = {head.name: head.oid for head in state.manifest.seed_heads}
        transferred = False
        last_race: GitWorkspaceError | None = None
        for attempt in range(2):
            current_landing = _read_landing_heads(state, active_limits, deps)
            first = _advertise(state, transport, active_limits, deps)
            if {head.name: head.oid for head in first} == seed:
                second = _advertise(state, transport, active_limits, deps)
                if second == first:
                    changed = bool(current_landing)
                    if current_landing:
                        _remove_landing(state)
                    return SyncResult(changed, (), None, transferred)
                last_race = _AdvertisementRace(
                    "guest branches changed during exact-seed synchronization"
                )
                continue
            staging = tempfile.mkdtemp(prefix="sync-", dir=os.path.join(state.directory, "tmp"))
            os.chmod(staging, 0o700)
            staging_git = os.path.join(staging, "staging.git")
            try:
                _init_bare(staging_git, state.manifest.object_format, active_limits, deps)
                seed_refs = _hydrate_seed(state, staging_git, active_limits, deps)
                guest_refs = _prepare_guest_candidates(
                    state,
                    staging_git,
                    first,
                    current_landing,
                    seed_refs,
                    transport,
                    active_limits,
                    deps,
                )
                transferred = transferred or bool(guest_refs)
                second = _advertise(state, transport, active_limits, deps)
                if second != first:
                    raise _AdvertisementRace(
                        "guest branches changed during synchronization"
                    )
                desired = _classify_heads(
                    state,
                    staging_git,
                    first,
                    current_landing,
                    seed_refs,
                    active_limits,
                    deps,
                )
                _validate_staging(
                    staging_git,
                    desired,
                    current_landing,
                    active_limits,
                    deps,
                )
                changed = _publish_landing(
                    state,
                    staging_git,
                    desired,
                    current_landing,
                    active_limits,
                    deps,
                )
                return SyncResult(
                    changed,
                    tuple(SeedHead(name, oid) for name, oid in sorted(desired.items())),
                    state.manifest.landing_path if desired else None,
                    transferred,
                )
            except _AdvertisementRace as error:
                last_race = error
            finally:
                _guarded_remove_staging(state, staging)
        raise GitWorkspaceError(
            "guest branches kept changing; last-good landing was preserved"
        ) from last_race


class _AdvertisementRace(GitWorkspaceError):
    pass


@contextmanager
def _generation_lock(state: GenerationState) -> Iterator[None]:
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, state.directory)
    lock_directory = os.path.join(state.directory, "locks")
    _validate_state_directory_chain(layout, lock_directory)
    path = os.path.join(lock_directory, "sync.lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise GitWorkspaceError("isolated synchronization lock is unsafe")
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _validate_sync_state(
    state: GenerationState, limits: SyncLimits, deps: SyncDependencies
) -> None:
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, state.directory)
    _validate_private_directory(state.directory)
    _validate_private_directory(os.path.join(state.directory, "tmp"))
    _validate_private_directory(state.seed_git_dir)
    if os.path.realpath(state.manifest_path) != os.path.join(
        state.directory, "manifest.json"
    ):
        raise GitWorkspaceError("isolated manifest path changed before sync")
    if state.manifest.landing_namespace != f"refs/remotes/sbx-{state.manifest.session_id}":
        raise GitWorkspaceError("isolated landing namespace changed before sync")
    _validate_manifest_seeds(state.manifest)
    _validate_private_tree(
        state.seed_git_dir,
        "immutable seed repository",
        shared_objects=state.manifest.git_seed_mode is GitSeedMode.FAST,
    )
    _validate_generated_git_config(state.seed_git_dir, "seed", limits, deps)
    _validate_seed_snapshot(
        state.seed_git_dir, state.manifest, GitDependencies(run=deps.run)
    )


def _advertise(
    state: GenerationState,
    transport: GuestGitTransport,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> tuple[SeedHead, ...]:
    remote = remote_ext_url(transport, limits)
    completed = _sync_git(
        deps,
        ".",
        (
            "-c",
            "protocol.ext.allow=always",
            "ls-remote",
            "--heads",
            "--refs",
            remote,
        ),
        limits,
        "advertise guest branches",
        stdout_limit=limits.advertisement_bytes,
    )
    return parse_advertised_heads(
        completed.stdout,
        object_format=state.manifest.object_format,
        limits=limits,
    )


def _init_bare(
    destination: str,
    object_format: str,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> None:
    template = tempfile.mkdtemp(prefix="empty-template-", dir=os.path.dirname(destination))
    try:
        _sync_git(
            deps,
            ".",
            (
                "init",
                "--bare",
                f"--object-format={object_format}",
                f"--template={template}",
                "--quiet",
                "--",
                destination,
            ),
            limits,
            "initialize disposable Git repository",
        )
    finally:
        os.rmdir(template)
    for key, value in (
        ("core.hooksPath", "/dev/null"),
        ("maintenance.auto", "false"),
        ("gc.auto", "0"),
        ("fetch.fsckObjects", "true"),
        ("fetch.unpackLimit", "0"),
        ("receive.fsckObjects", "true"),
        ("receive.maxInputSize", str(limits.protocol_bytes)),
    ):
        _sync_git(
            deps,
            destination,
            ("config", "--local", key, value),
            limits,
            "configure isolated Git repository",
        )
    _harden_tree(destination)


def _hydrate_seed(
    state: GenerationState,
    staging_git: str,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> tuple[str, ...]:
    refspecs: list[str] = []
    destinations: list[str] = []
    for index, head in enumerate(state.manifest.seed_heads):
        destination = f"refs/libresbx/seed/root-{index:04d}"
        refspecs.append(f"+{head.name}:{destination}")
        destinations.append(destination)
    detached = _sync_git(
        deps,
        state.seed_git_dir,
        ("show-ref", "--verify", "--quiet", "refs/libresbx/seed-head"),
        limits,
        "inspect immutable HEAD seed root",
        allowed=(0, 1),
    )
    if detached.returncode == 0:
        destination = "refs/libresbx/seed/head"
        refspecs.append(f"+refs/libresbx/seed-head:{destination}")
        destinations.append(destination)
    if refspecs:
        _sync_git(
            deps,
            staging_git,
            (
                "fetch",
                "--quiet",
                "--atomic",
                "--no-write-fetch-head",
                "--no-tags",
                "--no-recurse-submodules",
                "--no-auto-maintenance",
                "--",
                state.seed_git_dir,
                *refspecs,
            ),
            limits,
            "hydrate immutable seed graph",
        )
    _enforce_tree_size(staging_git, limits.staging_bytes, "staging repository")
    return tuple(destinations)


def _prepare_guest_candidates(
    state: GenerationState,
    staging_git: str,
    advertised: Sequence[SeedHead],
    landed: Mapping[str, str],
    seed_refs: Sequence[str],
    transport: GuestGitTransport,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> tuple[str, ...]:
    seed = {head.name: head.oid for head in state.manifest.seed_heads}
    fetch: list[SeedHead] = []
    for head in advertised:
        if seed.get(head.name) == head.oid or landed.get(head.name) == head.oid:
            continue
        if _object_is_commit(staging_git, head.oid, limits, deps):
            _set_staging_ref(staging_git, head, limits, deps)
        else:
            fetch.append(head)
    if not fetch:
        return ()
    remote = remote_ext_url(transport, limits)
    refspecs = tuple(
        f"+{head.name}:{_staging_ref(head.name)}" for head in fetch
    )
    _sync_git(
        deps,
        staging_git,
        (
            "-c",
            "protocol.ext.allow=always",
            "-c",
            "fetch.fsckObjects=true",
            "fetch",
            "--quiet",
            "--atomic",
            "--no-write-fetch-head",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-auto-maintenance",
            "--",
            remote,
            *refspecs,
        ),
        limits,
        "fetch provisional guest branches",
    )
    _enforce_tree_size(staging_git, limits.staging_bytes, "staging repository")
    for head in fetch:
        actual = _rev_parse(staging_git, _staging_ref(head.name), limits, deps)
        if actual != head.oid:
            raise _AdvertisementRace("guest fetched a tip different from its advertisement")
    return tuple(head.name for head in fetch)


def _classify_heads(
    state: GenerationState,
    staging_git: str,
    advertised: Sequence[SeedHead],
    landed: Mapping[str, str],
    seed_refs: Sequence[str],
    limits: SyncLimits,
    deps: SyncDependencies,
) -> dict[str, str]:
    seed = {head.name: head.oid for head in state.manifest.seed_heads}
    desired: dict[str, str] = {}
    for head in advertised:
        if head.name in seed:
            if seed[head.name] != head.oid:
                desired[head.name] = head.oid
            continue
        if landed.get(head.name) == head.oid:
            desired[head.name] = head.oid
            continue
        if not _object_is_commit(staging_git, head.oid, limits, deps):
            raise GitWorkspaceError("guest branch tip is not a fetched commit")
        arguments = ("rev-list", "--max-count=1", head.oid)
        if seed_refs:
            arguments = (*arguments, "--not", *seed_refs)
        result = _sync_git(
            deps,
            staging_git,
            arguments,
            limits,
            "classify guest branch reachability",
        )
        if result.stdout.strip():
            desired[head.name] = head.oid
    return desired


def _validate_staging(
    staging_git: str,
    desired: Mapping[str, str],
    current_landing: Mapping[str, str],
    limits: SyncLimits,
    deps: SyncDependencies,
) -> None:
    for name, oid in desired.items():
        if not _object_is_commit(staging_git, oid, limits, deps):
            # An unchanged landing result need not be hydrated in staging.
            if current_landing.get(name) == oid:
                continue
            raise GitWorkspaceError("guest branch tip is not a complete fetched commit")
        _set_staging_ref(staging_git, SeedHead(name, oid), limits, deps)
    _sync_git(
        deps,
        staging_git,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
        limits,
        "validate disposable staging objects",
    )
    _enforce_tree_size(staging_git, limits.staging_bytes, "staging repository")


def _publish_landing(
    state: GenerationState,
    staging_git: str,
    desired: Mapping[str, str],
    current: Mapping[str, str],
    limits: SyncLimits,
    deps: SyncDependencies,
) -> bool:
    if not desired:
        if current:
            _remove_landing(state)
            return True
        return False
    if desired == current:
        return False

    landing_path = state.manifest.landing_path
    session_directory = os.path.dirname(landing_path)
    landings_root = os.path.dirname(session_directory)
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, landings_root)
    new_landing = not os.path.exists(landing_path)
    temporary_session: str | None = None
    target = landing_path
    if new_landing:
        if os.path.lexists(session_directory):
            raise GitWorkspaceError("landing session exists without a valid repository")
        temporary_session = tempfile.mkdtemp(
            prefix=f".{state.manifest.session_id}-", dir=landings_root
        )
        os.chmod(temporary_session, 0o700)
        _validate_state_directory_chain(layout, temporary_session)
        target = os.path.join(temporary_session, "landing.git")
        _init_bare(target, state.manifest.object_format, limits, deps)
        _atomic_json(
            os.path.join(temporary_session, "manifest.json"),
            {
                "schema_version": SCHEMA_VERSION,
                "session_id": state.manifest.session_id,
                "generation": state.manifest.generation,
                "object_format": state.manifest.object_format,
                "landing_namespace": state.manifest.landing_namespace,
            },
        )
    else:
        _validate_landing_repository(state, limits, deps)

    staging_size = _tree_size(staging_git)
    landing_size = _tree_size(target)
    if staging_size + landing_size > limits.landing_bytes:
        if temporary_session is not None:
            shutil.rmtree(temporary_session)
        raise GitWorkspaceError("landing publication exceeded its disk limit")

    refspecs: list[str] = []
    leases: list[str] = []
    for name, oid in sorted(desired.items()):
        destination = _landing_ref(state, name)
        old = current.get(name)
        if old == oid:
            continue
        source = _staging_ref(name)
        if _rev_parse(staging_git, source, limits, deps) != oid:
            raise GitWorkspaceError("publication source is missing from staging")
        refspecs.append(f"{source}:{destination}")
        leases.append(f"--force-with-lease={destination}:{old or ''}")
    for name, old in sorted(current.items()):
        if name in desired:
            continue
        destination = _landing_ref(state, name)
        refspecs.append(f":{destination}")
        leases.append(f"--force-with-lease={destination}:{old}")
    if not refspecs:
        if temporary_session is not None:
            shutil.rmtree(temporary_session)
        return False
    try:
        _sync_git(
            deps,
            staging_git,
            (
                "-c",
                "protocol.ext.allow=never",
                "push",
                "--quiet",
                "--atomic",
                "--no-signed",
                f"--receive-pack={_git_receive_pack()}",
                *leases,
                "--",
                target,
                *refspecs,
            ),
            limits,
            "atomically publish guest branches",
        )
        if temporary_session is not None:
            _harden_tree(target)
            _validate_landing_repository_at(
                target,
                state.manifest.object_format,
                state.manifest.landing_namespace,
                limits,
                deps,
            )
            _harden_tree(temporary_session)
            os.rename(temporary_session, session_directory)
            temporary_session = None
            try:
                _fsync_directory(landings_root)
            except OSError:
                # Rename is the publication commit point. A late durability
                # diagnostic must not report that the committed result failed.
                pass
    finally:
        if temporary_session is not None and os.path.lexists(temporary_session):
            shutil.rmtree(temporary_session)
    return True


def _read_landing_heads(
    state: GenerationState,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> dict[str, str]:
    landing = state.manifest.landing_path
    session = os.path.dirname(landing)
    if not os.path.lexists(session):
        return {}
    _validate_landing_repository(state, limits, deps)
    result = _sync_git(
        deps,
        landing,
        (
            "for-each-ref",
            "--format=%(refname)%00%(objectname)",
            state.manifest.landing_namespace,
        ),
        limits,
        "read last-good landing refs",
        stdout_limit=limits.advertisement_bytes,
    )
    oid_length = _oid_length(state.manifest.object_format)
    heads: dict[str, str] = {}
    prefix = state.manifest.landing_namespace + "/"
    for line in result.stdout.splitlines():
        try:
            ref, oid = line.split("\0", 1)
        except ValueError as error:
            raise GitWorkspaceError("landing contains malformed refs") from error
        if not ref.startswith(prefix) or not _valid_oid(oid, oid_length):
            raise GitWorkspaceError("landing contains refs outside its namespace")
        name = "refs/heads/" + ref.removeprefix(prefix)
        if name in heads:
            raise GitWorkspaceError("landing contains duplicate branch refs")
        heads[name] = oid
    return heads


def _validate_landing_repository(
    state: GenerationState,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> None:
    session = os.path.dirname(state.manifest.landing_path)
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, session)
    _validate_state_directory_chain(layout, state.manifest.landing_path)
    manifest_path = os.path.join(session, "manifest.json")
    try:
        info = os.lstat(manifest_path)
    except (FileNotFoundError, OSError) as error:
        raise GitWorkspaceError("landing manifest is missing or unreadable") from error
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
    ):
        raise GitWorkspaceError("landing manifest does not match isolated state")
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, json.JSONDecodeError) as error:
        raise GitWorkspaceError("landing manifest is missing or unreadable") from error
    if (
        document.get("session_id") != state.manifest.session_id
        or document.get("generation") != state.manifest.generation
        or document.get("object_format") != state.manifest.object_format
        or document.get("landing_namespace") != state.manifest.landing_namespace
    ):
        raise GitWorkspaceError("landing manifest does not match isolated state")
    _validate_landing_repository_at(
        state.manifest.landing_path,
        state.manifest.object_format,
        state.manifest.landing_namespace,
        limits,
        deps,
    )


def _validate_landing_repository_at(
    landing: str,
    object_format: str,
    namespace: str,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> None:
    _validate_private_directory(landing)
    _validate_private_tree(landing, "landing repository")
    _validate_generated_git_config(landing, "landing", limits, deps)
    if _nonempty(os.path.join(landing, "objects", "info", "alternates")) or _nonempty(
        os.path.join(landing, "objects", "info", "http-alternates")
    ):
        raise GitWorkspaceError("landing repository uses object alternates")
    actual_format = _sync_git(
        deps,
        landing,
        ("rev-parse", "--show-object-format=storage"),
        limits,
        "validate landing object format",
    ).stdout.strip()
    if actual_format != object_format:
        raise GitWorkspaceError("landing repository object format changed")
    foreign = _sync_git(
        deps,
        landing,
        ("for-each-ref", "--format=%(refname)", "refs"),
        limits,
        "validate landing namespace",
        stdout_limit=limits.advertisement_bytes,
    ).stdout.splitlines()
    prefix = namespace + "/"
    if any(not ref.startswith(prefix) for ref in foreign):
        raise GitWorkspaceError("landing repository contains a foreign ref")
    _sync_git(
        deps,
        landing,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
        limits,
        "validate last-good landing objects",
    )
    _enforce_tree_size(landing, limits.landing_bytes, "landing repository")


def _remove_landing(state: GenerationState) -> None:
    landing = state.manifest.landing_path
    session = os.path.dirname(landing)
    landings = os.path.dirname(session)
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, landings)
    _validate_state_directory_chain(layout, session)
    _validate_state_directory_chain(layout, landing)
    if os.path.basename(session) != state.manifest.session_id:
        raise GitWorkspaceError("refusing to remove a mismatched landing session")
    shutil.rmtree(session)
    _fsync_directory(landings)


def _guarded_remove_staging(state: GenerationState, staging: str) -> None:
    temporary_root = os.path.join(state.directory, "tmp")
    if os.path.dirname(staging) != temporary_root or not os.path.basename(staging).startswith(
        "sync-"
    ):
        raise GitWorkspaceError("refusing cleanup outside generation temporary state")
    if os.path.lexists(staging):
        layout = _state_layout_for_generation(state)
        _validate_state_directory_chain(layout, temporary_root)
        _validate_state_directory_chain(layout, staging)
        info = os.lstat(staging)
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise GitWorkspaceError("disposable staging path was replaced")
        shutil.rmtree(staging)


def _sync_git(
    deps: SyncDependencies,
    cwd: str,
    arguments: Sequence[str],
    limits: SyncLimits,
    operation: str,
    *,
    allowed: tuple[int, ...] = (0,),
    stdout_limit: int | None = None,
) -> subprocess.CompletedProcess[str]:
    environment = _sanitized_git_environment()
    command = ("git", "-C", cwd, *arguments)
    effective_stdout_limit = (
        limits.protocol_bytes if stdout_limit is None else stdout_limit
    )
    try:
        if deps.run is subprocess.run:
            completed = _run_bounded_command(
                command,
                environment,
                stdout_limit=effective_stdout_limit,
                stderr_limit=limits.stderr_bytes,
                limits=limits,
                operation=operation,
            )
        else:
            completed = deps.run(
                command,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
                timeout=limits.wall_seconds,
            )
    except subprocess.TimeoutExpired as error:
        raise GitWorkspaceError(f"{operation} exceeded its wall-time limit") from error
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise GitWorkspaceError(f"could not {operation}: {error}") from error
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    if len(stdout.encode("utf-8", "replace")) > effective_stdout_limit:
        raise GitWorkspaceError(f"{operation} exceeded its stdout byte limit")
    if len(stderr.encode("utf-8", "replace")) > limits.stderr_bytes:
        raise GitWorkspaceError(f"{operation} exceeded its stderr byte limit")
    if completed.returncode not in allowed:
        detail = (stderr or stdout or "Git command failed").strip()
        raise GitWorkspaceError(f"could not {operation}: {detail}")
    return completed


def _read_direct_sync_refs(
    source_root: str,
    prefix: RemoteTrackingPrefix,
    limits: SyncLimits,
) -> dict[bytes, str]:
    operation = "inspect direct guest branch refs"
    command = (
        "git",
        "-C",
        source_root,
        "for-each-ref",
        "--format=%(objectname)%00%(refname)",
        prefix.namespace,
    )
    try:
        completed = _run_bounded_command_bytes(
            command,
            _sanitized_git_environment(),
            stdout_limit=limits.protocol_bytes,
            stderr_limit=limits.stderr_bytes,
            limits=limits,
            operation=operation,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise GitWorkspaceError(f"could not {operation}: {error}") from error
    if completed.returncode != 0:
        detail = (
            completed.stderr.decode("utf-8", "replace")
            or completed.stdout.decode("utf-8", "replace")
            or "Git command failed"
        ).strip()
        raise GitWorkspaceError(f"could not {operation}: {detail}")
    namespace = os.fsencode(prefix.namespace + "/")
    refs: dict[bytes, str] = {}
    for line in completed.stdout.splitlines():
        try:
            oid_bytes, name = line.split(b"\0", 1)
            oid = oid_bytes.decode("ascii")
        except (ValueError, UnicodeDecodeError) as error:
            raise GitWorkspaceError(
                "Git returned malformed direct guest branch refs"
            ) from error
        if (
            name in refs
            or not name.startswith(namespace)
            or len(oid) not in {40, 64}
            or any(character not in "0123456789abcdef" for character in oid)
        ):
            raise GitWorkspaceError("Git returned malformed direct guest branch refs")
        refs[name] = oid
    return refs


def _run_bounded_command(
    argv: Sequence[str],
    environment: Mapping[str, str],
    *,
    stdout_limit: int,
    stderr_limit: int,
    limits: SyncLimits,
    operation: str,
) -> subprocess.CompletedProcess[str]:
    """Capture a quiet Git command incrementally without unbounded pipes."""

    completed = _run_bounded_command_bytes(
        argv,
        environment,
        stdout_limit=stdout_limit,
        stderr_limit=stderr_limit,
        limits=limits,
        operation=operation,
    )
    try:
        stdout = completed.stdout.decode("utf-8", "strict")
    except UnicodeDecodeError as error:
        raise GitWorkspaceError(f"{operation} returned non-UTF-8 output") from error
    return subprocess.CompletedProcess(
        completed.args,
        completed.returncode,
        stdout,
        completed.stderr.decode("utf-8", "replace"),
    )


def _run_bounded_command_bytes(
    argv: Sequence[str],
    environment: Mapping[str, str],
    *,
    stdout_limit: int,
    stderr_limit: int,
    limits: SyncLimits,
    operation: str,
) -> subprocess.CompletedProcess[bytes]:
    """Capture a bounded Git command without decoding raw ref names."""

    process = subprocess.Popen(
        tuple(argv),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(environment),
        bufsize=0,
        start_new_session=True,
        preexec_fn=_child_resource_limits(limits, private_umask=True),
    )
    assert process.stdout is not None and process.stderr is not None
    group_identity = _capture_process_group_identity(
        process, (process.stdout, process.stderr)
    )
    selector = select.poll()
    stdout_buffer = bytearray()
    stderr_buffer = bytearray()
    descriptors = {
        process.stdout.fileno(): (stdout_buffer, stdout_limit, "stdout"),
        process.stderr.fileno(): (stderr_buffer, stderr_limit, "stderr"),
    }
    for descriptor in descriptors:
        os.set_blocking(descriptor, False)
        selector.register(descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
    started = time.monotonic()
    last_activity = started
    activity = _process_group_activity(
        group_identity.process_group, group_identity.session
    )
    if activity is None:
        activity = ()
    try:
        while descriptors:
            now = time.monotonic()
            remaining = limits.wall_seconds - (now - started)
            if remaining <= 0:
                raise GitWorkspaceError(f"{operation} exceeded its wall-time limit")
            current_activity = _process_group_activity(
                group_identity.process_group, group_identity.session
            )
            if current_activity is not None and current_activity != activity:
                activity = current_activity
                last_activity = now
            if now - last_activity > limits.idle_seconds:
                raise GitWorkspaceError(f"{operation} exceeded its idle-time limit")
            events = selector.poll(min(int(remaining * 1000), 100))
            for descriptor, event in events:
                if event & select.POLLIN:
                    block = os.read(descriptor, 64 * 1024)
                    if block:
                        buffer, maximum, label = descriptors[descriptor]
                        buffer.extend(block)
                        if len(buffer) > maximum:
                            raise GitWorkspaceError(
                                f"{operation} exceeded its {label} byte limit"
                            )
                        continue
                if event & (select.POLLHUP | select.POLLERR):
                    try:
                        while True:
                            block = os.read(descriptor, 64 * 1024)
                            if not block:
                                break
                            buffer, maximum, label = descriptors[descriptor]
                            buffer.extend(block)
                            if len(buffer) > maximum:
                                raise GitWorkspaceError(
                                    f"{operation} exceeded its {label} byte limit"
                                )
                    except BlockingIOError:
                        pass
                    selector.unregister(descriptor)
                    descriptors.pop(descriptor)
        returncode = process.wait(timeout=max(0.1, limits.wall_seconds))
    except BaseException:
        _terminate_process_group(process, group_identity)
        raise
    return subprocess.CompletedProcess(
        tuple(argv), returncode, bytes(stdout_buffer), bytes(stderr_buffer)
    )


def _sanitized_git_environment() -> dict[str, str]:
    environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/nonexistent"),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PROTOCOL_FROM_USER": "1",
    }
    msb_home = os.environ.get("MSB_HOME")
    if msb_home:
        # The fixed msb executable and its state root jointly identify the
        # running Microsandbox instance.  Dropping a configured state root
        # makes the remote helper address a different instance.
        environment["MSB_HOME"] = msb_home
    return environment


def _object_is_commit(
    git_dir: str,
    oid: str,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> bool:
    result = _sync_git(
        deps,
        git_dir,
        ("cat-file", "-t", oid),
        limits,
        "inspect guest branch tip",
        allowed=(0, 128),
    )
    return result.returncode == 0 and result.stdout.strip() == "commit"


def _set_staging_ref(
    git_dir: str,
    head: SeedHead,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> None:
    _sync_git(
        deps,
        git_dir,
        ("update-ref", _staging_ref(head.name), head.oid),
        limits,
        "retain staged guest branch",
    )


def _rev_parse(
    git_dir: str,
    ref: str,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> str:
    return _sync_git(
        deps,
        git_dir,
        ("rev-parse", "--verify", ref),
        limits,
        "resolve isolated Git ref",
    ).stdout.strip()


def _staging_ref(head_name: str) -> str:
    if not head_name.startswith("refs/heads/"):
        raise GitWorkspaceError("cannot stage a non-branch ref")
    return "refs/libresbx/staging/" + head_name.removeprefix("refs/heads/")


def _landing_ref(state: GenerationState, head_name: str) -> str:
    if not head_name.startswith("refs/heads/"):
        raise GitWorkspaceError("cannot publish a non-branch ref")
    return (
        state.manifest.landing_namespace
        + "/"
        + head_name.removeprefix("refs/heads/")
    )


def _oid_length(object_format: str) -> int:
    if object_format == "sha1":
        return 40
    if object_format == "sha256":
        return 64
    raise GitWorkspaceError("unsupported Git object format in isolated state")


def _tree_size(root: str) -> int:
    total = 0
    for current, directories, files in os.walk(root, followlinks=False):
        for name in (*directories, *files):
            path = os.path.join(current, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                raise GitWorkspaceError("isolated Git state unexpectedly contains a symlink")
            total += info.st_size
    return total


def _validate_private_tree(
    root: str, label: str, *, shared_objects: bool = False
) -> None:
    object_root = os.path.join(root, "objects")
    for current, directories, files in os.walk(root, followlinks=False):
        info = os.lstat(current)
        if (
            stat.S_ISLNK(info.st_mode)
            or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise GitWorkspaceError(f"{label} contains an unsafe directory")
        for name in directories:
            path = os.path.join(current, name)
            entry = os.lstat(path)
            if (
                stat.S_ISLNK(entry.st_mode)
                or entry.st_uid != os.getuid()
                or stat.S_IMODE(entry.st_mode) & 0o077
                or not stat.S_ISDIR(entry.st_mode)
            ):
                raise GitWorkspaceError(f"{label} contains an unsafe path")
        for name in files:
            path = os.path.join(current, name)
            entry = os.lstat(path)
            shared_object = shared_objects and _within(path, object_root)
            unsafe_mode = (
                stat.S_IMODE(entry.st_mode) & (0o022 if shared_object else 0o077)
            )
            if (
                stat.S_ISLNK(entry.st_mode)
                or entry.st_uid != os.getuid()
                or unsafe_mode
                or not stat.S_ISREG(entry.st_mode)
            ):
                raise GitWorkspaceError(f"{label} contains an unsafe path")


def _validate_generated_git_config(
    git_dir: str,
    kind: str,
    limits: SyncLimits,
    deps: SyncDependencies,
) -> None:
    config_path = os.path.join(git_dir, "config")
    result = _sync_git(
        deps,
        ".",
        ("config", "--file", config_path, "--null", "--list"),
        limits,
        f"validate {kind} Git configuration",
        stdout_limit=limits.stderr_bytes,
    )
    config: dict[str, str] = {}
    for entry in result.stdout.split("\0"):
        if not entry:
            continue
        try:
            key, value = entry.split("\n", 1)
        except ValueError as error:
            raise GitWorkspaceError(f"{kind} Git configuration is malformed") from error
        key = key.lower()
        if key in config:
            raise GitWorkspaceError(f"{kind} Git configuration has duplicate keys")
        config[key] = value
    required = {
        "core.bare": "true",
        "core.hookspath": "/dev/null",
        "maintenance.auto": "false",
        "gc.auto": "0",
    }
    if any(config.get(key) != value for key, value in required.items()):
        raise GitWorkspaceError(f"{kind} Git configuration changed")
    allowed = {
        "core.repositoryformatversion",
        "core.filemode",
        "core.bare",
        "core.hookspath",
        "maintenance.auto",
        "gc.auto",
        "extensions.objectformat",
    }
    if kind == "landing":
        expected = {
            "fetch.fsckobjects": "true",
            "fetch.unpacklimit": "0",
            "receive.fsckobjects": "true",
        }
        if any(config.get(key) != value for key, value in expected.items()):
            raise GitWorkspaceError("landing Git receive protections changed")
        try:
            receive_limit = int(config.get("receive.maxinputsize", ""))
        except ValueError as error:
            raise GitWorkspaceError("landing Git receive protections changed") from error
        if receive_limit != limits.protocol_bytes:
            raise GitWorkspaceError("landing Git receive protections changed")
        allowed.update((*expected, "receive.maxinputsize"))
    if set(config) - allowed:
        raise GitWorkspaceError(f"{kind} Git configuration has unexpected directives")


def _state_layout_for_generation(state: GenerationState) -> StateLayout:
    landings = os.path.dirname(os.path.dirname(state.manifest.landing_path))
    root = os.path.dirname(landings)
    layout = StateLayout(root)
    sandbox_directory = _sandbox_state_directory(
        layout, state.manifest.sandbox_name
    )
    legacy_directory = os.path.join(
        layout.sandboxes, state.manifest.identity, state.manifest.generation
    )
    if (
        state.directory not in {sandbox_directory, legacy_directory}
        or state.manifest.landing_path
        != os.path.join(layout.landings, state.manifest.session_id, "landing.git")
    ):
        raise GitWorkspaceError("isolated generation paths do not share one state root")
    return layout


def _git_receive_pack() -> str:
    executable = shutil.which(
        "git-receive-pack", path=os.environ.get("PATH", "/usr/bin:/bin")
    )
    if executable is None or not os.path.isabs(executable):
        raise GitWorkspaceError("could not find an absolute git-receive-pack executable")
    return executable


def _enforce_tree_size(root: str, maximum: int, label: str) -> None:
    if _tree_size(root) > maximum:
        raise GitWorkspaceError(f"{label} exceeded its disk limit")


def _remote_ext_escape(argument: str) -> str:
    if not argument or any(character in argument for character in ("\0", "\r", "\n")):
        raise GitWorkspaceError("remote-ext argument is empty or contains a line break")
    return argument.replace("%", "%%").replace(" ", "% ")


def run_byte_proxy(
    transport: GuestGitTransport,
    limits: SyncLimits,
    *,
    input_stream: BinaryIO | None = None,
    output_stream: BinaryIO | None = None,
    error_stream: BinaryIO | None = None,
    popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    environment: Mapping[str, str] | None = None,
) -> int:
    """Relay one Git smart-protocol stream through a fixed Microsandbox argv."""

    transport.validate()
    limits.validate()
    active_environment = dict(os.environ if environment is None else environment)
    if active_environment.get("GIT_EXT_SERVICE") != "git-upload-pack" or active_environment.get(
        "GIT_EXT_SERVICE_NOPREFIX"
    ) != "upload-pack":
        raise GitWorkspaceError("Git transport requested a service other than upload-pack")
    source = input_stream or sys.stdin.buffer
    destination = output_stream or sys.stdout.buffer
    diagnostics = error_stream or sys.stderr.buffer
    child_environment = {
        key: value
        for key, value in active_environment.items()
        if not key.startswith("GIT_")
    }
    child_environment.setdefault("PATH", "/usr/bin:/bin")
    argv = (
        transport.msb_executable,
        "exec",
        "--quiet",
        "--stream",
        transport.sandbox_name,
        "--",
        "/usr/bin/git-upload-pack",
        transport.guest_root,
    )
    try:
        child = popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_environment,
            bufsize=0,
            start_new_session=True,
            preexec_fn=_child_resource_limits(limits),
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise GitWorkspaceError(f"could not start guest Git transport: {error}") from error
    assert child.stdin is not None and child.stdout is not None and child.stderr is not None
    lock = threading.Lock()
    stopped = threading.Event()
    child_done = threading.Event()
    state: dict[str, object] = {
        "protocol": 0,
        "stderr": bytearray(),
        "last_activity": time.monotonic(),
        "error": None,
    }

    def fail(message: str) -> None:
        with lock:
            if state["error"] is None:
                state["error"] = message
        stopped.set()

    def read_block(reader: BinaryIO, stop_at_child: bool) -> bytes | None:
        try:
            descriptor = reader.fileno()
        except (AttributeError, OSError):
            return reader.read(64 * 1024)
        while not stopped.is_set() and not (stop_at_child and child_done.is_set()):
            readable, _, _ = select.select((descriptor,), (), (), 0.1)
            if readable:
                return os.read(descriptor, 64 * 1024)
        return None

    def protocol_pump(
        reader: BinaryIO,
        writer: BinaryIO,
        *,
        stop_at_child: bool,
        close_writer: bool,
    ) -> None:
        try:
            while not stopped.is_set() and not (
                stop_at_child and child_done.is_set()
            ):
                block = read_block(reader, stop_at_child)
                if block is None:
                    break
                if not block:
                    break
                with lock:
                    state["protocol"] = int(state["protocol"]) + len(block)
                    state["last_activity"] = time.monotonic()
                    exceeded = int(state["protocol"]) > limits.protocol_bytes
                if exceeded:
                    fail("guest Git protocol exceeded its byte limit")
                    break
                writer.write(block)
                writer.flush()
        except (BrokenPipeError, OSError, ValueError) as error:
            if child.poll() is None and not stopped.is_set():
                fail(f"guest Git protocol relay failed: {error}")
        finally:
            if close_writer:
                try:
                    writer.close()
                except (OSError, ValueError):
                    pass

    def stderr_pump() -> None:
        try:
            while not stopped.is_set():
                block = child.stderr.read(64 * 1024)
                if not block:
                    break
                with lock:
                    buffer = state["stderr"]
                    assert isinstance(buffer, bytearray)
                    buffer.extend(block)
                    state["last_activity"] = time.monotonic()
                    exceeded = len(buffer) > limits.stderr_bytes
                if exceeded:
                    fail("guest Git transport exceeded its stderr byte limit")
                    break
        except (OSError, ValueError) as error:
            if child.poll() is None and not stopped.is_set():
                fail(f"guest Git stderr relay failed: {error}")

    threads = (
        threading.Thread(
            target=protocol_pump,
            args=(source, child.stdin),
            kwargs={"stop_at_child": True, "close_writer": True},
            daemon=True,
        ),
        threading.Thread(
            target=protocol_pump,
            args=(child.stdout, destination),
            kwargs={"stop_at_child": False, "close_writer": False},
            daemon=True,
        ),
        threading.Thread(target=stderr_pump, daemon=True),
    )
    for thread in threads:
        thread.start()
    started = time.monotonic()
    while child.poll() is None and not stopped.wait(0.05):
        now = time.monotonic()
        with lock:
            idle = now - float(state["last_activity"])
        if now - started > limits.wall_seconds:
            fail("guest Git transport exceeded its wall-time limit")
        elif idle > limits.idle_seconds:
            fail("guest Git transport exceeded its idle-time limit")
    if stopped.is_set() and child.poll() is None:
        _terminate_process_group(child)
    returncode = child.wait()
    child_done.set()
    threads[0].join(timeout=1.0)
    threads[1].join(timeout=1.0)
    threads[2].join(timeout=1.0)
    with lock:
        error = state["error"]
        stderr = bytes(state["stderr"])
    if stderr:
        diagnostics.write(stderr)
        diagnostics.flush()
    if error is not None:
        raise GitWorkspaceError(str(error))
    if returncode != 0:
        raise GitWorkspaceError(f"guest git-upload-pack exited with status {returncode}")
    return 0


def _child_resource_limits(
    limits: SyncLimits, *, private_umask: bool = False
) -> Callable[[], None]:
    def apply() -> None:
        if private_umask:
            os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CPU, (limits.child_cpu_seconds,) * 2)
        resource.setrlimit(resource.RLIMIT_AS, (limits.child_memory_bytes,) * 2)
        resource.setrlimit(resource.RLIMIT_FSIZE, (limits.child_file_bytes,) * 2)
        resource.setrlimit(resource.RLIMIT_NOFILE, (limits.child_open_files,) * 2)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    return apply


def _read_process_stat(pid: int) -> tuple[str, ...]:
    stat_text = Path(f"/proc/{pid}/stat").read_text()
    closing = stat_text.rfind(")")
    if closing < 0:
        raise ValueError("malformed process stat")
    fields = tuple(stat_text[closing + 2 :].split())
    if len(fields) <= 19:
        raise ValueError("short process stat")
    return fields


def _capture_process_group_identity(
    child: subprocess.Popen[bytes], pipes: Sequence[BinaryIO]
) -> _ProcessGroupIdentity:
    try:
        fields = _read_process_stat(child.pid)
        process_group = int(fields[2])
        session = int(fields[3])
        start_time = int(fields[19])
        pipe_inodes = frozenset(os.fstat(pipe.fileno()).st_ino for pipe in pipes)
    except (FileNotFoundError, PermissionError, OSError, ValueError, IndexError) as error:
        _terminate_process_group(child)
        raise GitWorkspaceError("could not capture host Git process-group identity") from error
    if process_group != child.pid or session != child.pid or not pipe_inodes:
        _terminate_process_group(child)
        raise GitWorkspaceError("host Git child did not enter its own process group")
    return _ProcessGroupIdentity(process_group, session, start_time, pipe_inodes)


def _process_group_activity(
    process_group: int, session: int
) -> tuple[tuple[object, ...], ...] | None:
    """Return Linux process-group CPU/I/O activity without mistaking quiet for idle."""

    try:
        entries = os.scandir("/proc")
    except OSError:
        return None
    activity: list[tuple[object, ...]] = []
    with entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                fields = _read_process_stat(int(entry.name))
                if int(fields[2]) != process_group or int(fields[3]) != session:
                    continue
                io_values: dict[str, int] = {}
                for line in Path(entry.path, "io").read_text().splitlines():
                    key, value = line.split(":", 1)
                    if key in {"rchar", "wchar", "read_bytes", "write_bytes"}:
                        io_values[key] = int(value.strip())
                activity.append(
                    (
                        int(entry.name),
                        fields[0],
                        int(fields[7]),
                        int(fields[9]),
                        int(fields[11]),
                        int(fields[12]),
                        int(fields[19]),
                        *(io_values.get(key, 0) for key in sorted(io_values)),
                    )
                )
            except (FileNotFoundError, PermissionError, OSError, ValueError, IndexError):
                continue
    return tuple(sorted(activity)) or None


def _verified_non_zombie_group_members(
    identity: _ProcessGroupIdentity,
) -> tuple[int, ...] | None:
    try:
        entries = os.scandir("/proc")
    except OSError:
        return None
    identity_verified = False
    non_zombie: list[int] = []
    with entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                fields = _read_process_stat(pid)
                if (
                    int(fields[2]) != identity.process_group
                    or int(fields[3]) != identity.session
                ):
                    continue
                if fields[0] != "Z":
                    non_zombie.append(pid)
                if (
                    pid == identity.process_group
                    and int(fields[19]) == identity.leader_start_time
                ):
                    identity_verified = True
                with os.scandir(Path(entry.path, "fd")) as descriptors:
                    for descriptor in descriptors:
                        try:
                            target = os.readlink(descriptor.path)
                        except (FileNotFoundError, PermissionError, OSError):
                            continue
                        if any(
                            target == f"pipe:[{inode}]"
                            for inode in identity.pipe_inodes
                        ):
                            identity_verified = True
            except (FileNotFoundError, PermissionError, OSError, ValueError, IndexError):
                continue
    if not identity_verified:
        return None
    return tuple(sorted(non_zombie))


def _terminate_process_group(
    child: subprocess.Popen[bytes], identity: _ProcessGroupIdentity | None = None
) -> None:
    active_identity = identity
    if active_identity is None:
        try:
            fields = _read_process_stat(child.pid)
            if int(fields[2]) == child.pid and int(fields[3]) == child.pid:
                active_identity = _ProcessGroupIdentity(
                    child.pid, child.pid, int(fields[19]), frozenset()
                )
        except (FileNotFoundError, PermissionError, OSError, ValueError, IndexError):
            active_identity = None
    members = (
        _verified_non_zombie_group_members(active_identity)
        if active_identity is not None
        else None
    )
    if active_identity is not None and members is not None:
        os.killpg(active_identity.process_group, 15)
        grace_deadline = time.monotonic() + 1.0
        while members and time.monotonic() < grace_deadline:
            time.sleep(0.02)
            members = _verified_non_zombie_group_members(active_identity)
            if members is None:
                break
        if members:
            # The unreaped leader/starttime or inherited pipe pin is retained
            # through this check, so the PGID/session cannot be confused with
            # a subsequently reused process identity.
            verified = _verified_non_zombie_group_members(active_identity)
            if verified:
                os.killpg(active_identity.process_group, 9)
                kill_deadline = time.monotonic() + 1.0
                while verified and time.monotonic() < kill_deadline:
                    time.sleep(0.02)
                    verified = _verified_non_zombie_group_members(active_identity)
    elif child.returncode is None:
        try:
            child.terminate()
        except ProcessLookupError:
            pass
    try:
        child.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        try:
            child.kill()
        except ProcessLookupError:
            pass
        child.wait(timeout=1.0)


def _proxy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("command", choices=("proxy",))
    parser.add_argument("--msb", required=True)
    parser.add_argument("--sandbox", required=True)
    parser.add_argument("--guest-root", required=True)
    parser.add_argument("--protocol-bytes", required=True, type=int)
    parser.add_argument("--stderr-bytes", required=True, type=int)
    parser.add_argument("--wall-seconds", required=True, type=float)
    parser.add_argument("--idle-seconds", required=True, type=float)
    parser.add_argument("--cpu-seconds", required=True, type=int)
    parser.add_argument("--memory-bytes", required=True, type=int)
    parser.add_argument("--file-bytes", required=True, type=int)
    parser.add_argument("--open-files", required=True, type=int)
    return parser


def _proxy_main(argv: Sequence[str]) -> int:
    values = _proxy_parser().parse_args(argv)
    limits = SyncLimits(
        protocol_bytes=values.protocol_bytes,
        stderr_bytes=values.stderr_bytes,
        wall_seconds=values.wall_seconds,
        idle_seconds=values.idle_seconds,
        child_cpu_seconds=values.cpu_seconds,
        child_memory_bytes=values.memory_bytes,
        child_file_bytes=values.file_bytes,
        child_open_files=values.open_files,
    )
    transport = GuestGitTransport(
        values.msb, values.sandbox, values.guest_root, sys.executable
    )
    try:
        return run_byte_proxy(transport, limits)
    except GitWorkspaceError as error:
        sys.stderr.write(f"libresbx Git transport: {error}\n")
        return 1


def validate_guest_repository_copy(
    repository: GitRepository,
    guest_root: str,
    execute: Callable[
        [Sequence[str], str], subprocess.CompletedProcess[str]
    ],
) -> None:
    """Probe a new guest copy before templates or workload execution."""

    def probe(
        arguments: Sequence[str], operation: str, allowed: tuple[int, ...] = (0,)
    ) -> subprocess.CompletedProcess[str]:
        result = execute(arguments, operation)
        if result.returncode not in allowed:
            detail = (result.stderr or result.stdout or "guest command failed").strip()
            raise GitWorkspaceError(f"{operation} failed: {detail}")
        return result

    object_format = probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "rev-parse",
            "--show-object-format=storage",
        ),
        "probe guest Git object format",
    ).stdout.strip()
    if object_format != repository.object_format:
        raise GitWorkspaceError(
            "guest Git object format does not match the immutable seed"
        )
    probe(
        ("/usr/bin/test", "-x", "/usr/bin/git-upload-pack"),
        "probe guest git-upload-pack",
    )
    advertised = probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "for-each-ref",
            "--format=%(refname)%00%(objectname)",
            "refs/heads",
        ),
        "compare isolated guest branches with seed",
    ).stdout
    actual_heads = _parse_seed_heads(advertised, 40 if object_format == "sha1" else 64)
    if actual_heads != repository.seed_heads:
        raise GitWorkspaceError("isolated guest branches do not match the immutable seed")
    resolved = probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "rev-parse",
            "--verify",
            "--quiet",
            "HEAD^{commit}",
        ),
        "compare isolated guest HEAD with seed",
        (0, 1),
    )
    actual_head = resolved.stdout.strip() or None
    if actual_head != repository.head_oid:
        raise GitWorkspaceError("isolated guest HEAD does not match the immutable seed")
    probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "fsck",
            "--full",
            "--strict",
            "--no-dangling",
            "--no-reflogs",
        ),
        "validate isolated guest Git copy",
    )


def plan_workspace(
    cwd: str,
    *,
    no_git_isolation: bool = False,
    git_seed_mode: str | GitSeedMode = GitSeedMode.FAST,
    preview: bool = False,
    dependencies: GitDependencies | None = None,
) -> WorkspacePolicy:
    """Choose isolated Git or warned live mode for one launch directory."""

    canonical_cwd = os.path.realpath(cwd)
    if not os.path.isabs(canonical_cwd) or not os.path.isdir(canonical_cwd):
        raise GitWorkspaceError("working directory must be an existing directory")
    deps = dependencies or GitDependencies()
    try:
        seed_mode = (
            git_seed_mode
            if isinstance(git_seed_mode, GitSeedMode)
            else GitSeedMode(git_seed_mode)
        )
    except ValueError as error:
        raise GitWorkspaceError("Git seed mode must be 'fast' or 'hardened'") from error
    if no_git_isolation:
        location = _discover_worktree_location(canonical_cwd, deps)
        if location is not None:
            root, relative_cwd = location
            masks, skipped, mask_error = _plan_live_masks(root, LIVE_MASKS)
            if mask_error and not preview:
                raise GitWorkspaceError(mask_error)
            return WorkspacePolicy(
                WorkspaceMode.LIVE_GIT,
                root,
                root,
                posix_join(root, relative_cwd),
                None,
                masks,
                mask_error,
                skipped,
                seed_mode,
            )

    repository = discover_repository(canonical_cwd, dependencies=deps)
    if repository is None:
        masks, skipped, mask_error = _plan_live_masks(canonical_cwd, LIVE_MASKS)
        if mask_error and not preview:
            raise GitWorkspaceError(mask_error)
        return WorkspacePolicy(
            WorkspaceMode.LIVE_NON_GIT,
            canonical_cwd,
            canonical_cwd,
            canonical_cwd,
            None,
            masks,
            mask_error,
            skipped,
            seed_mode,
        )
    guest_cwd = posix_join(ISOLATED_GUEST_ROOT, repository.launch_relative_cwd)
    return WorkspacePolicy(
        WorkspaceMode.ISOLATED_GIT,
        repository.root,
        ISOLATED_GUEST_ROOT,
        guest_cwd,
        repository,
        (),
        None,
        (),
        seed_mode,
    )


def discover_repository(
    cwd: str, *, dependencies: GitDependencies | None = None
) -> GitRepository | None:
    """Discover and validate a conventional, complete Git worktree.

    ``None`` is returned only when the path is definitively outside a Git
    worktree.  Git-shaped or ambiguous paths fail closed.
    """

    deps = dependencies or GitDependencies()
    location = _discover_worktree_location(cwd, deps)
    if location is None:
        return None
    root, relative_cwd = location

    dot_git = os.path.join(root, ".git")
    _require_real_directory(dot_git, "repository .git directory")
    git_dir = _resolved_git_path(deps, root, ("rev-parse", "--absolute-git-dir"))
    common_dir = _resolved_git_path(deps, root, ("rev-parse", "--git-common-dir"))
    object_dir = _resolved_git_path(deps, root, ("rev-parse", "--git-path", "objects"))
    for label, path in (
        ("Git directory", git_dir),
        ("Git common directory", common_dir),
        ("Git object directory", object_dir),
    ):
        if not _within(path, root):
            raise GitWorkspaceError(f"{label} is outside the copied repository root")
    if git_dir != os.path.realpath(dot_git):
        raise GitWorkspaceError("linked worktrees and external Git metadata are unsupported")

    shallow = _git_text(deps, root, ("rev-parse", "--is-shallow-repository"))
    if shallow != "false" or _nonempty(os.path.join(git_dir, "shallow")):
        raise GitWorkspaceError("shallow Git repositories are unsupported")
    for name in ("alternates", "http-alternates"):
        if _nonempty(os.path.join(object_dir, "info", name)):
            raise GitWorkspaceError("Git repositories with object alternates are unsupported")
    _reject_partial_clone(deps, root)

    object_format = _git_text(
        deps, root, ("rev-parse", "--show-object-format=storage")
    )
    if object_format not in {"sha1", "sha256"}:
        raise GitWorkspaceError(f"unsupported Git object format: {object_format!r}")
    oid_length = 40 if object_format == "sha1" else 64
    seed_heads = _read_seed_heads(deps, root, oid_length)
    head_oid = _read_head(deps, root, oid_length)

    index = _git(deps, root, ("ls-files", "--stage", "-z"))
    for entry in index.stdout.split("\0"):
        if entry.startswith("160000 "):
            raise GitWorkspaceError("submodules/gitlink index entries are unsupported")

    _git(
        deps,
        root,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
    )
    return GitRepository(
        root=root,
        launch_relative_cwd=relative_cwd,
        git_dir=git_dir,
        common_dir=common_dir,
        object_dir=object_dir,
        object_format=object_format,
        seed_heads=seed_heads,
        head_oid=head_oid,
    )


def _discover_worktree_location(
    cwd: str, deps: GitDependencies
) -> tuple[str, str] | None:
    """Recognize a non-bare worktree without applying isolated-copy eligibility."""

    root_result = _git(deps, cwd, ("rev-parse", "--show-toplevel"), check=False)
    if root_result.returncode != 0:
        bare_result = _git(
            deps, cwd, ("rev-parse", "--is-bare-repository"), check=False
        )
        if bare_result.returncode == 0 and bare_result.stdout.strip() == "true":
            raise GitWorkspaceError("bare Git repositories are unsupported launch roots")
        if _has_git_marker(cwd):
            raise GitWorkspaceError(
                "Git metadata is present but the repository could not be read; "
                "use --no-git-isolation only after reviewing the risk"
            )
        return None

    root = os.path.realpath(root_result.stdout.strip())
    launch = os.path.realpath(cwd)
    if not _within(launch, root):
        raise GitWorkspaceError("Git reported a worktree root outside the launch path")
    if _git_text(deps, root, ("rev-parse", "--is-bare-repository")) != "false":
        raise GitWorkspaceError("bare Git repositories are unsupported launch roots")
    return root, os.path.relpath(launch, root)


def initialize_state_layout(layout: StateLayout) -> None:
    """Create the isolated state roots and the directory-mask source."""

    _secure_parent_path(os.path.dirname(layout.root))
    for path in (
        layout.root,
        layout.sandboxes,
        layout.landings,
        os.path.dirname(layout.mask_directory),
        layout.mask_directory,
    ):
        _ensure_private_directory(path)


def create_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    created_at: str,
    dependencies: GitDependencies | None = None,
) -> GenerationState:
    """Create one immutable isolated seed generation atomically.

    The caller must re-run repository discovery immediately before invoking this
    function.  A second discovery here detects source movement during seed
    materialization and removes the incomplete generation.
    """

    if not policy.isolated or policy.repository is None:
        raise GitWorkspaceError("generation state is only valid for isolated Git mode")
    initialize_state_layout(layout)
    if _paths_overlap(layout.root, policy.source_root):
        raise GitWorkspaceError("LibreSBX state must not overlap the source repository")
    sandbox_directory = _sandbox_state_directory(layout, sandbox_name)
    legacy_directory = os.path.join(layout.sandboxes, identity)
    if os.path.lexists(sandbox_directory) or os.path.lexists(legacy_directory):
        raise GitWorkspaceError(
            "isolated state already exists for this sandbox identity; reuse must "
            "validate its manifest and runtime labels"
        )

    generation = secrets.token_hex(16)
    session_id = secrets.token_hex(16)
    os.mkdir(sandbox_directory, 0o700)
    os.mkdir(os.path.join(sandbox_directory, "locks"), 0o700)
    os.mkdir(os.path.join(sandbox_directory, "tmp"), 0o700)
    seed_git = os.path.join(sandbox_directory, "seed.git")
    landing_path = os.path.join(layout.landings, session_id, "landing.git")
    namespace = f"refs/remotes/sbx-{session_id}"
    manifest = GenerationManifest(
        sandbox_name=sandbox_name,
        identity=identity,
        generation=generation,
        session_id=session_id,
        source_root=policy.source_root,
        guest_root=policy.guest_root,
        relative_cwd=policy.repository.launch_relative_cwd,
        object_format=policy.repository.object_format,
        seed_heads=policy.repository.seed_heads,
        seed_roots=policy.repository.seed_roots,
        created_at=created_at,
        landing_namespace=namespace,
        landing_path=landing_path,
        git_seed_mode=policy.git_seed_mode,
    )
    try:
        _materialize_seed(
            policy.repository, seed_git, policy.git_seed_mode, dependencies
        )
        current = discover_repository(policy.source_root, dependencies=dependencies)
        if current is None or not _same_seed(policy.repository, current):
            raise GitWorkspaceError(
                "the source repository changed while its isolated seed was created; retry"
            )
        manifest_path = os.path.join(sandbox_directory, "manifest.json")
        _atomic_json(manifest_path, manifest.to_document())
        _fsync_directory(sandbox_directory)
    except BaseException:
        shutil.rmtree(sandbox_directory)
        raise
    return GenerationState(sandbox_directory, manifest_path, seed_git, manifest)


def isolated_identity_fragment(policy: WorkspacePolicy) -> dict[str, object]:
    """Return stable policy data for the backend's persistent identity.

    Seed OIDs are intentionally excluded: a persistent sandbox remains its
    creation snapshot when the host checkout advances.
    """

    fragment = {
        "workspace_mode": policy.mode.value,
        "workspace_source_root": policy.source_root,
        "workspace_guest_root": policy.guest_root,
        "workspace_guest_cwd": policy.guest_cwd,
    }
    if policy.isolated:
        fragment["git_seed_mode"] = policy.git_seed_mode.value
    return fragment


def mask_source(layout: StateLayout, kind: MaskKind, empty_file: str) -> str:
    return empty_file if kind is MaskKind.FILE else layout.mask_directory


def posix_join(root: str, relative: str) -> str:
    if relative in {"", "."}:
        return root
    return root.rstrip("/") + "/" + relative.replace(os.sep, "/")


def _git(
    deps: GitDependencies,
    cwd: str,
    arguments: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/nonexistent"),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        completed = deps.run(
            ("git", "-C", cwd, *arguments),
            env=environment,
            check=False,
            capture_output=True,
            text=True,
        )
    except (OSError, ValueError) as error:
        raise GitWorkspaceError(f"could not inspect Git repository: {error}") from error
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "Git command failed").strip()
        raise GitWorkspaceError(detail)
    return completed


def _git_text(deps: GitDependencies, cwd: str, arguments: Sequence[str]) -> str:
    return _git(deps, cwd, arguments).stdout.strip()


def discover_remote_tracking_prefixes(
    source_root: str,
    *,
    dependencies: GitDependencies | None = None,
) -> frozenset[str]:
    """Return configured or existing top-level ``refs/remotes`` prefixes.

    Entries containing ``*`` come directly from configured fetch destinations
    and retain Git's single-wildcard matching semantics.
    """

    deps = dependencies or GitDependencies()
    occupied: set[str] = set()

    remotes = _git(deps, source_root, ("remote",))
    for name in remotes.stdout.splitlines():
        prefix = name.split("/", 1)[0]
        if prefix:
            occupied.add(prefix)

    refs = _git(
        deps,
        source_root,
        ("for-each-ref", "--format=%(refname)", "refs/remotes"),
    )
    for name in refs.stdout.splitlines():
        prefix = _remote_tracking_top_level(name)
        if prefix is not None:
            occupied.add(prefix)

    fetches = _git(
        deps,
        source_root,
        ("config", "--null", "--get-regexp", r"^remote\..*\.fetch$"),
        check=False,
    )
    if fetches.returncode not in {0, 1}:
        detail = (fetches.stderr or fetches.stdout or "Git command failed").strip()
        raise GitWorkspaceError(detail)
    for entry in fetches.stdout.split("\0"):
        if not entry:
            continue
        try:
            _, refspec = entry.split("\n", 1)
        except ValueError as error:
            raise GitWorkspaceError(
                "Git returned an invalid configured fetch destination"
            ) from error
        if refspec.startswith("+"):
            refspec = refspec[1:]
        if refspec.startswith("^") or ":" not in refspec:
            continue
        destination = refspec.split(":", 1)[1]
        prefix = _remote_tracking_top_level(destination)
        if prefix is not None:
            occupied.add(prefix)
    return frozenset(occupied)


def allocate_remote_tracking_prefix(
    source_root: str,
    identity: str,
    *,
    dependencies: GitDependencies | None = None,
) -> RemoteTrackingPrefix:
    """Choose ``sbx`` or the shortest identity-derived collision-free fallback."""

    if len(identity) != 64 or any(
        character not in "0123456789abcdef" for character in identity
    ):
        raise GitWorkspaceError(
            "sandbox identity must be 64 lowercase hexadecimal characters"
        )
    occupied = discover_remote_tracking_prefixes(
        source_root, dependencies=dependencies
    )
    common = RemoteTrackingPrefix("sbx")
    if not _remote_tracking_prefix_is_occupied(common.value, occupied):
        return common
    for length in range(1, len(identity) + 1):
        candidate = RemoteTrackingPrefix(f"sbx-{identity[:length]}")
        if not _remote_tracking_prefix_is_occupied(candidate.value, occupied):
            return candidate
    raise GitWorkspaceError(
        "all identity-derived host remote-tracking prefixes are occupied"
    )


def _remote_tracking_top_level(refname: str) -> str | None:
    marker = "refs/remotes/"
    if not refname.startswith(marker):
        return None
    value = refname[len(marker) :].split("/", 1)[0]
    return value or None


def _remote_tracking_prefix_is_occupied(
    candidate: str, occupied: frozenset[str]
) -> bool:
    for pattern in occupied:
        if "*" not in pattern:
            if pattern == candidate:
                return True
            continue
        before, after = pattern.split("*", 1)
        if (
            len(candidate) >= len(before) + len(after)
            and candidate.startswith(before)
            and candidate.endswith(after)
        ):
            return True
    return False


@contextmanager
def source_repository_lock(
    layout: StateLayout, source_root: str
) -> Iterator[None]:
    """Exclude concurrent host updates for one canonical source repository."""

    if not os.path.isabs(source_root):
        raise GitWorkspaceError("source repository path must be absolute")
    initialize_state_layout(layout)
    lock_parent = os.path.dirname(layout.source_locks)
    _ensure_private_directory(lock_parent)
    _ensure_private_directory(layout.source_locks)
    _validate_state_directory_chain(layout, layout.source_locks)
    canonical = os.path.realpath(source_root)
    key = hashlib.sha256(os.fsencode(canonical)).hexdigest()
    path = os.path.join(layout.source_locks, f"{key}.lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    locked = False
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise GitWorkspaceError("source repository lock is unsafe")
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        locked = True
        yield
    finally:
        if locked:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _resolved_git_path(
    deps: GitDependencies, cwd: str, arguments: Sequence[str]
) -> str:
    value = _git_text(deps, cwd, arguments)
    if not value:
        raise GitWorkspaceError("Git returned an empty metadata path")
    if not os.path.isabs(value):
        value = os.path.join(cwd, value)
    return os.path.realpath(value)


def _reject_partial_clone(deps: GitDependencies, root: str) -> None:
    result = _git(deps, root, ("config", "--null", "--list"))
    for entry in result.stdout.split("\0"):
        if not entry:
            continue
        key = entry.split("\n", 1)[0].split("=", 1)[0].lower()
        if key == "extensions.partialclone" or (
            key.startswith("remote.")
            and key.endswith((".promisor", ".partialclonefilter"))
        ):
            raise GitWorkspaceError("partial/promisor Git repositories are unsupported")


def _read_seed_heads(
    deps: GitDependencies, root: str, oid_length: int
) -> tuple[SeedHead, ...]:
    result = _git(
        deps,
        root,
        ("for-each-ref", "--format=%(refname)%00%(objectname)", "refs/heads"),
    )
    return _parse_seed_heads(result.stdout, oid_length)


def _parse_seed_heads(value: str, oid_length: int) -> tuple[SeedHead, ...]:
    heads = []
    for line in value.splitlines():
        try:
            name, oid = line.split("\0", 1)
        except ValueError as error:
            raise GitWorkspaceError("Git returned an invalid branch advertisement") from error
        if not name.startswith("refs/heads/") or not _valid_oid(oid, oid_length):
            raise GitWorkspaceError("Git returned an invalid branch ref or object ID")
        heads.append(SeedHead(name, oid))
    return tuple(heads)


def _read_head(deps: GitDependencies, root: str, oid_length: int) -> str | None:
    result = _git(
        deps, root, ("rev-parse", "--verify", "--quiet", "HEAD^{commit}"), check=False
    )
    if result.returncode == 1 and not result.stdout.strip():
        return None
    if result.returncode != 0:
        raise GitWorkspaceError("Git HEAD does not resolve to a commit")
    oid = result.stdout.strip()
    if not _valid_oid(oid, oid_length):
        raise GitWorkspaceError("Git returned an invalid HEAD object ID")
    return oid


def _materialize_seed(
    repository: GitRepository,
    destination: str,
    mode: GitSeedMode,
    dependencies: GitDependencies | None,
) -> None:
    deps = dependencies or GitDependencies()
    empty_template = tempfile.mkdtemp(prefix="libresbx-git-template-")
    try:
        clone_mode = (
            ("--local",)
            if mode is GitSeedMode.FAST
            else ("--no-local", "--no-hardlinks")
        )
        command = (
            "clone",
            "--bare",
            *clone_mode,
            "--no-tags",
            f"--template={empty_template}",
            "--",
            repository.root,
            destination,
        )
        _git(deps, repository.root, command)
    finally:
        os.rmdir(empty_template)
    _git(deps, destination, ("config", "core.hooksPath", "/dev/null"))
    _git(deps, destination, ("config", "maintenance.auto", "false"))
    _git(deps, destination, ("config", "gc.auto", "0"))
    _git(deps, destination, ("config", "--remove-section", "remote.origin"), check=False)
    for head in repository.seed_heads:
        actual = _git_text(deps, destination, ("rev-parse", "--verify", head.name))
        if actual != head.oid:
            raise GitWorkspaceError("seed branch changed during snapshot creation")
    if repository.head_oid is not None:
        _git(
            deps,
            destination,
            ("update-ref", "refs/libresbx/seed-head", repository.head_oid),
        )
    _git(
        deps,
        destination,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
    )
    if _nonempty(os.path.join(destination, "objects", "info", "alternates")):
        raise GitWorkspaceError("seed snapshot unexpectedly uses object alternates")
    _harden_tree(
        destination,
        shared_objects=mode is GitSeedMode.FAST,
    )


def _same_seed(left: GitRepository, right: GitRepository) -> bool:
    return (
        left.root == right.root
        and left.object_format == right.object_format
        and left.seed_heads == right.seed_heads
        and left.head_oid == right.head_oid
    )


def _atomic_json(path: str, document: Mapping[str, object]) -> None:
    directory = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".manifest-", dir=directory)
    try:
        os.fchmod(descriptor, 0o600)
        payload = json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n"
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _ensure_private_directory(path: str) -> None:
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise GitWorkspaceError(f"private state path is not a real directory: {path}")
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise GitWorkspaceError(f"private state path has unsafe ownership or mode: {path}")


def _secure_parent_path(path: str) -> None:
    """Create a parent chain without traversing symlinks or writable owners."""

    if not os.path.isabs(path):
        raise GitWorkspaceError("private state parent must be absolute")
    current = os.path.sep
    for component in Path(path).parts[1:]:
        current = os.path.join(current, component)
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            os.mkdir(current, 0o700)
            info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise GitWorkspaceError(
                f"private state path component is not a real directory: {current}"
            )
        if info.st_uid not in {0, os.getuid()}:
            raise GitWorkspaceError(
                f"private state path component has an unexpected owner: {current}"
            )
        unsafe_write = stat.S_IMODE(info.st_mode) & 0o022
        sticky_root = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if unsafe_write and not sticky_root:
            raise GitWorkspaceError(
                f"private state path component is group/other writable: {current}"
            )


def _validate_state_directory_chain(layout: StateLayout, target: str) -> None:
    """Revalidate every lexical ancestor before reading or removing state."""

    root = os.path.normpath(layout.root)
    target = os.path.normpath(target)
    if not os.path.isabs(root) or not _within(target, root):
        raise GitWorkspaceError("private state target is outside its trusted root")

    current = os.path.sep
    root_parent = os.path.dirname(root)
    for component in Path(root_parent).parts[1:]:
        current = os.path.join(current, component)
        _validate_state_component(current, private=False)

    current = root_parent
    relative = os.path.relpath(target, root_parent)
    for component in Path(relative).parts:
        current = os.path.join(current, component)
        _validate_state_component(current, private=True)


def _validate_state_component(path: str, *, private: bool) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise GitWorkspaceError(f"private state path component is missing: {path}") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise GitWorkspaceError(
            f"private state path component is not a real directory: {path}"
        )
    if info.st_uid not in {0, os.getuid()}:
        raise GitWorkspaceError(
            f"private state path component has an unexpected owner: {path}"
        )
    mode = stat.S_IMODE(info.st_mode)
    if private:
        if info.st_uid != os.getuid() or mode & 0o077:
            raise GitWorkspaceError(
                f"private state path component has unsafe ownership or mode: {path}"
            )
    elif mode & 0o022 and not (
        info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
    ):
        raise GitWorkspaceError(
            f"private state path component is group/other writable: {path}"
        )


def _validate_private_directory(path: str) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise GitWorkspaceError(f"private state path is missing: {path}") from error
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise GitWorkspaceError(f"private state path is not a real directory: {path}")
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise GitWorkspaceError(f"private state path has unsafe ownership or mode: {path}")


def _manifest_from_document(document: object) -> GenerationManifest:
    if not isinstance(document, dict) or document.get("schema_version") != SCHEMA_VERSION:
        raise GitWorkspaceError("isolated generation manifest has an unsupported schema")
    required_strings = (
        "sandbox_name",
        "identity",
        "generation",
        "session_id",
        "source_root",
        "guest_root",
        "relative_cwd",
        "object_format",
        "created_at",
        "landing_namespace",
        "landing_path",
    )
    if any(not isinstance(document.get(name), str) for name in required_strings):
        raise GitWorkspaceError("isolated generation manifest has invalid fields")
    seed_mode_value = document.get("git_seed_mode", GitSeedMode.HARDENED.value)
    try:
        seed_mode = GitSeedMode(seed_mode_value)
    except (TypeError, ValueError) as error:
        raise GitWorkspaceError(
            "isolated generation manifest has invalid Git seed mode"
        ) from error
    heads_value = document.get("seed_heads")
    roots_value = document.get("seed_roots")
    if not isinstance(heads_value, list) or not isinstance(roots_value, list):
        raise GitWorkspaceError("isolated generation manifest has invalid seed fields")
    heads = []
    for item in heads_value:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("oid"), str)
        ):
            raise GitWorkspaceError("isolated generation manifest has invalid seed heads")
        heads.append(SeedHead(item["name"], item["oid"]))
    if any(not isinstance(item, str) for item in roots_value):
        raise GitWorkspaceError("isolated generation manifest has invalid seed roots")
    return GenerationManifest(
        sandbox_name=document["sandbox_name"],
        identity=document["identity"],
        generation=document["generation"],
        session_id=document["session_id"],
        source_root=document["source_root"],
        guest_root=document["guest_root"],
        relative_cwd=document["relative_cwd"],
        object_format=document["object_format"],
        seed_heads=tuple(heads),
        seed_roots=tuple(roots_value),
        created_at=document["created_at"],
        landing_namespace=document["landing_namespace"],
        landing_path=document["landing_path"],
        git_seed_mode=seed_mode,
    )


def _validate_manifest_seeds(manifest: GenerationManifest) -> None:
    oid_length = 40 if manifest.object_format == "sha1" else 64
    if manifest.object_format not in {"sha1", "sha256"}:
        raise GitWorkspaceError("isolated generation manifest has invalid object format")
    if tuple(sorted(manifest.seed_heads, key=lambda head: head.name)) != manifest.seed_heads:
        raise GitWorkspaceError("isolated generation seed heads are not canonical")
    if len({head.name for head in manifest.seed_heads}) != len(manifest.seed_heads):
        raise GitWorkspaceError("isolated generation seed heads contain duplicates")
    for head in manifest.seed_heads:
        if not head.name.startswith("refs/heads/") or not _valid_oid(
            head.oid, oid_length
        ):
            raise GitWorkspaceError("isolated generation manifest has invalid seed refs")
    head_oids = list(dict.fromkeys(head.oid for head in manifest.seed_heads))
    if any(not _valid_oid(oid, oid_length) for oid in manifest.seed_roots):
        raise GitWorkspaceError("isolated generation manifest has invalid seed roots")
    if tuple(dict.fromkeys(manifest.seed_roots)) != manifest.seed_roots:
        raise GitWorkspaceError("isolated generation seed roots contain duplicates")
    if manifest.seed_roots[: len(head_oids)] != tuple(head_oids) or len(
        manifest.seed_roots
    ) > len(head_oids) + 1:
        raise GitWorkspaceError("isolated generation roots do not derive from seed heads")


def _validate_seed_snapshot(
    seed_git: str,
    manifest: GenerationManifest,
    dependencies: GitDependencies | None,
) -> None:
    deps = dependencies or GitDependencies()
    if _nonempty(os.path.join(seed_git, "objects", "info", "alternates")) or _nonempty(
        os.path.join(seed_git, "objects", "info", "http-alternates")
    ):
        raise GitWorkspaceError("isolated seed snapshot uses object alternates")
    actual_format = _git_text(
        deps, seed_git, ("rev-parse", "--show-object-format=storage")
    )
    if actual_format != manifest.object_format:
        raise GitWorkspaceError("isolated seed snapshot object format changed")
    oid_length = 40 if actual_format == "sha1" else 64
    actual_heads = _read_seed_heads(deps, seed_git, oid_length)
    if actual_heads != manifest.seed_heads:
        raise GitWorkspaceError("isolated seed snapshot branches do not match manifest")
    internal = _git(
        deps,
        seed_git,
        ("rev-parse", "--verify", "--quiet", "refs/libresbx/seed-head"),
        check=False,
    )
    internal_oid = internal.stdout.strip() if internal.returncode == 0 else None
    head_roots = [head.oid for head in manifest.seed_heads]
    expected_internal = next(
        (oid for oid in manifest.seed_roots if oid not in head_roots), None
    )
    # When HEAD equals a branch tip no extra ref is required, but create_generation
    # currently writes it; accept that exact seed root as well.
    if internal_oid is not None and internal_oid not in manifest.seed_roots:
        raise GitWorkspaceError("isolated seed snapshot HEAD root does not match manifest")
    if expected_internal is not None and internal_oid != expected_internal:
        raise GitWorkspaceError("isolated seed snapshot is missing detached HEAD root")
    _git(
        deps,
        seed_git,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
    )


def _valid_token(value: str) -> bool:
    return len(value) == 32 and all(character in "0123456789abcdef" for character in value)


def _require_real_directory(path: str, label: str) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise GitWorkspaceError(f"{label} is missing") from error
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise GitWorkspaceError(f"{label} must be a real directory")


def _plan_live_masks(
    root: str, masks: Sequence[LiveMask]
) -> tuple[tuple[LiveMask, ...], tuple[LiveMask, ...], str | None]:
    active = []
    skipped = []
    error = None
    for mask in masks:
        current = root
        absent = False
        unsafe = False
        parts = Path(mask.relative_path).parts
        for index, component in enumerate(parts):
            current = os.path.join(current, component)
            try:
                info = os.lstat(current)
            except (FileNotFoundError, NotADirectoryError):
                absent = True
                break
            if stat.S_ISLNK(info.st_mode):
                error = error or f"live control-plane mask crosses a symlink: {current}"
                unsafe = True
                break
            if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
                absent = True
                break
        if absent:
            skipped.append(mask)
            continue
        if unsafe:
            continue
        expected = stat.S_ISREG if mask.kind is MaskKind.FILE else stat.S_ISDIR
        if not expected(info.st_mode):
            error = error or f"live control-plane mask has the wrong host type: {current}"
            continue
        active.append(mask)
    return tuple(active), tuple(skipped), error


def _has_git_marker(cwd: str) -> bool:
    current = os.path.realpath(cwd)
    while True:
        try:
            marker = os.path.join(current, ".git")
            info = os.lstat(marker)
        except FileNotFoundError:
            pass
        else:
            # A direct marker is always relevant.  For ancestors, ignore stray
            # empty directories which Git itself does not recognize as a
            # repository (test/build roots sometimes contain one).
            if current == os.path.realpath(cwd) or not stat.S_ISDIR(info.st_mode):
                return True
            if os.path.exists(os.path.join(marker, "HEAD")) or os.path.exists(
                os.path.join(marker, "config")
            ):
                return True
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def _nonempty(path: str) -> bool:
    try:
        return os.path.getsize(path) > 0
    except FileNotFoundError:
        return False


def _valid_oid(value: str, length: int) -> bool:
    return len(value) == length and all(character in "0123456789abcdef" for character in value)


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _paths_overlap(left: str, right: str) -> bool:
    return _within(left, right) or _within(right, left)


def _fsync_directory(path: str) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _harden_tree(root: str, *, shared_objects: bool = False) -> None:
    object_root = os.path.join(root, "objects")
    for current, directories, files in os.walk(root, followlinks=False):
        os.chmod(current, 0o700, follow_symlinks=False)
        for name in directories:
            path = os.path.join(current, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise GitWorkspaceError("isolated Git state contains an unsafe directory")
            if info.st_uid != os.getuid():
                raise GitWorkspaceError("isolated Git state has an unexpected owner")
            os.chmod(path, 0o700, follow_symlinks=False)
        for name in files:
            path = os.path.join(current, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise GitWorkspaceError("isolated Git state contains an unsafe file")
            if info.st_uid != os.getuid():
                raise GitWorkspaceError("isolated Git state has an unexpected owner")
            if shared_objects and _within(path, object_root):
                if stat.S_IMODE(info.st_mode) & 0o022:
                    raise GitWorkspaceError(
                        "fast seed contains a group/other-writable shared object"
                    )
            else:
                os.chmod(path, 0o600, follow_symlinks=False)


def stable_workspace_key(policy: WorkspacePolicy) -> str:
    encoded = json.dumps(
        isolated_identity_fragment(policy), sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


if __name__ == "__main__":  # pragma: no cover - exercised through remote-ext
    raise SystemExit(_proxy_main(sys.argv[1:]))
