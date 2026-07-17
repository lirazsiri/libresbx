"""Tests for user-specified binds via CLI flags and host-owned config."""

import os
from pathlib import Path

from conftest import run_sandbox
from libresbx.config import ConfigStore


def dry_run(args, cwd=None):
    r = run_sandbox(["--no-kvm", "--dry-run"] + args, cwd=cwd)
    assert r.returncode == 0, f"dry-run failed: {r.stderr}"
    return r.stdout


def config_path(cwd):
    store = ConfigStore(str(Path(cwd).resolve()), home=os.environ["HOME"])
    path = Path(store.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write_config(cwd, contents):
    path = config_path(cwd)
    path.write_text(contents)
    return path


class TestCliBindFlags:
    def test_bind_flag(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "rw-dir")
        os.makedirs(target)
        out = dry_run(["--bind", target, "echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {target} {target}" in out

    def test_ro_bind_flag(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "ro-dir")
        os.makedirs(target)
        out = dry_run(["--ro-bind", target, "echo", "hi"], cwd=tmp_cwd)
        assert f"--ro-bind {target} {target}" in out

    def test_bind_equals_syntax(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "eq-dir")
        os.makedirs(target)
        out = dry_run([f"--bind={target}", "echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {target} {target}" in out

    def test_ro_bind_equals_syntax(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "eq-ro-dir")
        os.makedirs(target)
        out = dry_run([f"--ro-bind={target}", "echo", "hi"], cwd=tmp_cwd)
        assert f"--ro-bind {target} {target}" in out

    def test_multiple_binds(self, tmp_cwd):
        d1 = os.path.join(tmp_cwd, "d1")
        d2 = os.path.join(tmp_cwd, "d2")
        os.makedirs(d1)
        os.makedirs(d2)
        out = dry_run(["--bind", d1, "--ro-bind", d2, "echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {d1} {d1}" in out
        assert f"--ro-bind {d2} {d2}" in out

    def test_bind_missing_arg(self, tmp_cwd):
        r = run_sandbox(["--no-kvm", "--dry-run", "--bind"], cwd=tmp_cwd)
        assert r.returncode != 0

    def test_bind_nonexistent_path_skipped(self, tmp_cwd):
        """Binds to nonexistent paths are silently skipped."""
        out = dry_run(["--bind", "/nonexistent/path/xyz", "echo", "hi"], cwd=tmp_cwd)
        assert "/nonexistent/path/xyz" not in out


class TestConfigFile:
    def test_cli_no_kvm_overrides_kvm_config_and_ignores_kvm_resources(self, tmp_cwd):
        write_config(tmp_cwd, "kvm\ncpus 4\nmemory 8G\nenv MODE=kvm\n")

        out = dry_run(["echo", "hi"], cwd=tmp_cwd)

        assert "bwrap" in out
        assert "--share-net" in out

    def test_config_bind(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "cfg-rw")
        os.makedirs(target)
        write_config(tmp_cwd, f"bind {target}\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {target} {target}" in out

    def test_config_ro_bind(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "cfg-ro")
        os.makedirs(target)
        write_config(tmp_cwd, f"ro-bind {target}\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--ro-bind {target} {target}" in out

    def test_config_comments_and_blanks(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "cfg-dir")
        os.makedirs(target)
        write_config(tmp_cwd, f"# this is a comment\n\nbind {target}\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {target} {target}" in out

    def test_config_bad_directive(self, tmp_cwd):
        write_config(tmp_cwd, "bogus /tmp\n")
        r = run_sandbox(["--no-kvm", "--dry-run", "echo", "hi"], cwd=tmp_cwd)
        assert r.returncode != 0

    def test_config_relative_path(self, tmp_cwd):
        target = os.path.join(tmp_cwd, "reldir")
        os.makedirs(target)
        write_config(tmp_cwd, "bind reldir\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {target} {target}" in out

    def test_config_tilde_expansion(self, tmp_cwd):
        home = os.environ["HOME"]
        write_config(tmp_cwd, "ro-bind ~/.config\n")
        if os.path.isdir(os.path.join(home, ".config")):
            out = dry_run(["echo", "hi"], cwd=tmp_cwd)
            config_real = os.path.realpath(os.path.join(home, ".config"))
            assert f"--ro-bind {config_real} {config_real}" in out


class TestConfigBooleans:
    def test_config_no_net(self, tmp_cwd):
        write_config(tmp_cwd, "no-net\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--unshare-net" in out

    def test_config_ptrace(self, tmp_cwd):
        write_config(tmp_cwd, "ptrace\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--cap-add CAP_SYS_PTRACE" in out

    def test_cli_no_net_without_config(self, tmp_cwd):
        out = dry_run(["--no-net", "echo", "hi"], cwd=tmp_cwd)
        assert "--unshare-net" in out
        assert "--share-net" not in out

    def test_cli_no_ptrace_overrides_config(self, tmp_cwd):
        """--no-ptrace on CLI overrides ptrace in config."""
        write_config(tmp_cwd, "ptrace\n")
        out = dry_run(["--no-ptrace", "echo", "hi"], cwd=tmp_cwd)
        assert "CAP_SYS_PTRACE" not in out

    def test_default_net_and_no_ptrace(self, tmp_cwd):
        """Without config or CLI flags, networking is allowed and ptrace denied."""
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--share-net" in out
        assert "CAP_SYS_PTRACE" not in out


class TestSave:
    def test_save_no_net(self, tmp_cwd):
        r = run_sandbox(["--no-net", "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        config = config_path(tmp_cwd)
        assert config.is_file()
        content = config.read_text()
        assert "no-net\n" in content

    def test_save_ptrace(self, tmp_cwd):
        r = run_sandbox(["--ptrace", "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config_path(tmp_cwd).read_text()
        assert "ptrace\n" in content

    def test_save_binds(self, tmp_cwd):
        d1 = os.path.join(tmp_cwd, "d1")
        d2 = os.path.join(tmp_cwd, "d2")
        os.makedirs(d1)
        os.makedirs(d2)
        r = run_sandbox(["--bind", d1, "--ro-bind", d2, "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config_path(tmp_cwd).read_text()
        assert f"bind {d1}\n" in content
        assert f"ro-bind {d2}\n" in content

    def test_save_combined(self, tmp_cwd):
        d = os.path.join(tmp_cwd, "data")
        os.makedirs(d)
        r = run_sandbox(["--no-net", "--ptrace", "--bind", d, "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config_path(tmp_cwd).read_text()
        assert "no-net\n" in content
        assert "ptrace\n" in content
        assert f"bind {d}\n" in content

    def test_save_empty(self, tmp_cwd):
        """--save with no flags creates an empty file."""
        r = run_sandbox(["--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config_path(tmp_cwd).read_text()
        assert content == ""

    def test_save_no_command_needed(self, tmp_cwd):
        """--save should not require a command argument."""
        r = run_sandbox(["--no-net", "--save"], cwd=tmp_cwd)
        assert r.returncode == 0

    def test_save_amends_existing(self, tmp_cwd):
        config = write_config(tmp_cwd, "ptrace\n")
        r = run_sandbox(["--no-net", "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config.read_text()
        assert "no-net\n" in content
        assert "ptrace\n" in content

    def test_save_no_net_preserves_boolean(self, tmp_cwd):
        config = write_config(tmp_cwd, "# keep me\nno-net\nptrace\n")
        r = run_sandbox(["--no-net", "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config.read_text()
        assert "# keep me\n" in content
        assert "no-net\n" in content
        assert "ptrace\n" in content

    def test_save_appends_missing_bind_without_duplicates(self, tmp_cwd):
        d1 = os.path.join(tmp_cwd, "d1")
        d2 = os.path.join(tmp_cwd, "d2")
        os.makedirs(d1)
        os.makedirs(d2)
        config = write_config(tmp_cwd, f"# binds\nbind {d1}\n")
        r = run_sandbox(["--bind", d1, "--ro-bind", d2, "--save"], cwd=tmp_cwd)
        assert r.returncode == 0
        content = config.read_text()
        assert content.count(f"bind {d1}\n") == 1
        assert f"ro-bind {d2}\n" in content


class TestConfigFileDenylist:
    def test_project_local_config_is_ignored(self, tmp_cwd):
        config = os.path.join(tmp_cwd, ".libresbx")
        Path(config).write_text("no-net\n")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--share-net" in out
        assert str(config) not in out

    def test_host_config_is_not_mounted(self, tmp_cwd):
        config = write_config(tmp_cwd, "")
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert str(config) not in out
