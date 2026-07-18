"""Final CLI-to-runner outcome contracts outside the retained inventory."""

import os
import json
import subprocess
from pathlib import Path

import pytest

from libresbx.cli import main
from libresbx.config import ConfigStore
from libresbx.git_return import plan_workspace as real_plan_workspace
from libresbx.microsandbox_backend import MicrosandboxDependencies
from libresbx.models import CommandOutcome
from libresbx.runner import RunSessionDependencies


def _executable(path):
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


def _microsandbox_dependencies(run):
    def supported_run(argv, **kwargs):
        if tuple(argv)[1:] == ("--version",):
            return subprocess.CompletedProcess(argv, 0, "microsandbox 0.5.3\n", "")
        return run(argv, **kwargs)

    return MicrosandboxDependencies(run=supported_run)


def _preview_live_policy(monkeypatch):
    monkeypatch.setattr(
        "libresbx.cli.plan_workspace",
        lambda cwd, **kwargs: real_plan_workspace(cwd, preview=True),
    )


def _dependencies(tmp_path, outcome):
    helper = _executable(tmp_path / "trusted-bwrap")

    class Session:
        def __init__(self, _plan):
            pass

        def wait(self):
            return outcome

        def close(self):
            pass

    return RunSessionDependencies(
        bwrap_executable=str(helper),
        session_factory=Session,
    )


def test_cli_returns_normal_workload_exit_code(tmp_path):
    result = main(
        ["--no-kvm", "true"],
        environment={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        dependencies=_dependencies(tmp_path, CommandOutcome(exit_code=23)),
    )

    assert result == 23


def test_config_bwrap_selects_bubblewrap_backend(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(tmp_path))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("bwrap\n")

    result = main(
        ["true"],
        environment={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        dependencies=_dependencies(tmp_path, CommandOutcome(exit_code=17)),
    )

    assert result == 17


def test_cli_replays_workload_signal_instead_of_flattening_it(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr("libresbx.cli.signal.signal", lambda *args: calls.append(args))
    monkeypatch.setattr("libresbx.cli.os.kill", lambda *args: calls.append(args))

    result = main(
        ["--no-kvm", "true"],
        environment={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        dependencies=_dependencies(tmp_path, CommandOutcome(signal=15)),
    )

    assert calls[0][0] == 15
    assert calls[1] == (os.getpid(), 15)
    assert result == 143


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
        stdout = '{"status":"Stopped"}' if "inspect" in argv else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "-i", "--env", "TOKEN", "box", "--", "echo", "hello"],
        environment={"HOME": str(home), "TOKEN": "secret"},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert [call[0] for call in calls] == [
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "start", "--quiet", "box"),
        (
            str(binary), "exec", "--stream", "--env", "TOKEN=secret",
            "box", "--", "echo", "hello",
        ),
    ]
    assert "capture_output" not in calls[-1][1]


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


def test_ls_name_selector_filters_json_inventory(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    records = [{"name": "sbx-alpha-1"}, {"name": "sbx-beta-2"}]

    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    result = main(
        ["ls", "alpha", "--json"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert json.loads(capsys.readouterr().out) == [records[0]]


def test_ls_name_selector_preserves_native_colored_table(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    records = [{"name": "sbx-alpha-1"}, {"name": "sbx-beta-2"}]
    native = (
        "\x1b[36;1mNAME          IMAGE    STATUS\x1b[0m\n"
        "sbx-alpha-1   node     \x1b[32;1mrunning\x1b[0m\n"
        "sbx-beta-2    node     \x1b[2mstopped\x1b[0m\n"
    )

    def run(argv, **kwargs):
        stdout = json.dumps(records) if "--format" in argv else native
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["ls", "alpha"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    output = capsys.readouterr().out
    assert result == 0
    assert "\x1b[36;1mNAME" in output
    assert "\x1b[32;1mrunning" in output
    assert "sbx-alpha-1" in output
    assert "sbx-beta-2" not in output


def test_ls_directory_selector_uses_native_label_filter(tmp_path, capsys):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "native output\n", "")

    result = main(
        ["ls", str(project)],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls == [
        (
            (
                str(binary),
                "list",
                "--label",
                "sbx.managed=true",
                "--label",
                f"sbx.cwd={project}",
            ),
            {"env": {"HOME": str(home)}, "check": False},
        )
    ]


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
                        "labels": {"sbx.managed": "true", "sbx.cwd": cwd}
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


def test_rm_rejects_ambiguous_name_without_force(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        records = [{"name": "dev-one"}, {"name": "dev-two"}]
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    result = main(
        ["rm", "dev"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert all(call[1] != "rm" for call in calls)
    assert "use --force" in capsys.readouterr().err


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
        ["rm", "--all", "--force"],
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


def test_explicit_run_workspace_drives_managed_project_context(tmp_path, monkeypatch):
    outer = tmp_path / "outer"
    project = outer / "project"
    outer.mkdir()
    project.mkdir()
    (project / ".libresbx").write_text("bwrap\nptrace\ntemplate malicious\n")
    store = ConfigStore(str(project), home=str(tmp_path))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("bwrap\nno-net\n")
    helper = _executable(tmp_path / "trusted-bwrap")
    commands = tmp_path / "commands"
    commands.mkdir(exist_ok=True)
    _executable(commands / "codex")
    plans = []

    class Session:
        def __init__(self, plan):
            plans.append(plan)

        def wait(self):
            return CommandOutcome(exit_code=0)

        def close(self):
            pass

    monkeypatch.chdir(outer)
    result = main(
        ["run", "codex", "./project", "--", "prompt"],
        environment={
            "HOME": str(tmp_path),
            "PATH": f"{commands}:/usr/bin:/bin",
        },
        dependencies=RunSessionDependencies(
            bwrap_executable=str(helper), session_factory=Session
        ),
    )

    assert result == 0
    argv = plans[0].argv
    bind = argv.index("--bind", argv.index("--hostname"))
    assert argv[bind + 1 : bind + 3] == (str(project), str(project))
    assert argv[argv.index("--chdir") + 1] == str(project)
    assert "--unshare-net" in argv
    assert "--cap-add" not in argv
    assert "./project" not in argv
    assert argv[-1] == "prompt"


def test_run_workspace_drives_kvm_template_projection_identity_and_session(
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
        ["run", "codex", "./project", "--", "prompt"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    create = next(argv for argv in calls if argv[1] == "create")
    sandbox_name = create[create.index("--name") + 1]
    assert sandbox_name.startswith("sbx-project-")
    assert create[create.index("--memory") + 1] == "2G"
    assert create[create.index("--mount-dir") + 1] == f"{project}:{project}"
    assert create[create.index("--copy-file") + 1] == (
        f"{project / 'asset'}:/opt/workspace-asset"
    )
    execute = calls[-1]
    assert execute[0] == str(binary)
    assert sandbox_name in execute
    assert execute[execute.index("--workdir") + 1] == str(project)
    assert "WORKSPACE_TEMPLATE=enabled" in execute
    assert execute[-2:] == ("codex", "prompt")
    assert "./project" not in execute


def test_unknown_operand_remains_managed_and_preserves_outcome(tmp_path):
    commands = tmp_path / "commands"
    commands.mkdir(exist_ok=True)
    _executable(commands / "provider-looking-unknown")
    result = main(
        ["--no-kvm", "provider-looking-unknown", "exact arg"],
        environment={"HOME": str(tmp_path), "PATH": f"{commands}:/usr/bin:/bin"},
        dependencies=_dependencies(tmp_path, CommandOutcome(exit_code=31)),
    )

    assert result == 31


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
