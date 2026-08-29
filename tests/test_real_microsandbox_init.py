"""Opt-in real-host proofs for persistent init and orphan reaping."""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Collection, Mapping, NoReturn

import pytest


REAL_MODE = "LIBRESBX_RUN_REAL_MICROSANDBOX_INIT"
REAL_BUILTIN_REAPING_MODE = "LIBRESBX_RUN_REAL_BUILTIN_REAPING"
REAL_IMAGE = "LIBRESBX_REAL_INIT_IMAGE"
MSB_EXECUTABLE = "LIBRESBX_REAL_MSB"
MSB_HOME = "LIBRESBX_REAL_MSB_HOME"
BUILTIN_MSB_HOME = "LIBRESBX_REAL_BUILTIN_MSB_HOME"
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


def _required_resolved_path(
    variable: str, *, directory: bool, mode: str = REAL_MODE
) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        kind = "directory" if directory else "executable"
        _fail(f"{variable} is required when {mode}=1; provide a {kind}")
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


def _builtin_reaping_preflight(
    tmp_path: Path,
) -> tuple[Path, dict[str, str], Path]:
    if os.environ.get(REAL_BUILTIN_REAPING_MODE) != "1":
        pytest.skip(
            f"set {REAL_BUILTIN_REAPING_MODE}=1 to run the real built-in "
            "orphan-reaping proof"
        )

    executable = _required_resolved_path(
        MSB_EXECUTABLE,
        directory=False,
        mode=REAL_BUILTIN_REAPING_MODE,
    )
    msb_home = _required_resolved_path(
        BUILTIN_MSB_HOME,
        directory=True,
        mode=REAL_BUILTIN_REAPING_MODE,
    )
    directories = {
        "HOME": tmp_path / "home",
        "XDG_CONFIG_HOME": tmp_path / "xdg-config",
        "XDG_CACHE_HOME": tmp_path / "xdg-cache",
        "XDG_STATE_HOME": tmp_path / "xdg-state",
    }
    project = tmp_path / "project"
    for directory in (*directories.values(), project):
        directory.mkdir(parents=True, exist_ok=True)
    exposed_msb = directories["HOME"] / ".local" / "bin" / "msb"
    exposed_msb.parent.mkdir(parents=True)
    exposed_msb.symlink_to(executable)

    environment = dict(os.environ)
    environment.update(
        {
            **{name: str(path) for name, path in directories.items()},
            "MSB_HOME": str(msb_home),
            "PATH": os.pathsep.join(
                (str(exposed_msb.parent), "/usr/bin", "/bin")
            ),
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
    return executable, environment, project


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


_DOUBLE_FORK_WORKLOAD = """
const {spawn} = require('child_process');
const middle = `
  const {spawn} = require('child_process');
  const child = spawn('/bin/sleep', ['0.05'], {detached: true, stdio: 'ignore'});
  child.unref();
`;
for (let index = 0; index < 32; index += 1) {
  const child = spawn(process.execPath, ['-e', middle], {stdio: 'ignore'});
  child.unref();
}
setTimeout(() => {}, 500);
""".strip()

_PID_ONE_ZOMBIES = """
const fs = require('fs');
let zombies = 0;
for (const entry of fs.readdirSync('/proc')) {
  if (!/^\\d+$/.test(entry)) continue;
  try {
    const stat = fs.readFileSync(`/proc/${entry}/stat`, 'utf8');
    const fields = stat.slice(stat.lastIndexOf(')') + 2).trim().split(/\\s+/);
    if (fields[0] === 'Z' && fields[1] === '1') zombies += 1;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
}
console.log(zombies);
""".strip()

_PID_ONE_VECTOR = """
const fs = require('fs');
const vector = fs.readFileSync('/proc/1/cmdline')
  .toString('utf8').split('\\0').filter(Boolean);
console.log(JSON.stringify(vector));
""".strip()


@pytest.mark.parametrize("agent", ("codex", "claude"))
@pytest.mark.parametrize("docker", (False, True), ids=("without-docker", "docker"))
def test_real_builtin_agents_reap_orphans_and_remain_reusable(
    tmp_path, agent, docker
):
    executable, environment, project = _builtin_reaping_preflight(tmp_path)
    before = _sandbox_names(executable, project, environment)
    common = (
        "--disable-git-isolation",
        "--keepalive",
        "--docker=on" if docker else "--no-docker",
        "-t",
        agent,
    )
    preview = _libresbx(
        project,
        environment,
        *common,
        "--dry-run",
        "node",
        "-e",
        _PID_ONE_VECTOR,
    )
    name = _sandbox_name(preview)
    if name in before:
        _fail(f"built-in reaping sandbox already existed: {name!r}")

    cleanup_failures: list[str] = []
    try:
        pid_one = _success(
            _libresbx(
                project,
                environment,
                *common,
                "node",
                "-e",
                _PID_ONE_VECTOR,
                timeout=600,
            ),
            f"{agent} docker={docker} PID 1 vector",
        )
        try:
            observed_vector = json.loads(pid_one.stdout)
        except json.JSONDecodeError as error:
            _fail(f"PID 1 vector returned invalid JSON: {error}")
        expected_vector = [
            "/usr/bin/tini",
            "-s",
            "--",
            "/bin/sleep",
            "infinity",
        ]
        if observed_vector != expected_vector:
            _fail(
                f"{agent} docker={docker} selected the wrong PID 1 vector: "
                f"expected={expected_vector!r}, observed={observed_vector!r}"
            )
        after_create = _sandbox_names(executable, project, environment)
        if name not in after_create:
            _fail(
                f"{agent} docker={docker} did not create the planned sandbox: "
                f"expected={name!r}, observed={sorted(after_create)!r}"
            )

        for round_number in range(1, 4):
            _success(
                _libresbx(
                    project,
                    environment,
                    *common,
                    "node",
                    "-e",
                    _DOUBLE_FORK_WORKLOAD,
                    timeout=180,
                ),
                f"{agent} docker={docker} double-fork round {round_number}",
            )
            observed_zombies = None
            for _attempt in range(12):
                probe = _success(
                    _libresbx(
                        project,
                        environment,
                        *common,
                        "node",
                        "-e",
                        _PID_ONE_ZOMBIES,
                        timeout=120,
                    ),
                    f"{agent} docker={docker} PID 1 zombie probe",
                )
                try:
                    observed_zombies = int(probe.stdout.strip())
                except ValueError:
                    _fail(
                        "PID 1 zombie probe returned a non-integer: "
                        f"{probe.stdout!r}"
                    )
                if observed_zombies == 0:
                    break
                time.sleep(0.25)
            if observed_zombies != 0:
                _fail(
                    f"{agent} docker={docker} retained PID-1-owned zombies "
                    f"after round {round_number}: count={observed_zombies}"
                )

        if docker:
            _success(
                _libresbx(
                    project,
                    environment,
                    *common,
                    "docker",
                    "info",
                    timeout=180,
                ),
                f"{agent} Docker readiness before lifecycle restart",
            )
            _success(
                _libresbx(project, environment, "stop", name, timeout=180),
                f"{agent} Docker sandbox stop",
            )
            if _status(executable, project, environment, name) != "Stopped":
                _fail(f"{agent} Docker sandbox did not stop before restart")
            _success(
                _libresbx(
                    project,
                    environment,
                    *common,
                    "docker",
                    "info",
                    timeout=300,
                ),
                f"{agent} Docker readiness after public restart",
            )
            if _status(executable, project, environment, name) != "Running":
                _fail(
                    f"{agent} Docker sandbox was not running after public restart"
                )
        else:
            unavailable = _libresbx(
                project,
                environment,
                *common,
                "docker",
                "info",
                timeout=120,
            )
            if unavailable.returncode == 0:
                _fail(
                    f"{agent} non-Docker image unexpectedly provided Docker"
                )

        second = _success(
            _libresbx(
                project,
                environment,
                *common,
                "/bin/sh",
                "-c",
                "printf 'second-command-ok\\n'",
                timeout=120,
            ),
            f"{agent} docker={docker} second command",
        )
        if second.stdout != "second-command-ok\n":
            _fail(
                f"second command returned unexpected output: {second.stdout!r}"
            )
    finally:
        if name in _sandbox_names(executable, project, environment):
            removed = _libresbx(
                project,
                environment,
                "rm",
                name,
                timeout=180,
            )
            if removed.returncode != 0:
                cleanup_failures.append(
                    f"{name}: exit={removed.returncode}, "
                    f"stdout={removed.stdout!r}, stderr={removed.stderr!r}"
                )
        remaining = _sandbox_names(executable, project, environment)
        if name in remaining:
            cleanup_failures.append(
                f"owned sandbox remained after cleanup: {name!r}"
            )
        if cleanup_failures:
            _fail("built-in reaping cleanup failed: " + "; ".join(cleanup_failures))
