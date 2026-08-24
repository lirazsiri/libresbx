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
import sys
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
Owner = tuple[str, str, str]


@dataclass
class RealPortsRuntime:
    msb: Path
    sbx: Path
    image: str
    project: Path
    environment: dict[str, str]
    provider_log: Path
    owned_processes: dict[int, tuple[int, Owner]] = field(default_factory=dict)

    @property
    def state_root(self) -> Path:
        return Path(self.environment["XDG_STATE_HOME"])

    @property
    def ports_root(self) -> Path:
        return self.state_root / "libresbx" / "ports"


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


def _logged_json_lines(path: Path) -> list[object]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _provider_calls(runtime: RealPortsRuntime) -> list[list[str]]:
    calls = _logged_json_lines(runtime.provider_log)
    assert all(
        isinstance(call, list) and all(isinstance(item, str) for item in call)
        for call in calls
    ), calls
    return calls  # type: ignore[return-value]


def _created_owners(runtime: RealPortsRuntime) -> dict[str, Owner]:
    owners = {}
    for call in _provider_calls(runtime):
        if call[:1] != ["create"] or "--name" not in call:
            continue
        name_index = call.index("--name") + 1
        assert name_index < len(call), call
        labels = {}
        for index, argument in enumerate(call[:-1]):
            if argument == "--label":
                key, separator, value = call[index + 1].partition("=")
                assert separator, call
                labels[key] = value
        identity = labels.get("sbx.identity")
        creation = labels.get("sbx.creation")
        assert labels.get("sbx.managed") == "true", call
        assert identity is not None and re.fullmatch(r"[0-9a-f]{64}", identity), call
        assert creation is not None and re.fullmatch(r"[0-9a-f]{32}", creation), call
        exact_owner = (call[name_index], identity, creation)
        previous = owners.setdefault(exact_owner[0], exact_owner)
        assert previous == exact_owner, (previous, exact_owner)
    return owners


def _owner_identity(document: object) -> Owner | None:
    if not isinstance(document, dict):
        return None
    owner = document.get("owner")
    if not isinstance(owner, dict):
        return None
    values = tuple(owner.get(name) for name in ("sandbox", "identity", "creation"))
    if not all(isinstance(value, str) for value in values):
        return None
    return values  # type: ignore[return-value]


def _inspect_owner(runtime: RealPortsRuntime, sandbox: str) -> Owner | None:
    result = _run(
        (runtime.msb, "inspect", "--format", "json", sandbox),
        cwd=runtime.project,
        environment=runtime.environment,
        timeout=120,
    )
    if result.returncode != 0:
        return None
    document = json.loads(result.stdout)
    if not isinstance(document, dict):
        return None
    config = document.get("active_config") or document.get("config")
    if not isinstance(config, dict):
        return None
    labels = config.get("labels")
    if not isinstance(labels, dict) or labels.get("sbx.managed") != "true":
        return None
    values = (sandbox, labels.get("sbx.identity"), labels.get("sbx.creation"))
    if not all(isinstance(value, str) for value in values):
        return None
    return values  # type: ignore[return-value]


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


def _fixture_helper_pids(runtime: RealPortsRuntime) -> tuple[int, ...]:
    matches = []
    root = str(runtime.ports_root)
    for process in Path("/proc").glob("[0-9]*"):
        pid = int(process.name)
        argv = _process_argv(pid)
        if "libresbx.port_forward_helper" in argv and any(
            token == root or token.startswith(root + os.sep) for token in argv
        ):
            matches.append(pid)
    return tuple(sorted(matches))


def _assert_no_forwarding_runtime(runtime: RealPortsRuntime, sandbox: str) -> None:
    assert not tuple(runtime.ports_root.glob("*/desired.json"))
    assert not tuple(runtime.ports_root.glob("*/status.json"))
    assert not tuple(runtime.ports_root.glob("*/helper.pid"))
    assert _fixture_helper_pids(runtime) == ()
    assert _owned_proxy_pids(runtime, sandbox) == ()


def _remember_process(runtime: RealPortsRuntime, pid: int, owner: Owner) -> int:
    assert owner in _created_owners(runtime).values()
    identity = _process_identity(pid)
    assert identity is not None, f"owned process disappeared before recording: {pid}"
    record = (identity, owner)
    previous = runtime.owned_processes.setdefault(pid, record)
    assert previous == record, f"owned PID was reused during the proof: {pid}"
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


def _cleanup_command(
    runtime: RealPortsRuntime,
    argv: tuple[str | os.PathLike[str], ...],
    operation: str,
) -> str | None:
    try:
        result = _run(
            argv,
            cwd=runtime.project,
            environment=runtime.environment,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{operation} raised: {error}"
    if result.returncode != 0:
        return (
            f"{operation} failed: exit={result.returncode}, "
            f"stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
    return None


def _cleanup(runtime: RealPortsRuntime) -> None:
    failures: list[str] = []
    try:
        owners = _created_owners(runtime)
    except (OSError, json.JSONDecodeError, AssertionError) as error:
        owners = {}
        failures.append(f"read fixture provider log failed: {error}")

    for status_path in runtime.ports_root.glob("*/status.json"):
        try:
            status = json.loads(status_path.read_text())
            owner = _owner_identity(status)
            if owner not in owners.values():
                continue
            helper_pid = status.get("helper", {}).get("pid")
            if isinstance(helper_pid, int):
                _remember_process(runtime, helper_pid, owner)
        except (OSError, json.JSONDecodeError, AssertionError) as error:
            failures.append(f"read forwarding cleanup state {status_path}: {error}")

    for name, expected_owner in sorted(owners.items()):
        try:
            current_owner = _inspect_owner(runtime, name)
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            failures.append(f"inspect fixture sandbox {name} failed: {error}")
            continue
        if current_owner != expected_owner:
            continue
        primary = _cleanup_command(
            runtime,
            (runtime.sbx, "rm", "--force", name),
            f"LibreSBX cleanup for {name}",
        )
        if primary is None:
            continue
        failures.append(primary)
        fallback = _cleanup_command(
            runtime,
            (runtime.msb, "rm", "--force", "--quiet", name),
            f"direct cleanup for {name}",
        )
        if fallback is not None:
            failures.append(fallback)

    for pid, (identity, owner) in tuple(runtime.owned_processes.items()):
        if owner not in owners.values():
            failures.append(f"process {pid} has no exact fixture owner")
            continue
        try:
            observed_identity = _process_identity(pid)
        except AssertionError as error:
            failures.append(f"inspect owned process {pid}: {error}")
            continue
        if observed_identity != identity:
            continue
        try:
            argv = _process_argv(pid)
        except OSError as error:
            failures.append(f"inspect owned process arguments {pid}: {error}")
            continue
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

    for name, expected_owner in sorted(owners.items()):
        try:
            if _inspect_owner(runtime, name) == expected_owner:
                failures.append(f"owned sandbox remains: {name}")
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            failures.append(f"final fixture sandbox check {name} failed: {error}")
    for pid, (identity, _owner) in runtime.owned_processes.items():
        try:
            if _process_identity(pid) == identity:
                failures.append(
                    f"owned process remains: pid={pid} argv={_process_argv(pid)!r}"
                )
        except (OSError, AssertionError) as error:
            failures.append(f"final owned process check {pid} failed: {error}")
    try:
        shutil.rmtree(runtime.state_root)
    except FileNotFoundError:
        pass
    except OSError as error:
        failures.append(f"remove fixture forwarding root {runtime.state_root}: {error}")
    if runtime.state_root.exists():
        failures.append(f"fixture forwarding root remains: {runtime.state_root}")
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
    supplied_state_home = _required_directory("XDG_STATE_HOME")

    project = tmp_path / "project"
    home = tmp_path / "ports-home"
    config_home = tmp_path / "ports-config"
    cache_home = tmp_path / "ports-cache"
    state_home = supplied_state_home / tmp_path.name
    if state_home.exists():
        pytest.fail(f"fixture forwarding state must be fresh: {state_home}")
    state_home.mkdir(mode=0o700)
    provider_log = tmp_path / "provider-calls.jsonl"
    template = config_home / "libresbx" / "templates" / "ports-real"
    project.mkdir()
    home.mkdir()
    cache_home.mkdir()
    discovered_msb_path = home / ".local" / "bin" / "msb"
    discovered_msb_path.parent.mkdir(parents=True)
    discovered_msb_path.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "arguments = sys.argv[1:]\n"
        "with open(os.environ['LIBRESBX_REAL_MSB_CALL_LOG'], 'a') as stream:\n"
        "    stream.write(json.dumps(arguments) + '\\n')\n"
        "executable = os.environ['LIBRESBX_REAL_MSB_EXACT']\n"
        "os.execv(executable, [executable, *arguments])\n"
    )
    discovered_msb_path.chmod(0o700)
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
            "LIBRESBX_REAL_MSB_CALL_LOG": str(provider_log),
            "LIBRESBX_REAL_MSB_EXACT": str(msb),
            "PATH": os.pathsep.join(
                (str(discovered_msb_path.parent), str(sbx.parent), "/usr/bin", "/bin")
            ),
            "PYTHONNOUSERSITE": "1",
        }
    )
    environment.pop("PYTHONPATH", None)
    discovered_msb = shutil.which("msb", path=environment["PATH"])
    if discovered_msb is None or Path(discovered_msb) != discovered_msb_path:
        pytest.fail(
            "installed candidate would not discover the fixture-owned exact-msb "
            f"observation shim for {MSB_EXECUTABLE}: "
            f"PATH resolved {discovered_msb!r}"
        )

    _require_success(
        _run((msb, "doctor"), cwd=project, environment=environment, timeout=120),
        "Microsandbox doctor preflight",
    )
    runtime = RealPortsRuntime(
        msb,
        sbx,
        image,
        project,
        environment,
        provider_log,
    )
    initial_sandboxes = _inventory(runtime)
    if initial_sandboxes:
        pytest.fail(
            "real ports proof requires an empty isolated Microsandbox home: "
            f"{sorted(initial_sandboxes)}"
        )
    _require_success(
        _run((sbx, "ports", "--help"), cwd=project, environment=environment),
        "installed sbx ports preflight",
    )

    try:
        yield runtime
    finally:
        _cleanup(runtime)


def _cli(
    runtime: RealPortsRuntime,
    *arguments: str,
    timeout: float = COMMAND_TIMEOUT,
    cwd: Path | None = None,
):
    return _run(
        (runtime.sbx, *arguments),
        cwd=runtime.project if cwd is None else cwd,
        environment=runtime.environment,
        timeout=timeout,
    )


def _ports_json(
    runtime: RealPortsRuntime, sandbox: str, *, cwd: Path | None = None
) -> list[dict[str, object]]:
    document = _json_result(
        _cli(runtime, "ports", sandbox, "--json", cwd=cwd),
        "installed sbx ports listing",
    )
    assert isinstance(document, list), document
    assert all(isinstance(item, dict) for item in document), document
    return document


def _create_sandbox(runtime: RealPortsRuntime, cwd: Path, operation: str) -> str:
    before = _created_owners(runtime)
    created = _require_success(
        _cli(
            runtime,
            "--no-docker",
            "--template",
            "ports-real",
            "--new",
            "/bin/true",
            cwd=cwd,
        ),
        operation,
    )
    current = _created_owners(runtime)
    new_names = current.keys() - before.keys()
    assert len(new_names) == 1, (created.stderr, current)
    sandbox = new_names.pop()
    assert _inspect_owner(runtime, sandbox) == current[sandbox]
    return sandbox


def _owner_state(runtime: RealPortsRuntime) -> tuple[Path, dict, dict]:
    desired_paths = tuple(runtime.ports_root.glob("*/desired.json"))
    assert len(desired_paths) == 1, desired_paths
    directory = desired_paths[0].parent
    desired = json.loads(desired_paths[0].read_text())
    status = json.loads((directory / "status.json").read_text())
    owner = _owner_identity(desired)
    assert owner in _created_owners(runtime).values()
    assert _owner_identity(status) == owner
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


def _listing_in_state(
    runtime: RealPortsRuntime, sandbox: str, count: int, state: str
):
    listing = _ports_json(runtime, sandbox)
    if len(listing) != count or {item.get("state") for item in listing} != {state}:
        return None
    return listing


def test_cleanup_uses_exact_owners_and_continues_after_removal_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_home = tmp_path / "state"
    state_directory = state_home / "libresbx" / "ports" / "owned"
    state_directory.mkdir(parents=True)
    owner_one = ("one", "a" * 64, "1" * 32)
    owner_two = ("two", "b" * 64, "2" * 32)
    owner_three = ("three", "c" * 64, "3" * 32)
    expected = {owner[0]: owner for owner in (owner_one, owner_two, owner_three)}
    replacement_one = ("one", owner_one[1], "f" * 32)
    provider_log = tmp_path / "calls.jsonl"

    def create_call(owner: Owner) -> list[str]:
        return [
            "create",
            "--name",
            owner[0],
            "--label",
            "sbx.managed=true",
            "--label",
            f"sbx.identity={owner[1]}",
            "--label",
            f"sbx.creation={owner[2]}",
            "example.invalid/image:exact",
        ]

    provider_log.write_text(
        "".join(f"{json.dumps(create_call(owner))}\n" for owner in expected.values())
    )
    (state_directory / "status.json").write_text(
        json.dumps(
            {
                "owner": dict(zip(("sandbox", "identity", "creation"), owner_two)),
                "helper": {"pid": 4242},
            }
        )
    )
    (state_home / "libresbx" / "provider.key").write_text("fixture-key")
    (state_directory / "desired.lock").touch()
    replacement_state = state_directory.parent / "same-name-replacement"
    replacement_state.mkdir()
    (replacement_state / "status.json").write_text(
        json.dumps(
            {
                "owner": dict(
                    zip(("sandbox", "identity", "creation"), replacement_one)
                ),
                "helper": {"pid": 4343},
            }
        )
    )
    runtime = RealPortsRuntime(
        Path("/exact/msb"),
        Path("/installed/sbx"),
        "example.invalid/image:exact",
        tmp_path,
        {"XDG_STATE_HOME": str(state_home)},
        provider_log,
    )
    calls: list[tuple[str, ...]] = []
    removed: set[str] = set()
    unlogged = ("unlogged", "d" * 64, "4" * 32)
    current = {**expected, "one": replacement_one, "unlogged": unlogged}
    inspected: list[str] = []

    def fake_inspect(_runtime, name):
        inspected.append(name)
        return None if name in removed else current[name]

    monkeypatch.setattr(sys.modules[__name__], "_inspect_owner", fake_inspect)

    def fake_run(argv, **_kwargs):
        rendered = tuple(os.fspath(item) for item in argv)
        calls.append(rendered)
        if rendered[:2] == ("/installed/sbx", "rm") and rendered[-1] == "two":
            raise subprocess.TimeoutExpired(rendered, 180)
        if rendered[:2] == ("/exact/msb", "rm") and rendered[-1] == "two":
            return subprocess.CompletedProcess(rendered, 7, "", "fallback failed")
        if rendered[:2] == ("/installed/sbx", "rm") and rendered[-1] == "three":
            raise OSError("primary unavailable")
        removed.add(rendered[-1])
        return subprocess.CompletedProcess(rendered, 0, "", "")

    monkeypatch.setattr(sys.modules[__name__], "_run", fake_run)
    process_alive = True
    process_cleanup: list[tuple[int, int]] = []

    def fake_process_identity(_pid):
        return 99 if process_alive else None

    def fake_wait_process_gone(pid, identity):
        nonlocal process_alive
        process_cleanup.append((pid, identity))
        process_alive = False

    monkeypatch.setattr(sys.modules[__name__], "_process_identity", fake_process_identity)
    monkeypatch.setattr(
        sys.modules[__name__],
        "_process_argv",
        lambda _pid: ("python", "-m", "libresbx.port_forward_helper"),
    )
    monkeypatch.setattr(sys.modules[__name__], "_wait_process_gone", fake_wait_process_gone)

    with pytest.raises(AssertionError) as captured:
        _cleanup(runtime)

    assert "timed out" in str(captured.value)
    assert "fallback failed" in str(captured.value)
    assert "primary unavailable" in str(captured.value)
    assert "owned sandbox remains: two" in str(captured.value)
    assert calls == [
        ("/installed/sbx", "rm", "--force", "three"),
        ("/exact/msb", "rm", "--force", "--quiet", "three"),
        ("/installed/sbx", "rm", "--force", "two"),
        ("/exact/msb", "rm", "--force", "--quiet", "two"),
    ]
    assert "unlogged" not in inspected
    assert current["one"] == replacement_one
    assert current["unlogged"] == unlogged
    assert process_cleanup == [(4242, 99)]
    assert not state_home.exists()


def test_installed_ports_publish_reconnect_stickiness_and_cleanup(
    real_ports_runtime: RealPortsRuntime,
) -> None:
    runtime = real_ports_runtime
    never_project = runtime.project.parent / "never-mapped-project"
    never_project.mkdir()
    never_calls_start = len(_provider_calls(runtime))
    never_sandbox = _create_sandbox(
        runtime,
        never_project,
        "create a sandbox that never receives a mapping",
    )
    _assert_no_forwarding_runtime(runtime, never_sandbox)
    assert _ports_json(runtime, never_sandbox, cwd=never_project) == []
    _assert_no_forwarding_runtime(runtime, never_sandbox)
    _require_success(
        _cli(runtime, "stop", never_sandbox, cwd=never_project),
        "stop the never-mapped sandbox",
    )
    _assert_no_forwarding_runtime(runtime, never_sandbox)
    _require_success(
        _cli(runtime, "rm", "--force", never_sandbox, cwd=never_project),
        "remove the never-mapped sandbox",
    )
    assert never_sandbox not in _inventory(runtime)
    _assert_no_forwarding_runtime(runtime, never_sandbox)
    never_calls = _provider_calls(runtime)[never_calls_start:]
    assert never_calls
    assert not [call for call in never_calls if call[:1] == ["ssh"]]

    sandbox = _create_sandbox(
        runtime,
        runtime.project,
        "create the managed sandbox with an explicit image",
    )

    _start_guest_http(runtime, sandbox)
    first_publish = _require_success(
        _cli(runtime, "ports", sandbox, "--publish", "8080"),
        "publish an ephemeral default TCP mapping",
    )
    assert "active" in first_publish.stdout
    first_listing = _listing_in_state(runtime, sandbox, 1, "active")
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
    mappings = _listing_in_state(runtime, sandbox, 2, "active")
    assert mappings is not None
    assert int(_mapping_for(mappings, 8080)["host_port"]) == first_port
    assert int(_mapping_for(mappings, 8081)["host_port"]) == second_port
    _wait_for(lambda: _http_works(first_port), "HTTP 200 through retained mapping")
    _wait_for(lambda: _http_works(second_port), "HTTP 200 through second mapping")

    state_dir, desired, status = _owner_state(runtime)
    assert desired["owner"]["sandbox"] == sandbox
    owner = _owner_identity(desired)
    assert owner is not None
    helper_pid = status["helper"]["pid"]
    ssh_pid = status["ssh"]["pid"]
    assert isinstance(helper_pid, int) and isinstance(ssh_pid, int)
    helper_identity = _remember_process(runtime, helper_pid, owner)
    ssh_identity = _remember_process(runtime, ssh_pid, owner)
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
    _remember_process(runtime, proxy_pid, owner)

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
    replacement_ssh_identity = _remember_process(runtime, replacement_ssh, owner)
    reconnected_proxy_pids = _wait_for(
        lambda: _owned_proxy_pids(runtime, sandbox),
        "replacement msb ssh serve proxy",
    )
    assert len(reconnected_proxy_pids) == 1, reconnected_proxy_pids
    reconnected_proxy = reconnected_proxy_pids[0]  # type: ignore[index]
    reconnected_proxy_identity = _remember_process(runtime, reconnected_proxy, owner)
    assert _process_identity(helper_pid) == helper_identity
    _wait_for(lambda: _http_works(first_port), "first mapping after SSH reconnect")
    _wait_for(lambda: _http_works(second_port), "second mapping after SSH reconnect")

    _require_success(_cli(runtime, "stop", sandbox), "stop the sandbox")

    waiting = _wait_for(
        lambda: _listing_in_state(runtime, sandbox, 2, "waiting"),
        "sticky mappings to enter waiting",
    )
    assert _all_listeners_bindable(waiting)  # type: ignore[arg-type]
    waiting_status = json.loads((state_dir / "status.json").read_text())
    _wait_process_gone(helper_pid, helper_identity)
    _wait_process_gone(replacement_ssh, replacement_ssh_identity)
    _wait_process_gone(reconnected_proxy, reconnected_proxy_identity)
    assert waiting_status["helper"]["pid"] is None
    assert waiting_status["ssh"]["pid"] is None
    assert not (state_dir / "helper.pid").exists()
    assert _owned_proxy_pids(runtime, sandbox) == ()

    busy_retained_port = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    busy_retained_port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    busy_retained_port.bind(("127.0.0.1", first_port))
    busy_retained_port.listen()
    try:
        _require_success(
            _cli(runtime, "--name", sandbox, "/bin/true"),
            "reuse the sandbox with an occupied retained port",
        )

        conflicted = _wait_for(
            lambda: _listing_in_state(runtime, sandbox, 2, "conflict"),
            "the retained exact mapping to report conflict",
        )
        assert int(_mapping_for(conflicted, 8080)["host_port"]) == first_port  # type: ignore[arg-type]
        assert int(_mapping_for(conflicted, 8081)["host_port"]) == second_port  # type: ignore[arg-type]
        _, conflict_desired, conflict_status = _owner_state(runtime)
        assert {
            mapping["listeners"][0]["port"]
            for mapping in conflict_desired["mappings"]
        } == {first_port, second_port}
        conflict_helper = conflict_status["helper"]["pid"]
        assert isinstance(conflict_helper, int) and conflict_helper != helper_pid
        conflict_helper_identity = _remember_process(runtime, conflict_helper, owner)
        assert conflict_status["ssh"]["pid"] is None
        assert _owned_proxy_pids(runtime, sandbox) == ()
        _start_guest_http(runtime, sandbox)
    finally:
        busy_retained_port.close()

    def endpoints_recovered_without_invocation():
        assert _process_identity(conflict_helper) == conflict_helper_identity
        return _http_works(first_port) and _http_works(second_port)

    _wait_for(
        endpoints_recovered_without_invocation,
        "automatic HTTP recovery without another LibreSBX invocation",
    )
    exact_recovery = _wait_for(
        lambda: _listing_in_state(runtime, sandbox, 2, "active"),
        "active listing after raw endpoint recovery",
    )
    assert int(_mapping_for(exact_recovery, 8080)["host_port"]) == first_port  # type: ignore[arg-type]
    assert int(_mapping_for(exact_recovery, 8081)["host_port"]) == second_port  # type: ignore[arg-type]
    _, _, exact_status = _owner_state(runtime)
    exact_ssh = exact_status["ssh"]["pid"]
    assert isinstance(exact_ssh, int)
    exact_ssh_identity = _remember_process(runtime, exact_ssh, owner)
    exact_proxy_pids = _wait_for(
        lambda: _owned_proxy_pids(runtime, sandbox),
        "the exact-port recovery proxy",
    )
    assert len(exact_proxy_pids) == 1, exact_proxy_pids
    exact_proxy = exact_proxy_pids[0]  # type: ignore[index]
    exact_proxy_identity = _remember_process(runtime, exact_proxy, owner)

    _require_success(
        _cli(runtime, "stop", sandbox),
        "stop before replacing a retained mapping",
    )
    stopped_again = _wait_for(
        lambda: _listing_in_state(runtime, sandbox, 2, "waiting"),
        "replacement mappings to enter waiting",
    )
    assert _all_listeners_bindable(stopped_again)  # type: ignore[arg-type]
    _wait_process_gone(conflict_helper, conflict_helper_identity)
    _wait_process_gone(exact_ssh, exact_ssh_identity)
    _wait_process_gone(exact_proxy, exact_proxy_identity)
    assert not (state_dir / "helper.pid").exists()
    assert _owned_proxy_pids(runtime, sandbox) == ()

    replacement_port = _free_ipv4_port()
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
        "remove the retained mapping while stopped",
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
        lambda: _listing_in_state(runtime, sandbox, 2, "active"),
        "the replacement exact ports to restore",
    )

    assert int(_mapping_for(restored, 8080)["host_port"]) == replacement_port  # type: ignore[arg-type]
    assert int(_mapping_for(restored, 8081)["host_port"]) == second_port  # type: ignore[arg-type]
    _, _, restored_status = _owner_state(runtime)
    restored_helper = restored_status["helper"]["pid"]
    assert isinstance(restored_helper, int) and restored_helper != helper_pid
    _remember_process(runtime, restored_helper, owner)
    restored_ssh = restored_status["ssh"]["pid"]
    assert isinstance(restored_ssh, int)
    _remember_process(runtime, restored_ssh, owner)
    restored_proxy_pids = _wait_for(
        lambda: _owned_proxy_pids(runtime, sandbox),
        "a new msb ssh serve proxy after managed reuse",
    )
    assert len(restored_proxy_pids) == 1, restored_proxy_pids
    assert restored_proxy_pids[0] != proxy_pid  # type: ignore[index]
    _remember_process(runtime, restored_proxy_pids[0], owner)  # type: ignore[index]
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
        lambda: _listing_in_state(runtime, sandbox, 1, "active"),
        "the replacement mapping to remain active",
    )
    assert int(_mapping_for(remaining, 8080)["host_port"]) == replacement_port  # type: ignore[arg-type]
    _wait_for(lambda: _http_works(replacement_port), "HTTP after partial unpublish")
    assert _listener_is_bindable("127.0.0.1", second_port)

    current_status = json.loads((state_dir / "status.json").read_text())
    final_helper = current_status["helper"]["pid"]
    assert final_helper == restored_helper
    final_helper_identity = runtime.owned_processes[restored_helper][0]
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
    removal_helper_identity = _remember_process(runtime, removal_helper, owner)
    removal_ssh_identity = _remember_process(runtime, removal_ssh, owner)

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
