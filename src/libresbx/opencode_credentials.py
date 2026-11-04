"""Host OpenCode settings reduced to local endpoints and a protected OpenRouter key."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, build_opener

from .host_agents import _run_with_bounded_output


OPENROUTER_SECRET = "OPENROUTER_API_KEY"
OPENROUTER_PLACEHOLDER = "$MSB_OPENROUTER_API_KEY"
OPENROUTER_AUTHORITY = "openrouter.ai"
_OUTPUT_LIMIT = 64 * 1024


def _open_local_url(url: str, *, timeout: float):
    return build_opener(ProxyHandler({})).open(url, timeout=timeout)


@dataclass(frozen=True)
class OpenCodeDependencies:
    bounded_run: Callable = _run_with_bounded_output
    which: Callable = shutil.which
    urlopen: Callable = _open_local_url


@dataclass(frozen=True)
class OpenCodeSettings:
    config_json: str
    host_tcp_ports: tuple[int, ...]
    model: str
    openrouter_key: str | None = field(default=None, repr=False)


def _requested_model(command: Sequence[str], environment: Mapping[str, str]) -> str | None:
    arguments = iter(command)
    for argument in arguments:
        if argument == "--":
            break
        if argument in {"-m", "--model"}:
            return next(arguments, None)
        if argument.startswith("--model="):
            return argument.partition("=")[2]
    return environment.get("OPENCODE_MODEL")


def _host_config(environment: Mapping[str, str]) -> dict:
    import json5

    home = environment.get("HOME")
    if not home:
        raise ValueError("OpenCode requires HOME")
    config_home = environment.get("XDG_CONFIG_HOME")
    base = Path(config_home) if config_home and os.path.isabs(config_home) else Path(home) / ".config"
    result: dict = {}
    for extension in ("json", "jsonc"):
        path = base / "opencode" / f"opencode.{extension}"
        try:
            with path.open() as stream:
                source = stream.read(_OUTPUT_LIMIT + 1)
        except FileNotFoundError:
            continue
        except OSError:
            raise ValueError("Could not read host OpenCode configuration") from None
        if len(source) > _OUTPUT_LIMIT:
            raise ValueError("Host OpenCode configuration exceeds 64 KiB")
        try:
            document = json5.loads(source)
        except ValueError:
            raise ValueError("Host OpenCode configuration is not valid JSON/JSONC") from None
        if not isinstance(document, dict):
            raise ValueError("Host OpenCode configuration must be an object")
        result.update(document)
    return result


def load_openrouter_key(
    environment: Mapping[str, str], deps: OpenCodeDependencies | None = None
) -> str:
    deps = deps or OpenCodeDependencies()
    key = environment.get(OPENROUTER_SECRET)
    if key:
        return key
    executable = deps.which("opencode", path=environment.get("PATH"))
    if executable:
        try:
            completed = deps.bounded_run(
                (executable, "auth", "export", "openrouter"),
                env=dict(environment), timeout=15, output_limit=_OUTPUT_LIMIT,
            )
            if completed.returncode == 0:
                accounts = json.loads(completed.stdout)
                if isinstance(accounts, list):
                    active = [item for item in accounts if isinstance(item, dict) and item.get("active") is True and item.get("integrationID") == "openrouter"]
                    if len(active) == 1:
                        credential = active[0].get("value")
                        if isinstance(credential, dict) and credential.get("type") == "key" and isinstance(credential.get("key"), str) and credential["key"]:
                            return credential["key"]
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    raise ValueError("OpenRouter requires host OPENROUTER_API_KEY or an active OpenCode 2 OpenRouter login")


def _discover_ollama(
    environment: Mapping[str, str], deps: OpenCodeDependencies,
) -> tuple[str, tuple[str, ...]] | None:
    if deps.which("ollama", path=environment.get("PATH")) is None:
        return None
    endpoint = environment.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if "://" not in endpoint:
        endpoint = "http://" + endpoint
    try:
        url = urlsplit(endpoint)
        host = url.hostname
        if url.scheme not in {"http", "https"} or host not in {
            "localhost", "127.0.0.1", "::1", "0.0.0.0", "::",
        } or url.username is not None or url.password is not None:
            return None
        host = "::1" if host == "::" else "127.0.0.1" if host == "0.0.0.0" else host
        authority = f"[{host}]" if ":" in host else host
        endpoint = f"{url.scheme}://{authority}:{url.port or 11434}"
        with deps.urlopen(endpoint + "/api/tags", timeout=2) as response:
            data = response.read(_OUTPUT_LIMIT + 1)
        if len(data) > _OUTPUT_LIMIT:
            return None
        document = json.loads(data)
        models = document.get("models", [])
        if not isinstance(models, list):
            return None
        names = tuple(
            item["name"] for item in models
            if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
        )
        return endpoint + "/v1", names
    except (OSError, ValueError, AttributeError):
        return None


def resolve_opencode_settings(
    command: Sequence[str],
    environment: Mapping[str, str],
    *,
    dependencies: OpenCodeDependencies | None = None,
) -> OpenCodeSettings:
    """Never copy host credentials, plugins, hooks, services, or provider headers."""
    deps = dependencies or OpenCodeDependencies()
    source = _host_config(environment)
    model = _requested_model(command, environment) or source.get("model")
    providers = source.get("providers", source.get("provider", {}))
    if not isinstance(providers, dict):
        raise ValueError("Host OpenCode providers must be an object")
    if model is not None and not isinstance(model, str):
        raise ValueError("OpenCode model must use provider/model syntax")
    if model is None or (model.startswith("ollama/") and "ollama" not in providers):
        discovered = _discover_ollama(environment, deps)
        if discovered is not None:
            endpoint, names = discovered
            providers = {**providers, "ollama": {
                "settings": {"baseURL": endpoint},
                "models": dict.fromkeys(names, {}),
            }}
            if model is None:
                if not names:
                    raise ValueError("Host Ollama has no models; install one with 'ollama pull MODEL'")
                model = "ollama/" + names[0]
    model = model or "openrouter/openrouter/auto"
    if not isinstance(model, str) or "/" not in model or any(c in model for c in "\r\n\0"):
        raise ValueError("OpenCode model must use provider/model syntax")
    provider_id, model_id = model.split("/", 1)
    config: dict = {"$schema": "https://opencode.ai/config.json", "model": model, "providers": {}, "update": "disable"}
    key = None
    ports: tuple[int, ...] = ()
    if provider_id == "openrouter":
        key = load_openrouter_key(environment, deps)
        config["providers"]["openrouter"] = {
            "package": "@opencode/ai/providers/openrouter",
            "env": [OPENROUTER_SECRET],
            "settings": {"baseURL": "https://openrouter.ai/api/v1"},
            "models": {model_id: {}},
        }
    else:
        provider = providers.get(provider_id)
        if not isinstance(provider, dict):
            raise ValueError("Configure the selected local provider in host ~/.config/opencode/opencode.json")
        options = provider.get("settings", provider.get("options", {}))
        if not isinstance(options, dict):
            raise ValueError("Local OpenCode provider settings must be an object")
        try:
            url = urlsplit(options.get("baseURL", ""))
            port = url.port or (443 if url.scheme == "https" else 80)
            if url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1", "host.microsandbox.internal"} or url.username is not None or url.password is not None or url.query or url.fragment:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Local OpenCode baseURL must be a host loopback HTTP(S) endpoint without credentials") from None
        endpoint = urlunsplit((url.scheme, f"host.microsandbox.internal:{port}", url.path, "", ""))
        declared_models = provider.get("models", {})
        models = {name: {} for name in declared_models if isinstance(name, str)} if isinstance(declared_models, dict) else {}
        models.setdefault(model_id, {})
        config["providers"][provider_id] = {
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": endpoint},
            "models": models,
        }
        ports = (port,)
    return OpenCodeSettings(json.dumps(config, sort_keys=True, separators=(",", ":")), ports, model, key)
