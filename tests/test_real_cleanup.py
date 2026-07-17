"""Capability-gated proof that a real sandbox leaves no unique runtime state."""

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from conftest import SOURCE_ROOT


KNOWN_CAPABILITY_DENIALS = (
    "creating new namespace failed",
    "no permissions to creating new namespace",
    "operation not permitted",
    "user namespaces are not enabled",
    "failed to write uid map",
)


def _proc_references(marker: str):
    process_arguments = []
    mount_entries = []
    for process in Path("/proc").glob("[0-9]*"):
        try:
            command = (process / "cmdline").read_bytes().replace(b"\0", b" ")
            if marker.encode() in command:
                process_arguments.append((process.name, command.decode(errors="replace")))
            mounts = (process / "mountinfo").read_text(errors="replace")
            if marker in mounts:
                mount_entries.extend(
                    (process.name, line) for line in mounts.splitlines() if marker in line
                )
        except OSError:
            # /proc entries can disappear or reject a read between globbing
            # and inspection; neither case is evidence of retained state.
            continue
    return process_arguments, mount_entries


def _wait_for(path: Path, process: subprocess.Popen, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            pytest.fail(
                "sandbox exited after capability preflight: "
                f"exit={process.returncode}, stdout={stdout!r}, stderr={stderr!r}"
            )
        time.sleep(0.02)
    process.terminate()
    process.wait(timeout=5)
    pytest.fail("sandbox timed out after capability preflight")


def _preflight(cwd: Path, environment: dict[str, str]):
    """Skip only a recognized host capability denial before cleanup assertions."""

    result = subprocess.run(
        [sys.executable, "-m", "bwrapwrap.cli", "--no-kvm", "true"],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode == 0:
        return
    detail = f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    diagnostic = f"{result.stdout}\n{result.stderr}".lower()
    if any(message in diagnostic for message in KNOWN_CAPABILITY_DENIALS):
        pytest.skip(f"real bubblewrap capability unavailable: {detail}")
    pytest.fail(
        "real bubblewrap preflight failed without a recognized capability denial: "
        f"exit={result.returncode}, {detail}"
    )


def test_real_sandbox_cleans_unique_process_mount_and_staging_paths(tmp_path):
    helper = Path("/usr/bin/bwrap")
    if not helper.is_file() or not os.access(helper, os.X_OK):
        pytest.skip("real bubblewrap capability unavailable: /usr/bin/bwrap missing")
    if not Path("/proc/self/mountinfo").is_file():
        pytest.skip("real cleanup inspection unavailable: /proc mountinfo missing")

    token = f"bww-cleanup-{uuid.uuid4().hex}"
    root = tmp_path / token
    cwd = root / "project"
    external = root / "outside" / "fixture-agent"
    staging = root / "runtime"
    home = root / "home"
    for directory in (cwd, external.parent, staging, home):
        directory.mkdir(parents=True)
    external.write_text(
        "#!/bin/sh\n"
        "touch \"$1/ready\"\n"
        "while test ! -e \"$1/release\"; do /bin/sleep 0.02; done\n"
    )
    external.chmod(0o700)

    environment = os.environ.copy()
    environment.update(
        {
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(SOURCE_ROOT),
            "TMPDIR": str(staging),
        }
    )
    _preflight(cwd, environment)
    process = subprocess.Popen(
        [sys.executable, "-m", "bwrapwrap.cli", "--no-kvm", str(external), str(cwd)],
        cwd=cwd,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for(cwd / "ready", process)
        active_processes, active_mounts = _proc_references(token)
        assert active_processes, "active sandbox command did not expose its unique path"
        assert active_mounts, "active sandbox mount table did not expose its unique path"
        (cwd / "release").touch()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, (stdout, stderr)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        remaining_processes, remaining_mounts = _proc_references(token)
        if not remaining_processes and not remaining_mounts:
            break
        time.sleep(0.02)
    assert remaining_processes == []
    assert remaining_mounts == []
    assert list(staging.iterdir()) == []


def test_arbitrary_early_exit_cannot_be_reported_as_a_capability_skip(tmp_path):
    process = subprocess.Popen(
        ["/bin/sh", "-c", "printf arbitrary-failure >&2; exit 2"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    with pytest.raises(pytest.fail.Exception, match="exit=2"):
        _wait_for(tmp_path / "never-ready", process)
