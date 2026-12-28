"""Final CLI-to-runner outcome contracts outside the retained inventory."""

import base64
import builtins
import os
import json
import re
import subprocess
import sys
import threading
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import libresbx.cli as cli
import libresbx.microsandbox_backend as microsandbox_backend
from libresbx.cli import main
from libresbx.config import ConfigDocument, ConfigStore
from libresbx.errors import InfrastructureFailure, OutputStream
from libresbx.git_return import (
    CWD_LABEL,
    DirectSyncRef,
    DirectSyncResult,
    DirtyState,
    GENERATION_LABEL,
    GitSyncFailure,
    GitWorkspaceError,
    HOST_CWD_LABEL,
    IDENTITY_LABEL,
    InboundSyncRef,
    InboundSyncResult,
    MANAGED_LABEL,
    RemoteTrackingPrefix,
    StateLayout,
    SessionHostContext,
    SyncLimits,
    WORKSPACE_MODE_LABEL,
    _host_git,
    acquire_workload_lease,
    create_generation,
    discard_session_host_context,
    plan_workspace as real_plan_workspace,
    store_session_host_context,
    store_session_start_intent,
)
from libresbx.local_sessions import LocalDtachSessionProvider
from libresbx.microsandbox_backend import (
    _LifecyclePreparationFailure,
    _SyncHookFailure,
    MicrosandboxDependencies,
    MicrosandboxLifecycleSyncFailure,
    MicrosandboxLifecycleHooks,
    MicrosandboxSyncOutcome,
    SyncBlockedReason,
    SyncDirectionState,
    SyncRuntimeState,
    render_microsandbox_sync_failure,
)
from libresbx.models import (
    CommandOutcome,
    SyncHook,
    SyncHookOutcome,
    SyncHooksOutcome,
)
from libresbx.sessions import (
    MAX_SESSION_FIELD_BYTES,
    ReconciliationItem,
    ReconciliationResult,
    ReconciliationState,
    SandboxRecord,
    SessionApplication,
    SessionExit,
    SessionId,
    SessionUncertainty,
    SessionUncertaintyReason,
    TerminalSpec,
    match_sandboxes,
    resolve_singular_sandbox,
)
from libresbx.sbx_compat import help_text as compatibility_help_text


def test_exec_autostop_uses_the_selected_sandbox_project_config(tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    project = tmp_path / "project"
    project.mkdir()
    store = ConfigStore(str(project), home=str(home))
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text("autostop\n")
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("keepalive\n")
    environment = {"HOME": str(home)}
    hooks = cli._provider_lifecycle_hooks(
        StateLayout.from_environment(environment), "/usr/bin/msb", environment
    )
    labels = {HOST_CWD_LABEL: str(project)}
    assert hooks.exec_autostop(None, labels) is False
    Path(store.path).unlink()
    assert hooks.exec_autostop(None, labels) is True
    Path(store.global_path).write_text("keepalive\n")
    assert hooks.exec_autostop(None, labels) is False
    Path(store.global_path).unlink()
    assert hooks.exec_autostop(None, labels) is True
    assert hooks.exec_autostop(None, {}) is False


@pytest.mark.parametrize(
    ("argv", "root_size", "docker", "docker_size"),
    (
        (("--root-size", "20g", "true"), "20G", None, None),
        (("--docker", "true"), None, "on", None),
        (("--docker=auto", "true"), None, "auto", None),
        (("--no-docker", "true"), None, "off", None),
        (("--docker-size", "50g", "true"), None, None, "50G"),
    ),
)
def test_docker_storage_cli_values_are_normalized_without_runtime_work(
    argv, root_size, docker, docker_size
):
    options, command = cli.parse_args(argv)

    assert options.root_size == root_size
    assert options.docker == docker
    assert options.docker_size == docker_size
    assert command == ("true",)


@pytest.mark.parametrize(
    ("argv", "expected"),
    ((("--vnc", "true"), True), (("--no-vnc", "true"), False)),
)
def test_vnc_cli_values_are_parsed_without_runtime_work(argv, expected):
    options, command = cli.parse_args(argv)

    assert options.vnc is expected
    assert command == ("true",)


@pytest.mark.parametrize(
    "argv",
    (
        ("--root-size", "0G", "true"),
        ("--root-size", "20", "true"),
        ("--docker=enabled", "true"),
        ("--docker-size", "-1G", "true"),
    ),
)
def test_docker_storage_cli_rejects_malformed_values_before_runtime(argv):
    with pytest.raises(InfrastructureFailure):
        cli.parse_args(argv)


@pytest.mark.parametrize("mode", ("auto", "on", "off"))
def test_docker_mode_rejects_split_form_before_command_resolution(mode):
    with pytest.raises(InfrastructureFailure, match=rf"--docker={mode}"):
        cli.parse_args(("--docker", mode, "true"))


def test_split_docker_mode_cannot_mutate_saved_configuration(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))

    assert (
        main(
            ["--docker", "auto", "--save"],
            environment={"HOME": str(home)},
        )
        == 1
    )
    assert not Path(store.path).exists()
    assert "--docker=auto" in capsys.readouterr().err


def test_vnc_choice_round_trips_through_cli_save(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))

    assert main(["--vnc", "--save"], environment={"HOME": str(home)}) == 0
    assert Path(store.path).read_text() == "vnc\n"

    assert main(["--no-vnc", "--save"], environment={"HOME": str(home)}) == 0
    assert Path(store.path).read_text() == "no-vnc\n"


def test_manual_command_subsections_match_local_cli_contracts():
    raw_manual = (Path(__file__).parents[1] / "sbx.1").read_text().replace(
        "\\-", "-"
    )
    reference = raw_manual.split(".SH COMMAND REFERENCE\n", 1)[1].split(
        "\n.SH HOST CLIPBOARD PASTE", 1
    )[0]
    commands = (
        "run",
        "ls",
        "sessions",
        "attach",
        "exec",
        "sync",
        "stop",
        "rm",
        "cp",
        "diagnose",
    )
    sections = {}
    for index, command in enumerate(commands):
        marker = f".SS {command}\n"
        start = reference.index(marker)
        following = [
            reference.find(f".SS {other}\n", start + len(marker))
            for other in commands[index + 1 :]
        ]
        following = [position for position in following if position >= 0]
        end = min(following) if following else len(reference)
        sections[command] = reference[start:end]

    for command, section in sections.items():
        help_page = compatibility_help_text(command)
        usage_lines = (
            line.removeprefix("Usage: ").strip()
            for line in help_page.split("\n\n", 1)[0].splitlines()
            if line.startswith(("Usage: ", "       "))
        )
        for synopsis in usage_lines:
            assert synopsis in section, (command, synopsis)

    for command in commands:
        options = set(
            re.findall(
                r"(?m)^ {2,}(?:-[A-Za-z], )?(--[a-z][a-z-]+)(?:[ =]|$)",
                compatibility_help_text(command),
            )
        )
        option_reference = raw_manual if command == "run" else sections[command]
        for option in options:
            assert option in option_reference, (command, option)

    for command in ("run", "ls", "sessions", "attach", "exec", "sync", "stop"):
        assert "selector" in sections[command].casefold() or "Reusing sandboxes" in (
            sections[command]
        )
    assert "selector is required" in sections["rm"].casefold()
    assert "no default sandbox" in sections["cp"].casefold()
    diagnose_prose = " ".join(sections["diagnose"].casefold().split())
    assert (
        "without starting, stopping, or changing a sandbox or project configuration"
        in diagnose_prose
    )

    for command, consequence in {
        "run": "git synchronization can fail after the command exits",
        "ls": "fails if it cannot list the sandboxes",
        "sessions": "fails if it cannot list the sessions",
        "attach": "no historical scrollback",
        "exec": "a command failure returns its status",
        "sync": "completed branch updates remain in place and are reported",
        "stop": "if stopping itself fails",
        "rm": "may be indefinite",
        "cp": "rejects two host paths",
        "diagnose": "returns failure",
    }.items():
        section_prose = " ".join(sections[command].casefold().split())
        assert consequence in section_prose, (command, consequence)


def test_rm_help_and_manual_describe_best_effort_forced_sync():
    help_prose = " ".join(compatibility_help_text("rm").split())
    assert "Forced removal still attempts final Git synchronization" in help_prose
    assert "removal continues" in help_prose
    assert "unsynchronized committed and uncommitted guest work may be lost" in (
        help_prose
    )

    manual_prose = " ".join(
        (Path(__file__).parents[1] / "sbx.1").read_text().split()
    )
    assert "forced removal continues" in manual_prose.casefold()
    assert "unsynchronized committed and uncommitted guest work may be lost" in (
        manual_prose.casefold()
    )


def test_selector_cardinality_contract_distinguishes_singular_and_multi_match():
    root = Path(__file__).parents[1]
    raw_manual = (root / "sbx.1").read_text().replace(
        "\\-", "-"
    )
    shared_selectors = raw_manual.split(".SS Selecting sandboxes\n", 1)[1].split(
        "\n.SS Reusing sandboxes", 1
    )[0]
    shared_prose = " ".join(
        line.removeprefix(".BR ").removeprefix(".B ").strip(" ,")
        for line in shared_selectors.splitlines()
    )
    for command in ("attach", "exec", "sync", "cp"):
        assert command in shared_prose.split()
    assert "prefer an exact name" in shared_prose
    assert "require one match" in shared_prose
    assert "do not prefer an exact name" in shared_prose
    assert {"substring", "directory"} <= set(shared_prose.split())

    readme_command_reference = (root / "README.md").read_text().split(
        "## Command reference\n", 1
    )[1].split("\n## Work with a sandbox", 1)[0]
    assert all(
        f"sbx {command}" in readme_command_reference
        for command in ("attach", "exec", "sync", "cp")
    )
    assert all(
        f"sbx {command}" in readme_command_reference
        for command in ("ls", "sessions", "stop")
    )
    readme_prose = " ".join(readme_command_reference.split())
    assert "complete syntax, matching rules, and options" in readme_prose
    assert "prefer an exact name and otherwise require one match" not in readme_prose
    assert "use every permitted substring or directory match" not in readme_prose

    records = (
        SandboxRecord("box", "/projects/one"),
        SandboxRecord("box-copy", "/projects/two"),
    )

    singular = resolve_singular_sandbox(
        records,
        "box",
        current_directory="/projects/elsewhere",
        directory_exists=lambda _path: False,
    )
    multiple = match_sandboxes(
        records,
        "box",
        current_directory="/projects/elsewhere",
        exact_preference=False,
        directory_exists=lambda _path: False,
    )

    assert singular.name == "box"
    assert tuple(record.name for record in multiple) == ("box", "box-copy")


@pytest.mark.parametrize("xdg_value", ("/srv/user-config", "relative-config"))
def test_top_level_help_matches_effective_global_config_home(
    capsys, xdg_value
):
    environment = {"HOME": "/home/example", "XDG_CONFIG_HOME": xdg_value}

    assert main(["--help"], environment=environment) == 0
    help_prose = " ".join(capsys.readouterr().out.split())

    assert "libresbx/config" in help_prose
    assert "absolute $XDG_CONFIG_HOME" in help_prose
    assert "otherwise $HOME/.config" in help_prose
    assert "~/.config/libresbx/config" not in help_prose
    store = ConfigStore(
        "/project",
        home=environment["HOME"],
        xdg_config_home=(xdg_value if os.path.isabs(xdg_value) else None),
    )
    expected_home = xdg_value if os.path.isabs(xdg_value) else "/home/example/.config"
    assert store.global_path == os.path.realpath(f"{expected_home}/libresbx/config")


def test_docker_storage_save_records_only_explicit_cli_choices(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))

    assert main(["--docker", "--save"], environment={"HOME": str(home)}) == 0
    assert Path(store.path).read_text() == "docker on\n"

    assert main(
        ["--root-size", "20g", "--docker-size=50g", "--save"],
        environment={"HOME": str(home)},
    ) == 0
    assert Path(store.path).read_text() == (
        "docker on\nroot-size 20G\ndocker-size 50G\n"
    )
    assert capsys.readouterr().err == ""


def test_docker_storage_cli_values_override_config_then_builtin_defaults():
    configured = ConfigDocument(
        root_size="22G", docker="off", docker_size="55G"
    )
    explicit = cli.ParsedOptions(
        root_size="21G", docker="on", docker_size="51G"
    )

    assert cli._configured_root_size(explicit, configured) == "21G"
    assert cli._configured_docker_mode(explicit, configured) == "on"
    assert cli._configured_docker_size(explicit, configured) == "51G"

    inherited = cli.ParsedOptions()
    assert cli._configured_root_size(inherited, configured) == "22G"
    assert cli._configured_docker_mode(inherited, configured) == "off"
    assert cli._configured_docker_size(inherited, configured) == "55G"

    defaults = ConfigDocument()
    assert cli._configured_root_size(inherited, defaults) == "20G"
    assert cli._configured_docker_mode(inherited, defaults) == "auto"
    assert cli._configured_docker_size(inherited, defaults) == "50G"


def _executable(path):
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


def test_writable_bind_cannot_share_provider_before_version_probe(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    binary = home / ".local" / "bin" / "msb"
    binary.parent.mkdir(parents=True)
    shared = tmp_path / "shared"
    shared.mkdir()
    binary.symlink_to(_executable(shared / "msb"))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)

    def unexpected(*args, **kwargs):
        raise AssertionError("provider called before checking writable mounts")

    assert main(
        ["--bind", str(shared), "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=unexpected),
    ) == 1
    assert "host Microsandbox executable" in capsys.readouterr().err


def test_hook_driver_checks_actual_writable_mounts_before_admission(
    tmp_path, monkeypatch
):
    state, _, _ = _isolated_runtime(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir()
    executable = _executable(shared / "msb")
    hooks = cli._provider_lifecycle_hooks(
        StateLayout(str(tmp_path / "state")), str(executable),
        {"HOME": str(tmp_path)},
    )
    monkeypatch.setattr(
        cli.ConfigStore, "load", lambda _: SimpleNamespace(sync_hooks=(object(),))
    )
    outcome = hooks.run_sync_hooks_locked(
        cli._IsolatedLifecycle(state, object()), "sync", (str(shared),)
    )
    assert "guest-writable" in outcome.failure


def test_microsandbox_version_floor_precedes_image_and_lifecycle_mutation(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    binary = home / ".local" / "bin" / "msb"
    binary.parent.mkdir(parents=True)
    executable = _executable(binary)
    calls = []

    def run(argv, **kwargs):
        del kwargs
        argv = tuple(argv)
        calls.append(argv)
        if argv == (str(executable), "--version"):
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.7\n", "")
        raise AssertionError(f"provider mutation preceded version rejection: {argv!r}")

    monkeypatch.chdir(tmp_path)

    assert main(
        ["true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    ) == 1
    assert calls == [(str(executable), "--version")]
    assert "requires Microsandbox 0.6.8 or newer" in capsys.readouterr().err


def _production_sync_msb(path, document, *, remove_status=0):
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "import sys\n"
        f"document = {document!r}\n"
        "operation = sys.argv[1]\n"
        "if operation == '--version':\n"
        "    print('microsandbox 0.6.8')\n"
        "elif operation == 'list':\n"
        "    print(json.dumps([{'name': 'box'}]))\n"
        "elif operation == 'inspect':\n"
        "    print(json.dumps(document))\n"
        "elif operation == 'exec' and 'rm' in sys.argv:\n"
        f"    raise SystemExit({remove_status})\n"
        "elif operation not in {'copy', 'exec'}:\n"
        "    raise SystemExit(2)\n"
    )
    path.chmod(0o700)
    return path


def _microsandbox_dependencies(run, *, version="msb 0.6.8\n"):
    def supported_run(argv, **kwargs):
        if tuple(argv)[1:] == ("--version",):
            return subprocess.CompletedProcess(argv, 0, version, "")
        if tuple(argv)[1:3] == ("image", "pull"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if tuple(argv)[1:3] == ("image", "inspect"):
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "reference": argv[3],
                        "digest": "sha256:" + "d" * 64,
                        "config": {"labels": {}},
                    }
                ),
                "",
            )
        return run(argv, **kwargs)

    return MicrosandboxDependencies(run=supported_run)


def _preview_live_policy(monkeypatch):
    monkeypatch.setattr(
        "libresbx.cli.plan_workspace",
        lambda cwd, **kwargs: replace(
            real_plan_workspace(cwd, preview=True),
            masks=(),
            live_mask_error=None,
        ),
    )


@pytest.mark.parametrize(
    ("contents", "line", "message"),
    [
        ("# first\nINIT relative/init\n", 2, "unknown instruction: INIT"),
        ("INIT auto\nINIT /sbin/init\n", 1, "unknown instruction: INIT"),
    ],
)
def test_template_init_errors_reach_public_cli_with_exact_source_location(
    tmp_path, monkeypatch, capsys, contents, line, message
):
    project = tmp_path / "project"
    project.mkdir()
    template = project / "bad-init"
    template.write_text(contents)
    called = []
    monkeypatch.chdir(project)

    result = main(
        [
            "--disable-git-isolation",
            "--template",
            "./bad-init",
            "--dry-run",
            "true",
        ],
        environment={"HOME": str(tmp_path / "home")},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("provider")
        ),
    )

    assert result == 1
    assert called == []
    error = capsys.readouterr().err
    assert f"{template}:{line}" in error
    assert message in error


def test_oversized_detachable_command_fails_before_prepare_or_provider_start(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(
        sandbox_name="box",
        command=("expanded-command",),
        cwd="/home/agent",
        identity="a" * 64,
        secrets=(),
    )
    events = []

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def prepare(self):
            events.append("prepare")

        def close(self):
            events.append("close")

    class Provider:
        def reconcile_sessions(self, _sandbox):
            return ReconciliationResult(())

        def start_terminal(self, *args, **kwargs):
            events.append("provider-start")
            raise AssertionError("oversized command reached provider")

    def run(argv, **_kwargs):
        raise AssertionError(argv)

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan",
        lambda value, **kwargs: (value, False),
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.chdir(tmp_path)

    result = main(
        [
            "--detachable",
            "run",
            "--",
            "x" * (MAX_SESSION_FIELD_BYTES + 1),
        ],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
        session_application=SessionApplication(lambda: (), Provider()),
    )

    assert result == 1
    assert events == []
    assert capsys.readouterr().err == (
        "Cannot start detachable session: session command exceeds "
        "4096 UTF-8 bytes.\n"
    )


def test_oversized_detachable_exec_fails_before_resolution_or_lifecycle(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    events = []

    class Provider:
        def reconcile_sessions(self, _sandbox):
            events.append("reconcile")
            return ReconciliationResult(())

        def start_terminal(self, *args, **kwargs):
            events.append("provider-start")
            raise AssertionError("oversized exec reached provider")

    def run(argv, **_kwargs):
        events.append(tuple(argv)[1])
        raise AssertionError(argv)

    monkeypatch.setattr(
        cli,
        "_provider_lifecycle_hooks",
        lambda *args, **kwargs: object(),
    )
    monkeypatch.chdir(tmp_path)

    result = main(
        [
            "exec",
            "--detachable",
            "-t",
            "box",
            "--",
            "x" * (MAX_SESSION_FIELD_BYTES + 1),
        ],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
        session_application=SessionApplication(lambda: (), Provider()),
    )

    assert result == 1
    assert events == []
    assert capsys.readouterr().err == (
        "Cannot start detachable session: session command exceeds "
        "4096 UTF-8 bytes.\n"
    )


@pytest.mark.parametrize(
    ("configured", "override", "expected"),
    [(False, None, "false"), (True, None, "true"),
     (True, False, "false"), (False, True, "true")],
)
def test_exact_bound_detachable_exec_retains_user_command_metadata(
    monkeypatch, configured, override, expected
):
    exact = "x" * MAX_SESSION_FIELD_BYTES
    captured = {}
    connection = object()

    class Application:
        def start_resolved(self, sandbox, command, terminal, metadata):
            captured.update(
                sandbox=sandbox,
                command=command,
                terminal=terminal,
                metadata=metadata,
            )
            return connection

    hooks = SimpleNamespace(
        acquire_workload=lambda _sandbox: "lease",
        release_lock=lambda _lease: None,
        load_isolated=lambda *_args: None,
        exec_autostop=lambda *_args: configured,
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_resolve_selector",
        lambda *args, **kwargs: ((), ("box",)),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_reconcile_detachable_sessions_with_recovery",
        lambda *args, **kwargs: ReconciliationResult(()),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_inspect_lifecycle_target",
        lambda *args, **kwargs: SimpleNamespace(status="Running", labels={}),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_require_lifecycle_oauth_admission",
        lambda *args, **kwargs: None,
    )

    sandbox, result = microsandbox_backend.start_provider_detachable_session(
        ("exec", "--tty", "box", "--", exact),
        selector="box",
        terminal=TerminalSpec(24, 80, "xterm"),
        application=Application(),
        executable="/usr/bin/msb",
        environment={},
        dependencies=_microsandbox_dependencies(
            lambda argv, **kwargs: (_ for _ in ()).throw(AssertionError(argv))
        ),
        hooks=hooks,
        autostop_override=override,
    )

    assert (sandbox, result) == ("box", connection)
    assert captured["command"] == (exact,)
    assert captured["metadata"].values["libresbx.display-command"] == exact
    assert captured["metadata"].values["libresbx.autostop"] == expected


def test_detachable_start_publication_interruption_releases_workload_lease(
    monkeypatch,
):
    events = []

    class Application:
        def start_resolved(self, _sandbox, _command, _terminal, _metadata):
            events.append("start")
            raise KeyboardInterrupt

    hooks = SimpleNamespace(
        acquire_workload=lambda _sandbox: events.append("acquire") or "lease",
        release_lock=lambda lease: events.append(f"release:{lease}"),
        load_isolated=lambda *_args: None,
        exec_autostop=lambda *_args: False,
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_resolve_selector",
        lambda *args, **kwargs: ((), ("box",)),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_reconcile_detachable_sessions_with_recovery",
        lambda *args, **kwargs: ReconciliationResult(()),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_inspect_lifecycle_target",
        lambda *args, **kwargs: SimpleNamespace(status="Running", labels={}),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_require_lifecycle_oauth_admission",
        lambda *args, **kwargs: None,
    )

    with pytest.raises(KeyboardInterrupt):
        microsandbox_backend.start_provider_detachable_session(
            ("exec", "--tty", "box", "--", "true"),
            selector="box",
            terminal=TerminalSpec(24, 80, "xterm"),
            application=Application(),
            executable="/usr/bin/msb",
            environment={},
            dependencies=_microsandbox_dependencies(
                lambda argv, **kwargs: (_ for _ in ()).throw(AssertionError(argv))
            ),
            hooks=hooks,
        )

    assert events == ["acquire", "start", "release:lease"]


@pytest.mark.parametrize("agent", ["claude", "codex"])
@pytest.mark.parametrize("separator", [[], ["--"]])
def test_explicit_run_forwards_postfix_paths_in_the_launch_directory(
    tmp_path, monkeypatch, agent, separator
):
    launch_directory = tmp_path / "launch"
    launch_directory.mkdir()
    (launch_directory / "project").mkdir()
    home = tmp_path / "home"
    captured = {}

    def run_microsandbox(cwd, command, *_args, **_kwargs):
        captured["cwd"] = cwd
        captured["command"] = command
        return 0

    monkeypatch.setattr("libresbx.cli._run_microsandbox", run_microsandbox)
    monkeypatch.chdir(launch_directory)

    result = main(
        ["run", agent, *separator, "./project", "--flag", "value"],
        environment={"HOME": str(home)},
    )

    assert result == 0
    assert captured["cwd"] == str(launch_directory)
    assert captured["command"][-3:] == ("./project", "--flag", "value")


def test_explicit_arbitrary_run_strips_separator_from_execution_and_inventory(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    captured = {}

    def run_microsandbox(cwd, command, session_command, *_args, **_kwargs):
        captured["cwd"] = cwd
        captured["command"] = command
        captured["session_command"] = session_command
        return 0

    monkeypatch.setattr("libresbx.cli._run_microsandbox", run_microsandbox)
    monkeypatch.chdir(tmp_path)

    result = main(
        ["run", "--", "/bin/sh", "-c", "exit 0"],
        environment={"HOME": str(home)},
    )

    assert result == 0
    assert captured["command"] == ("/bin/sh", "-c", "exit 0")
    assert captured["session_command"] == ("/bin/sh", "-c", "exit 0")


def test_default_managed_resolution_defers_copy_content_until_creation(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    cache = tmp_path / "cache"
    source = tmp_path / "artifact"
    source.write_text("payload")
    template = tmp_path / "template"
    template.write_text(f'COPY "{source}" /artifact\n')
    captured = {}

    def run_microsandbox(
        _cwd,
        _command,
        _session_command,
        _options,
        _document,
        _template_selector,
        resolved_template,
        *_args,
        materialize_execution,
        **_kwargs,
    ):
        captured["template"] = resolved_template
        captured["materialize"] = materialize_execution
        return 0

    monkeypatch.setattr("libresbx.cli._run_microsandbox", run_microsandbox)
    monkeypatch.chdir(tmp_path)

    result = main(
        ["--template", str(template), "true"],
        environment={
            "HOME": str(home),
            "XDG_CACHE_HOME": str(cache),
        },
    )

    assert result == 0
    assert captured["template"].digest is None
    assert captured["template"].preparation_digest is None
    assert callable(captured["materialize"])
    assert not cache.exists()


def _isolated_runtime(tmp_path, *, status="Running"):
    generation = "1" * 32
    identity = "a" * 64
    prefix = RemoteTrackingPrefix("sbx")
    manifest = SimpleNamespace(
        sandbox_name="box",
        identity=identity,
        generation=generation,
        source_root=str(tmp_path / "source repo"),
        guest_root="/workspace",
        relative_cwd=".",
        remote_tracking_prefix=prefix,
    )
    state_root = tmp_path / "state"
    state_directory = state_root / "sandboxes" / "box"
    lock_directory = state_directory / "locks"
    lock_directory.mkdir(parents=True)
    for path in (
        state_root,
        state_root / "sandboxes",
        state_directory,
        lock_directory,
    ):
        path.chmod(0o700)
    state = SimpleNamespace(directory=str(state_directory), manifest=manifest)
    labels = {
        "sbx.managed": "true",
        "sbx.identity": identity,
        "sbx.workspace-mode": "isolated-git",
        "sbx.cwd": "/workspace",
        "sbx.host-cwd": str(tmp_path / "source repo"),
        "sbx.generation": generation,
    }
    document = {
        "status": status,
        "active_config": {"labels": labels},
    }
    return state, document, prefix


def _unchanged_sync():
    return DirectSyncResult(RemoteTrackingPrefix("sbx"), (), (), "0" * 64)


def _changed_sync():
    return DirectSyncResult(
        RemoteTrackingPrefix("sbx"),
        (
            DirectSyncRef(
                b"refs/remotes/sbx/topic",
                None,
                "1" * 40,
            ),
        ),
        (),
        "0" * 64,
    )


def _named_isolated_state(tmp_path, state, name):
    state_directory = tmp_path / "state" / "sandboxes" / name
    lock_directory = state_directory / "locks"
    lock_directory.mkdir(parents=True)
    state_directory.chmod(0o700)
    lock_directory.chmod(0o700)
    manifest = SimpleNamespace(**{**vars(state.manifest), "sandbox_name": name})
    return SimpleNamespace(directory=str(state_directory), manifest=manifest)


def _pre_lifecycle_failure(command, category, *, restored=True):
    if command == "rm" and restored:
        return (
            f"Git synchronization failed ({category}).\n"
            "Sandbox was not removed."
        )
    consequence = (
        "Isolated state was preserved and the original sandbox runtime state "
        "was retained or restored; repair the failure and retry."
        if restored
        else "Isolated state was preserved, but sandbox runtime restoration "
        "failed; inspect the sandbox, repair the failure, and retry."
    )
    return (
        f"Git synchronization failed ({category}).\n"
        f"Managed {command} failed before the requested operation was attempted. "
        f"{consequence}"
    )


def test_cli_renders_ordered_structured_hook_and_restoration_facts():
    hook_outcome = SyncHooksOutcome(
        failure="hook 'publish' exited with status 9",
        host_may_have_changed=True,
    )
    restoration_failure = InfrastructureFailure("provider detail")
    prepared = _LifecyclePreparationFailure(
        _SyncHookFailure(hook_outcome),
        runtime_restored=False,
        restoration_failure=restoration_failure,
    )
    failure = MicrosandboxLifecycleSyncFailure("pre-remove", prepared)

    assert failure.hook_outcome is hook_outcome
    assert failure.restoration_failure is restoration_failure
    assert render_microsandbox_sync_failure(failure).splitlines() == [
        "Synchronization hook failed: hook 'publish' exited with status 9. "
        "Synchronization hook effects may have been retained.",
        "Managed rm failed before the requested operation was attempted. "
        "Isolated state was preserved, but sandbox runtime restoration failed; "
        "inspect the sandbox, repair the failure, and retry.",
    ]


def test_cli_renders_one_bounded_terminal_safe_hook_diagnostic():
    hook = SyncHook(
        name="publish",
        executable="/hooks/publish",
        config_path="/project/.libresbx/config.toml",
        config_line=4,
    )
    hook_outcome = SyncHooksOutcome(
        hooks=(
            SyncHookOutcome(
                hook=hook,
                command=CommandOutcome(exit_code=1),
                stdout=b"stdout must not be shown\n",
                stderr=(
                    b"\x1b[31mhostile earlier line\x1b[0m\n"
                    + b"Failure: locked-operation-failed "
                    + (b"x" * 1000)
                ),
            ),
        ),
        failure="sync hook 'publish' exited with status 1",
        host_may_have_changed=True,
    )
    prepared = _LifecyclePreparationFailure(
        _SyncHookFailure(hook_outcome),
        runtime_restored=True,
    )

    rendered = render_microsandbox_sync_failure(
        MicrosandboxLifecycleSyncFailure("pre-remove", prepared)
    )

    assert "Hook diagnostic: Failure: locked-operation-failed " in rendered
    assert "stdout must not be shown" not in rendered
    assert "hostile earlier line" not in rendered
    assert "\x1b" not in rendered
    diagnostic = (
        rendered.split("Hook diagnostic: ", 1)[1]
        .partition("\n")[0]
        .removesuffix(".")
    )
    assert len(diagnostic) == 240


def test_cli_keeps_generic_hook_failure_when_started_hook_has_no_diagnostic():
    hook = SyncHook(
        name="publish",
        executable="/hooks/publish",
        config_path="/project/.libresbx/config.toml",
        config_line=4,
    )
    hook_outcome = SyncHooksOutcome(
        hooks=(
            SyncHookOutcome(
                hook=hook,
                command=CommandOutcome(exit_code=1),
            ),
        ),
        failure="sync hook 'publish' exited with status 1",
        host_may_have_changed=True,
    )
    prepared = _LifecyclePreparationFailure(
        _SyncHookFailure(hook_outcome),
        runtime_restored=True,
    )

    rendered = render_microsandbox_sync_failure(
        MicrosandboxLifecycleSyncFailure("pre-remove", prepared)
    )

    assert rendered.splitlines() == [
        "Synchronization hook failed: sync hook 'publish' exited with status 1. "
        "Synchronization hook effects may have been retained.",
        "Sandbox was not removed.",
    ]


def test_cli_uses_failed_hook_stdout_only_when_stderr_is_empty():
    hook = SyncHook(
        name="publish",
        executable="/hooks/publish",
        config_path="/project/.libresbx/config.toml",
        config_line=4,
    )
    hook_outcome = SyncHooksOutcome(
        hooks=(
            SyncHookOutcome(
                hook=hook,
                command=CommandOutcome(exit_code=1),
                stdout=b"Failure: stdout-only-detail\n",
            ),
        ),
        failure="sync hook 'publish' exited with status 1",
        host_may_have_changed=True,
    )
    prepared = _LifecyclePreparationFailure(
        _SyncHookFailure(hook_outcome),
        runtime_restored=True,
    )

    rendered = render_microsandbox_sync_failure(
        MicrosandboxLifecycleSyncFailure("pre-remove", prepared)
    )

    assert "Hook diagnostic: Failure: stdout-only-detail." in rendered


def _provider_lifecycle_failure(command):
    affected = "runtime/removal status" if command == "rm" else "runtime status"
    return (
        f"Managed {command} failed after Microsandbox was invoked. Isolated state "
        f"was preserved, but sandbox {affected} may have changed; inspect the "
        "sandbox, repair the failure, and retry."
    )


def test_explicit_sync_reports_both_fixed_namespaces_without_native_forwarding(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    calls = []
    directions = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}, {"name": "box-extra"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            raise AssertionError(f"unexpected provider command: {argv!r}")
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout,
            "hostile provider diagnostic and commit subject",
        )

    def outbound(loaded, transport):
        assert loaded is state
        directions.append(("outbound", transport.sandbox_name))
        return _changed_sync()

    def inbound(loaded, operations):
        assert loaded is state
        directions.append(("inbound", operations))
        return InboundSyncResult(
            changed=True,
            updated=(
                InboundSyncRef("main", "2" * 40, "3" * 40),
                InboundSyncRef("topic", None, "4" * 40),
            ),
            removed=(InboundSyncRef("stale", "5" * 40, None),),
        )

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *args, **kwargs: state
    )
    monkeypatch.setattr("libresbx.cli.synchronize_generation_locked", outbound)
    monkeypatch.setattr("libresbx.cli.synchronize_host_heads_locked", inbound)

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    captured = capsys.readouterr()
    assert "sandbox-owned host refs/remotes/sbx/*" not in captured.out
    assert "created refs/remotes/sbx/topic 111111111111" in captured.out
    assert (
        "updated host/main 222222222222 -> 333333333333" in captured.out
    )
    assert "created host/topic 444444444444" in captured.out
    assert "removed host/stale 555555555555" in captured.out
    assert captured.err == ""
    assert [direction for direction, _value in directions] == [
        "outbound",
        "inbound",
    ]
    assert all(call[1] != "sync" for call in calls)


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (("--fetch",), ["fetch"]),
        (("--push",), ["push"]),
        (("--fetch", "--push"), ["fetch", "push"]),
    ],
)
def test_explicit_sync_direction_flags_reach_selected_transfers(
    tmp_path, monkeypatch, flags, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    directions = []

    def run(argv, **_kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            raise AssertionError(f"unexpected provider command: {argv!r}")
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: directions.append("fetch") or _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: directions.append("push") or InboundSyncResult(),
    )

    assert main(
        ["sync", *flags, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    assert directions == expected


@pytest.mark.parametrize("command", ["sync", "stop", "rm"])
@pytest.mark.parametrize("failure_phase", ["entry", "exit"])
@pytest.mark.parametrize(
    "failure_type",
    [OSError, ValueError, GitWorkspaceError],
)
def test_lifecycle_generation_sync_lock_failures_are_bounded(
    tmp_path,
    monkeypatch,
    capsys,
    command,
    failure_phase,
    failure_type,
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    class BrokenLock:
        def __enter__(self):
            if failure_phase == "entry":
                raise failure_type("HOSTILE-LIFECYCLE-LOCK")
            return self

        def __exit__(self, *_args):
            if failure_phase == "exit":
                raise failure_type("HOSTILE-LIFECYCLE-LOCK")
            return False

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *args, **kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.generation_sync_lock", lambda _state: BrokenLock()
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: InboundSyncResult(),
    )
    monkeypatch.setattr("libresbx.cli.discard_generation", lambda *_args: None)

    assert main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.err.strip() == (
        "Sandbox lifecycle synchronization lock failed."
    )
    assert "HOSTILE-LIFECYCLE-LOCK" not in captured.out
    assert "HOSTILE-LIFECYCLE-LOCK" not in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        ({}, "sync requires a LibreSBX-managed sandbox"),
        (
            {MANAGED_LABEL: "true", WORKSPACE_MODE_LABEL: "live-git"},
            "live-mounted Git sandbox",
        ),
        (
            {MANAGED_LABEL: "true", WORKSPACE_MODE_LABEL: "live-non-git"},
            "launched from a Git worktree with isolation enabled",
        ),
        (
            {MANAGED_LABEL: "true", WORKSPACE_MODE_LABEL: "isolated-git"},
            "sync requires a managed isolated Git sandbox",
        ),
    ],
)
def test_explicit_sync_rejects_nonisolated_target_classes_with_host_guidance(
    tmp_path, monkeypatch, capsys, labels, message
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {"labels": labels},
                }
            )
        else:
            raise AssertionError(f"unexpected provider command: {argv!r}")
        return subprocess.CompletedProcess(
            argv, 0, stdout, "hostile raw provider text"
        )

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *args, **kwargs: None
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    error = capsys.readouterr().err
    assert message in error
    assert "hostile raw provider text" not in error


@pytest.mark.parametrize(
    ("names", "selector", "message"),
    [
        ((), "missing", "No sandboxes match selector 'missing'"),
        (("box-one", "box-two"), "box", "matches 2 sandboxes"),
    ],
)
def test_explicit_sync_rejects_missing_and_ambiguous_selectors_before_mutation(
    tmp_path, capsys, names, selector, message
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = (
            json.dumps([{"name": name} for name in names])
            if argv[1] == "list"
            else json.dumps({"status": "Running", "active_config": {"labels": {}}})
        )
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout,
            "hostile raw selector diagnostic",
        )

    assert main(
        ["sync", selector],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    error = capsys.readouterr().err
    assert message in error
    assert "run 'sbx ls /'" in error
    assert "retry with an exact name" in error
    assert "hostile raw selector diagnostic" not in error
    assert all(call[1] != "sync" for call in calls)


@pytest.mark.parametrize("records", [[], [{"name": "box"}], [{"name": "a"}, {"name": "b"}]])
def test_explicit_sync_rejects_root_selector_without_provider_activity(
    tmp_path, capsys, records
):
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    assert main(
        ["sync", "/"],
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "does not accept '/'" in captured.err
    assert "run 'sbx ls /'" in captured.err
    assert "retry with an exact name" in captured.err
    assert calls == []


@pytest.mark.parametrize(
    "argv", [["sync", "--help"], ["help", "sync"]]
)
def test_explicit_sync_help_routes_through_real_main(capsys, argv):
    assert main(argv, environment={}) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    normalized = " ".join(captured.out.split())
    for fact in (
        "Usage: sbx sync [SELECTOR] [--all] [--fetch] [--push]",
        "committed branches",
        "publish first",
        "Use --fetch to return guest branches to the host only",
        "--push to send host branches into the guest only",
        "both directions in fetch-then-push order",
        "Neither phase checks out or merges",
        "existing launch directory",
        "SELECTOR is omitted",
        "current launch directory",
        "Without --all, exactly one sandbox must match",
        "every sandbox matched by SELECTOR",
        "use / as SELECTOR to synchronize every discovered sandbox",
        "git branch -r",
        "git log sbx/main",
        "git merge sbx/main",
        "sbx-<hex>",
        "host/<branch> in the guest",
        "not atomic",
        "retrying is safe",
        "may remain running",
        "Synchronization hooks are host-side scripts",
        "LIBRESBX_GUEST_EXEC",
        "configuration order",
        "later hooks do not run",
        "completed work is not rolled back",
        "run `sbx ls /`, then retry with an exact name",
    ):
        assert fact in normalized


def test_sync_unknown_option_points_to_command_help(capsys):
    assert main(["sync", "--bogus"], environment={}) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == (
        "sync does not support option '--bogus'; use 'sbx help sync'"
    )


@pytest.mark.parametrize("argv", [["ports", "--help"], ["help", "ports"]])
def test_ports_help_routes_through_real_main(capsys, argv):
    assert main(argv, environment={}) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    normalized = " ".join(captured.out.split())
    assert "Usage: sbx ports [SANDBOX] [OPTIONS]" in normalized
    assert "[[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]" in normalized
    assert "--publish SPEC" in normalized
    assert "--unpublish SPEC" in normalized
    assert "+SPEC" in normalized
    assert "-SPEC" in normalized


def test_ports_rejects_mixed_mutations_before_runtime(capsys, monkeypatch):
    monkeypatch.setattr(
        cli,
        "discover_microsandbox",
        lambda **_kwargs: pytest.fail("mixed ports mutation reached provider discovery"),
    )

    assert main(
        ["ports", "box", "--publish", "8080", "--unpublish", "3000:8080"],
        environment={},
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot be used together" in captured.err


@pytest.mark.parametrize(
    "argv",
    [
        ["git-sync"],
        ["git-sync", "--help"],
        ["help", "git-sync"],
    ],
)
def test_retired_git_sync_is_rejected_before_provider_or_workload(
    capsys,
    argv,
):
    calls = []

    def run(provider_argv, **_kwargs):
        calls.append(tuple(provider_argv))
        raise AssertionError("retired spelling reached provider")

    assert main(
        argv,
        environment={},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "'git-sync' was renamed to 'sync'" in captured.err
    assert calls == []


@pytest.mark.parametrize("selector_kind", ["fragment", "directory", "default"])
def test_explicit_sync_preserves_unique_name_and_launch_directory_selectors(
    tmp_path, monkeypatch, capsys, selector_kind
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    source = tmp_path / "source repo"
    source.mkdir()
    state = _named_isolated_state(tmp_path, state, "box-one")
    selected_labels = dict(document["active_config"]["labels"])
    selected_labels[HOST_CWD_LABEL] = str(source)
    selected_document = {
        **document,
        "active_config": {"labels": selected_labels},
    }
    other_document = {
        **document,
        "active_config": {
            "labels": {
                **selected_labels,
                HOST_CWD_LABEL: str(tmp_path / "other"),
            }
        },
    }
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-one"}, {"name": "box-two"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                selected_document if argv[-1] == "box-one" else other_document
            )
        else:
            raise AssertionError(argv)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation",
        lambda _layout, *, sandbox_name, labels: (
            state if sandbox_name == "box-one" else None
        ),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: InboundSyncResult(),
    )
    if selector_kind == "fragment":
        argv = ["sync", "one"]
    elif selector_kind == "directory":
        argv = ["sync", str(source)]
    else:
        monkeypatch.chdir(source)
        argv = ["sync"]

    assert main(
        argv,
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == ""
    assert all(call[1] != "sync" for call in calls)


@pytest.mark.parametrize(
    ("match_count", "message"),
    [(0, "No sandboxes match selector"), (2, "matches 2 sandboxes")],
)
def test_explicit_sync_default_directory_requires_exactly_one_match(
    tmp_path, monkeypatch, capsys, match_count, message
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.chdir(source)
    records = [{"name": "box-one"}, {"name": "box-two"}]

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps(records)
        elif argv[1] == "inspect":
            index = next(
                index
                for index, record in enumerate(records)
                if record["name"] == argv[-1]
            )
            matches = index < match_count
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            MANAGED_LABEL: "true",
                            HOST_CWD_LABEL: (
                                str(source) if matches else str(tmp_path / "other")
                            ),
                        }
                    },
                }
            )
        else:
            raise AssertionError(argv)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    assert main(
        ["sync"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    error = capsys.readouterr().err
    assert message in error
    assert "run 'sbx ls /'" in error
    assert "retry with an exact name" in error


@pytest.mark.parametrize("argv", [["sync", "--all"], ["sync", ".", "--all"]])
def test_explicit_sync_all_defaults_to_current_launch_directory(
    tmp_path, monkeypatch, capsys, argv
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.chdir(source)
    state, document, _prefix = _isolated_runtime(tmp_path)
    states = {
        name: _named_isolated_state(tmp_path, state, name)
        for name in ("box-one", "box-two")
    }
    labels = dict(document["active_config"]["labels"])
    records = [{"name": name} for name in (*states, "other")]
    synchronized = []

    def run(provider_argv, **_kwargs):
        if provider_argv[1] == "list":
            stdout = json.dumps(records)
        elif provider_argv[1] == "inspect":
            selected_labels = {
                **labels,
                HOST_CWD_LABEL: (
                    str(source)
                    if provider_argv[-1] in states
                    else str(tmp_path / "other")
                ),
            }
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {"labels": selected_labels},
                }
            )
        else:
            raise AssertionError(provider_argv)
        return subprocess.CompletedProcess(provider_argv, 0, stdout, "")

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation",
        lambda _layout, *, sandbox_name, labels: states.get(sandbox_name),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda selected, *_args: (
            synchronized.append(selected.manifest.sandbox_name)
            or _unchanged_sync()
        ),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: InboundSyncResult(),
    )

    assert main(
        argv,
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert synchronized == ["box-one", "box-two"]


@pytest.mark.parametrize(
    ("outcome", "stream", "required"),
    [
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.MAY_BE_PARTIAL,
                inbound=SyncDirectionState.SKIPPED,
                runtime=SyncRuntimeState.RUNNING,
                outbound_failure_category="ref-transaction",
            ),
            "err",
            (
                "may be partial (ref transaction)",
                "retry is safe and converges the owned namespaces",
                "was skipped",
            ),
        ),
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.COMPLETED,
                inbound=SyncDirectionState.FAILED,
                runtime=SyncRuntimeState.RUNNING,
                inbound_failure_category="transport",
            ),
            "err",
            ("Host branch import", "retry is safe"),
        ),
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.COMPLETED,
                inbound=SyncDirectionState.COMPLETED,
                runtime=SyncRuntimeState.RUNNING,
                inbound_failure_category="raw hostile category",
                host_cleanup_failed=True,
            ),
            "err",
            ("synchronization results are retained", "retry is safe"),
        ),
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.COMPLETED,
                inbound=SyncDirectionState.FAILED,
                runtime=SyncRuntimeState.UNCERTAIN,
                inbound_failure_category="object-check",
                host_cleanup_failed=True,
            ),
            "err",
            ("runtime state is uncertain", "may remain running"),
        ),
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.COMPLETED,
                inbound=SyncDirectionState.COMPLETED,
                runtime=SyncRuntimeState.UNCERTAIN,
            ),
            "err",
            ("runtime state is uncertain",),
        ),
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.FAILED,
                inbound=SyncDirectionState.SKIPPED,
                runtime=SyncRuntimeState.UNCERTAIN,
                outbound_failure_category="transport",
            ),
            "err",
            (
                "failed (transport)",
                "retry is safe and converges the owned namespaces",
                "was skipped",
                "runtime state is uncertain",
            ),
        ),
        (
            MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.COMPLETED,
                inbound=SyncDirectionState.COMPLETED,
                runtime=SyncRuntimeState.RUNNING,
                guest_cleanup_failed=True,
            ),
            "out",
            ("Guest temporary-file cleanup was incomplete",),
        ),
    ],
)
def test_explicit_sync_composite_reporting_is_truthful_bounded_and_safe(
    tmp_path, capsys, outcome, stream, required
):
    state, _document, _prefix = _isolated_runtime(tmp_path)

    cli._report_explicit_sync(
        "box",
        SimpleNamespace(state=state),
        outcome,
    )

    captured = capsys.readouterr()
    output = getattr(captured, stream)
    assert all(text in output for text in required)
    assert "raw hostile category" not in output
    assert len(output.splitlines()) <= 5
    assert getattr(captured, "out" if stream == "err" else "err") == ""


def test_explicit_sync_renders_one_bounded_terminal_safe_hook_diagnostic(
    tmp_path, capsys
):
    state, _document, _prefix = _isolated_runtime(tmp_path)
    hook = SyncHook(
        name="publish",
        executable="/hooks/publish",
        config_path="/project/.libresbx/config.toml",
        config_line=4,
    )
    outcome = MicrosandboxSyncOutcome(
        outbound=SyncDirectionState.NOT_REQUESTED,
        inbound=SyncDirectionState.NOT_REQUESTED,
        runtime=SyncRuntimeState.RUNNING,
        hook_outcome=SyncHooksOutcome(
            hooks=(
                SyncHookOutcome(
                    hook=hook,
                    command=CommandOutcome(exit_code=1),
                    stdout=b"stdout must not be shown\n",
                    stderr=(
                        b"hostile earlier line\n"
                        + b"\x1b[31mFailure:\x1b[0m locked\noperation "
                        + (b"x" * 1000)
                    ),
                ),
            ),
            failure="sync hook 'publish' exited with status 1",
            host_may_have_changed=True,
        ),
    )

    cli._report_explicit_sync("box", SimpleNamespace(state=state), outcome)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "stdout must not be shown" not in captured.err
    assert "hostile earlier line" not in captured.err
    assert "\x1b" not in captured.err
    diagnostic = (
        captured.err.split("Hook diagnostic: ", 1)[1]
        .partition("\n")[0]
        .removesuffix(".")
    )
    assert diagnostic.startswith("operation ")
    assert len(diagnostic) == 240


def test_explicit_sync_uses_hook_stdout_only_when_stderr_is_empty(
    tmp_path, capsys
):
    state, _document, _prefix = _isolated_runtime(tmp_path)
    hook = SyncHook(
        name="publish",
        executable="/hooks/publish",
        config_path="/project/.libresbx/config.toml",
        config_line=4,
    )
    outcome = MicrosandboxSyncOutcome(
        outbound=SyncDirectionState.NOT_REQUESTED,
        inbound=SyncDirectionState.NOT_REQUESTED,
        runtime=SyncRuntimeState.RUNNING,
        hook_outcome=SyncHooksOutcome(
            hooks=(
                SyncHookOutcome(
                    hook=hook,
                    command=CommandOutcome(exit_code=1),
                    stdout=b"Failure: stdout-only detail\n",
                ),
            ),
            failure="sync hook 'publish' exited with status 1",
            host_may_have_changed=True,
        ),
    )

    cli._report_explicit_sync("box", SimpleNamespace(state=state), outcome)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Hook diagnostic: Failure: stdout-only detail." in captured.err


@pytest.mark.parametrize(
    "hook_outcome",
    (
        SyncHooksOutcome(
            failure="sync hook did not start",
            host_may_have_changed=False,
        ),
        SyncHooksOutcome(
            hooks=(
                SyncHookOutcome(
                    hook=SyncHook(
                        name="publish",
                        executable="/hooks/publish",
                        config_path="/project/.libresbx/config.toml",
                        config_line=4,
                    ),
                    command=CommandOutcome(exit_code=1),
                ),
            ),
            failure="sync hook 'publish' exited with status 1",
            host_may_have_changed=True,
        ),
    ),
)
def test_explicit_sync_keeps_generic_hook_failure_without_diagnostic(
    tmp_path, capsys, hook_outcome
):
    state, _document, _prefix = _isolated_runtime(tmp_path)
    outcome = MicrosandboxSyncOutcome(
        outbound=SyncDirectionState.NOT_REQUESTED,
        inbound=SyncDirectionState.NOT_REQUESTED,
        runtime=SyncRuntimeState.RUNNING,
        hook_outcome=hook_outcome,
    )

    cli._report_explicit_sync("box", SimpleNamespace(state=state), outcome)

    captured = capsys.readouterr()
    assert captured.out == ""
    expected_state = (
        "Synchronization hook effects may have been retained."
        if hook_outcome.host_may_have_changed
        else "No synchronization hook was started."
    )
    assert captured.err.splitlines() == [
        "Git synchronization for box:",
        f"Synchronization hook failed: {hook_outcome.failure}. "
        f"{expected_state}",
    ]


def test_bulk_sync_failure_report_attributes_the_sandbox(tmp_path, capsys):
    hooks = cli._provider_lifecycle_hooks(
        StateLayout(str(tmp_path / "state")),
        "/usr/bin/msb",
        {},
    )

    hooks.report_explicit_sync_failure(
        "unmanaged",
        InfrastructureFailure(
            "sync requires a LibreSBX-managed sandbox",
            stream=OutputStream.STDERR,
        ),
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Git synchronization for unmanaged:\n"
        "sync requires a LibreSBX-managed sandbox\n"
    )


def test_lifecycle_hooks_ignore_obsolete_session_context_ids(
    tmp_path, monkeypatch
):
    context = SessionHostContext(sync_required=True, autostop=False)
    monkeypatch.setattr(
        cli,
        "list_session_host_contexts",
        lambda *_args: (("codex", context), ("2", context)),
    )
    hooks = cli._provider_lifecycle_hooks(
        StateLayout(str(tmp_path / "state")),
        "/usr/bin/msb",
        {},
        session_provider=object(),
    )

    assert hooks.list_session_contexts("box") == ((SessionId("2"), context),)


@pytest.mark.parametrize(
    ("reason", "guidance"),
    (
        (SyncBlockedReason.LIVE_SESSION, "detachable workload is still live"),
        (SyncBlockedReason.UNCERTAIN_SESSION, "session state is uncertain"),
        (
            SyncBlockedReason.PENDING_RECONCILIATION,
            "pending reconciliation",
        ),
    ),
)
def test_explicit_sync_reports_typed_deferral_with_retry_guidance(
    tmp_path, capsys, reason, guidance
):
    state, _document, _prefix = _isolated_runtime(tmp_path)
    cli._report_explicit_sync(
        "box",
        SimpleNamespace(state=state),
        MicrosandboxSyncOutcome(
            outbound=SyncDirectionState.SKIPPED,
            inbound=SyncDirectionState.SKIPPED,
            runtime=SyncRuntimeState.RUNNING,
            blocked_reason=reason,
        ),
    )

    rendered = capsys.readouterr().err
    assert guidance in rendered
    assert "retry" in rendered
    assert "failed (host operation)" not in rendered


def test_explicit_sync_reports_removed_remote_refs(tmp_path, capsys):
    state, _document, prefix = _isolated_runtime(tmp_path)
    result = DirectSyncResult(
        prefix,
        (),
        (
            DirectSyncRef(
                b"refs/remotes/sbx/main",
                "a" * 40,
                None,
            ),
        ),
        "0" * 64,
    )
    outcome = MicrosandboxSyncOutcome(
        outbound=SyncDirectionState.COMPLETED,
        inbound=SyncDirectionState.COMPLETED,
        runtime=SyncRuntimeState.RUNNING,
        outbound_result=result,
    )

    cli._report_explicit_sync(
        "box",
        SimpleNamespace(state=state),
        outcome,
    )

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "removed refs/remotes/sbx/main aaaaaaaaaaaa" in captured.out


def test_explicit_sync_omits_unchanged_sandbox_header(tmp_path, capsys):
    state, _document, _prefix = _isolated_runtime(tmp_path)
    cli._report_explicit_sync(
        "box",
        SimpleNamespace(state=state),
        MicrosandboxSyncOutcome(
            outbound=SyncDirectionState.COMPLETED,
            inbound=SyncDirectionState.COMPLETED,
            runtime=SyncRuntimeState.RUNNING,
            outbound_result=_unchanged_sync(),
            inbound_result=InboundSyncResult(),
        ),
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_explicit_sync_suppresses_raw_outbound_failure_diagnostics(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = (
            json.dumps([{"name": "box"}])
            if argv[1] == "list"
            else json.dumps(document)
        )
        return subprocess.CompletedProcess(
            argv, 0, stdout, "raw hostile provider subject"
        )

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *args, **kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            GitWorkspaceError("raw hostile guest subject")
        ),
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    error = capsys.readouterr().err
    assert "failed (host operation)" in error
    assert "guest host/* was skipped" in error
    assert "retry is safe and converges the owned namespaces" in error
    assert "raw hostile" not in error
    assert all(call[1] != "sync" for call in calls)


@pytest.mark.parametrize(
    ("failure_stage", "inspect_failure"),
    [
        ("version", None),
        ("list", None),
        ("inspect", 1),
        ("refreshed-inspect", 2),
    ],
)
def test_explicit_sync_suppresses_hostile_early_provider_failures(
    tmp_path, monkeypatch, capsys, failure_stage, inspect_failure
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    calls = []
    inspections = 0

    def run(argv, **kwargs):
        nonlocal inspections
        calls.append(tuple(argv))
        operation = argv[1] if len(argv) > 1 else ""
        if tuple(argv)[1:] == ("--version",):
            if failure_stage == "version":
                return subprocess.CompletedProcess(
                    argv, 9, "HOSTILE-VERSION-STDOUT", "HOSTILE-VERSION-STDERR"
                )
            return subprocess.CompletedProcess(
                argv, 0, "microsandbox 0.6.8\n", ""
            )
        if operation == "list":
            if failure_stage == "list":
                return subprocess.CompletedProcess(
                    argv, 9, "HOSTILE-LIST-STDOUT", "HOSTILE-LIST-STDERR"
                )
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": "box"}]), ""
            )
        if operation == "inspect":
            inspections += 1
            if inspections == inspect_failure:
                return subprocess.CompletedProcess(
                    argv, 9, "HOSTILE-INSPECT-STDOUT", "HOSTILE-INSPECT-STDERR"
                )
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        raise AssertionError(argv)

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Git synchronization failed (provider)." in captured.err
    assert "HOSTILE-" not in captured.err
    assert all(call[1] != "sync" for call in calls if len(call) > 1)


@pytest.mark.parametrize("exception_type", [OSError, ValueError])
@pytest.mark.parametrize(
    "failure_stage",
    ["version", "list", "inspect", "refreshed-inspect", "start", "stop"],
)
def test_explicit_sync_suppresses_hostile_provider_exceptions(
    tmp_path, monkeypatch, capsys, exception_type, failure_stage
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(
        tmp_path, status="Stopped" if failure_stage in {"start", "stop"} else "Running"
    )
    inspections = 0

    def run(argv, **kwargs):
        nonlocal inspections
        operation = "version" if tuple(argv)[1:] == ("--version",) else argv[1]
        if operation == "inspect":
            inspections += 1
        if operation == failure_stage or (
            failure_stage == "refreshed-inspect" and inspections == 2
        ):
            raise exception_type(f"HOSTILE-{failure_stage.upper()}-EXCEPTION")
        if operation == "version":
            return subprocess.CompletedProcess(argv, 0, "microsandbox 0.6.8\n", "")
        if operation == "list":
            stdout = json.dumps([{"name": "box"}])
        elif operation == "inspect":
            stdout = json.dumps(
                {
                    **document,
                    "status": (
                        "Running"
                        if failure_stage == "stop" and run.started
                        else document["status"]
                    ),
                }
            )
        elif operation == "start":
            run.started = True
            stdout = ""
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    run.started = False

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: InboundSyncResult(),
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    if failure_stage in {"version", "list", "inspect", "refreshed-inspect"}:
        assert "Git synchronization failed (provider)." in captured.err
    else:
        assert "runtime state is uncertain" in captured.err
    assert "HOSTILE-" not in captured.err


def test_explicit_sync_production_runner_keeps_completed_inbound_on_guest_cleanup(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    executable = home / ".local" / "bin" / "msb"
    executable.parent.mkdir(parents=True)
    state, document, _prefix = _isolated_runtime(tmp_path)
    _production_sync_msb(executable, document, remove_status=9)
    host_temporary = tmp_path / "host-heads.bundle"

    def inbound(_state, operations):
        host_temporary.write_bytes(b"bundle")
        guest_cleanup_failed = False
        try:
            operations.copy_bundle(str(host_temporary), "/tmp/heads.bundle")
            operations.execute("/workspace", ("git", "status"))
        finally:
            try:
                operations.remove_temporary("/tmp/heads.bundle")
            except GitSyncFailure:
                guest_cleanup_failed = True
            finally:
                host_temporary.unlink()
        return InboundSyncResult(
            changed=True,
            guest_cleanup_failed=guest_cleanup_failed,
            updated=(InboundSyncRef("main", "2" * 40, "3" * 40),),
        )

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr("libresbx.cli.synchronize_host_heads_locked", inbound)

    assert main(["sync", "box"], environment={"HOME": str(home)}) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "updated host/main 222222222222 -> 333333333333" in captured.out
    assert "Guest temporary-file cleanup was incomplete" in captured.out
    assert not host_temporary.exists()


@pytest.mark.parametrize("stage", ["copy", "prepare", "exec"])
def test_explicit_sync_production_runner_bounds_guest_provider_output(
    tmp_path, monkeypatch, capsys, stage
):
    home = tmp_path / "home"
    executable = home / ".local" / "bin" / "msb"
    executable.parent.mkdir(parents=True)
    state, document, _prefix = _isolated_runtime(tmp_path)
    _production_sync_msb(executable, document)
    bounded_calls = []
    limits = SyncLimits()

    def overflowing_bounded(argv, **kwargs):
        bounded_calls.append(tuple(argv))
        if stage == "prepare" and argv[1] == "copy":
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return subprocess.CompletedProcess(
            argv,
            0,
            b"",
            b"HOSTILE-GUEST-OUTPUT" + b"x" * limits.stderr_bytes,
        )

    def inbound(_state, operations):
        if stage in {"copy", "prepare"}:
            operations.copy_bundle("/host/heads.bundle", "/tmp/heads.bundle")
        else:
            operations.execute("/workspace", ("git", "status"))
        return InboundSyncResult()

    monkeypatch.setattr(
        "libresbx.microsandbox_backend._run_with_bounded_output",
        overflowing_bounded,
    )
    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr("libresbx.cli.synchronize_host_heads_locked", inbound)

    assert main(["sync", "box"], environment={"HOME": str(home)}) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "failed (resource limit)" in captured.err
    assert "HOSTILE-GUEST-OUTPUT" not in captured.err
    assert len(bounded_calls) == (2 if stage == "prepare" else 1)
    if stage == "prepare":
        assert bounded_calls[-1][-4:] == (
            "chmod",
            "0444",
            "--",
            "/tmp/heads.bundle",
        )


@pytest.mark.parametrize("failure_stage", ["start", "stop", "copy", "exec"])
def test_explicit_sync_suppresses_hostile_later_provider_failures(
    tmp_path, monkeypatch, capsys, failure_stage
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(
        tmp_path, status="Stopped" if failure_stage in {"start", "stop"} else "Running"
    )
    calls = []
    runtime_status = document["status"]

    def run(argv, **kwargs):
        nonlocal runtime_status
        calls.append(tuple(argv))
        operation = argv[1]
        if operation == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": "box"}]), ""
            )
        if operation == "inspect":
            inspected = {**document, "status": runtime_status}
            return subprocess.CompletedProcess(argv, 0, json.dumps(inspected), "")
        if operation == "start":
            if failure_stage == "start":
                return subprocess.CompletedProcess(
                    argv, 9, "HOSTILE-START-STDOUT", "HOSTILE-START-STDERR"
                )
            runtime_status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            if failure_stage == "stop":
                return subprocess.CompletedProcess(
                    argv, 9, "HOSTILE-STOP-STDOUT", "HOSTILE-STOP-STDERR"
                )
            runtime_status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation in {"copy", "exec"}:
            if operation == failure_stage:
                return subprocess.CompletedProcess(
                    argv,
                    9,
                    f"HOSTILE-{operation.upper()}-STDOUT",
                    f"HOSTILE-{operation.upper()}-STDERR",
                )
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    def inbound(_state, operations):
        if failure_stage == "copy":
            operations.copy_bundle("/host/bundle", "/guest/bundle")
        elif failure_stage == "exec":
            operations.execute("/workspace", ("git", "status"))
        return InboundSyncResult()

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        inbound,
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "HOSTILE-" not in captured.err
    if failure_stage == "start":
        assert "failed (host operation)" in captured.err
    elif failure_stage in {"copy", "exec"}:
        assert "failed (transport)" in captured.err
    if failure_stage in {"start", "stop"}:
        assert "runtime state is uncertain" in captured.err
    assert all(call[1] != "sync" for call in calls)


@pytest.mark.parametrize("outbound_state", ["completed", "partial"])
def test_explicit_sync_restore_failure_preserves_direction_facts_and_order(
    tmp_path, monkeypatch, capsys, outbound_state
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    calls = []
    runtime_status = "Stopped"

    def run(argv, **kwargs):
        nonlocal runtime_status
        calls.append(tuple(argv))
        operation = argv[1]
        if operation == "list":
            stdout = json.dumps([{"name": "box"}])
        elif operation == "inspect":
            stdout = json.dumps({**document, "status": runtime_status})
        elif operation == "start":
            runtime_status = "Running"
            stdout = ""
        elif operation == "stop":
            return subprocess.CompletedProcess(
                argv, 9, "HOSTILE-RESTORE-OUT", "HOSTILE-RESTORE-ERR"
            )
        else:
            raise AssertionError(argv)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def outbound(*_args):
        if outbound_state == "partial":
            failure = GitSyncFailure(
                "ref-transaction", refs_may_have_changed=True
            )
            raise InfrastructureFailure(str(failure)) from failure
        return _unchanged_sync()

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr("libresbx.cli.synchronize_generation_locked", outbound)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: InboundSyncResult(),
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    if outbound_state == "completed":
        first = captured.err.index("runtime state is uncertain")
        second = first
    else:
        first = captured.err.index("failed and may be partial")
        second = captured.err.index("was skipped")
    restored = captured.err.index("runtime state is uncertain")
    assert first <= second <= restored
    assert "HOSTILE-" not in captured.err
    assert sum(call[1] == "stop" for call in calls) == 1
    assert all(call[1] != "sync" for call in calls)


def test_explicit_sync_combined_inbound_and_restore_failure_orders_safe_facts(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    calls = []
    runtime_status = "Stopped"

    def run(argv, **kwargs):
        nonlocal runtime_status
        calls.append(tuple(argv))
        operation = argv[1]
        if operation == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": "box"}]), ""
            )
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps({**document, "status": runtime_status}), ""
            )
        if operation == "start":
            runtime_status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            return subprocess.CompletedProcess(
                argv, 7, "HOSTILE-COMBINED-STDOUT", "HOSTILE-COMBINED-STDERR"
            )
        raise AssertionError(argv)

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation", lambda *_args, **_kwargs: state
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *_args: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_host_heads_locked",
        lambda *_args: (_ for _ in ()).throw(
            GitWorkspaceError("HOSTILE-COMBINED-GUEST")
        ),
    )

    assert main(
        ["sync", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "HOSTILE-COMBINED" not in captured.err
    inbound = captured.err.index("Host branch import")
    retry = captured.err.index("retry is safe")
    uncertain = captured.err.index("runtime state is uncertain")
    assert inbound < retry < uncertain
    assert "may remain running" in captured.err
    assert sum(call[1] == "stop" for call in calls) == 1
    assert all(call[1] != "sync" for call in calls)
@pytest.mark.parametrize(
    ("argv", "stdin_tty", "uses_pty"),
    (
        (["codex"], True, True),
        (["claude"], True, True),
        (["--template", "codex", "bash"], True, False),
        (["--template", "claude", "bash"], True, False),
        (["codex"], False, False),
        (["echo", "ordinary"], True, False),
    ),
)
def test_cli_activates_host_paste_only_for_unoverridden_tty_agents(
    tmp_path, monkeypatch, argv, stdin_tty, uses_pty
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    executable = _executable(home / ".local" / "bin" / "msb")
    ordinary_calls = []
    pty_calls = []

    def run(arguments, **kwargs):
        arguments = tuple(arguments)
        ordinary_calls.append((arguments, kwargs))
        if arguments == (str(executable), "--version"):
            stdout = "msb 0.6.8\n"
        elif arguments[1:3] == ("image", "pull"):
            stdout = ""
        elif arguments[1:3] == ("image", "inspect"):
            stdout = json.dumps(
                {
                    "reference": arguments[3],
                    "digest": "sha256:" + "d" * 64,
                    "config": {"labels": {}},
                }
            )
        elif arguments[1:4] == ("list", "--format", "json"):
            stdout = "[]"
        else:
            stdout = ""
        return subprocess.CompletedProcess(arguments, 0, stdout, "")

    def pty_run(arguments, **kwargs):
        pty_calls.append((tuple(arguments), kwargs))
        return 23

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: stdin_tty)
    outcome = main(
        argv,
        environment={"HOME": str(home), "PATH": ""},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=run,
            pty_run=pty_run,
        ),
    )

    if uses_pty:
        assert outcome == 23
        assert len(pty_calls) == 1
        command = pty_calls[0][0]
        assert "--tty" in command
        separator = command.index("--")
        agent = argv[0]
        assert os.path.basename(command[separator + 1]) == agent
        assert callable(pty_calls[0][1]["paste"])
    else:
        assert outcome == 0
        assert pty_calls == []
        assert any(call[0][1] == "exec" for call in ordinary_calls)


def test_direct_sync_report_escapes_raw_ref_bytes_without_reading_commits(
    tmp_path, monkeypatch, capsys
):
    state, _document, prefix = _isolated_runtime(tmp_path)
    calls = []
    monkeypatch.setattr(
        "libresbx.git_return.subprocess.run",
        lambda *args, **kwargs: calls.append(args) or pytest.fail(
            "reporting must not launch per-ref processes"
        ),
    )
    names = (
        b"refs/remotes/sbx/c1-\xc2\x9b",
        b"refs/remotes/sbx/bidi-\xe2\x80\xae",
        b"refs/remotes/sbx/invalid-\xff",
    )
    result = DirectSyncResult(
        prefix,
        tuple(DirectSyncRef(name, None, "a" * 40) for name in names),
        (
            DirectSyncRef(
                b"refs/remotes/sbx/deleted",
                "b" * 40,
                None,
            ),
        ),
        "0" * 64,
    )

    cli._report_sync("box", SimpleNamespace(state=state), result)

    output = capsys.readouterr().out
    assert r"c1-\xC2\x9B" in output
    assert r"bidi-\xE2\x80\xAE" in output
    assert r"invalid-\xFF" in output
    assert "removed refs/remotes/sbx/deleted bbbbbbbbbbbb" in output
    assert "removed refs/remotes/sbx/deleted bbbbbbbbbbbb ->" not in output
    assert calls == []


@pytest.mark.parametrize(
    "suffix",
    [b"escape-\x1b", b"return-\r", b"newline-\n", b"back\\slash"],
)
def test_direct_sync_report_ascii_escapes_control_and_backslash_bytes(
    tmp_path, capsys, suffix
):
    state, _document, prefix = _isolated_runtime(tmp_path)
    result = DirectSyncResult(
        prefix,
        (DirectSyncRef(b"refs/remotes/sbx/" + suffix, None, "a" * 40),),
        (),
        "0" * 64,
    )

    cli._report_sync("box", SimpleNamespace(state=state), result)

    output = capsys.readouterr().out
    expected = (
        suffix.replace(b"\\", b"\\\\")
        .replace(b"\x1b", b"\\x1B")
        .replace(b"\r", b"\\x0D")
        .replace(b"\n", b"\\x0A")
        .decode("ascii")
    )
    assert expected in output


def test_direct_sync_report_is_bounded_and_counts_omitted_entries(
    tmp_path, capsys
):
    state, _document, prefix = _isolated_runtime(tmp_path)
    updated = (
        *tuple(
            DirectSyncRef(
                f"refs/remotes/sbx/branch-{index:04d}".encode(),
                None,
                "a" * 40,
            )
            for index in range(4100)
        ),
        DirectSyncRef(
            b"refs/remotes/sbx/aaa/"
            + (b"x" * 100 + b"/") * 10
            + (b"x" * 100),
            None,
            "a" * 40,
        ),
    )

    cli._report_sync(
        "box",
        SimpleNamespace(state=state),
        DirectSyncResult(prefix, updated, (), "0" * 64),
    )

    lines = capsys.readouterr().out.splitlines()
    assert len([line for line in lines if line.startswith("created ")]) == 4096
    assert not any("refs/remotes/sbx/aaa/" in line for line in lines)
    assert lines[-1] == "5 additional ref transition(s) omitted."


def _real_isolated_runtime(
    tmp_path, home, *, cwd_label="/sandboxed-git/real-source"
):
    root = tmp_path / "real-source"
    root.mkdir()
    subprocess.run(("git", "init", "-q", str(root)), check=True)
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "seed",
        ),
        check=True,
    )
    policy = real_plan_workspace(str(root))
    layout = StateLayout(str(home / ".local" / "state" / "libresbx"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="c" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "c" * 64,
        WORKSPACE_MODE_LABEL: "isolated-git",
        CWD_LABEL: cwd_label,
        HOST_CWD_LABEL: str(root),
        GENERATION_LABEL: state.manifest.generation,
    }
    return root, state, {"status": "Running", "active_config": {"labels": labels}}


def test_config_template_is_applied_to_the_created_microsandbox(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    _preview_live_policy(monkeypatch)
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    binary = _executable(home / ".local" / "bin" / "msb")
    source_file = tmp_path / "tool file"
    source_file.write_text("tool")
    source_directory = tmp_path / "tool directory"
    source_directory.mkdir()
    template = tmp_path / "environment"
    template.write_text(
        f'COPY "{source_file}" "/opt/tool file"\n'
        f'COPY "{source_directory}" /opt/tool-directory\n'
    )
    store = ConfigStore(str(project), home=str(home))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(f"template {template}\n")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        if argv[1] == "exec":
            if "chown" in argv and any(
                argument.startswith("--reference=") for argument in argv
            ):
                return subprocess.CompletedProcess(argv, 0, "", "")
            return subprocess.CompletedProcess(argv, 29, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.chdir(project)
    result = main(
        ["true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )
    create = next(argv for argv in calls if argv[1] == "create")

    assert result == 29
    assert create[create.index("--copy-file") + 1] == (
        f"{source_file}:/opt/tool file"
    )
    assert create[create.index("--copy-dir") + 1] == (
        f"{source_directory}:/opt/tool-directory"
    )
    assert create[0] == str(binary)


def test_compatibility_lifecycle_exec_starts_stopped_target(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = '{"status":"Stopped"}'
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "-i", "--env", "TOKEN", "box", "--", "echo", "hello"],
        environment={"HOME": str(home), "TOKEN": "secret"},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert [call[0] for call in calls] == [
        (str(binary), "list", "--format", "json"),
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "start", "--quiet", "box"),
        (
            str(binary), "exec", "--stream", "--env", "TOKEN=secret",
            "box", "--", "echo", "hello",
        ),
    ]
    assert "capture_output" not in calls[-1][1]


def test_compatibility_lifecycle_exec_restarts_crashed_target(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = '{"status":"Crashed"}'
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "-i", "box", "--", "echo", "hello"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert [call[0] for call in calls] == [
        (str(binary), "list", "--format", "json"),
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "restart", "--quiet", "box"),
        (str(binary), "exec", "--stream", "box", "--", "echo", "hello"),
    ]


@pytest.mark.parametrize(
    ("schema", "version", "expected"),
    (
        ("2", "msb 0.6.8\n", 0),
        ("1", "msb 0.6.8\n", 1),
        ("2", "msb 0.6.6\n", 1),
    ),
    ids=("current", "destination-only-schema", "old-msb"),
)
def test_compatibility_lifecycle_exec_admits_exact_header_codex_before_recovery(
    tmp_path, schema, version, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    codex_home = home / ".codex"
    codex_home.mkdir(parents=True)
    id_token_payload = (
        base64.urlsafe_b64encode(
            json.dumps(
                {"https://api.openai.com/auth": {"chatgpt_account_id": "account-1"}}
            ).encode()
        )
        .rstrip(b"=")
        .decode()
    )
    (codex_home / "auth.json").write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "last_refresh": "2026-01-01T00:00:00Z",
                "tokens": {
                    "id_token": f"header.{id_token_payload}.synthetic-sentinel",
                    "access_token": "fresh-access-token",
                    "refresh_token": "",
                    "account_id": "account-1",
                },
            }
        )
    )
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = json.dumps(
                {
                    "status": "Crashed",
                    "active_config": {
                        "labels": {
                            "sbx.codex-boundary-schema": schema,
                            "sbx.codex-auth-mode": "oauth",
                            "sbx.codex-account-id": (
                                microsandbox_backend.load_codex_oauth_credentials(
                                    str(codex_home / "auth.json")
                                ).account_identity
                            ),
                        },
                        "network": {
                            "secrets": {
                                "secrets": [
                                    {
                                        "env_var": "CODEX_OAUTH_ACCESS_TOKEN",
                                        "allowed_hosts": [
                                            {"exact": "chatgpt.com"}
                                        ],
                                    }
                                ]
                            }
                        },
                    },
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "box", "--", "echo", "hello"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(
            run, version=version
        ),
    )

    assert result == expected
    if expected:
        assert [call[0][1] for call in calls] == (
            [] if version == "msb 0.6.6\n" else ["list", "inspect"]
        )
        return
    modify_call = next(call for call in calls if call[0][1] == "modify")
    assert modify_call[0][1:] == (
        "modify",
        "--secret",
        "CODEX_OAUTH_ACCESS_TOKEN@chatgpt.com",
        "box",
    )
    assert modify_call[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"] == (
        "fresh-access-token"
    )
    restart_call = next(
        call for call in calls if call[0][1:3] == ("restart", "--quiet")
    )
    assert restart_call[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"] == (
        "fresh-access-token"
    )
    exec_call = calls[-1]
    assert "CODEX_OAUTH_ACCESS_TOKEN" not in exec_call[1]["env"]
    assert [call[0][1] for call in calls] == [
        "list",
        "inspect",
        "modify",
        "restart",
        "exec",
    ]


def test_compatibility_lifecycle_exec_refreshes_claude_secret_before_recovery(
    tmp_path,
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    claude_home = home / ".claude"
    claude_home.mkdir(parents=True, exist_ok=True)
    (claude_home / ".credentials.json").write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": "fresh-access-token",
                    "expiresAt": 4_000_000_000_000,
                }
            }
        )
    )
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "oauthAccount": {
                    "accountUuid": "account-uuid",
                    "organizationUuid": "organization-uuid",
                }
            }
        )
    )
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = json.dumps(
                {
                    "status": "Crashed",
                    "active_config": {
                        "labels": {
                            "sbx.claude-boundary-schema": "2",
                            "sbx.claude-auth-mode": "oauth",
                            "sbx.claude-account-id": (
                                microsandbox_backend.load_claude_oauth_credentials(
                                    str(claude_home / ".credentials.json"),
                                    str(home / ".claude.json"),
                                ).account_identity
                            ),
                        },
                        "network": {
                            "secrets": {
                                "secrets": [
                                    {
                                        "env_var": "CLAUDE_CODE_OAUTH_TOKEN",
                                        "allowed_hosts": [
                                            {"exact": "api.anthropic.com"}
                                        ],
                                    }
                                ]
                            }
                        },
                    },
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "box", "--", "echo", "hello"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    modify_call = next(call for call in calls if call[0][1] == "modify")
    assert modify_call[0][1:] == (
        "modify",
        "--secret",
        "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com",
        "box",
    )
    assert modify_call[1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == (
        "fresh-access-token"
    )
    restart_call = next(
        call for call in calls if call[0][1:3] == ("restart", "--quiet")
    )
    assert restart_call[1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == (
        "fresh-access-token"
    )
    exec_call = calls[-1]
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in exec_call[1]["env"]
    assert [call[0][1] for call in calls] == [
        "list",
        "inspect",
        "modify",
        "restart",
        "exec",
    ]


def test_compatibility_lifecycle_exec_leaves_unrecoverable_secret_missing(
    tmp_path,
):
    """A declared secret with no host-side reload source (e.g. a bare API
    key the current shell no longer exports) is left for Microsandbox's own
    error to explain, rather than being silently dropped or invented."""

    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = json.dumps(
                {
                    "status": "Stopped",
                    "active_config": {
                        "labels": {},
                        "network": {
                            "secrets": {
                                "secrets": [
                                    {
                                        "env_var": "OPENAI_API_KEY",
                                        "allowed_hosts": [
                                            {"exact": "api.openai.com"}
                                        ],
                                    }
                                ]
                            }
                        },
                    },
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "box", "--", "echo", "hello"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert all(call[0][1] != "modify" for call in calls)
    start_call = next(
        call for call in calls if call[0][1:3] == ("start", "--quiet")
    )
    assert "OPENAI_API_KEY" not in start_call[1]["env"]


def test_compatibility_lifecycle_exec_forwards_present_declared_secret(
    tmp_path,
):
    """A declared secret that the current shell already exports is passed
    through untouched, generically, for any secret name."""

    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = json.dumps(
                {
                    "status": "Crashed",
                    "active_config": {
                        "labels": {},
                        "network": {
                            "secrets": {
                                "secrets": [
                                    {
                                        "env_var": "ANTHROPIC_API_KEY",
                                        "allowed_hosts": [
                                            {"exact": "api.anthropic.com"}
                                        ],
                                    }
                                ]
                            }
                        },
                    },
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "box", "--", "echo", "hello"],
        environment={"HOME": str(home), "ANTHROPIC_API_KEY": "already-set"},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert all(call[0][1] != "modify" for call in calls)
    restart_call = next(
        call for call in calls if call[0][1:3] == ("restart", "--quiet")
    )
    assert restart_call[1]["env"]["ANTHROPIC_API_KEY"] == "already-set"


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty", "mode"),
    [
        (True, True, "--tty"),
        (True, False, "--no-tty"),
        (False, True, "--no-tty"),
    ],
)
def test_compatibility_exec_infers_terminal_only_for_fully_attached_bare_shell(
    tmp_path,
    monkeypatch,
    stdin_tty,
    stdout_tty,
    mode,
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if "list" in argv:
            stdout = '[{"name":"box"}]'
        elif "inspect" in argv:
            stdout = '{"status":"Running"}'
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: stdin_tty)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: stdout_tty)

    result = main(
        ["exec", "box", "--", "/bin/bash"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (
        str(home / ".local" / "bin" / "msb"),
        "exec",
        mode,
        "box",
        "--",
        "/bin/bash",
    )


def test_failed_pre_stop_sync_refuses_stop_and_restores_stopped_target(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: (_ for _ in ()).throw(GitWorkspaceError("guest raced")),
    )

    result = main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert calls.count((str(binary), "stop", "box")) == 1
    error = capsys.readouterr().err
    assert error.strip() == _pre_lifecycle_failure("stop", "host operation")
    assert "guest raced" not in error


def test_failed_pre_stop_report_restores_stopped_target(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, prefix = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: DirectSyncResult(
            RemoteTrackingPrefix("sbx-a"),
            (DirectSyncRef(b"refs/remotes/sbx-a/topic", None, "a" * 40),),
            (),
            "0" * 64,
        ),
    )

    assert main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert capsys.readouterr().err.strip() == _pre_lifecycle_failure(
        "stop", "ref transaction"
    )


def test_lifecycle_runtime_loading_never_performs_seed_io(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    binary = _executable(home / ".local" / "bin" / "msb")
    _root, _state, document = _real_isolated_runtime(
        tmp_path, home, cwd_label="/sandboxed-git/real-source"
    )

    real_open = builtins.open
    real_os_open = os.open
    real_lstat = os.lstat
    real_walk = os.walk

    def reject_seed_path(path):
        try:
            value = os.fsdecode(os.fspath(path))
        except TypeError:
            return
        if "seed.git" in value:
            pytest.fail(f"lifecycle performed seed I/O: {value}")

    def guarded_open(path, *args, **kwargs):
        reject_seed_path(path)
        return real_open(path, *args, **kwargs)

    def guarded_os_open(path, *args, **kwargs):
        reject_seed_path(path)
        return real_os_open(path, *args, **kwargs)

    def guarded_lstat(path, *args, **kwargs):
        reject_seed_path(path)
        return real_lstat(path, *args, **kwargs)

    def guarded_walk(path, *args, **kwargs):
        reject_seed_path(path)
        return real_walk(path, *args, **kwargs)

    def run(argv, **kwargs):
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    monkeypatch.setattr(os, "lstat", guarded_lstat)
    monkeypatch.setattr(os, "walk", guarded_walk)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )

    assert main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0
    assert binary.exists()


def test_isolated_creation_refreshes_git_refs_after_planning(tmp_path, monkeypatch):
    root = tmp_path / "project"
    git = _host_git()
    subprocess.run((git, "init", "-q", "-b", "main", str(root)), check=True)
    subprocess.run(
        (
            git, "-C", str(root), "-c", "user.name=Test",
            "-c", "user.email=test@example.invalid", "commit", "-qm", "seed",
            "--allow-empty",
        ),
        check=True,
    )
    launch = root / "subdir"
    launch.mkdir()
    policy = real_plan_workspace(str(launch))
    layout = StateLayout(str(tmp_path / "state"))
    plan = cli.MicrosandboxPlan.build(
        str(launch), workspace_policy=policy, state_layout=layout,
    )
    states = []
    hooks = cli._isolated_workspace_hooks(plan, policy, layout, active=states)
    subprocess.run((git, "-C", str(root), "branch", "new-branch"), check=True)

    hooks.before_create(())

    manifest = states[0].manifest
    assert manifest.relative_cwd == "subdir"
    assert {head.name for head in manifest.seed_heads} == {
        "refs/heads/main", "refs/heads/new-branch",
    }
    validated = []
    monkeypatch.setattr(
        cli, "validate_guest_repository_copy",
        lambda repository, *_: validated.append(repository),
    )
    hooks.validate_created(None)
    assert validated[0].seed_heads == manifest.seed_heads
    hooks.creation_failed()


def test_managed_reuse_hook_repeatedly_avoids_seed_io(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "init", "-q", "-b", "main", str(root)), check=True)
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "seed",
        ),
        check=True,
    )
    policy = real_plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    plan = cli.MicrosandboxPlan.build(
        str(root), workspace_policy=policy, state_layout=layout
    )
    state = create_generation(
        layout,
        sandbox_name=plan.sandbox_name,
        identity=plan.identity,
        policy=policy,
        created_at="2026-07-24T00:00:00Z",
    )
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: plan.identity,
        WORKSPACE_MODE_LABEL: "isolated-git",
        CWD_LABEL: policy.guest_cwd,
        HOST_CWD_LABEL: str(root),
        GENERATION_LABEL: state.manifest.generation,
    }
    hooks = cli._isolated_workspace_hooks(plan, policy, layout)

    real_open = builtins.open
    real_os_open = os.open
    real_lstat = os.lstat
    real_walk = os.walk

    def reject_seed_path(path):
        try:
            value = os.fsdecode(os.fspath(path))
        except TypeError:
            return
        if "seed.git" in value:
            pytest.fail(f"reuse hook performed seed I/O: {value}")

    def guarded_open(path, *args, **kwargs):
        reject_seed_path(path)
        return real_open(path, *args, **kwargs)

    def guarded_os_open(path, *args, **kwargs):
        reject_seed_path(path)
        return real_os_open(path, *args, **kwargs)

    def guarded_lstat(path, *args, **kwargs):
        reject_seed_path(path)
        return real_lstat(path, *args, **kwargs)

    def guarded_walk(path, *args, **kwargs):
        reject_seed_path(path)
        return real_walk(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    monkeypatch.setattr(os, "lstat", guarded_lstat)
    monkeypatch.setattr(os, "walk", guarded_walk)
    monkeypatch.setattr(
        "libresbx.git_return._validate_seed_snapshot",
        lambda *args, **kwargs: pytest.fail("reuse hook validated seed.git"),
    )

    hooks.validate_reuse(labels)
    hooks.validate_reuse(labels)


@pytest.mark.parametrize("status", ["Running", "Stopped"])
def test_failed_pre_rm_sync_preserves_sandbox_without_invoking_rm(
    tmp_path, monkeypatch, capsys, status
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status=status)
    calls = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(
            argv, 0, stdout, "hostile raw provider diagnostic"
        )

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: (_ for _ in ()).throw(
            GitWorkspaceError("hostile raw guest diagnostic")
        ),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda *args: discarded.append(args),
    )

    assert main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert not any(call[1] == "rm" for call in calls)
    assert discarded == []
    if status == "Stopped":
        assert calls[-2:] == [
            (str(binary), "start", "--quiet", "box"),
            (str(binary), "stop", "box"),
        ]
    error = capsys.readouterr().err
    assert error.strip() == _pre_lifecycle_failure("rm", "host operation")
    assert "hostile" not in error


def test_unforced_rm_refuses_active_workload_before_inspect_sync_or_mutation(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    layout = StateLayout.from_environment({"HOME": str(home)})
    workload = acquire_workload_lease(layout, "box")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: pytest.fail("busy refusal synchronized"),
    )
    try:
        assert main(
            ["rm", "box"],
            environment={"HOME": str(home)},
            microsandbox_dependencies=_microsandbox_dependencies(run),
        ) == 1
    finally:
        workload.release()

    assert [call[1] for call in calls] == ["list"]
    assert "active LibreSBX workload" in capsys.readouterr().err


@pytest.mark.parametrize("workspace_mode", ["live-git", "live-non-git"])
def test_idle_running_rm_stops_managed_live_targets_before_provider_rm(
    tmp_path, workspace_mode
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "d" * 64,
        WORKSPACE_MODE_LABEL: workspace_mode,
        CWD_LABEL: "/host/live",
        HOST_CWD_LABEL: "/host/live",
    }
    calls = []
    running = True

    def run(argv, **kwargs):
        nonlocal running
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {
                    "status": "Running" if running else "Stopped",
                    "active_config": {"labels": labels},
                }
            )
        else:
            stdout = ""
        if argv[1] == "stop":
            running = False
        if argv[1] == "rm" and running:
            return subprocess.CompletedProcess(
                argv, 41, "", "provider refuses running removal"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    assert main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    assert calls[-3:] == [
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "stop", "box"),
        (str(binary), "rm", "box"),
    ]


def test_unforced_rm_preserves_provider_authority_for_unmanaged_running_target(
    tmp_path
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        if argv[1] == "rm":
            return subprocess.CompletedProcess(
                argv, 41, "", "provider refuses running removal"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    assert main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 41

    assert calls[-2:] == [
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "rm", "box"),
    ]
    assert not any(call[1] in {"stop", "start"} for call in calls)


def test_overlapping_client_finishes_cleanup_after_unforced_rm_refusal(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    workload_started = threading.Event()
    finish_workload = threading.Event()
    remover_returned = threading.Event()
    cleanup_finished = threading.Event()
    client_result = []
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        if argv[1] == "exec":
            workload_started.set()
            assert finish_workload.wait(timeout=5)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def synchronize(*args, **kwargs):
        assert remover_returned.is_set()
        cleanup_finished.set()
        return _unchanged_sync()

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked", synchronize
    )

    client = threading.Thread(
        target=lambda: client_result.append(
            main(
                ["exec", "box", "--", "true"],
                environment={"HOME": str(home)},
                microsandbox_dependencies=_microsandbox_dependencies(run),
            )
        )
    )
    client.start()
    try:
        assert workload_started.wait(timeout=5)
        assert main(
            ["rm", "box"],
            environment={"HOME": str(home)},
            microsandbox_dependencies=_microsandbox_dependencies(run),
        ) == 1
        remover_returned.set()
        assert not any(call[1] in {"inspect", "stop", "rm"} for call in calls[2:])
        finish_workload.set()
        assert cleanup_finished.wait(timeout=5)
        client.join(timeout=5)
    finally:
        finish_workload.set()
        client.join(timeout=5)

    assert client_result == [0]
    assert not client.is_alive()


def test_forced_rm_stops_active_workload_once_and_waits_for_every_holder(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    layout = StateLayout.from_environment({"HOME": str(home)})
    first = acquire_workload_lease(layout, "box")
    second = acquire_workload_lease(layout, "box")
    calls = []
    stopped = threading.Event()
    result = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        if argv[1] == "stop":
            stopped.set()
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def remove():
        result.append(
            main(
                ["rm", "--force", "box"],
                environment={"HOME": str(home)},
                microsandbox_dependencies=_microsandbox_dependencies(run),
            )
        )

    thread = threading.Thread(target=remove)
    thread.start()
    try:
        assert stopped.wait(timeout=5)
        assert calls.count((str(binary), "stop", "box")) == 1
        assert not any(call[1] == "rm" for call in calls)
        first.release()
        thread.join(timeout=0.1)
        assert thread.is_alive()
        assert not any(call[1] == "rm" for call in calls)
        second.release()
        thread.join(timeout=5)
    finally:
        first.release()
        second.release()
        thread.join(timeout=5)

    assert result == [0]
    assert calls.count((str(binary), "stop", "box")) == 1
    assert sum(call[1] == "rm" for call in calls) == 1


def test_forced_multi_target_cancellation_can_stop_earlier_target_then_fail(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    layout = StateLayout.from_environment({"HOME": str(home)})
    leases = [
        acquire_workload_lease(layout, name) for name in ("box-a", "box-b")
    ]
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-b"}, {"name": "box-a"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        if argv[1:3] == ("stop", "box-b"):
            return subprocess.CompletedProcess(argv, 9, "", "stop failed")
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: pytest.fail("partial cancellation synchronized"),
    )
    try:
        assert main(
            ["rm", "--all", "--force", "box"],
            environment={"HOME": str(home)},
            microsandbox_dependencies=_microsandbox_dependencies(run),
        ) == 1
    finally:
        for lease in leases:
            lease.release()

    assert (str(binary), "stop", "box-a") in calls
    assert (str(binary), "stop", "box-b") in calls
    assert calls.index((str(binary), "stop", "box-a")) < calls.index(
        (str(binary), "stop", "box-b")
    )
    assert not any(call[1] == "rm" for call in calls)


@pytest.mark.parametrize("failure_mode", ["inspect", "stop"])
def test_forced_multi_target_failure_leaves_affected_clients_to_cleanup(
    tmp_path, monkeypatch, failure_mode
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    template_state, template_document, _prefix = _isolated_runtime(tmp_path)
    states = {}
    documents = {}
    for name in ("box-a", "box-b"):
        manifest = SimpleNamespace(**vars(template_state.manifest))
        manifest.sandbox_name = name
        states[name] = SimpleNamespace(manifest=manifest)
        documents[name] = {
            **template_document,
            "active_config": {
                "labels": {
                    **template_document["active_config"]["labels"],
                }
            },
        }
    started = {name: threading.Event() for name in states}
    finish = {name: threading.Event() for name in states}
    cleaned = {name: threading.Event() for name in states}
    client_results = {name: [] for name in states}
    removal_active = threading.Event()
    calls = []
    calls_lock = threading.Lock()

    def run(argv, **kwargs):
        with calls_lock:
            calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-b"}, {"name": "box-a"}])
        elif argv[1] == "inspect":
            if (
                failure_mode == "inspect"
                and removal_active.is_set()
                and argv[-1] == "box-b"
            ):
                return subprocess.CompletedProcess(
                    argv, 9, "", "inspect failed"
                )
            stdout = json.dumps(documents[argv[-1]])
        else:
            stdout = ""
        if argv[1] == "exec":
            name = next(name for name in states if name in argv)
            started[name].set()
            assert finish[name].wait(timeout=5)
        elif argv[1] == "stop":
            name = argv[-1]
            finish[name].set()
            if failure_mode == "stop" and name == "box-b":
                return subprocess.CompletedProcess(argv, 9, "", "stop failed")
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def load_runtime(_layout, *, sandbox_name, labels):
        return states[sandbox_name]

    def synchronize(state, *args, **kwargs):
        cleaned[state.manifest.sandbox_name].set()
        return _unchanged_sync()

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", load_runtime)
    monkeypatch.setattr(
        "libresbx.cli.generation_sync_lock", lambda _state: nullcontext()
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked", synchronize
    )

    clients = [
        threading.Thread(
            target=lambda name=name: client_results[name].append(
                main(
                    ["exec", "--keepalive", name, "--", "true"],
                    environment={"HOME": str(home)},
                    microsandbox_dependencies=_microsandbox_dependencies(run),
                )
            )
        )
        for name in states
    ]
    try:
        for name, client in zip(states, clients, strict=True):
            client.start()
            assert started[name].wait(timeout=5)
        removal_active.set()
        try:
            assert main(
                ["rm", "--all", "--force", "box"],
                environment={"HOME": str(home)},
                microsandbox_dependencies=_microsandbox_dependencies(run),
            ) == 1
        finally:
            removal_active.clear()
        for event in finish.values():
            event.set()
        assert all(event.wait(timeout=5) for event in cleaned.values())
        for client in clients:
            client.join(timeout=5)
    finally:
        for event in finish.values():
            event.set()
        for client in clients:
            client.join(timeout=5)

    assert client_results == {"box-a": [0], "box-b": [0]}
    assert not any(client.is_alive() for client in clients)
    assert not any(call[1] == "rm" for call in calls)


@pytest.mark.parametrize("status", ["Running", "Stopped"])
def test_managed_rm_refuses_dirty_isolated_worktree_without_force(
    tmp_path, monkeypatch, capsys, status
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status=status)
    calls = []
    sync_calls = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.guest_worktree_is_clean",
        lambda *a, **k: False,
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: sync_calls.append((a, k)),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda *args: discarded.append(args),
    )

    assert main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert not any(call[1] == "rm" for call in calls)
    assert sync_calls == []
    assert discarded == []
    if status == "Stopped":
        assert calls[-2:] == [
            (str(binary), "start", "--quiet", "box"),
            (str(binary), "stop", "box"),
        ]
    error = capsys.readouterr().err
    assert error == (
        "Sandbox 'box' has uncommitted Git changes; commit them to a branch "
        "or retry removal with --force.\n"
    )


def test_managed_rm_force_continues_after_resource_limited_sync(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    calls = []
    discarded = []
    sync_calls = 0

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.guest_worktree_is_clean",
        lambda *a, **k: pytest.fail("forced removal checked worktree cleanliness"),
    )
    def synchronize(*_args, **_kwargs):
        nonlocal sync_calls
        sync_calls += 1
        raise GitSyncFailure("resource-limit")

    monkeypatch.setattr("libresbx.cli.synchronize_generation_locked", synchronize)
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda *args: discarded.append(args),
    )

    assert main(
        ["rm", "--force", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    assert calls[-2:] == [
        (str(binary), "stop", "box"),
        (str(binary), "rm", "--force", "box"),
    ]
    assert sync_calls == 1
    assert discarded
    assert capsys.readouterr().err == (
        "Sandbox 'box': Git synchronization failed (resource limit).\n"
        "Continuing forced removal; some changes may not have synchronized.\n"
    )


@pytest.mark.parametrize("status", ["Running", "Stopped"])
@pytest.mark.parametrize("failure_mode", ["exit", "spawn"])
def test_failed_provider_rm_preserves_state_and_restores_original_status(
    tmp_path, monkeypatch, capsys, status, failure_mode
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status=status)
    calls = []
    discarded = []
    current_status = status

    def run(argv, **kwargs):
        nonlocal current_status
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            document["status"] = current_status
            stdout = json.dumps(document)
        elif argv[1] == "start":
            current_status = "Running"
        elif argv[1] == "stop":
            current_status = "Stopped"
        elif argv[1] == "rm":
            if failure_mode == "spawn":
                raise OSError("hostile raw removal process error")
            return subprocess.CompletedProcess(
                argv, 73, "", "hostile raw removal diagnostic and subject"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda *args: discarded.append(args),
    )

    assert main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert any(call[1] == "rm" for call in calls)
    assert discarded == []
    assert current_status == status
    error = capsys.readouterr().err
    assert error.strip() == _provider_lifecycle_failure("rm")
    assert "hostile" not in error


@pytest.mark.parametrize("workspace_mode", ["live-git", "live-non-git"])
@pytest.mark.parametrize("failure_mode", ["exit", "spawn"])
def test_failed_managed_live_rm_restores_running_status(
    tmp_path, capsys, workspace_mode, failure_mode
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "d" * 64,
        WORKSPACE_MODE_LABEL: workspace_mode,
        CWD_LABEL: "/host/live",
        HOST_CWD_LABEL: "/host/live",
    }
    calls = []
    current_status = "Running"

    def run(argv, **kwargs):
        nonlocal current_status
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(
                {
                    "status": current_status,
                    "active_config": {"labels": labels},
                }
            )
        elif argv[1] == "stop":
            current_status = "Stopped"
        elif argv[1] == "start":
            current_status = "Running"
        elif argv[1] == "rm":
            if failure_mode == "spawn":
                raise OSError("hostile raw removal process error")
            return subprocess.CompletedProcess(
                argv, 73, "", "hostile raw removal diagnostic"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    assert main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == (1 if failure_mode == "spawn" else 73)

    assert current_status == "Running"
    assert calls[-3:] == [
        (str(binary), "stop", "box"),
        (str(binary), "rm", "box"),
        (str(binary), "start", "--quiet", "box"),
    ]
    error = capsys.readouterr().err
    assert "hostile" not in error
    if failure_mode == "spawn":
        assert error.strip() == _provider_lifecycle_failure("rm")


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_failed_provider_stop_before_destructive_operation_is_fixed_and_safe(
    tmp_path, monkeypatch, capsys, command
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Running")
    calls = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        if argv[1] == "stop":
            return subprocess.CompletedProcess(
                argv, 74, "", "hostile provider diagnostic and subject"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda *args: discarded.append(args),
    )

    assert main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert discarded == []
    assert not any(call[1] == "rm" for call in calls)
    error = capsys.readouterr().err
    assert error.strip() == _provider_lifecycle_failure(command)
    assert "hostile" not in error


@pytest.mark.parametrize("command", ["stop", "rm"])
@pytest.mark.parametrize("category", tuple(GitSyncFailure._MESSAGES))
def test_managed_lifecycle_preserves_only_allowlisted_sync_categories(
    tmp_path, monkeypatch, capsys, command, category
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(
            argv, 0, stdout, "hostile provider diagnostic"
        )

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: (_ for _ in ()).throw(GitSyncFailure(category)),
    )

    assert main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert not any(call[1] == command for call in calls)
    error = capsys.readouterr().err.strip()
    assert error == _pre_lifecycle_failure(
        command, category.replace("-", " ")
    )
    assert "hostile" not in error


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_stopped_lifecycle_sync_and_restoration_failures_keep_safe_state_warning(
    tmp_path, monkeypatch, capsys, command
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        if argv[1] == "stop":
            return subprocess.CompletedProcess(
                argv, 91, "", "hostile compensating stop diagnostic"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: (_ for _ in ()).throw(GitSyncFailure("object-check")),
    )

    assert main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert not any(call[1] == "rm" for call in calls)
    error = capsys.readouterr().err.strip()
    assert error == _pre_lifecycle_failure(
        command, "object check", restored=False
    )
    assert "hostile" not in error


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_multi_target_provider_failure_reports_runtime_state_as_uncertain(
    tmp_path, monkeypatch, capsys, command
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    states = {
        name: _named_isolated_state(tmp_path, state, name)
        for name in ("box-a", "box-b")
    }
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-a"}, {"name": "box-b"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        if argv[1] == command:
            return subprocess.CompletedProcess(
                argv, 82, "", "hostile partial provider diagnostic"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation",
        lambda _layout, *, sandbox_name, labels: states[sandbox_name],
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )

    assert main(
        [
            command,
            *(
                ["--all", "--force"]
                if command == "rm"
                else []
            ),
            "box",
        ],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert capsys.readouterr().err.strip() == _provider_lifecycle_failure(command)


def test_multi_target_second_sync_failure_never_attempts_stop(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)
    states = {
        name: _named_isolated_state(tmp_path, state, name)
        for name in ("box-a", "box-b")
    }
    calls = []
    sync_calls = 0

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-a"}, {"name": "box-b"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def synchronize(*_args, **_kwargs):
        nonlocal sync_calls
        sync_calls += 1
        if sync_calls == 2:
            raise GitSyncFailure("transport")
        return _unchanged_sync()

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation",
        lambda _layout, *, sandbox_name, labels: states[sandbox_name],
    )
    monkeypatch.setattr("libresbx.cli.synchronize_generation_locked", synchronize)

    assert main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert sync_calls == 2
    assert not any(
        call[1] == "stop"
        for call in calls
    )
    assert capsys.readouterr().err.strip() == _pre_lifecycle_failure(
        "stop", "transport"
    )


def test_forced_multi_target_rm_continues_after_one_restored_sync_failure(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    states = {
        name: _named_isolated_state(tmp_path, state, name)
        for name in ("box-a", "box-b")
    }
    calls = []
    synchronized = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-a"}, {"name": "box-b"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def synchronize(current, *_args, **_kwargs):
        name = current.manifest.sandbox_name
        synchronized.append(name)
        if name == "box-b":
            raise GitSyncFailure("resource-limit")
        return _unchanged_sync()

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation",
        lambda _layout, *, sandbox_name, labels: states[sandbox_name],
    )
    monkeypatch.setattr("libresbx.cli.synchronize_generation_locked", synchronize)
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda current, _layout: discarded.append(current.manifest.sandbox_name),
    )

    assert main(
        ["rm", "--all", "--force", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    assert synchronized == ["box-a", "box-b"]
    assert discarded == ["box-a", "box-b"]
    assert (str(binary), "rm", "--force", "box-a", "box-b") in calls
    assert capsys.readouterr().err == (
        "Sandbox 'box-b': Git synchronization failed (resource limit).\n"
        "Continuing forced removal; some changes may not have synchronized.\n"
    )


def test_forced_multi_target_rm_blocks_after_unrestored_sync_failure(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    states = {
        name: _named_isolated_state(tmp_path, state, name)
        for name in ("box-a", "box-b")
    }
    calls = []
    synchronized = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-a"}, {"name": "box-b"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        if argv[1:] == ("stop", "box-b"):
            return subprocess.CompletedProcess(argv, 91, "", "restore failed")
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def synchronize(current, *_args, **_kwargs):
        name = current.manifest.sandbox_name
        synchronized.append(name)
        if name == "box-b":
            raise GitSyncFailure("resource-limit")
        return _unchanged_sync()

    monkeypatch.setattr(
        "libresbx.cli.load_runtime_generation",
        lambda _layout, *, sandbox_name, labels: states[sandbox_name],
    )
    monkeypatch.setattr("libresbx.cli.synchronize_generation_locked", synchronize)
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda current, _layout: discarded.append(current.manifest.sandbox_name),
    )

    assert main(
        ["rm", "--all", "--force", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 1

    assert synchronized == ["box-a", "box-b"]
    assert discarded == []
    assert not any(call[1] == "rm" for call in calls)
    assert (str(binary), "stop", "box-b") in calls
    error = capsys.readouterr().err
    assert "sandbox runtime restoration failed" in error
    assert "Continuing forced removal" not in error


def test_successful_pre_stop_sync_does_not_stop_originally_stopped_target_twice(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )

    result = main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert calls.count((str(binary), "stop", "box")) == 1


def test_stop_recovers_crashed_target_via_restart(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Crashed")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )

    result = main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-2:] == [
        (str(binary), "restart", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert calls.count((str(binary), "stop", "box")) == 1


def test_rm_recovers_crashed_target_via_restart(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path, status="Crashed")
    calls = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.guest_worktree_is_clean",
        lambda *a, **k: True,
    )
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda *args: discarded.append(args),
    )

    result = main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert (str(binary), "restart", "--quiet", "box") in calls
    assert (str(binary), "rm", "box") in calls
    assert discarded


def test_multi_target_stop_filters_only_originally_stopped_isolated_target(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, isolated_document, _prefix = _isolated_runtime(
        tmp_path, status="Stopped"
    )
    isolated_document["name"] = "target-isolated"
    live_labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "d" * 64,
        WORKSPACE_MODE_LABEL: "live-non-git",
        CWD_LABEL: "/host/live",
        HOST_CWD_LABEL: "/host/live",
    }
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps(
                [{"name": "target-isolated"}, {"name": "target-live"}]
            )
        elif argv[1] == "inspect":
            document = (
                isolated_document
                if argv[-1] == "target-isolated"
                else {
                    "status": "Running",
                    "active_config": {"labels": live_labels},
                }
            )
            stdout = json.dumps(document)
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def load_runtime(_layout, *, sandbox_name, labels):
        return state if labels.get(WORKSPACE_MODE_LABEL) == "isolated-git" else None

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", load_runtime)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: _unchanged_sync(),
    )

    result = main(
        ["stop", "target"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "target-live")
    assert calls.count((str(binary), "stop", "target-isolated")) == 1


@pytest.mark.parametrize("command", ["stop", "rm"])
@pytest.mark.parametrize("state_case", ["stripped-private-markers", "missing-state"])
def test_destructive_lifecycle_fails_closed_for_incomplete_isolated_binding(
    tmp_path, capsys, command, state_case
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    generation = "1" * 32
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "e" * 64,
        WORKSPACE_MODE_LABEL: "isolated-git",
        CWD_LABEL: "/workspace",
        HOST_CWD_LABEL: str(tmp_path / "source"),
        GENERATION_LABEL: generation,
    }
    if state_case == "stripped-private-markers":
        labels.pop(GENERATION_LABEL)
    document = {"status": "Running", "active_config": {"labels": labels}}
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert not any(call[1] == command for call in calls)
    error = capsys.readouterr().err
    assert (
        "incomplete or invalid" in error
        if state_case == "stripped-private-markers"
        else "Isolated Git state validation failed" in error
    )


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_destructive_lifecycle_rejects_legacy_managed_sandbox_without_mode(
    tmp_path, capsys, command
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    _executable(home / ".local" / "bin" / "msb")
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "f" * 64,
        CWD_LABEL: "/workspace",
        HOST_CWD_LABEL: str(tmp_path),
    }

    def run(argv, **kwargs):
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": labels}}
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert "no workspace-mode label" in capsys.readouterr().err


@pytest.mark.parametrize("selector_kind", ["name", "directory"])
@pytest.mark.parametrize("cwd_label", [None, "/tampered"])
def test_isolated_cwd_binding_fails_closed_for_name_and_directory_selectors(
    tmp_path, capsys, selector_kind, cwd_label
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    _executable(home / ".local" / "bin" / "msb")
    root, _state, document = _real_isolated_runtime(
        tmp_path, home, cwd_label=cwd_label or "/workspace"
    )
    if cwd_label is None:
        del document["active_config"]["labels"][CWD_LABEL]

    def run(argv, **kwargs):
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    selector = "box" if selector_kind == "name" else str(root)
    result = main(
        ["stop", selector],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert "workspace labels" in capsys.readouterr().err


def test_managed_rm_syncs_stops_reports_transitions_and_discards_active_generation(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, prefix = _isolated_runtime(tmp_path)
    calls = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: DirectSyncResult(
            prefix,
            (
                DirectSyncRef(
                    b"refs/remotes/sbx/topic",
                    "a" * 40,
                    "b" * 40,
                ),
            ),
            (),
            "0" * 64,
        ),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda loaded, layout: discarded.append((loaded, layout)),
    )

    result = main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-2:] == [
        (str(binary), "stop", "box"),
        (str(binary), "rm", "box"),
    ]
    assert discarded and discarded[0][0] is state
    assert (
        "updated refs/remotes/sbx/topic aaaaaaaaaaaa -> bbbbbbbbbbbb"
        in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    ("workload_status", "expected"),
    [(0, 1), (23, 23)],
)
def test_post_exec_sync_failure_obeys_workload_exit_precedence(
    tmp_path, monkeypatch, capsys, workload_status, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _prefix = _isolated_runtime(tmp_path)

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = '[{"name":"box"}]'
        elif argv[1] == "inspect":
            stdout = json.dumps(document)
        else:
            stdout = ""
        returncode = workload_status if argv[1] == "exec" else 0
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation_locked",
        lambda *a, **k: (_ for _ in ()).throw(GitWorkspaceError("sync broke")),
    )

    result = main(
        ["exec", "box", "false"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == expected
    error = capsys.readouterr().err
    assert "Git synchronization failed (host operation)." in error
    assert "sync broke" not in error
    assert "sbx sync <exact-name>" in error
    assert "exchange committed branches without recycling" in error
    assert "uncommitted host files" in error
    assert "creation-snapshot content that sync does not transfer" in error
    assert ("also failed after workload failure" in error) is (workload_status != 0)


@pytest.mark.parametrize(
    ("workload_status", "sync_fails", "expected"),
    [(0, False, 0), (0, True, 1), (19, True, 19)],
)
@pytest.mark.parametrize("verbose", [False, True])
def test_managed_run_has_no_rotation_sync_suppression_and_obeys_exit_precedence(
    tmp_path, monkeypatch, capsys, workload_status, sync_fails, expected, verbose
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, _document, _prefix = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            return CommandOutcome(exit_code=workload_status)

        def synchronize_after_workload(self):
            return synchronize()

        def close(self):
            pass

    def hooks(_plan, _policy, _layout, *, active):
        active.append(state)
        return None

    def synchronize(*args, **kwargs):
        if sync_fails:
            raise InfrastructureFailure(
                "Git synchronization failed (host operation).",
                stream=OutputStream.STDERR,
            )
        return _unchanged_sync()

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.chdir(tmp_path)

    result = main(
        (["--verbose"] if verbose else []) + ["--keepalive", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    )

    assert result == expected
    captured = capsys.readouterr()
    if sync_fails:
        assert "Git synchronization failed (host operation)." in captured.err
        assert "run sync broke" not in captured.err
        assert ("also failed after workload failure" in captured.err) is (
            workload_status != 0
        )
    else:
        assert captured.out == ""
        assert ("Isolated snapshot:" in captured.err) is verbose


def test_managed_run_pending_removal_syncs_before_closing_session(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, _document, _prefix = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64)
    events = []

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=23)

        def removal_is_pending(self):
            events.append("pending")
            return True

        def synchronize_after_workload(self):
            return synchronize()

        def close(self):
            events.append("close")

    def hooks(_plan, _policy, _layout, *, active):
        active.append(state)
        return None

    def synchronize(*args, **kwargs):
        events.append("sync")
        raise InfrastructureFailure(
            "Git synchronization failed (host operation).",
            stream=OutputStream.STDERR,
        )

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["--keepalive", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 23

    assert events == ["execute", "pending", "sync", "close"]
    assert capsys.readouterr().err.splitlines() == [
        "Sandbox 'box' workload ended while removal was pending; LibreSBX will "
        "not remove it without a successful final Git synchronization.",
        "Git synchronization also failed after workload failure: "
        "Git synchronization failed (host operation).",
        "",
        "# Microsandbox ID: box",
    ]


@pytest.mark.parametrize("configured_at", ["default", "global", "project", "cli"])
def test_managed_run_autostops_by_default_and_when_enabled(
    tmp_path, monkeypatch, capsys, configured_at
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=0)

        def close(self):
            events.append("close")

        def stop(self):
            events.append("stop")

        def synchronize_after_workload(self):
            pytest.fail(
                "managed run published while detached inventory blocked"
            )

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))
    path = store.global_path if configured_at == "global" else store.path
    if configured_at in {"global", "project"}:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("autostop\n")
    argv = ["--autostop", "true"] if configured_at == "cli" else ["true"]

    assert main(
        argv,
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0
    assert events == ["execute", "close", "stop"]
    assert "# Microsandbox ID:" not in capsys.readouterr().err


@pytest.mark.parametrize("peer_busy", (False, True))
def test_brand_new_run_syncs_before_exclusive_autostop_finalization(
    tmp_path, monkeypatch, capsys, peer_busy
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=0)

        def close(self):
            events.append("close")

        def synchronize_after_workload(self):
            events.append("sync")

        def stop(self):
            events.append("stop")

    original_lifecycle_hooks = cli._provider_lifecycle_hooks

    def lifecycle_hooks(*args, **kwargs):
        hooks = original_lifecycle_hooks(*args, **kwargs)
        return replace(
            hooks,
            acquire_removal_admission=lambda _name: (
                events.append("admission") or "admission"
            ),
            try_acquire_workload_exclusive=lambda _name: (
                events.append("exclusive") or (None if peer_busy else "exclusive")
            ),
            release_lock=lambda lock: events.append(f"release:{lock}"),
        )

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._provider_lifecycle_hooks", lifecycle_hooks)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["--autostop", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0

    expected = ["execute", "sync", "close", "admission", "exclusive"]
    if not peer_busy:
        expected.extend(("stop", "release:exclusive"))
    expected.append("release:admission")
    assert events == expected
    assert ("# Microsandbox ID: box" in capsys.readouterr().err) is peer_busy


def test_managed_run_keeps_running_with_keepalive(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []

    class Session:
        notices = ()
        def __init__(self, *args, **kwargs): pass
        def execute(self): return CommandOutcome(exit_code=0)
        def close(self): events.append("close")
        def stop(self): events.append("stop")

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["--keepalive", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0
    assert events == ["close"]
    assert capsys.readouterr().err == "\n# Microsandbox ID: box\n"


@pytest.mark.parametrize("autostop_failure", (False, True))
def test_managed_existing_run_skips_empty_inventory_in_one_recovery(
    tmp_path, monkeypatch, autostop_failure
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []
    current_status = "Stopped"

    class Provider:
        def reconcile_sessions(self, _name):
            events.append("inventory")
            return ReconciliationResult(())

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            events.extend(("workload-admit", "execute"))
            return CommandOutcome(exit_code=0)

        def close(self):
            events.append("close")

        def stop(self):
            events.append("autostop")
            if autostop_failure:
                raise InfrastructureFailure("injected autostop failure")

    def run(argv, **_kwargs):
        nonlocal current_status
        operation = argv[1]
        if operation == "inspect":
            events.append("inspect")
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            current_status = "Running"
            events.append(operation)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            events.append("recovery-stop")
            current_status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan",
        lambda value, **kwargs: (value, True),
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)

    outcome = main(
        ["--autostop", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
        session_application=SessionApplication(lambda: (), Provider()),
    )

    assert outcome == (1 if autostop_failure else 0)
    assert events.count("start") == 1
    assert events.count("autostop") == 1
    assert events.count("recovery-stop") == 0
    assert "inventory" not in events
    assert events.index("start") < events.index("workload-admit")
    assert events.index("execute") < events.index("autostop")


@pytest.mark.parametrize(
    ("status", "initial_recovery"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
@pytest.mark.parametrize("evidence", ("context-only", "provider-record"))
@pytest.mark.parametrize("managed_autostop", (False, True))
@pytest.mark.parametrize(
    ("stop_failure", "expected_execs"),
    (
        (None, 1),
        ("pre", 0),
        ("post", 1),
    ),
)
def test_managed_existing_run_rearms_recovery_after_pre_session_autostop(
    tmp_path,
    monkeypatch,
    status,
    initial_recovery,
    evidence,
    managed_autostop,
    stop_failure,
    expected_execs,
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []
    current_status = status
    provider_stop_calls = 0
    inventory_calls = 0
    context_present = True
    session_id = SessionId("1")
    context = SessionHostContext(
        sync_required=False,
        autostop=True,
        reconciled=evidence == "context-only",
    )
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id,
                ReconciliationState.PENDING,
                exit=SessionExit(CommandOutcome(exit_code=0)),
            ),
        )
    )

    class Provider:
        def reconcile_sessions(self, _name):
            nonlocal inventory_calls
            inventory_calls += 1
            events.append("inventory")
            if evidence == "provider-record" and inventory_calls == 1:
                return pending
            return ReconciliationResult(())

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            self.prepared = False

        def prepare(self):
            nonlocal current_status
            if not self.prepared:
                assert current_status == "Stopped"
                events.append("workload-start")
                current_status = "Running"
                self.prepared = True
            return "Reconnected to"

        def execute(self):
            self.prepare()
            events.append("execute")
            return CommandOutcome(exit_code=0)

        def close(self):
            events.append("close")

        def stop(self):
            nonlocal current_status
            events.append("managed-stop")
            if stop_failure == "post":
                raise InfrastructureFailure("injected post stop failure")
            current_status = "Stopped"

    def run(argv, **_kwargs):
        nonlocal current_status, provider_stop_calls
        operation = argv[1]
        if operation == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        if operation == "inspect":
            events.append("inspect")
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            events.append(operation)
            current_status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            provider_stop_calls += 1
            phase = "pre" if provider_stop_calls == 1 else "post"
            events.append(f"{phase}-recovery-stop")
            if stop_failure == phase:
                return subprocess.CompletedProcess(
                    argv, 1, "", f"injected {phase} stop failure"
                )
            current_status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    def retire_context(_name, _session):
        nonlocal context_present
        context_present = False

    lifecycle_hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda _name, _labels: None,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lambda _isolated: nullcontext(),
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda _isolated: _unchanged_sync(),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        acquire_workload=lambda _name: "workload",
        acquire_removal_admission=lambda _name: "admission",
        try_acquire_workload_exclusive=lambda _name: "exclusive",
        acquire_workload_exclusive=lambda _name: "exclusive",
        removal_is_pending=lambda _name: False,
        release_lock=lambda _lock: None,
        session_inventory=Provider().reconcile_sessions,
        load_session_context=lambda _name, _session: (
            context if context_present else None
        ),
        list_session_contexts=lambda _name: (
            ((session_id, context),)
            if context_present
            else ()
        ),
        mark_session_reconciled=lambda *_args: None,
        mark_session_autostopped=lambda *_args: None,
        acknowledge_session=lambda *_args: None,
        retire_session_context=retire_context,
    )

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan",
        lambda value, **kwargs: (value, True),
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr(
        "libresbx.cli._provider_lifecycle_hooks",
        lambda *_args, **_kwargs: lifecycle_hooks,
    )
    monkeypatch.chdir(tmp_path)

    argv = ["true"] if managed_autostop else ["--keepalive", "true"]
    outcome = main(
        argv,
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
        session_application=SessionApplication(lambda: (), Provider()),
    )

    expected_failure = stop_failure == "pre" or (
        stop_failure == "post" and managed_autostop
    )
    assert outcome == (1 if expected_failure else 0)
    assert events[1] == initial_recovery
    assert events.count(initial_recovery) == 1
    assert events.count("execute") == expected_execs
    assert events.count("workload-start") == expected_execs
    assert (
        events.count("start")
        + events.count("restart")
        + events.count("workload-start")
        == 1 + expected_execs
    )
    assert events.count("pre-recovery-stop") == 1
    assert events.count("managed-stop") == (
        1 if managed_autostop and stop_failure != "pre" else 0
    )
    assert events.count("post-recovery-stop") == 0
    assert current_status == (
        "Stopped" if managed_autostop and stop_failure is None else "Running"
    )


@pytest.mark.parametrize("state", ("live", "uncertain"))
def test_managed_reuse_shares_live_session_but_blocks_uncertain_inventory(
    tmp_path, monkeypatch, state
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    generation, _document, _prefix = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []
    session_id = SessionId("1")
    reconciliation = (
        ReconciliationResult(
            (ReconciliationItem(session_id, ReconciliationState.LIVE),)
        )
        if state == "live"
        else ReconciliationResult(
            (
                ReconciliationItem(
                    session_id,
                    ReconciliationState.UNCERTAIN,
                    uncertainty=SessionUncertainty(
                        SessionUncertaintyReason.PROVIDER_UNAVAILABLE,
                        "inventory unavailable",
                    ),
                ),
            )
        )
    )

    class Provider:
        def reconcile_sessions(self, _name):
            events.append("inventory")
            return reconciliation

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=0)

        def close(self):
            events.append("close")

        def synchronize_after_workload(self):
            events.append("sync")

        def stop(self):
            events.append("stop")

    def hooks(_plan, _policy, _layout, *, active):
        active.append(generation)
        return None

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            )
        raise AssertionError(argv)

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan",
        lambda value, **kwargs: (value, True),
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.chdir(tmp_path)
    environment = {"HOME": str(home)}
    store_session_host_context(
        StateLayout.from_environment(environment),
        "box",
        session_id.value,
        SessionHostContext(sync_required=False, autostop=False),
    )

    outcome = main(
        ["--autostop", "true"],
        environment=environment,
        microsandbox_dependencies=_microsandbox_dependencies(run),
        session_application=SessionApplication(lambda: (), Provider()),
    )

    if state == "live":
        assert outcome == 0
        assert events == ["inventory", "execute", "sync", "close", "inventory"]
    else:
        assert outcome == 1
        assert events == ["inventory", "close"]


@pytest.mark.parametrize("configured_at", ["global", "project"])
def test_keepalive_overrides_configured_autostop(
    tmp_path, monkeypatch, capsys, configured_at
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []

    class Session:
        notices = ()
        def __init__(self, *args, **kwargs): pass
        def execute(self): return CommandOutcome(exit_code=0)
        def close(self): events.append("close")
        def stop(self): events.append("stop")

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))
    path = store.global_path if configured_at == "global" else store.path
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("autostop\n")

    assert main(
        ["--keepalive", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0
    assert events == ["close"]
    assert capsys.readouterr().err == "\n# Microsandbox ID: box\n"


@pytest.mark.parametrize(
    ("workload_status", "sync_fails", "stop_fails", "expected"),
    [
        (0, False, False, 0),
        (0, False, True, 1),
        (0, True, False, 1),
        (0, True, True, 1),
        (17, False, False, 17),
        (17, False, True, 1),
        (17, True, False, 17),
        (17, True, True, 1),
    ],
)
def test_autostop_runs_after_sync_with_deterministic_failure_precedence(
    tmp_path, monkeypatch, capsys, workload_status, sync_fails, stop_fails, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, _document, _prefix = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    events = []

    class Session:
        notices = ()
        def __init__(self, *args, **kwargs): pass
        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=workload_status)
        def synchronize_after_workload(self):
            return synchronize()
        def close(self): events.append("close")
        def stop(self):
            events.append("stop")
            if stop_fails:
                from libresbx.errors import InfrastructureFailure
                raise InfrastructureFailure("stop broke")

    def hooks(_plan, _policy, _layout, *, active):
        active.append(state)
        return None

    def synchronize(*args, **kwargs):
        events.append("sync")
        if sync_fails:
            raise InfrastructureFailure(
                "Git synchronization failed (host operation).",
                stream=OutputStream.STDERR,
            )
        return _unchanged_sync()

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["--autostop", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == expected
    assert events == ["execute", "sync", "close", "stop"]
    error = capsys.readouterr().err
    if stop_fails:
        assert "stop broke" in error
    else:
        assert "stop broke" not in error
    if sync_fails:
        assert "Git synchronization failed (host operation)." in error
        assert "sync broke" not in error
    else:
        assert "sync broke" not in error
    if stop_fails and workload_status:
        assert f"status {workload_status}" in error
    else:
        assert f"status {workload_status}" not in error


@pytest.mark.parametrize(
    ("stop_fails", "expected"),
    ((False, 17), (True, 1)),
)
def test_autostop_preserves_structured_sync_facts_and_failure_precedence(
    tmp_path, monkeypatch, capsys, stop_fails, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, _document, _prefix = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64, secrets=())
    hook_outcome = SyncHooksOutcome(
        failure="hook 'after' exited with status 4",
        host_may_have_changed=True,
    )
    prepared = _LifecyclePreparationFailure(
        _SyncHookFailure(hook_outcome),
        runtime_restored=False,
        restoration_failure=InfrastructureFailure("HOSTILE-RESTORE"),
    )
    sync_failure = MicrosandboxLifecycleSyncFailure("post-run", prepared)

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            return CommandOutcome(exit_code=17)

        def synchronize_after_workload(self):
            raise sync_failure

        def stop(self):
            if stop_fails:
                raise InfrastructureFailure("stop broke")

        def close(self):
            pass

    def hooks(_plan, _policy, _layout, *, active):
        active.append(state)
        return None

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan",
        lambda value, **kwargs: (value, False),
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["--autostop", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == expected

    error = capsys.readouterr().err
    assert "Synchronization hook effects may have been retained." in error
    assert "Sandbox runtime restoration failed" in error
    assert "HOSTILE-RESTORE" not in error
    if stop_fails:
        assert error.index("stop broke") < error.rindex(
            "Synchronization hook failed"
        )
        assert "Workload exited with status 17." in error
    else:
        assert "stop broke" not in error


@pytest.mark.parametrize(
    ("guest_failure", "diagnostic", "raw_diagnostic"),
    [
        (
            "missing-git",
            "probe guest Git object format failed",
            "guest-secret",
        ),
        (
            "missing-upload-pack",
            "probe guest git-upload-pack failed",
            "upload-secret",
        ),
        (
            "nonexecutable-upload-pack",
            "probe guest git-upload-pack failed",
            "executable-secret",
        ),
        (
            "object-format",
            "guest Git object format does not match the immutable seed",
            None,
        ),
    ],
)
def test_new_isolated_sandbox_rejects_incompatible_guest_git_and_cleans_up(
    tmp_path, monkeypatch, capsys, guest_failure, diagnostic, raw_diagnostic
):
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(("git", "init", "-q", "-b", "main", str(project)), check=True)
    (project / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(project), "add", "tracked"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(project),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "seed",
        ),
        check=True,
    )
    policy = real_plan_workspace(str(project))
    assert policy.repository is not None

    home = tmp_path / "home"
    local = home / ".local"
    (local / "bin").mkdir(parents=True)
    home.chmod(0o700)
    local.chmod(0o700)
    _executable(local / "bin" / "msb")
    state_home = tmp_path / "state"
    state_home.mkdir(mode=0o700)

    present = False
    sandbox_name = ""
    labels = {}
    workload_calls = []
    removal_calls = []

    def run(argv, **kwargs):
        nonlocal present, sandbox_name, labels
        argv = tuple(argv)
        operation = argv[1]
        if operation == "list":
            records = [{"name": sandbox_name}] if present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "create":
            present = True
            sandbox_name = argv[argv.index("--name") + 1]
            labels = {
                value.split("=", 1)[0]: value.split("=", 1)[1]
                for index, value in enumerate(argv)
                if index > 0 and argv[index - 1] == "--label"
            }
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "copy":
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "inspect":
            document = {
                "status": "Running",
                "active_config": {"labels": labels},
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "exec":
            command = argv[argv.index("--") + 1 :]
            if command == ("/bin/sh", "-c", "id -u; id -g"):
                return subprocess.CompletedProcess(argv, 0, "1000\n1000\n", "")
            if command and command[0] == "chown":
                return subprocess.CompletedProcess(argv, 0, "", "")
            if "--show-object-format=storage" in command:
                if guest_failure == "missing-git":
                    return subprocess.CompletedProcess(
                        argv, 127, "", "guest-secret\x1b[31m\r\n"
                    )
                guest_format = (
                    "sha256"
                    if guest_failure == "object-format"
                    else policy.repository.object_format
                )
                return subprocess.CompletedProcess(argv, 0, guest_format + "\n", "")
            if command[:2] == ("/usr/bin/test", "-x"):
                if guest_failure == "missing-upload-pack":
                    return subprocess.CompletedProcess(
                        argv, 1, "", "upload-secret\x1b[31m\r\n"
                    )
                if guest_failure == "nonexecutable-upload-pack":
                    return subprocess.CompletedProcess(
                        argv, 1, "", "executable-secret\x1b[31m\r\n"
                    )
                return subprocess.CompletedProcess(argv, 0, "", "")
            workload_calls.append(command)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "rm":
            present = False
            removal_calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"unexpected provider call: {argv}")

    monkeypatch.chdir(project)
    result = main(
        ["/bin/true"],
        environment={
            "HOME": str(home),
            "XDG_STATE_HOME": str(state_home),
            "PATH": "/usr/bin:/bin",
        },
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert workload_calls == []
    assert len(removal_calls) == 1
    assert not present
    active_root = state_home / "libresbx" / "sandboxes"
    assert not active_root.exists() or not any(active_root.iterdir())
    error = capsys.readouterr().err
    assert "Isolated Git copy validation failed" in error
    assert diagnostic in error
    if raw_diagnostic is not None:
        assert raw_diagnostic not in error
        assert "\x1b" not in error
    assert "Use --disable-git-isolation only after reviewing the risk" in error


def test_compatibility_version_preserves_nonzero_provider_exit(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 37, "", "")

    result = main(
        ["version"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    )

    assert result == 37
    assert calls == [
        (
            (str(binary), "--version"),
            {"env": {"HOME": str(home)}, "check": False},
        )
    ]


def test_exec_payload_ending_in_version_still_requires_supported_microsandbox(
    tmp_path, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "microsandbox 0.5.2\n", "")

    result = main(
        ["exec", "box", "--", "tool", "--version"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    )

    assert result == 1
    assert [call[0] for call in calls] == [(str(binary), "--version")]
    assert "0.5.2 is too old" in capsys.readouterr().err


def test_ls_name_selector_filters_and_enriches_json_inventory(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    records = [
        {"name": "sbx-alpha-1", "status": "Running", "image": "node"},
        {"name": "sbx-beta-2", "status": "Stopped", "image": "python"},
    ]
    calls = []
    monkeypatch.setattr(
        cli,
        "count_active_workloads",
        lambda _layout, sandbox_name: 6 if sandbox_name == "sbx-alpha-1" else 0,
    )
    monkeypatch.setattr(
        cli,
        "probe_sandbox_dirty",
        lambda _layout, **_kwargs: DirtyState.YES,
    )

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        stdout = (
            json.dumps(records)
            if argv[1] == "list"
            else json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["ls", "alpha", "--json"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert json.loads(capsys.readouterr().out) == [
        {**records[0], "sessions": 6, "dirty": "yes"}
    ]
    assert calls == [
        (str(home / ".local" / "bin" / "msb"), "list", "--format", "json"),
        (
            str(home / ".local" / "bin" / "msb"),
            "inspect",
            "--format",
            "json",
            "sbx-alpha-1",
        ),
    ]


@pytest.mark.parametrize("selector", [None, ".", "directory", "alpha", "/"])
def test_ls_only_global_selector_displays_cwd(
    selector, tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "count_active_workloads", lambda *_args: 0)
    monkeypatch.setattr(
        cli, "probe_sandbox_dirty", lambda *_args, **_kwargs: DirtyState.NO
    )

    def run(argv, **kwargs):
        stdout = (
            json.dumps([{"name": "sbx-alpha-1", "status": "Running"}])
            if argv[1] == "list"
            else json.dumps({"active_config": {"labels": {
                "sbx.managed": "true", "sbx.host-cwd": str(tmp_path),
            }}})
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    arguments = ["ls"]
    if selector is not None:
        arguments.append(str(tmp_path) if selector == "directory" else selector)
    result = main(
        arguments,
        environment={"HOME": str(home), "NO_COLOR": "1"},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    lines = capsys.readouterr().out.splitlines()
    assert result == 0
    assert len(lines) == 2
    if selector == "/":
        assert lines[0].split()[-1] == "CWD"
        assert lines[1].endswith("  " + str(tmp_path))
    else:
        assert lines[0].split() == ["NAME", "AGE", "IMAGE", "STATUS"]
        assert str(tmp_path) not in lines[1]


def test_ls_name_selector_renders_local_colored_inventory(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    records = [
        {"name": "sbx-alpha-1", "status": "Running", "image": "node"},
        {"name": "sbx-beta-2", "status": "Stopped", "image": "node"},
    ]
    monkeypatch.setattr(cli, "count_active_workloads", lambda *_args: 1)
    monkeypatch.setattr(
        cli, "probe_sandbox_dirty", lambda *_args, **_kwargs: DirtyState.YES
    )

    def run(argv, **kwargs):
        stdout = (
            json.dumps(records)
            if argv[1] == "list"
            else json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    result = main(
        ["ls", "alpha"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    output = capsys.readouterr().out
    assert result == 0
    assert "\x1b[36;1mNAME" in output
    assert "\x1b[32;1mRunning 1*" in output
    assert "SESSIONS" not in output
    assert "DIRTY" not in output
    assert "IMAGE" in output
    assert "AGE" in output
    assert "sbx-alpha-1" in output
    assert "sbx-beta-2" not in output


@pytest.mark.parametrize(
    ("record_kind", "provider_result", "expected_sessions"),
    [
        ("absent", "unused", 1),
        ("empty", "unused", 1),
        ("retired", "unused", 1),
        ("context", "live", 2),
        ("pending", "live", 2),
        ("context", "uncertain", None),
        ("pending", "unavailable", None),
    ],
)
def test_ls_only_queries_detachable_sessions_with_host_records(
    record_kind, provider_result, expected_sessions, tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    environment = {"HOME": str(home)}
    layout = StateLayout.from_environment(environment)
    if record_kind == "empty":
        (Path(layout.session_contexts) / "box").mkdir(parents=True)
    elif record_kind in {"context", "retired"}:
        store_session_host_context(
            layout, "box", "1", SessionHostContext(False, False)
        )
        if record_kind == "retired":
            discard_session_host_context(layout, "box", "1")
    elif record_kind == "pending":
        store_session_start_intent(layout, "box", "a" * 32)
    monkeypatch.setattr(cli, "count_active_workloads", lambda *_args: 1)
    queries = []

    class Provider:
        def reconcile_sessions(self, name):
            queries.append(name)
            assert provider_result != "unused"
            if provider_result == "unavailable":
                raise cli.SessionContractError("guest unavailable")
            if provider_result == "uncertain":
                return ReconciliationResult(
                    (
                        ReconciliationItem(
                            SessionId("1"),
                            ReconciliationState.UNCERTAIN,
                            uncertainty=SessionUncertainty(
                                SessionUncertaintyReason.PROVIDER_UNAVAILABLE,
                                "inventory unavailable",
                            ),
                        ),
                    )
                )
            return ReconciliationResult(
                (ReconciliationItem(SessionId("1"), ReconciliationState.LIVE),)
            )

    def run(argv, **kwargs):
        assert argv[1] in {"list", "inspect"}
        stdout = (
            json.dumps([{"name": "box", "status": "Running"}])
            if argv[1] == "list"
            else json.dumps({"active_config": {"labels": {}}})
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["ls", "/", "--json"],
        environment=environment,
        microsandbox_dependencies=_microsandbox_dependencies(run),
        session_application=SessionApplication(lambda: (), Provider()),
    )

    assert result == 0
    assert json.loads(capsys.readouterr().out)[0]["sessions"] == expected_sessions
    assert queries == ([] if provider_result == "unused" else ["box"])


def test_ls_counts_a_real_active_workload_lease_in_status(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    environment = {"HOME": str(home)}
    lease = acquire_workload_lease(
        StateLayout.from_environment(environment),
        "box",
    )

    def run(argv, **kwargs):
        stdout = (
            json.dumps([{"name": "box", "status": "Running", "image": "node"}])
            if argv[1] == "list"
            else json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    try:
        result = main(
            ["ls", "/"],
            environment=environment,
            microsandbox_dependencies=_microsandbox_dependencies(run),
        )
    finally:
        lease.release()

    assert result == 0
    output = capsys.readouterr().out.splitlines()[1]
    assert re.sub(r" +", " ", output).endswith(
        " Running -" if sys.platform == "darwin" else " Running 1 -"
    )


@pytest.mark.parametrize("options", [[], ["--quiet"], ["--json"]])
def test_ls_directory_selector_inspects_full_provider_inventory(
    options, tmp_path, capsys
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        if argv[1] == "list":
            records = [
                {"name": "indexed", "status": "Running"},
                {"name": "legacy", "status": "Running"},
                {"name": "elsewhere", "status": "Running"},
                {"name": "unmanaged", "status": "Running"},
            ]
            if "--label" in argv:
                records = records[:1]
            stdout = json.dumps(records)
        else:
            labels = {
                "sbx.managed": "false" if argv[-1] == "unmanaged" else "true",
                "sbx.host-cwd": (
                    str(tmp_path)
                    if argv[-1] == "elsewhere"
                    else str(project / ".." / "project")
                    if argv[-1] == "legacy"
                    else str(project)
                ),
            }
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": labels}}
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["ls", *options, str(project)],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[0][0] == (str(binary), "list", "--format", "json")
    output = capsys.readouterr().out
    assert "indexed" in output
    assert "legacy" in output
    assert "elsewhere" not in output
    assert "unmanaged" not in output


def test_ls_empty_directory_inventory_prints_nothing(tmp_path, capsys):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")

    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, "[]", "")

    result = main(
        ["ls", str(project)],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert capsys.readouterr().out == ""


def test_ls_without_selector_inspects_current_directory(
    tmp_path, monkeypatch, capsys
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        stdout = (
            json.dumps([{"name": "box", "status": "Running"}])
            if argv[1] == "list"
            else json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(project),
                        }
                    },
                }
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(project)
    result = main(
        ["ls"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[0] == (
        (str(binary), "list", "--format", "json"),
        {
            "env": {"HOME": str(home)},
            "check": False,
            "capture_output": True,
            "text": True,
        },
    )
    assert calls[1][0] == (
        str(binary),
        "inspect",
        "--format",
        "json",
        "box",
    )
    assert "box" in capsys.readouterr().out


def test_ls_root_selector_lists_all_sandboxes(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        stdout = (
            json.dumps(
                [
                    {"name": "one", "status": "Running"},
                    {"name": "two", "status": "Stopped"},
                ]
            )
            if argv[1] == "list"
            else json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["ls", "/"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[0][0] == (
        str(binary),
        "list",
        "--format",
        "json",
    )
    output = capsys.readouterr().out
    assert "one" in output
    assert "two" in output


@pytest.mark.parametrize("option", ["-v", "--verbose"])
def test_ls_rejects_removed_verbose_option_before_provider(
    option, tmp_path, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    result = main(
        ["ls", "box", option],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert calls == []
    assert "supported syntax: sbx ls [--json|-q|--quiet] [SELECTOR]" in (
        capsys.readouterr().err
    )


def test_directory_selector_stops_every_sandbox_launched_there(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    records = [{"name": "one"}, {"name": "two"}, {"name": "other"}]
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps(records)
        elif argv[1] == "inspect":
            cwd = str(project) if argv[-1] != "other" else str(tmp_path)
            stdout = json.dumps(
                {
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.workspace-mode": "live-non-git",
                            "sbx.identity": "a" * 64,
                            "sbx.cwd": cwd,
                            "sbx.host-cwd": cwd,
                        }
                    }
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(tmp_path)
    result = main(
        ["stop", "./project"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "one", "two")


def test_opaque_stop_selector_prefers_current_directory_sandbox(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps(
                [{"name": "sbx-project-35b6"}, {"name": "sbx-other-35b6"}]
            )
        elif argv[1] == "inspect":
            cwd = str(project) if argv[-1] == "sbx-project-35b6" else str(tmp_path)
            stdout = json.dumps(
                {
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.workspace-mode": "live-non-git",
                            "sbx.identity": "a" * 64,
                            "sbx.cwd": cwd,
                            "sbx.host-cwd": cwd,
                        }
                    }
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(project)
    result = main(
        ["stop", "35b6"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "sbx-project-35b6")


def test_stop_without_selector_stops_current_directory_sandboxes(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": "here"}, {"name": "elsewhere"}])
        elif argv[1] == "inspect":
            cwd = str(project) if argv[-1] == "here" else str(tmp_path)
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.workspace-mode": "live-non-git",
                            "sbx.identity": "a" * 64,
                            "sbx.cwd": cwd,
                            "sbx.host-cwd": cwd,
                        }
                    },
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(project)
    result = main(
        ["stop"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "here")


@pytest.mark.parametrize("options", [[], ["--force"]])
def test_rm_rejects_ambiguous_name_without_all(tmp_path, capsys, options):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        records = [{"name": "dev-one"}, {"name": "dev-two"}]
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    result = main(
        ["rm", *options, "dev"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert all(call[1] != "rm" for call in calls)
    assert "use --all" in capsys.readouterr().err


def test_rm_prefers_current_directory_match_when_ambiguous_without_all(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []
    local_name = "sbx-libresbx-35b6903b7301"
    global_names = (
        local_name,
        "sbx-compliance-ac19fb2335b6",
    )
    cwd_filter = f"{HOST_CWD_LABEL}={project}"

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            if "--label" in argv:
                if f"{MANAGED_LABEL}=true" in argv and cwd_filter in argv:
                    return subprocess.CompletedProcess(
                        argv, 0, json.dumps([{"name": local_name}]), ""
                    )
                return subprocess.CompletedProcess(argv, 0, json.dumps([]), "")
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps([{"name": name} for name in global_names]),
                "",
            )
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": "Stopped", "active_config": {"labels": {}}}),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.chdir(project)
    assert main(
        ["rm", "35b6"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    ) == 0

    assert (str(binary), "rm", local_name) in calls
    assert any(
        call[:5] == (str(binary), "list", "--format", "json", "--label")
        and call[5:] == ("sbx.managed=true", "--label", cwd_filter)
        for call in calls
    )


def test_rm_all_root_selector_removes_all_sandboxes(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": "one"}, {"name": "two"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Stopped", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["rm", "--all", "/"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "rm", "one", "two")


def test_compatibility_missing_rm_selector_never_discovers_or_calls_provider(
    tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        ["rm"],
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    assert "requires a SELECTOR" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--detach", "codex"],
        ["ls", "--all"],
        ["exec", "--detach", "box", "true"],
        ["exec", "--privileged", "box", "true"],
        ["exec", "--env-file", "vars.env", "box", "true"],
        ["exec", "-itx", "box", "true"],
        ["stop", "--all"],
        ["rm", "--unsupported", "--force"],
        ["cp", "--follow-link", "local", "box:/x"],
    ],
)
def test_unsupported_compatibility_options_never_reach_provider(
    argv, tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        argv,
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    error = capsys.readouterr().err
    assert "translation-only" in error
    assert "supported syntax:" in error


@pytest.mark.parametrize(
    "environment_value",
    ["BAD-NAME=value", "=value", "BAD-NAME", "1BAD"],
)
def test_malformed_exec_environment_names_never_reach_provider(
    environment_value, tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        ["exec", "--env", environment_value, "box", "true"],
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    assert "invalid exec environment name" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["-D", "diagnose", "--help"],
        ["--debug", "diagnose", "-h"],
        ["-D", "help", "diagnose"],
        ["-D", "-D", "diagnose"],
        ["diagnose", "--debug"],
        ["diagnose", "extra"],
    ],
)
def test_closed_diagnose_grammar_rejects_before_provider(
    argv, tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        argv,
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    assert capsys.readouterr().err


def test_prefix_directory_drives_kvm_template_projection_identity_and_session(
    tmp_path, monkeypatch
):
    outer = tmp_path / "outer"
    project = outer / "project"
    home = tmp_path / "home-kvm"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    binary = _executable(home / ".local" / "bin" / "msb")
    outer.mkdir()
    _preview_live_policy(monkeypatch)
    project.mkdir()
    asset = project / "asset"
    asset.write_text("workspace asset")
    (project / "environment").write_text(
        f'COPY "{asset}" /opt/workspace-asset\n'
        'ENV WORKSPACE_TEMPLATE=enabled\n'
    )
    store = ConfigStore(str(project), home=str(home))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "memory 2G\n"
        "template ./environment\n"
    )
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.chdir(outer)
    result = main(
        ["./project", "codex", "prompt"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    create = next(argv for argv in calls if argv[1] == "create")
    sandbox_name = create[create.index("--name") + 1]
    assert sandbox_name.startswith("sbx-project-")
    assert create[create.index("--memory") + 1] == "2G"
    assert create[create.index("--mount-dir") + 1] == (
        f"{project}:/sandboxed/project"
    )
    assert create[create.index("--copy-file") + 1] == (
        f"{project / 'asset'}:/opt/workspace-asset"
    )
    assert calls[-1][1] == "stop"
    execute = calls[-2]
    assert execute[0] == str(binary)
    assert sandbox_name in execute
    assert execute[execute.index("--workdir") + 1] == "/sandboxed/project"
    assert "WORKSPACE_TEMPLATE=enabled" in execute
    assert execute[-2:] == ("codex", "prompt")
    assert "./project" not in execute


def test_warm_managed_run_calls_only_version_exact_status_and_workload(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    home = tmp_path / "home"
    state_home = tmp_path / "state"
    project.mkdir()
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    _preview_live_policy(monkeypatch)
    monkeypatch.chdir(project)
    present = False
    labels = {}
    calls = []

    def run(argv, **kwargs):
        nonlocal present, labels
        argv = tuple(argv)
        calls.append(argv)
        if argv[1:] == ("--version",):
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1:3] == ("image", "pull"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:3] == ("image", "inspect"):
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "reference": argv[3],
                        "digest": "sha256:" + "e" * 64,
                        "config": {"labels": {}},
                    }
                ),
                "",
            )
        if argv[1] == "list":
            records = [{"name": labels["name"]}] if present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1] == "create":
            present = True
            values = {
                argv[index + 1].split("=", 1)[0]: argv[index + 1].split("=", 1)[1]
                for index, value in enumerate(argv)
                if value == "--label"
            }
            labels = {
                **values,
                "name": argv[argv.index("--name") + 1],
            }
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "inspect":
            assert argv[-1] == labels["name"]
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {
                            "labels": {
                                name: value
                                for name, value in labels.items()
                                if name != "name"
                            }
                        },
                    }
                ),
                "",
            )
        if argv[1] == "exec":
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    environment = {
        "HOME": str(home),
        "XDG_STATE_HOME": str(state_home),
        "PATH": "/usr/bin:/bin",
    }
    dependencies = MicrosandboxDependencies(run=run)

    class EmptyLocalSessionTransport:
        def capture(self, *_args, **_kwargs):
            raise AssertionError(
                "empty trusted session context must skip guest inventory"
            )

    session_application = SessionApplication(
        lambda: (),
        LocalDtachSessionProvider(EmptyLocalSessionTransport()),
    )

    assert main(
        ["--keepalive", "/usr/bin/true"],
        environment=environment,
        microsandbox_dependencies=dependencies,
        session_application=session_application,
    ) == 0
    calls.clear()

    assert main(
        ["--keepalive", "/usr/bin/true"],
        environment=environment,
        microsandbox_dependencies=dependencies,
        session_application=session_application,
    ) == 0
    assert [call[1] for call in calls] == ["--version", "inspect", "exec"]
    assert calls[1] == (
        str(binary),
        "inspect",
        "--format",
        "json",
        labels["name"],
    )


def test_provider_signal_is_replayed(monkeypatch, tmp_path):
    home = tmp_path / "provider-home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []
    monkeypatch.setattr("libresbx.cli.signal.signal", lambda *args: calls.append(args))
    monkeypatch.setattr("libresbx.cli.os.kill", lambda *args: calls.append(args))

    result = main(
        ["version"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda argv, **_kwargs: subprocess.CompletedProcess(argv, -15, "", "")
        ),
    )

    assert calls[0][0] == 15
    assert calls[1] == (os.getpid(), 15)
    assert result == 143


def test_progress_and_failures_strip_control_characters(capsys):
    message = "image café\x1b[2J\r\x07\x9b\u202e\nnext"
    cli._write_progress(message)
    cli._write_failure(InfrastructureFailure(message, stream=OutputStream.STDERR))
    assert capsys.readouterr().err == "# image café?[2J????\nnext\nimage café?[2J????\nnext\n"
