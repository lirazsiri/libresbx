"""Host-owned Codex OAuth parsing and guest-safe facade construction."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import selectors
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol


if os.name == "nt":
    from . import windows_host as fcntl
else:
    import fcntl

CODEX_OAUTH_SECRET_ENV = "CODEX_OAUTH_ACCESS_TOKEN"
CODEX_OAUTH_PLACEHOLDER = f"$MSB_{CODEX_OAUTH_SECRET_ENV}"
CODEX_REFRESH_LEAD_SECONDS = 5 * 60.0
CODEX_APP_SERVER_TIMEOUT_SECONDS = 15.0
CODEX_LOCK_TIMEOUT_SECONDS = CODEX_APP_SERVER_TIMEOUT_SECONDS + 1.0
CODEX_APP_SERVER_OUTPUT_LIMIT = 64 * 1024
_LOCK_POLL_SECONDS = 0.05
_CODEX_LAST_REFRESH = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T"
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})\Z"
)


class CodexCredentialFailure(RuntimeError):
    """A redacted failure at the trusted host credential boundary."""


class CodexAppServerProcess(Protocol):
    """The interaction surface needed for one official refresh exchange."""

    def send(self, message: Mapping[str, Any]) -> None: ...

    def receive(self, timeout: float) -> dict[str, Any]: ...

    def finish(self, timeout: float) -> int: ...

    def abort(self) -> None: ...


class _SubprocessCodexAppServer:
    """Bounded JSON-lines adapter around exactly one host Codex app-server."""

    def __init__(
        self, argv: tuple[str, ...], environment: Mapping[str, str]
    ) -> None:
        self._process = subprocess.Popen(
            argv,
            env=dict(environment),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if self._process.stdin is None or self._process.stdout is None:
            raise OSError("host Codex app-server pipes were not created")
        self._stdin = self._process.stdin
        self._stdout = self._process.stdout
        self._buffer = bytearray()
        self._received = 0
        self._selector = None if os.name == "nt" else selectors.DefaultSelector()
        if self._selector is not None:
            self._selector.register(self._stdout, selectors.EVENT_READ)

    def send(self, message: Mapping[str, Any]) -> None:
        payload = (
            json.dumps(message, separators=(",", ":"), ensure_ascii=True)
            + "\n"
        ).encode("ascii")
        self._stdin.write(payload)
        self._stdin.flush()

    def receive(self, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                encoded = bytes(self._buffer[:newline])
                del self._buffer[: newline + 1]
                try:
                    message = json.loads(encoded.decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError) as error:
                    raise ValueError("invalid app-server JSON") from error
                if not isinstance(message, dict):
                    raise ValueError("app-server message is not an object")
                return message

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(
                    ("codex", "app-server", "--listen", "stdio://"),
                    timeout,
                )
            if self._selector is None:
                from .windows_host import pipe_ready

                ready = pipe_ready(self._stdout.fileno(), remaining)
            else:
                ready = self._selector.select(remaining)
            if not ready:
                raise subprocess.TimeoutExpired(
                    ("codex", "app-server", "--listen", "stdio://"),
                    timeout,
                )
            allowance = CODEX_APP_SERVER_OUTPUT_LIMIT - self._received
            chunk = os.read(self._stdout.fileno(), min(4096, allowance + 1))
            if not chunk:
                raise ValueError("host Codex app-server closed its output")
            self._received += len(chunk)
            if self._received > CODEX_APP_SERVER_OUTPUT_LIMIT:
                raise ValueError("host Codex app-server output exceeded its limit")
            self._buffer.extend(chunk)

    def finish(self, timeout: float) -> int:
        self._stdin.close()
        try:
            return self._process.wait(timeout=timeout)
        finally:
            self._close_output()

    def abort(self) -> None:
        try:
            self._stdin.close()
        except OSError:
            pass
        if self._process.poll() is not None:
            self._close_output()
            return
        try:
            self._process.terminate()
            self._process.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            try:
                self._process.kill()
                self._process.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        finally:
            self._close_output()

    def _close_output(self) -> None:
        if self._selector is not None:
            self._selector.close()
        self._stdout.close()


def _start_codex_app_server(
    argv: tuple[str, ...], environment: Mapping[str, str]
) -> CodexAppServerProcess:
    return _SubprocessCodexAppServer(argv, environment)


def _remaining(deadline: float, monotonic: Callable[[], float]) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(
            ("codex", "app-server", "--listen", "stdio://"),
            CODEX_APP_SERVER_TIMEOUT_SECONDS,
        )
    return remaining


def _response(
    process: CodexAppServerProcess,
    identifier: int,
    *,
    deadline: float,
    monotonic: Callable[[], float],
) -> dict[str, Any]:
    while True:
        message = process.receive(_remaining(deadline, monotonic))
        if "id" not in message:
            continue
        actual = message.get("id")
        if (
            isinstance(actual, bool)
            or not isinstance(actual, int)
            or actual != identifier
        ):
            raise ValueError("host Codex app-server returned an unexpected response")
        if "error" in message or "result" not in message:
            raise CodexCredentialFailure(
                "host Codex could not refresh ChatGPT authentication"
            )
        return message


def _refresh_with_codex_app_server(
    environment: Mapping[str, str],
    *,
    start: Callable[
        [tuple[str, ...], Mapping[str, str]], CodexAppServerProcess
    ] = _start_codex_app_server,
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """Delegate one forced provider refresh to the official host Codex process."""

    argv = ("codex", "app-server", "--listen", "stdio://")
    process: CodexAppServerProcess | None = None
    finished = False
    deadline = monotonic() + CODEX_APP_SERVER_TIMEOUT_SECONDS
    try:
        process = start(argv, environment)
        process.send(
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
            }
        )
        _response(process, 0, deadline=deadline, monotonic=monotonic)
        process.send({"method": "initialized"})
        process.send(
            {
                "method": "account/read",
                "id": 1,
                "params": {"refreshToken": True},
            }
        )
        account_read = _response(
            process, 1, deadline=deadline, monotonic=monotonic
        )
        returncode = process.finish(_remaining(deadline, monotonic))
        finished = True
        if returncode != 0:
            raise CodexCredentialFailure(
                "host Codex could not refresh ChatGPT authentication"
            )
    except (ValueError, json.JSONDecodeError) as error:
        raise CodexCredentialFailure(
            "host Codex returned an invalid authentication response"
        ) from error
    except CodexCredentialFailure:
        raise
    except (OSError, subprocess.SubprocessError) as error:
        raise CodexCredentialFailure(
            "host Codex could not refresh ChatGPT authentication"
        ) from error
    finally:
        if process is not None and not finished:
            try:
                process.abort()
            except Exception:
                pass

    result = account_read.get("result")
    account = result.get("account") if isinstance(result, dict) else None
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        raise CodexCredentialFailure(
            "host Codex did not confirm the selected ChatGPT authentication"
        )


@dataclass(frozen=True)
class CodexCredentialDependencies:
    """Injected clock, process, and lock-poll seams for one preflight."""

    app_server: Callable[
        [tuple[str, ...], Mapping[str, str]], CodexAppServerProcess
    ] = _start_codex_app_server
    wall_clock: Callable[[], float] = time.time
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


@dataclass(frozen=True)
class CodexOAuthCredentials:
    """The narrow result of reading trusted host Codex authentication state."""

    account_identity: str
    account_id: str = field(repr=False)
    access_token: str = field(repr=False)
    facade_json: str = field(repr=False)


class CodexOAuthPreflight:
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

    def reconcile(
        self, *, initial: CodexOAuthCredentials | None = None
    ) -> CodexOAuthCredentials:
        """Return one usable canonical snapshot, refreshing once if necessary."""

        before, expires_at = (
            self._validate_selected(initial)
            if initial is not None
            else self._load_selected()
        )
        if not self._needs_refresh(expires_at):
            return before

        descriptor = self._open_lock()
        try:
            self._acquire_lock(descriptor)
            before, expires_at = self._load_selected()
            if not self._needs_refresh(expires_at):
                return before
            try:
                _refresh_with_codex_app_server(
                    self._environment,
                    start=self._dependencies.app_server,
                    monotonic=self._dependencies.monotonic,
                )
            except CodexCredentialFailure:
                raise
            except Exception as error:
                raise CodexCredentialFailure(
                    "host Codex could not refresh ChatGPT authentication"
                ) from error
            after, expires_at = self._load_selected()
            if self._needs_refresh(expires_at):
                raise CodexCredentialFailure(
                    "host Codex did not produce a usable ChatGPT access token"
                )
            return after
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def _needs_refresh(self, expires_at: float) -> bool:
        """Whether the trusted expiry is inside the configured refresh window."""

        return expires_at <= (
            self._dependencies.wall_clock() + self._refresh_lead_seconds
        )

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

    def _load_selected(self) -> tuple[CodexOAuthCredentials, float]:
        try:
            credentials = load_codex_oauth_credentials(self._auth_path)
            expires_at = _access_token_expiry(credentials.access_token)
        except (OSError, ValueError) as error:
            raise CodexCredentialFailure(
                "host Codex authentication could not be reconciled; sign in "
                "with host Codex again or update host Codex"
            ) from error
        if credentials.account_id != self._selected_account_id:
            raise CodexCredentialFailure(
                "host Codex ChatGPT account changed during this invocation"
            )
        if expires_at is None:
            raise CodexCredentialFailure(
                "host Codex access-token expiry is unavailable; sign in with "
                "host Codex again or update host Codex"
            )
        return credentials, expires_at

    def _validate_selected(
        self, credentials: CodexOAuthCredentials
    ) -> tuple[CodexOAuthCredentials, float]:
        if credentials.account_id != self._selected_account_id:
            raise CodexCredentialFailure(
                "host Codex ChatGPT account changed during this invocation"
            )
        expires_at = _access_token_expiry(credentials.access_token)
        if expires_at is None:
            raise CodexCredentialFailure(
                "host Codex access-token expiry is unavailable; sign in with "
                "host Codex again or update host Codex"
            )
        return credentials, expires_at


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
    last_refresh = document.get("last_refresh")
    if not is_valid_codex_last_refresh(last_refresh):
        raise ValueError(
            "host Codex auth.json has an invalid 'last_refresh' field"
        )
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
        "last_refresh": last_refresh,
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
    )


def is_valid_codex_last_refresh(value: Any) -> bool:
    """Whether a value has the RFC 3339 shape written by Codex auth storage."""

    if not isinstance(value, str) or _CODEX_LAST_REFRESH.fullmatch(value) is None:
        return False
    normalized = f"{value[:-1]}+00:00" if value.endswith("Z") else value
    try:
        datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return True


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
    """Read trusted JWT expiry for invocation preflight."""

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
