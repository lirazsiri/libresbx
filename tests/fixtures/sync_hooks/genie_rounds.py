#!/usr/bin/env python3
"""Genie-shaped repeated plan/merge/apply hook over a generic guest wrapper."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def guest_exec(*argv: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
    wrapper = os.environ["LIBRESBX_GUEST_EXEC"]
    return subprocess.run((wrapper, *argv), check=True, text=True, **kwargs)


def plan(guest_state: Path, round_number: int) -> str:
    completed = guest_exec(
        "sh",
        "-c",
        'value=absent; test ! -f "$1" || value=$(cat "$1"); '
        'printf "plan:%s:%s\\n" "$2" "$value"',
        "guest-plan",
        str(guest_state),
        str(round_number),
        capture_output=True,
    )
    return completed.stdout


def merge(plan_text: str, desired: str, destination: Path) -> str:
    merged = f"{plan_text.strip()}|desired:{desired}\n"
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(merged)
    os.replace(temporary, destination)
    return merged


def apply(guest_state: Path, merged: str) -> str:
    wrapper = os.environ["LIBRESBX_GUEST_EXEC"]
    process = subprocess.Popen(
        (
            wrapper,
            "sh",
            "-c",
            'set -eu; IFS= read -r instruction; '
            'desired=${instruction##*|desired:}; '
            'temporary="$1.tmp.$$"; printf "%s\\n" "$desired" >"$temporary"; '
            'mv -f -- "$temporary" "$1"; printf "applied:%s\\n" "$desired"',
            "guest-apply",
            str(guest_state),
        ),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    stdout, _ = process.communicate(merged)
    if process.returncode != 0:
        raise subprocess.CalledProcessError(process.returncode, process.args)
    return stdout


def main() -> int:
    if sys.argv[1:] != ["sync"]:
        return 64

    host_project = Path(os.environ["LIBRESBX_SYNC_HOST_PROJECT"])
    guest_root = Path(os.environ["LIBRESBX_SYNC_GUEST_ROOT"])
    host_merge = Path(os.environ["LIBRESBX_SYNC_TMPDIR"]) / "merged-plan"
    guest_state = guest_root / ".genie-shaped-state"
    desired = "converged"
    events: list[str] = []

    for round_number in (1, 2):
        proposal = plan(guest_state, round_number)
        events.append(f"guest-plan-{round_number}")
        merged = merge(proposal, desired, host_merge)
        events.append(f"host-merge-{round_number}")
        result = apply(guest_state, merged)
        if result != f"applied:{desired}\n":
            raise RuntimeError(f"unexpected apply result: {result!r}")
        events.append(f"guest-apply-{round_number}")
        if guest_exec(
            "cat",
            "--",
            str(guest_state),
            capture_output=True,
        ).stdout != f"{desired}\n":
            raise RuntimeError("guest apply did not converge")
        events.append(f"host-verify-{round_number}")

    destination = host_project / ".libresbx-genie-rounds"
    temporary = destination.with_suffix(".tmp")
    temporary.write_text("\n".join(events) + "\n")
    os.replace(temporary, destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
