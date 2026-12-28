"""Git-aware KVM workspace policy and isolated-workspace host state.

This module owns the trust decision made before the Microsandbox adapter sees a
workspace and the complete host-mediated Git return boundary.  The adapter only
supplies validated runtime identity and lifecycle moments.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import posixpath
import re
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

if os.name == "nt":
    # Git launches the proxy as a file. Its package need not be installed
    # when running directly from a checkout.
    if __package__:
        from . import windows_host
    else:
        import windows_host
    fcntl = windows_host
else:
    import fcntl
    import resource


def _host_git() -> str:
    if os.name != "nt":
        return "git"
    git = windows_host.find_git()
    if not git:
        raise GitWorkspaceError("Git for Windows was not found. Install it or add its cmd directory to PATH.")
    return git


def _lock_identity(info):
    if os.name == "nt":
        return info.st_dev, 0, info.st_ino
    return os.major(info.st_dev), os.minor(info.st_dev), info.st_ino


def _wrong_owner(info):
    return os.name != "nt" and info.st_uid != os.getuid()


def _public_mode(info):
    return os.name != "nt" and bool(stat.S_IMODE(info.st_mode) & 0o077)


SCHEMA_VERSION = 2
SYNC_STATE_SCHEMA_VERSION = 2
SESSION_CONTEXT_SCHEMA_VERSION = 1
LIVE_GUEST_PARENT = "/sandboxed"
ISOLATED_GUEST_PARENT = "/sandboxed-git"
GENERATION_LABEL = "sbx.generation"
IDENTITY_LABEL = "sbx.identity"
MANAGED_LABEL = "sbx.managed"
WORKSPACE_MODE_LABEL = "sbx.workspace-mode"
CWD_LABEL = "sbx.cwd"
HOST_CWD_LABEL = "sbx.host-cwd"
_SAFE_REMOTE_COMMAND = re.compile(r"\A/[A-Za-z0-9_+./-]+\Z")
_SAFE_SANDBOX_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,254}\Z")
_SAFE_SESSION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_SAFE_SESSION_START_TOKEN = re.compile(r"\A[0-9a-f]{32}\Z")
_PROC_LOCK_RECORD = re.compile(
    rb"\A([1-9][0-9]*):[ \t]+(?:(->)[ \t]+)?"
    rb"([A-Z]+)[ \t]+([A-Z]+)[ \t]+([A-Z]+)[ \t]+(-?[0-9]+)[ \t]+"
    rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([0-9]+)[ \t]+"
    rb"([0-9]+)[ \t]+(EOF|[0-9]+)\Z"
)
_PROC_LOCKS_BYTES = 4 * 1024 * 1024
_INVENTORY_GUEST_OUTPUT_BYTES = 1024 * 1024
_INVENTORY_GUEST_STDERR_BYTES = 64 * 1024
_INVENTORY_GUEST_TIMEOUT_SECONDS = 5
_SESSION_CONTEXT_RECORDS = 256
_SESSION_CONTEXT_RECORD_BYTES = 16 * 1024
_SESSION_CONTEXT_CATALOG_BYTES = 1024 * 1024


class GitWorkspaceError(ValueError):
    """A path is Git-shaped but cannot safely use isolated Git mode."""


class MissingGenerationState(GitWorkspaceError):
    """A previously validated isolated generation is no longer present."""


class _GitResourceLimitError(GitWorkspaceError):
    """An internal, fixed-category host or proxy resource limit."""


class GitSyncFailure(GitWorkspaceError):
    """A synchronization failure safe to classify in terminal output."""

    _MESSAGES = {
        "transport": "Git synchronization failed (transport).",
        "resource-limit": "Git synchronization failed (resource limit).",
        "object-check": "Git synchronization failed (object check).",
        "ref-transaction": "Git synchronization failed (ref transaction).",
        "host-operation": "Git synchronization failed (host operation).",
    }

    def __init__(
        self,
        category: str,
        *,
        refs_may_have_changed: bool = False,
        guest_cleanup_failed: bool = False,
        host_cleanup_failed: bool = False,
    ) -> None:
        try:
            message = self._MESSAGES[category]
        except KeyError as error:
            raise ValueError("unknown Git synchronization failure category") from error
        super().__init__(message)
        self.category = category
        self.refs_may_have_changed = refs_may_have_changed
        self.guest_cleanup_failed = guest_cleanup_failed
        self.host_cleanup_failed = host_cleanup_failed


@dataclass(frozen=True)
class SessionHostContext:
    """Small trusted host-side context needed after a client disconnects."""

    sync_required: bool
    autostop: bool
    reconciled: bool = False
    autostop_completed: bool = False

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, bool)
            for value in (
                self.sync_required,
                self.autostop,
                self.reconciled,
                self.autostop_completed,
            )
        ):
            raise GitWorkspaceError("session host context flags must be boolean")
        if self.autostop_completed and not self.reconciled:
            raise GitWorkspaceError(
                "session autostop cannot complete before reconciliation"
            )


class WorkspaceMode(Enum):
    ISOLATED_GIT = "isolated-git"
    LIVE_GIT = "live-git"
    LIVE_NON_GIT = "live-non-git"


class GitSeedMode(Enum):
    FAST = "fast"
    HARDENED = "hardened"


class DirtyState(Enum):
    """Conservative point-in-time inventory evidence."""

    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "n/a"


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
        return (
            "Warning: Git isolation is disabled; "
            "the sandbox can modify this repository."
            if self.mode is WorkspaceMode.LIVE_GIT
            else "Warning: This is a live-mounted host directory; "
            "the sandbox can modify it."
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
    def mask_directory(self) -> str:
        return os.path.join(self.root, "masks", "empty-directory")

    @property
    def source_locks(self) -> str:
        return os.path.join(self.root, "locks", "sources")

    @property
    def sandbox_locks(self) -> str:
        return os.path.join(self.root, "locks", "sandboxes")

    @property
    def session_contexts(self) -> str:
        return os.path.join(self.root, "sessions")


@dataclass
class SandboxLock:
    """One independently opened advisory lock in private host state."""

    descriptor: int
    path: str
    _released: bool = False

    def release(self) -> None:
        if self._released:
            return
        try:
            fcntl.flock(self.descriptor, fcntl.LOCK_UN)
        finally:
            os.close(self.descriptor)
            self._released = True


def _require_sandbox_lock(
    layout: StateLayout, sandbox_name: str, role: str, *, exclusive: bool
) -> SandboxLock:
    lock = _acquire_sandbox_lock(
        layout, sandbox_name, role, exclusive=exclusive, blocking=True
    )
    if lock is None:
        raise GitWorkspaceError(f"could not acquire sandbox {role} lock")
    return lock


def acquire_workload_lease(layout: StateLayout, sandbox_name: str) -> SandboxLock:
    """Enter one workload after removal admission, then retain a shared lease."""

    admission = _require_sandbox_lock(layout, sandbox_name, "admission", exclusive=False)
    try:
        return _require_sandbox_lock(layout, sandbox_name, "workload", exclusive=False)
    finally:
        admission.release()


def acquire_removal_admission(
    layout: StateLayout, sandbox_name: str
) -> SandboxLock:
    """Close one sandbox to new LibreSBX workload admission."""

    return _require_sandbox_lock(layout, sandbox_name, "admission", exclusive=True)


def try_acquire_workload_exclusive(
    layout: StateLayout, sandbox_name: str
) -> SandboxLock | None:
    """Probe whether every workload lease for one sandbox has ended."""

    return _acquire_sandbox_lock(
        layout,
        sandbox_name,
        "workload",
        exclusive=True,
        blocking=False,
    )


def acquire_workload_exclusive(
    layout: StateLayout, sandbox_name: str
) -> SandboxLock:
    """Wait for every workload lease for one sandbox to end."""

    return _require_sandbox_lock(layout, sandbox_name, "workload", exclusive=True)


def removal_is_pending(layout: StateLayout, sandbox_name: str) -> bool:
    """Diagnose an admission gate held by a pending remover without waiting."""

    lock = _acquire_sandbox_lock(
        layout,
        sandbox_name,
        "admission",
        exclusive=False,
        blocking=False,
    )
    if lock is None:
        return True
    lock.release()
    return False


def store_session_host_context(
    layout: StateLayout,
    sandbox_name: str,
    session_id: str,
    context: SessionHostContext,
) -> None:
    """Persist only trusted lifecycle intent needed after client detachment."""

    path = _session_context_path(
        layout, sandbox_name, session_id, create_parent=True
    )
    _atomic_json(
        path,
        {
            "version": SESSION_CONTEXT_SCHEMA_VERSION,
            "sandbox": sandbox_name,
            "session_id": session_id,
            "sync_required": context.sync_required,
            "autostop": context.autostop,
            "reconciled": context.reconciled,
            "autostop_completed": context.autostop_completed,
        },
    )


def store_session_start_intent(
    layout: StateLayout,
    sandbox_name: str,
    token: str,
) -> None:
    """Persist a bounded host intent before guest session creation begins."""

    path = _session_start_intent_path(
        layout, sandbox_name, token, create_parent=True
    )
    _atomic_json(
        path,
        {
            "version": SESSION_CONTEXT_SCHEMA_VERSION,
            "kind": "session-start",
            "sandbox": sandbox_name,
            "token": token,
        },
    )


def load_session_host_context(
    layout: StateLayout,
    sandbox_name: str,
    session_id: str,
) -> SessionHostContext | None:
    """Load one bounded host-authored context, or report ordinary absence."""

    path = _session_context_path(
        layout, sandbox_name, session_id, create_parent=False
    )
    try:
        with open(path, "rb") as stream:
            payload = stream.read(16 * 1024 + 1)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if len(payload) > 16 * 1024:
        raise GitWorkspaceError("session host context exceeds the supported bound")
    try:
        document = json.loads(payload)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise GitWorkspaceError("session host context is malformed") from error
    if (
        not isinstance(document, dict)
        or document.get("version") != SESSION_CONTEXT_SCHEMA_VERSION
        or document.get("sandbox") != sandbox_name
        or document.get("session_id") != session_id
    ):
        raise GitWorkspaceError("session host context has an invalid identity")
    flags = (
        document.get("sync_required"),
        document.get("autostop"),
        document.get("reconciled"),
        document.get("autostop_completed"),
    )
    if any(not isinstance(value, bool) for value in flags):
        raise GitWorkspaceError("session host context has invalid lifecycle flags")
    try:
        return SessionHostContext(*flags)
    except ValueError as error:
        raise GitWorkspaceError("session host context is inconsistent") from error


def list_session_host_contexts(
    layout: StateLayout, sandbox_name: str
) -> tuple[tuple[str, SessionHostContext], ...]:
    """Enumerate bounded trusted contexts independently of provider records."""

    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    directory = os.path.join(layout.session_contexts, sandbox_name)
    try:
        entries = os.scandir(directory)
    except (FileNotFoundError, NotADirectoryError):
        return ()
    contexts: list[tuple[str, SessionHostContext]] = []
    catalog_bytes = 0
    with entries:
        for count, entry in enumerate(entries, start=1):
            if count > _SESSION_CONTEXT_RECORDS:
                raise GitWorkspaceError(
                    "session host context catalog exceeds 256 records"
                )
            if (
                not entry.name.endswith(".json")
                or not entry.is_file(follow_symlinks=False)
            ):
                raise GitWorkspaceError(
                    "session host context directory is malformed"
                )
            try:
                with open(entry.path, "rb") as stream:
                    payload = stream.read(_SESSION_CONTEXT_RECORD_BYTES + 1)
            except OSError as error:
                raise GitWorkspaceError(
                    "session host context could not be read"
                ) from error
            if len(payload) > _SESSION_CONTEXT_RECORD_BYTES:
                raise GitWorkspaceError(
                    "session host context exceeds the supported bound"
                )
            catalog_bytes += len(payload)
            if catalog_bytes > _SESSION_CONTEXT_CATALOG_BYTES:
                raise GitWorkspaceError(
                    "session host context catalog exceeds the supported byte bound"
                )
            try:
                document = json.loads(payload)
            except (UnicodeError, json.JSONDecodeError) as error:
                raise GitWorkspaceError(
                    "session host context is malformed"
                ) from error
            if entry.name.startswith(".pending-"):
                _validate_session_start_intent(
                    layout, sandbox_name, entry.name, document
                )
                continue
            session_id = (
                document.get("session_id")
                if isinstance(document, dict)
                else None
            )
            if not isinstance(session_id, str):
                raise GitWorkspaceError(
                    "session host context has an invalid identity"
                )
            expected = _session_context_path(
                layout, sandbox_name, session_id, create_parent=False
            )
            if os.path.basename(expected) != entry.name:
                raise GitWorkspaceError(
                    "session host context has an invalid identity"
                )
            context = load_session_host_context(
                layout, sandbox_name, session_id
            )
            if context is None:
                raise GitWorkspaceError("session host context disappeared")
            contexts.append((session_id, context))
    return tuple(contexts)


def session_context_catalog_is_nonempty(
    layout: StateLayout, sandbox_name: str
) -> bool:
    """Detect a pending intent or context added after an empty catalog read."""

    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    directory = os.path.join(layout.session_contexts, sandbox_name)
    try:
        entries = os.scandir(directory)
    except (FileNotFoundError, NotADirectoryError):
        return False
    with entries:
        for entry in entries:
            return True
    return False


def discard_session_start_intent(
    layout: StateLayout, sandbox_name: str, token: str
) -> None:
    """Discard exactly one completed or proven-aborted session start intent."""

    path = _session_start_intent_path(
        layout, sandbox_name, token, create_parent=False
    )
    try:
        os.unlink(path)
    except (FileNotFoundError, NotADirectoryError):
        return
    try:
        os.rmdir(os.path.dirname(path))
    except OSError as error:
        if error.errno not in {errno.ENOTEMPTY, errno.ENOENT}:
            raise


def update_session_host_context(
    layout: StateLayout,
    sandbox_name: str,
    session_id: str,
    *,
    reconciled: bool | None = None,
    autostop_completed: bool | None = None,
) -> None:
    context = load_session_host_context(layout, sandbox_name, session_id)
    if context is None:
        raise GitWorkspaceError("session host context is missing")
    store_session_host_context(
        layout,
        sandbox_name,
        session_id,
        SessionHostContext(
            sync_required=context.sync_required,
            autostop=context.autostop,
            reconciled=(
                context.reconciled if reconciled is None else reconciled
            ),
            autostop_completed=(
                context.autostop_completed
                if autostop_completed is None
                else autostop_completed
            ),
        ),
    )


def discard_session_host_context(
    layout: StateLayout, sandbox_name: str, session_id: str
) -> None:
    """Discard one durably completed session context."""

    path = _session_context_path(
        layout, sandbox_name, session_id, create_parent=False
    )
    try:
        os.unlink(path)
    except (FileNotFoundError, NotADirectoryError):
        return
    directory = os.path.dirname(path)
    try:
        os.rmdir(directory)
    except OSError as error:
        if error.errno not in {errno.ENOTEMPTY, errno.ENOENT}:
            raise


def discard_session_host_contexts(
    layout: StateLayout, sandbox_name: str
) -> None:
    """Discard only one removed sandbox's bounded local session metadata."""

    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    directory = os.path.join(layout.session_contexts, sandbox_name)
    try:
        iterator = os.scandir(directory)
    except (FileNotFoundError, NotADirectoryError):
        return
    entries: list[str] = []
    with iterator:
        for count, entry in enumerate(iterator, start=1):
            if count > _SESSION_CONTEXT_RECORDS:
                raise GitWorkspaceError(
                    "session host context catalog exceeds 256 records"
                )
            if (
                not entry.name.endswith(".json")
                or not entry.is_file(follow_symlinks=False)
            ):
                raise GitWorkspaceError(
                    "session host context directory is malformed"
                )
            entries.append(entry.path)
    for path in entries:
        os.unlink(path)
    os.rmdir(directory)


def _session_context_path(
    layout: StateLayout,
    sandbox_name: str,
    session_id: str,
    *,
    create_parent: bool,
) -> str:
    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    if (
        not isinstance(session_id, str)
        or len(session_id.encode("utf-8")) > 4 * 1024
        or not _SAFE_SESSION_ID.fullmatch(session_id)
    ):
        raise GitWorkspaceError("session host context has an invalid session ID")
    directory = os.path.join(layout.session_contexts, sandbox_name)
    if create_parent:
        initialize_state_layout(layout)
        _ensure_private_directory(layout.session_contexts)
        _ensure_private_directory(directory)
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return os.path.join(directory, f"{digest}.json")


def _session_start_intent_path(
    layout: StateLayout,
    sandbox_name: str,
    token: str,
    *,
    create_parent: bool,
) -> str:
    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    if not isinstance(token, str) or not _SAFE_SESSION_START_TOKEN.fullmatch(token):
        raise GitWorkspaceError("session start intent has an invalid token")
    directory = os.path.join(layout.session_contexts, sandbox_name)
    if create_parent:
        initialize_state_layout(layout)
        _ensure_private_directory(layout.session_contexts)
        _ensure_private_directory(directory)
    return os.path.join(directory, f".pending-{token}.json")


def _validate_session_start_intent(
    layout: StateLayout,
    sandbox_name: str,
    basename: str,
    document: object,
) -> None:
    if not isinstance(document, dict):
        raise GitWorkspaceError("session start intent is malformed")
    token = document.get("token")
    if not isinstance(token, str):
        raise GitWorkspaceError("session start intent has an invalid identity")
    expected = _session_start_intent_path(
        layout, sandbox_name, token, create_parent=False
    )
    if (
        os.path.basename(expected) != basename
        or document
        != {
            "version": SESSION_CONTEXT_SCHEMA_VERSION,
            "kind": "session-start",
            "sandbox": sandbox_name,
            "token": token,
        }
    ):
        raise GitWorkspaceError("session start intent has an invalid identity")


def count_active_workloads(
    layout: StateLayout,
    sandbox_name: str,
    *,
    proc_locks_path: str = "/proc/locks",
    proc_locks_bytes: int = _PROC_LOCKS_BYTES,
) -> int | None:
    """Count independently observable shared workload leases.

    ``None`` means the point-in-time kernel inventory could not be read
    completely or could not be interpreted unambiguously for this exact lock
    file. The final zero-only exclusive probe is nonblocking and never creates
    state or disrupts a holder.
    """

    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        return None
    if not isinstance(proc_locks_bytes, int) or proc_locks_bytes <= 0:
        raise ValueError("proc locks byte limit must be positive")
    path = os.path.join(layout.sandbox_locks, sandbox_name, "workload.lock")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except (FileNotFoundError, NotADirectoryError):
        return 0
    except OSError:
        return None
    try:
        try:
            info = os.fstat(descriptor)
        except OSError:
            return None
        if (
            not stat.S_ISREG(info.st_mode)
            or _wrong_owner(info)
            or info.st_nlink != 1
        ):
            return None
        identity = _lock_identity(info)
    finally:
        os.close(descriptor)

    if sys.platform in {"darwin", "win32"} and proc_locks_path == "/proc/locks":
        # These hosts expose no kernel inventory for shared flock holders. Report
        # zero only when an exclusive probe proves there are no workloads.
        return 0 if _workload_lock_is_exclusively_available(path, identity) else None

    try:
        with open(proc_locks_path, "rb", buffering=0) as stream:
            document = _read_bounded_stream(stream, proc_locks_bytes)
    except (OSError, ValueError):
        return None
    if document is None or (document and not document.endswith(b"\n")):
        return None

    count = 0
    for line in document.splitlines():
        matched = _PROC_LOCK_RECORD.fullmatch(line)
        if matched is None:
            if _proc_lock_line_mentions_identity(line, identity):
                return None
            continue
        try:
            record_identity = (
                int(matched.group(7), 16),
                int(matched.group(8), 16),
                int(matched.group(9), 10),
            )
        except ValueError:
            if _proc_lock_line_mentions_identity(line, identity):
                return None
            continue
        if record_identity != identity:
            continue
        if _proc_lock_line_mentions_identity(line, identity, occurrences=1) is False:
            return None
        waiter, kind, advisory, mode = (
            matched.group(2),
            matched.group(3),
            matched.group(4),
            matched.group(5),
        )
        if (
            waiter is None
            and kind == b"FLOCK"
            and advisory == b"ADVISORY"
            and mode == b"READ"
        ):
            count += 1
    if count == 0:
        available = _workload_lock_is_exclusively_available(path, identity)
        if available is not True:
            return None
    return count


def _read_bounded_stream(stream: BinaryIO, limit: int) -> bytes | None:
    """Read through true EOF while retaining at most ``limit`` bytes."""

    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = stream.read(min(64 * 1024, limit + 1 - size))
        if not isinstance(chunk, bytes):
            return None
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            return None


def _workload_lock_is_exclusively_available(
    path: str,
    identity: tuple[int, int, int],
) -> bool | None:
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None
    try:
        try:
            info = os.fstat(descriptor)
        except OSError:
            return None
        if (
            not stat.S_ISREG(info.st_mode)
            or _wrong_owner(info)
            or info.st_nlink != 1
            or _lock_identity(info) != identity
        ):
            return None
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        except OSError:
            return None
        return True
    finally:
        os.close(descriptor)


def _proc_lock_line_mentions_identity(
    line: bytes,
    identity: tuple[int, int, int],
    *,
    occurrences: int | None = None,
) -> bool:
    matches = 0
    for token in line.split():
        pieces = token.split(b":")
        if len(pieces) != 3:
            continue
        try:
            candidate = (
                int(pieces[0], 16),
                int(pieces[1], 16),
                int(pieces[2], 10),
            )
        except ValueError:
            continue
        if candidate == identity:
            matches += 1
    return matches > 0 if occurrences is None else matches == occurrences


def _acquire_sandbox_lock(
    layout: StateLayout,
    sandbox_name: str,
    role: str,
    *,
    exclusive: bool,
    blocking: bool,
) -> SandboxLock | None:
    if not _SAFE_SANDBOX_NAME.fullmatch(sandbox_name):
        raise GitWorkspaceError("Microsandbox name is unsafe for host state")
    if role not in {"admission", "workload", "sync"}:
        raise ValueError("unknown sandbox lock role")
    initialize_state_layout(layout)
    lock_parent = os.path.dirname(layout.sandbox_locks)
    _ensure_private_directory(lock_parent)
    _ensure_private_directory(layout.sandbox_locks)
    sandbox_directory = os.path.join(layout.sandbox_locks, sandbox_name)
    _ensure_private_directory(sandbox_directory)
    _validate_state_directory_chain(layout, sandbox_directory)
    path = os.path.join(sandbox_directory, f"{role}.lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or _wrong_owner(info)
            or info.st_nlink != 1
        ):
            raise GitWorkspaceError(f"sandbox {role} lock is unsafe")
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if not blocking:
            operation |= fcntl.LOCK_NB
        try:
            fcntl.flock(descriptor, operation)
        except BlockingIOError:
            os.close(descriptor)
            return None
        return SandboxLock(descriptor, path)
    except BaseException:
        os.close(descriptor)
        raise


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
    source_root: str
    guest_root: str
    relative_cwd: str
    object_format: str
    seed_heads: tuple[SeedHead, ...]
    seed_roots: tuple[str, ...]
    created_at: str
    remote_tracking_prefix: RemoteTrackingPrefix
    git_seed_mode: GitSeedMode
    schema_version: int = SCHEMA_VERSION

    def to_document(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "sandbox_name": self.sandbox_name,
            "identity": self.identity,
            "generation": self.generation,
            "source_root": self.source_root,
            "guest_root": self.guest_root,
            "relative_cwd": self.relative_cwd,
            "object_format": self.object_format,
            "seed_heads": [
                {"name": head.name, "oid": head.oid} for head in self.seed_heads
            ],
            "seed_roots": list(self.seed_roots),
            "created_at": self.created_at,
            "remote_tracking_prefix": self.remote_tracking_prefix.value,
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
        return ((GENERATION_LABEL, self.manifest.generation),)

    @property
    def sync_state_path(self) -> str:
        return os.path.join(self.directory, "sync-state.json")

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


def load_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    dependencies: GitDependencies | None = None,
    validate_seed: bool = True,
) -> GenerationState:
    """Load the sole active generation and validate its immutable binding."""

    state = _load_generation_at(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        generation=None,
        dependencies=dependencies,
        validate_seed=validate_seed,
    )
    _validate_generation_launch(
        state,
        sandbox_name=sandbox_name,
        identity=identity,
        policy=policy,
    )
    return state


def _validate_generation_launch(
    state: GenerationState,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
) -> None:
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
    isolated_markers = generation is not None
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
        or not os.path.isabs(str(labels[HOST_CWD_LABEL]))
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
    ):
        raise GitWorkspaceError("isolated Microsandbox labels are incomplete or invalid")
    state = _load_generation_at(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        generation=generation,
        dependencies=dependencies,
        validate_seed=False,
    )
    manifest = state.manifest
    if (
        manifest.sandbox_name != sandbox_name
        or manifest.identity != identity
        or manifest.generation != generation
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
    identity: str | None,
    generation: str | None,
    dependencies: GitDependencies | None,
    validate_seed: bool,
) -> GenerationState:
    directory = _sandbox_state_directory(layout, sandbox_name)
    if identity is not None:
        legacy = os.path.join(layout.sandboxes, identity)
        if legacy != directory and os.path.lexists(legacy):
            raise GitWorkspaceError("legacy isolated generation layout is unsupported")
    if not os.path.lexists(directory):
        raise MissingGenerationState("isolated sandbox has no host state")
    _validate_state_directory_chain(layout, directory)
    manifest_path = os.path.join(directory, "manifest.json")
    info = os.lstat(manifest_path)
    if not stat.S_ISREG(info.st_mode) or _wrong_owner(info):
        raise GitWorkspaceError("isolated generation manifest has unsafe ownership or type")
    if _public_mode(info):
        raise GitWorkspaceError("isolated generation manifest has unsafe mode")
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, json.JSONDecodeError) as error:
        raise GitWorkspaceError("isolated generation manifest is unreadable") from error
    manifest = _manifest_from_document(document)
    if not _valid_token(manifest.generation):
        raise GitWorkspaceError("isolated generation manifest has invalid tokens")
    if identity is None:
        if len(manifest.identity) != 64 or any(
            character not in "0123456789abcdef" for character in manifest.identity
        ):
            raise GitWorkspaceError("isolated generation manifest has invalid identity")
        identity = manifest.identity
        legacy = os.path.join(layout.sandboxes, identity)
        if legacy != directory and os.path.lexists(legacy):
            raise GitWorkspaceError("legacy isolated generation layout is unsupported")
    if (
        manifest.sandbox_name != sandbox_name
        or manifest.identity != identity
        or (generation is not None and manifest.generation != generation)
    ):
        raise GitWorkspaceError("isolated generation manifest does not match its path")
    RemoteTrackingPrefix(manifest.remote_tracking_prefix.value)
    _validate_manifest_seeds(manifest)
    seed_git = os.path.join(directory, "seed.git")
    if validate_seed:
        _validate_private_directory(seed_git)
        _validate_seed_snapshot(seed_git, manifest, dependencies)
    return GenerationState(directory, manifest_path, seed_git, manifest)


def _remove_generation_directory(directory: str) -> None:
    if os.name != "nt":
        shutil.rmtree(directory)
        return

    def remove_readonly(function, path, error):
        info = os.lstat(path)
        if (function is not os.unlink or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or info.st_mode & stat.S_IWRITE):
            raise error[1]
        os.chmod(path, stat.S_IWRITE)
        function(path)

    shutil.rmtree(directory, onerror=remove_readonly)


def discard_generation(state: GenerationState, layout: StateLayout) -> None:
    """Remove only a validated, unpublished active generation."""

    sandbox_directory = _sandbox_state_directory(
        layout, state.manifest.sandbox_name
    )
    _validate_state_directory_chain(layout, state.directory)
    if state.directory != sandbox_directory:
        raise GitWorkspaceError("refusing cleanup outside the isolated sandbox directory")
    _remove_generation_directory(state.directory)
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
    state = _load_generation_at(
        layout,
        sandbox_name=sandbox_name,
        identity=None,
        generation=None,
        dependencies=dependencies,
        validate_seed=True,
    )
    _validate_generation_launch(
        state,
        sandbox_name=sandbox_name,
        identity=state.manifest.identity,
        policy=policy,
    )
    if any(
        labels.get(IDENTITY_LABEL) == state.manifest.identity
        or labels.get(GENERATION_LABEL) == state.manifest.generation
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

    ref_name_bytes: int = 1024
    protocol_bytes: int = 64 * 1024 * 1024
    stderr_bytes: int = 256 * 1024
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


def _proxy_executable(executable: str) -> str:
    if os.name == "nt":
        return executable.replace("\\", "/")
    return executable


def _safe_python_command(executable: str) -> bool:
    if os.name == "nt":
        # Git for Windows launches the executable directly. remote-ext
        # escapes spaces in argv[0] just as it does in the other arguments.
        return bool(re.fullmatch(r"[a-zA-Z]:/[\w +./~-]+", _proxy_executable(executable)))
    return bool(_SAFE_REMOTE_COMMAND.fullmatch(executable))


@dataclass(frozen=True)
class GuestGitTransport:
    """Manifest-derived endpoint for one guest upload-pack process."""

    msb_executable: str
    sandbox_name: str
    guest_root: str
    python_executable: str = sys.executable
    proxy_module: str = os.path.abspath(__file__)
    home: str = "/nonexistent"
    msb_home: str | None = None

    def validate(self) -> None:
        if not isinstance(self.python_executable, str) or not os.path.isabs(
            self.python_executable
        ) or not _safe_python_command(self.python_executable):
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
        for label, value in (("HOME", self.home), ("MSB_HOME", self.msb_home)):
            if value is not None and (
                not isinstance(value, str)
                or not value
                or any(character in value for character in ("\0", "\r", "\n"))
            ):
                raise GitWorkspaceError(f"{label} is unsafe for Git transport")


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
    fetched_digest: str
    owned_digest: str | None = None
    host_heads_digest: str | None = None

    @property
    def changed(self) -> bool:
        return bool(self.updated or self.removed)

    def __post_init__(self) -> None:
        if not _valid_digest(self.fetched_digest):
            raise GitWorkspaceError("direct synchronization digest is invalid")
        if self.owned_digest is not None and not _valid_digest(self.owned_digest):
            raise GitWorkspaceError("direct synchronization digest is invalid")
        if self.host_heads_digest is not None and not _valid_digest(
            self.host_heads_digest
        ):
            raise GitWorkspaceError("direct synchronization digest is invalid")


@dataclass(frozen=True)
class _SyncBaseline:
    guest_heads_digest: str
    host_heads_digest: str
    owned_namespace_digest: str

    def __post_init__(self) -> None:
        if not all(
            _valid_digest(value)
            for value in (
                self.guest_heads_digest,
                self.host_heads_digest,
                self.owned_namespace_digest,
            )
        ):
            raise GitWorkspaceError("direct synchronization digest is invalid")


@dataclass(frozen=True)
class SyncDependencies:
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    make_temporary: Callable[[str], tuple[int, str]] = lambda directory: tempfile.mkstemp(
        prefix="libresbx-host-heads-", suffix=".bundle", dir=directory
    )
    close: Callable[[int], None] = os.close
    unlink: Callable[[str], None] = os.unlink


@dataclass(frozen=True)
class GuestSyncOperations:
    """Fixed provider primitives used to refresh refs in an existing guest."""

    copy_bundle: Callable[[str, str], None]
    execute: Callable[[str, Sequence[str]], str | bytes]
    remove_temporary: Callable[[str], None]


@dataclass(frozen=True)
class InboundSyncRef:
    """One guest host-tracking ref transition with full object IDs."""

    name: str
    old_oid: str | None
    new_oid: str | None


@dataclass(frozen=True)
class InboundSyncResult:
    """One completed host-head import and its best-effort guest cleanup fact."""

    changed: bool = False
    guest_cleanup_failed: bool = False
    updated: tuple[InboundSyncRef, ...] = ()
    removed: tuple[InboundSyncRef, ...] = ()


@dataclass(frozen=True)
class GuestStatusDependencies:
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run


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
        _proxy_executable(transport.python_executable),
        transport.proxy_module,
        "proxy",
        "--msb",
        transport.msb_executable,
        "--sandbox",
        transport.sandbox_name,
        "--guest-root",
        transport.guest_root,
        "--home",
        transport.home,
        *(
            ("--msb-home", transport.msb_home)
            if transport.msb_home is not None
            else ()
        ),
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
    deps = dependencies or SyncDependencies()
    before = _read_direct_sync_refs(source_root, validated_prefix, active_limits)
    remote = remote_ext_url(transport, active_limits)
    refspec = f"+refs/heads/*:{validated_prefix.namespace}/*"
    _sync_git(
        deps,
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
        failure_category="transport",
        transport=transport,
    )
    try:
        fetched = _read_direct_sync_refs(
            source_root, validated_prefix, active_limits
        )
        fetched_digest = _canonical_ref_digest(fetched)
        host_heads_digest = _prune_host_contained_direct_sync_refs(
            deps,
            source_root,
            validated_prefix,
            fetched,
            active_limits,
        )
        fetched = _read_direct_sync_refs(
            source_root, validated_prefix, active_limits
        )
        _prune_merged_direct_sync_refs(
            deps,
            source_root,
            validated_prefix,
            fetched,
            active_limits,
        )
        after = _read_direct_sync_refs(
            source_root, validated_prefix, active_limits
        )
    except GitSyncFailure as error:
        raise GitSyncFailure(
            error.category,
            refs_may_have_changed=True,
        ) from error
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
    return DirectSyncResult(
        validated_prefix,
        updated,
        removed,
        fetched_digest,
        _canonical_ref_digest(after),
        host_heads_digest,
    )


def _canonical_ref_digest(refs: Mapping[bytes, str]) -> str:
    """Digest one exact byte-name/OID mapping without delimiter ambiguity."""

    digest = hashlib.sha256()
    digest.update(b"libresbx-fetched-refs-v1\0")
    for name, oid in sorted(refs.items()):
        if not isinstance(name, bytes) or not isinstance(oid, str):
            raise GitSyncFailure("ref-transaction")
        try:
            oid_bytes = oid.encode("ascii")
        except UnicodeEncodeError as error:
            raise GitSyncFailure("ref-transaction") from error
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(oid_bytes).to_bytes(8, "big"))
        digest.update(oid_bytes)
    return digest.hexdigest()


def _prune_host_contained_direct_sync_refs(
    deps: SyncDependencies,
    source_root: str,
    prefix: RemoteTrackingPrefix,
    refs: Mapping[bytes, str],
    limits: SyncLimits,
) -> str:
    """Remove guest refs whose commits are reachable from host branches."""

    completed = _sync_git(
        deps,
        source_root,
        (
            "for-each-ref",
            "--format=%(objectname)%00%(refname)",
            "refs/heads",
        ),
        limits,
        "inspect host branch tips",
        text=False,
    )
    host_heads: dict[bytes, str] = {}
    for line in completed.stdout.splitlines():
        try:
            oid_bytes, name = line.split(b"\0", 1)
            oid = oid_bytes.decode("ascii")
        except (ValueError, UnicodeDecodeError) as error:
            raise GitSyncFailure("ref-transaction") from error
        if (
            len(oid) not in {40, 64}
            or any(character not in "0123456789abcdef" for character in oid)
            or not name.startswith(b"refs/heads/")
            or not _valid_git_refname_bytes(name)
            or name in host_heads
        ):
            raise GitSyncFailure("ref-transaction")
        host_heads[name] = oid
    host_heads_digest = _canonical_ref_digest(host_heads)
    host_oids = set(host_heads.values())
    if not host_oids:
        return host_heads_digest
    completed = _sync_git(
        deps,
        source_root,
        (
            "for-each-ref",
            "--format=%(objectname)",
            *(f"--merged={oid}" for oid in sorted(host_oids)),
            prefix.namespace,
        ),
        limits,
        "inspect guest branches merged into host branches",
    )
    merged_oids = set(completed.stdout.splitlines())
    if any(
        len(oid) not in {40, 64}
        or any(character not in "0123456789abcdef" for character in oid)
        for oid in merged_oids
    ):
        raise GitSyncFailure("ref-transaction")
    contained = tuple(
        (name, oid)
        for name, oid in sorted(refs.items())
        if oid in merged_oids
    )
    _delete_direct_sync_refs(
        deps,
        source_root,
        contained,
        limits,
        operation="remove guest refs merged into host branches",
    )
    return host_heads_digest


def _prune_merged_direct_sync_refs(
    deps: SyncDependencies,
    source_root: str,
    prefix: RemoteTrackingPrefix,
    refs: Mapping[bytes, str],
    limits: SyncLimits,
) -> None:
    """Remove guest branches whose commit tips are already merged into main."""

    main_name = os.fsencode(f"{prefix.namespace}/main")
    main_oid = refs.get(main_name)
    if main_oid is None:
        return
    object_type = _sync_git(
        deps,
        source_root,
        ("cat-file", "-t", main_oid),
        limits,
        "inspect synchronized guest main",
        stdout_limit=32,
    ).stdout.strip()
    if object_type != "commit":
        return
    completed = _sync_git(
        deps,
        source_root,
        (
            "for-each-ref",
            "--format=%(objectname)",
            f"--merged={main_oid}",
            prefix.namespace,
        ),
        limits,
        "inspect guest branches merged into main",
    )
    merged_oids = set(completed.stdout.splitlines())
    if any(
        len(oid) not in {40, 64}
        or any(character not in "0123456789abcdef" for character in oid)
        for oid in merged_oids
    ):
        raise GitSyncFailure("ref-transaction")
    merged = tuple(
        (name, oid)
        for name, oid in sorted(refs.items())
        if name != main_name and oid in merged_oids
    )
    _delete_direct_sync_refs(
        deps,
        source_root,
        merged,
        limits,
        operation="remove guest branches merged into main",
    )


def _delete_direct_sync_refs(
    deps: SyncDependencies,
    source_root: str,
    refs: tuple[tuple[bytes, str], ...],
    limits: SyncLimits,
    *,
    operation: str,
) -> None:
    if not refs:
        return
    payload = b"".join(
        b"delete " + name + b"\0" + oid.encode("ascii") + b"\0"
        for name, oid in refs
    )
    command = (_host_git(), "-C", source_root, "update-ref", "--stdin", "-z")
    environment = _sanitized_git_environment()
    try:
        if deps.run is subprocess.run:
            deleted = _run_bounded_command_bytes(
                command,
                environment,
                stdout_limit=limits.stderr_bytes,
                stderr_limit=limits.stderr_bytes,
                limits=limits,
                operation=operation,
                input_bytes=payload,
            )
        else:
            deleted = deps.run(
                command,
                input=payload,
                env=environment,
                check=False,
                capture_output=True,
                text=False,
                timeout=limits.wall_seconds,
            )
    except _GitResourceLimitError as error:
        raise GitSyncFailure("resource-limit") from error
    except (
        OSError,
        ValueError,
        GitWorkspaceError,
        subprocess.SubprocessError,
    ) as error:
        raise GitSyncFailure("ref-transaction") from error
    stdout = deleted.stdout or b""
    stderr = deleted.stderr or b""
    if (
        deleted.returncode != 0
        or len(stdout) > limits.stderr_bytes
        or len(stderr) > limits.stderr_bytes
    ):
        raise GitSyncFailure("ref-transaction")


def synchronize_generation(
    state: GenerationState,
    transport: GuestGitTransport,
    *,
    limits: SyncLimits | None = None,
    dependencies: SyncDependencies | None = None,
) -> DirectSyncResult:
    """Mirror one isolated guest branch set into its owned host namespace."""

    active_limits = limits or SyncLimits()
    active_limits.validate()
    transport.validate()
    if transport.sandbox_name != state.manifest.sandbox_name:
        raise GitWorkspaceError("Git transport sandbox does not match isolated state")
    if transport.guest_root != state.manifest.guest_root:
        raise GitWorkspaceError("Git transport repository does not match isolated state")
    deps = dependencies or SyncDependencies()
    with _generation_lock(state):
        return synchronize_generation_locked(
            state,
            transport,
            limits=active_limits,
            dependencies=deps,
        )


def load_sync_baseline_digest(state: GenerationState) -> str | None:
    """Read the guest-head digest from the successful-sync baseline."""

    baseline = _load_sync_baseline(state)
    return None if baseline is None else baseline.guest_heads_digest


def _load_sync_baseline(state: GenerationState) -> _SyncBaseline | None:
    """Read one strict current-schema successful-sync baseline."""

    try:
        _validate_state_directory_chain(
            _state_layout_for_generation(state), state.directory
        )
        info = os.lstat(state.sync_state_path)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _wrong_owner(info)
            or info.st_nlink != 1
            or _public_mode(info)
            or info.st_size > 1024
        ):
            return None
        with open(state.sync_state_path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, ValueError, UnicodeError, json.JSONDecodeError, GitWorkspaceError):
        return None
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema_version",
            "guest_heads_digest",
            "host_heads_digest",
            "owned_namespace_digest",
        }
        or document.get("schema_version") != SYNC_STATE_SCHEMA_VERSION
        or not _valid_digest(document.get("guest_heads_digest"))
        or not _valid_digest(document.get("host_heads_digest"))
        or not _valid_digest(document.get("owned_namespace_digest"))
    ):
        return None
    return _SyncBaseline(
        document["guest_heads_digest"],
        document["host_heads_digest"],
        document["owned_namespace_digest"],
    )


def _invalidate_sync_state(state: GenerationState) -> None:
    try:
        os.unlink(state.sync_state_path)
    except FileNotFoundError:
        return
    _fsync_directory(state.directory)


def _publish_sync_state(state: GenerationState, baseline: _SyncBaseline) -> None:
    if not isinstance(baseline, _SyncBaseline):
        raise GitWorkspaceError("direct synchronization baseline is invalid")
    _atomic_json(
        state.sync_state_path,
        {
            "schema_version": SYNC_STATE_SCHEMA_VERSION,
            "guest_heads_digest": baseline.guest_heads_digest,
            "host_heads_digest": baseline.host_heads_digest,
            "owned_namespace_digest": baseline.owned_namespace_digest,
        },
    )
    _fsync_directory(state.directory)


def guest_worktree_is_clean(
    transport: GuestGitTransport,
    *,
    limits: SyncLimits | None = None,
    dependencies: GuestStatusDependencies | None = None,
) -> bool:
    """Return whether tracked and untracked guest work is fully committed."""

    active_limits = limits or SyncLimits()
    active_limits.validate()
    transport.validate()
    deps = dependencies or GuestStatusDependencies()
    command = (
        transport.msb_executable,
        "exec",
        "--no-tty",
        "--quiet",
        transport.sandbox_name,
        "--",
        "/usr/bin/git",
        "-c",
        "core.fsmonitor=false",
        "-C",
        transport.guest_root,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    environment = _sanitized_git_environment(transport)
    operation = "inspect guest worktree"
    try:
        if deps.run is subprocess.run:
            completed = _run_bounded_command_bytes(
                command,
                environment,
                stdout_limit=1,
                stderr_limit=active_limits.stderr_bytes,
                limits=active_limits,
                operation=operation,
            )
        else:
            completed = deps.run(
                command,
                env=environment,
                check=False,
                capture_output=True,
                text=False,
                timeout=active_limits.wall_seconds,
            )
    except _GitResourceLimitError as error:
        if str(error) == f"{operation} exceeded its stdout byte limit":
            return False
        raise GitSyncFailure("resource-limit") from error
    except subprocess.TimeoutExpired as error:
        raise GitSyncFailure("resource-limit") from error
    except OSError as error:
        category = (
            "resource-limit" if _resource_exhaustion(error) else "host-operation"
        )
        raise GitSyncFailure(category) from error
    except (ValueError, GitWorkspaceError, subprocess.SubprocessError) as error:
        raise GitSyncFailure("host-operation") from error
    stdout = completed.stdout or b""
    stderr = completed.stderr or b""
    if len(stdout) > 1:
        return False
    if len(stderr) > active_limits.stderr_bytes:
        raise GitSyncFailure("resource-limit")
    if completed.returncode != 0:
        raise GitSyncFailure("transport")
    return not stdout


@contextmanager
def generation_sync_lock(state: GenerationState) -> Iterator[None]:
    """Hold the one generation synchronization lock across provider lifecycle."""

    with _generation_lock(state):
        yield


def synchronize_generation_locked(
    state: GenerationState,
    transport: GuestGitTransport,
    *,
    limits: SyncLimits | None = None,
    dependencies: SyncDependencies | None = None,
) -> DirectSyncResult:
    """Run the shipped outbound path while the caller holds ``sync.lock``."""

    active_limits = limits or SyncLimits()
    active_limits.validate()
    transport.validate()
    if transport.sandbox_name != state.manifest.sandbox_name:
        raise GitWorkspaceError("Git transport sandbox does not match isolated state")
    if transport.guest_root != state.manifest.guest_root:
        raise GitWorkspaceError("Git transport repository does not match isolated state")
    deps = dependencies or SyncDependencies()
    try:
        _validate_sync_state(state)
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise GitSyncFailure("host-operation") from error

    baseline = _load_sync_baseline(state)
    if baseline is not None:
        try:
            guest_heads_digest = _probe_guest_heads_digest(
                state,
                transport,
                active_limits,
            )
        except GitSyncFailure:
            guest_heads_digest = None
        if guest_heads_digest == baseline.guest_heads_digest:
            try:
                host_heads, owned_namespace = _read_sync_host_ref_maps(
                    state.manifest.source_root,
                    state.manifest.remote_tracking_prefix,
                    active_limits,
                )
                host_heads_digest = _canonical_ref_digest(host_heads)
                owned_namespace_digest = _canonical_ref_digest(owned_namespace)
            except GitSyncFailure:
                pass
            else:
                if (
                    host_heads_digest == baseline.host_heads_digest
                    and owned_namespace_digest
                    == baseline.owned_namespace_digest
                ):
                    return DirectSyncResult(
                        state.manifest.remote_tracking_prefix,
                        (),
                        (),
                        baseline.guest_heads_digest,
                        baseline.owned_namespace_digest,
                    )

    try:
        _invalidate_sync_state(state)
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise GitSyncFailure("host-operation") from error
    result = direct_sync_guest_heads(
        state.manifest.source_root,
        state.manifest.remote_tracking_prefix,
        transport,
        limits=active_limits,
        dependencies=deps,
    )
    try:
        if (
            result.host_heads_digest is not None
            and result.owned_digest is not None
        ):
            _publish_sync_state(
                state,
                _SyncBaseline(
                    result.fetched_digest,
                    result.host_heads_digest,
                    result.owned_digest,
                ),
            )
    except (OSError, ValueError, GitWorkspaceError):
        # Ref synchronization already succeeded. In particular, a managed
        # removal must not be denied after its final fetch solely because
        # this optional future-inventory baseline could not be persisted.
        try:
            _invalidate_sync_state(state)
        except (OSError, ValueError, GitWorkspaceError):
            pass
    return result


def synchronize_host_heads_locked(
    state: GenerationState,
    operations: GuestSyncOperations,
    *,
    limits: SyncLimits | None = None,
    dependencies: SyncDependencies | None = None,
) -> InboundSyncResult:
    """Wholly replace the reserved guest host-ref namespace from host heads."""

    active_limits = limits or SyncLimits()
    active_limits.validate()
    deps = dependencies or SyncDependencies()
    try:
        _validate_sync_state(state)
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise GitSyncFailure("host-operation") from error

    bundle_path: str | None = None
    guest_path: str | None = None
    guest_cleanup_failed = False
    host_cleanup_failed = False
    primary: GitSyncFailure | None = None
    completed = False
    changed = False
    try:
        bundle_path = build_host_heads_bundle(
            state.manifest.source_root,
            directory=state.directory,
            limits=active_limits,
            dependencies=deps,
        )
        if bundle_path is not None:
            guest_path = posixpath.join(
                "/tmp",
                f"libresbx-host-heads-{secrets.token_hex(16)}.bundle",
            )
            operations.copy_bundle(bundle_path, guest_path)
        output = operations.execute(
            state.manifest.guest_root,
            (
                "/bin/sh",
                "-c",
                "set -eu\n"
                "bundle=$1\n"
                "refs=$(mktemp)\n"
                "desired=$(mktemp)\n"
                "existing=$(mktemp)\n"
                "transaction=$(mktemp)\n"
                "report=$(mktemp)\n"
                "trap 'rm -f \"$refs\" \"$desired\" \"$existing\" "
                "\"$transaction\" \"$report\"' EXIT HUP INT TERM\n"
                "if [ -n \"$bundle\" ]; then\n"
                "  git -c core.hooksPath=/dev/null bundle unbundle "
                "\"$bundle\" >\"$refs\"\n"
                "else\n"
                "  : >\"$refs\"\n"
                "fi\n"
                "while read -r oid ref extra; do\n"
                "  [ -z \"${extra:-}\" ] || exit 1\n"
                "  case \"$ref\" in refs/heads/*) ;; *) exit 1 ;; esac\n"
                "  suffix=${ref#refs/heads/}\n"
                "  git check-ref-format \"refs/remotes/host/$suffix\"\n"
                "  printf '%s %s\\n' \"$suffix\" \"$oid\" >>\"$desired\"\n"
                "done <\"$refs\"\n"
                "git for-each-ref "
                "--format='%(refname) %(objectname) %(symref)' "
                "refs/remotes/host >\"$existing\"\n"
                "changed=0\n"
                "{\n"
                "  printf 'start\\n'\n"
                "  while read -r ref oid symref extra; do\n"
                "    [ -n \"$ref\" ] || continue\n"
                "    suffix=${ref#refs/remotes/host/}\n"
                "    if ! awk -v suffix=\"$suffix\" "
                "'$1 == suffix { found=1 } END { exit !found }' "
                "\"$desired\"; then\n"
                "      printf 'delete %s\\n' \"$ref\"\n"
                "      printf 'removed %s %s\\n' \"$suffix\" \"$oid\" "
                ">>\"$report\"\n"
                "      changed=1\n"
                "    fi\n"
                "  done <\"$existing\"\n"
                "  while read -r suffix oid; do\n"
                "    [ -n \"${suffix:-}\" ] || continue\n"
                "    ref=refs/remotes/host/$suffix\n"
                "    if ! awk -v ref=\"$ref\" -v oid=\"$oid\" "
                "'$1 == ref && $2 == oid && NF == 2 "
                "{ found=1 } END { exit !found }' \"$existing\"; then\n"
                "      printf 'update %s %s\\n' \"$ref\" \"$oid\"\n"
                "      old=$(awk -v ref=\"$ref\" "
                "'$1 == ref { print $2; exit }' \"$existing\")\n"
                "      printf 'updated %s %s %s\\n' \"$suffix\" "
                "\"${old:--}\" \"$oid\" >>\"$report\"\n"
                "      changed=1\n"
                "    fi\n"
                "  done <\"$desired\"\n"
                "  printf 'prepare\\ncommit\\n'\n"
                "} >\"$transaction\"\n"
                "git -c core.hooksPath=/dev/null update-ref "
                "--no-deref --stdin <\"$transaction\" >/dev/null\n"
                "[ \"$changed\" -eq 0 ] || cat \"$report\"",
                "libresbx-host-ref-replace",
                guest_path or "",
            ),
        )
        updated, removed = _parse_inbound_sync_report(output, active_limits)
        changed = bool(updated or removed)
        completed = True
    except GitSyncFailure as error:
        primary = error
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        primary = GitSyncFailure("host-operation")
        primary.__cause__ = error
    finally:
        if guest_path is not None:
            try:
                operations.remove_temporary(guest_path)
            except (GitSyncFailure, OSError, ValueError, subprocess.SubprocessError):
                guest_cleanup_failed = True
        if bundle_path is not None:
            try:
                deps.unlink(bundle_path)
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                host_cleanup_failed = True

    if primary is not None:
        raise GitSyncFailure(
            primary.category,
            refs_may_have_changed=(
                primary.refs_may_have_changed or completed
            ),
            guest_cleanup_failed=(
                primary.guest_cleanup_failed or guest_cleanup_failed
            ),
            host_cleanup_failed=(
                primary.host_cleanup_failed or host_cleanup_failed
            ),
        ) from primary
    if host_cleanup_failed:
        raise GitSyncFailure(
            "host-operation",
            refs_may_have_changed=completed,
            guest_cleanup_failed=guest_cleanup_failed,
            host_cleanup_failed=True,
        )
    return InboundSyncResult(
        changed=changed,
        guest_cleanup_failed=guest_cleanup_failed,
        updated=updated,
        removed=removed,
    )


def _parse_inbound_sync_report(
    output: str | bytes,
    limits: SyncLimits,
) -> tuple[tuple[InboundSyncRef, ...], tuple[InboundSyncRef, ...]]:
    if isinstance(output, bytes):
        try:
            output = output.decode("utf-8")
        except UnicodeDecodeError as error:
            raise GitSyncFailure("ref-transaction") from error
    if (
        not isinstance(output, str)
        or len(output.encode("utf-8")) > limits.stderr_bytes
    ):
        raise GitSyncFailure("resource-limit")
    updated: list[InboundSyncRef] = []
    removed: list[InboundSyncRef] = []
    for line in output.splitlines():
        try:
            action, name, *oids = line.split(" ")
        except ValueError as error:
            raise GitSyncFailure("ref-transaction") from error
        if (
            not name
            or len(name.encode("utf-8")) > limits.ref_name_bytes
            or any(
                ord(character) < 32 or ord(character) == 127
                for character in name
            )
        ):
            raise GitSyncFailure("ref-transaction")
        if action == "updated" and len(oids) == 2:
            old_oid, new_oid = oids
            if old_oid == "-":
                old_oid = None
            if not _valid_sync_report_oid(new_oid) or (
                old_oid is not None and not _valid_sync_report_oid(old_oid)
            ):
                raise GitSyncFailure("ref-transaction")
            updated.append(InboundSyncRef(name, old_oid, new_oid))
        elif action == "removed" and len(oids) == 1:
            old_oid = oids[0]
            if not _valid_sync_report_oid(old_oid):
                raise GitSyncFailure("ref-transaction")
            removed.append(InboundSyncRef(name, old_oid, None))
        else:
            raise GitSyncFailure("ref-transaction")
    return (
        tuple(sorted(updated, key=lambda item: item.name)),
        tuple(sorted(removed, key=lambda item: item.name)),
    )


def _valid_sync_report_oid(value: str) -> bool:
    return len(value) in {40, 64} and all(
        character in "0123456789abcdef" for character in value
    )


def build_host_heads_bundle(
    source_root: str,
    *,
    directory: str,
    limits: SyncLimits | None = None,
    dependencies: SyncDependencies | None = None,
) -> str | None:
    """Build one temporary standard bundle, or return ``None`` for no heads."""

    active_limits = limits or SyncLimits()
    active_limits.validate()
    deps = dependencies or SyncDependencies()
    listed = _sync_git(
        deps,
        source_root,
        ("for-each-ref", "--format=%(refname)", "refs/heads"),
        active_limits,
        "inspect host local branches",
    )
    refs = tuple(line for line in listed.stdout.splitlines() if line)
    if not refs:
        return None
    if any(not ref.startswith("refs/heads/") for ref in refs):
        raise GitSyncFailure("host-operation")

    descriptor: int | None = None
    path: str | None = None
    try:
        # Git writes a lockfile then replaces the destination. Keep the
        # reserved path inside the validated private generation directory.
        descriptor, path = deps.make_temporary(directory)
        deps.close(descriptor)
        descriptor = None
        _sync_git(
            deps,
            source_root,
            ("bundle", "create", path, "--branches"),
            active_limits,
            "create host branch bundle",
        )
        return path
    except GitSyncFailure as primary:
        if path is not None:
            try:
                deps.unlink(path)
            except FileNotFoundError:
                pass
            except (OSError, ValueError) as cleanup:
                raise GitSyncFailure(
                    primary.category,
                    host_cleanup_failed=True,
                ) from cleanup
        raise
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        cleanup_failed = False
        if path is not None:
            try:
                deps.unlink(path)
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                cleanup_failed = True
        if cleanup_failed:
            raise GitSyncFailure(
                "host-operation",
                host_cleanup_failed=True,
            ) from error
        raise GitSyncFailure("host-operation") from error
    finally:
        if descriptor is not None:
            try:
                deps.close(descriptor)
            except OSError:
                pass


@contextmanager
def _generation_lock(state: GenerationState) -> Iterator[None]:
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, state.directory)
    if os.name == "nt":
        # Removal holds this lock. An open handle prevents deleting its parent.
        lock = _require_sandbox_lock(layout, state.manifest.sandbox_name, "sync", exclusive=True)
        try:
            yield
        finally:
            lock.release()
        return
    lock_directory = os.path.join(state.directory, "locks")
    _validate_state_directory_chain(layout, lock_directory)
    path = os.path.join(lock_directory, "sync.lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or _wrong_owner(info):
            raise GitWorkspaceError("isolated synchronization lock is unsafe")
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _validate_sync_state(state: GenerationState) -> None:
    layout = _state_layout_for_generation(state)
    _validate_state_directory_chain(layout, state.directory)
    _validate_private_directory(state.directory)
    if os.path.realpath(state.manifest_path) != os.path.join(
        state.directory, "manifest.json"
    ):
        raise GitWorkspaceError("isolated manifest path changed before sync")
    RemoteTrackingPrefix(state.manifest.remote_tracking_prefix.value)
    _validate_manifest_seeds(state.manifest)


def _sync_git(
    deps: SyncDependencies,
    cwd: str,
    arguments: Sequence[str],
    limits: SyncLimits,
    operation: str,
    *,
    allowed: tuple[int, ...] = (0,),
    stdout_limit: int | None = None,
    failure_category: str = "host-operation",
    transport: GuestGitTransport | None = None,
    text: bool = True,
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    environment = _sanitized_git_environment(transport)
    command = (_host_git(), "-C", cwd, *arguments)
    effective_stdout_limit = (
        limits.protocol_bytes if stdout_limit is None else stdout_limit
    )
    try:
        if deps.run is subprocess.run and text:
            completed = _run_bounded_command(
                command,
                environment,
                stdout_limit=effective_stdout_limit,
                stderr_limit=limits.stderr_bytes,
                limits=limits,
                operation=operation,
            )
        elif deps.run is subprocess.run:
            completed = _run_bounded_command_bytes(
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
                text=text,
                timeout=limits.wall_seconds,
            )
    except GitSyncFailure:
        raise
    except (subprocess.TimeoutExpired, _GitResourceLimitError) as error:
        raise GitSyncFailure("resource-limit") from error
    except GitWorkspaceError as error:
        raise GitSyncFailure("host-operation") from error
    except OSError as error:
        category = (
            "resource-limit" if _resource_exhaustion(error) else "host-operation"
        )
        raise GitSyncFailure(category) from error
    except (ValueError, subprocess.SubprocessError) as error:
        raise GitSyncFailure("host-operation") from error
    stdout = completed.stdout or ("" if text else b"")
    stderr = completed.stderr or ("" if text else b"")
    stdout_bytes = stdout.encode("utf-8", "replace") if text else stdout
    stderr_bytes = stderr.encode("utf-8", "replace") if text else stderr
    if len(stdout_bytes) > effective_stdout_limit:
        raise GitSyncFailure("resource-limit")
    if len(stderr_bytes) > limits.stderr_bytes:
        raise GitSyncFailure("resource-limit")
    if completed.returncode not in allowed:
        category = (
            _classify_fetch_failure(completed)
            if failure_category == "transport"
            else failure_category
        )
        raise GitSyncFailure(category)
    return completed


def _resource_exhaustion(error: OSError) -> bool:
    return error.errno in {
        errno.EDQUOT,
        errno.EFBIG,
        errno.EMFILE,
        errno.ENFILE,
        errno.ENOMEM,
        errno.ENOSPC,
    }


def _classify_fetch_failure(
    completed: subprocess.CompletedProcess[str],
) -> str:
    """Classify bounded fetch diagnostics without rendering their contents."""

    diagnostic = completed.stderr or ""
    lines = diagnostic.splitlines()
    local_lines = tuple(
        line
        for line in lines
        if not line.startswith(("remote: ", "fatal: remote error: "))
    )
    if (
        completed.returncode < 0
        or "libresbx Git transport: resource limit" in lines
        or any(
            marker in line
            for line in local_lines
            for marker in (
                "No space left on device",
                "Disk quota exceeded",
                "File too large",
                "Cannot allocate memory",
                "Too many open files",
            )
        )
    ):
        return "resource-limit"
    if completed.returncode == 254 or any(
        marker in line
        for line in local_lines
        for marker in (
            "error: cannot lock ref ",
            "fatal: cannot lock ref ",
            "atomic transaction failed",
            "unable to update local ref",
        )
    ):
        return "ref-transaction"
    if any(
        marker in line
        for line in local_lines
        for marker in (
            "fatal: protocol error: bad pack header",
            "fatal: pack has bad object at offset ",
            "fatal: fetch-pack: invalid index-pack output",
            "error: object file ",
            "fsck error in ",
        )
    ):
        return "object-check"
    return "transport"


def _probe_guest_heads_digest(
    state: GenerationState,
    transport: GuestGitTransport,
    limits: SyncLimits,
) -> str:
    """Read and digest the bounded guest branch advertisement once."""

    operation = "inspect isolated guest branches for synchronization"
    command = _guest_git_probe_argv(
        transport,
        state.manifest.guest_root,
        (
            "for-each-ref",
            "--format=%(objectname)%00%(refname)",
            "refs/heads",
        ),
    )
    try:
        completed = _run_bounded_command_bytes(
            command,
            _sanitized_git_environment(transport),
            stdout_limit=limits.protocol_bytes,
            stderr_limit=limits.stderr_bytes,
            limits=limits,
            operation=operation,
        )
    except _GitResourceLimitError as error:
        raise GitSyncFailure("resource-limit") from error
    except (
        OSError,
        ValueError,
        GitWorkspaceError,
        subprocess.SubprocessError,
    ) as error:
        raise GitSyncFailure("transport") from error
    if completed.returncode != 0:
        raise GitSyncFailure("transport")
    refs = _parse_guest_heads(
        completed.stdout,
        state.manifest.remote_tracking_prefix,
        state.manifest.object_format,
        limits,
        enforce_display_limit=False,
    )
    if refs is None:
        raise GitSyncFailure("ref-transaction")
    return _canonical_ref_digest(refs)


def _read_sync_host_ref_maps(
    source_root: str,
    prefix: RemoteTrackingPrefix,
    limits: SyncLimits,
) -> tuple[dict[bytes, str], dict[bytes, str]]:
    """Read ordinary host heads and the owned namespace in one bounded call."""

    operation = "inspect synchronization host refs"
    command = (
        _host_git(),
        "-C",
        source_root,
        "for-each-ref",
        "--format=%(objectname)%00%(refname)",
        "refs/heads",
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
    except _GitResourceLimitError as error:
        raise GitSyncFailure("resource-limit") from error
    except (
        OSError,
        ValueError,
        GitWorkspaceError,
        subprocess.SubprocessError,
    ) as error:
        raise GitSyncFailure("host-operation") from error
    if completed.returncode != 0:
        raise GitSyncFailure("host-operation")

    host_namespace = b"refs/heads/"
    owned_namespace = os.fsencode(prefix.namespace + "/")
    host_heads: dict[bytes, str] = {}
    owned_refs: dict[bytes, str] = {}
    for line in completed.stdout.splitlines():
        try:
            oid_bytes, name = line.split(b"\0", 1)
            oid = oid_bytes.decode("ascii")
        except (ValueError, UnicodeDecodeError) as error:
            raise GitSyncFailure("ref-transaction") from error
        if (
            len(oid) not in {40, 64}
            or any(character not in "0123456789abcdef" for character in oid)
        ):
            raise GitSyncFailure("ref-transaction")
        if name.startswith(host_namespace):
            if name in host_heads or not _valid_git_refname_bytes(name):
                raise GitSyncFailure("ref-transaction")
            host_heads[name] = oid
        elif name.startswith(owned_namespace):
            if name in owned_refs:
                raise GitSyncFailure("ref-transaction")
            _validate_direct_sync_ref(
                name, prefix, limits, enforce_display_limit=False
            )
            owned_refs[name] = oid
        else:
            raise GitSyncFailure("ref-transaction")
    return host_heads, owned_refs


def _read_direct_sync_refs(
    source_root: str,
    prefix: RemoteTrackingPrefix,
    limits: SyncLimits,
) -> dict[bytes, str]:
    operation = "inspect direct guest branch refs"
    command = (
        _host_git(),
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
    except GitSyncFailure:
        raise
    except _GitResourceLimitError as error:
        raise GitSyncFailure("resource-limit") from error
    except (OSError, ValueError, GitWorkspaceError, subprocess.SubprocessError) as error:
        raise GitSyncFailure("host-operation") from error
    if completed.returncode != 0:
        raise GitSyncFailure("host-operation")
    namespace = os.fsencode(prefix.namespace + "/")
    refs: dict[bytes, str] = {}
    for line in completed.stdout.splitlines():
        try:
            oid_bytes, name = line.split(b"\0", 1)
            oid = oid_bytes.decode("ascii")
        except (ValueError, UnicodeDecodeError) as error:
            raise GitSyncFailure("ref-transaction") from error
        if (
            name in refs
            or not name.startswith(namespace)
            or len(oid) not in {40, 64}
            or any(character not in "0123456789abcdef" for character in oid)
        ):
            raise GitSyncFailure("ref-transaction")
        _validate_direct_sync_ref(
            name, prefix, limits, enforce_display_limit=False
        )
        refs[name] = oid
    return refs


def encode_direct_sync_ref(
    name: bytes,
    prefix: RemoteTrackingPrefix,
    *,
    limits: SyncLimits | None = None,
) -> str:
    """Validate and deterministically escape one destination ref for display."""

    active_limits = limits or SyncLimits()
    _validate_direct_sync_ref(name, prefix, active_limits)
    encoded: list[str] = []
    for value in name:
        if value == 0x5C:
            encoded.append("\\\\")
        elif 0x20 <= value <= 0x7E:
            encoded.append(chr(value))
        else:
            encoded.append(f"\\x{value:02X}")
    return "".join(encoded)


def _validate_direct_sync_ref(
    name: bytes,
    prefix: RemoteTrackingPrefix,
    limits: SyncLimits,
    *,
    enforce_display_limit: bool = True,
) -> None:
    if not isinstance(name, bytes):
        raise GitSyncFailure("ref-transaction")
    namespace = os.fsencode(prefix.namespace + "/")
    if (
        not name.startswith(namespace)
        or (enforce_display_limit and len(name) > limits.ref_name_bytes)
        or len(name) == len(namespace)
    ):
        raise GitSyncFailure("ref-transaction")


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
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Capture a bounded Git command without decoding raw ref names."""

    input_file = None
    if input_bytes is not None:
        input_file = tempfile.TemporaryFile()
        input_file.write(input_bytes)
        input_file.seek(0)
    try:
        if os.name == "nt":
            result = windows_host.capture(
                tuple(argv), env=environment, timeout=limits.wall_seconds,
                stdin=input_file if input_file is not None else subprocess.DEVNULL,
                stdout_limit=stdout_limit, stderr_limit=stderr_limit, limits=limits,
            )
            # The worktree probe uses a stdout overflow to detect uncommitted
            # changes. Preserve the same stream-specific errors as on POSIX.
            if len(result.stdout) > stdout_limit:
                raise _GitResourceLimitError(f"{operation} exceeded its stdout byte limit")
            if len(result.stderr) > stderr_limit:
                raise _GitResourceLimitError(f"{operation} exceeded its stderr byte limit")
            return result
        process = subprocess.Popen(
            tuple(argv),
            stdin=input_file if input_file is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(environment),
            bufsize=0,
            start_new_session=True,
            preexec_fn=_child_resource_limits(limits, private_umask=True),
        )
    finally:
        if input_file is not None:
            input_file.close()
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
    try:
        while descriptors:
            now = time.monotonic()
            if sys.platform == "darwin":
                from libresbx.darwin_processes import memory_exceeded

                if memory_exceeded(process.pid, limits.child_memory_bytes):
                    raise _GitResourceLimitError(f"{operation} exceeded its memory limit")
            remaining = limits.wall_seconds - (now - started)
            if remaining <= 0:
                raise _GitResourceLimitError(
                    f"{operation} exceeded its wall-time limit"
                )
            events = selector.poll(min(int(remaining * 1000), 100))
            for descriptor, event in events:
                if event & select.POLLIN:
                    block = os.read(descriptor, 64 * 1024)
                    if block:
                        buffer, maximum, label = descriptors[descriptor]
                        buffer.extend(block)
                        if len(buffer) > maximum:
                            raise _GitResourceLimitError(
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
                                raise _GitResourceLimitError(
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


def _sanitized_git_environment(
    transport: GuestGitTransport | None = None,
) -> dict[str, str]:
    environment = {
        **(windows_host.git_environment() if os.name == "nt" else {}),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": transport.home if transport is not None else "/nonexistent",
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PROTOCOL_FROM_USER": "1",
    }
    msb_home = transport.msb_home if transport is not None else None
    if msb_home:
        # The fixed msb executable and its state root jointly identify the
        # running Microsandbox instance.  Dropping a configured state root
        # makes the remote helper address a different instance.
        environment["MSB_HOME"] = msb_home
    return environment


def probe_sandbox_dirty(
    layout: StateLayout,
    *,
    sandbox_name: str,
    status: str | None,
    labels: Mapping[str, object],
    msb_executable: str,
    environment: Mapping[str, str],
    limits: SyncLimits | None = None,
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
) -> DirtyState:
    """Return conservative dirty evidence without changing runtime state."""

    if labels.get(MANAGED_LABEL) != "true":
        return DirtyState.NOT_APPLICABLE
    try:
        mode = WorkspaceMode(labels.get(WORKSPACE_MODE_LABEL))
    except (TypeError, ValueError):
        return DirtyState.UNKNOWN
    if mode is WorkspaceMode.LIVE_NON_GIT:
        return DirtyState.NOT_APPLICABLE
    active_limits = limits or _inventory_probe_limits()
    try:
        active_limits.validate()
    except GitWorkspaceError:
        return DirtyState.UNKNOWN
    bounded = run_bounded or _run_bounded_command_bytes
    if mode is WorkspaceMode.LIVE_GIT:
        source_root = labels.get(HOST_CWD_LABEL)
        if not isinstance(source_root, str) or not os.path.isabs(source_root):
            return DirtyState.UNKNOWN
        return _probe_live_git_dirty(
            source_root,
            limits=active_limits,
            run_bounded=bounded,
        )
    if status != "Running":
        # Inventory is point-in-time only: never start a stopped guest to
        # improve display evidence.
        return DirtyState.UNKNOWN
    try:
        state = load_runtime_generation(
            layout,
            sandbox_name=sandbox_name,
            labels=labels,
        )
    except (OSError, ValueError, GitWorkspaceError):
        return DirtyState.UNKNOWN
    if state is None:
        return DirtyState.UNKNOWN
    home = environment.get("HOME") or "/nonexistent"
    transport = GuestGitTransport(
        msb_executable=msb_executable,
        sandbox_name=sandbox_name,
        guest_root=state.manifest.guest_root,
        home=home,
        msb_home=environment.get("MSB_HOME") or None,
    )
    try:
        transport.validate()
    except GitWorkspaceError:
        return DirtyState.UNKNOWN
    return _probe_isolated_git_dirty(
        state,
        transport,
        limits=active_limits,
        run_bounded=bounded,
    )


def _inventory_probe_limits() -> SyncLimits:
    return SyncLimits(
        ref_name_bytes=1024,
        protocol_bytes=_INVENTORY_GUEST_OUTPUT_BYTES,
        stderr_bytes=_INVENTORY_GUEST_STDERR_BYTES,
        wall_seconds=10.0,
        idle_seconds=5.0,
        child_cpu_seconds=5,
        child_memory_bytes=512 * 1024 * 1024,
        child_file_bytes=16 * 1024 * 1024,
        child_open_files=64,
    )


def _probe_live_git_dirty(
    source_root: str,
    *,
    limits: SyncLimits,
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]],
) -> DirtyState:
    completed = _run_inventory_probe(
        (
            _host_git(),
            "-C",
            source_root,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.untrackedCache=false",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=normal",
            "--ignore-submodules=none",
        ),
        _sanitized_git_environment(),
        limits=limits,
        run_bounded=run_bounded,
        operation="inspect live Git worktree",
    )
    if completed is None or completed.returncode != 0:
        return DirtyState.UNKNOWN
    return _parse_porcelain_dirty(completed.stdout)


def _probe_isolated_git_dirty(
    state: GenerationState,
    transport: GuestGitTransport,
    *,
    limits: SyncLimits,
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]],
) -> DirtyState:
    baseline = load_sync_baseline_digest(state)
    branches = _probe_guest_branches(
        state,
        transport,
        baseline,
        limits=limits,
        run_bounded=run_bounded,
    )
    worktree = _probe_guest_worktree(
        state,
        transport,
        limits=limits,
        run_bounded=run_bounded,
    )
    return _combine_dirty_states(branches, worktree)


def _probe_guest_branches(
    state: GenerationState,
    transport: GuestGitTransport,
    baseline: str | None,
    *,
    limits: SyncLimits,
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]],
) -> DirtyState:
    completed = _run_inventory_probe(
        _guest_git_probe_argv(
            transport,
            state.manifest.guest_root,
            (
                "for-each-ref",
                "--format=%(objectname)%00%(refname)",
                "refs/heads",
            ),
        ),
        _sanitized_git_environment(transport),
        limits=limits,
        run_bounded=run_bounded,
        operation="inspect isolated guest branches",
    )
    if completed is None or completed.returncode != 0 or baseline is None:
        return DirtyState.UNKNOWN
    refs = _parse_guest_heads(
        completed.stdout,
        state.manifest.remote_tracking_prefix,
        state.manifest.object_format,
        limits,
    )
    if refs is None:
        return DirtyState.UNKNOWN
    try:
        current = _canonical_ref_digest(refs)
    except GitSyncFailure:
        return DirtyState.UNKNOWN
    return DirtyState.NO if current == baseline else DirtyState.YES


def _probe_guest_worktree(
    state: GenerationState,
    transport: GuestGitTransport,
    *,
    limits: SyncLimits,
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]],
) -> DirtyState:
    completed = _run_inventory_probe(
        _guest_git_probe_argv(
            transport,
            state.manifest.guest_root,
            (
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=normal",
                "--ignore-submodules=none",
            ),
        ),
        _sanitized_git_environment(transport),
        limits=limits,
        run_bounded=run_bounded,
        operation="inspect isolated guest worktree",
    )
    if completed is None or completed.returncode != 0:
        return DirtyState.UNKNOWN
    return _parse_porcelain_dirty(completed.stdout)


def _guest_git_probe_argv(
    transport: GuestGitTransport,
    guest_root: str,
    arguments: Sequence[str],
) -> tuple[str, ...]:
    return (
        transport.msb_executable,
        "exec",
        "--no-tty",
        "--quiet",
        "--timeout",
        f"{_INVENTORY_GUEST_TIMEOUT_SECONDS}s",
        "--env",
        "GIT_OPTIONAL_LOCKS=0",
        "--env",
        "GIT_CONFIG_NOSYSTEM=1",
        "--env",
        "GIT_CONFIG_GLOBAL=/dev/null",
        "--env",
        "GIT_TERMINAL_PROMPT=0",
        "--env",
        "LC_ALL=C",
        "--workdir",
        guest_root,
        transport.sandbox_name,
        "--",
        "git",
        "-C",
        guest_root,
        *arguments,
    )


def _run_inventory_probe(
    argv: Sequence[str],
    environment: Mapping[str, str],
    *,
    limits: SyncLimits,
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]],
    operation: str,
) -> subprocess.CompletedProcess[bytes] | None:
    try:
        completed = run_bounded(
            argv,
            environment,
            stdout_limit=limits.protocol_bytes,
            stderr_limit=limits.stderr_bytes,
            limits=limits,
            operation=operation,
        )
    except (
        OSError,
        ValueError,
        GitWorkspaceError,
        subprocess.SubprocessError,
    ):
        return None
    stdout = completed.stdout or b""
    stderr = completed.stderr or b""
    if (
        not isinstance(stdout, bytes)
        or not isinstance(stderr, bytes)
        or len(stdout) > limits.protocol_bytes
        or len(stderr) > limits.stderr_bytes
    ):
        return None
    return subprocess.CompletedProcess(
        tuple(argv), completed.returncode, stdout, stderr
    )


def _parse_guest_heads(
    output: bytes,
    prefix: RemoteTrackingPrefix,
    object_format: str,
    limits: SyncLimits,
    *,
    enforce_display_limit: bool = True,
) -> dict[bytes, str] | None:
    if object_format not in {"sha1", "sha256"}:
        return None
    if output and not output.endswith(b"\n"):
        return None
    oid_length = 40 if object_format == "sha1" else 64
    source_namespace = b"refs/heads/"
    destination_namespace = os.fsencode(prefix.namespace + "/")
    refs: dict[bytes, str] = {}
    for line in output.splitlines():
        if line.count(b"\0") != 1:
            return None
        oid_bytes, source_name = line.split(b"\0", 1)
        if (
            len(oid_bytes) != oid_length
            or any(value not in b"0123456789abcdef" for value in oid_bytes)
            or not source_name.startswith(source_namespace)
            or not _valid_git_refname_bytes(source_name)
        ):
            return None
        destination = destination_namespace + source_name[len(source_namespace) :]
        if destination in refs or (
            enforce_display_limit and len(destination) > limits.ref_name_bytes
        ):
            return None
        refs[destination] = oid_bytes.decode("ascii")
    return refs


def _valid_git_refname_bytes(name: bytes) -> bool:
    if (
        not name
        or name == b"@"
        or name.startswith((b"/", b"."))
        or name.endswith((b"/", b"."))
        or b"//" in name
        or b".." in name
        or b"@{" in name
    ):
        return False
    forbidden = b" ~^:?*[\\"
    if any(value < 0x20 or value == 0x7F or value in forbidden for value in name):
        return False
    components = name.split(b"/")
    return all(
        component
        and not component.startswith(b".")
        and not component.lower().endswith(b".lock")
        for component in components
    )


def _parse_porcelain_dirty(output: bytes) -> DirtyState:
    if not output:
        return DirtyState.NO
    if not output.endswith(b"\0"):
        return DirtyState.UNKNOWN
    records = output[:-1].split(b"\0")
    index = 0
    found = False
    while index < len(records):
        record = records[index]
        if len(record) < 4 or record[2:3] != b" " or not record[3:]:
            return DirtyState.UNKNOWN
        status = record[:2]
        if status == b"??":
            pass
        elif (
            status == b"!!"
            or status == b"  "
            or status[0] not in b" MADRCUT"
            or status[1] not in b" MDARCUT"
        ):
            return DirtyState.UNKNOWN
        found = True
        if status[0] in b"RC" or status[1] in b"RC":
            index += 1
            if index >= len(records) or not records[index]:
                return DirtyState.UNKNOWN
        index += 1
    return DirtyState.YES if found else DirtyState.NO


def _combine_dirty_states(
    branches: DirtyState, worktree: DirtyState
) -> DirtyState:
    if DirtyState.YES in {branches, worktree}:
        return DirtyState.YES
    if branches is DirtyState.NO and worktree is DirtyState.NO:
        return DirtyState.NO
    return DirtyState.UNKNOWN


def _state_layout_for_generation(state: GenerationState) -> StateLayout:
    sandboxes = os.path.dirname(state.directory)
    root = os.path.dirname(sandboxes)
    layout = StateLayout(root)
    sandbox_directory = _sandbox_state_directory(
        layout, state.manifest.sandbox_name
    )
    if state.directory != sandbox_directory:
        raise GitWorkspaceError("isolated generation paths do not share one state root")
    return layout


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
    child_environment = {
        key: value
        for key, value in active_environment.items()
        if not key.startswith("GIT_")
    }
    child_environment.setdefault("PATH", "/usr/bin:/bin")
    child_environment["HOME"] = transport.home
    if transport.msb_home is None:
        child_environment.pop("MSB_HOME", None)
    else:
        child_environment["MSB_HOME"] = transport.msb_home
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
            preexec_fn=None if os.name == "nt" else _child_resource_limits(limits),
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

    def fail(category: str) -> None:
        with lock:
            if state["error"] is None:
                state["error"] = category
        stopped.set()

    def read_block(reader: BinaryIO, stop_at_child: bool) -> bytes | None:
        try:
            descriptor = reader.fileno()
        except (AttributeError, OSError):
            return reader.read(64 * 1024)
        while not stopped.is_set() and not (stop_at_child and child_done.is_set()):
            if os.name == "nt":
                readable = windows_host.pipe_ready(descriptor, 0.1)
            else:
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
                    fail("resource-limit")
                    break
                writer.write(block)
                writer.flush()
        except (BrokenPipeError, OSError, ValueError) as error:
            if child.poll() is None and not stopped.is_set():
                fail("transport")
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
                    fail("resource-limit")
                    break
        except (OSError, ValueError) as error:
            if child.poll() is None and not stopped.is_set():
                fail("transport")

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
        if sys.platform == "darwin":
            from libresbx.darwin_processes import memory_exceeded

            if memory_exceeded(child.pid, limits.child_memory_bytes):
                fail("resource-limit")
        with lock:
            idle = now - float(state["last_activity"])
        if now - started > limits.wall_seconds:
            fail("resource-limit")
        elif idle > limits.idle_seconds:
            fail("resource-limit")
    if stopped.is_set() and child.poll() is None:
        if os.name == "nt":
            # The parent Git job also contains this proxy and its children.
            child.kill()
        else:
            _terminate_process_group(child)
    returncode = child.wait()
    child_done.set()
    threads[0].join(timeout=1.0)
    threads[1].join(timeout=1.0)
    threads[2].join(timeout=1.0)
    with lock:
        error = state["error"]
    if error == "resource-limit":
        raise _GitResourceLimitError("guest Git transport reached a resource limit")
    if error is not None:
        raise GitWorkspaceError("guest Git transport failed")
    if returncode < 0:
        raise _GitResourceLimitError("guest Git transport reached a resource limit")
    if returncode != 0:
        raise GitWorkspaceError("guest Git transport failed")
    return 0


def _child_resource_limits(
    limits: SyncLimits, *, private_umask: bool = False
) -> Callable[[], None]:
    def apply() -> None:
        if private_umask:
            os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CPU, (limits.child_cpu_seconds,) * 2)
        # Darwin does not implement a configurable address-space rlimit.
        # Its Git subprocesses are monitored for resident memory below.
        if sys.platform != "darwin":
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
        if sys.platform == "darwin":
            from libresbx.darwin_processes import child_exited, start_time as process_start_time

            try:
                process_group = os.getpgid(child.pid)
                session = os.getsid(child.pid)
            except ProcessLookupError:
                # Darwin hides these IDs for zombies. Popen established this
                # owned child's session, and keeping it unreaped reserves its ID.
                if not child_exited(child.pid):
                    raise
                process_group = session = child.pid
            start_time = process_start_time(child.pid)
            if start_time is None:
                raise ValueError("process start time unavailable")
        else:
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


def _verified_non_zombie_group_members(
    identity: _ProcessGroupIdentity,
) -> tuple[int, ...] | None:
    if sys.platform == "darwin":
        from libresbx.darwin_processes import live_group_members, start_time

        if start_time(identity.process_group) != identity.leader_start_time:
            return None
        members = live_group_members(identity.process_group)
        if start_time(identity.process_group) != identity.leader_start_time:
            return None
        return members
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
            if sys.platform == "darwin":
                from libresbx.darwin_processes import start_time

                started = start_time(child.pid)
                if started is not None and os.getpgid(child.pid) == child.pid and os.getsid(child.pid) == child.pid:
                    active_identity = _ProcessGroupIdentity(
                        child.pid, child.pid, started, frozenset()
                    )
            else:
                fields = _read_process_stat(child.pid)
            if sys.platform != "darwin" and int(fields[2]) == child.pid and int(fields[3]) == child.pid:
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
        if members:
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
    parser.add_argument("--home", required=True)
    parser.add_argument("--msb-home")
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
        values.msb,
        values.sandbox,
        values.guest_root,
        sys.executable,
        home=values.home,
        msb_home=values.msb_home,
    )
    try:
        return run_byte_proxy(transport, limits)
    except _GitResourceLimitError:
        sys.stderr.write("libresbx Git transport: resource limit\n")
        return 1
    except GitWorkspaceError:
        sys.stderr.write("libresbx Git transport: failed\n")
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
            raise GitWorkspaceError(f"{operation} failed")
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
    if os.name == "nt" and windows_host.inherited_crlf_conversion(
        _host_git(), repository.root
    ):
        # Preserve the copied files byte for byte. Let guest Git normalize
        # CRLF for comparisons and commits while checking out new files as LF.
        probe(
            ("/usr/bin/git", "-C", guest_root, "config", "--local", "core.autocrlf", "input"),
            "configure guest Git line endings",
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
            guest_root = _workspace_guest_root(LIVE_GUEST_PARENT, root)
            return WorkspacePolicy(
                WorkspaceMode.LIVE_GIT,
                root,
                guest_root,
                posix_join(guest_root, relative_cwd),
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
        guest_root = _workspace_guest_root(LIVE_GUEST_PARENT, canonical_cwd)
        return WorkspacePolicy(
            WorkspaceMode.LIVE_NON_GIT,
            canonical_cwd,
            guest_root,
            guest_root,
            None,
            masks,
            mask_error,
            skipped,
            seed_mode,
        )
    guest_root = _workspace_guest_root(ISOLATED_GUEST_PARENT, repository.root)
    guest_cwd = posix_join(guest_root, repository.launch_relative_cwd)
    return WorkspacePolicy(
        WorkspaceMode.ISOLATED_GIT,
        repository.root,
        guest_root,
        guest_cwd,
        repository,
        (),
        None,
        (),
        seed_mode,
    )


def _workspace_guest_root(parent: str, source_root: str) -> str:
    basename = os.path.basename(source_root.rstrip(os.sep)) or "root"
    return posix_join(parent, basename)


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
                "use --disable-git-isolation only after reviewing the risk"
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

    with source_repository_lock(layout, policy.source_root):
        allocated = _allocated_remote_tracking_prefixes(layout, policy.source_root)
        prefix = allocate_remote_tracking_prefix(
            policy.source_root,
            identity,
            dependencies=dependencies,
            occupied_prefixes=allocated,
        )
        generation = secrets.token_hex(16)
        os.mkdir(sandbox_directory, 0o700)
        os.mkdir(os.path.join(sandbox_directory, "locks"), 0o700)
        seed_git = os.path.join(sandbox_directory, "seed.git")
        manifest = GenerationManifest(
            sandbox_name=sandbox_name,
            identity=identity,
            generation=generation,
            source_root=policy.source_root,
            guest_root=policy.guest_root,
            relative_cwd=policy.repository.launch_relative_cwd,
            object_format=policy.repository.object_format,
            seed_heads=policy.repository.seed_heads,
            seed_roots=policy.repository.seed_roots,
            created_at=created_at,
            remote_tracking_prefix=prefix,
            git_seed_mode=policy.git_seed_mode,
        )
        try:
            _materialize_seed(
                policy.repository, seed_git, policy.git_seed_mode, dependencies
            )
            current = discover_repository(policy.source_root, dependencies=dependencies)
            if current is None or not _same_seed(policy.repository, current):
                raise GitWorkspaceError(
                    "the source repository changed while its isolated seed was "
                    "created; retry"
                )
            final_prefix = allocate_remote_tracking_prefix(
                policy.source_root,
                identity,
                dependencies=dependencies,
                occupied_prefixes=_allocated_remote_tracking_prefixes(
                    layout, policy.source_root
                ),
            )
            if final_prefix != prefix:
                raise GitWorkspaceError(
                    "host remote-tracking namespace changed during creation; retry"
                )
            manifest_path = os.path.join(sandbox_directory, "manifest.json")
            _atomic_json(manifest_path, manifest.to_document())
            _fsync_directory(sandbox_directory)
        except BaseException:
            _remove_generation_directory(sandbox_directory)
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
        **(windows_host.git_environment() if os.name == "nt" else {}),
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
            (_host_git(), "-C", cwd, *arguments),
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            **({"encoding": "utf-8"} if os.name == "nt" else {}),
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
    occupied_prefixes: Sequence[str] = (),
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
    ).union(occupied_prefixes)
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


def _allocated_remote_tracking_prefixes(
    layout: StateLayout, source_root: str
) -> frozenset[str]:
    """Read current-schema allocations for one source while its lock is held."""

    occupied: set[str] = set()
    try:
        entries = os.listdir(layout.sandboxes)
    except FileNotFoundError:
        return frozenset()
    for name in entries:
        if name.startswith("."):
            continue
        directory = os.path.join(layout.sandboxes, name)
        manifest_path = os.path.join(directory, "manifest.json")
        try:
            info = os.lstat(manifest_path)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or _wrong_owner(info):
            raise GitWorkspaceError(
                "isolated generation manifest has unsafe ownership or type"
            )
        try:
            with open(manifest_path, encoding="utf-8") as stream:
                document = json.load(stream)
        except (OSError, json.JSONDecodeError) as error:
            raise GitWorkspaceError(
                "isolated generation manifest is unreadable"
            ) from error
        if not isinstance(document, dict) or document.get("source_root") != source_root:
            continue
        manifest = _manifest_from_document(document)
        occupied.add(manifest.remote_tracking_prefix.value)
    return frozenset(occupied)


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
        if not stat.S_ISREG(info.st_mode) or _wrong_owner(info):
            raise GitWorkspaceError("source repository lock is unsafe")
        if os.name != "nt":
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
            # Git objects on Windows are read-only. Clearing this attribute on
            # a hard link during cleanup would modify the source object too.
            (("--local", "--no-hardlinks") if os.name == "nt" else ("--local",))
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
        if os.name != "nt":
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
    if os.name == "nt":
        if (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not windows_host.private_directory(path)):
            raise GitWorkspaceError(f"Windows state directory must be private: {path}")
    elif _wrong_owner(info) or _public_mode(info):
        raise GitWorkspaceError(f"private state path has unsafe ownership or mode: {path}")


def _secure_parent_path(path: str) -> None:
    """Create a parent chain without traversing symlinks or writable owners."""

    if not os.path.isabs(path):
        raise GitWorkspaceError("private state parent must be absolute")
    current = Path(path).anchor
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
        if os.name == "nt":
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise GitWorkspaceError(f"private state path crosses a reparse point: {current}")
            continue
        if info.st_uid not in {0, os.getuid()}:
            raise GitWorkspaceError(
                f"private state path component has an unexpected owner: {current}"
            )
        unsafe_write = stat.S_IMODE(info.st_mode) & 0o022
        sticky_root = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if unsafe_write and info.st_uid == 0 and not sticky_root:
            raise GitWorkspaceError(
                f"private state path component is group/other writable: {current}"
            )


def _validate_state_directory_chain(layout: StateLayout, target: str) -> None:
    """Revalidate every lexical ancestor before reading or removing state."""

    root = os.path.normpath(layout.root)
    target = os.path.normpath(target)
    if not os.path.isabs(root) or not _within(target, root):
        raise GitWorkspaceError("private state target is outside its trusted root")

    current = Path(root).anchor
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
    if os.name == "nt":
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise GitWorkspaceError(f"private state path crosses a reparse point: {path}")
        if private and not windows_host.private_directory(path):
            raise GitWorkspaceError(f"Windows state directory must be private: {path}")
        return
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
    elif (
        mode & 0o022
        and info.st_uid == 0
        and not bool(info.st_mode & stat.S_ISVTX)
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
    if os.name == "nt":
        if (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not windows_host.private_directory(path)):
            raise GitWorkspaceError(f"Windows state directory must be private: {path}")
    elif _wrong_owner(info) or _public_mode(info):
        raise GitWorkspaceError(f"private state path has unsafe ownership or mode: {path}")


def _manifest_from_document(document: object) -> GenerationManifest:
    if not isinstance(document, dict) or document.get("schema_version") != SCHEMA_VERSION:
        raise GitWorkspaceError("isolated generation manifest has an unsupported schema")
    expected_fields = {
        "schema_version",
        "sandbox_name",
        "identity",
        "generation",
        "source_root",
        "guest_root",
        "relative_cwd",
        "object_format",
        "seed_heads",
        "seed_roots",
        "created_at",
        "remote_tracking_prefix",
        "git_seed_mode",
    }
    if set(document) != expected_fields:
        raise GitWorkspaceError("isolated generation manifest has invalid fields")
    required_strings = (
        "sandbox_name",
        "identity",
        "generation",
        "source_root",
        "guest_root",
        "relative_cwd",
        "object_format",
        "created_at",
        "remote_tracking_prefix",
    )
    if any(not isinstance(document.get(name), str) for name in required_strings):
        raise GitWorkspaceError("isolated generation manifest has invalid fields")
    seed_mode_value = document["git_seed_mode"]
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
        source_root=document["source_root"],
        guest_root=document["guest_root"],
        relative_cwd=document["relative_cwd"],
        object_format=document["object_format"],
        seed_heads=tuple(heads),
        seed_roots=tuple(roots_value),
        created_at=document["created_at"],
        remote_tracking_prefix=RemoteTrackingPrefix(
            document["remote_tracking_prefix"]
        ),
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


def _valid_digest(value: object) -> bool:
    return isinstance(value, str) and _valid_oid(value, 64)


def _within(path: str, root: str) -> bool:
    try:
        return os.path.normcase(os.path.commonpath((path, root))) == os.path.normcase(root)
    except ValueError:
        return False


def _paths_overlap(left: str, right: str) -> bool:
    return _within(left, right) or _within(right, left)


def _fsync_directory(path: str) -> None:
    if os.name == "nt":
        return  # Windows cannot open a directory with os.open.
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _harden_tree(root: str, *, shared_objects: bool = False) -> None:
    object_root = os.path.join(root, "objects")
    for current, directories, files in os.walk(root, followlinks=False):
        if os.name != "nt":
            os.chmod(current, 0o700, follow_symlinks=False)
        for name in directories:
            path = os.path.join(current, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise GitWorkspaceError("isolated Git state contains an unsafe directory")
            if _wrong_owner(info):
                raise GitWorkspaceError("isolated Git state has an unexpected owner")
            if os.name != "nt":
                os.chmod(path, 0o700, follow_symlinks=False)
        for name in files:
            path = os.path.join(current, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise GitWorkspaceError("isolated Git state contains an unsafe file")
            if _wrong_owner(info):
                raise GitWorkspaceError("isolated Git state has an unexpected owner")
            if os.name != "nt" and not (shared_objects and _within(path, object_root)):
                os.chmod(path, 0o600, follow_symlinks=False)


def stable_workspace_key(policy: WorkspacePolicy) -> str:
    encoded = json.dumps(
        isolated_identity_fragment(policy), sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


if __name__ == "__main__":  # pragma: no cover - exercised through remote-ext
    raise SystemExit(_proxy_main(sys.argv[1:]))
