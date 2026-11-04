"""Explicit opt-in proof for real detachable Microsandbox terminal sessions.

The prerequisite contract is intentionally testable without Microsandbox.  The
end-to-end proof never installs, starts, downloads, or prepares a prerequisite:
operators must provide an existing runtime home and a Linux x86-64 image.  The
governing scenario requires an image without PATH-visible dtach so it can prove
that LibreSBX injects and executes the packaged fallback.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Mapping, NoReturn

import pytest

from libresbx.local_sessions import GUEST_DTACH_EXECUTABLE


REAL_MODE = "LIBRESBX_REAL_DETACHABLE_SESSIONS"
MSB_EXECUTABLE = "LIBRESBX_TEST_MSB"
MSB_HOME = "LIBRESBX_TEST_MSB_HOME"
MSB_IMAGE = "LIBRESBX_TEST_MSB_IMAGE"
WAIT_SECONDS = 300.0
INITIAL_SIZE = (29, 87)
RESIZED_SIZE = (43, 119)
_CONTROLLED_RUNTIME_INPUTS = (
    REAL_MODE,
    MSB_EXECUTABLE,
    MSB_HOME,
    MSB_IMAGE,
)


def _fail(message: str) -> NoReturn:
    pytest.fail(message)


def _required_resolved_path(
    variable: str,
    *,
    directory: bool,
    environment: Mapping[str, str],
) -> Path:
    raw = environment.get(variable)
    if not raw:
        purpose = (
            "an isolated, pre-created Microsandbox test home"
            if directory
            else "the real Microsandbox executable"
        )
        _fail(f"{variable} is required when {REAL_MODE}=1; set it to {purpose}")
    path = Path(raw)
    if not path.is_absolute():
        _fail(f"{variable} must be an absolute path: {raw!r}")
    try:
        resolved = path.resolve(strict=True)
        observed = path.stat()
    except OSError as error:
        _fail(f"{variable} is unavailable: {raw!r}: {error}")
    if resolved != path:
        _fail(f"{variable} must already be resolved: {path} -> {resolved}")
    expected = (
        stat.S_ISDIR(observed.st_mode)
        if directory
        else stat.S_ISREG(observed.st_mode)
    )
    if not expected:
        kind = "directory" if directory else "regular file"
        _fail(f"{variable} must name a {kind}: {path}")
    if not directory and not os.access(path, os.X_OK):
        _fail(f"{variable} must name an executable regular file: {path}")
    return path


def _runtime_inputs(
    environment: Mapping[str, str] | None = None,
) -> tuple[Path, Path, str, Path]:
    values = os.environ if environment is None else environment
    if values.get(REAL_MODE) != "1":
        pytest.skip(f"set {REAL_MODE}=1 to run the real session proof")
    msb = _required_resolved_path(
        MSB_EXECUTABLE,
        directory=False,
        environment=values,
    )
    msb_home = _required_resolved_path(
        MSB_HOME,
        directory=True,
        environment=values,
    )
    image = values.get(MSB_IMAGE)
    if image is None or not image.strip():
        _fail(
            f"{MSB_IMAGE} is required when {REAL_MODE}=1; set it to an existing "
            "Linux x86-64 image without PATH-visible dtach (the test does not "
            "install or provision guest packages)"
        )
    if image != image.strip() or "\0" in image:
        _fail(f"{MSB_IMAGE} must be a nonempty normalized image reference")
    tmux_raw = shutil.which("tmux", path=values.get("PATH"))
    if tmux_raw is None:
        _fail(
            "tmux is required on the host for nested-terminal transparency; "
            "install it before opting into the real session proof"
        )
    tmux = Path(tmux_raw).resolve(strict=True)
    if not tmux.is_absolute() or not tmux.is_file() or not os.access(tmux, os.X_OK):
        _fail(f"host tmux must resolve to an executable regular file: {tmux}")
    return msb, msb_home, image, tmux


@pytest.fixture
def isolated_real_root(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, Path]:
    """Private scenario state plus an independently short tmux socket root."""

    root = tmp_path_factory.mktemp("lbx-real")
    tmux_root = Path(tempfile.mkdtemp(prefix="lbxt-", dir="/tmp"))
    root.chmod(0o700)
    tmux_root.chmod(0o700)
    _isolated_directories(root, tmux_root=tmux_root)
    try:
        yield root, tmux_root
    finally:
        shutil.rmtree(root)
        shutil.rmtree(tmux_root)
        assert not root.exists()
        assert not tmux_root.exists()


def _isolated_directories(
    root: Path,
    *,
    tmux_root: Path | None = None,
) -> dict[str, Path]:
    directories = {
        "HOME": root / "home",
        "XDG_CONFIG_HOME": root / "xdg-config",
        "XDG_STATE_HOME": root / "xdg-state",
        "XDG_CACHE_HOME": root / "xdg-cache",
        "XDG_DATA_HOME": root / "xdg-data",
        "TMPDIR": root / "tmp",
        "TMUX_TMPDIR": tmux_root if tmux_root is not None else root / "tmux",
    }
    for path in directories.values():
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(0o700)
    return directories


def _isolated_environment(
    root: Path,
    *,
    controlled: Mapping[str, str],
    tmux_root: Path | None = None,
) -> dict[str, str]:
    directories = _isolated_directories(root, tmux_root=tmux_root)
    environment = {
        name: controlled[name]
        for name in _CONTROLLED_RUNTIME_INPUTS
        if name in controlled
    }
    source_root = Path(__file__).resolve().parents[1] / "src"
    environment.update(
        {
            **{name: str(path) for name, path in directories.items()},
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(source_root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_COUNT": "0",
            "GIT_CEILING_DIRECTORIES": str(root),
            "GIT_DISCOVERY_ACROSS_FILESYSTEM": "0",
        }
    )
    return environment


def _tree_snapshot(root: Path) -> dict[str, tuple[int, bytes | None]]:
    return {
        str(path.relative_to(root)): (
            stat.S_IMODE(path.lstat().st_mode),
            path.read_bytes() if path.is_file() else None,
        )
        for path in sorted(root.rglob("*"))
    }


def test_real_session_prerequisites_fail_before_runtime_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep every actionable opt-in failure path runnable on ordinary CI."""

    monkeypatch.setenv(REAL_MODE, "1")
    for variable in (MSB_EXECUTABLE, MSB_HOME, MSB_IMAGE):
        monkeypatch.delenv(variable, raising=False)

    with pytest.raises(pytest.fail.Exception, match=MSB_EXECUTABLE):
        _runtime_inputs()
    monkeypatch.setenv(MSB_EXECUTABLE, "relative/msb")
    with pytest.raises(pytest.fail.Exception, match="must be an absolute path"):
        _runtime_inputs()

    msb = tmp_path / "msb"
    msb.write_text("#!/bin/sh\nexit 0\n")
    msb.chmod(0o700)
    monkeypatch.setenv(MSB_EXECUTABLE, str(msb))
    with pytest.raises(pytest.fail.Exception, match=MSB_HOME):
        _runtime_inputs()
    monkeypatch.setenv(MSB_HOME, "relative/msb-home")
    with pytest.raises(pytest.fail.Exception, match="must be an absolute path"):
        _runtime_inputs()

    msb_home = tmp_path / "isolated-msb-home"
    msb_home.mkdir()
    monkeypatch.setenv(MSB_HOME, str(msb_home))
    with pytest.raises(pytest.fail.Exception, match="without PATH-visible dtach"):
        _runtime_inputs()
    monkeypatch.setenv(MSB_IMAGE, " image-without-dtach ")
    with pytest.raises(pytest.fail.Exception, match="normalized image reference"):
        _runtime_inputs()

    monkeypatch.setenv(MSB_IMAGE, "fixture/image-without-dtach:1")
    monkeypatch.setattr(shutil, "which", lambda _name, **_kwargs: None)
    with pytest.raises(
        pytest.fail.Exception, match="tmux is required on the host"
    ):
        _runtime_inputs()


def test_trusted_caller_path_resolves_absolute_tmux_for_invocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caller_bin = tmp_path / "caller-bin"
    caller_bin.mkdir()
    tmux = caller_bin / "tmux"
    tmux.write_text("#!/bin/sh\nexit 0\n")
    tmux.chmod(0o700)
    msb = tmp_path / "msb"
    msb.write_text("#!/bin/sh\nexit 0\n")
    msb.chmod(0o700)
    msb_home = tmp_path / "msb-home"
    msb_home.mkdir()
    caller_environment = {
        REAL_MODE: "1",
        MSB_EXECUTABLE: str(msb),
        MSB_HOME: str(msb_home),
        MSB_IMAGE: "fixture/image-without-dtach:1",
        "PATH": str(caller_bin),
    }

    resolved_msb, resolved_home, image, resolved_tmux = _runtime_inputs(
        caller_environment
    )
    assert (resolved_msb, resolved_home, image, resolved_tmux) == (
        msb,
        msb_home,
        "fixture/image-without-dtach:1",
        tmux,
    )

    short_tmux = Path(tempfile.mkdtemp(prefix="lbxt-caller-", dir="/tmp"))
    short_tmux.chmod(0o700)
    isolated = _isolated_environment(
        tmp_path / "isolated",
        controlled=caller_environment,
        tmux_root=short_tmux,
    )
    calls: list[tuple[str, ...]] = []

    def fake_run(
        argv: list[str] | tuple[str, ...],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        arguments = tuple(argv)
        calls.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.setattr(sys.modules[__name__], "_run", fake_run)
    try:
        terminal = _HostTmux(
            resolved_tmux,
            cwd=tmp_path,
            environment=isolated,
        )
        terminal.run("display-message")

        assert calls == [
            (
                str(tmux),
                "-f",
                "/dev/null",
                "-L",
                terminal.socket,
                "display-message",
            )
        ]
        assert isolated["PATH"] == "/usr/bin:/bin"
    finally:
        shutil.rmtree(short_tmux)


def test_tmux_socket_root_stays_bounded_with_long_pytest_basetemp(
    tmp_path: Path,
) -> None:
    long_root = tmp_path
    for index in range(5):
        long_root /= f"pytest-basetemp-component-{index}-" + "x" * 40
    project = long_root / "project"
    private_tmp = long_root / "tmp"
    project.mkdir(parents=True)
    private_tmp.mkdir()
    short_tmux = Path(tempfile.mkdtemp(prefix="lbxt-regression-", dir="/tmp"))
    short_tmux.chmod(0o700)
    try:
        terminal = _HostTmux(
            Path("/fake/tmux"),
            cwd=project,
            environment={
                "TMPDIR": str(private_tmp),
                "TMUX_TMPDIR": str(short_tmux),
            },
        )
        assert len(os.fsencode(terminal.socket_path)) <= 107
        assert terminal.socket_path.is_relative_to(short_tmux)
        assert terminal.output_root.is_relative_to(private_tmp)
    finally:
        shutil.rmtree(short_tmux)


def test_tmux_rejects_overlong_socket_path_before_artifact_creation(
    tmp_path: Path,
) -> None:
    long_socket_root = tmp_path / ("socket-root-" + "x" * 90)
    output_root = tmp_path / "output"
    long_socket_root.mkdir()
    output_root.mkdir()
    before = _tree_snapshot(tmp_path)
    with pytest.raises(AssertionError, match="exceeds 107 bytes"):
        _HostTmux(
            Path("/fake/tmux"),
            cwd=tmp_path,
            environment={
                "TMPDIR": str(output_root),
                "TMUX_TMPDIR": str(long_socket_root),
            },
        )
    assert _tree_snapshot(tmp_path) == before


def test_tmux_wait_status_waits_for_delayed_dead_pane_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    terminal = object.__new__(_HostTmux)
    observations = iter(("status= signal=", "status=31 signal="))
    calls: list[str] = []

    monkeypatch.setattr(terminal, "wait_dead", lambda name: calls.append(name))
    monkeypatch.setattr(
        terminal,
        "run",
        lambda *_arguments: subprocess.CompletedProcess(
            (), 0, next(observations) + "\n", ""
        ),
    )

    assert terminal.wait_status("finished") == 31
    assert calls == ["finished"]


def test_governing_real_evidence_opt_in_selects_case_without_skip(
    tmp_path: Path,
) -> None:
    """Prove the documented opt-in runs, rather than skips, the real case."""

    environment = _isolated_environment(
        tmp_path / "meta-environment",
        controlled=os.environ,
    )
    environment[REAL_MODE] = "1"
    for variable in (MSB_EXECUTABLE, MSB_HOME, MSB_IMAGE):
        environment.pop(variable, None)
    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "pytest",
            f"{Path(__file__).resolve()}::"
            "test_real_microsandbox_two_detachable_sessions_end_to_end",
            "-q",
        ),
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    evidence = result.stdout + result.stderr
    assert result.returncode != 0, evidence
    assert MSB_EXECUTABLE in evidence
    assert "skipped" not in evidence.casefold(), evidence


def test_isolated_environment_ignores_ambient_config_and_state(
    isolated_real_root: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated_root, tmux_root = isolated_real_root
    ambient = tmp_path / "ambient"
    ambient_config = ambient / "config"
    ambient_state = ambient / "state"
    ambient_home = ambient / "home"
    dangerous_bind = ambient / "writable-bind"
    for path in (ambient_config, ambient_state, ambient_home, dangerous_bind):
        path.mkdir(parents=True)
    config = ambient_config / "libresbx" / "config"
    config.parent.mkdir()
    config.write_text(
        f"bind {dangerous_bind}\n"
        f"template {ambient / 'missing-dangerous-template'}\n"
    )
    state_sentinel = ambient_state / "must-not-change"
    state_sentinel.write_text("ambient state sentinel\n")
    ambient_values = {
        "HOME": str(ambient_home),
        "XDG_CONFIG_HOME": str(ambient_config),
        "XDG_STATE_HOME": str(ambient_state),
        "XDG_CACHE_HOME": str(ambient / "cache"),
        "XDG_DATA_HOME": str(ambient / "data"),
        "TMPDIR": str(ambient / "tmp"),
        "TMUX_TMPDIR": str(ambient / "tmux"),
        "GIT_CONFIG_GLOBAL": str(ambient / "gitconfig"),
        "SBX_DEFAULT_IMAGE": "ambient/dangerous-image",
        "SBX_TEMPLATE": str(ambient / "missing-dangerous-template"),
        "SBX_BIND": str(dangerous_bind),
        "LIBRESBX_CONFIG_HOME": str(ambient_config),
        "LIBRESBX_STATE_HOME": str(ambient_state),
        "LIBRESBX_REAL_TRANSPORT_LOG": str(ambient / "transport-log"),
        "MSB_HOME": str(ambient / "msb-home"),
    }
    controlled_inputs = {
        REAL_MODE: "1",
        MSB_EXECUTABLE: str(ambient / "controlled-msb"),
        MSB_HOME: str(ambient / "controlled-msb-home"),
        MSB_IMAGE: "controlled/image-without-dtach:1",
    }
    for name, value in ambient_values.items():
        monkeypatch.setenv(name, value)
    for name, value in controlled_inputs.items():
        monkeypatch.setenv(name, value)
    before = _tree_snapshot(ambient)

    environment = _isolated_environment(
        isolated_root,
        controlled=os.environ,
        tmux_root=tmux_root,
    )
    home = Path(environment["HOME"])
    fake_msb = home / ".local" / "bin" / "msb"
    fake_msb.parent.mkdir(parents=True)
    fake_msb.write_text("#!/bin/sh\nexit 0\n")
    fake_msb.chmod(0o700)
    project = isolated_root / "project"
    project.mkdir()

    exported = _run(
        ("/usr/bin/env",),
        cwd=project,
        environment=environment,
    )
    _require_success(exported, "inspect isolated subprocess environment")
    observed = dict(
        line.split("=", 1)
        for line in exported.stdout.splitlines()
        if "=" in line
    )
    for name in (
        "HOME",
        "XDG_CONFIG_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "TMPDIR",
        "TMUX_TMPDIR",
    ):
        path = Path(observed[name])
        if name == "TMUX_TMPDIR":
            assert path == tmux_root
        else:
            assert path.is_relative_to(isolated_root), (name, path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        assert observed[name] != ambient_values[name]
    assert {
        name: observed.get(name) for name in _CONTROLLED_RUNTIME_INPUTS
    } == controlled_inputs
    for name in (
        "SBX_DEFAULT_IMAGE",
        "SBX_TEMPLATE",
        "SBX_BIND",
        "LIBRESBX_CONFIG_HOME",
        "LIBRESBX_STATE_HOME",
        "LIBRESBX_REAL_TRANSPORT_LOG",
    ):
        assert name not in observed
    assert observed.get("MSB_HOME") != ambient_values["MSB_HOME"]
    assert observed["GIT_CONFIG_NOSYSTEM"] == "1"
    assert observed["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert observed["GIT_CONFIG_COUNT"] == "0"
    assert Path(observed["GIT_CEILING_DIRECTORIES"]) == isolated_root

    dry_run = _run(
        _checkout_command("--dry-run", str(project), "true"),
        cwd=project,
        environment=environment,
    )
    _require_success(dry_run, "run with isolated config and state")
    terminal = _HostTmux(
        Path("/fake/tmux"),
        cwd=project,
        environment=environment,
    )
    assert terminal.socket_path.is_relative_to(
        Path(environment["TMUX_TMPDIR"])
    )
    assert _tree_snapshot(ambient) == before


def _fake_msb_inventory_runner(
    inventories: list[set[str]],
) -> tuple[
    list[tuple[str, ...]],
    Callable[..., subprocess.CompletedProcess[str]],
]:
    calls: list[tuple[str, ...]] = []
    assert inventories
    remaining = list(inventories)

    def run(
        argv: list[str] | tuple[str, ...],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        arguments = tuple(argv)
        calls.append(arguments)
        if arguments[1] == "list":
            inventory = remaining.pop(0) if len(remaining) > 1 else remaining[0]
            records = [{"name": name} for name in sorted(inventory)]
            return subprocess.CompletedProcess(
                arguments, 0, json.dumps(records), ""
            )
        return subprocess.CompletedProcess(arguments, 0, "", "")

    return calls, run


@pytest.mark.parametrize(
    "failure",
    ("set-option", "malformed-identity", "identity-timeout"),
)
def test_fake_tmux_setup_failures_leave_no_server_or_transport(
    tmp_path: Path,
    request,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    """Arm exact-socket cleanup before every post-creation failure."""

    tmux_tmp = Path(tempfile.mkdtemp(prefix="lbx-tmux-", dir="/tmp"))
    request.addfinalizer(lambda: shutil.rmtree(tmux_tmp))
    terminal = _HostTmux(
        Path("/fake/tmux"),
        cwd=tmp_path,
        environment={"TMUX_TMPDIR": str(tmux_tmp)},
    )
    identities = {
        101: (1, 101, 1001),
        102: (101, 102, 1002),
        103: (102, 103, 1003),
    }
    calls: list[tuple[str, ...]] = []

    def fake_identity(pid: int) -> tuple[int, int, int] | None:
        return identities.get(pid)

    def fake_tmux(
        *arguments: str, timeout: float = 30
    ) -> subprocess.CompletedProcess[str]:
        del timeout
        calls.append(arguments)
        if arguments[0] == "new-session":
            terminal.socket_path.parent.mkdir(parents=True)
            terminal.socket_path.touch()
            if failure == "identity-timeout":
                raise subprocess.TimeoutExpired(arguments, 30)
            stdout = (
                "malformed\n"
                if failure == "malformed-identity"
                else f"101\t102\t{terminal.socket_path}\n"
            )
            return subprocess.CompletedProcess(arguments, 0, stdout, "")
        if arguments[0] == "set-option":
            return subprocess.CompletedProcess(
                arguments, 9, "", "injected set-option failure"
            )
        assert arguments == ("kill-server",)
        identities.clear()
        terminal.socket_path.unlink(missing_ok=True)
        return subprocess.CompletedProcess(arguments, 0, "", "")

    transport_log = tmp_path / "transports"
    transport_log.write_text("103\n")
    baseline = {"existing"}
    sandbox_prefix = "sbx-lbxreal-test-"
    created_sandbox = sandbox_prefix + "deadbeef"
    msb_calls, fake_msb_run = _fake_msb_inventory_runner(
        [baseline | {created_sandbox}, baseline | {created_sandbox}, baseline]
    )

    def fake_run(
        argv: list[str] | tuple[str, ...],
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        arguments = tuple(argv)
        if arguments[0] == "/fake/tmux":
            assert arguments[1:5] == (
                "-f",
                "/dev/null",
                "-L",
                terminal.socket,
            )
            return fake_tmux(
                *arguments[5:],
                timeout=float(kwargs.get("timeout", 30)),
            )
        return fake_msb_run(arguments, **kwargs)

    monkeypatch.setattr(sys.modules[__name__], "_process_identity", fake_identity)
    monkeypatch.setattr(sys.modules[__name__], "_run", fake_run)

    with pytest.raises((AssertionError, subprocess.TimeoutExpired)):
        terminal.start("setup-failure", ("true",), size=(24, 80))
    cleanup = _cleanup_scenario(
        terminal,
        transport_log=transport_log,
        msb=Path("/fake/msb"),
        sandbox_record=None,
        baseline=baseline,
        image_inventory=None,
        sandbox_prefix=sandbox_prefix,
        environment={},
        project=tmp_path,
    )

    assert cleanup is None
    assert [call[0] for call in calls][-1] == "kill-server"
    assert not terminal.socket_path.exists()
    assert 103 not in identities
    assert [
        call for call in msb_calls if call[1] == "rm"
    ] == [
        (
            "/fake/msb",
            "rm",
            "--force",
            "--quiet",
            created_sandbox,
        )
    ]


@pytest.mark.parametrize(
    ("observed", "after", "expected_removal", "expected_error"),
    (
        (
            {"existing", "sbx-lbxrealcase-deadbeef"},
            {"existing"},
            "sbx-lbxrealcase-deadbeef",
            None,
        ),
        (
            {
                "existing",
                "sbx-lbxrealcase-deadbeef",
                "sbx-concurrent-0123456789ab-cafebabe",
            },
            {"existing", "sbx-concurrent-0123456789ab-cafebabe"},
            "sbx-lbxrealcase-deadbeef",
            "baseline was not restored",
        ),
        (
            {
                "existing",
                "sbx-lbxrealcase-11111111",
                "sbx-lbxrealcase-22222222",
            },
            None,
            None,
            "ambiguous",
        ),
    ),
)
def test_fake_msb_unassigned_cleanup_is_exact_and_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    observed: set[str],
    after: set[str] | None,
    expected_removal: str | None,
    expected_error: str | None,
) -> None:
    """Cover pre-assignment creation, concurrency, and attribution ambiguity."""

    baseline = {"existing"}
    prefix = "sbx-lbxrealcase-"
    inventories = (
        [observed]
        if after is None
        else [observed, observed, after, after]
    )
    calls, fake_run = _fake_msb_inventory_runner(inventories)
    monkeypatch.setattr(sys.modules[__name__], "_run", fake_run)
    result = _restore_unassigned_sandbox_baseline(
        Path("/fake/msb"),
        baseline=baseline,
        sandbox_prefix=prefix,
        environment={},
        project=tmp_path,
    )

    removals = [call[-1] for call in calls if call[1] == "rm"]
    assert removals == ([] if expected_removal is None else [expected_removal])
    if expected_error is None:
        assert result is None
    else:
        assert result is not None and expected_error in result


def test_nonempty_sandbox_baseline_fails_before_any_target_operation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = "registry.invalid/session@sha256:" + "a" * 64
    calls: list[tuple[str, ...]] = []

    def fake_run(
        argv: list[str] | tuple[str, ...],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        arguments = tuple(argv)
        calls.append(arguments)
        if arguments[1:] == ("doctor",):
            return subprocess.CompletedProcess(arguments, 0, "healthy\n", "")
        if arguments[1:] == ("image", "list", "--format", "json"):
            return subprocess.CompletedProcess(
                arguments,
                0,
                json.dumps(
                    [
                        {
                            "reference": image,
                            "digest": "sha256:" + "a" * 64,
                            "architecture": "amd64",
                            "os": "linux",
                        }
                    ]
                ),
                "",
            )
        assert arguments[1:] == ("list", "--format", "json")
        return subprocess.CompletedProcess(
            arguments,
            0,
            json.dumps([{"name": "unrelated-baseline"}]),
            "",
        )

    monkeypatch.setattr(sys.modules[__name__], "_run", fake_run)
    with pytest.raises(AssertionError, match="requires an empty isolated"):
        _preflight(
            Path("/fake/msb"),
            image=image,
            environment={"MSB_HOME": "/private/msb"},
            project=tmp_path,
        )

    assert [call[1:] for call in calls] == [
        ("doctor",),
        ("image", "list", "--format", "json"),
        ("list", "--format", "json"),
    ]
    forbidden = {"inspect", "start", "stop", "exec", "sync", "ack", "autostop"}
    assert all(forbidden.isdisjoint(call[1:]) for call in calls)


def _run(
    argv: list[str] | tuple[str, ...],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = WAIT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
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
) -> None:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )


def _process_identity(pid: int) -> tuple[int, int, int] | None:
    """Return one exact Linux process identity without scanning global /proc."""

    try:
        stat_line = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError as error:
        raise AssertionError(f"could not inspect process {pid}: {error}") from error
    try:
        fields = stat_line.rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            return None
        return (int(fields[1]), int(fields[2]), int(fields[19]))
    except (IndexError, ValueError) as error:
        raise AssertionError(
            f"could not parse process identity for {pid}: {stat_line!r}"
        ) from error


def _wait_process_gone(
    pid: int,
    identity: tuple[int, int, int],
    *,
    operation: str,
    timeout: float = 30,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _process_identity(pid) != identity:
            return
        time.sleep(0.05)
    raise AssertionError(
        f"{operation} did not terminate process {pid} within {timeout} seconds"
    )


def _assert_descendant(pid: int, ancestor: int) -> tuple[int, int, int]:
    """Boundedly follow only the supplied process's parent chain."""

    identity = _process_identity(pid)
    assert identity is not None, f"attachment transport {pid} already exited"
    observed: set[int] = set()
    current = pid
    for _hop in range(32):
        if current == ancestor:
            return identity
        assert current not in observed, f"cycle in process ancestry at {current}"
        observed.add(current)
        current_identity = _process_identity(current)
        assert current_identity is not None, (
            f"process {current} exited while tracing attachment transport {pid}"
        )
        current = current_identity[0]
    raise AssertionError(
        f"attachment transport {pid} is not a bounded descendant of pane {ancestor}"
    )


def _checkout_command(*arguments: str) -> tuple[str, ...]:
    return (sys.executable, "-m", "libresbx.cli", *arguments)


def _session_records(
    *,
    project: Path,
    environment: dict[str, str],
    sandbox: str,
) -> list[dict[str, object]]:
    selector = str(project.resolve(strict=True))
    assert selector == str(project), (project, selector)
    result = _run(
        _checkout_command("sessions", "--json", selector),
        cwd=project,
        environment=environment,
    )
    _require_success(result, "list real detachable sessions")
    document = json.loads(result.stdout)
    assert isinstance(document, list), document
    records = [item for item in document if isinstance(item, dict)]
    assert all(item.get("sandbox") == sandbox for item in records), (
        f"project selector {selector!r} returned a session outside attributed "
        f"sandbox {sandbox!r}: {records!r}"
    )
    return records


def test_session_inventory_uses_exact_project_and_rejects_foreign_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path.resolve()
    calls: list[tuple[str, ...]] = []

    def fake_run(
        argv: list[str] | tuple[str, ...],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        arguments = tuple(argv)
        calls.append(arguments)
        return subprocess.CompletedProcess(
            arguments,
            0,
            json.dumps([{"sandbox": "outside", "session": "1"}]),
            "",
        )

    monkeypatch.setattr(sys.modules[__name__], "_run", fake_run)
    with pytest.raises(AssertionError, match="outside attributed sandbox"):
        _session_records(
            project=project,
            environment={},
            sandbox="target",
        )

    assert calls == [
        _checkout_command("sessions", "--json", str(project))
    ]


def _wait_for_session_records(
    *,
    project: Path,
    environment: dict[str, str],
    sandbox: str,
    token: str,
    expected: int,
) -> list[dict[str, object]]:
    deadline = time.monotonic() + WAIT_SECONDS
    last: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        last = [
            item
            for item in _session_records(
                project=project,
                environment=environment,
                sandbox=sandbox,
            )
            if token in str(item.get("command", ""))
            and item.get("status") == "live"
        ]
        if len(last) == expected and all(
            item.get("attached") is False for item in last
        ):
            return last
        time.sleep(0.1)
    raise AssertionError(
        f"expected {expected} detached live session records, got {last!r}"
    )


def _wait_for_session_attachment(
    *,
    project: Path,
    environment: dict[str, str],
    sandbox: str,
    session_id: str,
    attached: bool,
) -> dict[str, object]:
    deadline = time.monotonic() + WAIT_SECONDS
    observed: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        observed = [
            item
            for item in _session_records(
                project=project,
                environment=environment,
                sandbox=sandbox,
            )
            if item.get("sandbox") == sandbox
            and str(item.get("session")) == session_id
        ]
        if len(observed) == 1 and (
            observed[0].get("status") == "live"
            and observed[0].get("attached") is attached
        ):
            return observed[0]
        time.sleep(0.1)
    raise AssertionError(
        f"expected session {sandbox}:{session_id} attached={attached}, "
        f"got {observed!r}"
    )


class _HostTmux:
    """One isolated outer tmux server used only as a real terminal driver."""

    def __init__(
        self,
        executable: Path,
        *,
        cwd: Path,
        environment: dict[str, str],
    ) -> None:
        self.executable = executable
        self.cwd = cwd
        self.environment = environment
        self.socket = f"lbx-real-{os.getpid()}-{time.monotonic_ns()}"
        socket_root = Path(environment.get("TMUX_TMPDIR", "/tmp"))
        self.socket_path = socket_root / f"tmux-{os.getuid()}" / self.socket
        if len(os.fsencode(self.socket_path)) > 107:
            raise AssertionError(
                "isolated host tmux Unix socket path exceeds 107 bytes before "
                f"server creation: {self.socket_path}"
            )
        output_root = Path(environment.get("TMPDIR", str(socket_root)))
        self.output_root = output_root / f"{self.socket}-output"
        self.output_root.mkdir(mode=0o700)
        self.outputs: dict[str, Path] = {}
        self.cleanup_armed = False
        self.server: tuple[int, tuple[int, int, int]] | None = None

    def run(
        self, *arguments: str, timeout: float = 30
    ) -> subprocess.CompletedProcess[str]:
        return _run(
            (
                str(self.executable),
                "-f",
                "/dev/null",
                "-L",
                self.socket,
                *arguments,
            ),
            cwd=self.cwd,
            environment=self.environment,
            timeout=timeout,
        )

    def start(
        self,
        name: str,
        argv: tuple[str, ...],
        *,
        size: tuple[int, int],
    ) -> int:
        rows, columns = size
        output_path = self.output_root / name
        output_path.unlink(missing_ok=True)
        self.outputs[name] = output_path
        self.cleanup_armed = True
        created = self.run(
            "new-session",
            "-d",
            "-P",
            "-F",
            "#{pid}\t#{pane_pid}\t#{socket_path}",
            "-x",
            str(columns),
            "-y",
            str(rows),
            "-s",
            name,
            "exec " + shlex.join(argv),
        )
        _require_success(created, f"start host tmux terminal {name}")
        try:
            identity_line, = created.stdout.splitlines()
            server_raw, pane_raw, socket_raw = identity_line.split("\t")
            server_pid = int(server_raw)
            pane_pid = int(pane_raw)
        except (ValueError, TypeError) as error:
            raise AssertionError(
                f"host tmux returned malformed creation identity: "
                f"{created.stdout!r}"
            ) from error
        assert Path(socket_raw) == self.socket_path, (
            f"host tmux created unexpected socket {socket_raw!r}; "
            f"expected {self.socket_path}"
        )
        server_identity = _process_identity(server_pid)
        assert server_identity is not None, (
            f"host tmux server {server_pid} disappeared after creation"
        )
        if self.server is None:
            self.server = (server_pid, server_identity)
        else:
            assert self.server[0] == server_pid
        retained = self.run(
            "set-option", "-w", "-t", name, "remain-on-exit", "on"
        )
        _require_success(retained, f"retain host tmux terminal {name}")
        piped = self.run(
            "pipe-pane",
            "-o",
            "-t",
            f"{name}:0.0",
            "cat >> " + shlex.quote(str(output_path)),
        )
        _require_success(piped, f"record host tmux terminal {name}")
        return pane_pid

    def capture(self, name: str) -> str:
        captured = self.run(
            "capture-pane", "-p", "-S", "-", "-t", f"{name}:0.0"
        )
        _require_success(captured, f"capture host tmux terminal {name}")
        return captured.stdout

    def wait_for(self, name: str, marker: str) -> str:
        deadline = time.monotonic() + WAIT_SECONDS
        observed = ""
        while time.monotonic() < deadline:
            captured = self.run(
                "capture-pane", "-p", "-S", "-", "-t", f"{name}:0.0"
            )
            if captured.returncode == 0:
                observed = captured.stdout
                if marker in observed:
                    return observed
                dead = self.run(
                    "display-message",
                    "-p",
                    "-t",
                    f"{name}:0.0",
                    "#{pane_dead}:#{pane_dead_status}",
                )
                if dead.returncode == 0 and dead.stdout.startswith("1:"):
                    recorded = self.outputs[name].read_bytes()
                    raise AssertionError(
                        f"host tmux terminal {name} exited before {marker!r}; "
                        f"status={dead.stdout.strip()!r}, output={recorded!r}"
                    )
            time.sleep(0.1)
        raise AssertionError(
            f"timed out waiting for {marker!r} in {name}; output={observed!r}"
        )

    def send(self, name: str, *keys: str) -> None:
        sent = self.run("send-keys", "-t", f"{name}:0.0", *keys)
        _require_success(sent, f"send keys to host tmux terminal {name}")

    def wait_dead(self, name: str) -> str:
        deadline = time.monotonic() + WAIT_SECONDS
        observed = ""
        while time.monotonic() < deadline:
            status = self.run(
                "display-message",
                "-p",
                "-t",
                f"{name}:0.0",
                "#{pane_dead}:#{pane_dead_status}",
            )
            if status.returncode == 0:
                observed = status.stdout.strip()
                if observed.startswith("1:"):
                    return observed.split(":", 1)[1]
            time.sleep(0.1)
        raise AssertionError(
            f"host tmux terminal {name} did not exit; status={observed!r}"
        )

    def wait_status(self, name: str) -> int:
        self.wait_dead(name)
        deadline = time.monotonic() + WAIT_SECONDS
        observed = ""
        while time.monotonic() < deadline:
            details = self.run(
                "display-message",
                "-p",
                "-t",
                f"{name}:0.0",
                "status=#{pane_dead_status} signal=#{pane_dead_signal}",
            )
            _require_success(details, f"inspect host tmux exit for {name}")
            observed = details.stdout.strip()
            status = observed.removeprefix("status=").split(" ", 1)[0]
            if status:
                return int(status)
            time.sleep(0.1)
        raise AssertionError(
            f"host tmux terminal {name} has no numeric exit status: "
            f"{observed!r}"
        )

    def kill_client_abruptly(
        self,
        name: str,
        *,
        pane_pid: int,
        transport_pid: int,
    ) -> None:
        transport_identity = _assert_descendant(transport_pid, pane_pid)
        assert transport_identity[1] == transport_pid, (
            "attachment transport did not own its isolated process group: "
            f"pid={transport_pid}, pgid={transport_identity[1]}"
        )
        os.kill(pane_pid, signal.SIGKILL)
        self.wait_dead(name)
        _wait_process_gone(
            transport_pid,
            transport_identity,
            operation="abrupt host attachment disconnect",
        )

    def detach(self, name: str) -> None:
        self.send(name, "C-p", "C-q")
        self.wait_dead(name)

    def close(self) -> None:
        if not self.cleanup_armed:
            return
        killed: subprocess.CompletedProcess[str] | None = None
        kill_error: BaseException | None = None
        try:
            killed = self.run("kill-server")
        except BaseException as error:
            kill_error = error
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            server_gone = (
                self.server is None
                or _process_identity(self.server[0]) != self.server[1]
            )
            socket_gone = not self.socket_path.exists()
            if server_gone and socket_gone:
                self.cleanup_armed = False
                self.server = None
                if kill_error is not None:
                    raise AssertionError(
                        "isolated host tmux cleanup command raised despite "
                        f"verified removal: {kill_error!r}"
                    ) from kill_error
                return
            time.sleep(0.05)
        if self.server is not None:
            server_pid, server_identity = self.server
            if _process_identity(server_pid) == server_identity:
                os.kill(server_pid, signal.SIGTERM)
                try:
                    _wait_process_gone(
                        server_pid,
                        server_identity,
                        operation="isolated host tmux termination",
                        timeout=5,
                    )
                except AssertionError:
                    if _process_identity(server_pid) == server_identity:
                        os.kill(server_pid, signal.SIGKILL)
                    _wait_process_gone(
                        server_pid,
                        server_identity,
                        operation="isolated host tmux forced termination",
                        timeout=5,
                    )
        self.socket_path.unlink(missing_ok=True)
        if (
            self.server is None
            or _process_identity(self.server[0]) != self.server[1]
        ) and not self.socket_path.exists():
            self.cleanup_armed = False
            self.server = None
            return
        raise AssertionError(
            "isolated host tmux cleanup did not remove its exact server/socket: "
            f"kill_exit={None if killed is None else killed.returncode}, "
            f"stderr={None if killed is None else killed.stderr!r}, "
            f"error={kill_error!r}, "
            f"server={self.server!r}, socket={self.socket_path}"
        )


def _logged_transport_pids(path: Path) -> set[int]:
    if not path.exists():
        return set()
    try:
        return {int(line) for line in path.read_text().splitlines() if line}
    except ValueError as error:
        raise AssertionError(f"invalid attachment transport log: {path}") from error


def _wait_for_transport_pid(path: Path, previous: set[int]) -> int:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        current = _logged_transport_pids(path) - previous
        if len(current) == 1:
            return current.pop()
        assert len(current) <= 1, f"ambiguous attachment transports: {current}"
        time.sleep(0.05)
    raise AssertionError(f"attachment transport was not recorded in {path}")


def _wait_logged_transports_gone(path: Path) -> None:
    """Boundedly verify only transports recorded by this isolated test home."""

    for pid in _logged_transport_pids(path):
        identity = _process_identity(pid)
        if identity is not None:
            _wait_process_gone(
                pid,
                identity,
                operation="isolated host attachment cleanup",
            )


def _launch_and_disconnect(
    terminal: _HostTmux,
    name: str,
    argv: tuple[str, ...],
    *,
    token: str,
    label: str,
    abrupt: bool,
    transport_log: Path,
) -> None:
    previous_transports = _logged_transport_pids(transport_log)
    pane_pid = terminal.start(name, argv, size=INITIAL_SIZE)
    terminal.wait_for(name, f"READY {token} {label}")
    terminal.wait_for(
        name,
        f"HOSTENV {token} {label} TMUX=unset STY=unset INNER=none",
    )
    if abrupt:
        terminal.kill_client_abruptly(
            name,
            pane_pid=pane_pid,
            transport_pid=_wait_for_transport_pid(
                transport_log, previous_transports
            ),
        )
    else:
        terminal.detach(name)


def _reattach_and_detach(
    terminal: _HostTmux,
    name: str,
    argv: tuple[str, ...],
    *,
    token: str,
    label: str,
) -> None:
    terminal.start(name, argv, size=RESIZED_SIZE)
    redraw = terminal.wait_for(name, f"REDRAW {token} {label}")
    assert f"READY {token} {label}" not in redraw
    assert f"{RESIZED_SIZE[0]} {RESIZED_SIZE[1]}" in redraw
    terminal.send(name, "p", "Enter")
    terminal.wait_for(name, f"PULSE {token} {label}")
    terminal.detach(name)


def _preflight(
    msb: Path,
    *,
    image: str,
    environment: dict[str, str],
    project: Path,
) -> tuple[set[str], str]:
    """Read-only checks only; this must run before any sandbox creation."""

    assert msb.is_absolute(), msb
    msb_home = environment.get("MSB_HOME")
    assert msb_home is not None and Path(msb_home).is_absolute(), msb_home
    doctor = _run(
        (str(msb), "doctor"),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    _require_success(doctor, "real Microsandbox doctor preflight")
    image_inventory, image_records = _image_inventory(
        msb,
        environment=environment,
        project=project,
    )
    pinned = re.fullmatch(r".+@sha256:([0-9a-f]{64})", image)
    assert pinned is not None, (
        "real session image must be an exact digest-pinned reference already "
        f"present in the isolated cache: {image!r}"
    )
    matching_images = [
        item for item in image_records if item.get("reference") == image
    ]
    assert len(matching_images) == 1, (
        f"exact real session image is not uniquely cached: {image!r}; "
        f"inventory={image_records!r}"
    )
    image_record = matching_images[0]
    assert image_record.get("digest") == f"sha256:{pinned.group(1)}", image_record
    assert image_record.get("architecture") == "amd64", image_record
    assert image_record.get("os") == "linux", image_record
    baseline = _sandbox_names(msb, environment=environment, project=project)
    assert baseline == set(), (
        "real session proof requires an empty isolated Microsandbox sandbox "
        f"baseline before any creation: {sorted(baseline)!r}"
    )
    return baseline, image_inventory


def _guest_fallback_state(
    msb: Path,
    sandbox: str,
    *,
    environment: dict[str, str],
    project: Path,
) -> str:
    inspected = _run(
        (
            str(msb),
            "exec",
            "--no-tty",
            "--quiet",
            "--stream",
            sandbox,
            "--",
            "/bin/sh",
            "-c",
            "system_dtach=$(command -v dtach 2>/dev/null || :)\n"
            "test -z \"$system_dtach\" || {\n"
            "  printf 'PATH-visible dtach: %s\\n' \"$system_dtach\" >&2\n"
            "  exit 80\n"
            "}\n"
            "fallback=$1\n"
            "if test -e \"$fallback\" || test -L \"$fallback\"; then\n"
            "  test -f \"$fallback\" && test ! -L \"$fallback\" "
            "&& test -x \"$fallback\" || exit 81\n"
            "  printf 'present\\n'\n"
            "else\n"
            "  printf 'absent\\n'\n"
            "fi",
            "libresbx-real-dtach-proof",
            GUEST_DTACH_EXECUTABLE,
        ),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    _require_success(inspected, "inspect real guest dtach fallback state")
    state = inspected.stdout.strip()
    assert state in {"absent", "present"}, inspected.stdout
    return state


def _image_inventory(
    msb: Path,
    *,
    environment: dict[str, str],
    project: Path,
) -> tuple[str, list[dict[str, object]]]:
    listing = _run(
        (str(msb), "image", "list", "--format", "json"),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    _require_success(listing, "real Microsandbox cached-image preflight")
    document = json.loads(listing.stdout)
    assert isinstance(document, list), document
    records = [item for item in document if isinstance(item, dict)]
    assert len(records) == len(document), document
    return listing.stdout, records


def _sandbox_records(
    msb: Path,
    *,
    environment: dict[str, str],
    project: Path,
) -> list[dict[str, object]]:
    listing = _run(
        (str(msb), "list", "--format", "json"),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    _require_success(listing, "real Microsandbox list preflight")
    document = json.loads(listing.stdout)
    assert isinstance(document, list), document
    records = [item for item in document if isinstance(item, dict)]
    assert len(records) == len(document), document
    assert all(isinstance(item.get("name"), str) for item in records), records
    return records


def _sandbox_names(
    msb: Path,
    *,
    environment: dict[str, str],
    project: Path,
) -> set[str]:
    return {
        str(item["name"])
        for item in _sandbox_records(
            msb,
            environment=environment,
            project=project,
        )
    }


def _cleanup_exact_sandbox(
    msb: Path,
    sandbox_record: Mapping[str, object] | None,
    *,
    environment: dict[str, str],
    project: Path,
) -> str | None:
    if sandbox_record is None:
        return None
    sandbox = sandbox_record.get("name")
    if not isinstance(sandbox, str):
        return f"retained sandbox record has no exact name: {sandbox_record!r}"
    try:
        current_records = _sandbox_records(
            msb,
            environment=environment,
            project=project,
        )
        current = [item for item in current_records if item.get("name") == sandbox]
        if not current:
            return None
        if len(current) != 1:
            return f"sandbox cleanup identity is ambiguous: {current!r}"
        for field in ("name", "image", "created_at"):
            expected = sandbox_record.get(field)
            if expected is not None and current[0].get(field) != expected:
                return (
                    f"sandbox cleanup attribution changed for {field}: "
                    f"expected={expected!r}, observed={current[0].get(field)!r}"
                )
        removal = _run(
            (str(msb), "rm", "--force", "--quiet", sandbox),
            cwd=project,
            environment=environment,
            timeout=180,
        )
        remaining = _sandbox_records(
            msb,
            environment=environment,
            project=project,
        )
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as error:
        return f"exact-sandbox cleanup raised {error!r}"
    if removal.returncode != 0:
        return (
            f"cleanup rm failed with exit={removal.returncode}: "
            f"{removal.stderr!r}"
        )
    if any(
        item.get("name") == sandbox
        for item in remaining
    ):
        return (
            f"sandbox {sandbox!r} remains after rm exit={removal.returncode}: "
            f"{removal.stderr!r}"
        )
    return None


def _restore_unassigned_sandbox_baseline(
    msb: Path,
    *,
    baseline: set[str],
    sandbox_prefix: str,
    environment: dict[str, str],
    project: Path,
) -> str | None:
    """Recover one exact test sandbox created before harness assignment."""

    try:
        observed_records = _sandbox_records(
            msb,
            environment=environment,
            project=project,
        )
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as error:
        return f"could not inventory unassigned sandbox cleanup: {error!r}"
    observed = {str(item["name"]) for item in observed_records}
    added = observed - baseline
    sandbox_pattern = re.compile(re.escape(sandbox_prefix) + r"[0-9a-f]{8}")
    candidates = {
        name for name in added if sandbox_pattern.fullmatch(name) is not None
    }
    if len(candidates) > 1:
        return (
            "ambiguous unassigned test sandboxes; refusing cleanup: "
            f"{sorted(candidates)!r}"
        )
    if len(candidates) == 1:
        candidate = next(iter(candidates))
        candidate_record, = [
            item for item in observed_records if item.get("name") == candidate
        ]
        cleanup_problem = _cleanup_exact_sandbox(
            msb,
            candidate_record,
            environment=environment,
            project=project,
        )
        if cleanup_problem is not None:
            return cleanup_problem
    try:
        restored = _sandbox_names(
            msb,
            environment=environment,
            project=project,
        )
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as error:
        return f"could not verify unassigned sandbox cleanup: {error!r}"
    if restored != baseline:
        return (
            "sandbox inventory baseline was not restored; unrelated or "
            f"ambiguous changes remain: baseline={sorted(baseline)!r}, "
            f"observed={sorted(restored)!r}"
        )
    return None


def _cleanup_scenario(
    terminal: _HostTmux,
    *,
    transport_log: Path,
    msb: Path,
    sandbox_record: Mapping[str, object] | None,
    baseline: set[str],
    image_inventory: str | None,
    sandbox_prefix: str,
    environment: dict[str, str],
    project: Path,
) -> str | None:
    cleanup_problems: list[str] = []
    try:
        terminal.close()
    except BaseException as error:
        cleanup_problems.append(f"host tmux cleanup failed: {error!r}")
    try:
        _wait_logged_transports_gone(transport_log)
    except BaseException as error:
        cleanup_problems.append(
            f"host attachment transport cleanup failed: {error!r}"
        )
    try:
        if sandbox_record is None:
            sandbox_cleanup_problem = _restore_unassigned_sandbox_baseline(
                msb,
                baseline=baseline,
                sandbox_prefix=sandbox_prefix,
                environment=environment,
                project=project,
            )
        else:
            sandbox_cleanup_problem = _cleanup_exact_sandbox(
                msb,
                sandbox_record,
                environment=environment,
                project=project,
            )
        if sandbox_cleanup_problem is not None:
            cleanup_problems.append(sandbox_cleanup_problem)
    except BaseException as error:
        cleanup_problems.append(f"sandbox cleanup failed: {error!r}")
    try:
        restored = _sandbox_names(
            msb,
            environment=environment,
            project=project,
        )
        if restored != baseline:
            cleanup_problems.append(
                "sandbox inventory baseline was not restored exactly: "
                f"baseline={sorted(baseline)!r}, observed={sorted(restored)!r}"
            )
        if image_inventory is not None:
            restored_images, _records = _image_inventory(
                msb,
                environment=environment,
                project=project,
            )
            if restored_images != image_inventory:
                cleanup_problems.append(
                    "cached image inventory changed during real session proof"
                )
    except BaseException as error:
        cleanup_problems.append(f"baseline verification failed: {error!r}")
    return "; ".join(cleanup_problems) or None


def _worker_source() -> str:
    return r"""#!/bin/sh
set -eu
label=$1
token=$2
rows_cols()
{
    set -- $(stty size)
    printf '%s %s' "$1" "$2"
}
commit_marker()
{
    marker=$1
    printf '%s\n' "$marker" > "$label.$marker"
    git add "$label.$marker"
    git -c user.name=LibreSBX-Test \
        -c user.email=libresbx-test.invalid commit -qm "$token $label $marker"
}
finish()
{
    marker=$1
    status=$2
    commit_marker "$marker"
    printf 'EXIT %s %s %s\n' "$token" "$label" "$marker"
    exit "$status"
}
redraw()
{
    stty isig intr '^C'
    printf 'REDRAW %s %s %s\n' "$token" "$label" "$(rows_cols)"
}
trap 'redraw' WINCH
trap 'finish forced 52' INT TERM HUP

inner=none
for comm in /proc/[0-9]*/comm; do
    test -r "$comm" || continue
    IFS= read -r name < "$comm" || :
    case "$name" in
        tmux|screen) inner=$name ;;
    esac
done
commit_marker started
printf 'READY %s %s %s\n' "$token" "$label" "$(rows_cols)"
printf 'HOSTENV %s %s TMUX=%s STY=%s INNER=%s\n' \
    "$token" "$label" "${TMUX-unset}" "${STY-unset}" "$inner"

while :; do
    byte=
    IFS= read -r byte || continue
    case "$byte" in
        p)
            stty isig intr '^C'
            printf 'PULSE %s %s\n' "$token" "$label"
            ;;
        a|b) printf 'SHARED %s %s %s\n' "$token" "$label" "$byte" ;;
        r)
            printf 'FORCE_ARMED %s %s\n' "$token" "$label"
            exec sleep 300
            ;;
        x)
            if test "$label" = first; then
                finish exact 31
            else
                finish exact 47
            fi
            ;;
    esac
done
"""


def test_real_microsandbox_two_detachable_sessions_end_to_end(
    isolated_real_root: tuple[Path, Path],
) -> None:
    isolated_root, tmux_root = isolated_real_root
    msb, msb_home, image, tmux = _runtime_inputs(os.environ)
    environment = _isolated_environment(
        isolated_root,
        controlled=os.environ,
        tmux_root=tmux_root,
    )
    test_identity = f"lbxreal{os.getpid():x}{time.monotonic_ns():x}"
    assert len(test_identity) <= 32
    project = isolated_root / test_identity
    sandbox_prefix = f"sbx-{test_identity}-"
    home = Path(environment["HOME"])
    project.mkdir()
    (home / ".local" / "bin").mkdir(parents=True)
    transport_log = Path(environment["XDG_STATE_HOME"]) / "attachment-transports"
    msb_wrapper = home / ".local" / "bin" / "msb"
    msb_wrapper.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        'if test "${1-}" = exec && test "${2-}" = --quiet '
        '&& test "${3-}" = --tty; then\n'
        '  printf "%s\\n" "$$" >> "$LIBRESBX_REAL_TRANSPORT_LOG"\n'
        "fi\n"
        f"exec {shlex.quote(str(msb))} \"$@\"\n"
    )
    msb_wrapper.chmod(0o700)
    worker = project / "session-worker.sh"
    worker.write_text(_worker_source())
    worker.chmod(0o700)
    token = test_identity

    environment.update(
        {
            "MSB_HOME": str(msb_home),
            "SBX_DEFAULT_IMAGE": image,
            "LIBRESBX_REAL_TRANSPORT_LOG": str(transport_log),
        }
    )
    _require_success(
        _run(
            ("git", "init", "-q", "-b", "main"),
            cwd=project,
            environment=environment,
        ),
        "initialize host Git fixture",
    )
    _require_success(
        _run(
            ("git", "add", "session-worker.sh"),
            cwd=project,
            environment=environment,
        ),
        "stage host Git fixture",
    )
    _require_success(
        _run(
            (
                "git",
                "-c",
                "user.name=LibreSBX-Test",
                "-c",
                "user.email=libresbx-test.invalid",
                "commit",
                "-qm",
                "real session fixture",
            ),
            cwd=project,
            environment=environment,
        ),
        "commit host Git fixture",
    )

    baseline, image_inventory = _preflight(
        msb,
        image=image,
        environment=environment,
        project=project,
    )
    sandbox: str | None = None
    sandbox_record: dict[str, object] | None = None
    terminal = _HostTmux(tmux, cwd=project, environment=environment)
    primary: BaseException | None = None
    primary_traceback = None
    cleanup_problem: str | None = None
    try:
        _require_success(
            _run(
                _checkout_command("--new", str(project), "/bin/true"),
                cwd=project,
                environment=environment,
            ),
            "create dtach-free real sandbox",
        )
        created_records = [
            item
            for item in _sandbox_records(
                msb,
                environment=environment,
                project=project,
            )
            if item.get("name") not in baseline
        ]
        assert len(created_records) == 1, (
            "expected exactly one isolated test sandbox after creation; "
            f"observed {created_records!r}"
        )
        sandbox_record = created_records[0]
        sandbox = str(sandbox_record["name"])
        assert sandbox_record.get("image") == image, (
            "created sandbox did not retain the exact preflight image identity: "
            f"expected={image!r}, record={sandbox_record!r}"
        )
        assert isinstance(sandbox_record.get("created_at"), str), sandbox_record
        sandbox_pattern = re.compile(re.escape(sandbox_prefix) + r"[0-9a-f]{8}")
        assert sandbox_pattern.fullmatch(sandbox) is not None, (
            f"created sandbox {sandbox!r} does not match isolated "
            f"test prefix {sandbox_prefix!r}"
        )
        assert _guest_fallback_state(
            msb,
            sandbox,
            environment=environment,
            project=project,
        ) == "absent"

        _launch_and_disconnect(
            terminal,
            "launch-first",
            _checkout_command(
                "--name",
                str(project),
                "--detachable",
                str(project),
                "/bin/sh",
                "./session-worker.sh",
                "first",
                token,
            ),
            token=token,
            label="first",
            abrupt=False,
            transport_log=transport_log,
        )

        first_records = _wait_for_session_records(
            project=project,
            environment=environment,
            sandbox=sandbox,
            token=token,
            expected=1,
        )
        observed_sandbox = str(first_records[0]["sandbox"])
        assert observed_sandbox not in baseline
        assert observed_sandbox == sandbox
        assert _guest_fallback_state(
            msb,
            sandbox,
            environment=environment,
            project=project,
        ) == "present"
        first_id = str(first_records[0]["session"])

        nested_command = _checkout_command(
            "--name",
            str(project),
            "--detachable",
            str(project),
            "/bin/sh",
            "./session-worker.sh",
            "second",
            token,
        )
        _launch_and_disconnect(
            terminal,
            "launch-second",
            nested_command,
            token=token,
            label="second",
            abrupt=True,
            transport_log=transport_log,
        )

        records = _wait_for_session_records(
            project=project,
            environment=environment,
            sandbox=sandbox,
            token=token,
            expected=2,
        )
        by_label = {
            "first" if " first " in str(item["command"]) else "second": item
            for item in records
        }
        assert set(by_label) == {"first", "second"}, records
        assert str(by_label["first"]["session"]) == first_id
        second_id = str(by_label["second"]["session"])

        sync_while_live = _run(
            _checkout_command("sync", str(project)),
            cwd=project,
            environment=environment,
        )
        _require_success(sync_while_live, "live-session Git sync")
        assert "refs/remotes/" in sync_while_live.stdout
        assert "host/main" in sync_while_live.stdout

        _reattach_and_detach(
            terminal,
            "attach-first-redraw",
            _checkout_command("attach", f"{project}:{first_id}"),
            token=token,
            label="first",
        )

        _reattach_and_detach(
            terminal,
            "attach-second-redraw",
            _checkout_command("attach", f"{project}:{second_id}"),
            token=token,
            label="second",
        )

        terminal.start(
            "attach-first-shared-a",
            _checkout_command("attach", f"{project}:{first_id}"),
            size=INITIAL_SIZE,
        )
        terminal.wait_for("attach-first-shared-a", f"REDRAW {token} first")
        terminal.start(
            "attach-first-shared-b",
            _checkout_command("attach", f"{project}:{first_id}"),
            size=RESIZED_SIZE,
        )
        shared_redraw = (
            f"REDRAW {token} first {RESIZED_SIZE[0]} {RESIZED_SIZE[1]}"
        )
        terminal.wait_for("attach-first-shared-a", shared_redraw)
        terminal.wait_for("attach-first-shared-b", shared_redraw)
        _wait_for_session_attachment(
            project=project,
            environment=environment,
            sandbox=sandbox,
            session_id=first_id,
            attached=True,
        )
        terminal.send("attach-first-shared-a", "a", "Enter")
        shared_a = f"SHARED {token} first a"
        terminal.wait_for("attach-first-shared-a", shared_a)
        terminal.wait_for("attach-first-shared-b", shared_a)
        terminal.detach("attach-first-shared-a")
        _wait_for_session_attachment(
            project=project,
            environment=environment,
            sandbox=sandbox,
            session_id=first_id,
            attached=True,
        )
        terminal.send("attach-first-shared-b", "b", "Enter")
        terminal.wait_for("attach-first-shared-b", f"SHARED {token} first b")
        terminal.detach("attach-first-shared-b")
        _wait_for_session_attachment(
            project=project,
            environment=environment,
            sandbox=sandbox,
            session_id=first_id,
            attached=False,
        )

        refused_stop = _run(
            _checkout_command("stop", str(project)),
            cwd=project,
            environment=environment,
        )
        assert refused_stop.returncode != 0, refused_stop.stdout
        assert "active detachable workload" in refused_stop.stderr
        refused_remove = _run(
            _checkout_command("rm", str(project)),
            cwd=project,
            environment=environment,
        )
        assert refused_remove.returncode != 0, refused_remove.stdout
        assert "active detachable workload" in refused_remove.stderr
        assert sandbox in _sandbox_names(
            msb,
            environment=environment,
            project=project,
        )

        terminal.start(
            "attach-first-exit",
            _checkout_command("attach", f"{project}:{first_id}"),
            size=INITIAL_SIZE,
        )
        terminal.wait_for("attach-first-exit", f"REDRAW {token} first")
        terminal.send("attach-first-exit", "x", "Enter")
        terminal.wait_for(
            "attach-first-exit", f"EXIT {token} first exact"
        )
        assert terminal.wait_status("attach-first-exit") == 31

        remaining = _wait_for_session_records(
            project=project,
            environment=environment,
            sandbox=sandbox,
            token=token,
            expected=1,
        )
        assert remaining[0]["session"] == second_id
        inventory = {
            str(item["session"]): item
            for item in _session_records(
                project=project,
                environment=environment,
                sandbox=sandbox,
            )
            if token in str(item.get("command", ""))
        }
        assert inventory[first_id]["status"] == "exited"
        assert inventory[second_id]["status"] == "live"

        terminal.start(
            "attach-second-scoped",
            _checkout_command("attach", f"{project}:{second_id}"),
            size=INITIAL_SIZE,
        )
        terminal.wait_for("attach-second-scoped", f"REDRAW {token} second")
        terminal.send("attach-second-scoped", "p", "Enter")
        terminal.wait_for("attach-second-scoped", f"PULSE {token} second")
        terminal.send("attach-second-scoped", "r", "Enter")
        terminal.wait_for(
            "attach-second-scoped", f"FORCE_ARMED {token} second"
        )
        terminal.detach("attach-second-scoped")

        forced = _run(
            _checkout_command("rm", "--force", str(project)),
            cwd=project,
            environment=environment,
        )
        _require_success(
            forced, "force-terminate, synchronize, and remove sandbox"
        )
        assert "Git refs synchronized" in forced.stdout, forced.stdout
        assert sandbox not in _sandbox_names(
            msb,
            environment=environment,
            project=project,
        ), f"sandbox {sandbox!r} remains after sbx rm --force"
        final_records = [
            item
            for item in _session_records(
                project=project,
                environment=environment,
                sandbox=sandbox,
            )
            if token in str(item.get("command", ""))
        ]
        assert final_records == []

        remote_refs = _run(
            (
                "git",
                "for-each-ref",
                "--format=%(refname)",
                "refs/remotes",
            ),
            cwd=project,
            environment=environment,
        )
        _require_success(remote_refs, "list synchronized real-session refs")
        candidates = [
            line
            for line in remote_refs.stdout.splitlines()
            if line.endswith("/main")
        ]
        assert candidates, remote_refs.stdout
        proven = False
        for ref in candidates:
            tree = _run(
                ("git", "ls-tree", "-r", "--name-only", ref),
                cwd=project,
                environment=environment,
            )
            if {
                "first.started",
                "second.started",
                "first.exact",
            }.issubset(set(tree.stdout.splitlines())):
                proven = True
                break
        assert proven, (candidates, forced.stdout, forced.stderr)
        sandbox_record = None
    except BaseException as error:
        primary = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problem = _cleanup_scenario(
            terminal,
            transport_log=transport_log,
            msb=msb,
            sandbox_record=sandbox_record,
            baseline=baseline,
            image_inventory=image_inventory,
            sandbox_prefix=sandbox_prefix,
            environment=environment,
            project=project,
        )

    if primary is not None:
        if cleanup_problem is not None:
            raise AssertionError(
                f"primary failure: {primary!r}; cleanup also failed: "
                f"{cleanup_problem}"
            ) from primary.with_traceback(primary_traceback)
        raise primary.with_traceback(primary_traceback)
    assert cleanup_problem is None, cleanup_problem
