import json
import os
import stat
import sys
from pathlib import Path

from conftest import REPO_ROOT, SOURCE_ROOT, run_sandbox


def _executable(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_default_harness_imports_the_absolute_checkout(sandbox_bin):
    assert Path(sandbox_bin).resolve() == Path(sys.executable).resolve()
    assert SOURCE_ROOT == (REPO_ROOT / "src").resolve()
    assert SOURCE_ROOT.is_absolute()


def test_override_is_explicit_and_does_not_fall_back_to_path(
    monkeypatch, fake_command
):
    decoy = fake_command("sbx", "#!/bin/sh\nprintf 'path-decoy\\n'\n")
    monkeypatch.setenv(
        "PATH", f"{decoy.parent}{os.pathsep}{os.environ['PATH']}"
    )

    checkout = run_sandbox(["--help"])
    assert checkout.returncode == 0
    assert "path-decoy" not in checkout.stdout

    monkeypatch.setenv("SANDBOX_BIN", str(decoy))
    overridden = run_sandbox(["--help"])
    assert overridden.returncode == 0
    assert overridden.stdout == "path-decoy\n"


def test_bwrap_subprocess_contract_is_token_preserving_and_ordered(
    tmp_path, isolated_user_environment
):
    cwd = tmp_path / "project with spaces"
    home = tmp_path / "user home"
    cargo = home / ".cargo"
    rustup = home / ".rustup"
    recorder = tmp_path / "bwrap-record.json"
    rw = tmp_path / "shared rw with spaces"
    ro = tmp_path / "shared ro"
    for path in (cwd / "bin", cargo / "bin", rustup, rw, ro):
        path.mkdir(parents=True)

    _executable(cwd / "bin" / "fixture-command", "#!/bin/sh\nexit 99\n")
    _executable(
        cargo / "bin" / "bwrap",
        """#!/usr/bin/python3
import json
import os
import sys
from pathlib import Path

Path(os.environ["SBX_RECORD"]).write_text(json.dumps({
    "argv": sys.argv[1:],
    "home": os.environ.get("HOME"),
    "path": os.environ.get("PATH"),
}))
print("fixture stdout")
print("fixture stderr", file=sys.stderr)
raise SystemExit(int(os.environ["SBX_EXIT"]))
""",
    )
    child_path = os.pathsep.join(
        (str(cwd / "bin"), str(cargo / "bin"), "/usr/bin", "/bin", str(cwd / "bin"))
    )
    child_env = {
        "HOME": str(home),
        "PATH": child_path,
        "SBX_RECORD": str(recorder),
        "SBX_EXIT": "23",
    }

    result = run_sandbox(
        [
            "--no-kvm",
            "--bind",
            str(rw),
            "--bind",
            str(rw),
            "--ro-bind",
            str(ro),
            "fixture-command",
            "argument with spaces",
            "",
        ],
        cwd=str(cwd),
        env=child_env,
    )

    assert result.returncode == 23
    assert result.stdout == "fixture stdout\n"
    assert result.stderr == "fixture stderr\n"
    recorded = json.loads(recorder.read_text())
    assert recorded["home"] == str(home)
    assert recorded["path"] == child_path
    assert recorded["argv"] == [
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
        "--unshare-all", "--share-net",
        "--hostname", "sandbox",
        "--bind", str(cwd), str(cwd),
        "--chdir", str(cwd),
        "--ro-bind", str(cargo), str(cargo),
        "--ro-bind", str(rustup), str(rustup),
        "--setenv", "HOME", str(home),
        "--setenv", "PATH", f"{cwd}/bin:{cargo}/bin:/usr/local/bin:/usr/bin:/bin",
        "--bind", str(rw), str(rw),
        "--bind", str(rw), str(rw),
        "--ro-bind", str(ro), str(ro),
        "fixture-command", "argument with spaces", "",
    ]


def test_environment_is_captured_for_each_invocation(tmp_path):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    homes = [tmp_path / "first home", tmp_path / "second home"]

    outputs = []
    for home in homes:
        home.mkdir()
        result = run_sandbox(
            ["--no-kvm", "--dry-run", "echo", "ok"],
            cwd=str(cwd),
            env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        )
        assert result.returncode == 0
        outputs.append(result.stdout)

    assert f"--setenv HOME {homes[0]}" in outputs[0]
    assert f"--setenv HOME {homes[1]}" not in outputs[0]
    assert f"--setenv HOME {homes[1]}" in outputs[1]


def test_retained_help_characterizes_only_surviving_interface():
    result = run_sandbox(["--help"])
    assert result.returncode == 0
    for retained_text in (
        "Usage: libresbx [OPTIONS] <command> [args...]",
        "sbx [OPTIONS] <command> [args...]",
        "--no-net",
        "--ptrace, --no-ptrace",
        "--bind PATH",
        "--ro-bind PATH",
        "--save",
        "--dry-run",
        "Config file:",
    ):
        assert retained_text in result.stdout


def test_live_help_discloses_scoped_claude_projections():
    result = run_sandbox(["--help"])

    assert result.returncode == 0
    assert (
        "(~/.claude/projects/<encoded-cwd>/) and ~/.claude.json are bound read-write."
        in result.stdout
    )
    assert (
        "Shared config (.credentials.json, settings.json, CLAUDE.md, statsig, and\n"
        "skills/) is bound read-only. Other projects' sessions are never exposed."
    ) in result.stdout
    assert "claude with this project session writable" in result.stdout
    assert "claude with real ~/.claude" not in result.stdout
