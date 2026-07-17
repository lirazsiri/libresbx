"""Thin planning and execution adapter for the open-source Microsandbox CLI."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from .environment_templates import ResolvedTemplate
from .errors import InfrastructureFailure, OutputStream
from .models import CommandOutcome, Invocation, ProjectionMode


DEFAULT_IMAGE = (
    "node@sha256:175215a1f306ed5df592434b99cc2019f70624373fe49cb659240a618a846aed"
)
EMPTY_MASK_FILE = os.path.join(os.path.dirname(__file__), "_empty")
CODEX_PACKAGE = "@openai/codex@0.144.5"
CLAUDE_PACKAGE = "@anthropic-ai/claude-code@2.1.211"
CODEX_YOLO_FLAG = "--dangerously-bypass-approvals-and-sandbox"
CODEX_YOLO_ALIAS = "--yolo"
CLAUDE_YOLO_FLAG = "--dangerously-skip-permissions"
_IDENTITY_LABEL = "sbx.identity"
_MANAGED_LABEL = "sbx.managed"
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_MEMORY = re.compile(r"([1-9][0-9]*)([mMgG])\Z")
_MAX_CPUS = 256
_MAX_DEFAULT_MEMORY_MIB = 32 * 1024
_TERMINAL_ENVIRONMENT = (
    "COLORTERM",
    "TERM_PROGRAM",
    "TERM_PROGRAM_VERSION",
    "TERM_FEATURES",
)
_AGENT_AUTH_PATHS = {
    "codex": (".codex/auth.json", "/root/.codex/auth.json"),
    "claude": (".claude/.credentials.json", "/root/.claude/.credentials.json"),
}


@dataclass(frozen=True)
class MicrosandboxProjection:
    """One live mount or private pre-boot copy at a declared guest path."""

    source: str
    destination: str
    mode: ProjectionMode
    directory: bool


@dataclass(frozen=True)
class MicrosandboxPlan:
    """Complete immutable translation of one invocation to Microsandbox."""

    invocation: Invocation
    sandbox_name: str
    identity: str
    image: str
    projections: tuple[MicrosandboxProjection, ...]
    hidden_paths: tuple[str, ...]
    network: bool
    cpus: int | None
    memory: str | None
    environment: tuple[tuple[str, str], ...]
    secrets: tuple[tuple[str, str], ...]
    agent: str | None
    tty: bool
    template_selector: str | None
    template: ResolvedTemplate | None

    @classmethod
    def build(
        cls,
        invocation: Invocation,
        *,
        binds: Sequence[str] = (),
        ro_binds: Sequence[str] = (),
        network: bool = True,
        cpus: str | None = None,
        memory: str | None = None,
        environment: Sequence[tuple[str, str]] = (),
        hidden_paths: Sequence[str] = (),
        host_environment: Mapping[str, str] | None = None,
        tty: bool = False,
        image: str = DEFAULT_IMAGE,
        template: ResolvedTemplate | None = None,
        template_selector: str | None = None,
        canonicalize: Callable[[str], str] = os.path.realpath,
        is_directory: Callable[[str], bool] = os.path.isdir,
        exists: Callable[[str], bool] = os.path.exists,
    ) -> "MicrosandboxPlan":
        effective_image = template.image if template and template.image else image
        if "@sha256:" not in effective_image or effective_image.endswith("@sha256:"):
            raise ValueError("Microsandbox image must be pinned by sha256 digest")

        canonical_cwd = canonicalize(invocation.cwd)
        if not os.path.isabs(canonical_cwd) or not exists(canonical_cwd):
            raise ValueError("working directory must be an existing absolute path")

        projections = [
            MicrosandboxProjection(
                canonical_cwd,
                canonical_cwd,
                ProjectionMode.READ_WRITE,
                True,
            )
        ]
        for paths, mode in (
            (binds, ProjectionMode.READ_WRITE),
            (ro_binds, ProjectionMode.READ_ONLY),
        ):
            for source in paths:
                canonical = canonicalize(source)
                if not os.path.isabs(canonical) or not exists(canonical):
                    raise ValueError(f"sandbox path does not exist: {source}")
                if canonical == os.path.sep:
                    raise ValueError("exposing the host root is not allowed")
                projections.append(
                    MicrosandboxProjection(
                        canonical,
                        canonical,
                        mode,
                        is_directory(canonical),
                    )
                )

        projections = list(_deduplicate_projections(projections))
        _reject_projection_conflicts(projections)

        hidden = tuple(canonicalize(path) for path in hidden_paths)
        if hidden and not exists(EMPTY_MASK_FILE):
            raise ValueError("installed Microsandbox mask file is missing")
        for destination in hidden:
            if not os.path.isabs(destination):
                raise ValueError("hidden sandbox paths must be absolute")
            if not _path_is_within(destination, canonical_cwd):
                raise ValueError(
                    f"hidden sandbox path is outside the working directory: {destination}"
                )

        agent = _agent_kind(invocation.argv[0])
        cpu_count = _parse_cpus(cpus)
        memory_size = _parse_memory(memory)
        if agent is not None:
            if cpu_count is None:
                cpu_count = _agent_default_cpus()
            if memory_size is None:
                memory_size = _agent_default_memory()
        forwarded = _validate_environment(environment)
        normalized_argv = _agent_yolo_argv(invocation.argv, agent)
        if agent is not None and not network:
            raise ValueError(
                f"{agent} requires network access for authentication and model access"
            )

        host_values = {} if host_environment is None else host_environment
        if agent is not None and tty:
            forwarded = _agent_terminal_environment(forwarded, host_values)
        secrets: list[tuple[str, str]] = []
        if network and agent == "codex" and host_values.get("OPENAI_API_KEY"):
            secrets.append(("OPENAI_API_KEY", "api.openai.com"))
        if network and agent == "claude" and host_values.get("ANTHROPIC_API_KEY"):
            secrets.append(("ANTHROPIC_API_KEY", "api.anthropic.com"))

        if agent is not None and not secrets:
            home = host_values.get("HOME")
            if home:
                relative_source, destination = _AGENT_AUTH_PATHS[agent]
                source = canonicalize(os.path.join(home, relative_source))
                if exists(source):
                    projections.append(
                        MicrosandboxProjection(
                            source,
                            destination,
                            ProjectionMode.READ_WRITE,
                            False,
                        )
                    )
                    projections = list(_deduplicate_projections(projections))
                    _reject_projection_conflicts(projections)

        template_projections = _template_projections(template)
        _reject_template_conflicts(template_projections, projections, hidden)

        identity_document = {
            "cwd": canonical_cwd,
            "image": effective_image,
            "network": network,
            "cpus": cpu_count,
            "memory": memory_size,
            "agent": agent,
            "projections": [
                {
                    "source": projection.source,
                    "destination": projection.destination,
                    "mode": projection.mode.value,
                    "directory": projection.directory,
                }
                for projection in projections
            ],
            "hidden_paths": hidden,
            "secrets": [name for name, _host in secrets],
        }
        if template is not None:
            identity_document["template_digest"] = template.digest
        encoded = json.dumps(
            identity_document, sort_keys=True, separators=(",", ":")
        ).encode()
        identity = hashlib.sha256(encoded).hexdigest()
        project = re.sub(r"[^a-z0-9]+", "-", os.path.basename(canonical_cwd).lower())
        project = project.strip("-")[:32] or "project"

        return cls(
            invocation=Invocation(normalized_argv, canonical_cwd),
            sandbox_name=f"sbx-{project}-{identity[:12]}",
            identity=identity,
            image=effective_image,
            projections=(*projections, *template_projections),
            hidden_paths=hidden,
            network=network,
            cpus=cpu_count,
            memory=memory_size,
            environment=forwarded,
            secrets=tuple(secrets),
            agent=agent,
            tty=tty,
            template_selector=template_selector,
            template=template,
        )

    def create_argv(self, executable: str) -> tuple[str, ...]:
        argv = [
            executable,
            "create",
            "--name",
            self.sandbox_name,
            "--label",
            f"{_MANAGED_LABEL}=true",
            "--label",
            f"{_IDENTITY_LABEL}={self.identity}",
            "--pull",
            "if-missing",
        ]
        if self.cpus is not None:
            argv.extend(("--cpus", str(self.cpus)))
        if self.memory is not None:
            argv.extend(("--memory", self.memory))
        if not self.network:
            argv.append("--no-net")
        for name, host in self.secrets:
            argv.extend(("--secret", f"{name}@{host}"))
        if self.secrets:
            argv.extend(("--on-secret-violation", "block-and-terminate"))

        created_directories: set[str] = set()
        for projection in self.projections:
            if projection.mode is not ProjectionMode.READ_WRITE:
                continue
            directory = (
                projection.destination
                if projection.directory
                else os.path.dirname(projection.destination)
            )
            if (
                directory
                and directory != os.path.sep
                and directory not in created_directories
            ):
                argv.extend(("--mkdir", directory))
                created_directories.add(directory)

        for projection in self.projections:
            specification = f"{projection.source}:{projection.destination}"
            if projection.mode is ProjectionMode.READ_WRITE:
                argv.extend(
                    (
                        "--mount-dir" if projection.directory else "--mount-file",
                        specification,
                    )
                )
            else:
                parent = os.path.dirname(projection.destination)
                if (
                    parent
                    and parent != os.path.sep
                    and parent not in created_directories
                ):
                    argv.extend(("--mkdir", parent))
                    created_directories.add(parent)
                argv.extend(
                    (
                        "--copy-dir" if projection.directory else "--copy-file",
                        specification,
                    )
                )
        for destination in self.hidden_paths:
            argv.extend(
                ("--mount-file", f"{EMPTY_MASK_FILE}:{destination}:ro")
            )
        argv.append(self.image)
        return tuple(argv)

    def exec_argv(self, executable: str) -> tuple[str, ...]:
        argv = [executable, "exec", "--quiet"]
        argv.append("--tty" if self.tty else "--stream")
        argv.extend(("--workdir", self.invocation.cwd))
        for name, value in self.environment:
            argv.extend(("--env", f"{name}={value}"))
        argv.extend((self.sandbox_name, "--", *self.invocation.argv))
        return tuple(argv)


@dataclass(frozen=True)
class MicrosandboxDependencies:
    """Fixture seam around the single external process boundary."""

    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run


class MicrosandboxSession:
    """Create or reconnect one persistent VM and execute a command in it."""

    def __init__(
        self,
        plan: MicrosandboxPlan,
        *,
        executable: str,
        host_environment: Mapping[str, str],
        progress: Callable[[str], None] | None = None,
        progress_interval: float | None = None,
        dependencies: MicrosandboxDependencies | None = None,
    ) -> None:
        if not os.path.isabs(executable):
            raise ValueError("Microsandbox executable must be an absolute path")
        if progress_interval is not None and progress_interval <= 0:
            raise ValueError("progress interval must be positive")
        self.plan = plan
        self.executable = executable
        self._environment = dict(host_environment)
        self._run = (dependencies or MicrosandboxDependencies()).run
        self._progress = progress
        self._progress_interval = progress_interval
        self.notices: tuple[str, ...] = ()

    def execute(self) -> CommandOutcome:
        records = self._list()
        record = next(
            (item for item in records if item.get("name") == self.plan.sandbox_name),
            None,
        )
        if record is None:
            self._report(
                f"Creating persistent Microsandbox '{self.plan.sandbox_name}' "
                "with the pinned image. First run may take a while."
            )
            self._checked(
                self.plan.create_argv(self.executable),
                "create sandbox",
                waiting=(
                    f"Still preparing Microsandbox '{self.plan.sandbox_name}'; "
                    "the image may be downloading or materializing"
                ),
            )
            action = "Created"
        else:
            inspected = self._inspect()
            active_config = inspected.get("active_config")
            if not isinstance(active_config, dict):
                raise _failure("Microsandbox inspect JSON has no active config.")
            labels = active_config.get("labels", {})
            if not isinstance(labels, dict) or labels.get(_MANAGED_LABEL) != "true":
                raise _failure(
                    f"Refusing to reuse unowned Microsandbox '{self.plan.sandbox_name}'."
                )
            if labels.get(_IDENTITY_LABEL) != self.plan.identity:
                raise _failure(
                    f"Microsandbox '{self.plan.sandbox_name}' does not match its plan. "
                    "Remove it explicitly with 'msb rm' and retry."
                )
            status = inspected.get("status")
            if status == "Stopped":
                self._report(
                    f"Starting persistent Microsandbox '{self.plan.sandbox_name}'."
                )
                self._checked(
                    (self.executable, "start", "--quiet", self.plan.sandbox_name),
                    "start sandbox",
                )
            elif status != "Running":
                raise _failure(
                    f"Microsandbox '{self.plan.sandbox_name}' is {status!r}, not running."
                )
            action = "Reconnected to"

        self._ensure_agent()
        self._report(f"Executing command in Microsandbox '{self.plan.sandbox_name}'.")
        completed = self._run(
            self.plan.exec_argv(self.executable),
            env=self._environment,
            check=False,
        )
        self.notices = (
            f"{action} persistent Microsandbox '{self.plan.sandbox_name}'. "
            f"Remove it with 'msb rm {self.plan.sandbox_name}'.",
        )
        return CommandOutcome.from_returncode(completed.returncode)

    def close(self) -> None:
        """Persistent Microsandbox state intentionally outlives this invocation."""

    def _report(self, message: str) -> None:
        if self._progress is not None:
            self._progress(message)

    def _list(self) -> list[dict[str, object]]:
        completed = self._capture(
            (self.executable, "list", "--format", "json"), "list sandboxes"
        )
        try:
            document = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure("Microsandbox returned invalid list JSON.") from error
        if not isinstance(document, list) or not all(
            isinstance(item, dict) for item in document
        ):
            raise _failure("Microsandbox list JSON has an unsupported shape.")
        return document

    def _inspect(self) -> dict[str, object]:
        completed = self._capture(
            (
                self.executable,
                "inspect",
                "--format",
                "json",
                self.plan.sandbox_name,
            ),
            "inspect sandbox",
        )
        try:
            document = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            raise _failure("Microsandbox returned invalid inspect JSON.") from error
        if not isinstance(document, dict):
            raise _failure("Microsandbox inspect JSON has an unsupported shape.")
        return document

    def _ensure_agent(self) -> None:
        if self.plan.agent is None:
            return
        executable, package, expected = {
            "codex": ("codex", CODEX_PACKAGE, "0.144.5"),
            "claude": ("claude", CLAUDE_PACKAGE, "2.1.211"),
        }[self.plan.agent]
        probe = self._run(
            (
                self.executable,
                "exec",
                "--no-tty",
                "--quiet",
                self.plan.sandbox_name,
                "--",
                executable,
                "--version",
            ),
            env=self._environment,
            check=False,
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0 and expected in probe.stdout:
            return
        self._report(
            f"Installing pinned {self.plan.agent} in Microsandbox "
            f"'{self.plan.sandbox_name}'."
        )
        self._checked(
            (
                self.executable,
                "exec",
                "--no-tty",
                self.plan.sandbox_name,
                "--",
                "npm",
                "install",
                "--global",
                "--no-audit",
                "--no-fund",
                package,
            ),
            f"install pinned {self.plan.agent}",
            waiting=(
                f"Still installing pinned {self.plan.agent} in Microsandbox "
                f"'{self.plan.sandbox_name}'"
            ),
        )

    def _capture(
        self, argv: Sequence[str], operation: str
    ) -> subprocess.CompletedProcess[str]:
        completed = self._run(
            tuple(argv),
            env=self._environment,
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "unknown error").strip()
            raise _failure(f"Could not {operation}: {detail}")
        return completed

    def _checked(
        self,
        argv: Sequence[str],
        operation: str,
        *,
        waiting: str | None = None,
    ) -> None:
        stopped = threading.Event()
        reporter: threading.Thread | None = None
        if (
            waiting is not None
            and self._progress is not None
            and self._progress_interval is not None
        ):
            reporter = threading.Thread(
                target=self._report_while_waiting,
                args=(stopped, waiting),
                daemon=True,
            )
            reporter.start()
        try:
            completed = self._run(tuple(argv), env=self._environment, check=False)
        finally:
            stopped.set()
            if reporter is not None:
                reporter.join()
        if completed.returncode != 0:
            raise _failure(f"Could not {operation}; Microsandbox exited with "
                           f"status {completed.returncode}.")

    def _report_while_waiting(self, stopped: threading.Event, message: str) -> None:
        assert self._progress_interval is not None
        elapsed = self._progress_interval
        while not stopped.wait(self._progress_interval):
            self._report(f"{message} ({elapsed:g}s elapsed).")
            elapsed += self._progress_interval


def discover_microsandbox(
    *,
    home: str,
    is_file: Callable[[str], bool] = os.path.isfile,
    is_executable: Callable[[str, int], bool] = os.access,
) -> str:
    """Find only conventional, absolute Microsandbox installation paths."""

    candidates = (
        os.path.join(home, ".local", "bin", "msb"),
        os.path.join(home, ".microsandbox", "bin", "msb"),
        "/usr/local/bin/msb",
        "/usr/bin/msb",
    )
    for candidate in candidates:
        if is_file(candidate) and is_executable(candidate, os.X_OK):
            return candidate
    raise _failure(
        "Microsandbox is required. Install the open-source 'msb' CLI "
        "from https://github.com/superradcompany/microsandbox and retry."
    )


def format_dry_run(plan: MicrosandboxPlan, executable: str) -> str:
    """Render create/bootstrap/exec intent without exposing environment values."""

    blocks = []
    if plan.template is not None:
        selector = plan.template_selector or plan.template.path
        template_lines = [
            "# environment-template",
            f"# selector {_dry_run_quote(selector)}",
            f"# resolved-file {_dry_run_quote(plan.template.path)}",
            f"# digest {_dry_run_quote(plan.template.digest)}",
            f"# effective-image {_dry_run_quote(plan.image)}",
        ]
        template_lines.extend(
            _dry_run_join(("COPY", item.source, item.destination))
            for item in plan.template.copies
        )
        blocks.append("\n".join(template_lines))
    blocks.append(
        "# create-if-missing\n" + _dry_run_join(plan.create_argv(executable))
    )
    if plan.agent is not None:
        package = CODEX_PACKAGE if plan.agent == "codex" else CLAUDE_PACKAGE
        blocks.append(
            "# bootstrap-if-needed\n"
            + _dry_run_join(
                (
                    executable,
                    "exec",
                    plan.sandbox_name,
                    "--",
                    "npm",
                    "install",
                    "--global",
                    package,
                )
            )
        )
    redacted = list(plan.exec_argv(executable))
    for index, argument in enumerate(redacted[:-1]):
        if argument == "--env":
            name = redacted[index + 1].split("=", 1)[0]
            redacted[index + 1] = f"{name}=<redacted>"
    blocks.append("# execute\n" + _dry_run_join(redacted))
    return "\n\n".join(blocks)


def _dry_run_join(arguments: Sequence[str]) -> str:
    return " ".join(_dry_run_quote(argument) for argument in arguments)


def _dry_run_quote(value: str) -> str:
    """Quote one argument after escaping anything unsafe in line output."""

    escaped: list[str] = []
    named_controls = {
        "\a": r"\a",
        "\b": r"\b",
        "\t": r"\t",
        "\n": r"\n",
        "\v": r"\v",
        "\f": r"\f",
        "\r": r"\r",
    }
    for character in value:
        if character == "\\":
            escaped.append(r"\\")
        elif character in named_controls:
            escaped.append(named_controls[character])
        elif character.isprintable():
            escaped.append(character)
        else:
            codepoint = ord(character)
            if codepoint <= 0xFF:
                escaped.append(f"\\x{codepoint:02x}")
            elif codepoint <= 0xFFFF:
                escaped.append(f"\\u{codepoint:04x}")
            else:
                escaped.append(f"\\U{codepoint:08x}")
    return shlex.quote("".join(escaped))


def _parse_cpus(value: str | None) -> int | None:
    if value is None:
        return None
    if not value.isdecimal() or not 1 <= int(value) <= 256:
        raise ValueError("--cpus must be an integer between 1 and 256")
    return int(value)


def _agent_default_cpus() -> int:
    """Match the established agent-sandbox default within Microsandbox limits."""

    count = os.cpu_count()
    if count is None or count < 1:
        raise ValueError("could not determine host CPUs; set --cpus explicitly")
    return min(count, _MAX_CPUS)


def _agent_default_memory() -> str:
    """Use half of physical host memory, capped at 32 GiB."""

    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError) as error:
        raise ValueError(
            "could not determine host memory; set --memory explicitly"
        ) from error
    if pages < 1 or page_size < 1:
        raise ValueError("could not determine host memory; set --memory explicitly")
    half_memory_mib = pages * page_size // 2 // (1024 * 1024)
    return f"{max(1, min(half_memory_mib, _MAX_DEFAULT_MEMORY_MIB))}M"


def _agent_terminal_environment(
    explicit: Sequence[tuple[str, str]],
    host_environment: Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    defaults = [("TERM", "xterm-256color")]
    defaults.extend(
        (name, host_environment[name])
        for name in _TERMINAL_ENVIRONMENT
        if host_environment.get(name)
    )
    return _validate_environment((*defaults, *explicit))


def _parse_memory(value: str | None) -> str | None:
    if value is None:
        return None
    match = _MEMORY.fullmatch(value)
    if match is None:
        raise ValueError("--memory must be a positive integer followed by M or G")
    return f"{int(match.group(1))}{match.group(2).upper()}"


def _validate_environment(
    values: Sequence[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    observed: dict[str, str] = {}
    for name, value in values:
        if _ENVIRONMENT_NAME.fullmatch(name) is None:
            raise ValueError(f"invalid environment variable name: {name!r}")
        observed[name] = value
    return tuple(observed.items())


def _agent_kind(command: str) -> str | None:
    executable = os.path.basename(command).lower()
    if executable == "codex":
        return "codex"
    if executable == "claude":
        return "claude"
    return None


def _agent_yolo_argv(argv: Sequence[str], agent: str | None) -> tuple[str, ...]:
    if agent == "codex":
        if CODEX_YOLO_FLAG in argv or CODEX_YOLO_ALIAS in argv:
            return tuple(argv)
        return (argv[0], CODEX_YOLO_FLAG, *argv[1:])
    if agent == "claude":
        if (
            CLAUDE_YOLO_FLAG in argv
            or _claude_permission_mode(argv) == "bypassPermissions"
        ):
            return tuple(argv)
        return (argv[0], CLAUDE_YOLO_FLAG, *argv[1:])
    return tuple(argv)


def _claude_permission_mode(argv: Sequence[str]) -> str | None:
    for index, argument in enumerate(argv):
        if argument.startswith("--permission-mode="):
            return argument.split("=", 1)[1]
        if argument == "--permission-mode" and index + 1 < len(argv):
            return argv[index + 1]
    return None


def _deduplicate_projections(
    projections: Sequence[MicrosandboxProjection],
) -> tuple[MicrosandboxProjection, ...]:
    result: list[MicrosandboxProjection] = []
    by_destination: dict[str, MicrosandboxProjection] = {}
    for projection in projections:
        previous = by_destination.get(projection.destination)
        if previous is not None:
            if previous != projection:
                raise ValueError(
                    f"conflicting sandbox path: {projection.destination}"
                )
            continue
        by_destination[projection.destination] = projection
        result.append(projection)
    return tuple(result)


def _template_projections(
    template: ResolvedTemplate | None,
) -> tuple[MicrosandboxProjection, ...]:
    if template is None:
        return ()
    projections: list[MicrosandboxProjection] = []
    for item in template.copies:
        if not os.path.isabs(item.source):
            raise ValueError(f"template source must be absolute: {item.source}")
        if not os.path.isabs(item.destination):
            raise ValueError(
                f"template destination must be absolute: {item.destination}"
            )
        if item.kind not in {"file", "directory"}:
            raise ValueError(f"unsupported template source kind: {item.kind}")
        projections.append(
            MicrosandboxProjection(
                item.source,
                item.destination,
                ProjectionMode.READ_ONLY,
                item.kind == "directory",
            )
        )
    return tuple(projections)


def _reject_template_conflicts(
    template_projections: Sequence[MicrosandboxProjection],
    projections: Sequence[MicrosandboxProjection],
    hidden_paths: Sequence[str],
) -> None:
    for index, left in enumerate(template_projections):
        for right in template_projections[index + 1 :]:
            if _paths_overlap(left.destination, right.destination):
                raise ValueError(
                    "environment template destinations overlap: "
                    f"{left.destination} and {right.destination}"
                )
        for destination in hidden_paths:
            if _paths_overlap(left.destination, destination):
                raise ValueError(
                    "environment template destination overlaps hidden path: "
                    f"{left.destination} and {destination}"
                )
        for right in projections:
            if _paths_overlap(left.destination, right.destination):
                raise ValueError(
                    "environment template destination overlaps sandbox path: "
                    f"{left.destination} and {right.destination}"
                )


def _reject_projection_conflicts(
    projections: Sequence[MicrosandboxProjection],
) -> None:
    for index, left in enumerate(projections):
        for right in projections[index + 1 :]:
            if (
                _paths_overlap(left.destination, right.destination)
                and left.mode is not right.mode
            ):
                raise ValueError(
                    "read-only copies cannot overlap live writable mounts: "
                    f"{left.destination} and {right.destination}"
                )


def _paths_overlap(left: str, right: str) -> bool:
    try:
        common = os.path.commonpath((left, right))
    except ValueError:
        return False
    return common in {left, right}


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _failure(message: str) -> InfrastructureFailure:
    return InfrastructureFailure(message, stream=OutputStream.STDERR)
