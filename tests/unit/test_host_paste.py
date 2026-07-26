from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

import libresbx.host_paste as host_paste_module
from libresbx.host_paste import (
    BRACKETED_PASTE_END,
    BRACKETED_PASTE_START,
    CLIPBOARD_TIMEOUT,
    HostPasteDependencies,
    _bounded_run,
    bracketed_paste,
    host_paste,
    parse_local_file_list,
)


class Fixture:
    def __init__(
        self,
        tmp_path: Path,
        *,
        targets: bytes = b"text/uri-list\nimage/png\n",
        payloads: dict[str, bytes] | None = None,
        copy_statuses: list[int] | None = None,
    ) -> None:
        self.tmp_path = tmp_path
        self.targets = targets
        self.payloads = payloads or {
            "text/uri-list": b"file:///host/one.txt\r\nfile:///host/two.md\r\n",
            "image/png": b"\x89PNG fixture",
        }
        self.copy_statuses = list(copy_statuses or [])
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
        status = self.copy_statuses.pop(0) if self.copy_statuses else 0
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


def test_file_target_precedes_png_and_copies_sequentially(tmp_path):
    fixture = Fixture(tmp_path)
    result = host_paste("only-active", dependencies=fixture.deps())

    copies = [call for call in fixture.calls if call[0][1] == "copy"]
    assert [call[0] for call in copies] == [
        (
            "msb",
            "copy",
            "/host/one.txt",
            "only-active:/tmp/libresbx-paste-abc123-1.txt",
        ),
        (
            "msb",
            "copy",
            "/host/two.md",
            "only-active:/tmp/libresbx-paste-abc123-2.md",
        ),
    ]
    assert all(call[1] is None for call in copies)
    assert result.forward_native is False
    assert result.sequences == (
        bracketed_paste("/tmp/libresbx-paste-abc123-1.txt"),
        bracketed_paste("/tmp/libresbx-paste-abc123-2.md"),
    )
    assert all(
        b"/host/" not in sequence
        and b"secret" not in sequence
        and sequence.startswith(BRACKETED_PASTE_START)
        and sequence.endswith(BRACKETED_PASTE_END)
        for sequence in result.sequences
    )


def test_partial_copy_success_keeps_order_and_swallows_native_paste(tmp_path):
    fixture = Fixture(tmp_path, copy_statuses=[7, 0])
    result = host_paste("active", dependencies=fixture.deps())
    assert result.forward_native is False
    assert result.sequences == (
        bracketed_paste("/tmp/libresbx-paste-abc123-2.md"),
    )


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
        copy_statuses=[9],
    )
    result = host_paste("active", dependencies=fixture.deps())
    copy = next(call for call in fixture.calls if call[0][1] == "copy")
    staging = copy[0][2]
    assert copy[0][3] == "active:/tmp/libresbx-paste-abc123-1.png"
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


def test_clipboard_calls_are_one_shot_bounded_and_copy_has_no_timeout(tmp_path):
    fixture = Fixture(tmp_path)
    host_paste("active", dependencies=fixture.deps())
    assert len(fixture.calls) == 4
    assert fixture.calls[0][1] == CLIPBOARD_TIMEOUT
    assert fixture.calls[1][1] == CLIPBOARD_TIMEOUT
    assert fixture.calls[2][1] is None
    assert fixture.calls[3][1] is None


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
        bracketed_paste("/tmp/libresbx-paste-abc123-2.md"),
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
