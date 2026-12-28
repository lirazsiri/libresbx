"""Cache official Linux harness releases for read-only guest execution."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Mapping

if os.name != "nt":
    import fcntl
else:
    from . import windows_host as fcntl

from .host_agents import (
    HostAgentDependencies, HostAgentPayload, HostAgentVersion,
    VERSION_OUTPUT_LIMIT, _fingerprint,
)

_PACKAGES = {
    "codex": "@openai/codex",
    "claude": "@anthropic-ai/claude-code",
    "opencode": "@opencode/cli",
}
_VERSION = r"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"


def _installed_version(agent, executable, deps, environment):
    result = deps.bounded_run(
        (executable, "--version"), env=dict(environment),
        timeout=10, output_limit=VERSION_OUTPUT_LIMIT,
    )
    if result.returncode:
        return None
    text = result.stdout.decode("utf-8").strip()
    pattern = {
        "codex": "codex-cli " + _VERSION,
        "claude": _VERSION + r" \(Claude Code\)",
        "opencode": "(?:opencode )?v?" + _VERSION,
    }[agent]
    match = re.fullmatch(pattern, text)
    return match[1] if match else None


def _binary(directory, agent, machine):
    name = "opencode.exe" if agent == "opencode" else agent
    candidates = list(directory.rglob(name))
    if agent == "opencode":
        candidates.extend(directory.rglob("opencode"))
    for candidate in candidates:
        # Windows mounts expose regular files as executable in the guest.
        # Validate the Linux ELF machine on all hosts.
        if not candidate.is_file() or (os.name != "nt" and not candidate.stat().st_mode & 0o111):
            continue
        with candidate.open("rb") as stream:
            header = stream.read(20)
        if (len(header) == 20 and header[:7] == b"\x7fELF\x02\x01\x01"
                and int.from_bytes(header[18:20], "little") == machine):
            return candidate
    raise ValueError("release does not contain the requested Linux executable")


def _pack(deps, argv, *, staging, environment, agent, version):
    stopped = threading.Event()
    def report():
        elapsed = 10
        while not stopped.wait(10):
            print(f"# Downloading Linux {agent} {version} into the host cache ({elapsed}s elapsed).", file=sys.stderr, flush=True)
            elapsed += 10
    reporter = threading.Thread(target=report, daemon=True)
    reporter.start()
    try:
        return deps.bounded_run(
            argv, cwd=staging, env=dict(environment),
            timeout=900, output_limit=VERSION_OUTPUT_LIMIT,
        )
    finally:
        stopped.set()
        reporter.join()


def resolve_cached_agent(
    agent: str, *, environment: Mapping[str, str],
    dependencies: HostAgentDependencies | None = None,
    allow_download: bool = True, latest: bool = False,
) -> HostAgentPayload | None:
    """Reuse an immutable release; downloading never executes Linux code."""
    if agent not in _PACKAGES:
        return None
    deps = dependencies or HostAgentDependencies()
    architecture = {
        "arm64": ("arm64", 183), "aarch64": ("arm64", 183),
        "x86_64": ("x64", 62), "amd64": ("x64", 62),
    }.get(deps.machine().lower())
    home = environment.get("HOME")
    if architecture is None or not home:
        return None
    arch, machine = architecture
    cache_home = environment.get("XDG_CACHE_HOME")
    base = Path(cache_home) if cache_home and os.path.isabs(cache_home) else Path(home) / ".cache"
    cache = base / "libresbx"
    root = cache / "agent-payloads" / agent / ("linux-" + arch)
    staging = None
    try:
        known = [p.name for p in root.iterdir() if p.is_dir() and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", p.name)] if root.is_dir() else []
        npm = deps.which("npm", environment.get("PATH"))
        if not known and npm is None:
            return None
        if known and (not latest or not allow_download):
            version = max(known, key=lambda value: tuple(map(int, value.split("."))))
        else:
            executable = deps.which(agent, environment.get("PATH"))
            version = _installed_version(agent, executable, deps, environment) if executable else None
        if (latest or version is None) and allow_download:
            if npm is None:
                return None
            result = deps.bounded_run(
                (npm, "view", _PACKAGES[agent] + "@latest", "version", "--json"),
                env=dict(environment), timeout=20, output_limit=VERSION_OUTPUT_LIMIT,
            )
            if result.returncode:
                raise ValueError("could not resolve release version")
            version = json.loads(result.stdout)
            if isinstance(version, list) and len(version) == 1:
                version = version[0]
        if not isinstance(version, str) or re.fullmatch(_VERSION, version) is None:
            return None
        release = root / version
        if not release.is_dir():
            if not allow_download or npm is None:
                return None
            locks = cache / "agent-locks"
            locks.mkdir(parents=True, exist_ok=True)
            with (locks / f"{agent}-linux-{arch}.lock").open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not release.is_dir():
                    print(f"# Caching Linux {agent} {version} ({arch}) on the host; this download is shared by future sandboxes.", file=sys.stderr, flush=True)
                    downloads = cache / "agent-downloads"
                    downloads.mkdir(parents=True, exist_ok=True)
                    staging = Path(tempfile.mkdtemp(prefix=agent + "-", dir=downloads))
                    package = {
                        "codex": f"@openai/codex@{version}-linux-{arch}",
                        "claude": f"@anthropic-ai/claude-code-linux-{arch}@{version}",
                        "opencode": f"@opencode/cli-linux-{arch}@{version}",
                    }[agent]
                    packed = _pack(deps,
                        (npm, "pack", package, "--ignore-scripts", "--json", "--pack-destination", str(staging)),
                        staging=staging, environment=environment, agent=agent, version=version,
                    )
                    if packed.returncode:
                        raise ValueError("release download failed")
                    # npm 12 keys pack results by package name. Earlier
                    # versions return a list of release records.
                    records = json.loads(packed.stdout)
                    if isinstance(records, dict):
                        records = list(records.values())
                    if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
                        raise ValueError("unexpected npm pack response")
                    filename = records[0]["filename"]
                    if not isinstance(filename, str) or Path(filename).name != filename:
                        raise ValueError("invalid npm archive filename")
                    archive = staging / filename
                    tar = deps.which("tar", environment.get("PATH"))
                    if tar is None:
                        raise ValueError("tar is required to unpack the release")
                    unpacked = deps.bounded_run(
                        (tar, "-xf", str(archive), "-C", str(staging), "--no-same-owner"),
                        env=dict(environment), timeout=120, output_limit=VERSION_OUTPUT_LIMIT,
                    )
                    if unpacked.returncode:
                        raise ValueError("release extraction failed")
                    archive.unlink()
                    _binary(staging, agent, machine)
                    staging.chmod(0o755)
                    root.mkdir(parents=True, exist_ok=True)
                    os.replace(staging, release)
                    staging = None
        binary = _binary(release, agent, machine)
        rendered = {
            "codex": f"codex-cli {version}\n",
            "claude": f"{version} (Claude Code)\n",
            "opencode": f"opencode v{version}\n",
        }[agent]
        reported = HostAgentVersion(0, rendered.encode(), b"")
        guest_root = f"/opt/libresbx/host-tools/{agent}"
        return HostAgentPayload(
            agent=agent, source=str(release), directory=True,
            guest_source=guest_root,
            executable=guest_root + "/" + binary.relative_to(release).as_posix(),
            version=reported,
            fingerprint=_fingerprint(str(release), directory=True, version=reported, dependencies=deps),
        )
    except (OSError, ValueError, KeyError, IndexError, UnicodeError, subprocess.SubprocessError):
        if allow_download:
            print(f"# Could not prepare the Linux {agent} cache; using the image or guest installer.", file=sys.stderr, flush=True)
        return None
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
