"""Host-native Codex and Claude payload resolution contracts."""

import json
import os
import subprocess

import pytest

from libresbx.host_agents import HostAgentDependencies, resolve_host_agent


def _elf(path):
    header = bytearray(64)
    header[:7] = b"\x7fELF\x02\x01\x01"
    header[18:20] = (62).to_bytes(2, "little")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header)
    path.chmod(0o755)
    return path


def _dependencies(command, *, version_status=0, version_output=None, **overrides):
    def run(argv, **kwargs):
        assert tuple(argv) == (str(argv[0]), "--version")
        marker = version_output or f"{command.name} 1.2.3"
        return subprocess.CompletedProcess(argv, version_status, marker, "")

    values = {
        "which": lambda _name, _path: str(command),
        "run": run,
        "system": lambda: "Linux",
        "machine": lambda: "x86_64",
    }
    values.update(overrides)
    return HostAgentDependencies(**values)


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_direct_elf_resolves_only_the_canonical_executable(tmp_path, agent):
    command = _elf(tmp_path / "install" / agent)
    alias = tmp_path / "bin" / agent
    alias.parent.mkdir()
    alias.symlink_to(command)

    payload = resolve_host_agent(
        agent,
        environment={"PATH": str(alias.parent)},
        dependencies=_dependencies(alias),
    )

    assert payload is not None
    assert payload.source == str(command)
    assert payload.directory is False
    assert payload.guest_source == f"/opt/libresbx/host-tools/{agent}"
    assert payload.executable == payload.guest_source
    assert payload.mount_specification == (
        f"{command}:/opt/libresbx/host-tools/{agent}:ro"
    )
    assert payload.script == (
        f'{agent}=exec /opt/libresbx/host-tools/{agent} "$@"'
    )


def test_official_codex_npm_layout_mounts_only_the_bounded_musl_target(tmp_path):
    root = tmp_path / "lib" / "node_modules" / "@openai" / "codex"
    launcher = root / "bin" / "codex.js"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/usr/bin/env node\n")
    launcher.chmod(0o755)
    (root / "package.json").write_text(
        json.dumps(
            {
                "name": "@openai/codex",
                "optionalDependencies": {"@openai/codex-linux-x64": "1.2.3"},
            }
        )
    )
    platform_root = root / "node_modules" / "@openai" / "codex-linux-x64"
    platform_root.mkdir(parents=True)
    (platform_root / "package.json").write_text(
        json.dumps({"name": "@openai/codex-linux-x64"})
    )
    target = platform_root / "vendor" / "x86_64-unknown-linux-musl"
    command = _elf(target / "bin" / "codex")
    (target / "codex-package.json").write_text("{}")
    sibling = platform_root / "vendor" / "aarch64-unknown-linux-musl" / "secret"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("not exposed")

    payload = resolve_host_agent(
        "codex",
        environment={"PATH": "/unused"},
        dependencies=_dependencies(launcher, version_output="codex-cli 1.2.3"),
    )

    assert payload is not None
    assert payload.source == str(target)
    assert payload.directory is True
    assert payload.executable == "/opt/libresbx/host-tools/codex/bin/codex"
    assert payload.mount_specification == (
        f"{target}:/opt/libresbx/host-tools/codex:ro"
    )
    assert str(sibling) not in payload.mount_specification
    assert command.exists()


def test_fingerprint_is_sorted_metadata_and_excludes_atime(tmp_path):
    command = _elf(tmp_path / "codex")
    dependencies = _dependencies(command, version_output="codex-cli 1.2.3")

    first = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert first is not None
    metadata = command.stat()
    os.utime(
        command,
        ns=(metadata.st_atime_ns + 10_000_000_000, metadata.st_mtime_ns),
    )
    second = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert second is not None
    os.utime(
        command,
        ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1),
    )
    third = resolve_host_agent("codex", environment={}, dependencies=dependencies)
    assert third is not None

    assert first.fingerprint == second.fingerprint
    assert third.fingerprint != first.fingerprint


@pytest.mark.parametrize(
    "dependencies",
    [
        HostAgentDependencies(which=lambda _name, _path: None),
        HostAgentDependencies(
            which=lambda _name, _path: "/missing",
            system=lambda: "Darwin",
            machine=lambda: "x86_64",
        ),
    ],
)
def test_absence_or_incompatible_platform_chooses_fallback(dependencies):
    assert resolve_host_agent("codex", environment={}, dependencies=dependencies) is None


def test_invalid_elf_or_version_error_chooses_fallback(tmp_path):
    command = tmp_path / "claude"
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    assert (
        resolve_host_agent(
            "claude",
            environment={},
            dependencies=_dependencies(command),
        )
        is None
    )

    _elf(command)
    assert (
        resolve_host_agent(
            "claude",
            environment={},
            dependencies=_dependencies(command, version_status=2),
        )
        is None
    )
