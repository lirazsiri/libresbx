"""One-shot host clipboard transfers for an active Microsandbox session."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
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
    """Run argv without a shell while retaining at most output_limit bytes."""

    process = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None and process.stderr is not None
    overflow = threading.Event()
    captured = (bytearray(), bytearray())

    def read(stream, destination: bytearray) -> None:
        while True:
            remaining = output_limit + 1 - len(destination)
            if remaining <= 0:
                overflow.set()
                process.kill()
                return
            chunk = stream.read(min(8192, remaining))
            if not chunk:
                return
            destination.extend(chunk)

    readers = tuple(
        threading.Thread(target=read, args=pair, daemon=True)
        for pair in zip((process.stdout, process.stderr), captured)
    )
    for reader in readers:
        reader.start()
    try:
        returncode = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        for reader in readers:
            reader.join()
        raise
    for reader in readers:
        reader.join()
    if overflow.is_set():
        returncode = returncode or 1
    return subprocess.CompletedProcess(
        tuple(argv),
        returncode,
        bytes(captured[0][: output_limit + 1]),
        bytes(captured[1][: output_limit + 1]),
    )


def _which(command: str) -> str | None:
    return shutil.which(command)


@dataclass(frozen=True)
class HostPasteDependencies:
    """Injected host-tool, staging, and uniqueness seams."""

    which: Callable[[str], str | None] = _which
    run_bounded: Callable[..., subprocess.CompletedProcess[bytes]] = _bounded_run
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
    try:
        lines = payload.decode("utf-8", "strict").splitlines()
    except UnicodeDecodeError:
        return None
    if mime_type == "x-special/gnome-copied-files":
        if not lines or lines[0] not in {"copy", "cut"}:
            return None
        lines = lines[1:]

    paths: list[str] = []
    for line in lines:
        if not line or (mime_type == "text/uri-list" and line.startswith("#")):
            continue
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
            if b"\0" in raw_path:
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
