"""Final CLI-to-runner outcome contracts outside the retained inventory."""

import os
import subprocess
from pathlib import Path

from libresbx.cli import main
from libresbx.config import ConfigStore
from libresbx.microsandbox_backend import MicrosandboxDependencies
from libresbx.models import CommandOutcome
from libresbx.runner import RunSessionDependencies


def _executable(path):
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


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
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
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
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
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
