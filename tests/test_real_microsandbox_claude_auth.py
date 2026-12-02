"""Opt-in real proof for first-use Claude subscription authentication."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import pty
import select
import signal
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from libresbx.git_return import (
    StateLayout,
    initialize_state_layout,
    source_repository_lock,
)
from libresbx.host_agents import (
    BoundedOutputExceeded,
    _run_with_bounded_output,
)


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
OUTPUT_LIMIT = 256 * 1024
SNAPSHOT_SENTINEL = b"CLAUDE_SNAPSHOT_STRUCTURE_OK"
INTERACTIVE_READY_MARKERS = (
    b"welcome",
)
INTERACTIVE_ONBOARDING_MARKERS = (
    b"select login method",
    b"choose login method",
    b"login method",
    b"how do you want to log in",
    b"claude account with subscription",
    b"anthropic console account",
    b"let's get started",
    b"select a theme",
    b"choose the text style",
)
INTERACTIVE_SHUTDOWN_GRACE = 1.0
INTERACTIVE_PIPE_DRAIN_TIMEOUT = 2.0


@dataclass(frozen=True)
class RealClaudeRuntime:
    msb: Path
    claude: Path
    workspace: Path
    state_layout: StateLayout
    environment: dict[str, str] = field(repr=False)
    sbx_command: tuple[str, ...]
    host_profile: Path = field(repr=False)
    snapshot_directory: Path = field(repr=False)


@dataclass(frozen=True)
class InteractiveProbeResult:
    outcome: str
    exit_category: str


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
        completed = _run_with_bounded_output(
            command,
            cwd=cwd,
            env=environment,
            timeout=timeout,
            output_limit=OUTPUT_LIMIT,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{operation} failed: exit_category=timeout")
    except BoundedOutputExceeded:
        pytest.fail(f"{operation} failed: output_category=overflow")
    except OSError as error:
        pytest.fail(
            f"{operation} failed: exit_category=unavailable, "
            f"error_type={type(error).__name__}"
        )
    if len(completed.stdout) > OUTPUT_LIMIT or len(completed.stderr) > OUTPUT_LIMIT:
        pytest.fail(f"{operation} failed: output_category=overflow")
    return completed


def _leader_exited_unreaped(pid: int) -> bool:
    if sys.platform == "darwin":
        from libresbx.darwin_processes import child_exited
        return child_exited(pid)
    observation = os.waitid(
        os.P_PID,
        pid,
        os.WEXITED | os.WNOHANG | os.WNOWAIT,
    )
    return observation is not None


def _signal_process_group(pgid: int, sig: signal.Signals) -> None:
    if sys.platform == "darwin":
        from libresbx.darwin_processes import signal_group
        signal_group(pgid, sig)
        return
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        pass


def _read_pty(
    descriptor: int,
    content: bytearray,
    *,
    deadline: float,
) -> tuple[bool, bool]:
    """Read one bounded PTY chunk, returning (pipe_open, overflow)."""

    remaining = max(0.0, deadline - time.monotonic())
    readable, _, _ = select.select((descriptor,), (), (), min(0.1, remaining))
    if not readable:
        return True, False
    try:
        chunk = os.read(descriptor, min(65536, OUTPUT_LIMIT + 1 - len(content)))
    except OSError as error:
        if error.errno == errno.EIO:
            return False, False
        raise
    if not chunk:
        return False, False
    content.extend(chunk)
    return True, len(content) > OUTPUT_LIMIT


def _run_interactive_pty_probe(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float,
    ready_markers: tuple[bytes, ...] = INTERACTIVE_READY_MARKERS,
    forbidden_markers: tuple[bytes, ...] = INTERACTIVE_ONBOARDING_MARKERS,
) -> InteractiveProbeResult:
    """Observe an interactive startup without sending terminal input."""

    master, slave = pty.openpty()
    process: subprocess.Popen[bytes] | None = None
    content = bytearray()
    outcome = "timeout"
    pipe_open = True
    controller_error: str | None = None
    cleanup_error: str | None = None
    reap_timed_out = False
    returncode = -1
    try:
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=environment,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as error:
            pytest.fail(
                "bare interactive Claude startup failed: "
                "exit_category=unavailable,"
                f"error_type={type(error).__name__}"
            )
        finally:
            os.close(slave)

        deadline = time.monotonic() + timeout
        ready_at: float | None = None
        while time.monotonic() < deadline:
            pipe_open, overflow = _read_pty(
                master,
                content,
                deadline=deadline,
            )
            if overflow:
                outcome = "overflow"
                break
            normalized = bytes(content).lower()
            if any(marker in normalized for marker in forbidden_markers):
                outcome = "onboarding"
                break
            if ready_at is None and any(
                marker in normalized for marker in ready_markers
            ):
                ready_at = time.monotonic()
            if (
                ready_at is not None
                and time.monotonic() - ready_at >= INTERACTIVE_SHUTDOWN_GRACE
            ):
                outcome = "ready"
                break
            if _leader_exited_unreaped(process.pid):
                outcome = "exited"
                break
            if not pipe_open:
                outcome = "pipe-closed"
                break
    except (OSError, ChildProcessError) as error:
        controller_error = type(error).__name__
    finally:
        if process is not None:
            try:
                # Keep the unreaped leader as the process-group identity anchor
                # until every owned-group signal and bounded PTY drain is done.
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
                    _signal_process_group(process.pid, sig)
                    signal_deadline = (
                        time.monotonic() + INTERACTIVE_SHUTDOWN_GRACE
                    )
                    while pipe_open and time.monotonic() < signal_deadline:
                        pipe_open, _overflow = _read_pty(
                            master,
                            content,
                            deadline=signal_deadline,
                        )

                drain_deadline = (
                    time.monotonic() + INTERACTIVE_PIPE_DRAIN_TIMEOUT
                )
                while pipe_open and time.monotonic() < drain_deadline:
                    pipe_open, _overflow = _read_pty(
                        master,
                        content,
                        deadline=drain_deadline,
                    )
            except OSError as error:
                cleanup_error = type(error).__name__
            try:
                _signal_process_group(process.pid, signal.SIGKILL)
            except OSError as error:
                cleanup_error = type(error).__name__
        try:
            os.close(master)
        except OSError:
            pass
        if process is not None:
            try:
                returncode = process.wait(timeout=INTERACTIVE_PIPE_DRAIN_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    returncode = process.wait(
                        timeout=INTERACTIVE_PIPE_DRAIN_TIMEOUT
                    )
                except subprocess.TimeoutExpired:
                    reap_timed_out = True

    if controller_error is not None:
        pytest.fail(
            "bare interactive Claude startup failed: "
            "exit_category=controller-error,"
            f"error_type={controller_error}"
        )
    if cleanup_error is not None:
        pytest.fail(
            "bare interactive Claude startup failed: "
            "exit_category=cleanup-error,"
            f"error_type={cleanup_error}"
        )
    if reap_timed_out:
        pytest.fail(
            "bare interactive Claude startup failed: exit_category=unreaped"
        )

    return InteractiveProbeResult(
        outcome=outcome,
        exit_category=_exit_category(returncode),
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


def _content_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _state_inventory(
    runtime: RealClaudeRuntime,
) -> tuple[tuple[str, str, int, str | None, int, int], ...]:
    root = Path(runtime.state_layout.root)
    if not root.exists():
        return ()
    inventory = []
    for path in (root, *sorted(root.rglob("*"))):
        metadata = path.lstat()
        kind = _path_kind(path)
        if kind == "file":
            content = _content_digest(path)
        elif kind == "symlink":
            content = os.readlink(path)
        else:
            content = None
        inventory.append(
            (
                str(path.relative_to(root)),
                kind,
                stat.S_IMODE(metadata.st_mode),
                content,
                metadata.st_mtime_ns,
                metadata.st_ctime_ns,
            )
        )
    return tuple(inventory)


def _state_entry_set(
    inventory: tuple[tuple[str, str, int, str | None, int, int], ...],
) -> frozenset[str]:
    return frozenset(entry[0] for entry in inventory)


def _stable_state_inventory(
    inventory: tuple[tuple[str, str, int, str | None, int, int], ...],
) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (
            entry[:4]
            if entry[1] == "directory"
            or (entry[0].startswith("locks/sources/") and entry[1] == "file")
            else entry
        )
        for entry in inventory
    )


def _directory_entry_set(path: Path) -> frozenset[str]:
    return frozenset(entry.name for entry in os.scandir(path))


def _file_fingerprint(path: Path) -> tuple[str, int, int, int, int, int]:
    metadata = path.lstat()
    return (
        _content_digest(path),
        stat.S_IFMT(metadata.st_mode),
        stat.S_IMODE(metadata.st_mode),
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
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


def test_bounded_runner_terminates_and_reaps_overflow_without_payload_diagnostics(
    tmp_path,
):
    pid_file = tmp_path / "overflow-pid"
    sensitive = "person-overflow@example.test"
    script = (
        "import os,pathlib,time;"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        f"os.write(1, {sensitive.encode()!r} * {OUTPUT_LIMIT});"
        "time.sleep(60)"
    )

    with pytest.raises(pytest.fail.Exception) as caught:
        _run(
            [sys.executable, "-c", script],
            operation="bounded runner adversarial overflow",
            cwd=tmp_path,
            environment=dict(os.environ),
            timeout=10,
        )

    assert str(caught.value) == (
        "bounded runner adversarial overflow failed: output_category=overflow"
    )
    assert sensitive not in str(caught.value)
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_bounded_runner_kills_and_reaps_timeout_without_payload_diagnostics(
    tmp_path,
):
    pid_file = tmp_path / "timeout-pid"
    sensitive = "person-timeout@example.test"
    script = (
        "import os,pathlib,time;"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        f"os.write(2, {sensitive.encode()!r});"
        "time.sleep(60)"
    )

    with pytest.raises(pytest.fail.Exception) as caught:
        _run(
            [sys.executable, "-c", script],
            operation="bounded runner adversarial timeout",
            cwd=tmp_path,
            environment=dict(os.environ),
            timeout=0.5,
        )

    assert str(caught.value) == (
        "bounded runner adversarial timeout failed: exit_category=timeout"
    )
    assert sensitive not in str(caught.value)
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_interactive_pty_probe_bounds_group_and_pipe_without_payload_diagnostics(
    tmp_path,
):
    parent_pid_file = tmp_path / "interactive-parent-pid"
    child_pid_file = tmp_path / "interactive-child-pid"
    sensitive = "person-interactive@example.test"
    script = (
        "import os,pathlib,signal,time;"
        "signal.signal(signal.SIGINT,signal.SIG_IGN);"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
        f"pathlib.Path({str(parent_pid_file)!r}).write_text(str(os.getpid()));"
        "child=os.fork();"
        f"(pathlib.Path({str(child_pid_file)!r}).write_text(str(os.getpid())),"
        f"os.write(1,{sensitive.encode()!r}),time.sleep(60))"
        " if child==0 else time.sleep(60)"
    )

    result = _run_interactive_pty_probe(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        environment=dict(os.environ),
        timeout=0.5,
        ready_markers=(b"never-ready",),
        forbidden_markers=(),
    )

    assert result.outcome == "timeout"
    assert result.exit_category == "signal"
    assert sensitive not in repr(result)
    for pid_file in (parent_pid_file, child_pid_file):
        pid = int(pid_file.read_text())
        deadline = time.monotonic() + INTERACTIVE_PIPE_DRAIN_TIMEOUT
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.01)
        else:
            pytest.fail(
                "interactive PTY lifecycle failed: "
                "process_category=still-present"
            )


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
        sentinel = snapshot_directory / "preexisting-state"
        sentinel.write_bytes(b"LibreSBX state inventory sentinel\n")
        sentinel.chmod(0o600)
        home = environment.get("HOME")
        if not home:
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                "host_home_present=false"
            )
        host_profile = Path(home) / ".claude.json"
        if not host_profile.is_file():
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                "host_profile_present=false"
            )
        try:
            host_document = json.loads(host_profile.read_bytes())
        except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                "host_profile_contract=invalid"
            )
        host_account = (
            host_document.get("oauthAccount")
            if isinstance(host_document, dict)
            else None
        )
        if (
            not isinstance(host_document, dict)
            or host_document.get("hasCompletedOnboarding") is not True
            or not isinstance(host_account, dict)
            or any(
                not isinstance(host_account.get(field), str)
                or not host_account[field]
                for field in (
                    "emailAddress",
                    "organizationUuid",
                    "organizationName",
                )
            )
        ):
            pytest.skip(
                "real Claude auth proof prerequisite unavailable: "
                "host_profile_contract=incomplete"
            )
        _prepare_git_workspace(workspace, environment)
        with source_repository_lock(state_layout, str(workspace)):
            pass
        runtime = RealClaudeRuntime(
            msb=msb,
            claude=claude,
            workspace=workspace,
            state_layout=state_layout,
            environment=environment,
            sbx_command=(sys.executable, "-m", "libresbx.cli"),
            host_profile=host_profile,
            snapshot_directory=snapshot_directory,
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


def test_fresh_bare_interactive_claude_bypasses_login_onboarding(
    real_claude_runtime: RealClaudeRuntime,
):
    runtime = real_claude_runtime
    before_runtime = _runtime_names(runtime)
    before_state = _state_inventory(runtime)
    before_snapshot_entries = _directory_entry_set(runtime.snapshot_directory)
    before_host_profile = _file_fingerprint(runtime.host_profile)
    before_state_names = _state_sandbox_names(runtime)
    created_name: str | None = None
    try:
        probe = _run_interactive_pty_probe(
            [*runtime.sbx_command, "--new", "claude"],
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=180,
        )
        if probe.outcome != "ready":
            pytest.fail(
                "bare interactive Claude startup failed: "
                f"startup_category={probe.outcome},"
                f"exit_category={probe.exit_category}"
            )
        created_name = _resolve_created_name(
            runtime,
            before_runtime=before_runtime,
            before_state_names=before_state_names,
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
                operation="interactive test-owned Claude sandbox cleanup",
                cwd=runtime.workspace,
                environment=runtime.environment,
                timeout=180,
            )
            _require_success(
                removed, "interactive test-owned Claude sandbox cleanup"
            )
        final_runtime = _runtime_names(runtime)
        if created_name is not None and created_name in final_runtime:
            pytest.fail(
                "interactive test-owned Claude sandbox cleanup failed: "
                "owned_runtime_present=true"
            )
        missing_preexisting = before_runtime.difference(final_runtime)
        if missing_preexisting:
            pytest.fail(
                "interactive test-owned Claude sandbox cleanup failed: "
                f"missing_preexisting_runtime_count={len(missing_preexisting)}"
            )
        final_state = _state_inventory(runtime)
        final_snapshot_entries = _directory_entry_set(runtime.snapshot_directory)
        if final_snapshot_entries != before_snapshot_entries:
            pytest.fail(
                "interactive test-owned Claude sandbox cleanup failed: "
                f"before_snapshot_entries={len(before_snapshot_entries)},"
                f"after_snapshot_entries={len(final_snapshot_entries)}"
            )
        if _state_entry_set(final_state) != _state_entry_set(before_state):
            pytest.fail(
                "interactive test-owned Claude sandbox cleanup failed: "
                f"before_state_entries={len(before_state)},"
                f"after_state_entries={len(final_state)}"
            )
        if _stable_state_inventory(final_state) != _stable_state_inventory(
            before_state
        ):
            pytest.fail(
                "interactive test-owned Claude sandbox cleanup failed: "
                "preexisting_state_unchanged=false"
            )
        if _file_fingerprint(runtime.host_profile) != before_host_profile:
            pytest.fail(
                "interactive test-owned Claude sandbox cleanup failed: "
                "host_profile_unchanged=false"
            )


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
    before_snapshot_entries = _directory_entry_set(runtime.snapshot_directory)
    before_host_profile = _file_fingerprint(runtime.host_profile)
    before_state_names = _state_sandbox_names(runtime)
    created_name: str | None = None
    try:
        created = _run(
            [
                *runtime.sbx_command,
                "--new",
                "claude",
                "--version",
            ],
            operation="fresh guest Claude version",
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=180,
        )
        _require_success(created, "fresh guest Claude version")
        created_name = _resolve_created_name(
            runtime,
            before_runtime=before_runtime,
            before_state_names=before_state_names,
        )

        inspection = _run(
            [
                str(runtime.msb),
                "exec",
                "--no-tty",
                "--quiet",
                created_name,
                "--",
                "node",
                "-e",
                (
                    "const fs=require('fs');"
                    "const p='/home/agent/.claude.json';"
                    "const d=JSON.parse(fs.readFileSync(p,'utf8'));"
                    "const top=Object.keys(d).sort();"
                    "const nested=d.oauthAccount;"
                    "const keys=nested&&typeof nested==='object'"
                    "?Object.keys(nested).sort():[];"
                    "const expected=['emailAddress','organizationName',"
                    "'organizationUuid'];"
                    "if(JSON.stringify(top)!=="
                    "'[\"hasCompletedOnboarding\",\"oauthAccount\"]'||"
                    "d.hasCompletedOnboarding!==true||"
                    "JSON.stringify(keys)!==JSON.stringify(expected)){"
                    "process.exit(41);}"
                    "d.guestMutation='fixed-test-sentinel';"
                    "fs.writeFileSync(p,JSON.stringify(d)+'\\n',{mode:0o600});"
                    "process.stdout.write('CLAUDE_SNAPSHOT_STRUCTURE_OK');"
                ),
            ],
            operation="guest Claude snapshot structure and mutation",
            cwd=runtime.workspace,
            environment=runtime.environment,
            timeout=30,
        )
        _require_success(
            inspection, "guest Claude snapshot structure and mutation"
        )
        if inspection.stdout.strip() != SNAPSHOT_SENTINEL:
            pytest.fail(
                "guest Claude snapshot structure and mutation failed: "
                "output_category=sentinel-mismatch"
            )
        if _file_fingerprint(runtime.host_profile) != before_host_profile:
            pytest.fail(
                "guest Claude snapshot mutation changed host profile: "
                "host_profile_unchanged=false"
            )

        guest_json = _required_status(
            _run(
                [
                    *runtime.sbx_command,
                    "--name",
                    created_name,
                    "claude",
                    "auth",
                    "status",
                    "--json",
                ],
                operation="first guest Claude JSON status",
                cwd=runtime.workspace,
                environment=runtime.environment,
                timeout=120,
            ),
            "first guest Claude JSON status",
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
        final_snapshot_entries = _directory_entry_set(runtime.snapshot_directory)
        if final_snapshot_entries != before_snapshot_entries:
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                f"before_snapshot_entries={len(before_snapshot_entries)},"
                f"after_snapshot_entries={len(final_snapshot_entries)}"
            )
        if _state_entry_set(final_state) != _state_entry_set(before_state):
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                f"before_state_entries={len(before_state)},"
                f"after_state_entries={len(final_state)}"
            )
        if _stable_state_inventory(final_state) != _stable_state_inventory(
            before_state
        ):
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                "preexisting_state_unchanged=false"
            )
        if _file_fingerprint(runtime.host_profile) != before_host_profile:
            pytest.fail(
                "test-owned Claude sandbox cleanup failed: "
                "host_profile_unchanged=false"
            )
