"""Provider-neutral detachable-session contracts and selection policy.

Provider adapters own inventory and terminal mechanics.  This module owns the
bounded values crossing that boundary and the pure sandbox/session selection
rules used by application code.  It deliberately contains no provider or CLI
presentation knowledge.
"""

from __future__ import annotations

import os
import unicodedata
from contextlib import AbstractContextManager, nullcontext
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

from .models import CommandOutcome


MAX_SESSION_RECORDS = 256
MAX_SESSION_RESPONSE_BYTES = 1024 * 1024
MAX_SESSION_FIELD_BYTES = 4 * 1024
MAX_RECONCILIATION_WORK_ITEMS = 256
SESSION_DISPLAY_COMMAND_METADATA = "libresbx.display-command"


class SessionContractError(ValueError):
    """Provider data or an application request violates the session contract."""


def normalize_session_field(value: str, *, field: str) -> str:
    """Normalize one bounded, untrusted display field without rendering it."""

    if not isinstance(value, str):
        raise SessionContractError(f"{field} must be text")
    try:
        normalized = unicodedata.normalize("NFC", value)
        encoded = normalized.encode("utf-8")
    except (TypeError, UnicodeError) as error:
        raise SessionContractError(f"{field} must be valid UTF-8 text") from error
    if len(encoded) > MAX_SESSION_FIELD_BYTES:
        raise SessionContractError(
            f"{field} exceeds {MAX_SESSION_FIELD_BYTES} UTF-8 bytes"
        )
    return normalized


def sanitize_session_display(value: str) -> str:
    """Render one normalized provider field without terminal control bytes."""

    return "".join(
        character if "\x20" <= character <= "\x7e" else "?"
        for character in value
    )


def format_session_command(command: Sequence[str]) -> str:
    """Format user-requested argv without losing accepted command text."""

    if any(not isinstance(argument, str) for argument in command):
        raise SessionContractError("session command arguments must be text")
    display = " ".join(command)
    try:
        encoded = display.encode("utf-8")
    except UnicodeError as error:
        raise SessionContractError(
            "session command must be valid UTF-8 text"
        ) from error
    if len(encoded) > MAX_SESSION_FIELD_BYTES:
        raise SessionContractError(
            f"session command exceeds {MAX_SESSION_FIELD_BYTES} UTF-8 bytes"
        )
    return display


@dataclass(frozen=True, order=True)
class SessionId:
    """One canonical sandbox-local session number from 1 through 256."""

    value: str

    def __post_init__(self) -> None:
        value = normalize_session_field(self.value, field="session ID")
        if (
            not value.isascii()
            or not value.isdecimal()
            or value.startswith("0")
            or len(value) > 3
            or int(value) > MAX_SESSION_RECORDS
        ):
            raise SessionContractError(
                "session ID must be a canonical number from 1 through 256"
            )
        object.__setattr__(self, "value", value)

    def __str__(self) -> str:
        return self.value


class SessionLiveness(str, Enum):
    """Provider-authoritative workload liveness."""

    LIVE = "live"
    EXITED = "exited"
    UNCERTAIN = "uncertain"


class SessionAttachment(str, Enum):
    """Whether at least one terminal client is known to be attached."""

    DETACHED = "detached"
    ATTACHED = "attached"
    UNCERTAIN = "uncertain"


class SessionUncertaintyReason(str, Enum):
    """Stable causes for refusing a state-sensitive session operation."""

    CONNECTION_LOST = "connection-lost"
    PROVIDER_UNAVAILABLE = "provider-unavailable"
    MALFORMED_STATE = "malformed-state"
    RECONCILIATION_INCOMPLETE = "reconciliation-incomplete"


@dataclass(frozen=True)
class SessionExit:
    """A provider-confirmed terminal workload exit."""

    outcome: CommandOutcome
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, CommandOutcome):
            raise SessionContractError("session exit requires a command outcome")
        if self.observed_at is not None and (
            self.observed_at.tzinfo is None
            or self.observed_at.utcoffset() is None
        ):
            raise SessionContractError("session exit timestamp must be timezone-aware")


@dataclass(frozen=True)
class SessionUncertainty:
    """Why the provider cannot safely claim a live or exited state."""

    reason: SessionUncertaintyReason
    detail: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.reason, SessionUncertaintyReason):
            raise SessionContractError("invalid session uncertainty reason")
        object.__setattr__(
            self,
            "detail",
            normalize_session_field(self.detail, field="uncertainty detail"),
        )


@dataclass(frozen=True)
class SessionRecord:
    """One bounded provider-authoritative session inventory record."""

    sandbox: str
    session_id: SessionId
    command: str
    created_at: datetime
    liveness: SessionLiveness
    attachment: SessionAttachment
    detachable: bool = True
    exit: SessionExit | None = None
    uncertainty: SessionUncertainty | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "sandbox",
            normalize_session_field(self.sandbox, field="sandbox name"),
        )
        object.__setattr__(
            self,
            "command",
            normalize_session_field(self.command, field="session command"),
        )
        if not self.sandbox:
            raise SessionContractError("sandbox name must not be empty")
        if not isinstance(self.session_id, SessionId):
            raise SessionContractError("session record requires a normalized session ID")
        if not isinstance(self.created_at, datetime) or (
            self.created_at.tzinfo is None or self.created_at.utcoffset() is None
        ):
            raise SessionContractError("session creation timestamp must be timezone-aware")
        if not isinstance(self.liveness, SessionLiveness):
            raise SessionContractError("invalid session liveness")
        if not isinstance(self.attachment, SessionAttachment):
            raise SessionContractError("invalid session attachment")
        if not isinstance(self.detachable, bool):
            raise SessionContractError("session detachable state must be boolean")
        if self.exit is not None and not isinstance(self.exit, SessionExit):
            raise SessionContractError("session record exit must be a session exit")
        if self.uncertainty is not None and not isinstance(
            self.uncertainty, SessionUncertainty
        ):
            raise SessionContractError(
                "session record uncertainty must be session uncertainty"
            )

        if self.liveness is SessionLiveness.LIVE:
            if self.attachment is SessionAttachment.UNCERTAIN:
                raise SessionContractError(
                    "live session attachment must be attached or detached"
                )
            if self.exit is not None or self.uncertainty is not None:
                raise SessionContractError(
                    "live session must not carry exit or uncertainty state"
                )
        elif self.liveness is SessionLiveness.EXITED:
            if self.attachment is not SessionAttachment.DETACHED:
                raise SessionContractError("exited session must be detached")
            if self.exit is None or self.uncertainty is not None:
                raise SessionContractError(
                    "exited session requires only a confirmed exit"
                )
        else:
            if self.attachment is not SessionAttachment.UNCERTAIN:
                raise SessionContractError(
                    "uncertain session must have uncertain attachment"
                )
            if self.exit is not None or self.uncertainty is None:
                raise SessionContractError(
                    "uncertain session requires only uncertainty evidence"
                )


@dataclass(frozen=True)
class SessionInventory:
    """One provider response after enforcing count and encoded-byte bounds."""

    records: tuple[SessionRecord, ...]
    response_bytes: int

    def __post_init__(self) -> None:
        records = tuple(self.records)
        if len(records) > MAX_SESSION_RECORDS:
            raise SessionContractError(
                f"session inventory exceeds {MAX_SESSION_RECORDS} records"
            )
        if any(not isinstance(record, SessionRecord) for record in records):
            raise SessionContractError("session inventory contains an invalid record")
        if (
            not isinstance(self.response_bytes, int)
            or isinstance(self.response_bytes, bool)
            or self.response_bytes < 0
            or self.response_bytes > MAX_SESSION_RESPONSE_BYTES
        ):
            raise SessionContractError(
                "session inventory response must be between 0 and "
                f"{MAX_SESSION_RESPONSE_BYTES} bytes"
            )
        object.__setattr__(self, "records", records)


class TerminalConnectionState(str, Enum):
    """Why an attached terminal connection returned to the application."""

    DETACHED = "detached"
    EXITED = "exited"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class TerminalConnectionOutcome:
    """Lossless result of one terminal attachment."""

    state: TerminalConnectionState
    exit: SessionExit | None = None
    uncertainty: SessionUncertainty | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.state, TerminalConnectionState):
            raise SessionContractError("invalid terminal connection state")
        if self.exit is not None and not isinstance(self.exit, SessionExit):
            raise SessionContractError("terminal outcome exit must be a session exit")
        if self.uncertainty is not None and not isinstance(
            self.uncertainty, SessionUncertainty
        ):
            raise SessionContractError(
                "terminal outcome uncertainty must be session uncertainty"
            )
        if self.state is TerminalConnectionState.DETACHED:
            valid = self.exit is None and self.uncertainty is None
        elif self.state is TerminalConnectionState.EXITED:
            valid = self.exit is not None and self.uncertainty is None
        else:
            valid = self.exit is None and self.uncertainty is not None
        if not valid:
            raise SessionContractError(
                f"terminal {self.state.value} outcome carries incompatible state"
            )

    @classmethod
    def detached(cls) -> TerminalConnectionOutcome:
        return cls(TerminalConnectionState.DETACHED)

    @classmethod
    def exited(cls, exit: SessionExit) -> TerminalConnectionOutcome:
        return cls(TerminalConnectionState.EXITED, exit=exit)

    @classmethod
    def uncertain(
        cls, uncertainty: SessionUncertainty
    ) -> TerminalConnectionOutcome:
        return cls(TerminalConnectionState.UNCERTAIN, uncertainty=uncertainty)


class ReconciliationState(str, Enum):
    """Result of one bounded reconciliation work item."""

    LIVE = "live"
    RECONCILED = "reconciled"
    PENDING = "pending"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class ReconciliationItem:
    """One session considered by provider reconciliation."""

    session_id: SessionId
    state: ReconciliationState
    exit: SessionExit | None = None
    uncertainty: SessionUncertainty | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, SessionId):
            raise SessionContractError(
                "reconciliation item requires a normalized session ID"
            )
        if not isinstance(self.state, ReconciliationState):
            raise SessionContractError("invalid reconciliation state")
        if self.exit is not None and not isinstance(self.exit, SessionExit):
            raise SessionContractError(
                "reconciliation item exit must be a session exit"
            )
        if self.uncertainty is not None and not isinstance(
            self.uncertainty, SessionUncertainty
        ):
            raise SessionContractError(
                "reconciliation item uncertainty must be session uncertainty"
            )
        if self.state is ReconciliationState.LIVE:
            valid = self.exit is None and self.uncertainty is None
        elif self.state in {
            ReconciliationState.RECONCILED,
            ReconciliationState.PENDING,
        }:
            valid = self.exit is not None and self.uncertainty is None
        else:
            valid = self.exit is None and self.uncertainty is not None
        if not valid:
            raise SessionContractError(
                f"reconciliation {self.state.value} item carries incompatible state"
            )


@dataclass(frozen=True)
class ReconciliationResult:
    """A bounded provider reconciliation result."""

    work_items: tuple[ReconciliationItem, ...]
    more_pending: bool = False
    ordinary_busy: bool = False

    def __post_init__(self) -> None:
        work_items = tuple(self.work_items)
        if len(work_items) > MAX_RECONCILIATION_WORK_ITEMS:
            raise SessionContractError(
                "reconciliation exceeds "
                f"{MAX_RECONCILIATION_WORK_ITEMS} work items"
            )
        if any(not isinstance(item, ReconciliationItem) for item in work_items):
            raise SessionContractError("reconciliation contains an invalid work item")
        if not isinstance(self.more_pending, bool):
            raise SessionContractError("reconciliation pending state must be boolean")
        if not isinstance(self.ordinary_busy, bool):
            raise SessionContractError(
                "ordinary workload contention state must be boolean"
            )
        object.__setattr__(self, "work_items", work_items)


@dataclass(frozen=True)
class TerminalSpec:
    """Initial terminal geometry and type supplied to a provider."""

    rows: int
    columns: int
    term: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.rows, int)
            or isinstance(self.rows, bool)
            or self.rows <= 0
            or not isinstance(self.columns, int)
            or isinstance(self.columns, bool)
            or self.columns <= 0
            or self.rows > 65535
            or self.columns > 65535
        ):
            raise SessionContractError(
                "terminal rows and columns must be between 1 and 65535"
            )
        object.__setattr__(
            self, "term", normalize_session_field(self.term, field="terminal type")
        )
        if not self.term:
            raise SessionContractError("terminal type must not be empty")


@dataclass(frozen=True)
class SessionMetadata:
    """Provider-independent trusted metadata retained for reconciliation."""

    values: Mapping[str, str]

    def __post_init__(self) -> None:
        normalized: dict[str, str] = {}
        for name, value in self.values.items():
            normalized_name = normalize_session_field(name, field="metadata name")
            if not normalized_name:
                raise SessionContractError("metadata name must not be empty")
            normalized[normalized_name] = normalize_session_field(
                value, field=f"metadata {normalized_name!r}"
            )
        object.__setattr__(self, "values", normalized)


class SessionConnection(Protocol):
    """One provider connection to an existing durable terminal."""

    @property
    def session_id(self) -> SessionId: ...

    def write(self, data: bytes) -> None: ...

    def read(self, maximum_bytes: int) -> bytes: ...

    def resize(self, terminal: TerminalSpec) -> None: ...

    def disconnect(self) -> TerminalConnectionOutcome: ...

    def wait(self) -> TerminalConnectionOutcome: ...


class SessionAttachConflict(str, Enum):
    """Provider-authoritative reason an atomic attachment claim failed."""

    MISSING = "missing"
    EXITED = "exited"
    ATTACHED = "attached"
    UNCERTAIN = "uncertain"
    NOT_DETACHABLE = "not-detachable"


@dataclass(frozen=True)
class SessionAttachResult:
    """Exactly one successful connection or typed atomic claim conflict."""

    connection: SessionConnection | None = None
    conflict: SessionAttachConflict | None = None

    def __post_init__(self) -> None:
        if (self.connection is None) == (self.conflict is None):
            raise SessionContractError(
                "session attach result requires one connection or conflict"
            )
        if self.conflict is not None and not isinstance(
            self.conflict, SessionAttachConflict
        ):
            raise SessionContractError("invalid session attachment conflict")

    @classmethod
    def claimed(cls, connection: SessionConnection) -> SessionAttachResult:
        return cls(connection=connection)

    @classmethod
    def rejected(
        cls, conflict: SessionAttachConflict
    ) -> SessionAttachResult:
        return cls(conflict=conflict)


class SessionProvider(Protocol):
    """Narrow detachable-session capability implemented by each provider."""

    def start_terminal(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
        metadata: SessionMetadata,
    ) -> SessionConnection: ...

    def list_sessions(self, sandbox: str) -> SessionInventory: ...

    def attach_terminal(
        self,
        sandbox: str,
        session_id: SessionId,
        terminal: TerminalSpec,
    ) -> SessionAttachResult:
        """Open another terminal attachment or return a typed conflict."""
        ...

    def terminate_session(
        self, sandbox: str, session_id: SessionId
    ) -> TerminalConnectionOutcome: ...

    def reconcile_sessions(self, sandbox: str) -> ReconciliationResult: ...

    def acknowledge_reconciled(
        self, sandbox: str, session_id: SessionId
    ) -> None:
        """Retire one terminal record after host effects are durably complete."""
        ...


@dataclass(frozen=True)
class SandboxRecord:
    """Provider inventory needed by selection, without adapter-specific data."""

    name: str
    launch_directory: str | None = None
    session_runtime_active: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "name",
            normalize_session_field(self.name, field="sandbox name"),
        )
        if not self.name:
            raise SessionContractError("sandbox name must not be empty")
        if self.launch_directory is not None:
            directory = normalize_session_field(
                self.launch_directory, field="sandbox launch directory"
            )
            if not os.path.isabs(directory):
                raise SessionContractError(
                    "sandbox launch directory must be an absolute path"
                )
            object.__setattr__(
                self, "launch_directory", os.path.realpath(directory)
            )
        if not isinstance(self.session_runtime_active, bool):
            raise SessionContractError(
                "sandbox session runtime state must be boolean"
            )


class SandboxSelectorKind(str, Enum):
    NAME = "name"
    DIRECTORY = "directory"
    ALL = "all"


@dataclass(frozen=True)
class SandboxSelector:
    value: str
    kind: SandboxSelectorKind


class SandboxResolutionReason(str, Enum):
    INVALID = "invalid"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"


class SandboxResolutionError(SessionContractError):
    """A pure selection failure with candidates safe for caller rendering."""

    def __init__(
        self,
        reason: SandboxResolutionReason,
        selector: str,
        candidates: Sequence[str] = (),
    ) -> None:
        self.reason = reason
        self.selector = selector
        self.candidates = tuple(candidates)
        detail = ""
        if self.candidates:
            detail = ": " + ", ".join(
                sanitize_session_display(candidate)
                for candidate in self.candidates
            )
        super().__init__(
            f"sandbox selector {selector!r} is {reason.value}{detail}"
        )


def normalize_sandbox_selector(
    selector: str,
    *,
    current_directory: str,
    allow_all: bool = False,
    directory_exists: Callable[[str], bool] = os.path.isdir,
) -> SandboxSelector:
    """Distinguish canonical host directories from opaque name fragments."""

    value = normalize_session_field(selector, field="sandbox selector")
    if value == "/" and allow_all:
        return SandboxSelector(value, SandboxSelectorKind.ALL)
    candidate = value if os.path.isabs(value) else os.path.join(current_directory, value)
    if value and directory_exists(candidate):
        return SandboxSelector(
            os.path.realpath(candidate), SandboxSelectorKind.DIRECTORY
        )
    return SandboxSelector(value, SandboxSelectorKind.NAME)


def _name_matches(
    records: Sequence[SandboxRecord],
    selector: str,
    *,
    exact_preference: bool,
) -> tuple[SandboxRecord, ...]:
    fragments = tuple(record for record in records if selector in record.name)
    if exact_preference and selector:
        exact = tuple(record for record in fragments if record.name == selector)
        if exact:
            return exact
    return fragments


def match_sandboxes(
    records: Sequence[SandboxRecord],
    selector: str,
    *,
    current_directory: str,
    allow_all: bool = True,
    exact_preference: bool = False,
    directory_exists: Callable[[str], bool] = os.path.isdir,
) -> tuple[SandboxRecord, ...]:
    """Apply the shared matching primitive without imposing cardinality."""

    inventory = tuple(records)
    if any(not isinstance(record, SandboxRecord) for record in inventory):
        raise SessionContractError("sandbox inventory contains an invalid record")
    normalized = normalize_sandbox_selector(
        selector,
        current_directory=current_directory,
        allow_all=allow_all,
        directory_exists=directory_exists,
    )
    if normalized.kind is SandboxSelectorKind.ALL:
        return inventory
    if normalized.kind is SandboxSelectorKind.DIRECTORY:
        return tuple(
            record
            for record in inventory
            if record.launch_directory == normalized.value
        )
    return _name_matches(
        inventory, normalized.value, exact_preference=exact_preference
    )


def resolve_singular_sandbox(
    records: Sequence[SandboxRecord],
    selector: str,
    *,
    current_directory: str,
    directory_exists: Callable[[str], bool] = os.path.isdir,
) -> SandboxRecord:
    """Resolve one sandbox with CWD-first, global-second exact/fragment policy."""

    inventory = tuple(records)
    normalized = normalize_sandbox_selector(
        selector,
        current_directory=current_directory,
        directory_exists=directory_exists,
    )
    if normalized.kind is SandboxSelectorKind.ALL:
        raise SandboxResolutionError(SandboxResolutionReason.INVALID, selector)
    if normalized.kind is SandboxSelectorKind.DIRECTORY:
        matches = tuple(
            record
            for record in inventory
            if record.launch_directory == normalized.value
        )
    else:
        cwd = os.path.realpath(current_directory)
        associated = tuple(
            record for record in inventory if record.launch_directory == cwd
        )
        local = _name_matches(
            associated, normalized.value, exact_preference=True
        )
        if len(local) == 1:
            return local[0]
        matches = _name_matches(
            inventory, normalized.value, exact_preference=True
        )
    if len(matches) == 1:
        return matches[0]
    reason = (
        SandboxResolutionReason.MISSING
        if not matches
        else SandboxResolutionReason.AMBIGUOUS
    )
    raise SandboxResolutionError(
        reason, selector, tuple(record.name for record in matches)
    )


def resolve_ports_sandbox(
    records: Sequence[SandboxRecord],
    selector: str | None,
    *,
    current_directory: str,
    directory_exists: Callable[[str], bool] = os.path.isdir,
) -> SandboxRecord:
    """Resolve the ports command's strict local-first singular selector."""

    inventory = tuple(records)
    if any(not isinstance(record, SandboxRecord) for record in inventory):
        raise SessionContractError("sandbox inventory contains an invalid record")
    cwd = os.path.realpath(current_directory)
    if selector is None:
        matches = tuple(
            record for record in inventory if record.launch_directory == cwd
        )
        selector_text = cwd
    else:
        normalized = normalize_sandbox_selector(
            selector,
            current_directory=current_directory,
            directory_exists=directory_exists,
        )
        selector_text = selector
        if selector == "/":
            raise SandboxResolutionError(
                SandboxResolutionReason.INVALID, selector
            )
        if normalized.kind is SandboxSelectorKind.DIRECTORY:
            matches = tuple(
                record
                for record in inventory
                if record.launch_directory == normalized.value
            )
        else:
            associated = tuple(
                record for record in inventory if record.launch_directory == cwd
            )
            local = _name_matches(
                associated, normalized.value, exact_preference=True
            )
            matches = (
                local
                if local
                else _name_matches(
                    inventory, normalized.value, exact_preference=True
                )
            )
    if len(matches) == 1:
        return matches[0]
    reason = (
        SandboxResolutionReason.MISSING
        if not matches
        else SandboxResolutionReason.AMBIGUOUS
    )
    raise SandboxResolutionError(
        reason, selector_text, tuple(record.name for record in matches)
    )


class SessionResolutionReason(str, Enum):
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    EXITED = "exited"
    ATTACHED = "attached"
    UNCERTAIN = "uncertain"
    NOT_DETACHABLE = "not-detachable"


class SessionResolutionError(SessionContractError):
    """A session selection or attachability failure."""

    def __init__(
        self,
        reason: SessionResolutionReason,
        selector: str | None,
        candidates: Sequence[SessionId] = (),
    ) -> None:
        self.reason = reason
        self.selector = selector
        self.candidates = tuple(candidates)
        detail = ""
        if self.candidates:
            detail = ": " + ", ".join(
                sanitize_session_display(candidate.value)
                for candidate in self.candidates
            )
        if selector is None and reason is SessionResolutionReason.MISSING:
            message = "no live detachable session matches"
        else:
            message = f"session selector {selector!r} is {reason.value}{detail}"
        super().__init__(message)


def resolve_session(
    records: Sequence[SessionRecord],
    *,
    sandbox: str,
    selector: str | None,
) -> SessionRecord:
    """Resolve one sandbox-local exact session number."""

    inventory = tuple(record for record in records if record.sandbox == sandbox)
    fragment = "" if selector is None else normalize_session_field(
        selector, field="session selector"
    )
    if selector is not None and not fragment:
        raise SessionResolutionError(SessionResolutionReason.MISSING, selector)
    candidates = (
        tuple(record for record in inventory if record.session_id.value == fragment)
        if fragment
        else inventory
    )
    if len(candidates) != 1:
        reason = (
            SessionResolutionReason.MISSING
            if not candidates
            else SessionResolutionReason.AMBIGUOUS
        )
        raise SessionResolutionError(
            reason,
            selector,
            tuple(record.session_id for record in candidates),
        )

    return candidates[0]


def resolve_attachable_session(
    records: Sequence[SessionRecord],
    *,
    sandbox: str,
    selector: str | None,
) -> SessionRecord:
    """Select exactly one record, then validate its attach state."""

    selected = resolve_attach_candidate(
        records,
        sandbox=sandbox,
        selector=selector,
    )
    if not selected.detachable:
        reason = SessionResolutionReason.NOT_DETACHABLE
    elif selected.liveness is SessionLiveness.EXITED:
        reason = SessionResolutionReason.EXITED
    elif selected.liveness is SessionLiveness.UNCERTAIN:
        reason = SessionResolutionReason.UNCERTAIN
    else:
        return selected
    raise SessionResolutionError(reason, selector, (selected.session_id,))


def resolve_attach_candidate(
    records: Sequence[SessionRecord],
    *,
    sandbox: str,
    selector: str | None,
) -> SessionRecord:
    """Select one attachment candidate without trusting snapshot ownership."""

    selection_records = records
    if selector is None:
        attachable = tuple(
            record
            for record in records
            if record.sandbox == sandbox
            and record.detachable
            and record.liveness is SessionLiveness.LIVE
        )
        if attachable:
            selection_records = attachable
    selected = resolve_session(
        selection_records,
        sandbox=sandbox,
        selector=selector,
    )
    return selected


class SessionApplication:
    """Provider-neutral orchestration seam used by CLI and deterministic fakes."""

    def __init__(
        self,
        sandbox_inventory: Callable[[], Sequence[SandboxRecord]],
        provider: SessionProvider,
        *,
        reconcile_sandbox: Callable[[str], ReconciliationResult] | None = None,
        register_session: Callable[
            [str, SessionId, SessionMetadata], None
        ]
        | None = None,
        begin_session_start: Callable[[str, SessionMetadata], object] | None = None,
        discard_session_start: Callable[[str, object], None] | None = None,
        session_scope: Callable[
            [str], AbstractContextManager[object | None]
        ]
        | None = None,
        scoped_reconcile_sandbox: Callable[
            [str, object | None], ReconciliationResult
        ]
        | None = None,
    ) -> None:
        self._sandbox_inventory = sandbox_inventory
        self._provider = provider
        self._reconcile_sandbox = (
            provider.reconcile_sessions
            if reconcile_sandbox is None
            else reconcile_sandbox
        )
        self._register_session = register_session
        if (begin_session_start is None) != (discard_session_start is None):
            raise SessionContractError(
                "session start intent callbacks must be configured together"
            )
        self._begin_session_start = begin_session_start
        self._discard_session_start = discard_session_start
        self._session_scope = (
            (lambda _sandbox: nullcontext())
            if session_scope is None
            else session_scope
        )
        self._scoped_reconcile_sandbox = (
            (lambda sandbox, _scope: self._reconcile_sandbox(sandbox))
            if scoped_reconcile_sandbox is None
            else scoped_reconcile_sandbox
        )

    @property
    def provider(self) -> SessionProvider:
        return self._provider

    def _reconcile_candidates(
        self, sandboxes: Sequence[SandboxRecord]
    ) -> None:
        seen: set[str] = set()
        for sandbox in sandboxes:
            if sandbox.name in seen:
                continue
            seen.add(sandbox.name)
            result = self._reconcile_sandbox(sandbox.name)
            if not isinstance(result, ReconciliationResult):
                raise SessionContractError(
                    "session reconciliation returned an invalid result"
                )

    def sessions(
        self, selector: str, *, current_directory: str
    ) -> tuple[SessionRecord, ...]:
        candidates = tuple(self._sandbox_inventory())
        sandboxes = match_sandboxes(
            candidates,
            selector,
            current_directory=current_directory,
        )
        records: list[SessionRecord] = []
        for sandbox in sandboxes:
            with self._session_scope(sandbox.name) as scope:
                result = self._scoped_reconcile_sandbox(sandbox.name, scope)
                if not isinstance(result, ReconciliationResult):
                    raise SessionContractError(
                        "session reconciliation returned an invalid result"
                    )
                inventory = self._provider.list_sessions(sandbox.name)
            if any(record.sandbox != sandbox.name for record in inventory.records):
                raise SessionContractError(
                    "provider returned a session for the wrong sandbox"
                )
            records.extend(inventory.records)
        return tuple(records)

    def start(
        self,
        sandbox_selector: str,
        command: Sequence[str],
        terminal: TerminalSpec,
        metadata: SessionMetadata,
        *,
        current_directory: str,
    ) -> SessionConnection:
        if not command or any(not isinstance(argument, str) for argument in command):
            raise SessionContractError("terminal start requires a command")
        candidates = tuple(self._sandbox_inventory())
        sandbox = resolve_singular_sandbox(
            candidates,
            sandbox_selector,
            current_directory=current_directory,
        )
        self._reconcile_candidates((sandbox,))
        return self.start_resolved(
            sandbox.name,
            command,
            terminal,
            metadata,
        )

    def start_resolved(
        self,
        sandbox: str,
        command: Sequence[str],
        terminal: TerminalSpec,
        metadata: SessionMetadata,
    ) -> SessionConnection:
        """Start in one host-resolved sandbox without repeating global inventory."""

        sandbox = normalize_session_field(sandbox, field="sandbox name")
        if not sandbox:
            raise SessionContractError("sandbox name must not be empty")
        if not command or any(not isinstance(argument, str) for argument in command):
            raise SessionContractError("terminal start requires a command")
        intent = None
        if self._begin_session_start is not None:
            intent = self._begin_session_start(sandbox, metadata)
            discard_session_start = self._discard_session_start
            assert discard_session_start is not None
            start_with_intent = getattr(
                self._provider, "start_terminal_with_intent", None
            )
            if start_with_intent is None:
                discard_session_start(sandbox, intent)
                raise SessionContractError(
                    "session provider cannot preserve durable start intent"
                )
            connection = start_with_intent(
                sandbox,
                tuple(command),
                terminal,
                metadata,
                discard_intent=lambda: discard_session_start(sandbox, intent),
            )
        else:
            connection = self._provider.start_terminal(
                sandbox, tuple(command), terminal, metadata
            )
        if self._register_session is not None:
            self._register_session(sandbox, connection.session_id, metadata)
        if self._begin_session_start is not None:
            assert self._discard_session_start is not None
            self._discard_session_start(sandbox, intent)
        return connection

    def attach(
        self,
        sandbox_selector: str,
        session_selector: str | None,
        terminal: TerminalSpec,
        *,
        current_directory: str,
    ) -> SessionConnection:
        candidates = tuple(self._sandbox_inventory())
        try:
            sandbox = resolve_singular_sandbox(
                candidates,
                sandbox_selector,
                current_directory=current_directory,
            )
        except SandboxResolutionError as error:
            if (
                sandbox_selector
                or error.reason is not SandboxResolutionReason.AMBIGUOUS
            ):
                raise
            sandbox = self._resolve_bare_attach_sandbox(
                candidates,
                session_selector,
                current_directory=current_directory,
                original_error=error,
            )
        with self._session_scope(sandbox.name) as scope:
            reconciliation = self._scoped_reconcile_sandbox(
                sandbox.name, scope
            )
            if not isinstance(reconciliation, ReconciliationResult):
                raise SessionContractError(
                    "session reconciliation returned an invalid result"
                )
            inventory = self._provider.list_sessions(sandbox.name)
            selected = resolve_attach_candidate(
                inventory.records,
                sandbox=sandbox.name,
                selector=session_selector,
            )
            result = self._provider.attach_terminal(
                sandbox.name, selected.session_id, terminal
            )
        if not isinstance(result, SessionAttachResult):
            raise SessionContractError(
                "provider returned an invalid session attach result"
            )
        if result.connection is not None:
            return result.connection
        assert result.conflict is not None
        raise SessionResolutionError(
            SessionResolutionReason(result.conflict.value),
            (
                session_selector
                if session_selector is not None
                else selected.session_id.value
            ),
            (selected.session_id,),
        )

    def _resolve_bare_attach_sandbox(
        self,
        candidates: Sequence[SandboxRecord],
        session_selector: str | None,
        *,
        current_directory: str,
        original_error: SandboxResolutionError,
    ) -> SandboxRecord:
        """Resolve an ambiguous bare attach through session-bearing sandboxes."""

        inventory = tuple(
            sandbox for sandbox in candidates if sandbox.session_runtime_active
        )
        cwd = os.path.realpath(current_directory)
        associated = tuple(
            sandbox for sandbox in inventory if sandbox.launch_directory == cwd
        )
        scopes = (
            (associated, inventory)
            if associated and associated != inventory
            else (inventory,)
        )
        for scope in scopes:
            matches: list[SandboxRecord] = []
            for sandbox in scope:
                with self._session_scope(sandbox.name) as session_scope:
                    reconciliation = self._scoped_reconcile_sandbox(
                        sandbox.name, session_scope
                    )
                    if not isinstance(reconciliation, ReconciliationResult):
                        raise SessionContractError(
                            "session reconciliation returned an invalid result"
                        )
                    records = self._provider.list_sessions(sandbox.name).records
                if any(record.sandbox != sandbox.name for record in records):
                    raise SessionContractError(
                        "provider returned a session for the wrong sandbox"
                    )
                if session_selector is None:
                    matched = any(
                        record.detachable
                        and record.liveness is SessionLiveness.LIVE
                        for record in records
                    )
                else:
                    matched = any(
                        record.session_id.value == session_selector
                        for record in records
                    )
                if matched:
                    matches.append(sandbox)
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                raise SandboxResolutionError(
                    SandboxResolutionReason.AMBIGUOUS,
                    "",
                    tuple(sandbox.name for sandbox in matches),
                )
        raise SessionResolutionError(
            SessionResolutionReason.MISSING,
            session_selector,
        ) from original_error

    def reconcile(
        self, sandbox_selector: str, *, current_directory: str
    ) -> ReconciliationResult:
        candidates = tuple(self._sandbox_inventory())
        sandbox = resolve_singular_sandbox(
            candidates,
            sandbox_selector,
            current_directory=current_directory,
        )
        return self._reconcile_sandbox(sandbox.name)

    def terminate(
        self,
        sandbox_selector: str,
        session_selector: str,
        *,
        current_directory: str,
    ) -> TerminalConnectionOutcome:
        candidates = tuple(self._sandbox_inventory())
        sandbox = resolve_singular_sandbox(
            candidates,
            sandbox_selector,
            current_directory=current_directory,
        )
        self._reconcile_candidates((sandbox,))
        inventory = self._provider.list_sessions(sandbox.name)
        selected = resolve_session(
            inventory.records,
            sandbox=sandbox.name,
            selector=session_selector,
        )
        if selected.liveness is SessionLiveness.EXITED:
            raise SessionResolutionError(
                SessionResolutionReason.EXITED,
                session_selector,
                (selected.session_id,),
            )
        if selected.liveness is SessionLiveness.UNCERTAIN:
            raise SessionResolutionError(
                SessionResolutionReason.UNCERTAIN,
                session_selector,
                (selected.session_id,),
            )
        return self._provider.terminate_session(
            sandbox.name, selected.session_id
        )
