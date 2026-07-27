"""Opt-in acceptance proof for Codex image-path paste rendering."""

from __future__ import annotations

import base64
import fcntl
import json
import os
import pty
import select
import signal
import stat
import struct
import termios
import time
from pathlib import Path

import pytest

from libresbx.host_paste import bracketed_paste


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_TERMINAL_REPLIES = (
    (b"\x1b[6n", b"\x1b[1;1R"),
    (b"\x1b]10;?\x1b\\", b"\x1b]10;rgb:ffff/ffff/ffff\x1b\\"),
    (b"\x1b]11;?\x1b\\", b"\x1b]11;rgb:0000/0000/0000\x1b\\"),
    (b"\x1b[?u", b"\x1b[?0u"),
    (b"\x1b[c", b"\x1b[?1;2c"),
)


def _explicit_codex() -> Path:
    raw = os.environ.get("LIBRESBX_TEST_CODEX")
    if not raw:
        pytest.skip("set LIBRESBX_TEST_CODEX for the real Codex paste proof")
    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"LIBRESBX_TEST_CODEX must be absolute: {raw!r}")
    try:
        observed = path.stat()
        resolved = path.resolve(strict=True)
    except OSError as error:
        pytest.fail(f"LIBRESBX_TEST_CODEX is unavailable: {error}")
    if resolved != path:
        pytest.fail(
            "LIBRESBX_TEST_CODEX must already be resolved: "
            f"{path} -> {resolved}"
        )
    if not stat.S_ISREG(observed.st_mode) or not os.access(path, os.X_OK):
        pytest.fail("LIBRESBX_TEST_CODEX must be a regular executable")
    return path


def _terminate(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    os.waitpid(pid, 0)


def test_readable_png_paste_renders_as_codex_image_attachment(tmp_path):
    codex = _explicit_codex()
    png = tmp_path / "readable.png"
    png.write_bytes(_PNG)
    png.chmod(0o644)

    codex_home = tmp_path / "codex-home"
    codex_home.mkdir(mode=0o700)
    auth = codex_home / "auth.json"
    auth.write_text(
        json.dumps(
            {
                "auth_mode": "apikey",
                "OPENAI_API_KEY": "libresbx-offline-composer-proof",
            }
        )
    )
    auth.chmod(0o600)

    environment = dict(os.environ)
    environment.update(
        {
            "ALL_PROXY": "http://127.0.0.1:9",
            "CODEX_HOME": str(codex_home),
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "",
            "TERM": "xterm-256color",
            "all_proxy": "http://127.0.0.1:9",
            "http_proxy": "http://127.0.0.1:9",
            "https_proxy": "http://127.0.0.1:9",
            "no_proxy": "",
        }
    )
    environment.pop("OPENAI_API_KEY", None)

    pid, descriptor = pty.fork()
    if pid == 0:
        os.chdir(tmp_path)
        os.execve(
            codex,
            (str(codex), "--no-alt-screen", "-C", str(tmp_path)),
            environment,
        )

    fcntl.ioctl(
        descriptor,
        termios.TIOCSWINSZ,
        struct.pack("HHHH", 30, 120, 0, 0),
    )
    os.set_blocking(descriptor, False)
    output = bytearray()
    answered: set[bytes] = set()
    trusted = False
    pasted = False
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline and b"Image #1" not in output:
            readable, _, _ = select.select([descriptor], [], [], 0.05)
            if readable:
                try:
                    output.extend(os.read(descriptor, 65536))
                except BlockingIOError:
                    pass
                except OSError:
                    break
            for query, reply in _TERMINAL_REPLIES:
                if query in output and query not in answered:
                    os.write(descriptor, reply)
                    answered.add(query)
            if not trusted and b"Yes, continue" in output:
                os.write(descriptor, b"\r")
                trusted = True
            if trusted and not pasted and b"OpenAI Codex" in output:
                os.write(descriptor, bracketed_paste(str(png)))
                pasted = True
    finally:
        _terminate(pid)
        os.close(descriptor)

    assert trusted, output[-8000:]
    assert pasted, output[-8000:]
    assert b"Image #1" in output, output[-8000:]
    assert os.fsencode(png) not in output, output[-8000:]
