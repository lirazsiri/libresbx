"""Focused contracts for host-owned Claude OAuth state and its refresh path."""

import hashlib
import json
import subprocess
import threading
import time

import pytest

from libresbx.claude_credentials import (
    _read_keychain_credentials,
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


def test_missing_credentials_file_uses_keychain_without_writing_token_to_disk(tmp_path):
    credentials = tmp_path / ".claude" / ".credentials.json"
    profile = _write_profile(tmp_path / ".claude.json")
    calls = []

    def read_keychain(path):
        calls.append(path)
        return json.dumps({"claudeAiOauth": {
            "accessToken": "keychain-access-sentinel",
            "refreshToken": "keychain-refresh-sentinel",
            "expiresAt": FRESH_EXPIRES_AT,
        }}).encode()

    parsed = load_claude_oauth_credentials(
        str(credentials), str(profile), keychain_read=read_keychain,
    )

    assert calls == [str(credentials)]
    assert parsed.access_token == "keychain-access-sentinel"
    assert parsed.account_identity == _expected_fingerprint(ACCOUNT_UUID, ORGANIZATION_UUID)
    assert "keychain" not in repr(parsed)
    assert not credentials.exists()


@pytest.mark.parametrize("raw", [b"{token-secret", b"[]"])
def test_malformed_keychain_state_is_redacted(tmp_path, raw):
    profile = _write_profile(tmp_path / ".claude.json")
    with pytest.raises(ValueError) as caught:
        load_claude_oauth_credentials(
            str(tmp_path / ".credentials.json"), str(profile),
            keychain_read=lambda _path: raw,
        )
    assert "token-secret" not in str(caught.value)


@pytest.mark.parametrize("status", [0, 44, 1])
def test_macos_keychain_lookup_handles_absence_and_redacts_provider_errors(
    tmp_path, monkeypatch, status
):
    monkeypatch.setattr("libresbx.claude_credentials.sys.platform", "darwin")
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, status, b"stored-value", b"secret-error")

    monkeypatch.setattr("libresbx.claude_credentials.subprocess.run", run)
    if status == 1:
        with pytest.raises(ValueError) as caught:
            _read_keychain_credentials(str(tmp_path / ".credentials.json"))
        assert "secret-error" not in str(caught.value)
    else:
        result = _read_keychain_credentials(str(tmp_path / ".credentials.json"))
        assert result == (b"stored-value" if status == 0 else None)
    assert calls[0][0] == (
        "/usr/bin/security", "find-generic-password",
        "-s", "Claude Code-credentials", "-w",
    )
    assert calls[0][1]["capture_output"] is True
    assert calls[0][1]["timeout"] == 10


def test_keychain_preflight_reloads_rotated_token_from_keychain(tmp_path):
    credentials = tmp_path / ".claude" / ".credentials.json"
    credentials.parent.mkdir()
    profile = _write_profile(tmp_path / ".claude.json")
    state = {"accessToken": "expired-token", "expiresAt": 1}
    refreshes = []

    def read_keychain(_path):
        return json.dumps({"claudeAiOauth": state}).encode()

    def refresh(argv, environment, cwd):
        refreshes.append(argv)
        state.update(accessToken="rotated-keychain-token", expiresAt=FRESH_EXPIRES_AT)
        return subprocess.CompletedProcess(argv, 0)

    selected = load_claude_oauth_credentials(
        str(credentials), str(profile), keychain_read=read_keychain,
    )
    preflight = ClaudeOAuthPreflight(
        str(credentials), str(profile),
        selected_account_identity=selected.account_identity,
        environment={"HOME": str(tmp_path)},
        dependencies=ClaudeCredentialDependencies(
            run=refresh, wall_clock=lambda: WALL_CLOCK_SECONDS,
            read_keychain=read_keychain,
        ),
    )

    assert preflight.reconcile().access_token == "rotated-keychain-token"
    assert len(refreshes) == 1
    assert not credentials.exists()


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
