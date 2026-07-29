#!/usr/bin/env python3
"""LibreSBX command-line composition."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from .config import (
    ConfigAmendment,
    ConfigDocument,
    ConfigStore,
    encode_project_path,
    validate_template_selector_text,
)
from .errors import InfrastructureFailure, OutputStream
from .environment_templates import (
    BUILTIN_TEMPLATE_ENTRYPOINTS,
    ResolvedTemplate,
    builtin_template,
    overlay_builtin_template,
    resolve_template,
    template_exists,
)
from .git_return import (
    DirectSyncRef,
    DirectSyncResult,
    GenerationState,
    GuestSyncOperations,
    GuestGitTransport,
    GitWorkspaceError,
    GitSyncFailure,
    MissingGenerationState,
    SyncLimits,
    InboundSyncResult,
    StateLayout,
    WorkspacePolicy,
    acquire_removal_admission,
    acquire_workload_exclusive,
    acquire_workload_lease,
    count_active_workloads,
    create_generation,
    discard_generation,
    encode_direct_sync_ref,
    guest_worktree_is_clean,
    initialize_state_layout,
    load_generation,
    load_runtime_generation,
    plan_workspace,
    probe_sandbox_dirty,
    recover_stale_generation,
    generation_sync_lock,
    removal_is_pending,
    synchronize_generation_locked,
    synchronize_host_heads_locked,
    try_acquire_workload_exclusive,
    validate_guest_repository_copy,
)
from .host_agents import resolve_host_agent
from .models import CommandOutcome, SyncHooksOutcome
from .microsandbox_backend import (
    MicrosandboxDependencies,
    MicrosandboxInventoryHooks,
    MicrosandboxLifecycleHooks,
    MicrosandboxLifecycleSyncFailure,
    MicrosandboxPlan,
    MicrosandboxSession,
    MicrosandboxSyncOutcome,
    MicrosandboxWorkspaceHooks,
    SyncDirectionState,
    SyncRuntimeState,
    admit_microsandbox_sync_hook_driver,
    discover_microsandbox,
    execute_provider_command,
    fresh_microsandbox_plan,
    format_dry_run as format_microsandbox_dry_run,
    resolve_host_git_identity,
    select_microsandbox_plan,
)
from .sbx_compat import (
    CompatibilityError,
    HelpRequest,
    ManagedRequest,
    ProviderRequest,
    TOP_LEVEL_HELP,
    classify as classify_compatibility,
    help_text as compatibility_help_text,
    resolve_workspace,
)
from .synchronization import run_sync_hooks


USAGE_TEXT = """\
Usage: sbx [OPTIONS] [DIRECTORY] [COMMAND [ARG...]]
"""


HELP_TEXT = USAGE_TEXT + """\

Run coding agents and commands in Microsandbox microVMs.
The project directory is writable; network is allowed unless --no-net is set.

""" + TOP_LEVEL_HELP + """
Run options:
  --no-net                          Block network access
  -b, --bind PATH                   Bind PATH read-write
  -r, --ro-bind PATH                Bind or copy PATH read-only
  -c, --cpus COUNT                  Set virtual CPUs
  -m, --memory SIZE                 Set memory
  -a, --autostop / -k, --keepalive  Stop or keep after each session
  -g, --git-seed-mode MODE          Use fast (default) or hardened Git seed creation
  -e, --env NAME=VALUE              Forward an environment variable
  -t, --template SELECTOR           Apply an environment template
  -s, --save                        Save supplied run options, then exit

Invocation-only options:
  --name SELECTOR                   Select a sandbox for this managed run
  --force                           With --name, use its stored workspace mode
  --new                             Always create a distinct fresh sandbox
  --disable-git-isolation           Live-mount the host Git worktree instead of isolating it
  --disable-credential-isolation    Live-mount Codex/Claude credentials
  -v, --verbose                     Show template preparation progress
  -d, --dry-run                     Preview without acquiring resources
  -h, --help                        Show this help

Examples:
  sbx codex                       Run Codex in the current directory
  sbx -t codex /bin/bash          Open an interactive shell in the Codex sandbox
  sbx path/to/project codex       Run Codex in path/to/project
  sbx path/to/project             Open a shell in path/to/project
  sbx --no-net run codex          Put run options before an explicit 'run'
  sbx --cpus 4 --save             Save a run option without starting a sandbox
Lifecycle: CLI > project config > global config > default keepalive; global file ~/.config/libresbx/config.
"""


NO_ARGUMENTS_TEXT = USAGE_TEXT + """\

Quick start:
  cd path/to/project
  sbx codex    # or: sbx claude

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
    name: str | None = None
    force: bool = False
    new: bool = False
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    verbose: bool = False
    no_git_isolation: bool = False
    disable_credential_isolation: bool = False
    autostop: bool | None = None
    git_seed_mode: str | None = None


class _HelpRequested(Exception):
    pass


@dataclass(frozen=True)
class _IsolatedLifecycle:
    state: GenerationState
    transport: GuestGitTransport


def parse_args(argv: Sequence[str]) -> tuple[ParsedOptions, tuple[str, ...]]:
    """Parse the established flag grammar without performing runtime work."""

    net: bool | None = None
    save = False
    dry_run = False
    binds: list[str] = []
    ro_binds: list[str] = []
    cpus: str | None = None
    memory: str | None = None
    name: str | None = None
    force = False
    new = False
    environment: list[tuple[str, str]] = []
    template: str | None = None
    verbose = False
    no_git_isolation = False
    disable_credential_isolation = False
    autostop: bool | None = None
    git_seed_mode: str | None = None
    rest = list(argv)

    while rest and rest[0].startswith("-"):
        argument = rest.pop(0)
        if argument in ("--help", "-h"):
            raise _HelpRequested
        elif argument in ("--verbose", "-v"):
            verbose = True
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
        elif argument in ("--dry-run", "-d"):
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
        elif argument == "--new":
            new = True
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

    return (
        ParsedOptions(
            net=net,
            save=save,
            dry_run=dry_run,
            binds=tuple(binds),
            ro_binds=tuple(ro_binds),
            cpus=cpus,
            memory=memory,
            name=name,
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
    options: ParsedOptions, document: ConfigDocument
) -> bool:
    if options.autostop is not None:
        return options.autostop
    return document.autostop if document.autostop is not None else False


def _configured_git_seed_mode(
    options: ParsedOptions, document: ConfigDocument
) -> str:
    return options.git_seed_mode or document.git_seed_mode or "fast"


def _write_verbose_progress(message: str) -> None:
    """Render backend progress as a comment, apart from command output."""

    print(f"# {message.removeprefix('# ')}", file=sys.stderr, flush=True)
    if message.startswith("Executing command in Microsandbox"):
        print(file=sys.stderr, flush=True)


def _write_failure(error: InfrastructureFailure) -> int:
    stream = sys.stderr if error.stream is OutputStream.STDERR else sys.stdout
    message = (
        _render_lifecycle_sync_failure(error)
        if isinstance(error, MicrosandboxLifecycleSyncFailure)
        else error.message
    )
    print(message, file=stream)
    return error.exit_code


def _render_lifecycle_sync_failure(
    failure: MicrosandboxLifecycleSyncFailure,
) -> str:
    """Render ordered hook/restoration facts only at the CLI boundary."""

    context: list[str] = []
    hook_outcome = failure.hook_outcome
    if hook_outcome is not None and hook_outcome.failure is not None:
        state = (
            "Synchronization hook effects may have been retained."
            if hook_outcome.host_may_have_changed
            else "No synchronization hook was started."
        )
        context.append(
            f"Synchronization hook failed: {hook_outcome.failure}. {state}"
        )
    else:
        if failure.primary_safe_message is not None:
            context.append(failure.primary_safe_message)

    if failure.runtime_restored:
        consequence = (
            f"Managed {failure.command} failed before the requested operation "
            "was attempted. Isolated state was preserved and the original "
            "sandbox runtime state was retained or restored; repair the failure "
            "and retry."
        )
    else:
        consequence = (
            f"Managed {failure.command} failed before the requested operation "
            "was attempted. Isolated state was preserved, but the sandbox "
            "runtime state could not be restored; inspect the sandbox, repair "
            "the failure, and retry."
        )
    return "\n".join((*context, consequence))


def _emit_components(
    *,
    outcome: CommandOutcome | None = None,
    presentation: str | None = None,
    notices: tuple[str, ...] = (),
) -> int:
    for notice in notices:
        print(notice, file=sys.stderr)
    if presentation is not None:
        print(presentation)
        return 0

    assert outcome is not None
    if outcome.signal is None:
        assert outcome.exit_code is not None
        return outcome.exit_code

    received = outcome.signal
    if received not in {signal.SIGKILL, signal.SIGSTOP}:
        signal.signal(received, signal.SIG_DFL)
    os.kill(os.getpid(), received)
    return 128 + received  # pragma: no cover - os.kill terminates the process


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


def _run_microsandbox(
    cwd: str,
    command: tuple[str, ...],
    options: ParsedOptions,
    document: ConfigDocument,
    template_selector: str | None,
    resolved_template: ResolvedTemplate | None,
    image_override: str | None,
    agent: str | None,
    runtime_environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None,
) -> int:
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
    fallback_template: ResolvedTemplate | None = None
    agent_payload = None
    if (
        resolved_template is not None
        and resolved_template.builtin_agent is not None
    ):
        agent_payload = resolve_host_agent(
            resolved_template.builtin_agent,
            environment=runtime_environment,
            dependencies=(
                dependencies.host_agents if dependencies is not None else None
            ),
        )
        fallback_run = resolved_template.agent_fallback_run
        if fallback_run is None:
            raise InfrastructureFailure(
                "Invalid built-in agent fallback preparation.",
                stream=OutputStream.STDERR,
            )
        network_template = replace(
            resolved_template,
            runs=(fallback_run, *resolved_template.runs),
        )
        if agent_payload is not None:
            fallback_template = network_template
        else:
            resolved_template = network_template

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

        def build(template, payload=None):
            return MicrosandboxPlan.build(
                cwd,
                command,
                binds=(*options.binds, *document.binds),
                ro_binds=(*options.ro_binds, *document.ro_binds),
                network=_microsandbox_network(options, document),
                cpus=options.cpus if options.cpus is not None else document.cpus,
                memory=options.memory if options.memory is not None else document.memory,
                environment=(
                    *(template.environment if template else ()),
                    *document.environment,
                    *options.environment,
                ),
                hidden_paths=(),
                host_environment=runtime_environment,
                tty=sys.stdin.isatty(),
                image=image_override,
                template=template,
                template_selector=template_selector,
                agent=agent,
                agent_payload=payload,
                git_identity=git_identity,
                workspace_policy=workspace_policy,
                state_layout=state_layout,
                disable_credential_isolation=(
                    options.disable_credential_isolation
                ),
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

    if options.new:
        original_name = plan.sandbox_name
        plan = fresh_microsandbox_plan(
            plan,
            nonce="preview" if options.dry_run else None,
        )
        if fallback_plan is not None:
            nonce = plan.sandbox_name[len(original_name) + 1 :]
            fallback_plan = fresh_microsandbox_plan(fallback_plan, nonce=nonce)

    executable = discover_microsandbox(
        home=home,
        environment=msb_environment,
        dependencies=dependencies,
        probe_version=not options.dry_run,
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

    if not options.new:
        plan, _ = select_microsandbox_plan(
            plan,
            selector=options.name,
            force_workspace_mode=options.force,
            executable=executable,
            environment=msb_environment,
            dependencies=dependencies,
        )
        selected_policy = getattr(plan, "workspace_policy", workspace_policy)
        if selected_policy is not workspace_policy:
            workspace_policy = selected_policy
            assert workspace_policy is not None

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
    lifecycle_hooks = _provider_lifecycle_hooks(
        state_layout, executable, runtime_environment
    )

    session = MicrosandboxSession(
        plan,
        executable=executable,
        host_environment=msb_environment,
        progress=_write_verbose_progress if options.verbose else None,
        progress_interval=None if sys.stderr.isatty() else 10.0,
        verbose=options.verbose,
        dependencies=dependencies,
        workspace_hooks=hooks,
        fallback_plan=fallback_plan,
        fallback_workspace_hooks=fallback_hooks,
        lifecycle_hooks=lifecycle_hooks,
    )
    if workspace_policy.warning:
        print(f"# {workspace_policy.warning}", file=sys.stderr, flush=True)
    if options.disable_credential_isolation:
        print(
            f"# {_direct_auth_warning(plan.agent)}",
            file=sys.stderr,
            flush=True,
        )
    try:
        outcome = session.execute()
        plan = getattr(session, "plan", plan)
        if getattr(session, "removal_is_pending", lambda: False)():
            print(
                f"Sandbox '{plan.sandbox_name}' workload ended while removal was "
                "pending; LibreSBX will not remove it without a successful final "
                "Git synchronization.",
                file=sys.stderr,
            )
        sync_failure: InfrastructureFailure | None = None
        if active_state:
            try:
                session.synchronize_after_workload()
            except InfrastructureFailure as error:
                sync_failure = error
                if not _outcome_succeeded(outcome):
                    print(
                        f"Git synchronization also failed after workload failure: "
                        f"{error.message}",
                        file=sys.stderr,
                    )
        if _microsandbox_autostop(options, document):
            try:
                session.stop()
            except InfrastructureFailure as error:
                context = [error.message]
                if not _outcome_succeeded(outcome):
                    workload_status = (
                        f"signal {outcome.signal}"
                        if outcome.signal is not None
                        else f"status {outcome.exit_code}"
                    )
                    context.append(f"Workload exited with {workload_status}.")
                if sync_failure is not None:
                    context.append(
                        f"Git synchronization also failed: {sync_failure.message}"
                    )
                raise InfrastructureFailure(
                    "\n".join(context), stream=OutputStream.STDERR
                ) from error
        else:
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
        if not policy.isolated:
            return ()
        initialize_state_layout(layout)
        recover_stale_generation(
            layout,
            sandbox_name=plan.sandbox_name,
            identity=plan.identity,
            policy=policy,
            runtime_labels=runtime_labels,
        )
        state = create_generation(
            layout,
            sandbox_name=plan.sandbox_name,
            identity=plan.identity,
            policy=policy,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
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
            "guest gets read/write/refresh authority over host "
            "~/.claude/.credentials.json. Surviving guest processes retain "
            "that authority for the sandbox mount lifetime, until the sandbox "
            "is stopped or removed."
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

    if outcome.outbound is SyncDirectionState.COMPLETED:
        if (
            outcome.outbound_result is not None
            and outcome.outbound_result.changed
        ):
            lines.append(
                "Guest branches published to sandbox-owned host "
                f"{host_destination}."
            )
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

    if outcome.inbound is SyncDirectionState.COMPLETED:
        if (
            outcome.inbound_result is not None
            and outcome.inbound_result.changed
        ):
            lines.append("Host branches imported into guest host/*.")
    elif outcome.inbound is SyncDirectionState.SKIPPED:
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
    if not outcome.hook_outcome.succeeded:
        state = (
            "Synchronization hook effects may have been retained."
            if outcome.hook_outcome.host_may_have_changed
            else "No synchronization hook was started."
        )
        lines.append(
            f"Synchronization hooks failed: {outcome.hook_outcome.failure}. "
            f"{state} Retry after repairing the hook."
        )
    if outcome.runtime is SyncRuntimeState.UNCERTAIN:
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


def _provider_lifecycle_hooks(
    layout: StateLayout,
    executable: str,
    runtime_environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None = None,
) -> MicrosandboxLifecycleHooks:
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
            driver = (
                admit_microsandbox_sync_hook_driver(
                    executable=executable,
                    sandbox_name=manifest.sandbox_name,
                    environment=runtime_environment,
                    dependencies=dependencies,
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

    def removed(isolated: object, value: object) -> None:
        assert isinstance(isolated, _IsolatedLifecycle)
        assert isinstance(value, DirectSyncResult)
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
        load_isolated=tracked_load,
        revalidate_isolated=tracked_revalidate,
        worktree_is_clean=worktree_is_clean,
        synchronization_lock=synchronization_lock,
        same_generation=same_generation,
        synchronize_locked=synchronize_locked,
        synchronize_inbound_locked=synchronize_inbound_locked,
        report_sync=report,
        report_explicit_sync=report_explicit,
        report_stale_snapshot=report_stale,
        removed=removed,
        acquire_workload=acquire_workload,
        acquire_removal_admission=acquire_admission,
        try_acquire_workload_exclusive=try_workload_exclusive,
        acquire_workload_exclusive=acquire_exclusive,
        removal_is_pending=pending,
        release_lock=release,
        run_sync_hooks_locked=run_hooks_locked,
    )


def _provider_inventory_hooks(
    layout: StateLayout,
    executable: str,
    runtime_environment: Mapping[str, str],
) -> MicrosandboxInventoryHooks:
    return MicrosandboxInventoryHooks(
        sessions=lambda sandbox_name: count_active_workloads(
            layout, sandbox_name
        ),
        dirty=lambda sandbox_name, status, labels: probe_sandbox_dirty(
            layout,
            sandbox_name=sandbox_name,
            status=status,
            labels=labels,
            msb_executable=executable,
            environment=runtime_environment,
        ),
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    microsandbox_dependencies: MicrosandboxDependencies | None = None,
) -> int:
    """Run the CLI; dependency injection is reserved for test fixtures."""

    arguments = sys.argv[1:] if argv is None else argv
    runtime_environment = os.environ if environment is None else environment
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
        if isinstance(route, ProviderRequest):
            home = runtime_environment.get("HOME")
            if not home:
                raise InfrastructureFailure(
                    "HOME is required to locate Microsandbox.",
                    stream=OutputStream.STDERR,
                )
            provider_command = (
                route.argv[1]
                if route.argv[:1] == ("--debug",)
                else route.argv[0]
            )
            safe_sync_provider = provider_command == "sync"
            executable = discover_microsandbox(
                home=home,
                environment=runtime_environment,
                dependencies=microsandbox_dependencies,
                probe_version=route.argv != ("--version",),
                safe_sync_provider=safe_sync_provider,
            )
            lifecycle_hooks = None
            inventory_hooks = None
            if provider_command in {"list", "exec", "sync", "stop", "rm"}:
                try:
                    state_layout = StateLayout.from_environment(runtime_environment)
                except GitWorkspaceError as error:
                    raise InfrastructureFailure(
                        f"Invalid isolated state location: {error}",
                        stream=OutputStream.STDERR,
                    ) from error
            if provider_command == "list":
                inventory_hooks = _provider_inventory_hooks(
                    state_layout, executable, runtime_environment
                )
            if provider_command in {"exec", "sync", "stop", "rm"}:
                lifecycle_hooks = _provider_lifecycle_hooks(
                    state_layout,
                    executable,
                    runtime_environment,
                    microsandbox_dependencies,
                )
            outcome = execute_provider_command(
                route.argv,
                executable=executable,
                inspect_target=route.inspect_target,
                selector=route.selector,
                selector_force=route.selector_force,
                selector_optional=route.selector_optional,
                current_directory=(
                    os.getcwd()
                    if provider_command == "exec"
                    else None
                ),
                environment=runtime_environment,
                dependencies=microsandbox_dependencies,
                lifecycle_hooks=lifecycle_hooks,
                inventory_hooks=inventory_hooks,
                list_output=route.list_output,
                safe_sync_provider=safe_sync_provider,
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
        template_selector = (
            options.template if options.template is not None else document.template
        )
        if options.save:
            if options.name is not None or options.new:
                option = "--name" if options.name is not None else "--new"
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
                    environment=options.environment,
                    template=options.template,
                    autostop=options.autostop,
                    git_seed_mode=options.git_seed_mode,
                )
            )
            print(f"Wrote {path}")
            return 0

        if not command and options.template is None and not directory_workspace:
            raise InfrastructureFailure(
                NO_ARGUMENTS_TEXT.rstrip()
            )

        (
            resolved_template,
            image_override,
            resolved_command,
            agent,
        ) = _resolve_execution(
            command,
            template_selector=template_selector,
            store=store,
            cwd=cwd,
            home=runtime_environment.get("HOME"),
            xdg_config_home=_host_config_home(runtime_environment),
        )
        if directory_workspace and not resolved_command:
            resolved_command = _interactive_shell_command(
                runtime_environment.get("SHELL")
            )
        return _run_microsandbox(
            cwd,
            resolved_command,
            options,
            document,
            template_selector,
            resolved_template,
            image_override,
            agent,
            runtime_environment,
            microsandbox_dependencies,
        )
    except InfrastructureFailure as error:
        return _write_failure(error)


def _lookup_named_template(
    name: str,
    *,
    store: ConfigStore,
    cwd: str,
    home: str,
    xdg_config_home: str | None,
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
                project_template_directory=os.path.join(
                    store.project_dir, "templates"
                ),
            )
            if template.image is None:
                base = builtin_template(name, home=home)
                if base is not None and base.image is not None:
                    template = overlay_builtin_template(name, template, home=home)
            return template
    return builtin_template(name, home=home)


def _resolve_execution(
    command: tuple[str, ...],
    *,
    template_selector: str | None,
    store: ConfigStore,
    cwd: str,
    home: str | None,
    xdg_config_home: str | None,
) -> tuple[ResolvedTemplate | None, str | None, tuple[str, ...], str | None]:
    """Resolve (template, image override, argv, agent) for the KVM path."""

    if command and command[0] == "run":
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
        if command:
            return template, image_override, command, agent
        if template is not None and template.entrypoint is not None:
            return template, image_override, template.entrypoint, agent
        return template, image_override, (), agent

    if command:
        token, *rest = command
    else:
        token, rest = "", []
    if token and "/" not in token and home is not None:
        found = _lookup_named_template(
            token, store=store, cwd=cwd, home=home, xdg_config_home=xdg_config_home
        )
        if found is not None:
            agent = token if token in BUILTIN_TEMPLATE_ENTRYPOINTS else None
            if found.entrypoint is not None:
                permissive = (
                    {
                        "codex": {
                            "--yolo",
                            "--dangerously-bypass-approvals-and-sandbox",
                        },
                        "claude": {"--dangerously-skip-permissions"},
                    }[agent]
                    if agent is not None
                    else set()
                )
                if permissive.intersection(found.entrypoint):
                    separator = rest.index("--") if "--" in rest else len(rest)
                    rest = [
                        argument
                        for index, argument in enumerate(rest)
                        if index >= separator or argument not in permissive
                    ]
                return found, None, (*found.entrypoint, *rest), agent
            return found, None, tuple(rest), agent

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
                project_template_directory=os.path.join(
                    store.project_dir, "templates"
                ),
            )
            resolved = default_template.entrypoint or command
            return default_template, None, resolved, None

    return None, None, command, None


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
