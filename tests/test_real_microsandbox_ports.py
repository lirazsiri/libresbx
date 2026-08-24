"""Opt-in installed-artifact proof for retained Microsandbox TCP ports.

The test is inert unless ``LIBRESBX_REAL_MSB_PORTS=1``. Once enabled, every
missing prerequisite is a failure. The fixture owns isolated Microsandbox and
LibreSBX state and removes every sandbox and recorded host process in ``finally``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import pytest


REAL_MODE = "LIBRESBX_REAL_MSB_PORTS"
MSB_EXECUTABLE = "LIBRESBX_TEST_MSB"
MSB_IMAGE = "LIBRESBX_TEST_MSB_IMAGE"
SBX_EXECUTABLE = "SANDBOX_BIN"
COMMAND_TIMEOUT = 15 * 60.0
SETTLE_TIMEOUT = 30.0
_SAFE_IMAGE = re.compile(r"\A[^\s\x00-\x1f\x7f]+\Z")


@dataclass
class RealPortsRuntime:
    msb: Path
    sbx: Path
    image: str
    project: Path
    environment: dict[str, str]
    before_sandboxes: set[str]
    owned_sandboxes: set[str] = field(default_factory=set)
    owned_processes: dict[int, int] = field(default_factory=dict)

    @property
    def ports_root(self) -> Path:
        return Path(self.environment["XDG_STATE_HOME"]) / "libresbx" / "ports"


def _run(
    argv: Iterable[str | os.PathLike[str]],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = COMMAND_TIMEOUT,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        tuple(os.fspath(item) for item in argv),
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _require_success(
    result: subprocess.CompletedProcess[str], operation: str
) -> subprocess.CompletedProcess[str]:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )
    return result


def _required_executable(variable: str) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        pytest.fail(f"{variable} is required when {REAL_MODE}=1")
    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"{variable} must be absolute: {raw!r}")
    try:
        resolved = path.resolve(strict=True)
        metadata = resolved.stat()
    except OSError as error:
        pytest.fail(f"{variable} is unavailable: {raw!r}: {error}")
    if not stat.S_ISREG(metadata.st_mode) or not os.access(resolved, os.X_OK):
        pytest.fail(f"{variable} must name an executable regular file: {resolved}")
    return resolved


def _required_directory(variable: str) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        pytest.fail(f"{variable} is required when {REAL_MODE}=1")
    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"{variable} must be absolute: {raw!r}")
    try:
        resolved = path.resolve(strict=True)
    except OSError as error:
        pytest.fail(f"{variable} is unavailable: {raw!r}: {error}")
    if not resolved.is_dir():
        pytest.fail(f"{variable} must name a directory: {resolved}")
    return resolved


def _json_result(result: subprocess.CompletedProcess[str], operation: str) -> object:
    _require_success(result, operation)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        pytest.fail(f"{operation} returned invalid JSON: {error}: {result.stdout!r}")


def _inventory(runtime: RealPortsRuntime) -> set[str]:
    document = _json_result(
        _run(
            (runtime.msb, "list", "--format", "json"),
            cwd=runtime.project,
            environment=runtime.environment,
            timeout=120,
        ),
        "Microsandbox inventory",
    )
    assert isinstance(document, list), document
    names = {
        item.get("name")
        for item in document
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    assert len(names) == len(document), document
    return names


def _process_identity(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError as error:
        raise AssertionError(f"cannot inspect process {pid}: {error}") from error
    try:
        return int(raw.rsplit(")", 1)[1].split()[19])
    except (IndexError, ValueError) as error:
        raise AssertionError(f"invalid /proc stat for process {pid}") from error


def _process_argv(pid: int) -> tuple[str, ...]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except FileNotFoundError:
        return ()
    return tuple(
        item.decode(errors="replace") for item in raw.rstrip(b"\0").split(b"\0")
    )


def _owned_proxy_pids(runtime: RealPortsRuntime, sandbox: str) -> tuple[int, ...]:
    matches = []
    for process in Path("/proc").glob("[0-9]*"):
        pid = int(process.name)
        argv = _process_argv(pid)
        if (
            sandbox in argv
            and "ssh" in argv
            and "serve" in argv
            and "--stdio" in argv
            and any(Path(token).name == "msb" for token in argv)
        ):
            matches.append(pid)
    return tuple(sorted(matches))


def _remember_process(runtime: RealPortsRuntime, pid: int) -> int:
    identity = _process_identity(pid)
    assert identity is not None, f"owned process disappeared before recording: {pid}"
    previous = runtime.owned_processes.setdefault(pid, identity)
    assert previous == identity, f"owned PID was reused during the proof: {pid}"
    return identity


def _wait_for(
    predicate: Callable[[], object],
    description: str,
    *,
    timeout: float = SETTLE_TIMEOUT,
) -> object:
    deadline = time.monotonic() + timeout
    last: object = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {description}; last={last!r}")


def _wait_process_gone(pid: int, identity: int) -> None:
    _wait_for(
        lambda: _process_identity(pid) != identity,
        f"owned process {pid} to exit",
    )


def _cleanup(runtime: RealPortsRuntime) -> None:
    failures: list[str] = []
    try:
        current = _inventory(runtime)
    except BaseException as error:
        current = set(runtime.owned_sandboxes)
        failures.append(f"inventory before cleanup failed: {error}")
    owned = (current - runtime.before_sandboxes) | runtime.owned_sandboxes
    for name in sorted(owned):
        result = _run(
            (runtime.sbx, "rm", "--force", name),
            cwd=runtime.project,
            environment=runtime.environment,
            timeout=180,
        )
        if result.returncode != 0 and name in current:
            fallback = _run(
                (runtime.msb, "rm", "--force", "--quiet", name),
                cwd=runtime.project,
                environment=runtime.environment,
                timeout=180,
            )
            failures.append(
                f"LibreSBX cleanup for {name} failed: exit={result.returncode}, "
                f"stderr={result.stderr!r}; direct removal exit={fallback.returncode}, "
                f"stderr={fallback.stderr!r}"
            )

    for status_path in runtime.ports_root.glob("*/status.json"):
        try:
            status = json.loads(status_path.read_text())
            helper_pid = status.get("helper", {}).get("pid")
            if isinstance(helper_pid, int):
                _remember_process(runtime, helper_pid)
        except (OSError, json.JSONDecodeError, AssertionError) as error:
            failures.append(f"read forwarding cleanup state {status_path}: {error}")

    for pid, identity in tuple(runtime.owned_processes.items()):
        if _process_identity(pid) != identity:
            continue
        argv = _process_argv(pid)
        if "libresbx.port_forward_helper" not in argv:
            continue
        try:
            _wait_process_gone(pid, identity)
        except AssertionError:
            try:
                os.kill(pid, signal.SIGTERM)
                _wait_process_gone(pid, identity)
            except BaseException as error:
                failures.append(f"terminate helper {pid}: {error}")

    for state_path in (
        *runtime.ports_root.glob("*/desired.json"),
        *runtime.ports_root.glob("*/status.json"),
    ):
        try:
            document = json.loads(state_path.read_text())
            sandbox = document.get("owner", {}).get("sandbox")
        except (OSError, json.JSONDecodeError):
            continue
        if sandbox in owned:
            shutil.rmtree(state_path.parent)

    try:
        remaining = _inventory(runtime) - runtime.before_sandboxes
        if remaining:
            failures.append(f"owned sandboxes remain: {sorted(remaining)}")
    except BaseException as error:
        failures.append(f"final inventory failed: {error}")
    for pid, identity in runtime.owned_processes.items():
        if _process_identity(pid) == identity:
            failures.append(f"owned process remains: pid={pid} argv={_process_argv(pid)!r}")
    if failures:
        raise AssertionError("; ".join(failures))


@pytest.fixture
def real_ports_runtime(tmp_path: Path):
    mode = os.environ.get(REAL_MODE)
    if mode is None:
        pytest.skip(f"set {REAL_MODE}=1 for the real Microsandbox ports proof")
    if mode != "1":
        pytest.fail(f"{REAL_MODE} must be exactly '1' when set")

    msb = _required_executable(MSB_EXECUTABLE)
    sbx = _required_executable(SBX_EXECUTABLE)
    if msb.name != "msb":
        pytest.fail(f"{MSB_EXECUTABLE} must resolve to an executable named msb: {msb}")
    image = os.environ.get(MSB_IMAGE)
    if not image or _SAFE_IMAGE.fullmatch(image) is None:
        pytest.fail(f"{MSB_IMAGE} must provide one explicit image reference")
    msb_home = _required_directory("MSB_HOME")
    state_home = _required_directory("XDG_STATE_HOME")
    if msb_home == state_home or msb_home.parent != state_home.parent:
        pytest.fail(
            "MSB_HOME and XDG_STATE_HOME must be distinct siblings in one "
            "isolated real-test root"
        )

    project = tmp_path / "project"
    home = tmp_path / "ports-home"
    config_home = tmp_path / "ports-config"
    cache_home = tmp_path / "ports-cache"
    template = config_home / "libresbx" / "templates" / "ports-real"
    project.mkdir()
    home.mkdir()
    cache_home.mkdir()
    discovered_msb_path = home / ".local" / "bin" / "msb"
    discovered_msb_path.parent.mkdir(parents=True)
    discovered_msb_path.symlink_to(msb)
    assert discovered_msb_path.resolve(strict=True) == msb
    template.parent.mkdir(parents=True)
    template.write_text(f"FROM {image}\n")

    environment = dict(os.environ)
    environment.update(
        {
            "HOME": str(home),
            "MSB_HOME": str(msb_home),
            "XDG_CACHE_HOME": str(cache_home),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_STATE_HOME": str(state_home),
            "PATH": os.pathsep.join(
                (str(msb.parent), str(sbx.parent), "/usr/bin", "/bin")
            ),
            "PYTHONNOUSERSITE": "1",
        }
    )
    environment.pop("PYTHONPATH", None)
    discovered_msb = shutil.which("msb", path=environment["PATH"])
    if discovered_msb is None or Path(discovered_msb).resolve() != msb:
        pytest.fail(
            f"installed candidate would not discover {MSB_EXECUTABLE}: "
            f"PATH resolved {discovered_msb!r}"
        )

    _require_success(
        _run((msb, "doctor"), cwd=project, environment=environment, timeout=120),
        "Microsandbox doctor preflight",
    )
    runtime = RealPortsRuntime(msb, sbx, image, project, environment, set())
    runtime.before_sandboxes = _inventory(runtime)
    if runtime.before_sandboxes:
        pytest.fail(
            "real ports proof requires an empty isolated Microsandbox home: "
            f"{sorted(runtime.before_sandboxes)}"
        )
    _require_success(
        _run((sbx, "ports", "--help"), cwd=project, environment=environment),
        "installed sbx ports preflight",
    )

    try:
        yield runtime
    finally:
        _cleanup(runtime)


def _cli(runtime: RealPortsRuntime, *arguments: str, timeout: float = COMMAND_TIMEOUT):
    return _run(
        (runtime.sbx, *arguments),
        cwd=runtime.project,
        environment=runtime.environment,
        timeout=timeout,
    )


def _ports_json(runtime: RealPortsRuntime, sandbox: str) -> list[dict[str, object]]:
    document = _json_result(
        _cli(runtime, "ports", sandbox, "--json"),
        "installed sbx ports listing",
    )
    assert isinstance(document, list), document
    assert all(isinstance(item, dict) for item in document), document
    return document


def _owner_state(runtime: RealPortsRuntime) -> tuple[Path, dict, dict]:
    desired_paths = tuple(runtime.ports_root.glob("*/desired.json"))
    assert len(desired_paths) == 1, desired_paths
    directory = desired_paths[0].parent
    desired = json.loads(desired_paths[0].read_text())
    status = json.loads((directory / "status.json").read_text())
    return directory, desired, status


def _free_ipv4_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _default_loopback_addresses() -> set[str]:
    addresses = {"127.0.0.1"}
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            listener.bind(("::1", 0))
    except OSError:
        return addresses
    addresses.add("::1")
    return addresses


def _listener_is_bindable(address: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            listener.bind((address, port))
            return True
    except OSError:
        return False


def _all_listeners_bindable(mappings: list[dict[str, object]]) -> bool:
    return all(
        _listener_is_bindable(str(listener["address"]), int(listener["port"]))
        for mapping in mappings
        for listener in mapping["listeners"]  # type: ignore[union-attr]
    )


def _http_works(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def _start_guest_http(runtime: RealPortsRuntime, sandbox: str) -> None:
    script = (
        "nohup python3 -m http.server 8080 --bind 127.0.0.1 "
        ">/tmp/libresbx-ports-8080.log 2>&1 </dev/null & "
        "nohup python3 -m http.server 8081 --bind 127.0.0.1 "
        ">/tmp/libresbx-ports-8081.log 2>&1 </dev/null & sleep 1"
    )
    _require_success(
        _cli(runtime, "exec", sandbox, "--", "/bin/sh", "-lc", script),
        "start guest HTTP services",
    )


def _mapping_for(mappings: list[dict[str, object]], sandbox_port: int) -> dict:
    matching = [item for item in mappings if item.get("sandbox_port") == sandbox_port]
    assert len(matching) == 1, mappings
    return matching[0]


def _active_listing(runtime: RealPortsRuntime, sandbox: str, count: int):
    listing = _ports_json(runtime, sandbox)
    if len(listing) != count or {item.get("state") for item in listing} != {"active"}:
        return None
    return listing


def test_installed_ports_publish_reconnect_stickiness_and_cleanup(
    real_ports_runtime: RealPortsRuntime,
) -> None:
    runtime = real_ports_runtime
    created = _require_success(
        _cli(
            runtime,
            "--no-docker",
            "--template",
            "ports-real",
            "--new",
            "/bin/true",
        ),
        "create the managed sandbox with an explicit image",
    )
    assert f"# Microsandbox ID:" in created.stderr, created.stderr
    current = _inventory(runtime)
    new_names = current - runtime.before_sandboxes
    assert len(new_names) == 1, (created.stdout, current)
    sandbox = new_names.pop()
    runtime.owned_sandboxes.add(sandbox)

    no_mapping_started = time.monotonic()
    assert _ports_json(runtime, sandbox) == []
    assert time.monotonic() - no_mapping_started < 5.0
    assert not tuple(runtime.ports_root.glob("*/desired.json"))

    _start_guest_http(runtime, sandbox)
    first_publish = _require_success(
        _cli(runtime, "ports", sandbox, "--publish", "8080"),
        "publish an ephemeral default TCP mapping",
    )
    assert "active" in first_publish.stdout
    first_listing = _active_listing(runtime, sandbox, 1)
    assert first_listing is not None
    first = _mapping_for(first_listing, 8080)
    first_port = int(first["host_port"])
    addresses = {item["address"] for item in first["listeners"]}
    assert addresses == _default_loopback_addresses()
    assert first["protocol"] == "tcp"
    _wait_for(lambda: _http_works(first_port), "HTTP 200 through first mapping")

    second_port = _free_ipv4_port()
    second_publish = _require_success(
        _cli(
            runtime,
            "ports",
            sandbox,
            "--publish",
            f"{second_port}:8081/tcp4",
        ),
        "publish a second mapping",
    )
    assert "active" in second_publish.stdout
    mappings = _active_listing(runtime, sandbox, 2)
    assert mappings is not None
    assert int(_mapping_for(mappings, 8080)["host_port"]) == first_port
    assert int(_mapping_for(mappings, 8081)["host_port"]) == second_port
    _wait_for(lambda: _http_works(first_port), "HTTP 200 through retained mapping")
    _wait_for(lambda: _http_works(second_port), "HTTP 200 through second mapping")

    state_dir, desired, status = _owner_state(runtime)
    assert desired["owner"]["sandbox"] == sandbox
    helper_pid = status["helper"]["pid"]
    ssh_pid = status["ssh"]["pid"]
    assert isinstance(helper_pid, int) and isinstance(ssh_pid, int)
    helper_identity = _remember_process(runtime, helper_pid)
    ssh_identity = _remember_process(runtime, ssh_pid)
    assert "libresbx.port_forward_helper" in _process_argv(helper_pid)
    ssh_argv = _process_argv(ssh_pid)
    assert ssh_argv.count("-L") == sum(
        len(item["listeners"]) for item in mappings
    )
    assert sum(1 for path in runtime.ports_root.glob("*/status.json")) == 1
    proxy_pids = _wait_for(
        lambda: _owned_proxy_pids(runtime, sandbox),
        "one msb ssh serve proxy",
    )
    assert len(proxy_pids) == 1, proxy_pids
    proxy_pid = proxy_pids[0]  # type: ignore[index]
    _remember_process(runtime, proxy_pid)

    os.kill(ssh_pid, signal.SIGTERM)
    _wait_process_gone(ssh_pid, ssh_identity)

    def reconnected_status():
        try:
            observed = json.loads((state_dir / "status.json").read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        replacement = observed.get("ssh", {}).get("pid")
        if observed.get("state") != "active" or not isinstance(replacement, int):
            return None
        if replacement == ssh_pid or _process_identity(replacement) is None:
            return None
        return observed

    reconnected = _wait_for(reconnected_status, "one replacement SSH child")
    replacement_ssh = reconnected["ssh"]["pid"]  # type: ignore[index]
    replacement_ssh_identity = _remember_process(runtime, replacement_ssh)
    reconnected_proxy_pids = _wait_for(
        lambda: _owned_proxy_pids(runtime, sandbox),
        "replacement msb ssh serve proxy",
    )
    assert len(reconnected_proxy_pids) == 1, reconnected_proxy_pids
    reconnected_proxy = reconnected_proxy_pids[0]  # type: ignore[index]
    reconnected_proxy_identity = _remember_process(runtime, reconnected_proxy)
    assert _process_identity(helper_pid) == helper_identity
    _wait_for(lambda: _http_works(first_port), "first mapping after SSH reconnect")
    _wait_for(lambda: _http_works(second_port), "second mapping after SSH reconnect")

    _require_success(_cli(runtime, "stop", sandbox), "stop the sandbox")

    def waiting_listing():
        listing = _ports_json(runtime, sandbox)
        if len(listing) == 2 and {item.get("state") for item in listing} == {"waiting"}:
            return listing
        return None

    waiting = _wait_for(waiting_listing, "sticky mappings to enter waiting")
    assert _all_listeners_bindable(waiting)  # type: ignore[arg-type]
    waiting_status = json.loads((state_dir / "status.json").read_text())
    _wait_process_gone(helper_pid, helper_identity)
    _wait_process_gone(replacement_ssh, replacement_ssh_identity)
    _wait_process_gone(reconnected_proxy, reconnected_proxy_identity)
    assert waiting_status["helper"]["pid"] is None
    assert waiting_status["ssh"]["pid"] is None
    assert not (state_dir / "helper.pid").exists()
    assert _owned_proxy_pids(runtime, sandbox) == ()

    replacement_port = _free_ipv4_port()
    busy_retained_port = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    busy_retained_port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    busy_retained_port.bind(("127.0.0.1", first_port))
    busy_retained_port.listen()
    try:
        _require_success(
            _cli(
                runtime,
                "ports",
                sandbox,
                "--publish",
                f"{replacement_port}:8080/tcp4",
            ),
            "publish a replacement while stopped",
        )
        _require_success(
            _cli(
                runtime,
                "ports",
                sandbox,
                "--unpublish",
                f"{first_port}:8080/tcp",
            ),
            "remove the busy retained mapping while stopped",
        )
        stopped_replacement = _ports_json(runtime, sandbox)
        assert len(stopped_replacement) == 2
        assert {item.get("state") for item in stopped_replacement} == {"waiting"}
        assert int(_mapping_for(stopped_replacement, 8080)["host_port"]) == replacement_port
        assert not (state_dir / "helper.pid").exists()
        assert json.loads((state_dir / "status.json").read_text())["helper"]["pid"] is None
        assert _owned_proxy_pids(runtime, sandbox) == ()

        _require_success(
            _cli(runtime, "--name", sandbox, "/bin/true"),
            "restart the same sandbox through managed reuse",
        )
        restored = _wait_for(
            lambda: _active_listing(runtime, sandbox, 2),
            "the replacement exact ports to restore",
        )
    finally:
        busy_retained_port.close()

    assert int(_mapping_for(restored, 8080)["host_port"]) == replacement_port  # type: ignore[arg-type]
    assert int(_mapping_for(restored, 8081)["host_port"]) == second_port  # type: ignore[arg-type]
    _, _, restored_status = _owner_state(runtime)
    restored_helper = restored_status["helper"]["pid"]
    assert isinstance(restored_helper, int) and restored_helper != helper_pid
    _remember_process(runtime, restored_helper)
    restored_ssh = restored_status["ssh"]["pid"]
    assert isinstance(restored_ssh, int)
    _remember_process(runtime, restored_ssh)
    restored_proxy_pids = _wait_for(
        lambda: _owned_proxy_pids(runtime, sandbox),
        "a new msb ssh serve proxy after managed reuse",
    )
    assert len(restored_proxy_pids) == 1, restored_proxy_pids
    assert restored_proxy_pids[0] != proxy_pid  # type: ignore[index]
    _remember_process(runtime, restored_proxy_pids[0])  # type: ignore[index]
    _start_guest_http(runtime, sandbox)
    _wait_for(lambda: _http_works(replacement_port), "HTTP 200 after sandbox restart")
    _wait_for(lambda: _http_works(second_port), "second HTTP 200 after restart")

    _require_success(
        _cli(
            runtime,
            "ports",
            sandbox,
            "--unpublish",
            f"{second_port}:8081/tcp4",
        ),
        "unpublish one mapping",
    )
    remaining = _wait_for(
        lambda: _active_listing(runtime, sandbox, 1),
        "the replacement mapping to remain active",
    )
    assert int(_mapping_for(remaining, 8080)["host_port"]) == replacement_port  # type: ignore[arg-type]
    _wait_for(lambda: _http_works(replacement_port), "HTTP after partial unpublish")
    assert _listener_is_bindable("127.0.0.1", second_port)

    current_status = json.loads((state_dir / "status.json").read_text())
    final_helper = current_status["helper"]["pid"]
    assert final_helper == restored_helper
    final_helper_identity = runtime.owned_processes[restored_helper]
    _require_success(
        _cli(
            runtime,
            "ports",
            sandbox,
            "--unpublish",
            f"{replacement_port}:8080/tcp4",
        ),
        "unpublish the last mapping",
    )
    _wait_process_gone(final_helper, final_helper_identity)
    for artifact in ("desired.json", "status.json", "helper.pid"):
        assert not (state_dir / artifact).exists(), artifact
    assert _listener_is_bindable("127.0.0.1", replacement_port)

    _require_success(
        _cli(
            runtime,
            "ports",
            sandbox,
            "--publish",
            f"{replacement_port}:8080/tcp4",
        ),
        "republish before removal cleanup",
    )
    _wait_for(lambda: _http_works(replacement_port), "HTTP before sandbox removal")
    _, _, removal_status = _owner_state(runtime)
    removal_helper = removal_status["helper"]["pid"]
    removal_ssh = removal_status["ssh"]["pid"]
    assert isinstance(removal_helper, int) and isinstance(removal_ssh, int)
    removal_helper_identity = _remember_process(runtime, removal_helper)
    removal_ssh_identity = _remember_process(runtime, removal_ssh)

    _require_success(
        _cli(runtime, "rm", "--force", sandbox),
        "remove the sandbox with an active mapping",
    )
    _wait_for(lambda: sandbox not in _inventory(runtime), "sandbox removal")
    _wait_process_gone(removal_helper, removal_helper_identity)
    _wait_process_gone(removal_ssh, removal_ssh_identity)
    for artifact in ("desired.json", "status.json", "helper.pid"):
        assert not (state_dir / artifact).exists(), artifact
    assert _listener_is_bindable("127.0.0.1", replacement_port)
    runtime.owned_sandboxes.remove(sandbox)
