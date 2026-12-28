#!/usr/bin/env python3
"""LibreSBX command-line composition."""

from __future__ import annotations

import os
import secrets
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version

from .config import (
    ConfigAmendment,
    ConfigDocument,
    ConfigStore,
    encode_project_path,
    normalize_docker_mode,
    normalize_storage_size,
    validate_template_selector_text,
)
from .errors import InfrastructureFailure, OutputStream
from .agent_cache import resolve_cached_agent
from .environment_templates import (
    BUILTIN_TEMPLATE_ENTRYPOINTS,
    ResolvedTemplate,
    builtin_template,
    overlay_builtin_template,
    resolve_template,
    template_exists,
)
from .git_return import (
    HOST_CWD_LABEL,
    DirectSyncRef,
    DirectSyncResult,
    GenerationState,
    GuestSyncOperations,
    GuestGitTransport,
    GitWorkspaceError,
    GitSyncFailure,
    InboundSyncRef,
    MissingGenerationState,
    SyncLimits,
    InboundSyncResult,
    SessionHostContext,
    StateLayout,
    WorkspaceMode,
    WorkspacePolicy,
    acquire_removal_admission,
    acquire_workload_exclusive,
    acquire_workload_lease,
    count_active_workloads,
    create_generation,
    discard_session_start_intent,
    discard_session_host_context,
    discard_session_host_contexts,
    discard_generation,
    discover_repository,
    encode_direct_sync_ref,
    guest_worktree_is_clean,
    initialize_state_layout,
    load_generation,
    load_runtime_generation,
    load_session_host_context,
    list_session_host_contexts,
    plan_workspace,
    probe_sandbox_dirty,
    recover_stale_generation,
    generation_sync_lock,
    removal_is_pending,
    session_context_catalog_is_nonempty,
    synchronize_generation_locked,
    synchronize_host_heads_locked,
    store_session_host_context,
    store_session_start_intent,
    try_acquire_workload_exclusive,
    update_session_host_context,
    validate_guest_repository_copy,
)
from .host_agents import HostAgentPayload, resolve_host_agent
from .local_sessions import (
    LocalDtachSessionProvider,
    MicrosandboxSessionTransport,
)
from .models import CommandOutcome, SyncHooksOutcome
from .port_forwards import (
    PortCommand,
    PortRuntimeDependencies,
    cleanup_removed_sandbox,
    cleanup_stopped_sandbox,
    execute_ports_command,
    has_desired_mappings,
    owner_from_plan,
    reconcile_owned_ports,
)
from .microsandbox_backend import (
    MicrosandboxDependencies,
    MicrosandboxInventoryHooks,
    MicrosandboxInvocationFacts,
    MicrosandboxLifecycleHooks,
    MicrosandboxLifecycleSyncFailure,
    MicrosandboxPlan,
    ResolvedMicrosandboxImage,
    MicrosandboxSession,
    MicrosandboxSyncOutcome,
    MicrosandboxWorkspaceHooks,
    _CoordinatedEffect,
    _SessionRecoveryState,
    _sync_hook_failure_diagnostic,
    SyncBlockedReason,
    SyncDirectionState,
    SyncRuntimeState,
    admit_microsandbox_sync_hook_driver,
    coordinate_managed_workload,
    discover_microsandbox,
    execute_provider_command,
    fresh_microsandbox_plan,
    format_dry_run as format_microsandbox_dry_run,
    render_microsandbox_sync_failure,
    _reconcile_detachable_sessions_with_recovery,
    _session_inventory_runtime,
    reconcile_detachable_sessions,
    recorded_agent_kind,
    resolve_host_git_identity,
    resolve_host_command,
    resolve_microsandbox_image,
    resolve_port_sandbox,
    replace_microsandbox_for_refresh,
    select_microsandbox_plan,
    session_sandbox_inventory,
    start_provider_detachable_session,
)
from .sbx_compat import (
    CompatibilityError,
    HelpRequest,
    ManagedRequest,
    ProviderRequest,
    UpdateRequest,
    VersionRequest,
    TOP_LEVEL_HELP,
    classify as classify_compatibility,
    help_text as compatibility_help_text,
    resolve_workspace,
)
from .synchronization import (
    reject_guest_writable_paths,
    run_sync_hooks,
    writable_host_exposures,
)
from .updates import check_for_update
from .sessions import (
    ReconciliationResult,
    ReconciliationState,
    SESSION_DISPLAY_COMMAND_METADATA,
    SessionApplication,
    SessionContractError,
    SessionId,
    SessionMetadata,
    SessionProvider,
    SessionRecord,
    TerminalConnectionState,
    TerminalSpec,
    SandboxResolutionError,
    SandboxResolutionReason,
    resolve_singular_sandbox,
    format_session_command,
    sanitize_session_display,
)


USAGE_TEXT = """\
Usage: sbx [OPTIONS] [DIRECTORY] [COMMAND [ARG...]]
"""


HELP_TEXT = USAGE_TEXT + """\

Run coding agents and commands in Microsandbox microVMs. Git worktrees use private copies; committed branches automatically return as host remote-tracking refs.

""" + TOP_LEVEL_HELP + """Run options:
  --no-net                          Block network access
  -b, --bind PATH                   Bind PATH read-write
  -r, --ro-bind PATH                Bind or copy PATH read-only
  -c, --cpus COUNT                  Set virtual CPUs
  -m, --memory SIZE                 Set memory
  --root-size SIZE                  Set sparse logical root capacity (default 20G)
  --docker[=MODE] / --no-docker     Bare --docker means on; --docker=auto|on|off selects; --no-docker means off
  --docker-size SIZE                Set sparse logical Docker capacity (default 50G)
  --vnc / --no-vnc                  Use or suppress the browser takeover environment
  -a, --autostop / -k, --keepalive  Stop or keep after each session
  --refresh / --no-refresh          Opt into refresh (default no); suppress configured refresh
  -g, --git-seed-mode MODE          Use fast (default) or hardened Git seed creation
  -e, --env NAME=VALUE              Forward an environment variable
  -t, --template SELECTOR           Apply an environment template
  -s, --save                        Save supplied run options, then exit
Invocation-only options:
  --nested                          Allow this VM to host another VM
  --name SELECTOR                   Select a sandbox for this managed run
  -d, --detachable                  Keep a terminal alive; detach with Ctrl-P Ctrl-Q
  --force                           With --name, use its stored workspace mode
  --new                             Create fresh; explicit --refresh is incompatible
  --disable-git-isolation           Live-mount the host Git worktree instead of isolating it
  --disable-credential-isolation    Live-mount Codex/Claude credentials
  -v, --verbose                     Show template preparation progress
  --dry-run                         Preview reuse, refresh, or create without writes
  -h, --help                        Show this help

Examples:
  sbx codex                       Run Codex in the current directory
  sbx -t codex /bin/bash          Run a shell in the Codex template
Lifecycle: CLI > project config > global config > default autostop; global file is libresbx/config under absolute $XDG_CONFIG_HOME, otherwise $HOME/.config.
"""


NO_ARGUMENTS_TEXT = USAGE_TEXT + """\

Quick start:
  cd path/to/project
  sbx codex    # or: sbx claude / sbx opencode

Run 'sbx --help' for more options.
"""


# Inexpensive compatibility aliases retained for callers of the old module.
encode_claude_path = encode_project_path


@dataclass(frozen=True)
class ParsedOptions:
    net: bool | None = None
    save: bool = False
    dry_run: bool = False
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    cpus: str | None = None
    memory: str | None = None
    nested_virt: bool = False
    root_size: str | None = None
    docker: str | None = None
    docker_size: str | None = None
    vnc: bool | None = None
    name: str | None = None
    detachable: bool = False
    force: bool = False
    new: bool = False
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    verbose: bool = False
    no_git_isolation: bool = False
    disable_credential_isolation: bool = False
    autostop: bool | None = None
    refresh: bool | None = None
    git_seed_mode: str | None = None


class _HelpRequested(Exception):
    pass


@dataclass(frozen=True)
class _IsolatedLifecycle:
    state: GenerationState
    transport: GuestGitTransport


def parse_args(argv: Sequence[str]) -> tuple[ParsedOptions, tuple[str, ...]]:
    """Parse the established flag grammar without performing runtime work."""

    nested_virt = False
    net: bool | None = None
    save = False
    dry_run = False
    binds: list[str] = []
    ro_binds: list[str] = []
    cpus: str | None = None
    memory: str | None = None
    root_size: str | None = None
    docker: str | None = None
    docker_size: str | None = None
    vnc: bool | None = None
    name: str | None = None
    detachable = False
    force = False
    new = False
    environment: list[tuple[str, str]] = []
    template: str | None = None
    verbose = False
    no_git_isolation = False
    disable_credential_isolation = False
    autostop: bool | None = None
    refresh: bool | None = None
    refresh_option: str | None = None
    git_seed_mode: str | None = None
    rest = list(argv)

    while rest and rest[0].startswith("-"):
        argument = rest.pop(0)
        if argument in ("--help", "-h"):
            raise _HelpRequested
        elif argument in ("--verbose", "-v"):
            verbose = True
        elif argument == "--nested":
            nested_virt = True
        elif argument == "--no-net":
            net = False
        elif argument.startswith("--bind="):
            binds.append(argument.split("=", 1)[1])
        elif argument in ("--bind", "-b"):
            if not rest:
                raise InfrastructureFailure(
                    "--bind requires a PATH argument",
                    stream=OutputStream.STDERR,
                )
            binds.append(rest.pop(0))
        elif argument.startswith("--ro-bind="):
            ro_binds.append(argument.split("=", 1)[1])
        elif argument in ("--ro-bind", "-r"):
            if not rest:
                raise InfrastructureFailure(
                    "--ro-bind requires a PATH argument",
                    stream=OutputStream.STDERR,
                )
            ro_binds.append(rest.pop(0))
        elif argument in ("--save", "-s"):
            save = True
        elif argument == "--dry-run":
            dry_run = True
        elif argument == "--disable-git-isolation":
            no_git_isolation = True
        elif argument == "--disable-credential-isolation":
            disable_credential_isolation = True
        elif argument.startswith("--git-seed-mode="):
            git_seed_mode = _git_seed_mode(argument.split("=", 1)[1])
        elif argument in ("--git-seed-mode", "-g"):
            if not rest:
                raise InfrastructureFailure(
                    "--git-seed-mode requires fast or hardened"
                )
            git_seed_mode = _git_seed_mode(rest.pop(0))
        elif argument in ("--autostop", "-a"):
            autostop = True
        elif argument in ("--keepalive", "-k"):
            autostop = False
        elif argument in {"--refresh", "--no-refresh"}:
            if refresh_option is not None and refresh_option != argument:
                raise InfrastructureFailure(
                    "--refresh and --no-refresh cannot be used together"
                )
            refresh_option = argument
            refresh = argument == "--refresh"
        elif argument == "--new":
            new = True
        elif argument in ("--detachable", "-d"):
            detachable = True
        elif argument == "--force":
            force = True
        elif argument.startswith("--name="):
            name = argument.split("=", 1)[1]
            if not name:
                raise InfrastructureFailure("--name requires a SELECTOR argument")
        elif argument == "--name":
            if not rest:
                raise InfrastructureFailure("--name requires a SELECTOR argument")
            name = rest.pop(0)
        elif argument.startswith("--cpus="):
            cpus = argument.split("=", 1)[1]
        elif argument in ("--cpus", "-c"):
            if not rest:
                raise InfrastructureFailure("--cpus requires a COUNT argument")
            cpus = rest.pop(0)
        elif argument.startswith("--memory="):
            memory = argument.split("=", 1)[1]
        elif argument in ("--memory", "-m"):
            if not rest:
                raise InfrastructureFailure("--memory requires a SIZE argument")
            memory = rest.pop(0)
        elif argument.startswith("--root-size="):
            root_size = normalize_storage_size(
                argument.split("=", 1)[1], option="--root-size"
            )
        elif argument == "--root-size":
            if not rest:
                raise InfrastructureFailure("--root-size requires a SIZE argument")
            root_size = normalize_storage_size(
                rest.pop(0), option="--root-size"
            )
        elif argument == "--docker":
            if rest and rest[0] in {"auto", "on", "off"}:
                mode = rest[0]
                raise InfrastructureFailure(
                    f"--docker does not accept a split mode; use --docker={mode}"
                )
            docker = "on"
        elif argument.startswith("--docker="):
            docker = normalize_docker_mode(
                argument.split("=", 1)[1], option="--docker"
            )
        elif argument == "--no-docker":
            docker = "off"
        elif argument == "--vnc":
            vnc = True
        elif argument == "--no-vnc":
            vnc = False
        elif argument.startswith("--docker-size="):
            docker_size = normalize_storage_size(
                argument.split("=", 1)[1], option="--docker-size"
            )
        elif argument == "--docker-size":
            if not rest:
                raise InfrastructureFailure("--docker-size requires a SIZE argument")
            docker_size = normalize_storage_size(
                rest.pop(0), option="--docker-size"
            )
        elif argument.startswith("--env="):
            environment.append(_environment_assignment(argument.split("=", 1)[1]))
        elif argument in ("--env", "-e"):
            if not rest:
                raise InfrastructureFailure("--env requires a NAME=VALUE argument")
            environment.append(_environment_assignment(rest.pop(0)))
        elif argument.startswith("--template="):
            template = validate_template_selector_text(argument.split("=", 1)[1])
        elif argument in ("--template", "-t"):
            if not rest:
                raise InfrastructureFailure("--template requires a SELECTOR argument")
            template = validate_template_selector_text(rest.pop(0))
        else:
            raise InfrastructureFailure(f"Unknown option: {argument} (try --help)")

    if force and name is None:
        raise InfrastructureFailure("--force requires --name")
    if name is not None and new:
        raise InfrastructureFailure("--name and --new cannot be used together")
    if new and refresh is True:
        raise InfrastructureFailure("--new and --refresh cannot be used together")

    return (
        ParsedOptions(
            net=net,
            save=save,
            dry_run=dry_run,
            binds=tuple(binds),
            ro_binds=tuple(ro_binds),
            cpus=cpus,
            memory=memory,
            nested_virt=nested_virt,
            root_size=root_size,
            docker=docker,
            docker_size=docker_size,
            vnc=vnc,
            name=name,
            detachable=detachable,
            force=force,
            new=new,
            environment=tuple(environment),
            template=template,
            verbose=verbose,
            no_git_isolation=no_git_isolation,
            disable_credential_isolation=(
                disable_credential_isolation
            ),
            autostop=autostop,
            refresh=refresh,
            git_seed_mode=git_seed_mode,
        ),
        tuple(rest),
    )


def _environment_assignment(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise InfrastructureFailure("--env requires a NAME=VALUE argument")
    name, assignment = value.split("=", 1)
    return name, assignment


def _git_seed_mode(value: str) -> str:
    if value not in {"fast", "hardened"}:
        raise InfrastructureFailure(
            "--git-seed-mode must be 'fast' or 'hardened'",
            stream=OutputStream.STDERR,
        )
    return value


def _microsandbox_network(
    options: ParsedOptions, document: ConfigDocument
) -> bool:
    return document.net if options.net is None else options.net


def _microsandbox_autostop(
    options: ParsedOptions | None, document: ConfigDocument
) -> bool:
    if options is not None and options.autostop is not None:
        return options.autostop
    return document.autostop is not False


def _configured_refresh(
    options: ParsedOptions, document: ConfigDocument
) -> bool:
    if options.refresh is not None:
        return options.refresh
    return document.refresh if document.refresh is not None else False


def _configured_git_seed_mode(
    options: ParsedOptions, document: ConfigDocument
) -> str:
    return options.git_seed_mode or document.git_seed_mode or "fast"


def _configured_root_size(
    options: ParsedOptions, document: ConfigDocument
) -> str:
    return options.root_size or document.root_size or "20G"


def _configured_docker_mode(
    options: ParsedOptions, document: ConfigDocument
) -> str:
    return options.docker or document.docker or "auto"


def _configured_vnc(options: ParsedOptions, document: ConfigDocument) -> bool:
    if options.vnc is not None:
        return options.vnc
    return document.vnc if document.vnc is not None else False


def _effective_docker_mode(
    options: ParsedOptions, document: ConfigDocument
) -> str:
    return "off" if _configured_vnc(options, document) else _configured_docker_mode(
        options, document
    )


def _configured_docker_size(
    options: ParsedOptions, document: ConfigDocument
) -> str:
    return options.docker_size or document.docker_size or "50G"


def _diagnostic_text(message: str) -> str:
    """Preserve readable Unicode and line breaks in LibreSBX diagnostics."""
    return "".join(
        ch if ch.isprintable() or ch in "\n\t" else "?" for ch in message
    )


def _write_progress(message: str) -> None:
    """Render backend progress as a comment, apart from command output."""

    print(f"# {_diagnostic_text(message.removeprefix('# '))}", file=sys.stderr, flush=True)
    if message.startswith("Executing command in Microsandbox"):
        print(file=sys.stderr, flush=True)


def _write_vnc_takeover(plan: MicrosandboxPlan) -> None:
    if not plan.published_tcp_ports:
        return
    host_port, _guest_port = plan.published_tcp_ports[0]
    print(
        f"# VNC takeover: http://127.0.0.1:{host_port}",
        file=sys.stderr,
        flush=True,
    )


def _write_failure(error: InfrastructureFailure) -> int:
    stream = sys.stderr if error.stream is OutputStream.STDERR else sys.stdout
    print(_diagnostic_text(_render_failure(error)), file=stream)
    return error.exit_code


def _render_failure(error: InfrastructureFailure) -> str:
    if isinstance(error, MicrosandboxLifecycleSyncFailure):
        return render_microsandbox_sync_failure(error)
    return error.message


def _emit_components(
    *,
    outcome: CommandOutcome | None = None,
    presentation: str | None = None,
    notices: tuple[str, ...] = (),
) -> int:
    for notice in notices:
        print(_diagnostic_text(notice), file=sys.stderr)
    if presentation is not None:
        print(presentation)
        return 0

    assert outcome is not None
    if outcome.signal is None:
        assert outcome.exit_code is not None
        return outcome.exit_code

    received = outcome.signal
    if os.name == "nt":
        return 128 + received
    if received not in {signal.SIGKILL, signal.SIGSTOP}:
        signal.signal(received, signal.SIG_DFL)
    os.kill(os.getpid(), received)
    return 128 + received  # pragma: no cover - os.kill terminates the process


def _terminal_spec(environment: Mapping[str, str]) -> TerminalSpec:
    columns, rows = shutil.get_terminal_size(fallback=(80, 24))
    return TerminalSpec(rows, columns, environment.get("TERM", "xterm"))


def _emit_session_records(
    records: Sequence[SessionRecord],
    *,
    output: str,
    now: datetime | None = None,
) -> None:
    if output == "json":
        import json

        document = [
            {
                "sandbox": record.sandbox,
                "session": record.session_id.value,
                "status": record.liveness.value,
                "attached": (
                    True
                    if record.attachment.value == "attached"
                    else False
                    if record.attachment.value == "detached"
                    else None
                ),
                "command": record.command,
                "created": record.created_at.isoformat(),
            }
            for record in records
        ]
        print(json.dumps(document))
        return
    if output == "quiet":
        for record in records:
            print(
                f"{sanitize_session_display(record.sandbox)}:"
                f"{sanitize_session_display(record.session_id.value)}"
            )
        return
    if not records:
        return
    observed_at = now or datetime.now(timezone.utc)
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("session inventory clock must be timezone-aware")
    headers = ("ID", "AGE", "STATE", "SANDBOX", "COMMAND")
    rows: list[tuple[str, ...]] = []
    for record in records:
        state = (
            record.attachment.value
            if record.liveness.value == "live"
            else "exited"
            if record.liveness.value == "exited"
            else "unknown"
        )
        session = sanitize_session_display(record.session_id.value)
        rows.append(
            (
                session,
                _format_session_age(record.created_at, observed_at),
                state,
                sanitize_session_display(record.sandbox),
                sanitize_session_display(record.command),
            )
        )
    widths = tuple(
        max(len(header), *(len(row[index]) for row in rows))
        for index, header in enumerate(headers)
    )
    for row in (headers, *rows):
        print(
            "  ".join(
                value.ljust(widths[index])
                if index < len(row) - 1
                else value
                for index, value in enumerate(row)
            )
        )


def _format_session_age(created_at: datetime, now: datetime) -> str:
    seconds = max(0, int((now - created_at).total_seconds()))
    if seconds < 60:
        return "<1m"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h"
    days = hours // 24
    if days < 14:
        return f"{days}d"
    if days < 365:
        return f"{days // 7}w"
    return f"{days // 365}y"


def _automatic_template_selector(
    *,
    store: ConfigStore,
    cwd: str,
    home: str | None,
    xdg_config_home: str | None,
) -> str | None:
    if not home or not os.path.isabs(home):
        return None
    if xdg_config_home and not os.path.isabs(xdg_config_home):
        return None
    for selector in (store.project_template_path, store.global_template_path):
        if template_exists(
            selector,
            cwd=cwd,
            home=home,
            xdg_config_home=xdg_config_home,
        ):
            return selector
    return None


def _host_config_home(environment: Mapping[str, str]) -> str | None:
    value = environment.get("XDG_CONFIG_HOME")
    if value and os.path.isabs(value):
        return value
    return None


def _requested_session_command(
    requested: tuple[str, ...],
    resolved: tuple[str, ...],
    *,
    template_selector: str | None,
    agent: str | None,
) -> tuple[str, ...]:
    """Keep session inventory aligned with the command the user entered."""

    visible = requested[1:] if requested[:1] == ("run",) else requested
    if visible[:1] == ("--",):
        visible = visible[1:]
    if visible:
        return visible
    if agent is not None:
        return (agent,)
    if template_selector:
        template_name = os.path.basename(template_selector.rstrip(os.sep))
        return (template_name or template_selector,)
    return resolved


def _reconcile_managed_port_forwards(
    plan: MicrosandboxPlan,
    *,
    executable: str,
    environment: Mapping[str, str],
) -> bool:
    """Restore a retained helper after a managed sandbox is running."""

    owner = owner_from_plan(
        sandbox=plan.sandbox_name,
        identity=plan.identity,
        creation=getattr(plan, "creation_label", None),
        environment=environment,
    )
    if not has_desired_mappings(owner, environment=environment):
        return False
    return reconcile_owned_ports(
        owner,
        executable=executable,
        environment=environment,
    )


def _run_microsandbox(
    cwd: str,
    command: tuple[str, ...],
    session_command: tuple[str, ...],
    options: ParsedOptions,
    document: ConfigDocument,
    template_selector: str | None,
    resolved_template: ResolvedTemplate | None,
    image_override: str | None,
    agent: str | None,
    runtime_environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None,
    injected_session_application: SessionApplication | None = None,
    *,
    store: ConfigStore,
    directory_selector: bool = False,
    materialize_execution: Callable[
        [], tuple[
            ResolvedTemplate | None,
            str | None,
            tuple[str, ...],
            str | None,
        ],
    ]
    | None = None,
) -> int:
    detachable_display_command: str | None = None
    if options.detachable:
        try:
            detachable_display_command = format_session_command(session_command)
        except SessionContractError as error:
            raise InfrastructureFailure(
                f"Cannot start detachable session: {error}.",
                stream=OutputStream.STDERR,
            ) from error
    home = runtime_environment.get("HOME")
    if not home:
        purpose = (
            "resolve an environment template"
            if template_selector is not None
            else "locate Microsandbox"
        )
        raise InfrastructureFailure(
            f"HOME is required to {purpose}.",
            stream=OutputStream.STDERR,
        )
    facts = MicrosandboxInvocationFacts()

    def prepare_agent_template(
        template: ResolvedTemplate | None,
    ) -> tuple[
        ResolvedTemplate | None,
        ResolvedTemplate | None,
        HostAgentPayload | None,
    ]:
        fallback_template: ResolvedTemplate | None = None
        agent_payload = None
        if template is not None and template.builtin_agent is not None:
            agent_payload = resolve_host_agent(
                template.builtin_agent,
                environment=runtime_environment,
                dependencies=(
                    dependencies.host_agents if dependencies is not None else None
                ),
            )
            if agent_payload is None and (
                dependencies is None or dependencies.host_agents is None
                or dependencies.cached_agents is not None
            ):
                cache_resolver = (
                    dependencies.cached_agents
                    if dependencies is not None and dependencies.cached_agents is not None
                    else resolve_cached_agent
                )
                agent_payload = cache_resolver(
                    template.builtin_agent,
                    environment=runtime_environment,
                    dependencies=(dependencies.host_agents if dependencies is not None else None),
                    allow_download=not options.dry_run,
                    latest=_configured_refresh(options, document),
                )
                if agent_payload is not None and template.builtin_agent == "claude":
                    template = replace(template, environment=(*template.environment, ("DISABLE_UPDATES", "1")))
            fallback_run = template.agent_fallback_run
            if fallback_run is None:
                raise InfrastructureFailure(
                    "Invalid built-in agent fallback preparation.",
                    stream=OutputStream.STDERR,
                )
            network_template = replace(
                template,
                runs=(fallback_run, *template.runs),
            )
            if agent_payload is not None:
                fallback_template = network_template
            else:
                template = network_template
        return template, fallback_template, agent_payload

    resolved_template, fallback_template, agent_payload = prepare_agent_template(
        resolved_template
    )
    effective_refresh = (
        False if options.new else _configured_refresh(options, document)
    )

    try:
        workspace_policy = plan_workspace(
            cwd,
            no_git_isolation=options.no_git_isolation,
            git_seed_mode=_configured_git_seed_mode(options, document),
            preview=options.dry_run,
        )
        state_layout = StateLayout.from_environment(runtime_environment)
        git_identity = (
            resolve_host_git_identity(
                cwd,
                environment=runtime_environment,
                run=(
                    dependencies.git_run
                    if dependencies is not None
                    else subprocess.run
                ),
            )
            if resolved_template is not None
            and resolved_template.builtin_agent is not None
            else ()
        )

        def build(
            template,
            payload=None,
            image_resolution: ResolvedMicrosandboxImage | None = None,
        ):
            return MicrosandboxPlan.build(
                cwd,
                command,
                binds=(*options.binds, *document.binds),
                ro_binds=(*options.ro_binds, *document.ro_binds),
                network=_microsandbox_network(options, document),
                nested_virt=options.nested_virt,
                cpus=options.cpus if options.cpus is not None else document.cpus,
                memory=options.memory if options.memory is not None else document.memory,
                root_size=_configured_root_size(options, document),
                docker_mode=_effective_docker_mode(options, document),
                docker_size=_configured_docker_size(options, document),
                environment=(
                    *(template.environment if template else ()),
                    *document.environment,
                    *options.environment,
                ),
                hidden_paths=(),
                host_environment=runtime_environment,
                # A Windows console can supply stdin while stdout is a pipe.
                # Do not start interactive guest pagers in captured output.
                tty=sys.stdin.isatty() and (os.name != "nt" or sys.stdout.isatty()),
                image=image_override,
                image_resolution=image_resolution,
                template=template,
                template_selector=template_selector,
                agent=agent,
                agent_payload=payload,
                opencode_dependencies=(dependencies.opencode if dependencies is not None else None),
                git_identity=git_identity,
                workspace_policy=workspace_policy,
                state_layout=state_layout,
                disable_credential_isolation=(
                    options.disable_credential_isolation
                ),
                refresh=effective_refresh,
                facts=facts,
            )

        plan = build(resolved_template, agent_payload)
        fallback_plan = (
            build(fallback_template)
            if agent_payload is not None and fallback_template is not None
            else None
        )
        secret_names = {
            name
            for candidate in (plan, fallback_plan)
            if candidate is not None
            for name, _authority in getattr(candidate, "secrets", ())
        }
        msb_environment = {
            name: value
            for name, value in runtime_environment.items()
            if name not in secret_names
        }
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise InfrastructureFailure(
            f"Invalid KVM invocation: {error}", stream=OutputStream.STDERR
        ) from error

    def validate_provider_path(path: str) -> None:
        # Explicit writable shares are part of the proposed configuration.
        # A sync hook also has to check the running VM's actual mounts.
        if not (options.binds or document.binds or options.no_git_isolation):
            return
        try:
            reject_guest_writable_paths(
                (path,), writable_host_exposures(plan.projections)
            )
        except (OSError, ValueError) as error:
            raise InfrastructureFailure(
                f"Cannot protect the host Microsandbox executable: {error}",
                stream=OutputStream.STDERR,
            ) from error

    executable = discover_microsandbox(
        home=home,
        environment=msb_environment,
        dependencies=dependencies,
        probe_version=not options.dry_run,
        validate_path=validate_provider_path,
        facts=facts,
    )
    implicit_command = (
        resolve_host_command(command[0], environment=runtime_environment)
        if command
        else None
    )
    if (
        not options.dry_run
        and not options.new
        and options.name is None
        and directory_selector
        and resolved_template is None
        and template_selector is None
        and image_override is None
    ):
        try:
            selected = resolve_singular_sandbox(
                session_sandbox_inventory(
                    executable=executable,
                    environment=msb_environment,
                    dependencies=dependencies,
                    facts=facts,
                    workspace_modes=(
                        (
                            WorkspaceMode.LIVE_GIT.value,
                            WorkspaceMode.LIVE_NON_GIT.value,
                        )
                        if options.no_git_isolation
                        else None
                    ),
                ),
                cwd,
                current_directory=cwd,
            )
        except SandboxResolutionError as error:
            if error.reason is not SandboxResolutionReason.MISSING:
                joined = ", ".join(
                    sanitize_session_display(name)
                    for name in error.candidates
                )
                raise InfrastructureFailure(
                    f"Sandbox selector {cwd!r} is ambiguous: {joined}",
                    stream=OutputStream.STDERR,
                ) from error
        else:
            options = replace(options, name=selected.name)
    if (
        not options.dry_run
        and options.name is None
        and command
        # A template entrypoint is already resolved. A sandbox name that
        # contains 'codex' must not consume the executable on the next run.
        and resolved_template is None
        and implicit_command is None
    ):
        try:
            selected = resolve_singular_sandbox(
                session_sandbox_inventory(
                    executable=executable,
                    environment=msb_environment,
                    dependencies=dependencies,
                ),
                command[0],
                current_directory=cwd,
            )
        except (InfrastructureFailure, SandboxResolutionError):
            pass
        else:
            options = replace(options, name=selected.name)
            command = command[1:]
            if not command:
                # A bare selector-only reconnect (no template/agent
                # re-specified on the command line) never re-resolves what
                # to launch. Without this, `plan.command` stays empty,
                # `exec_argv` omits `-- <command>` entirely, and the guest
                # falls back to the sandbox's own baked-in image default —
                # silently dropping every custom CMD/ENTRYPOINT override
                # (e.g. hook-trust or approvals bypass flags). Re-derive it
                # from the sandbox's own recorded sbx.agent-kind label, the
                # same source select_microsandbox_plan already trusts to
                # reconstruct the host-agent payload below.
                reconnect_kind = recorded_agent_kind(
                    selected.name,
                    executable=executable,
                    environment=msb_environment,
                    dependencies=dependencies,
                    facts=facts,
                )
                if reconnect_kind is not None:
                    reconnect_template = _lookup_named_template(
                        reconnect_kind,
                        store=store,
                        cwd=cwd,
                        home=home,
                        xdg_config_home=_host_config_home(runtime_environment),
                        xdg_cache_home=runtime_environment.get("XDG_CACHE_HOME"),
                        builtin_docker=(
                            _effective_docker_mode(options, document) != "off"
                        ),
                        builtin_vnc=_configured_vnc(options, document),
                        calculate_digest=True,
                        publish_cache=True,
                    )
                    if reconnect_template is not None and (
                        reconnect_template.command is not None
                        or reconnect_template.entrypoint is not None
                    ):
                        resolved_template = reconnect_template
                        image_override = None
                        template_selector = reconnect_kind
                        agent = (
                            reconnect_kind
                            if reconnect_kind in BUILTIN_TEMPLATE_ENTRYPOINTS
                            else None
                        )
                        command = (reconnect_template.entrypoint or ()) + (
                            reconnect_template.command or ()
                        )
                        resolved_template, fallback_template, agent_payload = (
                            prepare_agent_template(resolved_template)
                        )
            plan = build(resolved_template, agent_payload)
            fallback_plan = (
                build(fallback_template)
                if agent_payload is not None and fallback_template is not None
                else None
            )
    plan_image = getattr(plan, "image", None)
    image_resolution: ResolvedMicrosandboxImage | None = None
    if (
        not options.dry_run
        and materialize_execution is None
        and isinstance(plan_image, str)
    ):
        image_resolution = resolve_microsandbox_image(
            plan_image,
            executable=executable,
            environment=msb_environment,
            dependencies=dependencies,
            progress=_write_progress,
        )
        plan = build(resolved_template, agent_payload, image_resolution)
        fallback_plan = (
            build(fallback_template, image_resolution=image_resolution)
            if agent_payload is not None and fallback_template is not None
            else None
        )

    if options.new:
        plan = fresh_microsandbox_plan(
            plan,
            nonce="preview" if options.dry_run else None,
        )
        if fallback_plan is not None:
            nonce = plan.sandbox_name.rsplit("-", 1)[1]
            fallback_plan = fresh_microsandbox_plan(fallback_plan, nonce=nonce)
    session_application = injected_session_application
    if session_application is None and dependencies is None:
        session_application, lifecycle_hooks = _default_session_application(
            state_layout,
            executable,
            runtime_environment,
            facts=facts,
        )
    else:
        lifecycle_hooks = _provider_lifecycle_hooks(
            state_layout,
            executable,
            runtime_environment,
            dependencies,
            facts=facts,
            session_provider=(
                session_application.provider
                if session_application is not None
                else None
            ),
        )
    if options.dry_run:
        preview_notices = []
        if workspace_policy.warning:
            preview_notices.append(f"\n# {workspace_policy.warning}\n")
        if options.disable_credential_isolation:
            preview_notices.append(f"\n# {_direct_auth_warning(plan.agent)}\n")
        if workspace_policy.live_mask_error:
            preview_notices.append(
                "\n# launch-blocked: " + workspace_policy.live_mask_error + "\n"
            )
        return _emit_components(
            presentation=format_microsandbox_dry_run(plan, executable),
            notices=tuple(preview_notices),
        )

    requested_plan = plan
    requested_fallback_plan = fallback_plan
    requested_workspace_policy = workspace_policy
    existing = False
    if not options.new:
        plan, existing = select_microsandbox_plan(
            plan,
            selector=options.name,
            force_workspace_mode=options.force,
            reuse_pre_git_live_workspace=options.no_git_isolation,
            reuse_selected_configuration=options.name is not None,
            executable=executable,
            environment=msb_environment,
            dependencies=dependencies,
            facts=facts,
        )
        selected_policy = getattr(plan, "workspace_policy", workspace_policy)
        if selected_policy is not workspace_policy:
            workspace_policy = selected_policy
            assert workspace_policy is not None
            if effective_refresh:
                requested_workspace_policy = workspace_policy
                requested_plan = build(
                    resolved_template,
                    agent_payload,
                    image_resolution,
                )
                requested_fallback_plan = (
                    build(fallback_template, image_resolution=image_resolution)
                    if agent_payload is not None
                    and fallback_template is not None
                    else None
                )

    selected_plan = plan
    needs_materialization = not existing and materialize_execution is not None
    if needs_materialization:
        (
            resolved_template,
            image_override,
            command,
            agent,
        ) = materialize_execution()
        materialize_execution = None
        (
            resolved_template,
            fallback_template,
            agent_payload,
        ) = prepare_agent_template(resolved_template)
        plan = build(resolved_template, agent_payload)
        fallback_plan = (
            build(fallback_template)
            if agent_payload is not None and fallback_template is not None
            else None
        )
        plan_image = getattr(plan, "image", None)
        if isinstance(plan_image, str):
            image_resolution = resolve_microsandbox_image(
                plan_image,
                executable=executable,
                environment=msb_environment,
                dependencies=dependencies,
                progress=_write_progress,
            )
            plan = build(resolved_template, agent_payload, image_resolution)
            fallback_plan = (
                build(fallback_template, image_resolution=image_resolution)
                if agent_payload is not None and fallback_template is not None
                else None
            )
        secret_names = {
            name
            for candidate in (plan, fallback_plan)
            if candidate is not None
            for name, _authority in getattr(candidate, "secrets", ())
        }
        msb_environment = {
            name: value
            for name, value in runtime_environment.items()
            if name not in secret_names
        }
        if existing:
            raise AssertionError("existing sandboxes must not be materialized")

    if (
        options.name is None
        and effective_refresh
        and existing
        and selected_plan.selected_preparation_revision
        != requested_plan.preparation_revision
    ):
        plan = replace_microsandbox_for_refresh(
            selected_plan,
            requested_plan,
            executable=executable,
            environment=msb_environment,
            hooks=lifecycle_hooks,
            dependencies=dependencies,
            facts=facts,
        )
        fallback_plan = requested_fallback_plan
        workspace_policy = requested_workspace_policy
        existing = False

    if workspace_policy.masks:
        initialize_state_layout(state_layout)
    active_state: list[GenerationState] = []
    hooks = (
        _isolated_workspace_hooks(
            plan,
            workspace_policy,
            state_layout,
            active=active_state,
            authoritative_reuse=True,
        )
        if options.force
        else _isolated_workspace_hooks(
            plan,
            workspace_policy,
            state_layout,
            active=active_state,
        )
    )
    fallback_hooks = (
        _isolated_workspace_hooks(
            fallback_plan,
            workspace_policy,
            state_layout,
            active=active_state,
        )
        if fallback_plan is not None
        else None
    )

    def managed_ready(prepared_plan: MicrosandboxPlan) -> None:
        nonlocal plan
        plan = prepared_plan
        _reconcile_managed_port_forwards(
            plan,
            executable=executable,
            environment=msb_environment,
        )
        if _configured_vnc(options, document):
            _write_vnc_takeover(plan)

    session = MicrosandboxSession(
        plan,
        executable=executable,
        host_environment=msb_environment,
        progress=_write_progress,
        ready=managed_ready,
        progress_interval=10.0,
        verbose=options.verbose,
        dependencies=dependencies,
        workspace_hooks=hooks,
        fallback_plan=fallback_plan,
        fallback_workspace_hooks=fallback_hooks,
        lifecycle_hooks=lifecycle_hooks,
        facts=facts,
        existing=existing,
        persist_selection=options.name is None and not options.new,
    )
    session_closed = False
    if workspace_policy.warning:
        print(f"# {workspace_policy.warning}", file=sys.stderr, flush=True)
    if options.disable_credential_isolation:
        print(
            f"# {_direct_auth_warning(plan.agent)}",
            file=sys.stderr,
            flush=True,
        )

    try:
        if options.detachable:
            if session_application is None:
                raise InfrastructureFailure(
                    "Detachable terminal execution requires a configured session "
                    "provider.",
                    stream=OutputStream.STDERR,
                )
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise InfrastructureFailure(
                    "Detachable managed execution requires a terminal.",
                    stream=OutputStream.STDERR,
                )
            assert detachable_display_command is not None
            session.prepare()
            plan = getattr(session, "plan", plan)
            _reconcile_managed_port_forwards(
                plan,
                executable=executable,
                environment=msb_environment,
            )
            if _configured_vnc(options, document):
                _write_vnc_takeover(plan)
            connection = session_application.start_resolved(
                plan.sandbox_name,
                plan.command,
                _terminal_spec(runtime_environment),
                SessionMetadata(
                    {
                        _SESSION_SYNC_METADATA: (
                            "true" if workspace_policy.isolated else "false"
                        ),
                        _SESSION_AUTOSTOP_METADATA: (
                            "true"
                            if _microsandbox_autostop(options, document)
                            else "false"
                        ),
                        "libresbx.cwd": plan.cwd,
                        SESSION_DISPLAY_COMMAND_METADATA: (
                            detachable_display_command
                        ),
                    }
                ),
            )
            # The provider inventory is authoritative once the durable session
            # and trusted host context both exist; the initiating process lease
            # must not double-count an attached or detached workload.
            session.close()
            session_closed = True
            connection_outcome = connection.wait()
            if connection_outcome.state is TerminalConnectionState.DETACHED:
                print(
                    f"\n# Microsandbox ID: {plan.sandbox_name}",
                    file=sys.stderr,
                    flush=True,
                )
                return 0
            if connection_outcome.exit is not None:
                reconcile_detachable_sessions(
                    plan.sandbox_name,
                    run=(dependencies or MicrosandboxDependencies()).run,
                    executable=executable,
                    environment=runtime_environment,
                    hooks=lifecycle_hooks,
                    facts=facts,
                )
                return _emit_components(
                    outcome=connection_outcome.exit.outcome,
                    notices=(
                        tuple(f"\n# {notice}\n" for notice in session.notices)
                        if options.verbose
                        else ()
                    ),
                )
            raise InfrastructureFailure(
                "Terminal connection ended without a confirmed detach or workload "
                "exit.",
                stream=OutputStream.STDERR,
            )
        outcome: CommandOutcome | None = None
        sync_failure: InfrastructureFailure | None = None

        def execute_managed_run(recovery) -> CommandOutcome:
            nonlocal outcome, plan, session_closed, sync_failure
            if recovery is not None and recovery.restoration_consumed:
                # A pre-workload autostop consumed the temporary start. Preparing
                # again makes the ordinary workload's restart the restoration
                # origin for the shared coordinator.
                session.prepare()
                recovery.rearm_restoration()
            outcome = session.execute()
            if recovery is not None:
                # The temporary start now serves this ordinary workload. Keep the
                # sandbox running unless a coordinated autostop consumes it.
                recovery.consume_restoration()
            plan = getattr(session, "plan", plan)
            if getattr(session, "removal_is_pending", lambda: False)():
                print(
                    f"Sandbox '{plan.sandbox_name}' workload ended while removal "
                    "was pending; LibreSBX will not remove it without a successful "
                    "final Git synchronization.",
                    file=sys.stderr,
                )
            if workspace_policy.isolated:
                try:
                    session.synchronize_after_workload()
                except InfrastructureFailure as error:
                    sync_failure = error
                    if not _outcome_succeeded(outcome):
                        print(
                            "Git synchronization also failed after workload "
                            f"failure: {_render_failure(error)}",
                            file=sys.stderr,
                        )
            session.close()
            session_closed = True
            return outcome

        def finalize_managed_autostop() -> None:
            assert outcome is not None
            try:
                session.stop()
            except InfrastructureFailure as error:
                context = [_render_failure(error)]
                if not _outcome_succeeded(outcome):
                    workload_status = (
                        f"signal {outcome.signal}"
                        if outcome.signal is not None
                        else f"status {outcome.exit_code}"
                    )
                    context.append(f"Workload exited with {workload_status}.")
                if sync_failure is not None:
                    context.append(
                        "Git synchronization also failed: "
                        f"{_render_failure(sync_failure)}"
                    )
                raise InfrastructureFailure(
                    "\n".join(context), stream=OutputStream.STDERR
                ) from error

        autostop = _microsandbox_autostop(options, document)
        autostop_effect = (
            _CoordinatedEffect(
                finalize_managed_autostop,
                consumes_runtime=True,
                requires_workload_exclusive=True,
            )
            if autostop
            else None
        )
        if existing:
            coordinated_outcome, _sessions = coordinate_managed_workload(
                plan.sandbox_name,
                run=(dependencies or MicrosandboxDependencies()).run,
                executable=executable,
                environment=runtime_environment,
                hooks=lifecycle_hooks,
                workload=execute_managed_run,
                coordinated_effect=autostop_effect,
                facts=facts,
            )
            if not isinstance(coordinated_outcome, CommandOutcome):
                raise InfrastructureFailure(
                    "Managed execution returned invalid coordinated state.",
                    stream=OutputStream.STDERR,
                )
            outcome = coordinated_outcome
        else:
            outcome = execute_managed_run(None)
            _reconcile_detachable_sessions_with_recovery(
                plan.sandbox_name,
                run=(dependencies or MicrosandboxDependencies()).run,
                executable=executable,
                environment=runtime_environment,
                hooks=lifecycle_hooks,
                coordinated_effect=autostop_effect,
                facts=facts,
            )
        if autostop_effect is None or not autostop_effect.executed:
            print(
                f"\n# Microsandbox ID: {plan.sandbox_name}",
                file=sys.stderr,
                flush=True,
            )
        if sync_failure is not None and _outcome_succeeded(outcome):
            raise sync_failure
        policy_notices = (
            (f"\n# {_stale_snapshot_notice()}\n",)
            if options.verbose and not workspace_policy.warning
            else ()
        )
        notices = policy_notices + (
            tuple(f"\n# {notice}\n" for notice in session.notices)
            if options.verbose
            else ()
        )
        return _emit_components(outcome=outcome, notices=notices)
    finally:
        if not session_closed:
            session.close()


def _isolated_workspace_hooks(
    plan: MicrosandboxPlan,
    policy: WorkspacePolicy,
    layout: StateLayout,
    *,
    active: list[GenerationState] | None = None,
    authoritative_reuse: bool = False,
) -> MicrosandboxWorkspaceHooks:
    current = active if active is not None else []

    def before_create(
        runtime_labels: Sequence[Mapping[str, object]],
    ) -> Sequence[tuple[str, str]]:
        nonlocal policy
        if not policy.isolated:
            return ()
        assert policy.repository is not None
        try:
            initialize_state_layout(layout)
            recover_stale_generation(
                layout,
                sandbox_name=plan.sandbox_name,
                identity=plan.identity,
                policy=policy,
                runtime_labels=runtime_labels,
            )
            # Image preparation can take time. Read refs again before creating the seed.
            repository = discover_repository(os.path.join(
                policy.source_root, policy.repository.launch_relative_cwd,
            ))
            if repository is None or repository.root != policy.source_root:
                raise GitWorkspaceError("the source Git worktree changed before creation; retry")
            refreshed_policy = replace(policy, repository=repository)
            state = create_generation(
                layout,
                sandbox_name=plan.sandbox_name,
                identity=plan.identity,
                policy=refreshed_policy,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
        except GitWorkspaceError as error:
            raise InfrastructureFailure(
                f"Could not prepare the isolated Git workspace: {error}",
                stream=OutputStream.STDERR,
            ) from error
        policy = refreshed_policy
        current[:] = [state]
        return state.labels

    def validate_created(execute) -> None:
        if not policy.isolated:
            return
        assert policy.repository is not None
        try:
            validate_guest_repository_copy(
                policy.repository, policy.guest_root, execute
            )
        except GitWorkspaceError as error:
            raise InfrastructureFailure(
                f"Isolated Git copy validation failed: {error}. "
                "Use --disable-git-isolation only after reviewing the risk.",
                stream=OutputStream.STDERR,
            ) from error

    def validate_reuse(labels: Mapping[str, object]) -> None:
        try:
            runtime_state = load_runtime_generation(
                layout,
                sandbox_name=plan.sandbox_name,
                labels=labels,
            )
            if runtime_state is not None and not authoritative_reuse:
                runtime_state = load_generation(
                    layout,
                    sandbox_name=plan.sandbox_name,
                    identity=plan.identity,
                    policy=policy,
                    validate_seed=False,
                )
                runtime_state.validate_runtime_labels(labels)
        except GitWorkspaceError as error:
            raise InfrastructureFailure(
                f"Sandbox reuse validation failed: {error}",
                stream=OutputStream.STDERR,
            ) from error
        current[:] = [] if runtime_state is None else [runtime_state]

    def creation_failed() -> None:
        if current:
            discard_generation(current.pop(), layout)

    return MicrosandboxWorkspaceHooks(
        before_create=before_create,
        validate_created=validate_created,
        validate_reuse=validate_reuse,
        creation_failed=creation_failed,
    )


def _outcome_succeeded(outcome: CommandOutcome) -> bool:
    return outcome.signal is None and outcome.exit_code == 0


def _direct_auth_warning(agent: str | None) -> str:
    if agent == "claude":
        return (
            "WARNING: Claude credential isolation is disabled; the untrusted "
            "guest can read and modify host ~/.claude/.credentials.json, and "
            "changes affect the host."
        )
    return (
        "WARNING: Codex credential isolation is disabled; the untrusted guest "
        "can read and modify host ~/.codex/auth.json, and changes affect the host."
    )


def _stale_snapshot_notice() -> str:
    return (
        "Isolated snapshot: run 'sbx sync <exact-name>' to exchange committed "
        "branches without recycling; remove and relaunch only to refresh "
        "uncommitted host files or other creation-snapshot content that sync "
        "does not transfer."
    )


def _isolated_worktree_is_clean(isolated: _IsolatedLifecycle) -> bool:
    try:
        return guest_worktree_is_clean(isolated.transport)
    except GitSyncFailure as error:
        raise InfrastructureFailure(
            str(error), stream=OutputStream.STDERR
        ) from error
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise InfrastructureFailure(
            "Git synchronization failed (host operation).",
            stream=OutputStream.STDERR,
        ) from error


def _synchronize_isolated_locked(
    isolated: _IsolatedLifecycle,
) -> DirectSyncResult:
    try:
        return synchronize_generation_locked(isolated.state, isolated.transport)
    except GitSyncFailure as error:
        raise InfrastructureFailure(
            str(error), stream=OutputStream.STDERR
        ) from error
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise InfrastructureFailure(
            "Git synchronization failed (host operation).",
            stream=OutputStream.STDERR,
        ) from error


def _synchronize_host_heads(
    isolated: _IsolatedLifecycle,
    operations: GuestSyncOperations,
) -> InboundSyncResult:
    try:
        return synchronize_host_heads_locked(isolated.state, operations)
    except GitSyncFailure as error:
        raise InfrastructureFailure(
            str(error), stream=OutputStream.STDERR
        ) from error
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise InfrastructureFailure(
            "Git synchronization failed (host operation).",
            stream=OutputStream.STDERR,
        ) from error


def _report_sync(
    sandbox_name: str,
    isolated: _IsolatedLifecycle,
    result: DirectSyncResult,
) -> None:
    if not result.changed:
        return
    expected = isolated.state.manifest.remote_tracking_prefix
    if result.prefix != expected:
        raise InfrastructureFailure(
            "Git synchronization failed (ref transaction).",
            stream=OutputStream.STDERR,
        )
    try:
        rendered, omitted = _render_sync_transitions(result)
    except (GitSyncFailure, ValueError) as error:
        raise InfrastructureFailure(
            "Git synchronization failed (ref transaction).",
            stream=OutputStream.STDERR,
        ) from error
    print(
        f"Git refs synchronized for {sandbox_name} "
        f"under {result.prefix.namespace}:"
    )
    for line in rendered:
        print(line)
    if omitted:
        print(f"{omitted} additional ref transition(s) omitted.")


def _render_sync_transitions(
    result: DirectSyncResult,
) -> tuple[list[str], int]:
    transitions: list[tuple[str, DirectSyncRef]] = [
        ("created" if item.old_oid is None else "updated", item)
        for item in result.updated
    ]
    transitions.extend(("removed", item) for item in result.removed)
    transitions.sort(key=lambda item: (item[1].name, item[0]))
    rendered: list[str] = []
    omitted = 0
    display_limit = SyncLimits().ref_name_bytes
    for kind, item in transitions:
        if not isinstance(item.name, bytes):
            raise GitSyncFailure("ref-transaction")
        if len(item.name) > display_limit or len(rendered) >= 4096:
            omitted += 1
            continue
        name = encode_direct_sync_ref(item.name, result.prefix)
        if kind == "created":
            if item.new_oid is None:
                raise GitSyncFailure("ref-transaction")
            rendered.append(f"created {name} {_short_oid(item.new_oid)}")
        elif kind == "updated":
            if item.old_oid is None or item.new_oid is None:
                raise GitSyncFailure("ref-transaction")
            rendered.append(
                f"updated {name} {_short_oid(item.old_oid)} -> "
                f"{_short_oid(item.new_oid)}"
            )
        else:
            if item.old_oid is None or item.new_oid is not None:
                raise GitSyncFailure("ref-transaction")
            rendered.append(f"removed {name} {_short_oid(item.old_oid)}")
    return rendered, omitted


def _short_oid(value: str) -> str:
    if len(value) not in {40, 64} or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise ValueError("invalid object ID")
    return value[:12]


def _report_explicit_sync(
    sandbox_name: str,
    isolated: _IsolatedLifecycle,
    outcome: MicrosandboxSyncOutcome,
) -> None:
    prefix = isolated.state.manifest.remote_tracking_prefix.namespace
    host_destination = f"{prefix}/*"
    lines: list[str] = []

    if outcome.blocked_reason is not None:
        guidance = {
            SyncBlockedReason.LIVE_SESSION: (
                "a detachable workload is still live; retry after it exits"
            ),
            SyncBlockedReason.UNCERTAIN_SESSION: (
                f"provider session state is uncertain; run 'sbx sessions "
                f"{sandbox_name}' to inspect it, then retry"
            ),
            SyncBlockedReason.PENDING_RECONCILIATION: (
                f"ended detachable work is pending reconciliation; run "
                f"'sbx sessions {sandbox_name}', then retry"
            ),
            SyncBlockedReason.ACTIVE_WORKLOAD: (
                "an ordinary workload is active; retry after it exits"
            ),
        }[outcome.blocked_reason]
        lines.append(f"Synchronization was deferred because {guidance}.")
        lines.append("No Git synchronization direction was attempted.")
    elif outcome.outbound is SyncDirectionState.NOT_REQUESTED:
        pass
    elif outcome.outbound is SyncDirectionState.COMPLETED:
        if (
            outcome.outbound_result is not None
            and outcome.outbound_result.changed
        ):
            expected = isolated.state.manifest.remote_tracking_prefix
            if outcome.outbound_result.prefix != expected:
                raise InfrastructureFailure(
                    "Git synchronization failed (ref transaction).",
                    stream=OutputStream.STDERR,
                )
            try:
                rendered, omitted = _render_sync_transitions(
                    outcome.outbound_result
                )
            except (GitSyncFailure, ValueError) as error:
                raise InfrastructureFailure(
                    "Git synchronization failed (ref transaction).",
                    stream=OutputStream.STDERR,
                ) from error
            lines.extend(rendered)
            if omitted:
                lines.append(
                    f"{omitted} additional ref transition(s) omitted."
                )
    elif outcome.outbound is SyncDirectionState.MAY_BE_PARTIAL:
        lines.append(
            "Guest branch publication to sandbox-owned host "
            f"{host_destination} failed and may be partial "
            f"({_sync_category(outcome.outbound_failure_category)}); retry is "
            "safe and converges the owned namespaces."
        )
    else:
        lines.append(
            "Guest branch publication to sandbox-owned host "
            f"{host_destination} failed "
            f"({_sync_category(outcome.outbound_failure_category)}); retry is "
            "safe and converges the owned namespaces."
        )

    if outcome.blocked_reason is not None:
        pass
    elif outcome.inbound is SyncDirectionState.NOT_REQUESTED:
        pass
    elif outcome.inbound is SyncDirectionState.COMPLETED:
        if (
            outcome.inbound_result is not None
            and outcome.inbound_result.changed
        ):
            lines.extend(
                _render_inbound_sync_ref(item)
                for item in outcome.inbound_result.updated
            )
            lines.extend(
                _render_inbound_sync_ref(item)
                for item in outcome.inbound_result.removed
            )
    elif outcome.inbound is SyncDirectionState.SKIPPED:
        if outcome.outbound is not SyncDirectionState.NOT_REQUESTED:
            lines.append(
                "Host branch import into guest host/* was skipped because guest "
                "publication did not complete."
            )
    else:
        retained = (
            "Guest publication above is retained. "
            if outcome.outbound_result is not None
            and outcome.outbound_result.changed
            else ""
        )
        lines.append(
            f"{retained}Host branch import into guest host/* failed "
            f"({_sync_category(outcome.inbound_failure_category)}); retry is safe."
        )

    if outcome.host_cleanup_failed:
        lines.append(
            "Host temporary-file cleanup failed; synchronization results are "
            "retained and retry is safe."
        )
    if outcome.guest_cleanup_failed:
        lines.append(
            "Guest temporary-file cleanup was incomplete; synchronization results "
            "are retained."
        )
    if outcome.lifecycle_failure is not None:
        lines.extend(
            render_microsandbox_sync_failure(
                outcome.lifecycle_failure
            ).splitlines()
        )
    elif not outcome.hook_outcome.succeeded:
        diagnostic = _sync_hook_failure_diagnostic(outcome.hook_outcome)
        diagnostic_suffix = (
            f" Hook diagnostic: {diagnostic}." if diagnostic else ""
        )
        state = (
            "Synchronization hook effects may have been retained."
            if outcome.hook_outcome.host_may_have_changed
            else "No synchronization hook was started."
        )
        lines.append(
            f"Synchronization hook failed: {outcome.hook_outcome.failure}. "
            f"{state}{diagnostic_suffix}"
        )
    if (
        outcome.runtime is SyncRuntimeState.UNCERTAIN
        and outcome.lifecycle_failure is None
    ):
        lines.append(
            "Sandbox runtime state is uncertain and it may remain running; inspect "
            "it before relying on its prior stopped state."
        )

    if not lines:
        return
    lines.insert(0, f"Git synchronization for {sandbox_name}:")

    stream = sys.stdout if outcome.succeeded else sys.stderr
    print("\n".join(lines), file=stream)


def _sync_category(value: str | None) -> str:
    categories = {
        "transport": "transport",
        "resource-limit": "resource limit",
        "object-check": "object check",
        "ref-transaction": "ref transaction",
        "host-operation": "host operation",
    }
    return categories.get(value, "host operation")


def _render_inbound_sync_ref(item: InboundSyncRef) -> str:
    name = f"host/{item.name}"
    if item.old_oid is None:
        if item.new_oid is None:
            raise InfrastructureFailure(
                "Git synchronization failed (ref transaction).",
                stream=OutputStream.STDERR,
            )
        return f"created {name} {_short_oid(item.new_oid)}"
    if item.new_oid is None:
        return f"removed {name} {_short_oid(item.old_oid)}"
    return (
        f"updated {name} {_short_oid(item.old_oid)} -> "
        f"{_short_oid(item.new_oid)}"
    )


def _provider_lifecycle_hooks(
    layout: StateLayout,
    executable: str,
    runtime_environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
    *,
    facts: MicrosandboxInvocationFacts | None = None,
    session_provider: SessionProvider | None = None,
) -> MicrosandboxLifecycleHooks:
    def exec_autostop(isolated: object | None, labels: Mapping[str, object]) -> bool:
        if isinstance(isolated, _IsolatedLifecycle):
            manifest = isolated.state.manifest
            project = os.path.join(manifest.source_root, manifest.relative_cwd)
        else:
            project = labels.get(HOST_CWD_LABEL)
            if not isinstance(project, str) or not os.path.isabs(project):
                return False
        try:
            document = ConfigStore(
                project,
                home=runtime_environment.get("HOME"),
                xdg_config_home=_host_config_home(runtime_environment),
            ).load()
        except (OSError, ValueError) as error:
            raise InfrastructureFailure(
                f"Could not read sandbox lifecycle configuration: {error}",
                stream=OutputStream.STDERR,
            ) from error
        return _microsandbox_autostop(None, document)

    def lock_operation(callback, sandbox_name: str):
        try:
            return callback(layout, sandbox_name)
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise InfrastructureFailure(
                f"Sandbox lifecycle lock failed: {error}",
                stream=OutputStream.STDERR,
            ) from error

    def acquire_workload(sandbox_name: str) -> object:
        return lock_operation(acquire_workload_lease, sandbox_name)

    def acquire_admission(sandbox_name: str) -> object:
        return lock_operation(acquire_removal_admission, sandbox_name)

    def try_workload_exclusive(sandbox_name: str) -> object | None:
        return lock_operation(try_acquire_workload_exclusive, sandbox_name)

    def acquire_exclusive(sandbox_name: str) -> object:
        return lock_operation(acquire_workload_exclusive, sandbox_name)

    def pending(sandbox_name: str) -> bool:
        return bool(lock_operation(removal_is_pending, sandbox_name))

    def release(lock: object) -> None:
        try:
            lock.release()
        except (AttributeError, OSError, ValueError) as error:
            raise InfrastructureFailure(
                f"Sandbox lifecycle lock release failed: {error}",
                stream=OutputStream.STDERR,
            ) from error

    def load_isolated(
        sandbox_name: str, labels: Mapping[str, object]
    ) -> _IsolatedLifecycle | None:
        try:
            state = load_runtime_generation(
                layout, sandbox_name=sandbox_name, labels=labels
            )
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise InfrastructureFailure(
                f"Isolated Git state validation failed: {error}",
                stream=OutputStream.STDERR,
            ) from error
        if state is None:
            return None
        return _IsolatedLifecycle(
            state,
            GuestGitTransport(
                msb_executable=executable,
                sandbox_name=state.manifest.sandbox_name,
                guest_root=state.manifest.guest_root,
                home=runtime_environment["HOME"],
                msb_home=runtime_environment.get("MSB_HOME") or None,
            ),
        )

    def revalidate_isolated(
        sandbox_name: str, labels: Mapping[str, object]
    ) -> _IsolatedLifecycle | None:
        try:
            state = load_runtime_generation(
                layout, sandbox_name=sandbox_name, labels=labels
            )
        except MissingGenerationState:
            return None
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise InfrastructureFailure(
                f"Isolated Git state validation failed: {error}",
                stream=OutputStream.STDERR,
            ) from error
        if state is None:
            return None
        return _IsolatedLifecycle(
            state,
            GuestGitTransport(
                msb_executable=executable,
                sandbox_name=state.manifest.sandbox_name,
                guest_root=state.manifest.guest_root,
                home=runtime_environment["HOME"],
                msb_home=runtime_environment.get("MSB_HOME") or None,
            ),
        )

    @contextmanager
    def synchronization_lock(isolated: object):
        assert isinstance(isolated, _IsolatedLifecycle)
        try:
            with generation_sync_lock(isolated.state):
                yield
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise InfrastructureFailure(
                "Sandbox lifecycle synchronization lock failed.",
                stream=OutputStream.STDERR,
            ) from error

    def same_generation(left: object, right: object) -> bool:
        assert isinstance(left, _IsolatedLifecycle)
        assert isinstance(right, _IsolatedLifecycle)
        left_manifest = left.state.manifest
        right_manifest = right.state.manifest
        return (
            left_manifest.sandbox_name,
            left_manifest.identity,
            left_manifest.generation,
        ) == (
            right_manifest.sandbox_name,
            right_manifest.identity,
            right_manifest.generation,
        )

    def synchronize_locked(isolated: object) -> DirectSyncResult:
        assert isinstance(isolated, _IsolatedLifecycle)
        return _synchronize_isolated_locked(isolated)

    def synchronize_inbound_locked(
        isolated: object,
        operations: GuestSyncOperations,
    ) -> InboundSyncResult:
        assert isinstance(isolated, _IsolatedLifecycle)
        return _synchronize_host_heads(isolated, operations)

    def worktree_is_clean(isolated: object) -> bool:
        assert isinstance(isolated, _IsolatedLifecycle)
        return _isolated_worktree_is_clean(isolated)

    def run_hooks_locked(
        isolated: object,
        reason: str,
        writable_exposures: Sequence[str],
    ) -> SyncHooksOutcome:
        assert isinstance(isolated, _IsolatedLifecycle)
        manifest = isolated.state.manifest
        host_project = (
            manifest.source_root
            if manifest.relative_cwd == "."
            else os.path.join(
                manifest.source_root,
                *manifest.relative_cwd.split("/"),
            )
        )
        try:
            document = ConfigStore(
                host_project,
                home=runtime_environment.get("HOME"),
                xdg_config_home=_host_config_home(runtime_environment),
            ).load()
            if document.sync_hooks:
                reject_guest_writable_paths((executable,), writable_exposures)
            driver = (
                admit_microsandbox_sync_hook_driver(
                    executable=executable,
                    sandbox_name=manifest.sandbox_name,
                    environment=runtime_environment,
                    dependencies=dependencies,
                    facts=facts,
                )
                if document.sync_hooks
                else None
            )
            return run_sync_hooks(
                document.sync_hooks,
                reason=reason,
                host_project=host_project,
                guest_root=manifest.guest_root,
                host_environment=runtime_environment,
                writable_exposures=writable_exposures,
                driver=driver,
                hook_config_sources=document.sync_hook_sources,
            )
        except InfrastructureFailure as error:
            return SyncHooksOutcome(failure=error.message)
        except (OSError, ValueError) as error:
            return SyncHooksOutcome(failure=str(error))

    def report(sandbox_name: str, value: object) -> None:
        isolated = last_isolated[sandbox_name]
        assert isinstance(value, DirectSyncResult)
        _report_sync(sandbox_name, isolated, value)

    def report_explicit(
        sandbox_name: str, outcome: MicrosandboxSyncOutcome
    ) -> None:
        isolated = last_isolated[sandbox_name]
        _report_explicit_sync(sandbox_name, isolated, outcome)

    def report_explicit_failure(
        sandbox_name: str, error: InfrastructureFailure
    ) -> None:
        stream = (
            sys.stderr if error.stream is OutputStream.STDERR else sys.stdout
        )
        print(
            f"Git synchronization for "
            f"{sanitize_session_display(sandbox_name)}:\n"
            f"{_render_failure(error)}",
            file=stream,
        )

    def removed(isolated: object, value: object) -> None:
        assert isinstance(isolated, _IsolatedLifecycle)
        assert value is None or isinstance(value, DirectSyncResult)
        try:
            discard_generation(isolated.state, layout)
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise InfrastructureFailure(
                f"Sandbox was removed, but isolated state cleanup failed: {error}",
                stream=OutputStream.STDERR,
            ) from error

    def report_stale(sandbox_name: str, isolated: object) -> None:
        assert isinstance(isolated, _IsolatedLifecycle)
        print(f"# {_stale_snapshot_notice()}", file=sys.stderr)

    def session_inventory(sandbox_name: str) -> ReconciliationResult:
        assert session_provider is not None
        try:
            return session_provider.reconcile_sessions(sandbox_name)
        except SessionContractError as error:
            raise InfrastructureFailure(
                f"Detachable session reconciliation failed: {error}",
                stream=OutputStream.STDERR,
            ) from error

    def terminate_session(sandbox_name: str, session_id: SessionId):
        assert session_provider is not None
        try:
            return session_provider.terminate_session(sandbox_name, session_id)
        except SessionContractError as error:
            raise InfrastructureFailure(
                f"Detachable session termination failed: {error}",
                stream=OutputStream.STDERR,
            ) from error

    def load_session_context(
        sandbox_name: str, session_id: SessionId
    ) -> SessionHostContext | None:
        return lock_operation(
            lambda current_layout, current_name: load_session_host_context(
                current_layout, current_name, session_id.value
            ),
            sandbox_name,
        )

    def list_session_contexts(
        sandbox_name: str,
    ) -> tuple[tuple[SessionId, SessionHostContext], ...]:
        values = lock_operation(
            lambda current_layout, current_name: list_session_host_contexts(
                current_layout, current_name
            ),
            sandbox_name,
        )
        contexts: list[tuple[SessionId, SessionHostContext]] = []
        for session_id, context in values:
            try:
                normalized = SessionId(session_id)
            except SessionContractError:
                # Prototype session identities from an older contract are not
                # provider records and must not block current reconciliation.
                continue
            contexts.append((normalized, context))
        return tuple(contexts)

    def session_context_catalog_nonempty(sandbox_name: str) -> bool:
        return bool(
            lock_operation(session_context_catalog_is_nonempty, sandbox_name)
        )

    def session_reconciled(sandbox_name: str, session_id: SessionId) -> None:
        lock_operation(
            lambda current_layout, current_name: update_session_host_context(
                current_layout,
                current_name,
                session_id.value,
                reconciled=True,
            ),
            sandbox_name,
        )

    def session_autostopped(sandbox_name: str, session_id: SessionId) -> None:
        lock_operation(
            lambda current_layout, current_name: update_session_host_context(
                current_layout,
                current_name,
                session_id.value,
                reconciled=True,
                autostop_completed=True,
            ),
            sandbox_name,
        )

    def acknowledge_session(sandbox_name: str, session_id: SessionId) -> None:
        assert session_provider is not None
        try:
            session_provider.acknowledge_reconciled(sandbox_name, session_id)
        except SessionContractError as error:
            raise InfrastructureFailure(
                f"Detachable session acknowledgement failed: {error}",
                stream=OutputStream.STDERR,
            ) from error

    def retire_session_context(
        sandbox_name: str, session_id: SessionId
    ) -> None:
        lock_operation(
            lambda current_layout, current_name: discard_session_host_context(
                current_layout, current_name, session_id.value
            ),
            sandbox_name,
        )

    def report_session_pending(sandbox_name: str, detail: str) -> None:
        print(
            f"Detachable session reconciliation for '{sandbox_name}' is pending: "
            f"{detail}.",
            file=sys.stderr,
        )

    def clear_session_contexts(sandbox_name: str) -> None:
        lock_operation(discard_session_host_contexts, sandbox_name)

    last_isolated: dict[str, _IsolatedLifecycle] = {}

    def tracked_load(
        sandbox_name: str, labels: Mapping[str, object]
    ) -> _IsolatedLifecycle | None:
        isolated = load_isolated(sandbox_name, labels)
        if isolated is not None:
            last_isolated[sandbox_name] = isolated
        return isolated

    def tracked_revalidate(
        sandbox_name: str, labels: Mapping[str, object]
    ) -> _IsolatedLifecycle | None:
        isolated = revalidate_isolated(sandbox_name, labels)
        if isolated is not None:
            last_isolated[sandbox_name] = isolated
        return isolated

    return MicrosandboxLifecycleHooks(
        exec_autostop=exec_autostop,
        load_isolated=tracked_load,
        revalidate_isolated=tracked_revalidate,
        worktree_is_clean=worktree_is_clean,
        synchronization_lock=synchronization_lock,
        same_generation=same_generation,
        synchronize_locked=synchronize_locked,
        synchronize_inbound_locked=synchronize_inbound_locked,
        report_sync=report,
        report_explicit_sync=report_explicit,
        report_explicit_sync_failure=report_explicit_failure,
        report_stale_snapshot=report_stale,
        removed=removed,
        acquire_workload=acquire_workload,
        acquire_removal_admission=acquire_admission,
        try_acquire_workload_exclusive=try_workload_exclusive,
        acquire_workload_exclusive=acquire_exclusive,
        removal_is_pending=pending,
        release_lock=release,
        run_sync_hooks_locked=run_hooks_locked,
        session_inventory=(
            session_inventory if session_provider is not None else None
        ),
        terminate_session=(
            terminate_session if session_provider is not None else None
        ),
        load_session_context=(
            load_session_context if session_provider is not None else None
        ),
        list_session_contexts=(
            list_session_contexts if session_provider is not None else None
        ),
        session_context_catalog_nonempty=(
            session_context_catalog_nonempty
            if session_provider is not None
            else None
        ),
        mark_session_reconciled=(
            session_reconciled if session_provider is not None else None
        ),
        mark_session_autostopped=(
            session_autostopped if session_provider is not None else None
        ),
        acknowledge_session=(
            acknowledge_session if session_provider is not None else None
        ),
        retire_session_context=(
            retire_session_context if session_provider is not None else None
        ),
        report_session_pending=(
            report_session_pending if session_provider is not None else None
        ),
        clear_session_contexts=clear_session_contexts,
        ports_stopped=lambda sandbox_name, labels: cleanup_stopped_sandbox(
            sandbox_name,
            labels,
            environment=runtime_environment,
        ),
        ports_removed=lambda sandbox_name, labels: cleanup_removed_sandbox(
            sandbox_name,
            labels,
            environment=runtime_environment,
        ),
    )


def _provider_inventory_hooks(
    layout: StateLayout,
    executable: str,
    runtime_environment: Mapping[str, str],
    *,
    session_provider: SessionProvider | None = None,
) -> MicrosandboxInventoryHooks:
    def sessions(sandbox_name: str) -> int | None:
        leased = count_active_workloads(layout, sandbox_name)
        if leased is None or session_provider is None:
            return leased
        if not session_context_catalog_is_nonempty(layout, sandbox_name):
            return leased
        try:
            result = session_provider.reconcile_sessions(sandbox_name)
        except SessionContractError:
            return None
        if result.more_pending or any(
            item.state is ReconciliationState.UNCERTAIN
            for item in result.work_items
        ):
            return None
        return leased + sum(
            item.state is ReconciliationState.LIVE
            for item in result.work_items
        )

    return MicrosandboxInventoryHooks(
        sessions=sessions,
        dirty=lambda sandbox_name, status, labels: probe_sandbox_dirty(
            layout,
            sandbox_name=sandbox_name,
            status=status,
            labels=labels,
            msb_executable=executable,
            environment=runtime_environment,
        ),
    )


_SESSION_SYNC_METADATA = "libresbx.sync-required"
_SESSION_AUTOSTOP_METADATA = "libresbx.autostop"


def _default_session_application(
    layout: StateLayout,
    executable: str,
    runtime_environment: Mapping[str, str],
    *,
    facts: MicrosandboxInvocationFacts | None = None,
) -> tuple[SessionApplication, MicrosandboxLifecycleHooks]:
    provider = LocalDtachSessionProvider(
        MicrosandboxSessionTransport(executable, runtime_environment)
    )
    lifecycle_hooks = _provider_lifecycle_hooks(
        layout,
        executable,
        runtime_environment,
        facts=facts,
        session_provider=provider,
    )
    run = subprocess.run

    def reconcile(sandbox_name: str) -> ReconciliationResult:
        return _reconcile_detachable_sessions_with_recovery(
            sandbox_name,
            run=run,
            executable=executable,
            environment=runtime_environment,
            hooks=lifecycle_hooks,
            facts=facts,
        )

    def reconcile_scoped(
        sandbox_name: str, recovery: object | None
    ) -> ReconciliationResult:
        if not isinstance(recovery, _SessionRecoveryState):
            raise SessionContractError(
                "session reconciliation scope returned invalid recovery state"
            )
        return reconcile_detachable_sessions(
            sandbox_name,
            run=run,
            executable=executable,
            environment=runtime_environment,
            hooks=lifecycle_hooks,
            admission_held=True,
            recovery=recovery,
            facts=facts,
        )

    def session_scope(sandbox_name: str):
        return _session_inventory_runtime(
            sandbox_name,
            run=run,
            executable=executable,
            environment=runtime_environment,
            hooks=lifecycle_hooks,
            facts=facts,
        )

    def lifecycle_metadata(metadata: SessionMetadata) -> tuple[bool, bool]:
        sync_required = metadata.values.get(_SESSION_SYNC_METADATA)
        autostop = metadata.values.get(_SESSION_AUTOSTOP_METADATA)
        if sync_required not in {"true", "false"} or autostop not in {
            "true",
            "false",
        }:
            raise SessionContractError(
                "detachable session is missing trusted lifecycle context"
            )
        return sync_required == "true", autostop == "true"

    def register(
        sandbox_name: str,
        session_id: SessionId,
        metadata: SessionMetadata,
    ) -> None:
        sync_required, autostop = lifecycle_metadata(metadata)
        try:
            store_session_host_context(
                layout,
                sandbox_name,
                session_id.value,
                SessionHostContext(
                    sync_required=sync_required,
                    autostop=autostop,
                ),
            )
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise SessionContractError(
                f"could not retain detachable session host context: {error}"
            ) from error

    def begin_session_start(
        sandbox_name: str, metadata: SessionMetadata
    ) -> object:
        lifecycle_metadata(metadata)
        token = secrets.token_hex(16)
        try:
            store_session_start_intent(layout, sandbox_name, token)
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise SessionContractError(
                f"could not retain detachable session start intent: {error}"
            ) from error
        return token

    def discard_session_start(sandbox_name: str, intent: object) -> None:
        if not isinstance(intent, str):
            raise SessionContractError("detachable session start intent is invalid")
        try:
            discard_session_start_intent(layout, sandbox_name, intent)
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise SessionContractError(
                f"could not discard detachable session start intent: {error}"
            ) from error

    return (
        SessionApplication(
            lambda: session_sandbox_inventory(
                executable=executable,
                environment=runtime_environment,
                dependencies=None,
            ),
            provider,
            reconcile_sandbox=reconcile,
            register_session=register,
            begin_session_start=begin_session_start,
            discard_session_start=discard_session_start,
            session_scope=session_scope,
            scoped_reconcile_sandbox=reconcile_scoped,
        ),
        lifecycle_hooks,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    microsandbox_dependencies: MicrosandboxDependencies | None = None,
    session_application: SessionApplication | None = None,
) -> int:
    """Run the CLI; dependency injection is reserved for test fixtures."""

    if os.name == "nt" and argv is None:
        for stream in (sys.stdout, sys.stderr):
            if not stream.isatty() and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    arguments = sys.argv[1:] if argv is None else argv
    runtime_environment = os.environ if environment is None else environment
    if os.name == "nt" and not runtime_environment.get("HOME"):
        runtime_environment = dict(runtime_environment, HOME=runtime_environment.get("USERPROFILE", ""))
    try:
        try:
            route = classify_compatibility(
                arguments,
                environment=runtime_environment,
                interactive_terminal=(
                    sys.stdin.isatty() and sys.stdout.isatty()
                ),
            )
        except CompatibilityError as error:
            raise InfrastructureFailure(
                str(error), stream=OutputStream.STDERR
            ) from error

        if isinstance(route, HelpRequest):
            help_output = (
                HELP_TEXT
                if route.command is None
                else compatibility_help_text(route.command)
            )
            print(help_output, end="")
            return 0
        if isinstance(route, UpdateRequest):
            return check_for_update(runtime_environment, explicit=True) or 0
        if isinstance(route, VersionRequest):
            try:
                installed = version("libresbx")
            except PackageNotFoundError as error:
                raise InfrastructureFailure(
                    "LibreSBX package metadata is unavailable. Install LibreSBX to report its version.",
                    stream=OutputStream.STDERR,
                ) from error
            print(f"libresbx {installed}")
            return 0
        if isinstance(route, ProviderRequest):
            # Keep diagnostics, version output, and machine-readable output local.
            if (route.argv not in {("--version",), ("doctor",), ("--debug", "doctor")}
                    and (route.list_output is None or route.list_output.value == "table")
                    and not route.port_json):
                update_status = check_for_update(runtime_environment, arguments)
                if update_status is not None:
                    return update_status
            provider_command = (
                route.argv[1]
                if route.argv[:1] == ("--debug",)
                else route.argv[0]
            )
            if provider_command in {"sessions", "attach"}:
                effective_session_application = session_application
                if effective_session_application is None:
                    if microsandbox_dependencies is not None:
                        raise InfrastructureFailure(
                            "Detachable session capability is unavailable.",
                            stream=OutputStream.STDERR,
                        )
                    home = runtime_environment.get("HOME")
                    if not home:
                        raise InfrastructureFailure(
                            "HOME is required to locate Microsandbox.",
                            stream=OutputStream.STDERR,
                        )
                    executable = discover_microsandbox(
                        home=home,
                        environment=runtime_environment,
                        dependencies=microsandbox_dependencies,
                    )
                    try:
                        state_layout = StateLayout.from_environment(
                            runtime_environment
                        )
                    except GitWorkspaceError as error:
                        raise InfrastructureFailure(
                            f"Invalid isolated state location: {error}",
                            stream=OutputStream.STDERR,
                        ) from error
                    (
                        effective_session_application,
                        _session_lifecycle_hooks,
                    ) = _default_session_application(
                        state_layout,
                        executable,
                        runtime_environment,
                    )
                try:
                    if provider_command == "sessions":
                        records = effective_session_application.sessions(
                            route.selector or ".",
                            current_directory=os.getcwd(),
                        )
                        _emit_session_records(
                            records,
                            output=(
                                route.list_output.value
                                if route.list_output is not None
                                else "table"
                            ),
                        )
                        return 0
                    connection = effective_session_application.attach(
                        route.selector or "",
                        route.session_selector,
                        _terminal_spec(runtime_environment),
                        current_directory=os.getcwd(),
                    )
                    connection_outcome = connection.wait()
                    if connection_outcome.exit is not None:
                        effective_session_application.reconcile(
                            route.selector or "",
                            current_directory=os.getcwd(),
                        )
                        return _emit_components(
                            outcome=connection_outcome.exit.outcome
                        )
                    if connection_outcome.uncertainty is not None:
                        raise InfrastructureFailure(
                            "Terminal connection ended without a confirmed "
                            "detach or workload exit.",
                            stream=OutputStream.STDERR,
                        )
                    return 0
                except SessionContractError as error:
                    raise InfrastructureFailure(
                        str(error), stream=OutputStream.STDERR
                    ) from error
            if provider_command == "ports" and route.selector == "/":
                raise InfrastructureFailure(
                    "ports requires one sandbox; '/' is not valid",
                    stream=OutputStream.STDERR,
                )
            home = runtime_environment.get("HOME")
            if not home:
                raise InfrastructureFailure(
                    "HOME is required to locate Microsandbox.",
                    stream=OutputStream.STDERR,
                )
            safe_sync_provider = provider_command == "sync"
            executable = discover_microsandbox(
                home=home,
                environment=runtime_environment,
                dependencies=microsandbox_dependencies,
                probe_version=route.argv != ("--version",),
                safe_sync_provider=safe_sync_provider,
            )
            if provider_command == "ports":
                port_run = (
                    microsandbox_dependencies.run
                    if microsandbox_dependencies is not None
                    else subprocess.run
                )
                port_dependencies = PortRuntimeDependencies(
                    run=port_run,
                    resolve_sandbox=lambda selector, current_directory: (
                        resolve_port_sandbox(
                            selector,
                            run=port_run,
                            executable=executable,
                            environment=runtime_environment,
                            current_directory=current_directory,
                        )
                    ),
                )
                return execute_ports_command(
                    PortCommand(
                        route.selector,
                        publish=route.port_publish,
                        unpublish=route.port_unpublish,
                        json_output=route.port_json,
                    ),
                    executable=executable,
                    environment=runtime_environment,
                    current_directory=os.getcwd(),
                    dependencies=port_dependencies,
                )
            lifecycle_hooks = None
            inventory_hooks = None
            effective_session_application = session_application
            if provider_command in {"list", "exec", "sync", "stop", "rm"}:
                try:
                    state_layout = StateLayout.from_environment(runtime_environment)
                except GitWorkspaceError as error:
                    raise InfrastructureFailure(
                        f"Invalid isolated state location: {error}",
                        stream=OutputStream.STDERR,
                    ) from error
                if (
                    effective_session_application is None
                    and microsandbox_dependencies is None
                ):
                    (
                        effective_session_application,
                        lifecycle_hooks,
                    ) = _default_session_application(
                        state_layout,
                        executable,
                        runtime_environment,
                    )
                else:
                    lifecycle_hooks = _provider_lifecycle_hooks(
                        state_layout,
                        executable,
                        runtime_environment,
                        microsandbox_dependencies,
                        session_provider=(
                            effective_session_application.provider
                            if effective_session_application is not None
                            else None
                        ),
                    )
            if provider_command == "list":
                inventory_hooks = _provider_inventory_hooks(
                    state_layout,
                    executable,
                    runtime_environment,
                    session_provider=(
                        effective_session_application.provider
                        if effective_session_application is not None
                        else None
                    ),
                )
            if provider_command in {"exec", "sync", "stop", "rm"}:
                assert lifecycle_hooks is not None
            if route.detachable:
                if (
                    provider_command != "exec"
                    or effective_session_application is None
                    or lifecycle_hooks is None
                    or route.selector is None
                ):
                    raise InfrastructureFailure(
                        "Detachable terminal execution requires a configured "
                        "session provider.",
                        stream=OutputStream.STDERR,
                    )
                try:
                    sandbox_name, connection = start_provider_detachable_session(
                        route.argv,
                        selector=route.selector,
                        terminal=_terminal_spec(runtime_environment),
                        application=effective_session_application,
                        executable=executable,
                        environment=runtime_environment,
                        dependencies=microsandbox_dependencies,
                        hooks=lifecycle_hooks,
                        autostop_override=route.autostop,
                    )
                except SessionContractError as error:
                    raise InfrastructureFailure(
                        f"Cannot start detachable session: {error}.",
                        stream=OutputStream.STDERR,
                    ) from error
                connection_outcome = connection.wait()
                if connection_outcome.exit is not None:
                    reconcile_detachable_sessions(
                        sandbox_name,
                        run=(
                            microsandbox_dependencies
                            or MicrosandboxDependencies()
                        ).run,
                        executable=executable,
                        environment=runtime_environment,
                        hooks=lifecycle_hooks,
                    )
                    return _emit_components(
                        outcome=connection_outcome.exit.outcome
                    )
                if connection_outcome.uncertainty is not None:
                    raise InfrastructureFailure(
                        "Terminal connection ended without a confirmed detach or "
                        "workload exit.",
                        stream=OutputStream.STDERR,
                    )
                return 0
            outcome = execute_provider_command(
                route.argv,
                executable=executable,
                inspect_target=route.inspect_target,
                selector=route.selector,
                selector_all=route.selector_all,
                selector_force=route.selector_force,
                selector_optional=route.selector_optional,
                sync_fetch=route.sync_fetch,
                sync_push=route.sync_push,
                current_directory=(
                    os.getcwd()
                    if provider_command == "exec"
                    else None
                ),
                sandbox_endpoint_index=route.sandbox_endpoint_index,
                environment=runtime_environment,
                dependencies=microsandbox_dependencies,
                lifecycle_hooks=lifecycle_hooks,
                inventory_hooks=inventory_hooks,
                list_output=route.list_output,
                safe_sync_provider=safe_sync_provider,
                exec_autostop_override=route.autostop,
            )
            return _emit_components(outcome=outcome)

        assert isinstance(route, ManagedRequest)
        try:
            route = resolve_workspace(route, outer_cwd=os.getcwd())
        except CompatibilityError as error:
            raise InfrastructureFailure(
                str(error), stream=OutputStream.STDERR
            ) from error
        arguments = route.argv
        try:
            options, command = parse_args(arguments)
        except _HelpRequested:
            print(HELP_TEXT, end="")
            return 0

        if not options.dry_run and not options.save:
            update_status = check_for_update(runtime_environment, sys.argv[1:] if argv is None else argv)
            if update_status is not None:
                return update_status

        cwd = route.workspace or os.getcwd()
        directory_workspace = False
        if route.workspace is None and command:
            directory_route = resolve_workspace(
                ManagedRequest((), workspace=command[0]),
                outer_cwd=cwd,
                optional=True,
            )
            if directory_route.workspace is not None:
                cwd = directory_route.workspace
                command = command[1:]
                directory_workspace = True
        try:
            store = ConfigStore(
                cwd,
                home=runtime_environment.get("HOME"),
                xdg_config_home=_host_config_home(runtime_environment),
            )
        except ValueError as error:
            raise InfrastructureFailure(
                f"Invalid configuration location: {error}",
                stream=OutputStream.STDERR,
            ) from error
        document = store.load()
        requested_docker_mode = (
            options.docker if options.docker is not None else document.docker
        )
        if (
            _configured_vnc(options, document)
            and requested_docker_mode in {"auto", "on"}
        ):
            print(
                "warning: VNC mode takes precedence over the explicit Docker "
                "mode; no Docker volume will be prepared. Docker can be installed "
                "inside the sandbox if needed.",
                file=sys.stderr,
            )
        template_selector = (
            options.template if options.template is not None else document.template
        )
        if options.save:
            if options.nested_virt:
                raise InfrastructureFailure(
                    "--nested is invocation-only and cannot be combined with --save."
                )
            if options.name is not None or options.new or options.detachable:
                option = (
                    "--name"
                    if options.name is not None
                    else "--new"
                    if options.new
                    else "--detachable"
                )
                raise InfrastructureFailure(
                    f"{option} is invocation-only and cannot be combined with --save.",
                    stream=OutputStream.STDERR,
                )
            if options.no_git_isolation:
                raise InfrastructureFailure(
                    "--disable-git-isolation is invocation-only and cannot be combined "
                    "with --save.",
                    stream=OutputStream.STDERR,
                )
            if options.disable_credential_isolation:
                raise InfrastructureFailure(
                    "--disable-credential-isolation is invocation-only and "
                    "cannot be combined with --save.",
                    stream=OutputStream.STDERR,
                )
            path = store.amend(
                ConfigAmendment(
                    net=options.net,
                    binds=options.binds,
                    ro_binds=options.ro_binds,
                    cpus=options.cpus,
                    memory=options.memory,
                    root_size=options.root_size,
                    docker=options.docker,
                    docker_size=options.docker_size,
                    vnc=options.vnc,
                    environment=options.environment,
                    template=options.template,
                    autostop=options.autostop,
                    refresh=options.refresh,
                    git_seed_mode=options.git_seed_mode,
                )
            )
            print(f"Wrote {path}")
            return 0

        if not command and options.template is None and not directory_workspace:
            raise InfrastructureFailure(
                NO_ARGUMENTS_TEXT.rstrip()
            )

        execution_request = command
        effective_refresh = _configured_refresh(options, document)

        def resolve_execution(
            *, calculate_digest: bool, publish_cache: bool
        ) -> tuple[
            ResolvedTemplate | None,
            str | None,
            tuple[str, ...],
            str | None,
            str | None,
        ]:
            values = _resolve_execution(
                execution_request,
                template_selector=template_selector,
                store=store,
                cwd=cwd,
                home=runtime_environment.get("HOME"),
                xdg_config_home=_host_config_home(runtime_environment),
                xdg_cache_home=runtime_environment.get("XDG_CACHE_HOME"),
                builtin_docker=(
                    _effective_docker_mode(options, document) != "off"
                ),
                builtin_vnc=_configured_vnc(options, document),
                calculate_digest=calculate_digest,
                publish_cache=publish_cache,
            )
            if directory_workspace and not values[2]:
                return (
                    values[0],
                    values[1],
                    _interactive_shell_command(runtime_environment.get("SHELL")),
                    values[3],
                    values[4],
                )
            return values

        calculate_digest = options.dry_run or options.new or effective_refresh
        (
            resolved_template,
            image_override,
            resolved_command,
            agent,
            resolved_selector,
        ) = resolve_execution(
            calculate_digest=calculate_digest,
            publish_cache=not options.dry_run,
        )
        if _configured_vnc(options, document) and (
            resolved_template is None
            or not resolved_template.published_tcp_ports
        ):
            raise InfrastructureFailure(
                "--vnc requires the built-in Claude or Codex template.",
                stream=OutputStream.STDERR,
            )
        # Keep bare `sbx codex` and explicit `sbx -t codex` computing the same
        # reuse identity for the same effective template selection. Do not
        # feed this back into `template_selector` itself: `resolve_execution`
        # closes over it, and a later lazy re-resolution (materialize_execution)
        # must keep taking the same bare-positional-argument branch it took
        # here, or the stripped command argv gets recomposed incorrectly.
        effective_template_selector = (
            resolved_selector if resolved_selector is not None else template_selector
        )
        session_command = _requested_session_command(
            command,
            resolved_command,
            template_selector=effective_template_selector,
            agent=agent,
        )
        return _run_microsandbox(
            cwd,
            resolved_command,
            session_command,
            options,
            document,
            effective_template_selector,
            resolved_template,
            image_override,
            agent,
            runtime_environment,
            microsandbox_dependencies,
            session_application,
            store=store,
            directory_selector=directory_workspace,
            materialize_execution=(
                None
                if calculate_digest
                else lambda: resolve_execution(
                    calculate_digest=True,
                    publish_cache=True,
                )[:4]
            ),
        )
    except InfrastructureFailure as error:
        return _write_failure(error)
    except SessionContractError as error:
        return _write_failure(InfrastructureFailure(str(error), stream=OutputStream.STDERR))


def _lookup_named_template(
    name: str,
    *,
    store: ConfigStore,
    cwd: str,
    home: str,
    xdg_config_home: str | None,
    xdg_cache_home: str | None = None,
    builtin_docker: bool = True,
    builtin_vnc: bool = False,
    calculate_digest: bool = True,
    publish_cache: bool = True,
) -> ResolvedTemplate | None:
    """Try the project-local template, then the global one, then built-ins."""

    project_selector = os.path.join(store.project_dir, "templates", name)
    for selector in (project_selector, name):
        try:
            found = template_exists(
                selector, cwd=cwd, home=home, xdg_config_home=xdg_config_home
            )
        except InfrastructureFailure:
            continue
        if found:
            template = resolve_template(
                selector,
                cwd=cwd,
                home=home,
                xdg_config_home=xdg_config_home,
                xdg_cache_home=xdg_cache_home,
                project_template_directory=os.path.join(
                    store.project_dir, "templates"
                ),
                calculate_digest=calculate_digest,
                publish_cache=publish_cache,
            )
            if template.image is None:
                base = builtin_template(
                    name,
                    home=home,
                    docker=builtin_docker,
                    vnc=builtin_vnc,
                    xdg_config_home=xdg_config_home,
                    xdg_cache_home=xdg_cache_home,
                    calculate_digest=calculate_digest,
                    publish_cache=publish_cache,
                )
                if base is not None and base.image is not None:
                    template = overlay_builtin_template(
                        name,
                        template,
                        home=home,
                        docker=builtin_docker,
                        vnc=builtin_vnc,
                        xdg_config_home=xdg_config_home,
                        xdg_cache_home=xdg_cache_home,
                        calculate_digest=calculate_digest,
                        publish_cache=publish_cache,
                    )
            return template
    return builtin_template(
        name,
        home=home,
        docker=builtin_docker,
        vnc=builtin_vnc,
        xdg_config_home=xdg_config_home,
        xdg_cache_home=xdg_cache_home,
        calculate_digest=calculate_digest,
        publish_cache=publish_cache,
    )


def _resolve_execution(
    command: tuple[str, ...],
    *,
    template_selector: str | None,
    store: ConfigStore,
    cwd: str,
    home: str | None,
    xdg_config_home: str | None,
    xdg_cache_home: str | None = None,
    builtin_docker: bool = True,
    builtin_vnc: bool = False,
    calculate_digest: bool = True,
    publish_cache: bool = True,
) -> tuple[
    ResolvedTemplate | None, str | None, tuple[str, ...], str | None, str | None
]:
    """Resolve (template, image override, argv, agent, selector) for the KVM path.

    The returned selector is the effective template selector this call used
    to resolve the template, including one implied by a bare positional
    argument (e.g. ``codex``) — so the caller can feed it back into identity
    computation and match what an equivalent explicit ``-t`` selection would
    produce.
    """

    explicit_command = False

    def _compose_runtime_command(
        template: ResolvedTemplate,
        override: tuple[str, ...],
        *,
        append_builtin_command: bool = False,
    ) -> tuple[str, ...]:
        if override:
            if template.entrypoint is not None:
                return template.entrypoint + override
            if append_builtin_command and template.command is not None:
                if template.builtin_agent == "opencode" and override[0] in {"run", "mini"}:
                    prefix = tuple(value for value in template.command if value != "--auto")
                    return (*prefix, override[0], "--auto", *override[1:])
                return template.command + override
            return override
        if template.entrypoint is not None and template.command is not None:
            return template.entrypoint + template.command
        if template.entrypoint is not None:
            return template.entrypoint
        if template.command is not None:
            return template.command
        return ()

    if command and command[0] == "run":
        command = command[1:]
        if command[:1] == ("--",):
            explicit_command = True
            command = command[1:]
        if not command and template_selector is None:
            raise InfrastructureFailure(
                "'run' requires a command.", stream=OutputStream.STDERR
            )

    if template_selector is not None:
        template = None
        if not template_selector.startswith("docker/") and home is not None:
            template = _lookup_named_template(
                template_selector,
                store=store,
                cwd=cwd,
                home=home,
                xdg_config_home=xdg_config_home,
                xdg_cache_home=xdg_cache_home,
                builtin_docker=builtin_docker,
                builtin_vnc=builtin_vnc,
                calculate_digest=calculate_digest,
                publish_cache=publish_cache,
            )
        elif home is None:
            raise InfrastructureFailure(
                "HOME is required to resolve an environment template.",
                stream=OutputStream.STDERR,
            )
        image_override = None if template is not None else template_selector
        agent = (
            template_selector
            if template is not None
            and template_selector in BUILTIN_TEMPLATE_ENTRYPOINTS
            else None
        )
        if template is not None:
            return (
                template,
                image_override,
                _compose_runtime_command(template, command),
                agent,
                template_selector,
            )
        return template, image_override, command, agent, template_selector

    if command:
        token, *rest = command
    else:
        token, rest = "", []
    if not explicit_command and token and "/" not in token and home is not None:
        found = _lookup_named_template(
            token,
            store=store,
            cwd=cwd,
            home=home,
            xdg_config_home=xdg_config_home,
            xdg_cache_home=xdg_cache_home,
            builtin_docker=builtin_docker,
            builtin_vnc=builtin_vnc,
            calculate_digest=calculate_digest,
            publish_cache=publish_cache,
        )
        if found is not None:
            agent = token if token in BUILTIN_TEMPLATE_ENTRYPOINTS else None
            if found.command is not None or found.entrypoint is not None:
                permissive = (
                    {
                        "codex": {
                            "--yolo",
                            "--dangerously-bypass-approvals-and-sandbox",
                        },
                        "claude": {"--dangerously-skip-permissions"},
                        "opencode": {"--auto"},
                    }[agent]
                    if agent is not None
                    else set()
                )
                defaults = (
                    found.entrypoint
                    if found.entrypoint is not None
                    else tuple(found.command or ())
                )
                if permissive.intersection(defaults):
                    separator = rest.index("--") if "--" in rest else len(rest)
                    rest = [
                        argument
                        for index, argument in enumerate(rest)
                        if index >= separator or argument not in permissive
                    ]
            command_suffix = _compose_runtime_command(
                found, tuple(rest), append_builtin_command=True
            )
            return found, None, command_suffix, agent, token

    if home is not None:
        default_selector = _automatic_template_selector(
            store=store,
            cwd=cwd,
            home=home,
            xdg_config_home=xdg_config_home,
        )
        if default_selector is not None:
            default_template = resolve_template(
                default_selector,
                cwd=cwd,
                home=home,
                xdg_config_home=xdg_config_home,
                xdg_cache_home=xdg_cache_home,
                project_template_directory=os.path.join(
                    store.project_dir, "templates"
                ),
                calculate_digest=calculate_digest,
                publish_cache=publish_cache,
            )
            resolved = (
                command if explicit_command else _compose_runtime_command(default_template, command)
            )
            return default_template, None, resolved, None, None

    return None, None, command, None, None


def _interactive_shell_command(host_shell: str | None) -> tuple[str, ...]:
    """Select the familiar host shell when the guest image provides it."""

    candidates = tuple(
        dict.fromkeys(
            shell for shell in (host_shell, "/bin/bash", "/bin/sh") if shell
        )
    )
    return (
        "/bin/sh",
        "-c",
        'for shell do '
        'if command -v "$shell" >/dev/null 2>&1; then exec "$shell"; fi; '
        "done; "
        'echo "libresbx: no usable shell found" >&2; exit 127',
        "libresbx-shell",
        *candidates,
    )


if __name__ == "__main__":
    sys.exit(main())
