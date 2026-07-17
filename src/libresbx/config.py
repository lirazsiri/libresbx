"""Read and amend the project-local ``.libresbx`` document."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import InfrastructureFailure, OutputStream


CONFIG_FILE = ".libresbx"
BOOLEAN_DIRECTIVES = frozenset({"no-net", "ptrace"})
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


class ConfigStore:
    """Own config document location, parsing, identity, and amendment."""

    def __init__(self, cwd: str, filename: str = CONFIG_FILE) -> None:
        if not os.path.isabs(cwd):
            raise ValueError("config cwd must be absolute")
        self._cwd = cwd
        self._path = os.path.join(cwd, filename)

    @property
    def path(self) -> str:
        return self._path

    @property
    def exists(self) -> bool:
        return os.path.isfile(self._path)

    def document_identity(self, value: str) -> str:
        """Normalize a config spelling for save/amend deduplication only."""

        expanded = os.path.expanduser(value)
        if not os.path.isabs(expanded):
            expanded = os.path.join(self._cwd, expanded)
        return os.path.realpath(expanded)

    def load(self) -> ConfigDocument:
        if not self.exists:
            return ConfigDocument()

        net = True
        ptrace = False
        binds: list[str] = []
        ro_binds: list[str] = []
        backend: str | None = None
        cpus: str | None = None
        memory: str | None = None
        environment: list[tuple[str, str]] = []
        template: str | None = None
        with open(self._path) as config_file:
            for lineno, line in enumerate(config_file, 1):
                directive, value = _line_directive(line)
                if directive is None:
                    continue
                if directive in BOOLEAN_DIRECTIVES:
                    if value is not None:
                        raise self._invalid(
                            lineno, f"'{directive}' does not take an argument"
                        )
                    if directive == "no-net":
                        net = False
                    else:
                        ptrace = True
                    continue
                if directive in BACKEND_DIRECTIVES:
                    if value is not None:
                        raise self._invalid(
                            lineno, f"'{directive}' does not take an argument"
                        )
                    if backend is not None and backend != directive:
                        raise self._invalid(
                            lineno, "'kvm' and 'bwrap' are mutually exclusive"
                        )
                    backend = directive
                    continue
                if directive in SCALAR_DIRECTIVES:
                    if value is None:
                        raise self._invalid(
                            lineno, f"'{directive}' requires an argument"
                        )
                    if directive == "cpus":
                        cpus = value
                    else:
                        memory = value
                    continue
                if directive == "env":
                    if value is None or "=" not in value:
                        raise self._invalid(
                            lineno, "'env' requires a NAME=VALUE argument"
                        )
                    name, assignment = value.split("=", 1)
                    if not name:
                        raise self._invalid(
                            lineno, "'env' requires a NAME=VALUE argument"
                        )
                    environment.append((name, assignment))
                    continue
                if directive == "template":
                    if value is None:
                        raise self._invalid(
                            lineno, "'template' requires a SELECTOR argument"
                        )
                    if template is not None:
                        raise self._invalid(
                            lineno, "'template' may appear only once"
                        )
                    try:
                        template = validate_template_selector_text(value)
                    except InfrastructureFailure as error:
                        raise self._invalid(lineno, error.message) from error
                    continue
                if directive not in PATH_DIRECTIVES:
                    raise self._invalid(
                        lineno, f"unknown directive '{directive}'"
                    )
                if value is None:
                    raise self._invalid(
                        lineno, f"'{directive}' requires a PATH argument"
                    )
                identity = self.document_identity(value)
                if directive == "bind":
                    binds.append(identity)
                else:
                    ro_binds.append(identity)
        return ConfigDocument(
            net,
            ptrace,
            tuple(binds),
            tuple(ro_binds),
            backend,
            cpus,
            memory,
            tuple(environment),
            template,
        )

    def amend(self, amendment: ConfigAmendment) -> str:
        if amendment.template is not None:
            validate_template_selector_text(amendment.template)
        lines = Path(self._path).read_text().splitlines() if self.exists else []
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

        Path(self._path).write_text(
            "\n".join(kept_lines) + ("\n" if kept_lines else "")
        )
        return self._path

    def _invalid(self, lineno: int, message: str) -> InfrastructureFailure:
        return InfrastructureFailure(
            f"{self._path}:{lineno}: {message}",
            stream=OutputStream.STDERR,
        )


def _line_directive(line: str) -> tuple[str | None, str | None]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None, None
    parts = stripped.split(None, 1)
    return parts[0], parts[1] if len(parts) == 2 else None
