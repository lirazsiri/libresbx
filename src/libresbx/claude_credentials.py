"""Host-owned Claude OAuth parsing for destination-bound guest access."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


CLAUDE_OAUTH_SECRET_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
CLAUDE_OAUTH_PLACEHOLDER = f"$MSB_{CLAUDE_OAUTH_SECRET_ENV}"
CLAUDE_REFRESH_LEAD_MILLISECONDS = 300_000
_CLAUDE_ACCOUNT_LABEL_DOMAIN = b"libresbx-claude-account-label-v1"


class ClaudeCredentialFailure(RuntimeError):
    """A redacted failure at the trusted host Claude credential boundary."""


@dataclass(frozen=True)
class ClaudeCredentialDependencies:
    """Injected clock seam for deterministic invocation preflight."""

    wall_clock: Callable[[], float] = time.time


@dataclass(frozen=True)
class ClaudeOAuthCredentials:
    """The narrow usable subset of trusted host Claude authentication state."""

    account_identity: str
    access_token: str = field(repr=False)
    expires_at_ms: int = field(repr=False)


class ClaudeOAuthPreflight:
    """Reread one selected host account without attempting a refresh."""

    def __init__(
        self,
        credentials_path: str,
        profile_path: str,
        *,
        selected_account_identity: str,
        dependencies: ClaudeCredentialDependencies | None = None,
    ) -> None:
        if not Path(credentials_path).is_absolute():
            raise ValueError("host Claude credentials path must be absolute")
        if not Path(profile_path).is_absolute():
            raise ValueError("host Claude profile path must be absolute")
        if not selected_account_identity:
            raise ValueError("selected Claude account identity must not be empty")
        self._credentials_path = credentials_path
        self._profile_path = profile_path
        self._selected_account_identity = selected_account_identity
        self._dependencies = dependencies or ClaudeCredentialDependencies()

    def reconcile(self) -> ClaudeOAuthCredentials:
        """Return a fresh access token for the selected trusted host account."""

        try:
            credentials = load_claude_oauth_credentials(
                self._credentials_path,
                self._profile_path,
                now_ms=_epoch_milliseconds(self._dependencies.wall_clock),
            )
        except (OSError, ValueError) as error:
            raise ClaudeCredentialFailure(
                "host Claude authentication is invalid or insufficiently fresh; "
                "sign in with host Claude again"
            ) from error
        if credentials.account_identity != self._selected_account_identity:
            raise ClaudeCredentialFailure(
                "host Claude account changed during this invocation"
            )
        return credentials


def load_claude_oauth_credentials(
    credentials_path: str,
    profile_path: str,
    *,
    now_ms: int | None = None,
) -> ClaudeOAuthCredentials:
    """Load only Claude's access token, trusted expiry, and redacted identity."""

    credentials = _read_object(
        credentials_path,
        description="host Claude credentials",
    )
    oauth = credentials.get("claudeAiOauth")
    if not isinstance(oauth, dict):
        raise ValueError("host Claude credentials have no OAuth state")
    access_token = oauth.get("accessToken")
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("host Claude credentials have an invalid access token")
    expires_at_ms = oauth.get("expiresAt")
    if (
        isinstance(expires_at_ms, bool)
        or not isinstance(expires_at_ms, int)
        or expires_at_ms <= 0
    ):
        raise ValueError("host Claude credentials have an invalid expiry")

    current_ms = (
        _epoch_milliseconds(time.time)
        if now_ms is None
        else _positive_epoch_milliseconds(now_ms)
    )
    if expires_at_ms <= current_ms + CLAUDE_REFRESH_LEAD_MILLISECONDS:
        raise ValueError("host Claude credentials are not sufficiently fresh")

    profile = _read_object(profile_path, description="host Claude profile")
    account = profile.get("oauthAccount")
    if not isinstance(account, dict):
        raise ValueError("host Claude profile has no OAuth account")
    identity = tuple(
        _required_string(account, name)
        for name in ("accountUuid", "organizationUuid")
    )
    return ClaudeOAuthCredentials(
        account_identity=_account_fingerprint(identity),
        access_token=access_token,
        expires_at_ms=expires_at_ms,
    )


def _read_object(path: str, *, description: str) -> dict[str, Any]:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{description} are not valid UTF-8 JSON") from error
    if not isinstance(document, dict):
        raise ValueError(f"{description} must contain a JSON object")
    return document


def _required_string(document: dict[str, Any], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"host Claude profile has an invalid {name!r} field")
    return value


def _account_fingerprint(identity: tuple[str, str]) -> str:
    hasher = hashlib.sha256()
    hasher.update(_CLAUDE_ACCOUNT_LABEL_DOMAIN)
    for value in identity:
        encoded = value.encode("utf-8")
        hasher.update(len(encoded).to_bytes(8, "big", signed=False))
        hasher.update(encoded)
    return hasher.hexdigest()


def _epoch_milliseconds(clock: Callable[[], float]) -> int:
    value = clock()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("host clock returned an invalid epoch")
    return int(value * 1000)


def _positive_epoch_milliseconds(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("current epoch milliseconds must be a non-negative integer")
    return value
