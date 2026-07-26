"""One-shot host clipboard transfers for an active Microsandbox session."""

from __future__ import annotations

import os
import re
import secrets
import selectors
import signal
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import unquote_to_bytes, urlsplit


CTRL_V = b"\x16"
BRACKETED_PASTE_START = b"\x1b[200~"
BRACKETED_PASTE_END = b"\x1b[201~"
CLIPBOARD_TIMEOUT = 2.0
OUTPUT_LIMIT = 64 * 1024
PAYLOAD_LIMIT = 16 * 1024 * 1024
_FILE_TARGETS = ("text/uri-list", "x-special/gnome-copied-files")
_SUPPORTED_TARGETS = (*_FILE_TARGETS, "image/png")
_TOKEN_RE = re.compile(r"^[a-z0-9]+$")


def _bounded_run(
    argv: Sequence[str],
    *,
    timeout: float | None,
    output_limit: int,
) -> subprocess.CompletedProcess[bytes]:
    """Run argv with bounded bytes and a deadline that includes pipe draining.

    This is deliberately separate from the command runner used elsewhere:
    clipboard reads need byte-exact bounded capture and must stop descendants
    that inherit a provider's pipes after the direct process exits.
    """

    process = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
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
    token: Callable[[], str] = lambda: secrets.token_hex(8)


@dataclass(frozen=True)
class HostPasteResult:
    """Safe bytes for the PTY relay and whether native Ctrl+V must be sent."""

    sequences: tuple[bytes, ...]
    forward_native: bool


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
            if not os.path.isabs(path):
                return None
        except (UnicodeError, ValueError):
            return None
        paths.append(path)
    return tuple(paths) or None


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
        suffixes = (".png",)
    else:
        parsed = parse_local_file_list(payload, mime_type)
        if parsed is None:
            return HostPasteResult((), True)
        sources = parsed
        suffixes = tuple(Path(source).suffix[:16] for source in sources)

    token = deps.token()
    if not _TOKEN_RE.fullmatch(token):
        token = secrets.token_hex(8)
    sequences: list[bytes] = []
    try:
        for index, (source, suffix) in enumerate(zip(sources, suffixes), start=1):
            safe_suffix = suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,15}", suffix) else ""
            guest_path = f"/tmp/libresbx-paste-{token}-{index}{safe_suffix}"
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
            if copied.returncode == 0 and len(copied.stdout) <= OUTPUT_LIMIT:
                sequences.append(bracketed_paste(guest_path))
    finally:
        if staging is not None:
            try:
                deps.unlink(staging)
            except OSError:
                pass
    return HostPasteResult(tuple(sequences), not sequences)
