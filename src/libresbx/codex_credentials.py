"""Host-owned Codex OAuth parsing and guest-safe facade construction."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


CODEX_OAUTH_SECRET_ENV = "CODEX_OAUTH_ACCESS_TOKEN"
CODEX_OAUTH_PLACEHOLDER = f"$MSB_{CODEX_OAUTH_SECRET_ENV}"


@dataclass(frozen=True)
class CodexOAuthCredentials:
    """The narrow result of reading trusted host Codex authentication state."""

    account_identity: str
    account_id: str = field(repr=False)
    access_token: str = field(repr=False)
    facade_json: str = field(repr=False)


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
