"""Focused contracts for host-owned Claude OAuth state and its refresh path."""

import hashlib
import json
import subprocess
import threading
import time

import pytest

from libresbx.claude_credentials import (
    CLAUDE_LOCK_TIMEOUT_SECONDS,
    CLAUDE_REFRESH_TIMEOUT_SECONDS,
    ClaudeCredentialDependencies,
    ClaudeCredentialFailure,
    ClaudeOAuthPreflight,
    load_claude_oauth_credentials,
)


ACCOUNT_UUID = "account-uuid"
ORGANIZATION_UUID = "organization-uuid"
FRESH_EXPIRES_AT = 1_700_001_000_001
NEAR_EXPIRY_EXPIRES_AT = 1_700_000_100_000
REFRESHED_EXPIRES_AT = 1_700_010_000_000
WALL_CLOCK_SECONDS = 1_700_000_000


def _write_credentials(
    path,
    *,
    access_token="synthetic-access-token",
    expires_at=FRESH_EXPIRES_AT,
):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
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
    return path


def _write_profile(
    path,
    *,
    account_uuid=ACCOUNT_UUID,
    organization_uuid=ORGANIZATION_UUID,
):
    path.write_text(
        json.dumps(
            {
                "oauthAccount": {
                    "accountUuid": account_uuid,
                    "organizationUuid": organization_uuid,
                    "emailAddress": "person@example.test",
                }
            }
        )
    )
    return path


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
    credentials = _write_credentials(tmp_path / ".claude" / ".credentials.json")
    profile = _write_profile(tmp_path / ".claude.json")

    parsed = load_claude_oauth_credentials(str(credentials), str(profile))

    assert parsed.account_identity == _expected_fingerprint(
        ACCOUNT_UUID, ORGANIZATION_UUID
    )
    assert parsed.access_token == "synthetic-access-token"
    assert parsed.expires_at_ms == FRESH_EXPIRES_AT
    rendered = repr(parsed)
    assert "synthetic-access-token" not in rendered
    assert "synthetic-refresh-token" not in rendered
    assert ACCOUNT_UUID not in rendered
    assert ORGANIZATION_UUID not in rendered


@pytest.mark.parametrize(
    ("access_token", "expires_at"),
    (
        ("", FRESH_EXPIRES_AT),
        (None, FRESH_EXPIRES_AT),
        ("token", True),
        ("token", 0),
    ),
)
def test_parser_rejects_invalid_oauth(tmp_path, access_token, expires_at):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        access_token=access_token,
        expires_at=expires_at,
    )
    profile = _write_profile(tmp_path / ".claude.json")

    with pytest.raises(ValueError) as caught:
        load_claude_oauth_credentials(str(credentials), str(profile))

    message = str(caught.value)
    assert "synthetic-refresh-token" not in message
    assert "synthetic-credential-document-sentinel" not in message


def test_parser_does_not_enforce_freshness(tmp_path):
    """Freshness/refresh is the preflight's job now, not the raw loader's."""

    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json", expires_at=1
    )
    profile = _write_profile(tmp_path / ".claude.json")

    parsed = load_claude_oauth_credentials(str(credentials), str(profile))

    assert parsed.expires_at_ms == 1


@pytest.mark.parametrize(
    "account",
    (
        None,
        {},
        {"accountUuid": "", "organizationUuid": ORGANIZATION_UUID},
        {"accountUuid": ACCOUNT_UUID, "organizationUuid": ""},
        {"accountUuid": True, "organizationUuid": ORGANIZATION_UUID},
        {"accountUuid": ACCOUNT_UUID, "organizationUuid": 42},
    ),
)
def test_parser_requires_exact_nonempty_profile_identity(tmp_path, account):
    credentials = _write_credentials(tmp_path / ".claude" / ".credentials.json")
    profile = tmp_path / ".claude.json"
    profile.write_text(json.dumps({"oauthAccount": account}))

    with pytest.raises(ValueError) as caught:
        load_claude_oauth_credentials(str(credentials), str(profile))

    assert ACCOUNT_UUID not in str(caught.value)
    assert ORGANIZATION_UUID not in str(caught.value)


def _preflight(credentials, profile, *, dependencies):
    parsed = load_claude_oauth_credentials(str(credentials), str(profile))
    return ClaudeOAuthPreflight(
        str(credentials),
        str(profile),
        selected_account_identity=parsed.account_identity,
        environment={"HOME": "/synthetic-home"},
        dependencies=dependencies,
    )


def test_fresh_preflight_returns_without_opening_lock_or_refreshing(
    tmp_path, monkeypatch
):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json", expires_at=FRESH_EXPIRES_AT
    )
    profile = _write_profile(tmp_path / ".claude.json")
    monkeypatch.setattr(
        "libresbx.claude_credentials.os.open",
        lambda *_args, **_kwargs: pytest.fail("fresh preflight opened lock"),
    )
    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            run=lambda _argv, _environment, _cwd: pytest.fail(
                "fresh preflight invoked claude"
            ),
            wall_clock=lambda: WALL_CLOCK_SECONDS,
            sleep=lambda _delay: pytest.fail("fresh preflight waited on lock"),
        ),
    )

    result = preflight.reconcile()

    assert result.access_token == "synthetic-access-token"


def test_preflight_rejects_account_mismatch_before_refresh(tmp_path):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json", expires_at=FRESH_EXPIRES_AT
    )
    profile = _write_profile(tmp_path / ".claude.json")
    preflight = ClaudeOAuthPreflight(
        str(credentials),
        str(profile),
        selected_account_identity=_expected_fingerprint(
            "different-account", ORGANIZATION_UUID
        ),
        environment={},
        dependencies=ClaudeCredentialDependencies(
            run=lambda _argv, _environment, _cwd: pytest.fail(
                "account mismatch invoked claude"
            ),
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )

    with pytest.raises(ClaudeCredentialFailure, match="account changed") as caught:
        preflight.reconcile()

    assert ACCOUNT_UUID not in str(caught.value)


def test_preflight_uses_official_cli_seam_then_rereads_canonical_state(tmp_path):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        expires_at=NEAR_EXPIRY_EXPIRES_AT,
    )
    profile = _write_profile(tmp_path / ".claude.json")
    environments = []

    def run(argv, environment, cwd):
        environments.append(environment)
        _write_credentials(
            credentials,
            access_token="rotated-access-token",
            expires_at=REFRESHED_EXPIRES_AT,
        )
        return subprocess.CompletedProcess(argv, 0)

    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            run=run,
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )

    result = preflight.reconcile()

    assert result.access_token == "rotated-access-token"
    assert environments == [{"HOME": "/synthetic-home"}]


def test_preflight_rejects_account_mismatch_after_refresh(tmp_path):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        expires_at=NEAR_EXPIRY_EXPIRES_AT,
    )
    profile = _write_profile(tmp_path / ".claude.json")

    def run(argv, environment, cwd):
        _write_credentials(
            credentials,
            access_token="rotated-access-token",
            expires_at=REFRESHED_EXPIRES_AT,
        )
        _write_profile(
            profile,
            account_uuid="rotated-to-different-account",
        )
        return subprocess.CompletedProcess(argv, 0)

    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            run=run,
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )

    with pytest.raises(ClaudeCredentialFailure, match="account changed") as caught:
        preflight.reconcile()

    rendered = str(caught.value)
    assert ACCOUNT_UUID not in rendered
    assert "rotated-to-different-account" not in rendered


def test_refresh_that_does_not_produce_a_fresh_token_fails_closed(tmp_path):
    """The reactive-only refresh can't force-rotate a still-valid token."""

    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        expires_at=NEAR_EXPIRY_EXPIRES_AT,
    )
    profile = _write_profile(tmp_path / ".claude.json")

    def run(argv, environment, cwd):
        return subprocess.CompletedProcess(argv, 0)

    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            run=run,
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )

    with pytest.raises(ClaudeCredentialFailure, match="sign in with host Claude"):
        preflight.reconcile()


def test_refresh_process_nonzero_exit_is_redacted(tmp_path):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        expires_at=NEAR_EXPIRY_EXPIRES_AT,
    )
    profile = _write_profile(tmp_path / ".claude.json")

    def run(argv, environment, cwd):
        return subprocess.CompletedProcess(argv, 1)

    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            run=run,
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )

    with pytest.raises(ClaudeCredentialFailure) as caught:
        preflight.reconcile()

    assert "synthetic-refresh-token" not in str(caught.value)


def test_refresh_process_timeout_is_redacted(tmp_path):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        expires_at=NEAR_EXPIRY_EXPIRES_AT,
    )
    profile = _write_profile(tmp_path / ".claude.json")

    def run(argv, environment, cwd):
        raise subprocess.TimeoutExpired(argv, CLAUDE_REFRESH_TIMEOUT_SECONDS)

    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            run=run,
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )

    with pytest.raises(ClaudeCredentialFailure, match="in time"):
        preflight.reconcile()


def test_concurrent_preflights_delegate_at_most_one_necessary_refresh(tmp_path):
    credentials = _write_credentials(
        tmp_path / ".claude" / ".credentials.json",
        expires_at=NEAR_EXPIRY_EXPIRES_AT,
    )
    profile = _write_profile(tmp_path / ".claude.json")
    parsed = load_claude_oauth_credentials(str(credentials), str(profile))
    refresh_count = 0
    refresh_started = threading.Event()

    def run(argv, environment, cwd):
        nonlocal refresh_count
        refresh_count += 1
        refresh_started.set()
        time.sleep(0.02)
        _write_credentials(
            credentials,
            access_token="rotated-access-token",
            expires_at=REFRESHED_EXPIRES_AT,
        )
        return subprocess.CompletedProcess(argv, 0)

    dependencies = ClaudeCredentialDependencies(
        run=run,
        wall_clock=lambda: WALL_CLOCK_SECONDS,
    )
    preflights = tuple(
        ClaudeOAuthPreflight(
            str(credentials),
            str(profile),
            selected_account_identity=parsed.account_identity,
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
    assert {result.access_token for result in results} == {"rotated-access-token"}


def test_default_lock_budget_exceeds_refresh_budget():
    assert CLAUDE_LOCK_TIMEOUT_SECONDS > CLAUDE_REFRESH_TIMEOUT_SECONDS


def test_preflight_redacts_malformed_document(tmp_path):
    credentials = _write_credentials(tmp_path / ".claude" / ".credentials.json")
    profile = _write_profile(tmp_path / ".claude.json")
    preflight = _preflight(
        credentials,
        profile,
        dependencies=ClaudeCredentialDependencies(
            wall_clock=lambda: WALL_CLOCK_SECONDS,
        ),
    )
    credentials.write_text(
        '{"claudeAiOauth":{"accessToken":"leaked-access-sentinel"'
    )

    with pytest.raises(ClaudeCredentialFailure) as caught:
        preflight.reconcile()

    assert "leaked-access-sentinel" not in str(caught.value)
