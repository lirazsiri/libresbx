"""Host-owned Claude OAuth parsing for destination-bound guest access."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


if os.name == "nt":
    from . import windows_host as fcntl
else:
    import fcntl

CLAUDE_OAUTH_SECRET_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
CLAUDE_OAUTH_PLACEHOLDER = f"$MSB_{CLAUDE_OAUTH_SECRET_ENV}"
CLAUDE_REFRESH_LEAD_MILLISECONDS = 300_000
CLAUDE_REFRESH_TIMEOUT_SECONDS = 30.0
CLAUDE_LOCK_TIMEOUT_SECONDS = CLAUDE_REFRESH_TIMEOUT_SECONDS + 1.0
_LOCK_POLL_SECONDS = 0.05
_CLAUDE_ACCOUNT_LABEL_DOMAIN = b"libresbx-claude-account-label-v1"


def _read_keychain_credentials(_credentials_path: str) -> bytes | None:
    """Read the default macOS Claude Code login without exporting it to disk."""

    if sys.platform != "darwin":
        return None
    try:
        completed = subprocess.run(
            (
                "/usr/bin/security", "find-generic-password",
                "-s", "Claude Code-credentials", "-w",
            ),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("host Claude Keychain credentials could not be read") from None
    if completed.returncode == 44:  # errSecItemNotFound
        return None
    if completed.returncode != 0:
        raise ValueError("host Claude Keychain credentials could not be read")
    return completed.stdout


class ClaudeCredentialFailure(RuntimeError):
    """A redacted failure at the trusted host Claude credential boundary."""


def _default_claude_refresh_run(
    argv: tuple[str, ...], environment: Mapping[str, str], cwd: str
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        argv,
        env=dict(environment),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=CLAUDE_REFRESH_TIMEOUT_SECONDS,
    )


@contextlib.contextmanager
def _claude_refresh_workdir() -> Iterator[str]:
    path = tempfile.mkdtemp(prefix="libresbx-claude-refresh-")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _refresh_with_claude_cli(
    environment: Mapping[str, str],
    *,
    run: Callable[
        [tuple[str, ...], Mapping[str, str], str],
        subprocess.CompletedProcess[bytes],
    ] = _default_claude_refresh_run,
) -> None:
    """Delegate one forced provider refresh to the official host Claude CLI.

    Claude Code has no metadata-only forced-rotate primitive (unlike Codex's
    `account/read {"refreshToken": true}`); it only rotates its stored OAuth
    access token reactively, after a real request is rejected, using the
    refresh token already on disk. This issues one minimal, isolated,
    non-interactive request so that if the current on-disk access token has
    actually expired, Claude Code's own client performs the rotation and
    rewrites `~/.claude/.credentials.json` itself; libresbx never implements
    or touches the OAuth protocol directly. `--safe-mode` disables CLAUDE.md,
    hooks, plugins, MCP servers, and skills while leaving OAuth reads/writes
    intact (unlike `--bare`, which forces API-key-only auth).
    """

    argv = (
        "claude",
        "--safe-mode",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--max-budget-usd",
        "0.02",
        "--model",
        "haiku",
        "-p",
        "Reply with the single word: ok",
    )
    try:
        with _claude_refresh_workdir() as cwd:
            completed = run(argv, environment, cwd)
    except subprocess.TimeoutExpired as error:
        raise ClaudeCredentialFailure(
            "host Claude could not refresh Anthropic authentication in time"
        ) from error
    except (OSError, subprocess.SubprocessError) as error:
        raise ClaudeCredentialFailure(
            "host Claude could not refresh Anthropic authentication"
        ) from error
    if completed.returncode != 0:
        raise ClaudeCredentialFailure(
            "host Claude could not refresh Anthropic authentication"
        )


@dataclass(frozen=True)
class ClaudeCredentialDependencies:
    """Injected process, clock, and lock-poll seams for one preflight."""

    run: Callable[
        [tuple[str, ...], Mapping[str, str], str],
        subprocess.CompletedProcess[bytes],
    ] = _default_claude_refresh_run
    wall_clock: Callable[[], float] = time.time
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    read_keychain: Callable[[str], bytes | None] | None = None


@dataclass(frozen=True)
class ClaudeOAuthCredentials:
    """The narrow usable subset of trusted host Claude authentication state."""

    account_identity: str
    access_token: str = field(repr=False)
    expires_at_ms: int = field(repr=False)


class ClaudeOAuthPreflight:
    """Invocation-scoped refresh coordinator for one selected host account."""

    def __init__(
        self,
        credentials_path: str,
        profile_path: str,
        *,
        selected_account_identity: str,
        environment: Mapping[str, str],
        dependencies: ClaudeCredentialDependencies | None = None,
        refresh_lead_milliseconds: int = CLAUDE_REFRESH_LEAD_MILLISECONDS,
        lock_timeout_seconds: float = CLAUDE_LOCK_TIMEOUT_SECONDS,
    ) -> None:
        if not Path(credentials_path).is_absolute():
            raise ValueError("host Claude credentials path must be absolute")
        if not Path(profile_path).is_absolute():
            raise ValueError("host Claude profile path must be absolute")
        if not selected_account_identity:
            raise ValueError("selected Claude account identity must not be empty")
        if refresh_lead_milliseconds < 0:
            raise ValueError("Claude refresh lead must not be negative")
        if lock_timeout_seconds <= 0:
            raise ValueError("Claude credential lock timeout must be positive")
        self._credentials_path = credentials_path
        self._profile_path = profile_path
        self._selected_account_identity = selected_account_identity
        self._environment = dict(environment)
        self._dependencies = dependencies or ClaudeCredentialDependencies()
        self._refresh_lead_milliseconds = refresh_lead_milliseconds
        self._lock_timeout_seconds = lock_timeout_seconds

    def reconcile(
        self, *, initial: ClaudeOAuthCredentials | None = None
    ) -> ClaudeOAuthCredentials:
        """Return one usable canonical snapshot, refreshing once if necessary."""

        before, expires_at_ms = (
            self._validate_selected(initial)
            if initial is not None
            else self._load_selected()
        )
        if not self._needs_refresh(expires_at_ms):
            return before

        descriptor = self._open_lock()
        try:
            self._acquire_lock(descriptor)
            before, expires_at_ms = self._load_selected()
            if not self._needs_refresh(expires_at_ms):
                return before
            try:
                _refresh_with_claude_cli(
                    self._environment,
                    run=self._dependencies.run,
                )
            except ClaudeCredentialFailure:
                raise
            except Exception as error:
                raise ClaudeCredentialFailure(
                    "host Claude could not refresh Anthropic authentication"
                ) from error
            after, expires_at_ms = self._load_selected()
            if self._needs_refresh(expires_at_ms):
                raise ClaudeCredentialFailure(
                    "host Claude authentication is invalid or insufficiently "
                    "fresh; sign in with host Claude again"
                )
            return after
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def _needs_refresh(self, expires_at_ms: int) -> bool:
        """Whether the trusted expiry is inside the configured refresh window."""

        return expires_at_ms <= (
            _epoch_milliseconds(self._dependencies.wall_clock)
            + self._refresh_lead_milliseconds
        )

    def _open_lock(self) -> int:
        try:
            return os.open(
                f"{self._credentials_path}.libresbx.lock",
                os.O_CREAT | os.O_RDWR,
                0o600,
            )
        except OSError as error:
            raise ClaudeCredentialFailure(
                "host Claude authentication could not be locked"
            ) from error

    def _acquire_lock(self, descriptor: int) -> None:
        deadline = self._dependencies.monotonic() + self._lock_timeout_seconds
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError as error:
                remaining = deadline - self._dependencies.monotonic()
                if remaining <= 0:
                    raise ClaudeCredentialFailure(
                        "timed out waiting for host Claude authentication"
                    ) from error
                self._dependencies.sleep(min(_LOCK_POLL_SECONDS, remaining))
            except OSError as error:
                raise ClaudeCredentialFailure(
                    "host Claude authentication could not be locked"
                ) from error

    def _load_selected(self) -> tuple[ClaudeOAuthCredentials, int]:
        try:
            credentials = load_claude_oauth_credentials(
                self._credentials_path, self._profile_path,
                keychain_read=self._dependencies.read_keychain,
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
        return credentials, credentials.expires_at_ms

    def _validate_selected(
        self, credentials: ClaudeOAuthCredentials
    ) -> tuple[ClaudeOAuthCredentials, int]:
        if credentials.account_identity != self._selected_account_identity:
            raise ClaudeCredentialFailure(
                "host Claude account changed during this invocation"
            )
        return credentials, credentials.expires_at_ms


def load_claude_oauth_credentials(
    credentials_path: str,
    profile_path: str,
    *,
    keychain_read: Callable[[str], bytes | None] | None = None,
) -> ClaudeOAuthCredentials:
    """Load only Claude's access token, trusted expiry, and redacted identity."""

    try:
        credentials = _read_object(
            credentials_path,
            description="host Claude credentials",
        )
    except FileNotFoundError:
        raw = (keychain_read or _read_keychain_credentials)(credentials_path)
        if raw is None:
            raise
        try:
            credentials = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError):
            raise ValueError("host Claude Keychain credentials are not valid JSON") from None
        if not isinstance(credentials, dict):
            raise ValueError("host Claude Keychain credentials must contain a JSON object")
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
