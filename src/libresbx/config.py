"""Read and amend host-owned LibreSBX configuration documents."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .errors import InfrastructureFailure, OutputStream


CONFIG_FILE = "config"
CONFIG_DIR = "libresbx"
PROJECTS_DIR = "projects"
TEMPLATE_FILE = "template"
BOOLEAN_DIRECTIVES = frozenset({"no-net", "autostop", "keepalive"})
PATH_DIRECTIVES = frozenset({"bind", "ro-bind"})
SCALAR_DIRECTIVES = frozenset({"cpus", "memory", "git-seed-mode"})
GIT_SEED_MODES = frozenset({"fast", "hardened"})
SYNC_HOOK_NAME = re.compile(r"[a-z][a-z0-9-]{0,62}\Z")


@dataclass(frozen=True)
class SyncHookProvenance:
    """The config document and line supplying one effective hook."""

    path: str
    line: int


@dataclass(frozen=True)
class SyncHook:
    """One ordered external staged-file adapter definition."""

    name: str
    executable: str
    guest_relative_file: str
    provenance: SyncHookProvenance


@dataclass(frozen=True)
class _SyncHookEntry:
    name: str
    executable: str | None
    guest_relative_file: str | None
    path: str
    line: int


@dataclass(frozen=True)
class _LoadedConfig:
    document: ConfigDocument
    hooks: tuple[_SyncHookEntry, ...]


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
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    autostop: bool | None = None
    git_seed_mode: str | None = None
    sync_hooks: tuple[SyncHook, ...] = ()


@dataclass(frozen=True)
class ConfigAmendment:
    """Only options explicitly supplied by the user for ``--save``."""

    net: bool | None = None
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    cpus: str | None = None
    memory: str | None = None
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    autostop: bool | None = None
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
        self._project_root = os.path.realpath(cwd)
        self._filename = filename
        if xdg_config_home is not None and xdg_config_home != "":
            if not os.path.isabs(xdg_config_home):
                raise ValueError("xdg_config_home must be an absolute path")
            base = xdg_config_home
        else:
            if not home or not os.path.isabs(home):
                raise ValueError("config home must be an absolute path")
            base = os.path.join(home, ".config")
        self._config_base = base
        self._root = os.path.join(base, CONFIG_DIR)
        self._global_path = os.path.join(self._root, filename)
        self._project_dir = os.path.join(
            self._root,
            PROJECTS_DIR,
            encode_project_path(self._project_root),
        )
        self._path = os.path.join(self._project_dir, filename)

    @property
    def path(self) -> str:
        return self._path

    @property
    def project_root(self) -> str:
        return self._project_root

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
        """Load configuration without activating any external executable."""

        return self._load_documents(())

    def load_for_synchronization(
        self,
        target_root: str | None = None,
        *,
        writable_exposures: Iterable[str] = (),
    ) -> ConfigDocument:
        """Load fresh target-root config and validate active execution authority."""

        target = self._project_root if target_root is None else target_root
        if not isinstance(target, str) or not os.path.isabs(target):
            raise InfrastructureFailure(
                "synchronization target root must be an absolute path",
                stream=OutputStream.STDERR,
            )
        exposures = tuple(writable_exposures)
        for exposure in exposures:
            if not isinstance(exposure, str) or not os.path.isabs(exposure):
                raise InfrastructureFailure(
                    "writable host exposure must be an absolute path",
                    stream=OutputStream.STDERR,
                )
        fresh = ConfigStore(
            os.path.realpath(target),
            home=None,
            xdg_config_home=self._config_base,
            filename=self._filename,
        )
        document = fresh._load_documents(exposures)
        for hook in document.sync_hooks:
            _validate_sync_hook_executable(hook, exposures)
        return document

    def _load_documents(self, writable_exposures: tuple[str, ...]) -> ConfigDocument:
        global_loaded = self._load_one(
            self._global_path,
            project=False,
            writable_exposures=writable_exposures,
        )
        project_loaded = self._load_one(
            self._path,
            project=True,
            writable_exposures=writable_exposures,
        )
        document = ConfigDocument()
        if global_loaded is not None:
            document = _merge_documents(document, global_loaded.document)
        if project_loaded is not None:
            document = _merge_documents(document, project_loaded.document)
        return ConfigDocument(
            net=document.net,
            binds=document.binds,
            ro_binds=document.ro_binds,
            cpus=document.cpus,
            memory=document.memory,
            environment=document.environment,
            template=document.template,
            autostop=document.autostop,
            git_seed_mode=document.git_seed_mode,
            sync_hooks=self._merge_sync_hooks(global_loaded, project_loaded),
        )

    def _load_one(
        self,
        path: str,
        *,
        project: bool,
        writable_exposures: tuple[str, ...],
    ) -> _LoadedConfig | None:
        if writable_exposures:
            _validate_resolution_authority(path, writable_exposures, "config document")
        if not os.path.isfile(path):
            return None
        net = None
        binds: list[str] = []
        ro_binds: list[str] = []
        cpus: str | None = None
        memory: str | None = None
        environment: list[tuple[str, str]] = []
        template: str | None = None
        autostop = None
        git_seed_mode: str | None = None
        hook_entries: list[_SyncHookEntry] = []
        hook_names: set[str] = set()
        with open(path) as config_file:
            for lineno, line in enumerate(config_file, 1):
                directive, value = _line_directive(line)
                if directive is None:
                    continue
                if directive in {"sync-hook", "no-sync-hook"}:
                    fields = value.split() if value is not None else []
                    if directive == "no-sync-hook":
                        if not project:
                            raise self._invalid(
                                lineno,
                                "'no-sync-hook' is valid only in project config",
                                path=path,
                            )
                        if len(fields) != 1 or not SYNC_HOOK_NAME.fullmatch(
                            fields[0]
                        ):
                            raise self._invalid(
                                lineno,
                                "'no-sync-hook' requires exactly one valid NAME",
                                path=path,
                            )
                        name = fields[0]
                        executable = None
                        guest_relative_file = None
                    else:
                        if len(fields) != 3 or not SYNC_HOOK_NAME.fullmatch(
                            fields[0]
                        ):
                            raise self._invalid(
                                lineno,
                                "'sync-hook' requires exactly NAME "
                                "ABSOLUTE_EXECUTABLE GUEST_RELATIVE_FILE",
                                path=path,
                            )
                        name, executable, guest_relative_file = fields
                        if "\x00" in executable or not os.path.isabs(executable):
                            raise self._invalid(
                                lineno,
                                "'sync-hook' executable must be absolute "
                                "and contain no NUL",
                                path=path,
                            )
                        try:
                            validate_guest_relative_file(guest_relative_file)
                        except ValueError as error:
                            raise self._invalid(
                                lineno,
                                f"'sync-hook' guest file {error}",
                                path=path,
                            ) from error
                    if name in hook_names:
                        raise self._invalid(
                            lineno,
                            f"sync hook name '{name}' appears more than once",
                            path=path,
                        )
                    hook_names.add(name)
                    hook_entries.append(
                        _SyncHookEntry(
                            name,
                            executable,
                            guest_relative_file,
                            path,
                            lineno,
                        )
                    )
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
        return _LoadedConfig(
            ConfigDocument(
                True if net is None else net,
                tuple(binds),
                tuple(ro_binds),
                cpus,
                memory,
                tuple(environment),
                template,
                autostop,
                git_seed_mode,
            ),
            tuple(hook_entries),
        )

    def _merge_sync_hooks(
        self,
        global_loaded: _LoadedConfig | None,
        project_loaded: _LoadedConfig | None,
    ) -> tuple[SyncHook, ...]:
        hooks: list[SyncHook | None] = []
        positions: dict[str, int] = {}
        global_names: set[str] = set()
        for entry in global_loaded.hooks if global_loaded is not None else ():
            assert entry.executable is not None
            assert entry.guest_relative_file is not None
            global_names.add(entry.name)
            positions[entry.name] = len(hooks)
            hooks.append(_entry_hook(entry))
        for entry in project_loaded.hooks if project_loaded is not None else ():
            if entry.executable is None:
                if entry.name not in global_names:
                    raise self._invalid(
                        entry.line,
                        f"'no-sync-hook' names undefined global hook '{entry.name}'",
                        path=entry.path,
                    )
                hooks[positions.pop(entry.name)] = None
                continue
            hook = _entry_hook(entry)
            if entry.name in positions:
                hooks[positions[entry.name]] = hook
            else:
                positions[entry.name] = len(hooks)
                hooks.append(hook)
        return tuple(hook for hook in hooks if hook is not None)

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
                if directive == "no-net" and amendment.net is True:
                    continue
                if (
                    directive in {"autostop", "keepalive"}
                    and amendment.autostop is not None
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
            elif directive in PATH_DIRECTIVES and value is not None:
                seen_paths[directive].add(self.document_identity(value))
            kept_lines.append(line)

        if amendment.net is False and "no-net" not in seen_booleans:
            kept_lines.append("no-net")
        if amendment.autostop is True and "autostop" not in seen_booleans:
            kept_lines.append("autostop")
        if amendment.autostop is False and "keepalive" not in seen_booleans:
            kept_lines.append("keepalive")
        for directive in ("cpus", "memory"):
            value = getattr(amendment, directive)
            if value is not None:
                kept_lines.append(f"{directive} {value}")
        if amendment.git_seed_mode is not None:
            if amendment.git_seed_mode not in GIT_SEED_MODES:
                raise InfrastructureFailure(
                    "git seed mode must be 'fast' or 'hardened'",
                    stream=OutputStream.STDERR,
                )
            kept_lines.append(f"git-seed-mode {amendment.git_seed_mode}")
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


def validate_guest_relative_file(value: str) -> str:
    """Require one normalized non-rooted POSIX file spelling."""

    if not value:
        raise ValueError("must not be empty")
    if "\x00" in value:
        raise ValueError("must not contain a NUL byte")
    if value.startswith("/"):
        raise ValueError("must be relative")
    components = value.split("/")
    if any(component in {"", ".", ".."} for component in components):
        raise ValueError("must be a normalized POSIX relative path")
    return value


def _entry_hook(entry: _SyncHookEntry) -> SyncHook:
    assert entry.executable is not None
    assert entry.guest_relative_file is not None
    return SyncHook(
        entry.name,
        entry.executable,
        entry.guest_relative_file,
        SyncHookProvenance(entry.path, entry.line),
    )


def _validate_sync_hook_executable(
    hook: SyncHook, writable_exposures: tuple[str, ...]
) -> None:
    try:
        _validate_resolution_authority(
            hook.executable,
            writable_exposures,
            "sync-hook executable",
        )
        metadata = os.stat(hook.executable)
    except InfrastructureFailure as error:
        raise InfrastructureFailure(
            f"{hook.provenance.path}:{hook.provenance.line}: {error.message}",
            stream=OutputStream.STDERR,
        ) from error
    except OSError as error:
        raise InfrastructureFailure(
            f"{hook.provenance.path}:{hook.provenance.line}: "
            f"sync-hook executable cannot be inspected: {error.strerror}",
            stream=OutputStream.STDERR,
        ) from error
    if not stat.S_ISREG(metadata.st_mode):
        raise InfrastructureFailure(
            f"{hook.provenance.path}:{hook.provenance.line}: "
            "sync-hook executable must be a regular file",
            stream=OutputStream.STDERR,
        )
    if not os.access(hook.executable, os.X_OK):
        raise InfrastructureFailure(
            f"{hook.provenance.path}:{hook.provenance.line}: "
            "sync-hook executable must be executable",
            stream=OutputStream.STDERR,
        )


def _validate_resolution_authority(
    path: str,
    writable_exposures: tuple[str, ...],
    label: str,
) -> None:
    if not os.path.isabs(path):
        raise InfrastructureFailure(
            f"{label} path must be absolute",
            stream=OutputStream.STDERR,
        )
    if "\x00" in path:
        raise InfrastructureFailure(
            f"{label} path contains a NUL byte",
            stream=OutputStream.STDERR,
        )
    forbidden = tuple(
        candidate
        for exposure in writable_exposures
        for candidate in (
            os.path.normpath(exposure),
            os.path.realpath(exposure),
        )
    )
    current = os.path.sep
    for component in path.split(os.path.sep)[1:]:
        if not component:
            continue
        current = os.path.join(current, component)
        for candidate in (
            os.path.normpath(current),
            os.path.realpath(current),
        ):
            if any(_path_is_within(candidate, root) for root in forbidden):
                raise InfrastructureFailure(
                    f"{label} resolution crosses active guest-writable "
                    f"exposure {candidate!r}",
                    stream=OutputStream.STDERR,
                )


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _merge_documents(base: ConfigDocument, override: ConfigDocument) -> ConfigDocument:
    return ConfigDocument(
        net=override.net if override.net is not True else base.net,
        binds=(*base.binds, *override.binds),
        ro_binds=(*base.ro_binds, *override.ro_binds),
        cpus=override.cpus if override.cpus is not None else base.cpus,
        memory=override.memory if override.memory is not None else base.memory,
        environment=(*base.environment, *override.environment),
        template=override.template if override.template is not None else base.template,
        autostop=(
            override.autostop
            if override.autostop is not None
            else base.autostop
        ),
        git_seed_mode=(
            override.git_seed_mode
            if override.git_seed_mode is not None
            else base.git_seed_mode
        ),
    )


def _line_directive(line: str) -> tuple[str | None, str | None]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None, None
    parts = stripped.split(None, 1)
    return parts[0], parts[1] if len(parts) == 2 else None
