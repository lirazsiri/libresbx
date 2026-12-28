"""One-shot host clipboard transfers for an active Microsandbox session."""

from __future__ import annotations

import errno
import os
import re
import secrets
import selectors
import signal
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeAlias
from urllib.parse import unquote_to_bytes, urlsplit


if os.name != "nt":
    import fcntl
    import termios
    import tty

CTRL_V = b"\x16"
BRACKETED_PASTE_START = b"\x1b[200~"
BRACKETED_PASTE_END = b"\x1b[201~"
CLIPBOARD_TIMEOUT = 2.0
OUTPUT_LIMIT = 64 * 1024
PAYLOAD_LIMIT = 16 * 1024 * 1024
PASTE_PREFIX_TIMEOUT = 0.05
_FILE_TARGETS = ("text/uri-list", "x-special/gnome-copied-files")
_SUPPORTED_TARGETS = (*_FILE_TARGETS, "image/png")
_TOKEN_RE = re.compile(r"^[a-z0-9]{1,6}$")
_GUEST_BASENAME_LIMIT = 96


def _bounded_run(
    argv: Sequence[str],
    *,
    timeout: float | None,
    output_limit: int,
    environment: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run argv with bounded bytes and a deadline that includes pipe draining.

    This is deliberately separate from the command runner used elsewhere:
    clipboard reads need byte-exact bounded capture and must stop descendants
    that inherit a provider's pipes after the direct process exits.
    """

    if os.name == "nt":
        from .windows_host import capture

        return capture(argv, env=environment, timeout=timeout,
                       stdout_limit=output_limit, stderr_limit=output_limit)
    process = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=None if environment is None else dict(environment),
        start_new_session=True,
    )
    assert process.stdout is not None and process.stderr is not None
    captured = (bytearray(), bytearray())
    selector: selectors.BaseSelector | None = None
    deadline = None if timeout is None else time.monotonic() + timeout
    overflow = False
    timed_out = False

    def terminate_and_reap() -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            if process.poll() is None:
                process.kill()
        process.wait()

    try:
        selector = selectors.DefaultSelector()
        for stream, destination in zip((process.stdout, process.stderr), captured):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, destination)
        while selector.get_map() or process.poll() is None:
            remaining = (
                None if deadline is None else max(0.0, deadline - time.monotonic())
            )
            if remaining == 0:
                timed_out = True
                break
            if not selector.get_map():
                try:
                    process.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    timed_out = True
                continue
            for key, _events in selector.select(remaining):
                destination = key.data
                capacity = output_limit + 1 - len(destination)
                if capacity <= 0:
                    overflow = True
                    break
                try:
                    chunk = os.read(key.fd, min(8192, capacity))
                except BlockingIOError:
                    continue
                if chunk:
                    destination.extend(chunk)
                    if len(destination) > output_limit:
                        overflow = True
                        break
                else:
                    selector.unregister(key.fileobj)
            if overflow:
                break
        if timed_out or overflow:
            terminate_and_reap()
        else:
            process.wait()
    except BaseException:
        terminate_and_reap()
        raise
    finally:
        try:
            if selector is not None:
                selector.close()
        finally:
            try:
                process.stdout.close()
            finally:
                process.stderr.close()

    stdout = bytes(captured[0])
    stderr = bytes(captured[1])
    if timed_out:
        raise subprocess.TimeoutExpired(
            tuple(argv), timeout, output=stdout, stderr=stderr
        )
    returncode = process.returncode
    if overflow:
        returncode = returncode or 1
    return subprocess.CompletedProcess(
        tuple(argv),
        returncode,
        stdout,
        stderr,
    )


def _which(command: str) -> str | None:
    return shutil.which(command)


class BoundedRunner(Protocol):
    """Signature for the injectable bounded subprocess seam."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        timeout: float | None,
        output_limit: int,
    ) -> subprocess.CompletedProcess[bytes]: ...


@dataclass(frozen=True)
class HostPasteDependencies:
    """Injected host-tool, staging, and uniqueness seams."""

    which: Callable[[str], str | None] = _which
    run_bounded: BoundedRunner = _bounded_run
    mkstemp: Callable[..., tuple[int, str]] = tempfile.mkstemp
    unlink: Callable[[str], None] = os.unlink
    token: Callable[[], str] = lambda: secrets.token_hex(3)


@dataclass(frozen=True)
class HostPasteResult:
    """Safe bytes for the PTY relay and whether native Ctrl+V must be sent."""

    sequences: tuple[bytes, ...]
    forward_native: bool


PasteTransaction: TypeAlias = Callable[[], HostPasteResult]


class PtyRunner(Protocol):
    """Exact injectable signature for the input-only PTY runner."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        environment: Mapping[str, str],
        paste: PasteTransaction,
        input_fd: int | None = None,
    ) -> int: ...


class _BracketedPasteInput:
    """Preserve terminal paste events while finding Ctrl+V outside them."""

    def __init__(self) -> None:
        self._in_paste = False
        self._delimiter = bytearray()
        self._deadline: float | None = None

    def feed(self, payload: bytes) -> tuple[bytes | None, ...]:
        events: list[bytes | None] = []
        literal = bytearray()
        now = time.monotonic()

        def flush_literal() -> None:
            if literal:
                events.append(bytes(literal))
                literal.clear()

        for byte in payload:
            self._delimiter.append(byte)
            delimiter = (
                BRACKETED_PASTE_END if self._in_paste else BRACKETED_PASTE_START
            )
            while self._delimiter and not delimiter.startswith(self._delimiter):
                current = self._delimiter.pop(0)
                if not self._in_paste and current == CTRL_V[0]:
                    flush_literal()
                    events.append(None)
                else:
                    literal.append(current)
            if self._delimiter == delimiter:
                literal.extend(self._delimiter)
                self._delimiter.clear()
                self._in_paste = not self._in_paste
            if self._delimiter and self._deadline is None:
                self._deadline = now + PASTE_PREFIX_TIMEOUT
            elif not self._delimiter:
                self._deadline = None
        flush_literal()
        return tuple(events)

    def wait_timeout(self) -> float | None:
        """Bound how long the relay may hold an ambiguous delimiter prefix."""

        if self._deadline is None:
            return None
        return max(0.0, self._deadline - time.monotonic())

    def flush_expired(self) -> bytes:
        """Release a partial delimiter unchanged once its ambiguity expires."""

        if self._deadline is None or time.monotonic() < self._deadline:
            return b""
        return self.finish()

    def finish(self) -> bytes:
        """Return an incomplete delimiter prefix unchanged at host EOF."""

        pending = bytes(self._delimiter)
        self._delimiter.clear()
        self._deadline = None
        return pending


def _disable_slave_echo(descriptor: int) -> None:
    """Keep PTY echo/control output off the input-only relay."""

    attributes = termios.tcgetattr(descriptor)
    echo_flags = (
        termios.ECHO
        | termios.ECHONL
        | getattr(termios, "ECHOCTL", 0)
        | getattr(termios, "ECHOKE", 0)
        | getattr(termios, "ECHOPRT", 0)
    )
    attributes[3] &= ~echo_flags
    termios.tcsetattr(descriptor, termios.TCSANOW, attributes)


def _copy_winsize(source: int, destination: int) -> None:
    size = fcntl.ioctl(source, termios.TIOCGWINSZ, b"\0" * 8)
    fcntl.ioctl(destination, termios.TIOCSWINSZ, size)


def _make_controlling_terminal() -> None:
    """Finish the child-side session setup after stdin is the PTY slave."""

    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.tcsetpgrp(0, os.getpgrp())


def _write_all(descriptor: int, payload: bytes) -> bool:
    """Write one relay unit, treating a closed child PTY as normal cleanup."""

    view = memoryview(payload)
    while view:
        try:
            written = os.write(descriptor, view)
        except OSError as error:
            if error.errno in {errno.EIO, errno.EBADF, errno.EPIPE}:
                return False
            raise
        view = view[written:]
    return True


def _close_pty_resources(
    selector: selectors.BaseSelector | None,
    slave_fd: int,
    master_fd: int,
) -> None:
    """Attempt every owned descriptor cleanup even when an earlier close fails."""

    try:
        if selector is not None:
            selector.close()
    finally:
        try:
            if slave_fd >= 0:
                os.close(slave_fd)
        finally:
            if master_fd >= 0:
                os.close(master_fd)


def run_input_pty(
    argv: Sequence[str],
    *,
    environment: Mapping[str, str],
    paste: PasteTransaction,
    input_fd: int | None = None,
) -> int:
    """Run one child with PTY stdin while inheriting host stdout and stderr.

    The host terminal and PTY descriptors are owned only for this call. The
    master is never an output transport: slave echo is disabled and any
    remaining terminal-control bytes are drained and discarded. Because a PTY
    cannot be half-closed, host EOF closes the master and is observable by the
    child as a conventional terminal hangup in canonical and raw modes.
    """

    if os.name == "nt":
        from .windows_terminal import WindowsTerminal

        terminal = WindowsTerminal(argv, environment)
        try:
            terminal.relay(_BracketedPasteInput(), paste)
            return terminal.wait()
        finally:
            terminal.detach()

    host_input = sys.stdin.fileno() if input_fd is None else input_fd
    original_mode = termios.tcgetattr(host_input)
    master_fd = -1
    slave_fd = -1
    selector: selectors.BaseSelector | None = None
    process: subprocess.Popen[bytes] | None = None
    previous_handlers: dict[int, signal.Handlers] = {}
    pending_signals: list[int] = []
    resize_pending = False
    suspend_pending = False
    continue_pending = False
    parser = _BracketedPasteInput()

    def forward_signal(received: int, _frame: object) -> None:
        if process is None:
            pending_signals.append(received)
            return
        try:
            os.killpg(process.pid, received)
        except ProcessLookupError:
            pass

    def request_resize(_received: int, _frame: object) -> None:
        nonlocal resize_pending
        resize_pending = True

    def request_suspend(_received: int, _frame: object) -> None:
        nonlocal suspend_pending
        suspend_pending = True

    def request_continue(_received: int, _frame: object) -> None:
        nonlocal continue_pending
        continue_pending = True

    def signal_child(received: int) -> None:
        if process is None:
            return
        try:
            os.killpg(process.pid, received)
        except ProcessLookupError:
            pass

    def resume_child() -> None:
        nonlocal continue_pending, resize_pending
        tty.setraw(host_input, termios.TCSANOW)
        if master_fd >= 0:
            try:
                _copy_winsize(host_input, master_fd)
            except OSError:
                pass
        resize_pending = False
        continue_pending = False
        signal_child(signal.SIGCONT)

    def coordinate_suspend() -> None:
        nonlocal suspend_pending
        suspend_pending = False
        termios.tcsetattr(host_input, termios.TCSANOW, original_mode)
        # The child is a separate, orphaned session, for which SIGTSTP may be
        # discarded. SIGSTOP provides the same coordinated suspension without
        # changing the child's terminal-input semantics.
        signal_child(signal.SIGSTOP)
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        if continue_pending:
            # SIGCONT won the preparation race, so do not stop after it has
            # already expressed the caller's intent to resume.
            signal.signal(signal.SIGTSTP, request_suspend)
            resume_child()
            return
        try:
            os.kill(os.getpid(), signal.SIGTSTP)
        finally:
            signal.signal(signal.SIGTSTP, request_suspend)
        resume_child()

    try:
        for received in (
            signal.SIGHUP,
            signal.SIGINT,
            signal.SIGQUIT,
            signal.SIGTERM,
        ):
            previous_handlers[received] = signal.getsignal(received)
            signal.signal(received, forward_signal)
        previous_handlers[signal.SIGWINCH] = signal.getsignal(signal.SIGWINCH)
        signal.signal(signal.SIGWINCH, request_resize)
        previous_handlers[signal.SIGTSTP] = signal.getsignal(signal.SIGTSTP)
        signal.signal(signal.SIGTSTP, request_suspend)
        previous_handlers[signal.SIGCONT] = signal.getsignal(signal.SIGCONT)
        signal.signal(signal.SIGCONT, request_continue)

        # Raw mode makes VSUSP/Ctrl+Z an ordinary byte for the active TUI.
        tty.setraw(host_input, termios.TCSANOW)
        master_fd, slave_fd = os.openpty()
        _disable_slave_echo(slave_fd)
        _copy_winsize(host_input, slave_fd)
        process = subprocess.Popen(
            tuple(argv),
            stdin=slave_fd,
            env=environment,
            close_fds=True,
            start_new_session=True,
            preexec_fn=_make_controlling_terminal,
        )
        os.close(slave_fd)
        slave_fd = -1
        for received in pending_signals:
            forward_signal(received, None)

        selector = selectors.DefaultSelector()
        selector.register(host_input, selectors.EVENT_READ, "host")
        selector.register(master_fd, selectors.EVENT_READ, "master")
        relay_open = True
        while process.poll() is None:
            expired = parser.flush_expired()
            if expired and master_fd >= 0:
                relay_open = _write_all(master_fd, expired)
            if suspend_pending:
                coordinate_suspend()
            elif continue_pending:
                resume_child()
            if resize_pending:
                resize_pending = False
                try:
                    _copy_winsize(host_input, master_fd)
                except OSError:
                    pass
            try:
                wait_timeout = parser.wait_timeout()
                events = selector.select(
                    0.1 if wait_timeout is None else min(0.1, wait_timeout)
                )
            except InterruptedError:
                continue
            for key, _events in events:
                if key.data == "master":
                    if master_fd < 0:
                        continue
                    try:
                        control_bytes = os.read(master_fd, 64 * 1024)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        control_bytes = b""
                    if not control_bytes:
                        try:
                            selector.unregister(master_fd)
                        except KeyError:
                            pass
                    continue

                try:
                    incoming = os.read(host_input, 64 * 1024)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    incoming = b""
                if not incoming:
                    selector.unregister(host_input)
                    pending = parser.finish()
                    if pending:
                        _write_all(master_fd, pending)
                    try:
                        selector.unregister(master_fd)
                    except KeyError:
                        pass
                    os.close(master_fd)
                    master_fd = -1
                    relay_open = False
                    continue

                for event in parser.feed(incoming):
                    if event is not None:
                        if not _write_all(master_fd, event):
                            relay_open = False
                            break
                        continue
                    try:
                        result = paste()
                    except Exception:
                        # The optional transaction never gets to break the TUI.
                        result = HostPasteResult((), True)
                    if result.forward_native and not _write_all(master_fd, CTRL_V):
                        relay_open = False
                        break
                    for sequence in result.sequences:
                        if not _write_all(master_fd, sequence):
                            relay_open = False
                            break
                    if not relay_open:
                        break
                if not relay_open:
                    try:
                        selector.unregister(host_input)
                    except KeyError:
                        pass
        return process.wait()
    except BaseException:
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        raise
    finally:
        try:
            _close_pty_resources(selector, slave_fd, master_fd)
        finally:
            try:
                try:
                    termios.tcsetattr(host_input, termios.TCSANOW, original_mode)
                except termios.error as error:
                    if error.args[0] not in {errno.EIO, errno.ENOTTY}:
                        raise
            finally:
                for received, handler in previous_handlers.items():
                    signal.signal(received, handler)


def bracketed_paste(path: str) -> bytes:
    """Encode one already-safe guest path as one bracketed paste."""

    encoded = path.encode("ascii")
    return BRACKETED_PASTE_START + encoded + BRACKETED_PASTE_END


def parse_local_file_list(payload: bytes, mime_type: str) -> tuple[str, ...] | None:
    """Strictly parse one supported clipboard list, rejecting mixed-invalid data."""

    if mime_type not in _FILE_TARGETS or b"\0" in payload:
        return None
    # LF and CRLF are the only separators. Reject controls up front so neither
    # str.splitlines nor urllib can normalize malformed input into a valid URI.
    for index, byte in enumerate(payload):
        if byte == 0x0A:
            continue
        if byte == 0x0D and index + 1 < len(payload) and payload[index + 1] == 0x0A:
            continue
        if byte < 0x20 or byte == 0x7F:
            return None
    try:
        lines = payload.decode("utf-8", "strict").split("\n")
    except UnicodeDecodeError:
        return None
    lines = [line[:-1] if line.endswith("\r") else line for line in lines]
    if mime_type == "x-special/gnome-copied-files":
        if not lines or lines[0] not in {"copy", "cut"}:
            return None
        lines = lines[1:]

    paths: list[str] = []
    for line in lines:
        if not line or (mime_type == "text/uri-list" and line.startswith("#")):
            continue
        if line[0].isspace() or any(character.isspace() for character in line):
            return None
        if not line.startswith("file://"):
            return None
        try:
            uri = urlsplit(line)
            if (
                uri.scheme != "file"
                or uri.netloc not in {"", "localhost"}
                or uri.query
                or uri.fragment
                or not uri.path.startswith("/")
                or re.search(r"%(?![0-9A-Fa-f]{2})", uri.path)
            ):
                return None
            raw_path = unquote_to_bytes(uri.path)
            if any(byte < 0x20 or byte == 0x7F for byte in raw_path):
                return None
            path = os.fsdecode(raw_path)
            if os.name == "nt":
                if not re.match(r"^/[A-Za-z]:/", path):
                    return None
                path = path[1:].replace("/", "\\")
            if not os.path.isabs(path):
                return None
        except (UnicodeError, ValueError):
            return None
        paths.append(path)
    return tuple(paths) or None


def _sanitized_basename(source: str) -> str:
    """Return a bounded ASCII leaf name without exposing directory components."""

    basename = os.path.basename(source.rstrip("/"))
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", basename)[
        :_GUEST_BASENAME_LIMIT
    ]
    if sanitized.startswith("-"):
        sanitized = f"_{sanitized[1:]}"
    if not sanitized or not sanitized.strip("."):
        sanitized = "item"
    return sanitized


def _provider_commands(
    dependencies: HostPasteDependencies,
) -> tuple[tuple[tuple[str, ...], Callable[[str], tuple[str, ...]]], ...]:
    providers = []
    wl_paste = dependencies.which("wl-paste")
    if wl_paste:
        providers.append(
            (
                (wl_paste, "--list-types"),
                lambda target, executable=wl_paste: (
                    executable,
                    "--type",
                    target,
                ),
            )
        )
    xclip = dependencies.which("xclip")
    if xclip:
        providers.append(
            (
                (xclip, "-selection", "clipboard", "-t", "TARGETS", "-o"),
                lambda target, executable=xclip: (
                    executable,
                    "-selection",
                    "clipboard",
                    "-t",
                    target,
                    "-o",
                ),
            )
        )
    return tuple(providers)


def _clipboard_payload(
    dependencies: HostPasteDependencies,
) -> tuple[str, bytes] | None:
    if os.name == "nt":
        from .windows_terminal import clipboard_payload

        return clipboard_payload(PAYLOAD_LIMIT)
    for discovery_argv, fetch_argv in _provider_commands(dependencies):
        try:
            discovered = dependencies.run_bounded(
                discovery_argv, timeout=CLIPBOARD_TIMEOUT, output_limit=OUTPUT_LIMIT
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if discovered.returncode or len(discovered.stdout) > OUTPUT_LIMIT:
            continue
        advertised = set(discovered.stdout.decode("ascii", "ignore").splitlines())
        target = next((item for item in _SUPPORTED_TARGETS if item in advertised), None)
        if target is None:
            continue
        try:
            fetched = dependencies.run_bounded(
                fetch_argv(target),
                timeout=CLIPBOARD_TIMEOUT,
                output_limit=PAYLOAD_LIMIT,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if fetched.returncode or len(fetched.stdout) > PAYLOAD_LIMIT:
            continue
        return target, fetched.stdout
    return None


def host_paste(
    sandbox_name: str,
    *,
    msb_executable: str = "msb",
    dependencies: HostPasteDependencies | None = None,
) -> HostPasteResult:
    """Perform exactly one clipboard discovery/fetch/copy transaction."""

    deps = dependencies or HostPasteDependencies()
    selected = _clipboard_payload(deps)
    if selected is None:
        return HostPasteResult((), True)
    mime_type, payload = selected

    staging: str | None = None
    if mime_type == "image/png":
        if not payload:
            return HostPasteResult((), True)
        try:
            descriptor, staging = deps.mkstemp(prefix="libresbx-paste-", suffix=".png")
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
        except OSError:
            if staging is not None:
                try:
                    deps.unlink(staging)
                except OSError:
                    pass
            return HostPasteResult((), True)
        sources = (staging,)
        basenames: tuple[str | None, ...] = (None,)
    else:
        parsed = parse_local_file_list(payload, mime_type)
        if parsed is None:
            return HostPasteResult((), True)
        sources = parsed
        basenames = tuple(_sanitized_basename(source) for source in sources)

    token = deps.token()
    if not _TOKEN_RE.fullmatch(token):
        token = secrets.token_hex(3)
    multiple_items = len(sources) > 1
    sequences: list[bytes] = []
    try:
        for index, (source, basename) in enumerate(zip(sources, basenames), start=1):
            item = f"-{index}" if multiple_items else ""
            guest_suffix = ".png" if basename is None else f"-{basename}"
            guest_path = f"/tmp/pasted-{token}{item}{guest_suffix}"
            try:
                copied = deps.run_bounded(
                    (
                        msb_executable,
                        "copy",
                        source,
                        f"{sandbox_name}:{guest_path}",
                    ),
                    timeout=None,
                    output_limit=OUTPUT_LIMIT,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if copied.returncode != 0 or len(copied.stdout) > OUTPUT_LIMIT:
                continue
            try:
                made_readable = deps.run_bounded(
                    (
                        msb_executable,
                        "exec",
                        "--no-tty",
                        "--quiet",
                        "--user",
                        "root",
                        sandbox_name,
                        "--",
                        "chmod",
                        "-R",
                        "a+rX",
                        "--",
                        guest_path,
                    ),
                    timeout=None,
                    output_limit=OUTPUT_LIMIT,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if (
                made_readable.returncode == 0
                and len(made_readable.stdout) <= OUTPUT_LIMIT
            ):
                sequences.append(bracketed_paste(guest_path))
    finally:
        if staging is not None:
            try:
                deps.unlink(staging)
            except OSError:
                pass
    return HostPasteResult(tuple(sequences), not sequences)
