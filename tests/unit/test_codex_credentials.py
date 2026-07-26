"""Focused contracts for host-owned Codex OAuth state."""

import base64
import hashlib
import json
import subprocess
import threading
import time

import pytest

from libresbx.codex_credentials import (
    CODEX_OAUTH_PLACEHOLDER,
    CodexCredentialDependencies,
    CodexCredentialFailure,
    CodexOAuthCredentials,
    CodexOAuthSupervisor,
    load_codex_oauth_credentials,
)


ACCESS_SENTINEL = "synthetic-access-must-never-enter-guest-artifacts"
REFRESH_SENTINEL = "synthetic-refresh-must-never-enter-msb"
ID_SENTINEL = "synthetic-id-signature-must-never-enter-msb"
ACCOUNT_ID = "acct-synthetic-123"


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
        "last_refresh": "2099-01-01T00:00:00Z",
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


def test_access_token_expiry_is_parsed_from_trusted_jwt(tmp_path):
    credentials = load_codex_oauth_credentials(
        str(_write_auth(tmp_path / "auth.json", access_token=_access_token(1234)))
    )

    assert credentials.expires_at == 1234.0


def test_supervisor_uses_deterministic_clock_without_unnecessary_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(10_000),
    )
    refreshes = []
    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={"HOME": str(tmp_path)},
        dependencies=CodexCredentialDependencies(
            refresh=lambda environment: refreshes.append(environment),
            wall_clock=lambda: 1_000,
        ),
    )

    result = supervisor.reconcile()

    assert result.refreshed is False
    assert result.changed is False
    assert refreshes == []
    assert supervisor.seconds_until_refresh(result.credentials) == 8_700


def test_supervisor_delegates_refresh_then_rereads_canonical_state(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    environments = []

    def refresh(environment):
        environments.append(environment)
        _write_auth(auth, access_token=_access_token(10_000))

    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={"HOME": str(tmp_path), "PATH": "/synthetic"},
        dependencies=CodexCredentialDependencies(
            refresh=refresh,
            wall_clock=lambda: 1_000,
        ),
    )

    result = supervisor.reconcile()

    assert result.refreshed is True
    assert result.changed is True
    assert result.credentials.expires_at == 10_000
    assert environments == [{"HOME": str(tmp_path), "PATH": "/synthetic"}]


def test_supervisor_rejects_account_mismatch_before_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
        account_id="different-synthetic-account",
    )
    refreshes = []
    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            refresh=lambda environment: refreshes.append(environment),
            wall_clock=lambda: 1_000,
        ),
    )

    with pytest.raises(CodexCredentialFailure, match="account changed") as caught:
        supervisor.reconcile()

    assert refreshes == []
    assert "different-synthetic-account" not in str(caught.value)


def test_supervisor_rejects_account_mismatch_after_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )

    def refresh(_environment):
        _write_auth(
            auth,
            access_token=_access_token(10_000),
            account_id="rotated-to-different-synthetic-account",
        )

    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            refresh=refresh,
            wall_clock=lambda: 1_000,
        ),
    )

    with pytest.raises(CodexCredentialFailure, match="account changed") as caught:
        supervisor.reconcile()

    rendered = str(caught.value)
    assert ACCOUNT_ID not in rendered
    assert "rotated-to-different-synthetic-account" not in rendered


def test_concurrent_supervisors_delegate_at_most_one_necessary_refresh(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    refresh_count = 0
    refresh_started = threading.Event()

    def refresh(_environment):
        nonlocal refresh_count
        refresh_count += 1
        refresh_started.set()
        time.sleep(0.02)
        _write_auth(auth, access_token=_access_token(10_000))

    dependencies = CodexCredentialDependencies(
        refresh=refresh,
        wall_clock=lambda: 1_000,
    )
    supervisors = tuple(
        CodexOAuthSupervisor(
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
        for item in supervisors
    )

    for thread in threads:
        thread.start()
    assert refresh_started.wait(1)
    for thread in threads:
        thread.join(1)

    assert all(not thread.is_alive() for thread in threads)
    assert refresh_count == 1
    assert len(results) == 2
    assert sum(result.refreshed for result in results) == 1
    assert {
        result.credentials.access_token for result in results
    } == {_access_token(10_000)}


def test_app_server_exchange_is_official_refresh_only_and_redacted(
    tmp_path, monkeypatch
):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(1_100),
    )
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        _write_auth(auth, access_token=_access_token(10_000))
        stdout = "\n".join(
            (
                json.dumps({"id": 0, "result": {"userAgent": "synthetic"}}),
                json.dumps(
                    {
                        "id": 1,
                        "result": {
                            "account": {"type": "chatgpt"},
                            "requiresOpenaiAuth": True,
                        },
                    }
                ),
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.codex_credentials.subprocess.run", run)
    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={"HOME": str(tmp_path)},
        dependencies=CodexCredentialDependencies(wall_clock=lambda: 1_000),
    )

    assert supervisor.reconcile().changed is True

    argv, options = calls[0]
    messages = tuple(
        json.loads(line) for line in options["input"].splitlines()
    )
    assert argv == ("codex", "app-server", "--listen", "stdio://")
    assert messages[-1] == {
        "method": "account/read",
        "id": 1,
        "params": {"refreshToken": True},
    }
    rendered = repr(calls)
    for secret in (ACCESS_SENTINEL, REFRESH_SENTINEL, ID_SENTINEL):
        assert secret not in rendered


def test_refresh_process_failure_is_redacted_and_does_not_replace_source(
    tmp_path,
):
    original = _access_token(1_100)
    auth = _write_auth(tmp_path / "auth.json", access_token=original)

    def refresh(_environment):
        raise RuntimeError(f"failure containing {REFRESH_SENTINEL}")

    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            refresh=refresh,
            wall_clock=lambda: 1_000,
        ),
    )

    with pytest.raises(CodexCredentialFailure) as caught:
        supervisor.reconcile()

    assert REFRESH_SENTINEL not in str(caught.value)
    assert load_codex_oauth_credentials(str(auth)).access_token == original


def test_supervisor_shutdown_wait_is_injected_and_bounded(tmp_path):
    auth = _write_auth(
        tmp_path / "auth.json",
        access_token=_access_token(10_000),
    )
    waits = []
    stopped = threading.Event()
    supervisor = CodexOAuthSupervisor(
        str(auth),
        selected_account_id=ACCOUNT_ID,
        environment={},
        dependencies=CodexCredentialDependencies(
            wall_clock=lambda: 1_000,
            wait=lambda event, delay: waits.append((event, delay)) or True,
        ),
    )
    credentials = load_codex_oauth_credentials(str(auth))

    assert supervisor.wait(stopped, credentials) is True
    assert waits == [(stopped, 8_700)]
