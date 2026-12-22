"""Verify KVM workspace and template plans via --dry-run."""

import base64
import json
import re
import subprocess
from pathlib import Path

import pytest

from conftest import run_sandbox
from libresbx.config import ConfigStore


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
    def test_dry_run_reports_refresh_policy_without_writing_digest_cache(
        self, sandbox_bin, tmp_path
    ):
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)
        source = tmp_path / "artifact"
        source.write_text("payload")
        template = tmp_path / "template"
        template.write_text(f'COPY "{source}" /artifact\n')
        cache = tmp_path / "cache"

        result = run_sandbox(
            ["--refresh", "--dry-run", "--template", str(template), "true"],
            cwd=tmp_path,
            env={
                "HOME": str(home),
                "XDG_CACHE_HOME": str(cache),
            },
        )

        assert result.returncode == 0, result.stderr
        assert "# refresh-policy\n# effective refresh\n" in result.stdout
        assert not cache.exists()

    def test_configured_refresh_is_irrelevant_to_new_preview(
        self, sandbox_bin, tmp_path
    ):
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)
        store = ConfigStore(str(tmp_path), home=str(home))
        config = Path(store.path)
        config.parent.mkdir(parents=True)
        config.write_text("refresh\n")

        result = run_sandbox(
            ["--new", "--dry-run", "true"],
            cwd=tmp_path,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "# effective preserve-existing" in result.stdout

    @pytest.mark.parametrize(
        ("arguments", "expected_image", "expected_resolution"),
        (
            (
                ["codex"],
                "docker/sandbox-templates:codex-docker",
                "unresolved",
            ),
            (
                ["--no-docker", "codex"],
                "docker/sandbox-templates:codex",
                "off",
            ),
            (
                ["claude"],
                "docker/sandbox-templates:claude-code-docker",
                "unresolved",
            ),
            (
                ["--docker=off", "claude"],
                "docker/sandbox-templates:claude-code",
                "off",
            ),
        ),
    )
    def test_builtin_agent_preview_selects_exact_image_for_docker_mode(
        self,
        sandbox_bin,
        tmp_path,
        arguments,
        expected_image,
        expected_resolution,
    ):
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)

        result = run_sandbox(
            ["--dry-run", *arguments],
            cwd=tmp_path,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert f"# effective-image {expected_image}" in result.stdout
        assert f"# resolution {expected_resolution}" in result.stdout
        assert " image pull " not in result.stdout
        assert "logical-capacity" in result.stdout
        assert "physical-allocation=unobserved" in result.stdout

    @pytest.mark.parametrize("agent", ("claude", "codex"))
    def test_vnc_preview_selects_public_agent_image_port_and_overrides_docker(
        self, sandbox_bin, tmp_path, agent
    ):
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)

        result = run_sandbox(
            ["--dry-run", "--docker", "--vnc", agent],
            cwd=tmp_path,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        tag = "claude-code" if agent == "claude" else "codex"
        assert f"# effective-image docker/sandbox-templates:{tag}\n" in result.stdout
        assert "Install Chrome and the VNC desktop" in result.stdout
        assert "PUBLISH_TCP 6901 6901" in result.stdout
        assert "--port 127.0.0.1:6901:6901" in result.stdout
        assert "--init /usr/bin/tini" in result.stdout
        assert "--init-arg -s" in result.stdout
        assert "exec /usr/local/bin/libresbx-vnc" in result.stdout
        assert "# requested off" in result.stdout
        assert "no Docker volume will be prepared" in result.stderr

    def test_vnc_requires_a_builtin_agent_template(self, sandbox_bin, tmp_path):
        home = tmp_path / "home"

        result = run_sandbox(
            ["--dry-run", "--vnc", "true"],
            cwd=tmp_path,
            env={"HOME": str(home)},
        )

        assert result.returncode == 1
        assert "--vnc requires the built-in Claude or Codex template" in result.stderr

    def test_bare_and_explicit_builtin_selector_agree_on_sandbox_identity(
        self, sandbox_bin, tmp_path
    ):
        """A bare positional agent name must reuse the same sandbox as -t.

        Regression: `sbx codex` followed by `sbx -t codex /bin/bash` computed
        different sandbox names for the same logical sandbox, so the second
        invocation could not detect the first as reusable and instead
        collided with its still-owned Docker volume on creation.
        """
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)

        bare = run_sandbox(
            ["--dry-run", "codex"],
            cwd=tmp_path,
            env={"HOME": str(home)},
        )
        explicit = run_sandbox(
            ["--dry-run", "-t", "codex", "/bin/bash"],
            cwd=tmp_path,
            env={"HOME": str(home)},
        )

        assert bare.returncode == 0, bare.stderr
        assert explicit.returncode == 0, explicit.stderr
        bare_name = re.search(r"--name (\S+)", bare.stdout)
        explicit_name = re.search(r"--name (\S+)", explicit.stdout)
        assert bare_name is not None, bare.stdout
        assert explicit_name is not None, explicit.stdout
        assert bare_name.group(1) == explicit_name.group(1)

    def test_new_preview_uses_project_and_nonce_without_plan_digest(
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
            ["--new", "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "sbx-project-preview" in result.stdout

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
        assert "# guest-root /sandboxed-git/project" in result.stdout
        assert "# guest-cwd /sandboxed-git/project" in result.stdout
        assert "# snapshot isolated persistent creation copy" in result.stdout
        assert "# git-return automatic managed lifecycle" in result.stdout
        assert "# git-return-target direct host remote-tracking refs" in result.stdout
        assert "# git-return-prefix collision-free allocation at creation" in result.stdout
        assert "# git-seed-mode fast" in result.stdout
        assert "# active-state " in result.stdout
        assert "# docker-capability" in result.stdout
        assert "# requested auto" in result.stdout
        assert "# resolution unresolved" in result.stdout
        assert "# state unavailable" in result.stdout
        assert "# manifest unresolved" in result.stdout
        assert "# label unresolved" in result.stdout
        assert " image pull " not in result.stdout
        assert " volume create " not in result.stdout
        assert (
            f"{state}/libresbx/sandboxes/sbx-project-" in result.stdout
        )
        assert "<generation>" not in result.stdout
        assert "# mask " not in result.stdout
        assert not marker.exists()

        hardened = run_sandbox(
            ["--git-seed-mode", "hardened", "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home), "XDG_STATE_HOME": str(state)},
        )
        assert hardened.returncode == 0, hardened.stderr
        assert "# git-seed-mode hardened" in hardened.stdout
        assert not marker.exists()


def test_list_reports_persisted_docker_identity_without_guest_probe(
    sandbox_bin, tmp_path
):
    home = tmp_path / "home"
    binary = home / ".local" / "bin" / "msb"
    binary.parent.mkdir(parents=True)
    digest = "sha256:" + "d" * 64
    labels = {
        "sbx.docker-schema": "1",
        "sbx.root-size": "20G",
        "sbx.docker-effective": "on",
        "sbx.docker-size": "50G",
        "sbx.docker-init-source": "inferred",
        "sbx.image-manifest": digest,
        "sbx.docker-volume": "libresbx-docker-observed",
    }
    script = f"""#!/usr/bin/python3
import json
import sys
arguments = sys.argv[1:]
if arguments == ["--version"]:
    print("msb 0.6.8")
elif arguments[:1] == ["list"]:
    print(json.dumps([{{"name": "observed", "status": "Running", "image": "codex"}}]))
elif arguments[:1] == ["inspect"]:
    print(json.dumps({{
        "status": "Running",
        "active_config": {{
            "labels": {json.dumps(labels)},
            "mounts": [{{
                "type": "Named",
                "name": "libresbx-docker-observed",
                "guest": "/var/lib/docker",
                "options": {{"readonly": False}},
            }}],
        }},
    }}))
elif arguments[:1] == ["exec"]:
    raise SystemExit(92)
else:
    raise SystemExit(91)
"""
    binary.write_text(script)
    binary.chmod(0o700)

    result = run_sandbox(
        ["ls", "/", "--json"],
        cwd=tmp_path,
        env={"HOME": str(home)},
    )

    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)[0]["libresbx"]
    assert observed == {
        "image_digest": digest,
        "root": {
            "logical_capacity": "20G",
            "physical_allocation": "not-observable",
        },
        "docker": {
            "state": "available",
            "logical_capacity": "50G",
            "physical_allocation": "not-observable",
            "mount": "/var/lib/docker",
            "volume": "libresbx-docker-observed",
            "init_source": "inferred",
        },
    }

    table = run_sandbox(
        ["ls", "/"], cwd=tmp_path, env={"HOME": str(home)}
    )
    assert table.returncode == 0, table.stderr
    assert "DOCKER" not in table.stdout
    assert "overlay2" not in table.stdout

class TestKvmLiveWorkspacePolicyDryRun:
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
            ["--disable-git-isolation", "--dry-run", "true"],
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
            assert f"# mask {kind} /sandboxed/project/{relative}" in result.stdout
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
                f"# mask-skipped absent {kind} /sandboxed/project/{relative}"
                in result.stdout
            )
        assert (
            "Warning: Git isolation is disabled; "
            "the sandbox can modify this repository."
        ) in result.stderr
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
            ["--disable-git-isolation", "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "launch-blocked:" in result.stderr
        assert "crosses a symlink" in result.stderr
        assert "# mask directory /sandboxed/project/.codex" not in result.stdout


class TestEnvironmentTemplateDryRun:
    @pytest.mark.parametrize("init", ("auto", "/sbin/init"))
    def test_init_is_rejected_before_microsandbox_runs(
        self, sandbox_bin, tmp_path, init
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 99\n")
        binary.chmod(0o700)
        template = xdg / "libresbx" / "templates" / "init-capable"
        template.parent.mkdir(parents=True)
        template.write_text(f"INIT {init}\n")

        result = run_sandbox(
            ["--template", "init-capable", "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )

        assert result.returncode == 1
        assert "unknown instruction: INIT" in result.stderr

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

    def test_include_labels_fragment_run_and_preserves_create_time_phases(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 99\n")
        binary.chmod(0o700)
        source = tmp_path / "artifact"
        source.write_text("data")
        templates = xdg / "libresbx" / "templates"
        templates.mkdir(parents=True)
        top = templates / "dev"
        top.write_text("RUN before\nINCLUDE common\nRUN after\n")
        fragment = templates / "common"
        fragment.write_text(
            f'COPY "{source}" /opt/artifact\n'
            "RUN shared\n"
            "ENV SHARED=yes\n"
        )

        result = run_sandbox(
            ["--template", "dev", "--dry-run", "echo"],
            cwd=project,
            env={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.index("RUN before") < result.stdout.index("RUN shared")
        assert result.stdout.index("RUN shared") < result.stdout.index("RUN after")
        assert f"# prepare-if-needed {fragment}:2" in result.stdout
        create = result.stdout.split("# create-if-missing\n", 1)[1].split(
            "\n\n", 1
        )[0]
        assert f"--copy-file {source}:/opt/artifact" in create
        execute = result.stdout.split("# execute\n", 1)[1]
        assert "--env 'SHARED=<redacted>'" in execute
        assert result.stdout.index("# create-if-missing") < result.stdout.index(
            f"# prepare-if-needed {fragment}:2"
        )

    def test_named_builtin_claude_overlay_includes_redacted_account_snapshot(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        marker = tmp_path / "msb-was-executed"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        binary.chmod(0o700)
        credentials = home / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text(
            '{"claudeAiOauth":{"accessToken":"fixture-oauth-token",'
            '"expiresAt":9999999999999,"refreshToken":"refresh-sentinel"}}'
        )
        (credentials.parent / "settings.json").write_text(
            '{"theme":"light-daltonized",'
            '"apiKey":"settings-secret-sentinel"}'
        )
        (home / ".claude.json").write_text(
            '{"hasCompletedOnboarding":true,'
            '"oauthAccount":{"accountUuid":"account-secret-uuid",'
            '"emailAddress":"person@example.test",'
            '"organizationUuid":"org-secret-uuid",'
            '"organizationName":"Sensitive Org"}}'
        )
        template = xdg / "libresbx" / "templates" / "claude"
        template.parent.mkdir(parents=True)
        template.write_text("ENV CUSTOM_CLAUDE=true\n")

        result = run_sandbox(
            ["--dry-run", "claude"],
            cwd=project,
            env={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )

        assert result.returncode == 0, result.stderr
        assert f"# resolved-file {template}" in result.stdout
        assert str(credentials) not in result.stdout
        assert "--secret-exact-header" in result.stdout
        assert (
            "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
            "header=Authorization;scheme=Bearer"
        ) in result.stdout
        assert "--secret CLAUDE_CODE_OAUTH_TOKEN" not in result.stdout
        assert "fixture-oauth-token" not in result.stdout
        assert "refresh-sentinel" not in result.stdout
        assert '"theme":"light-daltonized"' in result.stdout
        assert '"skipDangerousModePermissionPrompt":true' in result.stdout
        assert "settings-secret-sentinel" not in result.stdout
        assert "# copy-account-metadata-after-create" in result.stdout
        assert "<private-claude-account-snapshot>" in result.stdout
        assert "/home/agent/.claude.json" in result.stdout
        assert "person@example.test" not in result.stdout
        assert "org-secret-uuid" not in result.stdout
        assert "Sensitive Org" not in result.stdout
        assert not marker.exists()

    def test_arbitrary_command_with_builtin_claude_template_excludes_account_snapshot(
        self, sandbox_bin, tmp_path
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        marker = tmp_path / "msb-was-executed"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        binary.chmod(0o700)
        credentials = home / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text(
            '{"claudeAiOauth":{"accessToken":"fixture-oauth-token",'
            '"expiresAt":9999999999999,"refreshToken":"refresh-sentinel"}}'
        )
        (home / ".claude.json").write_text(
            '{"hasCompletedOnboarding":true,'
            '"oauthAccount":{"accountUuid":"account-secret-uuid",'
            '"emailAddress":"person@example.test",'
            '"organizationUuid":"org-secret-uuid",'
            '"organizationName":"Sensitive Org"}}'
        )

        result = run_sandbox(
            ["--template", "claude", "--dry-run", "echo", "fixture"],
            cwd=project,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "# selector claude" in result.stdout
        assert str(credentials) not in result.stdout
        assert "--secret-exact-header" in result.stdout
        assert (
            "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
            "header=Authorization;scheme=Bearer"
        ) in result.stdout
        assert "--secret CLAUDE_CODE_OAUTH_TOKEN" not in result.stdout
        assert "fixture-oauth-token" not in result.stdout
        assert "refresh-sentinel" not in result.stdout
        assert "/home/agent/.claude.json" not in result.stdout
        assert "person@example.test" not in result.stdout
        assert "org-secret-uuid" not in result.stdout
        assert "Sensitive Org" not in result.stdout
        assert result.stdout.rstrip().endswith("echo fixture")
        assert not marker.exists()

    @pytest.mark.parametrize(
        "command",
        [(), ("claude", "auth", "status")],
        ids=("template-default-entrypoint", "explicit-claude-command"),
    )
    def test_explicit_builtin_claude_template_includes_redacted_account_snapshot(
        self, sandbox_bin, tmp_path, command
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        marker = tmp_path / "msb-was-executed"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
        binary.chmod(0o700)
        credentials = home / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text(
            '{"claudeAiOauth":{"accessToken":"fixture-oauth-token",'
            '"expiresAt":9999999999999,"refreshToken":"refresh-sentinel"}}'
        )
        (home / ".claude.json").write_text(
            '{"hasCompletedOnboarding":true,'
            '"oauthAccount":{"accountUuid":"account-secret-uuid",'
            '"emailAddress":"person@example.test",'
            '"organizationUuid":"org-secret-uuid",'
            '"organizationName":"Sensitive Org"}}'
        )

        result = run_sandbox(
            ["--template", "claude", "--dry-run", *command],
            cwd=project,
            env={"HOME": str(home)},
        )

        assert result.returncode == 0, result.stderr
        assert "# selector claude" in result.stdout
        assert str(credentials) not in result.stdout
        assert "--secret-exact-header" in result.stdout
        assert (
            "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
            "header=Authorization;scheme=Bearer"
        ) in result.stdout
        assert "--secret CLAUDE_CODE_OAUTH_TOKEN" not in result.stdout
        assert "fixture-oauth-token" not in result.stdout
        assert "refresh-sentinel" not in result.stdout
        assert "# copy-account-metadata-after-create" in result.stdout
        assert "<private-claude-account-snapshot>" in result.stdout
        assert "/home/agent/.claude.json" in result.stdout
        assert "person@example.test" not in result.stdout
        assert "org-secret-uuid" not in result.stdout
        assert "Sensitive Org" not in result.stdout
        if command:
            assert result.stdout.rstrip().endswith("claude auth status")
        else:
            assert "# entrypoint" not in result.stdout
            assert result.stdout.rstrip().endswith(
                "claude --dangerously-skip-permissions --settings "
                "'{\"skipDangerousModePermissionPrompt\":true}'"
            )
        assert not marker.exists()


class TestClaudeCredentialIsolationFallbackDryRun:
    @staticmethod
    def _host(tmp_path):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)
        credentials = home / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text("unparsed-refresh-credential-sentinel")
        (home / ".claude.json").write_text(
            '{"hasCompletedOnboarding":true,'
            '"oauthAccount":{"accountUuid":"account-secret-uuid",'
            '"emailAddress":"person@example.test",'
            '"organizationUuid":"org-secret-uuid",'
            '"organizationName":"Sensitive Org"}}'
        )
        return project, home, credentials

    def test_previews_live_credentials_and_redacted_account_snapshot(
        self, sandbox_bin, tmp_path
    ):
        project, home, credentials = self._host(tmp_path)

        result = run_sandbox(
            [
                "--disable-credential-isolation",
                "--dry-run",
                "claude",
            ],
            cwd=project,
            env={
                "HOME": str(home),
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "codex-only-key-sentinel",
            },
        )

        assert result.returncode == 0, result.stderr
        assert (
            f"--mount-file {credentials}:"
            "/home/agent/.claude/.credentials.json"
        ) in result.stdout
        assert "# copy-account-metadata-after-create" in result.stdout
        assert "<private-claude-account-snapshot>" in result.stdout
        assert "/home/agent/.claude.json" in result.stdout
        for absent in (
            "CLAUDE_CODE_OAUTH_TOKEN",
            "--secret",
            "sbx.claude-boundary",
            "unparsed-refresh-credential-sentinel",
            "codex-only-key-sentinel",
            "person@example.test",
            "org-secret-uuid",
            "Sensitive Org",
        ):
            assert absent not in result.stdout
            assert absent not in result.stderr
        assert "WARNING: Claude credential isolation is disabled" in result.stderr
        assert (
            "untrusted guest can read and modify host "
            "~/.claude/.credentials.json"
        ) in result.stderr
        assert "changes affect the host" in result.stderr

    def test_supports_agent_templates_and_preserves_direct_auth_validation(
        self, sandbox_bin, tmp_path
    ):
        project, home, credentials = self._host(tmp_path)
        flag = "--disable-credential-isolation"
        api_key_value = "anthropic-key-secret-sentinel"

        api_key = run_sandbox(
            [flag, "--dry-run", "claude"],
            cwd=project,
            env={
                "HOME": str(home),
                "ANTHROPIC_API_KEY": api_key_value,
                "OPENAI_API_KEY": "",
            },
        )
        custom_command = run_sandbox(
            [flag, "--template", "claude", "--dry-run", "true"],
            cwd=project,
            env={
                "HOME": str(home),
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        )
        xdg = tmp_path / "xdg"
        custom_template = xdg / "libresbx" / "templates" / "claude"
        custom_template.parent.mkdir(parents=True)
        custom_template.write_text("ENV CUSTOM_CLAUDE=true\n")
        custom_template_result = run_sandbox(
            [flag, "--dry-run", "claude"],
            cwd=project,
            env={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg),
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        )
        custom_template.write_text("FROM custom/claude:latest\n")
        standalone_template_result = run_sandbox(
            [flag, "--dry-run", "claude"],
            cwd=project,
            env={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg),
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        )
        credentials.unlink()
        missing_credentials = run_sandbox(
            [flag, "--dry-run", "claude"],
            cwd=project,
            env={
                "HOME": str(home),
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        )

        assert api_key.returncode == 1
        assert "cannot be used when ANTHROPIC_API_KEY is set" in api_key.stderr
        assert api_key_value not in api_key.stderr
        assert custom_command.returncode == 0, custom_command.stderr
        assert (
            f"--mount-file {credentials}:"
            "/home/agent/.claude/.credentials.json"
        ) in custom_command.stdout
        assert custom_template_result.returncode == 0, custom_template_result.stderr
        assert (
            f"--mount-file {credentials}:"
            "/home/agent/.claude/.credentials.json"
        ) in custom_template_result.stdout
        assert standalone_template_result.returncode == 0, (
            standalone_template_result.stderr
        )
        assert f"# resolved-file {custom_template}" in (
            standalone_template_result.stdout
        )
        assert (
            f"--mount-file {credentials}:"
            "/root/.claude/.credentials.json"
        ) in standalone_template_result.stdout
        assert "unparsed-refresh-credential-sentinel" not in (
            standalone_template_result.stdout
        )
        assert missing_credentials.returncode == 1
        assert "requires host ~/.claude/.credentials.json" in (
            missing_credentials.stderr
        )
        assert "unparsed-refresh-credential-sentinel" not in (
            missing_credentials.stderr
        )

    @pytest.mark.parametrize("source", ("config", "cli"))
    def test_rejects_effective_forwarded_api_key_redacted(
        self, sandbox_bin, tmp_path, source
    ):
        project, home, _credentials = self._host(tmp_path)
        xdg = tmp_path / "xdg"
        api_key_value = f"{source}-anthropic-key-secret-sentinel"
        arguments = ["--disable-credential-isolation", "--dry-run", "claude"]
        if source == "config":
            config = xdg / "libresbx" / "config"
            config.parent.mkdir(parents=True)
            config.write_text(f"env ANTHROPIC_API_KEY={api_key_value}\n")
        else:
            arguments[0:0] = [
                "--env",
                f"ANTHROPIC_API_KEY={api_key_value}",
            ]

        result = run_sandbox(
            arguments,
            cwd=project,
            env={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg),
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
            },
        )

        assert result.returncode == 1
        assert "cannot be used when ANTHROPIC_API_KEY is set" in result.stderr
        assert api_key_value not in result.stdout
        assert api_key_value not in result.stderr


class TestCodexCredentialBoundaryDryRun:
    @staticmethod
    def _host(tmp_path):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o700)
        payload = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "https://api.openai.com/auth": {
                        "chatgpt_account_id": "synthetic-account"
                    }
                }
            ).encode()
        ).rstrip(b"=").decode()
        auth = home / ".codex" / "auth.json"
        auth.parent.mkdir(parents=True)
        auth.write_text(
            json.dumps(
                {
                    "auth_mode": "chatgpt",
                    "last_refresh": "2099-01-01T00:00:00Z",
                    "tokens": {
                        "id_token": f"header.{payload}.synthetic-id-sentinel",
                        "access_token": "synthetic-access-sentinel",
                        "refresh_token": "synthetic-refresh-sentinel",
                        "account_id": "synthetic-account",
                    },
                }
            )
        )
        return project, home, auth

    def test_oauth_preview_shows_only_facade_and_chatgpt_authority(
        self, sandbox_bin, tmp_path
    ):
        project, home, auth = self._host(tmp_path)

        result = run_sandbox(
            ["--dry-run", "codex"],
            cwd=project,
            env={"HOME": str(home), "OPENAI_API_KEY": ""},
        )

        assert result.returncode == 0, result.stderr
        assert "--secret-exact-header" in result.stdout
        assert (
            "CODEX_OAUTH_ACCESS_TOKEN@chatgpt.com;"
            "header=Authorization;scheme=Bearer"
        ) in result.stdout
        assert "--secret CODEX_OAUTH_ACCESS_TOKEN" not in result.stdout
        assert "$MSB_CODEX_OAUTH_ACCESS_TOKEN" in result.stdout
        assert "block-and-terminate" in result.stdout
        assert "api.openai.com" not in result.stdout
        assert "attacker.invalid" not in result.stdout
        assert str(auth) not in result.stdout
        for sentinel in (
            "synthetic-access-sentinel",
            "synthetic-refresh-sentinel",
            "synthetic-id-sentinel",
        ):
            assert sentinel not in result.stdout
            assert sentinel not in result.stderr

    def test_api_key_preview_has_precedence_and_only_api_authority(
        self, sandbox_bin, tmp_path
    ):
        project, home, auth = self._host(tmp_path)
        auth.write_text("malformed-auth-sentinel")

        result = run_sandbox(
            ["--dry-run", "codex"],
            cwd=project,
            env={
                "HOME": str(home),
                "OPENAI_API_KEY": "synthetic-api-key-sentinel",
            },
        )

        assert result.returncode == 0, result.stderr
        assert "OPENAI_API_KEY@api.openai.com" in result.stdout
        assert "chatgpt.com" not in result.stdout
        assert "attacker.invalid" not in result.stdout
        assert "synthetic-api-key-sentinel" not in result.stdout
        assert "malformed-auth-sentinel" not in result.stdout

    def test_direct_auth_opt_out_previews_live_projection_and_warning(
        self, sandbox_bin, tmp_path
    ):
        project, home, auth = self._host(tmp_path)

        result = run_sandbox(
            [
                "--disable-credential-isolation",
                "--dry-run",
                "codex",
            ],
            cwd=project,
            env={"HOME": str(home), "OPENAI_API_KEY": ""},
        )

        assert result.returncode == 0, result.stderr
        assert (
            f"--mount-file {auth}:/home/agent/.codex/auth.json"
            in result.stdout
        )
        assert "CODEX_OAUTH_ACCESS_TOKEN" not in result.stdout
        assert "--secret" not in result.stdout
        assert "sbx.codex-boundary" not in result.stdout
        assert "WARNING: Codex credential isolation is disabled" in result.stderr
        assert "untrusted guest can read and modify host ~/.codex/auth.json" in (
            result.stderr
        )
        assert "changes affect the host" in result.stderr

    def test_direct_auth_opt_out_supports_standalone_from_template(
        self, sandbox_bin, tmp_path
    ):
        project, home, auth = self._host(tmp_path)
        xdg = tmp_path / "xdg"
        template = xdg / "libresbx" / "templates" / "codex"
        template.parent.mkdir(parents=True)
        template.write_text("FROM custom/codex:latest\n")

        result = run_sandbox(
            ["--disable-credential-isolation", "--dry-run", "codex"],
            cwd=project,
            env={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg),
                "OPENAI_API_KEY": "",
            },
        )

        assert result.returncode == 0, result.stderr
        assert f"# resolved-file {template}" in result.stdout
        assert (
            f"--mount-file {auth}:/root/.codex/auth.json"
            in result.stdout
        )

    def test_direct_auth_opt_out_rejects_non_oauth_invocations(
        self, sandbox_bin, tmp_path
    ):
        project, home, auth = self._host(tmp_path)
        flag = "--disable-credential-isolation"

        non_codex = run_sandbox(
            [flag, "--dry-run", "true"],
            cwd=project,
            env={"HOME": str(home), "OPENAI_API_KEY": ""},
        )
        api_key = run_sandbox(
            [flag, "--dry-run", "codex"],
            cwd=project,
            env={
                "HOME": str(home),
                "OPENAI_API_KEY": "synthetic-api-key-sentinel",
            },
        )
        auth.unlink()
        missing_auth = run_sandbox(
            [flag, "--dry-run", "codex"],
            cwd=project,
            env={"HOME": str(home), "OPENAI_API_KEY": ""},
        )

        assert non_codex.returncode == 1
        assert "requires a Codex or Claude agent invocation" in non_codex.stderr
        assert api_key.returncode == 1
        assert "cannot be used when OPENAI_API_KEY is set" in api_key.stderr
        assert "synthetic-api-key-sentinel" not in api_key.stderr
        assert missing_auth.returncode == 1
        assert "requires host ~/.codex/auth.json" in missing_auth.stderr

    @pytest.mark.parametrize("source", ("config", "cli"))
    def test_direct_auth_opt_out_rejects_effective_forwarded_api_key_redacted(
        self, sandbox_bin, tmp_path, source
    ):
        project, home, _auth = self._host(tmp_path)
        xdg = tmp_path / "xdg"
        api_key_value = f"{source}-openai-key-secret-sentinel"
        arguments = ["--disable-credential-isolation", "--dry-run", "codex"]
        if source == "config":
            config = xdg / "libresbx" / "config"
            config.parent.mkdir(parents=True)
            config.write_text(f"env OPENAI_API_KEY={api_key_value}\n")
        else:
            arguments[0:0] = ["--env", f"OPENAI_API_KEY={api_key_value}"]

        result = run_sandbox(
            arguments,
            cwd=project,
            env={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg),
                "OPENAI_API_KEY": "",
            },
        )

        assert result.returncode == 1
        assert "cannot be used when OPENAI_API_KEY is set" in result.stderr
        assert api_key_value not in result.stdout
        assert api_key_value not in result.stderr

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
