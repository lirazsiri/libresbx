"""macOS process observations without reaping an owned child."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import psutil


def child_exited(pid: int) -> bool:
    """Keep the child unreaped so its process-group ID cannot be reused."""
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def start_time(pid: int) -> int | None:
    try:
        return int(psutil.Process(pid).create_time() * 1_000_000)
    except (psutil.Error, OSError):
        return None


def live_group_members(pgid: int, *, exclude: int | None = None) -> tuple[int, ...]:
    members = []
    for process in psutil.process_iter(("pid", "status")):
        if process.pid == 0 or process.pid == exclude:
            continue
        try:
            if os.getpgid(process.pid) == pgid and process.info["status"] != psutil.STATUS_ZOMBIE:
                members.append(process.pid)
        except (psutil.NoSuchProcess, ProcessLookupError, PermissionError):
            continue
    return tuple(sorted(members))


def signal_group(pgid: int, signum: int) -> None:
    """Darwin returns EPERM when a group contains only zombies."""
    try:
        os.killpg(pgid, signum)
    except ProcessLookupError:
        pass
    except PermissionError:
        if live_group_members(pgid):
            raise


def memory_exceeded(pgid: int, limit: int) -> bool:
    """Bound aggregate resident memory where RLIMIT_AS is unavailable."""
    resident = 0
    for pid in live_group_members(pgid):
        try:
            resident += psutil.Process(pid).memory_info().rss
        except psutil.NoSuchProcess:
            continue
        if resident > limit:
            return True
    return False


def guard_child(parent: int, argv: list[str]) -> int:
    """Retire SSH when its forwarding helper exits, including SIGKILL."""
    stopped = False

    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True

    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, stop)
    child = subprocess.Popen(argv)
    try:
        while not stopped and os.getppid() == parent:
            try:
                return child.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
        return 1
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    raise SystemExit(guard_child(int(sys.argv[1]), sys.argv[2:]))
