from __future__ import annotations

import errno
import fcntl
import json
import os
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

import libresbx.host_paste as host_paste_module


def _terminal_mode(fd):
    attributes = termios.tcgetattr(fd)
    if sys.platform == "darwin":
        # PENDIN is transient kernel bookkeeping when canonical mode changes.
        attributes[3] &= ~termios.PENDIN
    return attributes


def _process_stopped(pid):
    if sys.platform == "darwin":
        import psutil
        return psutil.Process(pid).status() == psutil.STATUS_STOPPED
    return "\nState:\tT" in Path(f"/proc/{pid}/status").read_text()
from libresbx.host_paste import (
    BRACKETED_PASTE_END,
    BRACKETED_PASTE_START,
    CLIPBOARD_TIMEOUT,
    CTRL_V,
    HostPasteDependencies,
    HostPasteResult,
    _bounded_run,
    _close_pty_resources,
    _sanitized_basename,
    bracketed_paste,
    host_paste,
    parse_local_file_list,
    run_input_pty,
)


class Fixture:
    def __init__(
        self,
        tmp_path: Path,
        *,
        targets: bytes = b"text/uri-list\nimage/png\n",
        payloads: dict[str, bytes] | None = None,
        copy_statuses: list[int] | None = None,
        readability_statuses: list[int] | None = None,
    ) -> None:
        self.tmp_path = tmp_path
        self.targets = targets
        self.payloads = payloads or {
            "text/uri-list": b"file:///host/one.txt\r\nfile:///host/two.md\r\n",
            "image/png": b"\x89PNG fixture",
        }
        self.copy_statuses = list(copy_statuses or [])
        self.readability_statuses = list(readability_statuses or [])
        self.calls: list[tuple[tuple[str, ...], float | None, int]] = []
        self.unlinked: list[str] = []

    def which(self, command: str) -> str | None:
        return f"/usr/bin/{command}" if command == "wl-paste" else None

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float | None,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]:
        argv = tuple(argv)
        self.calls.append((argv, timeout, output_limit))
        if "--list-types" in argv or "TARGETS" in argv:
            return subprocess.CompletedProcess(argv, 0, self.targets, b"discovery secret")
        if "--type" in argv:
            target = argv[argv.index("--type") + 1]
            return subprocess.CompletedProcess(
                argv, 0, self.payloads[target], b"provider secret"
            )
        if argv[1] == "copy":
            status = self.copy_statuses.pop(0) if self.copy_statuses else 0
        else:
            status = (
                self.readability_statuses.pop(0)
                if self.readability_statuses
                else 0
            )
        return subprocess.CompletedProcess(
            argv, status, b"raw host path /host/one.txt", b"copy secret"
        )

    def mkstemp(self, **kwargs: object) -> tuple[int, str]:
        path = self.tmp_path / f"stage{kwargs.get('suffix', '')}"
        return os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600), str(path)

    def unlink(self, path: str) -> None:
        self.unlinked.append(path)
        os.unlink(path)

    def deps(self) -> HostPasteDependencies:
        return HostPasteDependencies(
            which=self.which,
            run_bounded=self.run,
            mkstemp=self.mkstemp,
            unlink=self.unlink,
            token=lambda: "abc123",
        )


def _set_winsize(descriptor: int, rows: int, columns: int) -> None:
    fcntl.ioctl(
        descriptor,
        termios.TIOCSWINSZ,
        struct.pack("HHHH", rows, columns, 0, 0),
    )


def _delayed_write(
    descriptor: int, payload: bytes, delay: float = 0.1
) -> threading.Thread:
    def write() -> None:
        time.sleep(delay)
        os.write(descriptor, payload)

    thread = threading.Thread(target=write)
    thread.start()
    return thread


def test_input_pty_preserves_topology_bytes_status_and_inherited_output(
    monkeypatch, capfd
):
    host_master, host_slave = os.openpty()
    _set_winsize(host_slave, 41, 113)
    original_mode = _terminal_mode(host_slave)
    stdout_identity = (os.fstat(1).st_dev, os.fstat(1).st_ino)
    stderr_identity = (os.fstat(2).st_dev, os.fstat(2).st_ino)
    paste_calls = 0
    writes: list[bytes] = []
    real_write_all = host_paste_module._write_all

    def transaction() -> HostPasteResult:
        nonlocal paste_calls
        paste_calls += 1
        return HostPasteResult((b"<paste-one>", b"<paste-two>"), False)

    def recording_write(descriptor: int, payload: bytes) -> bool:
        writes.append(payload)
        return real_write_all(descriptor, payload)

    monkeypatch.setattr(host_paste_module, "_write_all", recording_write)
    incoming = b"plain\x03bytes" + CTRL_V + b"\x1b[200~text\x1b[201~"
    expected = b"plain\x03bytes<paste-one><paste-two>\x1b[200~text\x1b[201~"
    child = (
        "import json, os, tty; "
        "tty.setraw(0); "
        f"expected={expected!r}; data=b''; "
        "\nwhile len(data) < len(expected): data += os.read(0, len(expected)-len(data))\n"
        "window=os.get_terminal_size(0); size=[window.lines, window.columns]; "
        "result={'data': data.hex(), 'tty': os.isatty(0), "
        "'session': os.getsid(0)==os.getpid(), "
        "'foreground': os.tcgetpgrp(0)==os.getpgrp(), "
        "'size': size, "
        "'stdout': [os.fstat(1).st_dev, os.fstat(1).st_ino], "
        "'stderr': [os.fstat(2).st_dev, os.fstat(2).st_ino]}; "
        "print(json.dumps(result), flush=True); "
        "os.write(2, b'direct-stderr\\n'); "
        "raise SystemExit(17)"
    )
    writer = _delayed_write(host_master, incoming)
    try:
        returncode = run_input_pty(
            (sys.executable, "-c", child),
            environment=dict(os.environ),
            paste=transaction,
            input_fd=host_slave,
        )
        writer.join()
        captured = capfd.readouterr()
        result = json.loads(captured.out)

        assert returncode == 17
        assert result == {
            "data": expected.hex(),
            "tty": True,
            "session": True,
            "foreground": True,
            "size": [41, 113],
            "stdout": list(stdout_identity),
            "stderr": list(stderr_identity),
        }
        assert captured.err == "direct-stderr\n"
        assert paste_calls == 1
        assert b"<paste-one>" in writes
        assert b"<paste-two>" in writes
        assert writes.index(b"<paste-one>") + 1 == writes.index(b"<paste-two>")
        assert _terminal_mode(host_slave) == original_mode
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_preserves_split_bracketed_paste_and_intercepts_outside_ctrl_v(
    monkeypatch, capfd
):
    host_master, host_slave = os.openpty()
    real_read = host_paste_module.os.read
    paste_calls = 0

    def one_byte_host_reads(descriptor: int, size: int) -> bytes:
        if descriptor == host_slave:
            size = 1
        return real_read(descriptor, size)

    def transaction() -> HostPasteResult:
        nonlocal paste_calls
        paste_calls += 1
        return HostPasteResult((b"<path>",), False)

    monkeypatch.setattr(host_paste_module.os, "read", one_byte_host_reads)
    protected = BRACKETED_PASTE_START + b"text" + CTRL_V + BRACKETED_PASTE_END
    incoming = b"A" + CTRL_V + protected + CTRL_V + b"Z"
    expected = b"A<path>" + protected + b"<path>Z"
    child = (
        "import os, tty; tty.setraw(0); "
        f"expected={expected!r}; data=b''; "
        "\nwhile len(data) < len(expected): data += os.read(0, len(expected)-len(data))\n"
        "print(data.hex(), flush=True)"
    )
    writer = _delayed_write(host_master, incoming)
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=transaction,
                input_fd=host_slave,
            )
            == 0
        )
        writer.join()
        assert capfd.readouterr().out == f"{expected.hex()}\n"
        assert paste_calls == 2
    finally:
        os.close(host_master)
        os.close(host_slave)


@pytest.mark.parametrize("payload", [b"\x1b", b"\x1b[2"])
def test_input_pty_flushes_idle_partial_paste_prefix_promptly(payload, capfd):
    host_master, host_slave = os.openpty()
    child = (
        "import os, tty; tty.setraw(0); "
        f"payload=os.read(0, {len(payload)}); print(payload.hex(), flush=True)"
    )
    writer = _delayed_write(host_master, payload)
    started = time.monotonic()
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == 0
        )
        writer.join()
        assert time.monotonic() - started < 1.0
        assert capfd.readouterr().out == f"{payload.hex()}\n"
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_drains_slave_control_output_without_proxying_it(capfd):
    host_master, host_slave = os.openpty()
    child = (
        "import os, tty; "
        "terminal=os.open('/dev/tty', os.O_WRONLY); "
        "payload=b'x'*(1024*1024); "
        "\nwhile payload:\n"
        " written=os.write(terminal, payload); payload=payload[written:]\n"
        "os.close(terminal); tty.setraw(0); "
        "value=os.read(0, 1); print('direct:' + value.decode(), flush=True)"
    )
    writer = _delayed_write(host_master, b"q", delay=0.2)
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == 0
        )
        writer.join()
        captured = capfd.readouterr()
        assert captured.out == "direct:q\n"
        assert captured.err == ""
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_propagates_changed_window_size(capfd):
    host_master, host_slave = os.openpty()
    _set_winsize(host_slave, 20, 60)
    parent_pid = os.getpid()
    child = (
        "import json, os, signal; "
        "\ndef size():\n"
        " value=os.get_terminal_size(0); return [value.lines, value.columns]\n"
        "print(json.dumps(['initial', *size()]), flush=True); "
        "\ndef resized(*_):\n"
        " print(json.dumps(['changed', *size()]), flush=True); "
        " raise SystemExit(0)\n"
        "signal.signal(signal.SIGWINCH, resized); "
        "\nwhile True: signal.pause()\n"
    )

    def resize() -> None:
        time.sleep(0.2)
        _set_winsize(host_slave, 52, 132)
        os.kill(parent_pid, signal.SIGWINCH)

    driver = threading.Thread(target=resize)
    driver.start()
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == 0
        )
        driver.join()
        assert [json.loads(line) for line in capfd.readouterr().out.splitlines()] == [
            ["initial", 20, 60],
            ["changed", 52, 132],
        ]
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_forwards_external_signal_and_restores_terminal():
    host_master, host_slave = os.openpty()
    original_mode = _terminal_mode(host_slave)
    parent_pid = os.getpid()
    child = "import signal; signal.pause()"

    def terminate() -> None:
        time.sleep(0.2)
        os.kill(parent_pid, signal.SIGTERM)

    driver = threading.Thread(target=terminate)
    driver.start()
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == -signal.SIGTERM
        )
        driver.join()
        assert _terminal_mode(host_slave) == original_mode
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_preserves_literal_veof_and_ctrl_z_in_child_raw_mode(capfd):
    host_master, host_slave = os.openpty()
    original_mode = _terminal_mode(host_slave)
    child = (
        "import os, tty; tty.setraw(0); data=os.read(0, 2); "
        "print(data.hex(), flush=True)"
    )
    writer = _delayed_write(host_master, b"\x04\x1a")
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == 0
        )
        writer.join()
        assert capfd.readouterr().out == "041a\n"
        assert _terminal_mode(host_slave) == original_mode
    finally:
        os.close(host_master)
        os.close(host_slave)


@pytest.mark.parametrize("child_raw", [False, True])
def test_input_pty_models_host_eof_as_terminal_hangup(
    tmp_path, child_raw, capfd, monkeypatch
):
    host_master, host_slave = os.openpty()
    original_mode = _terminal_mode(host_slave)
    real_read = host_paste_module.os.read
    ready = tmp_path / ("raw.ready" if child_raw else "canonical.ready")
    setup = "tty.setraw(0); " if child_raw else ""
    child = (
        "import os, pathlib, tty; "
        f"{setup}"
        f"pathlib.Path({str(ready)!r}).write_text('ready'); "
        "os.read(0, 1)"
    )

    def read(descriptor: int, size: int) -> bytes:
        if descriptor == host_slave and ready.exists():
            return b""
        return real_read(descriptor, size)

    def send_eof() -> None:
        deadline = time.monotonic() + 3
        while not ready.exists():
            if time.monotonic() >= deadline:
                return
            time.sleep(0.01)
        os.write(host_master, b"wake-eof")

    monkeypatch.setattr(host_paste_module.os, "read", read)
    driver = threading.Thread(target=send_eof)
    driver.start()
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == -signal.SIGHUP
        )
        driver.join()
        assert ready.exists()
        assert capfd.readouterr().out == ""
        assert _terminal_mode(host_slave) == original_mode
    finally:
        driver.join()
        os.close(host_master)
        os.close(host_slave)


@pytest.mark.skipif(sys.platform != "linux", reason="validates Linux PTY hangup or Linux guest ownership semantics")
def test_input_pty_handles_actual_host_terminal_hangup_in_child_raw_mode(
    tmp_path, monkeypatch
):
    host_master, host_slave = os.openpty()
    host_master_open = True
    ready = tmp_path / "actual-hangup.ready"
    result_path = tmp_path / "actual-hangup.json"
    opened: list[int] = []
    real_openpty = host_paste_module.os.openpty

    def openpty() -> tuple[int, int]:
        descriptors = real_openpty()
        opened.extend(descriptors)
        return descriptors

    def hang_up_host() -> None:
        nonlocal host_master_open
        deadline = time.monotonic() + 3
        while not ready.exists():
            if time.monotonic() >= deadline:
                return
            time.sleep(0.01)
        os.close(host_master)
        host_master_open = False

    monkeypatch.setattr(host_paste_module.os, "openpty", openpty)
    child = (
        "import errno, json, os, pathlib, signal, termios, tty; "
        "seen=False; "
        "\ndef observed(*_):\n global seen; seen=True\n"
        "signal.signal(signal.SIGHUP, observed); tty.setraw(0); "
        "terminal=os.isatty(0); attributes=termios.tcgetattr(0); "
        "raw=not bool(attributes[3] & (termios.ICANON | termios.ECHO)); "
        f"pathlib.Path({str(ready)!r}).write_text('ready'); "
        "\ntry:\n payload=os.read(0, 1); number=None; encoded=payload.hex()\n"
        "except OSError as error:\n number=error.errno; encoded=None\n"
        "hangup=encoded == '' or number == errno.EIO; "
        f"pathlib.Path({str(result_path)!r}).write_text(json.dumps({{"
        "'terminal': terminal, 'raw': raw, "
        "'payload': encoded, 'errno': number, 'sighup': seen, "
        "'hangup': hangup})); "
        "raise SystemExit(41 if hangup else 42)"
    )
    driver = threading.Thread(target=hang_up_host)
    driver.start()
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == 41
        )
        driver.join()
        assert ready.exists()
        evidence = json.loads(result_path.read_text())
        assert evidence["terminal"] is True
        assert evidence["raw"] is True
        assert isinstance(evidence["sighup"], bool)
        assert evidence["hangup"] is True
        assert (
            evidence["payload"] == "" and evidence["errno"] is None
        ) or (
            evidence["payload"] is None and evidence["errno"] == errno.EIO
        )
        with pytest.raises(termios.error) as hung_up:
            _terminal_mode(host_slave)
        assert hung_up.value.args[0] == errno.EIO
        for descriptor in opened:
            with pytest.raises(OSError):
                os.fstat(descriptor)
    finally:
        driver.join()
        if host_master_open:
            os.close(host_master)
        os.close(host_slave)


def test_input_pty_restores_terminal_and_closes_descriptors_on_start_error(
    monkeypatch
):
    host_master, host_slave = os.openpty()
    original_mode = _terminal_mode(host_slave)
    opened: list[int] = []
    real_openpty = host_paste_module.os.openpty

    def openpty() -> tuple[int, int]:
        descriptors = real_openpty()
        opened.extend(descriptors)
        return descriptors

    monkeypatch.setattr(host_paste_module.os, "openpty", openpty)
    try:
        with pytest.raises(OSError):
            run_input_pty(
                ("/definitely/missing/libresbx-child",),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
        assert _terminal_mode(host_slave) == original_mode
        assert len(opened) == 2
        for descriptor in opened:
            with pytest.raises(OSError):
                os.fstat(descriptor)
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_treats_injection_after_child_exit_as_cleanup():
    host_master, host_slave = os.openpty()

    def transaction() -> HostPasteResult:
        time.sleep(0.2)
        return HostPasteResult((b"too-late",), False)

    writer = _delayed_write(host_master, CTRL_V, delay=0.01)
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", "import time; time.sleep(0.05)"),
                environment=dict(os.environ),
                paste=transaction,
                input_fd=host_slave,
            )
            == 0
        )
        writer.join()
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_silently_forwards_native_paste_on_transaction_error(capfd):
    host_master, host_slave = os.openpty()

    def transaction() -> HostPasteResult:
        raise RuntimeError("private provider output")

    child = (
        "import os, tty; tty.setraw(0); "
        "value=os.read(0, 1); print(value.hex(), flush=True)"
    )
    writer = _delayed_write(host_master, CTRL_V)
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", child),
                environment=dict(os.environ),
                paste=transaction,
                input_fd=host_slave,
            )
            == 0
        )
        writer.join()
        captured = capfd.readouterr()
        assert captured.out == f"{CTRL_V.hex()}\n"
        assert captured.err == ""
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_closes_owned_descriptors_after_normal_exit(monkeypatch):
    host_master, host_slave = os.openpty()
    opened: list[int] = []
    real_openpty = host_paste_module.os.openpty

    def openpty() -> tuple[int, int]:
        descriptors = real_openpty()
        opened.extend(descriptors)
        return descriptors

    monkeypatch.setattr(host_paste_module.os, "openpty", openpty)
    try:
        assert (
            run_input_pty(
                (sys.executable, "-c", "pass"),
                environment=dict(os.environ),
                paste=lambda: HostPasteResult((), True),
                input_fd=host_slave,
            )
            == 0
        )
        assert len(opened) == 2
        for descriptor in opened:
            with pytest.raises(OSError):
                os.fstat(descriptor)
    finally:
        os.close(host_master)
        os.close(host_slave)


def test_pty_resource_cleanup_attempts_every_close_after_failures(monkeypatch):
    slave_fd, master_fd = os.pipe()
    close_calls: list[int] = []
    real_close = os.close

    class CloseFailure(RuntimeError):
        pass

    class FailingSelector:
        def close(self) -> None:
            raise CloseFailure("selector close failed")

    def close(descriptor: int) -> None:
        close_calls.append(descriptor)
        if descriptor == slave_fd:
            raise CloseFailure("slave close failed")
        real_close(descriptor)

    monkeypatch.setattr(host_paste_module.os, "close", close)
    try:
        with pytest.raises(CloseFailure, match="slave close failed"):
            _close_pty_resources(FailingSelector(), slave_fd, master_fd)
        assert close_calls == [slave_fd, master_fd]
        with pytest.raises(OSError):
            os.fstat(master_fd)
    finally:
        real_close(slave_fd)


def test_input_pty_coordinates_job_control_suspend_and_resume(tmp_path):
    host_master, host_slave = os.openpty()
    original_mode = _terminal_mode(host_slave)
    child_pid_path = tmp_path / "job-control-child.pid"
    child = (
        "import os, pathlib, signal; "
        "\ndef resumed(*_):\n"
        " print('child-resumed', flush=True); raise SystemExit(23)\n"
        "signal.signal(signal.SIGCONT, resumed); "
        f"pathlib.Path({str(child_pid_path)!r}).write_text(str(os.getpid())); "
        "\nwhile True: signal.pause()\n"
    )
    worker = (
        "import os, sys; "
        "from libresbx.host_paste import HostPasteResult, run_input_pty; "
        f"child={child!r}; "
        "status=run_input_pty("
        "(sys.executable, '-c', child), environment=dict(os.environ), "
        "paste=lambda: HostPasteResult((), True), input_fd=int(sys.argv[1])); "
        "print(f'runner-status:{status}', flush=True)"
    )
    process = subprocess.Popen(
        (sys.executable, "-c", worker, str(host_slave)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        pass_fds=(host_slave,),
        preexec_fn=os.setpgrp,
        env={**os.environ, "PYTHONPATH": "src"},
    )
    try:
        deadline = time.monotonic() + 3
        while not child_pid_path.exists():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("PTY child did not become ready")
            time.sleep(0.01)
        child_pid = int(child_pid_path.read_text())

        os.kill(process.pid, signal.SIGTSTP)
        stopped_status = 0
        deadline = time.monotonic() + 3
        while not os.WIFSTOPPED(stopped_status):
            waited, stopped_status = os.waitpid(
                process.pid, os.WNOHANG | os.WUNTRACED
            )
            if waited == 0:
                if time.monotonic() >= deadline:
                    pytest.fail("PTY parent did not stop for job control")
                time.sleep(0.01)
        assert os.WSTOPSIG(stopped_status) == signal.SIGTSTP
        assert _terminal_mode(host_slave) == original_mode
        assert _process_stopped(child_pid)

        os.kill(process.pid, signal.SIGCONT)
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0
        assert stdout.splitlines() == ["child-resumed", "runner-status:23"]
        assert stderr == ""
        assert _terminal_mode(host_slave) == original_mode
    finally:
        if process.poll() is None:
            os.kill(process.pid, signal.SIGCONT)
            process.kill()
            process.wait()
        os.close(host_master)
        os.close(host_slave)


def test_input_pty_cancels_suspend_when_sigcont_wins_preparation_race(tmp_path):
    host_master, host_slave = os.openpty()
    child_pid_path = tmp_path / "early-cont-child.pid"
    window_path = tmp_path / "early-cont-window"
    release_path = tmp_path / "early-cont-release"
    child = (
        "import os, pathlib, signal; "
        "\ndef resumed(*_):\n"
        " print('child-resumed', flush=True); raise SystemExit(29)\n"
        "signal.signal(signal.SIGCONT, resumed); "
        f"pathlib.Path({str(child_pid_path)!r}).write_text(str(os.getpid())); "
        "\nwhile True: signal.pause()\n"
    )
    worker = (
        "import os, pathlib, signal, sys, time; "
        "import libresbx.host_paste as hp; "
        "real_signal=hp.signal.signal; "
        f"window=pathlib.Path({str(window_path)!r}); "
        f"release=pathlib.Path({str(release_path)!r}); "
        "\ndef synchronized_signal(received, handler):\n"
        " if received == signal.SIGTSTP and handler is signal.SIG_DFL:\n"
        "  window.write_text('ready')\n"
        "  while not release.exists(): time.sleep(0.005)\n"
        " return real_signal(received, handler)\n"
        "hp.signal.signal=synchronized_signal\n"
        f"child={child!r}\n"
        "status=hp.run_input_pty("
        "(sys.executable, '-c', child), environment=dict(os.environ), "
        "paste=lambda: hp.HostPasteResult((), True), input_fd=int(sys.argv[1]))\n"
        "print(f'runner-status:{status}', flush=True)"
    )
    process = subprocess.Popen(
        (sys.executable, "-c", worker, str(host_slave)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        pass_fds=(host_slave,),
        preexec_fn=os.setpgrp,
        env={**os.environ, "PYTHONPATH": "src"},
    )
    try:
        deadline = time.monotonic() + 3
        while not child_pid_path.exists():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("PTY child did not become ready")
            time.sleep(0.01)

        os.kill(process.pid, signal.SIGTSTP)
        while not window_path.exists():
            assert process.poll() is None
            if time.monotonic() >= deadline:
                pytest.fail("suspend preparation window was not reached")
            time.sleep(0.005)
        child_pid = int(child_pid_path.read_text())
        assert _process_stopped(child_pid)

        os.kill(process.pid, signal.SIGCONT)
        time.sleep(0.02)
        release_path.write_text("continue observed")
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0
        assert stdout.splitlines() == ["child-resumed", "runner-status:29"]
        assert stderr == ""
    finally:
        if process.poll() is None:
            os.kill(process.pid, signal.SIGCONT)
            process.kill()
            process.wait()
        os.close(host_master)
        os.close(host_slave)


@pytest.mark.parametrize(
    ("mime_type", "payload", "expected"),
    [
        (
            "text/uri-list",
            b"# note\r\nfile:///tmp/a%20b\r\nfile://localhost/tmp/c\n\n",
            ("/tmp/a b", "/tmp/c"),
        ),
        (
            "x-special/gnome-copied-files",
            b"copy\nfile:///tmp/a\nfile:///tmp/b\n",
            ("/tmp/a", "/tmp/b"),
        ),
        (
            "x-special/gnome-copied-files",
            b"cut\r\nfile:///tmp/a\r\n",
            ("/tmp/a",),
        ),
    ],
)
def test_parse_local_file_list_accepts_only_local_file_uris(
    mime_type, payload, expected
):
    assert parse_local_file_list(payload, mime_type) == expected


@pytest.mark.parametrize(
    ("mime_type", "payload"),
    [
        ("text/plain", b"file:///tmp/a"),
        ("text/uri-list", b"https://example.test/a"),
        ("text/uri-list", b"file://remote/tmp/a"),
        ("text/uri-list", b"file:///tmp/a\nnot a uri"),
        ("text/uri-list", b"file:///tmp/a?query"),
        ("text/uri-list", b"file:///tmp/a#fragment"),
        ("text/uri-list", b"file:///tmp/%00"),
        ("text/uri-list", b"file:///tmp/%ZZ"),
        ("text/uri-list", b"file:///tmp/a\0"),
        ("text/uri-list", b"file:///tmp/a\rfile:///tmp/b"),
        ("text/uri-list", b"file:///tmp/a\vfile:///tmp/b"),
        ("text/uri-list", b"file:///tmp/a\ffile:///tmp/b"),
        ("text/uri-list", b" file:///tmp/a"),
        ("text/uri-list", b"\tfile:///tmp/a"),
        ("text/uri-list", b"file:/tmp/a"),
        ("text/uri-list", b"file:///tmp/%1f"),
        ("text/uri-list", b"file:///tmp/%7f"),
        ("text/uri-list", b"\xff"),
        ("x-special/gnome-copied-files", b"move\nfile:///tmp/a"),
        ("x-special/gnome-copied-files", b"copy\n#not-a-comment"),
        ("text/uri-list", b"\n# only comments\n"),
    ],
)
def test_parse_local_file_list_rejects_invalid_or_mixed_lists(mime_type, payload):
    assert parse_local_file_list(payload, mime_type) is None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("/private/customer report.txt", "customer_report.txt"),
        ("/private/-leading-dash", "_leading-dash"),
        ("/private/...", "item"),
        ("/", "item"),
        ("/private/project/", "project"),
        ("/private/back\\slash?.txt", "back_slash_.txt"),
        ("/private/control\tname", "control_name"),
        ("/private/bad\udcffname", "bad_name"),
        ("/private/résumé.txt", "r_sum_.txt"),
        (f"/private/{'a' * 120}.txt", "a" * 96),
        (f"/private/{'.' * 96}a", "item"),
        ("/discarded/directory/leaf.txt", "leaf.txt"),
    ],
)
def test_sanitized_basename_is_safe_bounded_and_leaf_only(source, expected):
    assert _sanitized_basename(source) == expected


@pytest.mark.parametrize(
    ("uri", "source", "basename"),
    [
        ("file:///host/project/", "/host/project/", "project"),
        (
            f"file:///host/{'.' * 96}a",
            f"/host/{'.' * 96}a",
            "item",
        ),
    ],
)
def test_file_transaction_uses_normalized_sanitized_basename(
    tmp_path, uri, source, basename
):
    fixture = Fixture(
        tmp_path,
        payloads={"text/uri-list": f"{uri}\n".encode()},
    )

    result = host_paste("active", dependencies=fixture.deps())

    copy = next(call for call in fixture.calls if call[0][1] == "copy")
    guest_path = f"/tmp/pasted-abc123-{basename}"
    assert copy[0] == ("msb", "copy", source, f"active:{guest_path}")
    assert result.sequences == (bracketed_paste(guest_path),)


def test_file_target_precedes_png_and_copies_sequentially(tmp_path):
    fixture = Fixture(tmp_path)
    result = host_paste("only-active", dependencies=fixture.deps())

    copies = [call for call in fixture.calls if call[0][1] == "copy"]
    assert [call[0] for call in copies] == [
        (
            "msb",
            "copy",
            "/host/one.txt",
            "only-active:/tmp/pasted-abc123-1-one.txt",
        ),
        (
            "msb",
            "copy",
            "/host/two.md",
            "only-active:/tmp/pasted-abc123-2-two.md",
        ),
    ]
    assert all(call[1] is None for call in copies)
    readability = [call for call in fixture.calls if call[0][1] == "exec"]
    assert [call[0] for call in readability] == [
        (
            "msb",
            "exec",
            "--no-tty",
            "--quiet",
            "--user",
            "root",
            "only-active",
            "--",
            "chmod",
            "-R",
            "a+rX",
            "--",
            "/tmp/pasted-abc123-1-one.txt",
        ),
        (
            "msb",
            "exec",
            "--no-tty",
            "--quiet",
            "--user",
            "root",
            "only-active",
            "--",
            "chmod",
            "-R",
            "a+rX",
            "--",
            "/tmp/pasted-abc123-2-two.md",
        ),
    ]
    assert all(call[1] is None for call in readability)
    assert result.forward_native is False
    assert result.sequences == (
        bracketed_paste("/tmp/pasted-abc123-1-one.txt"),
        bracketed_paste("/tmp/pasted-abc123-2-two.md"),
    )
    assert all(
        b"/host/" not in sequence
        and b"secret" not in sequence
        and sequence.startswith(BRACKETED_PASTE_START)
        and sequence.endswith(BRACKETED_PASTE_END)
        for sequence in result.sequences
    )


@pytest.mark.parametrize("directory_tree", [False, True], ids=["file", "directory"])
@pytest.mark.skipif(sys.platform != "linux", reason="validates Linux PTY hangup or Linux guest ownership semantics")
def test_root_mode_copy_becomes_accessible_to_managed_guest_user(
    tmp_path, directory_tree
):
    source = "/host/tree" if directory_tree else "/host/one.txt"
    guest_path = (
        "/tmp/pasted-abc123-tree"
        if directory_tree
        else "/tmp/pasted-abc123-one.txt"
    )
    fixture = Fixture(
        tmp_path,
        payloads={"text/uri-list": f"file://{source}\n".encode()},
    )
    guest_copy = tmp_path / "guest-copy"
    nested_copy = guest_copy / "nested" / "file.txt"
    modes_before_correction: list[tuple[int, ...]] = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        if argv[1] == "copy":
            if directory_tree:
                nested_copy.parent.mkdir(parents=True)
                nested_copy.write_bytes(b"clipboard file")
                nested_copy.chmod(0o600)
                nested_copy.parent.chmod(0o700)
                guest_copy.chmod(0o700)
            else:
                guest_copy.write_bytes(b"clipboard file")
                guest_copy.chmod(0o600)
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if argv[1] == "exec":
            paths = (
                (guest_copy, nested_copy.parent, nested_copy)
                if directory_tree
                else (guest_copy,)
            )
            modes_before_correction.append(
                tuple(path.stat().st_mode & 0o777 for path in paths)
            )
            corrected = subprocess.run(
                (*argv[-5:-1], str(guest_copy)),
                check=False,
                capture_output=True,
            )
            return subprocess.CompletedProcess(
                argv,
                corrected.returncode,
                corrected.stdout,
                corrected.stderr,
            )
        return fixture.run(argv, **kwargs)

    dependencies = HostPasteDependencies(
        which=fixture.which,
        run_bounded=run,
        token=lambda: "abc123",
    )
    result = host_paste("active", dependencies=dependencies)

    if directory_tree:
        assert modes_before_correction == [(0o700, 0o700, 0o600)]
        assert guest_copy.stat().st_mode & 0o555 == 0o555
        assert nested_copy.parent.stat().st_mode & 0o555 == 0o555
        assert nested_copy.stat().st_mode & 0o444 == 0o444
    else:
        assert modes_before_correction == [(0o600,)]
        assert guest_copy.stat().st_mode & 0o444 == 0o444
    assert result.sequences == (bracketed_paste(guest_path),)


def test_partial_copy_success_keeps_order_and_swallows_native_paste(tmp_path):
    fixture = Fixture(tmp_path, copy_statuses=[7, 0])
    result = host_paste("active", dependencies=fixture.deps())
    assert result.forward_native is False
    assert result.sequences == (
        bracketed_paste("/tmp/pasted-abc123-2-two.md"),
    )


def test_readability_failure_skips_item_and_continues(tmp_path):
    fixture = Fixture(tmp_path, readability_statuses=[7, 0])
    result = host_paste("active", dependencies=fixture.deps())

    assert result.forward_native is False
    assert result.sequences == (
        bracketed_paste("/tmp/pasted-abc123-2-two.md"),
    )


def test_zero_readability_success_forwards_native_ctrl_v(tmp_path):
    fixture = Fixture(
        tmp_path,
        payloads={"text/uri-list": b"file:///host/one.txt\n"},
        readability_statuses=[7],
    )
    result = host_paste("active", dependencies=fixture.deps())

    assert result.forward_native is True
    assert result.sequences == ()


@pytest.mark.parametrize("statuses", [[4], [4, 5]])
def test_zero_copy_success_forwards_native_ctrl_v(tmp_path, statuses):
    payload = (
        b"file:///host/one.txt\n"
        if len(statuses) == 1
        else b"file:///host/one.txt\nfile:///host/two.md\n"
    )
    fixture = Fixture(
        tmp_path,
        payloads={"text/uri-list": payload},
        copy_statuses=statuses,
    )
    result = host_paste("active", dependencies=fixture.deps())
    assert result.forward_native is True
    assert result.sequences == ()


def test_png_is_safely_staged_and_always_removed(tmp_path):
    fixture = Fixture(
        tmp_path,
        targets=b"image/png\n",
        payloads={"image/png": b"\x89PNG private pixels"},
        readability_statuses=[9],
    )
    result = host_paste("active", dependencies=fixture.deps())
    copy = next(call for call in fixture.calls if call[0][1] == "copy")
    staging = copy[0][2]
    assert copy[0][3] == "active:/tmp/pasted-abc123.png"
    assert copy[1] is None
    assert fixture.unlinked == [staging]
    assert not Path(staging).exists()
    assert result.forward_native is True


@pytest.mark.parametrize(
    ("targets", "payloads"),
    [
        (b"text/plain\n", {}),
        (b"", {}),
        (b"text/uri-list\n", {"text/uri-list": b"invalid"}),
        (b"image/png\n", {"image/png": b""}),
    ],
)
def test_unsupported_empty_or_invalid_clipboard_is_native_fallback(
    tmp_path, targets, payloads
):
    fixture = Fixture(tmp_path, targets=targets, payloads=payloads)
    result = host_paste("active", dependencies=fixture.deps())
    assert result.forward_native is True
    assert result.sequences == ()
    assert not any(call[0][1] == "copy" for call in fixture.calls)


def test_missing_reader_performs_no_process_calls(tmp_path):
    fixture = Fixture(tmp_path)
    dependencies = HostPasteDependencies(
        which=lambda _command: None,
        run_bounded=fixture.run,
        token=lambda: "abc123",
    )
    assert host_paste("active", dependencies=dependencies).forward_native is True
    assert fixture.calls == []


def test_clipboard_calls_are_one_shot_bounded_and_transfers_have_no_timeout(tmp_path):
    fixture = Fixture(tmp_path)
    host_paste("active", dependencies=fixture.deps())
    assert len(fixture.calls) == 6
    assert fixture.calls[0][1] == CLIPBOARD_TIMEOUT
    assert fixture.calls[1][1] == CLIPBOARD_TIMEOUT
    assert all(call[1] is None for call in fixture.calls[2:])


def test_tool_failures_are_silent_native_fallback(tmp_path):
    fixture = Fixture(tmp_path)

    def fail(_argv, **_kwargs):
        raise subprocess.TimeoutExpired(("wl-paste",), CLIPBOARD_TIMEOUT)

    dependencies = HostPasteDependencies(
        which=fixture.which,
        run_bounded=fail,
        token=lambda: "abc123",
    )
    result = host_paste("active", dependencies=dependencies)
    assert result.forward_native is True
    assert result.sequences == ()


def test_png_staging_failure_is_silent_native_fallback(tmp_path):
    fixture = Fixture(
        tmp_path,
        targets=b"image/png\n",
        payloads={"image/png": b"\x89PNG private pixels"},
    )

    def fail_staging(**_kwargs):
        raise OSError("private host detail")

    dependencies = HostPasteDependencies(
        which=fixture.which,
        run_bounded=fixture.run,
        mkstemp=fail_staging,
        token=lambda: "abc123",
    )
    result = host_paste("active", dependencies=dependencies)
    assert result.forward_native is True
    assert result.sequences == ()
    assert not any(call[0][1] == "copy" for call in fixture.calls)


def test_copy_process_exception_skips_item_and_continues(tmp_path):
    fixture = Fixture(tmp_path)
    copy_number = 0

    def run(argv, **kwargs):
        nonlocal copy_number
        if len(argv) > 1 and argv[1] == "copy":
            copy_number += 1
            if copy_number == 1:
                raise OSError("copy provider secret")
        return fixture.run(argv, **kwargs)

    dependencies = HostPasteDependencies(
        which=fixture.which,
        run_bounded=run,
        token=lambda: "abc123",
    )
    result = host_paste("active", dependencies=dependencies)
    assert result.forward_native is False
    assert result.sequences == (
        bracketed_paste("/tmp/pasted-abc123-2-two.md"),
    )


def test_xclip_is_used_shell_free_when_wayland_reader_is_missing(tmp_path):
    fixture = Fixture(tmp_path)

    def which(command):
        return "/usr/bin/xclip" if command == "xclip" else None

    dependencies = HostPasteDependencies(
        which=which,
        run_bounded=fixture.run,
        mkstemp=fixture.mkstemp,
        unlink=fixture.unlink,
        token=lambda: "abc123",
    )
    host_paste("active", dependencies=dependencies)
    assert fixture.calls[0][0] == (
        "/usr/bin/xclip",
        "-selection",
        "clipboard",
        "-t",
        "TARGETS",
        "-o",
    )
    assert fixture.calls[1][0][-3:] == ("-t", "text/uri-list", "-o")


def test_bounded_run_captures_normal_subprocess_output():
    threads_before = set(threading.enumerate())
    completed = _bounded_run(
        (
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(b'out'); "
            "sys.stderr.buffer.write(b'err')",
        ),
        timeout=1.0,
        output_limit=32,
    )
    assert completed.returncode == 0
    assert completed.stdout == b"out"
    assert completed.stderr == b"err"
    assert set(threading.enumerate()) == threads_before


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_bounded_run_stops_subprocess_on_output_overflow(stream):
    completed = _bounded_run(
        (
            sys.executable,
            "-c",
            f"import sys; sys.{stream}.buffer.write(b'x' * 4096); "
            f"sys.{stream}.flush()",
        ),
        timeout=1.0,
        output_limit=31,
    )
    assert completed.returncode != 0
    assert len(getattr(completed, stream)) == 32


def test_bounded_run_timeout_kills_and_reaps_direct_process(tmp_path):
    pid_path = tmp_path / "direct.pid"
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _bounded_run(
            (
                sys.executable,
                "-c",
                "import os, pathlib, time; "
                f"pathlib.Path({str(pid_path)!r}).write_text(str(os.getpid())); "
                "time.sleep(10)",
            ),
            timeout=0.2,
            output_limit=32,
        )
    assert time.monotonic() - started < 1.0
    pid = int(pid_path.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_bounded_run_deadline_includes_descendant_pipe_drain(tmp_path):
    pid_path = tmp_path / "descendant.pid"
    descendant = (
        "import os, pathlib, time; "
        f"pathlib.Path({str(pid_path)!r}).write_text(str(os.getpid())); "
        "time.sleep(10)"
    )
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _bounded_run(
            (
                sys.executable,
                "-c",
                "import subprocess, sys; "
                f"subprocess.Popen([sys.executable, '-c', {descendant!r}]); "
                "print('direct child exited')",
            ),
            timeout=0.2,
            output_limit=128,
        )
    assert time.monotonic() - started < 1.0
    pid = int(pid_path.read_text())
    status_path = Path(f"/proc/{pid}/status")
    for _ in range(50):
        if not status_path.exists() or "\nState:\tZ" in status_path.read_text():
            break
        time.sleep(0.01)
    else:
        pytest.fail("pipe-inheriting descendant survived process-group termination")


def test_bounded_run_promptly_cleans_up_after_selector_failure(monkeypatch):
    class SelectorFailure(RuntimeError):
        pass

    class FailingSelector:
        def __init__(self) -> None:
            self.registered: dict[object, object] = {}
            self.closed = False

        def register(self, stream, _events, destination) -> None:
            self.registered[stream] = destination

        def get_map(self) -> dict[object, object]:
            return self.registered

        def select(self, _timeout=None):
            raise SelectorFailure("injected selector failure")

        def close(self) -> None:
            self.closed = True

    selectors_created: list[FailingSelector] = []
    processes: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def selector_factory() -> FailingSelector:
        selector = FailingSelector()
        selectors_created.append(selector)
        return selector

    def recording_popen(*args, **kwargs) -> subprocess.Popen[bytes]:
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(
        host_paste_module.selectors, "DefaultSelector", selector_factory
    )
    monkeypatch.setattr(host_paste_module.subprocess, "Popen", recording_popen)

    started = time.monotonic()
    with pytest.raises(SelectorFailure, match="injected selector failure"):
        _bounded_run(
            (sys.executable, "-c", "import time; time.sleep(10)"),
            timeout=None,
            output_limit=32,
        )

    assert time.monotonic() - started < 1.0
    assert len(processes) == 1
    assert processes[0].poll() is not None
    assert processes[0].stdout is not None and processes[0].stdout.closed
    assert processes[0].stderr is not None and processes[0].stderr.closed
    assert len(selectors_created) == 1
    assert selectors_created[0].closed is True
