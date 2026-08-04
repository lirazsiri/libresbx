"""Opt-in real-host proof for persistent Microsandbox PID 1 selection."""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from typing import Collection, Mapping, NoReturn

import pytest


REAL_MODE = "LIBRESBX_RUN_REAL_MICROSANDBOX_INIT"
REAL_IMAGE = "LIBRESBX_REAL_INIT_IMAGE"
MSB_EXECUTABLE = "LIBRESBX_REAL_MSB"
MSB_HOME = "LIBRESBX_REAL_MSB_HOME"
EXPECTED_MSB_VERSION = "msb 0.6.8"
APPROVED_IMAGE = (
    "lscr.io/linuxserver/baseimage-ubuntu@sha256:"
    "ecaa091d46d431796bb153890e6af8276561a6ccfd02c44686e1b14c6b85cdd1"
)
REPO_ROOT = Path(__file__).resolve().parents[1]


def _fail(message: str) -> NoReturn:
    pytest.fail(message)


def _run(
    command: list[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout: float = 300,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            env=dict(environment),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        _fail(f"command could not run: {command!r}: {error}")


def _success(
    result: subprocess.CompletedProcess[str], operation: str
) -> subprocess.CompletedProcess[str]:
    if result.returncode != 0:
        _fail(
            f"{operation} failed: exit={result.returncode}, "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
    return result


def _required_resolved_path(variable: str, *, directory: bool) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        kind = "directory" if directory else "executable"
        _fail(f"{variable} is required when {REAL_MODE}=1; provide a {kind}")
    path = Path(raw)
    if not path.is_absolute():
        _fail(f"{variable} must be an absolute path: {raw!r}")
    try:
        observed = path.stat()
        resolved = path.resolve(strict=True)
    except OSError as error:
        _fail(f"{variable} is unavailable: {raw!r}: {error}")
    if resolved != path:
        _fail(f"{variable} must already be resolved: {path} -> {resolved}")
    if directory:
        if not stat.S_ISDIR(observed.st_mode):
            _fail(f"{variable} must name a directory: {path}")
    elif not stat.S_ISREG(observed.st_mode) or not os.access(path, os.X_OK):
        _fail(f"{variable} must name an executable regular file: {path}")
    return path


def _preflight(
    tmp_path: Path,
) -> tuple[str, Path, dict[str, str], Path, Path]:
    if os.environ.get(REAL_MODE) != "1":
        pytest.skip(f"set {REAL_MODE}=1 to run the real init proof")

    image = os.environ.get(REAL_IMAGE)
    if not image:
        _fail(f"{REAL_IMAGE} is required when {REAL_MODE}=1")
    if image != APPROVED_IMAGE:
        _fail(
            f"{REAL_IMAGE} must use the validated digest-pinned image "
            f"{APPROVED_IMAGE!r}; observed {image!r}"
        )
    executable = _required_resolved_path(MSB_EXECUTABLE, directory=False)
    msb_home = _required_resolved_path(MSB_HOME, directory=True)

    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    project = tmp_path / "project"
    for directory in (home, xdg, project):
        directory.mkdir(parents=True, exist_ok=True)
    exposed_msb = home / ".local" / "bin" / "msb"
    exposed_msb.parent.mkdir(parents=True)
    exposed_msb.symlink_to(executable)

    environment = dict(os.environ)
    environment.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg),
            "MSB_HOME": str(msb_home),
            "PATH": os.pathsep.join((str(exposed_msb.parent), "/usr/bin", "/bin")),
            "PYTHONPATH": str(REPO_ROOT / "src"),
        }
    )
    version = _success(
        _run(
            [str(executable), "--version"],
            cwd=project,
            environment=environment,
            timeout=30,
        ),
        "Microsandbox version preflight",
    )
    if version.stdout != f"{EXPECTED_MSB_VERSION}\n" or version.stderr:
        _fail(
            "Microsandbox version preflight requires exact canonical output; "
            f"stdout={version.stdout!r}, stderr={version.stderr!r}"
        )
    _success(
        _run(
            [str(executable), "doctor"],
            cwd=project,
            environment=environment,
            timeout=120,
        ),
        "Microsandbox KVM preflight",
    )
    return image, executable, environment, project, xdg


def _libresbx(
    project: Path,
    environment: Mapping[str, str],
    *arguments: str,
    timeout: float = 300,
) -> subprocess.CompletedProcess[str]:
    return _run(
        [sys.executable, "-m", "libresbx.cli", *arguments],
        cwd=project,
        environment=environment,
        timeout=timeout,
    )


def _msb(
    executable: Path,
    project: Path,
    environment: Mapping[str, str],
    *arguments: str,
    timeout: float = 180,
) -> subprocess.CompletedProcess[str]:
    return _run(
        [str(executable), *arguments],
        cwd=project,
        environment=environment,
        timeout=timeout,
    )


def _sandbox_name(preview: subprocess.CompletedProcess[str]) -> str:
    _success(preview, "LibreSBX init dry-run")
    try:
        create = preview.stdout.split("# create-if-missing\n", 1)[1].split(
            "\n\n", 1
        )[0]
        argv = shlex.split(create)
        return argv[argv.index("--name") + 1]
    except (IndexError, ValueError) as error:
        _fail(f"dry-run did not expose a sandbox name: {preview.stdout!r}: {error}")


def _assert_selected_pid_one(
    result: subprocess.CompletedProcess[str], operation: str
) -> None:
    _success(result, operation)
    lines = result.stdout.splitlines()
    if lines != [
        "comm=s6-linux-init",
        "argv0=/package/admin/s6-linux-init/command/s6-linux-init",
    ]:
        _fail(
            f"{operation} did not prove the selected PID 1; "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )


def _status(
    executable: Path,
    project: Path,
    environment: Mapping[str, str],
    name: str,
) -> str:
    result = _success(
        _msb(
            executable,
            project,
            environment,
            "inspect",
            "--format",
            "json",
            name,
        ),
        "Microsandbox lifecycle inspection",
    )
    try:
        document = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        _fail(f"Microsandbox inspect returned invalid JSON: {error}")
    if not isinstance(document, dict) or not isinstance(document.get("status"), str):
        _fail(f"Microsandbox inspect returned an unsupported shape: {document!r}")
    return document["status"]


def _sandbox_names(
    executable: Path,
    project: Path,
    environment: Mapping[str, str],
) -> set[str]:
    listed = _success(
        _msb(
            executable,
            project,
            environment,
            "list",
            "--format",
            "json",
        ),
        "Microsandbox inventory",
    )
    try:
        records = json.loads(listed.stdout)
    except json.JSONDecodeError as error:
        _fail(f"Microsandbox inventory returned invalid JSON: {error}")
    if not isinstance(records, list):
        _fail(f"Microsandbox inventory returned an unsupported shape: {records!r}")
    return {
        name
        for record in records
        if isinstance(record, dict)
        and isinstance((name := record.get("name")), str)
    }


def _cleanup(
    executable: Path,
    project: Path,
    environment: Mapping[str, str],
    owned_names: Collection[str],
) -> None:
    present = _sandbox_names(executable, project, environment)
    for name in sorted(set(owned_names) & present):
        _msb(
            executable,
            project,
            environment,
            "rm",
            "--force",
            "--quiet",
            name,
        )
    remaining = set(owned_names) & _sandbox_names(
        executable, project, environment
    )
    if remaining:
        _fail(f"real init proof left owned sandboxes behind: {sorted(remaining)!r}")


@pytest.mark.parametrize(
    ("mode", "init"),
    (("auto", "auto"), ("absolute", "/init")),
)
def test_real_libresbx_init_persists_across_lifecycle(tmp_path, mode, init):
    image, executable, environment, project, xdg = _preflight(tmp_path)
    template = xdg / "libresbx" / "templates" / f"init-{mode}"
    template.parent.mkdir(parents=True)
    template.write_text(f"FROM {image}\nINIT {init}\n")
    common = (
        "--disable-git-isolation",
        "--keepalive",
        "--no-net",
        "--template",
        f"init-{mode}",
    )
    pid_one_command = (
        "/bin/sh",
        "-c",
        "printf 'comm='; cat /proc/1/comm; "
        "printf 'argv0='; tr '\\0' '\\n' </proc/1/cmdline | head -n 1",
    )
    preview = _libresbx(project, environment, *common, "--dry-run", "true")
    name = _sandbox_name(preview)
    if name in _sandbox_names(executable, project, environment):
        _fail(f"{mode} init sandbox already existed before this proof: {name!r}")

    try:
        created = _libresbx(
            project,
            environment,
            *common,
            *pid_one_command,
            timeout=600,
        )
        _assert_selected_pid_one(created, f"{mode} init create")
        if _status(executable, project, environment, name) != "Running":
            _fail(f"{mode} init sandbox was not running after create")

        _success(
            _libresbx(project, environment, "stop", name),
            f"{mode} init stop",
        )
        if _status(executable, project, environment, name) != "Stopped":
            _fail(f"{mode} init sandbox was not stopped")

        restarted = _libresbx(
            project,
            environment,
            *common,
            *pid_one_command,
            timeout=300,
        )
        _assert_selected_pid_one(restarted, f"{mode} init restart")
        restarted_status = _status(executable, project, environment, name)
        if restarted_status != "Stopped":
            _fail(
                f"{mode} init sandbox did not restore its stopped state after "
                f"restart: status={restarted_status!r}; "
                f"stdout={restarted.stdout!r}, stderr={restarted.stderr!r}"
            )

        _success(
            _libresbx(project, environment, "rm", name),
            f"{mode} init removal",
        )
        listed = _success(
            _msb(
                executable,
                project,
                environment,
                "list",
                "--format",
                "json",
            ),
            "final Microsandbox inventory",
        )
        records = json.loads(listed.stdout)
        if any(
            isinstance(record, dict) and record.get("name") == name
            for record in records
        ):
            _fail(f"{mode} init sandbox remained after public CLI removal")
    finally:
        _cleanup(executable, project, environment, (name,))
