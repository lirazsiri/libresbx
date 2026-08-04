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
import sys
import time
import uuid
from pathlib import Path
from typing import Collection, Mapping, NoReturn

import pytest


REAL_MODE = "LIBRESBX_RUN_REAL_MICROSANDBOX_DOCKER"
MSB_EXECUTABLE = "LIBRESBX_REAL_MSB"
MSB_HOME = "LIBRESBX_REAL_MSB_HOME"
MSB_FIRMWARE = "MSB_LIBKRUNFW_PATH"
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
SOURCE_ROOT = str((Path(__file__).resolve().parents[1] / "src").resolve())
HOST_PATH = os.environ.get("PATH", "")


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


def _sbx(
    environment: Mapping[str, str],
    cwd: Path,
    *arguments: str,
    timeout: float = 900,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "libresbx.cli", *arguments],
        cwd=cwd,
        env=dict(environment),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _sbx_success(
    environment: Mapping[str, str],
    cwd: Path,
    operation: str,
    *arguments: str,
    timeout: float = 900,
) -> subprocess.CompletedProcess[str]:
    return _require_success(
        _sbx(environment, cwd, *arguments, timeout=timeout), operation
    )


def _libresbx_record(
    environment: Mapping[str, str], project: Path
) -> dict[str, object]:
    result = _sbx_success(
        environment,
        project,
        f"list sandbox for {project.name}",
        "ls",
        "--json",
        str(project),
        timeout=180,
    )
    decoded = json.loads(result.stdout)
    if not isinstance(decoded, list) or len(decoded) != 1:
        _fail(f"expected one LibreSBX record for {project}: {decoded!r}")
    record = decoded[0]
    if not isinstance(record, dict):
        _fail(f"LibreSBX record must be an object: {record!r}")
    return record


def _sandbox_inspection(
    executable: Path,
    environment: Mapping[str, str],
    name: str,
) -> dict[str, object]:
    decoded = _json_result(
        _msb(
            executable,
            environment,
            "inspect",
            "--format",
            "json",
            name,
            timeout=120,
        ),
        f"inspect {name}",
    )
    if not isinstance(decoded, dict):
        _fail(f"sandbox inspection must be an object: {decoded!r}")
    return decoded


def _active_config(inspection: Mapping[str, object]) -> dict[str, object]:
    active = inspection.get("active_config")
    if not isinstance(active, dict):
        _fail(f"running sandbox has no active config: {inspection!r}")
    return active


def _active_labels(inspection: Mapping[str, object]) -> dict[str, object]:
    labels = _active_config(inspection).get("labels")
    if not isinstance(labels, dict):
        _fail(f"running sandbox has no label object: {inspection!r}")
    return labels


def _active_mounts(inspection: Mapping[str, object]) -> list[dict[str, object]]:
    mounts = _active_config(inspection).get("mounts")
    if not isinstance(mounts, list) or not all(
        isinstance(item, dict) for item in mounts
    ):
        _fail(f"running sandbox has no mount list: {inspection!r}")
    return mounts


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
    firmware_raw = os.environ.get(MSB_FIRMWARE)
    if not firmware_raw:
        _fail(f"{MSB_FIRMWARE} is required when {REAL_MODE}=1")
    firmware = Path(firmware_raw)
    try:
        firmware_resolved = firmware.resolve(strict=True)
        firmware_stat = firmware.stat()
    except OSError as error:
        _fail(f"{MSB_FIRMWARE} is unavailable: {firmware}: {error}")
    if (
        not firmware.is_absolute()
        or firmware != firmware_resolved
        or not stat.S_ISREG(firmware_stat.st_mode)
        or firmware.name != "libkrunfw.so.5.6.1"
    ):
        _fail(
            f"{MSB_FIRMWARE} must be the resolved 5.6.1 firmware library: "
            f"{firmware}"
        )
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
        for attempt in range(6):
            result = _msb(
                executable,
                environment,
                "volume",
                "rm",
                "--quiet",
                name,
                timeout=180,
            )
            if result.returncode == 0 or attempt == 5:
                break
            time.sleep(1)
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
                ">/tmp/libresbx-dockerd.log 2>&1 </dev/null & "
                "i=0; until docker info >/dev/null 2>&1; do "
                "i=$((i+1)); test $i -lt 90 || "
                "{ cat /tmp/libresbx-dockerd.log >&2; exit 1; }; "
                "sleep 2; done"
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


def test_real_libresbx_default_explicit_and_no_docker_paths(
    tmp_path: Path,
) -> None:
    executable, _msb_home, runtime_environment, images = _runtime_inputs()
    unique = uuid.uuid4().hex[:12]
    default_project = tmp_path / f"{RESOURCE_PREFIX}{unique}-default"
    explicit_project = tmp_path / f"{RESOURCE_PREFIX}{unique}-explicit"
    disabled_project = tmp_path / f"{RESOURCE_PREFIX}{unique}-disabled"
    for project in (default_project, explicit_project, disabled_project):
        project.mkdir()

    host_home = tmp_path / "host-home"
    config_home = tmp_path / "config"
    state_home = tmp_path / "state"
    msb_link = host_home / ".local" / "bin" / "msb"
    msb_link.parent.mkdir(parents=True)
    msb_link.symlink_to(executable)
    explicit_init = tmp_path / "explicit-init"
    explicit_init.write_text(
        "#!/bin/sh\n"
        "exec /usr/bin/tini -- /bin/sleep infinity\n"
    )
    explicit_init.chmod(0o700)
    template = config_home / "libresbx" / "templates" / "explicit-docker"
    template.parent.mkdir(parents=True)
    template.write_text(
        "FROM docker/sandbox-templates:claude-code-docker\n"
        f'COPY "{explicit_init}" /usr/local/bin/libresbx-test-init\n'
        "INIT /usr/local/bin/libresbx-test-init\n"
    )
    environment = dict(runtime_environment)
    environment.update(
        {
            "HOME": str(host_home),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_STATE_HOME": str(state_home),
            "PATH": HOST_PATH,
            "PYTHONPATH": os.pathsep.join(
                value
                for value in (SOURCE_ROOT, environment.get("PYTHONPATH"))
                if value
            ),
            "OPENAI_API_KEY": "libresbx-real-docker-placeholder",
        }
    )

    default_tag = f"{RESOURCE_PREFIX}{unique}:default"
    explicit_tag = f"{RESOURCE_PREFIX}{unique}:explicit"
    default_volume = f"{RESOURCE_PREFIX}{unique}-default-data"
    explicit_volume = f"{RESOURCE_PREFIX}{unique}-explicit-data"
    default_marker = f"{RESOURCE_PREFIX}{unique}-default-marker"
    explicit_marker = f"{RESOURCE_PREFIX}{unique}-explicit-marker"
    owned_sandboxes: set[str] = set()
    owned_provider_volumes: set[str] = set()

    def remember(project: Path) -> tuple[dict[str, object], str]:
        record = _libresbx_record(environment, project)
        name = record.get("name")
        if not isinstance(name, str):
            _fail(f"LibreSBX list record has no name: {record!r}")
        owned_sandboxes.add(name)
        details = record.get("libresbx")
        if isinstance(details, dict):
            docker = details.get("docker")
            if isinstance(docker, dict) and isinstance(
                docker.get("volume"), str
            ):
                owned_provider_volumes.add(docker["volume"])
        return record, name

    def image_script(tag: str, volume: str, marker: str) -> str:
        return (
            "set -eu\n"
            "rm -rf /tmp/libresbx-real-docker-build\n"
            "mkdir -p /tmp/libresbx-real-docker-build\n"
            "printf '%s\\n' 'FROM busybox:1.36' "
            f"'CMD [\"echo\", \"{marker}\"]' "
            ">/tmp/libresbx-real-docker-build/Dockerfile\n"
            f"docker build --pull -t {tag} /tmp/libresbx-real-docker-build\n"
            f"test \"$(docker run --rm {tag})\" = {marker}\n"
            f"docker volume create {volume} >/dev/null\n"
        )

    try:
        _sbx_success(
            environment,
            default_project,
            "default built-in Docker build and run",
            "--new",
            "--template",
            "codex",
            "/bin/sh",
            "-c",
            image_script(default_tag, default_volume, default_marker),
            timeout=1800,
        )
        listed = _json_result(
            _msb(
                executable,
                environment,
                "list",
                "--format",
                "json",
                timeout=120,
            ),
            "locate default built-in sandbox",
        )
        default_candidates = [
            item.get("name")
            for item in listed
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and unique in item["name"]
        ]
        assert len(default_candidates) == 1, default_candidates
        _wait_for_docker(
            executable, environment, default_candidates[0], timeout=60
        )
        default_record, default_name = remember(default_project)
        default_details = default_record.get("libresbx")
        assert isinstance(default_details, dict)
        assert default_details["root"]["logical_capacity"] == "20G"
        assert default_details["docker"]["state"] == "running"
        assert default_details["docker"]["logical_capacity"] == "50G"
        assert default_details["docker"]["physical_allocation"] == (
            "not-observable"
        )
        assert default_details["docker"]["mount"] == "/var/lib/docker"
        assert default_details["docker"]["init_source"] == "inferred"
        assert default_details["docker"]["storage_driver"] in {
            "overlayfs",
            "overlay2",
        }
        assert re.fullmatch(
            r"sha256:[0-9a-f]{64}", default_details["image_digest"]
        )
        default_inspection = _sandbox_inspection(
            executable, environment, default_name
        )
        default_labels = _active_labels(default_inspection)
        assert default_labels["sbx.root-size"] == "20G"
        assert default_labels["sbx.docker-size"] == "50G"
        assert default_labels["sbx.docker-init-source"] == "inferred"
        default_mounts = _active_mounts(default_inspection)
        assert any(
            mount.get("type") == "Named"
            and mount.get("guest") == "/var/lib/docker"
            for mount in default_mounts
        )
        assert any(
            mount.get("type") == "Tmpfs" and mount.get("guest") == "/run"
            for mount in default_mounts
        )
        default_pid_one = _pid_one_evidence(
            executable,
            environment,
            default_name,
            "default built-in",
            expected_executable="/usr/bin/dockerd",
        )

        _sbx_success(
            environment,
            explicit_project,
            "create explicit-init Docker-capable sandbox",
            "--new",
            "--template",
            "explicit-docker",
            "true",
            timeout=1800,
        )
        explicit_available_record, explicit_name = remember(explicit_project)
        explicit_available = explicit_available_record["libresbx"]["docker"]
        assert explicit_available["state"] == "available"
        assert explicit_available["init_source"] == "explicit"
        assert explicit_available["mount"] == "/var/lib/docker"
        assert explicit_available["volume"] in owned_provider_volumes
        assert explicit_available["storage_driver"] is None
        explicit_pid_before = _pid_one_evidence(
            executable,
            environment,
            explicit_name,
            "explicit init before guest-started Docker",
            expected_executable="/usr/bin/tini",
        )

        _sbx_success(
            environment,
            explicit_project,
            "verify passwordless guest sudo for Docker startup",
            "exec",
            explicit_name,
            "--",
            "sudo",
            "-n",
            "true",
            timeout=120,
        )

        _sbx_success(
            environment,
            explicit_project,
            "start Docker from the explicit-init guest",
            "exec",
            explicit_name,
            "--",
            "/bin/sh",
            "-c",
            (
                "sudo -n nohup /usr/bin/dockerd "
                "--host=unix:///var/run/docker.sock "
                ">/tmp/libresbx-dockerd.log 2>&1 </dev/null & "
                "i=0; until docker info >/dev/null 2>&1; do "
                "i=$((i+1)); test $i -lt 90 || "
                "{ cat /tmp/libresbx-dockerd.log >&2; exit 1; }; "
                "sleep 2; done"
            ),
            timeout=240,
        )
        explicit_record = _libresbx_record(environment, explicit_project)
        explicit_running = explicit_record["libresbx"]["docker"]
        assert explicit_running["state"] == "running"
        assert explicit_running["volume"] == explicit_available["volume"]
        assert explicit_running["mount"] == "/var/lib/docker"
        assert explicit_record["libresbx"]["docker"]["storage_driver"] in {
            "overlayfs",
            "overlay2",
        }
        _sbx_success(
            environment,
            explicit_project,
            "explicit-init Docker build and run",
            "exec",
            explicit_name,
            "--",
            "/bin/sh",
            "-c",
            image_script(explicit_tag, explicit_volume, explicit_marker),
            timeout=1800,
        )
        explicit_pid_after = _pid_one_evidence(
            executable,
            environment,
            explicit_name,
            "explicit init after guest-started Docker",
            expected_executable="/usr/bin/tini",
        )
        assert explicit_pid_after == explicit_pid_before

        for sandbox, absent_tag, absent_volume in (
            (default_name, explicit_tag, explicit_volume),
            (explicit_name, default_tag, default_volume),
        ):
            isolation = _guest(
                executable,
                environment,
                sandbox,
                "/bin/sh",
                "-c",
                f"! docker image inspect {absent_tag} >/dev/null 2>&1 && "
                f"! docker volume inspect {absent_volume} >/dev/null 2>&1",
            )
            _require_success(isolation, f"Docker store isolation in {sandbox}")
        assert default_record["libresbx"]["docker"]["volume"] != (
            explicit_record["libresbx"]["docker"]["volume"]
        )
        for inspection in (default_inspection, _sandbox_inspection(
            executable, environment, explicit_name
        )):
            assert all(
                mount.get("guest") not in {
                    "/var/run/docker.sock",
                    "/run/docker.sock",
                }
                for mount in _active_mounts(inspection)
            )

        _sbx_success(
            environment,
            default_project,
            "stop default Docker sandbox",
            "stop",
            default_name,
            timeout=300,
        )
        _sbx_success(
            environment,
            default_project,
            "restart default Docker sandbox",
            "exec",
            default_name,
            "--",
            "true",
            timeout=300,
        )
        _wait_for_docker(executable, environment, default_name, timeout=60)
        _sbx_success(
            environment,
            default_project,
            "restart verifies Docker persistence",
            "exec",
            default_name,
            "--",
            "/bin/sh",
            "-c",
            f"docker image inspect {default_tag} >/dev/null && "
            f"docker volume inspect {default_volume} >/dev/null && "
            f"test \"$(docker run --rm {default_tag})\" = {default_marker}",
            timeout=600,
        )

        _sbx_success(
            environment,
            disabled_project,
            "built-in no-Docker path",
            "--no-docker",
            "--new",
            "--template",
            "codex",
            "true",
            timeout=900,
        )
        disabled_record, disabled_name = remember(disabled_project)
        disabled_inspection = _sandbox_inspection(
            executable, environment, disabled_name
        )
        disabled_labels = _active_labels(disabled_inspection)
        assert disabled_record["image"] == images["LIBRESBX_REAL_CODEX_IMAGE"]
        assert disabled_record["libresbx"]["docker"]["state"] == (
            "unavailable"
        )
        assert disabled_labels["sbx.docker-effective"] == "off"
        assert "sbx.docker-volume" not in disabled_labels
        assert all(
            not (
                mount.get("guest") == "/var/lib/docker"
                or mount.get("type") == "Tmpfs"
                and mount.get("guest") == "/run"
            )
            for mount in _active_mounts(disabled_inspection)
        )
        disabled_pid = _guest_success(
            executable,
            environment,
            disabled_name,
            "no-Docker PID 1",
            "readlink",
            "-f",
            "/proc/1/exe",
        ).stdout.strip()
        assert disabled_pid != "/usr/bin/dockerd"

        _record(
            "libresbx-public-paths",
            {
                "default": default_record,
                "default_pid_one": default_pid_one,
                "explicit_available": explicit_available_record,
                "explicit": explicit_record,
                "explicit_pid_one": explicit_pid_after,
                "disabled": disabled_record,
                "distinct_daemons": default_name != explicit_name,
                "host_docker_mounts": [],
            },
        )

        for project, name in (
            (default_project, default_name),
            (explicit_project, explicit_name),
            (disabled_project, disabled_name),
        ):
            _sbx_success(
                environment,
                project,
                f"remove exact owned sandbox {name}",
                "rm",
                "--force",
                name,
                timeout=600,
            )
        after = _inventory(executable, environment)
        assert not owned_sandboxes & _resource_names(after["sandboxes"])
        assert not owned_provider_volumes & _resource_names(after["volumes"])
    finally:
        current = _inventory(executable, environment)
        for candidate in current["sandboxes"]:
            if not isinstance(candidate, dict):
                continue
            name = candidate.get("name")
            if isinstance(name, str) and unique in name:
                owned_sandboxes.add(name)
                try:
                    labels = _active_labels(
                        _sandbox_inspection(executable, environment, name)
                    )
                except BaseException:
                    labels = {}
                volume = labels.get("sbx.docker-volume")
                if isinstance(volume, str):
                    owned_provider_volumes.add(volume)
        _cleanup(
            executable,
            environment,
            sandbox_names=owned_sandboxes,
            volume_names=owned_provider_volumes,
        )
