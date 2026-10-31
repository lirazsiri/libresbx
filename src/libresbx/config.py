"""Read and amend host-owned LibreSBX configuration documents."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import InfrastructureFailure, OutputStream
from .models import SyncHook, SyncHookSource


CONFIG_FILE = "config"
CONFIG_DIR = "libresbx"
PROJECTS_DIR = "projects"
TEMPLATE_FILE = "template"
BOOLEAN_DIRECTIVES = frozenset(
    {
        "no-net",
        "autostop",
        "keepalive",
        "refresh",
        "no-refresh",
        "vnc",
        "no-vnc",
    }
)
PATH_DIRECTIVES = frozenset({"bind", "ro-bind"})
SCALAR_DIRECTIVES = frozenset(
    {
        "cpus",
        "memory",
        "git-seed-mode",
        "root-size",
        "docker",
        "docker-size",
    }
)
GIT_SEED_MODES = frozenset({"fast", "hardened"})
DOCKER_MODES = frozenset({"auto", "on", "off"})
_STORAGE_SIZE = re.compile(r"([1-9][0-9]*)([mMgG])\Z")
_TLS_BYPASS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_TLS_BYPASS = re.compile(
    rf"(?:\*\.)?{_TLS_BYPASS_LABEL}(?:\.{_TLS_BYPASS_LABEL})*\Z"
)
_SYNC_HOOK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


def normalize_storage_size(value: str, *, option: str = "storage size") -> str:
    """Normalize one native sparse-disk capacity accepted by Microsandbox."""

    match = _STORAGE_SIZE.fullmatch(value)
    if match is None:
        raise InfrastructureFailure(
            f"{option} must be a positive integer followed by M or G",
            stream=OutputStream.STDERR,
        )
    return f"{int(match.group(1))}{match.group(2).upper()}"


def normalize_tls_bypass(value: str, *, option: str = "TLS bypass") -> str:
    """Validate one host or *.domain pattern exempt from TLS interception."""

    normalized = value.lower().rstrip(".")
    if _TLS_BYPASS.fullmatch(normalized) is None:
        raise InfrastructureFailure(
            f"{option} must be a host name such as api.example.com or a "
            "wildcard such as *.example.com",
            stream=OutputStream.STDERR,
        )
    return normalized


def normalize_docker_mode(value: str, *, option: str = "docker") -> str:
    """Validate the three public Docker capability requests."""

    if value not in DOCKER_MODES:
        raise InfrastructureFailure(
            f"{option} must be 'auto', 'on', or 'off'",
            stream=OutputStream.STDERR,
        )
    return value


def validate_template_selector_text(value: str) -> str:
    """Require a selector that round-trips through one config directive line."""

    if not value:
        raise InfrastructureFailure(
            "template requires a SELECTOR argument",
            stream=OutputStream.STDERR,
        )
    serialized = f"template {value}"
    if (
        "\x00" in value
        or "\r" in value
        or "\n" in value
        or value != value.strip()
        or serialized.splitlines() != [serialized]
        or _line_directive(serialized) != ("template", value)
    ):
        raise InfrastructureFailure(
            "template SELECTOR must be one round-trippable line without "
            "surrounding whitespace",
            stream=OutputStream.STDERR,
        )
    return value


@dataclass(frozen=True)
class ConfigDocument:
    """The supported semantic contents of a config document."""

    net: bool = True
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    cpus: str | None = None
    memory: str | None = None
    root_size: str | None = None
    docker: str | None = None
    docker_size: str | None = None
    vnc: bool | None = None
    environment: tuple[tuple[str, str], ...] = ()
    tls_bypass: tuple[str, ...] = ()
    template: str | None = None
    autostop: bool | None = None
    refresh: bool | None = None
    git_seed_mode: str | None = None
    sync_hooks: tuple[SyncHook, ...] = ()
    sync_hook_sources: tuple[SyncHookSource, ...] = ()


@dataclass(frozen=True)
class ConfigAmendment:
    """Only options explicitly supplied by the user for ``--save``."""

    net: bool | None = None
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    cpus: str | None = None
    memory: str | None = None
    root_size: str | None = None
    docker: str | None = None
    docker_size: str | None = None
    vnc: bool | None = None
    environment: tuple[tuple[str, str], ...] = ()
    tls_bypass: tuple[str, ...] = ()
    template: str | None = None
    autostop: bool | None = None
    refresh: bool | None = None
    git_seed_mode: str | None = None


class ConfigStore:
    """Own config document location, parsing, identity, and amendment."""

    def __init__(
        self,
        cwd: str,
        *,
        home: str | None = None,
        xdg_config_home: str | None = None,
        filename: str = CONFIG_FILE,
    ) -> None:
        if not os.path.isabs(cwd):
            raise ValueError("config cwd must be absolute")
        self._cwd = cwd
        if xdg_config_home is not None and xdg_config_home != "":
            if not os.path.isabs(xdg_config_home):
                raise ValueError("xdg_config_home must be an absolute path")
            base = xdg_config_home
        else:
            if not home or not os.path.isabs(home):
                raise ValueError("config home must be an absolute path")
            base = os.path.join(home, ".config")
        self._root = os.path.realpath(os.path.join(base, CONFIG_DIR))
        self._global_path = os.path.join(self._root, filename)
        self._project_dir = os.path.join(
            self._root,
            PROJECTS_DIR,
            encode_project_path(os.path.realpath(cwd)),
        )
        self._path = os.path.join(self._project_dir, filename)

    @property
    def path(self) -> str:
        return self._path

    @property
    def root(self) -> str:
        return self._root

    @property
    def global_path(self) -> str:
        return self._global_path

    @property
    def project_dir(self) -> str:
        return self._project_dir

    @property
    def global_template_path(self) -> str:
        return os.path.join(self._root, TEMPLATE_FILE)

    @property
    def project_template_path(self) -> str:
        return os.path.join(self._project_dir, TEMPLATE_FILE)

    @property
    def exists(self) -> bool:
        return os.path.isfile(self._global_path) or os.path.isfile(self._path)

    def document_identity(self, value: str) -> str:
        """Normalize a config spelling for save/amend deduplication only."""

        expanded = os.path.expanduser(value)
        if not os.path.isabs(expanded):
            expanded = os.path.join(self._cwd, expanded)
        return os.path.realpath(expanded)

    def load(self) -> ConfigDocument:
        global_document = (
            self._load_one(self._global_path, project=False)
            if os.path.isfile(self._global_path)
            else _ConfigLayer(ConfigDocument())
        )
        if not os.path.isfile(self._path):
            return global_document.document
        project_document = self._load_one(self._path, project=True)
        global_hook_names = {
            hook.name for hook in global_document.document.sync_hooks
        }
        for name, lineno in project_document.suppressed_hooks:
            if name not in global_hook_names:
                raise self._invalid(
                    lineno,
                    f"'no-sync-hook' names undefined global hook {name!r}",
                    path=self._path,
                )
        return _merge_documents(
            global_document.document,
            project_document.document,
            suppressed_hooks=tuple(
                name for name, _lineno in project_document.suppressed_hooks
            ),
        )

    def _load_one(self, path: str, *, project: bool) -> "_ConfigLayer":
        net = None
        binds: list[str] = []
        ro_binds: list[str] = []
        cpus: str | None = None
        memory: str | None = None
        root_size: str | None = None
        docker: str | None = None
        docker_size: str | None = None
        vnc: bool | None = None
        environment: list[tuple[str, str]] = []
        tls_bypass: list[str] = []
        template: str | None = None
        autostop = None
        refresh = None
        refresh_directive: str | None = None
        git_seed_mode: str | None = None
        sync_hooks: list[SyncHook] = []
        sync_hook_sources: list[SyncHookSource] = []
        suppressed_hooks: list[tuple[str, int]] = []
        hook_names: set[str] = set()
        with open(path) as config_file:
            for lineno, line in enumerate(config_file, 1):
                directive, value = _line_directive(line)
                if directive is None:
                    continue
                if directive in {"sync-hook", "no-sync-hook"}:
                    if directive == "no-sync-hook" and not project:
                        raise self._invalid(
                            lineno,
                            "'no-sync-hook' is allowed only in project configuration",
                            path=path,
                        )
                    fields = value.split() if value is not None else []
                    expected = 2 if directive == "sync-hook" else 1
                    if len(fields) != expected:
                        grammar = (
                            "NAME ABSOLUTE_EXECUTABLE"
                            if directive == "sync-hook"
                            else "NAME"
                        )
                        raise self._invalid(
                            lineno,
                            f"'{directive}' requires exactly {grammar}",
                            path=path,
                        )
                    name = fields[0]
                    if _SYNC_HOOK_NAME.fullmatch(name) is None:
                        raise self._invalid(
                            lineno,
                            f"invalid sync hook name {name!r}",
                            path=path,
                        )
                    if name in hook_names:
                        raise self._invalid(
                            lineno,
                            f"sync hook name {name!r} appears more than once",
                            path=path,
                        )
                    hook_names.add(name)
                    if directive == "no-sync-hook":
                        sync_hook_sources.append(SyncHookSource(path, lineno))
                        suppressed_hooks.append((name, lineno))
                        continue
                    executable = fields[1]
                    if not os.path.isabs(executable):
                        raise self._invalid(
                            lineno,
                            "'sync-hook' executable must be an absolute path",
                            path=path,
                        )
                    sync_hooks.append(
                        SyncHook(
                            name=name,
                            executable=executable,
                            config_path=path,
                            config_line=lineno,
                        )
                    )
                    sync_hook_sources.append(SyncHookSource(path, lineno))
                    continue
                if directive in BOOLEAN_DIRECTIVES:
                    if value is not None:
                        raise self._invalid(
                            lineno,
                            f"'{directive}' does not take an argument",
                            path=path,
                        )
                    if directive == "no-net":
                        net = False
                    elif directive in {"refresh", "no-refresh"}:
                        if refresh_directive is not None:
                            raise self._invalid(
                                lineno,
                                "'refresh' and 'no-refresh' are mutually exclusive",
                                path=path,
                            )
                        refresh_directive = directive
                        refresh = directive == "refresh"
                    elif directive in {"vnc", "no-vnc"}:
                        vnc = directive == "vnc"
                    else:
                        autostop = directive == "autostop"
                    continue
                if directive in SCALAR_DIRECTIVES:
                    if value is None:
                        raise self._invalid(
                            lineno,
                            f"'{directive}' requires an argument",
                            path=path,
                        )
                    if directive == "git-seed-mode":
                        if value not in GIT_SEED_MODES:
                            raise self._invalid(
                                lineno,
                                "'git-seed-mode' must be 'fast' or 'hardened'",
                                path=path,
                            )
                        git_seed_mode = value
                    elif directive in {"root-size", "docker-size"}:
                        try:
                            normalized = normalize_storage_size(
                                value, option=f"'{directive}'"
                            )
                        except InfrastructureFailure as error:
                            raise self._invalid(
                                lineno, error.message, path=path
                            ) from error
                        if directive == "root-size":
                            root_size = normalized
                        else:
                            docker_size = normalized
                    elif directive == "docker":
                        try:
                            docker = normalize_docker_mode(
                                value, option="'docker'"
                            )
                        except InfrastructureFailure as error:
                            raise self._invalid(
                                lineno, error.message, path=path
                            ) from error
                    elif directive == "cpus":
                        cpus = value
                    else:
                        memory = value
                    continue
                if directive == "env":
                    if value is None or "=" not in value:
                        raise self._invalid(
                            lineno,
                            "'env' requires a NAME=VALUE argument",
                            path=path,
                        )
                    name, assignment = value.split("=", 1)
                    if not name:
                        raise self._invalid(
                            lineno,
                            "'env' requires a NAME=VALUE argument",
                            path=path,
                        )
                    environment.append((name, assignment))
                    continue
                if directive == "tls-bypass":
                    if value is None:
                        raise self._invalid(
                            lineno,
                            "'tls-bypass' requires a HOST argument",
                            path=path,
                        )
                    try:
                        pattern = normalize_tls_bypass(value, option="'tls-bypass'")
                    except InfrastructureFailure as error:
                        raise self._invalid(lineno, error.message, path=path) from error
                    if pattern not in tls_bypass:
                        tls_bypass.append(pattern)
                    continue
                if directive == "template":
                    if value is None:
                        raise self._invalid(
                            lineno,
                            "'template' requires a SELECTOR argument",
                            path=path,
                        )
                    if template is not None:
                        raise self._invalid(
                            lineno, "'template' may appear only once", path=path
                        )
                    try:
                        template = validate_template_selector_text(value)
                    except InfrastructureFailure as error:
                        raise self._invalid(lineno, error.message, path=path) from error
                    continue
                if directive not in PATH_DIRECTIVES:
                    raise self._invalid(
                        lineno, f"unknown directive '{directive}'", path=path
                    )
                if value is None:
                    raise self._invalid(
                        lineno, f"'{directive}' requires a PATH argument", path=path
                    )
                identity = self.document_identity(value)
                if directive == "bind":
                    binds.append(identity)
                else:
                    ro_binds.append(identity)
        return _ConfigLayer(
            ConfigDocument(
                net=True if net is None else net,
                binds=tuple(binds),
                ro_binds=tuple(ro_binds),
                cpus=cpus,
                memory=memory,
                root_size=root_size,
                docker=docker,
                docker_size=docker_size,
                vnc=vnc,
                environment=tuple(environment),
                tls_bypass=tuple(tls_bypass),
                template=template,
                autostop=autostop,
                refresh=refresh,
                git_seed_mode=git_seed_mode,
                sync_hooks=tuple(sync_hooks),
                sync_hook_sources=tuple(sync_hook_sources),
            ),
            tuple(suppressed_hooks),
        )

    def amend(self, amendment: ConfigAmendment) -> str:
        normalized_root_size = (
            normalize_storage_size(
                amendment.root_size, option="root size"
            )
            if amendment.root_size is not None
            else None
        )
        normalized_docker_size = (
            normalize_storage_size(
                amendment.docker_size, option="Docker size"
            )
            if amendment.docker_size is not None
            else None
        )
        normalized_docker = (
            normalize_docker_mode(amendment.docker)
            if amendment.docker is not None
            else None
        )
        amendment = ConfigAmendment(
            net=amendment.net,
            binds=amendment.binds,
            ro_binds=amendment.ro_binds,
            cpus=amendment.cpus,
            memory=amendment.memory,
            root_size=normalized_root_size,
            docker=normalized_docker,
            docker_size=normalized_docker_size,
            vnc=amendment.vnc,
            environment=amendment.environment,
            tls_bypass=tuple(
                normalize_tls_bypass(pattern)
                for pattern in amendment.tls_bypass
            ),
            template=amendment.template,
            autostop=amendment.autostop,
            refresh=amendment.refresh,
            git_seed_mode=amendment.git_seed_mode,
        )
        if amendment.template is not None:
            validate_template_selector_text(amendment.template)
        lines = (
            Path(self._path).read_text().splitlines()
            if os.path.isfile(self._path)
            else []
        )
        kept_lines: list[str] = []
        seen_booleans: set[str] = set()
        seen_paths = {directive: set() for directive in PATH_DIRECTIVES}
        amended_environment = dict(amendment.environment)
        seen_tls_bypass: set[str] = set()

        for line in lines:
            directive, value = _line_directive(line)
            if directive in BOOLEAN_DIRECTIVES:
                if directive == "no-net" and amendment.net is True:
                    continue
                if (
                    directive in {"autostop", "keepalive"}
                    and amendment.autostop is not None
                ):
                    continue
                if (
                    directive in {"refresh", "no-refresh"}
                    and amendment.refresh is not None
                ):
                    continue
                if (
                    directive in {"vnc", "no-vnc"}
                    and amendment.vnc is not None
                ):
                    continue
                seen_booleans.add(directive)
            elif directive in SCALAR_DIRECTIVES:
                attribute = directive.replace("-", "_")
                if getattr(amendment, attribute) is not None:
                    continue
            elif directive == "env" and value is not None and "=" in value:
                name = value.split("=", 1)[0]
                if name in amended_environment:
                    continue
            elif directive == "template" and amendment.template is not None:
                continue
            elif directive == "tls-bypass" and value is not None:
                seen_tls_bypass.add(value.lower().rstrip("."))
            elif directive in PATH_DIRECTIVES and value is not None:
                seen_paths[directive].add(self.document_identity(value))
            kept_lines.append(line)

        if amendment.net is False and "no-net" not in seen_booleans:
            kept_lines.append("no-net")
        if amendment.autostop is True and "autostop" not in seen_booleans:
            kept_lines.append("autostop")
        if amendment.autostop is False and "keepalive" not in seen_booleans:
            kept_lines.append("keepalive")
        if amendment.refresh is True:
            kept_lines.append("refresh")
        if amendment.refresh is False:
            kept_lines.append("no-refresh")
        if amendment.vnc is True:
            kept_lines.append("vnc")
        if amendment.vnc is False:
            kept_lines.append("no-vnc")
        for directive in ("cpus", "memory", "root-size", "docker-size"):
            value = getattr(amendment, directive.replace("-", "_"))
            if value is not None:
                kept_lines.append(f"{directive} {value}")
        if amendment.docker is not None:
            kept_lines.append(f"docker {amendment.docker}")
        if amendment.git_seed_mode is not None:
            if amendment.git_seed_mode not in GIT_SEED_MODES:
                raise InfrastructureFailure(
                    "git seed mode must be 'fast' or 'hardened'",
                    stream=OutputStream.STDERR,
                )
            kept_lines.append(f"git-seed-mode {amendment.git_seed_mode}")
        for name, value in amendment.environment:
            kept_lines.append(f"env {name}={value}")
        for pattern in amendment.tls_bypass:
            if pattern not in seen_tls_bypass:
                kept_lines.append(f"tls-bypass {pattern}")
                seen_tls_bypass.add(pattern)
        if amendment.template is not None:
            kept_lines.append(f"template {amendment.template}")

        additions: Iterable[tuple[str, tuple[str, ...]]] = (
            ("bind", amendment.binds),
            ("ro-bind", amendment.ro_binds),
        )
        for directive, paths in additions:
            for path in paths:
                identity = self.document_identity(path)
                if identity in seen_paths[directive]:
                    continue
                kept_lines.append(f"{directive} {path}")
                seen_paths[directive].add(identity)

        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        Path(self._path).write_text(
            "\n".join(kept_lines) + ("\n" if kept_lines else "")
        )
        return self._path

    def _invalid(
        self, lineno: int, message: str, *, path: str | None = None
    ) -> InfrastructureFailure:
        return InfrastructureFailure(
            f"{path or self._path}:{lineno}: {message}",
            stream=OutputStream.STDERR,
        )


def encode_project_path(path: str) -> str:
    """Encode a project path as one readable Claude-style component."""

    return path.replace("/", "-").replace(".", "-")


@dataclass(frozen=True)
class _ConfigLayer:
    document: ConfigDocument
    suppressed_hooks: tuple[tuple[str, int], ...] = ()


def _merge_documents(
    base: ConfigDocument,
    override: ConfigDocument,
    *,
    suppressed_hooks: tuple[str, ...] = (),
) -> ConfigDocument:
    global_names = {hook.name for hook in base.sync_hooks}
    undefined = [name for name in suppressed_hooks if name not in global_names]
    if undefined:
        # The caller adds path/line provenance while parsing; this branch is a
        # defensive invariant for programmatic uses of the private merge seam.
        raise ValueError(f"undefined global sync hook: {undefined[0]}")
    replacements = {hook.name: hook for hook in override.sync_hooks}
    suppressed = set(suppressed_hooks)
    sync_hooks = [
        replacements.pop(hook.name, hook)
        for hook in base.sync_hooks
        if hook.name not in suppressed
    ]
    sync_hooks.extend(
        hook for hook in override.sync_hooks if hook.name in replacements
    )
    return ConfigDocument(
        net=override.net if override.net is not True else base.net,
        binds=(*base.binds, *override.binds),
        ro_binds=(*base.ro_binds, *override.ro_binds),
        cpus=override.cpus if override.cpus is not None else base.cpus,
        memory=override.memory if override.memory is not None else base.memory,
        root_size=(
            override.root_size
            if override.root_size is not None
            else base.root_size
        ),
        docker=override.docker if override.docker is not None else base.docker,
        docker_size=(
            override.docker_size
            if override.docker_size is not None
            else base.docker_size
        ),
        vnc=override.vnc if override.vnc is not None else base.vnc,
        environment=(*base.environment, *override.environment),
        tls_bypass=tuple(dict.fromkeys((*base.tls_bypass, *override.tls_bypass))),
        template=override.template if override.template is not None else base.template,
        autostop=(
            override.autostop
            if override.autostop is not None
            else base.autostop
        ),
        refresh=(
            override.refresh
            if override.refresh is not None
            else base.refresh
        ),
        git_seed_mode=(
            override.git_seed_mode
            if override.git_seed_mode is not None
            else base.git_seed_mode
        ),
        sync_hooks=tuple(sync_hooks),
        sync_hook_sources=(*base.sync_hook_sources, *override.sync_hook_sources),
    )


def _line_directive(line: str) -> tuple[str | None, str | None]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None, None
    parts = stripped.split(None, 1)
    return parts[0], parts[1] if len(parts) == 2 else None
