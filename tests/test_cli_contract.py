"""Final CLI-to-runner outcome contracts outside the retained inventory."""

import os

from libresbx.cli import main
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
    (tmp_path / ".libresbx").write_text("bwrap\n")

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
