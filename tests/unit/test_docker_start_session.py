"""Exercise the startup shell against an actual detached child process."""

from contextlib import suppress
import json
import os
import signal
import subprocess
import sys

from libresbx.microsandbox_backend import _DOCKER_START_SCRIPT


def test_daemon_detaches_and_releases_startup_lock(tmp_path):
    state = tmp_path / "state.json"
    daemon = tmp_path / "dockerd"
    daemon.write_text(f'''#!{sys.executable}
import json, os, time
try:
    os.fstat(9)
    lock_inherited = True
except OSError:
    lock_inherited = False
with open({str(state)!r}, "w") as stream:
    json.dump(dict(
        pid=os.getpid(),
        sid=os.getsid(0),
        lock_inherited=lock_inherited,
        stdin_eof=os.read(0, 1) == b"",
    ), stream)
while True:
    time.sleep(1)
''')
    daemon.chmod(0o755)
    probe = tmp_path / "docker"
    probe.write_text(f'''#!{sys.executable}
import json, os, sys
try:
    os.kill(json.load(open({str(state)!r}))["pid"], 0)
except (OSError, ValueError): sys.exit(1)
''')
    probe.chmod(0o755)
    script = (
        _DOCKER_START_SCRIPT.replace("/usr/bin/dockerd", str(daemon))
        .replace("/run/libresbx-dockerd.lock", str(tmp_path / "lock"))
        .replace("/run/libresbx-dockerd.log", str(tmp_path / "log"))
    )
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]}
    process = subprocess.Popen(
        ["sh", "-c", script], env=env, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        _, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stderr
        record = json.loads(state.read_text())
        assert record["sid"] != process.pid
        assert record["stdin_eof"]
        assert not record["lock_inherited"]
        # The launcher has exited; daemon lifetime and the lock are independent.
        os.kill(record["pid"], 0)
        subprocess.run(["flock", "-n", str(tmp_path / "lock"), "true"], check=True)
        subprocess.run(["sh", "-c", script], env=env, check=True, timeout=3)
        assert json.loads(state.read_text())["pid"] == record["pid"]
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        if state.exists():
            with suppress(ProcessLookupError):
                os.kill(json.loads(state.read_text())["pid"], signal.SIGTERM)
