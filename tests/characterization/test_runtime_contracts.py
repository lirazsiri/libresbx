"""Pre-refactor runtime and projection contracts for the current CLI."""

import json
import os
import re
from pathlib import Path

import pytest

from conftest import run_sandbox
from libresbx.config import ConfigStore


STATIC_BWRAP_PREFIX = [
    "--ro-bind", "/usr", "/usr",
    "--ro-bind", "/lib", "/lib",
    "--ro-bind", "/lib64", "/lib64",
    "--ro-bind", "/bin", "/bin",
    "--ro-bind", "/sbin", "/sbin",
    "--ro-bind", "/etc/alternatives", "/etc/alternatives",
    "--ro-bind", "/etc/fonts", "/etc/fonts",
    "--ro-bind", "/etc/ssl", "/etc/ssl",
    "--ro-bind", "/etc/ca-certificates", "/etc/ca-certificates",
    "--ro-bind-try", "/etc/resolv.conf", "/etc/resolv.conf",
    "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve",
    "--ro-bind-try", "/var/run/NetworkManager", "/var/run/NetworkManager",
    "--ro-bind-try", "/etc/hosts", "/etc/hosts",
    "--proc", "/proc",
    "--dev", "/dev",
    "--tmpfs", "/tmp",
]


def _executable(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o700)
    return path


def _recording_bwrap(path: Path) -> Path:
    return _executable(
        path,
        """#!/usr/bin/python3
import json
import os
import stat
import sys
from pathlib import Path

record = {"argv": sys.argv[1:]}
suffix = os.environ.get("SBX_INSPECT_SUFFIX")
if suffix:
    staged = next(arg for arg in sys.argv[1:] if arg.endswith(suffix))
    staged_path = Path(staged)
    record["staged"] = {
        "path": staged,
        "exists": staged_path.is_file(),
        "content": staged_path.read_text(),
        "mode": stat.S_IMODE(staged_path.stat().st_mode),
    }
Path(os.environ["SBX_RECORD"]).write_text(json.dumps(record))
if os.environ.get("SBX_STDOUT"):
    print(os.environ["SBX_STDOUT"])
if os.environ.get("SBX_STDERR"):
    print(os.environ["SBX_STDERR"], file=sys.stderr)
raise SystemExit(int(os.environ.get("SBX_EXIT", "0")))
""",
    )


def _config_path(cwd: Path, home: Path) -> Path:
    path = Path(ConfigStore(str(cwd), home=str(home)).path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _directory_clock(path: Path) -> tuple[int, int]:
    current = path.stat()
    return current.st_mtime_ns, current.st_ctime_ns


def test_dry_run_previews_unbound_command_staging_without_acquiring_it(tmp_path):
    cwd = tmp_path / "project"
    home = tmp_path / "home"
    external = tmp_path / "external-tools"
    staging_parent = tmp_path / "staging-parent"
    for path in (cwd, home / ".cargo" / "bin", home / ".rustup", staging_parent):
        path.mkdir(parents=True, exist_ok=True)
    source = _executable(external / "external-agent", "#!/bin/sh\nexit 47\n")
    _recording_bwrap(home / ".cargo" / "bin" / "bwrap")
    before = _directory_clock(staging_parent)

    result = run_sandbox(
        ["--no-kvm", "--dry-run", str(source), "argument with spaces", ""],
        cwd=str(cwd),
        env={
            "HOME": str(home),
            "PATH": f"{home}/.cargo/bin:/usr/bin:/bin",
            "TMPDIR": str(staging_parent),
        },
    )

    assert result.returncode == 0
    assert result.stderr == ""
    match = re.search(
        rf"--ro-bind-try ({re.escape(str(staging_parent))}/sandbox-staging\.[^ ]+) \1",
        result.stdout,
    )
    assert match is not None
    staged_path = f"{match.group(1)}/external-agent"
    assert result.stdout.endswith(f"{staged_path} argument with spaces \n")
    assert _directory_clock(staging_parent) == before
    assert list(staging_parent.iterdir()) == []


def test_execution_stages_exact_tokens_and_cleans_after_bwrap_returns(tmp_path):
    cwd = tmp_path / "project"
    home = tmp_path / "home"
    external = tmp_path / "external-tools"
    staging_parent = tmp_path / "staging-parent"
    recorder = tmp_path / "bwrap.json"
    for path in (cwd, home / ".cargo" / "bin", home / ".rustup", staging_parent):
        path.mkdir(parents=True, exist_ok=True)
    source_body = "#!/bin/sh\nprintf 'source command should not run\\n'\nexit 47\n"
    source = _executable(external / "external-agent", source_body)
    _recording_bwrap(home / ".cargo" / "bin" / "bwrap")
    before = _directory_clock(staging_parent)

    result = run_sandbox(
        ["--no-kvm", str(source), "argument with spaces", ""],
        cwd=str(cwd),
        env={
            "HOME": str(home),
            "PATH": f"{home}/.cargo/bin:/usr/bin:/bin",
            "TMPDIR": str(staging_parent),
            "SBX_RECORD": str(recorder),
            "SBX_INSPECT_SUFFIX": "/external-agent",
            "SBX_STDOUT": "bwrap stdout",
            "SBX_STDERR": "bwrap stderr",
            "SBX_EXIT": "31",
        },
    )

    assert result.returncode == 31
    assert result.stdout == "bwrap stdout\n"
    assert result.stderr == "bwrap stderr\n"
    record = json.loads(recorder.read_text())
    staged = record["staged"]
    assert record["argv"][-3:] == [staged["path"], "argument with spaces", ""]
    assert staged == {
        "path": staged["path"],
        "exists": True,
        "content": source_body,
        "mode": 0o755,
    }
    assert staged["path"].startswith(f"{staging_parent}/sandbox-staging.")
    assert not Path(staged["path"]).exists()
    assert _directory_clock(staging_parent) != before
    assert list(staging_parent.iterdir()) == []


def test_direct_claude_projection_is_complete_ordered_and_session_scoped(tmp_path):
    cwd = tmp_path / "project"
    home = tmp_path / "home"
    claude = home / ".claude"
    cargo = home / ".cargo"
    rustup = home / ".rustup"
    recorder = tmp_path / "claude-bwrap.json"
    encoded = str(cwd).replace("/", "-").replace(".", "-")
    current_project = claude / "projects" / encoded
    unrelated_project = claude / "projects" / "-unrelated-project"
    for path in (
        cwd / "bin",
        cargo / "bin",
        rustup,
        current_project,
        unrelated_project,
        claude / "statsig",
        claude / "skills",
    ):
        path.mkdir(parents=True, exist_ok=True)
    _executable(cwd / "bin" / "claude", "#!/bin/sh\nexit 99\n")
    _recording_bwrap(cargo / "bin" / "bwrap")
    claude_json = home / ".claude.json"
    claude_json.write_text("{}\n")
    for name in (".credentials.json", "settings.json", "CLAUDE.md"):
        (claude / name).write_text(f"{name}\n")

    result = run_sandbox(
        ["--no-kvm", "claude", "--resume", "session with spaces"],
        cwd=str(cwd),
        env={
            "HOME": str(home),
            "PATH": f"{cwd}/bin:{cargo}/bin:/usr/bin:/bin",
            "SBX_RECORD": str(recorder),
        },
    )

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""
    argv = json.loads(recorder.read_text())["argv"]
    assert argv == [
        *STATIC_BWRAP_PREFIX,
        "--unshare-all", "--share-net",
        "--hostname", "sandbox",
        "--bind", str(cwd), str(cwd),
        "--chdir", str(cwd),
        "--bind", str(current_project), str(current_project),
        "--bind", str(claude_json), str(claude_json),
        "--ro-bind", str(claude / ".credentials.json"), str(claude / ".credentials.json"),
        "--ro-bind", str(claude / "settings.json"), str(claude / "settings.json"),
        "--ro-bind", str(claude / "CLAUDE.md"), str(claude / "CLAUDE.md"),
        "--ro-bind", str(claude / "statsig"), str(claude / "statsig"),
        "--ro-bind", str(claude / "skills"), str(claude / "skills"),
        "--ro-bind", str(cargo), str(cargo),
        "--ro-bind", str(rustup), str(rustup),
        "--setenv", "HOME", str(home),
        "--setenv", "PATH", f"{cwd}/bin:{cargo}/bin:/usr/local/bin:/usr/bin:/bin",
        "claude", "--dangerously-skip-permissions", "--resume", "session with spaces",
    ]
    assert str(unrelated_project) not in argv


def test_direct_claude_omits_every_supported_projection_that_is_missing(tmp_path):
    cwd = tmp_path / "sparse-project"
    home = tmp_path / "sparse-home"
    claude = home / ".claude"
    cargo = home / ".cargo"
    rustup = home / ".rustup"
    recorder = tmp_path / "sparse-claude-bwrap.json"
    encoded = str(cwd).replace("/", "-").replace(".", "-")
    current_project = claude / "projects" / encoded
    for path in (cwd / "bin", cargo / "bin", rustup, current_project):
        path.mkdir(parents=True)
    _executable(cwd / "bin" / "claude", "#!/bin/sh\nexit 99\n")
    _recording_bwrap(cargo / "bin" / "bwrap")

    result = run_sandbox(
        ["--no-kvm", "claude"],
        cwd=str(cwd),
        env={
            "HOME": str(home),
            "PATH": f"{cwd}/bin:{cargo}/bin:/usr/bin:/bin",
            "SBX_RECORD": str(recorder),
        },
    )

    assert result.returncode == 0
    argv = json.loads(recorder.read_text())["argv"]
    assert argv == [
        *STATIC_BWRAP_PREFIX,
        "--unshare-all", "--share-net",
        "--hostname", "sandbox",
        "--bind", str(cwd), str(cwd),
        "--chdir", str(cwd),
        "--bind", str(current_project), str(current_project),
        "--ro-bind", str(cargo), str(cargo),
        "--ro-bind", str(rustup), str(rustup),
        "--setenv", "HOME", str(home),
        "--setenv", "PATH", f"{cwd}/bin:{cargo}/bin:/usr/local/bin:/usr/bin:/bin",
        "claude", "--dangerously-skip-permissions",
    ]
    for missing in (
        home / ".claude.json",
        claude / ".credentials.json",
        claude / "settings.json",
        claude / "CLAUDE.md",
        claude / "statsig",
        claude / "skills",
    ):
        assert str(missing) not in argv


def test_direct_claude_with_absent_state_root_projects_no_claude_paths(tmp_path):
    cwd = tmp_path / "stateless-project"
    home = tmp_path / "stateless-home"
    claude = home / ".claude"
    cargo = home / ".cargo"
    rustup = home / ".rustup"
    recorder = tmp_path / "stateless-claude-bwrap.json"
    encoded = str(cwd).replace("/", "-").replace(".", "-")
    missing_current_project = claude / "projects" / encoded
    for path in (cwd / "bin", cargo / "bin", rustup):
        path.mkdir(parents=True)
    _executable(cwd / "bin" / "claude", "#!/bin/sh\nexit 99\n")
    _recording_bwrap(cargo / "bin" / "bwrap")

    result = run_sandbox(
        ["--no-kvm", "claude"],
        cwd=str(cwd),
        env={
            "HOME": str(home),
            "PATH": f"{cwd}/bin:{cargo}/bin:/usr/bin:/bin",
            "SBX_RECORD": str(recorder),
        },
    )

    assert result.returncode == 0
    argv = json.loads(recorder.read_text())["argv"]
    assert argv == [
        *STATIC_BWRAP_PREFIX,
        "--unshare-all", "--share-net",
        "--hostname", "sandbox",
        "--bind", str(cwd), str(cwd),
        "--chdir", str(cwd),
        "--ro-bind", str(cargo), str(cargo),
        "--ro-bind", str(rustup), str(rustup),
        "--setenv", "HOME", str(home),
        "--setenv", "PATH", f"{cwd}/bin:{cargo}/bin:/usr/local/bin:/usr/bin:/bin",
        "claude", "--dangerously-skip-permissions",
    ]
    assert not claude.exists()
    assert not missing_current_project.exists()
    assert str(claude) not in argv
    assert str(missing_current_project) not in argv


def test_cli_and_config_projections_preserve_order_duplicates_and_conflicts(tmp_path):
    cwd = tmp_path / "project"
    home = tmp_path / "home"
    cargo = home / ".cargo"
    rustup = home / ".rustup"
    recorder = tmp_path / "config-bwrap.json"
    paths = {
        name: tmp_path / name
        for name in (
            "cli-rw",
            "shared-rw",
            "rw-ro-conflict",
            "config-rw",
            "cli-ro",
            "shared-ro",
            "config-ro",
        )
    }
    for path in (cwd, cargo / "bin", rustup, *paths.values()):
        path.mkdir(parents=True, exist_ok=True)
    _recording_bwrap(cargo / "bin" / "bwrap")
    config = _config_path(cwd, home)
    missing_config_rw = tmp_path / "missing-config-rw"
    missing_config_ro = tmp_path / "missing-config-ro"
    missing_cli_rw = tmp_path / "missing-cli-rw"
    missing_cli_ro = tmp_path / "missing-cli-ro"
    config.write_text(
        "no-net\n"
        "ptrace\n"
        f"bind {paths['config-rw']}\n"
        f"bind {paths['shared-rw']}\n"
        f"bind {missing_config_rw}\n"
        f"ro-bind {paths['config-ro']}\n"
        f"ro-bind {paths['shared-ro']}\n"
        f"ro-bind {paths['rw-ro-conflict']}\n"
        f"ro-bind {missing_config_ro}\n"
    )

    result = run_sandbox(
        [
            "--no-kvm", "--no-net", "--no-ptrace",
            "--bind", str(paths["cli-rw"]),
            "--bind", str(paths["shared-rw"]),
            "--bind", str(paths["rw-ro-conflict"]),
            "--bind", str(missing_cli_rw),
            "--ro-bind", str(paths["cli-ro"]),
            "--ro-bind", str(paths["shared-ro"]),
            "--ro-bind", str(missing_cli_ro),
            "echo", "ok",
        ],
        cwd=str(cwd),
        env={
            "HOME": str(home),
            "PATH": f"{cargo}/bin:/usr/bin:/bin",
            "SBX_RECORD": str(recorder),
        },
    )

    assert result.returncode == 0
    argv = json.loads(recorder.read_text())["argv"]
    path_marker = argv.index("PATH") - 1
    assert argv[path_marker:] == [
        "--setenv", "PATH", f"{cwd}/bin:{cargo}/bin:/usr/local/bin:/usr/bin:/bin",
        "--bind", str(paths["cli-rw"]), str(paths["cli-rw"]),
        "--bind", str(paths["shared-rw"]), str(paths["shared-rw"]),
        "--bind", str(paths["rw-ro-conflict"]), str(paths["rw-ro-conflict"]),
        "--bind", str(paths["config-rw"]), str(paths["config-rw"]),
        "--bind", str(paths["shared-rw"]), str(paths["shared-rw"]),
        "--ro-bind", str(paths["cli-ro"]), str(paths["cli-ro"]),
        "--ro-bind", str(paths["shared-ro"]), str(paths["shared-ro"]),
        "--ro-bind", str(paths["config-ro"]), str(paths["config-ro"]),
        "--ro-bind", str(paths["shared-ro"]), str(paths["shared-ro"]),
        "--ro-bind", str(paths["rw-ro-conflict"]), str(paths["rw-ro-conflict"]),
        "echo", "ok",
    ]
    assert "--unshare-net" in argv
    assert "--share-net" not in argv
    assert "CAP_SYS_PTRACE" not in argv
    conflict = str(paths["rw-ro-conflict"])
    rw_conflict = next(
        index
        for index in range(len(argv) - 2)
        if argv[index:index + 3] == ["--bind", conflict, conflict]
    )
    ro_conflict = next(
        index
        for index in range(len(argv) - 2)
        if argv[index:index + 3] == ["--ro-bind", conflict, conflict]
    )
    assert argv[rw_conflict:rw_conflict + 3] == ["--bind", conflict, conflict]
    assert argv[ro_conflict:ro_conflict + 3] == ["--ro-bind", conflict, conflict]
    assert rw_conflict < ro_conflict
    for missing in (missing_config_rw, missing_config_ro, missing_cli_rw, missing_cli_ro):
        assert str(missing) not in argv


@pytest.mark.parametrize(
    ("case", "args", "config_text", "expected_stdout", "expected_stderr"),
    [
        (
            "unknown-option",
            ["--definitely-unknown"],
            None,
            "Unknown option: --definitely-unknown (try --help)\n",
            "",
        ),
        (
            "bind-without-path",
            ["--bind"],
            None,
            "",
            "--bind requires a PATH argument\n",
        ),
        (
            "bad-config-directive",
            ["--no-kvm", "--dry-run", "echo", "ok"],
            "bogus /tmp\n",
            "",
            "{config}:1: unknown directive 'bogus'\n",
        ),
        (
            "ro-bind-without-path",
            ["--ro-bind"],
            None,
            "",
            "--ro-bind requires a PATH argument\n",
        ),
        (
            "unresolvable-command",
            ["--no-kvm", "definitely-not-an-executable-command"],
            None,
            "Error: 'definitely-not-an-executable-command' is not an executable command or file.\n",
            "",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) and " " not in value else None,
)
def test_cli_infrastructure_errors_are_exact_and_state_isolated(
    tmp_path,
    fake_command,
    case,
    args,
    config_text,
    expected_stdout,
    expected_stderr,
):
    del case
    cwd = tmp_path / "case"
    cwd.mkdir()
    fake_command("bwrap")
    home = Path(os.environ["HOME"])
    config = _config_path(cwd, home)
    if config_text is not None:
        config.write_text(config_text)

    result = run_sandbox(args, cwd=str(cwd))

    assert result.returncode == 1
    assert result.stdout == expected_stdout
    assert result.stderr == expected_stderr.format(config=config)


def test_help_does_not_consult_path_for_the_bubblewrap_helper(tmp_path):
    cwd = tmp_path / "project"
    home = tmp_path / "home"
    empty_path = tmp_path / "empty-path"
    for path in (cwd, home, empty_path):
        path.mkdir(exist_ok=True)

    result = run_sandbox(
        ["--help"],
        cwd=str(cwd),
        env={"HOME": str(home), "PATH": str(empty_path)},
    )

    assert result.returncode == 0
    assert result.stdout.startswith("Usage: sbx [OPTIONS] COMMAND")
    assert result.stderr == ""
