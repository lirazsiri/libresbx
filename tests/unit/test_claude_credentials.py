"""Synthetic proof for the trusted host Claude OAuth parser."""

import hashlib
import json

import pytest

from libresbx.claude_credentials import (
    ClaudeCredentialDependencies,
    ClaudeCredentialFailure,
    ClaudeOAuthPreflight,
    load_claude_oauth_credentials,
)


def _write_credentials(
    tmp_path,
    *,
    access_token="synthetic-access-token",
    expires_at=1_700_001_000_001,
):
    credentials = tmp_path / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": access_token,
                    "expiresAt": expires_at,
                    "refreshToken": "synthetic-refresh-token",
                    "refreshTokenExpiresAt": 1_900_000_000_000,
                },
                "unrelated": "synthetic-credential-document-sentinel",
            }
        )
    )
    profile = tmp_path / ".claude.json"
    profile.write_text(
        json.dumps(
            {
                "oauthAccount": {
                    "accountUuid": "account-uuid",
                    "organizationUuid": "organization-uuid",
                    "emailAddress": "person@example.test",
                }
            }
        )
    )
    return credentials, profile


def _expected_fingerprint(*values):
    hasher = hashlib.sha256()
    hasher.update(b"libresbx-claude-account-label-v1")
    for value in values:
        encoded = value.encode()
        hasher.update(len(encoded).to_bytes(8, "big"))
        hasher.update(encoded)
    return hasher.hexdigest()


def test_parser_returns_only_redacted_identity_access_and_trusted_expiry(
    tmp_path,
):
    credentials, profile = _write_credentials(tmp_path)

    parsed = load_claude_oauth_credentials(
        str(credentials),
        str(profile),
        now_ms=1_700_000_000_000,
    )

    assert parsed.account_identity == _expected_fingerprint(
        "account-uuid", "organization-uuid"
    )
    assert parsed.access_token == "synthetic-access-token"
    assert parsed.expires_at_ms == 1_700_001_000_001
    rendered = repr(parsed)
    assert "synthetic-access-token" not in rendered
    assert "synthetic-refresh-token" not in rendered
    assert "account-uuid" not in rendered
    assert "organization-uuid" not in rendered


@pytest.mark.parametrize(
    ("access_token", "expires_at"),
    (
        ("", 1_700_001_000_001),
        (None, 1_700_001_000_001),
        ("token", True),
        ("token", 0),
        ("token", 1_700_000_300_000),
        ("token", 1_700_000_299_999),
    ),
)
def test_parser_rejects_invalid_or_insufficiently_fresh_oauth(
    tmp_path, access_token, expires_at
):
    credentials, profile = _write_credentials(
        tmp_path,
        access_token=access_token,
        expires_at=expires_at,
    )

    with pytest.raises(ValueError) as caught:
        load_claude_oauth_credentials(
            str(credentials),
            str(profile),
            now_ms=1_700_000_000_000,
        )

    message = str(caught.value)
    assert "synthetic-refresh-token" not in message
    assert "synthetic-credential-document-sentinel" not in message


@pytest.mark.parametrize(
    "account",
    (
        None,
        {},
        {"accountUuid": "", "organizationUuid": "organization-uuid"},
        {"accountUuid": "account-uuid", "organizationUuid": ""},
        {"accountUuid": True, "organizationUuid": "organization-uuid"},
        {"accountUuid": "account-uuid", "organizationUuid": 42},
    ),
)
def test_parser_requires_exact_nonempty_profile_identity(tmp_path, account):
    credentials, profile = _write_credentials(tmp_path)
    profile.write_text(json.dumps({"oauthAccount": account}))

    with pytest.raises(ValueError) as caught:
        load_claude_oauth_credentials(
            str(credentials),
            str(profile),
            now_ms=1_700_000_000_000,
        )

    assert "account-uuid" not in str(caught.value)
    assert "organization-uuid" not in str(caught.value)


def test_preflight_rereads_expiry_and_account_without_refresh(tmp_path):
    credentials, profile = _write_credentials(tmp_path)
    selected = load_claude_oauth_credentials(
        str(credentials),
        str(profile),
        now_ms=1_700_000_000_000,
    )
    preflight = ClaudeOAuthPreflight(
        str(credentials),
        str(profile),
        selected_account_identity=selected.account_identity,
        dependencies=ClaudeCredentialDependencies(
            wall_clock=lambda: 1_700_000_000,
        ),
    )
    profile.write_text(
        json.dumps(
            {
                "oauthAccount": {
                    "accountUuid": "other-account",
                    "organizationUuid": "organization-uuid",
                }
            }
        )
    )

    with pytest.raises(ClaudeCredentialFailure, match="account changed"):
        preflight.reconcile()


def test_preflight_redacts_malformed_document(tmp_path):
    credentials, profile = _write_credentials(tmp_path)
    selected = load_claude_oauth_credentials(
        str(credentials),
        str(profile),
        now_ms=1_700_000_000_000,
    )
    preflight = ClaudeOAuthPreflight(
        str(credentials),
        str(profile),
        selected_account_identity=selected.account_identity,
        dependencies=ClaudeCredentialDependencies(
            wall_clock=lambda: 1_700_000_000,
        ),
    )
    credentials.write_text(
        '{"claudeAiOauth":{"accessToken":"leaked-access-sentinel"'
    )

    with pytest.raises(ClaudeCredentialFailure) as caught:
        preflight.reconcile()

    assert "leaked-access-sentinel" not in str(caught.value)
