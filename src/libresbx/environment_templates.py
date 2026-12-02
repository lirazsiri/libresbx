"""Deterministic resolution of flat sandbox environment templates."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import shlex
import stat
import tempfile
from dataclasses import dataclass, field, replace
from typing import Literal

from .codex_credentials import (
    CODEX_OAUTH_PLACEHOLDER,
    is_valid_codex_last_refresh,
)
from .errors import InfrastructureFailure, OutputStream


_PINNED_IMAGE = re.compile(
    r"(?P<name>[^@\s]+)@sha256:(?P<digest>[0-9a-fA-F]{64})\Z"
)
_HASH_CHUNK_SIZE = 1024 * 1024
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_ARTIFACT_CACHE_SCHEMA = 1
_ARTIFACT_CACHE_NAMESPACE = "template-artifacts-v1"

BUILTIN_TEMPLATE_IMAGES = {
    "claude": "docker/sandbox-templates:claude-code-docker",
    "codex": "docker/sandbox-templates:codex-docker",
    "opencode": "docker/sandbox-templates:codex-docker",
}
BUILTIN_NON_DOCKER_TEMPLATE_IMAGES = {
    "claude": "docker/sandbox-templates:claude-code",
    "codex": "docker/sandbox-templates:codex",
    "opencode": "docker/sandbox-templates:codex",
}
BUILTIN_VNC_TEMPLATE_IMAGES = {
    "claude": "ghcr.io/liraz/vncsbx:proof-of-concept",
    "codex": "ghcr.io/liraz/vncsbx:proof-of-concept",
    "opencode": "ghcr.io/liraz/vncsbx:proof-of-concept",
}
BUILTIN_VNC_PUBLISHED_PORTS = ((6901, 6901),)
_BUILTIN_AGENT_INIT = "/usr/bin/tini"
_BUILTIN_AGENT_INIT_ARGUMENTS = ("--", "/bin/sleep", "infinity")
_BUILTIN_VNC_INIT = "/usr/bin/tini"
_BUILTIN_VNC_INIT_ARGUMENTS = (
    "--",
    "/usr/sbin/runuser",
    "-u",
    "agent",
    "--",
    "env",
    "HOME=/home/agent",
    "USER=agent",
    "vncsbx-start",
)
BUILTIN_TEMPLATE_ENTRYPOINTS: dict[str, tuple[str, ...]] = {
    "claude": (
        "claude",
        "--dangerously-skip-permissions",
        "--settings",
        '{"skipDangerousModePermissionPrompt":true}',
    ),
    "codex": ("codex", "--dangerously-bypass-approvals-and-sandbox"),
    "opencode": ("opencode", "--standalone", "--auto"),
}
_GLOBAL_MEMORY_FILES: tuple[tuple[str, str], ...] = (
    (".claude/CLAUDE.md", "/home/agent/.claude/CLAUDE.md"),
    (".codex/AGENTS.md", "/home/agent/.codex/AGENTS.md"),
)
_BUILTIN_TEMPLATE_MEMORIES: dict[str, tuple[tuple[str, str], ...]] = {
    "claude": _GLOBAL_MEMORY_FILES,
    "codex": _GLOBAL_MEMORY_FILES,
    "opencode": (),
}
_BUILTIN_TEMPLATE_CONFIG_FILES: dict[str, tuple[tuple[str, str], ...]] = {
    "opencode": (("opencode/cli.json", "/home/agent/.config/opencode/cli.json"),),
}
# Image-layer helper directories cannot always be renamed by Codex's janitor
# on overlayfs. Remove only unlocked stale entries before starting the agent.
_CODEX_STALE_HELPER_CLEANUP = '''if command -v flock >/dev/null 2>&1; then
for helper in "${CODEX_HOME:-$HOME/.codex}"/tmp/arg0-linux/*; do
    [ -d "$helper" ] && [ -f "$helper/.lock" ] || continue
    (flock -n 9 || exit 0; rm -rf -- "$helper") 9<"$helper/.lock" 2>/dev/null || :
done
fi
'''

__all__ = [
    "BUILTIN_TEMPLATE_IMAGES",
    "BUILTIN_NON_DOCKER_TEMPLATE_IMAGES",
    "BUILTIN_VNC_TEMPLATE_IMAGES",
    "ResolvedTemplate",
    "TemplateCopy",
    "TemplateRun",
    "builtin_template",
    "codex_oauth_facade_template",
    "overlay_builtin_template",
    "resolve_template",
    "template_exists",
]


@dataclass(frozen=True)
class TemplateCopy:
    """One validated host source and its normalized guest destination."""

    source: str
    destination: str
    kind: Literal["file", "directory"]


@dataclass(frozen=True)
class TemplateRun:
    """One exact shell-form preparation instruction and its source line."""

    command: str
    line: int
    verbose: bool = False
    path: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ResolvedTemplate:
    """An immutable environment plan with a content-derived identity."""

    path: str | None
    image: str | None
    copies: tuple[TemplateCopy, ...]
    digest: str | None
    runs: tuple[TemplateRun, ...] = ()
    environment: tuple[tuple[str, str], ...] = ()
    entrypoint: tuple[str, ...] | None = None
    command: tuple[str, ...] | None = None
    builtin_agent: Literal["codex", "claude", "opencode"] | None = None
    agent_fallback_run: TemplateRun | None = None
    builtin_state_copies: tuple[TemplateCopy, ...] = ()
    preparation_digest: str | None = None
    host_tcp_ports: tuple[int, ...] = ()
    published_tcp_ports: tuple[tuple[int, int], ...] = ()
    init: str | None = None
    init_arguments: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ParsedCopy:
    source: str
    destination: str
    line: int
    path: str | None = None


@dataclass(frozen=True)
class _HashedCopy:
    value: TemplateCopy
    artifact_digest: bytes | None


class _MetadataUnavailable(Exception):
    """A cheap fingerprint could not prove one stable supported tree."""


def resolve_template(
    selector: str,
    *,
    cwd: str,
    home: str,
    xdg_config_home: str | None,
    xdg_cache_home: str | None = None,
    project_template_directory: str | None = None,
    calculate_digest: bool = True,
    publish_cache: bool = True,
) -> ResolvedTemplate:
    """Resolve, validate, and hash one template using only injected paths."""

    normalized_cwd = _require_explicit_directory_path(cwd, "cwd")
    normalized_home = _require_explicit_directory_path(home, "home")
    if xdg_config_home is None:
        normalized_xdg = None
    else:
        try:
            raw_xdg = os.fspath(xdg_config_home)
        except TypeError:
            raw_xdg = xdg_config_home
        normalized_xdg = (
            None
            if raw_xdg == ""
            else _require_explicit_directory_path(raw_xdg, "xdg_config_home")
        )
    normalized_project_templates = (
        None
        if project_template_directory is None
        else _require_explicit_directory_path(
            project_template_directory, "project_template_directory"
        )
    )
    user_template_directory = _user_template_directory(
        normalized_home, normalized_xdg
    )
    artifact_cache = _artifact_cache_directory(
        normalized_home, xdg_cache_home
    )
    template_path = _resolve_selector(
        selector,
        cwd=normalized_cwd,
        home=normalized_home,
        xdg_config_home=normalized_xdg,
    )
    template_stat = _lstat_without_symlinks(
        template_path,
        location=template_path,
        subject="template",
    )
    if not stat.S_ISREG(template_stat.st_mode):
        raise _failure(template_path, "template is not a regular file")

    source = _read_template(template_path, template_stat)
    (
        image,
        parsed_copies,
        runs,
        environment,
        entrypoint,
        command,
        host_tcp_ports,
    ) = _parse_template(
        source,
        template_path=template_path,
        home=normalized_home,
        project_template_directory=normalized_project_templates,
        user_template_directory=user_template_directory,
    )
    _reject_destination_conflicts(parsed_copies)

    hashed_copies = tuple(
        _resolve_copy(
            item,
            template_path=template_path,
            artifact_cache=artifact_cache,
            calculate_digest=calculate_digest,
            publish_cache=publish_cache,
        )
        for item in parsed_copies
    )
    copies = tuple(item.value for item in hashed_copies)
    digest = (
        _template_digest(
            image, hashed_copies, runs, environment,
            host_tcp_ports=host_tcp_ports,
        )
        if calculate_digest
        else None
    )
    preparation_digest = (
        _template_preparation_digest(
            image, hashed_copies, runs,
            host_tcp_ports=host_tcp_ports,
        )
        if calculate_digest
        else None
    )
    return ResolvedTemplate(
        template_path,
        image,
        copies,
        digest,
        runs,
        environment,
        entrypoint,
        command,
        preparation_digest=preparation_digest,
        host_tcp_ports=host_tcp_ports,
    )


def template_exists(
    selector: str,
    *,
    cwd: str,
    home: str,
    xdg_config_home: str | None,
) -> bool:
    """Return whether one injected-path selector exists without reading it."""

    normalized_cwd = _require_explicit_directory_path(cwd, "cwd")
    normalized_home = _require_explicit_directory_path(home, "home")
    if xdg_config_home is None:
        normalized_xdg = None
    else:
        try:
            raw_xdg = os.fspath(xdg_config_home)
        except TypeError:
            raw_xdg = xdg_config_home
        normalized_xdg = (
            None
            if raw_xdg == ""
            else _require_explicit_directory_path(raw_xdg, "xdg_config_home")
        )
    template_path = _resolve_selector(
        selector,
        cwd=normalized_cwd,
        home=normalized_home,
        xdg_config_home=normalized_xdg,
    )
    try:
        _lstat_without_symlinks(
            template_path,
            location=template_path,
            subject="template",
        )
    except InfrastructureFailure as error:
        if isinstance(error.__cause__, FileNotFoundError):
            return False
        raise
    return True


def builtin_template(
    name: str,
    *,
    home: str | None = None,
    docker: bool = True,
    vnc: bool = False,
    xdg_config_home: str | None = None,
    xdg_cache_home: str | None = None,
    calculate_digest: bool = True,
    publish_cache: bool = True,
) -> ResolvedTemplate | None:
    """Return the shipped default template for a known agent name, if any."""

    if vnc:
        images = BUILTIN_VNC_TEMPLATE_IMAGES
    elif docker:
        images = BUILTIN_TEMPLATE_IMAGES
    else:
        images = BUILTIN_NON_DOCKER_TEMPLATE_IMAGES
    image = images.get(name)
    if image is None:
        return None
    command = BUILTIN_TEMPLATE_ENTRYPOINTS[name]
    package = {
        "claude": "@anthropic-ai/claude-code@latest",
        "codex": "@openai/codex@latest",
        "opencode": "@opencode/cli@latest",
    }[name]
    runs = (TemplateRun(_CODEX_STALE_HELPER_CLEANUP, 0),) if name == "codex" else ()
    fallback_run = TemplateRun(
        f"if command -v {name} >/dev/null 2>&1 && {name} --version >/dev/null 2>&1; "
        f"then printf '%s\\n' 'Using {name} already installed in the image'; "
        f"else npm install --global {package}; fi",
        1, verbose=True,
    )
    artifact_cache = (
        _artifact_cache_directory(home, xdg_cache_home)
        if home is not None and os.path.isabs(home)
        else None
    )
    hashed_copies = _resolve_builtin_state(
        name,
        home,
        xdg_config_home=xdg_config_home,
        artifact_cache=artifact_cache,
        calculate_digest=calculate_digest,
        publish_cache=publish_cache,
    )
    copies = tuple(item.value for item in hashed_copies)
    digest = (
        _template_digest(image, hashed_copies, (fallback_run, *runs), ())
        if calculate_digest
        else None
    )
    preparation_digest = (
        _template_preparation_digest(image, hashed_copies, runs)
        if calculate_digest
        else None
    )
    return ResolvedTemplate(
        path=None,
        image=image,
        copies=copies,
        digest=digest,
        runs=runs,
        entrypoint=None,
        command=command,
        builtin_agent=name,
        agent_fallback_run=fallback_run,
        builtin_state_copies=copies,
        preparation_digest=preparation_digest,
        published_tcp_ports=(BUILTIN_VNC_PUBLISHED_PORTS if vnc else ()),
        init=(_BUILTIN_VNC_INIT if vnc else _BUILTIN_AGENT_INIT),
        init_arguments=(
            _BUILTIN_VNC_INIT_ARGUMENTS
            if vnc
            else _BUILTIN_AGENT_INIT_ARGUMENTS
        ),
    )


def opencode_config_template(
    template: ResolvedTemplate,
    *,
    config_json: str,
    host_tcp_ports: tuple[int, ...],
) -> ResolvedTemplate:
    """Install a guest-only OpenCode configuration containing no host keys."""
    if template.builtin_agent != "opencode":
        raise ValueError("OpenCode configuration requires built-in OpenCode provenance")
    destination = "/home/agent/.config/opencode/opencode.json"
    command = (
        "umask 077; mkdir -p /home/agent/.config/opencode && "
        f"printf '%s\\n' {shlex.quote(config_json)} > {destination}"
    )
    ports = tuple(sorted(set((*template.host_tcp_ports, *host_tcp_ports))))
    def digest(base: str | None) -> str | None:
        if base is None:
            return None
        return hashlib.sha256(json.dumps(
            ["libresbx-opencode-config-v1", base, config_json, ports],
            separators=(",", ":"),
        ).encode()).hexdigest()
    return replace(
        template,
        runs=(*template.runs, TemplateRun(command, 0)),
        digest=digest(template.digest),
        preparation_digest=digest(template.preparation_digest),
        host_tcp_ports=ports,
    )


def codex_oauth_facade_template(
    template: ResolvedTemplate,
    *,
    destination: str,
    facade_json: str,
) -> ResolvedTemplate:
    """Append deterministic guest-only Codex OAuth facade preparation."""

    if template.builtin_agent != "codex":
        raise ValueError("Codex OAuth facade requires built-in Codex provenance")
    if (
        not posixpath.isabs(destination)
        or posixpath.normpath(destination) != destination
        or not destination.endswith("/.codex/auth.json")
    ):
        raise ValueError("Codex OAuth facade destination must be an absolute auth.json")
    try:
        facade = json.loads(facade_json)
    except json.JSONDecodeError as error:
        raise ValueError("Codex OAuth facade must be valid JSON") from error
    if not isinstance(facade, dict):
        raise ValueError("Codex OAuth facade must be a JSON object")
    tokens = facade.get("tokens")
    if (
        set(facade)
        != {"auth_mode", "OPENAI_API_KEY", "last_refresh", "tokens"}
        or facade.get("auth_mode") != "chatgptAuthTokens"
        or facade.get("OPENAI_API_KEY") is not None
        or not is_valid_codex_last_refresh(facade.get("last_refresh"))
        or not isinstance(tokens, dict)
        or set(tokens)
        != {"id_token", "access_token", "refresh_token", "account_id"}
        or tokens.get("access_token") != CODEX_OAUTH_PLACEHOLDER
        or tokens.get("refresh_token") != ""
        or not isinstance(tokens.get("id_token"), str)
        or not isinstance(tokens.get("account_id"), str)
        or not tokens["account_id"]
    ):
        raise ValueError("Codex OAuth facade has an unsupported shape")

    parent = posixpath.dirname(destination)
    command = (
        f"umask 077; mkdir -p {shlex.quote(parent)} && "
        f"printf '%s\\n' {shlex.quote(facade_json)} > {shlex.quote(destination)}"
    )
    instruction = TemplateRun(command, 0)
    hasher = hashlib.sha256()
    _frame(hasher, b"libresbx-codex-oauth-facade-v1")
    if template.digest is None:
        digest = None
    else:
        _frame(hasher, template.digest.encode("ascii"))
        _frame(hasher, destination.encode("utf-8"))
        _frame(hasher, facade_json.encode("utf-8"))
        digest = hasher.hexdigest()
    preparation_hasher = hashlib.sha256()
    preparation_digest = None
    if template.preparation_digest is not None:
        _frame(preparation_hasher, b"libresbx-codex-oauth-facade-preparation-v1")
        _frame(
            preparation_hasher,
            template.preparation_digest.encode("ascii"),
        )
        _frame(preparation_hasher, destination.encode("utf-8"))
        _frame(preparation_hasher, facade_json.encode("utf-8"))
        preparation_digest = preparation_hasher.hexdigest()
    return replace(
        template,
        digest=digest,
        preparation_digest=preparation_digest,
        runs=(*template.runs, instruction),
    )


def overlay_builtin_template(
    name: str,
    overlay: ResolvedTemplate,
    *,
    home: str | None = None,
    docker: bool = True,
    vnc: bool = False,
    xdg_config_home: str | None = None,
    xdg_cache_home: str | None = None,
    calculate_digest: bool = True,
    publish_cache: bool = True,
) -> ResolvedTemplate:
    """Compose one no-FROM named template over a shipped agent template."""

    base = builtin_template(
        name,
        home=home,
        docker=docker,
        vnc=vnc,
        xdg_config_home=xdg_config_home,
        xdg_cache_home=xdg_cache_home,
        calculate_digest=calculate_digest,
        publish_cache=publish_cache,
    )
    if base is None or overlay.image is not None:
        raise ValueError("built-in overlays require a known agent and no FROM")
    hasher = hashlib.sha256()
    _frame(hasher, b"libresbx-builtin-template-overlay-v1")
    digest = None
    if base.digest is not None and overlay.digest is not None:
        _frame(hasher, base.digest.encode("ascii"))
        _frame(hasher, overlay.digest.encode("ascii"))
        digest = hasher.hexdigest()
    preparation_hasher = hashlib.sha256()
    preparation_digest = None
    if (
        base.preparation_digest is not None
        and overlay.preparation_digest is not None
    ):
        _frame(
            preparation_hasher,
            b"libresbx-builtin-template-overlay-preparation-v1",
        )
        _frame(
            preparation_hasher,
            base.preparation_digest.encode("ascii"),
        )
        _frame(
            preparation_hasher,
            overlay.preparation_digest.encode("ascii"),
        )
        preparation_digest = preparation_hasher.hexdigest()
    return ResolvedTemplate(
        overlay.path,
        base.image,
        (*base.copies, *overlay.copies),
        digest,
        overlay.runs,
        overlay.environment,
        overlay.entrypoint if overlay.entrypoint is not None else base.entrypoint,
        overlay.command if overlay.command is not None else base.command,
        builtin_agent=base.builtin_agent,
        agent_fallback_run=base.agent_fallback_run,
        builtin_state_copies=base.builtin_state_copies,
        preparation_digest=preparation_digest,
        host_tcp_ports=overlay.host_tcp_ports,
        published_tcp_ports=(
            *base.published_tcp_ports,
            *overlay.published_tcp_ports,
        ),
        init=base.init,
        init_arguments=base.init_arguments,
    )


def _resolve_builtin_state(
    name: str,
    home: str | None,
    *,
    xdg_config_home: str | None,
    artifact_cache: str | None,
    calculate_digest: bool,
    publish_cache: bool,
) -> tuple[_HashedCopy, ...]:
    if home is None or not os.path.isabs(home):
        return ()
    resolved: list[_HashedCopy] = []
    config_home = (
        xdg_config_home
        if xdg_config_home and os.path.isabs(xdg_config_home)
        else os.path.join(home, ".config")
    )
    sources = [
        (os.path.join(home, *relative.split("/")), destination)
        for relative, destination in _BUILTIN_TEMPLATE_MEMORIES[name]
    ]
    sources.extend(
        (os.path.join(config_home, *relative.split("/")), destination)
        for relative, destination in _BUILTIN_TEMPLATE_CONFIG_FILES.get(name, ())
    )
    for source_path, destination in sources:
        source = os.path.realpath(source_path)
        if not os.path.isfile(source):
            continue
        resolved.append(
            _resolve_copy(
                _ParsedCopy(source, destination, 1),
                template_path=f"<builtin:{name}>",
                artifact_cache=artifact_cache,
                calculate_digest=calculate_digest,
                publish_cache=publish_cache,
            )
        )
    return tuple(resolved)


def _require_explicit_directory_path(value: str, name: str) -> str:
    try:
        path = os.fspath(value)
    except TypeError as error:
        raise InfrastructureFailure(
            f"Error: environment template {name} must be an absolute path",
            stream=OutputStream.STDERR,
        ) from error
    if not isinstance(path, str) or not os.path.isabs(path):
        raise InfrastructureFailure(
            f"Error: environment template {name} must be an absolute path",
            stream=OutputStream.STDERR,
        )
    return _normalize_host_path(path)


def _normalize_host_path(value: str, *, base: str | None = None) -> str:
    candidate = value if os.path.isabs(value) else os.path.join(base or "", value)
    normalized = os.path.normpath(candidate)
    return f"{os.path.sep}{normalized.lstrip(os.path.sep)}"


def _resolve_selector(
    selector: str,
    *,
    cwd: str,
    home: str,
    xdg_config_home: str | None,
) -> str:
    try:
        value = os.fspath(selector)
    except TypeError as error:
        raise InfrastructureFailure(
            "Error: environment template selector must be a string",
            stream=OutputStream.STDERR,
        ) from error
    if not isinstance(value, str) or not value:
        raise InfrastructureFailure(
            "Error: environment template selector must not be empty",
            stream=OutputStream.STDERR,
        )

    basename = os.path.basename(value.rstrip(os.sep))
    if not basename or os.path.splitext(basename)[1]:
        raise InfrastructureFailure(
            f"Error: environment template selector must be extensionless: {value}",
            stream=OutputStream.STDERR,
        )

    if os.path.isabs(value):
        return _normalize_host_path(value)
    if value.startswith(f".{os.sep}"):
        return _normalize_host_path(value, base=cwd)
    if os.sep in value or value in {".", ".."}:
        raise InfrastructureFailure(
            "Error: environment template selector must be a simple name, an "
            f"absolute path, or a ./relative path: {value}",
            stream=OutputStream.STDERR,
        )

    return _normalize_host_path(
        value,
        base=_user_template_directory(home, xdg_config_home),
    )


def _user_template_directory(home: str, xdg_config_home: str | None) -> str:
    config_home = xdg_config_home or _normalize_host_path(".config", base=home)
    return _normalize_host_path(
        os.path.join("libresbx", "templates"),
        base=config_home,
    )


def _read_template(path: str, expected: os.stat_result) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise _failure(path, f"cannot read template: {error.strerror or error}") from error
    try:
        observed = os.fstat(descriptor)
        if not stat.S_ISREG(observed.st_mode) or not _same_file(expected, observed):
            raise _failure(path, "template changed while it was being resolved")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            data = stream.read()
    except OSError as error:
        raise _failure(path, f"cannot read template: {error.strerror or error}") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise _failure(path, "template is not valid UTF-8") from error


def _parse_template(
    source: str,
    *,
    template_path: str,
    home: str,
    project_template_directory: str | None,
    user_template_directory: str,
) -> tuple[
    str | None,
    tuple[_ParsedCopy, ...],
    tuple[TemplateRun, ...],
    tuple[tuple[str, str], ...],
    tuple[str, ...] | None,
    tuple[str, ...] | None,
    tuple[int, ...],
]:
    copies: list[_ParsedCopy] = []
    runs: list[TemplateRun] = []
    environment: dict[str, tuple[str, str, int]] = {}
    host_tcp_ports: set[int] = set()
    image, entrypoint, command = _parse_source(
        source,
        source_path=template_path,
        home=home,
        project_template_directory=project_template_directory,
        user_template_directory=user_template_directory,
        copies=copies,
        runs=runs,
        environment=environment,
        host_tcp_ports=host_tcp_ports,
        fragment=False,
    )
    return (
        image,
        tuple(copies),
        tuple(runs),
        tuple(
            (name, value)
            for name, (value, _path, _line) in environment.items()
        ),
        entrypoint,
        command,
        tuple(sorted(host_tcp_ports)),
    )


def _parse_source(
    source: str,
    *,
    source_path: str,
    home: str,
    project_template_directory: str | None,
    user_template_directory: str,
    copies: list[_ParsedCopy],
    runs: list[TemplateRun],
    environment: dict[str, tuple[str, str, int]],
    host_tcp_ports: set[int],
    fragment: bool,
) -> tuple[
    str | None,
    tuple[str, ...] | None,
    tuple[str, ...] | None,
]:
    image: str | None = None
    entrypoint: tuple[str, ...] | None = None
    command: tuple[str, ...] | None = None
    include_seen = False
    for line_number, line in enumerate(source.splitlines(), start=1):
        location = f"{source_path}:{line_number}"
        leading_stripped = line.lstrip()
        if not leading_stripped or leading_stripped.startswith("#"):
            continue
        if leading_stripped == "RUN":
            raise _failure(location, "RUN requires a nonempty shell command")
        if leading_stripped.startswith("RUN") and len(leading_stripped) > 3:
            separator = leading_stripped[3]
            if separator.isspace():
                payload = leading_stripped[4:].lstrip()
                if not payload:
                    raise _failure(location, "RUN requires a nonempty shell command")
                verbose = False
                if payload == "--verbose":
                    raise _failure(
                        location,
                        "RUN --verbose requires a nonempty shell command",
                    )
                if payload.startswith("--verbose") and len(payload) > 9:
                    option_separator = payload[9]
                    if option_separator.isspace():
                        verbose = True
                        payload = payload[10:].lstrip()
                        if not payload:
                            raise _failure(
                                location,
                                "RUN --verbose requires a nonempty shell command",
                            )
                if "\0" in payload:
                    raise _failure(location, "RUN command contains a NUL byte")
                runs.append(
                    TemplateRun(
                        payload,
                        line_number,
                        verbose=verbose,
                        path=source_path,
                    )
                )
                continue
        if leading_stripped.startswith("ENTRYPOINT") and (
            len(leading_stripped) == 10 or leading_stripped[10].isspace()
        ):
            if fragment:
                raise _failure(
                    location, "ENTRYPOINT is not allowed in an INCLUDE fragment"
                )
            if entrypoint is not None:
                raise _failure(location, "ENTRYPOINT may appear at most once")
            entrypoint = _parse_entrypoint(leading_stripped[10:], location)
            continue
        if leading_stripped.startswith("CMD") and (
            len(leading_stripped) == 3 or leading_stripped[3].isspace()
        ):
            if fragment:
                raise _failure(location, "CMD is not allowed in an INCLUDE fragment")
            if command is not None:
                raise _failure(location, "CMD may appear at most once")
            command = _parse_entrypoint(leading_stripped[3:], location)
            continue
        try:
            words = shlex.split(line, comments=True, posix=True)
        except ValueError as error:
            raise _failure(location, f"invalid quoting: {error}") from error
        if not words:
            continue

        directive, *arguments = words
        if directive == "INCLUDE":
            if fragment:
                raise _failure(
                    location, "INCLUDE is not allowed in an INCLUDE fragment"
                )
            if len(arguments) != 1:
                raise _failure(
                    location, "INCLUDE requires exactly one fragment name"
                )
            _validate_include_name(arguments[0], location)
            if include_seen:
                raise _failure(location, "INCLUDE may appear at most once")
            include_seen = True
            fragment_path, fragment_source = _resolve_fragment(
                arguments[0],
                location=location,
                project_template_directory=project_template_directory,
                user_template_directory=user_template_directory,
            )
            _parse_source(
                fragment_source,
                source_path=fragment_path,
                home=home,
                project_template_directory=project_template_directory,
                user_template_directory=user_template_directory,
                copies=copies,
                runs=runs,
                environment=environment,
                host_tcp_ports=host_tcp_ports,
                fragment=True,
            )
            continue
        if directive == "ALLOW_HOST_TCP":
            if len(arguments) != 1:
                raise _failure(
                    location, "ALLOW_HOST_TCP requires exactly one TCP port"
                )
            try:
                port = int(arguments[0], 10)
            except ValueError as error:
                raise _failure(
                    location, "ALLOW_HOST_TCP port must be an integer"
                ) from error
            if not 1 <= port <= 65535:
                raise _failure(
                    location, "ALLOW_HOST_TCP port must be between 1 and 65535"
                )
            if port in host_tcp_ports:
                raise _failure(location, f"ALLOW_HOST_TCP duplicates port {port}")
            host_tcp_ports.add(port)
            continue
        if directive == "FROM":
            if fragment:
                raise _failure(
                    location, "FROM is not allowed in an INCLUDE fragment"
                )
            if len(arguments) != 1:
                raise _failure(location, "FROM requires exactly one image")
            if image is not None:
                raise _failure(location, "FROM may appear at most once")
            image = _normalize_image(arguments[0], location)
            continue
        if directive == "COPY":
            if len(arguments) != 2:
                raise _failure(
                    location,
                    "COPY requires exactly one source and one destination",
                )
            copy_source = _resolve_copy_source(
                arguments[0],
                home=home,
                location=location,
            )
            destination = _normalize_destination(arguments[1], location)
            copies.append(
                _ParsedCopy(copy_source, destination, line_number, path=source_path)
            )
            continue
        if directive == "ENV":
            if len(arguments) != 1 or "=" not in arguments[0]:
                raise _failure(location, "ENV requires one NAME=value assignment")
            name, value = arguments[0].split("=", 1)
            if _ENVIRONMENT_NAME.fullmatch(name) is None:
                raise _failure(location, "ENV has an invalid environment name")
            if "\x00" in value:
                raise _failure(location, "ENV contains a NUL byte")
            if name in environment:
                raise _failure(location, f"ENV duplicates {name!r}")
            environment[name] = (value, source_path, line_number)
            continue
        raise _failure(location, f"unknown instruction: {directive}")
    return image, entrypoint, command


def _validate_include_name(name: str, location: str) -> None:
    basename = os.path.basename(name.rstrip(os.sep))
    if (
        not name
        or "\x00" in name
        or os.path.isabs(name)
        or os.sep in name
        or name in {".", ".."}
        or not basename
        or os.path.splitext(basename)[1]
    ):
        raise _failure(
            location,
            "INCLUDE fragment name must be a simple extensionless name",
        )


def _resolve_fragment(
    name: str,
    *,
    location: str,
    project_template_directory: str | None,
    user_template_directory: str,
) -> tuple[str, str]:
    directories = tuple(
        directory
        for directory in (project_template_directory, user_template_directory)
        if directory is not None
    )
    for directory in directories:
        path = _normalize_host_path(name, base=directory)
        try:
            fragment_stat = _lstat_without_symlinks(
                path,
                location=location,
                subject=f"INCLUDE fragment {name!r}",
            )
        except InfrastructureFailure as error:
            if isinstance(error.__cause__, FileNotFoundError):
                continue
            raise
        if not stat.S_ISREG(fragment_stat.st_mode):
            raise _failure(
                location,
                f"INCLUDE fragment is not a regular file: {path}",
            )
        return path, _read_template(path, fragment_stat)
    raise _failure(location, f"INCLUDE fragment does not exist: {name}")


def _parse_entrypoint(remainder: str, location: str) -> tuple[str, ...]:
    payload = remainder.strip()
    if not payload:
        raise _failure(location, "ENTRYPOINT requires a JSON argv array")
    try:
        decoded = json.loads(payload)
    except json.JSONDecodeError as error:
        raise _failure(
            location,
            f"ENTRYPOINT argv is invalid JSON at column {error.colno}",
        ) from error
    if (
        not isinstance(decoded, list)
        or not decoded
        or any(not isinstance(item, str) or not item for item in decoded)
    ):
        raise _failure(
            location,
            "ENTRYPOINT argv must be a nonempty JSON array of nonempty strings",
        )
    if any("\x00" in item for item in decoded):
        raise _failure(location, "ENTRYPOINT argv contains a NUL byte")
    return tuple(decoded)


def _normalize_image(image: str, location: str) -> str:
    if not image or any(character.isspace() for character in image) or "\x00" in image:
        raise _failure(location, "FROM image must not be empty or contain whitespace")
    pinned = _PINNED_IMAGE.fullmatch(image)
    if pinned is not None:
        return f"{pinned.group('name')}@sha256:{pinned.group('digest').lower()}"
    if "@" in image:
        raise _failure(
            location,
            "FROM image digest must be a complete @sha256: digest",
        )
    return image


def _resolve_copy_source(
    value: str,
    *,
    home: str,
    location: str,
) -> str:
    if value == "~":
        return home
    if value.startswith(f"~{os.sep}"):
        return _normalize_host_path(value[2:], base=home)
    if value.startswith("~"):
        raise _failure(location, "COPY source does not support named-home expansion")
    if not os.path.isabs(value):
        raise _failure(
            location,
            "COPY source must be an absolute host path or start with ~/",
        )
    return _normalize_host_path(value)


def _normalize_destination(value: str, location: str) -> str:
    if not posixpath.isabs(value):
        raise _failure(location, "COPY destination must be an absolute guest path")
    normalized = posixpath.normpath(f"/{value.lstrip('/')}")
    if "\x00" in normalized:
        raise _failure(location, "COPY destination contains a NUL byte")
    return normalized


def _reject_destination_conflicts(copies: tuple[_ParsedCopy, ...]) -> None:
    ordered = sorted(copies, key=lambda item: item.destination)
    for position, current in enumerate(ordered):
        for other in ordered[:position]:
            if _guest_path_contains(other.destination, current.destination):
                location = f"{current.path or '<builtin>'}:{current.line}"
                raise _failure(
                    location,
                    "COPY destination overlaps another template destination: "
                    f"{current.destination} and {other.destination}",
                )


def _guest_path_contains(parent: str, child: str) -> bool:
    if parent == child or parent == "/":
        return True
    return child.startswith(f"{parent.rstrip('/')}/")


def _resolve_copy(
    item: _ParsedCopy,
    *,
    template_path: str,
    artifact_cache: str | None = None,
    calculate_digest: bool = True,
    publish_cache: bool = True,
) -> _HashedCopy:
    location = f"{item.path or template_path}:{item.line}"
    source_stat = _lstat_without_symlinks(
        item.source,
        location=location,
        subject="COPY source",
    )
    if stat.S_ISREG(source_stat.st_mode):
        kind: Literal["file", "directory"] = "file"
    elif stat.S_ISDIR(source_stat.st_mode):
        kind = "directory"
    else:
        raise _failure(
            location,
            f"COPY source is not a regular file or directory: {item.source}",
        )
    artifact_digest = (
        _artifact_digest(
            item.source,
            source_stat,
            location=location,
            cache_directory=artifact_cache,
            publish_cache=publish_cache,
        )
        if calculate_digest
        else None
    )
    return _HashedCopy(
        TemplateCopy(item.source, item.destination, kind),
        artifact_digest,
    )


def _artifact_cache_directory(home: str, xdg_cache_home: str | None) -> str:
    if xdg_cache_home in {None, ""}:
        root = os.path.join(home, ".cache")
    else:
        try:
            root = os.fspath(xdg_cache_home)
        except TypeError as error:
            raise InfrastructureFailure(
                "Error: environment template xdg_cache_home must be an absolute path",
                stream=OutputStream.STDERR,
            ) from error
        if not isinstance(root, str) or not os.path.isabs(root):
            raise InfrastructureFailure(
                "Error: environment template xdg_cache_home must be an absolute path",
                stream=OutputStream.STDERR,
            )
    return os.path.join(root, "libresbx", _ARTIFACT_CACHE_NAMESPACE)


def _artifact_digest(
    path: str,
    expected: os.stat_result,
    *,
    location: str,
    cache_directory: str | None,
    publish_cache: bool,
) -> bytes:
    if cache_directory is None:
        return _hash_artifact(path, expected, location=location)
    try:
        fingerprint = _metadata_fingerprint(path, expected)
    except _MetadataUnavailable:
        return _hash_artifact(path, expected, location=location)
    cached = _read_artifact_digest(cache_directory, path, fingerprint)
    if cached is not None:
        try:
            current = os.lstat(path)
            confirmed = _metadata_fingerprint(path, current)
        except (OSError, _MetadataUnavailable):
            return _hash_artifact(path, expected, location=location)
        if confirmed == fingerprint:
            return cached
        expected = current
        fingerprint = confirmed
    digest = _hash_artifact(path, expected, location=location)
    try:
        current = os.lstat(path)
        confirmed = _metadata_fingerprint(path, current)
    except (OSError, _MetadataUnavailable):
        return digest
    if confirmed == fingerprint and publish_cache:
        _write_artifact_digest(cache_directory, path, fingerprint, digest)
    return digest


def _metadata_fingerprint(path: str, expected: os.stat_result) -> str:
    hasher = hashlib.sha256()
    _frame(hasher, b"libresbx-template-artifact-metadata-v1")
    _fingerprint_node(hasher, path, (), expected)
    return hasher.hexdigest()


def _fingerprint_node(
    hasher: object,
    path: str,
    relative: tuple[str, ...],
    expected: os.stat_result,
) -> None:
    if stat.S_ISLNK(expected.st_mode) or not (
        stat.S_ISREG(expected.st_mode) or stat.S_ISDIR(expected.st_mode)
    ):
        raise _MetadataUnavailable
    _frame(hasher, b"/".join(os.fsencode(part) for part in relative))
    _frame(hasher, b"file" if stat.S_ISREG(expected.st_mode) else b"directory")
    for value in _metadata_values(expected):
        _frame(hasher, str(value).encode("ascii"))
    if stat.S_ISDIR(expected.st_mode):
        try:
            with os.scandir(path) as iterator:
                entries = sorted(iterator, key=lambda item: os.fsencode(item.name))
        except OSError as error:
            raise _MetadataUnavailable from error
        _frame(hasher, len(entries).to_bytes(8, "big"))
        for entry in entries:
            entry_path = os.path.join(path, entry.name)
            try:
                observed = entry.stat(follow_symlinks=False)
            except OSError as error:
                raise _MetadataUnavailable from error
            _fingerprint_node(
                hasher,
                entry_path,
                (*relative, entry.name),
                observed,
            )
    try:
        after = os.lstat(path)
    except OSError as error:
        raise _MetadataUnavailable from error
    if _metadata_values(expected) != _metadata_values(after):
        raise _MetadataUnavailable


def _metadata_values(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _artifact_cache_path(cache_directory: str, source: str) -> str:
    key = hashlib.sha256(
        f"{_ARTIFACT_CACHE_SCHEMA}\0{source}".encode("utf-8", "surrogateescape")
    ).hexdigest()
    return os.path.join(cache_directory, f"{key}.json")


def _read_artifact_digest(
    cache_directory: str,
    source: str,
    fingerprint: str,
) -> bytes | None:
    try:
        with open(_artifact_cache_path(cache_directory, source)) as cached:
            document = json.load(cached)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "source", "fingerprint", "digest"}
        or document.get("schema") != _ARTIFACT_CACHE_SCHEMA
        or document.get("source") != source
        or document.get("fingerprint") != fingerprint
    ):
        return None
    digest = document.get("digest")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        return None
    return bytes.fromhex(digest)


def _write_artifact_digest(
    cache_directory: str,
    source: str,
    fingerprint: str,
    digest: bytes,
) -> None:
    temporary: str | None = None
    try:
        os.makedirs(cache_directory, mode=0o700, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".artifact-",
            suffix=".tmp",
            dir=cache_directory,
        )
        document = {
            "schema": _ARTIFACT_CACHE_SCHEMA,
            "source": source,
            "fingerprint": fingerprint,
            "digest": digest.hex(),
        }
        with os.fdopen(descriptor, "w") as output:
            json.dump(document, output, sort_keys=True, separators=(",", ":"))
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, _artifact_cache_path(cache_directory, source))
        temporary = None
    except OSError:
        return
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _lstat_without_symlinks(
    path: str,
    *,
    location: str,
    subject: str,
) -> os.stat_result:
    current = os.path.sep
    final_stat: os.stat_result | None = None
    components = tuple(part for part in path.split(os.path.sep) if part)
    for index, component in enumerate(components):
        current = os.path.join(current, component)
        try:
            observed = os.lstat(current)
        except FileNotFoundError as error:
            raise _failure(location, f"{subject} does not exist: {path}") from error
        except ValueError as error:
            raise _failure(location, f"{subject} has an invalid path: {path}") from error
        except OSError as error:
            raise _failure(
                location,
                f"cannot inspect {subject} {path}: {error.strerror or error}",
            ) from error
        if stat.S_ISLNK(observed.st_mode):
            raise _failure(location, f"{subject} uses a symlink: {current}")
        if index < len(components) - 1 and not stat.S_ISDIR(observed.st_mode):
            raise _failure(location, f"{subject} has a non-directory ancestor: {current}")
        final_stat = observed
    if final_stat is None:
        try:
            final_stat = os.lstat(os.path.sep)
        except OSError as error:
            raise _failure(location, f"cannot inspect {subject}: {error}") from error
    return final_stat


def _hash_artifact(
    path: str,
    expected: os.stat_result,
    *,
    location: str,
) -> bytes:
    hasher = hashlib.sha256()
    _frame(hasher, b"libresbx-template-artifact-v1")
    _hash_node(hasher, path, (), expected, location=location)
    return hasher.digest()


def _hash_node(
    hasher: object,
    path: str,
    relative: tuple[str, ...],
    observed: os.stat_result,
    *,
    location: str,
) -> None:
    _frame(hasher, b"/".join(os.fsencode(part) for part in relative))
    if stat.S_ISREG(observed.st_mode):
        _frame(hasher, b"file")
        _hash_mode(hasher, observed.st_mode)
        _hash_file(hasher, path, observed, location=location)
        return
    if not stat.S_ISDIR(observed.st_mode):
        raise _failure(
            location,
            f"COPY source tree contains a special entry: {path}",
        )

    _frame(hasher, b"directory")
    _hash_mode(hasher, observed.st_mode)
    try:
        with os.scandir(path) as iterator:
            entries = sorted(iterator, key=lambda entry: os.fsencode(entry.name))
    except OSError as error:
        raise _failure(
            location,
            f"cannot read COPY source directory {path}: {error.strerror or error}",
        ) from error
    _frame(hasher, len(entries).to_bytes(8, "big"))
    for entry in entries:
        entry_path = os.path.join(path, entry.name)
        try:
            entry_stat = entry.stat(follow_symlinks=False)
        except OSError as error:
            raise _failure(
                location,
                f"cannot inspect COPY source entry {entry_path}: "
                f"{error.strerror or error}",
            ) from error
        if stat.S_ISLNK(entry_stat.st_mode):
            raise _failure(
                location,
                f"COPY source tree contains a symlink: {entry_path}",
            )
        _hash_node(
            hasher,
            entry_path,
            (*relative, entry.name),
            entry_stat,
            location=location,
        )
    try:
        after = os.lstat(path)
    except OSError as error:
        raise _failure(
            location,
            f"cannot recheck COPY source directory {path}: {error.strerror or error}",
        ) from error
    if _metadata_values(observed) != _metadata_values(after):
        raise _failure(location, f"COPY source changed while reading: {path}")


def _hash_mode(hasher: object, mode: int) -> None:
    _frame(hasher, stat.S_IMODE(mode).to_bytes(4, "big"))


def _hash_file(
    hasher: object,
    path: str,
    expected: os.stat_result,
    *,
    location: str,
) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise _failure(
            location,
            f"cannot read COPY source file {path}: {error.strerror or error}",
        ) from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or not _same_file(expected, before):
            raise _failure(location, f"COPY source changed while reading: {path}")
        _frame(hasher, before.st_size.to_bytes(8, "big"))
        total = 0
        while True:
            chunk = os.read(descriptor, _HASH_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            total += len(chunk)
        after = os.fstat(descriptor)
        if (
            total != before.st_size
            or before.st_size != after.st_size
            or stat.S_IMODE(before.st_mode) != stat.S_IMODE(after.st_mode)
            or before.st_mtime_ns != after.st_mtime_ns
        ):
            raise _failure(location, f"COPY source changed while reading: {path}")
    except OSError as error:
        raise _failure(
            location,
            f"cannot read COPY source file {path}: {error.strerror or error}",
        ) from error
    finally:
        os.close(descriptor)


def _template_digest(
    image: str | None,
    copies: tuple[_HashedCopy, ...],
    runs: tuple[TemplateRun, ...],
    environment: tuple[tuple[str, str], ...],
    *,
    host_tcp_ports: tuple[int, ...] = (),
) -> str:
    # v4: ENTRYPOINT chooses launch argv but does not change the prepared
    # sandbox, so it is deliberately excluded from structural identity.
    hasher = hashlib.sha256()
    _frame(hasher, b"libresbx-environment-template-v4")
    _frame(hasher, b"" if image is None else image.encode("utf-8"))
    ordered = sorted(copies, key=lambda item: item.value.destination)
    _frame(hasher, len(ordered).to_bytes(8, "big"))
    for item in ordered:
        _frame(hasher, item.value.destination.encode("utf-8"))
        _frame(hasher, item.value.kind.encode("ascii"))
        if item.artifact_digest is None:
            raise ValueError("template digest requires copied-artifact digests")
        _frame(hasher, item.artifact_digest)
    _frame(hasher, len(runs).to_bytes(8, "big"))
    for instruction in runs:
        _frame(hasher, instruction.command.encode("utf-8"))
    ordered_environment = sorted(environment, key=lambda item: item[0])
    _frame(hasher, len(ordered_environment).to_bytes(8, "big"))
    for name, value in ordered_environment:
        _frame(hasher, name.encode("ascii"))
        _frame(hasher, value.encode("utf-8"))
    legacy_digest = hasher.hexdigest()
    if host_tcp_ports:
        host_network_hasher = hashlib.sha256()
        _frame(host_network_hasher, b"libresbx-environment-template-host-tcp-v1")
        _frame(host_network_hasher, legacy_digest.encode("ascii"))
        for port in host_tcp_ports:
            _frame(host_network_hasher, str(port).encode("ascii"))
        legacy_digest = host_network_hasher.hexdigest()
    return legacy_digest


def _template_preparation_digest(
    image: str | None,
    copies: tuple[_HashedCopy, ...],
    runs: tuple[TemplateRun, ...],
    *,
    host_tcp_ports: tuple[int, ...] = (),
) -> str:
    """Hash only inputs installed while creating a sandbox."""

    hasher = hashlib.sha256()
    _frame(hasher, b"libresbx-environment-template-preparation-v1")
    _frame(hasher, b"" if image is None else image.encode("utf-8"))
    ordered = sorted(copies, key=lambda item: item.value.destination)
    _frame(hasher, len(ordered).to_bytes(8, "big"))
    for item in ordered:
        if item.artifact_digest is None:
            raise ValueError("preparation digest requires copied-artifact digests")
        _frame(hasher, item.value.destination.encode("utf-8"))
        _frame(hasher, item.value.kind.encode("ascii"))
        _frame(hasher, item.artifact_digest)
    _frame(hasher, len(runs).to_bytes(8, "big"))
    for instruction in runs:
        _frame(hasher, instruction.command.encode("utf-8"))
    legacy_digest = hasher.hexdigest()
    if not host_tcp_ports:
        return legacy_digest
    host_network_hasher = hashlib.sha256()
    _frame(host_network_hasher, b"libresbx-template-preparation-host-tcp-v1")
    _frame(host_network_hasher, legacy_digest.encode("ascii"))
    for port in host_tcp_ports:
        _frame(host_network_hasher, str(port).encode("ascii"))
    return host_network_hasher.hexdigest()


def _frame(hasher: object, value: bytes) -> None:
    hasher.update(len(value).to_bytes(8, "big"))
    hasher.update(value)


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return left.st_dev == right.st_dev and left.st_ino == right.st_ino


def _failure(location: str, message: str) -> InfrastructureFailure:
    return InfrastructureFailure(
        f"Error: environment template {location}: {message}",
        stream=OutputStream.STDERR,
    )
