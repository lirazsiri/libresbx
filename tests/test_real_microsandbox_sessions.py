"""Explicit opt-in proof for real detachable Microsandbox terminal sessions.

The prerequisite contract is intentionally testable without Microsandbox.  The
end-to-end proof never installs, starts, downloads, or prepares a prerequisite:
operators must provide an existing runtime home and an image that already
contains compatible dtach.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import NoReturn

import pytest


REAL_MODE = "LIBRESBX_REAL_DETACHABLE_SESSIONS"
MSB_EXECUTABLE = "LIBRESBX_TEST_MSB"
MSB_HOME = "LIBRESBX_TEST_MSB_HOME"
MSB_IMAGE = "LIBRESBX_TEST_MSB_IMAGE"
WAIT_SECONDS = 300.0
INITIAL_SIZE = (29, 87)
RESIZED_SIZE = (43, 119)


def _fail(message: str) -> NoReturn:
    pytest.fail(message)


def _required_resolved_path(variable: str, *, directory: bool) -> Path:
    raw = os.environ.get(variable)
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


def _runtime_inputs() -> tuple[Path, Path, str, Path]:
    if os.environ.get(REAL_MODE) != "1":
        pytest.skip(f"set {REAL_MODE}=1 to run the real session proof")
    msb = _required_resolved_path(MSB_EXECUTABLE, directory=False)
    msb_home = _required_resolved_path(MSB_HOME, directory=True)
    image = os.environ.get(MSB_IMAGE)
    if image is None or not image.strip():
        _fail(
            f"{MSB_IMAGE} is required when {REAL_MODE}=1; set it to an existing "
            "image that already contains compatible dtach (the test does not "
            "install or provision guest packages)"
        )
    if image != image.strip() or "\0" in image:
        _fail(f"{MSB_IMAGE} must be a nonempty normalized image reference")
    tmux_raw = shutil.which("tmux")
    if tmux_raw is None:
        _fail(
            "tmux is required on the host for nested-terminal transparency; "
            "install it before opting into the real session proof"
        )
    tmux = Path(tmux_raw).resolve(strict=True)
    if not tmux.is_absolute() or not tmux.is_file() or not os.access(tmux, os.X_OK):
        _fail(f"host tmux must resolve to an executable regular file: {tmux}")
    return msb, msb_home, image, tmux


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
    with pytest.raises(
        pytest.fail.Exception, match="already contains compatible dtach"
    ):
        _runtime_inputs()
    monkeypatch.setenv(MSB_IMAGE, " image-with-dtach ")
    with pytest.raises(pytest.fail.Exception, match="normalized image reference"):
        _runtime_inputs()

    monkeypatch.setenv(MSB_IMAGE, "fixture/image-with-dtach:1")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(
        pytest.fail.Exception, match="tmux is required on the host"
    ):
        _runtime_inputs()


def test_governing_real_evidence_opt_in_selects_case_without_skip(
    tmp_path: Path,
) -> None:
    """Prove the documented opt-in runs, rather than skips, the real case."""

    environment = os.environ.copy()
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
    selector: str = "/",
) -> list[dict[str, object]]:
    result = _run(
        _checkout_command("sessions", "--json", selector),
        cwd=project,
        environment=environment,
    )
    _require_success(result, "list real detachable sessions")
    document = json.loads(result.stdout)
    assert isinstance(document, list), document
    return [item for item in document if isinstance(item, dict)]


def _wait_for_session_records(
    *,
    project: Path,
    environment: dict[str, str],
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
            )
            if token in str(item.get("command", ""))
        ]
        if len(last) == expected and all(
            item.get("status") == "live" and item.get("attached") is False
            for item in last
        ):
            return last
        time.sleep(0.1)
    raise AssertionError(
        f"expected {expected} detached live session records, got {last!r}"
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
        created = self.run(
            "new-session",
            "-d",
            "-x",
            str(columns),
            "-y",
            str(rows),
            "-s",
            name,
            "exec " + shlex.join(argv),
        )
        _require_success(created, f"start host tmux terminal {name}")
        retained = self.run(
            "set-option", "-w", "-t", name, "remain-on-exit", "on"
        )
        _require_success(retained, f"retain host tmux terminal {name}")
        pane = self.run(
            "display-message", "-p", "-t", f"{name}:0.0", "#{pane_pid}"
        )
        _require_success(pane, f"inspect host tmux terminal {name}")
        server = self.run("display-message", "-p", "-t", name, "#{pid}")
        _require_success(server, "inspect isolated host tmux server")
        pane_pid = int(pane.stdout.strip())
        server_pid = int(server.stdout.strip())
        if self.server is None:
            server_identity = _process_identity(server_pid)
            assert server_identity is not None, (
                f"host tmux server {server_pid} disappeared after creation"
            )
            self.server = (server_pid, server_identity)
        else:
            assert self.server[0] == server_pid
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
            time.sleep(0.1)
        raise AssertionError(
            f"timed out waiting for {marker!r} in {name}; output={observed!r}"
        )

    def send(self, name: str, *keys: str) -> None:
        sent = self.run("send-keys", "-t", f"{name}:0.0", *keys)
        _require_success(sent, f"send keys to host tmux terminal {name}")

    def resize(self, name: str, size: tuple[int, int]) -> None:
        rows, columns = size
        resized = self.run(
            "resize-window",
            "-t",
            name,
            "-x",
            str(columns),
            "-y",
            str(rows),
        )
        _require_success(resized, f"resize host tmux terminal {name}")

    def wait_status(self, name: str) -> int:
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
                    return int(observed.split(":", 1)[1])
            time.sleep(0.1)
        raise AssertionError(
            f"host tmux terminal {name} did not exit; status={observed!r}"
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
        self.wait_status(name)
        _wait_process_gone(
            transport_pid,
            transport_identity,
            operation="abrupt host attachment disconnect",
        )

    def detach(self, name: str) -> None:
        self.send(name, "C-p", "C-q")
        assert self.wait_status(name) == 0, self.capture(name)

    def close(self) -> None:
        if self.server is None:
            return
        server_pid, server_identity = self.server
        killed = self.run("kill-server")
        _require_success(killed, "stop isolated host tmux server")
        _wait_process_gone(
            server_pid,
            server_identity,
            operation="isolated host tmux cleanup",
        )
        self.server = None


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
    resize_to: tuple[int, int] | None = None,
) -> None:
    terminal.start(name, argv, size=RESIZED_SIZE)
    redraw = terminal.wait_for(name, f"REDRAW {token} {label}")
    assert f"READY {token} {label}" not in redraw
    assert f"{RESIZED_SIZE[0]} {RESIZED_SIZE[1]}" in redraw
    if resize_to is not None:
        terminal.resize(name, resize_to)
        terminal.wait_for(
            name,
            f"REDRAW {token} {label} {resize_to[0]} {resize_to[1]}",
        )
    terminal.send(name, "p")
    terminal.wait_for(name, f"PULSE {token} {label}")
    terminal.detach(name)


def _preflight(
    msb: Path,
    *,
    environment: dict[str, str],
    project: Path,
) -> set[str]:
    """Read-only checks only; this must run before any sandbox creation."""

    doctor = _run(
        (str(msb), "doctor"),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    _require_success(doctor, "real Microsandbox doctor preflight")
    return _sandbox_names(msb, environment=environment, project=project)


def _sandbox_names(
    msb: Path,
    *,
    environment: dict[str, str],
    project: Path,
) -> set[str]:
    listing = _run(
        (str(msb), "list", "--format", "json"),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    _require_success(listing, "real Microsandbox list preflight")
    document = json.loads(listing.stdout)
    assert isinstance(document, list), document
    return {
        str(item["name"])
        for item in document
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def _cleanup_exact_sandbox(
    msb: Path,
    sandbox: str | None,
    *,
    environment: dict[str, str],
    project: Path,
) -> str | None:
    if sandbox is None:
        return None
    try:
        removal = _run(
            (str(msb), "rm", "--force", "--quiet", sandbox),
            cwd=project,
            environment=environment,
            timeout=180,
        )
        listing = _run(
            (str(msb), "list", "--format", "json"),
            cwd=project,
            environment=environment,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return f"exact-sandbox cleanup raised {error!r}"
    if listing.returncode != 0:
        return (
            f"cleanup list failed after rm exit={removal.returncode}: "
            f"{listing.stderr!r}"
        )
    document = json.loads(listing.stdout)
    if removal.returncode != 0:
        return (
            f"cleanup rm failed with exit={removal.returncode}: "
            f"{removal.stderr!r}"
        )
    if any(
        isinstance(item, dict) and item.get("name") == sandbox
        for item in document
    ):
        return (
            f"sandbox {sandbox!r} remains after rm exit={removal.returncode}: "
            f"{removal.stderr!r}"
        )
    return None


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
    byte=$(dd bs=1 count=1 2>/dev/null || :)
    case "$byte" in
        p) printf 'PULSE %s %s\n' "$token" "$label" ;;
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
    tmp_path: Path,
) -> None:
    msb, msb_home, image, tmux = _runtime_inputs()
    project = tmp_path / "real-detachable-project"
    home = tmp_path / "isolated-host-home"
    project.mkdir()
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".config").mkdir()
    transport_log = home / "attachment-transports"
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
    token = f"real-sessions-{os.getpid()}-{time.monotonic_ns()}"

    environment = os.environ.copy()
    source_root = Path(__file__).resolve().parents[1] / "src"
    environment.update(
        {
            "HOME": str(home),
            "MSB_HOME": str(msb_home),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(source_root),
            "SBX_DEFAULT_IMAGE": image,
            "TERM": "xterm-256color",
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

    baseline = _preflight(msb, environment=environment, project=project)
    sandbox: str | None = None
    terminal = _HostTmux(tmux, cwd=project, environment=environment)
    primary: BaseException | None = None
    primary_traceback = None
    cleanup_problem: str | None = None
    try:
        _launch_and_disconnect(
            terminal,
            "launch-first",
            _checkout_command(
                "--new",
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
            token=token,
            expected=1,
        )
        sandbox = str(first_records[0]["sandbox"])
        assert sandbox not in baseline
        first_id = str(first_records[0]["session"])

        nested_command = _checkout_command(
            "--name",
            sandbox,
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
            _checkout_command("git-sync", sandbox),
            cwd=project,
            environment=environment,
        )
        _require_success(sync_while_live, "deferred live-session Git sync")
        assert "detachable workload is still live" in sync_while_live.stdout
        assert "No Git synchronization direction was attempted." in (
            sync_while_live.stdout
        )

        _reattach_and_detach(
            terminal,
            "attach-first-redraw",
            _checkout_command("attach", sandbox, first_id),
            token=token,
            label="first",
            resize_to=INITIAL_SIZE,
        )

        _reattach_and_detach(
            terminal,
            "attach-second-redraw",
            _checkout_command("attach", sandbox, second_id),
            token=token,
            label="second",
        )

        terminal.start(
            "attach-first-exit",
            _checkout_command("attach", sandbox, first_id),
            size=INITIAL_SIZE,
        )
        terminal.wait_for("attach-first-exit", f"REDRAW {token} first")
        terminal.send("attach-first-exit", "x")
        terminal.wait_for(
            "attach-first-exit", f"EXIT {token} first exact"
        )
        assert terminal.wait_status("attach-first-exit") == 31

        remaining = _wait_for_session_records(
            project=project,
            environment=environment,
            token=token,
            expected=1,
        )
        assert remaining[0]["session"] == second_id

        terminal.start(
            "attach-second-bare",
            _checkout_command("attach"),
            size=INITIAL_SIZE,
        )
        terminal.wait_for("attach-second-bare", f"REDRAW {token} second")
        terminal.detach("attach-second-bare")

        forced = _run(
            _checkout_command("rm", "--force", sandbox),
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
                "second.forced",
            }.issubset(set(tree.stdout.splitlines())):
                proven = True
                break
        assert proven, (candidates, forced.stdout, forced.stderr)
        sandbox = None
    except BaseException as error:
        primary = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problems: list[str] = []
        try:
            terminal.close()
        except BaseException as error:
            cleanup_problems.append(f"host tmux cleanup failed: {error!r}")
        sandbox_cleanup_problem = _cleanup_exact_sandbox(
            msb,
            sandbox,
            environment=environment,
            project=project,
        )
        if sandbox_cleanup_problem is not None:
            cleanup_problems.append(sandbox_cleanup_problem)
        cleanup_problem = "; ".join(cleanup_problems) or None

    if primary is not None:
        if cleanup_problem is not None:
            raise AssertionError(
                f"primary failure: {primary!r}; cleanup also failed: "
                f"{cleanup_problem}"
            ) from primary.with_traceback(primary_traceback)
        raise primary.with_traceback(primary_traceback)
    assert cleanup_problem is None, cleanup_problem
