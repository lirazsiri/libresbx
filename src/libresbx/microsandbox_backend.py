"""Thin planning and execution adapter for the open-source Microsandbox CLI."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from . import vnc
from .codex_credentials import (
    CODEX_OAUTH_SECRET_ENV,
    CodexCredentialDependencies,
    CodexCredentialFailure,
    CodexOAuthCredentials,
    CodexOAuthPreflight,
    load_codex_oauth_credentials,
)
from .claude_credentials import (
    CLAUDE_OAUTH_PLACEHOLDER,
    CLAUDE_OAUTH_SECRET_ENV,
    ClaudeCredentialDependencies,
    ClaudeCredentialFailure,
    ClaudeOAuthCredentials,
    ClaudeOAuthPreflight,
    load_claude_oauth_credentials,
)
from .environment_templates import (
    BUILTIN_NON_DOCKER_TEMPLATE_IMAGES,
    BUILTIN_TEMPLATE_ENTRYPOINTS,
    BUILTIN_TEMPLATE_IMAGES,
    ResolvedTemplate,
    TemplateRun,
    codex_oauth_facade_template,
    opencode_config_template,
)
from .errors import InfrastructureFailure, OutputStream
from .git_return import (
    CWD_LABEL,
    DirtyState,
    DirectSyncResult,
    GuestSyncOperations,
    GitSyncFailure,
    HOST_CWD_LABEL,
    InboundSyncResult,
    MaskKind,
    SessionHostContext,
    StateLayout,
    SyncLimits,
    WORKSPACE_MODE_LABEL,
    WorkspaceMode,
    WorkspacePolicy,
    initialize_state_layout,
    isolated_identity_fragment,
    mask_source,
)
from .host_agents import (
    BoundedOutputExceeded,
    HostAgentDependencies,
    HostAgentPayload,
    VERSION_OUTPUT_LIMIT,
    _run_with_bounded_output,
    _validate_bounded_output,
    fallback_compatibility,
    resolve_host_agent,
)
from .host_paste import (
    HostPasteDependencies,
    PasteTransaction,
    PtyRunner,
    host_paste,
    run_input_pty,
)
from .opencode_credentials import (
    OpenCodeDependencies,
    OpenCodeSettings,
    OPENROUTER_SECRET,
    OPENROUTER_AUTHORITY,
    OPENROUTER_PLACEHOLDER,
    load_openrouter_key,
    resolve_opencode_settings,
)
from .models import (
    CommandOutcome,
    ProjectionMode,
    SyncHookDriverBinding,
    SyncHooksOutcome,
)
from .sessions import (
    MAX_RECONCILIATION_WORK_ITEMS,
    SESSION_DISPLAY_COMMAND_METADATA,
    ReconciliationItem,
    ReconciliationResult,
    ReconciliationState,
    SandboxRecord,
    SandboxResolutionError,
    SandboxResolutionReason,
    SandboxSelectorKind,
    SessionApplication,
    SessionConnection,
    SessionId,
    SessionMetadata,
    TerminalConnectionOutcome,
    TerminalSpec,
    format_session_command,
    match_sandboxes,
    normalize_sandbox_selector,
    resolve_singular_sandbox,
    sanitize_session_display,
)


# msb and Git emit UTF-8 even when Windows uses a legacy ANSI code page.
_TEXT_MODE = {"text": True, "encoding": "utf-8"} if os.name == "nt" else {"text": True}
_HARDWIRED_DEFAULT_IMAGE = "node:22-bookworm"
EMPTY_MASK_FILE = os.path.join(os.path.dirname(__file__), "_empty")
_IDENTITY_LABEL = "sbx.identity"
_MANAGED_LABEL = "sbx.managed"
_REUSE_IDENTITY_LABEL = "sbx.reuse-identity"
_FORCE_REUSE_IDENTITY_LABEL = "sbx.force-reuse-identity"
_REUSE_SCHEMA_LABEL = "sbx.reuse-schema"
_REUSE_SCHEMA_VERSION = "1"
_PREPARATION_REVISION_LABEL = "sbx.preparation-revision"
_CREATION_LABEL = "sbx.creation"
_SELECTION_RECORD_SCHEMA = 2
_SELECTION_RECORD_LIMIT = 16 * 1024
_SAFE_SELECTION_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,254}\Z")
_CWD_LABEL = CWD_LABEL
_HOST_CWD_LABEL = HOST_CWD_LABEL
_AGENT_KIND_LABEL = "sbx.agent-kind"
_AGENT_MODE_LABEL = "sbx.agent-mode"
_AGENT_PAYLOAD_LABEL = "sbx.agent-payload"
_AGENT_COMPATIBILITY_VERSION_LABEL = "sbx.agent-compatibility-version"
_AGENT_COMPATIBILITY_VERSION = "1"
_CODEX_BOUNDARY_SCHEMA_LABEL = "sbx.codex-boundary-schema"
_CODEX_AUTH_MODE_LABEL = "sbx.codex-auth-mode"
_CODEX_ACCOUNT_ID_LABEL = "sbx.codex-account-id"
_CODEX_API_KEY_BOUNDARY_SCHEMA = "1"
_OAUTH_BOUNDARY_SCHEMA = "2"
_CODEX_API_KEY_ACCOUNT = "none"
_CLAUDE_BOUNDARY_SCHEMA_LABEL = "sbx.claude-boundary-schema"
_CLAUDE_AUTH_MODE_LABEL = "sbx.claude-auth-mode"
_CLAUDE_ACCOUNT_ID_LABEL = "sbx.claude-account-id"
_CLAUDE_DIRECT_CREDENTIALS_LABEL = "sbx.claude-direct-credentials"
_DOCKER_SCHEMA_LABEL = "sbx.docker-schema"
_ROOT_SIZE_LABEL = "sbx.root-size"
_DOCKER_REQUEST_LABEL = "sbx.docker-request"
_DOCKER_EFFECTIVE_LABEL = "sbx.docker-effective"
_DOCKER_SIZE_LABEL = "sbx.docker-size"
_DOCKER_INIT_LABEL = "sbx.docker-init"
_DOCKER_INIT_ARGUMENTS_LABEL = "sbx.docker-init-arguments"
_DOCKER_INIT_SOURCE_LABEL = "sbx.docker-init-source"
_IMAGE_MANIFEST_LABEL = "sbx.image-manifest"
_DOCKER_OCI_LABEL_OUTCOME = "sbx.docker-oci-label"
_DOCKER_VOLUME_LABEL = "sbx.docker-volume"
_DOCKER_SCHEMA_VERSION = "2"
_DOCKER_IMAGE_LABEL = "com.docker.sandboxes.start-docker"
_DOCKER_DATA_PATH = "/var/lib/docker"
_DOCKER_RUNTIME_PATH = "/run"
_DOCKER_DAEMON_PATH = "/usr/bin/dockerd"
_DOCKER_START_LOCK_PATH = "/run/libresbx-dockerd.lock"
_DOCKER_START_LOG_PATH = "/run/libresbx-dockerd.log"
_DOCKER_START_POLL_ATTEMPTS = 20
_DOCKER_START_LOG_TAIL_LINES = 20
_DOCKER_START_GUEST_TIMEOUT_SECONDS = 30
_DOCKER_START_HOST_TIMEOUT_SECONDS = 40.0
# Detach from the exec process group and stdio, and close the startup lock
# in the daemon so later launches can acquire it. Never PID 1: dockerd is
# started through the exec channel, then reparented to the guest's init. That
# init already has to reap arbitrary orphaned processes for any workload;
# this adds no new reaping requirement, unlike handing dockerd PID 1 itself
# (no SIGCHLD loop for reparented orphans, no default PID-1 signal handling).
_DOCKER_START_SCRIPT = f"""\
docker info >/dev/null 2>&1 && exit 0
if [ ! -x {_DOCKER_DAEMON_PATH} ]; then
    echo "labeled Docker-capable image has no executable {_DOCKER_DAEMON_PATH}" >&2
    exit 1
fi
if command -v flock >/dev/null 2>&1; then
    exec 9>{_DOCKER_START_LOCK_PATH}
    flock 9
fi
docker info >/dev/null 2>&1 && exit 0
setsid -f {_DOCKER_DAEMON_PATH} </dev/null >{_DOCKER_START_LOG_PATH} 2>&1 9>&-
i=0
while [ "$i" -lt {_DOCKER_START_POLL_ATTEMPTS} ]; do
    docker info >/dev/null 2>&1 && exit 0
    i=$((i + 1))
    sleep 1
done
echo "dockerd did not become ready within {_DOCKER_START_POLL_ATTEMPTS}s; last log lines:" >&2
tail -n {_DOCKER_START_LOG_TAIL_LINES} {_DOCKER_START_LOG_PATH} >&2 2>/dev/null || true
exit 1
"""
_DEFAULT_ROOT_SIZE = "20G"
_DEFAULT_DOCKER_SIZE = "50G"
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_MEMORY = re.compile(r"([1-9][0-9]*)([mMgG])\Z")
_MANIFEST_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_MAX_CPUS = 256
_MAX_DEFAULT_MEMORY_MIB = 2 * 1024
_MINIMUM_MICROSANDBOX_VERSION = (0, 6, 8)
# Real provider proof covers graceful TERM and forced KILL guest termination.
_SYNC_HOOK_MINIMUM_MICROSANDBOX_VERSION = (0, 6, 6)
_CODEX_API_KEY_MINIMUM_MICROSANDBOX_VERSION = (0, 6, 6)
_EXACT_HEADER_MINIMUM_MICROSANDBOX_VERSION = (0, 6, 7)
_INIT_MINIMUM_MICROSANDBOX_VERSION = (0, 6, 8)
# Microsandbox 0.7 replaced --secret-exact-header with --secret header options
# and renamed --on-secret-violation.
_SECRET_OPTIONS_MICROSANDBOX_VERSION = (0, 7, 0)
_CODEX_OPERATION_TIMEOUT_SECONDS = 15.0
_INIT_CREATE_OUTPUT_LIMIT = 64 * 1024
_INIT_CREATE_CLEANUP_SECONDS = 1.0
_INIT_CREATE_POLL_SECONDS = 0.01
_PROVIDER_DIAGNOSTIC_DISPLAY_LIMIT = 240
_IMAGE_INSPECT_OUTPUT_LIMIT = 1024 * 1024
_IMAGE_OPERATION_TIMEOUT_SECONDS = 1800
_MICROSANDBOX_VERSION = re.compile(
    r"(?:^|\s)v?(\d+)\.(\d+)\.(\d+)([-+][0-9A-Za-z.-]+)?(?:\s|$)"
)
_CANONICAL_MICROSANDBOX_VERSION = re.compile(r"msb (\d+)\.(\d+)\.(\d+)\n\Z")
_TERMINAL_ENVIRONMENT = (
    "COLORTERM",
    "TERM_PROGRAM",
    "TERM_PROGRAM_VERSION",
    "TERM_FEATURES",
)
_BUILTIN_AGENT_HOME = "/home/agent"
_DEFAULT_AGENT_HOME = "/root"
_REFRESHED_HOST_AGENT_ROOT = "/opt/libresbx/refreshed-host-agents"
_AGENT_AUTH_RELATIVE = {
    "codex": ".codex/auth.json",
    "claude": ".claude/.credentials.json",
    "opencode": ".local/share/opencode/opencode.db",
}
_CLAUDE_ACCOUNT_FIELDS = (
    "emailAddress",
    "organizationUuid",
    "organizationName",
)
_CLAUDE_THEMES = frozenset(
    {
        "dark",
        "dark-ansi",
        "dark-daltonized",
        "light",
        "light-ansi",
        "light-daltonized",
    }
)
_CLAUDE_ACCOUNT_SNAPSHOT_DIRECTORY = "claude-account-snapshots"
_POST_CREATE_COPY_TIMEOUT = 30
_POST_CREATE_WORKSPACE_COPY_TIMEOUT = 600
_LIST_OUTPUTS = frozenset({"table", "json", "quiet"})
_GIT_IDENTITY_KEYS = ("user.name", "user.email")


def default_image(environment: Mapping[str, str] | None = None) -> str:
    """Read the fallback KVM image from SBX_DEFAULT_IMAGE, or use the hardwired one."""

    values = {} if environment is None else environment
    return values.get("SBX_DEFAULT_IMAGE") or _HARDWIRED_DEFAULT_IMAGE


def resolve_host_command(
    command: str, *, environment: Mapping[str, str]
) -> str | None:
    """Resolve an ordinary host command without making the CLI own discovery."""

    return shutil.which(command, path=environment.get("PATH", os.defpath))


class DockerMode(str, Enum):
    """One requested Docker capability policy."""

    AUTO = "auto"
    ON = "on"
    OFF = "off"


class DockerLabelOutcome(str, Enum):
    """Normalized result of the exact OCI label comparison."""

    ENABLED = "true"
    ABSENT = "absent"
    OTHER = "other"
    UNRESOLVED = "unresolved"


class DockerState(str, Enum):
    """The only Docker runtime states exposed by the backend."""

    UNAVAILABLE = "unavailable"
    AVAILABLE = "available"
    RUNNING = "running"


class DockerInitSource(str, Enum):
    """Provenance of the effective persistent init selection."""

    NONE = "none"
    INFERRED = "inferred"
    EXPLICIT = "explicit"


@dataclass(frozen=True)
class ResolvedMicrosandboxImage:
    """Trusted normalization of one provider-resolved OCI manifest."""

    reference: str
    manifest_digest: str | None
    docker_label: DockerLabelOutcome

    def __post_init__(self) -> None:
        if not self.reference:
            raise ValueError("resolved image reference must not be empty")
        if (
            self.manifest_digest is not None
            and _MANIFEST_DIGEST.fullmatch(self.manifest_digest) is None
        ):
            raise ValueError("resolved image manifest digest is invalid")
        if (
            self.manifest_digest is None
            and self.docker_label is not DockerLabelOutcome.UNRESOLVED
        ):
            raise ValueError("unresolved image must have an unresolved label")

    @classmethod
    def preview(cls, reference: str) -> "ResolvedMicrosandboxImage":
        return cls(reference, None, DockerLabelOutcome.UNRESOLVED)


def resolve_microsandbox_image(
    reference: str,
    *,
    executable: str,
    environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
    progress: Callable[[str], None] | None = None,
    progress_interval: float = 10.0,
) -> ResolvedMicrosandboxImage:
    """Pull, inspect, and normalize one OCI image before planning resources."""

    if not reference:
        raise ValueError("image reference must not be empty")
    if progress_interval <= 0:
        raise ValueError("progress interval must be positive")
    resolved = dependencies or MicrosandboxDependencies()
    stopped = threading.Event()
    reporter = None
    if progress is not None:
        progress(
            f"Preparing Microsandbox image '{reference}'. "
            "First download may take a while."
        )

        def report_pull() -> None:
            elapsed = progress_interval
            while not stopped.wait(progress_interval):
                progress(
                    f"Still preparing image '{reference}' ({elapsed:g}s elapsed)."
                )
                elapsed += progress_interval

        reporter = threading.Thread(target=report_pull, daemon=True)
        reporter.start()
    try:
        _run_provider_checked(
            resolved.run,
            (executable, "image", "pull", reference),
            environment,
            "pull image",
            stream_output=progress is not None,
        )
    finally:
        stopped.set()
        if reporter is not None:
            reporter.join()
    if progress is not None:
        progress(f"Microsandbox image '{reference}' is ready.")
    argv = (
        executable,
        "image",
        "inspect",
        reference,
        "--format",
        "json",
    )
    try:
        if dependencies is None:
            completed = _run_with_bounded_output(
                argv,
                env=environment,
                timeout=_IMAGE_OPERATION_TIMEOUT_SECONDS,
                output_limit=_IMAGE_INSPECT_OUTPUT_LIMIT,
            )
        elif resolved.bounded_run is not None:
            completed = resolved.bounded_run(
                argv,
                env=environment,
                timeout=_IMAGE_OPERATION_TIMEOUT_SECONDS,
                output_limit=_IMAGE_INSPECT_OUTPUT_LIMIT,
            )
        else:
            completed = resolved.run(
                argv,
                env=environment,
                check=False,
                capture_output=True,
                **_TEXT_MODE,
                timeout=_IMAGE_OPERATION_TIMEOUT_SECONDS,
            )
        if dependencies is None or resolved.bounded_run is not None:
            completed = _validate_bounded_output(
                completed, _IMAGE_INSPECT_OUTPUT_LIMIT
            )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise _failure(f"Could not inspect image: {error}") from error
    if completed.returncode != 0:
        raise _failure(
            "Could not inspect image; Microsandbox exited with status "
            f"{completed.returncode}."
        )
    stdout = completed.stdout or b""
    stderr = completed.stderr or b""
    if isinstance(stdout, bytes):
        if len(stdout) > _IMAGE_INSPECT_OUTPUT_LIMIT:
            raise _failure("Microsandbox image inspect output exceeded the limit.")
        stdout = stdout.decode("utf-8", "replace")
    elif len(stdout.encode("utf-8", "replace")) > _IMAGE_INSPECT_OUTPUT_LIMIT:
        raise _failure("Microsandbox image inspect output exceeded the limit.")
    if isinstance(stderr, bytes) and len(stderr) > _IMAGE_INSPECT_OUTPUT_LIMIT:
        raise _failure("Microsandbox image inspect output exceeded the limit.")
    try:
        document = json.loads(stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise _failure("Microsandbox returned invalid image inspect JSON.") from error
    if not isinstance(document, dict):
        raise _failure("Microsandbox image inspect JSON is not an object.")
    if document.get("reference") != reference:
        raise _failure(
            "Microsandbox image inspect JSON resolved an unexpected reference."
        )
    digest = document.get("digest")
    if not isinstance(digest, str) or _MANIFEST_DIGEST.fullmatch(digest) is None:
        raise _failure("Microsandbox image inspect JSON has no valid manifest digest.")
    config = document.get("config")
    labels = config.get("labels") if isinstance(config, dict) else None
    normalized_labels = labels if isinstance(labels, dict) else {}
    marker = object()
    observed = normalized_labels.get(_DOCKER_IMAGE_LABEL, marker)
    label = (
        DockerLabelOutcome.ENABLED
        if observed == "true"
        else DockerLabelOutcome.ABSENT
        if observed is marker
        else DockerLabelOutcome.OTHER
    )
    return ResolvedMicrosandboxImage(reference, digest, label)


def resolve_host_git_identity(
    cwd: str,
    *,
    environment: Mapping[str, str],
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[tuple[str, str], ...]:
    """Resolve only the effective host Git commit identity for one workspace."""

    if os.name == "nt":
        from .windows_host import find_git

        executable = find_git()
    else:
        executable = shutil.which("git")
    if executable is None:
        return ()
    child_environment = dict(environment)
    child_environment.setdefault("PATH", os.environ.get("PATH", "/usr/bin:/bin"))
    child_environment["LC_ALL"] = "C"
    child_environment["GIT_OPTIONAL_LOCKS"] = "0"
    child_environment["GIT_TERMINAL_PROMPT"] = "0"
    identity = []
    for key in _GIT_IDENTITY_KEYS:
        try:
            completed = run(
                (executable, "-C", cwd, "config", "--null", "--get", key),
                env=child_environment,
                check=False,
                capture_output=True,
                **_TEXT_MODE,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError(f"could not read host Git {key}") from error
        if completed.returncode == 1:
            continue
        if completed.returncode != 0:
            raise ValueError(
                f"could not read host Git {key} (status {completed.returncode})"
            )
        value = completed.stdout
        if not isinstance(value, str) or not value.endswith("\0"):
            raise ValueError(f"host Git returned invalid {key}")
        value = value[:-1]
        if not value or "\0" in value:
            continue
        identity.append((key, value))
    return tuple(identity)


def _read_claude_account_fields(
    path: str,
) -> tuple[tuple[str, str], ...] | None:
    """Return only Claude's complete native account identity allowlist."""

    try:
        with open(path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        return None
    if not isinstance(document, dict):
        return None
    if document.get("hasCompletedOnboarding") is not True:
        return None
    account = document.get("oauthAccount")
    if not isinstance(account, dict):
        return None
    fields = tuple((name, account.get(name)) for name in _CLAUDE_ACCOUNT_FIELDS)
    if any(not isinstance(value, str) or not value for _name, value in fields):
        return None
    return fields


def _read_claude_theme(path: str) -> str | None:
    """Return only one known built-in Claude color theme."""

    try:
        with open(path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        return None
    if not isinstance(document, dict):
        return None
    theme = document.get("theme")
    return theme if isinstance(theme, str) and theme in _CLAUDE_THEMES else None


def _with_claude_theme_setting(
    command: Sequence[str], theme: str | None
) -> tuple[str, ...]:
    """Merge one validated theme into Claude's inline settings object."""

    planned = tuple(command)
    if theme is None:
        return planned
    try:
        option = planned.index("--settings")
    except ValueError:
        separator = planned.index("--") if "--" in planned else len(planned)
        settings = json.dumps({"theme": theme}, separators=(",", ":"))
        return (
            *planned[:separator],
            "--settings",
            settings,
            *planned[separator:],
        )
    if option + 1 >= len(planned):
        return planned
    try:
        settings_document = json.loads(planned[option + 1])
    except (ValueError, TypeError, RecursionError):
        return planned
    if not isinstance(settings_document, dict):
        return planned
    settings_document["theme"] = theme
    settings = json.dumps(settings_document, separators=(",", ":"))
    return (*planned[: option + 1], settings, *planned[option + 2 :])


def _materialize_claude_account_snapshot(
    plan: MicrosandboxPlan,
    snapshot: ClaudeAccountSnapshot,
) -> None:
    """Atomically materialize one validated snapshot in private host state."""

    expected_parent = (
        os.path.join(plan.state_root, _CLAUDE_ACCOUNT_SNAPSHOT_DIRECTORY)
        if plan.state_root is not None
        else None
    )
    if expected_parent is None or os.path.dirname(snapshot.source) != expected_parent:
        raise _failure("Could not materialize private Claude account snapshot.")

    descriptor = None
    temporary = None
    try:
        initialize_state_layout(StateLayout(plan.state_root))
        try:
            os.mkdir(expected_parent, 0o700)
        except FileExistsError:
            pass
        parent_info = os.lstat(expected_parent)
        if (
            stat.S_ISLNK(parent_info.st_mode)
            or not stat.S_ISDIR(parent_info.st_mode)
            or (os.name != "nt" and (
                parent_info.st_uid != os.getuid() or stat.S_IMODE(parent_info.st_mode) != 0o700
            ))
            or (os.name == "nt" and parent_info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        ):
            raise ValueError("unsafe private snapshot directory")

        payload = (
            json.dumps(
                snapshot.document(),
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        )
        descriptor, temporary = tempfile.mkstemp(
            prefix=".claude-account-", dir=expected_parent
        )
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = None
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, snapshot.source)
        temporary = None

        snapshot_info = os.lstat(snapshot.source)
        if (
            stat.S_ISLNK(snapshot_info.st_mode)
            or not stat.S_ISREG(snapshot_info.st_mode)
            or (os.name != "nt" and (
                snapshot_info.st_uid != os.getuid() or stat.S_IMODE(snapshot_info.st_mode) != 0o600
            ))
            or (os.name == "nt" and snapshot_info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        ):
            raise ValueError("unsafe private snapshot file")
    except Exception as error:
        raise _failure("Could not materialize private Claude account snapshot.") from error
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            except OSError as error:
                raise _failure(
                    "Could not remove private Claude account snapshot staging file."
                ) from error


def _remove_claude_account_snapshot(snapshot: ClaudeAccountSnapshot) -> None:
    """Remove only the invocation-owned source snapshot."""

    try:
        os.unlink(snapshot.source)
    except FileNotFoundError:
        return
    except OSError as error:
        raise _failure("Could not remove private Claude account snapshot.") from error


def _new_claude_account_snapshot_source(state_root: str) -> str:
    return os.path.join(
        state_root,
        _CLAUDE_ACCOUNT_SNAPSHOT_DIRECTORY,
        f"claude-account-{secrets.token_hex(16)}.json",
    )


def _agent_credential_destination(agent: str, effective_image: str) -> str:
    home = (
        _BUILTIN_AGENT_HOME
        if effective_image
        in {
            *BUILTIN_TEMPLATE_IMAGES.values(),
            *BUILTIN_NON_DOCKER_TEMPLATE_IMAGES.values(),
        }
        else _DEFAULT_AGENT_HOME
    )
    return f"{home}/{_AGENT_AUTH_RELATIVE[agent]}"


@dataclass(frozen=True)
class MicrosandboxProjection:
    """One live mount or private pre-boot copy at a declared guest path."""

    source: str
    destination: str
    mode: ProjectionMode
    directory: bool


@dataclass(frozen=True)
class ClaudeAccountSnapshot:
    """One invocation-owned, filtered Claude account metadata snapshot."""

    source: str = field(repr=False)
    destination: str
    fields: tuple[tuple[str, str], ...] = field(repr=False)
    trusted_project: str = field(repr=False)

    def document(self) -> dict[str, object]:
        return {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(self.fields),
            "projects": {
                self.trusted_project: {
                    "hasTrustDialogAccepted": True,
                },
            },
        }


@dataclass(frozen=True)
class MicrosandboxMask:
    """One typed, read-only mask for a live mount."""

    source: str
    destination: str
    kind: MaskKind


@dataclass(frozen=True)
class MicrosandboxExactHeaderSecret:
    """Create-time exact-header placement for one destination-bound secret."""

    name: str
    authority: str
    header: str
    scheme: str

    @property
    def specification(self) -> str:
        return (
            f"{self.name}@{self.authority};"
            f"header={self.header};scheme={self.scheme}"
        )

    @property
    def secret_option_specification(self) -> str:
        """Microsandbox 0.7+ form; it restricts the header but not the scheme."""

        return f"{self.name}:headers=[{self.header}]@{self.authority}"


@dataclass
class MicrosandboxInvocationFacts:
    """Successful dynamic observations scoped to one CLI invocation.

    Persisted preparation state proves only historical setup.  This context
    owns current provider and credential observations, and callers explicitly
    invalidate a sandbox after anything that can change its runtime state.
    Failed observations are never cached.
    """

    _versions: dict[str, subprocess.CompletedProcess[str]] = field(
        default_factory=dict, repr=False
    )
    _inventory: tuple[Mapping[str, object], ...] | None = field(
        default=None, repr=False
    )
    _inspections: dict[str, Mapping[str, object]] = field(
        default_factory=dict, repr=False
    )
    _selection_record: _SelectionRecord | None = field(default=None, repr=False)
    _opencode_settings: OpenCodeSettings | None = field(default=None, repr=False)
    _codex_credentials: dict[str, CodexOAuthCredentials] = field(
        default_factory=dict, repr=False
    )
    _claude_credentials: dict[
        tuple[str, str], ClaudeOAuthCredentials
    ] = field(default_factory=dict, repr=False)

    def invalidate_sandbox(self, name: str) -> None:
        """Forget provider facts made stale by a lifecycle mutation."""

        self._inspections.pop(name, None)
        self._inventory = None

    def invalidate_after_workload(self, name: str) -> None:
        """A workload may change runtime status or replace guest resources."""

        self._inspections.pop(name, None)
        self._inventory = None


@dataclass(frozen=True)
class MicrosandboxPlan:
    """Complete immutable translation of one invocation to Microsandbox."""

    cwd: str
    host_cwd: str
    command: tuple[str, ...]
    sandbox_name: str
    identity: str
    image: str
    image_manifest_digest: str | None
    docker_label: DockerLabelOutcome
    root_size: str
    docker_mode: DockerMode
    docker_size: str
    docker_capable: bool | None
    projections: tuple[MicrosandboxProjection, ...]
    hidden_paths: tuple[str, ...]
    masks: tuple[MicrosandboxMask, ...]
    workspace_parent_ownership: tuple[str, str] | None
    workspace_policy: WorkspacePolicy | None
    state_root: str | None
    network: bool
    host_tcp_ports: tuple[int, ...]
    published_tcp_ports: tuple[tuple[int, int], ...]
    cpus: int | None
    memory: str | None
    environment: tuple[tuple[str, str], ...]
    secrets: tuple[tuple[str, str], ...]
    secret_environment: tuple[tuple[str, str], ...] = field(repr=False)
    codex_credential_boundary: tuple[str, str, str] | None
    codex_auth_path: str | None = field(repr=False)
    codex_account_id: str | None = field(repr=False)
    claude_credential_boundary: tuple[str, str, str] | None
    claude_direct_credentials: bool
    claude_credentials_path: str | None = field(repr=False)
    claude_profile_path: str | None = field(repr=False)
    agent: str | None
    agent_payload: HostAgentPayload | None
    agent_compatibility: tuple[str, str, str] | None
    claude_account_snapshot: ClaudeAccountSnapshot | None = field(repr=False)
    git_identity: tuple[tuple[str, str], ...] = field(repr=False)
    tty: bool
    template_selector: str | None
    template: ResolvedTemplate | None
    init: str | None
    init_source: DockerInitSource
    nested_virt: bool = False
    init_arguments: tuple[str, ...] = ()
    reuse_identity: str = ""
    force_reuse_identity: str = ""
    docker_reuse_identities: tuple[str, ...] = ()
    docker_force_reuse_identities: tuple[str, ...] = ()
    preparation_revision: str | None = None
    selected_preparation_revision: str | None = None
    refresh: bool = False
    refresh_agent_payload: bool = False
    reuse_existing_configuration: bool = False
    exact_header_secrets: tuple[MicrosandboxExactHeaderSecret, ...] = ()
    creation_label: str | None = field(
        default_factory=lambda: secrets.token_hex(16)
    )
    initial_codex_credentials: CodexOAuthCredentials | None = field(
        default=None, repr=False
    )
    initial_claude_credentials: ClaudeOAuthCredentials | None = field(
        default=None, repr=False
    )

    @classmethod
    def build(
        cls,
        cwd: str,
        command: Sequence[str] = (),
        *,
        binds: Sequence[str] = (),
        ro_binds: Sequence[str] = (),
        network: bool = True,
        cpus: str | None = None,
        memory: str | None = None,
        nested_virt: bool = False,
        environment: Sequence[tuple[str, str]] = (),
        hidden_paths: Sequence[str] = (),
        host_environment: Mapping[str, str] | None = None,
        tty: bool = False,
        image: str | None = None,
        image_resolution: ResolvedMicrosandboxImage | None = None,
        root_size: str = _DEFAULT_ROOT_SIZE,
        docker_mode: str | DockerMode = DockerMode.AUTO,
        docker_size: str = _DEFAULT_DOCKER_SIZE,
        template: ResolvedTemplate | None = None,
        template_selector: str | None = None,
        agent: str | None = None,
        agent_payload: HostAgentPayload | None = None,
        opencode_dependencies: OpenCodeDependencies | None = None,
        git_identity: Sequence[tuple[str, str]] = (),
        workspace_policy: WorkspacePolicy | None = None,
        state_layout: StateLayout | None = None,
        disable_credential_isolation: bool = False,
        refresh: bool = False,
        facts: MicrosandboxInvocationFacts | None = None,
        canonicalize: Callable[[str], str] = os.path.realpath,
        is_directory: Callable[[str], bool] = os.path.isdir,
        exists: Callable[[str], bool] = os.path.exists,
        stat_path: Callable[[str], os.stat_result] = os.stat,
    ) -> "MicrosandboxPlan":
        resolved_image = image if image is not None else default_image(host_environment)
        effective_image = (
            template.image if template and template.image else resolved_image
        )
        if not effective_image:
            raise ValueError("Microsandbox image must not be empty")
        resolved_image = image_resolution or ResolvedMicrosandboxImage.preview(
            effective_image
        )
        if resolved_image.reference != effective_image:
            raise ValueError("resolved image does not match the effective image")
        normalized_root_size = _parse_storage_size(root_size, "--root-size")
        normalized_docker_size = _parse_storage_size(
            docker_size, "--docker-size"
        )
        try:
            requested_docker_mode = (
                docker_mode
                if isinstance(docker_mode, DockerMode)
                else DockerMode(docker_mode)
            )
        except ValueError as error:
            raise ValueError("--docker must be 'auto', 'on', or 'off'") from error
        docker_capable = (
            True
            if requested_docker_mode is DockerMode.ON
            else False
            if requested_docker_mode is DockerMode.OFF
            else True
            if resolved_image.docker_label is DockerLabelOutcome.ENABLED
            else None
            if resolved_image.docker_label is DockerLabelOutcome.UNRESOLVED
            else False
        )
        # Docker capability provisions storage only. A built-in template may
        # still declare the image service that must own PID 1 independently.
        explicit_init = template.init if template is not None else None
        explicit_init_arguments = (
            template.init_arguments if template is not None else ()
        )
        if explicit_init is not None:
            if (
                not isinstance(explicit_init, str)
                or "\x00" in explicit_init
                or (
                    explicit_init != "auto"
                    and not posixpath.isabs(explicit_init)
                )
            ):
                raise ValueError(
                    "template init must be auto or an absolute guest path"
                )
            if any(
                not isinstance(argument, str) or "\x00" in argument
                for argument in explicit_init_arguments
            ):
                raise ValueError(
                    "template init arguments must be strings without NUL bytes"
                )
            effective_init = explicit_init
            effective_init_arguments = explicit_init_arguments
            init_source = DockerInitSource.EXPLICIT
        else:
            if explicit_init_arguments:
                raise ValueError("template init arguments require an init")
            effective_init = None
            effective_init_arguments = ()
            init_source = DockerInitSource.NONE

        canonical_cwd = canonicalize(cwd)
        if not os.path.isabs(canonical_cwd) or not exists(canonical_cwd):
            raise ValueError("working directory must be an existing absolute path")

        workspace_cwd = canonical_cwd
        workspace_source = canonical_cwd
        workspace_destination = canonical_cwd
        workspace_mode = ProjectionMode.READ_WRITE
        if workspace_policy is not None:
            if not workspace_policy.isolated:
                source_root = canonicalize(workspace_policy.source_root)
                if not _path_is_within(canonical_cwd, source_root):
                    raise ValueError(
                        "workspace policy does not match the working directory"
                    )
                relative_cwd = os.path.relpath(canonical_cwd, source_root)
                expected_cwd = (
                    workspace_policy.guest_root
                    if relative_cwd == "."
                    else posixpath.join(
                        workspace_policy.guest_root,
                        *relative_cwd.split(os.sep),
                    )
                )
                if expected_cwd != workspace_policy.guest_cwd:
                    raise ValueError(
                        "workspace policy does not match the working directory"
                    )
            workspace_cwd = workspace_policy.guest_cwd
            workspace_source = workspace_policy.source_root
            workspace_destination = workspace_policy.guest_root
            workspace_mode = (
                ProjectionMode.READ_ONLY
                if workspace_policy.isolated
                else ProjectionMode.READ_WRITE
            )

        projections = [
            MicrosandboxProjection(
                workspace_source,
                workspace_destination,
                workspace_mode,
                True,
            )
        ]
        for paths, mode in (
            (binds, ProjectionMode.READ_WRITE),
            (ro_binds, ProjectionMode.READ_ONLY),
        ):
            for source in paths:
                canonical = canonicalize(source)
                if not os.path.isabs(canonical) or not exists(canonical):
                    raise ValueError(f"sandbox path does not exist: {source}")
                if canonical == Path(canonical).anchor:
                    raise ValueError("exposing the host root is not allowed")
                projections.append(
                    MicrosandboxProjection(
                        canonical,
                        _bind_destination(canonical),
                        mode,
                        is_directory(canonical),
                    )
                )

        projections = list(_deduplicate_projections(projections))
        _reject_projection_conflicts(projections)
        workspace_parent_ownership = _plan_workspace_parent_ownership(
            workspace_source,
            workspace_destination,
            workspace_policy,
            projections,
            stat_path,
        )

        hidden = tuple(canonicalize(path) for path in hidden_paths)
        if hidden and not exists(EMPTY_MASK_FILE):
            raise ValueError("installed Microsandbox mask file is missing")
        for destination in hidden:
            if not os.path.isabs(destination):
                raise ValueError("hidden sandbox paths must be absolute")
            if not _path_is_within(destination, canonical_cwd):
                raise ValueError(
                    f"hidden sandbox path is outside the working directory: {destination}"
                )

        masks = [
            MicrosandboxMask(EMPTY_MASK_FILE, destination, MaskKind.FILE)
            for destination in hidden
        ]
        if workspace_policy is not None and workspace_policy.masks:
            if state_layout is None:
                raise ValueError("live workspace masks require a private state layout")
            for item in workspace_policy.masks:
                destination = posixpath.join(
                    workspace_policy.guest_root, *item.relative_path.split("/")
                )
                masks.append(
                    MicrosandboxMask(
                        mask_source(state_layout, item.kind, EMPTY_MASK_FILE),
                        destination,
                        item.kind,
                    )
                )

        cpu_count = _parse_cpus(cpus)
        memory_size = _parse_memory(memory)
        memory_requests = (memory_size,)
        if agent is not None:
            if cpu_count is None:
                cpu_count = _agent_default_cpus()
            if memory_size is None:
                memory_size, previous_default = _agent_default_memory()
                # Available memory changes as soon as a VM starts. Match the
                # request across launches, including existing half-RAM sandboxes.
                memory_requests = ("auto", previous_default)
        forwarded = _validate_environment(environment)
        host_tcp_ports = template.host_tcp_ports if template is not None else ()
        published_tcp_ports = (
            template.published_tcp_ports if template is not None else ()
        )
        published_hosts: set[int] = set()
        for host_port, guest_port in published_tcp_ports:
            if not all(
                isinstance(port, int)
                and not isinstance(port, bool)
                and 0 < port < 65536
                for port in (host_port, guest_port)
            ):
                raise ValueError("published TCP ports must be integers from 1 to 65535")
            if host_port in published_hosts:
                raise ValueError("published TCP host ports must be unique")
            published_hosts.add(host_port)
        if host_tcp_ports and not network:
            raise ValueError("template ALLOW_HOST_TCP requires network access")
        if published_tcp_ports and not network:
            raise ValueError("published TCP ports require network access")
        if agent is not None and not network:
            raise ValueError(
                f"{agent} requires network access for authentication and model access"
            )

        host_values = {} if host_environment is None else host_environment
        builtin_agent = template.builtin_agent if template is not None else None
        if builtin_agent is not None and agent != builtin_agent:
            raise ValueError("built-in agent template provenance does not match agent")
        if agent_payload is not None and (
            builtin_agent is None or agent_payload.agent != builtin_agent
        ):
            raise ValueError("host agent payload requires matching built-in provenance")
        if builtin_agent is not None and template.agent_fallback_run is None:
            raise ValueError("built-in agent template requires fallback preparation")
        inherited_git_identity = _validate_git_identity(git_identity)
        if inherited_git_identity and builtin_agent is None:
            raise ValueError("host Git identity requires built-in agent provenance")
        if agent is not None and tty:
            forwarded = _agent_terminal_environment(forwarded, host_values)
        secrets: list[tuple[str, str]] = []
        exact_header_secrets: list[MicrosandboxExactHeaderSecret] = []
        secret_environment: list[tuple[str, str]] = []
        codex_credential_boundary: tuple[str, str, str] | None = None
        codex_auth_path: str | None = None
        codex_account_id: str | None = None
        initial_codex_credentials: CodexOAuthCredentials | None = None
        claude_credential_boundary: tuple[str, str, str] | None = None
        claude_direct_credentials = False
        claude_credentials_path: str | None = None
        claude_profile_path: str | None = None
        initial_claude_credentials: ClaudeOAuthCredentials | None = None
        api_key = host_values.get("OPENAI_API_KEY")
        anthropic_key = host_values.get("ANTHROPIC_API_KEY")
        forwarded_openai_key = dict(forwarded).get("OPENAI_API_KEY")
        forwarded_anthropic_key = dict(forwarded).get("ANTHROPIC_API_KEY")
        if builtin_agent == "opencode":
            settings = facts._opencode_settings if facts is not None else None
            if settings is None:
                settings = resolve_opencode_settings(
                    command,
                    {**host_values, **dict(forwarded)},
                    dependencies=opencode_dependencies,
                )
                if facts is not None:
                    facts._opencode_settings = settings
            assert template is not None
            template = opencode_config_template(
                template,
                config_json=settings.config_json,
                host_tcp_ports=settings.host_tcp_ports,
            )
            host_tcp_ports = template.host_tcp_ports
            forwarded = tuple((name, value) for name, value in forwarded if name != OPENROUTER_SECRET)
            if settings.openrouter_key is not None:
                secrets.append((OPENROUTER_SECRET, OPENROUTER_AUTHORITY))
                exact_header_secrets.append(MicrosandboxExactHeaderSecret(
                    OPENROUTER_SECRET, OPENROUTER_AUTHORITY, "Authorization", "Bearer",
                ))
                secret_environment.append((OPENROUTER_SECRET, settings.openrouter_key))
                forwarded = (*forwarded, (OPENROUTER_SECRET, OPENROUTER_PLACEHOLDER))
        if disable_credential_isolation:
            if agent == "claude":
                if anthropic_key or forwarded_anthropic_key:
                    raise ValueError(
                        "--disable-credential-isolation cannot be used when "
                        "ANTHROPIC_API_KEY is set"
                    )
                relative_auth = _AGENT_AUTH_RELATIVE["claude"]
            elif agent == "codex":
                if api_key or forwarded_openai_key:
                    raise ValueError(
                        "--disable-credential-isolation cannot be used when "
                        "OPENAI_API_KEY is set"
                    )
                relative_auth = _AGENT_AUTH_RELATIVE["codex"]
            else:
                raise ValueError(
                    "--disable-credential-isolation requires a Codex or "
                    "Claude agent invocation"
                )
            home = host_values.get("HOME")
            if not home:
                raise ValueError(
                    "--disable-credential-isolation requires HOME"
                )
            source = canonicalize(os.path.join(home, relative_auth))
            if not exists(source):
                raise ValueError(
                    "--disable-credential-isolation requires host "
                    f"~/{relative_auth}"
                )
            projections.append(
                MicrosandboxProjection(
                    source,
                    _agent_credential_destination(agent, effective_image),
                    ProjectionMode.READ_WRITE,
                    False,
                )
            )
            projections = list(_deduplicate_projections(projections))
            _reject_projection_conflicts(projections)
            claude_direct_credentials = agent == "claude"
        elif network and agent == "codex" and api_key:
            secrets.append(("OPENAI_API_KEY", "api.openai.com"))
            secret_environment.append(("OPENAI_API_KEY", api_key))
            codex_credential_boundary = (
                _CODEX_API_KEY_BOUNDARY_SCHEMA,
                "api-key",
                _CODEX_API_KEY_ACCOUNT,
            )
        elif network and agent == "codex":
            home = host_values.get("HOME")
            auth_path = (
                canonicalize(os.path.join(home, _AGENT_AUTH_RELATIVE["codex"]))
                if home
                else None
            )
            if auth_path is not None and exists(auth_path):
                credentials = (
                    facts._codex_credentials.get(auth_path)
                    if facts is not None
                    else None
                )
                if credentials is None:
                    credentials = load_codex_oauth_credentials(auth_path)
                    if facts is not None:
                        facts._codex_credentials[auth_path] = credentials
                if facts is not None:
                    initial_codex_credentials = credentials
                destination = _agent_credential_destination("codex", effective_image)
                if template is None:
                    raise ValueError(
                        "Codex OAuth facade requires a built-in Codex template"
                    )
                template = codex_oauth_facade_template(
                    template,
                    destination=destination,
                    facade_json=credentials.facade_json,
                )
                secrets.append((CODEX_OAUTH_SECRET_ENV, "chatgpt.com"))
                exact_header_secrets.append(
                    MicrosandboxExactHeaderSecret(
                        CODEX_OAUTH_SECRET_ENV,
                        "chatgpt.com",
                        "Authorization",
                        "Bearer",
                    )
                )
                secret_environment.append(
                    (CODEX_OAUTH_SECRET_ENV, credentials.access_token)
                )
                codex_credential_boundary = (
                    _OAUTH_BOUNDARY_SCHEMA,
                    "oauth",
                    credentials.account_identity,
                )
                codex_auth_path = auth_path
                codex_account_id = credentials.account_id
        if network and agent == "claude" and anthropic_key:
            secrets.append(("ANTHROPIC_API_KEY", "api.anthropic.com"))
            secret_environment.append(("ANTHROPIC_API_KEY", anthropic_key))
        agent_compatibility = (
            agent_payload.compatibility
            if agent_payload is not None
            else fallback_compatibility(
                builtin_agent,
                recipe=template.agent_fallback_run.command,
                image=effective_image,
            )
            if builtin_agent is not None and template is not None
            else None
        )

        if (
            not disable_credential_isolation
            and agent == "claude"
            and not secrets
        ):
            home = host_values.get("HOME")
            if home:
                relative_source = _AGENT_AUTH_RELATIVE[agent]
                destination = _agent_credential_destination(agent, effective_image)
                source = canonicalize(os.path.join(home, relative_source))
                profile_path = canonicalize(os.path.join(home, ".claude.json"))
                credential_key = (source, profile_path)
                credentials = (
                    facts._claude_credentials.get(credential_key)
                    if facts is not None and builtin_agent == "claude"
                    else None
                )
                if (
                    builtin_agent == "claude"
                    and credentials is None
                    and not exists(source)
                    and exists(profile_path)
                ):
                    try:
                        credentials = load_claude_oauth_credentials(source, profile_path)
                    except FileNotFoundError as error:
                        if error.filename != source:
                            raise
                if exists(source) or credentials is not None:
                    if builtin_agent == "claude":
                        if credentials is None:
                            credentials = load_claude_oauth_credentials(
                                source,
                                profile_path,
                            )
                        if facts is not None:
                            facts._claude_credentials[credential_key] = credentials
                            initial_claude_credentials = credentials
                        secrets.append(
                            (CLAUDE_OAUTH_SECRET_ENV, "api.anthropic.com")
                        )
                        exact_header_secrets.append(
                            MicrosandboxExactHeaderSecret(
                                CLAUDE_OAUTH_SECRET_ENV,
                                "api.anthropic.com",
                                "Authorization",
                                "Bearer",
                            )
                        )
                        secret_environment.append(
                            (CLAUDE_OAUTH_SECRET_ENV, credentials.access_token)
                        )
                        forwarded = _validate_environment(
                            (
                                *forwarded,
                                (
                                    CLAUDE_OAUTH_SECRET_ENV,
                                    CLAUDE_OAUTH_PLACEHOLDER,
                                ),
                            )
                        )
                        claude_credential_boundary = (
                            _OAUTH_BOUNDARY_SCHEMA,
                            "oauth",
                            credentials.account_identity,
                        )
                        claude_credentials_path = source
                        claude_profile_path = profile_path
                    else:
                        projections.append(
                            MicrosandboxProjection(
                                source,
                                destination,
                                ProjectionMode.READ_WRITE,
                                False,
                            )
                        )
                        projections = list(_deduplicate_projections(projections))
                        _reject_projection_conflicts(projections)

        codex_entrypoint = BUILTIN_TEMPLATE_ENTRYPOINTS["codex"]
        if (
            template is not None
            and template.builtin_agent == "codex"
            and template.entrypoint is None
            and template.command == codex_entrypoint
            and workspace_policy is not None
            and workspace_policy.isolated
            and tuple(command[: len(codex_entrypoint)]) == codex_entrypoint
        ):
            # Codex checks project trust independently of command approvals.
            # Use an inline TOML table so dots in the path stay part of the key.
            root = json.dumps(workspace_policy.guest_root, ensure_ascii=False)
            command = (
                *codex_entrypoint,
                "-c",
                'projects={' + root + '={trust_level="trusted"}}',
                *command[len(codex_entrypoint) :],
            )

        claude_account_snapshot = None
        claude_subscription_invocation = (
            builtin_agent == "claude"
            and agent == "claude"
            and bool(command)
            and command[0] == "claude"
            and (
                claude_credential_boundary is not None
                or claude_direct_credentials
            )
        )
        if claude_subscription_invocation:
            home = host_values.get("HOME")
            assert home is not None
            fields = _read_claude_account_fields(os.path.join(home, ".claude.json"))
            if fields is not None:
                command = _with_claude_theme_setting(
                    command,
                    _read_claude_theme(
                        os.path.join(home, ".claude", "settings.json")
                    ),
                )
                if state_layout is not None:
                    if not os.path.isabs(state_layout.root):
                        raise ValueError("private state root must be absolute")
                    snapshot_source = _new_claude_account_snapshot_source(
                        state_layout.root
                    )
                    claude_account_snapshot = ClaudeAccountSnapshot(
                        source=snapshot_source,
                        destination=f"{_BUILTIN_AGENT_HOME}/.claude.json",
                        fields=fields,
                        trusted_project=workspace_cwd,
                    )

        template_projections = _template_projections(template)
        mask_destinations = tuple(mask.destination for mask in masks)
        _reject_template_conflicts(
            template_projections, projections, mask_destinations
        )
        exact_headers = {
            (secret.name, secret.authority): secret
            for secret in exact_header_secrets
        }
        identity_document = {
            "cwd": workspace_cwd,
            "image": effective_image,
            "image_manifest_digest": resolved_image.manifest_digest,
            "root_size": normalized_root_size,
            "docker": {
                "requested": requested_docker_mode.value,
                "effective": (
                    "on"
                    if docker_capable is True
                    else "off"
                    if docker_capable is False
                    else "unresolved"
                ),
                "size": normalized_docker_size,
                "label": resolved_image.docker_label.value,
            },
            "init": effective_init,
            "init_source": init_source.value,
            "network": network,
            "cpus": cpu_count,
            "memory": memory_size,
            "agent": agent,
            "projections": [
                {
                    "source": (
                        "<private-claude-account-snapshot>"
                        if claude_account_snapshot is not None
                        and projection.source == claude_account_snapshot.source
                        else projection.source
                    ),
                    "destination": projection.destination,
                    "mode": projection.mode.value,
                    "directory": projection.directory,
                }
                for projection in projections
            ],
            "hidden_paths": hidden,
            "secrets": [
                {
                    "name": name,
                    "authority": authority,
                    **(
                        {
                            "header": exact_headers[(name, authority)].header,
                            "scheme": exact_headers[(name, authority)].scheme,
                        }
                        if (name, authority) in exact_headers
                        else {}
                    ),
                }
                for name, authority in secrets
            ],
        }
        if nested_virt:
            identity_document["nested_virt"] = True
        if host_tcp_ports:
            identity_document["host_tcp_ports"] = host_tcp_ports
        if builtin_agent == "opencode":
            # Keep provider settings and credential capabilities consistent on reuse.
            identity_document["opencode_config"] = hashlib.sha256(
                settings.config_json.encode()
            ).hexdigest()
        if published_tcp_ports:
            identity_document["published_tcp_ports"] = published_tcp_ports
        if effective_init_arguments:
            identity_document["init_arguments"] = effective_init_arguments
        if claude_account_snapshot is not None:
            snapshot_document = json.dumps(
                claude_account_snapshot.document(),
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            identity_document["claude_account_snapshot"] = hashlib.sha256(
                snapshot_document
            ).hexdigest()
        if codex_credential_boundary is not None:
            schema, auth_mode, account_identity = codex_credential_boundary
            identity_document["codex_credential_boundary"] = {
                "schema": schema,
                "auth_mode": auth_mode,
                "account_id": account_identity,
            }
        if claude_credential_boundary is not None:
            schema, auth_mode, account_identity = claude_credential_boundary
            identity_document["claude_credential_boundary"] = {
                "schema": schema,
                "auth_mode": auth_mode,
                "account_id": account_identity,
            }
        if claude_direct_credentials:
            identity_document["claude_direct_credentials"] = True
        if workspace_parent_ownership is not None:
            identity_document["workspace_parent_ownership"] = (
                workspace_parent_ownership
            )
        if workspace_policy is not None:
            identity_document["workspace"] = isolated_identity_fragment(
                workspace_policy
            )
            identity_document["masks"] = [
                {"destination": mask.destination, "kind": mask.kind.value}
                for mask in masks
            ]
        if template is not None and template.digest is not None:
            identity_document["template_digest"] = template.digest
        if inherited_git_identity:
            identity_document["git_identity"] = hashlib.sha256(
                json.dumps(
                    inherited_git_identity,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
        if agent_compatibility is not None:
            identity_document["agent_compatibility"] = {
                "version": _AGENT_COMPATIBILITY_VERSION,
                "tuple": agent_compatibility,
            }
        encoded = json.dumps(
            identity_document, sort_keys=True, separators=(",", ":")
        ).encode()
        identity = hashlib.sha256(encoded).hexdigest()
        reuse_document = dict(identity_document)
        reuse_document["schema"] = "libresbx-stable-reuse-v1"
        for mutable in (
            "image",
            "image_manifest_digest",
            "template_digest",
            "git_identity",
            "claude_account_snapshot",
            "agent_compatibility",
        ):
            reuse_document.pop(mutable, None)
        if effective_init is None:
            for absent_init_field in (
                "init",
                "init_source",
                "init_arguments",
            ):
                reuse_document.pop(absent_init_field, None)
        reuse_document["docker"] = {
            "requested": requested_docker_mode.value,
            "size": normalized_docker_size,
        }
        template_selection = (
            template_selector
            if template_selector is not None
            else f"<builtin:{builtin_agent}>"
            if builtin_agent is not None
            else template.path
            if template is not None
            else None
        )
        reuse_document["template_selection"] = template_selection
        if agent_compatibility is not None:
            reuse_document["agent_compatibility"] = {
                "version": _AGENT_COMPATIBILITY_VERSION,
                "kind": agent_compatibility[0],
                "mode": agent_compatibility[1],
            }
        def reuse_fingerprints(
            docker_request: DockerMode, memory_request: str | None,
        ) -> tuple[str, str]:
            candidate = dict(reuse_document)
            candidate["memory"] = memory_request
            candidate["docker"] = {
                "requested": docker_request.value,
                "size": normalized_docker_size,
            }
            reuse_encoded = json.dumps(
                candidate, sort_keys=True, separators=(",", ":")
            ).encode()
            reuse_fingerprint = hashlib.sha256(reuse_encoded).hexdigest()
            force_reuse_document = json.loads(reuse_encoded)
            force_reuse_document.pop("cwd", None)
            force_reuse_document.pop("masks", None)
            force_reuse_document.pop("workspace_parent_ownership", None)
            force_reuse_document.pop("workspace", None)
            force_projections = force_reuse_document.get("projections")
            if isinstance(force_projections, list) and force_projections:
                force_reuse_document["projections"] = force_projections[1:]
            force_reuse_fingerprint = hashlib.sha256(
                json.dumps(
                    force_reuse_document,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            return reuse_fingerprint, force_reuse_fingerprint

        docker_requests = (requested_docker_mode,)
        if docker_capable is True and requested_docker_mode in {
            DockerMode.AUTO,
            DockerMode.ON,
        }:
            docker_requests = (DockerMode.AUTO, DockerMode.ON)
        fingerprints = tuple(
            reuse_fingerprints(request, size)
            for request in docker_requests
            for size in memory_requests
        )
        requested_fingerprint = reuse_fingerprints(requested_docker_mode, memory_requests[0])
        reuse_identity, force_reuse_identity = requested_fingerprint
        docker_reuse_identities = tuple(
            fingerprint for fingerprint, _force_fingerprint in fingerprints
        )
        docker_force_reuse_identities = tuple(
            force_fingerprint for _fingerprint, force_fingerprint in fingerprints
        )
        template_preparation = (
            template.preparation_digest or template.digest
            if template is not None
            else "none"
        )
        preparation_revision = None
        if template_preparation is not None:
            preparation_document = {
                "schema": "libresbx-preparation-v1",
                "image": effective_image,
                "image_manifest_digest": resolved_image.manifest_digest,
                "docker_effective": (
                    docker_capable
                    if docker_capable is not None
                    else "unresolved"
                ),
                "docker_label": resolved_image.docker_label.value,
                "init": effective_init,
                "init_arguments": effective_init_arguments,
                "init_source": init_source.value,
                "template": template_preparation,
                "agent_compatibility": agent_compatibility,
                "git_identity": inherited_git_identity,
                "claude_account_snapshot": (
                    hashlib.sha256(
                        json.dumps(
                            claude_account_snapshot.document(),
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode()
                    ).hexdigest()
                    if claude_account_snapshot is not None
                    else None
                ),
            }
            preparation_revision = hashlib.sha256(
                json.dumps(
                    preparation_document,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
        project = re.sub(
            r"[^a-z0-9]+",
            "-",
            os.path.basename(workspace_source).lower(),
        )
        project = project.strip("-")[:32] or "project"
        return cls(
            cwd=workspace_cwd,
            host_cwd=canonical_cwd,
            command=tuple(command),
            sandbox_name=f"sbx-{project}-{reuse_identity[:12]}",
            identity=identity,
            image=effective_image,
            image_manifest_digest=resolved_image.manifest_digest,
            docker_label=resolved_image.docker_label,
            root_size=normalized_root_size,
            docker_mode=requested_docker_mode,
            docker_size=normalized_docker_size,
            docker_capable=docker_capable,
            projections=(*projections, *template_projections),
            hidden_paths=hidden,
            masks=tuple(masks),
            workspace_parent_ownership=workspace_parent_ownership,
            workspace_policy=workspace_policy,
            state_root=state_layout.root if state_layout is not None else None,
            network=network,
            host_tcp_ports=host_tcp_ports,
            published_tcp_ports=published_tcp_ports,
            cpus=cpu_count,
            memory=memory_size,
            nested_virt=nested_virt,
            environment=forwarded,
            secrets=tuple(secrets),
            secret_environment=tuple(secret_environment),
            codex_credential_boundary=codex_credential_boundary,
            codex_auth_path=codex_auth_path,
            codex_account_id=codex_account_id,
            claude_credential_boundary=claude_credential_boundary,
            claude_direct_credentials=claude_direct_credentials,
            claude_credentials_path=claude_credentials_path,
            claude_profile_path=claude_profile_path,
            agent=agent,
            agent_payload=agent_payload,
            agent_compatibility=agent_compatibility,
            claude_account_snapshot=claude_account_snapshot,
            git_identity=inherited_git_identity,
            tty=tty,
            template_selector=template_selector,
            template=template,
            init=effective_init,
            init_source=init_source,
            init_arguments=effective_init_arguments,
            reuse_identity=reuse_identity,
            force_reuse_identity=force_reuse_identity,
            docker_reuse_identities=docker_reuse_identities,
            docker_force_reuse_identities=docker_force_reuse_identities,
            preparation_revision=preparation_revision,
            refresh=refresh,
            exact_header_secrets=tuple(exact_header_secrets),
            initial_codex_credentials=initial_codex_credentials,
            initial_claude_credentials=initial_claude_credentials,
        )

    def create_argv(
        self,
        executable: str,
        *,
        runtime_labels: Sequence[tuple[str, str]] = (),
        microsandbox_version: tuple[int, int, int] = _MINIMUM_MICROSANDBOX_VERSION,
    ) -> tuple[str, ...]:
        secret_options = (
            microsandbox_version >= _SECRET_OPTIONS_MICROSANDBOX_VERSION
            or self.agent == "opencode"
        )
        if self.creation_label is None or re.fullmatch(
            r"[0-9a-f]{32}", self.creation_label
        ) is None:
            raise ValueError("new sandbox has no valid creation label")
        argv = [
            executable,
            "create",
            "--name",
            self.sandbox_name,
            "--label",
            f"{_MANAGED_LABEL}=true",
            "--label",
            f"{_IDENTITY_LABEL}={self.identity}",
            "--label",
            f"{_CREATION_LABEL}={self.creation_label}",
            "--label",
            f"{_REUSE_IDENTITY_LABEL}={self.reuse_identity}",
            "--label",
            f"{_FORCE_REUSE_IDENTITY_LABEL}={self.force_reuse_identity}",
            "--label",
            f"{_REUSE_SCHEMA_LABEL}={_REUSE_SCHEMA_VERSION}",
            "--label",
            f"{_CWD_LABEL}={self.cwd}",
            "--label",
            f"{_HOST_CWD_LABEL}={self.host_cwd}",
            "--pull",
            "never",
        ]
        if self.preparation_revision is not None:
            argv.extend(
                (
                    "--label",
                    f"{_PREPARATION_REVISION_LABEL}="
                    f"{self.preparation_revision}",
                )
            )
        for name, value in self.docker_identity_labels():
            argv.extend(("--label", f"{name}={value}"))
        if self.workspace_policy is not None:
            argv.extend(
                (
                    "--label",
                    f"{WORKSPACE_MODE_LABEL}={self.workspace_policy.mode.value}",
                )
            )
        if self.agent_compatibility is not None:
            kind, mode, fingerprint = self.agent_compatibility
            argv.extend(
                (
                    "--label",
                    f"{_AGENT_COMPATIBILITY_VERSION_LABEL}="
                    f"{_AGENT_COMPATIBILITY_VERSION}",
                )
            )
            argv.extend(("--label", f"{_AGENT_KIND_LABEL}={kind}"))
            argv.extend(("--label", f"{_AGENT_MODE_LABEL}={mode}"))
            argv.extend(("--label", f"{_AGENT_PAYLOAD_LABEL}={fingerprint}"))
        if self.codex_credential_boundary is not None:
            schema, auth_mode, account_identity = self.codex_credential_boundary
            argv.extend(
                ("--label", f"{_CODEX_BOUNDARY_SCHEMA_LABEL}={schema}")
            )
            argv.extend(("--label", f"{_CODEX_AUTH_MODE_LABEL}={auth_mode}"))
            argv.extend(
                ("--label", f"{_CODEX_ACCOUNT_ID_LABEL}={account_identity}")
            )
        if self.claude_credential_boundary is not None:
            schema, auth_mode, account_identity = self.claude_credential_boundary
            argv.extend(
                ("--label", f"{_CLAUDE_BOUNDARY_SCHEMA_LABEL}={schema}")
            )
            argv.extend(("--label", f"{_CLAUDE_AUTH_MODE_LABEL}={auth_mode}"))
            argv.extend(
                ("--label", f"{_CLAUDE_ACCOUNT_ID_LABEL}={account_identity}")
            )
        if self.claude_direct_credentials:
            argv.extend(
                ("--label", f"{_CLAUDE_DIRECT_CREDENTIALS_LABEL}=true")
            )
        for name, value in runtime_labels:
            argv.extend(("--label", f"{name}={value}"))
        if self.cpus is not None:
            argv.extend(("--cpus", str(self.cpus)))
        if self.memory is not None:
            argv.extend(("--memory", self.memory))
        if self.nested_virt:
            argv.append("--nested-virt")
        argv.extend(("--root-disk", self.root_size))
        if not self.network:
            argv.append("--no-net")
        elif self.host_tcp_ports:
            # Microsandbox switches to an explicit allowlist when a raw rule is
            # supplied. Re-declare LibreSBX's normal public profile so a
            # template host exception does not remove an agent's model access.
            argv.extend(("--net", "public"))
        for port in self.host_tcp_ports:
            argv.extend(("--net-rule", f"allow@host:tcp:{port}"))
        for host_port, guest_port in self.published_tcp_ports:
            argv.extend(
                ("--port", f"127.0.0.1:{host_port}:{guest_port}")
            )
        if self.init is not None:
            argv.extend(("--init", self.init))
            if posixpath.basename(self.init) == "tini":
                argv.extend(("--init-arg", "-s"))
            for argument in self.init_arguments:
                argv.extend(("--init-arg", argument))
        exact_headers = {
            (secret.name, secret.authority): secret
            for secret in self.exact_header_secrets
        }
        for name, host in self.secrets:
            exact_header = exact_headers.get((name, host))
            if exact_header is None:
                argv.extend(("--secret", f"{name}@{host}"))
            elif secret_options:
                argv.extend(
                    ("--secret", exact_header.secret_option_specification)
                )
            else:
                argv.extend(
                    ("--secret-exact-header", exact_header.specification)
                )
        if self.secrets:
            argv.extend(
                (
                    "--secret-violation-action"
                    if secret_options
                    else "--on-secret-violation",
                    "block-and-terminate",
                )
            )
        if self.docker_volume_name is not None:
            argv.extend(
                (
                    "--mount-named",
                    f"{self.docker_volume_name}:{_DOCKER_DATA_PATH}:"
                    f"kind=disk,size={self.docker_size}",
                    "--tmpfs",
                    _DOCKER_RUNTIME_PATH,
                )
            )

        created_directories: set[str] = set()
        for projection in self.projections:
            if projection.mode is not ProjectionMode.READ_WRITE:
                continue
            if self._uses_builtin_agent_auth_parent(projection):
                continue
            directory = (
                projection.destination
                if projection.directory
                else posixpath.dirname(projection.destination)
            )
            if (
                directory
                and directory != posixpath.sep
                and directory not in created_directories
            ):
                argv.extend(("--mkdir", directory))
                created_directories.add(directory)

        for projection in self.projections:
            specification = f"{projection.source}:{projection.destination}"
            if projection.mode is ProjectionMode.READ_WRITE:
                argv.extend(
                    (
                        "--mount-dir" if projection.directory else "--mount-file",
                        specification,
                    )
                )
            else:
                if self._is_builtin_agent_state_projection(projection):
                    continue
                parent = posixpath.dirname(projection.destination)
                if (
                    parent
                    and parent != posixpath.sep
                    and parent not in created_directories
                ):
                    argv.extend(("--mkdir", parent))
                    created_directories.add(parent)
                if self._is_isolated_workspace_projection(projection):
                    continue
                argv.extend(
                    (
                        "--copy-dir" if projection.directory else "--copy-file",
                        specification,
                    )
                )
        for mask in self.masks:
            parent = posixpath.dirname(mask.destination)
            if (
                parent
                and parent != posixpath.sep
                and parent not in created_directories
            ):
                argv.extend(("--mkdir", parent))
                created_directories.add(parent)
            if mask.kind is MaskKind.DIRECTORY and mask.destination not in created_directories:
                argv.extend(("--mkdir", mask.destination))
                created_directories.add(mask.destination)
            option = "--mount-dir" if mask.kind is MaskKind.DIRECTORY else "--mount-file"
            argv.extend((option, f"{mask.source}:{mask.destination}:ro"))
        if self.agent_payload is not None:
            parent = posixpath.dirname(self.agent_payload.guest_source)
            if parent not in created_directories:
                argv.extend(("--mkdir", parent))
                created_directories.add(parent)
            argv.extend(
                (
                    self.agent_payload.mount_option,
                    self.agent_payload.mount_specification,
                    "--script",
                    self.agent_payload.script,
                )
            )
        argv.append(self.image)
        return tuple(argv)

    @property
    def vnc_enabled(self) -> bool:
        # Reuse restores the original init even when it drops the creation template.
        return self.init_arguments == vnc.INIT_ARGUMENTS

    @property
    def docker_volume_name(self) -> str | None:
        if self.docker_capable is not True:
            return None
        return f"libresbx-docker-{self.identity}"

    @property
    def docker_state(self) -> DockerState:
        return (
            DockerState.AVAILABLE
            if self.docker_capable is True
            else DockerState.UNAVAILABLE
        )

    @property
    def effective_docker_mode(self) -> str:
        return (
            "on"
            if self.docker_capable is True
            else "off"
            if self.docker_capable is False
            else "unresolved"
        )

    def docker_identity_labels(self) -> tuple[tuple[str, str], ...]:
        labels = [
            (_DOCKER_SCHEMA_LABEL, _DOCKER_SCHEMA_VERSION),
            (_ROOT_SIZE_LABEL, self.root_size),
            (_DOCKER_REQUEST_LABEL, self.docker_mode.value),
            (_DOCKER_EFFECTIVE_LABEL, self.effective_docker_mode),
            (_DOCKER_SIZE_LABEL, self.docker_size),
            (_DOCKER_INIT_LABEL, self.init or "none"),
            (
                _DOCKER_INIT_ARGUMENTS_LABEL,
                json.dumps(self.init_arguments, separators=(",", ":")),
            ),
            (_DOCKER_INIT_SOURCE_LABEL, self.init_source.value),
            (
                _IMAGE_MANIFEST_LABEL,
                self.image_manifest_digest or "unresolved",
            ),
            (_DOCKER_OCI_LABEL_OUTCOME, self.docker_label.value),
        ]
        if self.docker_volume_name is not None:
            labels.append((_DOCKER_VOLUME_LABEL, self.docker_volume_name))
        return tuple(labels)

    def docker_volume_list_argv(self, executable: str) -> tuple[str, ...]:
        return (executable, "volume", "list", "--format", "json")

    def docker_volume_create_argv(self, executable: str) -> tuple[str, ...] | None:
        name = self.docker_volume_name
        if name is None:
            return None
        return (
            executable,
            "volume",
            "create",
            "--kind",
            "disk",
            "--size",
            self.docker_size,
            name,
        )

    def docker_volume_remove_argv(self, executable: str) -> tuple[str, ...] | None:
        name = self.docker_volume_name
        if name is None:
            return None
        return (executable, "volume", "rm", "--quiet", name)

    def docker_probe_argv(self, executable: str) -> tuple[str, ...] | None:
        if self.docker_capable is not True:
            return None
        return (
            executable,
            "exec",
            "--quiet",
            "--stream",
            "--timeout",
            "10s",
            self.sandbox_name,
            "--",
            "docker",
            "info",
            "--format",
            "{{.Driver}}",
        )

    def docker_start_argv(self, executable: str) -> tuple[str, ...] | None:
        """Best-effort dockerd startup argv; never overrides guest PID 1.

        Runs an idempotent guest script through the ordinary exec channel:
        it no-ops if Docker is already reachable (an image's own entrypoint
        may already have started it), otherwise backgrounds dockerd and
        polls until it answers. A missing lock utility degrades to an
        unlocked start rather than failing outright.
        """

        if self.docker_capable is not True:
            return None
        return (
            executable,
            "exec",
            "--quiet",
            "--stream",
            "--timeout",
            f"{_DOCKER_START_GUEST_TIMEOUT_SECONDS}s",
            "--user",
            "root",
            self.sandbox_name,
            "--",
            "sh",
            "-c",
            _DOCKER_START_SCRIPT,
        )

    def secret_child_environment(
        self, environment: Mapping[str, str]
    ) -> dict[str, str]:
        """Build the narrow environment for one MSB secret configuration call."""

        child = dict(environment)
        child.update(self.secret_environment)
        return child

    def modify_secret_argv(
        self, executable: str, name: str
    ) -> tuple[str, ...]:
        """Render one destination-bound secret rotation without its value."""

        matches = [
            authority
            for secret_name, authority in self.secrets
            if secret_name == name
        ]
        if len(matches) != 1:
            raise ValueError("secret name must identify exactly one planned secret")
        return (
            executable,
            "modify",
            "--secret",
            (f"{name}:headers=[Authorization]@{matches[0]}"
             if self.agent == "opencode" and name == OPENROUTER_SECRET
             else f"{name}@{matches[0]}"),
            self.sandbox_name,
        )

    def _uses_builtin_agent_auth_parent(
        self, projection: MicrosandboxProjection
    ) -> bool:
        """Leave the built-in image's exact agent auth parent untouched."""

        # Redundant preboot --mkdir can re-own /home/agent as root.
        return (
            self.agent is not None
            and self.image
            in {
                BUILTIN_TEMPLATE_IMAGES.get(self.agent),
                BUILTIN_NON_DOCKER_TEMPLATE_IMAGES.get(self.agent),
            }
            and not projection.directory
            and projection.destination
            == _agent_credential_destination(self.agent, self.image)
        )

    def _is_builtin_agent_state_projection(
        self, projection: MicrosandboxProjection
    ) -> bool:
        """Match only a private state copy resolved by the built-in template."""

        state_copies = (
            self.template.builtin_state_copies
            if self.template is not None
            else ()
        )
        # Preboot --mkdir/--copy-file can re-own existing ancestors such as
        # /home/agent as root when the nested image directory already exists.
        return (
            bool(state_copies)
            and self.agent is not None
            and self.template is not None
            and self.template.builtin_agent == self.agent
            and self.image
            in {
                BUILTIN_TEMPLATE_IMAGES.get(self.agent),
                BUILTIN_NON_DOCKER_TEMPLATE_IMAGES.get(self.agent),
            }
            and projection.mode is ProjectionMode.READ_ONLY
            and any(
                projection.source == item.source
                and projection.destination == item.destination
                and projection.directory == (item.kind == "directory")
                for item in state_copies
            )
        )

    def _is_isolated_workspace_projection(
        self, projection: MicrosandboxProjection
    ) -> bool:
        """Match only the private workspace copied after sandbox creation."""

        policy = self.workspace_policy
        return (
            policy is not None
            and policy.isolated
            and projection.mode is ProjectionMode.READ_ONLY
            and projection.directory
            and projection.source == policy.source_root
            and projection.destination == policy.guest_root
        )

    def isolated_workspace_copy_argv(
        self, executable: str
    ) -> tuple[str, ...] | None:
        """Copy the private workspace through the mounted guest filesystem."""

        policy = self.workspace_policy
        if policy is None or not policy.isolated:
            return None
        return (
            executable,
            "copy",
            "--quiet",
            policy.source_root,
            f"{self.sandbox_name}:{policy.guest_root}",
        )

    def builtin_agent_state_copy_argv(
        self, executable: str
    ) -> tuple[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...]:
        """Prepare and copy built-in files into private guest state after creation.

        Each entry creates the parent as the default guest user, copies the
        file, and makes the private copy editable by that directory's owner.
        `msb copy` creates root-owned files and preserves host permissions,
        so a private host file would otherwise be unreadable in the guest.
        Preparing directories after creation also preserves image ownership.
        """

        result: list[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = []
        for projection in self.projections:
            if not self._is_builtin_agent_state_projection(projection):
                continue
            parent = posixpath.dirname(projection.destination)
            mkdir_argv = (
                executable,
                "exec",
                "--no-tty",
                "--quiet",
                self.sandbox_name,
                "--",
                "/bin/sh",
                "-c",
                f"mkdir -p {shlex.quote(parent)}",
            )
            copy_argv = (
                executable,
                "copy",
                "--quiet",
                projection.source,
                f"{self.sandbox_name}:{projection.destination}",
            )
            destination = shlex.quote(projection.destination)
            ownership_argv = (
                executable,
                "exec",
                "--no-tty",
                "--quiet",
                "--user",
                "root",
                self.sandbox_name,
                "--",
                "/bin/sh",
                "-c",
                f"chown -h --reference={shlex.quote(parent)} -- {destination}"
                f" && chmod u+rw -- {destination}",
            )
            result.append((mkdir_argv, copy_argv, ownership_argv))
        return tuple(result)

    def claude_account_copy_argv(
        self, executable: str
    ) -> tuple[str, ...] | None:
        """Copy filtered account metadata into an already-created sandbox."""

        snapshot = self.claude_account_snapshot
        if snapshot is None:
            return None
        return (
            executable,
            "copy",
            "--quiet",
            snapshot.source,
            f"{self.sandbox_name}:{snapshot.destination}",
        )

    def git_identity_argv(
        self, executable: str
    ) -> tuple[tuple[str, ...], ...]:
        """Configure the allowlisted host Git identity in a fresh guest."""

        return tuple(
            (
                executable,
                "exec",
                "--no-tty",
                "--quiet",
                self.sandbox_name,
                "--",
                "/usr/bin/git",
                "config",
                "--global",
                key,
                value,
            )
            for key, value in self.git_identity
        )

    def exec_argv(self, executable: str) -> tuple[str, ...]:
        argv = [executable, "exec", "--quiet"]
        argv.append("--tty" if self.tty else "--stream")
        argv.extend(("--workdir", self.cwd))
        for name, value in self.environment:
            argv.extend(("--env", f"{name}={value}"))
        argv.append(self.sandbox_name)
        if self.command:
            argv.extend(("--", *self.command))
        return tuple(argv)

    def workspace_parent_ownership_argv(
        self, executable: str
    ) -> tuple[str, ...] | None:
        """Match one synthetic live-workspace parent to its mounted leaf."""

        if self.workspace_parent_ownership is None:
            return None
        reference, target = self.workspace_parent_ownership
        return (
            executable,
            "exec",
            "--no-tty",
            "--quiet",
            "--user",
            "root",
            self.sandbox_name,
            "--",
            "chown",
            f"--reference={reference}",
            "--",
            target,
        )

    def preparation_argv(
        self, executable: str, instruction: TemplateRun
    ) -> tuple[str, ...]:
        argv = [
            executable,
            "exec",
            "--no-tty",
            "--quiet",
        ]
        if instruction.verbose:
            argv.append("--stream")
        argv.extend(
            (
                "--workdir",
                self.cwd,
                self.sandbox_name,
                "--",
                "/bin/sh",
                "-c",
                instruction.command,
            )
        )
        return tuple(argv)

    def agent_probe_argv(self, executable: str) -> tuple[str, ...] | None:
        """Probe the exact selected built-in agent before any workload."""

        if self.agent_payload is None:
            return None
        return (
            executable,
            "exec",
            "--quiet",
            "--stream",
            "--timeout",
            "10s",
            self.sandbox_name,
            "--",
            self.agent_payload.executable,
            "--version",
        )

    def agent_payload_refresh_argv(
        self, executable: str
    ) -> tuple[str, ...] | None:
        """Copy a changed host payload into an explicitly selected sandbox."""

        if not self.refresh_agent_payload or self.agent_payload is None:
            return None
        return (
            executable,
            "copy",
            "--quiet",
            self.agent_payload.source,
            f"{self.sandbox_name}:{self.agent_payload.guest_source}",
        )


@dataclass(frozen=True)
class MicrosandboxDependencies:
    """Fixture seams around host and provider process boundaries."""

    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    git_run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    host_agents: HostAgentDependencies | None = None
    bounded_run: Callable[..., subprocess.CompletedProcess[bytes]] | None = None
    codex_credentials: CodexCredentialDependencies | None = None
    claude_credentials: ClaudeCredentialDependencies | None = None
    opencode: OpenCodeDependencies | None = None
    cached_agents: Callable[..., HostAgentPayload | None] | None = None
    pty_run: PtyRunner | None = None
    host_paste: HostPasteDependencies | None = None
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


def _uses_host_paste_pty(plan: MicrosandboxPlan) -> bool:
    """Match only a real interactive managed agent entrypoint."""

    return (
        plan.agent in {"codex", "claude"}
        and plan.tty
        and bool(plan.command)
        and os.path.basename(plan.command[0]) == plan.agent
    )


def fresh_microsandbox_plan(
    plan: MicrosandboxPlan, *, nonce: str | None = None
) -> MicrosandboxPlan:
    """Give one otherwise-equivalent plan a distinct persistent identity."""

    suffix = secrets.token_hex(4) if nonce is None else nonce
    if not re.fullmatch(r"[a-z0-9]+", suffix):
        raise ValueError("fresh sandbox nonce must be lowercase alphanumeric text")
    identity = hashlib.sha256(
        f"{plan.identity}\0{suffix}".encode("utf-8")
    ).hexdigest()
    project_name = plan.sandbox_name.rsplit("-", 1)[0]
    return replace(
        plan,
        sandbox_name=f"{project_name}-{suffix}",
        identity=identity,
    )


def _named_sandbox_exec_guidance(
    plan: MicrosandboxPlan,
    selector: str,
) -> str:
    """Keep an explicit sandbox selection while bypassing managed-run reuse."""

    command = shlex.join(("sbx", "exec", selector, "--", *plan.command))
    return (
        f"run `{command}` to execute the requested command in that sandbox"
    )


def _fresh_agent_sandbox_guidance(plan: MicrosandboxPlan) -> str:
    """Explain how to use the current host agent without replacing the selection."""

    command = shlex.join(("sbx", "--new", *plan.command))
    return f"run `{command}` to create a sandbox with the current host toolchain"


def _refreshed_host_agent_payload(
    payload: HostAgentPayload,
) -> HostAgentPayload:
    """Relocate a host payload to a persistent, root-owned guest path."""

    destination = (
        f"{_REFRESHED_HOST_AGENT_ROOT}/"
        f"{payload.agent}-{payload.fingerprint}"
    )
    if payload.directory:
        relative_executable = posixpath.relpath(
            payload.executable, payload.guest_source
        )
        if relative_executable == ".." or relative_executable.startswith("../"):
            raise ValueError("host agent executable escapes its payload")
        executable = posixpath.join(destination, relative_executable)
    else:
        executable = destination
    return replace(
        payload,
        guest_source=destination,
        executable=executable,
    )


def _normalized_provider_names(
    records: Sequence[Mapping[str, object]],
    *,
    name_fragment: str | None,
) -> list[tuple[Mapping[str, object], SandboxRecord]]:
    """Normalize provider names, then apply an optional neutral fragment."""

    normalized = [
        (item, SandboxRecord(name))
        for item in records
        if isinstance((name := item.get("name")), str)
    ]
    if name_fragment is None:
        return normalized
    return [
        (item, record)
        for item, record in normalized
        if name_fragment in record.name
    ]


def session_sandbox_inventory(
    *,
    executable: str,
    environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
    workspace_modes: Sequence[str] | None = None,
) -> tuple[SandboxRecord, ...]:
    """Return managed sandbox identities needed by provider-neutral selection."""

    run = (dependencies or MicrosandboxDependencies()).run
    invocation_facts = facts or MicrosandboxInvocationFacts()
    listed = _invocation_inventory(
        run, executable, environment, invocation_facts
    )
    records: list[SandboxRecord] = []
    for item in listed:
        name = item.get("name")
        if not isinstance(name, str):
            continue
        inspected = _invocation_inspection(
            run,
            executable,
            environment,
            name,
            invocation_facts,
            operation="inspect sandbox",
        )
        active = _inspection_config(inspected) if isinstance(inspected, dict) else None
        labels = active.get("labels") if isinstance(active, dict) else None
        if not isinstance(labels, dict) or labels.get(_MANAGED_LABEL) != "true":
            continue
        if (
            workspace_modes is not None
            and labels.get(WORKSPACE_MODE_LABEL) not in workspace_modes
        ):
            continue
        launch_directory = labels.get(_HOST_CWD_LABEL)
        records.append(
            SandboxRecord(
                name,
                (
                    launch_directory
                    if isinstance(launch_directory, str)
                    and os.path.isabs(launch_directory)
                    else None
                ),
                session_runtime_active=(
                    isinstance(inspected, dict)
                    and inspected.get("status") == "Running"
                ),
            )
        )
    return tuple(records)


def _invocation_inventory(
    run,
    executable: str,
    environment: Mapping[str, str],
    facts: MicrosandboxInvocationFacts,
) -> tuple[Mapping[str, object], ...]:
    if facts._inventory is not None:
        return facts._inventory
    listed = _capture_json_command(
        run,
        (executable, "list", "--format", "json"),
        environment,
        "list sandboxes",
    )
    if not isinstance(listed, list) or any(
        not isinstance(item, dict) for item in listed
    ):
        raise _failure("Microsandbox list JSON is not an array of objects")
    facts._inventory = tuple(listed)
    return facts._inventory


def _invocation_inspection(
    run,
    executable: str,
    environment: Mapping[str, str],
    name: str,
    facts: MicrosandboxInvocationFacts,
    *,
    operation: str = "inspect sandbox",
) -> Mapping[str, object]:
    cached = facts._inspections.get(name)
    if cached is not None:
        return cached
    inspected = _capture_json_command(
        run,
        (executable, "inspect", "--format", "json", name),
        environment,
        operation,
    )
    if not isinstance(inspected, dict):
        raise _failure("Microsandbox inspect JSON is not an object")
    facts._inspections[name] = inspected
    return inspected


def recorded_agent_kind(
    name: str,
    *,
    executable: str,
    environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
) -> str | None:
    """Return one existing sandbox's recorded sbx.agent-kind label, if any.

    Lets a bare selector-only reconnect (no template/agent re-specified on
    the command line) re-derive which built-in agent to relaunch from the
    sandbox's own recorded identity, the same source select_microsandbox_plan
    already trusts to reconstruct the host-agent payload.
    """

    run = (dependencies or MicrosandboxDependencies()).run
    invocation_facts = facts or MicrosandboxInvocationFacts()
    try:
        inspected = _invocation_inspection(
            run,
            executable,
            environment,
            name,
            invocation_facts,
            operation="inspect selected sandbox",
        )
    except InfrastructureFailure:
        return None
    config = _inspection_config(inspected) if isinstance(inspected, dict) else None
    labels = config.get("labels") if isinstance(config, dict) else None
    kind = labels.get(_AGENT_KIND_LABEL) if isinstance(labels, dict) else None
    return kind if isinstance(kind, str) and kind else None


def select_microsandbox_plan(
    plan: MicrosandboxPlan,
    *,
    selector: str | None,
    force_workspace_mode: bool = False,
    reuse_pre_git_live_workspace: bool = False,
    reuse_selected_configuration: bool = False,
    executable: str,
    environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
    reconcile_session: Callable[[str], ReconciliationResult] | None = None,
    _force_discovery: bool = False,
) -> tuple[MicrosandboxPlan, bool]:
    """Select one reusable managed sandbox, preferring the launch workspace."""

    run = (dependencies or MicrosandboxDependencies()).run
    invocation_facts = facts or MicrosandboxInvocationFacts()
    normalized_selector = (
        normalize_sandbox_selector(
            selector,
            current_directory=plan.host_cwd,
        )
        if selector is not None
        else None
    )
    name_fragment = (
        normalized_selector.value
        if normalized_selector is not None
        and normalized_selector.kind is SandboxSelectorKind.NAME
        and normalized_selector.value
        else None
    )
    candidates: list[tuple[Mapping[str, object], Mapping[str, object]]] = []
    selection_record_used = False
    selection_record = (
        _read_selection_record(plan)
        if selector is None and not _force_discovery
        else None
    )
    invocation_facts._selection_record = selection_record
    recorded_name = (
        selection_record.sandbox_name
        if selection_record is not None
        else None
    )
    exact_name = recorded_name
    exact_failure: InfrastructureFailure | None = None
    if exact_name is not None and not _force_discovery:
        try:
            inspected = _invocation_inspection(
                run,
                executable,
                environment,
                exact_name,
                invocation_facts,
                operation="inspect selected sandbox",
            )
        except InfrastructureFailure as error:
            inspected = None
            exact_failure = error
        config = (
            _inspection_config(inspected)
            if isinstance(inspected, dict)
            else None
        )
        labels = config.get("labels") if isinstance(config, dict) else None
        if (
            isinstance(labels, dict)
            and labels.get(_MANAGED_LABEL) == "true"
            and _SAFE_SELECTION_NAME.fullmatch(exact_name) is not None
            and all(
                isinstance(labels.get(key), str) and labels.get(key)
                for key in (_IDENTITY_LABEL, _CWD_LABEL, _HOST_CWD_LABEL)
            )
        ):
            candidates.append(({"name": exact_name}, labels))
            selection_record_used = recorded_name == exact_name
        elif recorded_name is not None:
            recorded_name = None
            invocation_facts._selection_record = None

    if not candidates:
        listed = _invocation_inventory(
            run, executable, environment, invocation_facts
        )
        if exact_failure is not None and any(
            record.get("name") == exact_name for record in listed
        ):
            raise exact_failure
        inspection_scope = _normalized_provider_names(
            listed,
            name_fragment=name_fragment,
        )
        for record, _neutral_record in inspection_scope:
            name = record["name"]
            inspected = _invocation_inspection(
                run,
                executable,
                environment,
                name,
                invocation_facts,
            )
            config = (
                _inspection_config(inspected)
                if isinstance(inspected, dict)
                else None
            )
            labels = config.get("labels") if isinstance(config, dict) else None
            if (
                isinstance(labels, dict)
                and labels.get(_MANAGED_LABEL) == "true"
            ):
                candidates.append((record, labels))

    if selector is not None:
        neutral_candidates = tuple(
            (
                item,
                SandboxRecord(
                    str(item[0]["name"]),
                    (
                        str(item[1][_HOST_CWD_LABEL])
                        if isinstance(item[1].get(_HOST_CWD_LABEL), str)
                        and os.path.isabs(str(item[1][_HOST_CWD_LABEL]))
                        else None
                    ),
                ),
            )
            for item in candidates
        )
        try:
            resolved = resolve_singular_sandbox(
                tuple(record for _item, record in neutral_candidates),
                selector,
                current_directory=plan.host_cwd,
            )
        except SandboxResolutionError as error:
            if error.reason is SandboxResolutionReason.MISSING:
                raise _failure(
                    f"No managed sandbox matches selector {selector!r}"
                ) from error
            names = ", ".join(
                sanitize_session_display(name) for name in error.candidates
            )
            raise _failure(
                f"Sandbox selector {selector!r} is ambiguous: {names}"
            ) from error
        selection_scope = [
            item
            for item, record in neutral_candidates
            if record is resolved
        ]
        if len(selection_scope) != 1:
            names = ", ".join(
                sanitize_session_display(str(item[0].get("name")))
                for item in selection_scope
            )
            raise _failure(
                f"Sandbox selector {selector!r} is ambiguous: {names}"
            )
    else:
        selection_scope = candidates

    if (selector is None or not reuse_selected_configuration) and (
        plan.image_manifest_digest is not None or plan.docker_capable is True
    ):
        requested_docker_identity = {
            name: value
            for name, value in plan.docker_identity_labels()
            if name in {
                _DOCKER_SCHEMA_LABEL,
                _ROOT_SIZE_LABEL,
                _DOCKER_EFFECTIVE_LABEL,
                _DOCKER_SIZE_LABEL,
            }
        }
        docker_candidates = [
            item
            for item in selection_scope
            if {
                name: item[1].get(name)
                for name in requested_docker_identity
            }
            == requested_docker_identity
        ]
        if selector is not None and selection_scope and not docker_candidates:
            raise _failure(
                f"Sandbox selector {selector!r} matches a different Docker "
                "storage policy; create a matching sandbox "
                "or use 'sbx exec' for the selected sandbox"
            )
        selection_scope = docker_candidates

    if selector is not None and reuse_selected_configuration:
        if len(selection_scope) != 1:
            raise _failure(f"Sandbox selector {selector!r} is ambiguous")
        selected_labels = selection_scope[0][1]
        selected_identity = selected_labels.get(_IDENTITY_LABEL)
        if not isinstance(selected_identity, str) or not selected_identity:
            raise _failure(
                f"Managed sandbox {selector!r} has incomplete identity labels"
            )
        plan = _with_selected_docker_identity(
            plan, selected_labels, identity=selected_identity
        )
        if plan.agent is None:
            # A plain reconnect inherits the existing credential mode. Keep
            # it in the plan so provider version checks and the final inspect
            # still enforce the selected boundary before a stopped VM boots.
            codex = _codex_credential_boundary_labels(selected_labels)
            claude = _claude_credential_boundary_labels(selected_labels)
            direct = _claude_direct_credentials_label(selected_labels)
            if (
                any(value is not None and value[1] == "invalid" for value in (codex, claude))
                or direct is None
                or sum(bool(value) for value in (codex, claude, direct)) > 1
            ):
                raise _failure(
                    f"Sandbox selector {selector!r} has incompatible credential labels"
                )
            plan = replace(
                plan,
                codex_credential_boundary=codex,
                claude_credential_boundary=claude,
                claude_direct_credentials=direct,
            )
        plan = replace(plan, reuse_existing_configuration=True)
        if plan.agent_payload is None:
            # A selector-only reconnect (no template/agent re-specified on the
            # command line) never resolves a host-agent payload through the
            # ordinary template path. Without one, `agent_probe_argv` stays
            # None and the existing readiness probe that would catch a stale
            # or missing host-agent mount never runs. Reconstruct it from the
            # sandbox's own recorded identity so that probe (and its existing,
            # non-destructive stopped-sandbox recovery) applies here too.
            recorded_kind = selected_labels.get(_AGENT_KIND_LABEL)
            recorded_mode = selected_labels.get(_AGENT_MODE_LABEL)
            if recorded_mode == "local" and recorded_kind in {"codex", "claude"}:
                payload = resolve_host_agent(
                    recorded_kind,
                    environment=environment,
                    dependencies=(
                        dependencies.host_agents
                        if dependencies is not None
                        else None
                    ),
                )
                if payload is not None:
                    plan = replace(
                        plan,
                        agent=recorded_kind,
                        agent_payload=payload,
                        agent_compatibility=payload.compatibility,
                    )

    boundary_candidates = [
        item
        for item in selection_scope
        if _codex_credential_boundary_labels(item[1]) == plan.codex_credential_boundary
    ]
    if selector is not None and selection_scope and not boundary_candidates:
        raise _failure(
            f"Sandbox selector {selector!r} matches a different Codex "
            "credential boundary; "
            f"{_named_sandbox_exec_guidance(plan, selector)}"
        )
    selection_scope = boundary_candidates

    claude_boundary_candidates = [
        item
        for item in selection_scope
        if _claude_credential_boundary_labels(item[1]) == plan.claude_credential_boundary
    ]
    if (
        selector is not None
        and selection_scope
        and not claude_boundary_candidates
    ):
        raise _failure(
            f"Sandbox selector {selector!r} matches a different Claude "
            "credential boundary; "
            f"{_named_sandbox_exec_guidance(plan, selector)}"
        )
    selection_scope = claude_boundary_candidates

    claude_direct_candidates = [
        item
        for item in selection_scope
        if _claude_direct_credentials_label(item[1]) == plan.claude_direct_credentials
    ]
    if selector is not None and selection_scope and not claude_direct_candidates:
        raise _failure(
            f"Sandbox selector {selector!r} matches a different Claude direct "
            "credential mode; "
            f"{_named_sandbox_exec_guidance(plan, selector)}"
        )
    selection_scope = claude_direct_candidates

    requested_agent = None if plan.reuse_existing_configuration else plan.agent_compatibility
    agent_candidates = [
        item
        for item in selection_scope
        if plan.reuse_existing_configuration
        or (
            (_agent_compatibility_labels(item[1]) or (None, None, None))[:2]
            == (requested_agent or (None, None, None))[:2]
        )
    ]
    if selector is not None and selection_scope and not agent_candidates:
        candidate_kind = selection_scope[0][1].get(_AGENT_KIND_LABEL)
        requested_kind = requested_agent[0] if requested_agent is not None else None
        if candidate_kind == requested_kind and requested_kind is not None:
            raise _failure(
                f"Sandbox selector {selector!r} has a different "
                f"{requested_kind.capitalize()} toolchain mode; "
                f"{_fresh_agent_sandbox_guidance(plan)}"
            )
        raise _failure(
            f"Sandbox selector {selector!r} matches a different agent "
            f"toolchain; {_fresh_agent_sandbox_guidance(plan)}"
        )
    candidates = agent_candidates

    requested_mode = (
        plan.workspace_policy.mode.value
        if plan.workspace_policy is not None
        else None
    )
    if plan.reuse_existing_configuration:
        requested_mode = None
    pre_git_live_mode = (
        WorkspaceMode.LIVE_NON_GIT.value
        if reuse_pre_git_live_workspace
        and requested_mode == WorkspaceMode.LIVE_GIT.value
        else None
    )
    mode_candidates = [
        item
        for item in candidates
        if requested_mode is None
        or item[1].get(WORKSPACE_MODE_LABEL) == requested_mode
        or (
            pre_git_live_mode is not None
            and item[1].get(WORKSPACE_MODE_LABEL) == pre_git_live_mode
        )
    ]
    if (
        selector is not None
        and candidates
        and not mode_candidates
        and not force_workspace_mode
    ):
        matched_modes = sorted(
            {str(item[1].get(WORKSPACE_MODE_LABEL)) for item in candidates}
        )
        stored = ", ".join(repr(mode) for mode in matched_modes)
        raise _failure(
            f"Sandbox selector {selector!r} has workspace mode {stored}, but "
            f"this launch requests {requested_mode!r}; retry with --force to "
            "use the sandbox's existing workspace configuration"
        )
    if mode_candidates or not force_workspace_mode:
        candidates = mode_candidates

    if reuse_selected_configuration:
        stable_candidates = candidates
        legacy_candidates = []
    else:
        reuse_identities = (
            plan.docker_reuse_identities
            if plan.reuse_identity in plan.docker_reuse_identities
            else (plan.reuse_identity,)
        )
        force_reuse_identities = (
            plan.docker_force_reuse_identities
            if plan.force_reuse_identity in plan.docker_force_reuse_identities
            else (plan.force_reuse_identity,)
        )
        stable_candidates = [
            item
            for item in candidates
            if item[1].get(_REUSE_SCHEMA_LABEL) == _REUSE_SCHEMA_VERSION
            and (
                item[1].get(_REUSE_IDENTITY_LABEL)
                in reuse_identities
                or (
                    (
                        force_workspace_mode
                        or (
                            pre_git_live_mode is not None
                            and item[1].get(WORKSPACE_MODE_LABEL)
                            == pre_git_live_mode
                        )
                    )
                    and item[1].get(_FORCE_REUSE_IDENTITY_LABEL)
                    in force_reuse_identities
                )
            )
        ]
        legacy_candidates = [
            item for item in candidates if item[1].get(_REUSE_SCHEMA_LABEL) is None
        ]
    if selector is not None and candidates and not (
        stable_candidates or legacy_candidates
    ):
        raise _failure(
            f"Sandbox selector {selector!r} matches a different stable reuse "
            "configuration; create a matching sandbox or use 'sbx exec' for "
            "the selected sandbox"
        )
    candidates = stable_candidates or legacy_candidates

    selected: tuple[Mapping[str, object], Mapping[str, object]] | None = None
    if selector is None:
        workspace = [
            item for item in candidates if item[1].get(_HOST_CWD_LABEL) == plan.host_cwd
        ]
        if workspace:
            selected = max(workspace, key=lambda item: _sandbox_created_at(item[0]))
    else:
        assert len(candidates) == 1
        selected = candidates[0]

    if selected is None:
        if selection_record_used:
            return select_microsandbox_plan(
                plan,
                selector=None,
                force_workspace_mode=force_workspace_mode,
                reuse_pre_git_live_workspace=reuse_pre_git_live_workspace,
                executable=executable,
                environment=environment,
                dependencies=dependencies,
                facts=invocation_facts,
                reconcile_session=reconcile_session,
                _force_discovery=True,
            )
        return plan, False

    record, labels = selected
    name = record.get("name")
    identity = labels.get(_IDENTITY_LABEL)
    guest_cwd = labels.get(_CWD_LABEL)
    host_cwd = labels.get(_HOST_CWD_LABEL)
    if not all(isinstance(value, str) and value for value in (name, identity, guest_cwd, host_cwd)):
        raise _failure(f"Managed sandbox {name!r} has incomplete identity labels")
    if reconcile_session is not None:
        result = reconcile_session(name)
        if not isinstance(result, ReconciliationResult):
            raise _failure("session reconciliation returned an invalid result")
    recorded_agent = _agent_compatibility_labels(labels)
    payload = plan.agent_payload
    if (
        payload is not None
        and re.fullmatch(r"[0-9a-f]{64}", payload.fingerprint)
        and recorded_agent is not None
        and recorded_agent[:2] == (payload.agent, "local")
        and re.fullmatch(r"[0-9a-f]{64}", recorded_agent[2])
        and recorded_agent[2] != payload.fingerprint
    ):
        refreshed_payload = _refreshed_host_agent_payload(payload)
        command = plan.command
        if command and command[0] in {payload.agent, payload.executable}:
            command = (refreshed_payload.executable, *command[1:])
        plan = replace(
            plan,
            command=command,
            agent=payload.agent,
            agent_payload=refreshed_payload,
            agent_compatibility=refreshed_payload.compatibility,
            refresh_agent_payload=True,
        )
    selected_plan = _selected_runtime_plan(plan, labels)
    selected_mode = labels.get(WORKSPACE_MODE_LABEL)
    if (
        (
            force_workspace_mode
            or (
                pre_git_live_mode is not None
                and selected_mode == pre_git_live_mode
            )
        )
        and selected_mode != requested_mode
        and plan.workspace_policy is not None
    ):
        try:
            authoritative_mode = WorkspaceMode(selected_mode)
        except (TypeError, ValueError) as error:
            raise _failure(
                f"Managed sandbox {name!r} has an unknown workspace mode"
            ) from error
        selected_plan = replace(
            selected_plan,
            workspace_policy=replace(
                plan.workspace_policy,
                mode=authoritative_mode,
            ),
        )
    if name == selected_plan.sandbox_name and identity == selected_plan.identity:
        result = selected_plan
    else:
        result = replace(
            selected_plan,
            sandbox_name=name,
            identity=identity,
            cwd=guest_cwd,
            host_cwd=host_cwd,
            masks=(),
            workspace_parent_ownership=None,
            template=None,
            template_selector=None,
        )
    if selector is None and not selection_record_used:
        invocation_facts._selection_record = _write_selection_record(plan, name)
    return result, True


def _selected_runtime_plan(
    plan: MicrosandboxPlan,
    labels: Mapping[str, object],
) -> MicrosandboxPlan:
    """Restore creation-time facts needed by the existing reuse probes."""

    effective = labels.get(_DOCKER_EFFECTIVE_LABEL)
    docker_capable = (
        True
        if effective == "on"
        else False
        if effective == "off"
        else plan.docker_capable
    )
    stored_init = labels.get(_DOCKER_INIT_LABEL)
    init = (
        None
        if stored_init == "none"
        else stored_init
        if isinstance(stored_init, str) and stored_init
        else plan.init
    )
    stored_init_arguments = labels.get(_DOCKER_INIT_ARGUMENTS_LABEL)
    try:
        decoded_init_arguments = json.loads(stored_init_arguments)
    except (TypeError, json.JSONDecodeError):
        decoded_init_arguments = None
    init_arguments = (
        tuple(decoded_init_arguments)
        if isinstance(decoded_init_arguments, list)
        and all(isinstance(argument, str) and "\x00" not in argument for argument in decoded_init_arguments)
        else plan.init_arguments
    )
    stored_source = labels.get(_DOCKER_INIT_SOURCE_LABEL)
    try:
        init_source = DockerInitSource(stored_source)
    except (TypeError, ValueError):
        init_source = plan.init_source
    stored_docker_label = labels.get(_DOCKER_OCI_LABEL_OUTCOME)
    try:
        docker_label = DockerLabelOutcome(stored_docker_label)
    except (TypeError, ValueError):
        docker_label = plan.docker_label
    manifest = labels.get(_IMAGE_MANIFEST_LABEL)
    image_manifest_digest = (
        manifest
        if isinstance(manifest, str) and _MANIFEST_DIGEST.fullmatch(manifest)
        else plan.image_manifest_digest
    )
    selected_revision = labels.get(_PREPARATION_REVISION_LABEL)
    if not (
        isinstance(selected_revision, str)
        and re.fullmatch(r"[0-9a-f]{64}", selected_revision)
    ):
        selected_revision = None
    creation_label = labels.get(_CREATION_LABEL)
    if not (
        isinstance(creation_label, str)
        and re.fullmatch(r"[0-9a-f]{32}", creation_label)
    ):
        creation_label = None
    return replace(
        plan,
        docker_capable=docker_capable,
        init=init,
        init_arguments=init_arguments,
        init_source=init_source,
        docker_label=docker_label,
        image_manifest_digest=image_manifest_digest,
        selected_preparation_revision=selected_revision,
        creation_label=creation_label,
    )


@dataclass(frozen=True)
class _CompletedPreparationRecord:
    identity: str
    creation_label: str
    preparation_revision: str

    @classmethod
    def parse(cls, document: object) -> _CompletedPreparationRecord | None:
        if not isinstance(document, dict) or set(document) != {
            "identity",
            "creation_label",
            "preparation_revision",
        }:
            return None
        identity = document.get("identity")
        creation_label = document.get("creation_label")
        revision = document.get("preparation_revision")
        if not (
            isinstance(identity, str)
            and re.fullmatch(r"[0-9a-f]{64}", identity)
            and isinstance(creation_label, str)
            and re.fullmatch(r"[0-9a-f]{32}", creation_label)
            and isinstance(revision, str)
            and re.fullmatch(r"[0-9a-f]{64}", revision)
        ):
            return None
        return cls(identity, creation_label, revision)

    def matches(self, plan: MicrosandboxPlan) -> bool:
        revision = (
            plan.selected_preparation_revision
            if plan.selected_preparation_revision is not None
            else plan.preparation_revision
        )
        return (
            self.identity == plan.identity
            and self.creation_label == plan.creation_label
            and self.preparation_revision == revision
        )

    def document(self) -> dict[str, str]:
        return {
            "identity": self.identity,
            "creation_label": self.creation_label,
            "preparation_revision": self.preparation_revision,
        }


@dataclass(frozen=True)
class _SelectionRecord:
    sandbox_name: str
    completed_preparation: _CompletedPreparationRecord | None = None


def _selection_record_path(plan: MicrosandboxPlan) -> str | None:
    if plan.state_root is None or not re.fullmatch(
        r"[0-9a-f]{64}", plan.reuse_identity
    ):
        return None
    return os.path.join(
        plan.state_root,
        "selections",
        f"{plan.reuse_identity}.json",
    )


def _read_selection_record(plan: MicrosandboxPlan) -> _SelectionRecord | None:
    path = _selection_record_path(plan)
    if path is None:
        return None
    try:
        with open(path, "rb") as stream:
            payload = stream.read(_SELECTION_RECORD_LIMIT + 1)
    except (OSError, ValueError):
        return None
    if len(payload) > _SELECTION_RECORD_LIMIT:
        return None
    try:
        document = json.loads(payload)
    except (UnicodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(document, dict)
        or set(document)
        != {
            "schema",
            "reuse_identity",
            "sandbox_name",
            "completed_preparation",
        }
        or document.get("schema") != _SELECTION_RECORD_SCHEMA
        or document.get("reuse_identity") != plan.reuse_identity
    ):
        return None
    name = document.get("sandbox_name")
    if not (
        isinstance(name, str) and _SAFE_SELECTION_NAME.fullmatch(name)
    ):
        return None
    completed_document = document.get("completed_preparation")
    completed = (
        None
        if completed_document is None
        else _CompletedPreparationRecord.parse(completed_document)
    )
    if completed_document is not None and completed is None:
        return None
    return _SelectionRecord(name, completed)


def _write_selection_record(
    plan: MicrosandboxPlan,
    name: str,
    *,
    completed: _CompletedPreparationRecord | None = None,
) -> _SelectionRecord | None:
    path = _selection_record_path(plan)
    if path is None or _SAFE_SELECTION_NAME.fullmatch(name) is None:
        return None
    temporary: str | None = None
    try:
        initialize_state_layout(StateLayout(plan.state_root))
        directory = os.path.dirname(path)
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
        metadata = os.lstat(directory)
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or stat.S_ISLNK(metadata.st_mode)
            or (os.name != "nt" and (
                metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) & 0o077
            ))
            or (os.name == "nt" and metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        ):
            return None
        descriptor, temporary = tempfile.mkstemp(
            prefix=".selection-", suffix=".tmp", dir=directory
        )
        document = {
            "schema": _SELECTION_RECORD_SCHEMA,
            "reuse_identity": plan.reuse_identity,
            "sandbox_name": name,
            "completed_preparation": (
                completed.document() if completed is not None else None
            ),
        }
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(document, output, sort_keys=True, separators=(",", ":"))
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError):
        return None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return _SelectionRecord(name, completed)


def _publish_completed_preparation(
    plan: MicrosandboxPlan,
    facts: MicrosandboxInvocationFacts,
) -> None:
    revision = (
        plan.selected_preparation_revision
        if plan.selected_preparation_revision is not None
        else plan.preparation_revision
    )
    if not (
        isinstance(plan.creation_label, str)
        and re.fullmatch(r"[0-9a-f]{32}", plan.creation_label)
        and isinstance(revision, str)
        and re.fullmatch(r"[0-9a-f]{64}", revision)
    ):
        return
    completed = _CompletedPreparationRecord(
        plan.identity,
        plan.creation_label,
        revision,
    )
    record = _write_selection_record(
        plan,
        plan.sandbox_name,
        completed=completed,
    )
    if record is not None:
        facts._selection_record = record


def _with_selected_docker_identity(
    plan: MicrosandboxPlan,
    labels: Mapping[str, object],
    *,
    identity: str,
) -> MicrosandboxPlan:
    """Use a named sandbox's recorded Docker identity for reuse.

    An explicit selector is an instruction to reuse that managed sandbox. Its
    Docker volume, image digest, and init are therefore authoritative, while
    credential-boundary and agent compatibility checks remain separate.
    """

    if labels.get(_DOCKER_SCHEMA_LABEL) != _DOCKER_SCHEMA_VERSION:
        return plan

    def required(name: str) -> str:
        value = labels.get(name)
        if not isinstance(value, str) or not value:
            raise _failure(
                f"Managed sandbox {plan.sandbox_name!r} has incomplete Docker identity labels"
            )
        return value

    effective = required(_DOCKER_EFFECTIVE_LABEL)
    docker_capable = {"on": True, "off": False, "unresolved": None}.get(effective)
    if effective not in {"on", "off", "unresolved"}:
        raise _failure(
            f"Managed sandbox {plan.sandbox_name!r} has an invalid Docker identity"
        )
    manifest = required(_IMAGE_MANIFEST_LABEL)
    if manifest != "unresolved" and _MANIFEST_DIGEST.fullmatch(manifest) is None:
        raise _failure(
            f"Managed sandbox {plan.sandbox_name!r} has an invalid Docker identity"
        )
    init = required(_DOCKER_INIT_LABEL)
    init_arguments_value = required(_DOCKER_INIT_ARGUMENTS_LABEL)
    try:
        init_arguments = json.loads(init_arguments_value)
        if not (
            isinstance(init_arguments, list)
            and all(
                isinstance(argument, str) and "\x00" not in argument
                for argument in init_arguments
            )
        ):
            raise ValueError("invalid init arguments")
        selected = replace(
            plan,
            identity=identity,
            root_size=required(_ROOT_SIZE_LABEL),
            docker_mode=DockerMode(required(_DOCKER_REQUEST_LABEL)),
            docker_capable=docker_capable,
            docker_size=required(_DOCKER_SIZE_LABEL),
            init=None if init == "none" else init,
            init_arguments=tuple(init_arguments),
            init_source=DockerInitSource(required(_DOCKER_INIT_SOURCE_LABEL)),
            image_manifest_digest=None if manifest == "unresolved" else manifest,
            docker_label=DockerLabelOutcome(required(_DOCKER_OCI_LABEL_OUTCOME)),
        )
    except ValueError as error:
        raise _failure(
            f"Managed sandbox {plan.sandbox_name!r} has an invalid Docker identity"
        ) from error
    expected = dict(selected.docker_identity_labels())
    actual = {name: labels.get(name) for name in expected}
    if actual != expected:
        raise _failure(
            f"Managed sandbox {plan.sandbox_name!r} has an inconsistent Docker identity"
        )
    return selected


def replace_microsandbox_for_refresh(
    selected: MicrosandboxPlan,
    replacement: MicrosandboxPlan,
    *,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    dependencies: MicrosandboxDependencies | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
) -> MicrosandboxPlan:
    """Safely remove one stale selection before recreating its exact name."""

    name = selected.sandbox_name
    outcome = _execute_lifecycle_operation(
        "rm",
        ("rm", name),
        (name,),
        force=False,
        run=(dependencies or MicrosandboxDependencies()).run,
        executable=executable,
        environment=environment,
        hooks=hooks,
    )
    if outcome.exit_code != 0:
        raise _failure(
            f"Could not replace Microsandbox {name!r} after refresh removal"
        )
    if facts is not None:
        facts.invalidate_sandbox(name)
    return replace(replacement, sandbox_name=name)


def _agent_compatibility_labels(
    labels: Mapping[str, object],
) -> tuple[str, str, str] | None:
    values = (
        labels.get(_AGENT_KIND_LABEL),
        labels.get(_AGENT_MODE_LABEL),
        labels.get(_AGENT_PAYLOAD_LABEL),
    )
    version = labels.get(_AGENT_COMPATIBILITY_VERSION_LABEL)
    if values == (None, None, None) and version is None:
        return None
    if (
        version == _AGENT_COMPATIBILITY_VERSION
        and all(isinstance(value, str) and value for value in values)
    ):
        kind, mode, fingerprint = values
        return kind, mode, fingerprint
    return ("", "invalid", "")


def _codex_credential_boundary_labels(
    labels: Mapping[str, object],
) -> tuple[str, str, str] | None:
    values = (
        labels.get(_CODEX_BOUNDARY_SCHEMA_LABEL),
        labels.get(_CODEX_AUTH_MODE_LABEL),
        labels.get(_CODEX_ACCOUNT_ID_LABEL),
    )
    if values == (None, None, None):
        return None
    if (
        (
            values[:2] == (_CODEX_API_KEY_BOUNDARY_SCHEMA, "api-key")
            or values[:2] == (_OAUTH_BOUNDARY_SCHEMA, "oauth")
        )
        and isinstance(values[2], str)
        and bool(values[2])
    ):
        schema, auth_mode, account_identity = values
        return schema, auth_mode, account_identity
    return ("", "invalid", "")


def _claude_credential_boundary_labels(
    labels: Mapping[str, object],
) -> tuple[str, str, str] | None:
    values = (
        labels.get(_CLAUDE_BOUNDARY_SCHEMA_LABEL),
        labels.get(_CLAUDE_AUTH_MODE_LABEL),
        labels.get(_CLAUDE_ACCOUNT_ID_LABEL),
    )
    if values == (None, None, None):
        return None
    if (
        values[:2] == (_OAUTH_BOUNDARY_SCHEMA, "oauth")
        and isinstance(values[2], str)
        and bool(values[2])
    ):
        schema, auth_mode, account_identity = values
        return schema, auth_mode, account_identity
    return ("", "invalid", "")


def _claude_direct_credentials_label(
    labels: Mapping[str, object],
) -> bool | None:
    value = labels.get(_CLAUDE_DIRECT_CREDENTIALS_LABEL)
    if value is None:
        return False
    if value == "true":
        return True
    return None


def _sandbox_created_at(record: Mapping[str, object]) -> datetime:
    value = record.get("created_at")
    if not isinstance(value, str):
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _capture_json_command(run, argv, environment, operation):
    try:
        completed = run(
            argv,
            env=environment,
            check=False,
            capture_output=True,
            **_TEXT_MODE,
        )
    except (OSError, ValueError) as error:
        raise _failure(f"Could not {operation}: {error}") from error
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown error").strip()
        raise _failure(f"Could not {operation}: {detail}")
    try:
        return json.loads(completed.stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise _failure(f"Microsandbox returned invalid JSON while trying to {operation}") from error


@dataclass(frozen=True)
class MicrosandboxWorkspaceHooks:
    """Host-state callbacks around creation and reuse.

    The adapter knows only labels and lifecycle moments; Git state ownership
    remains in ``git_return``.
    """

    before_create: Callable[
        [Sequence[Mapping[str, object]]], Sequence[tuple[str, str]]
    ]
    validate_created: Callable[
        [Callable[[Sequence[str], str], subprocess.CompletedProcess[str]]], None
    ]
    validate_reuse: Callable[[Mapping[str, object]], None]
    creation_failed: Callable[[], None]


@dataclass(frozen=True)
class MicrosandboxLifecycleHooks:
    """Opaque isolated-workspace callbacks at provider lifecycle boundaries."""

    load_isolated: Callable[[str, Mapping[str, object]], object | None]
    worktree_is_clean: Callable[[object], bool]
    synchronization_lock: Callable[[object], AbstractContextManager[None]]
    same_generation: Callable[[object, object], bool]
    synchronize_locked: Callable[[object], DirectSyncResult]
    synchronize_inbound_locked: Callable[
        [object, GuestSyncOperations], InboundSyncResult
    ]
    report_sync: Callable[[str, DirectSyncResult], None]
    report_explicit_sync: Callable[[str, MicrosandboxSyncOutcome], None]
    report_stale_snapshot: Callable[[str, object], None]
    removed: Callable[[object, object], None]
    acquire_workload: Callable[[str], object]
    acquire_removal_admission: Callable[[str], object]
    try_acquire_workload_exclusive: Callable[[str], object | None]
    acquire_workload_exclusive: Callable[[str], object]
    removal_is_pending: Callable[[str], bool]
    release_lock: Callable[[object], None]
    revalidate_isolated: Callable[
        [str, Mapping[str, object]], object | None
    ] | None = None
    report_explicit_sync_failure: Callable[
        [str, InfrastructureFailure], None
    ] = lambda _name, _error: None
    run_sync_hooks_locked: Callable[
        [object, str, Sequence[str]],
        SyncHooksOutcome,
    ] = lambda _isolated, _reason, _exposures: SyncHooksOutcome()
    session_inventory: Callable[[str], ReconciliationResult] | None = None
    terminate_session: Callable[
        [str, SessionId], TerminalConnectionOutcome
    ] | None = None
    load_session_context: Callable[
        [str, SessionId], SessionHostContext | None
    ] | None = None
    list_session_contexts: Callable[
        [str], tuple[tuple[SessionId, SessionHostContext], ...]
    ] | None = None
    session_context_catalog_nonempty: Callable[[str], bool] | None = None
    mark_session_reconciled: Callable[[str, SessionId], None] | None = None
    mark_session_autostopped: Callable[[str, SessionId], None] | None = None
    acknowledge_session: Callable[[str, SessionId], None] | None = None
    retire_session_context: Callable[[str, SessionId], None] | None = None
    report_session_pending: Callable[[str, str], None] | None = None
    clear_session_contexts: Callable[[str], None] | None = None
    ports_stopped: Callable[[str, Mapping[str, object]], None] | None = None
    ports_removed: Callable[[str, Mapping[str, object]], None] | None = None
    exec_autostop: Callable[[object | None, Mapping[str, object]], bool] = (
        lambda _isolated, _labels: False
    )


@dataclass(frozen=True)
class MicrosandboxInventoryHooks:
    """Typed, read-only evidence callbacks for LibreSBX-owned list output."""

    sessions: Callable[[str], int | None]
    dirty: Callable[[str, str | None, Mapping[str, object]], DirtyState]


@dataclass(frozen=True)
class _InspectedSandbox:
    name: str
    status: str | None
    labels: Mapping[str, object]
    declared_secrets: tuple[tuple[str, str], ...] = ()
    writable_host_exposures: tuple[str, ...] = ()
    mounts: tuple[Mapping[str, object], ...] = ()


class SyncDirectionState(Enum):
    COMPLETED = "completed"
    FAILED = "failed"
    MAY_BE_PARTIAL = "may-be-partial"
    NOT_REQUESTED = "not-requested"
    SKIPPED = "skipped"


_SUCCESSFUL_SYNC_DIRECTIONS = frozenset(
    {
        SyncDirectionState.COMPLETED,
        SyncDirectionState.NOT_REQUESTED,
    }
)


class SyncRuntimeState(Enum):
    RUNNING = "running"
    RESTORED_STOPPED = "restored-stopped"
    UNCERTAIN = "uncertain"


class SyncBlockedReason(Enum):
    LIVE_SESSION = "live-session"
    UNCERTAIN_SESSION = "uncertain-session"
    PENDING_RECONCILIATION = "pending-reconciliation"
    ACTIVE_WORKLOAD = "active-workload"


@dataclass(frozen=True)
class MicrosandboxSyncOutcome:
    """Lossless direction and runtime facts for one explicit live sync."""

    outbound: SyncDirectionState
    inbound: SyncDirectionState
    runtime: SyncRuntimeState
    outbound_result: DirectSyncResult | None = None
    inbound_result: InboundSyncResult | None = None
    outbound_failure_category: str | None = None
    inbound_failure_category: str | None = None
    guest_cleanup_failed: bool = False
    host_cleanup_failed: bool = False
    hook_outcome: SyncHooksOutcome = SyncHooksOutcome()
    lifecycle_failure: MicrosandboxLifecycleSyncFailure | None = None
    blocked_reason: SyncBlockedReason | None = None

    @property
    def succeeded(self) -> bool:
        return (
            self.outbound in _SUCCESSFUL_SYNC_DIRECTIONS
            and self.inbound in _SUCCESSFUL_SYNC_DIRECTIONS
            and self.runtime is not SyncRuntimeState.UNCERTAIN
            and not self.host_cleanup_failed
            and self.hook_outcome.succeeded
            and self.lifecycle_failure is None
        )


@dataclass(frozen=True)
class _CoordinatedSynchronization:
    """One boundary's opaque Git result followed by immutable hook facts."""

    git_result: object
    hook_outcome: SyncHooksOutcome | None


class _SyncHookFailure(InfrastructureFailure):
    """A synchronization-hook failure that preserves its bounded facts."""

    def __init__(self, outcome: SyncHooksOutcome) -> None:
        if outcome.succeeded or outcome.failure is None:
            raise ValueError("sync hook failure requires a failed outcome")
        super().__init__(
            f"Synchronization hook failed: {outcome.failure}",
            stream=OutputStream.STDERR,
        )
        self.outcome = outcome


def _coordinate_synchronization(
    *,
    reason: str,
    isolated: object,
    writable_host_exposures: Sequence[str],
    git_sync: Callable[[], object],
    git_succeeded: Callable[[object], bool] = lambda _result: True,
    hooks: MicrosandboxLifecycleHooks,
) -> _CoordinatedSynchronization:
    """Preserve one boundary's Git callback(s), then run ordered hooks."""

    git_result = git_sync()
    if not git_succeeded(git_result):
        return _CoordinatedSynchronization(git_result, None)
    hook_outcome = hooks.run_sync_hooks_locked(
        isolated,
        reason,
        writable_host_exposures,
    )
    return _CoordinatedSynchronization(git_result, hook_outcome)


@dataclass
class _CoordinatedEffect:
    callback: Callable[[], object]
    consumes_runtime: bool = False
    requires_workload_exclusive: bool = False
    executed: bool = False
    value: object | None = None

    def run(self, recovery: _SessionRecoveryState | None = None) -> None:
        if self.consumes_runtime and recovery is not None:
            recovery.consume_restoration()
        self.value = self.callback()
        self.executed = True


@dataclass
class _SessionRecoveryState:
    """Track one temporary runtime transition across a whole command."""

    original_status: str | None = None
    temporarily_started: bool = False
    restoration_consumed: bool = False

    def consume_restoration(self) -> None:
        """Record the one permitted stop attempt for the current start."""

        if self.temporarily_started:
            self.restoration_consumed = True

    def rearm_restoration(self) -> None:
        """Require restoration after a later successful ordinary start."""

        if self.temporarily_started:
            self.restoration_consumed = False


class _LifecyclePreparationFailure(InfrastructureFailure):
    """A pre-lifecycle synchronization failure with known restoration state."""

    def __init__(
        self,
        primary: InfrastructureFailure | None,
        *,
        runtime_restored: bool,
        restoration_failure: InfrastructureFailure | None = None,
    ) -> None:
        safe_message = _safe_lifecycle_message(primary)
        super().__init__(
            safe_message or "Git synchronization failed.",
            stream=OutputStream.STDERR,
        )
        self.primary = primary
        self.primary_safe_message = safe_message
        self.runtime_restored = runtime_restored
        self.restoration_failure = restoration_failure
        self.hook_outcome = (
            primary.outcome
            if isinstance(primary, _SyncHookFailure)
            else None
        )


class MicrosandboxLifecycleSyncFailure(InfrastructureFailure):
    """Structured synchronization and restoration facts for one boundary."""

    def __init__(
        self,
        reason: str,
        failure: _LifecyclePreparationFailure,
    ) -> None:
        if reason not in {
            "sync",
            "post-run",
            "post-exec",
            "pre-stop",
            "pre-remove",
        }:
            raise ValueError(f"unsupported synchronization reason: {reason!r}")
        if failure.runtime_restored and failure.restoration_failure is not None:
            raise ValueError(
                "a restoration failure requires an unrestored runtime"
            )
        super().__init__(
            "Managed lifecycle synchronization failed.",
            stream=OutputStream.STDERR,
        )
        self.reason = reason
        self.command = {
            "pre-stop": "stop",
            "pre-remove": "rm",
        }.get(reason)
        self.primary = failure.primary
        self.primary_safe_message = failure.primary_safe_message
        self.hook_outcome = failure.hook_outcome
        self.runtime_restored = failure.runtime_restored
        self.restoration_failure = failure.restoration_failure


_SYNC_HOOK_DIAGNOSTIC_DISPLAY_LIMIT = 240


def _sync_hook_failure_diagnostic(outcome: SyncHooksOutcome) -> str | None:
    """Select one small terminal-safe line from a failed hook's output."""

    failed = next(
        (hook for hook in reversed(outcome.hooks) if not hook.succeeded),
        None,
    )
    if failed is None:
        return None
    selected = failed.stderr if failed.stderr else failed.stdout
    for raw_line in reversed(selected.splitlines()):
        diagnostic = sanitize_session_display(
            raw_line.decode("utf-8", "replace")
        ).strip()
        if not diagnostic:
            continue
        if len(diagnostic) > _SYNC_HOOK_DIAGNOSTIC_DISPLAY_LIMIT:
            diagnostic = (
                diagnostic[: _SYNC_HOOK_DIAGNOSTIC_DISPLAY_LIMIT - 3] + "..."
            )
        return diagnostic
    return None


def render_microsandbox_sync_failure(
    failure: MicrosandboxLifecycleSyncFailure,
) -> str:
    """Render bounded synchronization lifecycle facts in deterministic order."""

    context: list[str] = []
    hook_outcome = failure.hook_outcome
    if hook_outcome is not None and hook_outcome.failure is not None:
        diagnostic = _sync_hook_failure_diagnostic(hook_outcome)
        diagnostic_suffix = (
            f" Hook diagnostic: {diagnostic}." if diagnostic else ""
        )
        state = (
            "Synchronization hook effects may have been retained."
            if hook_outcome.host_may_have_changed
            else "No synchronization hook was started."
        )
        if failure.reason == "sync":
            context.append(
                f"Synchronization hooks failed: {hook_outcome.failure}. "
                f"{state}{diagnostic_suffix} Retry after repairing the hook."
            )
        else:
            context.append(
                f"Synchronization hook failed: {hook_outcome.failure}. {state}"
                f"{diagnostic_suffix}"
            )
    elif hook_outcome is not None and hook_outcome.host_may_have_changed:
        context.append(
            "Synchronization hooks completed, but their effects may have been "
            "retained."
        )
    elif failure.primary_safe_message is not None:
        context.append(failure.primary_safe_message)

    if failure.reason == "pre-remove" and failure.runtime_restored:
        context.append("Sandbox was not removed.")
    elif failure.reason in {"pre-stop", "pre-remove"}:
        assert failure.command is not None
        if failure.runtime_restored:
            consequence = (
                f"Managed {failure.command} failed before the requested operation "
                "was attempted. Isolated state was preserved and the original "
                "sandbox runtime state was retained or restored; repair the "
                "failure and retry."
            )
        elif failure.restoration_failure is not None:
            consequence = (
                f"Managed {failure.command} failed before the requested operation "
                "was attempted. Isolated state was preserved, but sandbox runtime "
                "restoration failed; inspect the sandbox, repair the failure, and "
                "retry."
            )
        else:
            consequence = (
                f"Managed {failure.command} failed before the requested operation "
                "was attempted. Isolated state was preserved, but the sandbox "
                "runtime state is uncertain; inspect the sandbox, repair the "
                "failure, and retry."
            )
        context.append(consequence)
    elif failure.restoration_failure is not None:
        context.append(
            "Sandbox runtime restoration failed and its runtime state is "
            "uncertain; it may remain running. Inspect the sandbox, repair the "
            "failure, and retry."
        )
    elif not failure.runtime_restored:
        context.append(
            "Sandbox runtime state is uncertain; inspect the sandbox, repair "
            "the failure, and retry."
        )

    if not context:
        context.append("Synchronization failed.")
    return "\n".join(context)


class _DirtyWorktreeFailure(InfrastructureFailure):
    """A fixed host-rendered refusal to discard uncommitted guest work."""


def reconcile_detachable_sessions(
    name: str,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    admission_held: bool = False,
    coordinated_effect: _CoordinatedEffect | None = None,
    retain_workload_exclusive: list[object] | None = None,
    recovery: _SessionRecoveryState | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
) -> ReconciliationResult:
    """Reconcile one resolved sandbox without deriving host effects from guest data."""

    if hooks.session_inventory is None:
        return ReconciliationResult(())
    admission = None
    workload_exclusive = None
    try:
        if not admission_held:
            admission = hooks.acquire_removal_admission(name)
        catalog: dict[SessionId, SessionHostContext] = {}
        if hooks.list_session_contexts is not None:
            listed_contexts = hooks.list_session_contexts(name)
            if len(listed_contexts) > MAX_RECONCILIATION_WORK_ITEMS:
                raise _failure("session host context catalog exceeds 256 records")
            catalog = dict(listed_contexts)
            if (
                not catalog
                and hooks.session_context_catalog_nonempty is not None
                and not hooks.session_context_catalog_nonempty(name)
            ):
                if (
                    coordinated_effect is not None
                    and (
                        coordinated_effect.consumes_runtime
                        or coordinated_effect.requires_workload_exclusive
                    )
                ):
                    workload_exclusive = hooks.try_acquire_workload_exclusive(name)
                    if workload_exclusive is None:
                        return ReconciliationResult((), ordinary_busy=True)
                if coordinated_effect is not None:
                    coordinated_effect.run(recovery)
                return ReconciliationResult(())
        result = hooks.session_inventory(name)
        if not isinstance(result, ReconciliationResult):
            raise _failure("session provider returned an invalid reconciliation result")
        if (
            result.more_pending
            or any(
                item.state
                in {ReconciliationState.LIVE, ReconciliationState.UNCERTAIN}
                for item in result.work_items
            )
        ):
            return result

        terminal = tuple(
            item
            for item in result.work_items
            if item.state
            in {ReconciliationState.PENDING, ReconciliationState.RECONCILED}
        )
        if not terminal and not catalog:
            second = hooks.session_inventory(name)
            if not isinstance(second, ReconciliationResult):
                raise _failure(
                    "session provider returned an invalid reconciliation result"
                )
            if _session_reconciliation_blocks_effects(second):
                return ReconciliationResult(
                    second.work_items, more_pending=True
                )
            if (
                coordinated_effect is not None
                and (
                    coordinated_effect.consumes_runtime
                    or coordinated_effect.requires_workload_exclusive
                )
            ):
                workload_exclusive = hooks.try_acquire_workload_exclusive(name)
                if workload_exclusive is None:
                    return ReconciliationResult(
                        second.work_items, ordinary_busy=True
                    )
            if coordinated_effect is not None:
                coordinated_effect.run(recovery)
            return second

        workload_exclusive = hooks.try_acquire_workload_exclusive(name)
        if workload_exclusive is None:
            return ReconciliationResult(result.work_items, ordinary_busy=True)
        if terminal and hooks.load_session_context is None:
            _report_pending_session(
                hooks,
                name,
                "ended detachable work has no trusted host context; "
                "the sandbox remains running",
            )
            return ReconciliationResult(result.work_items, more_pending=True)

        contexts: dict[SessionId, SessionHostContext] = dict(catalog)
        for item in terminal:
            context = hooks.load_session_context(name, item.session_id)
            if context is None:
                _report_pending_session(
                    hooks,
                    name,
                    f"ended session {item.session_id.value!r} has no trusted host "
                    "context; committed guest work remains pending in the running "
                    "sandbox",
                )
                return ReconciliationResult(result.work_items, more_pending=True)
            contexts[item.session_id] = context
        provider_ids = {item.session_id for item in terminal}
        orphaned = tuple(
            session_id
            for session_id, context in contexts.items()
            if session_id not in provider_ids and not context.reconciled
        )
        terminal_orphans = (
            orphaned
            if recovery is not None
            and recovery.original_status in {"Stopped", "Crashed"}
            else ()
        )
        if orphaned and not terminal_orphans:
            _report_pending_session(
                hooks,
                name,
                "an unreconciled host context has no provider terminal evidence; "
                "the sandbox remains running",
            )
            return ReconciliationResult(result.work_items, more_pending=True)

        pending = tuple(
            item.session_id
            for item in terminal
            if not contexts[item.session_id].reconciled
        ) + terminal_orphans
        if pending:
            if any(contexts[session_id].sync_required for session_id in pending):
                try:
                    inspected = _inspect_lifecycle_target(
                        run, executable, environment, name
                    )
                    isolated = hooks.load_isolated(name, inspected.labels)
                    if isolated is None:
                        _report_pending_session(
                            hooks,
                            name,
                            "ended-session Git synchronization has no matching host "
                            "generation; committed guest work remains pending",
                        )
                        return ReconciliationResult(
                            result.work_items, more_pending=True
                        )
                    _synchronize_lifecycle_target(
                        inspected,
                        isolated,
                        reason="post-run",
                        run=run,
                        executable=executable,
                        environment=environment,
                        hooks=hooks,
                    )
                except InfrastructureFailure as error:
                    _report_pending_session(
                        hooks,
                        name,
                        "ended-session Git synchronization failed; retry with "
                        f"'sbx sessions {name}' or 'sbx sync {name}': "
                        f"{_safe_lifecycle_message(error)}",
                    )
                    return ReconciliationResult(
                        result.work_items, more_pending=True
                    )
            if hooks.mark_session_reconciled is None:
                raise _failure("session reconciliation has no host completion store")
            for session_id in pending:
                hooks.mark_session_reconciled(name, session_id)
                context = contexts[session_id]
                contexts[session_id] = SessionHostContext(
                    sync_required=context.sync_required,
                    autostop=context.autostop,
                    reconciled=True,
                    autostop_completed=context.autostop_completed,
                )
            completed_autostop = tuple(
                session_id
                for session_id in terminal_orphans
                if contexts[session_id].autostop
                and not contexts[session_id].autostop_completed
            )
            if completed_autostop:
                if hooks.mark_session_autostopped is None:
                    raise _failure(
                        "session reconciliation has no autostop completion store"
                    )
                for session_id in completed_autostop:
                    hooks.mark_session_autostopped(name, session_id)
                    context = contexts[session_id]
                    contexts[session_id] = SessionHostContext(
                        sync_required=context.sync_required,
                        autostop=True,
                        reconciled=True,
                        autostop_completed=True,
                    )

        second = hooks.session_inventory(name)
        if not isinstance(second, ReconciliationResult):
            raise _failure("session provider returned an invalid reconciliation result")
        if (
            second.more_pending
            or any(
                item.state
                in {ReconciliationState.LIVE, ReconciliationState.UNCERTAIN}
                for item in second.work_items
            )
        ):
            reconciled = _reconciled_session_result(result, contexts)
            return ReconciliationResult(
                reconciled.work_items, more_pending=True
            )
        known_terminal = set(contexts)
        if any(item.session_id not in known_terminal for item in second.work_items):
            reconciled = _reconciled_session_result(result, contexts)
            return ReconciliationResult(reconciled.work_items, more_pending=True)

        if hooks.acknowledge_session is None:
            raise _failure("session reconciliation has no provider acknowledgement")

        def acknowledge_provider_records() -> ReconciliationResult | None:
            for session_id in provider_ids:
                try:
                    hooks.acknowledge_session(name, session_id)
                except InfrastructureFailure as error:
                    _report_pending_session(
                        hooks,
                        name,
                        "ended-session acknowledgement failed after durable "
                        "lifecycle completion; cleanup remains pending: "
                        f"{_safe_lifecycle_message(error)}",
                    )
                    reconciled = _reconciled_session_result(result, contexts)
                    return ReconciliationResult(
                        reconciled.work_items, more_pending=True
                    )
            return None

        if (
            coordinated_effect is None
            or coordinated_effect.consumes_runtime
        ):
            acknowledgement_failure = acknowledge_provider_records()
            if acknowledgement_failure is not None:
                return acknowledgement_failure

        if coordinated_effect is not None:
            coordinated_effect.run(recovery)

        if (
            coordinated_effect is not None
            and not coordinated_effect.consumes_runtime
        ):
            acknowledgement_failure = acknowledge_provider_records()
            if acknowledgement_failure is not None:
                return acknowledgement_failure

        autostop = tuple(
            session_id
            for session_id, context in contexts.items()
            if context.autostop
            and context.reconciled
            and not context.autostop_completed
        )
        if autostop:
            runtime_consumed = bool(
                coordinated_effect is not None
                and coordinated_effect.consumes_runtime
                and coordinated_effect.executed
            )
            if not runtime_consumed:
                if recovery is not None:
                    recovery.consume_restoration()
                try:
                    _run_provider_checked(
                        run,
                        (executable, "stop", "--quiet", name),
                        environment,
                        "autostop sandbox after final detachable session",
                    )
                    if facts is not None:
                        facts.invalidate_sandbox(name)
                except InfrastructureFailure as error:
                    _report_pending_session(
                        hooks,
                        name,
                        "final-session autostop failed after synchronization; "
                        f"retry 'sbx stop {name}': "
                        f"{_safe_lifecycle_message(error)}",
                    )
                    reconciled = _reconciled_session_result(result, contexts)
                    return ReconciliationResult(
                        reconciled.work_items, more_pending=True
                    )
            if hooks.mark_session_autostopped is None:
                raise _failure("session reconciliation has no autostop completion store")
            for session_id in autostop:
                hooks.mark_session_autostopped(name, session_id)
                context = contexts[session_id]
                contexts[session_id] = SessionHostContext(
                    sync_required=context.sync_required,
                    autostop=context.autostop,
                    reconciled=True,
                    autostop_completed=True,
                )

        for session_id, context in contexts.items():
            if context.autostop and not context.autostop_completed:
                continue
            if hooks.retire_session_context is not None:
                hooks.retire_session_context(name, session_id)
        return _reconciled_session_result(result, contexts)
    finally:
        if workload_exclusive is not None:
            if retain_workload_exclusive is None:
                hooks.release_lock(workload_exclusive)
            else:
                retain_workload_exclusive.append(workload_exclusive)
        if admission is not None:
            hooks.release_lock(admission)


@contextmanager
def _session_inventory_runtime(
    name: str,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    admission_held: bool = False,
    restore_after: Callable[[], bool] = lambda: True,
    facts: MicrosandboxInvocationFacts | None = None,
):
    """Keep guest inventory reachable for one bounded provider operation."""

    recovery = _SessionRecoveryState()
    admission = (
        None
        if admission_held
        else hooks.acquire_removal_admission(name)
    )
    try:
        inspected = _inspect_lifecycle_target(
            run, executable, environment, name, facts=facts
        )
        recovery.original_status = inspected.status
        recovery_verb = _LIFECYCLE_RECOVERY_VERBS.get(
            inspected.status or ""
        )
        if recovery_verb is None:
            if inspected.status != "Running":
                raise _failure(
                    f"Microsandbox {name!r} is {inspected.status!r}; "
                    "detachable session state cannot be inspected safely"
                )
            yield recovery
            return
        _require_lifecycle_oauth_admission(run, executable, environment, inspected)
        recovery_environment = _lifecycle_reconcile_secrets(
            run, executable, name, environment, inspected
        )
        _run_provider_checked(
            run,
            (executable, recovery_verb, "--quiet", name),
            recovery_environment,
            f"temporarily {recovery_verb} sandbox for session reconciliation",
            failure_diagnostic=lambda: _session_recovery_log_diagnostic(
                run,
                executable,
                recovery_environment,
                name,
            ),
        )
        if facts is not None:
            facts.invalidate_sandbox(name)
        recovery.temporarily_started = True
        try:
            yield recovery
        except BaseException as primary:
            if not recovery.restoration_consumed:
                try:
                    _run_provider_checked(
                        run,
                        (executable, "stop", "--quiet", name),
                        environment,
                        "restore stopped sandbox after failed session reconciliation",
                    )
                    if facts is not None:
                        facts.invalidate_sandbox(name)
                except InfrastructureFailure as restoration:
                    if isinstance(primary, InfrastructureFailure):
                        raise _LifecyclePreparationFailure(
                            primary, runtime_restored=False
                        ) from restoration
                    raise primary.with_traceback(
                        primary.__traceback__
                    ) from restoration
            raise
        else:
            if restore_after() and not recovery.restoration_consumed:
                _run_provider_checked(
                    run,
                    (executable, "stop", "--quiet", name),
                    environment,
                    "restore stopped sandbox after session reconciliation",
                )
                if facts is not None:
                    facts.invalidate_sandbox(name)
    finally:
        if admission is not None:
            hooks.release_lock(admission)


def _reconcile_detachable_sessions_with_recovery(
    name: str,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    coordinated_effect: _CoordinatedEffect | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
) -> ReconciliationResult:
    """Make guest inventory reachable, reconcile, then restore stopped state."""

    if hooks.session_inventory is None:
        if coordinated_effect is None:
            return ReconciliationResult(())
        admission: object | None = hooks.acquire_removal_admission(name)
        workload = None
        try:
            workload = hooks.try_acquire_workload_exclusive(name)
            if workload is None:
                return ReconciliationResult((), ordinary_busy=True)
            if coordinated_effect is not None:
                coordinated_effect.run()
        finally:
            if workload is not None:
                hooks.release_lock(workload)
            hooks.release_lock(admission)
        return ReconciliationResult(())
    with _session_inventory_runtime(
        name,
        run=run,
        executable=executable,
        environment=environment,
        hooks=hooks,
        facts=facts,
    ) as recovery:
        return reconcile_detachable_sessions(
            name,
            run=run,
            executable=executable,
            environment=environment,
            hooks=hooks,
            admission_held=True,
            coordinated_effect=coordinated_effect,
            recovery=recovery,
            facts=facts,
        )


def coordinate_managed_workload(
    name: str,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    workload: Callable[[_SessionRecoveryState | None], object],
    coordinated_effect: _CoordinatedEffect | None = None,
    effect_after_workload: Callable[[], _CoordinatedEffect | None] | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
) -> tuple[object, ReconciliationResult]:
    """Admit one shared workload and defer terminal effects until quiescence."""

    if hooks.session_inventory is None:
        value = workload(None)
        if effect_after_workload is not None:
            coordinated_effect = effect_after_workload()
        result = _reconcile_detachable_sessions_with_recovery(
            name,
            run=run,
            executable=executable,
            environment=environment,
            hooks=hooks,
            coordinated_effect=coordinated_effect,
            facts=facts,
        )
        return value, result

    admission: object | None = hooks.acquire_removal_admission(name)
    try:
        with _session_inventory_runtime(
            name,
            run=run,
            executable=executable,
            environment=environment,
            hooks=hooks,
            admission_held=True,
            facts=facts,
        ) as recovery:
            initial = reconcile_detachable_sessions(
                name,
                run=run,
                executable=executable,
                environment=environment,
                hooks=hooks,
                admission_held=True,
                recovery=recovery,
                facts=facts,
            )
            _require_session_workload_admission(name, hooks, initial)
            hooks.release_lock(admission)
            admission = None
            try:
                value = workload(recovery)
            finally:
                if admission is None:
                    admission = hooks.acquire_removal_admission(name)
            if effect_after_workload is not None:
                coordinated_effect = effect_after_workload()
            result = reconcile_detachable_sessions(
                name,
                run=run,
                executable=executable,
                environment=environment,
                hooks=hooks,
                coordinated_effect=coordinated_effect,
                admission_held=True,
                recovery=recovery,
                facts=facts,
            )
            return value, result
    finally:
        if admission is not None:
            hooks.release_lock(admission)


def _session_reconciliation_blocks_effects(
    result: ReconciliationResult,
) -> bool:
    return result.more_pending or result.ordinary_busy or any(
        item.state in {
            ReconciliationState.LIVE,
            ReconciliationState.PENDING,
            ReconciliationState.UNCERTAIN,
        }
        for item in result.work_items
    )


def _require_session_workload_admission(
    name: str,
    hooks: MicrosandboxLifecycleHooks,
    observed: ReconciliationResult,
) -> None:
    """Block admission only when provider evidence cannot prove a safe share."""

    if hooks.session_inventory is None:
        return
    if observed.more_pending or any(
        item.state is ReconciliationState.UNCERTAIN
        for item in observed.work_items
    ):
        raise _failure(
            f"Sandbox '{name}' detachable workload state is uncertain; inspect "
            "sessions and retry before starting another workload."
        )


def _reconciled_session_result(
    result: ReconciliationResult,
    contexts: Mapping[SessionId, SessionHostContext],
) -> ReconciliationResult:
    items = []
    for item in result.work_items:
        context = contexts.get(item.session_id)
        if (
            context is not None
            and context.reconciled
            and item.exit is not None
        ):
            items.append(
                ReconciliationItem(
                    item.session_id,
                    ReconciliationState.RECONCILED,
                    exit=item.exit,
                )
            )
        else:
            items.append(item)
    return ReconciliationResult(
        tuple(items),
        more_pending=result.more_pending,
        ordinary_busy=result.ordinary_busy,
    )


def _report_pending_session(
    hooks: MicrosandboxLifecycleHooks, name: str, detail: str
) -> None:
    if hooks.report_session_pending is not None:
        hooks.report_session_pending(name, detail)


def start_provider_detachable_session(
    provider_argv: Sequence[str],
    *,
    selector: str,
    terminal: TerminalSpec,
    application: SessionApplication,
    executable: str,
    environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None,
    hooks: MicrosandboxLifecycleHooks,
    autostop_override: bool | None = None,
) -> tuple[str, SessionConnection]:
    """Resolve, admit, and durably start one existing-sandbox terminal session."""

    operation = tuple(provider_argv)
    try:
        separator = operation.index("--")
    except ValueError as error:
        raise ValueError("detachable exec operation has no command separator") from error
    command = operation[separator + 1 :]
    if not command:
        raise ValueError("detachable exec operation has no command")
    display_command = format_session_command(command)
    run = (dependencies or MicrosandboxDependencies()).run
    prefix = (executable,)
    _records, names = _resolve_selector(
        run,
        prefix,
        environment,
        selector,
        singular=True,
        current_directory=os.getcwd(),
    )
    if len(names) != 1:
        raise _failure("detachable exec requires exactly one resolved sandbox")
    name = names[0]
    _reconcile_detachable_sessions_with_recovery(
        name,
        run=run,
        executable=executable,
        environment=environment,
        hooks=hooks,
    )
    workload = hooks.acquire_workload(name)
    try:
        inspected = _inspect_lifecycle_target(
            run, executable, environment, name
        )
        _require_lifecycle_oauth_admission(
            run, executable, environment, inspected
        )
        autostop = (
            autostop_override
            if autostop_override is not None
            else hooks.exec_autostop(
                hooks.load_isolated(name, inspected.labels), inspected.labels
            )
        )
        recovery_verb = _LIFECYCLE_RECOVERY_VERBS.get(inspected.status or "")
        if recovery_verb is not None:
            recovery_environment = _lifecycle_reconcile_secrets(
                run, executable, name, environment, inspected
            )
            _run_provider_checked(
                run,
                (executable, recovery_verb, "--quiet", name),
                recovery_environment,
                f"{recovery_verb} sandbox",
            )
            inspected = _inspect_lifecycle_target(
                run, executable, environment, name
            )
        elif inspected.status != "Running":
            raise _failure(
                f"Microsandbox {name!r} is {inspected.status!r}, not runnable"
            )
        metadata = SessionMetadata(
            {
                "libresbx.sync-required": (
                    "true"
                    if inspected.labels.get(WORKSPACE_MODE_LABEL)
                    == WorkspaceMode.ISOLATED_GIT.value
                    else "false"
                ),
                "libresbx.autostop": "true" if autostop else "false",
                SESSION_DISPLAY_COMMAND_METADATA: display_command,
            }
        )
        return (
            name,
            application.start_resolved(
                name,
                command,
                terminal,
                metadata,
            ),
        )
    finally:
        hooks.release_lock(workload)


def execute_provider_command(
    provider_argv: Sequence[str],
    *,
    executable: str,
    inspect_target: str | None = None,
    selector: str | None = None,
    selector_all: bool = False,
    selector_force: bool = False,
    selector_optional: bool = False,
    sync_fetch: bool = True,
    sync_push: bool = True,
    current_directory: str | None = None,
    sandbox_endpoint_index: int | None = None,
    environment: Mapping[str, str] | None = None,
    dependencies: MicrosandboxDependencies | None = None,
    lifecycle_hooks: MicrosandboxLifecycleHooks | None = None,
    inventory_hooks: MicrosandboxInventoryHooks | None = None,
    list_output: str | None = None,
    safe_sync_provider: bool = False,
    exec_autostop_override: bool | None = None,
) -> CommandOutcome:
    """Execute exact translated provider argv through the backend process seam."""

    operation = tuple(provider_argv)
    if not operation:
        raise ValueError("Microsandbox provider argv must not be empty")
    if not os.path.isabs(executable):
        raise ValueError("Microsandbox executable must be an absolute path")

    resolved_dependencies = dependencies or MicrosandboxDependencies()
    run = resolved_dependencies.run
    guest_sync_run = run
    runtime_environment = dict(os.environ if environment is None else environment)
    if current_directory is not None:
        current_directory = os.path.realpath(current_directory)
    debug_prefix = ("--debug",) if operation[0] == "--debug" else ()
    prefix = (executable, *debug_prefix)
    selected_names: tuple[str, ...] = ()
    command = operation[len(debug_prefix)]
    if command == "git-sync":
        raise _failure(
            "'git-sync' was renamed to 'sync'; use "
            "'sbx sync [SELECTOR] [--all]'"
        )
    if command == "sync":
        if not sync_fetch and not sync_push:
            raise ValueError("sync requires at least one direction")
        if selector == "/" and not selector_all:
            raise _failure(
                "sync does not accept '/' because it requires exactly one sandbox; "
                "run 'sbx ls /', then retry with an exact name"
            )
        if safe_sync_provider:
            run = _safe_sync_provider_run(run)
    if command == "list":
        if operation[len(debug_prefix) :] != ("list",):
            raise ValueError("LibreSBX list options must be parsed locally")
        if selector not in {None, "/"} and os.path.isdir(selector):
            selector = os.path.realpath(selector)
        return _execute_inventory_list(
            selector=selector,
            output=list_output or "table",
            run=run,
            prefix=prefix,
            environment=runtime_environment,
            hooks=inventory_hooks,
        )
    if list_output is not None:
        raise ValueError("list output mode requires the list command")
    guidance_selector = selector
    selector_was_omitted = command == "exec" and selector_optional and selector == "."
    if selector_was_omitted:
        selector = current_directory or os.path.realpath(os.getcwd())
        guidance_selector = None
    if selector is not None:
        singular = command in {"exec", "copy"} or (
            command == "sync" and not selector_all
        )
        # An opaque stop selector identifies one sandbox.  Directory selectors
        # deliberately retain their established batch behavior, so a project
        # can stop every sandbox launched from that directory.
        prefer_associated_stop = command == "stop" and not os.path.isdir(selector)
        if prefer_associated_stop:
            singular = True
        try:
            _records, names = _resolve_selector(
                run,
                prefix,
                runtime_environment,
                selector,
                singular=singular,
                prefer_local_name=not selector_all,
                current_directory=(
                    current_directory if command == "exec" else os.getcwd()
                ),
            )
        except SandboxResolutionError as error:
            if (
                prefer_associated_stop
                and error.reason is SandboxResolutionReason.AMBIGUOUS
            ):
                # Keep legacy batch stops when the opaque selector has no
                # unique sandbox associated with this directory.
                _records, names = _resolve_selector(
                    run,
                    prefix,
                    runtime_environment,
                    selector,
                    singular=False,
                    current_directory=os.getcwd(),
                )
            else:
                if (
                    command == "exec"
                    and selector_optional
                    and not selector_was_omitted
                    and error.reason is SandboxResolutionReason.MISSING
                ):
                    names = []
                elif error.reason is SandboxResolutionReason.MISSING:
                    guidance = (
                        "; run 'sbx ls /', then retry with an exact name"
                        if command == "sync"
                        else ""
                    )
                    raise _failure(
                        f"No sandboxes match selector {selector!r}{guidance}"
                    ) from error
                else:
                    joined = ", ".join(
                        sanitize_session_display(name) for name in error.candidates
                    )
                    if command == "sync":
                        raise _failure(
                            f"Selector {selector!r} matches {len(error.candidates)} "
                            f"sandboxes: {joined}; run 'sbx ls /', then retry with "
                            "an exact name"
                        ) from error
                    raise _failure(
                        f"Sandbox selector {selector!r} is ambiguous: {joined}"
                    ) from error
        names = list(dict.fromkeys(names))
        if (
            command == "exec"
            and not names
            and selector_optional
            and not selector_was_omitted
        ):
            fallback_selector = current_directory or os.path.realpath(os.getcwd())
            _records, names = _resolve_selector(
                run,
                prefix,
                runtime_environment,
                fallback_selector,
            )
            names = list(dict.fromkeys(names))
            if names:
                operation = _prepend_exec_selector_to_command(
                    operation,
                    command_index=len(debug_prefix),
                    expected=inspect_target,
                )
                selector = fallback_selector
                selector_was_omitted = True
                guidance_selector = None
        if selector is not None and not names and not (
            command == "sync" and selector_all
        ):
            if command == "exec" and selector_was_omitted:
                raise _failure(
                    f"No sandboxes match current directory "
                    f"{os.path.realpath(current_directory or os.getcwd())!r}"
                )
            guidance = (
                "; run 'sbx ls /', then retry with an exact name"
                if command == "sync"
                else ""
            )
            raise _failure(
                f"No sandboxes match selector {selector!r}{guidance}"
            )
        if (
            selector is not None
            and command == "rm"
            and len(names) > 1
            and not selector_all
        ):
            joined = ", ".join(
                sanitize_session_display(name) for name in names
            )
            raise _failure(
                f"Selector {selector!r} matches {len(names)} sandboxes: "
                f"{joined}; use --all to remove all matches"
            )
        if (
            selector is not None
            and command == "exec"
            and len(names) > 1
            and selector_was_omitted
        ):
            joined = ", ".join(names)
            raise _failure(
                f"Current directory matches multiple sandboxes: {joined}; "
                "retry with a sandbox selector"
            )
        if selector is not None and command == "exec" and len(names) > 1:
            joined = ", ".join(names)
            raise _failure(f"Sandbox selector {selector!r} is ambiguous: {joined}")
        if selector is not None:
            if command == "sync" and len(names) > 1 and not selector_all:
                exact = [name for name in names if name == selector]
                if exact:
                    names = exact
                else:
                    raise _failure(
                        f"Selector {selector!r} matches {len(names)} sandboxes; "
                        "run 'sbx ls /', then retry with an exact name"
                    )
            if command == "copy" and len(names) > 1:
                joined = ", ".join(
                    sanitize_session_display(name) for name in names
                )
                raise _failure(
                    f"Sandbox selector {selector!r} is ambiguous: {joined}"
                )
            selected_names = tuple(names)
            if command == "exec":
                assert inspect_target is not None
                resolved_name = names[0]
                operation = _replace_exec_target(
                    operation,
                    command_index=len(debug_prefix),
                    expected=inspect_target,
                    replacement=resolved_name,
                )
                inspect_target = resolved_name
            elif command == "copy":
                if sandbox_endpoint_index is None:
                    raise ValueError(
                        "copy sandbox endpoint index is required for selection"
                    )
                operation = _replace_copy_target(
                    operation,
                    endpoint_index=sandbox_endpoint_index,
                    expected=selector,
                    replacement=names[0],
                )
            else:
                operation = (*debug_prefix, *operation[len(debug_prefix) :], *names)
    if lifecycle_hooks is not None and command in {"stop", "rm"}:
        return _execute_lifecycle_operation(
            command,
            operation,
            selected_names,
            force=selector_force,
            run=run,
            executable=executable,
            environment=runtime_environment,
            hooks=lifecycle_hooks,
        )
    if lifecycle_hooks is not None and command == "exec":
        assert inspect_target is not None
        return _execute_lifecycle_exec(
            operation,
            inspect_target,
            run=run,
            executable=executable,
            environment=runtime_environment,
            hooks=lifecycle_hooks,
            force_incompatible_oauth=selector_force,
            guidance_selector=guidance_selector,
            autostop_override=exec_autostop_override,
        )
    if command == "sync" and lifecycle_hooks is None:
        raise _failure(
            "sync is available only for LibreSBX-managed isolated Git sandboxes"
        )
    if lifecycle_hooks is not None and command == "sync":
        if not selector_all and len(selected_names) != 1:
            raise _failure("sync requires exactly one resolved sandbox")
        if not selector_all:
            name = selected_names[0]
            outcome = _execute_lifecycle_sync(
                name,
                fetch=sync_fetch,
                push=sync_push,
                run=run,
                guest_sync_run=guest_sync_run,
                executable=executable,
                environment=runtime_environment,
                hooks=lifecycle_hooks,
            )
            lifecycle_hooks.report_explicit_sync(name, outcome)
            return CommandOutcome(exit_code=0 if outcome.succeeded else 1)
        succeeded = True
        for name in selected_names:
            try:
                outcome = _execute_lifecycle_sync(
                    name,
                    fetch=sync_fetch,
                    push=sync_push,
                    run=run,
                    guest_sync_run=guest_sync_run,
                    executable=executable,
                    environment=runtime_environment,
                    hooks=lifecycle_hooks,
                )
                lifecycle_hooks.report_explicit_sync(name, outcome)
                succeeded = outcome.succeeded and succeeded
            except InfrastructureFailure as error:
                lifecycle_hooks.report_explicit_sync_failure(name, error)
                succeeded = False
        return CommandOutcome(exit_code=0 if succeeded else 1)
    if inspect_target is not None:
        inspected = _run_provider_captured(
            run,
            (*prefix, "inspect", "--format", "json", inspect_target),
            runtime_environment,
            "inspect sandbox",
        )
        try:
            document = json.loads(inspected.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure("Microsandbox returned invalid inspect JSON") from error
        if not isinstance(document, dict) or not isinstance(
            document.get("status"), str
        ):
            raise _failure("Microsandbox inspect JSON has no valid status")
        status = document["status"]
        if status == "Stopped":
            _run_provider_checked(
                run,
                (*prefix, "start", "--quiet", inspect_target),
                runtime_environment,
                "start sandbox",
            )
        elif status != "Running":
            raise _failure(
                f"Microsandbox {inspect_target!r} is {status!r}, not runnable"
            )

    try:
        completed = run(
            (executable, *operation),
            env=runtime_environment,
            check=False,
        )
    except (OSError, ValueError) as error:
        raise _failure(f"Could not run Microsandbox: {error}") from error
    return CommandOutcome.from_returncode(completed.returncode)


def _replace_exec_target(
    operation: tuple[str, ...],
    *,
    command_index: int,
    expected: str,
    replacement: str,
) -> tuple[str, ...]:
    """Replace the parsed exec selector without disturbing command arguments."""

    target_index = command_index + 2
    while (
        target_index < len(operation)
        and operation[target_index] in {"--env", "--workdir", "--user"}
    ):
        target_index += 2
    if (
        target_index + 1 >= len(operation)
        or operation[target_index] != expected
        or operation[target_index + 1] != "--"
    ):
        raise ValueError("invalid translated Microsandbox exec operation")
    return (
        *operation[:target_index],
        replacement,
        *operation[target_index + 1 :],
    )


def _prepend_exec_selector_to_command(
    operation: tuple[str, ...],
    *,
    command_index: int,
    expected: str | None,
) -> tuple[str, ...]:
    """Reinterpret an unmatched selector candidate as the first command word."""

    if expected is None:
        raise ValueError("translated Microsandbox exec operation has no selector")
    target_index = command_index + 2
    while (
        target_index < len(operation)
        and operation[target_index] in {"--env", "--workdir", "--user"}
    ):
        target_index += 2
    if (
        target_index + 1 >= len(operation)
        or operation[target_index] != expected
        or operation[target_index + 1] != "--"
    ):
        raise ValueError("invalid translated Microsandbox exec operation")
    command_index = target_index + 2
    return (
        *operation[:command_index],
        expected,
        *operation[command_index:],
    )


def _exec_command_arguments(
    operation: tuple[str, ...],
    *,
    expected_target: str,
) -> tuple[str, ...]:
    """Return the command portion of one validated translated exec operation."""

    for target_index, argument in enumerate(operation[:-1]):
        if argument == expected_target and operation[target_index + 1] == "--":
            return operation[target_index + 2 :]
    raise ValueError("invalid translated Microsandbox exec operation")


def _replace_copy_target(
    operation: tuple[str, ...],
    *,
    endpoint_index: int,
    expected: str,
    replacement: str,
) -> tuple[str, ...]:
    """Replace only the sandbox portion of one translated copy endpoint."""

    if endpoint_index not in {1, 2} or endpoint_index >= len(operation):
        raise ValueError("invalid translated Microsandbox copy endpoint")
    endpoint = operation[endpoint_index]
    prefix = f"{expected}:"
    if not endpoint.startswith(prefix):
        raise ValueError("invalid translated Microsandbox copy operation")
    return (
        *operation[:endpoint_index],
        f"{replacement}:{endpoint[len(prefix):]}",
        *operation[endpoint_index + 1 :],
    )


def _execute_lifecycle_operation(
    command: str,
    operation: tuple[str, ...],
    names: tuple[str, ...],
    *,
    force: bool,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
) -> CommandOutcome:
    if not names:
        raise _failure(f"{command} requires at least one resolved sandbox")
    if command != "rm":
        admission_locks: list[object] = []
        workload_locks: list[object] = []
        consumed: set[str] = set()
        try:
            for name in sorted(names):
                admission_locks.append(hooks.acquire_removal_admission(name))
            with ExitStack() as runtimes:
                reconciled_sessions: dict[str, ReconciliationResult] = {}
                recoveries: dict[str, _SessionRecoveryState] = {}
                for name in names:
                    if hooks.session_inventory is not None:
                        recoveries[name] = runtimes.enter_context(
                            _session_inventory_runtime(
                                name,
                                run=run,
                                executable=executable,
                                environment=environment,
                                hooks=hooks,
                                admission_held=True,
                                restore_after=lambda current=name: current
                                not in consumed,
                            )
                        )
                        reconciled_sessions[name] = reconcile_detachable_sessions(
                            name,
                            run=run,
                            executable=executable,
                            environment=environment,
                            hooks=hooks,
                            admission_held=True,
                            retain_workload_exclusive=workload_locks,
                            recovery=recoveries[name],
                        )
                if hooks.session_inventory is None:
                    for name in sorted(names):
                        workload_locks.append(
                            hooks.acquire_workload_exclusive(name)
                        )
                for name in names:
                    _require_no_live_detachable_sessions(
                        name, hooks, reconciled_sessions.get(name)
                    )
                outcome = _execute_prepared_lifecycle_operation(
                    command,
                    operation,
                    names,
                    run=run,
                    executable=executable,
                    environment=environment,
                    hooks=hooks,
                    force=force,
                )
                consumed.update(names)
                return outcome
        finally:
            for workload in reversed(workload_locks):
                hooks.release_lock(workload)
            for admission in reversed(admission_locks):
                hooks.release_lock(admission)

    admission_locks: list[object] = []
    workload_locks: list[object] = []
    ordered_names = tuple(sorted(names))
    consumed: set[str] = set()
    try:
        for name in ordered_names:
            admission_locks.append(hooks.acquire_removal_admission(name))
        with ExitStack() as runtimes:
            reconciled_sessions: dict[str, ReconciliationResult] = {}
            recoveries: dict[str, _SessionRecoveryState] = {}
            for name in ordered_names:
                if hooks.session_inventory is not None:
                    recoveries[name] = runtimes.enter_context(
                        _session_inventory_runtime(
                            name,
                            run=run,
                            executable=executable,
                            environment=environment,
                            hooks=hooks,
                            admission_held=True,
                            restore_after=lambda current=name: current
                            not in consumed,
                        )
                    )
                    reconciled_sessions[name] = reconcile_detachable_sessions(
                        name,
                        run=run,
                        executable=executable,
                        environment=environment,
                        hooks=hooks,
                        admission_held=True,
                        recovery=recoveries[name],
                    )
            already_stopped: set[str] = set()
            if force:
                for name in ordered_names:
                    _terminate_live_detachable_sessions(
                        name, hooks, reconciled_sessions.get(name)
                    )
                probes: list[object] = []
                busy_names: list[str] = []
                try:
                    for name in ordered_names:
                        probe = hooks.try_acquire_workload_exclusive(name)
                        if probe is None:
                            busy_names.append(name)
                        else:
                            probes.append(probe)
                finally:
                    for probe in reversed(probes):
                        hooks.release_lock(probe)
                for name in busy_names:
                    inspected = _inspect_lifecycle_target(
                        run, executable, environment, name
                    )
                    if inspected.status == "Running":
                        try:
                            _run_provider_checked(
                                run,
                                (executable, "stop", name),
                                environment,
                                "stop active workload before forced removal",
                            )
                            already_stopped.add(name)
                        except InfrastructureFailure as error:
                            raise _provider_lifecycle_failure(command) from error
                    elif inspected.status not in {"Stopped", "Crashed"}:
                        raise _failure(
                            f"Microsandbox {name!r} is {inspected.status!r}, "
                            "not removable"
                        )
                for name in ordered_names:
                    workload_locks.append(hooks.acquire_workload_exclusive(name))
            else:
                for name in ordered_names:
                    _require_no_live_detachable_sessions(
                        name, hooks, reconciled_sessions.get(name)
                    )
                busy_names = []
                for name in ordered_names:
                    workload = hooks.try_acquire_workload_exclusive(name)
                    if workload is None:
                        busy_names.append(name)
                    else:
                        workload_locks.append(workload)
                if busy_names:
                    raise _failure(
                        f"Sandbox '{busy_names[0]}' has an active LibreSBX workload; "
                        "retry after it finishes or use --force to stop it and wait."
                    )
            outcome = _execute_prepared_lifecycle_operation(
                command,
                operation,
                names,
                run=run,
                executable=executable,
                environment=environment,
                hooks=hooks,
                force=force,
                already_stopped=frozenset(already_stopped),
                stop_unmanaged=force,
            )
            consumed.update(names)
            return outcome
    finally:
        for workload in reversed(workload_locks):
            hooks.release_lock(workload)
        for admission in reversed(admission_locks):
            hooks.release_lock(admission)


def _require_no_live_detachable_sessions(
    name: str,
    hooks: MicrosandboxLifecycleHooks,
    observed: ReconciliationResult | None = None,
) -> None:
    if hooks.session_inventory is None:
        return
    result = observed if observed is not None else hooks.session_inventory(name)
    if not isinstance(result, ReconciliationResult):
        raise _failure("session provider returned an invalid reconciliation result")
    live = tuple(
        item.session_id
        for item in result.work_items
        if item.state is ReconciliationState.LIVE
    )
    if live:
        raise _failure(
            f"Sandbox '{name}' has an active detachable workload; retry after it "
            "finishes or use --force to terminate it before removal."
        )
    if result.ordinary_busy:
        raise _failure(
            f"Sandbox '{name}' has an active LibreSBX workload; retry after it "
            "finishes or use --force to stop it and wait."
        )
    if result.more_pending or any(
        item.state is ReconciliationState.UNCERTAIN
        for item in result.work_items
    ):
        raise _failure(
            f"Sandbox '{name}' detachable workload state is uncertain; inspect "
            "sessions and retry before changing its lifecycle."
        )


def _terminate_live_detachable_sessions(
    name: str,
    hooks: MicrosandboxLifecycleHooks,
    observed: ReconciliationResult | None = None,
) -> None:
    if hooks.session_inventory is None:
        return
    initial = observed if observed is not None else hooks.session_inventory(name)
    if not isinstance(initial, ReconciliationResult):
        raise _failure("session provider returned an invalid reconciliation result")
    if initial.more_pending or any(
        item.state is ReconciliationState.UNCERTAIN
        for item in initial.work_items
    ):
        raise _failure(
            f"Sandbox '{name}' detachable workload state is uncertain; forced "
            "removal did not stop or synchronize the sandbox."
        )
    live = tuple(
        item.session_id
        for item in initial.work_items
        if item.state is ReconciliationState.LIVE
    )
    if not live:
        return
    if live and hooks.terminate_session is None:
        raise _failure("session provider cannot terminate detachable workloads")
    for session_id in live:
        assert hooks.terminate_session is not None
        outcome = hooks.terminate_session(name, session_id)
        if (
            not isinstance(outcome, TerminalConnectionOutcome)
            or outcome.exit is None
        ):
            raise _failure(
                f"Forced removal could not confirm terminal state for session "
                f"{session_id.value!r}; the sandbox remains running."
            )
    observed = hooks.session_inventory(name)
    if not isinstance(observed, ReconciliationResult):
        raise _failure("session provider returned an invalid reconciliation result")
    if observed.more_pending or any(
        item.state in {ReconciliationState.LIVE, ReconciliationState.UNCERTAIN}
        for item in observed.work_items
    ):
        raise _failure(
            f"Forced removal could not observe every detachable workload terminal; "
            f"sandbox '{name}' remains running."
        )


def _execute_prepared_lifecycle_operation(
    command: str,
    operation: tuple[str, ...],
    names: tuple[str, ...],
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    force: bool,
    already_stopped: frozenset[str] = frozenset(),
    stop_unmanaged: bool = False,
) -> CommandOutcome:
    inspected_targets: list[_InspectedSandbox] = []
    managed_targets: set[str] = set()
    targets: dict[str, tuple[_InspectedSandbox, object]] = {}
    for name in dict.fromkeys(names):
        inspected = _inspect_lifecycle_target(run, executable, environment, name)
        inspected_targets.append(inspected)
        isolated = hooks.load_isolated(name, inspected.labels)
        # The lifecycle hook validates managed labels even when a live target
        # has no isolated generation to return.
        if inspected.labels.get(_MANAGED_LABEL) == "true":
            managed_targets.add(name)
        if isolated is not None:
            targets[name] = (inspected, isolated)

    docker_volumes = (
        tuple(
            volume
            for inspected in inspected_targets
            if (volume := _validated_managed_docker_volume(inspected))
            is not None
        )
        if command == "rm"
        else ()
    )

    synchronized: list[tuple[_InspectedSandbox, object, object | None]] = []
    with ExitStack() as locks:
        for name in sorted(targets):
            _inspected, isolated = targets[name]
            locks.enter_context(hooks.synchronization_lock(isolated))
        for name in targets:
            inspected, isolated = targets[name]
            try:
                (
                    refreshed,
                    current_isolated,
                    result,
                ) = _synchronize_lifecycle_target_locked(
                    inspected,
                    isolated,
                    reason=(
                        "pre-remove" if command == "rm" else "pre-stop"
                    ),
                    run=run,
                    executable=executable,
                    environment=environment,
                    hooks=hooks,
                    require_clean=command == "rm" and not force,
                )
            except MicrosandboxLifecycleSyncFailure as error:
                if command != "rm" or not force or not error.runtime_restored:
                    raise _pre_lifecycle_failure(command, error) from error
                warning = (
                    error.primary_safe_message
                    or "Git synchronization failed."
                )
                sandbox = sanitize_session_display(inspected.name)
                print(
                    f"Sandbox '{sandbox}': {warning}\n"
                    "Continuing forced removal; some changes may not have "
                    "synchronized.",
                    file=sys.stderr,
                )
                refreshed = inspected
                current_isolated = isolated
                result = None
            except InfrastructureFailure as error:
                raise _pre_lifecycle_failure(
                    command,
                    MicrosandboxLifecycleSyncFailure(
                        "pre-remove" if command == "rm" else "pre-stop",
                        _LifecyclePreparationFailure(
                            error, runtime_restored=False
                        ),
                    ),
                ) from error
            synchronized.append((refreshed, current_isolated, result))
        return _execute_synchronized_lifecycle_transition(
            command,
            operation,
            names,
            synchronized,
            inspected_targets=inspected_targets,
            managed_targets=managed_targets,
            already_stopped=already_stopped,
            stop_unmanaged=stop_unmanaged,
            docker_volumes=docker_volumes,
            run=run,
            executable=executable,
                environment=environment,
                hooks=hooks,
            )


def _execute_synchronized_lifecycle_transition(
    command: str,
    operation: tuple[str, ...],
    names: tuple[str, ...],
    synchronized: list[tuple[_InspectedSandbox, object, object | None]],
    *,
    inspected_targets: list[_InspectedSandbox],
    managed_targets: set[str],
    already_stopped: frozenset[str],
    stop_unmanaged: bool,
    docker_volumes: tuple[str, ...],
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
) -> CommandOutcome:
    if command == "stop":
        already_stopped = {
            inspected.name
            for inspected, _isolated, _result in synchronized
            if inspected.status in _LIFECYCLE_RECOVERY_VERBS
        }
        remaining = tuple(name for name in names if name not in already_stopped)
        if not remaining:
            return CommandOutcome(exit_code=0)
        command_index = operation.index("stop")
        operation = (*operation[: command_index + 1], *remaining)

    stopped_for_removal: list[str] = []
    if command == "rm":
        stopped_for_removal = [
            inspected.name
            for inspected in inspected_targets
            if inspected.status == "Running"
            and inspected.name not in already_stopped
            and (stop_unmanaged or inspected.name in managed_targets)
        ]
        if stopped_for_removal:
            try:
                _run_provider_checked(
                    run,
                    (executable, "stop", *stopped_for_removal),
                    environment,
                    "stop sandbox before removal",
                )
            except InfrastructureFailure as error:
                raise _provider_lifecycle_failure(command) from error

    def restore_running_after_failed_removal() -> None:
        if stopped_for_removal:
            _run_provider_checked(
                run,
                (executable, "start", "--quiet", *stopped_for_removal),
                environment,
                "restore running sandbox after failed removal",
            )

    try:
        if synchronized:
            completed = _run_provider_quiet(
                run, (executable, *operation), environment
            )
        else:
            completed = _run_provider(
                run, (executable, *operation), environment, f"{command} sandbox"
            )
    except InfrastructureFailure as primary:
        if command == "rm":
            try:
                restore_running_after_failed_removal()
            except InfrastructureFailure:
                pass
            raise _provider_lifecycle_failure(command) from primary
        raise
    outcome = CommandOutcome.from_returncode(completed.returncode)
    if completed.returncode != 0:
        if command == "rm":
            try:
                restore_running_after_failed_removal()
            except InfrastructureFailure:
                pass
    if synchronized and completed.returncode != 0:
        raise _provider_lifecycle_failure(command)
    if (
        command == "stop"
        and completed.returncode == 0
        and hooks.ports_stopped is not None
    ):
        stopped_names = frozenset(remaining)
        for inspected in inspected_targets:
            if (
                inspected.name in managed_targets
                and inspected.name in stopped_names
            ):
                hooks.ports_stopped(inspected.name, inspected.labels)
    if synchronized:
        if completed.stdout:
            sys.stdout.write(completed.stdout)
        if completed.stderr:
            sys.stderr.write(completed.stderr)
    if command == "rm" and completed.returncode == 0:
        if hooks.ports_removed is not None:
            for inspected in inspected_targets:
                if inspected.name in managed_targets:
                    hooks.ports_removed(inspected.name, inspected.labels)
        for _inspected, isolated, result in synchronized:
            hooks.removed(isolated, result)
        if hooks.clear_session_contexts is not None:
            for name in dict.fromkeys(names):
                hooks.clear_session_contexts(name)
        for volume_name in dict.fromkeys(docker_volumes):
            for attempt in range(3):
                try:
                    _run_provider_checked(
                        run,
                        (
                            executable,
                            "volume",
                            "rm",
                            "--quiet",
                            volume_name,
                        ),
                        environment,
                        "remove owned Docker volume",
                    )
                    break
                except InfrastructureFailure as error:
                    if attempt == 2:
                        raise _failure(
                            "Managed sandbox removal succeeded, but Docker "
                            f"volume '{volume_name}' was retained: "
                            f"{error.message}"
                        ) from error
                    time.sleep(0.25)
    return outcome


_LIFECYCLE_RECOVERY_VERBS = {"Stopped": "start", "Crashed": "restart"}


_PROVIDER_SECRET_HOSTS = {
    CODEX_OAUTH_SECRET_ENV: "chatgpt.com",
    CLAUDE_OAUTH_SECRET_ENV: "api.anthropic.com",
    OPENROUTER_SECRET: OPENROUTER_AUTHORITY,
    "OPENAI_API_KEY": "api.openai.com",
    "ANTHROPIC_API_KEY": "api.anthropic.com",
}


def _reload_secret(
    env_var: str, environment: Mapping[str, str], labels: Mapping[str, object]
) -> str | None:
    """Reload one declared secret using its original, source-specific logic.

    Most secrets (OPENAI_API_KEY, ANTHROPIC_API_KEY, ...) are plain host
    environment passthroughs: whatever the host currently exports for that
    name is already visible in `environment`, so there is nothing separate
    to reload. Codex and Claude OAuth are the exceptions: each is derived
    from a host credentials file rather than an ambient env var, using the
    same loader relied on when the sandbox was first created or reused.
    """

    if env_var == OPENROUTER_SECRET and labels.get(_AGENT_KIND_LABEL) == "opencode":
        try:
            return load_openrouter_key(environment)
        except ValueError:
            return None
    if env_var == CODEX_OAUTH_SECRET_ENV:
        if labels.get(_CODEX_AUTH_MODE_LABEL) != "oauth":
            return None
        home = environment.get("HOME")
        if not home:
            return None
        auth_path = os.path.join(home, _AGENT_AUTH_RELATIVE["codex"])
        try:
            credentials = load_codex_oauth_credentials(auth_path)
        except (OSError, ValueError):
            return None
        if credentials.account_identity != labels.get(_CODEX_ACCOUNT_ID_LABEL):
            raise _failure("Host Codex account does not match the selected sandbox.")
        return credentials.access_token
    if env_var == CLAUDE_OAUTH_SECRET_ENV:
        if labels.get(_CLAUDE_AUTH_MODE_LABEL) != "oauth":
            return None
        home = environment.get("HOME")
        if not home:
            return None
        credentials_path = os.path.join(home, _AGENT_AUTH_RELATIVE["claude"])
        profile_path = os.path.join(home, ".claude.json")
        try:
            credentials = load_claude_oauth_credentials(credentials_path, profile_path)
        except (OSError, ValueError):
            return None
        if credentials.account_identity != labels.get(_CLAUDE_ACCOUNT_ID_LABEL):
            raise _failure("Host Claude account does not match the selected sandbox.")
        return credentials.access_token
    return None


def _lifecycle_reconcile_secrets(
    run,
    executable: str,
    name: str,
    environment: Mapping[str, str],
    inspected: _InspectedSandbox,
) -> Mapping[str, str]:
    """Refresh whatever declared secrets this sandbox has a reload source for,
    and return the environment the subsequent start/restart call should use.

    `exec` can be the first thing to touch a sandbox after it crashed, long
    after whatever host shell originally supplied its secrets is gone.
    Microsandbox re-reads each declared secret from its *own* process
    environment when booting a sandbox; a `modify --secret` rotation alone
    (LibreSBX's existing mechanism for refreshing a live sandbox's outbound
    credentials) does not leave anything behind for a later `start`/
    `restart` to pick up, so a reloaded value is threaded into the returned
    environment as well as rotated via `modify`, so a running guest's
    outbound requests use the same fresh value. The set of required secrets
    comes from Microsandbox's own reported config, not anything
    LibreSBX-specific, so this covers every agent kind LibreSBX supports.
    A secret with no known reload source is left untouched for
    Microsandbox's own error to explain.
    """

    # Check the complete set before reading credentials or rotating any secret.
    providers: set[str] = set()
    for env_var, authority in inspected.declared_secrets:
        expected = _PROVIDER_SECRET_HOSTS.get(env_var)
        if expected is None:
            continue
        if env_var in providers or authority != expected:
            raise _failure(f"Invalid sandbox destination for {env_var}.")
        providers.add(env_var)

    pending = []
    for env_var, authority in inspected.declared_secrets:
        value = _reload_secret(env_var, environment, inspected.labels)
        if value is not None:
            pending.append((env_var, authority, value))

    recovery_environment = environment
    for env_var, authority, value in pending:
        if recovery_environment is environment:
            recovery_environment = dict(environment)
        recovery_environment[env_var] = value
        _run_provider_checked(
            run,
            (executable, "modify", "--secret",
             (f"{env_var}:headers=[Authorization]@{authority}"
              if env_var == OPENROUTER_SECRET and inspected.labels.get(_AGENT_KIND_LABEL) == "opencode"
              else f"{env_var}@{authority}"), name),
            recovery_environment,
            "reconcile sandbox secret",
        )
    return recovery_environment


def _require_lifecycle_oauth_admission(
    run,
    executable: str,
    environment: Mapping[str, str],
    inspected: _InspectedSandbox,
    *,
    force_incompatible: bool = False,
    guidance_selector: str | None = None,
    guidance_command: Sequence[str] = (),
) -> None:
    """Admit only current exact-header OAuth sandboxes to direct execution."""

    labels = inspected.labels
    oauth_boundaries = (
        (
            "Codex",
            labels.get(_CODEX_AUTH_MODE_LABEL),
            _codex_credential_boundary_labels(labels),
        ),
        (
            "Claude",
            labels.get(_CLAUDE_AUTH_MODE_LABEL),
            _claude_credential_boundary_labels(labels),
        ),
    )
    requires_exact_header = False
    for provider, auth_mode, boundary in oauth_boundaries:
        if auth_mode != "oauth":
            continue
        if boundary is None or boundary[0] != _OAUTH_BOUNDARY_SCHEMA:
            message = (
                f"Microsandbox {inspected.name!r} has an incompatible "
                f"{provider} OAuth credential boundary."
            )
            if not force_incompatible:
                retry = ["sbx", "exec", "--force"]
                if guidance_selector is not None:
                    retry.append(guidance_selector)
                retry.append("--")
                retry.extend(guidance_command)
                rendered_retry = shlex.join(retry)
                if not guidance_command:
                    rendered_retry += " COMMAND [ARG...]"
                raise _failure(
                    f"{message} Retry with `{rendered_retry}` "
                    "to access it anyway."
                )
            print(
                f"# Warning: {message} Continuing because --force was supplied.",
                file=sys.stderr,
                flush=True,
            )
            continue
        requires_exact_header = True
    if requires_exact_header:
        _require_supported_microsandbox(
            executable,
            environment=environment,
            dependencies=MicrosandboxDependencies(run=run),
            minimum_version=_EXACT_HEADER_MINIMUM_MICROSANDBOX_VERSION,
        )


def _execute_lifecycle_exec(
    operation: tuple[str, ...],
    name: str,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    force_incompatible_oauth: bool = False,
    guidance_selector: str | None = None,
    autostop_override: bool | None = None,
) -> CommandOutcome:
    isolated: object | None = None
    inspected: _InspectedSandbox | None = None
    completed: subprocess.CompletedProcess[object] | None = None
    pending_removal = False
    sync_failure: InfrastructureFailure | None = None
    should_stop = False

    def stop_after_exec() -> None:
        if not should_stop:
            return
        _run_provider_checked(
            run, (executable, "stop", "--quiet", name), environment,
            "autostop sandbox after command",
        )
        if hooks.ports_stopped is not None and inspected is not None:
            hooks.ports_stopped(name, inspected.labels)

    stop_effect = _CoordinatedEffect(
        stop_after_exec, consumes_runtime=True, requires_workload_exclusive=True
    )

    def execute(
        recovery: _SessionRecoveryState | None,
    ) -> CommandOutcome:
        nonlocal isolated, inspected, completed, pending_removal
        nonlocal sync_failure, should_stop
        workload = hooks.acquire_workload(name)
        try:
            inspected = _inspect_lifecycle_target(
                run, executable, environment, name
            )
            _require_lifecycle_oauth_admission(
                run,
                executable,
                environment,
                inspected,
                force_incompatible=force_incompatible_oauth,
                guidance_selector=guidance_selector,
                guidance_command=_exec_command_arguments(
                    operation,
                    expected_target=name,
                ),
            )
            isolated = hooks.load_isolated(name, inspected.labels)
            should_stop = (
                autostop_override if autostop_override is not None
                else hooks.exec_autostop(isolated, inspected.labels)
            )
            status = inspected.status
            recovery_verb = _LIFECYCLE_RECOVERY_VERBS.get(status or "")
            if recovery_verb is not None:
                recovery_environment = _lifecycle_reconcile_secrets(
                    run, executable, name, environment, inspected
                )
                _run_provider_checked(
                    run,
                    (executable, recovery_verb, "--quiet", name),
                    recovery_environment,
                    f"{recovery_verb} sandbox",
                )
                if recovery is not None:
                    recovery.rearm_restoration()
            elif status != "Running":
                raise _failure(
                    f"Microsandbox {name!r} is {status!r}, not runnable"
                )

            completed = _run_provider(
                run, (executable, *operation), environment, "run Microsandbox"
            )
            if recovery is not None and autostop_override is False:
                # An explicit keepalive also applies when session discovery
                # temporarily started an initially stopped sandbox.
                recovery.consume_restoration()
            try:
                pending_removal = hooks.removal_is_pending(name)
            except InfrastructureFailure:
                pending_removal = False
            if pending_removal:
                should_stop = False
                print(
                    f"Sandbox '{name}' workload ended while removal was pending; "
                    "LibreSBX will not remove it without a successful final Git "
                    "synchronization.",
                    file=sys.stderr,
                )
            outcome = CommandOutcome.from_returncode(completed.returncode)
            try:
                synchronize_after_exec()
            except InfrastructureFailure as error:
                sync_failure = error
            return outcome
        finally:
            hooks.release_lock(workload)

    def synchronize_after_exec() -> None:
        if (
            isolated is None
            or inspected is None
            or completed is None
            or pending_removal
        ):
            return
        current_isolated = isolated
        try:
            current_isolated = _revalidate_post_workload_target(
                inspected,
                isolated,
                run=run,
                executable=executable,
                environment=environment,
                hooks=hooks,
            )
            if current_isolated is None:
                return
            _synchronize_lifecycle_target(
                inspected,
                current_isolated,
                reason="post-exec",
                run=run,
                executable=executable,
                environment=environment,
                hooks=hooks,
            )
        except InfrastructureFailure as error:
            hooks.report_stale_snapshot(name, isolated)
            if completed.returncode != 0:
                message = (
                    render_microsandbox_sync_failure(error)
                    if isinstance(error, MicrosandboxLifecycleSyncFailure)
                    else error.message
                )
                print(
                    "Git synchronization also failed after workload failure: "
                    f"{message}",
                    file=sys.stderr,
                )
                return
            raise

    value, _session_result = coordinate_managed_workload(
        name,
        run=run,
        executable=executable,
        environment=environment,
        hooks=hooks,
        workload=execute,
        effect_after_workload=lambda: stop_effect if should_stop else None,
    )
    if not isinstance(value, CommandOutcome):
        raise _failure("coordinated Microsandbox execution returned invalid state")
    if sync_failure is not None:
        raise sync_failure
    return value


def _revalidate_post_workload_target(
    inspected: _InspectedSandbox,
    isolated: object,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    facts: MicrosandboxInvocationFacts | None = None,
) -> object | None:
    """Revalidate a post boundary while shared workload protection is held."""

    revalidate = hooks.revalidate_isolated or hooks.load_isolated
    current_isolated = revalidate(inspected.name, inspected.labels)
    if current_isolated is not None:
        if not hooks.same_generation(isolated, current_isolated):
            raise _failure(
                "isolated Git generation changed before post-workload "
                "synchronization"
            )
        refreshed = _inspect_lifecycle_target(
            run,
            executable,
            environment,
            inspected.name,
            facts=facts,
        )
        refreshed_isolated = hooks.load_isolated(
            inspected.name, refreshed.labels
        )
        if refreshed_isolated is None:
            raise _failure(
                "isolated Git labels disappeared before post-workload "
                "synchronization"
            )
        if not hooks.same_generation(isolated, refreshed_isolated):
            raise _failure(
                "isolated Git generation changed before post-workload "
                "synchronization"
            )
        return refreshed_isolated

    records, _names = _resolve_selector(
        run,
        (executable,),
        environment,
        inspected.name,
    )
    if any(record.get("name") == inspected.name for record in records):
        raise _failure(
            "isolated Git state disappeared before post-workload synchronization"
        )
    return None


def _synchronize_lifecycle_target(
    inspected: _InspectedSandbox,
    isolated: object,
    *,
    reason: str,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    require_clean: bool = False,
    facts: MicrosandboxInvocationFacts | None = None,
) -> object:
    with hooks.synchronization_lock(isolated):
        (
            _refreshed,
            _current_isolated,
            result,
        ) = _synchronize_lifecycle_target_locked(
            inspected,
            isolated,
            reason=reason,
            run=run,
            executable=executable,
            environment=environment,
            hooks=hooks,
            require_clean=require_clean,
            facts=facts,
        )
        return result


def _synchronize_lifecycle_target_locked(
    inspected: _InspectedSandbox,
    isolated: object,
    *,
    reason: str,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    require_clean: bool = False,
    facts: MicrosandboxInvocationFacts | None = None,
) -> tuple[_InspectedSandbox, object, object]:
    coordinated: _CoordinatedSynchronization | None = None
    try:
        with _coordinated_locked_runtime(
            inspected,
            isolated,
            run=run,
            executable=executable,
            environment=environment,
            hooks=hooks,
            facts=facts,
        ) as (refreshed, current_isolated):
            if require_clean and not hooks.worktree_is_clean(current_isolated):
                raise _DirtyWorktreeFailure(
                    f"Sandbox {inspected.name!r} has uncommitted Git changes; "
                    "commit them to a branch or retry removal with --force."
                )

            def synchronize_git() -> object:
                result = hooks.synchronize_locked(current_isolated)
                hooks.report_sync(inspected.name, result)
                return result

            coordinated = _coordinate_synchronization(
                reason=reason,
                isolated=current_isolated,
                writable_host_exposures=refreshed.writable_host_exposures,
                git_sync=synchronize_git,
                hooks=hooks,
            )
            result = coordinated.git_result
            assert coordinated.hook_outcome is not None
            if not coordinated.hook_outcome.succeeded:
                raise _SyncHookFailure(coordinated.hook_outcome)
            return refreshed, current_isolated, result
    except _LifecyclePreparationFailure as error:
        if coordinated is not None and coordinated.hook_outcome is not None:
            error.hook_outcome = coordinated.hook_outcome
        raise MicrosandboxLifecycleSyncFailure(reason, error) from error


@contextmanager
def _coordinated_locked_runtime(
    inspected: _InspectedSandbox,
    locked_isolated: object,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    facts: MicrosandboxInvocationFacts | None = None,
):
    """Inspect, optionally start, and restore one runtime under its sync lock."""

    refreshed = _inspect_lifecycle_target(
        run,
        executable,
        environment,
        inspected.name,
        facts=facts,
    )
    current_isolated = hooks.load_isolated(inspected.name, refreshed.labels)
    if current_isolated is None:
        raise _failure("isolated Git labels disappeared before synchronization")
    if not hooks.same_generation(locked_isolated, current_isolated):
        raise _failure("isolated Git generation changed before synchronization")
    recovery_verb = _LIFECYCLE_RECOVERY_VERBS.get(refreshed.status or "")
    temporarily_started = recovery_verb is not None
    if temporarily_started:
        _require_lifecycle_oauth_admission(run, executable, environment, refreshed)
        recovery_environment = _lifecycle_reconcile_secrets(
            run, executable, inspected.name, environment, refreshed
        )
        try:
            _run_provider_checked(
                run,
                (executable, recovery_verb, "--quiet", inspected.name),
                recovery_environment,
                f"temporarily {recovery_verb} sandbox for Git synchronization",
            )
            if facts is not None:
                facts.invalidate_sandbox(inspected.name)
        except InfrastructureFailure as primary:
            raise _LifecyclePreparationFailure(
                primary, runtime_restored=False
            ) from primary
    elif refreshed.status != "Running":
        raise _failure(
            f"Microsandbox {inspected.name!r} is "
            f"{refreshed.status!r}, not synchronizable"
        )
    try:
        yield refreshed, current_isolated
    except BaseException as primary:
        if temporarily_started:
            try:
                _run_provider_checked(
                    run,
                    (executable, "stop", inspected.name),
                    environment,
                    "restore stopped sandbox after failed Git synchronization",
                )
                if facts is not None:
                    facts.invalidate_sandbox(inspected.name)
            except InfrastructureFailure as cleanup:
                if isinstance(primary, InfrastructureFailure):
                    raise _LifecyclePreparationFailure(
                        primary,
                        runtime_restored=False,
                        restoration_failure=cleanup,
                    ) from cleanup
                raise primary.with_traceback(primary.__traceback__) from cleanup
        if isinstance(primary, InfrastructureFailure):
            raise _LifecyclePreparationFailure(
                primary, runtime_restored=True
            ) from primary
        raise
    else:
        if temporarily_started:
            try:
                _run_provider_checked(
                    run,
                    (executable, "stop", inspected.name),
                    environment,
                    "restore stopped sandbox after Git synchronization",
                )
                if facts is not None:
                    facts.invalidate_sandbox(inspected.name)
            except InfrastructureFailure as primary:
                raise _LifecyclePreparationFailure(
                    None,
                    runtime_restored=False,
                    restoration_failure=primary,
                ) from primary


def _execute_lifecycle_sync(
    name: str,
    *,
    fetch: bool = True,
    push: bool = True,
    run,
    guest_sync_run,
    executable: str,
    environment: Mapping[str, str],
    hooks: MicrosandboxLifecycleHooks,
    _coordinated: bool = False,
) -> MicrosandboxSyncOutcome:
    if not fetch and not push:
        raise ValueError("sync requires at least one direction")
    initial = _inspect_lifecycle_target(run, executable, environment, name)
    if initial.labels.get(_MANAGED_LABEL) != "true":
        raise _failure(
            "sync requires a LibreSBX-managed sandbox; launch it with 'sbx run' first"
        )
    workspace_mode = initial.labels.get(WORKSPACE_MODE_LABEL)
    if workspace_mode == "live-git":
        raise _failure(
            "sync is unavailable for a live-mounted Git sandbox because host and "
            "guest already share the worktree"
        )
    if workspace_mode == "live-non-git":
        raise _failure(
            "sync requires a sandbox launched from a Git worktree with "
            "isolation enabled"
        )
    if workspace_mode != "isolated-git":
        raise _failure("sync requires a managed isolated Git sandbox")
    isolated = hooks.load_isolated(name, initial.labels)
    if isolated is None:
        raise _failure("sync requires a managed isolated Git sandbox")
    if not _coordinated:
        if initial.status == "Running":
            session_result = (
                None
                if hooks.session_inventory is None
                else hooks.session_inventory(name)
            )
            if session_result is not None and not isinstance(
                session_result, ReconciliationResult
            ):
                raise _failure(
                    "session provider returned an invalid reconciliation result"
                )
            inventory_uncertain = (
                session_result is not None
                and (
                    session_result.more_pending
                    or any(
                        item.state is ReconciliationState.UNCERTAIN
                        for item in session_result.work_items
                    )
                )
            )
            if not inventory_uncertain:
                exclusive = hooks.try_acquire_workload_exclusive(name)
                if exclusive is None:
                    workload = hooks.acquire_workload(name)
                    try:
                        return _execute_lifecycle_sync(
                            name,
                            fetch=fetch,
                            push=push,
                            run=run,
                            guest_sync_run=guest_sync_run,
                            executable=executable,
                            environment=environment,
                            hooks=hooks,
                            _coordinated=True,
                        )
                    finally:
                        hooks.release_lock(workload)
                hooks.release_lock(exclusive)

        effect = _CoordinatedEffect(
            lambda: _execute_lifecycle_sync(
                name,
                fetch=fetch,
                push=push,
                run=run,
                guest_sync_run=guest_sync_run,
                executable=executable,
                environment=environment,
                hooks=hooks,
                _coordinated=True,
            )
        )
        session_result = _reconcile_detachable_sessions_with_recovery(
            name,
            run=run,
            executable=executable,
            environment=environment,
            hooks=hooks,
            coordinated_effect=effect,
        )
        live_only = bool(session_result.work_items) and all(
            item.state is ReconciliationState.LIVE
            for item in session_result.work_items
        )
        if session_result.ordinary_busy or live_only:
            workload = hooks.acquire_workload(name)
            try:
                if not effect.executed:
                    return _execute_lifecycle_sync(
                        name,
                        fetch=fetch,
                        push=push,
                        run=run,
                        guest_sync_run=guest_sync_run,
                        executable=executable,
                        environment=environment,
                        hooks=hooks,
                        _coordinated=True,
                    )
            finally:
                hooks.release_lock(workload)
        if _session_reconciliation_blocks_effects(session_result):
            return MicrosandboxSyncOutcome(
                outbound=(
                    SyncDirectionState.SKIPPED
                    if fetch
                    else SyncDirectionState.NOT_REQUESTED
                ),
                inbound=(
                    SyncDirectionState.SKIPPED
                    if push
                    else SyncDirectionState.NOT_REQUESTED
                ),
                runtime=(
                    SyncRuntimeState.RESTORED_STOPPED
                    if initial.status in _LIFECYCLE_RECOVERY_VERBS
                    else SyncRuntimeState.RUNNING
                ),
                blocked_reason=_sync_blocked_reason(session_result),
            )
        if not effect.executed or not isinstance(
            effect.value, MicrosandboxSyncOutcome
        ):
            raise _failure("coordinated Git synchronization did not run")
        if (
            initial.status in _LIFECYCLE_RECOVERY_VERBS
            and effect.value.runtime is not SyncRuntimeState.UNCERTAIN
        ):
            return replace(
                effect.value, runtime=SyncRuntimeState.RESTORED_STOPPED
            )
        return effect.value

    outbound = (
        SyncDirectionState.FAILED
        if fetch
        else SyncDirectionState.NOT_REQUESTED
    )
    inbound = (
        SyncDirectionState.SKIPPED
        if push
        else SyncDirectionState.NOT_REQUESTED
    )
    runtime = SyncRuntimeState.RUNNING
    outbound_result: DirectSyncResult | None = None
    inbound_result: InboundSyncResult | None = None
    outbound_category: str | None = None
    inbound_category: str | None = None
    guest_cleanup_failed = False
    host_cleanup_failed = False
    hook_outcome = SyncHooksOutcome()
    lifecycle_failure: MicrosandboxLifecycleSyncFailure | None = None
    coordinated: _CoordinatedSynchronization | None = None
    with hooks.synchronization_lock(isolated):
        try:
            with _coordinated_locked_runtime(
                initial,
                isolated,
                run=run,
                executable=executable,
                environment=environment,
                hooks=hooks,
            ) as (inspected, current_isolated):
                runtime = (
                    SyncRuntimeState.RESTORED_STOPPED
                    if inspected.status in _LIFECYCLE_RECOVERY_VERBS
                    else SyncRuntimeState.RUNNING
                )
                def synchronize_git() -> object:
                    nonlocal outbound
                    nonlocal inbound
                    nonlocal outbound_result
                    nonlocal inbound_result
                    nonlocal outbound_category
                    nonlocal inbound_category
                    nonlocal guest_cleanup_failed
                    nonlocal host_cleanup_failed
                    if fetch:
                        try:
                            outbound_result = hooks.synchronize_locked(
                                current_isolated
                            )
                            outbound = SyncDirectionState.COMPLETED
                        except InfrastructureFailure as error:
                            failure = _find_git_sync_failure(error)
                            outbound = (
                                SyncDirectionState.MAY_BE_PARTIAL
                                if failure is not None
                                and failure.refs_may_have_changed
                                else SyncDirectionState.FAILED
                            )
                            outbound_category = (
                                failure.category
                                if failure is not None
                                else "host-operation"
                            )
                    if push and outbound in _SUCCESSFUL_SYNC_DIRECTIONS:
                        try:
                            inbound_result = hooks.synchronize_inbound_locked(
                                current_isolated,
                                _guest_sync_operations(
                                    guest_sync_run,
                                    executable,
                                    environment,
                                    name,
                                ),
                            )
                            inbound = SyncDirectionState.COMPLETED
                            guest_cleanup_failed = (
                                inbound_result.guest_cleanup_failed
                            )
                        except InfrastructureFailure as error:
                            failure = _find_git_sync_failure(error)
                            inbound = (
                                SyncDirectionState.COMPLETED
                                if failure is not None
                                and failure.host_cleanup_failed
                                and failure.refs_may_have_changed
                                else SyncDirectionState.FAILED
                            )
                            inbound_category = (
                                failure.category
                                if failure is not None
                                else "host-operation"
                            )
                            if failure is not None:
                                guest_cleanup_failed = (
                                    failure.guest_cleanup_failed
                                )
                                host_cleanup_failed = (
                                    failure.host_cleanup_failed
                                )
                    return (outbound_result, inbound_result)

                coordinated = _coordinate_synchronization(
                    reason="sync",
                    isolated=current_isolated,
                    writable_host_exposures=(
                        inspected.writable_host_exposures
                    ),
                    git_sync=synchronize_git,
                    git_succeeded=lambda _result: (
                        outbound in _SUCCESSFUL_SYNC_DIRECTIONS
                        and inbound in _SUCCESSFUL_SYNC_DIRECTIONS
                        and not host_cleanup_failed
                    ),
                    hooks=hooks,
                )
                if coordinated.hook_outcome is not None:
                    hook_outcome = coordinated.hook_outcome
                    if not hook_outcome.succeeded:
                        raise _SyncHookFailure(hook_outcome)
        except _LifecyclePreparationFailure as error:
            if coordinated is not None and coordinated.hook_outcome is not None:
                error.hook_outcome = coordinated.hook_outcome
            lifecycle_failure = MicrosandboxLifecycleSyncFailure(
                "sync", error
            )
            if not error.runtime_restored:
                runtime = SyncRuntimeState.UNCERTAIN
            if outbound_result is None and outbound is SyncDirectionState.FAILED:
                outbound_category = outbound_category or "host-operation"

    return MicrosandboxSyncOutcome(
        outbound=outbound,
        inbound=inbound,
        runtime=runtime,
        outbound_result=outbound_result,
        inbound_result=inbound_result,
        outbound_failure_category=outbound_category,
        inbound_failure_category=inbound_category,
        guest_cleanup_failed=guest_cleanup_failed,
        host_cleanup_failed=host_cleanup_failed,
        hook_outcome=hook_outcome,
        lifecycle_failure=lifecycle_failure,
    )


def _sync_blocked_reason(
    result: ReconciliationResult,
) -> SyncBlockedReason:
    if any(
        item.state is ReconciliationState.UNCERTAIN
        for item in result.work_items
    ):
        return SyncBlockedReason.UNCERTAIN_SESSION
    if result.more_pending or any(
        item.state in {
            ReconciliationState.PENDING,
            ReconciliationState.RECONCILED,
        }
        for item in result.work_items
    ):
        return SyncBlockedReason.PENDING_RECONCILIATION
    if any(
        item.state is ReconciliationState.LIVE
        for item in result.work_items
    ):
        return SyncBlockedReason.LIVE_SESSION
    return SyncBlockedReason.ACTIVE_WORKLOAD


def _find_git_sync_failure(error: BaseException) -> GitSyncFailure | None:
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, GitSyncFailure):
            return current
        current = current.__cause__
    return None


def _guest_sync_operations(
    run,
    executable: str,
    environment: Mapping[str, str],
    sandbox_name: str,
) -> GuestSyncOperations:
    def checked(argv: Sequence[str]):
        try:
            if run is subprocess.run:
                limits = SyncLimits()
                completed = _run_with_bounded_output(
                    argv,
                    env=environment,
                    timeout=limits.wall_seconds,
                    output_limit=limits.stderr_bytes,
                )
                completed = _validate_bounded_output(
                    completed, limits.stderr_bytes
                )
            else:
                completed = run(
                    tuple(argv),
                    env=environment,
                    check=False,
                    capture_output=True,
                    **_TEXT_MODE,
                    timeout=SyncLimits().wall_seconds,
                )
        except GitSyncFailure:
            raise
        except (BoundedOutputExceeded, subprocess.TimeoutExpired) as error:
            raise GitSyncFailure("resource-limit") from error
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise GitSyncFailure("host-operation") from error
        if completed.returncode != 0:
            raise GitSyncFailure("transport")
        return completed

    def copy_bundle(host_path: str, guest_path: str) -> None:
        checked(
            (
                executable,
                "copy",
                host_path,
                f"{sandbox_name}:{guest_path}",
            )
        )
        checked(
            (
                executable,
                "exec",
                "--no-tty",
                "--quiet",
                "--user",
                "root",
                sandbox_name,
                "--",
                "chmod",
                "0444",
                "--",
                guest_path,
            )
        )

    def execute(guest_root: str, command: Sequence[str]) -> str | bytes:
        completed = checked(
            (
                executable,
                "exec",
                "--no-tty",
                "--quiet",
                "--workdir",
                guest_root,
                sandbox_name,
                "--",
                *command,
            )
        )
        return completed.stdout

    def remove_temporary(guest_path: str) -> None:
        checked(
            (
                executable,
                "exec",
                "--no-tty",
                "--quiet",
                "--user",
                "root",
                sandbox_name,
                "--",
                "rm",
                "-f",
                "--",
                guest_path,
            )
        )

    return GuestSyncOperations(copy_bundle, execute, remove_temporary)


def _safe_git_sync_message(
    failure: InfrastructureFailure | None,
) -> str | None:
    if failure is None:
        return None
    allowed = frozenset(GitSyncFailure._MESSAGES.values())
    return failure.message if failure.message in allowed else None


def _safe_lifecycle_message(
    failure: InfrastructureFailure | None,
) -> str | None:
    if isinstance(failure, (_DirtyWorktreeFailure, _SyncHookFailure)):
        return failure.message
    return _safe_git_sync_message(failure)


def _pre_lifecycle_failure(
    command: str,
    failure: MicrosandboxLifecycleSyncFailure,
) -> InfrastructureFailure:
    if isinstance(failure.primary, _DirtyWorktreeFailure):
        return _failure(failure.primary.message)

    return failure


def _provider_lifecycle_failure(command: str) -> InfrastructureFailure:
    affected_state = (
        "runtime/removal status" if command == "rm" else "runtime status"
    )
    return _failure(
        f"Managed {command} failed after Microsandbox was invoked. Isolated state "
        f"was preserved, but sandbox {affected_state} may have changed; inspect "
        "the sandbox, repair the failure, and retry."
    )


def _inspect_lifecycle_target(
    run,
    executable,
    environment,
    name,
    *,
    facts: MicrosandboxInvocationFacts | None = None,
) -> _InspectedSandbox:
    if facts is not None:
        document = _invocation_inspection(
            run, executable, environment, name, facts
        )
    else:
        completed = _run_provider_captured(
            run,
            (executable, "inspect", "--format", "json", name),
            environment,
            "inspect sandbox",
        )
        try:
            document = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure("Microsandbox returned invalid inspect JSON") from error
        if not isinstance(document, dict):
            raise _failure("Microsandbox inspect JSON is not an object")
    active = _inspection_config(document)
    labels = active.get("labels") if isinstance(active, dict) else None
    return _InspectedSandbox(
        name=name,
        status=document.get("status") if isinstance(document.get("status"), str) else None,
        labels=labels if isinstance(labels, dict) else {},
        declared_secrets=_inspection_declared_secrets(active),
        writable_host_exposures=_inspection_writable_host_exposures(active),
        mounts=_inspection_mounts(active),
    )


def _inspection_mounts(
    active_config: Mapping[str, object] | None,
) -> tuple[Mapping[str, object], ...]:
    if not isinstance(active_config, dict):
        return ()
    mounts = active_config.get("mounts")
    if not isinstance(mounts, list):
        return ()
    return tuple(item for item in mounts if isinstance(item, dict))


def _validated_managed_docker_volume(
    inspected: _InspectedSandbox,
) -> str | None:
    """Bind destructive Docker cleanup to one exact managed sandbox mount."""

    schema = inspected.labels.get(_DOCKER_SCHEMA_LABEL)
    if schema is None:
        return None
    if (
        inspected.labels.get(_MANAGED_LABEL) != "true"
        or schema != _DOCKER_SCHEMA_VERSION
    ):
        raise _failure(
            f"Refusing to remove sandbox '{inspected.name}' with an unowned or "
            "unsupported Docker identity."
        )
    effective = inspected.labels.get(_DOCKER_EFFECTIVE_LABEL)
    if effective == "off":
        if inspected.labels.get(_DOCKER_VOLUME_LABEL) is not None:
            raise _failure(
                f"Refusing to remove sandbox '{inspected.name}' with a "
                "conflicting Docker volume label."
            )
        return None
    if effective != "on":
        raise _failure(
            f"Refusing to remove sandbox '{inspected.name}' with unresolved "
            "Docker capability."
        )
    identity = inspected.labels.get(_IDENTITY_LABEL)
    if not isinstance(identity, str) or re.fullmatch(r"[0-9a-f]{64}", identity) is None:
        raise _failure(
            f"Refusing to remove sandbox '{inspected.name}' with an invalid "
            "managed identity."
        )
    expected = f"libresbx-docker-{identity}"
    if inspected.labels.get(_DOCKER_VOLUME_LABEL) != expected:
        raise _failure(
            f"Refusing to remove sandbox '{inspected.name}' with a Docker "
            "volume collision."
        )
    docker_mounts = [
        mount
        for mount in inspected.mounts
        if mount.get("guest") == _DOCKER_DATA_PATH
    ]
    runtime_mounts = [
        mount
        for mount in inspected.mounts
        if mount.get("guest") == _DOCKER_RUNTIME_PATH
    ]
    if (
        len(docker_mounts) != 1
        or docker_mounts[0].get("type") != "Named"
        or docker_mounts[0].get("name") != expected
        or len(runtime_mounts) != 1
        or runtime_mounts[0].get("type") != "Tmpfs"
    ):
        raise _failure(
            f"Refusing to remove sandbox '{inspected.name}' because its exact "
            "Docker mounts could not be verified."
        )
    return expected


def _inspection_writable_host_exposures(
    active_config: Mapping[str, object] | None,
) -> tuple[str, ...]:
    """Return host paths in the target's active writable bind table."""

    if not isinstance(active_config, dict):
        return ()
    mounts = active_config.get("mounts")
    if not isinstance(mounts, list):
        return ()
    exposures: list[str] = []
    for mount in mounts:
        if not isinstance(mount, dict) or mount.get("type") != "Bind":
            continue
        options = mount.get("options")
        if isinstance(options, dict) and options.get("readonly") is True:
            continue
        host = mount.get("host")
        if isinstance(host, str):
            exposures.append(host)
    return tuple(exposures)


def _inspection_declared_secrets(
    active_config: Mapping[str, object] | None,
) -> tuple[tuple[str, str], ...]:
    """Return (env_var, authority) pairs Microsandbox reports this sandbox
    needs, straight from its own config rather than anything LibreSBX
    tracks separately."""

    if not isinstance(active_config, dict):
        return ()
    network = active_config.get("network")
    secrets = network.get("secrets") if isinstance(network, dict) else None
    declared = secrets.get("secrets") if isinstance(secrets, dict) else None
    if not isinstance(declared, list):
        return ()
    pairs: list[tuple[str, str]] = []
    for entry in declared:
        if not isinstance(entry, dict) or not isinstance(entry.get("env_var"), str):
            continue
        allowed_hosts = entry.get("allowed_hosts")
        if entry["env_var"] in _PROVIDER_SECRET_HOSTS:
            # Keep ambiguous declarations visible to recovery, even when no
            # exact host can be parsed. Other lifecycle operations may stop
            # or remove a sandbox with an obsolete configuration.
            if (not isinstance(allowed_hosts, list) or len(allowed_hosts) != 1
                    or not isinstance(allowed_hosts[0], dict)
                    or not isinstance(allowed_hosts[0].get("exact"), str)):
                pairs.append((entry["env_var"], ""))
                continue
        authority = None
        if isinstance(allowed_hosts, list):
            for host in allowed_hosts:
                if isinstance(host, dict) and isinstance(host.get("exact"), str):
                    authority = host["exact"]
                    break
        if authority is not None:
            pairs.append((entry["env_var"], authority))
    return tuple(pairs)


def _run_provider(run, argv, environment, operation):
    try:
        return run(argv, env=environment, check=False)
    except (OSError, ValueError) as error:
        raise _failure(f"Could not {operation}: {error}") from error


@dataclass(frozen=True)
class _InventoryRecord:
    provider: Mapping[str, object]
    name: str
    status: str
    image: str
    age: str
    sessions: int | None
    dirty: DirtyState
    docker: "_DockerInventory" = field(
        default_factory=lambda: _DockerInventory()
    )
    host_cwd: str | None = None


@dataclass(frozen=True)
class _DockerInventory:
    state: DockerState = DockerState.UNAVAILABLE
    image_digest: str | None = None
    root_capacity: str | None = None
    docker_capacity: str | None = None
    mount: str | None = None
    volume: str | None = None
    init_source: str | None = None
    schema: bool = False

    def document(self) -> dict[str, object]:
        return {
            "image_digest": self.image_digest,
            "root": {
                "logical_capacity": self.root_capacity,
                "physical_allocation": "not-observable",
            },
            "docker": {
                "state": self.state.value,
                "logical_capacity": self.docker_capacity,
                "physical_allocation": (
                    "not-observable" if self.mount is not None else None
                ),
                "mount": self.mount,
                "volume": self.volume,
                "init_source": self.init_source,
            },
        }


def _execute_inventory_list(
    *,
    selector: str | None,
    output: str,
    run,
    prefix: Sequence[str],
    environment: Mapping[str, str],
    hooks: MicrosandboxInventoryHooks | None,
) -> CommandOutcome:
    if output not in _LIST_OUTPUTS:
        raise ValueError("invalid LibreSBX list output mode")
    list_argv = [*prefix, "list", "--format", "json"]
    name_fragment: str | None = None
    directory_matches: set[str] | None = None
    if selector not in {None, "/"}:
        if os.path.isdir(selector):
            document, matched_names = _resolve_selector(
                run,
                prefix,
                environment,
                selector,
                current_directory=os.getcwd(),
            )
            directory_matches = set(matched_names)
        else:
            name_fragment = selector

    if directory_matches is None:
        listed = _run_provider_captured(
            run,
            tuple(list_argv),
            environment,
            "list sandboxes",
        )
        try:
            document = json.loads(listed.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure("Microsandbox returned invalid list JSON") from error
        if not isinstance(document, list) or any(
            not isinstance(item, dict) for item in document
        ):
            raise _failure("Microsandbox list JSON is not an array of objects")

    records = [
        item
        for item in document
        if _valid_inventory_name(item.get("name"))
        and (
            directory_matches is None
            or item["name"] in directory_matches
        )
        and (
            name_fragment is None
            or name_fragment in item["name"]
        )
    ]
    if output == "quiet":
        for item in records:
            sys.stdout.write(f"{sanitize_session_display(item['name'])}\n")
        return CommandOutcome(exit_code=0)

    inventory = tuple(
        _enrich_inventory_record(
            item,
            run=run,
            prefix=prefix,
            environment=environment,
            hooks=hooks,
        )
        for item in records
    )
    if output == "json":
        encoded = []
        for item in inventory:
            provider = dict(item.provider)
            provider["sessions"] = item.sessions
            provider["dirty"] = item.dirty.value
            if item.docker.schema:
                provider["libresbx"] = item.docker.document()
            encoded.append(provider)
        sys.stdout.write(json.dumps(encoded) + "\n")
    else:
        sys.stdout.write(
            _render_inventory_table(
                inventory,
                color=sys.stdout.isatty() and "NO_COLOR" not in environment,
                show_cwd=selector == "/",
            )
        )
    return CommandOutcome(exit_code=0)


def _valid_inventory_name(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _enrich_inventory_record(
    provider: Mapping[str, object],
    *,
    run,
    prefix: Sequence[str],
    environment: Mapping[str, str],
    hooks: MicrosandboxInventoryHooks | None,
) -> _InventoryRecord:
    name = provider["name"]
    assert isinstance(name, str)
    status_value = provider.get("status")
    image_value = provider.get("image")
    created_value = provider.get("created_at")
    status = status_value if isinstance(status_value, str) else "unknown"
    image = image_value if isinstance(image_value, str) else "?"
    age = _format_inventory_age(created_value)
    sessions: int | None = None
    dirty = DirtyState.UNKNOWN
    inspected = (
        _inventory_inspection(run, prefix, environment, name)
        if hooks is not None
        else None
    )
    active = _inspection_config(inspected) if inspected is not None else None
    labels_value = active.get("labels") if isinstance(active, dict) else None
    labels = (
        labels_value
        if isinstance(labels_value, dict)
        else {}
        if isinstance(active, dict) and "labels" not in active
        else None
    )
    host_cwd = labels.get(_HOST_CWD_LABEL) if labels is not None else None
    if not (
        labels is not None
        and labels.get(_MANAGED_LABEL) == "true"
        and isinstance(host_cwd, str)
        and os.path.isabs(host_cwd)
    ):
        host_cwd = None
    docker = _inventory_docker(
        active=active,
        labels=labels,
    )
    if hooks is not None:
        try:
            candidate = hooks.sessions(name) if status == "Running" else None
        except (InfrastructureFailure, OSError, ValueError):
            candidate = None
        if (
            isinstance(candidate, int)
            and not isinstance(candidate, bool)
            and candidate >= 0
        ):
            sessions = candidate
        if labels is not None:
            try:
                dirty_candidate = hooks.dirty(
                    name,
                    status_value if isinstance(status_value, str) else None,
                    labels,
                )
            except (InfrastructureFailure, OSError, ValueError):
                dirty_candidate = DirtyState.UNKNOWN
            if isinstance(dirty_candidate, DirtyState):
                dirty = dirty_candidate
    return _InventoryRecord(
        provider, name, status, image, age, sessions, dirty, docker,
        host_cwd=host_cwd,
    )


def _inventory_inspection(
    run,
    prefix: Sequence[str],
    environment: Mapping[str, str],
    name: str,
) -> dict[str, object] | None:
    try:
        inspected = _run_provider_captured(
            run,
            (*prefix, "inspect", "--format", "json", name),
            environment,
            "inspect sandbox for inventory",
        )
        document = json.loads(inspected.stdout)
    except (InfrastructureFailure, TypeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict):
        return None
    return document


def _inventory_docker(
    *,
    active: Mapping[str, object] | None,
    labels: Mapping[str, object] | None,
) -> _DockerInventory:
    if not isinstance(labels, dict) or labels.get(_DOCKER_SCHEMA_LABEL) not in {
        "1",
        _DOCKER_SCHEMA_VERSION,
    }:
        return _DockerInventory()

    def label(key: str) -> str | None:
        value = labels.get(key)
        return sanitize_session_display(value) if isinstance(value, str) else None

    effective = label(_DOCKER_EFFECTIVE_LABEL)
    volume = label(_DOCKER_VOLUME_LABEL) if effective == "on" else None
    mount = None
    if volume is not None:
        for candidate in _inspection_mounts(active):
            options = candidate.get("options")
            if (
                candidate.get("type") == "Named"
                and candidate.get("name") == volume
                and candidate.get("guest") == _DOCKER_DATA_PATH
                and isinstance(options, dict)
                and options.get("readonly") is False
            ):
                mount = _DOCKER_DATA_PATH
                break

    state = (
        DockerState.AVAILABLE
        if effective == "on" and mount is not None
        else DockerState.UNAVAILABLE
    )
    digest = label(_IMAGE_MANIFEST_LABEL)
    if digest is not None and _MANIFEST_DIGEST.fullmatch(digest) is None:
        digest = None
    init_source = label(_DOCKER_INIT_SOURCE_LABEL)
    if init_source not in {item.value for item in DockerInitSource}:
        init_source = None
    return _DockerInventory(
        state=state,
        image_digest=digest,
        root_capacity=label(_ROOT_SIZE_LABEL),
        docker_capacity=(label(_DOCKER_SIZE_LABEL) if mount is not None else None),
        mount=mount,
        volume=volume if mount is not None else None,
        init_source=init_source,
        schema=True,
    )


def _format_inventory_age(
    value: object,
    *,
    now: datetime | None = None,
) -> str:
    if not isinstance(value, str):
        return "?"
    try:
        created = datetime.fromisoformat(value)
    except ValueError:
        return "?"
    if created.tzinfo is None:
        return "?"
    observed_at = now or datetime.now(timezone.utc)
    seconds = max(0, int((observed_at - created).total_seconds()))
    if seconds < 60:
        return "<1m"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h"
    days = hours // 24
    if days < 14:
        return f"{days}d"
    if days < 365:
        return f"{days // 7}w"
    return f"{days // 365}y"


def _render_inventory_table(
    records: Sequence[_InventoryRecord],
    *,
    color: bool,
    show_cwd: bool = False,
) -> str:
    if not records:
        return ""

    headers = ["NAME", "AGE", "IMAGE", "STATUS"]
    if show_cwd:
        headers.append("CWD")
    values = []
    for record in records:
        row = [
            sanitize_session_display(record.name),
            record.age,
            sanitize_session_display(record.image),
            _inventory_display_status(record),
        ]
        if show_cwd:
            row.append(
                sanitize_session_display(record.host_cwd) if record.host_cwd else "-"
            )
        values.append(row)
    widths = [
        max([len(header), *(len(row[index]) for row in values)])
        for index, header in enumerate(headers)
    ]

    header_line = "  ".join(
        header.ljust(width) if index < len(headers) - 1 else header
        for index, (header, width) in enumerate(zip(headers, widths))
    )
    if color:
        header_line = f"\x1b[36;1m{header_line}\x1b[0m"
    lines = [header_line]
    for record, row in zip(records, values):
        cells = [
            value.ljust(width) if index < len(row) - 1 else value
            for index, (value, width) in enumerate(zip(row, widths))
        ]
        if color:
            if record.status == "Running":
                cells[3] = f"\x1b[32;1m{cells[3]}\x1b[0m"
            elif record.status == "Stopped":
                cells[3] = f"\x1b[2m{cells[3]}\x1b[0m"
        lines.append("  ".join(cells))
    return "\n".join(lines) + "\n"


def _inventory_display_status(record: _InventoryRecord) -> str:
    """Compact activity and Git evidence into the provider status value."""

    status = sanitize_session_display(record.status)
    if record.status == "Running" and record.sessions:
        status = f"{status} {record.sessions}"
    if record.dirty is DirtyState.YES:
        status = f"{status}*"
    return status


def _associated_provider_records(
    run,
    prefix,
    environment,
    directory: str,
) -> tuple[list[Mapping[str, object]], tuple[str, ...]]:
    listed = _run_provider_captured(
        run,
        (
            *prefix,
            "list",
            "--format",
            "json",
            "--label",
            f"{_MANAGED_LABEL}=true",
            "--label",
            f"{_HOST_CWD_LABEL}={directory}",
        ),
        environment,
        "list sandboxes",
    )
    try:
        records = json.loads(listed.stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise _failure("Microsandbox returned invalid list JSON") from error
    if not isinstance(records, list) or any(
        not isinstance(item, dict) for item in records
    ):
        raise _failure("Microsandbox list JSON is not an array of objects")
    names = tuple(
        name
        for item in records
        if isinstance((name := item.get("name")), str)
    )
    return records, names


def _resolve_selector(
    run,
    prefix,
    environment,
    selector,
    *,
    singular: bool = False,
    current_directory: str | None = None,
    local_first_singular: bool = False,
    prefer_local_name: bool = True,
):
    if local_first_singular and (not singular or current_directory is None):
        raise ValueError(
            "local-first selection requires one sandbox and a current directory"
        )
    if local_first_singular and selector == "/":
        raise SandboxResolutionError(
            SandboxResolutionReason.INVALID,
            selector,
        )
    if selector is None:
        if current_directory is None:
            raise ValueError(
                "omitted selector resolution requires a current directory"
            )
        records, names = _associated_provider_records(
            run,
            prefix,
            environment,
            current_directory,
        )
        if len(names) == 1:
            return records, [names[0]]
        raise SandboxResolutionError(
            (
                SandboxResolutionReason.MISSING
                if not names
                else SandboxResolutionReason.AMBIGUOUS
            ),
            current_directory,
            names,
        )
    if local_first_singular:
        normalized = normalize_sandbox_selector(
            selector,
            current_directory=current_directory,
        )
        if normalized.kind is SandboxSelectorKind.DIRECTORY:
            records, names = _associated_provider_records(
                run,
                prefix,
                environment,
                normalized.value,
            )
            if len(names) == 1:
                return records, [names[0]]
            raise SandboxResolutionError(
                (
                    SandboxResolutionReason.MISSING
                    if not names
                    else SandboxResolutionReason.AMBIGUOUS
                ),
                selector,
                names,
            )
        local_records, local_names = _associated_provider_records(
            run,
            prefix,
            environment,
            current_directory,
        )
        try:
            selected = resolve_singular_sandbox(
                tuple(
                    SandboxRecord(name, current_directory)
                    for name in local_names
                ),
                selector,
                current_directory=current_directory,
            )
        except SandboxResolutionError as error:
            if error.reason is not SandboxResolutionReason.MISSING:
                raise
        else:
            return local_records, [selected.name]
    listed = _run_provider_captured(
        run,
        (*prefix, "list", "--format", "json"),
        environment,
        "list sandboxes",
    )
    try:
        records = json.loads(listed.stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise _failure("Microsandbox returned invalid list JSON") from error
    if not isinstance(records, list) or any(
        not isinstance(item, dict) for item in records
    ):
        raise _failure("Microsandbox list JSON is not an array of objects")

    cwd = os.getcwd() if current_directory is None else current_directory
    named = [item for item in records if isinstance(item.get("name"), str)]
    if selector == "/" and not singular:
        return records, [item["name"] for item in named]
    if local_first_singular:
        selected = resolve_singular_sandbox(
            tuple(SandboxRecord(item["name"]) for item in named),
            selector,
            current_directory=current_directory,
        )
        return records, [selected.name]
    if prefer_local_name and current_directory is not None and not os.path.isdir(selector):
        global_matches = [
            item["name"] for item in named if selector in item["name"]
        ]
        exact = [name for name in global_matches if name == selector]
        if exact:
            return records, exact
        if len(global_matches) > 1:
            _local_records, local_names = _associated_provider_records(
                run,
                prefix,
                environment,
                current_directory,
            )
            local_matches = [
                name for name in local_names if selector in name
            ]
            if len(local_matches) == 1:
                return records, local_matches
    normalized_selector = normalize_sandbox_selector(
        selector,
        current_directory=cwd,
    )
    directory_selector = (
        normalized_selector.kind is SandboxSelectorKind.DIRECTORY
    )
    name_fragment = (
        normalized_selector.value
        if normalized_selector.kind is SandboxSelectorKind.NAME
        and normalized_selector.value
        else None
    )
    selection_scope = _normalized_provider_names(
        named,
        name_fragment=name_fragment,
    )
    neutral: list[tuple[Mapping[str, object], SandboxRecord]] = []
    for item, normalized_record in selection_scope:
        launch_directory = None
        needs_launch_directory = directory_selector or (
            singular and len(selection_scope) > 1
        )
        if not needs_launch_directory:
            neutral.append((item, normalized_record))
            continue
        inspected = _run_provider_captured(
            run,
            (*prefix, "inspect", "--format", "json", item["name"]),
            environment,
            "inspect sandbox",
        )
        try:
            document = json.loads(inspected.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure("Microsandbox returned invalid inspect JSON") from error
        active = _inspection_config(document) if isinstance(document, dict) else None
        labels = active.get("labels") if isinstance(active, dict) else None
        if (
            isinstance(labels, dict)
            and labels.get(_MANAGED_LABEL) == "true"
            and isinstance(labels.get(_HOST_CWD_LABEL), str)
            and os.path.isabs(labels[_HOST_CWD_LABEL])
        ):
            launch_directory = labels[_HOST_CWD_LABEL]
        neutral.append((item, SandboxRecord(item["name"], launch_directory)))

    if singular:
        selected = resolve_singular_sandbox(
            tuple(record for _item, record in neutral),
            selector,
            current_directory=cwd,
        )
        provider_name = next(
            item["name"] for item, record in neutral if record is selected
        )
        return records, [provider_name]
    matches = match_sandboxes(
        tuple(record for _item, record in neutral),
        selector,
        current_directory=cwd,
        exact_preference=False,
    )
    matched_ids = {id(record) for record in matches}
    return records, [
        item["name"] for item, record in neutral if id(record) in matched_ids
    ]


def resolve_port_sandbox(
    selector: str | None,
    *,
    run,
    executable: str,
    environment: Mapping[str, str],
    current_directory: str,
) -> str:
    """Resolve one ports target through the ordinary provider selector."""

    _records, names = _resolve_selector(
        run,
        (executable,),
        environment,
        selector,
        singular=True,
        current_directory=current_directory,
        local_first_singular=True,
    )
    if len(names) != 1:
        raise SandboxResolutionError(
            SandboxResolutionReason.MISSING,
            selector,
        )
    return names[0]


def _safe_sync_provider_run(run):
    """Suppress provider-controlled diagnostics for the explicit sync command."""

    def safe_run(argv, **kwargs):
        try:
            completed = run(argv, **kwargs)
        except (OSError, ValueError) as error:
            raise _failure("Git synchronization failed (provider).") from error
        if completed.returncode != 0:
            raise _failure("Git synchronization failed (provider).")
        return completed

    return safe_run


def _run_provider_captured(run, argv, environment, operation):
    try:
        completed = run(
            argv,
            env=environment,
            check=False,
            capture_output=True,
            **_TEXT_MODE,
        )
    except (OSError, ValueError) as error:
        raise _failure(f"Could not {operation}: {error}") from error
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown error").strip()
        raise _failure(f"Could not {operation}: {detail}")
    return completed


def _run_provider_checked(
    run,
    argv,
    environment,
    operation,
    *,
    failure_diagnostic: Callable[[], str | None] | None = None,
    stream_output: bool = False,
):
    try:
        completed = run(
            argv,
            env=environment,
            check=False,
            **_TEXT_MODE,
            **(
                {"stdout": sys.stderr, "stderr": sys.stderr}
                if stream_output
                else {"capture_output": True}
            ),
        )
    except (OSError, ValueError) as error:
        raise _failure(f"Could not {operation}: {error}") from error
    if completed.returncode != 0:
        diagnostic = (
            failure_diagnostic() if failure_diagnostic is not None else None
        ) or _provider_failure_diagnostic(completed.stderr)
        suffix = f": {diagnostic}" if diagnostic else ""
        raise _failure(
            f"Could not {operation}; Microsandbox exited with status "
            f"{completed.returncode}{suffix}"
        )


def _provider_failure_diagnostic(stderr: str | bytes | None) -> str | None:
    """Select one bounded terminal-safe provider error line."""

    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", "replace")
    for raw_line in reversed((stderr or "").splitlines()):
        diagnostic = sanitize_session_display(raw_line).strip()
        if not diagnostic:
            continue
        if len(diagnostic) > _PROVIDER_DIAGNOSTIC_DISPLAY_LIMIT:
            diagnostic = (
                diagnostic[: _PROVIDER_DIAGNOSTIC_DISPLAY_LIMIT - 3] + "..."
            )
        return diagnostic
    return None


def _session_recovery_log_diagnostic(
    run,
    executable: str,
    environment: Mapping[str, str],
    name: str,
) -> str | None:
    """Return the latest bounded system error after a failed recovery start."""

    argv = (
        executable,
        "logs",
        "--error",
        "--source",
        "system",
        "--since",
        "5m",
        "--tail",
        "20",
        "--grep",
        "(?i)(error|fail|fatal|panic)",
        "--no-color",
        name,
    )
    try:
        completed = run(
            argv,
            env=environment,
            check=False,
            capture_output=True,
            **_TEXT_MODE,
        )
    except (OSError, ValueError):
        return None
    if completed.returncode != 0:
        return None
    return _provider_failure_diagnostic(completed.stdout)


def _run_provider_quiet(run, argv, environment):
    try:
        return run(
            argv,
            env=environment,
            check=False,
            capture_output=True,
            **_TEXT_MODE,
        )
    except (OSError, ValueError) as error:
        raise _failure("Managed lifecycle operation could not be started") from error


def _inspection_config(
    inspected: Mapping[str, object],
) -> Mapping[str, object] | None:
    active = inspected.get("active_config")
    if isinstance(active, dict):
        return active
    configured = inspected.get("config")
    status = inspected.get("status")
    if status in _LIFECYCLE_RECOVERY_VERBS and isinstance(configured, dict):
        return configured
    return None


class MicrosandboxSession:
    """Create or reconnect one persistent VM and execute a command in it."""

    def __init__(
        self,
        plan: MicrosandboxPlan,
        *,
        executable: str,
        host_environment: Mapping[str, str],
        progress: Callable[[str], None] | None = None,
        ready: Callable[[MicrosandboxPlan], None] | None = None,
        progress_interval: float | None = None,
        verbose: bool = False,
        dependencies: MicrosandboxDependencies | None = None,
        workspace_hooks: MicrosandboxWorkspaceHooks | None = None,
        fallback_plan: MicrosandboxPlan | None = None,
        fallback_workspace_hooks: MicrosandboxWorkspaceHooks | None = None,
        lifecycle_hooks: MicrosandboxLifecycleHooks | None = None,
        facts: MicrosandboxInvocationFacts | None = None,
        existing: bool | None = None,
        persist_selection: bool = True,
    ) -> None:
        if not os.path.isabs(executable):
            raise ValueError("Microsandbox executable must be an absolute path")
        if progress_interval is not None and progress_interval <= 0:
            raise ValueError("progress interval must be positive")
        self.plan = plan
        self.executable = executable
        secret_names = {name for name, _authority in plan.secrets}
        self._environment = {
            name: value
            for name, value in host_environment.items()
            if name not in secret_names
        }
        resolved_dependencies = dependencies or MicrosandboxDependencies()
        self._run = resolved_dependencies.run
        self._bounded_probe_run = (
            resolved_dependencies.bounded_run
            if resolved_dependencies.bounded_run is not None
            else None
        )
        self._use_default_bounded_probe = dependencies is None
        self._codex_dependencies = resolved_dependencies.codex_credentials
        self._claude_dependencies = resolved_dependencies.claude_credentials
        self._pty_run = (
            dependencies.pty_run
            if dependencies is not None and dependencies.pty_run is not None
            else run_input_pty
        )
        self._host_paste_dependencies = (
            dependencies.host_paste if dependencies is not None else None
        )
        self._monotonic = resolved_dependencies.monotonic
        self._sleep = resolved_dependencies.sleep
        self._progress = progress
        self._ready = ready
        self._progress_interval = progress_interval
        self._verbose = verbose
        self._workspace_hooks = workspace_hooks
        self._fallback_plan = fallback_plan
        self._fallback_workspace_hooks = fallback_workspace_hooks
        self._lifecycle_hooks = lifecycle_hooks
        self._facts = facts or MicrosandboxInvocationFacts()
        self._existing_hint = existing
        self._persist_selection = persist_selection
        self._workload_lease: object | None = None
        self._prepared_action: str | None = None
        self._docker_state = plan.docker_state
        self._owned_docker_volume = False
        # Preserved after creation handoff for recovery text, never deletion.
        self._diagnostic_docker_volume: str | None = None
        self.notices: tuple[str, ...] = ()
        self._codex_preflight = self._build_codex_preflight()
        self._claude_preflight = self._build_claude_preflight()

    def synchronize_after_workload(self) -> object | None:
        """Run the post-run boundary under a shared workload lease."""

        hooks = self._lifecycle_hooks
        if hooks is None:
            return None
        if self._workload_lease is None:
            self._workload_lease = hooks.acquire_workload(
                self.plan.sandbox_name
            )
        try:
            inspected = _inspect_lifecycle_target(
                self._run,
                self.executable,
                self._environment,
                self.plan.sandbox_name,
                facts=self._facts,
            )
            isolated = hooks.load_isolated(
                self.plan.sandbox_name, inspected.labels
            )
            try:
                pending_removal = hooks.removal_is_pending(
                    self.plan.sandbox_name
                )
            except InfrastructureFailure:
                pending_removal = False
            if isolated is None or pending_removal:
                return None
            current_isolated = _revalidate_post_workload_target(
                inspected,
                isolated,
                run=self._run,
                executable=self.executable,
                environment=self._environment,
                hooks=hooks,
                facts=self._facts,
            )
            if current_isolated is None:
                return None
            return _synchronize_lifecycle_target(
                inspected,
                current_isolated,
                reason="post-run",
                run=self._run,
                executable=self.executable,
                environment=self._environment,
                hooks=hooks,
                facts=self._facts,
            )
        finally:
            self._release_workload_lease()

    def prepare(self) -> str:
        """Create or reconnect the VM without starting the requested workload."""

        if self._prepared_action is not None:
            return self._prepared_action
        if self.plan.agent == "opencode" and self.plan.secrets:
            _require_supported_microsandbox(
                self.executable,
                environment=self._environment,
                dependencies=MicrosandboxDependencies(run=self._run),
                facts=self._facts,
                minimum_version=_SECRET_OPTIONS_MICROSANDBOX_VERSION,
                minimum_requirement="OpenCode credential isolation requires",
            )
        if self._workload_lease is None and self._lifecycle_hooks is not None:
            self._workload_lease = self._lifecycle_hooks.acquire_workload(
                self.plan.sandbox_name
            )
        if self.plan.nested_virt:
            _require_supported_microsandbox(
                self.executable,
                environment=self._environment,
                dependencies=MicrosandboxDependencies(run=self._run),
                facts=self._facts,
                minimum_version=(0, 7, 13),
                minimum_requirement="Nested virtualization requires",
            )
        codex_boundary = self.plan.codex_credential_boundary
        if codex_boundary is not None:
            minimum_version = (
                _EXACT_HEADER_MINIMUM_MICROSANDBOX_VERSION
                if codex_boundary[1] == "oauth"
                else _CODEX_API_KEY_MINIMUM_MICROSANDBOX_VERSION
            )
            _require_supported_microsandbox(
                self.executable,
                environment=self._environment,
                dependencies=MicrosandboxDependencies(run=self._run),
                facts=self._facts,
                minimum_version=minimum_version,
            )
        if self.plan.claude_credential_boundary is not None:
            _require_supported_microsandbox(
                self.executable,
                environment=self._environment,
                dependencies=MicrosandboxDependencies(run=self._run),
                facts=self._facts,
                minimum_version=_EXACT_HEADER_MINIMUM_MICROSANDBOX_VERSION,
            )
        if self.plan.init is not None:
            _require_supported_microsandbox(
                self.executable,
                environment=self._environment,
                dependencies=MicrosandboxDependencies(run=self._run),
                facts=self._facts,
                minimum_version=_INIT_MINIMUM_MICROSANDBOX_VERSION,
                minimum_requirement="Sandbox init requires",
            )
        record: Mapping[str, object] | None
        if self._existing_hint is True:
            record = {"name": self.plan.sandbox_name}
        elif self._existing_hint is False:
            record = None
        else:
            records = self._list()
            record = next(
                (
                    item
                    for item in records
                    if item.get("name") == self.plan.sandbox_name
                ),
                None,
            )
        started_for_readiness = False
        if record is None:
            self._reconcile_codex_credentials(reuse=False)
            self._reconcile_claude_credentials(reuse=False)
            self._create()
            action = "Created"
        else:
            inspected = self._inspect()
            completed = (
                self._facts._selection_record.completed_preparation
                if self._facts._selection_record is not None
                else None
            )
            preparation_completed = (
                completed is not None and completed.matches(self.plan)
            )
            self._validate_owned_identity(inspected, operation="reuse")
            self._validate_codex_credential_boundary(inspected)
            self._validate_claude_credential_boundary(inspected)
            self._validate_claude_direct_credentials(inspected)
            if not self.plan.reuse_existing_configuration:
                self._validate_docker_identity(inspected)
                if not preparation_completed and self.plan.docker_capable is True:
                    self._validate_docker_mounts(inspected)
                if not preparation_completed and self.plan.masks:
                    self._validate_mask_mounts(inspected)
                if self._workspace_hooks is not None:
                    self._workspace_hooks.validate_reuse(self._runtime_labels(inspected))
            status = inspected.get("status")
            if not self.plan.reuse_existing_configuration:
                self._reconcile_codex_credentials(reuse=True)
                self._reconcile_claude_credentials(reuse=True)
                if self.plan.agent == "opencode" and any(name == OPENROUTER_SECRET for name, _host in self.plan.secrets):
                    self._modify_secret(OPENROUTER_SECRET, operation="reconcile OpenRouter secret")
            recovery_verb = _LIFECYCLE_RECOVERY_VERBS.get(status or "")
            if recovery_verb is not None:
                verbed = "Starting" if recovery_verb == "start" else "Restarting"
                self._report(
                    f"{verbed} persistent Microsandbox '{self.plan.sandbox_name}'."
                )
                self._checked(
                    (self.executable, recovery_verb, "--quiet", self.plan.sandbox_name),
                    f"{recovery_verb} sandbox",
                    child_environment=(
                        self._environment
                        if self.plan.reuse_existing_configuration
                        else self.plan.secret_child_environment(self._environment)
                    ),
                )
                self._facts.invalidate_sandbox(self.plan.sandbox_name)
                started_for_readiness = True
            elif status != "Running":
                raise _failure(
                    f"Microsandbox '{self.plan.sandbox_name}' is {status!r}, not running."
                )
            if (
                self.plan.docker_capable is True
                or self.plan.vnc_enabled
                or (
                    not self.plan.reuse_existing_configuration
                    and not preparation_completed
                    and self.plan.masks
                )
            ):
                try:
                    if (
                        not self.plan.reuse_existing_configuration
                        and not preparation_completed
                        and self.plan.masks
                    ):
                        self._validate_mask_readiness()
                    if self.plan.docker_capable is True:
                        self._establish_docker_readiness()
                    if self.plan.vnc_enabled:
                        self._prepare_vnc(install=False)
                except InfrastructureFailure as primary:
                    if started_for_readiness:
                        try:
                            self._checked(
                                (
                                    self.executable,
                                    "stop",
                                    "--quiet",
                                    self.plan.sandbox_name,
                                ),
                                "restore stopped sandbox after readiness failure",
                            )
                        except InfrastructureFailure as restoration:
                            raise _failure(
                                f"{primary.message}\nState restoration also failed: "
                                f"{restoration.message}"
                            ) from primary
                    raise
            action = "Reconnected to"

        created = record is None
        if record is not None:
            completed = (
                self._facts._selection_record.completed_preparation
                if self._facts._selection_record is not None
                else None
            )
            preparation_completed = (
                completed is not None and completed.matches(self.plan)
            )
        else:
            preparation_completed = False
        if (
            (not preparation_completed or self.plan.refresh_agent_payload)
            and self.plan.agent_probe_argv(self.executable) is not None
        ):
            try:
                if not created:
                    self._refresh_agent_payload()
                self._probe_agent()
            except InfrastructureFailure as primary:
                if not created:
                    if started_for_readiness:
                        try:
                            self._checked(
                                (
                                    self.executable,
                                    "stop",
                                    "--quiet",
                                    self.plan.sandbox_name,
                                ),
                                "restore stopped sandbox after agent readiness failure",
                            )
                        except InfrastructureFailure as restoration:
                            raise _failure(
                                f"{primary.message}\nState restoration also failed: "
                                f"{restoration.message}"
                            ) from primary
                    raise
                self._report_state_loss_warning("agent readiness probe failed")
                try:
                    self._guarded_remove()
                except InfrastructureFailure as cleanup:
                    raise _failure(
                        f"{primary.message}\nCleanup also failed: {cleanup.message}"
                    ) from primary
                if self._workspace_hooks is not None:
                    self._workspace_hooks.creation_failed()
                if self.plan.agent_payload is None or self._fallback_plan is None:
                    raise
                self._release_workload_lease()
                self.plan = self._fallback_plan
                self._workspace_hooks = self._fallback_workspace_hooks
                # The selection hint describes the local-payload sandbox, not
                # the fallback, which may already have a persistent workspace.
                self._existing_hint = None
                self._fallback_plan = None
                self._fallback_workspace_hooks = None
                return self.prepare()
        if created and self.plan.template is not None and self.plan.template.runs:
            try:
                self._prepare_template()
            except InfrastructureFailure as primary:
                self._report_state_loss_warning("template preparation failed")
                try:
                    self._guarded_remove()
                except InfrastructureFailure as cleanup:
                    raise _failure(
                        f"{primary.message}\nCleanup also failed: {cleanup.message}"
                    ) from primary
                raise
        if self._persist_selection and created:
            _publish_completed_preparation(self.plan, self._facts)
        self._prepared_action = action
        return action

    def execute(self) -> CommandOutcome:
        action = self.prepare()
        if self._ready is not None:
            self._ready(self.plan)
        self._report(f"Executing command in Microsandbox '{self.plan.sandbox_name}'.")
        exec_argv = self.plan.exec_argv(self.executable)
        if _uses_host_paste_pty(self.plan):
            transaction: PasteTransaction = lambda: host_paste(
                self.plan.sandbox_name,
                msb_executable=self.executable,
                dependencies=self._host_paste_dependencies,
            )
            try:
                returncode = self._pty_run(
                    self.plan.exec_argv(self.executable),
                    environment=self._environment,
                    paste=transaction,
                )
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise _failure(f"Could not run Microsandbox: {error}") from error
            completed = subprocess.CompletedProcess(
                self.plan.exec_argv(self.executable),
                returncode,
            )
        else:
            completed = self._run(
                exec_argv,
                env=self._environment,
                check=False,
            )
        self._facts.invalidate_after_workload(self.plan.sandbox_name)
        self.notices = (
            f"{action} persistent Microsandbox '{self.plan.sandbox_name}'. "
            f"Remove it with 'msb rm --force --quiet {self.plan.sandbox_name}'.",
        )
        return CommandOutcome.from_returncode(completed.returncode)

    def _build_codex_preflight(self) -> CodexOAuthPreflight | None:
        if self.plan.codex_auth_path is None:
            return None
        if self.plan.codex_account_id is None:
            raise ValueError("Codex OAuth plan has no selected account id")
        return CodexOAuthPreflight(
            self.plan.codex_auth_path,
            selected_account_id=self.plan.codex_account_id,
            environment=self._environment,
            dependencies=self._codex_dependencies,
        )

    def _build_claude_preflight(self) -> ClaudeOAuthPreflight | None:
        credentials_path = self.plan.claude_credentials_path
        profile_path = self.plan.claude_profile_path
        if credentials_path is None and profile_path is None:
            return None
        if credentials_path is None or profile_path is None:
            raise ValueError("Claude OAuth plan has incomplete host paths")
        boundary = self.plan.claude_credential_boundary
        if boundary is None or boundary[1] != "oauth":
            raise ValueError("Claude OAuth plan has no selected account identity")
        return ClaudeOAuthPreflight(
            credentials_path,
            profile_path,
            selected_account_identity=boundary[2],
            environment=self._environment,
            dependencies=self._claude_dependencies,
        )

    def _reconcile_codex_credentials(self, *, reuse: bool) -> None:
        boundary = self.plan.codex_credential_boundary
        if boundary is None:
            return
        _schema, auth_mode, _account_identity = boundary
        if auth_mode == "api-key":
            if reuse:
                self._modify_secret("OPENAI_API_KEY")
            return
        if auth_mode != "oauth" or self._codex_preflight is None:
            raise _failure("Codex OAuth plan has no host credential preflight.")
        try:
            initial = self.plan.initial_codex_credentials
            if initial is None and self.plan.codex_auth_path is not None:
                initial = self._facts._codex_credentials.get(
                    self.plan.codex_auth_path
                )
            credentials = self._codex_preflight.reconcile(initial=initial)
            if self.plan.codex_auth_path is not None:
                self._facts._codex_credentials[
                    self.plan.codex_auth_path
                ] = credentials
        except CodexCredentialFailure as error:
            raise _failure(
                f"Could not reconcile host Codex authentication: {error}"
            ) from error
        self._set_codex_credentials(credentials)
        if reuse:
            # MSB applies the updated mapping to future connections. Existing
            # guest work keeps its prior connection snapshot and is untouched.
            self._modify_secret(CODEX_OAUTH_SECRET_ENV)

    def _set_codex_credentials(
        self, credentials: CodexOAuthCredentials
    ) -> None:
        boundary = self.plan.codex_credential_boundary
        if (
            boundary is None
            or boundary[1] != "oauth"
            or credentials.account_identity != boundary[2]
        ):
            raise _failure(
                "Host Codex authentication no longer matches the selected sandbox."
            )
        current = dict(self.plan.secret_environment)
        if CODEX_OAUTH_SECRET_ENV not in current:
            raise _failure("Codex OAuth plan has no access-token secret source.")
        current[CODEX_OAUTH_SECRET_ENV] = credentials.access_token
        self.plan = replace(
            self.plan,
            secret_environment=tuple(
                (name, current[name])
                for name, _value in self.plan.secret_environment
            ),
        )

    def _reconcile_claude_credentials(self, *, reuse: bool) -> None:
        boundary = self.plan.claude_credential_boundary
        if boundary is None:
            return
        if boundary[1] != "oauth" or self._claude_preflight is None:
            raise _failure("Claude OAuth plan has no host credential preflight.")
        try:
            initial = self.plan.initial_claude_credentials
            credential_key = (
                self.plan.claude_credentials_path,
                self.plan.claude_profile_path,
            )
            if initial is None and all(credential_key):
                initial = self._facts._claude_credentials.get(
                    (str(credential_key[0]), str(credential_key[1]))
                )
            credentials = self._claude_preflight.reconcile(initial=initial)
            if all(credential_key):
                self._facts._claude_credentials[
                    (str(credential_key[0]), str(credential_key[1]))
                ] = credentials
        except ClaudeCredentialFailure as error:
            raise _failure(
                f"Could not reconcile host Claude authentication: {error}"
            ) from error
        self._set_claude_credentials(credentials)
        if reuse:
            self._modify_secret(
                CLAUDE_OAUTH_SECRET_ENV,
                operation="reconcile Claude secret",
            )

    def _set_claude_credentials(
        self, credentials: ClaudeOAuthCredentials
    ) -> None:
        boundary = self.plan.claude_credential_boundary
        if (
            boundary is None
            or boundary[1] != "oauth"
            or credentials.account_identity != boundary[2]
        ):
            raise _failure(
                "Host Claude authentication no longer matches the selected sandbox."
            )
        current = dict(self.plan.secret_environment)
        if CLAUDE_OAUTH_SECRET_ENV not in current:
            raise _failure("Claude OAuth plan has no access-token secret source.")
        current[CLAUDE_OAUTH_SECRET_ENV] = credentials.access_token
        self.plan = replace(
            self.plan,
            secret_environment=tuple(
                (name, current[name])
                for name, _value in self.plan.secret_environment
            ),
        )

    def _modify_secret(
        self, name: str, *, operation: str = "reconcile Codex secret"
    ) -> None:
        self._checked(
            self.plan.modify_secret_argv(self.executable, name),
            operation,
            child_environment=self.plan.secret_child_environment(
                self._environment
            ),
            timeout=_CODEX_OPERATION_TIMEOUT_SECONDS,
            quiet=True,
        )
        self._facts.invalidate_sandbox(self.plan.sandbox_name)

    def _probe_agent(self) -> None:
        argv = self.plan.agent_probe_argv(self.executable)
        assert argv is not None
        try:
            if self._use_default_bounded_probe:
                completed = _run_with_bounded_output(
                    argv,
                    env=self._environment,
                    timeout=15,
                    output_limit=VERSION_OUTPUT_LIMIT,
                )
            elif self._bounded_probe_run is not None:
                completed = self._bounded_probe_run(
                    argv,
                    env=self._environment,
                    timeout=15,
                    output_limit=VERSION_OUTPUT_LIMIT,
                )
            else:
                completed = self._run(
                    argv,
                    env=self._environment,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=15,
                )
            if (
                self._use_default_bounded_probe
                or self._bounded_probe_run is not None
            ):
                completed = _validate_bounded_output(
                    completed, VERSION_OUTPUT_LIMIT
                )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise _failure(
                f"Could not verify {self.plan.agent} in Microsandbox: {error}"
            ) from error
        stdout = completed.stdout or b""
        stderr = completed.stderr or b""
        if not isinstance(stdout, bytes) or not isinstance(stderr, bytes):
            raise _failure(
                f"Could not verify {self.plan.agent} in Microsandbox: "
                "version probe returned non-byte output"
            )
        if len(stdout) > VERSION_OUTPUT_LIMIT or len(stderr) > VERSION_OUTPUT_LIMIT:
            raise _failure(
                f"Could not verify {self.plan.agent} in Microsandbox: "
                "version probe output exceeded the limit"
            )
        expected = self.plan.agent_payload
        assert expected is not None

        def version_stderr(output: bytes) -> bytes:
            if self.plan.agent != "codex":
                return output
            # Codex's janitor can fail to rename image-layer helper directories
            # across overlayfs layers even when the CLI itself works. This one
            # diagnostic is unrelated to its version; retain every other byte.
            warning = (
                b"WARNING: failed to clean up stale arg0 temp dirs: "
                b"Cross-device link (os error 18)"
            )
            return b"".join(
                line for line in output.splitlines(keepends=True)
                if line.rstrip(b"\r\n") != warning
            )

        actual = (completed.returncode, stdout, version_stderr(stderr))
        required = (
            expected.version.status,
            expected.version.stdout,
            version_stderr(expected.version.stderr),
        )
        if actual != required:
            detail_source = stderr or stdout
            detail = (
                detail_source.decode("utf-8", "replace").strip()
                if detail_source
                else f"status {completed.returncode}"
            )
            raise _failure(
                f"Could not verify {self.plan.agent} in Microsandbox: "
                f"version result mismatch ({detail})"
            )

    def _create(self) -> None:
        self._report(
            f"Creating persistent Microsandbox '{self.plan.sandbox_name}'. "
            "First run may take a while."
        )
        if (
            self._verbose
            and self.plan.template is not None
            and self.plan.template.copies
        ):
            selector = self.plan.template_selector or self.plan.template.path
            self._report(f"# environment template: {selector}")
            for item in self.plan.template.copies:
                self._report(shlex.join(("COPY", item.source, item.destination)))
        labels = (
            tuple(
                self._workspace_hooks.before_create(self._all_runtime_labels())
            )
            if self._workspace_hooks is not None
            else ()
        )
        created = False
        try:
            self._prepare_docker_volume()
            snapshot = self.plan.claude_account_snapshot
            try:
                if snapshot is not None:
                    _materialize_claude_account_snapshot(self.plan, snapshot)
                self._facts.invalidate_sandbox(self.plan.sandbox_name)
                self._checked(
                    self.plan.create_argv(
                        self.executable,
                        runtime_labels=labels,
                        # Only secret flags differ between supported releases.
                        microsandbox_version=(
                            _microsandbox_version(
                                self.executable,
                                environment=self._environment,
                                run=self._run,
                                facts=self._facts,
                            )
                            if self.plan.secrets
                            else _MINIMUM_MICROSANDBOX_VERSION
                        ),
                    ),
                    "create sandbox",
                    child_environment=self.plan.secret_child_environment(
                        self._environment
                    ),
                    waiting=(
                        f"Still preparing Microsandbox '{self.plan.sandbox_name}'; "
                        "the image may be downloading or materializing"
                    ),
                    quiet=self.plan.init is not None,
                    bounded_output=self.plan.init is not None,
                )
                created = True
                self._copy_isolated_workspace()
                self._copy_builtin_agent_state()
                if snapshot is not None:
                    self._copy_claude_account_snapshot()
                self._configure_git_identity()
            finally:
                if snapshot is not None:
                    _remove_claude_account_snapshot(snapshot)
            parent_ownership = self.plan.workspace_parent_ownership_argv(
                self.executable
            )
            if parent_ownership is not None:
                self._checked(
                    parent_ownership,
                    "set workspace parent ownership",
                )
            self._prepare_isolated_workspace_ownership()
            if self.plan.vnc_enabled:
                self._prepare_vnc(install=True)
            if self.plan.docker_capable is True:
                self._validate_docker_mounts(self._inspect())
                self._establish_docker_readiness()
            if self.plan.masks:
                self._validate_mask_mounts(self._inspect())
                self._validate_mask_readiness()
            if self._workspace_hooks is not None:
                self._workspace_hooks.validate_created(self._execute_workspace_probe)
        except BaseException as primary:
            cleanup_error = None
            sandbox_may_exist = created
            if not sandbox_may_exist:
                try:
                    sandbox_may_exist = any(
                        record.get("name") == self.plan.sandbox_name
                        for record in self._list()
                    )
                except InfrastructureFailure as error:
                    cleanup_error = _failure(
                        "Could not verify post-create sandbox inventory: "
                        f"{error.message} "
                        + self._retained_docker_volume_guidance()
                    )
                    sandbox_may_exist = True
            if sandbox_may_exist and cleanup_error is None:
                try:
                    self._guarded_remove()
                except InfrastructureFailure as error:
                    cleanup_error = error
            elif self._owned_docker_volume and cleanup_error is None:
                try:
                    self._remove_invocation_docker_volume()
                except InfrastructureFailure as error:
                    cleanup_error = error
            if self._workspace_hooks is not None and cleanup_error is None:
                self._workspace_hooks.creation_failed()
            if cleanup_error is not None:
                if not isinstance(primary, Exception):
                    raise primary.with_traceback(
                        primary.__traceback__
                    ) from cleanup_error
                raise _failure(
                    f"{primary}\nCleanup also failed: {cleanup_error.message}"
                ) from primary
            raise
        self._diagnostic_docker_volume = (
            self.plan.docker_volume_name
            if self._owned_docker_volume
            else None
        )
        self._owned_docker_volume = False

    @property
    def docker_state(self) -> DockerState:
        return self._docker_state

    def _prepare_docker_volume(self) -> None:
        create_argv = self.plan.docker_volume_create_argv(self.executable)
        volume_name = self.plan.docker_volume_name
        if create_argv is None or volume_name is None:
            return
        completed = self._capture(
            self.plan.docker_volume_list_argv(self.executable),
            "list Docker volumes",
        )
        try:
            document = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure(
                "Microsandbox returned invalid Docker volume list JSON."
            ) from error
        if not isinstance(document, list) or any(
            not isinstance(item, dict) for item in document
        ):
            raise _failure(
                "Microsandbox Docker volume list JSON has an unsupported shape."
            )
        if any(item.get("name") == volume_name for item in document):
            raise _failure(
                f"Refusing to reuse or remove existing Docker volume "
                f"'{volume_name}'; remove the collision explicitly after "
                "verifying ownership."
            )
        self._checked(create_argv, "create Docker volume", quiet=True)
        self._owned_docker_volume = True
        self._diagnostic_docker_volume = None

    def _remove_invocation_docker_volume(self) -> None:
        argv = self.plan.docker_volume_remove_argv(self.executable)
        name = self.plan.docker_volume_name
        if argv is None or name is None or not self._owned_docker_volume:
            return
        try:
            self._checked(argv, "remove invocation-owned Docker volume", quiet=True)
        except InfrastructureFailure as error:
            raise _failure(
                f"Docker volume '{name}' was retained after failed sandbox "
                f"creation: {error.message}"
            ) from error
        self._owned_docker_volume = False
        self._diagnostic_docker_volume = None

    def _retained_docker_volume_guidance(self) -> str:
        """Describe exact recovery without widening delete authority."""

        name = (
            self.plan.docker_volume_name
            if self._owned_docker_volume
            else self._diagnostic_docker_volume
        )
        if name is None:
            return ""
        return (
            f"Invocation-created Docker volume '{name}' was retained. "
            "Inspect sandbox inventory with 'msb list --format json' and verify "
            f"whether sandbox '{self.plan.sandbox_name}' exists. Do not remove "
            "the volume while that sandbox exists. After verifying the sandbox "
            "is absent and the exact volume is invocation-owned, remove it "
            f"manually with 'msb volume rm --quiet {name}'."
        )

    def _prepare_vnc(self, *, install: bool) -> None:
        prefix = (self.executable, "exec", "--no-tty", "--quiet", "--workdir", "/")
        if install:
            self._report("Installing Chrome and the VNC desktop in the sandbox.")
            self._checked(
                (*prefix, "--user", "root", self.plan.sandbox_name,
                 "--", "/bin/sh", "-c", vnc.INSTALL),
                "install Chrome and the VNC desktop",
                waiting="Still installing the VNC desktop",
                timeout=900, quiet=True, bounded_output=True,
            )
        self._checked(
            (*prefix, self.plan.sandbox_name, "--", "/bin/sh", "-c", vnc.WAIT),
            "wait for the VNC desktop and Chrome DevTools",
            timeout=45, quiet=True, bounded_output=True,
        )

    def _probe_docker_once(self) -> bool:
        argv = self.plan.docker_probe_argv(self.executable)
        if argv is None:
            return False
        try:
            completed = self._run(
                argv,
                env=self._environment,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        return completed.returncode == 0

    def _start_docker_daemon(self) -> None:
        """Best-effort dockerd startup; never fails sandbox creation.

        dockerd is started through the same bounded exec channel as the
        readiness probe, never as PID 1: the guest script backgrounds it and
        polls until it answers. A start failure (missing binary, daemon
        crash, timeout) is reported and left as capable-but-stopped rather
        than raised, since some labeled images expect the guest agent to
        start Docker itself later.
        """

        argv = self.plan.docker_start_argv(self.executable)
        if argv is None:
            return
        try:
            if self._use_default_bounded_probe:
                completed = _run_with_bounded_output(
                    argv,
                    env=self._environment,
                    timeout=_DOCKER_START_HOST_TIMEOUT_SECONDS,
                    output_limit=VERSION_OUTPUT_LIMIT,
                )
            elif self._bounded_probe_run is not None:
                completed = self._bounded_probe_run(
                    argv,
                    env=self._environment,
                    timeout=_DOCKER_START_HOST_TIMEOUT_SECONDS,
                    output_limit=VERSION_OUTPUT_LIMIT,
                )
            else:
                completed = self._run(
                    argv,
                    env=self._environment,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=_DOCKER_START_HOST_TIMEOUT_SECONDS,
                )
            if self._use_default_bounded_probe or self._bounded_probe_run is not None:
                completed = _validate_bounded_output(completed, VERSION_OUTPUT_LIMIT)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self._report(
                f"Warning: could not start Docker in "
                f"'{self.plan.sandbox_name}': {error}. Docker remains "
                "available but stopped; start it manually in the guest."
            )
            return
        if completed.returncode == 0:
            return
        stderr = completed.stderr or b""
        stdout = completed.stdout or b""
        raw = stderr if stderr else stdout
        detail = sanitize_session_display(
            (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw).strip()
        )
        self._report(
            f"Warning: Docker did not start automatically in "
            f"'{self.plan.sandbox_name}'"
            + (f": {detail}" if detail else ".")
            + " Docker remains available but stopped; start it manually in the guest."
        )

    def _establish_docker_readiness(self) -> None:
        if self.plan.docker_capable is not True:
            self._docker_state = DockerState.UNAVAILABLE
            return
        running = self._probe_docker_once()
        if not running:
            self._start_docker_daemon()
            running = self._probe_docker_once()
        self._docker_state = (
            DockerState.RUNNING if running else DockerState.AVAILABLE
        )

    def _copy_isolated_workspace(self) -> None:
        """Install the private workspace without pre-boot ext4 inode limits."""

        argv = self.plan.isolated_workspace_copy_argv(self.executable)
        if argv is None:
            return
        self._copy_after_create(
            argv,
            "Could not copy the isolated workspace into Microsandbox.",
            timeout=_POST_CREATE_WORKSPACE_COPY_TIMEOUT,
        )

    def _copy_builtin_agent_state(self) -> None:
        """Install built-in agent state without preboot ownership changes."""

        for mkdir_argv, copy_argv, ownership_argv in (
            self.plan.builtin_agent_state_copy_argv(self.executable)
        ):
            self._checked(
                mkdir_argv, "prepare built-in agent state directory"
            )
            self._copy_after_create(
                copy_argv,
                "Could not copy built-in agent state into Microsandbox.",
            )
            self._checked(ownership_argv, "set built-in agent state ownership")

    def _copy_claude_account_snapshot(self) -> None:
        """Install the private snapshot without exposing provider diagnostics."""

        argv = self.plan.claude_account_copy_argv(self.executable)
        assert argv is not None
        self._copy_after_create(
            argv,
            "Could not copy private Claude account snapshot into Microsandbox.",
        )

    def _refresh_agent_payload(self) -> None:
        """Stage the current host agent in an explicitly selected sandbox."""

        argv = self.plan.agent_payload_refresh_argv(self.executable)
        if argv is None:
            return
        try:
            completed = self._run(
                argv,
                env=self.plan.secret_child_environment(self._environment),
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_POST_CREATE_COPY_TIMEOUT,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise _failure(
                f"Could not refresh the current host {self.plan.agent} "
                "toolchain in the selected Microsandbox."
            ) from error
        if completed.returncode != 0:
            raise _failure(
                f"Could not refresh the current host {self.plan.agent} "
                "toolchain in the selected Microsandbox."
            )

        if os.name == "nt":
            # msb copy drops executable bits from Windows sources. Restore
            # them on the guest-only toolchain, including its helper binaries.
            assert self.plan.agent_payload is not None
            self._checked(
                (self.executable, "exec", "--no-tty", "--quiet", "--user", "root",
                 self.plan.sandbox_name, "--", "chmod", "-R", "a+rx", "--",
                 self.plan.agent_payload.guest_source),
                "prepare the refreshed agent executables",
                timeout=_POST_CREATE_COPY_TIMEOUT,
            )

    def _configure_git_identity(self) -> None:
        """Install only the allowlisted host Git identity in a fresh guest."""

        for argv in self.plan.git_identity_argv(self.executable):
            self._checked(argv, "configure inherited Git identity")

    def _copy_after_create(
        self,
        argv: Sequence[str],
        failure_message: str,
        *,
        timeout: float = _POST_CREATE_COPY_TIMEOUT,
    ) -> None:
        """Copy host state while suppressing untrusted provider diagnostics."""

        try:
            completed = self._run(
                tuple(argv),
                env=self._environment,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise _failure(failure_message) from error
        if completed.returncode != 0:
            raise _failure(failure_message)

    def _prepare_isolated_workspace_ownership(self) -> None:
        """Make a copied private workspace writable by the image's default user."""

        policy = self.plan.workspace_policy
        if policy is None or not policy.isolated:
            return
        try:
            identity = self._run(
                (
                    self.executable,
                    "exec",
                    "--quiet",
                    "--stream",
                    "--timeout",
                    "5s",
                    self.plan.sandbox_name,
                    "--",
                    "/bin/sh",
                    "-c",
                    "id -u; id -g",
                ),
                env=self._environment,
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                **_TEXT_MODE,
                timeout=10,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise _failure(
                "Could not determine the isolated workspace guest owner: "
                f"{error}"
            ) from error
        if identity.returncode != 0:
            detail = (identity.stderr or identity.stdout or "unknown error").strip()
            raise _failure(
                "Could not determine the isolated workspace guest owner: "
                f"{detail}"
            )
        identifiers = identity.stdout.splitlines()
        if (
            len(identifiers) != 2
            or any(
                not value.isascii() or not value.isdecimal()
                for value in identifiers
            )
            or any(int(value) > 2**32 - 2 for value in identifiers)
        ):
            raise _failure(
                "Microsandbox returned an invalid isolated workspace guest owner."
            )
        owner = f"{int(identifiers[0])}:{int(identifiers[1])}"
        try:
            adjusted = self._run(
                (
                    self.executable,
                    "exec",
                    "--quiet",
                    "--stream",
                    "--timeout",
                    "2m",
                    "--user",
                    "root",
                    self.plan.sandbox_name,
                    "--",
                    "chown",
                    "-hR",
                    owner,
                    "--",
                    policy.guest_root,
                ),
                env=self._environment,
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                **_TEXT_MODE,
                timeout=130,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise _failure(
                "Could not make the isolated workspace writable by the guest user: "
                f"{error}"
            ) from error
        if adjusted.returncode != 0:
            detail = (adjusted.stderr or adjusted.stdout or "unknown error").strip()
            raise _failure(
                "Could not make the isolated workspace writable by the guest user: "
                f"{detail}"
            )

        host_parent = os.path.dirname(policy.source_root)
        guest_parent = posixpath.dirname(policy.guest_root)
        try:
            source_owner = os.stat(policy.source_root)
            parent_owner = os.stat(host_parent)
        except OSError as error:
            raise _failure(
                "Could not compare isolated workspace host ownership: "
                f"{error}"
            ) from error
        if (
            guest_parent == posixpath.sep
            or (source_owner.st_uid, source_owner.st_gid)
            != (parent_owner.st_uid, parent_owner.st_gid)
        ):
            return
        try:
            adjusted_parent = self._run(
                (
                    self.executable,
                    "exec",
                    "--quiet",
                    "--stream",
                    "--timeout",
                    "5s",
                    "--user",
                    "root",
                    self.plan.sandbox_name,
                    "--",
                    "chown",
                    owner,
                    "--",
                    guest_parent,
                ),
                env=self._environment,
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                **_TEXT_MODE,
                timeout=10,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise _failure(
                "Could not make the isolated workspace parent writable by the "
                f"guest user: {error}"
            ) from error
        if adjusted_parent.returncode != 0:
            detail = (
                adjusted_parent.stderr
                or adjusted_parent.stdout
                or "unknown error"
            ).strip()
            raise _failure(
                "Could not make the isolated workspace parent writable by the "
                f"guest user: {detail}"
            )

    def _validate_mask_mounts(self, inspected: Mapping[str, object]) -> None:
        """Require every planned mask in the runtime's active mount table."""

        active_config = _inspection_config(inspected)
        mounts = (
            active_config.get("mounts")
            if isinstance(active_config, dict)
            else None
        )
        if not isinstance(mounts, list):
            raise _failure(
                "Microsandbox live-mask compatibility check returned no mount table."
            )
        for mask in self.plan.masks:
            destinations = [
                item
                for item in mounts
                if isinstance(item, dict)
                and item.get("guest") == mask.destination
            ]
            if len(destinations) != 1:
                raise _failure(
                    "Microsandbox did not realize exactly one mount at required "
                    f"read-only {mask.kind.value} mask destination "
                    f"{mask.destination}."
                )
            mounted = destinations[0]
            options = mounted.get("options")
            if (
                mounted.get("type") != "Bind"
                or mounted.get("host") != mask.source
                or mounted.get("guest") != mask.destination
                or not isinstance(options, dict)
                or options.get("readonly") is not True
            ):
                raise _failure(
                    "Microsandbox did not realize the required read-only "
                    f"{mask.kind.value} mask at {mask.destination}."
                )

    def _validate_docker_mounts(self, inspected: Mapping[str, object]) -> None:
        """Require this plan's exact named disk and runtime tmpfs."""

        volume_name = self.plan.docker_volume_name
        if volume_name is None:
            return
        active_config = _inspection_config(inspected)
        mounts = (
            active_config.get("mounts")
            if isinstance(active_config, dict)
            else None
        )
        if not isinstance(mounts, list):
            raise _failure(
                "Microsandbox Docker compatibility check returned no mount table."
            )
        docker_mounts = [
            item
            for item in mounts
            if isinstance(item, dict)
            and item.get("guest") == _DOCKER_DATA_PATH
        ]
        runtime_mounts = [
            item
            for item in mounts
            if isinstance(item, dict)
            and item.get("guest") == _DOCKER_RUNTIME_PATH
        ]
        if len(docker_mounts) != 1 or docker_mounts[0].get("type") != "Named":
            raise _failure(
                "Microsandbox did not realize exactly one owned Docker mount."
            )
        docker_mount = docker_mounts[0]
        options = docker_mount.get("options")
        if (
            docker_mount.get("name") != volume_name
            or (
                isinstance(options, dict)
                and options.get("readonly") is True
            )
        ):
            raise _failure(
                "Microsandbox Docker mount does not match the owned volume."
            )
        if len(runtime_mounts) != 1 or runtime_mounts[0].get("type") != "Tmpfs":
            raise _failure(
                "Microsandbox did not realize exactly one /run tmpfs."
            )

    def _validate_mask_readiness(self) -> None:
        """Retry only a harmless probe before a masked live workload."""

        diagnostics = "Microsandbox readiness probe did not run"
        for _attempt in range(3):
            try:
                completed = self._run(
                    (
                        self.executable,
                        "exec",
                        "--quiet",
                        "--stream",
                        "--timeout",
                        "5s",
                        "--workdir",
                        self.plan.cwd,
                        self.plan.sandbox_name,
                        "--",
                        "/bin/sh",
                        "-c",
                        "true",
                    ),
                    env=self._environment,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    **_TEXT_MODE,
                    timeout=10,
                )
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                diagnostics = str(error)
                continue
            if completed.returncode == 0:
                return
            diagnostics = (
                completed.stderr or completed.stdout or f"status {completed.returncode}"
            ).strip()
        raise _failure(
            "Microsandbox live-mask readiness check failed before workload: "
            f"{diagnostics}"
        )

    def _execute_workspace_probe(
        self, arguments: Sequence[str], operation: str
    ) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(
                (
                    self.executable,
                    "exec",
                    "--quiet",
                    "--stream",
                    self.plan.sandbox_name,
                    "--",
                    *arguments,
                ),
                env=self._environment,
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                **_TEXT_MODE,
            )
        except (OSError, ValueError) as error:
            raise _failure(f"Could not {operation}: {error}") from error

    def _all_runtime_labels(self) -> tuple[Mapping[str, object], ...]:
        labels = []
        for record in self._list():
            name = record.get("name")
            if not isinstance(name, str):
                continue
            labels.append(self._runtime_labels(self._inspect_named(name)))
        return tuple(labels)

    def _prepare_template(self) -> None:
        assert self.plan.template is not None
        selector = self.plan.template_selector or self.plan.template.path
        if self._verbose and not self.plan.template.copies:
            self._report(f"# environment template: {selector}")
        for instruction in self.plan.template.runs:
            option = " --verbose" if instruction.verbose else ""
            message = f"RUN{option} {instruction.command}"
            if instruction.verbose:
                print(f"# {message}", file=sys.stderr, flush=True)
            elif self._verbose:
                self._report(message)
            installing_agent = (
                self.plan.template.builtin_agent
                if instruction == self.plan.template.agent_fallback_run
                else None
            )
            installation_stopped = threading.Event()
            installation_reporter = None
            if installing_agent is not None:
                display_name = {"codex": "Codex", "claude": "Claude", "opencode": "OpenCode"}[installing_agent]
                print(
                    f"# Preparing Linux {display_name} in '{self.plan.sandbox_name}'. "
                    "A missing CLI is downloaded once; this may take a few minutes.",
                    file=sys.stderr, flush=True,
                )
                def report_installation():
                    interval = self._progress_interval or 10.0
                    elapsed = interval
                    while not installation_stopped.wait(interval):
                        print(
                            f"# Still preparing Linux {display_name} ({elapsed:g}s elapsed).",
                            file=sys.stderr, flush=True,
                        )
                        elapsed += interval
                installation_reporter = threading.Thread(target=report_installation, daemon=True)
                installation_reporter.start()
            try:
                argv = self.plan.preparation_argv(self.executable, instruction)
                run_options = {
                    "env": self._environment,
                    "check": False,
                    **_TEXT_MODE,
                }
                if instruction.verbose:
                    run_options.update(
                        stdin=subprocess.DEVNULL,
                        stdout=sys.stderr,
                        stderr=sys.stderr,
                    )
                else:
                    run_options["capture_output"] = True
                completed = self._run(argv, **run_options)
            except (OSError, ValueError) as error:
                source = (
                    instruction.path
                    or self.plan.template.path
                    or "<builtin>"
                )
                raise _failure(
                    f"Environment template {selector!r} instruction "
                    f"{source}:{instruction.line} could not "
                    f"run: {error}."
                ) from error
            finally:
                installation_stopped.set()
                if installation_reporter is not None:
                    installation_reporter.join()
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "").strip()
                suffix = f": {detail}" if detail else ""
                source = (
                    instruction.path
                    or self.plan.template.path
                    or "<builtin>"
                )
                raise _failure(
                    f"Environment template {selector!r} instruction "
                    f"{source}:{instruction.line} failed with "
                    f"status {completed.returncode}{suffix}."
                )
            if installing_agent is not None:
                print(f"# Linux {display_name} is ready.", file=sys.stderr, flush=True)
    def _report_state_loss_warning(self, reason: str) -> None:
        self._report(
            f"Warning: Microsandbox '{self.plan.sandbox_name}' {reason}; "
            "removing and recreating it will discard all guest-private state."
        )

    def _guarded_remove(self) -> None:
        try:
            inspected = self._inspect()
            self._validate_owned_identity(inspected, operation="remove")
            self._validate_docker_identity(inspected)
            self._validate_docker_mounts(inspected)
        except InfrastructureFailure as error:
            raise _failure(
                f"Refusing automatic removal of Microsandbox "
                f"'{self.plan.sandbox_name}' because ownership and mount "
                f"verification failed: {error.message} "
                "Remove it manually with "
                f"'msb rm --force --quiet {self.plan.sandbox_name}' "
                "after verifying ownership. "
                + self._retained_docker_volume_guidance()
            ) from error
        try:
            self._checked(
                (
                    self.executable,
                    "rm",
                    "--force",
                    "--quiet",
                    self.plan.sandbox_name,
                ),
                "remove incomplete sandbox",
            )
            self._facts.invalidate_sandbox(self.plan.sandbox_name)
        except InfrastructureFailure as error:
            raise _failure(
                f"Automatic removal of Microsandbox '{self.plan.sandbox_name}' "
                f"failed: {error.message} Retry sandbox removal with "
                f"'msb rm --force --quiet {self.plan.sandbox_name}'. "
                + self._retained_docker_volume_guidance()
            ) from error
        volume_argv = self.plan.docker_volume_remove_argv(self.executable)
        volume_name = self.plan.docker_volume_name
        if volume_argv is not None and volume_name is not None:
            for attempt in range(3):
                try:
                    self._checked(
                        volume_argv,
                        "remove owned Docker volume",
                        quiet=True,
                    )
                    break
                except InfrastructureFailure as error:
                    if attempt == 2:
                        raise _failure(
                            f"Microsandbox '{self.plan.sandbox_name}' was "
                            f"removed, but Docker volume '{volume_name}' was "
                            f"retained: {error.message}"
                        ) from error
                    time.sleep(0.25)
            self._owned_docker_volume = False
            self._diagnostic_docker_volume = None

    def _validate_owned_identity(
        self, inspected: Mapping[str, object], *, operation: str
    ) -> None:
        active_config = _inspection_config(inspected)
        if not isinstance(active_config, dict):
            raise _failure("Microsandbox inspect JSON has no active config.")
        labels = active_config.get("labels")
        if not isinstance(labels, dict) or labels.get(_MANAGED_LABEL) != "true":
            raise _failure(
                f"Refusing to {operation} unowned Microsandbox "
                f"'{self.plan.sandbox_name}'."
            )
        if labels.get(_IDENTITY_LABEL) != self.plan.identity:
            raise _failure(
                f"Microsandbox '{self.plan.sandbox_name}' does not match its plan. "
                "Remove it explicitly with 'msb rm --force --quiet' and retry."
            )

    def _validate_docker_identity(
        self, inspected: Mapping[str, object]
    ) -> None:
        labels = self._runtime_labels(inspected)
        if (
            self.plan.docker_capable is not True
            and labels.get(_DOCKER_SCHEMA_LABEL) is None
        ):
            return
        expected = {
            name: value
            for name, value in self.plan.docker_identity_labels()
            if name in {
                _DOCKER_SCHEMA_LABEL,
                _ROOT_SIZE_LABEL,
                _DOCKER_EFFECTIVE_LABEL,
                _DOCKER_SIZE_LABEL,
            }
        }
        actual = {name: labels.get(name) for name in expected}
        if actual != expected:
            raise _failure(
                f"Microsandbox '{self.plan.sandbox_name}' has an incompatible "
                "Docker storage policy. Remove it explicitly with "
                "'sbx rm' after verifying ownership."
            )

    def _validate_codex_credential_boundary(
        self, inspected: Mapping[str, object]
    ) -> None:
        expected = self.plan.codex_credential_boundary
        actual = _codex_credential_boundary_labels(self._runtime_labels(inspected))
        if actual != expected:
            raise _failure(
                f"Microsandbox '{self.plan.sandbox_name}' has an incompatible "
                "Codex credential boundary. Remove it explicitly with "
                "'msb rm --force --quiet' and retry."
            )

    def _validate_claude_credential_boundary(
        self, inspected: Mapping[str, object]
    ) -> None:
        expected = self.plan.claude_credential_boundary
        actual = _claude_credential_boundary_labels(
            self._runtime_labels(inspected)
        )
        if actual != expected:
            raise _failure(
                f"Microsandbox '{self.plan.sandbox_name}' has an incompatible "
                "Claude credential boundary. Remove it explicitly with "
                "'msb rm --force --quiet' and retry."
            )

    def _validate_claude_direct_credentials(
        self, inspected: Mapping[str, object]
    ) -> None:
        actual = _claude_direct_credentials_label(
            self._runtime_labels(inspected)
        )
        if actual != self.plan.claude_direct_credentials:
            raise _failure(
                f"Microsandbox '{self.plan.sandbox_name}' has an incompatible "
                "Claude direct credential mode. Remove it explicitly with "
                "'msb rm --force --quiet' and retry."
            )

    @staticmethod
    def _runtime_labels(inspected: Mapping[str, object]) -> Mapping[str, object]:
        active_config = _inspection_config(inspected)
        if not isinstance(active_config, dict):
            return {}
        labels = active_config.get("labels")
        return labels if isinstance(labels, dict) else {}

    def close(self) -> None:
        """Persistent Microsandbox state intentionally outlives this invocation."""

        self._release_workload_lease()

    def removal_is_pending(self) -> bool:
        """Return a diagnostic-only view of the current sandbox admission gate."""

        if self._lifecycle_hooks is None or self._workload_lease is None:
            return False
        try:
            return self._lifecycle_hooks.removal_is_pending(self.plan.sandbox_name)
        except InfrastructureFailure:
            return False

    def _release_workload_lease(self) -> None:
        if self._workload_lease is None or self._lifecycle_hooks is None:
            return
        workload = self._workload_lease
        self._workload_lease = None
        self._lifecycle_hooks.release_lock(workload)

    def stop(self) -> None:
        """Stop the persistent VM without removing its reusable state."""

        self._checked(
            (self.executable, "stop", "--quiet", self.plan.sandbox_name),
            "stop sandbox after session",
        )
        self._facts.invalidate_sandbox(self.plan.sandbox_name)

    def _report(self, message: str) -> None:
        if self._progress is not None:
            self._progress(message)

    def _list(self) -> list[dict[str, object]]:
        records = _invocation_inventory(
            self._run,
            self.executable,
            self._environment,
            self._facts,
        )
        return [dict(item) for item in records]

    def _inspect(self) -> dict[str, object]:
        return self._inspect_named(self.plan.sandbox_name)

    def _inspect_named(self, sandbox_name: str) -> dict[str, object]:
        document = _invocation_inspection(
            self._run,
            self.executable,
            self._environment,
            sandbox_name,
            self._facts,
        )
        return dict(document)

    def _capture(
        self, argv: Sequence[str], operation: str
    ) -> subprocess.CompletedProcess[str]:
        try:
            completed = self._run(
                tuple(argv),
                env=self._environment,
                check=False,
                capture_output=True,
                **_TEXT_MODE,
            )
        except (OSError, ValueError) as error:
            raise _failure(f"Could not {operation}: {error}") from error
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "unknown error").strip()
            raise _failure(f"Could not {operation}: {detail}")
        return completed

    def _checked(
        self,
        argv: Sequence[str],
        operation: str,
        *,
        child_environment: Mapping[str, str] | None = None,
        waiting: str | None = None,
        timeout: float | None = None,
        quiet: bool = False,
        bounded_output: bool = False,
    ) -> None:
        stopped = threading.Event()
        reporter: threading.Thread | None = None
        if (
            waiting is not None
            and self._progress is not None
            and self._progress_interval is not None
        ):
            reporter = threading.Thread(
                target=self._report_while_waiting,
                args=(stopped, waiting),
                daemon=True,
            )
            reporter.start()
        try:
            try:
                environment = (
                    self._environment
                    if child_environment is None
                    else child_environment
                )
                if bounded_output and self._use_default_bounded_probe:
                    completed = _run_init_create_bounded(
                        tuple(argv),
                        env=environment,
                        timeout=timeout if timeout is not None else float("inf"),
                        output_limit=_INIT_CREATE_OUTPUT_LIMIT,
                    )
                elif bounded_output and self._bounded_probe_run is not None:
                    completed = self._bounded_probe_run(
                        tuple(argv),
                        env=environment,
                        timeout=timeout if timeout is not None else float("inf"),
                        output_limit=_INIT_CREATE_OUTPUT_LIMIT,
                    )
                else:
                    completed = self._run(
                        tuple(argv),
                        env=environment,
                        check=False,
                        **(
                            {"capture_output": True, **_TEXT_MODE}
                            if quiet
                            else {}
                        ),
                        **({} if timeout is None else {"timeout": timeout}),
                    )
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise _failure(f"Could not {operation}: {error}") from error
        finally:
            stopped.set()
            if reporter is not None:
                reporter.join()
        if completed.returncode != 0:
            detail = (
                _bounded_provider_diagnostic(completed)
                if bounded_output
                else (completed.stderr or completed.stdout or "").strip()
                if quiet
                else ""
            )
            suffix = f": {detail}" if detail else "."
            raise _failure(
                f"Could not {operation}; Microsandbox exited with "
                f"status {completed.returncode}{suffix}"
            )

    def _report_while_waiting(self, stopped: threading.Event, message: str) -> None:
        assert self._progress_interval is not None
        elapsed = self._progress_interval
        while not stopped.wait(self._progress_interval):
            self._report(f"{message} ({elapsed:g}s elapsed).")
            elapsed += self._progress_interval


def _bounded_provider_diagnostic(
    completed: subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes],
) -> str:
    """Render one bounded provider failure without terminal control bytes."""

    outputs = (completed.stdout or b"", completed.stderr or b"")
    for output in outputs:
        if isinstance(output, bytes):
            exceeded = len(output) > _INIT_CREATE_OUTPUT_LIMIT
        else:
            exceeded = len(output) > _INIT_CREATE_OUTPUT_LIMIT or len(
                output.encode("utf-8", "replace")
            ) > _INIT_CREATE_OUTPUT_LIMIT
        if exceeded:
            return (
                "provider output exceeded the "
                f"{_INIT_CREATE_OUTPUT_LIMIT}-byte limit"
            )
    selected = completed.stderr or completed.stdout or b""
    if isinstance(selected, bytes):
        selected = selected.decode("utf-8", "replace")
    return sanitize_session_display(selected.strip())


def _run_init_create_bounded(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout: float,
    output_limit: int,
) -> subprocess.CompletedProcess[bytes]:
    """Capture init-create diagnostics and reap its exact process group."""

    if output_limit <= 0:
        raise ValueError("output limit must be positive")
    if os.name == "nt":
        from .windows_host import capture

        return capture(
            argv, env=env, timeout=timeout, stdout_limit=output_limit,
            stderr_limit=output_limit, keep_descendants=len(argv) > 1 and argv[1] == "create",
        )
    process = subprocess.Popen(
        argv,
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
    readers: list[threading.Thread] = []
    reaped = False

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

    def signal_group(signum: int) -> None:
        if sys.platform == "darwin":
            from .darwin_processes import signal_group as signal_darwin_group

            signal_darwin_group(process.pid, signum)
            return
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            pass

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
        deadline = time.monotonic() + _INIT_CREATE_CLEANUP_SECONDS
        while group_has_live_members():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(_INIT_CREATE_POLL_SECONDS, remaining))
        return True

    def terminate_and_reap() -> None:
        nonlocal reaped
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
            process.wait(timeout=_INIT_CREATE_CLEANUP_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            process.wait(timeout=_INIT_CREATE_CLEANUP_SECONDS)
        reaped = True
        if not group_finished:
            raise subprocess.SubprocessError(
                "init-create process group remained alive after terminate/kill"
            )

    def finish_readers() -> None:
        deadline = time.monotonic() + _INIT_CREATE_CLEANUP_SECONDS
        for reader in readers:
            reader.join(timeout=max(0.0, deadline - time.monotonic()))
        process.stdout.close()
        process.stderr.close()
        if any(reader.is_alive() for reader in readers):
            raise subprocess.SubprocessError(
                "init-create diagnostic readers could not be cleaned up"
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
            time.sleep(min(_INIT_CREATE_POLL_SECONDS, remaining))
        if overflow.is_set() or timed_out or group_has_live_members():
            terminate_and_reap()
        else:
            process.wait(timeout=_INIT_CREATE_CLEANUP_SECONDS)
            reaped = True
        finish_readers()
    except BaseException:
        try:
            terminate_and_reap()
        finally:
            finish_readers()
        raise

    stdout = bytes(captured[0])
    stderr = bytes(captured[1])
    if timed_out:
        raise subprocess.TimeoutExpired(
            tuple(argv), timeout, output=stdout, stderr=stderr
        )
    return subprocess.CompletedProcess(tuple(argv), process.returncode, stdout, stderr)


def discover_microsandbox(
    *,
    home: str,
    is_file: Callable[[str], bool] = os.path.isfile,
    is_executable: Callable[[str, int], bool] = os.access,
    environment: Mapping[str, str] | None = None,
    dependencies: MicrosandboxDependencies | None = None,
    probe_version: bool = True,
    validate_path: Callable[[str], None] | None = None,
    safe_sync_provider: bool = False,
    facts: MicrosandboxInvocationFacts | None = None,
) -> str:
    """Find a supported Microsandbox at a conventional absolute path."""

    # Installed packages may carry a private runtime. Source checkouts and
    # editable installs keep using the host runtime, independent of PATH.
    prefix = Path(sys.prefix)
    private = ()
    if prefix.is_absolute() and Path(__file__).is_relative_to(prefix):
        private = (str(prefix / "bin/msb"),)
    candidates = (
        *private,
        os.path.join(home, ".local", "bin", "msb"),
        os.path.join(home, ".microsandbox", "bin", "msb"),
        "/opt/homebrew/bin/msb",
        "/home/linuxbrew/.linuxbrew/bin/msb",
        "/usr/local/bin/msb",
        "/usr/bin/msb",
    )
    if os.name == "nt":
        # Invoke the native CLI directly to preserve its status and pipe lifetime.
        from microsandbox._microsandbox import resolved_cli_msb_path

        candidates = (str(resolved_cli_msb_path()), str(Path(home) / ".microsandbox/bin/msb.exe"))
    for candidate in candidates:
        if is_file(candidate) and is_executable(candidate, os.X_OK):
            if validate_path is not None:
                validate_path(candidate)
            if probe_version:
                _require_supported_microsandbox(
                    candidate,
                    environment=environment,
                    dependencies=dependencies,
                    safe_sync_provider=safe_sync_provider,
                    facts=facts,
                )
            return candidate
    raise _failure(
        "Microsandbox is required. Install the open-source 'msb' CLI "
        "from https://github.com/superradcompany/microsandbox and retry."
    )


def admit_microsandbox_sync_hook_driver(
    *,
    executable: str,
    sandbox_name: str,
    environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
    facts: MicrosandboxInvocationFacts | None = None,
) -> SyncHookDriverBinding:
    """Admit the proven provider before any hook temporary resource exists."""

    if not os.path.isabs(executable):
        raise ValueError("Microsandbox executable must be absolute")
    resolved_executable = os.path.realpath(executable)
    try:
        executable_stat = os.stat(resolved_executable)
    except OSError as error:
        raise _failure(
            "Microsandbox executable is unavailable for sync hooks."
        ) from error
    if not stat.S_ISREG(executable_stat.st_mode) or not os.access(
        resolved_executable, os.X_OK
    ):
        raise _failure(
            "Microsandbox executable is not an executable regular file for "
            "sync hooks."
        )
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", sandbox_name) is None:
        raise ValueError("Microsandbox sandbox name is invalid")

    _require_supported_microsandbox(
        resolved_executable,
        environment=environment,
        dependencies=dependencies,
        facts=facts,
        minimum_version=_SYNC_HOOK_MINIMUM_MICROSANDBOX_VERSION,
        minimum_requirement="Synchronization hooks require",
    )

    return SyncHookDriverBinding(
        lambda private_directory: _write_microsandbox_guest_exec(
            executable=resolved_executable,
            sandbox_name=sandbox_name,
            private_directory=private_directory,
            environment=environment,
        )
    )


def _write_microsandbox_guest_exec(
    *,
    executable: str,
    sandbox_name: str,
    private_directory: str,
    environment: Mapping[str, str],
) -> str:
    """Materialize one already-admitted Microsandbox driver binding."""

    if not os.path.isabs(private_directory):
        raise ValueError("private sync directory must be absolute")
    resolved_directory = os.path.realpath(private_directory)
    if resolved_directory != private_directory:
        raise ValueError("private sync directory must already be resolved")
    directory_stat = os.stat(resolved_directory)
    if os.name == "nt":
        from .windows_host import guest_exec_wrapper, private_directory as is_private

        if not stat.S_ISDIR(directory_stat.st_mode) or not is_private(resolved_directory):
            raise ValueError("sync directory must be private")
        return guest_exec_wrapper(resolved_directory, executable, sandbox_name, environment)
    if (
        not stat.S_ISDIR(directory_stat.st_mode)
        or stat.S_IMODE(directory_stat.st_mode) != 0o700
    ):
        raise ValueError("private sync directory must be a mode-0700 directory")

    lines = ["#!/bin/sh"]
    if "MSB_HOME" in environment:
        state_home = environment["MSB_HOME"]
        if "\x00" in state_home:
            raise ValueError("MSB_HOME contains a null byte")
        lines.append(f"export MSB_HOME={shlex.quote(state_home)}")
    lines.append(
        "exec "
        f"{shlex.quote(executable)} exec --stream --quiet "
        f"{shlex.quote(sandbox_name)} -- \"$@\""
    )
    wrapper = os.path.join(resolved_directory, "guest-exec")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(wrapper, flags, 0o700)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write("\n".join(lines) + "\n")
        os.chmod(wrapper, 0o700)
    except OSError as error:
        raise _failure(
            "Could not materialize the sync hook guest executable."
        ) from error
    return wrapper


def _probe_microsandbox_version(
    executable: str,
    *,
    environment: Mapping[str, str] | None,
    run,
    facts: MicrosandboxInvocationFacts | None,
):
    completed = facts._versions.get(executable) if facts is not None else None
    if completed is None:
        completed = run(
            (executable, "--version"),
            env=dict(os.environ if environment is None else environment),
            check=False,
            capture_output=True,
            **_TEXT_MODE,
        )
        if completed.returncode == 0 and facts is not None:
            facts._versions[executable] = completed
    return completed


def _microsandbox_version(
    executable: str,
    *,
    environment: Mapping[str, str] | None,
    run,
    facts: MicrosandboxInvocationFacts | None,
) -> tuple[int, int, int]:
    """Return the installed release so callers can pick its CLI syntax."""

    try:
        completed = _probe_microsandbox_version(
            executable, environment=environment, run=run, facts=facts
        )
    except (OSError, ValueError) as error:
        raise _failure(f"Could not determine Microsandbox version: {error}") from error
    output = ((completed.stdout or "") + " " + (completed.stderr or "")).strip()
    match = (
        _MICROSANDBOX_VERSION.search(output)
        if completed.returncode == 0
        else None
    )
    if match is None:
        raise _failure(
            "Could not determine Microsandbox version from 'msb --version' "
            f"output: {output!r}."
        )
    return tuple(int(part) for part in match.group(1, 2, 3))


def _require_supported_microsandbox(
    executable: str,
    *,
    environment: Mapping[str, str] | None,
    dependencies: MicrosandboxDependencies | None,
    safe_sync_provider: bool = False,
    minimum_version: tuple[int, int, int] | None = None,
    minimum_requirement: str = "The credential boundary requires",
    facts: MicrosandboxInvocationFacts | None = None,
) -> None:
    try:
        completed = _probe_microsandbox_version(
            executable,
            environment=environment,
            run=(dependencies or MicrosandboxDependencies()).run,
            facts=facts,
        )
    except (OSError, ValueError) as error:
        if safe_sync_provider:
            raise _failure("Git synchronization failed (provider).") from error
        raise _failure(
            f"Could not determine Microsandbox version: {error}"
        ) from error
    if completed.returncode != 0:
        if safe_sync_provider:
            raise _failure("Git synchronization failed (provider).")
        detail = (completed.stderr or completed.stdout or "unknown error").strip()
        raise _failure(f"Could not determine Microsandbox version: {detail}")

    raw_stdout = completed.stdout or ""
    raw_stderr = completed.stderr or ""
    stdout = raw_stdout.strip()
    stderr = raw_stderr.strip()
    if minimum_version is not None:
        required = ".".join(str(part) for part in minimum_version)
        canonical = _CANONICAL_MICROSANDBOX_VERSION.fullmatch(raw_stdout)
        version = (
            tuple(int(part) for part in canonical.group(1, 2, 3))
            if canonical is not None
            else None
        )
        if raw_stderr or version is None or version < minimum_version:
            raise _failure(
                "Could not verify a supported Microsandbox version from canonical "
                f"'msb --version' stdout: {stdout!r}; stderr: {stderr!r}. "
                f"{minimum_requirement} Microsandbox "
                f"{required} or newer."
            )
        return

    output = stdout or stderr
    match = _MICROSANDBOX_VERSION.search(output)
    if match is None:
        if safe_sync_provider:
            raise _failure("Git synchronization failed (provider).")
        raise _failure(
            "Could not determine Microsandbox version from 'msb --version' output: "
            f"{output!r}. Install Microsandbox 0.6.8 or newer and retry."
        )
    version = tuple(int(part) for part in match.group(1, 2, 3))
    prerelease = (match.group(4) or "").startswith("-")
    if version < _MINIMUM_MICROSANDBOX_VERSION or (
        version == _MINIMUM_MICROSANDBOX_VERSION and prerelease
    ):
        rendered = ".".join(str(part) for part in version) + (match.group(4) or "")
        raise _failure(
            f"Microsandbox {rendered} is too old; LibreSBX requires "
            "Microsandbox 0.6.8 or newer. Upgrade Microsandbox and retry."
        )


def format_dry_run(plan: MicrosandboxPlan, executable: str) -> str:
    """Render create/bootstrap/exec intent without exposing environment values."""

    blocks = [
        "# refresh-policy\n# effective "
        + ("refresh" if plan.refresh else "preserve-existing")
    ]
    if plan.workspace_policy is not None:
        policy = plan.workspace_policy
        workspace_lines = [
            "# workspace-policy",
            f"# mode {_dry_run_quote(policy.mode.value)}",
            f"# source-root {_dry_run_quote(policy.source_root)}",
            f"# guest-root {_dry_run_quote(policy.guest_root)}",
            f"# guest-cwd {_dry_run_quote(policy.guest_cwd)}",
        ]
        if policy.isolated:
            workspace_lines.append("# snapshot isolated persistent creation copy")
            workspace_lines.extend(
                (
                    "# git-return automatic managed lifecycle",
                    "# git-return-target direct host remote-tracking refs",
                    "# git-return-prefix collision-free allocation at creation",
                    f"# git-seed-mode {policy.git_seed_mode.value}",
                )
            )
            if plan.state_root is not None:
                workspace_lines.append(
                    "# active-state "
                    + _dry_run_quote(
                        os.path.join(
                            plan.state_root,
                            "sandboxes",
                            plan.sandbox_name,
                        )
                    )
                )
        else:
            workspace_lines.append("# snapshot live writable host workspace")
        workspace_lines.extend(
            f"# mask {mask.kind.value} {_dry_run_quote(mask.destination)}"
            for mask in plan.masks
        )
        workspace_lines.extend(
            "# mask-skipped absent "
            f"{mask.kind.value} "
            + _dry_run_quote(
                posixpath.join(policy.guest_root, *mask.relative_path.split("/"))
            )
            for mask in policy.skipped_masks
        )
        blocks.append("\n".join(workspace_lines))
    if plan.template is not None:
        selector = plan.template_selector or plan.template.path or "<builtin>"
        template_lines = [
            "# environment-template",
            f"# selector {_dry_run_quote(selector)}",
            f"# resolved-file {_dry_run_quote(plan.template.path or '<builtin>')}",
            f"# digest {_dry_run_quote(plan.template.digest or '<deferred>')}",
            f"# effective-image {_dry_run_quote(plan.image)}",
        ]
        if plan.vnc_enabled:
            template_lines.append("# Install Chrome and the VNC desktop on first creation")
        if plan.template.entrypoint is not None:
            template_lines.append(
                "# entrypoint "
                + _dry_run_quote(json.dumps(plan.template.entrypoint))
            )
        template_lines.extend(
            _dry_run_join(("ALLOW_HOST_TCP", str(port)))
            for port in plan.template.host_tcp_ports
        )
        template_lines.extend(
            _dry_run_join(("PUBLISH_TCP", str(host), str(guest)))
            for host, guest in plan.template.published_tcp_ports
        )
        template_lines.extend(
            _dry_run_join(("COPY", item.source, item.destination))
            for item in plan.template.copies
        )
        template_lines.extend(
            _dry_run_join(
                (
                    "RUN",
                    *(("--verbose",) if item.verbose else ()),
                    item.command,
                )
            )
            for item in plan.template.runs
        )
        template_lines.extend(
            _dry_run_join(("ENV", name, "<redacted>"))
            for name, _value in plan.template.environment
        )
        blocks.append("\n".join(template_lines))
    docker_lines = [
        "# docker-capability",
        f"# requested {plan.docker_mode.value}",
        f"# resolution {plan.effective_docker_mode}",
        f"# state {plan.docker_state.value}",
        f"# root-size {plan.root_size} logical-capacity "
        "physical-allocation=unobserved",
        f"# docker-size {plan.docker_size} logical-capacity mount="
        + _dry_run_quote(
            _DOCKER_DATA_PATH if plan.docker_capable is True else "none"
        )
        + " physical-allocation=unobserved",
        "# manifest "
        + _dry_run_quote(plan.image_manifest_digest or "unresolved"),
        f"# label {plan.docker_label.value}",
        "# init " + _dry_run_quote(plan.init or "none"),
        f"# init-source {plan.init_source.value}",
    ]
    blocks.append("\n".join(docker_lines))
    volume_create = plan.docker_volume_create_argv(executable)
    if volume_create is not None:
        blocks.append(
            "# prove-docker-volume-absent\n"
            + _dry_run_join(plan.docker_volume_list_argv(executable))
        )
        blocks.append(
            "# create-docker-volume-if-missing\n"
            + _dry_run_join(volume_create)
        )
    preview_create_argv = tuple(
        f"{_CREATION_LABEL}=<new>"
        if argument.startswith(f"{_CREATION_LABEL}=")
        else argument
        for argument in plan.create_argv(executable)
    )
    blocks.append("# create-if-missing\n" + _dry_run_join(preview_create_argv))
    workspace_copy = plan.isolated_workspace_copy_argv(executable)
    if workspace_copy is not None:
        blocks.append(
            "# copy-isolated-workspace-after-create\n"
            + _dry_run_join(workspace_copy)
        )
    snapshot = plan.claude_account_snapshot
    for mkdir_argv, copy_argv, ownership_argv in (
        plan.builtin_agent_state_copy_argv(executable)
    ):
        blocks.append(
            "# prepare-built-in-agent-state-directory\n"
            + _dry_run_join(mkdir_argv)
        )
        blocks.append(
            "# copy-built-in-agent-state-after-create\n"
            + _dry_run_join(copy_argv)
        )
        blocks.append(
            "# set-built-in-agent-state-ownership\n"
            + _dry_run_join(ownership_argv)
        )
    if snapshot is not None:
        blocks.append(
            "# copy-account-metadata-after-create\n"
            + _dry_run_join(
                (
                    executable,
                    "copy",
                    "--quiet",
                    "<private-claude-account-snapshot>",
                    f"{plan.sandbox_name}:{snapshot.destination}",
                )
            )
        )
    for argv in plan.git_identity_argv(executable):
        redacted = (*argv[:-1], "<redacted>")
        blocks.append(
            "# configure-host-git-identity-after-create\n"
            + _dry_run_join(redacted)
        )
    parent_ownership = plan.workspace_parent_ownership_argv(executable)
    if parent_ownership is not None:
        blocks.append(
            "# align-workspace-parent-owner\n"
            + _dry_run_join(parent_ownership)
        )
    if plan.template is not None and plan.template.runs:
        for instruction in plan.template.runs:
            source = instruction.path
            label = (
                str(instruction.line)
                if source is None or source == plan.template.path
                else _dry_run_quote(f"{source}:{instruction.line}")
            )
            blocks.append(
                f"# prepare-if-needed {label}\n"
                + _dry_run_join(
                    plan.preparation_argv(executable, instruction)
                )
            )
    redacted = list(plan.exec_argv(executable))
    for index, argument in enumerate(redacted[:-1]):
        if argument == "--env":
            name = redacted[index + 1].split("=", 1)[0]
            redacted[index + 1] = f"{name}=<redacted>"
    blocks.append("# execute\n" + _dry_run_join(redacted))
    return "\n\n".join(blocks)


def _dry_run_join(arguments: Sequence[str]) -> str:
    return " ".join(_dry_run_quote(argument) for argument in arguments)


def _dry_run_quote(value: str) -> str:
    """Quote one argument after escaping anything unsafe in line output."""

    escaped: list[str] = []
    named_controls = {
        "\a": r"\a",
        "\b": r"\b",
        "\t": r"\t",
        "\n": r"\n",
        "\v": r"\v",
        "\f": r"\f",
        "\r": r"\r",
    }
    for character in value:
        if character == "\\" and os.name != "nt":
            escaped.append(r"\\")
        elif character in named_controls:
            escaped.append(named_controls[character])
        elif character.isprintable():
            escaped.append(character)
        else:
            codepoint = ord(character)
            if codepoint <= 0xFF:
                escaped.append(f"\\x{codepoint:02x}")
            elif codepoint <= 0xFFFF:
                escaped.append(f"\\u{codepoint:04x}")
            else:
                escaped.append(f"\\U{codepoint:08x}")
    return shlex.quote("".join(escaped))


def _parse_cpus(value: str | None) -> int | None:
    if value is None:
        return None
    if not value.isdecimal() or not 1 <= int(value) <= 256:
        raise ValueError("--cpus must be an integer between 1 and 256")
    return int(value)


def _agent_default_cpus() -> int:
    """Match the established agent-sandbox default within Microsandbox limits."""

    count = os.cpu_count()
    if count is None or count < 1:
        raise ValueError("could not determine host CPUs; set --cpus explicitly")
    return min(count, _MAX_CPUS)


def _agent_default_memory() -> tuple[str, str]:
    """Return the creation size and the old default used to find existing VMs."""

    limit_mib = _MAX_DEFAULT_MEMORY_MIB
    try:
        if os.name == "nt":
            from .windows_host import memory_status_mib

            physical_mib, available_commit_mib = memory_status_mib()
            # Windows charges the guest allocation at boot. Leave room for
            # the host, with a floor for the guest OS, Docker and the agent.
            budget_mib = available_commit_mib // 2
            limit_mib = min(limit_mib, max(768, budget_mib // 256 * 256))
        else:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            physical_mib = pages * page_size // (1024 * 1024)
    except (AttributeError, OSError, ValueError) as error:
        raise ValueError(
            "could not determine host memory; set --memory explicitly"
        ) from error
    if physical_mib < 1:
        raise ValueError("could not determine host memory; set --memory explicitly")
    half_memory_mib = max(1, physical_mib // 2)
    return f"{min(half_memory_mib, limit_mib)}M", f"{min(half_memory_mib, 32 * 1024)}M"


def _agent_terminal_environment(
    explicit: Sequence[tuple[str, str]],
    host_environment: Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    defaults = [("TERM", "xterm-256color")]
    defaults.extend(
        (name, host_environment[name])
        for name in _TERMINAL_ENVIRONMENT
        if host_environment.get(name)
    )
    return _validate_environment((*defaults, *explicit))


def _parse_memory(value: str | None) -> str | None:
    if value is None:
        return None
    match = _MEMORY.fullmatch(value)
    if match is None:
        raise ValueError("--memory must be a positive integer followed by M or G")
    return f"{int(match.group(1))}{match.group(2).upper()}"


def _parse_storage_size(value: str, option: str) -> str:
    match = _MEMORY.fullmatch(value)
    if match is None:
        raise ValueError(
            f"{option} must be a positive integer followed by M or G"
        )
    return f"{int(match.group(1))}{match.group(2).upper()}"


def _validate_environment(
    values: Sequence[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    observed: dict[str, str] = {}
    for name, value in values:
        if _ENVIRONMENT_NAME.fullmatch(name) is None:
            raise ValueError(f"invalid environment variable name: {name!r}")
        observed[name] = value
    return tuple(observed.items())


def _validate_git_identity(
    values: Sequence[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    observed: dict[str, str] = {}
    for key, value in values:
        if key not in _GIT_IDENTITY_KEYS:
            raise ValueError(f"unsupported host Git identity key: {key!r}")
        if key in observed:
            raise ValueError(f"duplicate host Git identity key: {key!r}")
        if not isinstance(value, str) or not value or "\0" in value:
            raise ValueError(f"invalid host Git identity value for {key}")
        observed[key] = value
    return tuple(
        (key, observed[key]) for key in _GIT_IDENTITY_KEYS if key in observed
    )


def _plan_workspace_parent_ownership(
    source: str,
    destination: str,
    policy: WorkspacePolicy | None,
    projections: Sequence[MicrosandboxProjection],
    stat_path: Callable[[str], os.stat_result],
) -> tuple[str, str] | None:
    """Select one synthetic guest parent when its host ownership is inherited."""

    if policy is None or policy.isolated:
        return None
    source_parent = os.path.dirname(source)
    destination_parent = posixpath.dirname(destination)
    if destination_parent in {"", posixpath.sep}:
        return None
    if any(
        projection.destination != destination
        and posixpath.commonpath((destination_parent, projection.destination)) == projection.destination
        for projection in projections
    ):
        return None
    source_info = stat_path(source)
    parent_info = stat_path(source_parent)
    if (source_info.st_uid, source_info.st_gid) != (
        parent_info.st_uid,
        parent_info.st_gid,
    ):
        return None
    return destination, destination_parent


def _deduplicate_projections(
    projections: Sequence[MicrosandboxProjection],
) -> tuple[MicrosandboxProjection, ...]:
    result: list[MicrosandboxProjection] = []
    by_destination: dict[str, MicrosandboxProjection] = {}
    for projection in projections:
        previous = by_destination.get(projection.destination)
        if previous is not None:
            if previous != projection:
                raise ValueError(
                    f"conflicting sandbox path: {projection.destination}"
                )
            continue
        by_destination[projection.destination] = projection
        result.append(projection)
    return tuple(result)


def _bind_destination(path: str) -> str:
    if os.name != "nt":
        return path
    drive, tail = os.path.splitdrive(path)
    if not re.fullmatch("[A-Za-z]:", drive) or ":" in tail:
        raise ValueError("Windows binds require a local drive path")
    return f"/mnt/{drive[0].lower()}" + tail.replace(os.sep, "/")


def _template_projections(
    template: ResolvedTemplate | None,
) -> tuple[MicrosandboxProjection, ...]:
    if template is None:
        return ()
    projections: list[MicrosandboxProjection] = []
    for item in template.copies:
        if not os.path.isabs(item.source):
            raise ValueError(f"template source must be absolute: {item.source}")
        if not posixpath.isabs(item.destination):
            raise ValueError(
                f"template destination must be absolute: {item.destination}"
            )
        if item.kind not in {"file", "directory"}:
            raise ValueError(f"unsupported template source kind: {item.kind}")
        projections.append(
            MicrosandboxProjection(
                item.source,
                item.destination,
                ProjectionMode.READ_ONLY,
                item.kind == "directory",
            )
        )
    return tuple(projections)


def _reject_template_conflicts(
    template_projections: Sequence[MicrosandboxProjection],
    projections: Sequence[MicrosandboxProjection],
    hidden_paths: Sequence[str],
) -> None:
    for index, left in enumerate(template_projections):
        for right in template_projections[index + 1 :]:
            if _paths_overlap(left.destination, right.destination):
                raise ValueError(
                    "environment template destinations overlap: "
                    f"{left.destination} and {right.destination}"
                )
        for destination in hidden_paths:
            if left.destination == destination:
                raise ValueError(
                    "environment template destination overlaps hidden path: "
                    f"{left.destination} and {destination}"
                )
        for right in projections:
            if _paths_overlap(left.destination, right.destination):
                raise ValueError(
                    "environment template destination overlaps sandbox path: "
                    f"{left.destination} and {right.destination}"
                )
        for destination in hidden_paths:
            if _paths_overlap(left.destination, destination):
                raise ValueError(
                    "environment template destination overlaps hidden path: "
                    f"{left.destination} and {destination}"
                )


def _reject_projection_conflicts(
    projections: Sequence[MicrosandboxProjection],
) -> None:
    for index, left in enumerate(projections):
        for right in projections[index + 1 :]:
            if (
                _paths_overlap(left.destination, right.destination)
                and left.mode is not right.mode
            ):
                raise ValueError(
                    "read-only copies cannot overlap live writable mounts: "
                    f"{left.destination} and {right.destination}"
                )


def _paths_overlap(left: str, right: str) -> bool:
    try:
        common = posixpath.commonpath((left, right))
    except ValueError:
        return False
    return common in {left, right}


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _failure(message: str) -> InfrastructureFailure:
    return InfrastructureFailure(message, stream=OutputStream.STDERR)
