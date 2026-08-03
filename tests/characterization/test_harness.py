import os
import sys
from pathlib import Path

from conftest import REPO_ROOT, SOURCE_ROOT, run_sandbox


def test_default_harness_imports_the_absolute_checkout(sandbox_bin):
    assert Path(sandbox_bin).resolve() == Path(sys.executable).resolve()
    assert SOURCE_ROOT == (REPO_ROOT / "src").resolve()
    assert SOURCE_ROOT.is_absolute()


def test_override_is_explicit_and_does_not_fall_back_to_path(
    monkeypatch, fake_command
):
    decoy = fake_command("sbx", "#!/bin/sh\nprintf 'path-decoy\\n'\n")
    monkeypatch.setenv("PATH", f"{decoy.parent}{os.pathsep}{os.environ['PATH']}")

    checkout = run_sandbox(["--help"])
    assert checkout.returncode == 0
    assert "path-decoy" not in checkout.stdout

    monkeypatch.setenv("SANDBOX_BIN", str(decoy))
    overridden = run_sandbox(["--help"])
    assert overridden.returncode == 0
    assert overridden.stdout == "path-decoy\n"


def test_live_help_is_kvm_only_and_points_to_full_reference():
    result = run_sandbox(["--help"])

    assert result.returncode == 0
    assert "Microsandbox microVMs" in result.stdout
    assert "Git worktrees use" in result.stdout
    assert (
        "committed branches automatically return as host remote-tracking refs"
        in result.stdout
    )
    assert result.stdout.count("man sbx") == 1
    assert "See 'man sbx' for command details" in result.stdout
