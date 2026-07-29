"""Local dtach adapter, hostile guest state, and raw terminal boundaries."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest

import libresbx.local_sessions as local_sessions
from libresbx.local_sessions import (
    DETACH_SEQUENCE,
    DetachInput,
    LocalDtachSessionProvider,
    LocalSessionError,
    MicrosandboxSessionTransport,
    RawPtyProcess,
    local_socket_path,
)
from libresbx.sessions import (
    MAX_SESSION_RESPONSE_BYTES,
    ReconciliationState,
    SessionAttachConflict,
    SessionAttachment,
    SessionContractError,
    SessionId,
    SessionLiveness,
    SessionMetadata,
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
    attached: bool = False
    claimed: bool = True
    exit_status: bytes | None = None


class _FakeEndpoint:
    def __init__(self, session: _FakeSession) -> None:
        self.session = session
        self.writes: list[bytes] = []
        self.resizes: list[TerminalSpec] = []
        self.closed = False

    def fileno(self) -> int:
        return -1

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def read(self, maximum_bytes):
        return b""

    def write(self, data):
        self.writes.append(data)

    def resize(self, terminal):
        self.resizes.append(terminal)

    def detach(self):
        self.closed = True
        self.session.attached = False
        self.session.claimed = False

    def close_after_exit(self):
        self.closed = True


class _FakeTransport:
    """Execute the fixed transport protocol without a real ``msb`` binary."""

    def __init__(self, *, dtach: bool = True) -> None:
        self.dtach = dtach
        self.sessions: dict[tuple[str, str], _FakeSession] = {}
        self.captures: list[tuple[str, tuple[str, ...], int]] = []
        self.terminals: list[tuple[str, tuple[str, ...], _FakeEndpoint]] = []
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
        if self.override is not None:
            return self.override
        label = command[3]
        if label == "libresbx-dtach-probe":
            return self._completed(command, 0 if self.dtach else 69)
        if label == "libresbx-session-init":
            session_id, document = command[5], command[6].encode()
            key = (sandbox, session_id)
            if key in self.sessions:
                return self._completed(command, 75)
            self.sessions[key] = _FakeSession(document)
            return self._completed(command)
        if label == "libresbx-session-list":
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
        if label == "libresbx-session-claim":
            key = (sandbox, command[5])
            session = self.sessions.get(key)
            if session is None:
                return self._completed(command, 70)
            if session.exit_status is not None:
                return self._completed(command, 71)
            if not session.socket:
                return self._completed(command, 72)
            if session.attached or session.claimed:
                return self._completed(command, 73)
            session.claimed = True
            return self._completed(command)
        if label == "libresbx-session-release":
            session = self.sessions.get((sandbox, command[5]))
            if session is not None:
                session.claimed = False
            return self._completed(command)
        if label == "libresbx-session-clean":
            self.sessions.pop((sandbox, command[5]), None)
            return self._completed(command)
        if label == "libresbx-session-terminate":
            session = self.sessions.get((sandbox, command[5]))
            if session is None or not session.socket:
                return self._completed(command, 72)
            session.exit_status = b"130\n"
            session.socket = False
            session.attached = False
            session.claimed = False
            return self._completed(command)
        raise AssertionError(f"unexpected guest command label: {label}")

    def open_terminal(self, sandbox, command, terminal):
        command = tuple(command)
        label = command[3]
        session = self.sessions[(sandbox, command[5])]
        if label == "libresbx-session-start":
            session.socket = True
        elif label != "libresbx-session-attach":
            raise AssertionError(f"unexpected terminal label: {label}")
        session.claimed = True
        session.attached = True
        endpoint = _FakeEndpoint(session)
        endpoint.resize(terminal)
        self.terminals.append((sandbox, command, endpoint))
        return endpoint


def _provider(
    transport: _FakeTransport,
    *tokens: str,
) -> LocalDtachSessionProvider:
    iterator = iter(tokens)
    return LocalDtachSessionProvider(
        transport,
        token=lambda: next(iterator),
        now=lambda: NOW,
        terminal_client=lambda connection: connection.disconnect(),
    )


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

    assert first.disconnect() == TerminalConnectionOutcome.detached()
    assert second.disconnect() == TerminalConnectionOutcome.detached()
    first_attach = provider.attach_terminal("box", first.session_id, TERMINAL)
    assert first_attach.connection is not None
    assert (
        provider.attach_terminal("box", first.session_id, TERMINAL).conflict
        is SessionAttachConflict.ATTACHED
    )
    first_attach.connection.write(b"first-only")
    assert transport.terminals[-1][2].writes == [b"first-only"]

    second_attach = provider.attach_terminal("box", second.session_id, TERMINAL)
    assert second_attach.connection is not None
    second_attach.connection.write(b"second-only")
    assert transport.terminals[-1][2].writes == [b"second-only"]
    assert transport.terminals[-2][2].writes == [b"first-only"]


def test_guest_mkdir_claim_admits_only_one_concurrent_attachment():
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

    assert sum(result.connection is not None for result in results) == 1
    assert [result.conflict for result in results].count(
        SessionAttachConflict.ATTACHED
    ) == 1
    claim_script = next(
        command[2]
        for _sandbox, command, _limit in transport.captures
        if command[3] == "libresbx-session-claim"
    )
    assert 'mkdir "$claim"' in claim_script


def test_start_probes_dtach_before_workload_and_gives_template_guidance():
    transport = _FakeTransport(dtach=False)
    provider = _provider(transport, "0" * 32)

    with pytest.raises(LocalSessionError) as missing:
        provider.start_terminal(
            "box",
            ("should-not-run",),
            TERMINAL,
            SessionMetadata({}),
        )

    assert "trusted LibreSBX template" in str(missing.value)
    assert "does not install guest packages" in str(missing.value)
    assert [command[3] for _sandbox, command, _limit in transport.captures] == [
        "libresbx-dtach-probe"
    ]
    assert transport.terminals == []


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
    assert guest_argv[7:] == command
    assert '"$@"' in guest_argv[2]
    assert 'printf \'%s\\n\' "$code"' in guest_argv[6]
    assert "dtach -c" in guest_argv[2]
    assert "-E -z -r winch" in guest_argv[2]
    document = json.loads(transport.sessions[("box", connection.session_id.value)].document)
    assert document["metadata"] == {"host/path": "../../../../tmp/escape"}
    assert document["command"].startswith("/tool with spaces")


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


def test_safe_session_ids_are_the_only_guest_path_and_selection_input():
    session_id = SessionId("s-" + "f" * 32)
    assert local_socket_path(session_id) == (
        f"{local_sessions.GUEST_SESSION_DIRECTORY}/{session_id}.socket"
    )
    for value in (
        "other",
        "s-" + "f" * 31 + "/",
        "s-" + "f" * 31 + ".",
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
    assert "dtach -p" in terminate[2]
    assert "printf '\\003'" in terminate[2]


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


def test_lone_ctrl_p_flushes_byte_exactly_after_the_short_prefix_timeout():
    now = [10.0]
    parser = DetachInput(clock=lambda: now[0])

    assert parser.feed(b"\x10") == local_sessions.DetachInputResult(b"", False)
    assert parser.flush_expired() == b""
    now[0] += local_sessions.DETACH_PREFIX_TIMEOUT
    assert parser.flush_expired() == b"\x10"
    assert parser.feed(b"\x11") == local_sessions.DetachInputResult(b"\x11", False)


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


def test_supported_image_guidance_requires_explicit_trusted_dtach_capability():
    readme = " ".join(
        (Path(__file__).parents[2] / "README.md").read_text().split()
    )

    assert "require `dtach` 0.9" in readme
    assert "selected guest image" in readme
    assert "never installs packages into an image automatically" in readme
    assert "trusted LibreSBX template" in readme
    assert "omit `--detachable`" in readme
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
