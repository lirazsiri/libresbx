"""Native macOS process lifecycle checks; Linux retains its procfs tests."""

import os
import select
import sys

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
