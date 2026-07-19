"""Read and amend host-owned LibreSBX configuration documents."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import InfrastructureFailure, OutputStream


CONFIG_FILE = "config"
CONFIG_DIR = "libresbx"
PROJECTS_DIR = "projects"
TEMPLATE_FILE = "template"
BOOLEAN_DIRECTIVES = frozenset({"no-net", "ptrace", "autostop"})
PATH_DIRECTIVES = frozenset({"bind", "ro-bind"})
BACKEND_DIRECTIVES = frozenset({"kvm", "bwrap"})
SCALAR_DIRECTIVES = frozenset({"cpus", "memory"})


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
    ptrace: bool = False
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    backend: str | None = None
    cpus: str | None = None
    memory: str | None = None
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    autostop: bool = False


@dataclass(frozen=True)
class ConfigAmendment:
    """Only options explicitly supplied by the user for ``--save``."""

    net: bool | None = None
    ptrace: bool | None = None
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    backend: str | None = None
    cpus: str | None = None
    memory: str | None = None
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    autostop: bool | None = None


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
        document = ConfigDocument()
        for path in (self._global_path, self._path):
            if os.path.isfile(path):
                document = _merge_documents(document, self._load_one(path))
        return document

    def _load_one(self, path: str) -> ConfigDocument:
        net = None
        ptrace = None
        binds: list[str] = []
        ro_binds: list[str] = []
        backend: str | None = None
        cpus: str | None = None
        memory: str | None = None
        environment: list[tuple[str, str]] = []
        template: str | None = None
        autostop = None
        with open(path) as config_file:
            for lineno, line in enumerate(config_file, 1):
                directive, value = _line_directive(line)
                if directive is None:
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
                    elif directive == "ptrace":
                        ptrace = True
                    else:
                        autostop = True
                    continue
                if directive in BACKEND_DIRECTIVES:
                    if value is not None:
                        raise self._invalid(
                            lineno,
                            f"'{directive}' does not take an argument",
                            path=path,
                        )
                    if backend is not None and backend != directive:
                        raise self._invalid(
                            lineno,
                            "'kvm' and 'bwrap' are mutually exclusive",
                            path=path,
                        )
                    backend = directive
                    continue
                if directive in SCALAR_DIRECTIVES:
                    if value is None:
                        raise self._invalid(
                            lineno,
                            f"'{directive}' requires an argument",
                            path=path,
                        )
                    if directive == "cpus":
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
        return ConfigDocument(
            True if net is None else net,
            False if ptrace is None else ptrace,
            tuple(binds),
            tuple(ro_binds),
            backend,
            cpus,
            memory,
            tuple(environment),
            template,
            False if autostop is None else autostop,
        )

    def amend(self, amendment: ConfigAmendment) -> str:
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

        for line in lines:
            directive, value = _line_directive(line)
            if directive in BOOLEAN_DIRECTIVES:
                if (
                    directive == "no-net" and amendment.net is True
                ) or (
                    directive == "ptrace" and amendment.ptrace is False
                ):
                    continue
                seen_booleans.add(directive)
            elif directive in BACKEND_DIRECTIVES and amendment.backend is not None:
                continue
            elif directive in SCALAR_DIRECTIVES:
                if getattr(amendment, directive) is not None:
                    continue
            elif directive == "env" and value is not None and "=" in value:
                name = value.split("=", 1)[0]
                if name in amended_environment:
                    continue
            elif directive == "template" and amendment.template is not None:
                continue
            elif directive in PATH_DIRECTIVES and value is not None:
                seen_paths[directive].add(self.document_identity(value))
            kept_lines.append(line)

        if amendment.net is False and "no-net" not in seen_booleans:
            kept_lines.append("no-net")
        if amendment.ptrace is True and "ptrace" not in seen_booleans:
            kept_lines.append("ptrace")
        if amendment.autostop is True and "autostop" not in seen_booleans:
            kept_lines.append("autostop")

        if amendment.backend is not None:
            kept_lines.append(amendment.backend)
        for directive in ("cpus", "memory"):
            value = getattr(amendment, directive)
            if value is not None:
                kept_lines.append(f"{directive} {value}")
        for name, value in amendment.environment:
            kept_lines.append(f"env {name}={value}")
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


def _merge_documents(base: ConfigDocument, override: ConfigDocument) -> ConfigDocument:
    return ConfigDocument(
        net=override.net if override.net is not True else base.net,
        ptrace=override.ptrace if override.ptrace is not False else base.ptrace,
        binds=(*base.binds, *override.binds),
        ro_binds=(*base.ro_binds, *override.ro_binds),
        backend=override.backend if override.backend is not None else base.backend,
        cpus=override.cpus if override.cpus is not None else base.cpus,
        memory=override.memory if override.memory is not None else base.memory,
        environment=(*base.environment, *override.environment),
        template=override.template if override.template is not None else base.template,
        autostop=base.autostop or override.autostop,
    )


def _line_directive(line: str) -> tuple[str | None, str | None]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None, None
    parts = stripped.split(None, 1)
    return parts[0], parts[1] if len(parts) == 2 else None
