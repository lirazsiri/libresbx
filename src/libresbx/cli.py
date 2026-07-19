#!/usr/bin/env python3
"""LibreSBX command-line composition."""

from __future__ import annotations

import os
import shlex
import signal
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from .claude import encode_project_path
from .config import (
    ConfigAmendment,
    ConfigDocument,
    ConfigStore,
    validate_template_selector_text,
)
from .errors import InfrastructureFailure, OutputStream
from .environment_templates import (
    BUILTIN_TEMPLATE_ENTRYPOINTS,
    ResolvedTemplate,
    builtin_template,
    resolve_template,
    template_exists,
)
from .git_return import (
    GenerationState,
    GuestGitTransport,
    GitWorkspaceError,
    StateLayout,
    WorkspacePolicy,
    create_generation,
    discard_generation,
    initialize_state_layout,
    load_generation,
    load_runtime_generation,
    plan_workspace,
    recover_stale_generation,
    SyncResult,
    synchronize_generation,
    validate_guest_repository_copy,
)
from .models import (
    CommandOutcome,
    ExistenceBehavior,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)
from .microsandbox_backend import (
    MicrosandboxDependencies,
    MicrosandboxLifecycleHooks,
    MicrosandboxPlan,
    MicrosandboxSession,
    MicrosandboxWorkspaceHooks,
    discover_microsandbox,
    execute_provider_command,
    format_dry_run as format_microsandbox_dry_run,
)
from .runner import RunResult, RunSession, RunSessionDependencies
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


HELP_TEXT = """\
Usage: sbx [OPTIONS] COMMAND [ARG...]
       libresbx [OPTIONS] COMMAND [ARG...]

Run coding agents and commands in Microsandbox microVMs, or use bubblewrap
with --no-kvm.
The project directory is writable; network is allowed unless --no-net is set.

""" + TOP_LEVEL_HELP + """
Options:
  --no-kvm             Use bubblewrap instead of Microsandbox
  --no-net             Block network access
  --ptrace              Allow ptrace (default: denied)
  --bind PATH           Bind PATH read-write
  --ro-bind PATH        Bind or copy PATH read-only
  --cpus COUNT          Set virtual CPUs
  --memory SIZE         Set memory
  --autostop            Stop the Microsandbox after each session
  --live-workspace      Keep a live writable workspace (unsafe)
  --env NAME=VALUE      Forward an environment variable
  --template SELECTOR   Apply an environment template
  -v, --verbose         Show template preparation progress
  --save                Save options to the host-owned project config
  --dry-run             Preview without acquiring resources
  -h, --help            Show this help

Examples:
  sbx codex                       Shortcut for: sbx run codex
  sbx run codex ./project -- --continue
  sbx exec -it NAME sh
Global configuration: ~/.config/libresbx/config
See 'man sbx' or README.md for configuration and template formats.
"""


# Inexpensive compatibility aliases retained for callers of the old module.
encode_claude_path = encode_project_path


@dataclass(frozen=True)
class ParsedOptions:
    kvm: bool | None = None
    net: bool | None = None
    ptrace: bool | None = None
    save: bool = False
    dry_run: bool = False
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()
    cpus: str | None = None
    memory: str | None = None
    environment: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    verbose: bool = False
    live_workspace: bool = False
    autostop: bool = False


class _HelpRequested(Exception):
    pass


@dataclass(frozen=True)
class _IsolatedLifecycle:
    state: GenerationState
    transport: GuestGitTransport


def parse_args(argv: Sequence[str]) -> tuple[ParsedOptions, tuple[str, ...]]:
    """Parse the established flag grammar without performing runtime work."""

    backend: str | None = None
    net: bool | None = None
    ptrace: bool | None = None
    save = False
    dry_run = False
    binds: list[str] = []
    ro_binds: list[str] = []
    cpus: str | None = None
    memory: str | None = None
    environment: list[tuple[str, str]] = []
    template: str | None = None
    verbose = False
    live_workspace = False
    autostop = False
    rest = list(argv)

    while rest and (rest[0].startswith("--") or rest[0] in {"-h", "-v"}):
        argument = rest.pop(0)
        if argument in ("--help", "-h"):
            raise _HelpRequested
        elif argument in ("--verbose", "-v"):
            verbose = True
        elif argument == "--no-kvm":
            backend = "bwrap"
        elif argument == "--no-net":
            net = False
        elif argument == "--ptrace":
            ptrace = True
        elif argument == "--no-ptrace":
            ptrace = False
        elif argument.startswith("--bind="):
            binds.append(argument.split("=", 1)[1])
        elif argument == "--bind":
            if not rest:
                raise InfrastructureFailure(
                    "--bind requires a PATH argument",
                    stream=OutputStream.STDERR,
                )
            binds.append(rest.pop(0))
        elif argument.startswith("--ro-bind="):
            ro_binds.append(argument.split("=", 1)[1])
        elif argument == "--ro-bind":
            if not rest:
                raise InfrastructureFailure(
                    "--ro-bind requires a PATH argument",
                    stream=OutputStream.STDERR,
                )
            ro_binds.append(rest.pop(0))
        elif argument == "--save":
            save = True
        elif argument == "--dry-run":
            dry_run = True
        elif argument == "--live-workspace":
            live_workspace = True
        elif argument == "--autostop":
            autostop = True
        elif argument.startswith("--cpus="):
            cpus = argument.split("=", 1)[1]
        elif argument == "--cpus":
            if not rest:
                raise InfrastructureFailure("--cpus requires a COUNT argument")
            cpus = rest.pop(0)
        elif argument.startswith("--memory="):
            memory = argument.split("=", 1)[1]
        elif argument == "--memory":
            if not rest:
                raise InfrastructureFailure("--memory requires a SIZE argument")
            memory = rest.pop(0)
        elif argument.startswith("--env="):
            environment.append(_environment_assignment(argument.split("=", 1)[1]))
        elif argument == "--env":
            if not rest:
                raise InfrastructureFailure("--env requires a NAME=VALUE argument")
            environment.append(_environment_assignment(rest.pop(0)))
        elif argument.startswith("--template="):
            template = validate_template_selector_text(argument.split("=", 1)[1])
        elif argument == "--template":
            if not rest:
                raise InfrastructureFailure("--template requires a SELECTOR argument")
            template = validate_template_selector_text(rest.pop(0))
        else:
            raise InfrastructureFailure(f"Unknown option: {argument} (try --help)")

    return (
        ParsedOptions(
            kvm=None if backend is None else backend == "kvm",
            net=net,
            ptrace=ptrace,
            save=save,
            dry_run=dry_run,
            binds=tuple(binds),
            ro_binds=tuple(ro_binds),
            cpus=cpus,
            memory=memory,
            environment=tuple(environment),
            template=template,
            verbose=verbose,
            live_workspace=live_workspace,
            autostop=autostop,
        ),
        tuple(rest),
    )


def _environment_assignment(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise InfrastructureFailure("--env requires a NAME=VALUE argument")
    name, assignment = value.split("=", 1)
    return name, assignment


def _user_projections(
    options: ParsedOptions,
    document: ConfigDocument,
    store: ConfigStore,
) -> tuple[ProjectionIntent, ...]:
    projections: list[ProjectionIntent] = []
    groups = (
        (
            (*options.binds, *document.binds),
            ProjectionMode.READ_WRITE,
            ProjectionLayer.USER_READ_WRITE,
            "bind",
        ),
        (
            (*options.ro_binds, *document.ro_binds),
            ProjectionMode.READ_ONLY,
            ProjectionLayer.USER_READ_ONLY,
            "ro-bind",
        ),
    )
    for paths, mode, layer, kind in groups:
        for position, path in enumerate(paths):
            projections.append(
                ProjectionIntent(
                    source=path,
                    destination=path,
                    mode=mode,
                    layer=layer,
                    origin=ProjectionOrigin(kind, position=position),
                    existence=ExistenceBehavior.OMIT,
                )
            )

    return tuple(projections)


def _policy(
    options: ParsedOptions,
    document: ConfigDocument,
    store: ConfigStore,
) -> IsolationPolicy:
    return IsolationPolicy(
        network=document.net if options.net is None else options.net,
        ptrace=document.ptrace if options.ptrace is None else options.ptrace,
        projections=_user_projections(options, document, store),
    )


def _microsandbox_network(
    options: ParsedOptions, document: ConfigDocument
) -> bool:
    return document.net if options.net is None else options.net


def _write_verbose_progress(message: str) -> None:
    """Render backend progress as a comment, apart from command output."""

    print(f"# {message.removeprefix('# ')}", file=sys.stderr, flush=True)
    if message.startswith("Executing command in Microsandbox"):
        print(file=sys.stderr, flush=True)


def _write_failure(error: InfrastructureFailure) -> int:
    stream = sys.stderr if error.stream is OutputStream.STDERR else sys.stdout
    print(error.message, file=stream)
    return error.exit_code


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


def _emit_result(result: RunResult) -> int:
    return _emit_components(
        outcome=result.outcome,
        presentation=result.presentation,
        notices=result.notices,
    )


def _validate_bwrap_options(options: ParsedOptions) -> None:
    if options.cpus is not None or options.memory is not None:
        raise InfrastructureFailure(
            "--cpus and --memory require KVM mode.",
            stream=OutputStream.STDERR,
        )
    if options.environment:
        raise InfrastructureFailure(
            "--env requires KVM mode.", stream=OutputStream.STDERR
        )


def _validate_template_backend(use_kvm: bool, selector: str | None) -> None:
    if selector is not None and not use_kvm:
        raise InfrastructureFailure(
            "Environment templates require KVM mode and cannot be used with bwrap.",
            stream=OutputStream.STDERR,
        )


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
    store: ConfigStore,
    template_selector: str | None,
    resolved_template: ResolvedTemplate | None,
    image_override: str | None,
    agent: str | None,
    runtime_environment: Mapping[str, str],
    dependencies: MicrosandboxDependencies | None,
) -> int:
    if options.ptrace is not None:
        raise InfrastructureFailure(
            "--ptrace/--no-ptrace apply only when KVM is disabled.",
            stream=OutputStream.STDERR,
        )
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
    try:
        workspace_policy = plan_workspace(
            cwd,
            live_workspace=options.live_workspace,
            preview=options.dry_run,
        )
        state_layout = StateLayout.from_environment(runtime_environment)
        plan = MicrosandboxPlan.build(
            cwd,
            command,
            binds=(*options.binds, *document.binds),
            ro_binds=(*options.ro_binds, *document.ro_binds),
            network=_microsandbox_network(options, document),
            cpus=options.cpus if options.cpus is not None else document.cpus,
            memory=options.memory if options.memory is not None else document.memory,
            environment=(
                *(resolved_template.environment if resolved_template else ()),
                *document.environment,
                *options.environment,
            ),
            hidden_paths=(),
            host_environment=runtime_environment,
            tty=sys.stdin.isatty(),
            image=image_override,
            template=resolved_template,
            template_selector=template_selector,
            agent=agent,
            workspace_policy=workspace_policy,
            state_layout=state_layout,
        )
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise InfrastructureFailure(
            f"Invalid KVM invocation: {error}", stream=OutputStream.STDERR
        ) from error

    executable = discover_microsandbox(
        home=home,
        environment=runtime_environment,
        dependencies=dependencies,
        probe_version=not options.dry_run,
    )
    if options.dry_run:
        preview_notices = []
        if workspace_policy.warning:
            preview_notices.append(f"\n# {workspace_policy.warning}\n")
        if workspace_policy.live_mask_error:
            preview_notices.append(
                "\n# launch-blocked: " + workspace_policy.live_mask_error + "\n"
            )
        return _emit_components(
            presentation=format_microsandbox_dry_run(plan, executable),
            notices=tuple(preview_notices),
        )

    if workspace_policy.masks:
        initialize_state_layout(state_layout)
    active_state: list[GenerationState] = []
    hooks = _isolated_workspace_hooks(
        plan,
        workspace_policy,
        state_layout,
        active=active_state,
    )

    session = MicrosandboxSession(
        plan,
        executable=executable,
        host_environment=runtime_environment,
        progress=_write_verbose_progress if options.verbose else None,
        progress_interval=None if sys.stderr.isatty() else 10.0,
        verbose=options.verbose,
        dependencies=dependencies,
        workspace_hooks=hooks,
    )
    try:
        outcome = session.execute()
    finally:
        session.close()
    sync_failure: InfrastructureFailure | None = None
    if active_state:
        isolated = _IsolatedLifecycle(
            active_state[0],
            GuestGitTransport(
                msb_executable=executable,
                sandbox_name=active_state[0].manifest.sandbox_name,
                guest_root=active_state[0].manifest.guest_root,
            ),
        )
        try:
            sync_result = _synchronize_isolated(isolated)
            _report_sync(plan.sandbox_name, isolated, sync_result)
        except InfrastructureFailure as error:
            sync_failure = error
            if not _outcome_succeeded(outcome):
                print(
                    f"Git synchronization also failed after workload failure: "
                    f"{error.message}",
                    file=sys.stderr,
                )
    if options.autostop or document.autostop:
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
    if sync_failure is not None and _outcome_succeeded(outcome):
        raise sync_failure
    policy_notices = (
        (f"\n# {workspace_policy.warning}\n",)
        if workspace_policy.warning
        else (
            f"\n# {_stale_snapshot_notice(plan.sandbox_name)}\n",
        )
    )
    notices = policy_notices + (
        tuple(f"\n# {notice}\n" for notice in session.notices)
        if options.verbose
        else ()
    )
    return _emit_components(outcome=outcome, notices=notices)


def _isolated_workspace_hooks(
    plan: MicrosandboxPlan,
    policy: WorkspacePolicy,
    layout: StateLayout,
    *,
    active: list[GenerationState] | None = None,
) -> MicrosandboxWorkspaceHooks | None:
    if not policy.isolated:
        return None
    current = active if active is not None else []

    def before_create(
        runtime_labels: Sequence[Mapping[str, object]],
    ) -> Sequence[tuple[str, str]]:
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
        assert policy.repository is not None
        try:
            validate_guest_repository_copy(
                policy.repository, policy.guest_root, execute
            )
        except GitWorkspaceError as error:
            raise InfrastructureFailure(
                f"Isolated Git copy validation failed: {error}. "
                "Use --live-workspace only after reviewing the risk.",
                stream=OutputStream.STDERR,
            ) from error

    def validate_reuse(labels: Mapping[str, object]) -> None:
        try:
            runtime_state = load_runtime_generation(
                layout,
                sandbox_name=plan.sandbox_name,
                labels=labels,
            )
            if runtime_state is None:
                raise GitWorkspaceError(
                    "isolated sandbox is missing its workspace-mode binding"
                )
            state = load_generation(
                layout,
                sandbox_name=plan.sandbox_name,
                identity=plan.identity,
                policy=policy,
            )
            if runtime_state.directory != state.directory:
                raise GitWorkspaceError(
                    "runtime labels resolve a different isolated generation"
                )
            state.validate_runtime_labels(labels)
        except GitWorkspaceError as error:
            raise InfrastructureFailure(
                f"Isolated Git reuse validation failed: {error}",
                stream=OutputStream.STDERR,
            ) from error
        current[:] = [state]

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


def _stale_snapshot_notice(sandbox_name: str) -> str:
    return (
        "This persistent Microsandbox is an isolated creation snapshot. "
        "Host repository changes do not refresh it. Run "
        f"'sbx sync {sandbox_name}', then managed 'sbx rm {sandbox_name}', "
        "and relaunch to refresh."
    )


def _synchronize_isolated(isolated: _IsolatedLifecycle) -> SyncResult:
    try:
        return synchronize_generation(isolated.state, isolated.transport)
    except (OSError, ValueError, GitWorkspaceError) as error:
        raise InfrastructureFailure(
            f"Git synchronization failed: {error}", stream=OutputStream.STDERR
        ) from error


def _report_sync(
    sandbox_name: str,
    isolated: _IsolatedLifecycle,
    result: SyncResult,
) -> None:
    state = isolated.state
    if result.landing_path is None:
        action = "changed result removed" if result.changed else "no changes"
        print(
            f"Git sync for {sandbox_name}: {action}; no landing repository retained."
        )
        return
    action = "updated" if result.changed else "unchanged"
    print(f"Git landing {action}: {result.landing_path}")
    print("Inspect with:")
    print(shlex.join(("git", f"--git-dir={result.landing_path}", "branch", "-r")))
    for head in result.desired_heads:
        branch = head.name.removeprefix("refs/heads/")
        remote_name = f"sbx-{state.manifest.session_id}/{branch}"
        landing_ref = f"{state.manifest.landing_namespace}/{branch}"
        print(
            shlex.join(
                ("git", f"--git-dir={result.landing_path}", "log", remote_name)
            )
        )
        print("Promote explicitly with:")
        print(
            shlex.join(
                (
                    "git",
                    "-C",
                    state.manifest.source_root,
                    "fetch",
                    result.landing_path,
                    f"{landing_ref}:{landing_ref}",
                )
            )
        )


def _provider_lifecycle_hooks(
    layout: StateLayout,
    executable: str,
) -> MicrosandboxLifecycleHooks:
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
            ),
        )

    def synchronize(isolated: object) -> SyncResult:
        assert isinstance(isolated, _IsolatedLifecycle)
        return _synchronize_isolated(isolated)

    def report(sandbox_name: str, value: object) -> None:
        isolated = last_isolated[sandbox_name]
        assert isinstance(value, SyncResult)
        _report_sync(sandbox_name, isolated, value)

    def removed(isolated: object, value: object) -> None:
        assert isinstance(isolated, _IsolatedLifecycle)
        assert isinstance(value, SyncResult)
        try:
            discard_generation(isolated.state, layout)
        except (OSError, ValueError, GitWorkspaceError) as error:
            raise InfrastructureFailure(
                f"Sandbox was removed, but isolated state cleanup failed: {error}",
                stream=OutputStream.STDERR,
            ) from error
        if value.landing_path is not None:
            print(f"Retained Git landing after removal: {value.landing_path}")

    def report_stale(sandbox_name: str, isolated: object) -> None:
        assert isinstance(isolated, _IsolatedLifecycle)
        print(f"# {_stale_snapshot_notice(sandbox_name)}", file=sys.stderr)

    last_isolated: dict[str, _IsolatedLifecycle] = {}

    def tracked_load(
        sandbox_name: str, labels: Mapping[str, object]
    ) -> _IsolatedLifecycle | None:
        isolated = load_isolated(sandbox_name, labels)
        if isolated is not None:
            last_isolated[sandbox_name] = isolated
        return isolated

    return MicrosandboxLifecycleHooks(
        load_isolated=tracked_load,
        synchronize=synchronize,
        report_sync=report,
        report_stale_snapshot=report_stale,
        removed=removed,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    dependencies: RunSessionDependencies | None = None,
    microsandbox_dependencies: MicrosandboxDependencies | None = None,
) -> int:
    """Run the CLI; dependency injection is reserved for test fixtures."""

    arguments = sys.argv[1:] if argv is None else argv
    runtime_environment = os.environ if environment is None else environment
    try:
        try:
            route = classify_compatibility(
                arguments, environment=runtime_environment
            )
        except CompatibilityError as error:
            raise InfrastructureFailure(
                str(error), stream=OutputStream.STDERR
            ) from error

        if isinstance(route, HelpRequest):
            print(compatibility_help_text(route.command), end="")
            return 0
        if isinstance(route, ProviderRequest):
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
                probe_version=route.argv != ("--version",),
            )
            provider_command = (
                route.argv[1]
                if route.argv[:1] == ("--debug",)
                else route.argv[0]
            )
            lifecycle_hooks = None
            if provider_command in {"sync", "exec", "stop", "rm"}:
                try:
                    state_layout = StateLayout.from_environment(runtime_environment)
                except GitWorkspaceError as error:
                    raise InfrastructureFailure(
                        f"Invalid isolated state location: {error}",
                        stream=OutputStream.STDERR,
                    ) from error
                lifecycle_hooks = _provider_lifecycle_hooks(
                    state_layout, executable
                )
            outcome = execute_provider_command(
                route.argv,
                executable=executable,
                inspect_target=route.inspect_target,
                selector=route.selector,
                selector_force=route.selector_force,
                environment=runtime_environment,
                dependencies=microsandbox_dependencies,
                lifecycle_hooks=lifecycle_hooks,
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
        use_kvm = options.kvm if options.kvm is not None else document.backend != "bwrap"
        template_selector = (
            options.template if options.template is not None else document.template
        )
        _validate_template_backend(use_kvm, template_selector)
        if options.save:
            if options.live_workspace:
                raise InfrastructureFailure(
                    "--live-workspace is invocation-only and cannot be combined "
                    "with --save.",
                    stream=OutputStream.STDERR,
                )
            if options.kvm is True and options.ptrace is not None:
                raise InfrastructureFailure(
                    "--ptrace/--no-ptrace apply only when KVM is disabled.",
                    stream=OutputStream.STDERR,
                )
            path = store.amend(
                ConfigAmendment(
                    net=options.net,
                    ptrace=options.ptrace,
                    binds=options.binds,
                    ro_binds=options.ro_binds,
                    backend=(
                        None
                        if options.kvm is None
                        else "kvm" if options.kvm else "bwrap"
                    ),
                    cpus=options.cpus,
                    memory=options.memory,
                    environment=options.environment,
                    template=options.template,
                    autostop=True if options.autostop else None,
                )
            )
            print(f"Wrote {path}")
            return 0

        if not command and options.template is None:
            raise InfrastructureFailure(
                "Usage: libresbx (or sbx) [--help] [--no-net] [--ptrace] "
                "<command> [args]"
            )

        if use_kvm:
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
            return _run_microsandbox(
                cwd,
                resolved_command,
                options,
                document,
                store,
                template_selector,
                resolved_template,
                image_override,
                agent,
                runtime_environment,
                microsandbox_dependencies,
            )

        if not command:
            raise InfrastructureFailure(
                "Usage: libresbx (or sbx) [--help] [--no-net] [--ptrace] "
                "<command> [args]"
            )
        invocation = Invocation(_resolve_bwrap_command(command), cwd)
        _validate_bwrap_options(options)
        session = RunSession.from_environment(
            invocation,
            _policy(options, document, store),
            environment=runtime_environment,
            dependencies=dependencies,
        )
        result = session.dry_run() if options.dry_run else session.execute()
        return _emit_result(result)
    except InfrastructureFailure as error:
        return _write_failure(error)


def _resolve_bwrap_command(command: tuple[str, ...]) -> tuple[str, ...]:
    """Strip a leading Docker-style 'run' and expand bare agent shorthands.

    Bubblewrap has no OCI image, so the general template lookup never applies
    here; only the fixed claude/codex argv shorthand is preserved.
    """

    if command and command[0] == "run":
        command = command[1:]
        if not command:
            raise InfrastructureFailure(
                "'run' requires a command.", stream=OutputStream.STDERR
            )
    entrypoint = BUILTIN_TEMPLATE_ENTRYPOINTS.get(command[0])
    if entrypoint is not None:
        return (*entrypoint, *command[1:])
    return command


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
                selector, cwd=cwd, home=home, xdg_config_home=xdg_config_home
            )
            if template.image is None:
                base = builtin_template(name)
                if base is not None and base.image is not None:
                    template = ResolvedTemplate(
                        template.path,
                        base.image,
                        template.copies,
                        template.digest,
                        template.runs,
                        template.environment,
                        template.entrypoint,
                    )
            return template
    return builtin_template(name)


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

    token, *rest = command
    if "/" not in token and home is not None:
        found = _lookup_named_template(
            token, store=store, cwd=cwd, home=home, xdg_config_home=xdg_config_home
        )
        if found is not None:
            agent = token if token in BUILTIN_TEMPLATE_ENTRYPOINTS else None
            if found.entrypoint is not None:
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
                default_selector, cwd=cwd, home=home, xdg_config_home=xdg_config_home
            )
            return default_template, None, command, None

    return None, None, command, None


if __name__ == "__main__":
    sys.exit(main())
