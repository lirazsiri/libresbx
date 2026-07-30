#!/usr/bin/env python3
"""Iterative plan/merge/apply synchronization using a LibreSBX guest."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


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
    host_merge = Path(os.environ["LIBRESBX_SYNC_TMPDIR"]) / "merged-plan"
    desired = "converged"
    events: list[str] = []

    class GuestWorkflow:
        """All operations that cross from this host hook into the guest."""

        def __init__(self) -> None:
            self._execute = os.environ["LIBRESBX_GUEST_EXEC"]
            self._state = guest_root / ".genie-shaped-state"

        def _run(
            self, *argv: str, capture_output: bool = False
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                (self._execute, *argv),
                check=True,
                capture_output=capture_output,
                text=True,
            )

        def plan(self, round_number: int) -> str:
            completed = self._run(
                "sh",
                "-c",
                'value=absent; test ! -f "$1" || value=$(cat "$1"); '
                'printf "plan:%s:%s\\n" "$2" "$value"',
                "guest-plan",
                str(self._state),
                str(round_number),
                capture_output=True,
            )
            return completed.stdout

        def apply(self, merged_plan: str) -> str:
            process = subprocess.Popen(
                (
                    self._execute,
                    "sh",
                    "-c",
                    'set -eu; IFS= read -r instruction; '
                    'desired=${instruction##*|desired:}; '
                    'temporary="$1.tmp.$$"; '
                    'printf "%s\\n" "$desired" >"$temporary"; '
                    'mv -f -- "$temporary" "$1"; '
                    'printf "applied:%s\\n" "$desired"',
                    "guest-apply",
                    str(self._state),
                ),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            stdout, _ = process.communicate(merged_plan)
            if process.returncode != 0:
                raise subprocess.CalledProcessError(
                    process.returncode, process.args
                )
            return stdout

        def read_state(self) -> str:
            return self._run(
                "cat",
                "--",
                str(self._state),
                capture_output=True,
            ).stdout

    def merge_plan(proposal: str) -> str:
        merged = f"{proposal.strip()}|desired:{desired}\n"
        temporary = host_merge.with_suffix(".tmp")
        temporary.write_text(merged)
        os.replace(temporary, host_merge)
        return merged

    guest = GuestWorkflow()
    for round_number in (1, 2):
        proposal = guest.plan(round_number)
        events.append(f"guest-plan-{round_number}")
        merged = merge_plan(proposal)
        events.append(f"host-merge-{round_number}")
        result = guest.apply(merged)
        if result != f"applied:{desired}\n":
            raise RuntimeError(f"unexpected apply result: {result!r}")
        events.append(f"guest-apply-{round_number}")
        if guest.read_state() != f"{desired}\n":
            raise RuntimeError("guest apply did not converge")
        events.append(f"host-verify-{round_number}")

    destination = host_project / ".libresbx-genie-rounds"
    temporary = destination.with_suffix(".tmp")
    temporary.write_text("\n".join(events) + "\n")
    os.replace(temporary, destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
