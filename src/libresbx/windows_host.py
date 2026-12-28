"""Windows host services for the Linux guest backend."""

from __future__ import annotations

import errno
import msvcrt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import winreg

import psutil
import pywintypes
import win32api
import win32con
import win32file
import win32job
import win32pipe
import win32process
import win32security as security
import winerror

LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8


def memory_status_mib() -> tuple[int, int]:
    """Return physical RAM and the remaining Windows commit budget in MiB."""
    try:
        status = win32api.GlobalMemoryStatusEx()
    except pywintypes.error as exc:
        raise OSError(exc.strerror) from exc
    return status["TotalPhys"] // 2**20, status["AvailPageFile"] // 2**20


def private_directory(path):
    """Accept the ACL set by Python mkdir(mode=0o700) on Windows."""
    try:
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        user = security.GetTokenInformation(token, security.TokenUser)[0]
        descriptor = security.GetFileSecurity(
            os.fspath(path), security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION
        )
        owner = descriptor.GetSecurityDescriptorOwner()
        dacl = descriptor.GetSecurityDescriptorDacl()
        admins = security.CreateWellKnownSid(security.WinBuiltinAdministratorsSid)
        # An elevated process can create objects owned by Administrators.
        # Only accept that group when it is this token's default owner.
        if owner != user and not (
            owner == admins and security.GetTokenInformation(token, security.TokenOwner) == admins
        ):
            return False
        if dacl is None:
            return False
        trusted = (user, security.ConvertStringSidToSid("S-1-3-4"),  # OWNER RIGHTS
                   security.CreateWellKnownSid(security.WinLocalSystemSid),
                   admins)
        for index in range(dacl.GetAceCount()):
            ace = dacl.GetAce(index)
            if ace[0][0] != security.ACCESS_DENIED_ACE_TYPE and ace[-1] not in trusted:
                return False
        return True
    except pywintypes.error as exc:
        raise OSError(exc.strerror) from exc


def _git_locations():
    # Search explicit PATH entries only. Never implicitly execute a git.exe
    # supplied by the current project.
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"'))
        if directory.is_absolute():
            yield directory / "git.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\GitForWindows") as key:
                root, _ = winreg.QueryValueEx(key, "InstallPath")
                yield Path(root) / "cmd/git.exe"
        except OSError:
            pass
    for key, suffix in (("ProgramFiles", "Git"), ("LOCALAPPDATA", "Programs/Git")):
        if key in os.environ:
            yield Path(os.environ[key]) / suffix / "cmd/git.exe"
    yield (Path.home() / ".cache/codex-runtimes/codex-primary-runtime"
           / "dependencies/native/git/cmd/git.exe")
    if "LOCALAPPDATA" in os.environ:
        yield Path(os.environ["LOCALAPPDATA"]) / "LibreSBX/MinGit/cmd/git.exe"


def find_git():
    return next((str(p) for p in _git_locations() if p.is_absolute() and p.is_file()), None)


def find_program(name, path=None):
    """Search explicit absolute PATH directories without the implicit current directory."""
    for directory in os.get_exec_path({"PATH": path} if path is not None else None):
        directory = directory.strip('"')
        if os.path.isabs(directory):
            candidate = shutil.which(os.path.join(directory, name))
            if candidate:
                return candidate
    return None


def inherited_crlf_conversion(git, root):
    """Check the one Git setting that affects copied Windows worktree bytes."""
    result = subprocess.run(
        [git, "-C", root, "config", "--show-scope", "--type=bool-or-str",
         "--get", "core.autocrlf"],
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        stdin=subprocess.DEVNULL, capture_output=True, check=False,
    )
    # Repository settings already travel with .git and must be preserved.
    return result.returncode == 0 and result.stdout.lower().split() in (
        [b"system", b"true"], [b"global", b"true"],
        [b"system", b"input"], [b"global", b"input"],
    )


def git_environment():
    # The native msb CLI needs SystemDrive to resolve its ProgramData path.
    return {key: os.environ[key] for key in (
        "SYSTEMDRIVE", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
        "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    ) if key in os.environ}


def flock(file, flags):
    """Use the same byte range for all readers and writers, even at EOF."""
    fd = file if isinstance(file, int) else file.fileno()
    handle = msvcrt.get_osfhandle(fd)
    offset = pywintypes.OVERLAPPED()
    try:
        if flags == LOCK_UN:
            win32file.UnlockFileEx(handle, 0, 1, offset)
        else:
            mode = win32con.LOCKFILE_EXCLUSIVE_LOCK if flags & LOCK_EX else 0
            if flags & LOCK_NB:
                mode |= win32con.LOCKFILE_FAIL_IMMEDIATELY
            win32file.LockFileEx(handle, mode, 0, 1, offset)
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_LOCK_VIOLATION:
            raise BlockingIOError(errno.EAGAIN, exc.strerror) from exc
        raise OSError(exc.strerror) from exc


def pipe_ready(fd, timeout):
    """Poll a synchronous anonymous pipe. select() accepts only sockets here."""
    handle = msvcrt.get_osfhandle(fd)
    deadline = time.monotonic() + timeout
    while True:
        try:
            if win32pipe.PeekNamedPipe(handle, 0)[1]:
                return True
        except pywintypes.error as exc:
            if exc.winerror == winerror.ERROR_BROKEN_PIPE:
                return True
            raise OSError(exc.strerror) from exc
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(0.005, left))


def guest_exec_wrapper(directory, executable, sandbox, environment):
    """Build a native argv-preserving launcher in the private hook directory."""
    from distlib.scripts import ScriptMaker

    command = [executable, "exec", "--stream", "--quiet", sandbox, "--"]
    source = Path(directory, "guest-exec.py")
    with source.open("x", encoding="utf8", newline="\n") as stream:
        stream.write("#!python -I\nimport os, subprocess, sys\n")
        if "MSB_HOME" in environment:
            stream.write(f"os.environ['MSB_HOME'] = {environment['MSB_HOME']!r}\n")
        stream.write(f"sys.exit(subprocess.call({command!r} + sys.argv[1:]))\n")
    maker = ScriptMaker(directory, directory)
    maker.force = True
    launcher, = maker.make(source.name)
    return launcher


def hook_command(argv):
    extension = Path(argv[0]).suffix.lower()
    if extension == ".py":
        return (sys.executable, *argv)
    if extension == ".ps1":
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return (str(shell), "-NoProfile", "-NonInteractive", "-File", *argv)
    if extension == ".sh":
        git = find_git()
        if git:
            shell = Path(git).parent.parent / "usr/bin/sh.exe"
            if shell.is_file():
                return (str(shell), *argv)
    return argv


def _job(limits, *, allow_breakaway=False):
    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    basic = info["BasicLimitInformation"]
    basic["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if allow_breakaway:
        # msb create starts its persistent VM with CREATE_BREAKAWAY_FROM_JOB.
        # A job without this permission makes CreateProcess fail with error 5.
        basic["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_BREAKAWAY_OK
    if limits:
        basic["LimitFlags"] |= (win32job.JOB_OBJECT_LIMIT_PROCESS_TIME
                                | win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY)
        basic["PerProcessUserTimeLimit"] = int(limits.child_cpu_seconds * 10**7)
        info["ProcessMemoryLimit"] = limits.child_memory_bytes
    win32job.SetInformationJobObject(job, kind, info)
    return job


def resume_in_job(process, job):
    """Contain the process before its first instruction can start children."""
    win32job.AssignProcessToJobObject(job, process._handle)
    initial, = psutil.Process(process.pid).threads()
    thread = win32api.OpenThread(win32con.THREAD_SUSPEND_RESUME, False, initial.id)
    try:
        win32process.ResumeThread(thread)
    finally:
        thread.Close()


def start_forwarder(argv, environment):
    """Closing the helper or its job also stops ssh and its msb proxy."""
    job = _job(None)
    process = subprocess.Popen(
        argv, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=win32con.CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW,
    )
    try:
        resume_in_job(process, job)
    except (pywintypes.error, psutil.Error, ValueError) as exc:
        process.kill()
        job.Close()
        raise OSError(str(exc)) from exc
    return process, job


def capture(argv, *, env, timeout, stdout_limit, stderr_limit, stdin=subprocess.DEVNULL,
            cwd=None, limits=None, keep_descendants=False):
    """Read at most limit + 1 per stream so callers can detect overflow."""
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        job = _job(limits, allow_breakaway=keep_descendants)
        with subprocess.Popen(
            argv, env=env, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0, creationflags=win32con.CREATE_SUSPENDED,
        ) as process:
            try:
                resume_in_job(process, job)
                out, err = bytearray(), bytearray()
                streams = {process.stdout: (out, stdout_limit), process.stderr: (err, stderr_limit)}
                while streams or process.poll() is None:
                    if deadline is not None and time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(argv, timeout, bytes(out), bytes(err))
                    progress = False
                    for stream, (data, size) in tuple(streams.items()):
                        if not pipe_ready(stream.fileno(), 0):
                            continue
                        chunk = stream.read(min(65536, size - len(data) + 1))
                        progress = True
                        if not chunk:
                            del streams[stream]
                        data.extend(chunk)
                        if len(data) > size:
                            return subprocess.CompletedProcess(argv, 1, bytes(out), bytes(err))
                    if not progress:
                        time.sleep(0.005)
                if keep_descendants and process.returncode == 0:
                    # A successful msb create can leave a running VM.
                    kind = win32job.JobObjectExtendedLimitInformation
                    info = win32job.QueryInformationJobObject(job, kind)
                    info["BasicLimitInformation"]["LimitFlags"] = 0
                    win32job.SetInformationJobObject(job, kind, info)
                return subprocess.CompletedProcess(argv, process.returncode, bytes(out), bytes(err))
            finally:
                job.Close()
                if process.poll() is None:
                    process.kill()
    except (pywintypes.error, psutil.Error) as exc:
        raise OSError(str(exc)) from exc
