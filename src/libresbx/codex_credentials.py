"""Host-owned Codex OAuth parsing and guest-safe facade construction."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import math
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


CODEX_OAUTH_SECRET_ENV = "CODEX_OAUTH_ACCESS_TOKEN"
CODEX_OAUTH_PLACEHOLDER = f"$MSB_{CODEX_OAUTH_SECRET_ENV}"
CODEX_REFRESH_LEAD_SECONDS = 5 * 60.0
CODEX_LOCK_TIMEOUT_SECONDS = 5.0
CODEX_APP_SERVER_TIMEOUT_SECONDS = 15.0
CODEX_APP_SERVER_OUTPUT_LIMIT = 64 * 1024
_LOCK_POLL_SECONDS = 0.05


class CodexCredentialFailure(RuntimeError):
    """A redacted failure at the trusted host credential boundary."""


def _wait(stopped: threading.Event, timeout: float) -> bool:
    return stopped.wait(timeout)


def _refresh_with_codex_app_server(environment: Mapping[str, str]) -> None:
    """Delegate one forced provider refresh to the official host Codex process."""

    messages = (
        {
            "method": "initialize",
            "id": 0,
            "params": {
                "clientInfo": {
                    "name": "libresbx",
                    "title": "LibreSBX",
                    "version": "0",
                }
            },
        },
        {"method": "initialized"},
        {
            "method": "account/read",
            "id": 1,
            "params": {"refreshToken": True},
        },
    )
    payload = "".join(
        json.dumps(message, separators=(",", ":"), ensure_ascii=True) + "\n"
        for message in messages
    )
    try:
        completed = subprocess.run(
            ("codex", "app-server", "--listen", "stdio://"),
            env=dict(environment),
            input=payload,
            stdin=None,
            capture_output=True,
            text=True,
            check=False,
            timeout=CODEX_APP_SERVER_TIMEOUT_SECONDS,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise CodexCredentialFailure(
            "host Codex could not refresh ChatGPT authentication"
        ) from error

    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    if (
        completed.returncode != 0
        or len(stdout.encode("utf-8", "replace")) > CODEX_APP_SERVER_OUTPUT_LIMIT
        or len(stderr.encode("utf-8", "replace")) > CODEX_APP_SERVER_OUTPUT_LIMIT
    ):
        raise CodexCredentialFailure(
            "host Codex could not refresh ChatGPT authentication"
        )

    responses: dict[int, dict[str, Any]] = {}
    try:
        for line in stdout.splitlines():
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("app-server message is not an object")
            identifier = message.get("id")
            if (
                isinstance(identifier, int)
                and not isinstance(identifier, bool)
                and identifier in {0, 1}
            ):
                responses[identifier] = message
    except (ValueError, json.JSONDecodeError) as error:
        raise CodexCredentialFailure(
            "host Codex returned an invalid authentication response"
        ) from error

    initialized = responses.get(0)
    account_read = responses.get(1)
    if (
        initialized is None
        or "error" in initialized
        or account_read is None
        or "error" in account_read
    ):
        raise CodexCredentialFailure(
            "host Codex could not refresh ChatGPT authentication"
        )
    result = account_read.get("result")
    account = result.get("account") if isinstance(result, dict) else None
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        raise CodexCredentialFailure(
            "host Codex did not confirm the selected ChatGPT authentication"
        )


@dataclass(frozen=True)
class CodexCredentialDependencies:
    """Injected clock, process, wait, and lock-poll seams for one invocation."""

    refresh: Callable[[Mapping[str, str]], None] = _refresh_with_codex_app_server
    wall_clock: Callable[[], float] = time.time
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    wait: Callable[[threading.Event, float], bool] = _wait


@dataclass(frozen=True)
class CodexOAuthCredentials:
    """The narrow result of reading trusted host Codex authentication state."""

    account_identity: str
    account_id: str = field(repr=False)
    access_token: str = field(repr=False)
    facade_json: str = field(repr=False)
    expires_at: float | None


@dataclass(frozen=True)
class CodexOAuthReconciliation:
    """One canonical host snapshot selected under the per-auth-state lock."""

    credentials: CodexOAuthCredentials = field(repr=False)
    refreshed: bool
    changed: bool


class CodexOAuthSupervisor:
    """Invocation-scoped refresh coordinator for one selected host auth state."""

    def __init__(
        self,
        auth_path: str,
        *,
        selected_account_id: str,
        environment: Mapping[str, str],
        dependencies: CodexCredentialDependencies | None = None,
        refresh_lead_seconds: float = CODEX_REFRESH_LEAD_SECONDS,
        lock_timeout_seconds: float = CODEX_LOCK_TIMEOUT_SECONDS,
    ) -> None:
        if not os.path.isabs(auth_path):
            raise ValueError("host Codex auth path must be absolute")
        if not selected_account_id:
            raise ValueError("selected ChatGPT account id must not be empty")
        if refresh_lead_seconds < 0:
            raise ValueError("Codex refresh lead must not be negative")
        if lock_timeout_seconds <= 0:
            raise ValueError("Codex credential lock timeout must be positive")
        self._auth_path = auth_path
        self._selected_account_id = selected_account_id
        self._environment = dict(environment)
        self._dependencies = dependencies or CodexCredentialDependencies()
        self._refresh_lead_seconds = refresh_lead_seconds
        self._lock_timeout_seconds = lock_timeout_seconds

    def reconcile(self) -> CodexOAuthReconciliation:
        """Return one usable canonical snapshot, refreshing once if necessary."""

        descriptor = self._open_lock()
        try:
            self._acquire_lock(descriptor)
            before = self._load_selected()
            if not self.needs_refresh(before):
                return CodexOAuthReconciliation(before, False, False)
            try:
                self._dependencies.refresh(self._environment)
            except CodexCredentialFailure:
                raise
            except Exception as error:
                raise CodexCredentialFailure(
                    "host Codex could not refresh ChatGPT authentication"
                ) from error
            after = self._load_selected()
            if self.needs_refresh(after):
                raise CodexCredentialFailure(
                    "host Codex did not produce a usable ChatGPT access token"
                )
            return CodexOAuthReconciliation(
                after,
                True,
                after.access_token != before.access_token,
            )
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def needs_refresh(self, credentials: CodexOAuthCredentials) -> bool:
        """Whether the trusted expiry is inside the configured refresh window."""

        expires_at = credentials.expires_at
        return (
            expires_at is not None
            and expires_at
            <= self._dependencies.wall_clock() + self._refresh_lead_seconds
        )

    def seconds_until_refresh(
        self, credentials: CodexOAuthCredentials
    ) -> float | None:
        """Return a deterministic wait duration for the invocation monitor."""

        if credentials.expires_at is None:
            return None
        return max(
            0.0,
            credentials.expires_at
            - self._dependencies.wall_clock()
            - self._refresh_lead_seconds,
        )

    def wait(
        self, stopped: threading.Event, credentials: CodexOAuthCredentials
    ) -> bool:
        """Wait until refresh is due; true means invocation shutdown won."""

        delay = self.seconds_until_refresh(credentials)
        return True if delay is None else self._dependencies.wait(stopped, delay)

    def _open_lock(self) -> int:
        try:
            return os.open(
                f"{self._auth_path}.libresbx.lock",
                os.O_CREAT | os.O_RDWR,
                0o600,
            )
        except OSError as error:
            raise CodexCredentialFailure(
                "host Codex authentication could not be locked"
            ) from error

    def _acquire_lock(self, descriptor: int) -> None:
        deadline = (
            self._dependencies.monotonic() + self._lock_timeout_seconds
        )
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError as error:
                remaining = deadline - self._dependencies.monotonic()
                if remaining <= 0:
                    raise CodexCredentialFailure(
                        "timed out waiting for host Codex authentication"
                    ) from error
                self._dependencies.sleep(min(_LOCK_POLL_SECONDS, remaining))
            except OSError as error:
                raise CodexCredentialFailure(
                    "host Codex authentication could not be locked"
                ) from error

    def _load_selected(self) -> CodexOAuthCredentials:
        try:
            credentials = load_codex_oauth_credentials(self._auth_path)
        except (OSError, ValueError) as error:
            raise CodexCredentialFailure(
                "host Codex authentication could not be reconciled"
            ) from error
        if credentials.account_id != self._selected_account_id:
            raise CodexCredentialFailure(
                "host Codex ChatGPT account changed during this invocation"
            )
        return credentials


def load_codex_oauth_credentials(path: str) -> CodexOAuthCredentials:
    """Load canonical host OAuth state without retaining refresh or ID tokens."""

    auth_path = Path(path)
    try:
        document = json.loads(auth_path.read_text(encoding="utf-8"))
    except OSError:
        raise
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("host Codex auth.json is not valid UTF-8 JSON") from error
    if not isinstance(document, dict):
        raise ValueError("host Codex auth.json must contain a JSON object")

    auth_mode = document.get("auth_mode")
    if auth_mode not in {None, "chatgpt"}:
        raise ValueError("host Codex auth.json is not ChatGPT OAuth authentication")
    tokens = document.get("tokens")
    if not isinstance(tokens, dict):
        raise ValueError("host Codex auth.json has no ChatGPT OAuth tokens")

    access_token = _required_string(tokens, "access_token")
    id_token = _required_string(tokens, "id_token")
    _required_string(tokens, "refresh_token", allow_empty=True)
    account_id = _required_string(tokens, "account_id")
    metadata = _non_secret_account_metadata(id_token, account_id)

    account_identity = hashlib.sha256(account_id.encode("utf-8")).hexdigest()
    facade = {
        "auth_mode": "chatgptAuthTokens",
        "OPENAI_API_KEY": None,
        "tokens": {
            "id_token": _synthetic_id_token(metadata),
            "access_token": CODEX_OAUTH_PLACEHOLDER,
            "refresh_token": "",
            "account_id": account_id,
        },
    }
    return CodexOAuthCredentials(
        account_identity=account_identity,
        account_id=account_id,
        access_token=access_token,
        facade_json=json.dumps(
            facade, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ),
        expires_at=_access_token_expiry(access_token),
    )


def _required_string(
    document: dict[str, Any], name: str, *, allow_empty: bool = False
) -> str:
    value = document.get(name)
    if not isinstance(value, str) or (not allow_empty and not value):
        raise ValueError(f"host Codex auth.json has an invalid {name!r} field")
    return value


def _non_secret_account_metadata(id_token: str, account_id: str) -> dict[str, Any]:
    parts = id_token.split(".")
    if len(parts) != 3 or any(not part for part in parts):
        raise ValueError("host Codex auth.json has an invalid 'id_token' field")
    try:
        encoded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("host Codex auth.json has an invalid 'id_token' field") from error
    if not isinstance(payload, dict):
        raise ValueError("host Codex auth.json has an invalid 'id_token' field")

    raw_metadata = payload.get("https://api.openai.com/auth")
    if raw_metadata is None:
        raw_metadata = {}
    if not isinstance(raw_metadata, dict):
        raise ValueError("host Codex auth.json has invalid account metadata")

    claimed_account = raw_metadata.get("chatgpt_account_id")
    if claimed_account is not None and claimed_account != account_id:
        raise ValueError("host Codex auth.json has inconsistent account metadata")

    metadata: dict[str, Any] = {"chatgpt_account_id": account_id}
    for name in ("chatgpt_plan_type", "chatgpt_user_id", "user_id"):
        value = raw_metadata.get(name)
        if value is not None:
            if not isinstance(value, str):
                raise ValueError("host Codex auth.json has invalid account metadata")
            metadata[name] = value
    fedramp = raw_metadata.get("chatgpt_account_is_fedramp")
    if fedramp is not None:
        if not isinstance(fedramp, bool):
            raise ValueError("host Codex auth.json has invalid account metadata")
        metadata["chatgpt_account_is_fedramp"] = fedramp
    return metadata


def _synthetic_id_token(metadata: dict[str, Any]) -> str:
    header = _base64url_json({"alg": "none", "typ": "JWT"})
    payload = _base64url_json({"https://api.openai.com/auth": metadata})
    signature = base64.urlsafe_b64encode(b"libresbx-facade").rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.{signature}"


def _base64url_json(value: dict[str, Any]) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")
    return base64.urlsafe_b64encode(encoded).rstrip(b"=").decode("ascii")


def _access_token_expiry(access_token: str) -> float | None:
    """Read a JWT expiry when present while retaining opaque-token support."""

    parts = access_token.split(".")
    if len(parts) != 3:
        return None
    try:
        encoded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(
            "host Codex auth.json has an invalid 'access_token' field"
        ) from error
    expiry = payload.get("exp") if isinstance(payload, dict) else None
    if expiry is None:
        return None
    if (
        isinstance(expiry, bool)
        or not isinstance(expiry, (int, float))
        or not math.isfinite(expiry)
        or expiry <= 0
    ):
        raise ValueError(
            "host Codex auth.json has an invalid 'access_token' expiry"
        )
    return float(expiry)
