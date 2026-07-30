#!/usr/bin/env python3
"""Standalone host hook using LibreSBX's shipped guest-process conveniences."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from libresbx.sync_client import copy_from, copy_to, popen, run


def main() -> int:
    try:
        (reason,) = sys.argv[1:]
    except ValueError:
        return 64
    if reason not in {
        "explicit",
        "post-run",
        "post-exec",
        "pre-stop",
        "pre-remove",
    }:
        return 64

    host_project = Path(os.environ["LIBRESBX_SYNC_HOST_PROJECT"])
    guest_root = Path(os.environ["LIBRESBX_SYNC_GUEST_ROOT"])
    temporary = Path(os.environ["LIBRESBX_SYNC_TMPDIR"])
    host_source = temporary / "python-source"
    host_source.write_text(f"python:{reason}\n")
    guest_temporary = guest_root / ".libresbx-python-sync.tmp"
    guest_result = guest_root / ".libresbx-python-sync"

    copy_to(host_source, guest_temporary)
    run(("mv", "-f", "--", guest_temporary, guest_result))

    dialogue = popen(
        (
            "sh",
            "-c",
            'IFS= read -r request; printf "guest-reply:%s\\n" "$request"',
        ),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    reply, _ = dialogue.communicate("host-request\n")
    if dialogue.returncode != 0 or reply != "guest-reply:host-request\n":
        raise RuntimeError("guest dialogue did not complete")

    host_temporary = host_project / ".libresbx-python-sync.tmp"
    copy_from(guest_result, host_temporary)
    os.replace(host_temporary, host_project / ".libresbx-python-sync")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
