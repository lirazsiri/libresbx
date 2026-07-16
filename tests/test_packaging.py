"""Offline wheel and console-script smoke coverage."""

import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

from conftest import REPO_ROOT


def _run(command, **kwargs):
    return subprocess.run(command, capture_output=True, text=True, check=True, **kwargs)


def test_wheel_installs_both_entry_points_without_network(tmp_path):
    source = tmp_path / "source"
    wheelhouse = tmp_path / "wheelhouse"
    environment = tmp_path / "venv"
    smoke_cwd = tmp_path / "outside-source"
    source.mkdir()
    wheelhouse.mkdir()
    smoke_cwd.mkdir()
    shutil.copy2(REPO_ROOT / "pyproject.toml", source / "pyproject.toml")
    shutil.copy2(REPO_ROOT / "README.md", source / "README.md")
    shutil.copytree(REPO_ROOT / "src", source / "src")

    build_script = """
import pathlib
import sys
import wheel
from setuptools.build_meta import build_wheel

wheel_dir = pathlib.Path(sys.argv[1]).resolve()
name = build_wheel(str(wheel_dir))
print((wheel_dir / name).resolve())
"""
    built = _run(
        [sys.executable, "-I", "-c", build_script, str(wheelhouse)],
        cwd=source,
        env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    wheel_path = Path(built.stdout.strip().splitlines()[-1])
    assert wheel_path.is_file()
    assert wheel_path.parent == wheelhouse

    venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / "bin" / "python"
    _run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            str(wheel_path),
        ],
        cwd=smoke_cwd,
        env={"PATH": "/usr/bin:/bin", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
    )

    smoke_env = os.environ.copy()
    smoke_env.pop("PYTHONPATH", None)
    smoke_env["HOME"] = str(tmp_path / "smoke-home")
    smoke_env["PATH"] = os.pathsep.join(
        (str(environment / "bin"), "/usr/bin", "/bin")
    )
    for entry_point in ("bww", "sandbox"):
        result = _run(
            [str(environment / "bin" / entry_point), "--help"],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert result.stdout.startswith("Usage: bww [OPTIONS]")
        assert "--kvm" in result.stdout
        assert "Microsandbox" in result.stdout

    imported = _run(
        [
            str(python),
            "-I",
            "-c",
            "import pathlib, bwrapwrap; print(pathlib.Path(bwrapwrap.__file__).resolve())",
        ],
        cwd=smoke_cwd,
        env=smoke_env,
    )
    assert str(environment.resolve()) in imported.stdout.strip()
    assert str(REPO_ROOT.resolve()) not in imported.stdout.strip()
