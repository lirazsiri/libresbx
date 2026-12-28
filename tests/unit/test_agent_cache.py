"""Cross-platform releases are downloaded once and never executed on the host."""

import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path
from dataclasses import replace

import pytest

from libresbx.agent_cache import resolve_cached_agent
from libresbx.host_agents import HostAgentDependencies

# Resolve the system extractor before the isolated fixture changes PATH.
TAR = shutil.which("tar")


def fixture(tmp_path, agent="codex", *, fail=False, npm12=False):
    calls = []
    version = {"codex": b"codex-cli 1.2.3\n", "claude": b"1.2.3 (Claude Code)\n", "opencode": b"v1.2.3\n"}[agent]
    def run(argv, **options):
        calls.append(tuple(argv))
        if argv == ("/native/" + agent, "--version"):
            return subprocess.CompletedProcess(argv, 0, version, b"")
        if argv[1] == "view":
            return subprocess.CompletedProcess(argv, 0, b'["1.2.4"]' if npm12 else b'"1.2.4"', b"")
        if argv[1] == "pack":
            assert "--ignore-scripts" in argv
            if fail:
                return subprocess.CompletedProcess(argv, 1, b"", b"unavailable")
            directory = Path(argv[argv.index("--pack-destination") + 1])
            header = bytearray(20)
            header[:7] = b"\x7fELF\x02\x01\x01"
            header[18:20] = (183).to_bytes(2, "little")
            name = "opencode.exe" if agent == "opencode" else agent
            with tarfile.open(directory / "release.tgz", "w:gz") as archive:
                info = tarfile.TarInfo("package/bin/" + name)
                info.size = len(header)
                info.mode = 0o755
                archive.addfile(info, io.BytesIO(header))
            item = {"filename": "release.tgz"}
            records = {"@openai/codex": item} if npm12 else [item]
            return subprocess.CompletedProcess(argv, 0, json.dumps(records).encode(), b"")
        if argv[1] == "-xf":
            return subprocess.run(argv, capture_output=True, check=False)
        pytest.fail("Linux payload was executed on the host: " + repr(argv))
    deps = HostAgentDependencies(
        which=lambda name, path: TAR if name == "tar" else "/native/" + name,
        bounded_run=run, system=lambda: "Darwin", machine=lambda: "arm64",
    )
    return deps, calls, {"HOME": str(tmp_path), "PATH": "/native"}


@pytest.mark.parametrize("agent", ("codex", "claude", "opencode"))
def test_new_sandboxes_share_a_cached_linux_release_without_host_execution(tmp_path, agent):
    deps, calls, env = fixture(tmp_path, agent)
    first = resolve_cached_agent(agent, environment=env, dependencies=deps)
    assert first is not None
    second = resolve_cached_agent(agent, environment=env, dependencies=deps)
    assert second == first
    assert sum(argv[1] == "pack" for argv in calls) == 1
    assert first.mount_specification.endswith(":ro")
    assert first.directory
    assert "linux-arm64" in first.source
    assert "1.2.3" in first.source
    assert "agent-downloads" not in first.source
    assert "agent-locks" not in first.source


@pytest.mark.parametrize("npm12", [False, True])
def test_update_keeps_old_release_available_and_pins_each_mount(tmp_path, npm12):
    deps, calls, env = fixture(tmp_path, npm12=npm12)
    first = resolve_cached_agent("codex", environment=env, dependencies=deps)
    updated = resolve_cached_agent("codex", environment=env, dependencies=deps, latest=True)
    assert updated.source != first.source
    assert "1.2.4" in updated.source
    assert Path(first.source).is_dir()
    assert Path(updated.source).is_dir()
    assert sum(argv[1] == "pack" for argv in calls) == 2
    assert resolve_cached_agent("codex", environment=env, dependencies=deps) == updated


def test_dry_run_never_creates_or_downloads_a_missing_release(tmp_path):
    deps, calls, env = fixture(tmp_path)
    assert resolve_cached_agent("codex", environment=env, dependencies=deps, allow_download=False) is None
    assert calls == [("/native/codex", "--version")]
    assert not (tmp_path / ".cache").exists()


def test_warm_cache_does_not_follow_host_upgrades_or_require_npm(tmp_path):
    deps, calls, env = fixture(tmp_path)
    first = resolve_cached_agent("codex", environment=env, dependencies=deps)
    def unexpected(*args, **kwargs):
        pytest.fail("warm cache must not check for or download updates")
    offline = replace(deps, which=lambda *a: None, bounded_run=unexpected)
    assert resolve_cached_agent("codex", environment=env, dependencies=offline) == first


def test_failed_download_does_not_publish_an_incomplete_payload(tmp_path):
    deps, calls, env = fixture(tmp_path, fail=True)
    assert resolve_cached_agent("codex", environment=env, dependencies=deps) is None
    assert not (tmp_path / ".cache/libresbx/agent-payloads/codex/linux-arm64/1.2.3").exists()
    assert not list((tmp_path / ".cache/libresbx/agent-downloads").iterdir())
