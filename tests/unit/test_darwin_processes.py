"""Native macOS process lifecycle checks; Linux retains its procfs tests."""

import os
import select
import sys
import subprocess
import time

import pytest

from libresbx.local_sessions import RawPtyProcess
from libresbx.sessions import TerminalSpec

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS process APIs")


def test_native_pty_detach_reaps_transport_after_slave_hangup():
    endpoint = RawPtyProcess.start(
        (sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"),
        environment=dict(os.environ),
        terminal=TerminalSpec(24, 80, "xterm"),
    )
    try:
        assert select.select((endpoint.fileno(),), (), (), 5)[0]
        assert b"ready" in endpoint.read(4096)
        endpoint.detach()
        assert endpoint.poll() is not None
        endpoint.detach()
    finally:
        endpoint.detach()


def test_process_inventory_never_treats_kernel_pid_zero_as_owned_group():
    from libresbx.darwin_processes import live_group_members, start_time

    assert 0 not in live_group_members(os.getpgrp())
    assert start_time(os.getpid()) is not None


def test_finished_git_child_keeps_its_group_identity_until_reaped():
    from libresbx.darwin_processes import child_exited
    from libresbx.git_return import _capture_process_group_identity

    child = subprocess.Popen(
        ("/usr/bin/true",), start_new_session=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 5
        while not child_exited(child.pid) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert child_exited(child.pid)
        identity = _capture_process_group_identity(child, (child.stdout, child.stderr))
        assert identity.process_group == child.pid
        assert identity.session == child.pid
        assert identity.leader_start_time > 0
    finally:
        child.wait(timeout=5)
        child.stdout.close()
        child.stderr.close()
