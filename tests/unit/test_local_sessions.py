"""Local dtach adapter, hostile guest state, and raw terminal boundaries."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import termios
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier, Event, Lock

import pytest

import libresbx.local_sessions as local_sessions
from libresbx.errors import InfrastructureFailure
from libresbx.git_return import SessionHostContext
from libresbx.local_sessions import (
    DETACH_SEQUENCE,
    DetachInput,
    LocalDtachSessionProvider,
    LocalSessionError,
    MicrosandboxSessionTransport,
    RawPtyProcess,
    local_socket_path,
)
from libresbx.microsandbox_backend import (
    _CoordinatedEffect,
    MicrosandboxLifecycleHooks,
    coordinate_managed_workload,
    reconcile_detachable_sessions,
)
from libresbx.sessions import (
    MAX_SESSION_FIELD_BYTES,
    MAX_SESSION_RESPONSE_BYTES,
    ReconciliationState,
    SESSION_DISPLAY_COMMAND_METADATA,
    SessionAttachConflict,
    SessionAttachment,
    SessionContractError,
    SessionId,
    SessionLiveness,
    SessionMetadata,
    SessionApplication,
    SessionUncertaintyReason,
    TerminalConnectionOutcome,
    TerminalSpec,
)


NOW = datetime(2026, 7, 29, 12, 0, tzinfo=timezone.utc)
TERMINAL = TerminalSpec(24, 80, "xterm-256color")


@dataclass
class _FakeSession:
    document: bytes
    socket: bool = False
    attachment_owners: set[str] = field(default_factory=set)
    claimed: bool = False
    claim_owner: str | None = None
    exit_status: bytes | None = None

    @property
    def attached(self) -> bool:
        return bool(self.attachment_owners)

    @attached.setter
    def attached(self, value: bool) -> None:
        if value:
            self.attachment_owners.add("legacy")
        else:
            self.attachment_owners.clear()


class _FakeEndpoint:
    def __init__(
        self,
        session: _FakeSession,
        owner: str,
        *,
        entered_dtach: bool,
        process_status: int | None = None,
    ) -> None:
        self.session = session
        self.owner = owner
        self.entered_dtach = entered_dtach
        self.process_status = process_status
        self.writes: list[bytes] = []
        self.resizes: list[TerminalSpec] = []
        self.signals: list[int] = []
        self.closed = False

    def fileno(self) -> int:
        return -1

    def poll(self):
        return self.process_status

    def wait(self, timeout=None):
        return 0

    def read(self, maximum_bytes):
        return b""

    def write(self, data):
        self.writes.append(data)

    def resize(self, terminal):
        self.resizes.append(terminal)

    def signal_client(self, received):
        self.signals.append(received)

    def detach(self):
        self.closed = True
        self.session.attachment_owners.discard(self.owner)
        if self.session.claim_owner == self.owner:
            self.session.claimed = False
            self.session.claim_owner = None

    def close_after_exit(self):
        self.closed = True


class _FakeTransport:
    """Execute the fixed transport protocol without a real ``msb`` binary."""

    def __init__(
        self,
        *,
        dtach: bool = True,
        fallback_dtach: bool = False,
        namespace_status: int = 0,
        attachment_ready: bool = True,
        immediate_exit: int | None = None,
        acknowledge_status: int = 0,
        partial_acknowledge: bool = False,
        busy_initializations: int = 0,
        copy_status: int = 0,
        copy_error: BaseException | None = None,
        payload_statuses: dict[str, int] | None = None,
        winner_on_publish: bool = False,
        lookup_output: bytes | None = None,
        failed_attach_attempts: int = 0,
    ) -> None:
        self.dtach = dtach
        self.fallback_dtach = fallback_dtach
        self.namespace_status = namespace_status
        self.attachment_ready = attachment_ready
        self.immediate_exit = immediate_exit
        self.acknowledge_status = acknowledge_status
        self.partial_acknowledge = partial_acknowledge
        self.busy_initializations = busy_initializations
        self.copy_status = copy_status
        self.copy_error = copy_error
        self.payload_statuses = dict(payload_statuses or {})
        self.winner_on_publish = winner_on_publish
        self.lookup_output = lookup_output
        self.failed_attach_attempts = failed_attach_attempts
        self.sessions: dict[tuple[str, str], _FakeSession] = {}
        self.captures: list[tuple[str, tuple[str, ...], int]] = []
        self.capture_options: list[tuple[str, float, int]] = []
        self.terminals: list[tuple[str, tuple[str, ...], _FakeEndpoint]] = []
        self.copies: list[tuple[str, str, str, float, int]] = []
        self.stages: set[str] = set()
        self.override: subprocess.CompletedProcess[bytes] | None = None

    def _completed(
        self,
        command,
        status=0,
        stdout=b"",
        stderr=b"",
    ):
        return subprocess.CompletedProcess(tuple(command), status, stdout, stderr)

    def capture(self, sandbox, command, *, timeout, output_limit):
        command = tuple(command)
        self.captures.append((sandbox, command, output_limit))
        self.capture_options.append((command[3], timeout, output_limit))
        if self.override is not None:
            return self.override
        label = command[3]
        if label == "libresbx-dtach-lookup":
            if self.namespace_status:
                return self._completed(command, self.namespace_status)
            if self.dtach:
                return self._completed(
                    command,
                    stdout=self.lookup_output or b"/usr/bin/dtach\n",
                )
            if self.fallback_dtach:
                return self._completed(
                    command,
                    stdout=self.lookup_output
                    or (
                        local_sessions.GUEST_DTACH_EXECUTABLE.encode() + b"\n"
                    ),
                )
            return self._completed(command, 69)
        if label == "libresbx-dtach-prepare":
            return self._completed(
                command, self.payload_statuses.get("prepare", 0)
            )
        if label == "libresbx-dtach-publish":
            status = self.payload_statuses.get("publish", 0)
            if status:
                return self._completed(command, status)
            if self.winner_on_publish:
                self.fallback_dtach = True
            else:
                self.stages.discard(command[5])
                self.fallback_dtach = True
            return self._completed(
                command,
                stdout=local_sessions.GUEST_DTACH_EXECUTABLE.encode() + b"\n",
            )
        if label == "libresbx-dtach-clean":
            status = self.payload_statuses.get("clean", 0)
            if not status:
                self.stages.discard(command[5])
            return self._completed(command, status)
        if label == "libresbx-session-init":
            if self.busy_initializations:
                self.busy_initializations -= 1
                return self._completed(command, 78)
            session_id, document = command[5], command[6].encode()
            key = (sandbox, session_id)
            if sum(owner == sandbox for owner, _session in self.sessions) >= 256:
                return self._completed(command, 77)
            if key in self.sessions:
                return self._completed(command, 75)
            self.sessions[key] = _FakeSession(document)
            return self._completed(command)
        if label == "libresbx-session-list":
            if self.namespace_status:
                return self._completed(command, 74)
            framed = bytearray()
            for (owner, session_id), session in sorted(self.sessions.items()):
                if owner != sandbox:
                    continue
                fields = (
                    session_id.encode(),
                    session.document,
                    b"1" if session.socket else b"0",
                    b"1" if session.attached else b"0",
                    b"1" if session.exit_status is not None else b"0",
                    session.exit_status or b"",
                )
                for field in fields:
                    framed.extend(field)
                    framed.append(0)
            return self._completed(command, stdout=bytes(framed))
        if label == "libresbx-session-ready":
            session = self.sessions.get((sandbox, command[5]))
            if session is None:
                return self._completed(command, 70)
            if session.exit_status is not None:
                return self._completed(command, 71)
            if session.claimed and session.claim_owner != command[6]:
                return self._completed(command, 73)
            if (
                self.attachment_ready
                and session.socket
                and session.attached
                and session.claim_owner == command[6]
            ):
                return self._completed(command)
            return self._completed(command, 72)
        if label == "libresbx-session-shared-ready":
            session = self.sessions.get((sandbox, command[5]))
            if session is None:
                return self._completed(command, 70)
            if session.exit_status is not None:
                return self._completed(command, 71)
            if (
                self.attachment_ready
                and session.socket
                and command[6] in session.attachment_owners
            ):
                return self._completed(command)
            return self._completed(command, 72)
        if label == "libresbx-session-release":
            session = self.sessions.get((sandbox, command[5]))
            if session is not None and session.claim_owner == command[6]:
                session.claimed = False
                session.claim_owner = None
            return self._completed(command)
        if label == "libresbx-session-clean":
            session = self.sessions.get((sandbox, command[5]))
            if (
                session is not None
                and not session.socket
                and session.exit_status is None
                and (
                    not session.claimed
                    or session.claim_owner == command[6]
                )
            ):
                self.sessions.pop((sandbox, command[5]), None)
                return self._completed(command)
            return self._completed(command, 73)
        if label == "libresbx-session-terminate":
            session = self.sessions.get((sandbox, command[5]))
            if session is None or not session.socket:
                return self._completed(command, 72)
            session.exit_status = b"130\n"
            session.socket = False
            session.attached = False
            session.claimed = False
            return self._completed(command)
        if label == "libresbx-session-acknowledge":
            key = (sandbox, command[5])
            session = self.sessions.get(key)
            if session is None and not self.acknowledge_status:
                return self._completed(command)
            if (
                self.acknowledge_status
                or session.exit_status is None
                or session.socket
                or session.claimed
            ):
                return self._completed(
                    command, self.acknowledge_status or 72
                )
            session.exit_status = None
            if self.partial_acknowledge:
                return self._completed(command, 74)
            self.sessions.pop(key)
            return self._completed(command)
        raise AssertionError(f"unexpected guest command label: {label}")

    def copy_to_guest(
        self,
        sandbox,
        host_path,
        guest_path,
        *,
        timeout,
        output_limit,
    ):
        self.copies.append(
            (sandbox, host_path, guest_path, timeout, output_limit)
        )
        if self.copy_error is not None:
            raise self.copy_error
        if not self.copy_status:
            self.stages.add(guest_path)
        return self._completed(
            ("copy", host_path, f"{sandbox}:{guest_path}"),
            self.copy_status,
            stderr=b"copy failed" if self.copy_status else b"",
        )

    def open_terminal(self, sandbox, command, terminal):
        command = tuple(command)
        label = command[3]
        session = self.sessions.get((sandbox, command[5]))
        owner = (
            command[6]
            if label == "libresbx-session-start"
            else command[6]
        )
        entered_dtach = False
        if session is None:
            session = _FakeSession(b"")
        elif label == "libresbx-session-start":
            if not session.claimed and not session.socket:
                session.claimed = True
                session.claim_owner = owner
                session.socket = True
                if self.attachment_ready:
                    session.attachment_owners.add(owner)
                entered_dtach = True
                if self.immediate_exit is not None:
                    session.exit_status = f"{self.immediate_exit}\n".encode()
                    session.socket = False
                    session.attached = False
                    session.claimed = False
                    session.claim_owner = None
        elif label == "libresbx-session-attach":
            if (
                session.socket
                and session.exit_status is None
            ):
                if self.failed_attach_attempts:
                    self.failed_attach_attempts -= 1
                elif self.attachment_ready:
                    session.attachment_owners.add(owner)
                    entered_dtach = True
        else:
            raise AssertionError(f"unexpected terminal label: {label}")
        endpoint = _FakeEndpoint(
            session,
            owner,
            entered_dtach=entered_dtach,
            process_status=(
                1
                if label == "libresbx-session-attach"
                and not entered_dtach
                else None
            ),
        )
        endpoint.resize(terminal)
        self.terminals.append((sandbox, command, endpoint))
        return endpoint


def _provider(
    transport: _FakeTransport,
    *tokens: str,
    payload_token=lambda: "a" * 32,
    payload_resolver=local_sessions.resolve_dtach_payload,
) -> LocalDtachSessionProvider:
    iterator = iter(tokens)
    claims = (f"{index:032x}" for index in range(1, 1000))
    return LocalDtachSessionProvider(
        transport,
        token=lambda: next(iterator),
        claim_token=lambda: next(claims),
        payload_token=payload_token,
        payload_resolver=payload_resolver,
        now=lambda: NOW,
        terminal_client=lambda connection: connection.disconnect(),
    )


def test_session_start_intent_transitions_after_host_context_publication():
    transport = _FakeTransport()
    pending = set()
    events = []

    def begin(sandbox, _metadata):
        events.append("begin")
        pending.add((sandbox, "intent"))
        return "intent"

    def register(sandbox, session_id, _metadata):
        events.append(f"register:{session_id.value}")
        assert (sandbox, "intent") in pending

    def discard(sandbox, intent):
        events.append("discard")
        pending.remove((sandbox, intent))

    application = SessionApplication(
        lambda: (),
        _provider(transport, "0" * 32),
        register_session=register,
        begin_session_start=begin,
        discard_session_start=discard,
    )

    connection = application.start_resolved(
        "box", ("true",), TERMINAL, SessionMetadata({})
    )
    connection.disconnect()

    assert events == ["begin", "register:1", "discard"]
    assert pending == set()


def test_host_context_publication_interruption_retains_live_start_intent():
    transport = _FakeTransport()
    pending = set()

    def begin(sandbox, _metadata):
        pending.add((sandbox, "intent"))
        return "intent"

    def interrupted_register(_sandbox, _session_id, _metadata):
        raise KeyboardInterrupt

    application = SessionApplication(
        lambda: (),
        _provider(transport, "1" * 32),
        register_session=interrupted_register,
        begin_session_start=begin,
        discard_session_start=lambda sandbox, intent: pending.remove(
            (sandbox, intent)
        ),
    )

    with pytest.raises(KeyboardInterrupt):
        application.start_resolved(
            "box", ("long-running",), TERMINAL, SessionMetadata({})
        )

    assert pending == {("box", "intent")}
    inventory = application.provider.reconcile_sessions("box")
    assert len(inventory.work_items) == 1
    assert inventory.work_items[0].state is ReconciliationState.LIVE


def test_failure_before_guest_session_durability_discards_start_intent():
    provider = _provider(_FakeTransport(), "2" * 32)
    discarded = []

    with pytest.raises(SessionContractError, match="working directory"):
        provider.start_terminal_with_intent(
            "box",
            ("true",),
            TERMINAL,
            SessionMetadata({"libresbx.cwd": "relative"}),
            discard_intent=lambda: discarded.append(True),
        )

    assert discarded == [True]
    assert provider.list_sessions("box").records == ()


def test_failed_attachment_preserves_intent_when_guest_master_survives():
    provider = _provider(
        _FakeTransport(attachment_ready=False), "3" * 32
    )
    discarded = []

    with pytest.raises(LocalSessionError, match="did not become ready"):
        provider.start_terminal_with_intent(
            "box",
            ("long-running",),
            TERMINAL,
            SessionMetadata({}),
            discard_intent=lambda: discarded.append(True),
        )

    assert discarded == []
    assert provider.list_sessions("box").records[0].liveness is SessionLiveness.LIVE


def test_two_fake_local_dtach_sessions_attach_independently_without_msb():
    transport = _FakeTransport()
    provider = _provider(
        transport,
        "0" * 32,
        "1" * 32,
    )

    first = provider.start_terminal(
        "box",
        ("agent", "--one"),
        TERMINAL,
        SessionMetadata({"workspace": "/one"}),
    )
    second = provider.start_terminal(
        "box",
        ("agent", "--two"),
        TERMINAL,
        SessionMetadata({"workspace": "/two"}),
    )
    assert first.session_id != second.session_id
    listed = provider.list_sessions("box").records
    assert [(item.session_id, item.attachment) for item in listed] == [
        (first.session_id, SessionAttachment.ATTACHED),
        (second.session_id, SessionAttachment.ATTACHED),
    ]
    assert [
        item.state for item in provider.reconcile_sessions("box").work_items
    ] == [ReconciliationState.LIVE, ReconciliationState.LIVE]

    assert first.disconnect() == TerminalConnectionOutcome.detached()
    assert second.disconnect() == TerminalConnectionOutcome.detached()
    assert [
        item.state for item in provider.reconcile_sessions("box").work_items
    ] == [ReconciliationState.LIVE, ReconciliationState.LIVE]
    first_attach = provider.attach_terminal("box", first.session_id, TERMINAL)
    assert first_attach.connection is not None
    concurrent_attach = provider.attach_terminal(
        "box", first.session_id, TERMINAL
    )
    assert concurrent_attach.connection is not None
    first_attach.connection.write(b"first-only")
    assert first_attach.connection._endpoint.writes == [b"first-only"]
    first_attach.connection.disconnect()
    assert (
        provider.list_sessions("box").records[0].attachment
        is SessionAttachment.ATTACHED
    )
    concurrent_attach.connection.disconnect()
    assert (
        provider.list_sessions("box").records[0].attachment
        is SessionAttachment.DETACHED
    )

    second_attach = provider.attach_terminal("box", second.session_id, TERMINAL)
    assert second_attach.connection is not None
    second_attach.connection.write(b"second-only")
    assert second_attach.connection._endpoint.writes == [b"second-only"]
    assert first_attach.connection._endpoint.writes == [b"first-only"]


@pytest.mark.parametrize("executable", ("/bin/bash", "/usr/local/bin/agent"))
def test_session_id_is_a_sandbox_local_number(executable):
    provider = _provider(_FakeTransport(), "0" * 32)

    connection = provider.start_terminal(
        "box", (executable,), TERMINAL, SessionMetadata({})
    )

    assert connection.session_id == SessionId("1")


def test_sessions_use_first_free_sandbox_local_numbers():
    transport = _FakeTransport()
    provider = _provider(
        transport,
        "0" * 32,
        "1" * 32,
        "2" * 32,
    )

    connections = tuple(
        provider.start_terminal(
            "box", ("/bin/bash",), TERMINAL, SessionMetadata({})
        )
        for _index in range(3)
    )

    assert tuple(connection.session_id.value for connection in connections) == (
        "1",
        "2",
        "3",
    )
    assert [
        command[5]
        for _sandbox, command, _limit in transport.captures
        if command[3] == "libresbx-session-init"
    ] == ["1", "1", "2", "1", "2", "3"]


def test_concurrent_same_command_starts_allocate_unique_session_ids():
    transport = _FakeTransport()
    providers = tuple(
        _provider(transport, f"{index:032x}") for index in range(8)
    )

    with ThreadPoolExecutor(max_workers=8) as executor:
        connections = tuple(
            executor.map(
                lambda provider: provider.start_terminal(
                    "box", ("/bin/bash",), TERMINAL, SessionMetadata({})
                ),
                providers,
            )
        )

    assert {connection.session_id.value for connection in connections} == {
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
    }


def test_acknowledging_session_reuses_first_free_suffix():
    transport = _FakeTransport(immediate_exit=0)
    provider = _provider(
        transport,
        "0" * 32,
        "1" * 32,
        "2" * 32,
        "3" * 32,
    )
    first, second, third = tuple(
        provider.start_terminal(
            "box", ("/bin/bash",), TERMINAL, SessionMetadata({})
        )
        for _index in range(3)
    )

    provider.acknowledge_reconciled("box", second.session_id)
    replacement = provider.start_terminal(
        "box", ("/bin/bash",), TERMINAL, SessionMetadata({})
    )

    assert first.session_id == SessionId("1")
    assert third.session_id == SessionId("3")
    assert replacement.session_id == SessionId("2")


def test_concurrent_attachments_enter_the_same_dtach_session():
    transport = _FakeTransport()
    provider = _provider(transport, "2" * 32)
    started = provider.start_terminal(
        "box",
        ("agent",),
        TERMINAL,
        SessionMetadata({}),
    )
    started.disconnect()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(
            executor.map(
                lambda _index: provider.attach_terminal(
                    "box", started.session_id, TERMINAL
                ),
                range(2),
            )
        )

    assert all(result.connection is not None for result in results)
    attempted_endpoints = transport.terminals[-2:]
    assert all(
        endpoint.entered_dtach
        for _sandbox, _command, endpoint in attempted_endpoints
    )
    attach_script = next(
        command[2]
        for _sandbox, command, _endpoint in transport.terminals
        if command[3] == "libresbx-session-attach"
    )
    assert 'mkdir "$claim"' not in attach_script
    assert 'test ! -x "$socket"' not in attach_script
    assert '"$dtach" -a' in attach_script


def test_second_attachment_failure_does_not_borrow_first_client_readiness():
    transport = _FakeTransport()
    provider = _provider(transport, "3" * 32)
    started = provider.start_terminal(
        "box", ("agent",), TERMINAL, SessionMetadata({})
    )
    started.disconnect()
    first = provider.attach_terminal("box", started.session_id, TERMINAL)
    assert first.connection is not None
    transport.failed_attach_attempts = 1

    second = provider.attach_terminal("box", started.session_id, TERMINAL)

    assert second.conflict is SessionAttachConflict.UNCERTAIN
    assert first.connection._endpoint.closed is False
    record = provider.list_sessions("box").records[0]
    assert record.attachment is SessionAttachment.ATTACHED
    session = transport.sessions[("box", started.session_id.value)]
    assert len(session.attachment_owners) == 1
    first.connection.disconnect()
    assert (
        provider.list_sessions("box").records[0].attachment
        is SessionAttachment.DETACHED
    )


def test_abandoned_start_claim_does_not_block_shared_attachments():
    transport = _FakeTransport()
    provider = _provider(transport, "4" * 32)
    started = provider.start_terminal(
        "box", ("agent",), TERMINAL, SessionMetadata({})
    )
    started.disconnect()
    session = transport.sessions[("box", started.session_id.value)]
    session.claimed = True
    session.claim_owner = "c-" + "d" * 32

    for _elapsed_timeout in range(3):
        attached = provider.attach_terminal("box", started.session_id, TERMINAL)
        assert attached.connection is not None
        assert session.claim_owner == "c-" + "d" * 32

    scripts = local_sessions._START_ATTACHMENT + local_sessions._ATTACH_EXISTING
    assert "expires" not in scripts
    assert "date +%s" not in scripts


@pytest.mark.parametrize("forged_owner", ["0", "1", "424242", "reused-pid"])
def test_forged_pid_like_claim_metadata_is_never_signalled(
    tmp_path,
    forged_owner,
):
    session_id = "s-" + "3" * 32
    claim = tmp_path / f"{session_id}.claim"
    claim.mkdir()
    (claim / "owner").write_text(forged_owner + "\n")

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._RELEASE_ATTACHMENT,
            "libresbx-session-release",
            str(tmp_path),
            session_id,
            "c-" + "b" * 32,
        ),
        check=False,
        capture_output=True,
    )

    assert completed.returncode == 0
    assert (claim / "owner").read_text().strip() == forged_owner
    control_scripts = (
        local_sessions._START_ATTACHMENT
        + local_sessions._RELEASE_ATTACHMENT
        + local_sessions._CLEAN_FAILED_START
    )
    assert "kill " not in control_scripts
    assert 'kill "$client"' in local_sessions._ATTACH_EXISTING
    assert "$owner" not in local_sessions._ATTACH_EXISTING.split(
        'kill "$client"', 1
    )[1]
    assert "killpg" not in control_scripts
    assert "$$" not in control_scripts


def test_tampered_owner_symlink_fails_closed_during_cleanup(tmp_path):
    session_id = "s-" + "5" * 32
    expected_owner = "c-" + "e" * 32
    claim = tmp_path / f"{session_id}.claim"
    claim.mkdir()
    forged = tmp_path / "forged-owner"
    forged.write_text(expected_owner + "\n")
    (claim / "owner").symlink_to(forged)

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._RELEASE_ATTACHMENT,
            "libresbx-session-release",
            str(tmp_path),
            session_id,
            expected_owner,
        ),
        check=False,
        capture_output=True,
    )

    assert completed.returncode == 0
    assert claim.is_dir()
    assert (claim / "owner").is_symlink()


def test_terminal_wrapper_owns_claim_and_dtach_in_one_shell_lifetime():
    script = local_sessions._START_ATTACHMENT
    assert script.index('mkdir "$claim"') < script.index('"$dtach" -c')
    assert "trap release_claim EXIT" in script
    assert 'printf \'%s\\n\' "$owner" >"$claim/owner"' in script

    attach_script = local_sessions._ATTACH_EXISTING
    assert '"$dtach" -a' in attach_script
    assert 'mkdir "$claim"' not in attach_script
    assert "release_claim" not in attach_script


@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_real_attach_script_admits_two_paused_clients_without_runtime_identity(
    tmp_path: Path,
):
    session_id = "s-" + "5" * 32
    (tmp_path / f"{session_id}.json").write_text("{}")
    socket_path = tmp_path / f"{session_id}.socket"
    dtach = local_sessions.resolve_dtach_payload()
    created = subprocess.run(
        (str(dtach), "-n", str(socket_path), "sleep", "30"),
        check=False,
        capture_output=True,
    )
    assert created.returncode == 0, created.stderr
    owners = ("a-" + "1" * 32, "a-" + "2" * 32)
    endpoints = tuple(
        RawPtyProcess.start(
            (
                "/bin/sh",
                "-c",
                local_sessions._ATTACH_EXISTING,
                "libresbx-session-attach",
                str(tmp_path),
                session_id,
                owner,
                str(dtach),
            ),
            environment=os.environ,
            terminal=TERMINAL,
        )
        for owner in owners
    )
    try:
        deadline = time.monotonic() + 3
        ready_paths = tuple(
            tmp_path / f"{session_id}.attach-{owner}.ready"
            for owner in owners
        )
        while not all(path.is_file() for path in ready_paths):
            assert all(endpoint.poll() is None for endpoint in endpoints)
            if time.monotonic() >= deadline:
                pytest.fail("both attachments did not publish exact readiness")
            time.sleep(0.01)
        assert not (tmp_path / f"{session_id}.pgid").exists()
        assert all(len(path.read_text().split()) == 4 for path in ready_paths)
        for owner in owners:
            completed = subprocess.run(
                (
                    "/bin/sh",
                    "-c",
                    local_sessions._WAIT_SHARED_ATTACHMENT_READY,
                    "libresbx-session-shared-ready",
                    str(tmp_path),
                    session_id,
                    owner,
                    str(dtach),
                ),
                check=False,
                capture_output=True,
                timeout=3,
            )
            assert completed.returncode == 0
            assert not (
                tmp_path / f"{session_id}.attach-{owner}.ready"
            ).exists()
        assert not (tmp_path / f"{session_id}.claim").exists()
    finally:
        for endpoint in endpoints:
            endpoint.detach()
        subprocess.run(
            (str(dtach), "-p", str(socket_path)),
            input=b"\x03",
            check=False,
            capture_output=True,
        )


@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_real_readiness_binds_exact_wrappers_and_removes_attempt_markers(
    tmp_path: Path,
):
    session_id = "1"
    start_owner = "c-" + "1" * 32
    attach_owner = "a-" + "2" * 32
    substituted_owner = "a-" + "3" * 32
    (tmp_path / f"{session_id}.json").write_text("{}")
    dtach = local_sessions.resolve_dtach_payload()
    start_endpoint = RawPtyProcess.start(
        (
            "/bin/sh",
            "-c",
            local_sessions._START_ATTACHMENT,
            "libresbx-session-start",
            str(tmp_path),
            session_id,
            start_owner,
            local_sessions._WORKLOAD_WRAPPER,
            str(dtach),
            "sleep",
            "30",
        ),
        environment=os.environ,
        terminal=TERMINAL,
    )
    attach_endpoint = None
    try:
        deadline = time.monotonic() + 3
        while not (tmp_path / f"{session_id}.pgid").is_file():
            assert start_endpoint.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("start wrapper did not publish runtime identity")
            time.sleep(0.01)
        started = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._WAIT_ATTACHMENT_READY,
                "libresbx-session-ready",
                str(tmp_path),
                session_id,
                start_owner,
                str(dtach),
            ),
            check=False,
            capture_output=True,
            timeout=3,
        )
        assert started.returncode == 0
        assert not tuple(tmp_path.glob(f"{session_id}.attach-{start_owner}.*"))
        start_endpoint.detach()

        attach_endpoint = RawPtyProcess.start(
            (
                "/bin/sh",
                "-c",
                local_sessions._ATTACH_EXISTING,
                "libresbx-session-attach",
                str(tmp_path),
                session_id,
                attach_owner,
                str(dtach),
            ),
            environment=os.environ,
            terminal=TERMINAL,
        )
        attach_ready = tmp_path / f"{session_id}.attach-{attach_owner}.ready"
        deadline = time.monotonic() + 3
        while not attach_ready.is_file():
            assert attach_endpoint.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("shared wrapper did not publish readiness")
            time.sleep(0.01)
        evidence = attach_ready.read_text()
        assert len(evidence.split()) == 4

        substituted = tmp_path / f"{session_id}.attach-{substituted_owner}.ready"
        substituted.write_text(evidence)
        rejected = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._WAIT_SHARED_ATTACHMENT_READY,
                "libresbx-session-shared-ready",
                str(tmp_path),
                session_id,
                substituted_owner,
                str(dtach),
            ),
            check=False,
            capture_output=True,
            timeout=3,
        )
        assert rejected.returncode == 72
        assert attach_endpoint.poll() is None

        verified = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._WAIT_SHARED_ATTACHMENT_READY,
                "libresbx-session-shared-ready",
                str(tmp_path),
                session_id,
                attach_owner,
                str(dtach),
            ),
            check=False,
            capture_output=True,
            timeout=3,
        )
        assert verified.returncode == 0
        assert not attach_ready.exists()
        assert attach_endpoint.poll() is None
    finally:
        if attach_endpoint is not None:
            attach_endpoint.detach()
        if start_endpoint.poll() is None:
            start_endpoint.detach()
        identity = tmp_path / f"{session_id}.pgid"
        if identity.is_file():
            pgrp = int(identity.read_text().split()[0])
            try:
                os.killpg(pgrp, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_start_installs_fallback_before_metadata_and_uses_fixed_executable():
    transport = _FakeTransport(dtach=False)
    provider = _provider(transport, "0" * 32)

    started = provider.start_terminal(
        "box",
        ("workload",),
        TERMINAL,
        SessionMetadata({}),
    )

    labels = [
        command[3] for _sandbox, command, _limit in transport.captures
    ]
    assert labels == [
        "libresbx-dtach-lookup",
        "libresbx-dtach-prepare",
        "libresbx-dtach-publish",
        "libresbx-dtach-clean",
        "libresbx-session-init",
        "libresbx-session-ready",
    ]
    assert transport.capture_options[0] == (
        "libresbx-dtach-lookup",
        2.0,
        4096,
    )
    assert len(transport.copies) == 1
    assert transport.copies[0][0] == "box"
    assert transport.copies[0][1] == os.fspath(
        local_sessions.resolve_dtach_payload()
    )
    assert transport.copies[0][2] == (
        f"{local_sessions.GUEST_DTACH_DIRECTORY}/"
        ".dtach-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.stage"
    )
    assert transport.terminals[0][1][8] == (
        local_sessions.GUEST_DTACH_EXECUTABLE
    )
    assert transport.stages == set()

    started.disconnect()
    attached = provider.attach_terminal("box", started.session_id, TERMINAL)
    assert attached.connection is not None
    assert len(transport.copies) == 1
    assert [
        command[3]
        for _, command, _ in transport.captures
        if command[3] == "libresbx-dtach-lookup"
    ] == ["libresbx-dtach-lookup", "libresbx-dtach-lookup"]


def test_system_dtach_is_preferred_without_copy_and_propagated_everywhere():
    transport = _FakeTransport(dtach=True, fallback_dtach=True)
    provider = _provider(transport, "1" * 32)

    started = provider.start_terminal(
        "box", ("workload",), TERMINAL, SessionMetadata({})
    )
    transport.terminals[-1][2].detach()
    attached = provider.attach_terminal("box", started.session_id, TERMINAL)
    assert attached.connection is not None
    attached.connection.disconnect()
    provider.terminate_session("box", started.session_id)

    assert transport.copies == []
    assert [command[8] for _, command, _ in transport.terminals[:1]] == [
        "/usr/bin/dtach"
    ]
    assert transport.terminals[1][1][7] == "/usr/bin/dtach"
    terminate = next(
        command
        for _, command, _ in transport.captures
        if command[3] == "libresbx-session-terminate"
    )
    assert terminate[6] == "/usr/bin/dtach"
    lookups = [
        command
        for _, command, _ in transport.captures
        if command[3] == "libresbx-dtach-lookup"
    ]
    assert all(
        command[4:] == (
            local_sessions.GUEST_DTACH_DIRECTORY,
            local_sessions.GUEST_DTACH_EXECUTABLE,
        )
        for command in lookups
    )
    assert all(
        timeout == 2.0
        for label, timeout, _limit in transport.capture_options
        if label == "libresbx-dtach-lookup"
    )


def test_availability_lookup_is_single_nonbehavioral_immediate_handoff():
    script = local_sessions._DTACH_AVAILABILITY_LOOKUP
    assert script.count("command -v dtach") == 1
    assert "sleep" not in script
    assert '"$system_dtach" -' not in script
    assert local_sessions.GUEST_DTACH_EXECUTABLE not in script

    transport = _FakeTransport(lookup_output=b"/broken/dtach\n")
    _provider(transport, "f" * 32).start_terminal(
        "box", ("workload",), TERMINAL, SessionMetadata({})
    )

    assert [label for label, _timeout, _limit in transport.capture_options] == [
        "libresbx-dtach-lookup",
        "libresbx-session-init",
        "libresbx-session-ready",
    ]
    assert transport.capture_options[0][1] == 2.0
    assert transport.copies == []
    assert transport.terminals[0][1][8] == "/broken/dtach"


def test_found_but_failing_system_dtach_never_triggers_fallback():
    class FailingSystemTransport(_FakeTransport):
        failed_terminal_label: str | None = None
        fail_terminate = False

        def open_terminal(self, sandbox, command, terminal):
            if tuple(command)[3] == self.failed_terminal_label:
                raise OSError("system dtach failed")
            return super().open_terminal(sandbox, command, terminal)

        def capture(self, sandbox, command, *, timeout, output_limit):
            command = tuple(command)
            if self.fail_terminate and command[3] == "libresbx-session-terminate":
                self.captures.append((sandbox, command, output_limit))
                self.capture_options.append(
                    (command[3], timeout, output_limit)
                )
                return self._completed(command, 72)
            return super().capture(
                sandbox,
                command,
                timeout=timeout,
                output_limit=output_limit,
            )

    start_transport = FailingSystemTransport(
        lookup_output=b"/broken/dtach\n"
    )
    start_transport.failed_terminal_label = "libresbx-session-start"
    with pytest.raises(LocalSessionError, match="Could not start"):
        _provider(start_transport, "a" * 32).start_terminal(
            "box", ("workload",), TERMINAL, SessionMetadata({})
        )
    assert start_transport.copies == []

    attach_transport = FailingSystemTransport(
        lookup_output=b"/broken/dtach\n"
    )
    attach_provider = _provider(attach_transport, "b" * 32)
    started = attach_provider.start_terminal(
        "box", ("workload",), TERMINAL, SessionMetadata({})
    )
    started.disconnect()
    attach_transport.failed_terminal_label = "libresbx-session-attach"
    with pytest.raises(LocalSessionError, match="Could not open"):
        attach_provider.attach_terminal("box", started.session_id, TERMINAL)
    assert attach_transport.copies == []

    terminate_transport = FailingSystemTransport(
        lookup_output=b"/broken/dtach\n"
    )
    terminate_provider = _provider(terminate_transport, "c" * 32)
    started = terminate_provider.start_terminal(
        "box", ("workload",), TERMINAL, SessionMetadata({})
    )
    started.disconnect()
    terminate_transport.fail_terminate = True
    outcome = terminate_provider.terminate_session("box", started.session_id)
    assert outcome.uncertainty is not None
    assert outcome.uncertainty.reason is SessionUncertaintyReason.MALFORMED_STATE
    assert terminate_transport.copies == []


def test_existing_fixed_fallback_is_reused_without_copy():
    transport = _FakeTransport(dtach=False, fallback_dtach=True)
    provider = _provider(transport, "2" * 32)

    provider.start_terminal(
        "box", ("workload",), TERMINAL, SessionMetadata({})
    )

    assert transport.copies == []
    assert transport.terminals[0][1][8] == (
        local_sessions.GUEST_DTACH_EXECUTABLE
    )
    assert [command[3] for _, command, _ in transport.captures][0:2] == [
        "libresbx-dtach-lookup",
        "libresbx-session-init",
    ]


def test_real_availability_lookup_prefers_system_without_executing_it(tmp_path):
    executable_directory = tmp_path / "bin"
    payload_directory = tmp_path / "payload"
    executable_directory.mkdir()
    payload_directory.mkdir()
    system_dtach = executable_directory / "dtach"
    invoked = tmp_path / "invoked"
    system_dtach.write_text(f"#!/bin/sh\ntouch {invoked}\nexit 19\n")
    system_dtach.chmod(0o700)
    fallback = payload_directory / "dtach"
    fallback.write_text("#!/bin/sh\nexit 0\n")
    fallback.chmod(0o700)

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._DTACH_AVAILABILITY_LOOKUP,
            "libresbx-dtach-lookup",
            str(payload_directory),
            str(fallback),
        ),
        check=False,
        capture_output=True,
        env={**os.environ, "PATH": str(executable_directory)},
    )

    assert completed.returncode == 0
    assert completed.stdout == f"{system_dtach}\n".encode()
    assert not invoked.exists()


def test_list_and_reconcile_never_resolve_or_copy_dtach_payload():
    transport = _FakeTransport(dtach=False)
    provider = _provider(
        transport,
        payload_resolver=lambda: pytest.fail("payload resolver was called"),
    )

    assert provider.list_sessions("box").records == ()
    assert provider.reconcile_sessions("box").work_items == ()

    assert transport.copies == []
    assert [command[3] for _, command, _ in transport.captures] == [
        "libresbx-session-list",
        "libresbx-session-list",
    ]


@pytest.mark.parametrize(
    ("transport", "message", "cleaned"),
    [
        (
            _FakeTransport(dtach=False, payload_statuses={"prepare": 66}),
            "prepare the guest dtach fallback namespace",
            False,
        ),
        (
            _FakeTransport(dtach=False, copy_status=17),
            "Microsandbox copy rejected",
            True,
        ),
        (
            _FakeTransport(dtach=False, copy_error=OSError("copy unavailable")),
            "copy transport failed",
            True,
        ),
        (
            _FakeTransport(dtach=False, payload_statuses={"publish": 66}),
            "fixed fallback namespace changed unexpectedly",
            True,
        ),
        (
            _FakeTransport(dtach=False, payload_statuses={"publish": 67}),
            "staged payload is missing or has an unexpected type",
            True,
        ),
        (
            _FakeTransport(dtach=False, payload_statuses={"publish": 69}),
            "atomic payload rename failed",
            True,
        ),
        (
            _FakeTransport(dtach=False, payload_statuses={"publish": 70}),
            "published executable has an unexpected type or mode",
            True,
        ),
    ],
)
def test_payload_transport_stage_failures_are_actionable_and_clean_request_stage(
    transport,
    message,
    cleaned,
):
    provider = _provider(transport, "3" * 32)

    with pytest.raises(LocalSessionError, match=message):
        provider.start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert transport.terminals == []
    assert ("libresbx-dtach-clean" in [
        command[3] for _, command, _ in transport.captures
    ]) is cleaned
    assert transport.stages == set()


@pytest.mark.parametrize("detail", ["payload is missing", "digest mismatch"])
def test_invalid_host_payload_fails_before_guest_staging_or_copy(detail):
    def invalid_payload():
        raise local_sessions.DtachPayloadError(detail)

    transport = _FakeTransport(dtach=False)
    provider = _provider(transport, payload_resolver=invalid_payload)

    with pytest.raises(LocalSessionError, match="reinstall LibreSBX"):
        provider.start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert transport.copies == []
    assert [command[3] for _, command, _ in transport.captures] == [
        "libresbx-dtach-lookup"
    ]


@pytest.mark.parametrize(
    ("payload_token", "resolver", "message"),
    [
        ("../unsafe", local_sessions.resolve_dtach_payload, "unsafe value"),
        ("a" * 32, lambda: Path("relative/dtach"), "non-absolute host path"),
    ],
)
def test_invalid_stage_token_and_relative_resolver_fail_before_copy(
    payload_token,
    resolver,
    message,
):
    transport = _FakeTransport(dtach=False)
    provider = _provider(
        transport,
        payload_token=lambda: payload_token,
        payload_resolver=resolver,
    )

    with pytest.raises(LocalSessionError, match=message):
        provider.start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert transport.copies == []
    assert transport.terminals == []


@pytest.mark.parametrize("phase", ["lookup", "copy", "publish"])
def test_payload_transport_rejects_malformed_success_responses(phase):
    class MalformedTransport(_FakeTransport):
        def capture(self, sandbox, command, *, timeout, output_limit):
            if phase == "lookup" and command[3] == "libresbx-dtach-lookup":
                return subprocess.CompletedProcess(command, 0, "not-bytes", b"")
            if phase == "publish" and command[3] == "libresbx-dtach-publish":
                return subprocess.CompletedProcess(command, 0, "not-bytes", b"")
            return super().capture(
                sandbox, command, timeout=timeout, output_limit=output_limit
            )

        def copy_to_guest(self, sandbox, host_path, guest_path, **kwargs):
            if phase == "copy":
                self.stages.add(guest_path)
                return subprocess.CompletedProcess(
                    ("copy",), 0, "not-bytes", b""
                )
            return super().copy_to_guest(
                sandbox, host_path, guest_path, **kwargs
            )

    transport = MalformedTransport(dtach=False)

    with pytest.raises(LocalSessionError, match="malformed response"):
        _provider(transport).start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert transport.terminals == []
    assert transport.stages == set()


@pytest.mark.parametrize(
    "output",
    [
        b"\xff\n",
        b"relative/dtach\n",
        b"/usr/bin/dtach\nextra\n",
        b"/usr/bin/dtach\0suffix\n",
    ],
)
def test_selected_paths_are_absolute_single_line_utf8_without_nul(output):
    with pytest.raises(LocalSessionError, match="invalid detachable-session"):
        LocalDtachSessionProvider._selected_executable(
            subprocess.CompletedProcess(("probe",), 0, output, b"")
        )


def test_publish_success_must_return_the_exact_fixed_executable():
    class UnexpectedPublishPath(_FakeTransport):
        def capture(self, sandbox, command, *, timeout, output_limit):
            completed = super().capture(
                sandbox, command, timeout=timeout, output_limit=output_limit
            )
            if command[3] == "libresbx-dtach-publish":
                return subprocess.CompletedProcess(
                    command, 0, b"/unexpected/dtach\n", b""
                )
            return completed

    transport = UnexpectedPublishPath(dtach=False)
    with pytest.raises(LocalSessionError, match="unexpected executable"):
        _provider(transport).start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )
    assert transport.terminals == []
    assert transport.stages == set()


def test_payload_capture_exception_and_bounded_copy_output_are_actionable():
    class CaptureFailure(_FakeTransport):
        def capture(self, *_args, **_kwargs):
            raise subprocess.SubprocessError("capture broke")

    with pytest.raises(LocalSessionError, match="transport failed"):
        _provider(CaptureFailure()).start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    class OversizedCopy(_FakeTransport):
        def copy_to_guest(self, sandbox, host_path, guest_path, **kwargs):
            self.stages.add(guest_path)
            return subprocess.CompletedProcess(
                ("copy",), 0, b"x" * 4097, b""
            )

    transport = OversizedCopy(dtach=False)
    with pytest.raises(LocalSessionError, match="copy output exceeded"):
        _provider(transport).start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )
    assert transport.stages == set()


def test_guest_fallback_namespace_tampering_is_an_operational_error():
    transport = _FakeTransport(dtach=False, namespace_status=66)
    provider = _provider(transport)

    with pytest.raises(LocalSessionError, match="unexpected type or permissions"):
        provider.start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert transport.copies == []
    assert transport.terminals == []


def test_concurrent_winner_is_preserved_and_only_request_stage_is_cleaned():
    transport = _FakeTransport(dtach=False, winner_on_publish=True)
    provider = _provider(transport, "4" * 32)

    provider.start_terminal(
        "box", ("workload",), TERMINAL, SessionMetadata({})
    )

    assert transport.fallback_dtach
    assert transport.stages == set()
    assert len(transport.copies) == 1
    assert [command[3] for _, command, _ in transport.captures].count(
        "libresbx-dtach-clean"
    ) == 1
    assert transport.terminals[0][1][8] == (
        local_sessions.GUEST_DTACH_EXECUTABLE
    )


@pytest.mark.parametrize(
    ("concurrent_result", "expected_status"),
    [
        ("directory", 0),
        ("file", 66),
        ("symlink", 66),
        ("inaccessible", 66),
        ("absent", 67),
    ],
)
def test_prepare_script_revalidates_concurrent_directory_creator(
    tmp_path,
    concurrent_result,
    expected_status,
):
    executable_directory = tmp_path / "bin"
    executable_directory.mkdir()
    mkdir = executable_directory / "mkdir"
    mkdir.write_text(
        """#!/bin/sh
case "$CONCURRENT_RESULT" in
    directory) /bin/mkdir "$1" ;;
    file) : > "$1" ;;
    symlink)
        /bin/mkdir "$1.target"
        /bin/ln -s "$1.target" "$1"
        ;;
    inaccessible) /bin/mkdir -m 000 "$1" ;;
    *) exit 1 ;;
esac
exit 1
"""
    )
    mkdir.chmod(0o700)
    payload_directory = tmp_path / "payload"
    stage = payload_directory / ".dtach-race.stage"

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._PREPARE_DTACH_STAGE,
            "libresbx-dtach-prepare",
            str(payload_directory),
            str(stage),
        ),
        check=False,
        capture_output=True,
        timeout=5,
        env={
            **os.environ,
            "CONCURRENT_RESULT": concurrent_result,
            "PATH": f"{executable_directory}:{os.environ.get('PATH', '')}",
        },
    )
    if concurrent_result == "inaccessible":
        payload_directory.chmod(0o700)

    assert completed.returncode == expected_status


def test_publish_script_allows_unsynchronized_identical_first_installers(
    tmp_path,
):
    payload_directory = tmp_path / "payload"
    payload_directory.mkdir(mode=0o700)
    source = local_sessions.resolve_dtach_payload()
    stages = [
        payload_directory / f".dtach-{index:032x}.stage"
        for index in (1, 2)
    ]
    for stage in stages:
        stage.write_bytes(source.read_bytes())
        stage.chmod(0o700)
    fallback = payload_directory / "dtach"

    def publish(stage):
        return subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._PUBLISH_DTACH_STAGE,
                "libresbx-dtach-publish",
                str(payload_directory),
                str(stage),
                str(fallback),
            ),
            check=False,
            capture_output=True,
            timeout=5,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(executor.map(publish, stages))

    assert [result.returncode for result in results] == [0, 0]
    assert all(
        result.stdout == f"{fallback}\n".encode() for result in results
    )
    assert fallback.read_bytes() == source.read_bytes()
    remaining = [stage for stage in stages if stage.exists()]
    assert len(remaining) <= 1
    for stage in remaining:
        cleaned = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._CLEAN_DTACH_STAGE,
                "libresbx-dtach-clean",
                str(payload_directory),
                str(stage),
            ),
            check=False,
            capture_output=True,
        )
        assert cleaned.returncode == 0
    assert fallback.read_bytes() == source.read_bytes()


def test_windows_copy_becomes_executable_before_publication(tmp_path):
    directory = tmp_path / "payload"
    directory.mkdir(mode=0o700)
    stage = directory / ".dtach-copy.stage"
    stage.write_bytes(b"payload")
    stage.chmod(0o444)
    subprocess.run(
        ("/bin/sh", "-c", local_sessions._MAKE_DTACH_EXECUTABLE,
         "libresbx-dtach-mode", str(directory), str(stage)),
        check=True,
    )
    assert stage.read_bytes() == b"payload"
    assert stage.stat().st_mode & 0o777 == 0o700
    assert list(directory.iterdir()) == [stage]


def test_publication_uses_one_same_directory_atomic_rename_only():
    assert (
        local_sessions._PUBLISH_DTACH_STAGE.count(
            'mv -f "$stage" "$fallback"'
        )
        == 1
    )
    assert 'chmod ' not in local_sessions._PUBLISH_DTACH_STAGE
    assert (
        'test -f "$stage" && test ! -L "$stage"'
        in local_sessions._PUBLISH_DTACH_STAGE
    )
    assert (
        'test -f "$fallback" && test ! -L "$fallback" '
        '&& test -x "$fallback"'
        in local_sessions._PUBLISH_DTACH_STAGE
    )
    assert 'cp ' not in local_sessions._PUBLISH_DTACH_STAGE
    assert 'rm -f "$fallback"' not in local_sessions._PUBLISH_DTACH_STAGE


def test_two_providers_overlap_copy_and_atomic_publish_and_both_start():
    copied = Barrier(2)
    publication = Lock()

    class ConcurrentTransport(_FakeTransport):
        def __init__(self):
            super().__init__(dtach=False)
            self.stage_payloads = {}
            self.final_payload = None

        def copy_to_guest(self, sandbox, host_path, guest_path, **kwargs):
            completed = super().copy_to_guest(
                sandbox, host_path, guest_path, **kwargs
            )
            self.stage_payloads[guest_path] = Path(host_path).read_bytes()
            copied.wait(timeout=5)
            return completed

        def capture(self, sandbox, command, *, timeout, output_limit):
            if tuple(command)[3] != "libresbx-dtach-publish":
                return super().capture(
                    sandbox,
                    command,
                    timeout=timeout,
                    output_limit=output_limit,
                )
            command = tuple(command)
            self.captures.append((sandbox, command, output_limit))
            self.capture_options.append((command[3], timeout, output_limit))
            stage = command[5]
            with publication:
                if self.final_payload is None:
                    self.final_payload = self.stage_payloads.pop(stage)
                    self.stages.discard(stage)
                self.fallback_dtach = True
            return self._completed(
                command,
                stdout=local_sessions.GUEST_DTACH_EXECUTABLE.encode() + b"\n",
            )

    transport = ConcurrentTransport()
    providers = (
        _provider(transport, "a" * 32, payload_token=lambda: "1" * 32),
        _provider(transport, "b" * 32, payload_token=lambda: "2" * 32),
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        started = tuple(
            executor.map(
                lambda provider: provider.start_terminal(
                    "box",
                    ("workload",),
                    TERMINAL,
                    SessionMetadata({}),
                ),
                providers,
            )
        )

    assert len(started) == 2
    assert len(transport.terminals) == 2
    assert transport.final_payload == (
        local_sessions.resolve_dtach_payload().read_bytes()
    )
    assert {copy[2] for copy in transport.copies} == {
        local_sessions.GUEST_DTACH_DIRECTORY
        + "/.dtach-"
        + token * 32
        + ".stage"
        for token in ("1", "2")
    }
    assert all(
        copy[2] != local_sessions.GUEST_DTACH_EXECUTABLE
        for copy in transport.copies
    )
    assert transport.stages == set()
    labels = [command[3] for _, command, _ in transport.captures]
    assert labels.count("libresbx-dtach-publish") == 2
    assert labels.count("libresbx-dtach-clean") == 2
    assert labels.count("libresbx-dtach-lookup") == 2


def test_cleanup_failure_reports_both_primary_and_cleanup_errors():
    transport = _FakeTransport(
        dtach=False,
        copy_status=17,
        payload_statuses={"clean": 1},
    )
    provider = _provider(transport)

    with pytest.raises(LocalSessionError) as failed:
        provider.start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert "Microsandbox copy rejected" in str(failed.value)
    assert "Cleanup of this request's staging path also failed" in str(
        failed.value
    )


def test_cleanup_only_failure_prevents_workload_after_successful_publication():
    transport = _FakeTransport(
        dtach=False,
        payload_statuses={"clean": 1},
    )

    with pytest.raises(LocalSessionError, match="clean the staged dtach"):
        _provider(transport).start_terminal(
            "box", ("never-started",), TERMINAL, SessionMetadata({})
        )

    assert transport.terminals == []
    assert transport.fallback_dtach


@pytest.mark.parametrize(
    "namespace_kind",
    ["symlink", "file", "inaccessible"],
)
def test_corrupt_or_inaccessible_namespace_is_never_an_empty_inventory(
    tmp_path,
    namespace_kind,
):
    state = tmp_path / "sessions"
    if namespace_kind == "symlink":
        target = tmp_path / "target"
        target.mkdir()
        state.symlink_to(target, target_is_directory=True)
    elif namespace_kind == "file":
        state.write_text("not a directory")
    else:
        state.mkdir()
        state.chmod(0)

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._LIST_SESSIONS,
            "libresbx-session-list",
            str(state),
        ),
        check=False,
        capture_output=True,
    )
    if namespace_kind == "inaccessible":
        state.chmod(0o700)

    assert completed.returncode == 74
    assert completed.stdout == b""

    transport = _FakeTransport(namespace_status=67)
    provider = _provider(transport)

    with pytest.raises(LocalSessionError) as corrupt:
        provider.list_sessions("box")

    assert "namespace is inaccessible or has an unexpected type" in str(
        corrupt.value
    )


def test_absent_unused_namespace_is_empty_and_lookup_errors_stay_distinct(
    tmp_path,
):
    absent_script = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._LIST_SESSIONS,
            "libresbx-session-list",
            str(tmp_path / "absent"),
        ),
        check=False,
        capture_output=True,
    )
    assert absent_script.returncode == 0
    assert absent_script.stdout == b""

    absent = _provider(_FakeTransport())
    assert absent.list_sessions("box").records == ()

    corrupt = _provider(_FakeTransport(namespace_status=66), "4" * 32)
    with pytest.raises(LocalSessionError) as namespace_error:
        corrupt.start_terminal(
            "box", ("true",), TERMINAL, SessionMetadata({})
        )
    assert "look up a detachable-session executable" in str(
        namespace_error.value
    )
    assert "trusted LibreSBX template" not in str(namespace_error.value)

    missing_transport = _FakeTransport(dtach=False)
    missing = _provider(missing_transport, "5" * 32)
    missing.start_terminal(
        "box", ("true",), TERMINAL, SessionMetadata({})
    )
    assert len(missing_transport.copies) == 1


def test_inventory_script_ignores_obsolete_command_derived_session_ids(tmp_path):
    state = tmp_path / "sessions"
    state.mkdir()
    (state / "codex.json").write_text("obsolete")
    (state / "1.json").write_text("current")

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._LIST_SESSIONS,
            "libresbx-session-list",
            str(state),
        ),
        check=False,
        capture_output=True,
    )

    assert completed.returncode == 0
    assert completed.stdout.split(b"\0") == [
        b"1",
        b"current",
        b"0",
        b"0",
        b"0",
        b"",
        b"",
    ]


def test_start_waits_for_dtach_readiness_and_preserves_started_master_on_failure():
    transport = _FakeTransport(attachment_ready=False)
    provider = _provider(transport, "6" * 32)

    with pytest.raises(LocalSessionError) as not_ready:
        provider.start_terminal(
            "box",
            ("durable-workload",),
            TERMINAL,
            SessionMetadata({}),
        )

    assert "did not become ready" in str(not_ready.value)
    session = transport.sessions[("box", "1")]
    assert session.socket
    assert transport.terminals[0][2].closed
    assert [command[3] for _sandbox, command, _limit in transport.captures][-2:] == [
        "libresbx-session-ready",
        "libresbx-session-clean",
    ]


@pytest.mark.parametrize("exit_code", [7, 0])
def test_start_fast_exit_returns_connection_with_exact_wait_outcome(exit_code):
    transport = _FakeTransport(immediate_exit=exit_code)
    provider = _provider(transport, "6" * 32)

    connection = provider.start_terminal(
        "box",
        ("exit-immediately", str(exit_code)),
        TERMINAL,
        SessionMetadata({}),
    )

    session = transport.sessions[("box", connection.session_id.value)]
    assert session.exit_status == f"{exit_code}\n".encode()
    assert not session.socket
    assert not session.claimed
    assert session.claim_owner is None
    assert "libresbx-session-clean" not in [
        command[3] for _sandbox, command, _limit in transport.captures
    ]

    outcome = connection.wait()

    assert outcome.exit is not None
    assert outcome.exit.outcome.exit_code == exit_code
    attach = provider.attach_terminal("box", connection.session_id, TERMINAL)
    assert attach.conflict is SessionAttachConflict.EXITED
    assert not transport.terminals[-1][2].entered_dtach


def test_ready_started_session_survives_deliberate_and_abrupt_client_disconnects():
    transport = _FakeTransport()
    provider = _provider(transport, "7" * 32, "8" * 32)

    deliberate = provider.start_terminal(
        "box", ("first",), TERMINAL, SessionMetadata({})
    )
    deliberate_ready = transport.captures[-1][1]
    assert deliberate_ready[3] == "libresbx-session-ready"
    assert deliberate_ready[6] == deliberate._endpoint.owner
    assert deliberate.disconnect() == TerminalConnectionOutcome.detached()
    assert transport.sessions[("box", deliberate.session_id.value)].socket
    assert transport.captures[-2][1][3] == "libresbx-session-release"

    abrupt = provider.start_terminal(
        "box", ("second",), TERMINAL, SessionMetadata({})
    )
    abrupt_ready = transport.captures[-1][1]
    assert abrupt_ready[3] == "libresbx-session-ready"
    assert abrupt_ready[6] == abrupt._endpoint.owner
    outcome = abrupt._lost_outcome()
    assert outcome.uncertainty is not None
    assert outcome.uncertainty.reason is SessionUncertaintyReason.CONNECTION_LOST
    assert transport.sessions[("box", abrupt.session_id.value)].socket


def test_start_preserves_exact_workload_argv_and_disables_dtach_input_scanning():
    transport = _FakeTransport()
    provider = _provider(transport, "a" * 32)
    command = (
        "/tool with spaces",
        "$(touch /host/no)",
        "../other-session.socket",
        "line\nbreak",
        "",
    )

    connection = provider.start_terminal(
        "box",
        command,
        TERMINAL,
        SessionMetadata({"host/path": "../../../../tmp/escape"}),
    )

    _sandbox, guest_argv, _endpoint = transport.terminals[0]
    assert guest_argv[9:] == command
    assert '"$@"' in guest_argv[2]
    assert 'printf \'%s\\n\' "$code"' in guest_argv[7]
    assert '"$dtach" -c' in guest_argv[2]
    assert "-E -z -r winch" in guest_argv[2]
    document = json.loads(transport.sessions[("box", connection.session_id.value)].document)
    assert document["metadata"] == {"host/path": "../../../../tmp/escape"}
    assert document["command"].startswith("/tool with spaces")


def test_session_metadata_keeps_user_command_separate_from_execution_argv():
    transport = _FakeTransport()
    provider = _provider(transport, "a" * 32)
    execution = (
        "codex",
        "--dangerously-bypass-approvals-and-sandbox",
        "resume",
        "x" * (MAX_SESSION_FIELD_BYTES + 1),
    )

    connection = provider.start_terminal(
        "box",
        execution,
        TERMINAL,
        SessionMetadata({SESSION_DISPLAY_COMMAND_METADATA: "codex resume"}),
    )

    _sandbox, guest_argv, _endpoint = transport.terminals[0]
    assert guest_argv[9:] == execution
    document = json.loads(
        transport.sessions[("box", connection.session_id.value)].document
    )
    assert document["command"] == "codex resume"


def test_display_command_boundary_is_exact_and_rejects_before_creation():
    transport = _FakeTransport()
    provider = _provider(transport, "a" * 32)
    exact = "x" * MAX_SESSION_FIELD_BYTES

    connection = provider.start_terminal(
        "box", (exact,), TERMINAL, SessionMetadata({})
    )

    document = json.loads(
        transport.sessions[("box", connection.session_id.value)].document
    )
    assert document["command"] == exact
    assert provider.list_sessions("box").records[0].command == exact
    activity = (
        tuple(transport.sessions),
        tuple(transport.captures),
        tuple(transport.terminals),
        tuple(transport.copies),
    )

    with pytest.raises(SessionContractError, match="exceeds 4096 UTF-8 bytes"):
        provider.start_terminal(
            "box",
            ("x" * (MAX_SESSION_FIELD_BYTES + 1),),
            TERMINAL,
            SessionMetadata({}),
        )

    assert (
        tuple(transport.sessions),
        tuple(transport.captures),
        tuple(transport.terminals),
        tuple(transport.copies),
    ) == activity


def test_guest_terminal_scripts_have_no_inner_model_or_ctrl_l_redraw():
    scripts = (
        local_sessions._START_ATTACHMENT,
        local_sessions._ATTACH_EXISTING,
        local_sessions._WORKLOAD_WRAPPER,
    )

    assert all("-E -z -r winch" in script for script in scripts[:2])
    assert all("ctrl_l" not in script for script in scripts)
    assert all("\x0c" not in script for script in scripts)
    assert all("tmux" not in script and "screen" not in script for script in scripts)
    assert '"$$" "$workload_start" "$master" "$master_start"' in (
        local_sessions._WORKLOAD_WRAPPER
    )
    assert "trap ':' INT" in local_sessions._WORKLOAD_WRAPPER


def test_safe_session_ids_are_the_only_guest_path_and_selection_input():
    session_id = SessionId("2")
    assert local_socket_path(session_id) == (
        f"{local_sessions.GUEST_SESSION_DIRECTORY}/{session_id}.socket"
    )
    for value in (
        "0",
        "257",
        "2577",
        "a" * 33,
        "unsafe.",
        "unsafe/",
    ):
        with pytest.raises(SessionContractError):
            local_socket_path(SessionId(value))

    transport = _FakeTransport()
    provider = _provider(transport, "b" * 32)
    connection = provider.start_terminal(
        "box-one",
        ("true",),
        TERMINAL,
        SessionMetadata({}),
    )
    connection.disconnect()
    assert (
        provider.attach_terminal(
            "box-two", connection.session_id, TERMINAL
        ).conflict
        is SessionAttachConflict.MISSING
    )
    assert all(
        sandbox in {"box-one", "box-two"}
        for sandbox, _command, _limit in transport.captures
    )


def test_hostile_metadata_is_uncertain_and_never_becomes_transport_argv():
    transport = _FakeTransport()
    provider = _provider(transport, "c" * 32)
    connection = provider.start_terminal(
        "box",
        ("sleep", "1"),
        TERMINAL,
        SessionMetadata({}),
    )
    connection.disconnect()
    session = transport.sessions[("box", connection.session_id.value)]
    session.document = (
        b'{"version":1,"session_id":"s-'
        + b"d" * 32
        + b'","sandbox":"other","command":"\\u001b[2J",'
        b'"created_at":"no","metadata":{"x":"../../host"}}'
    )

    record = provider.list_sessions("box").records[0]

    assert record.session_id == connection.session_id
    assert record.liveness is SessionLiveness.UNCERTAIN
    assert record.uncertainty is not None
    assert record.uncertainty.reason is SessionUncertaintyReason.MALFORMED_STATE
    assert all(
        "../../host" not in argument
        for _sandbox, command, _limit in transport.captures
        for argument in command
    )


def test_oversized_guest_command_field_becomes_bounded_uncertainty():
    transport = _FakeTransport()
    provider = _provider(transport, "e" * 32)
    connection = provider.start_terminal(
        "box",
        ("true",),
        TERMINAL,
        SessionMetadata({}),
    )
    connection.disconnect()
    session = transport.sessions[("box", connection.session_id.value)]
    document = json.loads(session.document)
    document["command"] = "x" * 4097
    session.document = json.dumps(document).encode()

    record = provider.list_sessions("box").records[0]

    assert record.liveness is SessionLiveness.UNCERTAIN
    assert record.command == "?"
    assert record.uncertainty is not None
    assert record.uncertainty.reason is SessionUncertaintyReason.MALFORMED_STATE


def test_hostile_guest_output_is_bounded_and_not_reflected_in_error():
    transport = _FakeTransport()
    provider = _provider(transport)
    payload = b"\x1b[2Jsecret" + b"x" * MAX_SESSION_RESPONSE_BYTES
    transport.override = subprocess.CompletedProcess(
        ("fake",),
        0,
        payload,
        b"",
    )

    with pytest.raises(LocalSessionError) as oversized:
        provider.list_sessions("box")

    assert "exceeded the supported bound" in str(oversized.value)
    assert "secret" not in str(oversized.value)
    assert transport.captures[0][2] == MAX_SESSION_RESPONSE_BYTES


def test_malformed_inventory_framing_fails_closed_without_guest_diagnostics():
    transport = _FakeTransport()
    provider = _provider(transport)
    transport.override = subprocess.CompletedProcess(
        ("fake",),
        0,
        b"s-" + b"0" * 32 + b"\0malformed",
        b"\x1b[31mguest detail",
    )

    with pytest.raises(LocalSessionError) as malformed:
        provider.list_sessions("box")

    assert str(malformed.value) == "Guest session inventory has an incomplete frame."


def test_terminate_and_reconcile_report_exact_recorded_exit():
    transport = _FakeTransport()
    provider = _provider(transport, "d" * 32)
    connection = provider.start_terminal(
        "box",
        ("long-running",),
        TERMINAL,
        SessionMetadata({}),
    )

    outcome = provider.terminate_session("box", connection.session_id)
    reconciliation = provider.reconcile_sessions("box")

    assert outcome.exit is not None
    assert outcome.exit.outcome.exit_code == 130
    assert len(reconciliation.work_items) == 1
    assert reconciliation.work_items[0].state is ReconciliationState.PENDING
    assert reconciliation.work_items[0].exit == outcome.exit
    terminate = next(
        command
        for _sandbox, command, _limit in transport.captures
        if command[3] == "libresbx-session-terminate"
    )
    assert 'test -f "$group" && test ! -L "$group"' in terminate[2]
    assert 'kill -INT "-$pgrp"' in terminate[2]


@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_real_termination_identity_stays_bound_to_dtach_and_exact_exit(
    tmp_path: Path,
):
    (tmp_path / "1.json").write_text("{}")
    dtach = local_sessions.resolve_dtach_payload()
    endpoint = RawPtyProcess.start(
        (
            "/bin/sh",
            "-c",
            local_sessions._START_ATTACHMENT,
            "libresbx-session-start",
            str(tmp_path),
            "1",
            "c-" + "1" * 32,
            local_sessions._WORKLOAD_WRAPPER,
            str(dtach),
            "/bin/sh",
            "-c",
            "trap 'exit 31' INT; while :; do sleep 1; done",
        ),
        environment=os.environ,
        terminal=TERMINAL,
    )
    try:
        deadline = time.monotonic() + 3
        while not (tmp_path / "1.pgid").is_file():
            assert endpoint.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("dtach workload did not publish its identity")
            time.sleep(0.01)
        endpoint.detach()

        completed = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._TERMINATE_SESSION,
                "libresbx-session-terminate",
                str(tmp_path),
                "1",
                str(dtach),
            ),
            check=False,
            capture_output=True,
            timeout=3,
        )

        assert completed.returncode == 0
        assert (tmp_path / "1.exit").read_text() == "31\n"
        assert not (tmp_path / "1.socket").exists()
    finally:
        if endpoint.poll() is None:
            endpoint.detach()
        identity = tmp_path / "1.pgid"
        if identity.is_file():
            pgrp = int(identity.read_text().split()[0])
            try:
                os.killpg(pgrp, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_two_master_unlink_rebind_is_rejected_without_identity_substitution(
    tmp_path: Path,
):
    (tmp_path / "1.json").write_text("{}")
    socket_path = tmp_path / "1.socket"
    dtach = local_sessions.resolve_dtach_payload()
    endpoint = RawPtyProcess.start(
        (
            "/bin/sh",
            "-c",
            local_sessions._START_ATTACHMENT,
            "libresbx-session-start",
            str(tmp_path),
            "1",
            "c-" + "4" * 32,
            local_sessions._WORKLOAD_WRAPPER,
            str(dtach),
            "sleep",
            "30",
        ),
        environment=os.environ,
        terminal=TERMINAL,
    )
    original_pgrp = original_master = None
    try:
        deadline = time.monotonic() + 3
        while not (tmp_path / "1.pgid").is_file():
            assert endpoint.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("original dtach identity was not published")
            time.sleep(0.01)
        original = (tmp_path / "1.pgid").read_text().split()
        original_pgrp, original_master = int(original[0]), int(original[2])
        endpoint.detach()
        socket_path.unlink()
        replacement = subprocess.run(
            (str(dtach), "-n", str(socket_path), "sleep", "30"),
            check=False,
            capture_output=True,
        )
        assert replacement.returncode == 0

        completed = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._TERMINATE_SESSION,
                "libresbx-session-terminate",
                str(tmp_path),
                "1",
                str(dtach),
            ),
            check=False,
            capture_output=True,
            timeout=3,
        )

        assert completed.returncode == 72
        os.killpg(original_pgrp, 0)
        assert socket_path.is_socket()
    finally:
        if socket_path.is_socket():
            subprocess.run(
                (str(dtach), "-p", str(socket_path)),
                input=b"\x03",
                check=False,
                capture_output=True,
            )
        if endpoint.poll() is None:
            endpoint.detach()
        for pid, grouped in (
            (original_pgrp, True),
            (original_master, False),
        ):
            if pid is None:
                continue
            try:
                (os.killpg if grouped else os.kill)(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_force_boundary_allows_conforming_guest_identity_substitution(
    tmp_path: Path,
):
    """Force teardown is bounded, but guest-owned state is not authenticated."""

    (tmp_path / "1.json").write_text("{}")
    socket_path = tmp_path / "1.socket"
    dtach = local_sessions.resolve_dtach_payload()
    original_endpoint = RawPtyProcess.start(
        (
            "/bin/sh",
            "-c",
            local_sessions._START_ATTACHMENT,
            "libresbx-session-start",
            str(tmp_path),
            "1",
            "c-" + "5" * 32,
            local_sessions._WORKLOAD_WRAPPER,
            str(dtach),
            "sleep",
            "30",
        ),
        environment=os.environ,
        terminal=TERMINAL,
    )
    replacement_endpoint = None
    original_pgrp = original_master = None
    try:
        deadline = time.monotonic() + 3
        while not (tmp_path / "1.pgid").is_file():
            assert original_endpoint.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("original dtach identity was not published")
            time.sleep(0.01)
        original = (tmp_path / "1.pgid").read_text().split()
        original_pgrp, original_master = int(original[0]), int(original[2])
        original_endpoint.detach()
        socket_path.unlink()

        replacement_endpoint = RawPtyProcess.start(
            (
                str(dtach),
                "-c",
                str(socket_path),
                "-E",
                "-z",
                "-r",
                "winch",
                "/bin/sh",
                "-c",
                local_sessions._WORKLOAD_WRAPPER,
                "libresbx-workload",
                str(tmp_path),
                "1",
                "/bin/sh",
                "-c",
                "trap 'exit 32' INT; while :; do sleep 1; done",
            ),
            environment=os.environ,
            terminal=TERMINAL,
        )
        deadline = time.monotonic() + 3
        while True:
            replacement = (tmp_path / "1.pgid").read_text().split()
            if int(replacement[0]) != original_pgrp:
                break
            assert replacement_endpoint.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("replacement dtach identity was not published")
            time.sleep(0.01)

        completed = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._TERMINATE_SESSION,
                "libresbx-session-terminate",
                str(tmp_path),
                "1",
                str(dtach),
            ),
            check=False,
            capture_output=True,
            timeout=3,
        )

        assert completed.returncode == 0
        assert (tmp_path / "1.exit").read_text() == "32\n"
        os.killpg(original_pgrp, 0)
    finally:
        if replacement_endpoint is not None and replacement_endpoint.poll() is None:
            replacement_endpoint.detach()
        if original_endpoint.poll() is None:
            original_endpoint.detach()
        for pid, grouped in (
            (original_pgrp, True),
            (original_master, False),
        ):
            if pid is None:
                continue
            try:
                (os.killpg if grouped else os.kill)(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _process_start_time(pid: int) -> int:
    return int(Path(f"/proc/{pid}/stat").read_text().split()[21])


@pytest.mark.parametrize(
    "identity",
    ("", "garbage", "1 2 3", "2 3 4 5 extra"),
)
@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_malformed_termination_identity_never_signals_unrelated_group(
    tmp_path: Path,
    identity: str,
):
    victim = subprocess.Popen(("sleep", "30"), start_new_session=True)
    session_socket = socket.socket(socket.AF_UNIX)
    try:
        (tmp_path / "1.json").write_text("{}")
        session_socket.bind(str(tmp_path / "1.socket"))
        (tmp_path / "1.pgid").write_text(identity + "\n")

        completed = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._TERMINATE_SESSION,
                "libresbx-session-terminate",
                str(tmp_path),
                "1",
                "/bin/true",
            ),
            check=False,
            capture_output=True,
            timeout=2,
        )

        assert completed.returncode == 72
        assert victim.poll() is None
    finally:
        session_socket.close()
        if victim.poll() is None:
            os.killpg(victim.pid, signal.SIGKILL)
            victim.wait()


@pytest.mark.parametrize(
    "identity_kind", ("stale", "cross-session", "symlink-swap")
)
@pytest.mark.skipif(sys.platform != "linux", reason="executes Linux guest session scripts and procfs identity checks on the host")
def test_substituted_termination_identity_never_signals_unrelated_group(
    tmp_path: Path,
    identity_kind: str,
):
    victim = subprocess.Popen(("sleep", "30"), start_new_session=True)
    session_socket = socket.socket(socket.AF_UNIX)
    try:
        (tmp_path / "1.json").write_text("{}")
        session_socket.bind(str(tmp_path / "1.socket"))
        parent = os.getpid()
        identity = (
            f"{victim.pid} {_process_start_time(victim.pid)} "
            f"{parent} {_process_start_time(parent)}\n"
        )
        group = tmp_path / "1.pgid"
        if identity_kind == "stale":
            fields = identity.split()
            fields[1] = str(int(fields[1]) - 1)
            group.write_text(" ".join(fields) + "\n")
        elif identity_kind == "cross-session":
            group.write_text(identity)
        else:
            substituted = tmp_path / "2.pgid"
            substituted.write_text(identity)
            group.symlink_to(substituted)

        completed = subprocess.run(
            (
                "/bin/sh",
                "-c",
                local_sessions._TERMINATE_SESSION,
                "libresbx-session-terminate",
                str(tmp_path),
                "1",
                "/bin/true",
            ),
            check=False,
            capture_output=True,
            timeout=2,
        )

        assert completed.returncode == 72
        assert victim.poll() is None
    finally:
        session_socket.close()
        if victim.poll() is None:
            os.killpg(victim.pid, signal.SIGKILL)
            victim.wait()


def test_acknowledged_completed_sessions_do_not_exhaust_bounded_catalog():
    transport = _FakeTransport(immediate_exit=0)
    tokens = (f"{index:032x}" for index in range(257))
    claims = (f"{index:032x}" for index in range(1, 258))
    provider = LocalDtachSessionProvider(
        transport,
        token=lambda: next(tokens),
        claim_token=lambda: next(claims),
        now=lambda: NOW,
        terminal_client=lambda connection: connection.disconnect(),
    )

    for _index in range(257):
        connection = provider.start_terminal(
            "box", ("true",), TERMINAL, SessionMetadata({})
        )
        provider.acknowledge_reconciled("box", connection.session_id)

    assert provider.list_sessions("box").records == ()


def test_completed_acknowledgement_is_idempotent():
    transport = _FakeTransport(immediate_exit=0)
    provider = _provider(transport, "a" * 32)
    connection = provider.start_terminal(
        "box", ("true",), TERMINAL, SessionMetadata({})
    )

    provider.acknowledge_reconciled("box", connection.session_id)
    provider.acknowledge_reconciled("box", connection.session_id)

    assert provider.list_sessions("box").records == ()


@pytest.mark.parametrize(
    "suffix",
    (
        ".pgid",
        ".pgid.new",
        ".exit.new",
        ".attach-a-" + "1" * 32 + ".ready",
        ".attach-a-" + "1" * 32 + ".ready.new",
    ),
)
def test_real_initialization_rejects_abandoned_attempt_artifacts(
    tmp_path: Path,
    suffix: str,
):
    (tmp_path / f"1{suffix}").write_text("abandoned")

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._INITIALIZE_SESSION,
            "libresbx-session-init",
            str(tmp_path),
            "1",
            "{}",
        ),
        check=False,
        capture_output=True,
    )

    assert completed.returncode == 75
    assert not (tmp_path / "1.json").exists()


def test_real_failed_start_and_acknowledgement_clean_attempt_artifacts_for_reuse(
    tmp_path: Path,
):
    owner = "c-" + "2" * 32
    (tmp_path / "1.json").write_text("{}")
    (tmp_path / "1.json.new").write_text("partial")
    (tmp_path / "1.exit.new").write_text("partial")
    (tmp_path / "1.pgid").write_text("partial")
    (tmp_path / "1.pgid.new").write_text("partial")
    (tmp_path / f"1.attach-{owner}.ready").write_text("partial")
    (tmp_path / f"1.attach-{owner}.ready.new").write_text("partial")
    claim = tmp_path / "1.claim"
    claim.mkdir()
    (claim / "owner").write_text(owner + "\n")

    cleaned = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._CLEAN_FAILED_START,
            "libresbx-session-clean",
            str(tmp_path),
            "1",
            owner,
        ),
        check=False,
        capture_output=True,
    )
    assert cleaned.returncode == 0
    assert not tuple(tmp_path.glob("1*"))

    initialized = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._INITIALIZE_SESSION,
            "libresbx-session-init",
            str(tmp_path),
            "1",
            "{}",
        ),
        check=False,
        capture_output=True,
    )
    assert initialized.returncode == 0
    (tmp_path / "1.exit").write_text("0\n")
    for index in range(3):
        (tmp_path / f"1.attach-a-{index:032x}.ready").write_text("stale")
        (tmp_path / f"1.attach-a-{index:032x}.ready.new").write_text("stale")

    acknowledged = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._ACKNOWLEDGE_SESSION,
            "libresbx-session-acknowledge",
            str(tmp_path),
            "1",
        ),
        check=False,
        capture_output=True,
    )
    assert acknowledged.returncode == 0
    assert not tuple(tmp_path.glob("1*"))

    reused = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._INITIALIZE_SESSION,
            "libresbx-session-init",
            str(tmp_path),
            "1",
            "{}",
        ),
        check=False,
        capture_output=True,
    )
    assert reused.returncode == 0


def test_real_acknowledgement_refuses_unbounded_attempt_artifacts(tmp_path: Path):
    (tmp_path / "1.json").write_text("{}")
    (tmp_path / "1.exit").write_text("0\n")
    for index in range(local_sessions.MAX_SESSION_ATTEMPT_ARTIFACTS + 1):
        (tmp_path / f"1.attach-a-{index:032x}.ready").write_text("stale")

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._ACKNOWLEDGE_SESSION,
            "libresbx-session-acknowledge",
            str(tmp_path),
            "1",
        ),
        check=False,
        capture_output=True,
    )

    assert completed.returncode == 72
    assert (tmp_path / "1.json").is_file()
    assert (tmp_path / "1.exit").is_file()


def test_reconciliation_acknowledges_over_running_transport_before_autostop():
    class RunningTransport(_FakeTransport):
        running = True

        def capture(self, sandbox, command, *, timeout, output_limit):
            if command[3] == "libresbx-session-acknowledge":
                assert self.running
            return super().capture(
                sandbox,
                command,
                timeout=timeout,
                output_limit=output_limit,
            )

    transport = RunningTransport(immediate_exit=0)
    provider = _provider(transport, "a" * 32)
    connection = provider.start_terminal(
        "box", ("true",), TERMINAL, SessionMetadata({})
    )
    events = []
    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda *_args: None,
        worktree_is_clean=lambda *_args: True,
        synchronization_lock=lambda *_args: nullcontext(),
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda *_args: None,
        synchronize_inbound_locked=lambda *_args: None,
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        acquire_workload=lambda *_args: object(),
        acquire_removal_admission=lambda *_args: object(),
        try_acquire_workload_exclusive=lambda *_args: object(),
        acquire_workload_exclusive=lambda *_args: object(),
        removal_is_pending=lambda *_args: False,
        release_lock=lambda *_args: None,
        session_inventory=provider.reconcile_sessions,
        load_session_context=lambda *_args: SessionHostContext(
            sync_required=False, autostop=True
        ),
        mark_session_reconciled=lambda *_args: events.append("reconciled"),
        mark_session_autostopped=lambda *_args: events.append("autostopped"),
        acknowledge_session=provider.acknowledge_reconciled,
        retire_session_context=lambda *_args: events.append("retired"),
    )

    def run(argv, **_kwargs):
        if argv[1] == "stop":
            transport.running = False
            events.append("stopped")
        return subprocess.CompletedProcess(argv, 0, "", "")

    reconcile_detachable_sessions(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert connection.session_id not in {
        record.session_id for record in provider.list_sessions("box").records
    }
    assert events == ["reconciled", "stopped", "autostopped", "retired"]


@pytest.mark.parametrize("acknowledge_fails", (False, True))
def test_managed_autostop_acknowledges_live_transport_before_stop_and_retries(
    acknowledge_fails,
):
    events = []

    class RunningTransport(_FakeTransport):
        running = True

        def capture(self, sandbox, command, *, timeout, output_limit):
            if command[3] == "libresbx-session-acknowledge":
                events.append("ack")
                assert self.running
            return super().capture(
                sandbox,
                command,
                timeout=timeout,
                output_limit=output_limit,
            )

    transport = RunningTransport(
        acknowledge_status=74 if acknowledge_fails else 0
    )
    provider = _provider(transport, "b" * 32)
    connection = provider.start_terminal(
        "box", ("sleep", "1"), TERMINAL, SessionMetadata({})
    )
    context = SessionHostContext(sync_required=False, autostop=True)

    def load_context(*_args):
        return context

    def mark_reconciled(*_args):
        nonlocal context
        events.append("reconciled")
        context = SessionHostContext(
            sync_required=False, autostop=True, reconciled=True
        )

    def mark_autostopped(*_args):
        nonlocal context
        events.append("autostopped")
        context = SessionHostContext(
            sync_required=False,
            autostop=True,
            reconciled=True,
            autostop_completed=True,
        )

    def acknowledge(*args):
        try:
            provider.acknowledge_reconciled(*args)
        except LocalSessionError as error:
            raise InfrastructureFailure("acknowledgement failed") from error

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda *_args: None,
        worktree_is_clean=lambda *_args: True,
        synchronization_lock=lambda *_args: nullcontext(),
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda *_args: None,
        synchronize_inbound_locked=lambda *_args: None,
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        acquire_workload=lambda *_args: object(),
        acquire_removal_admission=lambda *_args: object(),
        try_acquire_workload_exclusive=lambda *_args: object(),
        acquire_workload_exclusive=lambda *_args: object(),
        removal_is_pending=lambda *_args: False,
        release_lock=lambda *_args: None,
        session_inventory=provider.reconcile_sessions,
        load_session_context=load_context,
        list_session_contexts=lambda *_args: (
            ((connection.session_id, context),)
        ),
        mark_session_reconciled=mark_reconciled,
        mark_session_autostopped=mark_autostopped,
        acknowledge_session=acknowledge,
        retire_session_context=lambda *_args: events.append("retired"),
        report_session_pending=lambda *_args: events.append("pending"),
    )

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            )
        raise AssertionError(argv)

    def workload(_recovery):
        provider.terminate_session("box", connection.session_id)
        return 0

    def stop():
        events.append("stop")
        transport.running = False

    _value, result = coordinate_managed_workload(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        workload=workload,
        coordinated_effect=_CoordinatedEffect(stop, consumes_runtime=True),
    )

    if acknowledge_fails:
        assert result.more_pending is True
        assert events == ["reconciled", "ack", "pending"]
        assert context.reconciled and not context.autostop_completed
        assert provider.reconcile_sessions("box").work_items[0].state is (
            ReconciliationState.PENDING
        )

        transport.acknowledge_status = 0
        retry = reconcile_detachable_sessions(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            hooks=hooks,
            coordinated_effect=_CoordinatedEffect(
                stop, consumes_runtime=True
            ),
        )
        assert retry.more_pending is False
        assert events == [
            "reconciled",
            "ack",
            "pending",
            "ack",
            "stop",
            "autostopped",
            "retired",
        ]
    else:
        assert result.more_pending is False
        assert events == [
            "reconciled",
            "ack",
            "stop",
            "autostopped",
            "retired",
        ]


def test_257th_live_or_pending_session_is_rejected_before_creation():
    transport = _FakeTransport()
    tokens = (f"{index:032x}" for index in range(257))
    provider = LocalDtachSessionProvider(
        transport,
        token=lambda: next(tokens),
        claim_token=lambda: "1" * 32,
        now=lambda: NOW,
        terminal_client=lambda connection: connection.disconnect(),
    )
    for _index in range(256):
        provider.start_terminal(
            "box", ("sleep", "1"), TERMINAL, SessionMetadata({})
        )

    with pytest.raises(LocalSessionError, match="256 live or pending"):
        provider.start_terminal(
            "box", ("sleep", "1"), TERMINAL, SessionMetadata({})
        )

    assert len(transport.sessions) == 256


def test_simultaneous_empty_catalog_starts_retry_busy_admission():
    transport = _FakeTransport(busy_initializations=1)
    first = _provider(transport, "1" * 32)
    second = _provider(transport, "2" * 32)

    with ThreadPoolExecutor(max_workers=2) as executor:
        connections = tuple(
            executor.map(
                lambda provider: provider.start_terminal(
                    "box", ("true",), TERMINAL, SessionMetadata({})
                ),
                (first, second),
            )
        )

    assert len({connection.session_id for connection in connections}) == 2
    assert len(transport.sessions) == 2


def _gated_state_mkdir_environment(tmp_path, state):
    real_mkdir = shutil.which("mkdir")
    assert real_mkdir is not None and os.path.isabs(real_mkdir)
    shim_directory = tmp_path / "mkdir-shim"
    shim_directory.mkdir()
    gate_directory = tmp_path / "mkdir-gate"
    gate_directory.mkdir()
    shim = shim_directory / "mkdir"
    shim.write_text(
        "#!/bin/sh\n"
        "if test \"$#\" -eq 1 && test \"$1\" = \"$GATED_STATE\"; then\n"
        "    : >\"$MKDIR_GATE/ready.$$\" || exit 97\n"
        "    while :; do\n"
        "        count=0\n"
        "        for ready in \"$MKDIR_GATE\"/ready.*; do\n"
        "            test -f \"$ready\" || continue\n"
        "            count=$((count + 1))\n"
        "        done\n"
        "        test \"$count\" -ge 2 && break\n"
        "        sleep 0.01\n"
        "    done\n"
        "fi\n"
        "exec \"$REAL_MKDIR\" \"$@\"\n"
    )
    shim.chmod(0o700)
    return {
        **os.environ,
        "PATH": f"{shim_directory}:{os.environ.get('PATH', '')}",
        "GATED_STATE": str(state),
        "MKDIR_GATE": str(gate_directory),
        "REAL_MKDIR": real_mkdir,
    }


def test_real_initializer_converges_absent_state_and_allocates_unique_ids(
    tmp_path,
):
    state = tmp_path / "sessions"
    initializer_environment = _gated_state_mkdir_environment(tmp_path, state)

    class ShellInitializeTransport(_FakeTransport):
        def __init__(self):
            super().__init__()
            self.initializations = []

        def capture(self, sandbox, command, *, timeout, output_limit):
            command = tuple(command)
            if command[3] != "libresbx-session-init":
                return super().capture(
                    sandbox,
                    command,
                    timeout=timeout,
                    output_limit=output_limit,
                )
            self.captures.append((sandbox, command, output_limit))
            self.capture_options.append((command[3], timeout, output_limit))
            guest_command = (*command[:4], str(state), *command[5:])
            completed = subprocess.run(
                guest_command,
                check=False,
                capture_output=True,
                env=initializer_environment,
                timeout=3,
            )
            self.initializations.append((command[5], completed.returncode))
            if completed.returncode == 0:
                self.sessions[(sandbox, command[5])] = _FakeSession(
                    command[6].encode()
                )
            return subprocess.CompletedProcess(
                command,
                completed.returncode,
                completed.stdout,
                completed.stderr,
            )

    transport = ShellInitializeTransport()
    providers = (_provider(transport), _provider(transport))

    with ThreadPoolExecutor(max_workers=2) as executor:
        connections = tuple(
            executor.map(
                lambda provider: provider.start_terminal(
                    "box", ("/bin/bash",), TERMINAL, SessionMetadata({})
                ),
                providers,
            )
        )

    assert {connection.session_id.value for connection in connections} == {
        "1",
        "2",
    }
    assert ("1", 0) in transport.initializations
    assert ("1", 75) in transport.initializations
    assert all(status != 76 for _session_id, status in transport.initializations)
    assert (state / "1.json").is_file()
    assert (state / "2.json").is_file()

    admission = state / ".admission"
    admission.mkdir()
    contended = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._INITIALIZE_SESSION,
            "libresbx-session-init",
            str(state),
            "3",
            '{"session_id":"3"}',
        ),
        check=False,
        capture_output=True,
        env=initializer_environment,
        timeout=3,
    )
    assert contended.returncode == 78
    admission.rmdir()

    assert not (state / ".admission").exists()
    assert not (state / "3.json").exists()
    assert not tuple(state.glob("*.json.new"))

    mutation_root = tmp_path / "old-initializer"
    mutation_root.mkdir()
    mutated_state = mutation_root / "sessions"
    mutated_environment = _gated_state_mkdir_environment(
        mutation_root,
        mutated_state,
    )
    current_prefix = """if ! mkdir "$state" 2>/dev/null; then
    test -d "$state" && test ! -L "$state" || exit 76
fi"""
    former_prefix = """if test -e "$state"; then
    test -d "$state" && test ! -L "$state" || exit 76
else
    mkdir "$state" || exit 76
fi"""
    assert local_sessions._INITIALIZE_SESSION.count(current_prefix) == 1
    mutated_initializer = local_sessions._INITIALIZE_SESSION.replace(
        current_prefix,
        former_prefix,
    )

    def initialize():
        return subprocess.run(
            (
                "/bin/sh",
                "-c",
                mutated_initializer,
                "libresbx-session-init",
                str(mutated_state),
                "bash",
                '{"session_id":"bash"}',
            ),
            check=False,
            capture_output=True,
            env=mutated_environment,
            timeout=3,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(executor.map(lambda _index: initialize(), range(2)))

    assert sorted(result.returncode for result in results) == [0, 76]


@pytest.mark.parametrize("state_kind", ("file", "symlink"))
def test_real_initializer_rejects_non_directory_or_symlink_state(
    tmp_path,
    state_kind,
):
    state = tmp_path / "sessions"
    if state_kind == "file":
        state.write_text("not a directory")
    else:
        target = tmp_path / "target"
        target.mkdir()
        state.symlink_to(target, target_is_directory=True)

    completed = subprocess.run(
        (
            "/bin/sh",
            "-c",
            local_sessions._INITIALIZE_SESSION,
            "libresbx-session-init",
            str(state),
            "bash",
            '{"session_id":"bash"}',
        ),
        check=False,
        capture_output=True,
        timeout=3,
    )

    assert completed.returncode == 76
    assert not (tmp_path / "target" / "bash.json").exists()


def test_partial_acknowledgement_leaves_metadata_as_uncertain_evidence():
    transport = _FakeTransport(
        immediate_exit=0, partial_acknowledge=True
    )
    provider = _provider(transport, "e" * 32)
    connection = provider.start_terminal(
        "box", ("true",), TERMINAL, SessionMetadata({})
    )

    with pytest.raises(LocalSessionError):
        provider.acknowledge_reconciled("box", connection.session_id)

    item = provider.reconcile_sessions("box").work_items[0]
    assert item.state is ReconciliationState.UNCERTAIN
    assert (item.uncertainty is not None)


def test_hostile_terminal_record_refuses_acknowledgement_without_deletion():
    transport = _FakeTransport(immediate_exit=0, acknowledge_status=72)
    provider = _provider(transport, "f" * 32)
    connection = provider.start_terminal(
        "box", ("true",), TERMINAL, SessionMetadata({})
    )

    with pytest.raises(LocalSessionError):
        provider.acknowledge_reconciled("box", connection.session_id)

    assert connection.session_id in {
        record.session_id for record in provider.list_sessions("box").records
    }


@pytest.mark.parametrize(
    ("chunks", "forwarded", "detached"),
    [
        ([b"ordinary"], b"ordinary", False),
        ([b"\x03\x1a\x16\x1b[A"], b"\x03\x1a\x16\x1b[A", False),
        ([b"\x10", b"x"], b"\x10x", False),
        ([b"\x10"], b"\x10", False),
        ([b"\x10", b"\x10", b"x"], b"\x10\x10x", False),
        ([b"before\x10", b"\x11after"], b"before", True),
        ([DETACH_SEQUENCE], b"", True),
    ],
)
def test_detach_input_consumes_only_complete_ctrl_p_ctrl_q(
    chunks,
    forwarded,
    detached,
):
    parser = DetachInput()
    output = bytearray()
    observed_detach = False
    for chunk in chunks:
        result = parser.feed(chunk)
        output.extend(result.data)
        observed_detach = observed_detach or result.detached
    output.extend(parser.finish())

    assert bytes(output) == forwarded
    assert observed_detach is detached


def test_ctrl_p_ctrl_q_detaches_after_a_representative_human_delay():
    now = [10.0]
    parser = DetachInput(clock=lambda: now[0])

    assert parser.feed(b"\x10") == local_sessions.DetachInputResult(b"", False)
    now[0] += 0.2
    assert parser.feed(b"\x11") == local_sessions.DetachInputResult(b"", True)


def test_expired_ctrl_p_and_following_bytes_pass_through_unchanged():
    now = [10.0]
    parser = DetachInput(clock=lambda: now[0])

    assert parser.feed(b"\x10") == local_sessions.DetachInputResult(b"", False)
    assert parser.flush_expired() == b""
    now[0] += local_sessions.DETACH_PREFIX_TIMEOUT + 0.001
    assert parser.feed(b"\x11ordinary") == local_sessions.DetachInputResult(
        b"\x10\x11ordinary",
        False,
    )


def _spawn_relay_worker(
    tmp_path,
    host_slave,
    *,
    early_continue=False,
    failure_mode=None,
    preserve_master=False,
):
    if sys.platform != "linux":
        pytest.skip("relay fixture executes the Linux guest dtach binary locally")
    local_sessions.fcntl.ioctl(
        host_slave,
        termios.TIOCSWINSZ,
        local_sessions._terminal_size_payload(TERMINAL),
    )
    ready = tmp_path / "relay-ready"
    attachment_pid = tmp_path / "attachment.pid"
    master_pid = tmp_path / "master.pid"
    suspend_window = tmp_path / "suspend-window"
    suspend_release = tmp_path / "suspend-release"
    failure_window = tmp_path / "failure-window"
    failure_release = tmp_path / "failure-release"
    attachment = "import signal; signal.pause()"
    mask_setup = ""
    if early_continue:
        mask_setup = (
            "real_sigpending=signal.sigpending\n"
            "def synchronized_pending():\n"
            " result=real_sigpending()\n"
            f" if not pathlib.Path({str(suspend_window)!r}).exists():\n"
            f"  pathlib.Path({str(suspend_window)!r}).write_text("
            "'cont' if signal.SIGCONT in result else 'empty')\n"
            f"  release=pathlib.Path({str(suspend_release)!r})\n"
            "  while not release.exists(): time.sleep(0.005)\n"
            " return result\n"
            "signal.sigpending=synchronized_pending\n"
        )
    resize_method = (
        " def resize(self, terminal): self._endpoint.resize(terminal)\n"
    )
    disconnect_method = (
        " def disconnect(self):\n"
        "  self.reason='disconnect'; self._endpoint.detach(); "
        "return TerminalConnectionOutcome.detached()\n"
    )
    if failure_mode == "resize":
        resize_method = (
            " def resize(self, terminal):\n"
            f"  pathlib.Path({str(failure_window)!r}).write_text('resize')\n"
            f"  release=pathlib.Path({str(failure_release)!r})\n"
            "  while not release.exists(): time.sleep(0.005)\n"
            "  raise OSError('injected resize failure')\n"
        )
    elif failure_mode == "disconnect":
        disconnect_method = (
            " def disconnect(self):\n"
            "  self.reason='disconnect'; self._endpoint.detach()\n"
            f"  pathlib.Path({str(failure_window)!r}).write_text('disconnect')\n"
            f"  release=pathlib.Path({str(failure_release)!r})\n"
            "  while not release.exists(): time.sleep(0.005)\n"
            "  raise OSError('injected disconnect failure')\n"
        )
    master_cleanup = (
        " if master.poll() is None: master.terminate()\n"
        " master.wait()\n"
    )
    if preserve_master:
        master_cleanup = ""
    worker = (
        "import os, pathlib, signal, subprocess, sys, time\n"
        "from libresbx.local_sessions import RawPtyProcess, relay_local_terminal\n"
        "from libresbx.sessions import TerminalConnectionOutcome, TerminalSpec\n"
        "fd=int(sys.argv[1])\n"
        "master=subprocess.Popen((sys.executable, '-c', "
        "'import signal; signal.pause()'), stdin=subprocess.DEVNULL, "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
        "start_new_session=True)\n"
        f"pathlib.Path({str(master_pid)!r}).write_text(str(master.pid))\n"
        f"child={attachment!r}\n"
        "endpoint=RawPtyProcess.start((sys.executable, '-c', child), "
        "environment=dict(os.environ), terminal=TerminalSpec(24, 80, 'xterm'))\n"
        f"pathlib.Path({str(attachment_pid)!r}).write_text("
        "str(endpoint._process.pid))\n"
        f"{mask_setup}"
        "class Connection:\n"
        " def __init__(self): self._endpoint=endpoint; self.reason='running'\n"
        f"{resize_method}"
        " def write(self, data): self._endpoint.write(data)\n"
        " def read(self, maximum): return self._endpoint.read(maximum)\n"
        f"{disconnect_method}"
        " def _finished_outcome(self):\n"
        "  self.reason='finished'; self._endpoint.wait(); "
        "self._endpoint.close_after_exit(); "
        "return TerminalConnectionOutcome.detached()\n"
        " def _lost_outcome(self):\n"
        "  self.reason='lost'; self._endpoint.detach(); "
        "return TerminalConnectionOutcome.detached()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ready')\n"
        "output=os.dup(2)\n"
        "connection=Connection()\n"
        "try:\n"
        " outcome=relay_local_terminal(connection, input_fd=fd, output_fd=output)\n"
        "finally:\n"
        " os.close(output)\n"
        f"{master_cleanup}"
    )
    process = subprocess.Popen(
        (sys.executable, "-c", worker, str(host_slave)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        pass_fds=(host_slave,),
        preexec_fn=os.setpgrp,
        env={**os.environ, "PYTHONPATH": "src"},
    )
    return (
        process,
        ready,
        attachment_pid,
        master_pid,
        suspend_window,
        suspend_release,
        failure_window,
        failure_release,
    )


def _process_is_live(pid):
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return "\nState:\tZ" not in status


def _cleanup_relay_process(process, *pid_paths):
    if process.poll() is None:
        os.kill(process.pid, signal.SIGCONT)
        process.kill()
        process.wait()
    for pid_path in pid_paths:
        if not pid_path.exists():
            continue
        pid = int(pid_path.read_text())
        if _process_is_live(pid):
            try:
                os.kill(pid, signal.SIGCONT)
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 3
        while _process_is_live(pid):
            if time.monotonic() >= deadline:
                pytest.fail(f"relay helper {pid} was not reaped")
            time.sleep(0.01)


def _wait_for_relay_raw(process, ready, host_slave, original_mode):
    deadline = time.monotonic() + 3
    while not ready.exists() or termios.tcgetattr(host_slave) == original_mode:
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            pytest.fail(
                f"local terminal relay exited early: {stdout=!r} {stderr=!r}"
            )
        if time.monotonic() >= deadline:
            pytest.fail("local terminal relay did not enter raw mode")
        time.sleep(0.01)


def test_relay_detaches_on_delayed_sequence_without_stopping_master(tmp_path):
    host_master, host_slave = os.openpty()
    original_mode = termios.tcgetattr(host_slave)
    (
        process,
        ready,
        attachment_pid_path,
        master_pid_path,
        _suspend_window,
        _suspend_release,
        _failure_window,
        _failure_release,
    ) = _spawn_relay_worker(
        tmp_path,
        host_slave,
        preserve_master=True,
    )
    try:
        _wait_for_relay_raw(process, ready, host_slave, original_mode)
        attachment_pid = int(attachment_pid_path.read_text())
        master_pid = int(master_pid_path.read_text())

        os.write(host_master, DETACH_SEQUENCE[:1])
        time.sleep(0.2)
        assert process.poll() is None
        assert _process_is_live(master_pid)
        os.write(host_master, DETACH_SEQUENCE[1:])
        stdout, stderr = process.communicate(timeout=5)

        assert process.returncode == 0
        assert stdout == ""
        assert stderr == ""
        assert termios.tcgetattr(host_slave) == original_mode
        assert not _process_is_live(attachment_pid)
        assert _process_is_live(master_pid)
    finally:
        _cleanup_relay_process(
            process,
            attachment_pid_path,
            master_pid_path,
        )
        termios.tcsetattr(host_slave, termios.TCSANOW, original_mode)
        os.close(host_master)
        os.close(host_slave)


@pytest.mark.parametrize(
    "received",
    [signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGQUIT],
)
def test_relay_terminating_signal_detaches_only_client_and_restores_state(
    tmp_path,
    received,
):
    host_master, host_slave = os.openpty()
    original_mode = termios.tcgetattr(host_slave)
    (
        process,
        ready,
        attachment_pid,
        master_pid,
        _suspend_window,
        _suspend_release,
        _failure_window,
        _failure_release,
    ) = (
        _spawn_relay_worker(tmp_path, host_slave)
    )
    try:
        _wait_for_relay_raw(process, ready, host_slave, original_mode)
        os.kill(process.pid, received)
        stdout, stderr = process.communicate(timeout=5)

        assert process.returncode == -received
        assert stdout == ""
        assert stderr == ""
        assert termios.tcgetattr(host_slave) == original_mode
        assert _process_is_live(int(master_pid.read_text()))
    finally:
        _cleanup_relay_process(process, attachment_pid, master_pid)
        os.close(host_master)
        os.close(host_slave)


@pytest.mark.parametrize("failure_mode", ["resize", "disconnect"])
def test_relay_terminating_signal_wins_over_cleanup_failure(
    tmp_path,
    failure_mode,
):
    host_master, host_slave = os.openpty()
    original_mode = termios.tcgetattr(host_slave)
    (
        process,
        ready,
        attachment_pid_path,
        master_pid_path,
        _suspend_window,
        _suspend_release,
        failure_window,
        failure_release,
    ) = _spawn_relay_worker(
        tmp_path,
        host_slave,
        failure_mode=failure_mode,
    )
    try:
        _wait_for_relay_raw(process, ready, host_slave, original_mode)
        if failure_mode == "resize":
            deadline = time.monotonic() + 3
            while not failure_window.exists():
                assert process.poll() is None
                if time.monotonic() >= deadline:
                    pytest.fail("initial resize did not enter failure window")
                time.sleep(0.005)
            os.kill(process.pid, signal.SIGTERM)
        else:
            os.kill(process.pid, signal.SIGTERM)
            deadline = time.monotonic() + 3
            while not failure_window.exists():
                assert process.poll() is None
                if time.monotonic() >= deadline:
                    pytest.fail("disconnect did not enter failure window")
                time.sleep(0.005)
        failure_release.write_text("raise injected failure")
        stdout, stderr = process.communicate(timeout=5)
        attachment_pid = int(attachment_pid_path.read_text())
        master_pid = int(master_pid_path.read_text())

        assert process.returncode == -signal.SIGTERM
        assert stdout == ""
        assert stderr == ""
        assert termios.tcgetattr(host_slave) == original_mode
        assert not _process_is_live(attachment_pid)
        assert _process_is_live(master_pid)
    finally:
        _cleanup_relay_process(
            process,
            attachment_pid_path,
            master_pid_path,
        )
        termios.tcsetattr(host_slave, termios.TCSANOW, original_mode)
        os.close(host_master)
        os.close(host_slave)


def test_relay_coordinates_suspend_resume_without_stopping_master(tmp_path):
    host_master, host_slave = os.openpty()
    original_mode = termios.tcgetattr(host_slave)
    (
        process,
        ready,
        attachment_pid_path,
        master_pid_path,
        _suspend_window,
        _suspend_release,
        _failure_window,
        _failure_release,
    ) = (
        _spawn_relay_worker(tmp_path, host_slave)
    )
    try:
        _wait_for_relay_raw(process, ready, host_slave, original_mode)
        deadline = time.monotonic() + 3
        while not attachment_pid_path.exists() or not master_pid_path.exists():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("relay subprocesses did not become ready")
            time.sleep(0.01)
        attachment_pid = int(attachment_pid_path.read_text())
        master_pid = int(master_pid_path.read_text())
        os.kill(process.pid, signal.SIGTSTP)
        stopped_status = 0
        deadline = time.monotonic() + 3
        while not os.WIFSTOPPED(stopped_status):
            waited, stopped_status = os.waitpid(
                process.pid, os.WNOHANG | os.WUNTRACED
            )
            if waited == 0:
                if time.monotonic() >= deadline:
                    pytest.fail("local terminal relay did not suspend")
                time.sleep(0.01)

        assert os.WSTOPSIG(stopped_status) == signal.SIGTSTP
        assert termios.tcgetattr(host_slave) == original_mode
        assert "\nState:\tT" in Path(f"/proc/{attachment_pid}/status").read_text()
        assert "\nState:\tT" not in Path(f"/proc/{master_pid}/status").read_text()

        os.kill(process.pid, signal.SIGCONT)
        deadline = time.monotonic() + 3
        while "\nState:\tT" in Path(f"/proc/{attachment_pid}/status").read_text():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("attachment client did not resume")
            time.sleep(0.01)
        os.kill(process.pid, signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=5)

        assert process.returncode == -signal.SIGTERM
        assert stdout == ""
        assert stderr == ""
        assert termios.tcgetattr(host_slave) == original_mode
        assert _process_is_live(master_pid)
    finally:
        _cleanup_relay_process(
            process,
            attachment_pid_path,
            master_pid_path,
        )
        termios.tcsetattr(host_slave, termios.TCSANOW, original_mode)
        os.close(host_master)
        os.close(host_slave)


def test_relay_early_sigcont_cancels_suspend_without_lost_wakeup(tmp_path):
    host_master, host_slave = os.openpty()
    original_mode = termios.tcgetattr(host_slave)
    (
        process,
        ready,
        attachment_pid_path,
        master_pid_path,
        suspend_window,
        suspend_release,
        _failure_window,
        _failure_release,
    ) = _spawn_relay_worker(
        tmp_path,
        host_slave,
        early_continue=True,
    )
    try:
        _wait_for_relay_raw(process, ready, host_slave, original_mode)
        deadline = time.monotonic() + 3
        while not attachment_pid_path.exists() or not master_pid_path.exists():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("relay subprocesses did not become ready")
            time.sleep(0.01)
        attachment_pid = int(attachment_pid_path.read_text())
        master_pid = int(master_pid_path.read_text())

        os.kill(process.pid, signal.SIGTSTP)
        while not suspend_window.exists():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("relay did not enter the blocked-CONT window")
            time.sleep(0.005)
        assert suspend_window.read_text() == "empty"
        os.kill(process.pid, signal.SIGCONT)
        suspend_release.write_text("continue pending")

        deadline = time.monotonic() + 3
        while (
            termios.tcgetattr(host_slave) == original_mode
            or "\nState:\tT"
            in Path(f"/proc/{attachment_pid}/status").read_text()
        ):
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("early SIGCONT did not cancel suspension")
            time.sleep(0.01)
        waited, _status = os.waitpid(
            process.pid,
            os.WNOHANG | os.WUNTRACED,
        )
        assert waited == 0
        assert _process_is_live(master_pid)

        os.kill(process.pid, signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == -signal.SIGTERM
        assert stdout == ""
        assert stderr == ""
        assert termios.tcgetattr(host_slave) == original_mode
    finally:
        _cleanup_relay_process(
            process,
            attachment_pid_path,
            master_pid_path,
        )
        termios.tcsetattr(host_slave, termios.TCSANOW, original_mode)
        os.close(host_master)
        os.close(host_slave)


def test_relay_fixture_reaps_separate_helpers_after_worker_crash(tmp_path):
    host_master, host_slave = os.openpty()
    original_mode = termios.tcgetattr(host_slave)
    (
        process,
        ready,
        attachment_pid_path,
        master_pid_path,
        _suspend_window,
        _suspend_release,
        _failure_window,
        _failure_release,
    ) = _spawn_relay_worker(tmp_path, host_slave)
    try:
        _wait_for_relay_raw(process, ready, host_slave, original_mode)
        attachment_pid = int(attachment_pid_path.read_text())
        master_pid = int(master_pid_path.read_text())
        process.kill()
        process.wait()
        assert _process_is_live(master_pid)

        _cleanup_relay_process(
            process,
            attachment_pid_path,
            master_pid_path,
        )

        assert not _process_is_live(attachment_pid)
        assert not _process_is_live(master_pid)
    finally:
        _cleanup_relay_process(
            process,
            attachment_pid_path,
            master_pid_path,
        )
        termios.tcsetattr(host_slave, termios.TCSANOW, original_mode)
        os.close(host_master)
        os.close(host_slave)


def _read_pty_line(endpoint: RawPtyProcess, timeout: float = 3.0) -> bytes:
    deadline = time.monotonic() + timeout
    captured = bytearray()
    while time.monotonic() < deadline:
        chunk = endpoint.read(4096)
        captured.extend(chunk)
        if b"\n" in captured:
            return bytes(captured)
    pytest.fail("PTY child did not produce a complete line")


def test_raw_pty_preserves_ctrl_c_as_data_and_forwards_resize_sigwinch():
    child = (
        "import json, os, signal, tty; "
        "tty.setraw(0); "
        "\ndef size():\n"
        " value=os.get_terminal_size(0); return [value.lines, value.columns]\n"
        "print(json.dumps(['ready', *size()]), flush=True); "
        "\ndef resized(*_):\n"
        " print(json.dumps(['resized', *size()]), flush=True)\n"
        "signal.signal(signal.SIGWINCH, resized); "
        "data=os.read(0, 3); "
        "print(json.dumps(['data', data.hex()]), flush=True)"
    )
    endpoint = RawPtyProcess.start(
        (sys.executable, "-c", child),
        environment=dict(os.environ),
        terminal=TerminalSpec(20, 60, "xterm"),
    )
    try:
        ready = json.loads(_read_pty_line(endpoint).decode().strip())
        assert ready == ["ready", 20, 60]
        endpoint.resize(TerminalSpec(42, 120, "xterm"))
        resized = json.loads(_read_pty_line(endpoint).decode().strip())
        assert resized == ["resized", 42, 120]
        endpoint.write(b"\x03pq")
        data = json.loads(_read_pty_line(endpoint).decode().strip())
        assert data == ["data", "037071"]
        assert endpoint.wait(timeout=3) == 0
    finally:
        if endpoint.poll() is None:
            endpoint.detach()
        else:
            endpoint.close_after_exit()


def test_microsandbox_transport_uses_only_fixed_exact_host_argv(monkeypatch):
    calls = []

    def run_bounded(argv, *, timeout, output_limit, environment):
        calls.append((tuple(argv), timeout, output_limit, environment))
        return subprocess.CompletedProcess(tuple(argv), 0, b"", b"")

    transport = MicrosandboxSessionTransport(
        "/trusted/msb",
        {"MSB_HOME": "/trusted/state"},
        run_bounded=run_bounded,
    )
    guest = ("/bin/sh", "-c", "printf '%s' \"$1\"", "fixed", "guest-value")

    transport.capture(
        "sandbox-from-host-inventory",
        guest,
        timeout=2,
        output_limit=123,
    )

    assert calls == [
        (
            (
                "/trusted/msb",
                "exec",
                "--no-tty",
                "--quiet",
                "--stream",
                "sandbox-from-host-inventory",
                "--",
                *guest,
            ),
            2,
            123,
            {"MSB_HOME": "/trusted/state"},
        )
    ]

    transport.copy_to_guest(
        "sandbox-from-host-inventory",
        "/trusted/package/libresbx/vendor/dtach/dtach",
        local_sessions.GUEST_DTACH_DIRECTORY
        + "/.dtach-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.stage",
        timeout=30,
        output_limit=4096,
    )
    assert calls[-1] == (
        (
            "/trusted/msb",
            "copy",
            "/trusted/package/libresbx/vendor/dtach/dtach",
            "sandbox-from-host-inventory:"
            + local_sessions.GUEST_DTACH_DIRECTORY
            + "/.dtach-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.stage",
        ),
        30,
        4096,
        {"MSB_HOME": "/trusted/state"},
    )

    class Endpoint:
        pass

    opened = []

    def start(argv, *, environment, terminal, popen):
        opened.append((tuple(argv), environment, terminal, popen))
        return Endpoint()

    monkeypatch.setattr(RawPtyProcess, "start", staticmethod(start))
    assert transport.open_terminal(
        "sandbox-from-host-inventory",
        guest,
        TerminalSpec(30, 90, "screen-256color"),
    ).__class__ is Endpoint
    assert opened[0][0] == (
        "/trusted/msb",
        "exec",
        "--quiet",
        "--tty",
        "--env",
        "TERM=screen-256color",
        "sandbox-from-host-inventory",
        "--",
        *guest,
    )


def test_detachable_session_guidance_omits_helper_implementation():
    readme = " ".join(
        (Path(__file__).parents[2] / "README.md").read_text().split()
    )
    manual = " ".join(
        (Path(__file__).parents[2] / "sbx.1").read_text().split()
    )

    assert "dtach" not in manual.casefold()
    assert "packaged fallback" not in manual.casefold()
    assert "--detachable" in manual
    assert "Ctrl-P Ctrl-Q" in manual
    assert "--detachable" in readme
    assert "no historical output while disconnected" in readme


def test_bounded_transport_runner_uses_the_selected_host_environment():
    completed = local_sessions._bounded_run(
        (
            sys.executable,
            "-c",
            "import os; print(os.environ.get('LOCAL_SESSION_MARKER', 'missing'))",
        ),
        timeout=2,
        output_limit=1024,
        environment={"LOCAL_SESSION_MARKER": "selected"},
    )

    assert completed.returncode == 0
    assert completed.stdout == b"selected\n"


def test_inventory_budget_preserves_frames_for_other_sessions(tmp_path):
    for index in range(1, 22):
        (tmp_path / f"{index}.json").write_bytes(b"x" * local_sessions.SESSION_ARTIFACT_LIMIT)
        (tmp_path / f"{index}.exit").write_bytes(b"3" * 10000)
    (tmp_path / "22.json").write_bytes(b"bad\0value")
    (tmp_path / "23.json").write_bytes(b"last")
    response = subprocess.run(
        ("/bin/sh", "-c", local_sessions._LIST_SESSIONS, "list", str(tmp_path)),
        capture_output=True, check=True,
    )
    assert len(response.stdout) <= MAX_SESSION_RESPONSE_BYTES
    fields = response.stdout.split(b"\0")
    assert len(fields) == 23 * 6 + 1
    assert fields[fields.index(b"23") + 1] == b"last"
    assert b"33333" in fields


def test_deep_session_metadata_is_uncertain_instead_of_crashing():
    provider = _provider(_FakeTransport())
    raw = b"[" * 6000 + b"]" * 6000
    record = provider._parse_record("box", [b"1", raw, b"0", b"0", b"0", b""])
    assert record.liveness is SessionLiveness.UNCERTAIN
    assert record.uncertainty.reason is SessionUncertaintyReason.MALFORMED_STATE
