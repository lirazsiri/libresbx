import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = (REPO_ROOT / "src").resolve()


def _sandbox_command():
    """Return the implementation under test.

    The checkout is the default.  SANDBOX_BIN is deliberately the only way to
    select an installed/cross-implementation entry point.
    """
    override = os.environ.get("SANDBOX_BIN")
    if override:
        return [override]
    return [sys.executable, "-m", "bwrapwrap.cli"]


def _checkout_environment(base=None):
    env = dict(os.environ if base is None else base)
    current = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        str(SOURCE_ROOT) if not current else os.pathsep.join((str(SOURCE_ROOT), current))
    )
    return env


def _run(args, cwd=None, env=None, timeout=30):
    merged_env = (
        os.environ.copy() if os.environ.get("SANDBOX_BIN") else _checkout_environment()
    )
    if env:
        merged_env.update(env)
    cmd = _sandbox_command() + args
    if not os.environ.get("SANDBOX_BIN"):
        fixture_bwrap = shutil.which("bwrap", path=merged_env.get("PATH"))
        if fixture_bwrap and Path(fixture_bwrap).resolve() not in {
            Path("/usr/bin/bwrap"),
            Path("/bin/bwrap"),
        }:
            # Production never accepts launcher selection from PATH.  Legacy
            # black-box recorders use the runner's explicit fixture-only seam.
            injected_main = (
                "import sys; "
                "from bwrapwrap.cli import main; "
                "from bwrapwrap.runner import RunSessionDependencies; "
                "raise SystemExit(main(sys.argv[2:], dependencies="
                "RunSessionDependencies(bwrap_executable=sys.argv[1])))"
            )
            cmd = [sys.executable, "-c", injected_main, fixture_bwrap, *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=cwd,
        env=merged_env,
        timeout=timeout,
    )


# Public alias used by test files
run_sandbox = _run


@pytest.fixture
def sandbox_bin():
    command = _sandbox_command()
    if os.environ.get("SANDBOX_BIN"):
        assert os.path.isfile(command[0]), f"sandbox binary not found: {command[0]}"
    else:
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                "import pathlib, bwrapwrap; print(pathlib.Path(bwrapwrap.__file__).resolve())",
            ],
            capture_output=True,
            text=True,
            env=_checkout_environment(),
            check=True,
        )
        module_path = Path(probe.stdout.strip())
        assert module_path.is_relative_to(SOURCE_ROOT), (
            f"tests imported {module_path}, expected checkout under {SOURCE_ROOT}"
        )
    return command[0]


@pytest.fixture(autouse=True)
def isolated_user_environment(tmp_path, monkeypatch):
    """Keep retained tests away from the developer's HOME and command state."""
    home = tmp_path / "home"
    command_bin = tmp_path / "commands"
    claude = home / ".claude"
    encoded_default_cwd = str(tmp_path).replace("/", "-").replace(".", "-")

    command_bin.mkdir()
    (home / ".cargo" / "bin").mkdir(parents=True)
    (home / ".rustup").mkdir()
    (home / ".config").mkdir()
    (claude / "projects" / encoded_default_cwd).mkdir(parents=True)
    (claude / "skills").mkdir()
    (claude / ".credentials.json").write_text("{}\n")
    (claude / "settings.json").write_text("{}\n")
    (claude / "CLAUDE.md").write_text("# fixture\n")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(
        "PATH", os.pathsep.join((str(command_bin), "/usr/bin", "/bin"))
    )
    return {"home": home, "command_bin": command_bin, "claude": claude}


@pytest.fixture
def fake_command(isolated_user_environment):
    """Create deterministic executable commands in the isolated PATH."""
    def create(name, body="#!/bin/sh\nexit 0\n"):
        path = isolated_user_environment["command_bin"] / name
        path.write_text(body)
        path.chmod(0o755)
        return path

    return create


@pytest.fixture
def tmp_cwd(tmp_path):
    """Provide a temporary directory to use as cwd for sandbox commands."""
    return str(tmp_path)


@pytest.fixture
def skip_no_bwrap():
    if not shutil.which("bwrap"):
        pytest.skip("bwrap not installed")
