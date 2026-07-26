"""Focused contracts for host-owned Codex OAuth state."""

import base64
import hashlib
import json

import pytest

from libresbx.codex_credentials import (
    CODEX_OAUTH_PLACEHOLDER,
    CodexOAuthCredentials,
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


def _write_auth(path, **updates):
    tokens = {
        "id_token": _id_token(),
        "access_token": ACCESS_SENTINEL,
        "refresh_token": REFRESH_SENTINEL,
        "account_id": ACCOUNT_ID,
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
