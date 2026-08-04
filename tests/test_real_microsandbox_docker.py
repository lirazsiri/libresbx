"""Opt-in real-host proof for Microsandbox Docker primitives.

The real-host test deliberately uses only the public ``msb`` CLI. When opted
in, every missing runtime, image, firmware, KVM, or guest prerequisite is a
failure. A skip is allowed only when the opt-in sentinel is absent. The focused
cleanup unit proof uses fake inventories and does not require KVM.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import time
import uuid
from pathlib import Path
from typing import Collection, Mapping, NoReturn

import pytest


REAL_MODE = "LIBRESBX_RUN_REAL_MICROSANDBOX_DOCKER"
MSB_EXECUTABLE = "LIBRESBX_REAL_MSB"
MSB_HOME = "LIBRESBX_REAL_MSB_HOME"
EXPECTED_MSB_VERSION = "msb 0.6.8"
EXPECTED_MSB_SHA256 = (
    "5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5"
)
RESOURCE_PREFIX = "libresbx-test-"
DOCKER_LABEL = "com.docker.sandboxes.start-docker"
DISK_CAPACITY_BYTES = 50 * 1024**3
IMAGE_CONTRACT = (
    (
        "LIBRESBX_REAL_CODEX_DOCKER_IMAGE",
        "docker/sandbox-templates:codex-docker",
        True,
    ),
    (
        "LIBRESBX_REAL_CODEX_IMAGE",
        "docker/sandbox-templates:codex",
        False,
    ),
    (
        "LIBRESBX_REAL_CLAUDE_DOCKER_IMAGE",
        "docker/sandbox-templates:claude-code-docker",
        True,
    ),
    (
        "LIBRESBX_REAL_CLAUDE_IMAGE",
        "docker/sandbox-templates:claude-code",
        False,
    ),
)


def _fail(message: str) -> NoReturn:
    pytest.fail(message)


def _run(
    command: list[str],
    *,
    environment: Mapping[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            env=dict(environment),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        _fail(f"command could not run: {command!r}: {error}")


def _require_success(
    result: subprocess.CompletedProcess[str], operation: str
) -> subprocess.CompletedProcess[str]:
    if result.returncode != 0:
        _fail(
            f"{operation} failed: exit={result.returncode}, "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
    return result


def _msb(
    executable: Path,
    environment: Mapping[str, str],
    *arguments: str,
    timeout: float = 300,
) -> subprocess.CompletedProcess[str]:
    return _run(
        [str(executable), *arguments],
        environment=environment,
        timeout=timeout,
    )


def _msb_success(
    executable: Path,
    environment: Mapping[str, str],
    operation: str,
    *arguments: str,
    timeout: float = 300,
) -> subprocess.CompletedProcess[str]:
    return _require_success(
        _msb(executable, environment, *arguments, timeout=timeout), operation
    )


def _json_result(
    result: subprocess.CompletedProcess[str], operation: str
) -> object:
    _require_success(result, operation)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        _fail(
            f"{operation} returned invalid JSON: {error}; "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )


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


def _runtime_inputs() -> tuple[Path, Path, dict[str, str], dict[str, str]]:
    if os.environ.get(REAL_MODE) != "1":
        pytest.skip(f"set {REAL_MODE}=1 to run the real Docker proof")

    executable = _required_resolved_path(MSB_EXECUTABLE, directory=False)
    msb_home = _required_resolved_path(MSB_HOME, directory=True)
    images: dict[str, str] = {}
    for variable, expected, _docker_enabled in IMAGE_CONTRACT:
        observed = os.environ.get(variable)
        if observed is None:
            _fail(f"{variable} is required when {REAL_MODE}=1")
        if observed != expected:
            _fail(
                f"{variable} must match the approved image contract exactly: "
                f"expected {expected!r}, observed {observed!r}"
            )
        images[variable] = observed

    environment = dict(os.environ)
    environment["MSB_HOME"] = str(msb_home)
    observed_sha256 = hashlib.sha256(executable.read_bytes()).hexdigest()
    _record(
        "microsandbox-runtime",
        {"executable": str(executable), "sha256": observed_sha256},
    )
    if observed_sha256 != EXPECTED_MSB_SHA256:
        _fail(
            "Microsandbox runtime preflight requires exact SHA-256 "
            f"{EXPECTED_MSB_SHA256!r}; observed {observed_sha256!r}"
        )
    version = _run(
        [str(executable), "--version"], environment=environment, timeout=30
    )
    _require_success(version, "Microsandbox version preflight")
    if version.stdout.strip() != EXPECTED_MSB_VERSION or version.stderr:
        _fail(
            "Microsandbox version preflight requires exact output "
            f"{EXPECTED_MSB_VERSION!r}; stdout={version.stdout!r}, "
            f"stderr={version.stderr!r}"
        )
    _msb_success(
        executable,
        environment,
        "Microsandbox KVM preflight",
        "doctor",
        timeout=120,
    )
    return executable, msb_home, environment, images


def _inventory(
    executable: Path, environment: Mapping[str, str]
) -> dict[str, list[object]]:
    inventory: dict[str, list[object]] = {}
    for kind, arguments in (
        ("sandboxes", ("list", "--format", "json")),
        ("volumes", ("volume", "list", "--format", "json")),
    ):
        decoded = _json_result(
            _msb(executable, environment, *arguments, timeout=120),
            f"{kind} inventory",
        )
        if not isinstance(decoded, list):
            _fail(f"{kind} inventory must be a JSON list: {decoded!r}")
        inventory[kind] = decoded
    return inventory


def _record(kind: str, value: object) -> None:
    print(
        json.dumps(
            {"libresbx_real_docker_evidence": kind, "value": value},
            sort_keys=True,
        )
    )


def _resource_names(records: list[object]) -> set[str]:
    return {
        name
        for record in records
        if isinstance(record, dict)
        and isinstance((name := record.get("name")), str)
    }


def _cleanup(
    executable: Path,
    environment: Mapping[str, str],
    *,
    sandbox_names: Collection[str],
    volume_names: Collection[str],
) -> None:
    current = _inventory(executable, environment)
    cleanup_diagnostics: list[dict[str, object]] = []
    present_sandboxes = _resource_names(current["sandboxes"])
    for name in sorted(set(sandbox_names) & present_sandboxes):
        result = _msb(
            executable,
            environment,
            "rm",
            "--force",
            "--quiet",
            name,
            timeout=180,
        )
        cleanup_diagnostics.append(
            {
                "kind": "sandbox",
                "name": name,
                "exit": result.returncode,
                "stderr": result.stderr,
            }
        )
    current = _inventory(executable, environment)
    present_volumes = _resource_names(current["volumes"])
    for name in sorted(set(volume_names) & present_volumes):
        result = _msb(
            executable,
            environment,
            "volume",
            "rm",
            "--quiet",
            name,
            timeout=180,
        )
        cleanup_diagnostics.append(
            {
                "kind": "volume",
                "name": name,
                "exit": result.returncode,
                "stderr": result.stderr,
            }
        )
    after = _inventory(executable, environment)
    remaining_owned = {
        "sandboxes": sorted(
            set(sandbox_names) & _resource_names(after["sandboxes"])
        ),
        "volumes": sorted(set(volume_names) & _resource_names(after["volumes"])),
    }
    _record(
        "cleanup",
        {
            "operations": cleanup_diagnostics,
            "remaining_owned": remaining_owned,
            "after": after,
        },
    )
    assert not any(remaining_owned.values()), (
        f"real Docker proof left owned resources behind: {remaining_owned!r}"
    )


def test_cleanup_removes_only_exact_owned_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned_native = f"{RESOURCE_PREFIX}this-run-native"
    owned_explicit = f"{RESOURCE_PREFIX}this-run-explicit"
    owned_volume = f"{RESOURCE_PREFIX}this-run-docker"
    unrelated_sandbox = f"{RESOURCE_PREFIX}other-run-native"
    unrelated_volume = f"{RESOURCE_PREFIX}other-run-docker"
    concurrent_sandbox = "concurrent-sandbox"
    concurrent_volume = "concurrent-volume"
    departed_sandbox = "departed-sandbox"
    departed_volume = "departed-volume"
    after_inventory = {
        "sandboxes": [
            {"name": unrelated_sandbox},
            {"name": concurrent_sandbox},
        ],
        "volumes": [
            {"name": unrelated_volume},
            {"name": concurrent_volume},
        ],
    }
    inventories = iter(
        (
            {
                "sandboxes": [
                    {"name": owned_explicit},
                    {"name": unrelated_sandbox},
                    {"name": departed_sandbox},
                ],
                "volumes": [
                    {"name": owned_volume},
                    {"name": unrelated_volume},
                    {"name": departed_volume},
                ],
            },
            {
                "sandboxes": [
                    {"name": unrelated_sandbox},
                    {"name": concurrent_sandbox},
                ],
                "volumes": [
                    {"name": owned_volume},
                    {"name": unrelated_volume},
                ],
            },
            after_inventory,
        )
    )
    commands: list[tuple[str, ...]] = []
    records: list[tuple[str, object]] = []

    monkeypatch.setitem(
        globals(),
        "_inventory",
        lambda _executable, _environment: next(inventories),
    )

    def fake_msb(
        _executable: Path,
        _environment: Mapping[str, str],
        *arguments: str,
        timeout: float,
    ) -> subprocess.CompletedProcess[str]:
        del timeout
        commands.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.setitem(globals(), "_msb", fake_msb)
    monkeypatch.setitem(
        globals(), "_record", lambda kind, value: records.append((kind, value))
    )

    _cleanup(
        Path("/fake/msb"),
        {},
        sandbox_names=(owned_native, owned_explicit),
        volume_names=(owned_volume,),
    )

    assert commands == [
        ("rm", "--force", "--quiet", owned_explicit),
        ("volume", "rm", "--quiet", owned_volume),
    ]
    assert len(records) == 1
    kind, value = records[0]
    assert kind == "cleanup"
    assert isinstance(value, dict)
    assert value["remaining_owned"] == {"sandboxes": [], "volumes": []}
    assert value["after"] == after_inventory
    assert [operation["name"] for operation in value["operations"]] == [
        owned_explicit,
        owned_volume,
    ]


def _pull_and_inspect_images(
    executable: Path,
    environment: Mapping[str, str],
    images: Mapping[str, str],
) -> dict[str, dict[str, object]]:
    manifests: dict[str, dict[str, object]] = {}
    for variable, expected, _docker_enabled in IMAGE_CONTRACT:
        reference = images[variable]
        assert reference == expected
        _msb_success(
            executable,
            environment,
            f"pull {reference}",
            "image",
            "pull",
            reference,
            timeout=1800,
        )
        decoded = _json_result(
            _msb(
                executable,
                environment,
                "image",
                "inspect",
                reference,
                "--format",
                "json",
                timeout=300,
            ),
            f"inspect {reference}",
        )
        if not isinstance(decoded, dict):
            _fail(f"image inspect must return an object for {reference}: {decoded!r}")
        manifests[reference] = decoded

    _record("resolved-image-manifests", manifests)
    mismatches: list[str] = []
    for _variable, reference, docker_enabled in IMAGE_CONTRACT:
        manifest = manifests[reference]
        if manifest.get("reference") != reference:
            mismatches.append(
                f"{reference}: resolved reference is {manifest.get('reference')!r}"
            )
        digest = manifest.get("digest")
        if not isinstance(digest, str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", digest
        ):
            mismatches.append(f"{reference}: invalid resolved digest {digest!r}")
        config = manifest.get("config")
        labels = config.get("labels") if isinstance(config, dict) else None
        normalized_labels = labels if isinstance(labels, dict) else {}
        observed_label = normalized_labels.get(DOCKER_LABEL)
        if docker_enabled and observed_label != "true":
            mismatches.append(
                f"{reference}: {DOCKER_LABEL} must be 'true', "
                f"observed {observed_label!r}"
            )
        if not docker_enabled and DOCKER_LABEL in normalized_labels:
            mismatches.append(
                f"{reference}: non-Docker image unexpectedly declares "
                f"{DOCKER_LABEL}={observed_label!r}"
            )
    if mismatches:
        _fail(
            "official image contract mismatch after recording all manifests: "
            + "; ".join(mismatches)
        )
    return manifests


def _disk_path_from_inspect(output: str, *, msb_home: Path, name: str) -> Path:
    match = re.search(r"(?m)^Path:\s+(.+?)\s*$", output)
    if match is None:
        _fail(f"volume inspect did not report its host path: {output!r}")
    path = Path(match.group(1))
    try:
        resolved = path.resolve(strict=True)
    except OSError as error:
        _fail(f"reported named-disk path is unavailable: {path}: {error}")
    expected_parent = (msb_home / "volumes" / name).resolve()
    if resolved.parent != expected_parent:
        _fail(
            "named-disk path escaped the isolated Microsandbox home: "
            f"expected parent {expected_parent}, observed {resolved.parent}"
        )
    return resolved


def _allocation(path: Path) -> dict[str, int]:
    observed = path.stat()
    return {
        "apparent_bytes": observed.st_size,
        "allocated_bytes": observed.st_blocks * 512,
    }


def _guest(
    executable: Path,
    environment: Mapping[str, str],
    sandbox: str,
    *command: str,
    timeout: float = 300,
) -> subprocess.CompletedProcess[str]:
    return _msb(
        executable,
        environment,
        "exec",
        "--user",
        "root",
        "--timeout",
        f"{int(timeout)}s",
        sandbox,
        "--",
        *command,
        timeout=timeout + 30,
    )


def _guest_success(
    executable: Path,
    environment: Mapping[str, str],
    sandbox: str,
    operation: str,
    *command: str,
    timeout: float = 300,
) -> subprocess.CompletedProcess[str]:
    return _require_success(
        _guest(
            executable,
            environment,
            sandbox,
            *command,
            timeout=timeout,
        ),
        operation,
    )


def _wait_for_docker(
    executable: Path,
    environment: Mapping[str, str],
    sandbox: str,
    *,
    timeout: float = 180,
) -> str:
    deadline = time.monotonic() + timeout
    last: subprocess.CompletedProcess[str] | None = None
    while time.monotonic() < deadline:
        last = _guest(
            executable,
            environment,
            sandbox,
            "docker",
            "info",
            "--format",
            "{{.Driver}}",
            timeout=20,
        )
        storage_driver = last.stdout.strip()
        if last.returncode == 0 and storage_driver in {"overlayfs", "overlay2"}:
            return storage_driver
        time.sleep(2)
    _fail(
        f"Docker did not become ready with overlayfs or overlay2 in {sandbox}: "
        f"last_stdout={None if last is None else last.stdout!r}, "
        f"last_stderr={None if last is None else last.stderr!r}"
    )


def _runtime_state_evidence(
    executable: Path,
    environment: Mapping[str, str],
    sandbox: str,
    phase: str,
) -> dict[str, str]:
    var_run_resolution = _guest_success(
        executable,
        environment,
        sandbox,
        f"{phase} /var/run resolution",
        "readlink",
        "-f",
        "/var/run",
    ).stdout.strip()
    assert var_run_resolution == "/run", (
        f"{phase}: /var/run must resolve to /run, observed {var_run_resolution!r}"
    )
    filesystem = _guest_success(
        executable,
        environment,
        sandbox,
        f"{phase} runtime-state filesystem type",
        "findmnt",
        "-n",
        "-o",
        "FSTYPE",
        "--target",
        var_run_resolution,
    ).stdout.strip()
    assert filesystem == "tmpfs", (
        f"{phase}: Docker runtime state must be ephemeral, observed {filesystem!r}"
    )
    return {
        "var_run_resolution": var_run_resolution,
        "filesystem": filesystem,
    }


def _pid_one_evidence(
    executable: Path,
    environment: Mapping[str, str],
    sandbox: str,
    phase: str,
    *,
    expected_executable: str,
) -> dict[str, object]:
    observed_executable = _guest_success(
        executable,
        environment,
        sandbox,
        f"{phase} PID 1 executable",
        "readlink",
        "-f",
        "/proc/1/exe",
    ).stdout.strip()
    assert observed_executable == expected_executable, (
        f"{phase}: expected PID 1 executable {expected_executable!r}, "
        f"observed {observed_executable!r}"
    )
    command_line = _guest_success(
        executable,
        environment,
        sandbox,
        f"{phase} PID 1 command line",
        "/bin/sh",
        "-c",
        "tr '\\0' ' ' </proc/1/cmdline",
    ).stdout.strip()
    return {
        "pid": 1,
        "executable": observed_executable,
        "command_line": command_line,
    }


def _create_sandbox(
    executable: Path,
    environment: Mapping[str, str],
    *,
    image: str,
    sandbox: str,
    disk: str,
    init: str,
    init_arguments: tuple[str, ...],
) -> None:
    arguments = [
        "create",
        image,
        "--name",
        sandbox,
        "--cpus",
        "2",
        "--memory",
        "4G",
        "--root-disk",
        "10G",
        "--mount-named",
        f"{disk}:/var/lib/docker:kind=disk,size=50G",
        "--tmpfs",
        "/run",
        "--init",
        init,
        "--pull",
        "never",
        "--quiet",
    ]
    for argument in init_arguments:
        arguments.extend(("--init-arg", argument))
    _msb_success(
        executable,
        environment,
        f"create {sandbox} with init {init}",
        *arguments,
        timeout=900,
    )


def _remove_sandbox(
    executable: Path, environment: Mapping[str, str], sandbox: str
) -> None:
    _msb_success(
        executable,
        environment,
        f"remove {sandbox}",
        "rm",
        "--force",
        "--quiet",
        sandbox,
        timeout=180,
    )


def test_real_microsandbox_docker_contract_storage_and_lifecycle() -> None:
    executable, msb_home, environment, images = _runtime_inputs()
    unique = uuid.uuid4().hex[:16]
    disk = f"{RESOURCE_PREFIX}{unique}-docker"
    native_sandbox = f"{RESOURCE_PREFIX}{unique}-native"
    explicit_sandbox = f"{RESOURCE_PREFIX}{unique}-explicit"
    proof_image = f"{RESOURCE_PREFIX}{unique}:proof"
    proof_container = f"{RESOURCE_PREFIX}{unique}-container"
    proof_volume = f"{RESOURCE_PREFIX}{unique}-data"
    marker = f"{RESOURCE_PREFIX}{unique}-persistent"
    owned_names = {
        "sandboxes": {native_sandbox, explicit_sandbox},
        "volumes": {disk},
    }
    before = _inventory(executable, environment)
    preexisting_owned = {
        kind: sorted(names & _resource_names(before[kind]))
        for kind, names in owned_names.items()
    }
    assert not any(preexisting_owned.values()), (
        "isolated Microsandbox home already contains resources owned by this "
        f"invocation: {preexisting_owned!r}"
    )

    try:
        _pull_and_inspect_images(executable, environment, images)

        _msb_success(
            executable,
            environment,
            "create sparse 50 GiB Docker disk",
            "volume",
            "create",
            "--kind",
            "disk",
            "--size",
            "50G",
            disk,
            timeout=300,
        )
        volume_inspect = _msb_success(
            executable,
            environment,
            "inspect Docker disk",
            "volume",
            "inspect",
            disk,
            timeout=120,
        )
        assert "Kind:           disk" in volume_inspect.stdout
        assert "Filesystem:     ext4" in volume_inspect.stdout
        assert "Capacity:       50 GiB" in volume_inspect.stdout
        disk_path = _disk_path_from_inspect(
            volume_inspect.stdout, msb_home=msb_home, name=disk
        )
        allocation_at_create = _allocation(disk_path)
        _record("disk-allocation-at-create", allocation_at_create)
        assert allocation_at_create["apparent_bytes"] == DISK_CAPACITY_BYTES
        assert (
            allocation_at_create["allocated_bytes"]
            < allocation_at_create["apparent_bytes"]
        ), f"new 50 GiB named disk is not sparse: {allocation_at_create!r}"

        _create_sandbox(
            executable,
            environment,
            image=images["LIBRESBX_REAL_CODEX_DOCKER_IMAGE"],
            sandbox=native_sandbox,
            disk=disk,
            init="/usr/bin/dockerd",
            init_arguments=("--host=unix:///var/run/docker.sock",),
        )
        _guest_success(
            executable,
            environment,
            native_sandbox,
            "Docker executable preflight in Codex Docker image",
            "test",
            "-x",
            "/usr/bin/dockerd",
        )
        storage_driver = _wait_for_docker(
            executable, environment, native_sandbox
        )
        native_runtime_state = _runtime_state_evidence(
            executable,
            environment,
            native_sandbox,
            "before stop",
        )
        native_pid_one = _pid_one_evidence(
            executable,
            environment,
            native_sandbox,
            "before stop",
            expected_executable="/usr/bin/dockerd",
        )
        fstype = _guest_success(
            executable,
            environment,
            native_sandbox,
            "Docker filesystem type",
            "findmnt",
            "-n",
            "-o",
            "FSTYPE",
            "--target",
            "/var/lib/docker",
        ).stdout.strip()
        assert fstype == "ext4", f"Docker disk must be ext4, observed {fstype!r}"
        capacity_output = _guest_success(
            executable,
            environment,
            native_sandbox,
            "Docker disk guest capacity",
            "/bin/sh",
            "-c",
            "df --block-size=1 --output=size /var/lib/docker | tail -n 1",
        ).stdout.strip()
        try:
            guest_capacity = int(capacity_output)
        except ValueError:
            _fail(f"guest Docker capacity was not numeric: {capacity_output!r}")
        assert guest_capacity >= 49 * 1024**3, guest_capacity

        dockerfile = (
            "FROM busybox:1.36\n"
            f"RUN echo {marker} > /proof-marker\n"
            'CMD ["cat", "/proof-marker"]\n'
        )
        build_script = (
            "set -eu\n"
            "rm -rf /tmp/libresbx-docker-proof\n"
            "mkdir -p /tmp/libresbx-docker-proof\n"
            f"printf %b {json.dumps(dockerfile)} > "
            "/tmp/libresbx-docker-proof/Dockerfile\n"
            f"docker build --pull -t {proof_image} /tmp/libresbx-docker-proof\n"
            f"docker run --name {proof_container} {proof_image}\n"
            f"docker volume create {proof_volume}\n"
            f"docker run --rm -v {proof_volume}:/data busybox:1.36 "
            f"sh -c 'echo {marker} > /data/value'\n"
        )
        build = _guest_success(
            executable,
            environment,
            native_sandbox,
            "representative Docker build and run",
            "/bin/sh",
            "-c",
            build_script,
            timeout=900,
        )
        assert marker in build.stdout
        allocation_after_writes = _allocation(disk_path)
        _record(
            "native-init",
            {
                "storage_driver": storage_driver,
                "runtime_state": native_runtime_state,
                "runtime_state_filesystem": native_runtime_state["filesystem"],
                "pid_one": native_pid_one,
                "filesystem": fstype,
                "guest_capacity_bytes": guest_capacity,
                "allocation_after_writes": allocation_after_writes,
            },
        )
        assert (
            allocation_after_writes["allocated_bytes"]
            > allocation_at_create["allocated_bytes"]
        ), (
            "Docker writes did not increase named-disk allocation: "
            f"before={allocation_at_create!r}, after={allocation_after_writes!r}"
        )

        _msb_success(
            executable,
            environment,
            f"stop {native_sandbox}",
            "stop",
            "--timeout",
            "60",
            "--quiet",
            native_sandbox,
            timeout=120,
        )
        _msb_success(
            executable,
            environment,
            f"restart {native_sandbox}",
            "start",
            "--quiet",
            native_sandbox,
            timeout=300,
        )
        restart_storage_driver = _wait_for_docker(
            executable, environment, native_sandbox
        )
        restart_runtime_state = _runtime_state_evidence(
            executable,
            environment,
            native_sandbox,
            "after restart",
        )
        restart_pid_one = _pid_one_evidence(
            executable,
            environment,
            native_sandbox,
            "after restart",
            expected_executable="/usr/bin/dockerd",
        )
        persisted = _guest_success(
            executable,
            environment,
            native_sandbox,
            "Docker data after sandbox restart",
            "/bin/sh",
            "-c",
            (
                f"docker image inspect {proof_image} >/dev/null && "
                f"docker container inspect {proof_container} >/dev/null && "
                f"test \"$(docker start -a {proof_container})\" = {marker} && "
                f"test \"$(docker run --rm -v {proof_volume}:/data "
                f"busybox:1.36 cat /data/value)\" = {marker}"
            ),
        )
        _record(
            "restart-persistence",
            {
                "exit": persisted.returncode,
                "storage_driver": restart_storage_driver,
                "runtime_state": restart_runtime_state,
                "pid_one": restart_pid_one,
            },
        )

        _remove_sandbox(executable, environment, native_sandbox)
        _create_sandbox(
            executable,
            environment,
            image=images["LIBRESBX_REAL_CLAUDE_DOCKER_IMAGE"],
            sandbox=explicit_sandbox,
            disk=disk,
            init="/usr/bin/tini",
            init_arguments=("--", "/bin/sleep", "infinity"),
        )
        _guest_success(
            executable,
            environment,
            explicit_sandbox,
            "Docker executable preflight in Claude Docker image",
            "test",
            "-x",
            "/usr/bin/dockerd",
        )
        initially_stopped = _guest(
            executable,
            environment,
            explicit_sandbox,
            "docker",
            "info",
            timeout=30,
        )
        assert initially_stopped.returncode != 0, (
            "explicit non-Docker init unexpectedly started Docker; explicit init "
            "must retain precedence"
        )
        explicit_pid_one_before_docker = _pid_one_evidence(
            executable,
            environment,
            explicit_sandbox,
            "explicit init before guest-started Docker",
            expected_executable="/usr/bin/tini",
        )
        _guest_success(
            executable,
            environment,
            explicit_sandbox,
            "start Docker later through the guest agent channel",
            "/bin/sh",
            "-c",
            (
                "nohup /usr/bin/dockerd "
                "--host=unix:///var/run/docker.sock "
                ">/tmp/libresbx-dockerd.log 2>&1 </dev/null &"
            ),
        )
        explicit_storage_driver = _wait_for_docker(
            executable, environment, explicit_sandbox
        )
        explicit_runtime_state = _runtime_state_evidence(
            executable,
            environment,
            explicit_sandbox,
            "explicit init after guest-started Docker",
        )
        explicit_pid_one_after_docker = _pid_one_evidence(
            executable,
            environment,
            explicit_sandbox,
            "explicit init after guest-started Docker",
            expected_executable="/usr/bin/tini",
        )
        explicit_persistence = _guest_success(
            executable,
            environment,
            explicit_sandbox,
            "Docker persistence after explicit-init guest startup",
            "/bin/sh",
            "-c",
            (
                f"docker image inspect {proof_image} >/dev/null && "
                f"test \"$(docker run --rm -v {proof_volume}:/data "
                f"busybox:1.36 cat /data/value)\" = {marker}"
            ),
        )
        trim = _guest(
            executable,
            environment,
            explicit_sandbox,
            "fstrim",
            "-v",
            "/var/lib/docker",
            timeout=120,
        )
        allocation_after_trim = _allocation(disk_path)
        _record(
            "explicit-init-and-trim",
            {
                "docker_initially_stopped_exit": initially_stopped.returncode,
                "guest_started_docker_exit": explicit_persistence.returncode,
                "storage_driver": explicit_storage_driver,
                "runtime_state": explicit_runtime_state,
                "pid_one_before_guest_started_docker": (
                    explicit_pid_one_before_docker
                ),
                "pid_one_after_guest_started_docker": (
                    explicit_pid_one_after_docker
                ),
                "trim_exit": trim.returncode,
                "trim_stdout": trim.stdout,
                "trim_stderr": trim.stderr,
                "allocation_before_trim": allocation_after_writes,
                "allocation_after_trim": allocation_after_trim,
            },
        )
    finally:
        _cleanup(
            executable,
            environment,
            sandbox_names=owned_names["sandboxes"],
            volume_names=owned_names["volumes"],
        )
