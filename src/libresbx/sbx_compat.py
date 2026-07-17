"""Pure Docker Sandbox-style argv translation for the Microsandbox CLI.

This module deliberately owns no provider process or sandbox state.  It
classifies argv into the existing LibreSBX managed path or immutable requests
for the backend to execute.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_MANAGED_GLOBALS = {
    "--no-kvm",
    "--no-net",
    "--ptrace",
    "--no-ptrace",
    "--save",
    "--dry-run",
    "--help",
    "-h",
}
_MANAGED_VALUE_GLOBALS = {
    "--bind",
    "--ro-bind",
    "--cpus",
    "--memory",
    "--env",
    "--template",
}
_UNSUPPORTED_COMMANDS = {
    "create",
    "clone",
    "templates",
    "template",
    "kits",
    "kit",
    "policy",
    "policies",
    "secrets",
    "secret",
    "ports",
    "reset",
    "tui",
    "completion",
    "setup",
    "login",
    "logout",
    "daemon",
}
_LIFECYCLE_COMMANDS = {"ls", "exec", "stop", "rm", "cp", "version", "diagnose"}


class CompatibilityError(ValueError):
    """An argv shape rejected locally before provider activity."""


@dataclass(frozen=True)
class ManagedRequest:
    argv: tuple[str, ...]
    workspace: str | None = None


@dataclass(frozen=True)
class ProviderRequest:
    argv: tuple[str, ...]
    inspect_target: str | None = None


@dataclass(frozen=True)
class HelpRequest:
    command: str | None = None


CompatibilityRequest = ManagedRequest | ProviderRequest | HelpRequest


TOP_LEVEL_HELP = """\
Docker Sandbox-style compatibility (translation-only; no Docker runtime):
  sbx run [--cpus N] [-m SIZE|--memory SIZE] claude|codex [WORKSPACE] [-- ARGS...]
  sbx run [--cpus N] [-m SIZE|--memory SIZE] -- COMMAND [ARG...]
  sbx ls [--json] [-q|--quiet]
  sbx exec [-i|-t|-it] [-e ENV] [-w DIR] [-u USER] NAME [--] COMMAND [ARG...]
  sbx stop NAME [NAME...]
  sbx rm (-f|--force) NAME [NAME...]       Force may appear among the names
  sbx cp LOCAL NAME:/absolute/path         Either direction; one remote end
  sbx version

Run is managed by LibreSBX. Post-run CPU/memory options must use the split
forms shown above and precede the profile or --. WORKSPACE is recognized only
as ., .., ./..., ../..., or an absolute path to an existing directory; use
./project instead of Docker's bare project spelling. It becomes the effective
project cwd and selects its host-owned project configuration/default-template
identity under ${XDG_CONFIG_HOME:-$HOME/.config}/libresbx. Repository-local
.libresbx remains ignored. It also drives relative template paths and sources,
mounts, identity, and execution. With no WORKSPACE, the invocation cwd remains
effective. Tokens after -- are unchanged.

Exec ENV is NAME=VALUE or a NAME resolved from the host (an unset name fails
locally). With neither -i nor -t it is non-TTY; -i streams; -t, -it, and -ti
allocate a TTY. Long aliases are --interactive, --tty, --env, --workdir, and
--user. List and provider-command output uses Microsandbox semantics and schema,
not Docker output schemas.

Lifecycle resource names may target any Microsandbox resource permitted by the
caller; they are not limited to sandboxes created or managed by LibreSBX.

LibreSBX/Microsandbox provider health:
  sbx diagnose                    Read-only alias for 'msb doctor'
  sbx -D diagnose | --debug diagnose Alias for 'msb --debug doctor'

Use 'sbx help COMMAND' or 'sbx COMMAND --help' for local, provider-free help.
LibreSBX global options before the command keep the whole invocation managed;
only leading -D/--debug prefixes compatibility provider commands. Unknown or
otherwise unrecognized commands remain managed workloads. Diagnose accepts no
other tokens: its output/upload and repair flags (--fix/-y) are rejected locally.

This is a named subset, not full Docker compatibility. Only direct Microsandbox
operations are translated. Create/clone state, Docker templates/kits, ports,
secrets, policy, reset, TUI, completion, login, setup, and daemon features are
deferred; use LibreSBX templates or the Microsandbox CLI where applicable.
"""

_LIFECYCLE_AUTHORITY = (
    "Lifecycle resource names may target any Microsandbox resource permitted "
    "by the caller; they are not limited to LibreSBX-managed resources.\n"
)
_COMMAND_HELP = {
    "run": "Usage: sbx run [--cpus N] [-m SIZE|--memory SIZE] claude|codex [WORKSPACE] [-- ARGS...]\n       sbx run [--cpus N] [-m SIZE|--memory SIZE] -- COMMAND [ARG...]\nCPU/memory options are post-run split forms and precede the profile or --.\nWORKSPACE must be ., .., ./..., ../..., or absolute and an existing directory;\nuse ./project instead of a bare project token. It becomes the effective cwd and\nselects its host-owned project configuration/default-template identity under\n${XDG_CONFIG_HOME:-$HOME/.config}/libresbx; repository-local .libresbx remains\nignored. It also drives relative template paths and sources, mounts, identity,\nand execution. Omission keeps the launch cwd. Tokens after -- are passed unchanged.\n",
    "ls": "Usage: sbx ls [--json] [-q|--quiet]\nTranslates to 'msb list'; output uses the Microsandbox schema.\n" + _LIFECYCLE_AUTHORITY,
    "exec": "Usage: sbx exec [-i|--interactive] [-t|--tty] [-e ENV|--env ENV] [-w DIR|--workdir DIR] [-u USER|--user USER] NAME [--] COMMAND [ARG...]\nENV is NAME=VALUE or a NAME resolved from the host environment; an unset or malformed\nname fails locally. Neither -i nor -t is non-TTY, -i streams, and -t/-it/-ti uses a TTY.\n" + _LIFECYCLE_AUTHORITY,
    "stop": "Usage: sbx stop NAME [NAME...]\n" + _LIFECYCLE_AUTHORITY,
    "rm": "Usage: sbx rm -f|--force NAME [NAME...]\nForce is required and may appear before or after names.\n" + _LIFECYCLE_AUTHORITY,
    "cp": "Usage: sbx cp LOCAL NAME:/absolute/path\n       sbx cp NAME:/absolute/path LOCAL\nExactly one endpoint must be inside a sandbox; --follow-link is deferred.\n" + _LIFECYCLE_AUTHORITY,
    "version": "Usage: sbx version\nReports the Microsandbox provider version.\n" + _LIFECYCLE_AUTHORITY,
    "diagnose": "Usage: sbx diagnose\n       sbx -D diagnose\n       sbx --debug diagnose\nLibreSBX/Microsandbox provider health alias for read-only 'msb doctor'.\nNo other tokens are accepted: repair (--fix/-y), output, and upload flags fail locally.\n",
}


def help_text(command: str | None) -> str:
    if command is None:
        return TOP_LEVEL_HELP
    return _COMMAND_HELP[command]


def classify(
    argv: Sequence[str], *, environment: Mapping[str, str] | None = None
) -> CompatibilityRequest:
    """Classify argv without filesystem access or subprocess activity."""

    arguments = tuple(argv)
    if not arguments or _managed_global_wins(arguments[0]):
        return ManagedRequest(arguments)

    debug = False
    if arguments[0] in {"-D", "--debug"}:
        debug = True
        arguments = arguments[1:]
        if not arguments:
            raise CompatibilityError("--debug requires a supported compatibility command")
        if arguments[0] in {"-D", "--debug"}:
            raise CompatibilityError("--debug may be specified only once")

    command = arguments[0]
    operands = arguments[1:]

    if command == "help":
        if debug and operands == ("diagnose",):
            raise CompatibilityError(
                "diagnose help is local-only; use 'sbx diagnose --help' without --debug"
            )
        if not operands:
            return HelpRequest()
        if len(operands) == 1 and operands[0] in (*_LIFECYCLE_COMMANDS, "run"):
            return HelpRequest(operands[0])
        raise CompatibilityError("help requires one supported command name")

    if command in (*_LIFECYCLE_COMMANDS, "run") and operands in {("--help",), ("-h",)}:
        if command == "diagnose" and debug:
            raise CompatibilityError(
                "diagnose help is local-only; use 'sbx diagnose --help' without --debug"
            )
        return HelpRequest(command)

    if command == "run":
        if debug:
            raise CompatibilityError("--debug is not supported for managed run")
        return _parse_run(arguments)
    if command in _UNSUPPORTED_COMMANDS:
        raise CompatibilityError(_unsupported_command_message(command))
    if command not in _LIFECYCLE_COMMANDS:
        if debug:
            raise CompatibilityError(
                f"--debug is supported only with compatibility lifecycle commands, not {command!r}"
            )
        return ManagedRequest(tuple(argv))

    parser = {
        "ls": _parse_ls,
        "exec": _parse_exec,
        "stop": _parse_stop,
        "rm": _parse_rm,
        "cp": _parse_cp,
        "version": _parse_version,
        "diagnose": _parse_diagnose,
    }[command]
    request = (
        _parse_exec(operands, environment=environment)
        if command == "exec"
        else parser(operands)
    )
    prefix = ("--debug",) if debug else ()
    return ProviderRequest(
        (*prefix, *request.argv),
        inspect_target=request.inspect_target,
    )


def resolve_workspace(request: ManagedRequest, *, outer_cwd: str) -> ManagedRequest:
    """Validate and resolve the classifier's lexical workspace candidate."""

    if request.workspace is None:
        return request
    resolved = os.path.realpath(os.path.join(outer_cwd, request.workspace))
    if not os.path.isdir(resolved):
        raise CompatibilityError(
            f"run workspace must resolve to an existing directory: {request.workspace}"
        )
    return ManagedRequest(request.argv, resolved)


def _managed_global_wins(argument: str) -> bool:
    if argument in _MANAGED_GLOBALS or argument in _MANAGED_VALUE_GLOBALS:
        return True
    return any(argument.startswith(f"{name}=") for name in _MANAGED_VALUE_GLOBALS)


def _parse_run(arguments: tuple[str, ...]) -> ManagedRequest:
    operands = list(arguments[1:])
    normalized_globals: list[str] = []
    used_new_option = False
    while operands:
        if operands[0] in {"--cpus", "-m", "--memory"}:
            option = operands.pop(0)
            if not operands:
                raise CompatibilityError(f"run {option} requires a value")
            value = operands.pop(0)
            normalized_globals.extend(
                ("--memory" if option == "-m" else option, value)
            )
            used_new_option = True
            continue
        if operands[0].startswith(("--cpus=", "--memory=")):
            option, _separator, value = operands[0].partition("=")
            guidance = f"{option} {value or 'VALUE'}"
            raise CompatibilityError(
                f"Docker run option {operands[0]!r} is outside LibreSBX's "
                f"translation-only post-run grammar; use split form {guidance!r}"
            )
        break
    if not operands:
        if used_new_option:
            raise CompatibilityError("run requires claude, codex, or -- COMMAND")
        return ManagedRequest(arguments)
    if operands[0].startswith("-") and operands[0] != "--":
        raise _unsupported_option(
            "run",
            operands[0],
            "sbx run [--cpus N] [-m SIZE|--memory SIZE] claude|codex "
            "[WORKSPACE] [-- ARGS...] or sbx run [OPTIONS] -- COMMAND [ARG...]",
        )
    if operands[0] == "--":
        command = tuple(operands[1:])
        if not command:
            raise CompatibilityError("run -- requires a COMMAND")
        return ManagedRequest((*normalized_globals, *command))

    profile = operands[0]
    tail = operands[1:]
    if profile not in {"claude", "codex"}:
        if used_new_option:
            raise CompatibilityError("run CPU/memory aliases support only claude or codex")
        return ManagedRequest(arguments)

    separator = tail.index("--") if "--" in tail else None
    before = tail if separator is None else tail[:separator]
    after = [] if separator is None else tail[separator + 1 :]
    candidates = [token for token in before if _is_workspace_candidate(token)]
    if len(candidates) > 1:
        raise CompatibilityError("run accepts at most one workspace")
    workspace = candidates[0] if candidates else None
    if workspace is not None:
        position = before.index(workspace)
        if position != 0 or len(before) != 1:
            raise CompatibilityError("run workspace must immediately follow the agent and precede --")
        agent_args = after
    else:
        agent_args = before + after if separator is not None else before
    return ManagedRequest(
        (*normalized_globals, "run", profile, *agent_args), workspace=workspace
    )


def _is_workspace_candidate(token: str) -> bool:
    return token in {".", ".."} or os.path.isabs(token) or token.startswith(("./", "../"))


def _parse_ls(operands: tuple[str, ...]) -> ProviderRequest:
    translated: list[str] = ["list"]
    seen: set[str] = set()
    for token in operands:
        canonical = "quiet" if token in {"-q", "--quiet"} else token
        if canonical in seen:
            raise CompatibilityError(f"ls option specified more than once: {token}")
        seen.add(canonical)
        if token == "--json":
            translated.extend(("--format", "json"))
        elif token in {"-q", "--quiet"}:
            translated.append("--quiet")
        else:
            raise _unsupported_option("ls", token, "sbx ls [--json] [-q|--quiet]")
    return ProviderRequest(tuple(translated))


def _parse_exec(
    operands: tuple[str, ...], *, environment: Mapping[str, str] | None = None
) -> ProviderRequest:
    rest = list(operands)
    interactive = False
    tty = False
    translated: list[str] = []
    target: str | None = None
    while rest:
        token = rest.pop(0)
        if token == "--":
            raise CompatibilityError("exec requires a sandbox NAME before --")
        if not token.startswith("-") or token == "-":
            target = token
            break
        if token in {"-i", "--interactive"}:
            interactive = True
        elif token in {"-t", "--tty"}:
            tty = True
        elif token in {"-it", "-ti"}:
            interactive = True
            tty = True
        elif token in {"-e", "--env", "-w", "--workdir", "-u", "--user"}:
            if not rest:
                raise CompatibilityError(f"exec {token} requires a value")
            value = rest.pop(0)
            if token in {"-e", "--env"}:
                translated.extend(
                    ("--env", _resolve_exec_environment(value, environment))
                )
            elif token in {"-w", "--workdir"}:
                translated.extend(("--workdir", value))
            else:
                translated.extend(("--user", value))
        elif token.startswith("--env="):
            translated.extend(
                (
                    "--env",
                    _resolve_exec_environment(token.split("=", 1)[1], environment),
                )
            )
        elif token.startswith("--workdir="):
            translated.extend(("--workdir", token.split("=", 1)[1]))
        elif token.startswith("--user="):
            translated.extend(("--user", token.split("=", 1)[1]))
        else:
            raise _unsupported_option(
                "exec",
                token,
                "sbx exec [-i|--interactive] [-t|--tty] "
                "[-e ENV|--env ENV] [-w DIR|--workdir DIR] "
                "[-u USER|--user USER] NAME [--] COMMAND [ARG...]",
            )
    if target is None:
        raise CompatibilityError("exec requires a sandbox NAME")
    if not target:
        raise CompatibilityError("exec sandbox NAME must not be empty")
    if rest and rest[0] == "--":
        rest.pop(0)
    if not rest:
        raise CompatibilityError("exec requires a COMMAND")
    mode = "--tty" if tty else "--stream" if interactive else "--no-tty"
    return ProviderRequest(
        ("exec", mode, *translated, target, "--", *rest), inspect_target=target
    )


def _resolve_exec_environment(
    value: str, environment: Mapping[str, str] | None
) -> str:
    if "=" in value:
        name, _assignment = value.split("=", 1)
        if not _ENVIRONMENT_NAME.fullmatch(name):
            raise CompatibilityError(f"invalid exec environment name: {name!r}")
        return value
    if not _ENVIRONMENT_NAME.fullmatch(value):
        raise CompatibilityError(f"invalid exec environment name: {value!r}")
    host = os.environ if environment is None else environment
    if value not in host:
        raise CompatibilityError(f"host environment variable {value!r} is not set")
    return f"{value}={host[value]}"


def _parse_stop(operands: tuple[str, ...]) -> ProviderRequest:
    if not operands:
        raise CompatibilityError("stop requires at least one sandbox NAME")
    flag = next((token for token in operands if token.startswith("-")), None)
    if flag is not None:
        raise _unsupported_option("stop", flag, "sbx stop NAME [NAME...]")
    if any(not name for name in operands):
        raise CompatibilityError("stop sandbox NAME must not be empty")
    return ProviderRequest(("stop", *operands))


def _parse_rm(operands: tuple[str, ...]) -> ProviderRequest:
    force = False
    names: list[str] = []
    for token in operands:
        if token in {"-f", "--force"}:
            force = True
        elif token.startswith("-"):
            raise _unsupported_option(
                "rm", token, "sbx rm -f|--force NAME [NAME...]"
            )
        else:
            if not token:
                raise CompatibilityError("rm sandbox NAME must not be empty")
            names.append(token)
    if not force:
        raise CompatibilityError("rm requires -f or --force because only forced removal maps faithfully")
    if not names:
        raise CompatibilityError("rm requires at least one sandbox NAME")
    return ProviderRequest(("rm", "--force", *names))


def _parse_cp(operands: tuple[str, ...]) -> ProviderRequest:
    if any(token.startswith("-") for token in operands):
        flag = next(token for token in operands if token.startswith("-"))
        raise _unsupported_option("cp", flag, "sbx cp SRC DST")
    if len(operands) != 2:
        raise CompatibilityError("cp requires exactly SRC and DST")
    endpoints = [_sandbox_endpoint(token) for token in operands]
    if sum(endpoint is not None for endpoint in endpoints) != 1:
        raise CompatibilityError("cp requires exactly one sandbox endpoint")
    return ProviderRequest(("copy", *operands))


def _sandbox_endpoint(token: str) -> tuple[str, str] | None:
    if ":" not in token:
        return None
    name, path = token.split(":", 1)
    if not name:
        return None
    if not path.startswith("/"):
        raise CompatibilityError("sandbox cp paths must be absolute")
    return name, path


def _parse_version(operands: tuple[str, ...]) -> ProviderRequest:
    if operands:
        raise CompatibilityError("version accepts no options or operands")
    return ProviderRequest(("--version",))


def _parse_diagnose(operands: tuple[str, ...]) -> ProviderRequest:
    if operands:
        raise CompatibilityError(
            "diagnose accepts no options or operands; use plain 'sbx diagnose' "
            "for read-only LibreSBX/Microsandbox provider health; repair, output, "
            "and upload are deferred"
        )
    return ProviderRequest(("doctor",))


def _unsupported_option(command: str, option: str, syntax: str) -> CompatibilityError:
    return CompatibilityError(
        f"Docker {command} option or operand {option!r} is outside LibreSBX's "
        f"translation-only boundary; supported syntax: {syntax}. This form is "
        "deferred; use the Microsandbox CLI directly if it provides the needed primitive."
    )


def _unsupported_command_message(command: str) -> str:
    alternatives = {
        "create": "use 'sbx run ...' to acquire and execute a managed sandbox",
        "clone": "use 'sbx run ...'; clone identity/state is deferred",
        "templates": "use LibreSBX environment template files with 'sbx --template SELECTOR ...'",
        "template": "use LibreSBX environment template files with 'sbx --template SELECTOR ...'",
        "kits": "kit management is deferred",
        "kit": "kit management is deferred",
        "policy": "policy management is deferred",
        "policies": "policy management is deferred",
        "secrets": "stored-secret management is deferred",
        "secret": "stored-secret management is deferred",
        "ports": "port publishing is deferred",
        "reset": "reset semantics are deferred",
        "tui": "the Docker Sandbox TUI is deferred",
        "completion": "Docker Sandbox completion is deferred",
        "setup": "install/configure Microsandbox directly; Docker setup is deferred",
        "login": "authenticate the selected agent through the existing managed run path",
        "logout": "manage agent credentials directly; Docker account state is not emulated",
        "daemon": "use the Microsandbox CLI directly for provider administration",
    }
    return (
        f"Docker Sandbox command {command!r} is outside LibreSBX's translation-only "
        f"boundary; {alternatives[command]}."
    )
