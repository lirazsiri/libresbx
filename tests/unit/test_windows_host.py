"""Native Windows checks. Use real Git with an isolated command search path."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

if sys.platform != "win32":
    pytest.skip("Windows host tests", allow_module_level=True)

from libresbx import cli, git_return as git, windows_host
from libresbx.config import encode_project_path
from libresbx.sbx_compat import classify


@pytest.fixture
def repo(tmp_path, monkeypatch):
    executable = windows_host.find_git()
    if not executable:
        pytest.skip("requires Git for Windows")
    # Simulate a per-user installation outside PATH.
    monkeypatch.setattr(windows_host, "_git_locations", lambda: [Path(executable)])
    directory = tmp_path / "sample project \u6d4b\u8bd5"
    subprocess.run([executable, "init", "-q", "-b", "main", directory], check=True)
    subprocess.run([executable, "-C", directory, "-c", "user.name=Test",
                    "-c", "user.email=test@example.org", "commit", "--allow-empty",
                    "-qm", "initial"], check=True)
    return directory


@pytest.mark.parametrize("token_owner,owner,extra,accepted", [
    ("BA", "BA", "", True),
    ("BA", "BA", "(A;OICI;FA;;;WD)", False),
    ("BA", "BU", "", False),
    ("user", "BA", "", False),
])
def test_private_directory_respects_the_process_default_owner(
    tmp_path, monkeypatch, token_owner, owner, extra, accepted
):
    security = windows_host.security
    descriptor = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{owner}D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW){extra}",
        security.SDDL_REVISION_1,
    )
    get_info = security.GetTokenInformation

    def token_info(token, kind):
        if kind == security.TokenOwner:
            if token_owner == "BA":
                return security.CreateWellKnownSid(security.WinBuiltinAdministratorsSid)
            return get_info(token, security.TokenUser)[0]
        return get_info(token, kind)

    monkeypatch.setattr(security, "GetTokenInformation", token_info)
    monkeypatch.setattr(security, "GetFileSecurity", lambda *args: descriptor)
    assert windows_host.private_directory(tmp_path) is accepted


def test_git_locations_do_not_search_the_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "git.exe").touch()
    monkeypatch.setenv("PATH", ";.")
    local = tmp_path / "Programs" / "Git" / "cmd" / "git.exe"
    local.parent.mkdir(parents=True)
    local.touch()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    paths = list(windows_host._git_locations())
    assert local in paths
    assert tmp_path / "git.exe" not in paths
    assert windows_host.find_program("git", ";.") is None


def test_private_mingit_when_git_is_missing(tmp_path, monkeypatch):
    def missing_key(*args):
        raise FileNotFoundError

    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(windows_host.winreg, "OpenKey", missing_key)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    private = tmp_path / "LibreSBX/MinGit/cmd/git.exe"
    private.parent.mkdir(parents=True)
    private.touch()
    assert windows_host.find_git() == str(private)


def test_git_proxy_escapes_long_windows_paths():
    transport = git.GuestGitTransport(
        r"C:\Program Files\msb.exe", "sample", "/workspace",
        python_executable="C:\\Users\\Test \u6d4b\\tools\\python.exe",
    )
    assert git.remote_ext_url(transport).startswith("ext::C:/Users/Test% \u6d4b/tools/python.exe ")
    with pytest.raises(git.GitWorkspaceError, match="shell-free"):
        git.remote_ext_url(git.GuestGitTransport(
            transport.msb_executable, "sample", "/workspace",
            python_executable=r"C:\Users\Test & command\python.exe",
        ))


def test_missing_git_stops_before_launch(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(windows_host, "_git_locations", lambda: ())
    assert cli.main(["--dry-run", str(tmp_path), "true"]) != 0
    assert "Git for Windows was not found" in capsys.readouterr().err


def test_nested_project_preview_without_home_or_git_on_path(repo, monkeypatch, capsys):
    monkeypatch.delenv("HOME")
    monkeypatch.setenv("USERPROFILE", str(repo.parent / "home"))
    launch = repo / "src" / "nested"
    launch.mkdir(parents=True)
    assert cli.main(["--dry-run", str(launch), "echo", "example"]) == 0
    plan = capsys.readouterr().out
    assert "# mode isolated-git" in plan
    assert "/sandboxed-git/sample project \u6d4b\u8bd5/src/nested" in plan
    assert "msb.exe" in plan
    component = encode_project_path(str(launch))
    assert not set(":/\\").intersection(component)


def test_windows_agent_memory_uses_available_commit_only_for_sizing(tmp_path, monkeypatch):
    status = {"TotalPhys": 16 * 1024**3, "AvailPageFile": 1800 * 1024**2}
    monkeypatch.setattr(windows_host.win32api, "GlobalMemoryStatusEx", lambda: status)

    def plan(memory=None):
        return cli.MicrosandboxPlan.build(
            str(tmp_path), ("opencode",), agent="opencode", memory=memory,
        )

    constrained = plan()
    assert constrained.memory == "768M"
    status["AvailPageFile"] = 8 * 1024**3
    ample = plan()
    assert ample.memory == "2048M"
    assert ample.sandbox_name == constrained.sandbox_name
    assert ample.reuse_identity == constrained.reuse_identity
    assert ample.force_reuse_identity == constrained.force_reuse_identity
    assert ample.identity != constrained.identity
    assert plan("768M").reuse_identity != constrained.reuse_identity
    status["AvailPageFile"] = 1024**3
    assert plan("4G").memory == "4G"


@pytest.mark.parametrize("mode", ["fast", "hardened"])
def test_isolated_generation_and_cleanup(repo, mode):
    layout = git.StateLayout.from_environment(os.environ)
    policy = git.plan_workspace(str(repo), git_seed_mode=mode)
    args = dict(sandbox_name="test", identity="1" * 64, policy=policy)
    original = {p: p.stat().st_mode for p in (repo / ".git/objects").rglob("*")}
    state = git.create_generation(layout, **args, created_at="2026-01-01T00:00:00Z")
    assert git.load_generation(layout, **args) == state
    with git._generation_lock(state):
        git.discard_generation(state, layout)
    assert not Path(state.directory).exists()
    assert all(p.stat().st_mode == mode for p, mode in original.items())


def test_workload_locks_are_shared_and_exclude_removal():
    layout = git.StateLayout.from_environment(os.environ)
    a = git.acquire_workload_lease(layout, "test")
    b = git.acquire_workload_lease(layout, "test")
    try:
        assert git.try_acquire_workload_exclusive(layout, "test") is None
        assert git.count_active_workloads(layout, "test") is None
    finally:
        a.release()
        b.release()
    assert git.count_active_workloads(layout, "test") == 0


def test_bounded_capture_is_binary_and_enforces_deadline():
    def capture(source, timeout=5):
        return windows_host.capture(
            [sys.executable, "-c", source], env=os.environ, timeout=timeout,
            stdout_limit=3, stderr_limit=100, limits=git.SyncLimits(),
        )

    assert capture("import sys;sys.stdout.buffer.write(bytes([0,10,255]))").stdout == b"\0\n\xff"
    assert capture("print('0123456789')").stdout == b"0123"
    with pytest.raises(subprocess.TimeoutExpired):
        capture("import time;time.sleep(10)", timeout=0.2)


@pytest.mark.parametrize("path", [r"C:\project folder\file", "D:/projects/test"])
def test_copy_identifies_windows_drive_as_host(path):
    assert classify(["cp", path, "box:/data"]).sandbox_endpoint_index == 2
    assert classify(["cp", "box:/data", path]).sandbox_endpoint_index == 1


def test_conpty_input_and_exit_status():
    from libresbx.windows_terminal import WindowsTerminal
    import time

    terminal = WindowsTerminal(
        [sys.executable, "-c", "print(input().upper()); exit(7)"], os.environ, (80, 24)
    )
    try:
        terminal.write(b"terminal-ready\r")
        output = b""
        end = time.monotonic() + 10
        while time.monotonic() < end:
            chunk = terminal.read(4096)
            output += chunk
            if not chunk and terminal.poll() is not None:
                break
            time.sleep(0.01)
        assert terminal.poll() == 7
        assert b"TERMINAL-READY" in output
    finally:
        terminal.detach()


def test_native_bitmap_paste_converts_to_png_without_touching_the_clipboard(monkeypatch):
    import win32clipboard as clipboard
    from libresbx import windows_terminal

    monkeypatch.setattr(clipboard, "OpenClipboard", lambda: None)
    monkeypatch.setattr(clipboard, "CloseClipboard", lambda: None)
    monkeypatch.setattr(clipboard, "GetClipboardSequenceNumber", lambda: 42)
    monkeypatch.setattr(clipboard, "IsClipboardFormatAvailable", lambda fmt: fmt == clipboard.CF_DIB)
    check_output = subprocess.check_output

    def with_bitmap(argv, **kwargs):
        argv[-1] = argv[-1].replace("[Windows.Forms.Clipboard]::GetImage()", "[Drawing.Bitmap]::new(2, 3)")
        return check_output(argv, **kwargs)

    monkeypatch.setattr(subprocess, "check_output", with_bitmap)
    mime, data = windows_terminal.clipboard_payload(1024)
    assert mime == "image/png"
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert windows_terminal.clipboard_payload(8) is None
    assert windows_terminal._clipboard_bitmap(41, 1024) is None


def test_native_file_clipboard_preserves_names(tmp_path, monkeypatch):
    from libresbx import host_paste
    import win32clipboard as clipboard

    item = tmp_path / "file with spaces \u6d4b.txt"
    monkeypatch.setattr(clipboard, "OpenClipboard", lambda: None)
    monkeypatch.setattr(clipboard, "CloseClipboard", lambda: None)
    monkeypatch.setattr(clipboard, "IsClipboardFormatAvailable", lambda fmt: fmt == clipboard.CF_HDROP)
    monkeypatch.setattr(clipboard, "GetClipboardData", lambda fmt: (str(item),))
    mime, payload = host_paste._clipboard_payload(host_paste.HostPasteDependencies())
    assert host_paste.parse_local_file_list(payload, mime) == (str(item),)


def test_windows_hook_preserves_guest_argv_and_streams(tmp_path):
    from libresbx.synchronization import _run_hook_bounded

    wrapper = windows_host.guest_exec_wrapper(
        str(tmp_path), sys.executable, "sample", {"MSB_HOME": str(tmp_path)}
    )
    # A Python stand-in accepts the same 'exec --stream --quiet NAME --' argv.
    (tmp_path / "exec").write_text(
        "import sys,os\nprint(os.path.basename(os.environ['MSB_HOME']), sys.argv[5:])\n"
    )
    script = tmp_path / "sync hook.py"
    script.write_text("import subprocess,sys\nsubprocess.run([sys.argv[1], 'a b', '&'], check=True)")
    result = _run_hook_bounded(
        (str(script), wrapper), cwd=str(tmp_path), env=os.environ, timeout=10, output_limit=1000
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.decode().strip() == f"{tmp_path.name} ['a b', '&']"


def test_active_windows_forwarding_listener_cannot_be_reserved_twice():
    from libresbx.port_forwards import _bind_reservation

    with _bind_reservation("127.0.0.1", 0) as listener:
        with pytest.raises(OSError):
            _bind_reservation(*listener.getsockname())


def test_windows_forwarding_state_lock_and_lease(tmp_path):
    from libresbx import port_forwards as ports

    paths = ports.OwnerPaths(tmp_path / "state")
    with ports.mutation_lock(paths):
        ports.write_lease(paths, ports.current_process_lease())
        assert ports.helper_is_live(paths)
    fd = ports.acquire_helper_lock(paths)
    try:
        assert ports.acquire_helper_lock(paths) is None
    finally:
        os.close(fd)


def test_standalone_windows_update_uses_the_selected_wheel(monkeypatch, tmp_path):
    from packaging.version import Version
    from libresbx import updates

    import hashlib
    import io

    name = "libresbx-1.2.3-py3-none-win_amd64.whl"
    base = f"{updates.REPOSITORY}/releases/download/v1.2.3"
    files = {
        f"{base}/SHA256SUMS": f"{hashlib.sha256(b'wheel').hexdigest()}  {name}\n".encode(),
        f"{base}/{name}": b"wheel",
    }
    calls = []

    def run(argv, **kwargs):
        assert Path(argv[-1]).name == name
        assert Path(argv[-1]).read_bytes() == b"wheel"
        calls.append(argv)

    monkeypatch.setattr(updates, "urlopen", lambda url, timeout: io.BytesIO(files[url]))
    monkeypatch.setattr(updates, "_uv", lambda env: "uv.exe")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", run)
    release = updates.Release("v1.2.3", Version("1.2.3"))
    updates.install_release(release, os.environ)
    assert calls[0][:-1] == ["uv.exe", "pip", "install", "--python", sys.executable, "--no-build"]
    assert not Path(calls[0][-1]).exists()
    assert (tmp_path / ".libresbx-standalone").is_file()
    files[f"{base}/{name}"] = b"changed"
    with pytest.raises(updates.UpdateError, match="checksum"):
        updates.install_release(release, os.environ)
    assert len(calls) == 1


def test_git_environment_supplies_msb_system_drive_only_from_allowlist(monkeypatch):
    monkeypatch.setenv("SYSTEMDRIVE", "Q:")
    monkeypatch.setenv("UNRELATED_SETTING", "unrelated")
    environment = git._sanitized_git_environment()
    assert environment["SYSTEMDRIVE"] == "Q:"
    assert "UNRELATED_SETTING" not in environment


@pytest.mark.parametrize("global_value, local_value, expected", [
    ("true", None, True),
    ("input", None, True),
    ("false", None, False),
    ("true", "false", False),
    ("true", "true", False),
])
def test_guest_line_endings_respect_repo_config(repo, global_value, local_value, expected):
    executable = windows_host.find_git()
    config = [executable, "-C", repo, "config"]
    subprocess.run([*config, "--file", Path(os.environ["HOME"]) / ".gitconfig",
                    "core.autocrlf", global_value], check=True)
    if local_value:
        subprocess.run([*config, "--local", "core.autocrlf", local_value], check=True)
    assert windows_host.inherited_crlf_conversion(executable, repo) is expected


def test_dirty_check_distinguishes_git_status_from_stderr(monkeypatch, tmp_path):
    transport = git.GuestGitTransport(
        str(tmp_path / "msb.exe"), "test", "/sandboxed-git/project"
    )

    def status(args, **kwargs):
        assert kwargs["stdout_limit"] == 1
        return subprocess.CompletedProcess(args, 1, b" M", b"")

    monkeypatch.setattr(windows_host, "capture", status)
    assert not git.guest_worktree_is_clean(transport)

    def noisy_error(args, **kwargs):
        return subprocess.CompletedProcess(args, 1, b"", b"x" * (kwargs["stderr_limit"] + 1))

    monkeypatch.setattr(windows_host, "capture", noisy_error)
    with pytest.raises(git.GitSyncFailure, match="resource limit"):
        git.guest_worktree_is_clean(transport)


@pytest.mark.parametrize("interactive, expected", [(False, "--stream"), (True, "--tty")])
def test_console_input_with_redirected_output(repo, monkeypatch, capsys, interactive, expected):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: interactive)
    assert cli.main(["--dry-run", str(repo), "git", "log"]) == 0
    assert f"exec --quiet {expected} " in capsys.readouterr().out


@pytest.mark.parametrize("operation, expected", [("create", 0), ("exec", 5)])
def test_only_creation_allows_a_persistent_vm(operation, expected, tmp_path, monkeypatch):
    from libresbx.microsandbox_backend import _run_init_create_bounded

    # Use the base interpreter directly. The venv launcher adds another job.
    script = """
import subprocess, sys
try:
    child = subprocess.run([sys.executable, '-V'], creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB)
except PermissionError as exc:
    sys.exit(exc.winerror)
sys.exit(child.returncode)
"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / operation).write_text(script, encoding="utf8")
    result = _run_init_create_bounded(
        (sys._base_executable, operation), env=os.environ, timeout=10, output_limit=4096
    )
    assert result.returncode == expected, result.stderr


def test_resolved_codex_entrypoint_is_never_a_sandbox_selector(repo, monkeypatch):
    class ReachedPlanning(Exception):
        pass

    def stop_before_launch(*args, **kwargs):
        raise ReachedPlanning

    def unexpected_selector(*args, **kwargs):
        pytest.fail("agent entrypoint must not be consumed as a sandbox selector")

    monkeypatch.chdir(repo)
    monkeypatch.setattr(cli, "discover_microsandbox", lambda **kw: "msb.exe")
    monkeypatch.setattr(cli, "resolve_host_command", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "session_sandbox_inventory", unexpected_selector)
    monkeypatch.setattr(cli, "resolve_microsandbox_image", stop_before_launch)
    monkeypatch.setattr(cli, "_default_session_application", stop_before_launch)
    with pytest.raises(ReachedPlanning):
        cli.main(["codex", "--version"])


def test_template_directory_hash_reads_exact_windows_bytes(tmp_path):
    from libresbx.environment_templates import _hash_artifact, _metadata_fingerprint

    nested = tmp_path / "nested"
    nested.mkdir()
    source = nested / "instructions.md"
    source.write_bytes(b"one\r\n\x1atwo")
    path = str(tmp_path)
    _metadata_fingerprint(path, os.lstat(path))
    first = _hash_artifact(path, os.lstat(path), location="test")
    source.write_bytes(b"one\r\n\x1asix")
    assert _hash_artifact(path, os.lstat(path), location="test") != first
