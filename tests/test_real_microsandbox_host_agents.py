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
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from libresbx.host_agents import HostAgentPayload, resolve_host_agent


IMAGES = {
    "codex": "docker/sandbox-templates:codex",
    "claude": "docker/sandbox-templates:claude-code",
}
BASELINES = {"codex": 9.98, "claude": 10.85}
RUNS_PER_AGENT = 5
MAXIMUM_SECONDS = 3.0
SOURCE_ROOT = Path(__file__).parents[1]


@dataclass(frozen=True)
class RealRuntime:
    msb: Path
    home: Path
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
    with tempfile.TemporaryDirectory(
        prefix="libresbx-perf-empty-config-",
        dir="/tmp",
    ) as config:
        environment = dict(os.environ)
        environment.update(
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": config,
                "PATH": f"{msb.parent}{os.pathsep}{environment.get('PATH', '')}",
                "PYTHONPATH": (
                    f"{SOURCE_ROOT / 'src'}{os.pathsep}"
                    f"{environment.get('PYTHONPATH', '')}"
                ).rstrip(os.pathsep),
            }
        )
        discovered_msb = shutil.which("msb", path=environment["PATH"])
        assert discovered_msb is not None
        assert Path(discovered_msb).resolve(strict=True) == msb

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

        yield RealRuntime(msb, home, environment, payloads, versions)


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_real_host_agent_projection_is_read_only_fast_and_exact(
    real_runtime: RealRuntime,
    agent: str,
):
    payload = real_runtime.payloads[agent]
    host_version = real_runtime.versions[agent]
    timings: list[float] = []
    with tempfile.TemporaryDirectory(
        prefix=f"lbxha-{agent[0]}-",
        dir=real_runtime.home,
    ) as workspace_raw:
        workspace = Path(workspace_raw)
        prefix = _project_prefix(workspace)
        command = [
            sys.executable,
            "-m",
            "libresbx.cli",
            "--new",
            agent,
            "--version",
        ]
        expected_warning = (
            b"# Warning: not a Git worktree; the sandbox can modify this directory.\n"
        )

        for run_number in range(1, RUNS_PER_AGENT + 1):
            before_names = _list_names(real_runtime)
            before_source = _snapshot(Path(payload.source))
            owned_names: set[str] = set()
            try:
                started = time.perf_counter()
                result = _run(
                    command,
                    cwd=workspace,
                    environment=real_runtime.environment,
                    timeout=30,
                )
                elapsed = time.perf_counter() - started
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
                assert result.stdout == host_version.stdout
                assert result.stderr == expected_warning + host_version.stderr
                assert len(owned_names) == 1, (
                    f"{agent} run {run_number} created {sorted(owned_names)!r}"
                )
                name = next(iter(owned_names))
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

    ordered = sorted(timings)
    median = ordered[len(ordered) // 2]
    summary = (
        f"{agent}: baseline(single)={BASELINES[agent]:.2f}s, "
        f"runs={[round(value, 3) for value in timings]!r}, "
        f"first={timings[0]:.3f}s, median={median:.3f}s, "
        f"min={min(timings):.3f}s, max={max(timings):.3f}s, "
        f"spread={max(timings) - min(timings):.3f}s"
    )
    print(summary)
    assert timings[0] <= MAXIMUM_SECONDS, summary
    assert median <= MAXIMUM_SECONDS, summary
