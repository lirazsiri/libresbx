"""Focused contracts for host-owned Codex OAuth state."""

import base64
import fcntl
import hashlib
import json
import threading
import time

import pytest

from libresbx.codex_credentials import (
    CODEX_APP_SERVER_OUTPUT_LIMIT,
    CODEX_APP_SERVER_TIMEOUT_SECONDS,
    CODEX_LOCK_TIMEOUT_SECONDS,
    CODEX_OAUTH_PLACEHOLDER,
    CodexCredentialDependencies,
    CodexCredentialFailure,
    CodexOAuthCredentials,
    CodexOAuthPreflight,
    load_codex_oauth_credentials,
)


ACCESS_SENTINEL = "synthetic-access-must-never-enter-guest-artifacts"
REFRESH_SENTINEL = "synthetic-refresh-must-never-enter-msb"
ID_SENTINEL = "synthetic-id-signature-must-never-enter-msb"
ACCOUNT_ID = "acct-synthetic-123"
LAST_REFRESH = "2099-01-01T00:00:00Z"


def _encoded(value):
    return (
        base64.urlsafe_b64encode(
            json.dumps(value, separators=(",", ":")).encode()
        )
        .rstrip(b"=")
        .decode()
    )


def _id_token(account_id=ACCOUNT_ID):
    return ".".join(
        (
            _encoded({"alg": "none"}),
            _encoded(
                {
                    "https://api.openai.com/auth": {
                        "chatgpt_account_id": account_id,
                        "chatgpt_plan_type": "team",
                        "chatgpt_account_is_fedramp": False,
                    }
                }
            ),
            ID_SENTINEL,
        )
    )


def _access_token(expiry):
    return ".".join(
        (
            _encoded({"alg": "none"}),
            _encoded({"exp": expiry}),
            "synthetic-access-signature",
        )
    )


def _write_auth(path, *, access_token=ACCESS_SENTINEL, account_id=ACCOUNT_ID, **updates):
    tokens = {
        "id_token": _id_token(account_id),
        "access_token": access_token,
        "refresh_token": REFRESH_SENTINEL,
        "account_id": account_id,
    }
    document = {
        "auth_mode": "chatgpt",
        "OPENAI_API_KEY": None,
        "tokens": tokens,
        "last_refresh": LAST_REFRESH,
    }
    document.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document))
    return path


def test_oauth_credentials_keep_only_secret_source_and_guest_safe_facade(tmp_path):
    auth = _write_auth(tmp_path / "auth.json")

    credentials = load_codex_oauth_credentials(str(auth))
    facade = json.loads(credentials.facade_json)
    rendered = credentials.facade_json

    assert credentials.access_token == ACCESS_SENTINEL
    assert credentials.account_id == ACCOUNT_ID
    assert credentials.account_identity == hashlib.sha256(
        ACCOUNT_ID.encode()
    ).hexdigest()
    assert facade["auth_mode"] == "chatgptAuthTokens"
    assert facade["OPENAI_API_KEY"] is None
    assert facade["last_refresh"] == LAST_REFRESH
    assert facade["tokens"]["access_token"] == CODEX_OAUTH_PLACEHOLDER
    assert facade["tokens"]["refresh_token"] == ""
    assert facade["tokens"]["account_id"] == ACCOUNT_ID
    assert ACCESS_SENTINEL not in rendered
    assert REFRESH_SENTINEL not in rendered
    assert ID_SENTINEL not in rendered

    synthetic_payload = facade["tokens"]["id_token"].split(".")[1]
    synthetic_payload += "=" * (-len(synthetic_payload) % 4)
    metadata = json.loads(base64.urlsafe_b64decode(synthetic_payload))
    assert metadata == {
        "https://api.openai.com/auth": {
            "chatgpt_account_id": ACCOUNT_ID,
            "chatgpt_account_is_fedramp": False,
            "chatgpt_plan_type": "team",
        }
    }


def test_credentials_repr_exposes_only_redacted_account_identity(tmp_path):
    credentials = load_codex_oauth_credentials(
        str(_write_auth(tmp_path / "auth.json"))
    )

    rendered = repr(credentials)

    assert credentials.account_identity in rendered
    for value in (ACCOUNT_ID, ACCESS_SENTINEL, REFRESH_SENTINEL, ID_SENTINEL):
        assert value not in rendered


@pytest.mark.parametrize(
    "contents",
    (
        "",
        "not-json",
        "[]",
        '{"auth_mode":"apiKey"}',
        '{"tokens":[]}',
    ),
)
def test_malformed_host_auth_fails_without_echoing_contents(tmp_path, contents):
    auth = tmp_path / "auth.json"
    auth.write_text(contents)

    with pytest.raises(ValueError) as caught:
        load_codex_oauth_credentials(str(auth))

    assert ACCESS_SENTINEL not in str(caught.value)
    assert REFRESH_SENTINEL not in str(caught.value)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("access_token", None),
        ("access_token", ""),
        ("refresh_token", None),
        ("account_id", None),
        ("account_id", ""),
        ("id_token", "not-a-jwt"),
    ),
)
def test_invalid_oauth_token_fields_are_rejected(tmp_path, field, value):
    tokens = {
        "id_token": _id_token(),
        "access_token": ACCESS_SENTINEL,
        "refresh_token": REFRESH_SENTINEL,
        "account_id": ACCOUNT_ID,
    }
    tokens[field] = value
    auth = _write_auth(tmp_path / "auth.json", tokens=tokens)

    with pytest.raises(ValueError, match=field):
        load_codex_oauth_credentials(str(auth))


@pytest.mark.parametrize(
    "last_refresh",
    (
        None,
        "",
        0,
        "2099-01-01",
        "2099-13-01T00:00:00Z",
        "synthetic-refresh-must-never-enter-errors",
    ),
)
def test_invalid_last_refresh_is_rejected_without_echoing_value(
    tmp_path, last_refresh
):
    auth = _write_auth(
        tmp_path / "auth.json",
        last_refresh=last_refresh,
    )

    with pytest.raises(ValueError, match="invalid 'last_refresh'") as caught:
        load_codex_oauth_credentials(str(auth))

    assert "synthetic-refresh-must-never-enter-errors" not in str(caught.value)


def test_inconsistent_trusted_account_metadata_is_rejected(tmp_path):
    tokens = {
        "id_token": _id_token("different-account"),
        "access_token": ACCESS_SENTINEL,
        "refresh_token": REFRESH_SENTINEL,
        "account_id": ACCOUNT_ID,
    }

    with pytest.raises(ValueError, match="inconsistent account"):
        load_codex_oauth_credentials(
            str(_write_auth(tmp_path / "auth.json", tokens=tokens))
        )


def test_credentials_are_immutable(tmp_path):
    credentials = load_codex_oauth_credentials(
        str(_write_auth(tmp_path / "auth.json"))
    )

    with pytest.raises(AttributeError):
        credentials.access_token = "changed"

    assert isinstance(credentials, CodexOAuthCredentials)


class FakeAppServerProcess:
    def __init__(self, responses, *, on_account_read=None):
        self.responses = list(responses)
        self.on_account_read = on_account_read
        self.messages = []
        self.finished = False
        self.aborted = False

    def send(self, message):
        self.messages.append(message)

    def receive(self, timeout):
        assert 0 < timeout <= CODEX_APP_SERVER_TIMEOUT_SECONDS
        if (
            self.messages[-1].get("method") == "account/read"
            and self.on_account_read is not None
        ):
            self.on_account_read()
            self.on_account_read = None
        return self.responses.pop(0)

    def finish(self, timeout):
        assert 0 < timeout <= CODEX_APP_SERVER_TIMEOUT_SECONDS
        self.finished = True
        return 0

    def abort(self):
        self.aborted = True


def _successful_refresh_process(callback):
    return FakeAppServerProcess(
        (
            {"id": 0, "result": {"userAgent": "synthetic"}},
            {
                "id": 1,
                "result": {
                    "account": {"type": "chatgpt"},
                    "requiresOpenaiAuth": True,
                },
            },
        ),
        on_account_read=callback,
    )


@pytest.mark.parametrize(
    "access_token",
    (
        ACCESS_SENTINEL,
        ".".join((_encoded({}), _encoded({}), "synthetic-signature")),
        "header.not-json.synthetic-signature",
    ),
)
def test_preflight_rejects_unknown_expiry_with_redacted_guidance(
    tmp_path, access_token
):
    auth = _write_auth(tmp_path / "auth.json", access_token=access_token)
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(wall_clock=lambda: 1_000),
    )

    with pytest.raises(CodexCredentialFailure) as caught:
        preflight.reconcile()

    message = str(caught.value)
    assert "sign in with host Codex again or update host Codex" in message
    assert access_token not in message
    assert ACCOUNT_ID not in message


def test_fresh_preflight_returns_without_opening_or_waiting_on_lock(
    tmp_path, monkeypatch
):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(10_000),
    )
    monkeypatch.setattr(
        "libresbx.codex_credentials.os.open",
        lambda *_args, **_kwargs: pytest.fail("fresh preflight opened lock"),
    )
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={"HOME": str(tmp_path)},
        dependencies=CodexCredentialDependencies(
            app_server=lambda _argv, _environment: pytest.fail(
                "fresh preflight started app-server"
            ),
            wall_clock=lambda: 1_000,
            sleep=lambda _delay: pytest.fail("fresh preflight waited on lock"),
        ),
    )

    result = preflight.reconcile()

    assert result.access_token == _access_token(10_000)


def test_preflight_uses_official_process_seam_then_rereads_canonical_state(
    tmp_path,
):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    environments = []

    process = _successful_refresh_process(
        lambda: _write_auth(auth, access_token=_access_token(10_000))
    )

    def start(_argv, environment):
        environments.append(environment)
        return process

    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={"HOME": str(tmp_path), "PATH": "/synthetic"},
        dependencies=CodexCredentialDependencies(
            app_server=start,
            wall_clock=lambda: 1_000,
        ),
    )

    result = preflight.reconcile()

    assert result.access_token == _access_token(10_000)
    assert environments == [{"HOME": str(tmp_path), "PATH": "/synthetic"}]
    assert process.finished is True


def test_preflight_rejects_account_mismatch_before_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
        account_id="different-synthetic-account",
    )
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            app_server=lambda _argv, _environment: pytest.fail(
                "account mismatch started app-server"
            ),
            wall_clock=lambda: 1_000,
        ),
    )

    with pytest.raises(CodexCredentialFailure, match="account changed") as caught:
        preflight.reconcile()

    assert "different-synthetic-account" not in str(caught.value)


def test_preflight_rejects_account_mismatch_after_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )

    process = _successful_refresh_process(
        lambda: _write_auth(
            auth,
            access_token=_access_token(10_000),
            account_id="rotated-to-different-synthetic-account",
        )
    )

    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            app_server=lambda _argv, _environment: process,
            wall_clock=lambda: 1_000,
        ),
    )

    with pytest.raises(CodexCredentialFailure, match="account changed") as caught:
        preflight.reconcile()

    rendered = str(caught.value)
    assert ACCOUNT_ID not in rendered
    assert "rotated-to-different-synthetic-account" not in rendered


def test_concurrent_preflights_delegate_at_most_one_necessary_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    refresh_count = 0
    refresh_started = threading.Event()

    def refresh():
        time.sleep(0.02)
        _write_auth(auth, access_token=_access_token(10_000))

    def start(_argv, _environment):
        nonlocal refresh_count
        refresh_count += 1
        refresh_started.set()
        return _successful_refresh_process(refresh)

    dependencies = CodexCredentialDependencies(
        app_server=start,
        wall_clock=lambda: 1_000,
    )
    preflights = tuple(
        CodexOAuthPreflight(
            str(auth),
            selected_account_id=ACCOUNT_ID,
            environment={},
            dependencies=dependencies,
        )
        for _index in range(2)
    )
    results = []
    threads = tuple(
        threading.Thread(target=lambda item=item: results.append(item.reconcile()))
        for item in preflights
    )

    for thread in threads:
        thread.start()
    assert refresh_started.wait(1)
    for thread in threads:
        thread.join(1)

    assert all(not thread.is_alive() for thread in threads)
    assert refresh_count == 1
    assert len(results) == 2
    assert {result.access_token for result in results} == {
        _access_token(10_000)
    }


def test_app_server_exchange_orders_official_handshake_and_is_redacted(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    calls = []
    process = FakeAppServerProcess(
        (
            {"id": 0, "result": {"userAgent": "synthetic"}},
            {
                "id": 1,
                "result": {
                    "account": {"type": "chatgpt"},
                    "requiresOpenaiAuth": True,
                },
            },
        )
    )

    def start(argv, environment):
        calls.append((tuple(argv), environment))
        return process

    original_receive = process.receive

    def receive(timeout):
        if len(process.messages) == 1:
            assert process.messages[0]["method"] == "initialize"
        elif len(process.messages) == 3:
            assert [item["method"] for item in process.messages] == [
                "initialize",
                "initialized",
                "account/read",
            ]
            _write_auth(auth, access_token=_access_token(10_000))
        else:
            pytest.fail(f"response read after invalid sequence: {process.messages!r}")
        return original_receive(timeout)

    process.receive = receive
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={"HOME": str(tmp_path)},
        dependencies=CodexCredentialDependencies(
            wall_clock=lambda: 1_000,
            app_server=start,
        ),
    )

    assert preflight.reconcile().access_token == _access_token(10_000)

    argv, environment = calls[0]
    assert argv == ("codex", "app-server", "--listen", "stdio://")
    assert environment == {"HOME": str(tmp_path)}
    assert process.messages[-1] == {
        "method": "account/read",
        "id": 1,
        "params": {"refreshToken": True},
    }
    assert process.finished is True
    assert process.aborted is False
    rendered = repr((calls, process.messages))
    for secret in (ACCESS_SENTINEL, REFRESH_SENTINEL, ID_SENTINEL):
        assert secret not in rendered


@pytest.mark.parametrize(
    "response",
    (
        {"id": 0, "error": {"message": REFRESH_SENTINEL}},
        {"id": 1, "result": {}},
        {"id": False, "result": {}},
        {"result": {"userAgent": "missing response id"}},
    ),
)
def test_app_server_initialize_failure_is_redacted_and_fail_closed(
    tmp_path, response
):
    original = _access_token(1_100)
    auth = _write_auth(tmp_path / "auth.json", access_token=original)
    process = FakeAppServerProcess((response,))
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            wall_clock=lambda: 1_000,
            app_server=lambda _argv, _environment: process,
        ),
    )

    with pytest.raises(CodexCredentialFailure) as caught:
        preflight.reconcile()

    assert [message["method"] for message in process.messages] == ["initialize"]
    assert process.finished is False
    assert process.aborted is True
    assert REFRESH_SENTINEL not in str(caught.value)
    assert load_codex_oauth_credentials(str(auth)).access_token == original


def test_app_server_output_limit_is_enforced_during_fake_stream_read(
    tmp_path, monkeypatch
):
    original = _access_token(1_100)
    auth = _write_auth(tmp_path / "auth.json", access_token=original)

    class FakePipe:
        def __init__(self):
            self.writes = []
            self.closed = False

        def write(self, value):
            self.writes.append(value)

        def flush(self):
            pass

        def fileno(self):
            return 99

        def close(self):
            self.closed = True

    class FakePopen:
        def __init__(self):
            self.stdin = FakePipe()
            self.stdout = FakePipe()
            self.returncode = None
            self.terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = -15

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            assert timeout is None or timeout > 0
            return self.returncode

    class FakeSelector:
        def register(self, _stream, _event):
            pass

        def select(self, timeout):
            assert timeout > 0
            return ((object(), object()),)

        def close(self):
            pass

    fake_process = FakePopen()
    remaining = [CODEX_APP_SERVER_OUTPUT_LIMIT + 1]

    def read(_descriptor, size):
        count = min(size, remaining[0])
        remaining[0] -= count
        return b"x" * count

    monkeypatch.setattr(
        "libresbx.codex_credentials.subprocess.Popen",
        lambda *_args, **_kwargs: fake_process,
    )
    monkeypatch.setattr(
        "libresbx.codex_credentials.selectors.DefaultSelector",
        FakeSelector,
    )
    monkeypatch.setattr("libresbx.codex_credentials.os.read", read)
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(wall_clock=lambda: 1_000),
    )

    with pytest.raises(CodexCredentialFailure) as caught:
        preflight.reconcile()

    assert fake_process.terminated is True
    assert remaining == [0]
    assert REFRESH_SENTINEL not in str(caught.value)
    assert load_codex_oauth_credentials(str(auth)).access_token == original


def test_default_lock_budget_exceeds_app_server_budget():
    assert CODEX_LOCK_TIMEOUT_SECONDS > CODEX_APP_SERVER_TIMEOUT_SECONDS


def test_lock_wait_allows_one_slow_in_bound_refresh_window_without_real_sleep(
    tmp_path, monkeypatch
):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    clock = [0.0]
    lock_attempts = []

    def flock(_descriptor, operation):
        if operation == fcntl.LOCK_UN:
            return
        lock_attempts.append(clock[0])
        if clock[0] <= CODEX_APP_SERVER_TIMEOUT_SECONDS:
            raise BlockingIOError
        _write_auth(auth, access_token=_access_token(10_000))

    monkeypatch.setattr("libresbx.codex_credentials.fcntl.flock", flock)
    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            app_server=lambda _argv, _environment: pytest.fail(
                "fresh locked reread started app-server"
            ),
            wall_clock=lambda: 1_000,
            monotonic=lambda: clock[0],
            sleep=lambda delay: clock.__setitem__(0, clock[0] + delay),
        ),
    )

    result = preflight.reconcile()

    assert result.access_token == _access_token(10_000)
    assert clock[0] > CODEX_APP_SERVER_TIMEOUT_SECONDS
    assert lock_attempts


def test_refresh_process_failure_is_redacted_and_does_not_replace_source(
    tmp_path,
):
    original = _access_token(1_100)
    auth = _write_auth(tmp_path / "auth.json", access_token=original)

    process = FakeAppServerProcess(
        ({"id": 0, "error": {"message": REFRESH_SENTINEL}},)
    )

    preflight = CodexOAuthPreflight(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            app_server=lambda _argv, _environment: process,
            wall_clock=lambda: 1_000,
        ),
    )

    with pytest.raises(CodexCredentialFailure) as caught:
        preflight.reconcile()

    assert REFRESH_SENTINEL not in str(caught.value)
    assert load_codex_oauth_credentials(str(auth)).access_token == original
