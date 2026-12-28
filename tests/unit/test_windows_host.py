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


@pytest.mark.parametrize("args", [["ports"], ["attach"], ["sessions"], ["-d", "bash"]])
def test_posix_only_operations_report_platform(args, capsys):
    assert cli.main(args) != 0
    assert "unavailable on Windows" in capsys.readouterr().err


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
