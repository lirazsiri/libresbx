"""Opt-in release proof for host-native built-in agent projection."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

from libresbx.host_agents import HostAgentPayload, resolve_host_agent


IMAGES = {
    "codex": "docker/sandbox-templates:codex",
    "claude": "docker/sandbox-templates:claude-code",
}
BASELINES = {
    "codex": "9.98s (Codex host/guest 0.145.0)",
    "claude": "10.85s (Claude host 2.1.216/registry guest 2.1.195)",
}
RUNS_PER_AGENT = 5
MAXIMUM_SECONDS = 3.0
SOURCE_ROOT = Path(__file__).parents[1]
PERFORMANCE_WORKSPACE = Path("/home/z/projects/helloworld")
PERFORMANCE_CONFIG_HOME = Path("/tmp/libresbx-perf-empty-config")
TIME_EXECUTABLE = Path("/usr/bin/time")


@dataclass(frozen=True)
class RealRuntime:
    msb: Path
    sbx: Path
    home: Path
    workspace: Path
    workspace_head: bytes
    config_home: Path
    environment: dict[str, str]
    payloads: dict[str, HostAgentPayload]
    versions: dict[str, subprocess.CompletedProcess[bytes]]


def _run(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = 120,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def _required_resolved_path(variable: str, *, directory: bool) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        pytest.fail(f"{variable} is required when LIBRESBX_REAL_HOST_AGENTS=1")
    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"{variable} must be absolute: {raw!r}")
    try:
        resolved = path.resolve(strict=True)
        observed = path.stat()
    except OSError as error:
        pytest.fail(f"{variable} is unavailable: {raw!r}: {error}")
    if resolved != path:
        pytest.fail(f"{variable} must already be resolved: {path} -> {resolved}")
    expected = stat.S_ISDIR(observed.st_mode) if directory else stat.S_ISREG(
        observed.st_mode
    )
    if not expected:
        kind = "directory" if directory else "regular file"
        pytest.fail(f"{variable} must name a {kind}: {path}")
    if not directory and not os.access(path, os.X_OK):
        pytest.fail(f"{variable} must be executable: {path}")
    return path


def _required_fixed_directory(path: Path, purpose: str) -> Path:
    try:
        resolved = path.resolve(strict=True)
        observed = path.stat()
    except OSError as error:
        pytest.fail(f"{purpose} is unavailable: {path}: {error}")
    if resolved != path:
        pytest.fail(f"{purpose} must already be resolved: {path} -> {resolved}")
    if not stat.S_ISDIR(observed.st_mode):
        pytest.fail(f"{purpose} must name a directory: {path}")
    return path


def _require_empty_config_home() -> bool:
    created = False
    try:
        PERFORMANCE_CONFIG_HOME.mkdir(mode=0o700)
        created = True
    except FileExistsError:
        pass
    config_home = _required_fixed_directory(
        PERFORMANCE_CONFIG_HOME, "benchmark XDG_CONFIG_HOME"
    )
    contents = sorted(item.name for item in config_home.iterdir())
    assert not contents, (
        "benchmark XDG_CONFIG_HOME must be empty; refusing to delete "
        f"unexpected contents from {config_home}: {contents!r}"
    )
    return created


def _install_candidate(venv: Path) -> Path:
    setup_environment = dict(os.environ)
    setup_environment.pop("PYTHONPATH", None)
    setup_environment.update(
        {
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1",
        }
    )
    for operation, command in (
        (
            "create isolated candidate venv",
            [
                sys.executable,
                "-m",
                "venv",
                "--system-site-packages",
                str(venv),
            ],
        ),
        (
            "verify local candidate build backend",
            [
                str(venv / "bin" / "python"),
                "-c",
                "import setuptools, wheel",
            ],
        ),
        (
            "install exact candidate source",
            [
                str(venv / "bin" / "python"),
                "-m",
                "pip",
                "install",
                "--no-build-isolation",
                "--no-deps",
                str(SOURCE_ROOT),
            ],
        ),
    ):
        result = _run(
            command,
            cwd=SOURCE_ROOT,
            environment=setup_environment,
            timeout=180,
        )
        assert result.returncode == 0, (
            f"{operation} failed: exit={result.returncode}, "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
    sbx = venv / "bin" / "sbx"
    assert sbx.is_file() and os.access(sbx, os.X_OK), (
        f"candidate install did not generate an executable sbx entry point: {sbx}"
    )
    return sbx


def _read_elapsed(path: Path, result: subprocess.CompletedProcess[bytes]) -> float:
    try:
        raw = path.read_bytes()
    except OSError as error:
        pytest.fail(
            f"GNU time did not write elapsed evidence to {path}: {error}; "
            f"exit={result.returncode}, stdout={result.stdout!r}, "
            f"stderr={result.stderr!r}"
        )
    match = re.fullmatch(rb"elapsed=([0-9]+(?:\.[0-9]+)?)\n", raw)
    assert match is not None, (
        f"GNU time returned invalid elapsed evidence: {raw!r}; "
        f"exit={result.returncode}, stdout={result.stdout!r}, "
        f"stderr={result.stderr!r}"
    )
    return float(match.group(1))


def _timing_summary(
    agent: str,
    timings: list[float],
    version: subprocess.CompletedProcess[bytes],
) -> str:
    if not timings:
        distribution = "runs=[]"
    else:
        ordered = sorted(timings)
        median = ordered[len(ordered) // 2]
        distribution = (
            f"runs={[round(value, 3) for value in timings]!r}, "
            f"first={timings[0]:.3f}s, median={median:.3f}s, "
            f"min={min(timings):.3f}s, max={max(timings):.3f}s, "
            f"spread={max(timings) - min(timings):.3f}s"
        )
    return (
        f"{agent}: supplied baseline(single cold observation)="
        f"{BASELINES[agent]}, observed exact host/guest version="
        f"(stdout={version.stdout!r}, stderr={version.stderr!r}), "
        f"{distribution}"
    )


def _assert_exact_stdout(
    *,
    agent: str,
    run_number: int,
    result: subprocess.CompletedProcess[bytes],
    host_version: subprocess.CompletedProcess[bytes],
    sandbox_name: str,
    workspace_head: bytes,
) -> None:
    guest_version = result.stdout[: len(host_version.stdout)]
    assert guest_version == host_version.stdout, (
        f"{agent} run {run_number} version stdout differs: "
        f"host={host_version.stdout!r}, guest={guest_version!r}, "
        f"complete_stdout={result.stdout!r}"
    )
    sync_report = result.stdout[len(host_version.stdout) :]
    name = re.escape(os.fsencode(sandbox_name))
    short_head = re.escape(workspace_head[:12])
    expected = re.compile(
        rb"Git refs synchronized for "
        + name
        + rb" under (?P<namespace>refs/remotes/[a-z0-9][a-z0-9._-]*):\n"
        + rb"created (?P=namespace)/master "
        + short_head
        + rb"\n"
    )
    assert expected.fullmatch(sync_report) is not None, (
        f"{agent} run {run_number} returned unexpected stdout after the exact "
        f"version output: {sync_report!r}"
    )


def _json_result(
    result: subprocess.CompletedProcess[bytes], operation: str
) -> object:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )
    try:
        return json.loads(result.stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        pytest.fail(f"{operation} returned invalid JSON: {error}: {result.stdout!r}")


def _list_names(runtime: RealRuntime) -> set[str]:
    result = _run(
        [str(runtime.msb), "list", "--format", "json"],
        cwd=runtime.home,
        environment=runtime.environment,
    )
    records = _json_result(result, "Microsandbox list")
    assert isinstance(records, list), records
    return {
        item["name"]
        for item in records
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def _inspect(runtime: RealRuntime, name: str) -> dict[str, object]:
    result = _run(
        [str(runtime.msb), "inspect", name, "--format", "json"],
        cwd=runtime.home,
        environment=runtime.environment,
    )
    document = _json_result(result, f"inspect {name}")
    assert isinstance(document, dict), document
    return document


def _snapshot(source: Path) -> tuple[tuple[object, ...], ...]:
    entries: list[tuple[object, ...]] = []

    def visit(path: Path, relative: str) -> None:
        metadata = path.lstat()
        if stat.S_ISDIR(metadata.st_mode):
            kind = "directory"
            digest = None
        elif stat.S_ISREG(metadata.st_mode):
            kind = "file"
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            pytest.fail(f"host payload contains unsupported entry: {path}")
        entries.append(
            (
                relative,
                kind,
                stat.S_IMODE(metadata.st_mode),
                metadata.st_size,
                metadata.st_mtime_ns,
                digest,
            )
        )
        if kind == "directory":
            for child in sorted(path.iterdir(), key=lambda item: item.name):
                child_relative = (
                    child.name if relative == "." else f"{relative}/{child.name}"
                )
                visit(child, child_relative)

    visit(source, ".")
    return tuple(entries)


def _project_prefix(workspace: Path) -> str:
    project = re.sub(r"[^a-z0-9]+", "-", workspace.name.lower()).strip("-")[:32]
    return f"sbx-{project or 'project'}-"


def _remove_and_require_absent(
    runtime: RealRuntime, names: set[str]
) -> None:
    failures = []
    for name in sorted(names):
        result = _run(
            [str(runtime.msb), "rm", "--force", "--quiet", name],
            cwd=runtime.home,
            environment=runtime.environment,
            timeout=180,
        )
        if result.returncode != 0:
            failures.append(
                (name, result.returncode, result.stdout, result.stderr)
            )
    remaining = names.intersection(_list_names(runtime))
    assert not failures and not remaining, (
        f"real host-agent cleanup failed: failures={failures!r}, "
        f"remaining={sorted(remaining)!r}"
    )


@pytest.fixture(scope="module")
def real_runtime():
    if os.environ.get("LIBRESBX_REAL_HOST_AGENTS") != "1":
        pytest.skip("set LIBRESBX_REAL_HOST_AGENTS=1 for the real host-agent proof")

    msb = _required_resolved_path("LIBRESBX_TEST_MSB", directory=False)
    home = _required_resolved_path("LIBRESBX_TEST_MSB_HOME", directory=True)
    workspace = _required_fixed_directory(
        PERFORMANCE_WORKSPACE, "benchmark working directory"
    )
    assert TIME_EXECUTABLE.is_file() and os.access(TIME_EXECUTABLE, os.X_OK), (
        f"benchmark requires executable GNU time at {TIME_EXECUTABLE}"
    )
    config_created = _require_empty_config_home()
    try:
        candidate_directory = tempfile.TemporaryDirectory(
            prefix="libresbx-candidate-",
            dir="/tmp",
        )
        candidate_root = Path(candidate_directory.name)
        sbx = _install_candidate(candidate_root / "venv")
        environment = dict(os.environ)
        environment.pop("PYTHONPATH", None)
        environment.update(
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(PERFORMANCE_CONFIG_HOME),
                "PATH": (
                    f"{sbx.parent}{os.pathsep}{msb.parent}{os.pathsep}"
                    f"{environment.get('PATH', '')}"
                ),
            }
        )
        discovered_msb = shutil.which("msb", path=environment["PATH"])
        assert discovered_msb is not None
        assert Path(discovered_msb).resolve(strict=True) == msb
        discovered_sbx = shutil.which("sbx", path=environment["PATH"])
        assert discovered_sbx is not None
        assert Path(discovered_sbx).resolve(strict=True) == sbx
        workspace_head_result = _run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=workspace,
            environment=environment,
        )
        assert workspace_head_result.returncode == 0, (
            f"benchmark workspace HEAD is unavailable: "
            f"stdout={workspace_head_result.stdout!r}, "
            f"stderr={workspace_head_result.stderr!r}"
        )
        workspace_head = workspace_head_result.stdout.rstrip(b"\n")
        assert re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", workspace_head), (
            f"benchmark workspace HEAD is invalid: {workspace_head!r}"
        )

        doctor = _run(
            [str(msb), "doctor"],
            cwd=home,
            environment=environment,
        )
        assert doctor.returncode == 0, (
            f"Microsandbox doctor failed: stdout={doctor.stdout!r}, "
            f"stderr={doctor.stderr!r}"
        )
        images = _json_result(
            _run(
                [str(msb), "image", "list", "--format", "json"],
                cwd=home,
                environment=environment,
            ),
            "cached image list",
        )
        assert isinstance(images, list), images
        cached = {
            item.get("reference") for item in images if isinstance(item, dict)
        }
        missing_images = set(IMAGES.values()).difference(cached)
        assert not missing_images, (
            "real host-agent proof requires cached built-in images and will not "
            f"pull them: missing={sorted(missing_images)!r}"
        )

        payloads: dict[str, HostAgentPayload] = {}
        versions: dict[str, subprocess.CompletedProcess[bytes]] = {}
        for agent in IMAGES:
            discovered = shutil.which(agent, path=environment["PATH"])
            assert discovered is not None, (
                f"real host-agent proof requires a resolvable host {agent}"
            )
            command = Path(discovered).resolve(strict=True)
            payload = resolve_host_agent(agent, environment=environment)
            assert payload is not None, (
                f"host {agent} exists but is not a compatible Linux x86-64 payload: "
                f"{command}"
            )
            version = _run(
                [str(command), "--version"],
                cwd=home,
                environment=environment,
            )
            assert version.returncode == 0
            assert version.stdout or version.stderr, (
                f"host {agent} --version returned empty output"
            )
            assert (
                version.returncode,
                version.stdout,
                version.stderr,
            ) == (
                payload.version.status,
                payload.version.stdout,
                payload.version.stderr,
            )
            payloads[agent] = payload
            versions[agent] = version

        yield RealRuntime(
            msb,
            sbx,
            home,
            workspace,
            workspace_head,
            PERFORMANCE_CONFIG_HOME,
            environment,
            payloads,
            versions,
        )
    finally:
        _require_empty_config_home()
        if config_created:
            PERFORMANCE_CONFIG_HOME.rmdir()
        if "candidate_directory" in locals():
            candidate_directory.cleanup()


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_real_host_agent_projection_is_read_only_fast_and_exact(
    real_runtime: RealRuntime,
    agent: str,
):
    payload = real_runtime.payloads[agent]
    host_version = real_runtime.versions[agent]
    timings: list[float] = []
    workspace = real_runtime.workspace
    prefix = _project_prefix(workspace)
    seen_names: set[str] = set()
    timing_directory = Path(real_runtime.sbx).parents[1] / "timings"
    timing_directory.mkdir(exist_ok=True)
    try:
        for run_number in range(1, RUNS_PER_AGENT + 1):
            _require_empty_config_home()
            before_names = _list_names(real_runtime)
            before_source = _snapshot(Path(payload.source))
            owned_names: set[str] = set()
            timing_path = timing_directory / f"{agent}-{run_number}.txt"
            assert not timing_path.exists(), timing_path
            command = [
                str(TIME_EXECUTABLE),
                "-f",
                "elapsed=%e",
                "-o",
                str(timing_path),
                "env",
                f"XDG_CONFIG_HOME={real_runtime.config_home}",
                "sbx",
                "--new",
                "--template",
                agent,
                agent,
                "--version",
            ]
            try:
                result = _run(
                    command,
                    cwd=workspace,
                    environment=real_runtime.environment,
                    timeout=30,
                )
                elapsed = _read_elapsed(timing_path, result)
                timings.append(elapsed)

                after_names = _list_names(real_runtime)
                owned_names = {
                    name
                    for name in after_names.difference(before_names)
                    if name.startswith(prefix)
                }
                assert result.returncode == host_version.returncode, (
                    f"{agent} run {run_number} failed after {elapsed:.3f}s: "
                    f"stdout={result.stdout!r}, stderr={result.stderr!r}, "
                    f"new={sorted(owned_names)!r}"
                )
                assert result.stderr == host_version.stderr
                assert len(owned_names) == 1, (
                    f"{agent} run {run_number} created {sorted(owned_names)!r}"
                )
                name = next(iter(owned_names))
                assert name not in seen_names, (
                    f"{agent} run {run_number} reused prior clean-run name {name!r}"
                )
                seen_names.add(name)
                _assert_exact_stdout(
                    agent=agent,
                    run_number=run_number,
                    result=result,
                    host_version=host_version,
                    sandbox_name=name,
                    workspace_head=real_runtime.workspace_head,
                )
                inspected = _inspect(real_runtime, name)
                active = inspected.get("active_config")
                assert isinstance(active, dict), inspected
                labels = active.get("labels")
                assert isinstance(labels, dict), active
                assert labels.get("sbx.agent-kind") == agent
                assert labels.get("sbx.agent-mode") == "local"
                mounts = active.get("mounts")
                assert isinstance(mounts, list), active
                selected = [
                    mount
                    for mount in mounts
                    if isinstance(mount, dict)
                    and mount.get("host") == payload.source
                    and mount.get("guest") == payload.guest_source
                ]
                assert len(selected) == 1, selected
                mount = selected[0]
                assert mount.get("type") == "Bind", mount
                options = mount.get("options")
                assert isinstance(options, dict), mount
                assert options.get("readonly") is True, mount

                mutation = _run(
                    [
                        str(real_runtime.msb),
                        "exec",
                        "--no-tty",
                        "--quiet",
                        "--user",
                        "root",
                        name,
                        "--",
                        "/bin/sh",
                        "-c",
                        'printf x >>"$1"',
                        "host-agent-readonly-proof",
                        payload.executable,
                    ],
                    cwd=workspace,
                    environment=real_runtime.environment,
                )
                assert mutation.returncode != 0, (
                    f"guest root unexpectedly appended to {payload.executable}"
                )
                diagnostic = (mutation.stdout + mutation.stderr).lower()
                assert (
                    b"read-only file system" in diagnostic or b"erofs" in diagnostic
                ), (
                    f"read-only append did not report EROFS: "
                    f"stdout={mutation.stdout!r}, stderr={mutation.stderr!r}"
                )
                assert _snapshot(Path(payload.source)) == before_source
            finally:
                if not owned_names:
                    current_names = _list_names(real_runtime)
                    owned_names = {
                        name
                        for name in current_names.difference(before_names)
                        if name.startswith(prefix)
                    }
                _remove_and_require_absent(real_runtime, owned_names)
                _require_empty_config_home()
    finally:
        print(_timing_summary(agent, timings, host_version))

    assert len(timings) == RUNS_PER_AGENT
    ordered = sorted(timings)
    median = ordered[len(ordered) // 2]
    summary = _timing_summary(agent, timings, host_version)
    assert timings[0] <= MAXIMUM_SECONDS, summary
    assert median <= MAXIMUM_SECONDS, summary
