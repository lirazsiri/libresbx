"""Release updates for installations managed by the standalone installer."""

from __future__ import annotations

import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if os.name != "nt":
    import fcntl
else:
    from . import windows_host as fcntl

if TYPE_CHECKING:
    from packaging.version import Version


REPOSITORY = "https://github.com/lirazsiri/libresbx"
LATEST_RELEASE = "https://api.github.com/repos/lirazsiri/libresbx/releases/latest"
DAY = 24 * 60 * 60


class UpdateError(Exception):
    """An update could not be checked or installed."""


@dataclass(frozen=True)
class Release:
    tag: str
    version: Version


def latest_release() -> Release | None:
    from packaging.version import Version

    request = Request(LATEST_RELEASE, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "libresbx",
    })
    try:
        with urlopen(request, timeout=3) as response:
            data = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise UpdateError(f"GitHub release check failed: HTTP {error.code}") from error
    except (OSError, URLError, ValueError) as error:
        raise UpdateError(f"Could not check GitHub releases: {error}") from error
    if not isinstance(data, dict):
        raise UpdateError("GitHub returned invalid release metadata.")
    tag = data.get("tag_name", "")
    if data.get("draft") or data.get("prerelease"):
        return None
    if not isinstance(tag, str) or not re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        raise UpdateError("The latest release must have a stable MAJOR.MINOR.PATCH tag.")
    return Release(tag, Version(tag))


def _uv(environment: Mapping[str, str]) -> str:
    home = environment.get("HOME")
    if not home:
        raise UpdateError("HOME is required to update LibreSBX.")
    if os.name == "nt":
        from .windows_host import find_program

        uv = find_program("uv.exe", path=environment.get("PATH", ""))
    else:
        uv = shutil.which("uv", path=environment.get("PATH", ""))
    fallback = Path(home) / ".local/bin" / ("uv.exe" if os.name == "nt" else "uv")
    if uv is None and fallback.is_file():
        uv = str(fallback)
    if uv is None:
        raise UpdateError("sbx update requires the standalone uv installation. Rerun the installer.")
    return uv


def _managed_install(environment: Mapping[str, str]) -> Path:
    """Avoid replacing a pip, pipx, or editable development installation."""
    if not (Path(sys.prefix) / ".libresbx-standalone").is_file():
        raise UpdateError(
            "Use your package manager to upgrade LibreSBX. "
            "Only the standalone installer supports sbx update."
        )
    uv = _uv(environment)
    try:
        result = subprocess.run(
            [uv, "tool", "dir"], env=dict(environment), capture_output=True,
            encoding="utf-8", timeout=3, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise UpdateError(f"Cannot locate the uv tool installation: {error}") from error
    prefix = Path(result.stdout.strip()) / "libresbx"
    if (prefix.resolve() != Path(sys.prefix).resolve()
            or not Path(__file__).resolve().is_relative_to(prefix.resolve())):
        raise UpdateError("sbx update requires the standalone uv installation. Update this installation with its package manager.")
    if os.name == "nt":
        # uv copies the launcher on Windows. Re-execute the managed copy.
        launcher = prefix / "Scripts/sbx.exe"
        if not launcher.is_file():
            raise UpdateError(f"Standalone installer launcher is missing: {launcher}")
        return launcher
    launcher = Path(environment["HOME"]) / ".local/bin/sbx"
    if not launcher.is_file() or launcher.resolve() != (prefix / "bin/sbx").resolve():
        raise UpdateError(f"Standalone installer launcher is missing: {launcher}")
    return launcher


def install_release(release: Release, environment: Mapping[str, str]) -> None:
    """Use the selected release's installer; never execute code from main."""
    print(f"Updating LibreSBX to {release.version}…", file=sys.stderr, flush=True)
    if os.name == "nt":
        try:
            base = f"{REPOSITORY}/releases/download/{release.tag}"
            name = f"libresbx-{release.version}-py3-none-win_amd64.whl"
            with urlopen(f"{base}/SHA256SUMS", timeout=30) as response:
                checksums = response.read().splitlines()
            with tempfile.TemporaryDirectory(prefix="libresbx-update-") as temporary:
                wheel = Path(temporary) / name
                with urlopen(f"{base}/{name}", timeout=30) as response:
                    wheel.write_bytes(response.read())
                digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
                if f"{digest}  {name}".encode() not in checksums:
                    raise UpdateError("Windows wheel checksum mismatch.")
                # Windows locks the running launcher and interpreter. Update only
                # the package in the standalone environment checked by _managed_install.
                subprocess.run(
                    [_uv(environment), "pip", "install", "--python", sys.executable,
                     "--no-build", str(wheel)],
                    env=dict(environment), check=True,
                )
            (Path(sys.prefix) / ".libresbx-standalone").touch()
        except (OSError, subprocess.SubprocessError) as error:
            raise UpdateError(f"Windows wheel update failed: {error}. Retry sbx update.") from error
        print(f"LibreSBX {release.version} installed.", file=sys.stderr)
        return
    with tempfile.TemporaryDirectory(prefix="libresbx-update-") as temporary:
        root = Path(temporary)
        archive = root / "release.tar.gz"
        source = root / "source"
        source.mkdir()
        try:
            url = f"{REPOSITORY}/archive/refs/tags/{release.tag}.tar.gz"
            with urlopen(url, timeout=30) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
            subprocess.run(
                ["tar", "-xzf", str(archive), "-C", str(source), "--strip-components=1"],
                env=dict(environment), check=True,
            )
            installer = source / "install.sh"
            if not installer.is_file():
                raise UpdateError("This release has no standalone installer. Install a release that includes install.sh.")
            subprocess.run(
                ["sh", str(installer), "--source", str(source)],
                env=dict(environment), check=True,
            )
        except (OSError, URLError, subprocess.SubprocessError) as error:
            raise UpdateError(f"Update failed: {error}. Rerun sbx update to retry.") from error
    print(f"LibreSBX {release.version} installed.", file=sys.stderr)


def _state_path(environment: Mapping[str, str]) -> Path:
    root = environment.get("XDG_STATE_HOME")
    if root and Path(root).is_absolute():
        return Path(root) / "libresbx/update.json"
    return Path(environment["HOME"]) / ".local/state/libresbx/update.json"


def _next_check(state) -> float:
    try:
        state.seek(0)
        value = json.load(state).get("next_check", 0)
        return float(value)
    except (ValueError, TypeError, AttributeError):
        return 0


def _defer(state, seconds: int = DAY) -> None:
    state.seek(0)
    state.truncate()
    json.dump({"next_check": time.time() + seconds}, state)
    state.flush()


def check_for_update(
    environment: Mapping[str, str], arguments: Sequence[str] = (), *, explicit: bool = False,
) -> int | None:
    """Explicit updates return a status; automatic declines continue the command."""
    if not explicit and (
        environment.get("CI") or environment.get("LIBRESBX_NO_UPDATE_CHECK") == "1"
        or not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))
    ):
        return None
    from packaging.version import InvalidVersion, Version

    accepted = False
    try:
        launcher = _managed_install(environment)
        installed = Version(metadata.version("libresbx"))
        path = _state_path(environment)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+") as state:
            try:
                fcntl.flock(state, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if explicit:
                    raise UpdateError("Another LibreSBX update check is running. Try again after it finishes.")
                return None
            if not explicit and time.time() < _next_check(state):
                return None
            # A failed automatic check should not delay every subsequent command.
            _defer(state, 60 * 60)
            release = latest_release()
            _defer(state)
            if release is None:
                if explicit:
                    print("No published stable GitHub release is available (or the repository is inaccessible).")
                return 0 if explicit else None
            if release.version <= installed:
                if explicit:
                    print(f"LibreSBX {installed} is up to date (latest release: {release.version}).")
                return 0 if explicit else None
            if not explicit:
                print(
                    f"LibreSBX {release.version} is available (installed: {installed}). "
                    "Install now? [y/N] ", end="", file=sys.stderr, flush=True,
                )
                answer = sys.stdin.readline().strip().lower()
                # Measure the full 24 hours from the user's response.
                _defer(state)
                if answer not in {"y", "yes"}:
                    return None
                accepted = True
            install_release(release, environment)
        if explicit:
            return 0
        # Do not run the workload in modules loaded before the update.
        if os.name == "nt":
            return subprocess.call([str(launcher), *arguments], env=dict(environment))
        os.execve(str(launcher), [str(launcher), *arguments], dict(environment))
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    except (UpdateError, OSError, metadata.PackageNotFoundError, InvalidVersion) as error:
        if explicit:
            print(f"libresbx: {error}", file=sys.stderr)
            return 1
        # Failed background checks must not prevent a sandbox command. An
        # accepted installation failure is surfaced rather than silently ignored.
        if accepted:
            print(f"libresbx: {error}", file=sys.stderr)
            return 1
        return None
    return None
