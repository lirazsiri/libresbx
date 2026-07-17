"""Pure argv and process contracts for Docker-style compatibility glue."""

import subprocess

import pytest

from libresbx.errors import InfrastructureFailure
from libresbx.sbx_compat import (
    CompatibilityDependencies,
    CompatibilityError,
    HelpRequest,
    ManagedRequest,
    ProviderRequest,
    classify,
    execute_provider,
    resolve_workspace,
)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["echo", "hello"], ManagedRequest(("echo", "hello"))),
        (["claude", "--continue"], ManagedRequest(("claude", "--continue"))),
        (["run", "claude", "--", "--continue"], ManagedRequest(("run", "claude", "--continue"))),
        (["run", "--", "python", "x y"], ManagedRequest(("python", "x y"))),
        (
            ["run", "--cpus", "2", "-m", "4G", "codex", "--", "prompt"],
            ManagedRequest(("--cpus", "2", "--memory", "4G", "run", "codex", "prompt")),
        ),
        (["run", "custom", "./legacy"], ManagedRequest(("run", "custom", "./legacy"))),
    ],
)
def test_managed_normalization(argv, expected):
    assert classify(argv) == expected


@pytest.mark.parametrize("token", ["project", "README.md", "prompt"])
def test_bare_relative_agent_arguments_never_become_workspaces(token):
    assert classify(["run", "codex", token]) == ManagedRequest(("run", "codex", token))


@pytest.mark.parametrize("token", [".", "..", "./project", "../project", "/project"])
def test_workspace_candidates_are_lexical(token):
    assert classify(["run", "claude", token, "--", "arg"]) == ManagedRequest(
        ("run", "claude", "arg"), token
    )


def test_workspace_is_resolved_against_outer_cwd(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    request = classify(["run", "codex", "./project"])

    assert resolve_workspace(request, outer_cwd=str(tmp_path)).workspace == str(project)


@pytest.mark.parametrize("path_kind", ["missing", "file"])
def test_workspace_must_be_an_existing_directory(tmp_path, path_kind):
    candidate = tmp_path / path_kind
    if path_kind == "file":
        candidate.write_text("not a directory")
    request = classify(["run", "codex", f"./{path_kind}"])
    with pytest.raises(CompatibilityError, match="existing directory"):
        resolve_workspace(request, outer_cwd=str(tmp_path))


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "codex", "./a", "./b"],
        ["run", "codex", "arg", "./workspace"],
        ["run", "--detach", "codex"],
        ["run", "--name", "named", "codex"],
        ["run", "--"],
    ],
)
def test_invalid_new_run_forms_fail_locally(argv):
    with pytest.raises(CompatibilityError):
        classify(argv)


@pytest.mark.parametrize(
    ("argv", "provider"),
    [
        (["ls"], ("list",)),
        (["ls", "--json", "-q"], ("list", "--format", "json", "--quiet")),
        (["stop", "a", "b"], ("stop", "a", "b")),
        (["rm", "a", "--force", "b"], ("rm", "--force", "a", "b")),
        (["cp", "local", "box:/tmp/x"], ("copy", "local", "box:/tmp/x")),
        (["cp", "box:/tmp/x", "local"], ("copy", "box:/tmp/x", "local")),
        (["version"], ("--version",)),
        (["diagnose"], ("doctor",)),
        (["-D", "diagnose"], ("--debug", "doctor")),
        (["--debug", "ls"], ("--debug", "list")),
    ],
)
def test_direct_provider_argv(argv, provider):
    request = classify(argv)
    assert isinstance(request, ProviderRequest)
    assert request.argv == provider


@pytest.mark.parametrize(
    ("options", "mode"),
    [
        ([], "--no-tty"),
        (["-i"], "--stream"),
        (["--interactive"], "--stream"),
        (["-t"], "--tty"),
        (["--tty"], "--tty"),
        (["-it"], "--tty"),
        (["-ti"], "--tty"),
        (["-i", "-t"], "--tty"),
    ],
)
def test_exec_transport_mode(options, mode):
    request = classify(["exec", *options, "box", "--", "echo", "hi"])
    assert request.argv == ("exec", mode, "box", "--", "echo", "hi")
    assert request.inspect_target == "box"


def test_exec_options_preserve_order_and_resolve_host_environment():
    request = classify(
        [
            "exec",
            "-e",
            "LITERAL=value",
            "--workdir",
            "/work",
            "--env",
            "FROM_HOST",
            "-u",
            "1000",
            "box",
            "command",
        ],
        environment={"FROM_HOST": "resolved"},
    )
    assert request.argv == (
        "exec",
        "--no-tty",
        "--env",
        "LITERAL=value",
        "--workdir",
        "/work",
        "--env",
        "FROM_HOST=resolved",
        "--user",
        "1000",
        "box",
        "--",
        "command",
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["ls", "extra"],
        ["exec", "box"],
        ["exec", "--detach", "box", "cmd"],
        ["exec", "--env", "MISSING", "box", "cmd"],
        ["stop"],
        ["stop", "--all"],
        ["rm", "box"],
        ["rm", "--all", "--force"],
        ["cp", "one", "two"],
        ["cp", "a:/one", "b:/two"],
        ["cp", "box:relative", "local"],
        ["cp", "-L", "local", "box:/x"],
        ["version", "extra"],
        ["diagnose", "--output", "report"],
        ["diagnose", "--fix"],
        ["diagnose", "-y"],
        ["-D", "-D", "diagnose"],
    ],
)
def test_unsupported_lifecycle_forms_fail_before_execution(argv):
    with pytest.raises(CompatibilityError):
        classify(argv, environment={})


@pytest.mark.parametrize(
    "argv",
    [
        ["--no-kvm", "ls"],
        ["--dry-run", "exec", "box", "cmd"],
        ["--template", "dev", "stop", "box"],
        ["--bind=/tmp", "rm", "--force", "box"],
        ["--env", "A=B", "cp", "one", "two"],
    ],
)
def test_libresbx_global_prefix_keeps_whole_invocation_managed(argv):
    assert classify(argv) == ManagedRequest(tuple(argv))


@pytest.mark.parametrize("command", ["create", "login", "ports", "setup", "daemon"])
def test_known_docker_commands_are_actionably_unsupported(command):
    with pytest.raises(CompatibilityError, match="translation-only"):
        classify([command])


@pytest.mark.parametrize(
    "argv",
    [
        ["help", "exec"],
        ["exec", "--help"],
        ["diagnose", "-h"],
        ["--debug", "exec", "--help"],
    ],
)
def test_per_command_help_is_local(argv):
    assert isinstance(classify(argv), HelpRequest)


def test_running_exec_inspects_then_executes_with_inherited_io():
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Running"}', "")
        return subprocess.CompletedProcess(argv, 23, "", "")

    outcome = execute_provider(
        classify(["exec", "box", "echo", "hi"]),
        executable="/usr/bin/msb",
        environment={"TOKEN": "value"},
        dependencies=CompatibilityDependencies(run=run),
    )

    assert calls[0][0] == ("/usr/bin/msb", "inspect", "--format", "json", "box")
    assert calls[0][1]["capture_output"] is True
    assert calls[1][0] == (
        "/usr/bin/msb",
        "exec",
        "--no-tty",
        "box",
        "--",
        "echo",
        "hi",
    )
    assert "capture_output" not in calls[1][1]
    assert outcome.exit_code == 23


def test_stopped_exec_starts_before_exec():
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = '{"status":"Stopped"}' if "inspect" in argv else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    execute_provider(
        classify(["--debug", "exec", "box", "true"]),
        executable="/opt/msb",
        environment={},
        dependencies=CompatibilityDependencies(run=run),
    )

    assert calls == [
        ("/opt/msb", "--debug", "inspect", "--format", "json", "box"),
        ("/opt/msb", "--debug", "start", "--quiet", "box"),
        ("/opt/msb", "--debug", "exec", "--no-tty", "box", "--", "true"),
    ]


@pytest.mark.parametrize("stdout", ["not-json", "[]", "{}", '{"status":"Paused"}'])
def test_exec_rejects_malformed_or_unrunnable_state_before_workload(stdout):
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    with pytest.raises(InfrastructureFailure):
        execute_provider(
            classify(["exec", "box", "true"]),
            executable="/opt/msb",
            environment={},
            dependencies=CompatibilityDependencies(run=run),
        )
    assert len(calls) == 1
