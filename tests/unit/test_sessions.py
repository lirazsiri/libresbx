"""Provider-neutral detachable-session state and selection contracts."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from libresbx.cli import _emit_session_records
from libresbx.models import CommandOutcome
from libresbx.sessions import (
    MAX_RECONCILIATION_WORK_ITEMS,
    MAX_SESSION_FIELD_BYTES,
    MAX_SESSION_RECORDS,
    MAX_SESSION_RESPONSE_BYTES,
    ReconciliationItem,
    ReconciliationResult,
    ReconciliationState,
    SandboxRecord,
    SandboxResolutionError,
    SandboxResolutionReason,
    SessionApplication,
    SessionAttachConflict,
    SessionAttachResult,
    SessionAttachment,
    SessionContractError,
    SessionExit,
    SessionId,
    SessionInventory,
    SessionLiveness,
    SessionMetadata,
    SessionRecord,
    SessionResolutionError,
    SessionResolutionReason,
    SessionUncertainty,
    SessionUncertaintyReason,
    TerminalConnectionOutcome,
    TerminalConnectionState,
    TerminalSpec,
    match_sandboxes,
    resolve_attachable_session,
    resolve_singular_sandbox,
)


NOW = datetime(2026, 7, 29, 3, 0, tzinfo=timezone.utc)
TERMINAL = TerminalSpec(24, 80, "xterm-256color")


def _live(
    sandbox: str,
    session: str,
    *,
    attachment: SessionAttachment = SessionAttachment.DETACHED,
    detachable: bool = True,
) -> SessionRecord:
    return SessionRecord(
        sandbox=sandbox,
        session_id=SessionId(session),
        command="codex",
        created_at=NOW,
        liveness=SessionLiveness.LIVE,
        attachment=attachment,
        detachable=detachable,
    )


def _exited(sandbox: str = "box", session: str = "ended") -> SessionRecord:
    return SessionRecord(
        sandbox=sandbox,
        session_id=SessionId(session),
        command="true",
        created_at=NOW,
        liveness=SessionLiveness.EXITED,
        attachment=SessionAttachment.DETACHED,
        exit=SessionExit(CommandOutcome(exit_code=17), observed_at=NOW),
    )


def _uncertain(sandbox: str = "box", session: str = "unknown") -> SessionRecord:
    return SessionRecord(
        sandbox=sandbox,
        session_id=SessionId(session),
        command="bash",
        created_at=NOW,
        liveness=SessionLiveness.UNCERTAIN,
        attachment=SessionAttachment.UNCERTAIN,
        uncertainty=SessionUncertainty(
            SessionUncertaintyReason.PROVIDER_UNAVAILABLE,
            "provider did not confirm terminal state",
        ),
    )


def test_exact_contract_bounds_are_public_and_stable():
    assert MAX_SESSION_RECORDS == 256
    assert MAX_SESSION_RESPONSE_BYTES == 1024 * 1024
    assert MAX_SESSION_FIELD_BYTES == 4 * 1024
    assert MAX_RECONCILIATION_WORK_ITEMS == 256


@pytest.mark.parametrize("value", ["a", "A0", "a.b-c_d", "z" * 4096])
def test_session_ids_are_normalized_safe_opaque_values(value):
    assert str(SessionId(value)) == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "-leading",
        "has:separator",
        "has/slash",
        "has space",
        "line\nbreak",
        "é",
        "x" * 4097,
    ],
)
def test_invalid_session_ids_fail_at_the_provider_boundary(value):
    with pytest.raises(SessionContractError):
        SessionId(value)


def test_display_field_accepts_exactly_four_kib_and_rejects_one_byte_more():
    exact = _live("box", "id")
    record = SessionRecord(
        **{
            **exact.__dict__,
            "command": "x" * MAX_SESSION_FIELD_BYTES,
        }
    )
    assert len(record.command.encode()) == MAX_SESSION_FIELD_BYTES

    with pytest.raises(SessionContractError, match="4096"):
        SessionRecord(
            **{
                **exact.__dict__,
                "command": "x" * (MAX_SESSION_FIELD_BYTES + 1),
            }
        )


def test_inventory_accepts_all_exact_limits():
    records = tuple(_live("box", f"s{index}") for index in range(256))

    inventory = SessionInventory(records, MAX_SESSION_RESPONSE_BYTES)

    assert len(inventory.records) == MAX_SESSION_RECORDS
    assert inventory.response_bytes == MAX_SESSION_RESPONSE_BYTES


@pytest.mark.parametrize(
    ("records", "response_bytes", "message"),
    [
        (
            tuple(_live("box", f"s{index}") for index in range(257)),
            0,
            "256 records",
        ),
        ((), MAX_SESSION_RESPONSE_BYTES + 1, "1048576 bytes"),
        ((), -1, "1048576 bytes"),
        ((), True, "1048576 bytes"),
    ],
)
def test_inventory_rejects_every_out_of_bound_shape(
    records, response_bytes, message
):
    with pytest.raises(SessionContractError, match=message):
        SessionInventory(records, response_bytes)


@pytest.mark.parametrize(
    "changes",
    [
        {
            "liveness": SessionLiveness.LIVE,
            "attachment": SessionAttachment.UNCERTAIN,
        },
        {
            "liveness": SessionLiveness.LIVE,
            "attachment": SessionAttachment.DETACHED,
            "exit": SessionExit(CommandOutcome(exit_code=0)),
        },
        {
            "liveness": SessionLiveness.EXITED,
            "attachment": SessionAttachment.ATTACHED,
            "exit": SessionExit(CommandOutcome(exit_code=0)),
        },
        {
            "liveness": SessionLiveness.EXITED,
            "attachment": SessionAttachment.DETACHED,
        },
        {
            "liveness": SessionLiveness.UNCERTAIN,
            "attachment": SessionAttachment.DETACHED,
            "uncertainty": SessionUncertainty(
                SessionUncertaintyReason.CONNECTION_LOST
            ),
        },
        {
            "liveness": SessionLiveness.UNCERTAIN,
            "attachment": SessionAttachment.UNCERTAIN,
        },
    ],
)
def test_invalid_record_state_combinations_are_unrepresentable(changes):
    base = {
        "sandbox": "box",
        "session_id": SessionId("session"),
        "command": "bash",
        "created_at": NOW,
        "liveness": SessionLiveness.LIVE,
        "attachment": SessionAttachment.DETACHED,
    }
    with pytest.raises(SessionContractError):
        SessionRecord(**{**base, **changes})


@pytest.mark.parametrize(
    ("outcome", "state"),
    [
        (TerminalConnectionOutcome.detached(), TerminalConnectionState.DETACHED),
        (
            TerminalConnectionOutcome.exited(
                SessionExit(CommandOutcome(signal=15))
            ),
            TerminalConnectionState.EXITED,
        ),
        (
            TerminalConnectionOutcome.uncertain(
                SessionUncertainty(SessionUncertaintyReason.CONNECTION_LOST)
            ),
            TerminalConnectionState.UNCERTAIN,
        ),
    ],
)
def test_terminal_connection_outcomes_preserve_detach_exit_and_uncertainty(
    outcome, state
):
    assert outcome.state is state


@pytest.mark.parametrize(
    "outcome",
    [
        lambda: TerminalConnectionOutcome(
            TerminalConnectionState.DETACHED,
            exit=SessionExit(CommandOutcome(exit_code=0)),
        ),
        lambda: TerminalConnectionOutcome(TerminalConnectionState.EXITED),
        lambda: TerminalConnectionOutcome(TerminalConnectionState.UNCERTAIN),
    ],
)
def test_invalid_terminal_connection_outcomes_are_rejected(outcome):
    with pytest.raises(SessionContractError):
        outcome()


def test_reconciliation_accepts_exact_work_bound_and_preserves_pending_state():
    exit = SessionExit(CommandOutcome(exit_code=0))
    items = tuple(
        ReconciliationItem(
            SessionId(f"s{index}"),
            ReconciliationState.PENDING,
            exit=exit,
        )
        for index in range(MAX_RECONCILIATION_WORK_ITEMS)
    )

    result = ReconciliationResult(
        items, more_pending=True, ordinary_busy=True
    )

    assert len(result.work_items) == 256
    assert result.more_pending is True
    assert result.ordinary_busy is True


def test_reconciliation_rejects_one_work_item_over_the_bound():
    items = tuple(
        ReconciliationItem(SessionId(f"s{index}"), ReconciliationState.LIVE)
        for index in range(MAX_RECONCILIATION_WORK_ITEMS + 1)
    )
    with pytest.raises(SessionContractError, match="256 work items"):
        ReconciliationResult(items)


@pytest.mark.parametrize(
    "item",
    [
        lambda: ReconciliationItem(
            SessionId("live"),
            ReconciliationState.LIVE,
            exit=SessionExit(CommandOutcome(exit_code=0)),
        ),
        lambda: ReconciliationItem(
            SessionId("ended"), ReconciliationState.RECONCILED
        ),
        lambda: ReconciliationItem(
            SessionId("unknown"), ReconciliationState.UNCERTAIN
        ),
    ],
)
def test_invalid_reconciliation_states_are_rejected(item):
    with pytest.raises(SessionContractError):
        item()


@pytest.mark.parametrize(
    "item",
    [
        lambda: SessionRecord(
            "box",
            SessionId("ended"),
            "true",
            NOW,
            SessionLiveness.EXITED,
            SessionAttachment.DETACHED,
            exit=object(),
        ),
        lambda: SessionRecord(
            "box",
            SessionId("unknown"),
            "true",
            NOW,
            SessionLiveness.UNCERTAIN,
            SessionAttachment.UNCERTAIN,
            uncertainty=object(),
        ),
        lambda: TerminalConnectionOutcome(
            TerminalConnectionState.EXITED,
            exit=object(),
        ),
        lambda: TerminalConnectionOutcome(
            TerminalConnectionState.UNCERTAIN,
            uncertainty=object(),
        ),
        lambda: ReconciliationItem(
            SessionId("ended"),
            ReconciliationState.RECONCILED,
            exit=object(),
        ),
        lambda: ReconciliationItem(
            SessionId("unknown"),
            ReconciliationState.UNCERTAIN,
            uncertainty=object(),
        ),
    ],
)
def test_nested_state_evidence_requires_explicit_contract_types(item):
    with pytest.raises(SessionContractError):
        item()


@pytest.mark.parametrize(
    "result",
    [
        lambda: SessionAttachResult(),
        lambda: SessionAttachResult(
            connection=_FakeConnection(SessionId("claimed")),
            conflict=SessionAttachConflict.ATTACHED,
        ),
        lambda: SessionAttachResult(conflict="attached"),
    ],
)
def test_atomic_attach_results_require_exactly_one_typed_outcome(result):
    with pytest.raises(SessionContractError):
        result()


def test_singular_resolution_prefers_one_cwd_fragment_over_a_global_exact(
    tmp_path,
):
    other = tmp_path / "other"
    other.mkdir()
    records = (
        SandboxRecord("project-local", str(tmp_path)),
        SandboxRecord("project", str(other)),
    )

    selected = resolve_singular_sandbox(
        records, "project", current_directory=str(tmp_path)
    )

    assert selected.name == "project-local"


def test_singular_resolution_prefers_exact_name_within_cwd(tmp_path):
    records = (
        SandboxRecord("box", str(tmp_path)),
        SandboxRecord("box-extra", str(tmp_path)),
    )

    selected = resolve_singular_sandbox(
        records, "box", current_directory=str(tmp_path)
    )

    assert selected.name == "box"


def test_empty_selector_is_cwd_first_then_global(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    local = SandboxRecord("local", str(tmp_path))
    global_only = SandboxRecord("global", str(other))

    assert resolve_singular_sandbox(
        (local, global_only), "", current_directory=str(tmp_path)
    ) == local
    assert resolve_singular_sandbox(
        (global_only,), "", current_directory=str(tmp_path)
    ) == global_only


def test_ambiguous_cwd_falls_back_to_global_and_remains_side_effect_free(
    tmp_path,
):
    records = (
        SandboxRecord("one", str(tmp_path)),
        SandboxRecord("two", str(tmp_path)),
    )
    with pytest.raises(SandboxResolutionError) as caught:
        resolve_singular_sandbox(records, "", current_directory=str(tmp_path))
    assert caught.value.reason is SandboxResolutionReason.AMBIGUOUS
    assert caught.value.candidates == ("one", "two")


def test_sandbox_ambiguity_message_sanitizes_and_names_candidates(tmp_path):
    records = (
        SandboxRecord("one\n\x1b", str(tmp_path)),
        SandboxRecord("two", str(tmp_path)),
    )

    with pytest.raises(SandboxResolutionError) as caught:
        resolve_singular_sandbox(records, "", current_directory=str(tmp_path))

    assert str(caught.value).endswith("ambiguous: one??, two")
    assert "\n" not in str(caught.value)
    assert "\x1b" not in str(caught.value)


def test_existing_directory_selector_never_falls_back_to_name_fragment(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    records = (
        SandboxRecord("directory-one", str(project)),
        SandboxRecord("directory-two", str(project)),
        SandboxRecord(str(project), str(tmp_path)),
    )

    with pytest.raises(SandboxResolutionError) as caught:
        resolve_singular_sandbox(
            records, str(project), current_directory=str(tmp_path)
        )

    assert caught.value.reason is SandboxResolutionReason.AMBIGUOUS
    assert caught.value.candidates == ("directory-one", "directory-two")


def test_multi_target_matching_retains_fragment_and_directory_cardinality(
    tmp_path,
):
    project = tmp_path / "project"
    project.mkdir()
    records = (
        SandboxRecord("box", str(project)),
        SandboxRecord("box-extra", str(project)),
        SandboxRecord("other", str(tmp_path)),
    )

    assert [
        record.name
        for record in match_sandboxes(
            records, "box", current_directory=str(tmp_path)
        )
    ] == ["box", "box-extra"]
    assert [
        record.name
        for record in match_sandboxes(
            records, str(project), current_directory=str(tmp_path)
        )
    ] == ["box", "box-extra"]
    assert match_sandboxes(
        records, "/", current_directory=str(tmp_path)
    ) == records


@pytest.mark.parametrize(
    ("record", "reason"),
    [
        (_exited(), SessionResolutionReason.EXITED),
        (
            _live("box", "attached", attachment=SessionAttachment.ATTACHED),
            SessionResolutionReason.ATTACHED,
        ),
        (_uncertain(), SessionResolutionReason.UNCERTAIN),
        (
            _live("box", "ordinary", detachable=False),
            SessionResolutionReason.NOT_DETACHABLE,
        ),
    ],
)
def test_attach_rejects_each_non_attachable_state(record, reason):
    with pytest.raises(SessionResolutionError) as caught:
        resolve_attachable_session(
            (record,), sandbox="box", selector=record.session_id.value
        )
    assert caught.value.reason is reason


def test_session_selection_uses_exact_preference_and_reports_ambiguity():
    records = (_live("box", "abc"), _live("box", "abc-extra"))

    assert resolve_attachable_session(
        records, sandbox="box", selector="abc"
    ).session_id == SessionId("abc")
    with pytest.raises(SessionResolutionError) as caught:
        resolve_attachable_session(records, sandbox="box", selector=None)
    assert caught.value.reason is SessionResolutionReason.AMBIGUOUS
    assert caught.value.candidates == (SessionId("abc"), SessionId("abc-extra"))
    assert str(caught.value).endswith("ambiguous: abc, abc-extra")


def test_bare_attach_selects_only_live_detachable_candidates():
    records = (_exited(session="ended"), _live("box", "ready"))

    assert resolve_attachable_session(
        records, sandbox="box", selector=None
    ).session_id == SessionId("ready")


def test_bare_attach_ambiguity_reports_only_live_detachable_candidates():
    records = (
        _exited(session="ended"),
        _live("box", "one"),
        _live("box", "two"),
    )

    with pytest.raises(SessionResolutionError) as caught:
        resolve_attachable_session(records, sandbox="box", selector=None)

    assert caught.value.reason is SessionResolutionReason.AMBIGUOUS
    assert caught.value.candidates == (SessionId("one"), SessionId("two"))
    assert str(caught.value).endswith("ambiguous: one, two")


def test_bare_attach_reports_one_live_attached_candidate():
    record = _live(
        "box", "owned", attachment=SessionAttachment.ATTACHED
    )

    with pytest.raises(SessionResolutionError) as caught:
        resolve_attachable_session((record,), sandbox="box", selector=None)

    assert caught.value.reason is SessionResolutionReason.ATTACHED
    assert caught.value.candidates == (SessionId("owned"),)


def test_bare_attach_does_not_prefer_detached_over_live_attached_candidate():
    records = (
        _live("box", "owned", attachment=SessionAttachment.ATTACHED),
        _live("box", "ready"),
    )

    with pytest.raises(SessionResolutionError) as caught:
        resolve_attachable_session(records, sandbox="box", selector=None)

    assert caught.value.reason is SessionResolutionReason.AMBIGUOUS
    assert caught.value.candidates == (SessionId("owned"), SessionId("ready"))


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("quiet", "box???:safe\n"),
        (
            "table",
            "SANDBOX  SESSION  STATUS  ATTACHED  COMMAND  CREATED\n"
            "box???   safe     live    no        echo???  "
            "2026-07-29T03:00:00+00:00\n",
        ),
    ],
)
def test_session_text_output_sanitizes_untrusted_display_fields(
    capsys, output, expected
):
    record = SessionRecord(
        sandbox="box\n\x1b界",
        session_id=SessionId("safe"),
        command="echo\n\x1b界",
        created_at=NOW,
        liveness=SessionLiveness.LIVE,
        attachment=SessionAttachment.DETACHED,
    )

    _emit_session_records((record,), output=output)

    assert capsys.readouterr().out == expected


def test_session_table_output_aligns_unequal_width_columns(capsys):
    records = (
        SessionRecord(
            sandbox="b",
            session_id=SessionId("shell"),
            command="echo",
            created_at=NOW,
            liveness=SessionLiveness.LIVE,
            attachment=SessionAttachment.DETACHED,
        ),
        SessionRecord(
            sandbox="long-box",
            session_id=SessionId("bash-2"),
            command="python -m worker",
            created_at=NOW,
            liveness=SessionLiveness.UNCERTAIN,
            attachment=SessionAttachment.UNCERTAIN,
            uncertainty=SessionUncertainty(
                SessionUncertaintyReason.MALFORMED_STATE
            ),
        ),
    )

    _emit_session_records(records, output="table")

    lines = capsys.readouterr().out.splitlines()
    starts = tuple(lines[0].index(header) for header in (
        "SANDBOX",
        "SESSION",
        "STATUS",
        "ATTACHED",
        "COMMAND",
        "CREATED",
    ))
    assert tuple(lines[1][start:].split(maxsplit=1)[0] for start in starts) == (
        "b",
        "shell",
        "live",
        "no",
        "echo",
        NOW.isoformat(),
    )
    assert tuple(lines[2][start:].split(maxsplit=1)[0] for start in starts) == (
        "long-box",
        "bash-2",
        "uncertain",
        "unknown",
        "python",
        NOW.isoformat(),
    )


@pytest.mark.parametrize(
    ("output", "expected"),
    (("table", ""), ("quiet", ""), ("json", "[]\n")),
)
def test_empty_session_output_preserves_each_format(capsys, output, expected):
    _emit_session_records((), output=output)

    assert capsys.readouterr().out == expected


class _FakeConnection:
    def __init__(self, session_id: SessionId) -> None:
        self._session_id = session_id

    @property
    def session_id(self):
        return self._session_id

    def write(self, data):
        pass

    def read(self, maximum_bytes):
        return b""

    def resize(self, terminal):
        pass

    def disconnect(self):
        return TerminalConnectionOutcome.detached()

    def wait(self):
        return TerminalConnectionOutcome.detached()


class _FakeProvider:
    def __init__(self, records):
        self.records = records
        self.events = []

    def start_terminal(self, sandbox, command, terminal, metadata):
        self.events.append(("start", sandbox, tuple(command)))
        return _FakeConnection(SessionId("created"))

    def list_sessions(self, sandbox):
        self.events.append(("list", sandbox))
        records = tuple(
            record for record in self.records if record.sandbox == sandbox
        )
        return SessionInventory(records, response_bytes=128)

    def attach_terminal(self, sandbox, session_id, terminal):
        self.events.append(("attach", sandbox, session_id.value))
        return SessionAttachResult.claimed(_FakeConnection(session_id))

    def terminate_session(self, sandbox, session_id):
        self.events.append(("terminate", sandbox, session_id.value))
        return TerminalConnectionOutcome.exited(
            SessionExit(CommandOutcome(signal=15))
        )

    def reconcile_sessions(self, sandbox):
        self.events.append(("reconcile", sandbox))
        return ReconciliationResult(())


def test_fake_provider_runs_two_independent_session_attach_flows(tmp_path):
    records = (_live("box", "first"), _live("box", "second"))
    provider = _FakeProvider(records)
    application = SessionApplication(
        lambda: (SandboxRecord("box", str(tmp_path)),), provider
    )

    first = application.attach(
        "", "first", TERMINAL, current_directory=str(tmp_path)
    )
    second = application.attach(
        "", "second", TERMINAL, current_directory=str(tmp_path)
    )

    assert first.session_id == SessionId("first")
    assert second.session_id == SessionId("second")
    assert provider.events == [
        ("reconcile", "box"),
        ("list", "box"),
        ("attach", "box", "first"),
        ("reconcile", "box"),
        ("list", "box"),
        ("attach", "box", "second"),
    ]


def test_fake_provider_one_session_zero_argument_attach_succeeds(tmp_path):
    provider = _FakeProvider((_live("box", "only"),))
    application = SessionApplication(
        lambda: (SandboxRecord("box", str(tmp_path)),), provider
    )

    connection = application.attach(
        "", None, TERMINAL, current_directory=str(tmp_path)
    )

    assert connection.session_id == SessionId("only")
    assert provider.events[-1] == ("attach", "box", "only")


def test_competing_attach_is_rejected_by_atomic_provider_claim(tmp_path):
    class CompetingProvider(_FakeProvider):
        claimed = False

        def attach_terminal(self, sandbox, session_id, terminal):
            self.events.append(("attach", sandbox, session_id.value))
            if self.claimed:
                return SessionAttachResult.rejected(
                    SessionAttachConflict.ATTACHED
                )
            self.claimed = True
            return SessionAttachResult.claimed(_FakeConnection(session_id))

    provider = CompetingProvider((_live("box", "only"),))
    application = SessionApplication(
        lambda: (SandboxRecord("box", str(tmp_path)),), provider
    )

    first = application.attach(
        "", None, TERMINAL, current_directory=str(tmp_path)
    )
    with pytest.raises(SessionResolutionError) as caught:
        application.attach(
            "", None, TERMINAL, current_directory=str(tmp_path)
        )

    assert first.session_id == SessionId("only")
    assert caught.value.reason is SessionResolutionReason.ATTACHED
    assert caught.value.selector == "only"
    assert str(caught.value) == "session selector 'only' is attached: only"
    assert provider.events == [
        ("reconcile", "box"),
        ("list", "box"),
        ("attach", "box", "only"),
        ("reconcile", "box"),
        ("list", "box"),
        ("attach", "box", "only"),
    ]


def test_sandbox_and_session_ambiguity_never_call_attach(tmp_path):
    provider = _FakeProvider(
        (_live("one", "first"), _live("one", "second"))
    )
    ambiguous_sandboxes = SessionApplication(
        lambda: (
            SandboxRecord("one", str(tmp_path)),
            SandboxRecord("two", str(tmp_path)),
        ),
        provider,
    )

    with pytest.raises(SandboxResolutionError):
        ambiguous_sandboxes.attach(
            "", None, TERMINAL, current_directory=str(tmp_path)
        )
    assert provider.events == []

    one_sandbox = SessionApplication(
        lambda: (SandboxRecord("one", str(tmp_path)),), provider
    )
    with pytest.raises(SessionResolutionError):
        one_sandbox.attach(
            "", None, TERMINAL, current_directory=str(tmp_path)
        )
    assert provider.events == [("reconcile", "one"), ("list", "one")]


def test_metadata_and_terminal_values_reject_invalid_boundary_inputs():
    assert SessionMetadata({"workspace": "/source"}).values == {
        "workspace": "/source"
    }
    with pytest.raises(SessionContractError):
        TerminalSpec(0, 80, "xterm")
    with pytest.raises(SessionContractError, match="between 1 and 65535"):
        TerminalSpec(65536, 80, "xterm")
    with pytest.raises(SessionContractError, match="between 1 and 65535"):
        TerminalSpec(24, 65536, "xterm")
    assert TerminalSpec(65535, 65535, "xterm").rows == 65535
    with pytest.raises(SessionContractError):
        SessionMetadata({"": "value"})
