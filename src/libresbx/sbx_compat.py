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
from enum import Enum


_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_INTERACTIVE_AGENT_NAMES = frozenset({"claude", "codex", "opencode"})
_INTERACTIVE_SHELL_NAMES = frozenset({"bash", "fish", "sh", "zsh"})
_MANAGED_GLOBALS = {
    "--nested",
    "--no-net",
    "--save",
    "--dry-run",
    "--detachable",
    "--disable-git-isolation",
    "--disable-credential-isolation",
    "--docker",
    "--no-docker",
    "--vnc",
    "--no-vnc",
    "--force",
    "--new",
    "--refresh",
    "--no-refresh",
    "--help",
    "-h",
    "-a",
    "-d",
    "-k",
    "-s",
    "-v",
}
_MANAGED_VALUE_GLOBALS = {
    "--bind",
    "--ro-bind",
    "--cpus",
    "--memory",
    "--name",
    "--env",
    "--template",
    "--git-seed-mode",
    "--root-size",
    "--docker",
    "--docker-size",
    "-b",
    "-c",
    "-e",
    "-g",
    "-m",
    "-r",
    "-t",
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
    "reset",
    "tui",
    "completion",
    "setup",
    "login",
    "logout",
    "daemon",
}
_LIFECYCLE_COMMANDS = {
    "ls",
    "sessions",
    "ports",
    "attach",
    "exec",
    "sync",
    "stop",
    "rm",
    "cp",
    "version",
    "diagnose",
}
_COMMAND_ALIASES = {"doctor": "diagnose"}


class CompatibilityError(ValueError):
    """An argv shape rejected locally before provider activity."""


class ListOutput(str, Enum):
    """LibreSBX-owned list presentation modes."""

    TABLE = "table"
    JSON = "json"
    QUIET = "quiet"


@dataclass(frozen=True)
class ManagedRequest:
    argv: tuple[str, ...]
    workspace: str | None = None


@dataclass(frozen=True)
class ProviderRequest:
    argv: tuple[str, ...]
    inspect_target: str | None = None
    selector: str | None = None
    selector_all: bool = False
    selector_force: bool = False
    selector_optional: bool = False
    sync_fetch: bool = True
    sync_push: bool = True
    list_output: ListOutput | None = None
    detachable: bool = False
    autostop: bool | None = None
    session_selector: str | None = None
    sandbox_endpoint_index: int | None = None
    port_publish: tuple[str, ...] = ()
    port_unpublish: tuple[str, ...] = ()
    port_json: bool = False


@dataclass(frozen=True)
class HelpRequest:
    command: str | None = None


@dataclass(frozen=True)
class UpdateRequest:
    pass


@dataclass(frozen=True)
class VersionRequest:
    pass


CompatibilityRequest = (
    ManagedRequest | ProviderRequest | HelpRequest | UpdateRequest | VersionRequest
)


TOP_LEVEL_HELP = """\
Commands:
  run       Run a template or command
  ls        List sandboxes
  sessions  List detachable terminal sessions
  ports     Manage sticky sandbox port publishing
  attach    Attach to a detachable terminal session
  exec      Run a command in a sandbox
  sync      Synchronize managed isolated workspaces
  stop      Stop one or more sandboxes
  rm        Remove selected sandboxes
  cp        Copy between the host and a sandbox
  version   Show the Microsandbox version (use --version for LibreSBX)
  diagnose  Check sandbox prerequisites (alias: doctor)
  update    Install the latest published stable LibreSBX release
  help      Show help for a command

If COMMAND is not recognized, the run command is implicit. See 'man sbx' for command details.
"""

_COMMAND_HELP = {
    "update": """Usage: sbx update

Check GitHub now and install a newer published stable release of LibreSBX.
Uses the standalone installer's existing uv installation. Drafts, prereleases,
and ordinary pushes are ignored. Compatible Microsandbox is reused.
Interactive commands check daily and ask before updating; declining defers
the next prompt for 24 hours. Set LIBRESBX_NO_UPDATE_CHECK=1 to disable prompts.
""",
    "run": """Usage: sbx [OPTIONS] run AGENT [ARG...]
       sbx [OPTIONS] run -- COMMAND [ARG...]

Run an agent or command in a sandbox.
AGENT is claude, codex, or opencode.
To run any command in another directory, omit explicit run:
sbx [OPTIONS] DIRECTORY COMMAND [ARG...].
An optional -- after AGENT is accepted and removed before the remaining
arguments are forwarded unchanged.

Codex credentials:
  For OAuth-backed Codex, sign in on the host with 'codex login'. Before each
  OAuth-backed Codex invocation, LibreSBX asks host codex app-server to refresh
  when needed. New OAuth sandboxes use 'msb create --secret-exact-header'
  on msb 0.6, or 'msb create --secret' limited to the Authorization
  header on 0.7 and newer; API-key sandboxes use 'msb create --secret'.
  Reused sandboxes in both modes use 'msb modify --secret'. Updates apply to
  future connections; an existing connection keeps its prior snapshot.
  After an expired-snapshot failure, start a new LibreSBX Codex invocation and retry.

Claude credentials:
  Built-in Claude subscription OAuth normally keeps the host credentials file
  isolated and passes only the current access token through destination-bound
  secret mapping. API-key mode uses ANTHROPIC_API_KEY instead.

OpenCode credentials and models:
  Uses your configured model or discovers installed host Ollama models.
  Otherwise OpenCode picks a free model without an API key.
  Override for a prompt with sbx opencode run -m MODEL "prompt".
  OpenRouter uses your host OpenCode 2 login or OPENROUTER_API_KEY.
  The guest receives a placeholder; the real key is substituted only in
  the Authorization header of HTTPS requests to openrouter.ai.

Explicit unsafe fallback:
  --disable-credential-isolation live-mounts the host credential file
  read-write for Codex or Claude agent invocations, including standalone custom
  FROM templates.
  The untrusted guest can modify and refresh the host credential.

Options that can be saved (put these before 'run'):
  --nested                   Allow this VM to host another VM (invocation-only)
  --no-net                   Block network access
  -b, --bind PATH            Bind PATH read-write
  -r, --ro-bind PATH         Bind or copy PATH read-only
  -c, --cpus COUNT           Set virtual CPUs
  -m, --memory SIZE          Set memory
  --root-size SIZE           Set logical root capacity (default 20G)
  --docker                   Set Docker mode to on
  --docker=auto|on|off       Select the Docker mode
  --no-docker                Set Docker mode to off
  --docker-size SIZE         Set logical Docker capacity (default 50G)
  --vnc                      Use the browser takeover environment
  --no-vnc                   Suppress a configured browser takeover environment
  -a, --autostop             Stop after each session
  -k, --keepalive            Keep the sandbox after each session
  --refresh                  Replace stale preparation after safe synchronization
  --no-refresh               Preserve the sandbox despite configured refresh
  -g, --git-seed-mode MODE   Use fast or hardened Git seed creation
  -e, --env NAME=VALUE       Forward an environment variable
  -t, --template SELECTOR    Apply an environment template

Options for one run (put these before 'run'):
  --name SELECTOR            Select a sandbox for this managed run
  -d, --detachable           Keep a terminal alive; detach with Ctrl-P Ctrl-Q
  --force                    Use the named sandbox's stored workspace mode
  --new                      Create fresh; explicit --refresh is rejected
  --disable-git-isolation    Live-mount the host Git worktree
  --disable-credential-isolation
                             Live-mount Codex/Claude credentials
  -v, --verbose              Show template preparation progress
  --dry-run                  Preview reuse, refresh, or create without writes

Docker-style position exception: --name, --force, --new, --cpus, --memory, and
-d/--detachable may also appear immediately after 'run'.

Add --save to save explicitly supplied options for the current project and
exit without starting a sandbox. Refresh precedence is command line, project,
global, then the no-refresh default. Saving refresh or no-refresh replaces its
opposite in the project file.

Docker defaults to auto. Built-in Codex and Claude images carry the exact
Docker capability label; off selects their non-Docker variants. Capacities are
logical sparse sizes, not current physical allocation.
""",
    "ls": """Usage: sbx ls [OPTIONS] [SELECTOR]

List sandboxes launched from the current directory by default. SELECTOR may be
an existing directory or a sandbox name fragment; use / to list all sandboxes.
Enriched JSON also reports resolved image, logical capacities, Docker mount,
init source, and unobserved physical allocation without probing the guest
Docker daemon.

Options:
  --json          Print enriched JSON
  -q, --quiet     Print sanitized names only

--json and --quiet are mutually exclusive.
""",
    "sessions": """Usage: sbx sessions [OPTIONS] [SELECTOR]

List detachable terminal sessions. Sandboxes launched from the current
directory are selected by default. SELECTOR may be an existing directory or a
sandbox name fragment; use / to list sessions from all sandboxes.
Several independent sessions may be live in one sandbox.

Options:
  --json          Print JSON
  -q, --quiet     Print SANDBOX:SESSION identifiers only

--json and --quiet are mutually exclusive.
""",
    "ports": """Usage: sbx ports [SANDBOX] [OPTIONS]

List or change sticky TCP port mappings for one managed sandbox. SANDBOX may
be an exact name, a unique name fragment, or an existing launch directory.
It may be omitted only when the current directory has exactly one sandbox.

Port spec: [[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]

Options:
  --json                    Print JSON when listing
  --publish SPEC, +SPEC     Publish a mapping; may be repeated
  --unpublish SPEC, -SPEC   Remove a mapping; may be repeated

PROTOCOL is tcp, tcp4, or tcp6. Publish and host-qualified unpublish specs
default to tcp. Omitting HOST_PORT allocates an ephemeral port once when
publishing. A guest-only unpublish spec searches every protocol unless one is
specified, then removes its unique match. Use a listed host port to
disambiguate. IPv6 addresses must be bracketed.
""",
    "attach": """Usage: sbx attach [SELECTOR[:SESSION]]

Attach to one live detachable terminal session. With no SELECTOR, prefer the
only sandbox launched from the current directory, then the only global
sandbox. With SELECTOR but no SESSION, exactly one live detachable session
must exist. Use SELECTOR:SESSION for a specific session, or :SESSION for the
current sandbox. Session numbers are shown by `sbx sessions`.

Use Ctrl-P Ctrl-Q to detach without terminating the workload.
Attachments relay the live PTY and resize/redraw events, but do not provide
historical scrollback. Multiple terminals may attach to the same session and
share its input, output, and terminal size. LibreSBX uses guest dtach directly,
not tmux or screen.
""",
    "exec": """Usage: sbx exec [OPTIONS] [SELECTOR] [--] COMMAND [ARG...]

Execute a command in a sandbox. Managed isolated Git branches are synchronized
to host remote-tracking refs after the command. When SELECTOR is omitted, the
current directory must match exactly one sandbox. Without --, the first operand
is tried as a selector and becomes part of COMMAND when it matches no sandbox.
SELECTOR is a sandbox name, unique name fragment, or existing launch directory
matching one sandbox.

Options:
  -f, --force             Allow an incompatible legacy OAuth boundary
  -a, --autostop          Stop after the command
  -k, --keepalive         Leave the sandbox running after the command
  -i, --interactive       Keep input open
  -t, --tty               Allocate a terminal
  --no-tty                Disable automatic terminal allocation
  -e, --env ENV           Set NAME=VALUE or copy NAME from the host
  -w, --workdir DIR       Set the working directory
  -u, --user USER         Run as a user
  -d, --detachable        Keep a terminal alive; detach with Ctrl-P Ctrl-Q

Short flags -it and -ti may be combined.
When stdin and stdout are terminals, claude, codex, and opencode plus bare bash,
fish, sh, and zsh commands automatically receive a terminal. Explicit -i, -t,
or --no-tty options take precedence.
""",
    "sync": """Usage: sbx sync [SELECTOR] [--all] [--fetch] [--push]

Synchronize managed isolated workspaces selected by exact name, name fragment,
or existing launch directory. Built-in Git synchronization exchanges
committed branches: guest branches publish first to the sandbox-owned host
remote-tracking namespace, then host branches replace guest host/*. Neither
phase checks out or merges branches. Run git branch -r and use the exact
concrete prefix printed by synchronization; for example, use git log sbx/main
or git merge sbx/main. Substitute a printed collision-free prefix such as
sbx-<hex> when allocated. Merge host/<branch> in the guest when wanted.

By default, sync performs both directions. Use --fetch to return guest branches
to the host only, or --push to send host branches into the guest only. When both
flags are specified, sync performs both directions in fetch-then-push order.
Configured synchronization hooks run after the selected direction or directions
succeed.

When SELECTOR is omitted, select the current launch directory. Without --all,
exactly one sandbox must match. With --all, synchronize every sandbox matched
by SELECTOR; use / as SELECTOR to synchronize every discovered sandbox. Each
sandbox is synchronized and reported independently.

The phases are not atomic. A partial result is retained, and retrying is safe
and converges both owned namespaces. A stopped sandbox is temporarily started;
if restoration cannot be confirmed, it may remain running.
An explicit sync can run beside ordinary and detachable workloads. It captures
only the commits present when it runs and does not end those workloads. Later
commits are transferred by the next sync.

Synchronization hooks are host-side scripts. Each is invoked as EXECUTABLE
REASON from the host launch directory and can use LIBRESBX_GUEST_EXEC to run
commands in the existing guest. REASON identifies the trigger: sync for sbx
sync, post-run after an attached sbx run, post-exec after an attached sbx exec,
pre-stop before sbx stop, or pre-remove before sbx rm. Hooks run in configuration
order; if one fails, later hooks do not run and completed work is not rolled back.

If sandbox discovery fails, run `sbx ls /`, then retry with an exact name.
""",
    "stop": """Usage: sbx stop [SELECTOR]

Synchronize managed isolated Git branches, then stop sandboxes launched from
the current directory by default. SELECTOR may be an existing directory or a
sandbox name fragment; use / to select all sandboxes. Stop refuses a sandbox
with a live detachable session.
""",
    "rm": """Usage: sbx rm [OPTIONS] SELECTOR

Synchronize managed isolated Git branches, then remove sandboxes selected by
name or existing launch directory. Returned host remote-tracking refs remain
available.
Removal refuses isolated workspaces with uncommitted Git changes and sandboxes
with active LibreSBX workloads, including live detachable sessions. Use --all
to remove every sandbox matched by SELECTOR. Use --force to discard uncommitted
Git changes, stop and wait for active workloads, and explicitly terminate live
detachable sessions. Forced removal still attempts final Git synchronization.
If synchronization fails but the sandbox is safely ready for removal, removal
continues; unsynchronized committed and uncommitted guest work may be lost.

Options:
      --all       Remove every sandbox matched by SELECTOR
  -f, --force     Best-effort final sync; discard guest changes, stop and wait
                  for workloads, and terminate live detachable sessions
""",
    "cp": """Usage: sbx cp SOURCE DESTINATION

Copy files or directories between the host and a sandbox. Exactly one endpoint
must be inside a sandbox, and its path must be absolute.
""",
    "version": """Usage: sbx version

Show the sandbox runtime version. Use sbx --version for the LibreSBX version.
""",
    "diagnose": """Usage: sbx diagnose

Check local sandbox prerequisites, including KVM, firmware, and host storage.
This command is read-only. 'doctor' is an alias for 'diagnose'.

Global options:
  -D, --debug     Enable debug logging
""",
}


def help_text(command: str | None) -> str:
    if command is None:
        return TOP_LEVEL_HELP
    return _COMMAND_HELP[command]


def classify(
    argv: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    interactive_terminal: bool = False,
) -> CompatibilityRequest:
    """Classify argv without filesystem access or subprocess activity."""

    arguments = tuple(argv)
    if arguments[:1] == ("--version",):
        if len(arguments) != 1:
            raise CompatibilityError("--version accepts no options or operands")
        return VersionRequest()
    if (
        arguments[:1] == ("--docker",)
        and len(arguments) > 1
        and arguments[1] in {"auto", "on", "off"}
    ):
        raise CompatibilityError(
            "--docker does not accept a split mode; "
            f"use --docker={arguments[1]}"
        )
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

    command = _COMMAND_ALIASES.get(arguments[0], arguments[0])
    operands = arguments[1:]
    if command == "git-sync":
        raise CompatibilityError(
            "'git-sync' was renamed to 'sync'; use "
            "'sbx sync [SELECTOR] [--all] [--fetch] [--push]'"
        )

    if command == "help":
        help_target = (
            _COMMAND_ALIASES.get(operands[0], operands[0]) if operands else None
        )
        if help_target == "git-sync":
            raise CompatibilityError(
                "'git-sync' was renamed to 'sync'; use 'sbx help sync'"
            )
        if debug and help_target == "diagnose":
            raise CompatibilityError(
                "diagnose help is local-only; use 'sbx diagnose --help' without --debug"
            )
        if not operands:
            return HelpRequest()
        if len(operands) == 1 and help_target in (*_LIFECYCLE_COMMANDS, "run", "update"):
            return HelpRequest(help_target)
        raise CompatibilityError("help requires one supported command name")

    if command in (*_LIFECYCLE_COMMANDS, "run", "update") and operands in {("--help",), ("-h",)}:
        if command == "diagnose" and debug:
            raise CompatibilityError(
                "diagnose help is local-only; use 'sbx diagnose --help' without --debug"
            )
        return HelpRequest(command)

    if command == "update":
        if operands or debug:
            raise CompatibilityError("update accepts no options or operands; use 'sbx update'")
        return UpdateRequest()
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
        "sessions": _parse_sessions,
        "ports": _parse_ports,
        "attach": _parse_attach,
        "exec": _parse_exec,
        "sync": _parse_sync,
        "stop": _parse_stop,
        "rm": _parse_rm,
        "cp": _parse_cp,
        "version": _parse_version,
        "diagnose": _parse_diagnose,
    }[command]
    request = (
        _parse_exec(
            operands,
            environment=environment,
            interactive_terminal=interactive_terminal,
        )
        if command == "exec"
        else parser(operands)
    )
    prefix = ("--debug",) if debug else ()
    return ProviderRequest(
        (*prefix, *request.argv),
        inspect_target=request.inspect_target,
        selector=request.selector,
        selector_all=request.selector_all,
        selector_force=request.selector_force,
        selector_optional=request.selector_optional,
        sync_fetch=request.sync_fetch,
        sync_push=request.sync_push,
        list_output=request.list_output,
        detachable=request.detachable,
        autostop=request.autostop,
        session_selector=request.session_selector,
        sandbox_endpoint_index=request.sandbox_endpoint_index,
        port_publish=request.port_publish,
        port_unpublish=request.port_unpublish,
        port_json=request.port_json,
    )


def resolve_workspace(
    request: ManagedRequest, *, outer_cwd: str, optional: bool = False
) -> ManagedRequest:
    """Validate and resolve the classifier's host-directory candidate."""

    if request.workspace is None:
        return request
    resolved = os.path.realpath(os.path.join(outer_cwd, request.workspace))
    if not os.path.isdir(resolved):
        if optional:
            return ManagedRequest(request.argv)
        raise CompatibilityError(
            f"directory must resolve to an existing directory: {request.workspace}"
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
        if operands[0] in {"--force", "--new", "--detachable", "-d"}:
            option = operands.pop(0)
            normalized_globals.append(
                "--detachable" if option == "-d" else option
            )
            used_new_option = True
            continue
        if operands[0] in {"-c", "--cpus", "-m", "--memory", "--name"}:
            option = operands.pop(0)
            if not operands:
                raise CompatibilityError(f"run {option} requires a value")
            value = operands.pop(0)
            normalized_globals.extend(
                (
                    "--memory"
                    if option == "-m"
                    else "--cpus"
                    if option == "-c"
                    else option,
                    value,
                )
            )
            used_new_option = True
            continue
        if operands[0].startswith(("--cpus=", "--memory=", "--name=")):
            option, _separator, value = operands[0].partition("=")
            guidance = f"{option} {value or 'VALUE'}"
            raise CompatibilityError(
                f"Docker run option {operands[0]!r} is outside LibreSBX's "
                f"translation-only post-run grammar; use split form {guidance!r}"
            )
        break
    if not operands:
        if used_new_option:
            raise CompatibilityError("run requires claude, codex, opencode, or -- COMMAND")
        return ManagedRequest(arguments)
    if operands[0].startswith("-") and operands[0] != "--":
        raise _unsupported_option(
            "run",
            operands[0],
            "sbx [OPTIONS] run AGENT [ARG...] or "
            "sbx [OPTIONS] run -- COMMAND [ARG...]",
        )
    if operands[0] == "--":
        command = tuple(operands[1:])
        if not command:
            raise CompatibilityError("run -- requires a COMMAND")
        return ManagedRequest((*normalized_globals, *command))

    profile = operands[0]
    tail = operands[1:]
    if profile not in {"claude", "codex", "opencode"}:
        if used_new_option:
            raise CompatibilityError("run CPU/memory aliases support claude, codex, or opencode")
        return ManagedRequest(arguments)

    separator = tail.index("--") if "--" in tail else None
    before = tail if separator is None else tail[:separator]
    after = [] if separator is None else tail[separator + 1 :]
    agent_args = before + after if separator is not None else before
    return ManagedRequest(
        (*normalized_globals, "run", profile, *agent_args)
    )


def _parse_ls(operands: tuple[str, ...]) -> ProviderRequest:
    selector, output = _parse_inventory_arguments(
        "ls", operands, default_selector="."
    )
    return ProviderRequest(
        ("list",),
        selector=selector,
        list_output=output,
    )


def _parse_sessions(operands: tuple[str, ...]) -> ProviderRequest:
    selector, output = _parse_inventory_arguments(
        "sessions", operands, default_selector="."
    )
    return ProviderRequest(
        ("sessions",),
        selector=selector,
        list_output=output,
    )


def _parse_ports(operands: tuple[str, ...]) -> ProviderRequest:
    selector: str | None = None
    publish: list[str] = []
    unpublish: list[str] = []
    json_output = False
    rest = list(operands)
    while rest:
        token = rest.pop(0)
        if token == "--json":
            if json_output:
                raise CompatibilityError("ports --json may be specified only once")
            json_output = True
        elif token in {"--publish", "--unpublish"}:
            if not rest:
                raise CompatibilityError(f"ports {token} requires a SPEC")
            value = rest.pop(0)
            if not value:
                raise CompatibilityError(f"ports {token} SPEC must not be empty")
            (publish if token == "--publish" else unpublish).append(value)
        elif token.startswith("--publish=") or token.startswith("--unpublish="):
            option, _separator, value = token.partition("=")
            if not value:
                raise CompatibilityError(f"ports {option} SPEC must not be empty")
            (publish if option == "--publish" else unpublish).append(value)
        elif token.startswith("+"):
            value = token[1:]
            if not value:
                raise CompatibilityError("ports +SPEC must not be empty")
            publish.append(value)
        elif token.startswith("-") and not token.startswith("--"):
            value = token[1:]
            if not value:
                raise CompatibilityError("ports -SPEC must not be empty")
            unpublish.append(value)
        elif token.startswith("-"):
            raise _unsupported_option(
                "ports",
                token,
                "sbx ports [SANDBOX] [--json] [--publish SPEC|+SPEC]... "
                "[--unpublish SPEC|-SPEC]...",
            )
        elif selector is None:
            if not token:
                raise CompatibilityError("ports SANDBOX must not be empty")
            selector = token
        else:
            raise CompatibilityError("ports accepts at most one SANDBOX selector")
    if publish and unpublish:
        raise CompatibilityError(
            "ports --publish and --unpublish cannot be used together"
        )
    if json_output and (publish or unpublish):
        raise CompatibilityError("ports --json is supported only for listing")
    return ProviderRequest(
        ("ports",),
        selector=selector,
        port_publish=tuple(publish),
        port_unpublish=tuple(unpublish),
        port_json=json_output,
    )


def _parse_inventory_arguments(
    command: str,
    operands: tuple[str, ...],
    *,
    default_selector: str,
) -> tuple[str, ListOutput]:
    output = ListOutput.TABLE
    seen: set[str] = set()
    selector: str | None = None
    for token in operands:
        if token == "--json":
            canonical = "json"
            selected = ListOutput.JSON
        elif token in {"-q", "--quiet"}:
            canonical = "quiet"
            selected = ListOutput.QUIET
        elif not token.startswith("-") and selector is None:
            if not token:
                raise CompatibilityError(f"{command} SELECTOR must not be empty")
            selector = token
            continue
        else:
            raise _unsupported_option(
                command,
                token,
                f"sbx {command} [--json|-q|--quiet] [SELECTOR]",
            )
        if canonical in seen:
            raise CompatibilityError(
                f"{command} option specified more than once: {token}"
            )
        seen.add(canonical)
        if output is not ListOutput.TABLE:
            raise CompatibilityError(
                f"{command} --json and --quiet are mutually exclusive"
            )
        output = selected
    return (
        selector if selector is not None else default_selector,
        output,
    )


def _parse_attach(operands: tuple[str, ...]) -> ProviderRequest:
    flag = next((token for token in operands if token.startswith("-")), None)
    if flag is not None:
        raise _unsupported_option(
            "attach", flag, "sbx attach [SELECTOR[:SESSION]]"
        )
    if len(operands) > 1:
        raise CompatibilityError(
            "attach accepts one target; use 'sbx attach SANDBOX:SESSION'"
        )
    if any(not token for token in operands):
        raise CompatibilityError("attach selectors must not be empty")
    selector = operands[0] if operands else ""
    session_selector = None
    if operands and ":" in selector:
        selector, separator, session_selector = selector.rpartition(":")
        if not separator or not session_selector:
            raise CompatibilityError(
                "attach endpoint must be SANDBOX:SESSION or :SESSION"
            )
        if (
            not session_selector.isascii()
            or not session_selector.isdecimal()
            or session_selector.startswith("0")
            or int(session_selector) > 256
        ):
            raise CompatibilityError(
                "attach SESSION must be a number from 1 through 256"
            )
    return ProviderRequest(
        ("attach",),
        selector=selector,
        session_selector=session_selector,
    )


def _parse_exec(
    operands: tuple[str, ...],
    *,
    environment: Mapping[str, str] | None = None,
    interactive_terminal: bool = False,
) -> ProviderRequest:
    rest = list(operands)
    force = False
    interactive = False
    tty = False
    transport_explicit = False
    translated: list[str] = []
    target: str | None = None
    command: tuple[str, ...] | None = None
    selector_optional = False
    detachable = False
    autostop = None
    while rest:
        token = rest.pop(0)
        if token == "--":
            if not rest:
                raise CompatibilityError("exec requires a COMMAND")
            target = "."
            command = tuple(rest)
            selector_optional = True
            rest.clear()
            break
        if not token.startswith("-") or token == "-":
            target = token
            break
        if token in {"-f", "--force"}:
            force = True
        elif token in {"-a", "--autostop"}:
            autostop = True
        elif token in {"-k", "--keepalive"}:
            autostop = False
        elif token in {"-i", "--interactive"}:
            interactive = True
            transport_explicit = True
        elif token in {"-t", "--tty"}:
            tty = True
            transport_explicit = True
        elif token in {"-it", "-ti"}:
            interactive = True
            tty = True
            transport_explicit = True
        elif token == "--no-tty":
            interactive = False
            tty = False
            transport_explicit = True
        elif token in {"--detachable", "-d"}:
            if detachable:
                raise CompatibilityError(
                    "exec --detachable may be specified only once"
                )
            detachable = True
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
                "sbx exec [-f|--force] [-a|--autostop|-k|--keepalive] "
                "[-d|--detachable] [-i|--interactive] "
                "[-t|--tty|--no-tty] "
                "[-e ENV|--env ENV] [-w DIR|--workdir DIR] "
                "[-u USER|--user USER] [SELECTOR] [--] COMMAND [ARG...]",
            )
    if target is None:
        raise CompatibilityError("exec requires a COMMAND")
    if not target:
        raise CompatibilityError("exec sandbox SELECTOR must not be empty")
    if command is None:
        separator = bool(rest and rest[0] == "--")
        if separator:
            rest.pop(0)
        if not rest:
            if separator:
                raise CompatibilityError("exec requires a COMMAND")
            command = (target,)
            target = "."
            selector_optional = True
        else:
            command = tuple(rest)
            selector_optional = not separator
    if (
        not transport_explicit
        and interactive_terminal
        and (
            _uses_implicit_tty(command)
            or (
                selector_optional
                and target != "."
                and _uses_implicit_tty((target, *command))
            )
        )
    ):
        tty = True
    if detachable and not tty:
        raise CompatibilityError("exec --detachable requires a terminal")
    mode = "--tty" if tty else "--stream" if interactive else "--no-tty"
    return ProviderRequest(
        ("exec", mode, *translated, target, "--", *command),
        inspect_target=target,
        selector=target,
        selector_force=force,
        selector_optional=selector_optional,
        detachable=detachable,
        autostop=autostop,
    )


def _uses_implicit_tty(command: Sequence[str]) -> bool:
    name = command[0].rsplit("/", 1)[-1]
    return name in _INTERACTIVE_AGENT_NAMES or (
        len(command) == 1 and name in _INTERACTIVE_SHELL_NAMES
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
    flag = next((token for token in operands if token.startswith("-")), None)
    if flag is not None:
        raise _unsupported_option("stop", flag, "sbx stop [SELECTOR]")
    if len(operands) > 1:
        raise CompatibilityError("stop accepts at most one SELECTOR")
    selector = operands[0] if operands else "."
    if not selector:
        raise CompatibilityError("stop SELECTOR must not be empty")
    return ProviderRequest(("stop",), selector=selector)


def _parse_sync(operands: tuple[str, ...]) -> ProviderRequest:
    all_matches = False
    fetch = False
    push = False
    selectors: list[str] = []
    for token in operands:
        if token == "--all":
            if all_matches:
                raise CompatibilityError("sync --all may be specified only once")
            all_matches = True
        elif token == "--fetch":
            if fetch:
                raise CompatibilityError("sync --fetch may be specified only once")
            fetch = True
        elif token == "--push":
            if push:
                raise CompatibilityError("sync --push may be specified only once")
            push = True
        elif token.startswith("-"):
            raise CompatibilityError(
                f"sync does not support option {token!r}; use 'sbx help sync'"
            )
        else:
            selectors.append(token)
    if len(selectors) > 1:
        raise CompatibilityError("sync accepts at most one SELECTOR")
    selector = selectors[0] if selectors else "."
    if not selector:
        raise CompatibilityError("sync SELECTOR must not be empty")
    if selector == "/" and not all_matches:
        raise CompatibilityError(
            "sync does not accept '/' because it requires exactly one sandbox; "
            "run 'sbx ls /', then retry with an exact name"
        )
    direction_selected = fetch or push
    return ProviderRequest(
        ("sync",),
        selector=selector,
        selector_all=all_matches,
        sync_fetch=fetch or not direction_selected,
        sync_push=push or not direction_selected,
    )


def _parse_rm(operands: tuple[str, ...]) -> ProviderRequest:
    all_matches = False
    force = False
    selectors: list[str] = []
    for token in operands:
        if token == "--all":
            all_matches = True
        elif token in {"-f", "--force"}:
            force = True
        elif token.startswith("-"):
            raise _unsupported_option(
                "rm", token, "sbx rm [--all] [-f|--force] SELECTOR"
            )
        else:
            if not token:
                raise CompatibilityError("rm sandbox NAME must not be empty")
            selectors.append(token)
    if not selectors:
        raise CompatibilityError("rm requires a SELECTOR")
    if len(selectors) != 1:
        raise CompatibilityError("rm accepts exactly one SELECTOR")
    argv = ("rm", "--force") if force else ("rm",)
    return ProviderRequest(
        argv,
        selector=selectors[0],
        selector_all=all_matches,
        selector_force=force,
    )


def _parse_cp(operands: tuple[str, ...]) -> ProviderRequest:
    if any(token.startswith("-") for token in operands):
        flag = next(token for token in operands if token.startswith("-"))
        raise _unsupported_option("cp", flag, "sbx cp SRC DST")
    if len(operands) != 2:
        raise CompatibilityError("cp requires exactly SRC and DST")
    endpoints = [_sandbox_endpoint(token) for token in operands]
    if sum(endpoint is not None for endpoint in endpoints) != 1:
        raise CompatibilityError("cp requires exactly one sandbox endpoint")
    endpoint_index = 0 if endpoints[0] is not None else 1
    endpoint = endpoints[endpoint_index]
    assert endpoint is not None
    return ProviderRequest(
        ("copy", *operands),
        selector=endpoint[0],
        sandbox_endpoint_index=endpoint_index + 1,
    )


def _sandbox_endpoint(token: str) -> tuple[str, str] | None:
    if os.name == "nt" and re.match(r"^[a-zA-Z]:[\\/]", token):
        return None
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
