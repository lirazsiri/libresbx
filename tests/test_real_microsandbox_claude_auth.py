"""Opt-in real proof for first-use Claude subscription authentication."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from libresbx.git_return import StateLayout, initialize_state_layout


SOURCE_ROOT = Path(__file__).parents[1]
CLAUDE_IMAGE = "docker/sandbox-templates:claude-code"
JSON_STATUS_FIELDS = (
    "loggedIn",
    "authMethod",
    "subscriptionType",
    "email",
    "orgId",
    "orgName",
)
TEXT_STATUS_FIELDS = ("Login method", "Organization", "Email")


@dataclass(frozen=True)
class RealClaudeRuntime:
    msb: Path
    claude: Path
    workspace: Path
    state_layout: StateLayout
    environment: dict[str, str] = field(repr=False)
    sbx_command: tuple[str, ...]


def _exit_category(returncode: int) -> str:
    if returncode == 0:
        return "success"
    if returncode < 0:
        return "signal"
    return "nonzero"


def _run(
    command: list[str],
    *,
    operation: str,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = 120,
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{operation} failed: exit_category=timeout")
    except OSError as error:
        pytest.fail(
            f"{operation} failed: exit_category=unavailable, "
            f"error_type={type(error).__name__}"
        )


def _require_success(
    result: subprocess.CompletedProcess[bytes], operation: str
) -> None:
    if result.returncode != 0:
        pytest.fail(
            f"{operation} failed: exit_category="
            f"{_exit_category(result.returncode)}"
        )


def _json_document(
    result: subprocess.CompletedProcess[bytes], operation: str
) -> object:
    _require_success(result, operation)
    try:
        return json.loads(result.stdout)
    except UnicodeDecodeError:
        pytest.fail(f"{operation} failed: output_category=invalid-encoding")
    except json.JSONDecodeError:
        pytest.fail(f"{operation} failed: output_category=invalid-json")


def _required_status(
    result: subprocess.CompletedProcess[bytes], operation: str
) -> dict[str, object]:
    document = _json_document(result, operation)
    if not isinstance(document, dict):
        pytest.fail(
            f"{operation} failed: output_category=non-object, "
            f"output_type={type(document).__name__}"
        )

    invalid: list[str] = []
    for field in JSON_STATUS_FIELDS:
        present = field in document
        value = document.get(field)
        expected = bool if field == "loggedIn" else str
        nonempty = isinstance(value, bool) or (
            isinstance(value, str) and bool(value)
        )
        if not present or not isinstance(value, expected) or not nonempty:
            invalid.append(
                f"{field}(present={present},type={type(value).__name__},"
                f"nonempty={nonempty})"
            )
    if invalid:
        pytest.fail(
            f"{operation} failed: invalid_fields={','.join(invalid)}"
        )
    return document


def _required_text_status(
    result: subprocess.CompletedProcess[bytes], operation: str
) -> dict[str, str]:
    _require_success(result, operation)
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        pytest.fail(f"{operation} failed: output_category=invalid-encoding")

    fields: dict[str, str] = {}
    for line in text.splitlines():
        label, separator, value = line.partition(":")
        label = label.strip()
        if separator and label in TEXT_STATUS_FIELDS:
            fields[label] = value.strip()

    invalid = [
        (
            f"{field}(present={field in fields},"
            f"type={type(fields.get(field)).__name__},"
            f"nonempty={bool(fields.get(field))})"
        )
        for field in TEXT_STATUS_FIELDS
        if not fields.get(field)
    ]
    if invalid:
        pytest.fail(
            f"{operation} failed: invalid_fields={','.join(invalid)}"
        )
    return fields


def _runtime_names(runtime: RealClaudeRuntime) -> set[str]:
    result = _run(
        [str(runtime.msb), "list", "--format", "json"],
        operation="Microsandbox runtime inventory",
        cwd=runtime.workspace,
        environment=runtime.environment,
    )
    document = _json_document(result, "Microsandbox runtime inventory")
    if not isinstance(document, list):
        pytest.fail(
            "Microsandbox runtime inventory failed: "
            f"output_category=non-list,output_type={type(document).__name__}"
        )
    names: set[str] = set()
    invalid_records = 0
    for item in document:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            invalid_records += 1
        else:
            names.add(item["name"])
    if invalid_records:
        pytest.fail(
            "Microsandbox runtime inventory failed: "
            f"invalid_record_count={invalid_records}"
        )
    return names


def _path_kind(path: Path) -> str:
    metadata = path.lstat()
    if stat.S_ISDIR(metadata.st_mode):
        return "directory"
    if stat.S_ISREG(metadata.st_mode):
        return "file"
    if stat.S_ISLNK(metadata.st_mode):
        return "symlink"
    return "other"


def _state_inventory(runtime: RealClaudeRuntime) -> tuple[tuple[str, str], ...]:
    root = Path(runtime.state_layout.sandboxes)
    if not root.exists():
        return ()
    return tuple(
        (str(path.relative_to(root)), _path_kind(path))
        for path in sorted(root.rglob("*"))
    )


def _state_sandbox_names(runtime: RealClaudeRuntime) -> set[str]:
    root = Path(runtime.state_layout.sandboxes)
    try:
        children = tuple(root.iterdir())
    except FileNotFoundError:
        return set()
    return {
        path.name
        for path in children
        if stat.S_ISDIR(path.lstat().st_mode)
    }


def _resolve_created_name(
    runtime: RealClaudeRuntime,
    *,
    before_runtime: set[str],
    before_state_names: set[str],
) -> str:
    new_runtime = _runtime_names(runtime).difference(before_runtime)
    new_state = _state_sandbox_names(runtime).difference(before_state_names)
    candidates = new_runtime.intersection(new_state)
    if len(new_runtime) != 1 or len(new_state) != 1 or len(candidates) != 1:
        pytest.fail(
            "fresh Claude sandbox identity resolution failed: "
            f"new_runtime_count={len(new_runtime)},"
            f"new_state_count={len(new_state)},"
            f"intersection_count={len(candidates)}"
        )
    return next(iter(candidates))


def _created_name_or_none(
    runtime: RealClaudeRuntime,
    *,
    before_runtime: set[str],
    before_state_names: set[str],
) -> str | None:
    new_runtime = _runtime_names(runtime).difference(before_runtime)
    new_state = _state_sandbox_names(runtime).difference(before_state_names)
    candidates = new_runtime.intersection(new_state)
    if not new_runtime and not new_state:
        return None
    if len(new_runtime) == 1 and len(new_state) == 1 and len(candidates) == 1:
        return next(iter(candidates))
    pytest.fail(
        "fresh Claude sandbox identity resolution failed during cleanup: "
        f"new_runtime_count={len(new_runtime)},"
        f"new_state_count={len(new_state)},"
        f"intersection_count={len(candidates)}"
    )


def _prepare_git_workspace(
    workspace: Path, environment: dict[str, str]
) -> None:
    marker = workspace / "README.md"
    marker.write_text("real Claude authentication proof\n", encoding="utf-8")
    commands = (
        ["git", "init", "--quiet"],
        ["git", "add", "README.md"],
        [
            "git",
            "-c",
            "user.name=LibreSBX real proof",
            "-c",
            "user.email=libresbx@example.invalid",
            "commit",
            "--quiet",
            "-m",
            "test fixture",
        ],
    )
    for index, command in enumerate(commands, start=1):
        result = _run(
            command,
            operation=f"test workspace preparation step {index}",
            cwd=workspace,
            environment=environment,
        )
        _require_success(result, f"test workspace preparation step {index}")


@pytest.fixture(scope="module")
def real_claude_runtime():
    if os.environ.get("LIBRESBX_REAL_HOST_AGENTS") != "1":
        pytest.skip(
            "set LIBRESBX_REAL_HOST_AGENTS=1 for the real Claude auth proof"
        )

    msb_value = shutil.which("msb")
    claude_value = shutil.which("claude")
    missing = [
        name
        for name, value in (("msb", msb_value), ("claude", claude_value))
        if value is None
    ]
    if missing:
        pytest.skip(
            "real Claude auth proof prerequisite unavailable: "
            f"missing={','.join(missing)}"
        )
    assert msb_value is not None
    assert claude_value is not None
    msb = Path(msb_value).resolve(strict=True)
    claude = Path(claude_value).resolve(strict=True)

    with tempfile.TemporaryDirectory(prefix="libresbx-claude-auth-") as root:
        temporary = Path(root)
        workspace = temporary / "workspace"
        state_home = temporary / "state"
        workspace.mkdir(mode=0o700)
        state_home.mkdir(mode=0o700)
        environment = dict(os.environ)
        environment.pop("ANTHROPIC_API_KEY", None)
        environment["XDG_STATE_HOME"] = str(state_home)
        existing_pythonpath = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = (
            str(SOURCE_ROOT)
            if not existing_pythonpath
            else os.pathsep.join((str(SOURCE_ROOT), existing_pythonpath))
        )
        state_layout = StateLayout.from_environment(environment)
        initialize_state_layout(state_layout)
        snapshot_directory = (
            Path(state_layout.root) / "claude-account-snapshots"
        )
        snapshot_directory.mkdir(mode=0o700)
        _prepare_git_workspace(workspace, environment)
        runtime = RealClaudeRuntime(
            msb=msb,
            claude=claude,
            workspace=workspace,
            state_layout=state_layout,
            environment=environment,
            sbx_command=(sys.executable, "-m", "libresbx.cli"),
        )

        doctor = _run(
            [str(msb), "doctor"],
            operation="Microsandbox doctor",
            cwd=workspace,
            environment=environment,
        )
        if doctor.returncode != 0:
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                f"microsandbox_doctor={_exit_category(doctor.returncode)}"
            )
        images = _json_document(
            _run(
                [str(msb), "image", "list", "--format", "json"],
                operation="Microsandbox image inventory",
                cwd=workspace,
                environment=environment,
            ),
            "Microsandbox image inventory",
        )
        if not isinstance(images, list):
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                f"image_inventory_type={type(images).__name__}"
            )
        references = {
            item.get("reference")
            for item in images
            if isinstance(item, dict)
            and isinstance(item.get("reference"), str)
        }
        if CLAUDE_IMAGE not in references:
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                "claude_image_cached=false"
            )

        yield runtime


def test_first_claude_status_matches_host_before_oauth_model_request(
    real_claude_runtime: RealClaudeRuntime,
):
    runtime = real_claude_runtime
    host_json = _required_status(
        _run(
            [str(runtime.claude), "auth", "status", "--json"],
            operation="host Claude JSON status",
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=30,
        ),
        "host Claude JSON status",
    )
    host_text = _required_text_status(
        _run(
            [str(runtime.claude), "auth", "status", "--text"],
            operation="host Claude text status",
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=30,
        ),
        "host Claude text status",
    )

    before_runtime = _runtime_names(runtime)
    before_state = _state_inventory(runtime)
    before_state_names = _state_sandbox_names(runtime)
    created_name: str | None = None
    try:
        first_guest = _run(
            [
                *runtime.sbx_command,
                "--new",
                "claude",
                "auth",
                "status",
                "--json",
            ],
            operation="first guest Claude JSON status",
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=180,
        )
        _require_success(first_guest, "first guest Claude JSON status")
        created_name = _resolve_created_name(
            runtime,
            before_runtime=before_runtime,
            before_state_names=before_state_names,
        )
        guest_json = _required_status(
            first_guest, "first guest Claude JSON status"
        )
        json_mismatches = [
            field
            for field in JSON_STATUS_FIELDS
            if guest_json[field] != host_json[field]
        ]
        if json_mismatches:
            pytest.fail(
                "first guest Claude JSON status differs: "
                f"mismatched_fields={','.join(json_mismatches)}"
            )

        guest_text = _required_text_status(
            _run(
                [
                    *runtime.sbx_command,
                    "--name",
                    created_name,
                    "claude",
                    "auth",
                    "status",
                    "--text",
                ],
                operation="first guest Claude text status",
                cwd=runtime.workspace,
                environment=runtime.environment,
                timeout=120,
            ),
            "first guest Claude text status",
        )
        text_mismatches = [
            field
            for field in TEXT_STATUS_FIELDS
            if guest_text[field] != host_text[field]
        ]
        if text_mismatches:
            pytest.fail(
                "first guest Claude text status differs: "
                f"mismatched_fields={','.join(text_mismatches)}"
            )

        model = _run(
            [
                *runtime.sbx_command,
                "--name",
                created_name,
                "claude",
                "-p",
                "Respond with exactly AUTH_OK and nothing else.",
            ],
            operation="guest Claude OAuth model request",
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=180,
        )
        _require_success(model, "guest Claude OAuth model request")
        if model.stdout.strip() != b"AUTH_OK":
            response_category = "empty" if not model.stdout.strip() else "mismatch"
            pytest.fail(
                "guest Claude OAuth model request failed: "
                f"response_category={response_category}"
            )
    finally:
        if created_name is None:
            created_name = _created_name_or_none(
                runtime,
                before_runtime=before_runtime,
                before_state_names=before_state_names,
            )
        if created_name is not None:
            removed = _run(
                [*runtime.sbx_command, "rm", created_name],
                operation="test-owned Claude sandbox cleanup",
                cwd=runtime.workspace,
                environment=runtime.environment,
                timeout=180,
            )
            _require_success(removed, "test-owned Claude sandbox cleanup")
        final_runtime = _runtime_names(runtime)
        if created_name is not None and created_name in final_runtime:
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                "owned_runtime_present=true"
            )
        missing_preexisting = before_runtime.difference(final_runtime)
        if missing_preexisting:
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                f"missing_preexisting_runtime_count={len(missing_preexisting)}"
            )
        final_state = _state_inventory(runtime)
        if final_state != before_state:
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                f"before_state_entries={len(before_state)},"
                f"after_state_entries={len(final_state)}"
            )
