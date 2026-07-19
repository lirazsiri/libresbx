"""Verify generated bwrap arguments via --dry-run."""

import os
import pathlib
import subprocess

from conftest import run_sandbox


def dry_run(args, cwd=None):
    r = run_sandbox(["--no-kvm", "--dry-run"] + args, cwd=cwd)
    assert r.returncode == 0, f"dry-run failed: {r.stderr}"
    return r.stdout


def encode_claude_path(path):
    return path.replace("/", "-").replace(".", "-")


def _git_project(path):
    path.mkdir()
    subprocess.run(("git", "init", "-q", str(path)), check=True)
    (path / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(path), "add", "tracked"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "seed",
        ),
        check=True,
    )


class TestKvmWorkspacePolicyDryRun:
    def test_isolated_git_preview_reports_snapshot_paths_and_state_without_provider(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        _git_project(project)
        home = tmp_path / "home"
        state = tmp_path / "state"
        marker = tmp_path / "msb-ran"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        binary.chmod(0o700)

        result = run_sandbox(
            ["--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home), "XDG_STATE_HOME": str(state)},
        )

        assert result.returncode == 0, result.stderr
        assert "# workspace-policy" in result.stdout
        assert "# mode isolated-git" in result.stdout
        assert f"# source-root {project}" in result.stdout
        assert "# guest-root /workspace" in result.stdout
        assert "# guest-cwd /workspace" in result.stdout
        assert "# snapshot isolated persistent creation copy" in result.stdout
        assert "# active-state " in result.stdout
        assert f"{state}/libresbx/sandboxes/" in result.stdout
        assert "<generation>" in result.stdout
        assert "# mask " not in result.stdout
        assert not marker.exists()

    def test_live_git_preview_distinguishes_active_and_skipped_absent_masks(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        _git_project(project)
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)

        result = run_sandbox(
            ["--live-workspace", "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "# mode live-git" in result.stdout
        assert "# snapshot live writable host workspace" in result.stdout
        for kind, relative in (
            ("file", ".git/config"),
            ("directory", ".git/hooks"),
        ):
            assert f"# mask {kind} {project / relative}" in result.stdout
        for kind, relative in (
            ("file", ".mcp.json"),
            ("file", ".git/config.worktree"),
            ("directory", ".codex"),
            ("directory", ".claude"),
            ("directory", ".cursor"),
            ("directory", ".warp"),
            ("directory", ".vscode"),
        ):
            assert (
                f"# mask-skipped absent {kind} {project / relative}"
                in result.stdout
            )
        assert "Absent denylist paths are not protected" in result.stderr
        assert "launch-blocked:" not in result.stderr

    def test_live_git_preview_reports_existing_symlink_as_launch_blocked(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        _git_project(project)
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)
        (project / ".codex").symlink_to(tmp_path)

        result = run_sandbox(
            ["--live-workspace", "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "launch-blocked:" in result.stderr
        assert "crosses a symlink" in result.stderr
        assert f"# mask directory {project / '.codex'}" not in result.stdout


class TestDefaultBinds:
    def test_includes_static_ro_binds(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        for d in ["/usr", "/lib", "/lib64", "/bin", "/sbin"]:
            assert f"--ro-bind {d} {d}" in out

    def test_includes_proc_dev_tmp(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--proc /proc" in out
        assert "--dev /dev" in out
        assert "--tmpfs /tmp" in out

    def test_includes_hostname(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--hostname sandbox" in out

    def test_cwd_bound_rw(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--bind {tmp_cwd} {tmp_cwd}" in out

    def test_home_set(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--setenv HOME {os.environ['HOME']}" in out

    def test_path_set(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--setenv PATH " in out


class TestNetworkFlag:
    def test_default_shares_net(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "--share-net" in out
        assert "--unshare-net" not in out

    def test_no_net_flag_unshares_net(self, sandbox_bin, tmp_cwd):
        out = dry_run(["--no-net", "echo", "hi"], cwd=tmp_cwd)
        assert "--unshare-net" in out


class TestEnvironmentTemplateDryRun:
    def test_reports_quoted_template_copy_without_executing_microsandbox(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "runtime home"
        xdg = tmp_path / "runtime xdg"
        marker = tmp_path / "msb-was-executed"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        binary.chmod(0o700)
        source = tmp_path / "source file"
        source.write_text("data")
        template = xdg / "libresbx" / "templates" / "dev"
        template.parent.mkdir(parents=True)
        template.write_text(f'COPY "{source}" "/opt/tool file"\n')

        result = run_sandbox(
            ["--template", "dev", "--dry-run", "echo"],
            cwd=project,
            env={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )

        assert result.returncode == 0, result.stderr
        assert "# environment-template" in result.stdout
        assert "# selector dev" in result.stdout
        assert str(template) in result.stdout
        assert f"COPY '{source}' '/opt/tool file'" in result.stdout
        assert f"--copy-file '{source}:/opt/tool file'" in result.stdout
        assert not marker.exists()

    def test_newline_bearing_runtime_paths_cannot_forge_dry_run_lines(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project\n# create-if-missing"
        project.mkdir()
        home = tmp_path / "home\n# execute"
        xdg = tmp_path / "xdg\n# digest forged\n# forged-section"
        source = home / "tool"
        source.parent.mkdir(parents=True)
        source.write_text("data")
        marker = tmp_path / "msb-was-executed"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        binary.chmod(0o700)
        template = xdg / "libresbx" / "templates" / "dev"
        template.parent.mkdir(parents=True)
        template.write_text("COPY ~/tool /opt/tool\n")

        result = run_sandbox(
            ["--template", "dev", "--dry-run", "echo"],
            cwd=project,
            env={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )
        lines = result.stdout.splitlines()

        assert result.returncode == 0, result.stderr
        assert sum(line.startswith("# digest ") for line in lines) == 1
        assert "# digest forged" not in lines
        assert "# forged-section" not in lines
        assert lines.count("# environment-template") == 1
        assert lines.count("# create-if-missing") == 1
        assert lines.count("# execute") == 1
        assert len([line for line in lines if line.startswith("COPY ")]) == 1
        assert r"\n# digest forged\n# forged-section" in result.stdout
        assert r"\n# execute/tool" in result.stdout
        assert r"\n# create-if-missing" in result.stdout
        assert all(
            character == "\n" or character.isprintable()
            for character in result.stdout
        )
        assert not marker.exists()


class TestPtraceFlag:
    def test_ptrace_adds_cap(self, sandbox_bin, tmp_cwd):
        out = dry_run(["--ptrace", "echo", "hi"], cwd=tmp_cwd)
        assert "--cap-add CAP_SYS_PTRACE" in out

    def test_no_ptrace_by_default(self, sandbox_bin, tmp_cwd):
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert "CAP_SYS_PTRACE" not in out


class TestCargoRustup:
    def test_cargo_bound_if_exists(self, sandbox_bin, tmp_cwd):
        cargo = pathlib.Path.home() / ".cargo"
        assert cargo.is_dir(), "isolated HOME fixture must provide ~/.cargo"
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--ro-bind {cargo} {cargo}" in out

    def test_rustup_bound_if_exists(self, sandbox_bin, tmp_cwd):
        rustup = pathlib.Path.home() / ".rustup"
        assert rustup.is_dir(), "isolated HOME fixture must provide ~/.rustup"
        out = dry_run(["echo", "hi"], cwd=tmp_cwd)
        assert f"--ro-bind {rustup} {rustup}" in out


class TestClaudeDetection:
    def test_claude_binds_project_session_dir(self, sandbox_bin, tmp_cwd):
        """Claude command binds only the project session dir, not all of ~/.claude."""
        home = os.environ["HOME"]
        claude_dir = os.path.join(home, ".claude")
        assert os.path.isdir(claude_dir), "isolated HOME fixture must provide ~/.claude"
        encoded = encode_claude_path(tmp_cwd)
        project_dir = os.path.join(claude_dir, "projects", encoded)
        os.makedirs(project_dir, exist_ok=True)
        try:
            out = dry_run(["claude"], cwd=tmp_cwd)
            # Should bind the specific project session dir rw
            assert f"--bind {project_dir} {project_dir}" in out
            # Should NOT bind all of ~/.claude
            assert f"--bind {claude_dir} {claude_dir}" not in out
        finally:
            # Only remove if we created it and it's empty
            try:
                os.rmdir(project_dir)
            except OSError:
                pass

    def test_claude_binds_credentials_ro(self, sandbox_bin, tmp_cwd):
        """Claude command binds .credentials.json read-only."""
        home = os.environ["HOME"]
        creds = os.path.join(home, ".claude", ".credentials.json")
        assert os.path.isfile(creds), "isolated HOME fixture must provide credentials"
        out = dry_run(["claude"], cwd=tmp_cwd)
        assert f"--ro-bind {creds} {creds}" in out

    def test_claude_binds_settings_ro(self, sandbox_bin, tmp_cwd):
        """Claude command binds settings.json read-only."""
        home = os.environ["HOME"]
        settings = os.path.join(home, ".claude", "settings.json")
        assert os.path.isfile(settings), "isolated HOME fixture must provide settings"
        out = dry_run(["claude"], cwd=tmp_cwd)
        assert f"--ro-bind {settings} {settings}" in out

    def test_claude_binds_global_claude_md_ro(self, sandbox_bin, tmp_cwd):
        """Claude command binds CLAUDE.md read-only."""
        home = os.environ["HOME"]
        claude_md = os.path.join(home, ".claude", "CLAUDE.md")
        assert os.path.isfile(claude_md), "isolated HOME fixture must provide CLAUDE.md"
        out = dry_run(["claude"], cwd=tmp_cwd)
        assert f"--ro-bind {claude_md} {claude_md}" in out

    def test_claude_binds_skills_ro(self, sandbox_bin, tmp_cwd):
        """Claude command binds ~/.claude/skills read-only."""
        home = os.environ["HOME"]
        skills = os.path.join(home, ".claude", "skills")
        assert os.path.isdir(skills), "isolated HOME fixture must provide skills"
        out = dry_run(["claude"], cwd=tmp_cwd)
        assert f"--ro-bind {skills} {skills}" in out

    def test_claude_code_command_detected(self, sandbox_bin, tmp_cwd):
        """claude-code also triggers claude detection."""
        home = os.environ["HOME"]
        claude_dir = os.path.join(home, ".claude")
        assert os.path.isdir(claude_dir), "isolated HOME fixture must provide ~/.claude"
        out = dry_run(["claude-code"], cwd=tmp_cwd)
        # Should have claude-related ro binds
        creds = os.path.join(claude_dir, ".credentials.json")
        assert os.path.isfile(creds), "isolated HOME fixture must provide credentials"
        assert f"--ro-bind {creds} {creds}" in out

    def test_ls_no_claude_binds(self, sandbox_bin, tmp_cwd):
        """Non-claude command gets no claude binds at all."""
        home = os.environ["HOME"]
        out = dry_run(["ls"], cwd=tmp_cwd)
        assert f"{home}/.claude" not in out

    def test_claude_no_other_project_sessions(self, sandbox_bin, tmp_cwd):
        """Claude command must not bind other projects' session dirs."""
        home = os.environ["HOME"]
        projects_dir = os.path.join(home, ".claude", "projects")
        assert os.path.isdir(projects_dir), "isolated HOME fixture must provide projects"
        encoded = encode_claude_path(tmp_cwd)
        out = dry_run(["claude"], cwd=tmp_cwd)
        # The only project dir bound should be for our cwd
        for entry in os.listdir(projects_dir):
            if entry == encoded:
                continue
            entry_path = os.path.join(projects_dir, entry)
            assert f"--bind {entry_path} {entry_path}" not in out

    def test_claude_basename_detection(self, sandbox_bin, tmp_cwd):
        """Command with path like /usr/bin/claude detected via basename."""
        home = os.environ["HOME"]
        claude_dir = os.path.join(home, ".claude")
        assert os.path.isdir(claude_dir), "isolated HOME fixture must provide ~/.claude"
        out = dry_run(["/usr/bin/claude"], cwd=tmp_cwd)
        creds = os.path.join(claude_dir, ".credentials.json")
        assert os.path.isfile(creds), "isolated HOME fixture must provide credentials"
        assert f"--ro-bind {creds} {creds}" in out
