"""The PPA launcher must fail closed and reuse an installed version offline."""
import os
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize("architecture,cpu", [("amd64", "x86_64"), ("arm64", "aarch64")])
def test_ubuntu_launcher_checks_before_extracting_and_reuses_cache(tmp_path, architecture, cpu):
    script = Path(__file__).parents[1] / "distribution/ppa/sbx"
    commands = tmp_path / "tools"
    commands.mkdir()

    def tool(path, body):
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    tool(commands / "dpkg", "echo " + architecture)
    tool(commands / "curl", 'echo "$@" >&2; exit 0')
    tool(commands / "sha256sum", "exit 1")
    tool(commands / "tar", "echo UNVERIFIED >&2; exit 1")
    env = dict(os.environ, PATH=f"{commands}:/usr/bin:/bin", XDG_CACHE_HOME=str(tmp_path))
    result = subprocess.run([script], env=env, text=True, capture_output=True)
    assert result.returncode and "checksum failed" in result.stderr
    assert cpu + "-unknown-linux-gnu.tar.gz" in result.stderr
    assert "UNVERIFIED" not in result.stderr
    base = tmp_path / "libresbx-ppa"
    assert not list(base.iterdir())
    binary = base / ("@VERSION@-" + cpu) / "bin/sbx"
    binary.parent.mkdir(parents=True)
    tool(binary, 'printf "%s\\n" "$@"; exit 17')
    result = subprocess.run([script, "a b", "--help"], env=env, text=True, capture_output=True)
    assert result.returncode == 17 and result.stdout == "a b\n--help\n"
    assert not result.stderr
