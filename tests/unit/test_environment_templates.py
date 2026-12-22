import json
import fcntl
import os
import shutil
import socket
import subprocess
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import libresbx.environment_templates as environment_templates
from libresbx.environment_templates import (
    ResolvedTemplate,
    TemplateCopy,
    TemplateRun,
    builtin_template,
    codex_oauth_facade_template,
    overlay_builtin_template,
    resolve_template,
    template_exists,
)
from libresbx.errors import InfrastructureFailure, OutputStream


IMAGE = "ubuntu@sha256:" + "a" * 64
OTHER_IMAGE = "ubuntu@sha256:" + "b" * 64


@pytest.mark.parametrize("agent_state", ("working", "broken", "missing"))
def test_builtin_fallback_reuses_a_working_image_cli_and_installs_when_needed(tmp_path, agent_state):
    binary = tmp_path / "bin"
    binary.mkdir()
    if agent_state != "missing":
        executable = binary / "codex"
        executable.write_text("#!/bin/sh\nexit " + ("0" if agent_state == "working" else "1") + "\n")
        executable.chmod(0o755)
    log = tmp_path / "npm.log"
    npm = binary / "npm"
    npm.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$INSTALL_LOG"\n')
    npm.chmod(0o755)
    template = builtin_template("codex")
    completed = subprocess.run(
        ("/bin/sh", "-c", template.agent_fallback_run.command),
        env={"PATH": str(binary), "HOME": str(tmp_path), "INSTALL_LOG": str(log)},
        capture_output=True, text=True, timeout=10,
    )
    assert completed.returncode == 0
    assert log.exists() is (agent_state != "working")
    if log.exists():
        assert log.read_text().strip() == "install --global @openai/codex@latest"


@pytest.mark.skipif(shutil.which("flock") is None, reason="guest cleanup uses Linux flock")
def test_codex_image_cleanup_preserves_locked_helpers(tmp_path):
    root = tmp_path / "tmp" / "arg0-linux"
    active = root / "codex-arg0-active"
    stale = root / "codex-arg0-stale"
    active.mkdir(parents=True)
    stale.mkdir()
    (stale / ".lock").touch()
    with (active / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        completed = subprocess.run(
            ("/bin/sh", "-c", environment_templates._CODEX_STALE_HELPER_CLEANUP),
            env={**os.environ, "CODEX_HOME": str(tmp_path)},
            capture_output=True, text=True, timeout=10,
        )
        assert completed.returncode == 0
        assert active.is_dir()
        assert not stale.exists()


def test_builtin_agent_templates_install_missing_clis_with_verbose_output():
    codex = builtin_template("codex")
    claude = builtin_template("claude")

    assert codex is not None
    assert codex.entrypoint is None
    assert codex.command == (
        "codex",
        "--dangerously-bypass-approvals-and-sandbox",
    )
    assert codex.builtin_agent == "codex"
    assert codex.runs == (TemplateRun(environment_templates._CODEX_STALE_HELPER_CLEANUP, 0),)
    assert codex.agent_fallback_run.verbose
    assert "codex --version" in codex.agent_fallback_run.command
    assert "else npm install --global @openai/codex@latest; fi" in codex.agent_fallback_run.command
    assert claude is not None
    assert claude.entrypoint is None
    assert claude.command == (
        "claude",
        "--dangerously-skip-permissions",
        "--settings",
        '{"skipDangerousModePermissionPrompt":true}',
    )
    assert claude.builtin_agent == "claude"
    assert claude.runs == ()
    assert claude.agent_fallback_run.verbose
    assert "claude --version" in claude.agent_fallback_run.command
    assert "else npm install --global @anthropic-ai/claude-code@latest; fi" in claude.agent_fallback_run.command


@pytest.mark.parametrize("agent", ("claude", "codex", "opencode"))
def test_builtin_vnc_uses_the_public_agent_image_and_command(agent):
    template = builtin_template(agent, vnc=True)
    ordinary = builtin_template(agent, docker=False)

    assert template.image == ordinary.image
    assert template.builtin_agent == agent
    assert template.command == ordinary.command
    assert template.published_tcp_ports == ((6901, 6901),)
    assert template.environment == (("DISPLAY", ":1"),)
    assert template.init == "/usr/bin/tini"
    assert "--reuid=agent" in template.init_arguments
    assert "libresbx-vnc" in template.init_arguments[-1]
    assert not ordinary.published_tcp_ports
    assert not ordinary.environment


def test_vnc_overlay_keeps_desktop_and_custom_environment():
    overlay = ResolvedTemplate(
        path="/fixture/codex", image=None, copies=(), digest="a" * 64,
        environment=(("CUSTOM", "yes"),),
    )
    template = overlay_builtin_template("codex", overlay, vnc=True)
    assert template.environment == (("DISPLAY", ":1"), ("CUSTOM", "yes"))
    assert template.init_arguments == builtin_template("codex", vnc=True).init_arguments


@pytest.mark.parametrize(
    ("agent", "relative_source", "destination"),
    [
        ("codex", ".codex/AGENTS.md", "/home/agent/.codex/AGENTS.md"),
        ("claude", ".claude/CLAUDE.md", "/home/agent/.claude/CLAUDE.md"),
    ],
)
def test_builtin_agent_templates_copy_global_memory_and_hash_its_contents(
    tmp_path, agent, relative_source, destination
):
    # A separate directory from the autouse `home` fixture, which always
    # seeds its own .claude/CLAUDE.md for test isolation.
    home = tmp_path / "agent-home"
    source = home / relative_source
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("first memory\n")

    first = builtin_template(agent, home=str(home))
    source.write_text("updated memory\n")
    updated = builtin_template(agent, home=str(home))

    assert first is not None
    assert first.copies == (TemplateCopy(str(source), destination, "file"),)
    assert first.builtin_state_copies == first.copies
    assert updated is not None
    assert updated.copies == first.copies
    assert updated.builtin_state_copies == updated.copies
    assert updated.digest != first.digest


def test_builtin_agent_templates_ignore_missing_global_memory(tmp_path):
    template = builtin_template("codex", home=str(tmp_path / "agent-home"))

    assert template is not None
    assert template.copies == ()
    assert template.builtin_state_copies == ()


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_builtin_agent_templates_copy_both_global_memory_files(tmp_path, agent):
    home = tmp_path / "agent-home"
    claude_memory = home / ".claude" / "CLAUDE.md"
    claude_memory.parent.mkdir(parents=True)
    claude_memory.write_text("# claude memory\n")
    codex_memory = home / ".codex" / "AGENTS.md"
    codex_memory.parent.mkdir(parents=True)
    codex_memory.write_text("# codex memory\n")

    template = builtin_template(agent, home=str(home))

    assert template is not None
    assert set(template.copies) == {
        TemplateCopy(
            str(claude_memory), "/home/agent/.claude/CLAUDE.md", "file"
        ),
        TemplateCopy(
            str(codex_memory), "/home/agent/.codex/AGENTS.md", "file"
        ),
    }
    assert template.builtin_state_copies == template.copies


def test_builtin_agent_template_follows_trusted_global_memory_symlink(tmp_path):
    home = tmp_path / "agent-home"
    memory = tmp_path / "dotfiles" / "AGENTS.md"
    memory.parent.mkdir()
    memory.write_text("# shared global memory\n")
    link = home / ".codex" / "AGENTS.md"
    link.parent.mkdir(parents=True)
    link.symlink_to(memory)

    template = builtin_template("codex", home=str(home))

    assert template is not None
    assert template.copies == (
        TemplateCopy(
            str(memory),
            "/home/agent/.codex/AGENTS.md",
            "file",
        ),
    )

@pytest.mark.parametrize("custom_config_home", [False, True])
def test_builtin_opencode_copies_cli_preferences_from_explicit_config_root(
    tmp_path, monkeypatch, custom_config_home
):
    home = tmp_path / "agent-home"
    config_home = tmp_path / "xdg-config" if custom_config_home else home / ".config"
    cli = config_home / "opencode" / "cli.json"
    cli.parent.mkdir(parents=True)
    cli.write_text('{"session":{"thinking":"show"},"theme":{"name":"tokyonight"}}')
    (cli.parent / "opencode.json").write_text('{"apiKey":"must-not-be-copied"}')
    monkeypatch.setenv("HOME", str(tmp_path / "unrelated-home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "unrelated-config"))
    kwargs = {"home": str(home), "xdg_config_home": str(config_home) if custom_config_home else None}

    first = builtin_template("opencode", **kwargs)
    assert first.copies == (
        TemplateCopy(str(cli), "/home/agent/.config/opencode/cli.json", "file"),
    )
    assert first.builtin_state_copies == first.copies
    cli.write_text('{"session":{"thinking":"hide"}}')
    changed = builtin_template("opencode", **kwargs)
    assert changed.copies == first.copies
    assert changed.preparation_digest != first.preparation_digest


def test_builtin_opencode_ignores_absent_cli_preferences(tmp_path):
    template = builtin_template("opencode", home=str(tmp_path))
    assert template.copies == template.builtin_state_copies == ()


def test_opencode_overlay_retains_cli_preferences_from_xdg_config_home(tmp_path):
    cli = tmp_path / "xdg" / "opencode" / "cli.json"
    cli.parent.mkdir(parents=True)
    cli.write_text('{"session":{"thinking":"show"}}')
    overlay = ResolvedTemplate(
        path="/fixture/opencode", image=None, copies=(), digest="a" * 64,
    )
    resolved = overlay_builtin_template(
        "opencode", overlay, home=str(tmp_path / "home"),
        xdg_config_home=str(tmp_path / "xdg"),
    )
    assert resolved.builtin_state_copies == resolved.copies == (
        TemplateCopy(str(cli), "/home/agent/.config/opencode/cli.json", "file"),
    )


def test_codex_oauth_facade_is_a_deterministic_private_guest_preparation(tmp_path):
    base = builtin_template("codex")
    assert base is not None
    destination = tmp_path / ".codex" / "auth.json"
    facade = json.dumps(
        {
            "auth_mode": "chatgptAuthTokens",
            "OPENAI_API_KEY": None,
            "last_refresh": "2099-01-01T00:00:00Z",
            "tokens": {
                "id_token": "header.synthetic.signature",
                "access_token": "$MSB_CODEX_OAUTH_ACCESS_TOKEN",
                "refresh_token": "",
                "account_id": "synthetic-account",
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    )

    first = codex_oauth_facade_template(
        base, destination=str(destination), facade_json=facade
    )
    second = codex_oauth_facade_template(
        base, destination=str(destination), facade_json=facade
    )

    assert first.digest == second.digest
    assert first.digest != base.digest
    assert first.runs[:-1] == base.runs
    instruction = first.runs[-1]
    assert instruction.line == 0
    assert "synthetic-real-token" not in instruction.command
    subprocess.run(("/bin/sh", "-c", instruction.command), check=True)
    assert json.loads(destination.read_text()) == json.loads(facade)
    assert destination.stat().st_mode & 0o777 == 0o600


def test_codex_oauth_facade_rejects_wrong_provenance_shape_and_destination(tmp_path):
    codex = builtin_template("codex")
    claude = builtin_template("claude")
    assert codex is not None and claude is not None

    with pytest.raises(ValueError, match="built-in Codex provenance"):
        codex_oauth_facade_template(
            claude,
            destination="/root/.codex/auth.json",
            facade_json="{}",
        )
    with pytest.raises(ValueError, match="absolute auth.json"):
        codex_oauth_facade_template(
            codex, destination="auth.json", facade_json="{}"
        )
    with pytest.raises(ValueError, match="valid JSON"):
        codex_oauth_facade_template(
            codex,
            destination=str(tmp_path / ".codex" / "auth.json"),
            facade_json="not-json",
        )
    with pytest.raises(ValueError, match="unsupported shape"):
        codex_oauth_facade_template(
            codex,
            destination=str(tmp_path / ".codex" / "auth.json"),
            facade_json="{}",
        )


@pytest.mark.parametrize(
    "last_refresh",
    (None, "", 0, "2099-01-01", "2099-13-01T00:00:00Z"),
)
def test_codex_oauth_facade_rejects_invalid_last_refresh(
    tmp_path, last_refresh
):
    codex = builtin_template("codex")
    assert codex is not None
    facade = {
        "auth_mode": "chatgptAuthTokens",
        "OPENAI_API_KEY": None,
        "last_refresh": last_refresh,
        "tokens": {
            "id_token": "header.synthetic.signature",
            "access_token": "$MSB_CODEX_OAUTH_ACCESS_TOKEN",
            "refresh_token": "",
            "account_id": "synthetic-account",
        },
    }

    with pytest.raises(ValueError, match="unsupported shape"):
        codex_oauth_facade_template(
            codex,
            destination=str(tmp_path / ".codex" / "auth.json"),
            facade_json=json.dumps(facade),
        )

def test_user_template_never_claims_builtin_provenance(tmp_path):
    template = write_template(tmp_path / "codex", "RUN echo custom\n")

    resolved = resolve(template)

    assert resolved.builtin_agent is None
    assert resolved.agent_fallback_run is None
    assert resolved.builtin_state_copies == ()


def test_builtin_overlay_inherits_agent_fallback_and_keeps_custom_setup(tmp_path):
    template = write_template(
        tmp_path / "codex",
        'RUN echo custom\nALLOW_HOST_TCP 8093\nENV CUSTOM=yes\nENTRYPOINT ["codex", "--custom"]\n',
    )
    resolved = resolve(template)

    overlay = overlay_builtin_template("codex", resolved)
    base = builtin_template("codex")

    assert base is not None
    assert overlay.image == base.image
    assert overlay.builtin_agent == "codex"
    assert overlay.agent_fallback_run == base.agent_fallback_run
    assert overlay.builtin_state_copies == ()
    assert overlay.runs == (TemplateRun("echo custom", 1),)
    assert overlay.host_tcp_ports == (8093,)
    assert overlay.environment == (("CUSTOM", "yes"),)
    assert overlay.entrypoint == ("codex", "--custom")
    assert overlay.init == base.init
    assert overlay.init_arguments == base.init_arguments
    assert overlay.digest not in {base.digest, resolved.digest}


def test_builtin_overlay_keeps_global_memory_copy(tmp_path):
    home = tmp_path / "agent-home"
    memory = home / ".codex" / "AGENTS.md"
    memory.parent.mkdir(parents=True)
    memory.write_text("# global\n")
    resolved = resolve(write_template(tmp_path / "codex", "RUN echo custom\n"))

    overlay = overlay_builtin_template("codex", resolved, home=str(home))

    assert overlay.copies == (
        TemplateCopy(
            str(memory),
            "/home/agent/.codex/AGENTS.md",
            "file",
        ),
    )
    assert overlay.builtin_state_copies == overlay.copies


def resolve(path, *, cwd=None, home=None, xdg_config_home=None):
    path = Path(path)
    return resolve_template(
        str(path),
        cwd=str(path.parent if cwd is None else cwd),
        home=str(path.parent if home is None else home),
        xdg_config_home=(
            str(path.parent) if xdg_config_home is None else xdg_config_home
        ),
    )


def write_template(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return path


def resolve_with_fragments(
    selector,
    *,
    cwd,
    home,
    xdg,
    project_templates,
):
    return resolve_template(
        str(selector),
        cwd=str(cwd),
        home=str(home),
        xdg_config_home=str(xdg),
        project_template_directory=str(project_templates),
    )


def test_include_prefers_project_fragment_then_falls_back_to_user(tmp_path):
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    project_templates = tmp_path / "project-templates"
    top = write_template(
        xdg / "libresbx" / "templates" / "dev",
        "RUN before\nINCLUDE common\nRUN after\n",
    )
    user_fragment = write_template(
        xdg / "libresbx" / "templates" / "common",
        "RUN user\nENV SOURCE=user\n",
    )
    project_fragment = write_template(
        project_templates / "common",
        "RUN project\nENV SOURCE=project\n",
    )

    project = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=home,
        xdg=xdg,
        project_templates=project_templates,
    )
    project_fragment.unlink()
    user = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=home,
        xdg=xdg,
        project_templates=project_templates,
    )

    assert tuple(item.command for item in project.runs) == (
        "before",
        "project",
        "after",
    )
    assert tuple(item.path for item in project.runs) == (
        str(top),
        str(project_fragment),
        str(top),
    )
    assert project.environment == (("SOURCE", "project"),)
    assert tuple(item.command for item in user.runs) == ("before", "user", "after")
    assert user.runs[1].path == str(user_fragment)
    assert user.environment == (("SOURCE", "user"),)


def test_include_composes_copy_run_and_environment_at_parse_time(tmp_path):
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    project_templates = tmp_path / "project-templates"
    source = tmp_path / "artifact"
    source.write_text("payload")
    top = write_template(
        tmp_path / "top",
        "RUN first\nINCLUDE common\nRUN last\nENV TOP=yes\n",
    )
    fragment = write_template(
        xdg / "libresbx" / "templates" / "common",
        f'COPY "{source}" /opt/artifact\n'
        "RUN --verbose shared setup\n"
        "ENV SHARED=yes\n",
    )

    result = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=home,
        xdg=xdg,
        project_templates=project_templates,
    )

    assert result.copies == (
        TemplateCopy(str(source), "/opt/artifact", "file"),
    )
    assert tuple(item.command for item in result.runs) == (
        "first",
        "shared setup",
        "last",
    )
    assert result.runs[1].verbose is True
    assert result.runs[1].path == str(fragment)
    assert result.runs[1].line == 2
    assert result.environment == (("SHARED", "yes"), ("TOP", "yes"))


def test_host_tcp_composes_from_fragments_and_changes_template_identity(tmp_path):
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    project_templates = tmp_path / "project-templates"
    top = write_template(tmp_path / "top", "INCLUDE common\n")
    fragment = write_template(
        xdg / "libresbx" / "templates" / "common", "ALLOW_HOST_TCP 8093\n"
    )

    with_host_access = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=home,
        xdg=xdg,
        project_templates=project_templates,
    )
    fragment.write_text("# no host access\n")
    without_host_access = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=home,
        xdg=xdg,
        project_templates=project_templates,
    )

    assert with_host_access.host_tcp_ports == (8093,)
    assert with_host_access.digest != without_host_access.digest


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("ALLOW_HOST_TCP\n", "requires exactly one"),
        ("ALLOW_HOST_TCP ssh\n", "must be an integer"),
        ("ALLOW_HOST_TCP 0\n", "between 1 and 65535"),
        ("ALLOW_HOST_TCP 65536\n", "between 1 and 65535"),
        (
            "ALLOW_HOST_TCP 8093\nALLOW_HOST_TCP 8093\n",
            "duplicates port 8093",
        ),
    ],
)
def test_host_tcp_rejects_invalid_or_duplicate_ports(tmp_path, contents, message):
    template = write_template(tmp_path / "broken", contents)

    with pytest.raises(InfrastructureFailure, match=message):
        resolve(template)


@pytest.mark.parametrize("directive", ["FROM ubuntu:latest", 'ENTRYPOINT ["tool"]'])
def test_include_rejects_fragment_image_and_entrypoint_at_fragment_source(
    tmp_path, directive
):
    xdg = tmp_path / "xdg"
    top = write_template(tmp_path / "top", "INCLUDE common\n")
    fragment = write_template(
        xdg / "libresbx" / "templates" / "common",
        f"# fragment\n{directive}\n",
    )

    with pytest.raises(InfrastructureFailure, match="not allowed") as caught:
        resolve_with_fragments(
            top,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=xdg,
            project_templates=tmp_path / "project-templates",
        )

    assert f"{fragment}:2" in caught.value.message


def test_include_rejects_nested_fragment_include_at_fragment_source(tmp_path):
    xdg = tmp_path / "xdg"
    top = write_template(tmp_path / "top", "INCLUDE common\n")
    fragment = write_template(
        xdg / "libresbx" / "templates" / "common",
        "# fragment\nINCLUDE nested\n",
    )

    with pytest.raises(InfrastructureFailure, match="not allowed") as caught:
        resolve_with_fragments(
            top,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=xdg,
            project_templates=tmp_path / "project-templates",
        )

    assert f"{fragment}:2" in caught.value.message


@pytest.mark.parametrize(
    ("include", "message"),
    [
        ("INCLUDE\n", "requires exactly one"),
        ("INCLUDE one two\n", "requires exactly one"),
        ("INCLUDE ../common\n", "simple extensionless"),
        ("INCLUDE common.txt\n", "simple extensionless"),
        ("INCLUDE /absolute\n", "simple extensionless"),
    ],
)
def test_include_rejects_invalid_names_at_including_source(
    tmp_path, include, message
):
    top = write_template(tmp_path / "top", f"# first\n{include}")

    with pytest.raises(InfrastructureFailure, match=message) as caught:
        resolve_with_fragments(
            top,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=tmp_path / "xdg",
            project_templates=tmp_path / "project-templates",
        )

    assert f"{top}:2" in caught.value.message


def test_include_rejects_missing_and_second_fragment_at_including_source(tmp_path):
    xdg = tmp_path / "xdg"
    missing = write_template(tmp_path / "missing-top", "# first\nINCLUDE absent\n")

    with pytest.raises(InfrastructureFailure, match="does not exist") as caught:
        resolve_with_fragments(
            missing,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=xdg,
            project_templates=tmp_path / "project-templates",
        )
    assert f"{missing}:2" in caught.value.message

    write_template(xdg / "libresbx" / "templates" / "common", "RUN shared\n")
    second = write_template(
        tmp_path / "second-top",
        "INCLUDE common\n# between\nINCLUDE common\n",
    )
    with pytest.raises(InfrastructureFailure, match="at most once") as caught:
        resolve_with_fragments(
            second,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=xdg,
            project_templates=tmp_path / "project-templates",
        )
    assert f"{second}:3" in caught.value.message


def test_include_aggregate_environment_and_copy_conflicts_are_source_located(
    tmp_path,
):
    xdg = tmp_path / "xdg"
    fragment = xdg / "libresbx" / "templates" / "common"
    env_top = write_template(
        tmp_path / "env-top",
        "ENV DUPLICATE=top\nINCLUDE common\n",
    )
    write_template(fragment, "# fragment\nENV DUPLICATE=fragment\n")

    with pytest.raises(InfrastructureFailure, match="duplicates") as caught:
        resolve_with_fragments(
            env_top,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=xdg,
            project_templates=tmp_path / "project-templates",
        )
    assert f"{fragment}:2" in caught.value.message

    source = tmp_path / "source"
    source.write_text("data")
    copy_top = write_template(
        tmp_path / "copy-top",
        f'COPY "{source}" /opt/shared\nINCLUDE common\n',
    )
    write_template(
        fragment,
        f'# fragment\nCOPY "{source}" /opt/shared/child\n',
    )
    with pytest.raises(InfrastructureFailure, match="overlaps") as caught:
        resolve_with_fragments(
            copy_top,
            cwd=tmp_path,
            home=tmp_path / "home",
            xdg=xdg,
            project_templates=tmp_path / "project-templates",
        )
    assert f"{fragment}:2" in caught.value.message


def test_include_digest_tracks_effective_plan_not_fragment_text_or_path(tmp_path):
    source = tmp_path / "artifact"
    source.write_text("first")
    top = write_template(tmp_path / "top", "INCLUDE common\n")
    first_xdg = tmp_path / "first-xdg"
    second_xdg = tmp_path / "second-xdg"
    first_fragment = write_template(
        first_xdg / "libresbx" / "templates" / "common",
        f'COPY "{source}" /artifact\nRUN setup\nENV MODE=shared\n',
    )
    write_template(
        second_xdg / "libresbx" / "templates" / "common",
        "# equivalent fragment at another path\n"
        "ENV MODE=shared\n"
        f'COPY "{source}" /ignored/../artifact\n'
        "  RUN   setup\n",
    )

    first = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=tmp_path / "home",
        xdg=first_xdg,
        project_templates=tmp_path / "project-templates",
    )
    equivalent = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=tmp_path / "home",
        xdg=second_xdg,
        project_templates=tmp_path / "project-templates",
    )
    first_fragment.write_text(
        f'COPY "{source}" /artifact\nRUN changed setup\nENV MODE=shared\n'
    )
    changed_operation = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=tmp_path / "home",
        xdg=first_xdg,
        project_templates=tmp_path / "project-templates",
    )
    first_fragment.write_text(
        f'COPY "{source}" /artifact\nRUN setup\nENV MODE=shared\n'
    )
    source.write_text("second")
    changed_artifact = resolve_with_fragments(
        top,
        cwd=tmp_path,
        home=tmp_path / "home",
        xdg=first_xdg,
        project_templates=tmp_path / "project-templates",
    )

    assert first.digest == equivalent.digest
    assert changed_operation.digest != first.digest
    assert changed_artifact.digest != first.digest


def test_no_include_digest_remains_v4_compatible_with_project_plumbing(tmp_path):
    template = write_template(
        tmp_path / "plain",
        "RUN echo hello\nENV A=1\n",
    )

    legacy = resolve(template)
    explicit_project = resolve_template(
        str(template),
        cwd=str(tmp_path),
        home=str(tmp_path),
        xdg_config_home=str(tmp_path),
        project_template_directory=str(tmp_path / "project-templates"),
    )

    assert legacy.digest == explicit_project.digest
    assert legacy.digest == "74051b2333187ae59289471c078d6d7a3a935506772099a33e1482de27b61767"


def test_empty_and_comment_only_templates_are_immutable_plans(tmp_path):
    template = write_template(tmp_path / "empty", "\n# empty\n   # still empty\n")

    result = resolve(template)

    assert result == ResolvedTemplate(
        str(template),
        None,
        (),
        result.digest,
        preparation_digest=result.preparation_digest,
    )
    assert len(result.digest) == 64
    with pytest.raises(FrozenInstanceError):
        result.image = IMAGE


def test_entrypoint_does_not_change_structural_digest(tmp_path):
    first = write_template(tmp_path / "first", 'ENTRYPOINT ["one"]\n')
    second = write_template(tmp_path / "second", 'ENTRYPOINT ["two"]\n')

    first_result = resolve(first)
    second_result = resolve(second)

    assert first_result.entrypoint == ("one",)
    assert second_result.entrypoint == ("two",)
    assert first_result.digest == second_result.digest


@pytest.mark.parametrize(
    ("contents", "path", "arguments"),
    (
        ('INIT "auto"\n', "auto", ()),
        ('INIT "/sbin/init"\n', "/sbin/init", ()),
        ('INIT "/opt/init system/init"\n', "/opt/init system/init", ()),
        ('INIT /usr/bin/tini -- /usr/bin/dockerd\n', "/usr/bin/tini", ("--", "/usr/bin/dockerd")),
    ),
)
def test_init_is_not_a_template_instruction(tmp_path, contents, path, arguments):
    template = write_template(tmp_path / "init-template", contents)

    with pytest.raises(InfrastructureFailure, match="unknown instruction: INIT"):
        resolve(template)


def test_init_is_rejected_regardless_of_other_template_instructions(tmp_path):
    plain = write_template(tmp_path / "plain", "RUN true\n")
    auto = write_template(
        tmp_path / "auto",
        'RUN true\nINIT auto\nENTRYPOINT ["first"]\n',
    )
    changed_entrypoint = write_template(
        tmp_path / "changed-entrypoint",
        'RUN true\nINIT auto\nENTRYPOINT ["second"]\n',
    )
    pinned = write_template(
        tmp_path / "pinned",
        "RUN true\nINIT /sbin/init\n",
    )

    assert resolve(plain).digest
    for template in (auto, changed_entrypoint, pinned):
        with pytest.raises(
            InfrastructureFailure, match="unknown instruction: INIT"
        ):
            resolve(template)


@pytest.mark.parametrize(
    ("contents", "line"),
    [
        ("# first\nINIT\n", 2),
        ('INIT ""\n', 1),
        ("INIT relative/init\n", 1),
        ("INIT /sbin/init\nINIT auto\n", 1),
        ("# first\nINIT /sbin/in\x00it\n", 2),
        ("INIT /usr/bin/tini -- \x00\n", 1),
    ],
)
def test_removed_init_is_exactly_source_located(tmp_path, contents, line):
    template = write_template(tmp_path / "bad-init", contents)

    with pytest.raises(
        InfrastructureFailure, match="unknown instruction: INIT"
    ) as caught:
        resolve(template)

    assert f"{template}:{line}" in caught.value.message


def test_init_is_rejected_at_fragment_source_location(tmp_path):
    templates = tmp_path / "templates"
    fragment = write_template(templates / "common", "# first\nINIT auto\n")
    top = write_template(templates / "top", "INCLUDE common\n")

    with pytest.raises(
        InfrastructureFailure, match="unknown instruction: INIT"
    ) as caught:
        resolve_template(
            str(top),
            cwd=str(tmp_path),
            home=str(tmp_path),
            xdg_config_home=str(tmp_path),
            project_template_directory=str(templates),
        )

    assert f"{fragment}:2" in caught.value.message


def test_shell_quotes_and_home_expansion(tmp_path):
    home = tmp_path / "explicit home"
    home.mkdir()
    home_source = home / "source file"
    home_source.write_text("home")
    template = write_template(
        tmp_path / "templates" / "quoted",
        'COPY "~/source file" "/guest/home file" # comment\n',
    )

    result = resolve(template, home=home)

    assert result.copies == (
        TemplateCopy(str(home_source), "/guest/home file", "file"),
    )


def test_relative_copy_sources_are_rejected_without_using_template_directory(tmp_path):
    template = write_template(tmp_path / "templates" / "dev", "COPY asset /guest\n")

    with pytest.raises(
        InfrastructureFailure,
        match=r"absolute host path or start with ~/",
    ) as caught:
        resolve(template)

    assert f"{template}:1" in caught.value.message


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('COPY "unterminated /guest\n', "invalid quoting"),
        ("copy source /guest\n", "unknown instruction"),
        ("autostop\n", "unknown instruction"),
        ("RUN\n", "requires a nonempty"),
        ("FROM\n", "FROM requires exactly one"),
        (f"FROM {IMAGE} extra\n", "FROM requires exactly one"),
        ("COPY one\n", "COPY requires exactly"),
        ("COPY one /two extra\n", "COPY requires exactly"),
    ],
)
def test_malformed_grammar_has_source_located_failures(tmp_path, contents, message):
    template = write_template(tmp_path / "broken", contents)

    with pytest.raises(InfrastructureFailure, match=message) as caught:
        resolve(template)

    assert f"{template}:1" in caught.value.message
    assert caught.value.stream is OutputStream.STDERR


def test_from_is_optional_but_may_appear_only_once(tmp_path):
    template = write_template(tmp_path / "duplicate", f"FROM {IMAGE}\nFROM {IMAGE}\n")

    with pytest.raises(InfrastructureFailure, match="at most once") as caught:
        resolve(template)

    assert f"{template}:2" in caught.value.message


@pytest.mark.parametrize(
    "image",
    [
        "ubuntu@sha256:",
        "ubuntu@sha256:" + "a" * 63,
        "ubuntu@sha512:" + "a" * 64,
    ],
)
def test_from_rejects_incomplete_or_unsupported_digests(tmp_path, image):
    template = write_template(tmp_path / "unpinned", f"FROM {image}\n")

    with pytest.raises(InfrastructureFailure, match="complete @sha256"):
        resolve(template)


def test_from_accepts_an_image_tag(tmp_path):
    template = write_template(tmp_path / "tagged", "FROM ubuntu:latest\n")

    assert resolve(template).image == "ubuntu:latest"


def test_simple_selector_uses_injected_xdg_config_home(tmp_path):
    xdg = tmp_path / "xdg"
    template = write_template(xdg / "libresbx" / "templates" / "dev", "")

    result = resolve_template(
        "dev",
        cwd=str(tmp_path),
        home=str(tmp_path / "home"),
        xdg_config_home=str(xdg),
    )

    assert result.path == str(template)


def test_template_exists_uses_injected_paths_and_only_suppresses_absence(tmp_path):
    xdg = tmp_path / "xdg"
    template = write_template(xdg / "libresbx" / "templates" / "default", "")
    arguments = {
        "cwd": str(tmp_path),
        "home": str(tmp_path / "home"),
        "xdg_config_home": str(xdg),
    }

    assert template_exists("default", **arguments)
    template.unlink()
    assert not template_exists("default", **arguments)

    template.symlink_to(tmp_path / "missing")
    with pytest.raises(InfrastructureFailure, match="uses a symlink"):
        template_exists("default", **arguments)


@pytest.mark.parametrize("absent_xdg", [None, ""])
def test_simple_selector_falls_back_to_injected_home(tmp_path, absent_xdg):
    home = tmp_path / "home"
    template = write_template(
        home / ".config" / "libresbx" / "templates" / "dev", ""
    )

    result = resolve_template(
        "dev",
        cwd=str(tmp_path),
        home=str(home),
        xdg_config_home=absent_xdg,
    )

    assert result.path == str(template)


def test_absolute_and_dot_relative_selectors_resolve_directly(tmp_path):
    cwd = tmp_path / "work"
    template = write_template(cwd / "dev", "")
    arguments = {
        "cwd": str(cwd),
        "home": str(tmp_path / "home"),
        "xdg_config_home": str(tmp_path / "xdg"),
    }

    absolute = resolve_template(str(template), **arguments)
    relative = resolve_template("./dev", **arguments)

    assert absolute.path == relative.path == str(template)
    assert absolute.digest == relative.digest


@pytest.mark.parametrize("selector", ["dev.toml", "./dev.toml", "nested/dev", "../dev"])
def test_suffix_bearing_or_unsupported_selectors_fail_clearly(tmp_path, selector):
    with pytest.raises(InfrastructureFailure, match="selector"):
        resolve_template(
            selector,
            cwd=str(tmp_path),
            home=str(tmp_path),
            xdg_config_home=str(tmp_path),
        )


def test_missing_and_non_file_templates_fail_clearly(tmp_path):
    directory = tmp_path / "directory"
    directory.mkdir()

    with pytest.raises(InfrastructureFailure, match="does not exist"):
        resolve(tmp_path / "missing")
    with pytest.raises(InfrastructureFailure, match="not a regular file"):
        resolve(directory)


def test_resolution_uses_injected_paths_not_ambient_globals(tmp_path, monkeypatch):
    explicit_cwd = tmp_path / "explicit-cwd"
    explicit_home = tmp_path / "explicit-home"
    explicit_xdg = tmp_path / "explicit-xdg"
    relative_template = write_template(explicit_cwd / "relative", "")
    named_template = write_template(
        explicit_xdg / "libresbx" / "templates" / "named", ""
    )
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    monkeypatch.chdir(ambient)
    monkeypatch.setenv("HOME", str(ambient / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(ambient / "xdg"))

    relative = resolve_template(
        "./relative",
        cwd=str(explicit_cwd),
        home=str(explicit_home),
        xdg_config_home=str(explicit_xdg),
    )
    named = resolve_template(
        "named",
        cwd=str(explicit_cwd),
        home=str(explicit_home),
        xdg_config_home=str(explicit_xdg),
    )

    assert relative.path == str(relative_template)
    assert named.path == str(named_template)


def test_missing_copy_source_is_source_located(tmp_path):
    missing = tmp_path / "absent"
    template = write_template(
        tmp_path / "missing-copy", f'COPY "{missing}" /guest\n'
    )

    with pytest.raises(InfrastructureFailure, match="does not exist") as caught:
        resolve(template)

    assert f"{template}:1" in caught.value.message


def test_top_level_and_ancestor_source_symlinks_are_rejected(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "file").write_text("data")
    top_link = tmp_path / "top-link"
    top_link.symlink_to(real / "file")
    ancestor_link = tmp_path / "ancestor-link"
    ancestor_link.symlink_to(real, target_is_directory=True)
    top_template = write_template(tmp_path / "top", f'COPY "{top_link}" /top\n')
    ancestor_template = write_template(
        tmp_path / "ancestor", f'COPY "{ancestor_link / "file"}" /ancestor\n'
    )

    with pytest.raises(InfrastructureFailure, match="uses a symlink"):
        resolve(top_template)
    with pytest.raises(InfrastructureFailure, match="uses a symlink"):
        resolve(ancestor_template)


def test_nested_source_symlinks_are_rejected(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    target = tmp_path / "target"
    target.write_text("target")
    (source / "nested-link").symlink_to(target)
    template = write_template(tmp_path / "nested", f'COPY "{source}" /tree\n')

    with pytest.raises(InfrastructureFailure, match="tree contains a symlink"):
        resolve(template)


def test_template_and_template_ancestor_symlinks_are_rejected(tmp_path):
    real_dir = tmp_path / "real-templates"
    real_template = write_template(real_dir / "dev", "")
    template_link = tmp_path / "template-link"
    template_link.symlink_to(real_template)
    directory_link = tmp_path / "directory-link"
    directory_link.symlink_to(real_dir, target_is_directory=True)

    with pytest.raises(InfrastructureFailure, match="template uses a symlink"):
        resolve(template_link)
    with pytest.raises(InfrastructureFailure, match="template uses a symlink"):
        resolve(directory_link / "dev")


def test_devices_fifos_and_sockets_are_rejected_as_copy_sources(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    socket_path = tmp_path / "socket"
    unix_socket = socket.socket(socket.AF_UNIX)
    unix_socket.bind(str(socket_path))
    templates = (
        write_template(tmp_path / "device", "COPY /dev/null /device\n"),
        write_template(tmp_path / "fifo-template", f'COPY "{fifo}" /fifo\n'),
        write_template(tmp_path / "socket-template", f'COPY "{socket_path}" /socket\n'),
    )
    try:
        for template in templates:
            with pytest.raises(InfrastructureFailure, match="regular file or directory"):
                resolve(template)
    finally:
        unix_socket.close()


def test_special_entries_nested_in_directories_are_rejected(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    os.mkfifo(source / "fifo")
    template = write_template(
        tmp_path / "nested-special", f'COPY "{source}" /tree\n'
    )

    with pytest.raises(InfrastructureFailure, match="special entry"):
        resolve(template)


def test_copy_destinations_must_be_absolute_and_are_normalized(tmp_path):
    source = tmp_path / "source"
    source.write_text("data")
    relative = write_template(
        tmp_path / "relative-destination", f'COPY "{source}" guest\n'
    )
    normalized = write_template(
        tmp_path / "normalized-destination",
        f'COPY "{source}" /guest/old/../new//file\n',
    )

    with pytest.raises(InfrastructureFailure, match="absolute guest path"):
        resolve(relative)
    assert resolve(normalized).copies[0].destination == "/guest/new/file"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("/guest", "/guest"),
        ("/guest", "/guest/child"),
        ("/guest/child", "/guest"),
        ("/", "/guest"),
    ],
)
def test_equal_ancestor_and_nested_destinations_conflict(tmp_path, first, second):
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.write_text("one")
    two.write_text("two")
    template = write_template(
        tmp_path / "overlap",
        f'COPY "{one}" {first}\nCOPY "{two}" {second}\n',
    )

    with pytest.raises(InfrastructureFailure, match="overlaps"):
        resolve(template)


def test_file_and_directory_copy_kinds_are_explicit(tmp_path):
    source_file = tmp_path / "file"
    source_file.write_text("file")
    source_directory = tmp_path / "directory"
    source_directory.mkdir()
    (source_directory / "child").write_text("child")
    template = write_template(
        tmp_path / "kinds",
        f'COPY "{source_file}" /file\nCOPY "{source_directory}" /directory\n',
    )

    result = resolve(template)

    assert tuple(item.kind for item in result.copies) == ("file", "directory")


def test_digest_covers_top_level_source_kind(tmp_path):
    source = tmp_path / "source"
    source.write_text("")
    template = write_template(
        tmp_path / "source-kind", f'COPY "{source}" /source\n'
    )
    file_result = resolve(template)
    source.unlink()
    source.mkdir()

    directory_result = resolve(template)

    assert file_result.copies[0].kind == "file"
    assert directory_result.copies[0].kind == "directory"
    assert file_result.digest != directory_result.digest


def test_equivalent_semantics_reuse_digest_across_format_and_location(tmp_path):
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    for directory in (first_dir, second_dir):
        (directory / "one").write_text("one")
        (directory / "two").write_text("two")
        os.chmod(directory / "one", 0o640)
        os.chmod(directory / "two", 0o600)
    first = write_template(
        first_dir / "template",
        f'FROM {IMAGE}\nCOPY "{first_dir / "one"}" /one\n'
        f'COPY "{first_dir / "two"}" /two\n',
    )
    second = write_template(
        second_dir / "template",
        "# formatting and order do not change semantics\n"
        f'COPY "{second_dir / "two"}" "/two"\n'
        f"FROM ubuntu@sha256:{'A' * 64}\n"
        f'COPY "{second_dir / "one"}" /ignored/../one\n',
    )

    first_result = resolve(first)
    second_result = resolve(second)

    assert first_result.image == second_result.image == IMAGE
    assert first_result.digest == second_result.digest


def test_digest_changes_with_image_destination_bytes_permissions_and_tree(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    child = source / "child"
    child.write_text("one")
    template = write_template(
        tmp_path / "digest", f'FROM {IMAGE}\nCOPY "{source}" /tree\n'
    )
    baseline = resolve(template).digest

    child.write_text("two")
    os.utime(child, ns=(child.stat().st_atime_ns, child.stat().st_mtime_ns + 1))
    changed_bytes = resolve(template).digest
    child.write_text("one")
    os.utime(child, ns=(child.stat().st_atime_ns, child.stat().st_mtime_ns + 1))
    os.chmod(child, 0o700)
    changed_mode = resolve(template).digest
    os.chmod(child, 0o644)
    child.rename(source / "renamed")
    changed_name = resolve(template).digest
    (source / "renamed").rename(child)
    template.write_text(f'FROM {IMAGE}\nCOPY "{source}" /elsewhere\n')
    changed_destination = resolve(template).digest
    template.write_text(f'FROM {OTHER_IMAGE}\nCOPY "{source}" /tree\n')
    changed_image = resolve(template).digest

    assert len(
        {
            baseline,
            changed_bytes,
            changed_mode,
            changed_name,
            changed_destination,
            changed_image,
        }
    ) == 6


def test_shallow_resolution_never_reads_copy_contents(tmp_path, monkeypatch):
    source = tmp_path / "artifact"
    source.write_text("payload")
    template = write_template(
        tmp_path / "template", f'COPY "{source}" /opt/artifact\n'
    )
    monkeypatch.setattr(
        environment_templates,
        "_hash_artifact",
        lambda *_args, **_kwargs: pytest.fail("COPY content was read"),
    )

    resolved = resolve_template(
        str(template),
        cwd=str(tmp_path),
        home=str(tmp_path / "home"),
        xdg_config_home=None,
        calculate_digest=False,
    )

    assert resolved.digest is None
    assert resolved.preparation_digest is None
    assert resolved.copies == (TemplateCopy(str(source), "/opt/artifact", "file"),)


def test_artifact_cache_reuses_metadata_and_rehashes_only_changed_copy(
    tmp_path, monkeypatch
):
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    first_source.write_text("first")
    second_source.write_text("second")
    template = write_template(
        tmp_path / "template",
        f'COPY "{first_source}" /first\nCOPY "{second_source}" /second\n',
    )
    cache = tmp_path / "cache"
    original = environment_templates._hash_artifact
    hashed = []

    def recording_hash(path, *args, **kwargs):
        hashed.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(environment_templates, "_hash_artifact", recording_hash)

    def resolve_cached():
        return resolve_template(
            str(template),
            cwd=str(tmp_path),
            home=str(tmp_path / "home"),
            xdg_config_home=None,
            xdg_cache_home=str(cache),
        )

    baseline = resolve_cached()
    assert hashed == [str(first_source), str(second_source)]
    hashed.clear()
    unchanged = resolve_cached()
    assert unchanged.digest == baseline.digest
    assert hashed == []

    first_source.write_text("first changed")
    changed = resolve_cached()
    assert changed.digest != baseline.digest
    assert hashed == [str(first_source)]


def test_malformed_artifact_cache_rehashes_and_republishes(tmp_path, monkeypatch):
    source = tmp_path / "artifact"
    source.write_text("payload")
    template = write_template(
        tmp_path / "template", f'COPY "{source}" /artifact\n'
    )
    cache = tmp_path / "cache"

    def resolve_cached():
        return resolve_template(
            str(template),
            cwd=str(tmp_path),
            home=str(tmp_path / "home"),
            xdg_config_home=None,
            xdg_cache_home=str(cache),
        )

    expected = resolve_cached().digest
    records = tuple((cache / "libresbx" / "template-artifacts-v1").glob("*.json"))
    assert len(records) == 1
    records[0].write_text("{not-json")
    original = environment_templates._hash_artifact
    calls = []

    def recording_hash(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(environment_templates, "_hash_artifact", recording_hash)
    assert resolve_cached().digest == expected
    assert calls == [str(source)]
    assert json.loads(records[0].read_text())["digest"]


def test_raced_cached_artifact_is_rehashed_before_use(tmp_path, monkeypatch):
    source = tmp_path / "artifact"
    source.write_text("first")
    template = write_template(
        tmp_path / "template", f'COPY "{source}" /artifact\n'
    )
    cache = tmp_path / "cache"
    arguments = {
        "cwd": str(tmp_path),
        "home": str(tmp_path / "home"),
        "xdg_config_home": None,
        "xdg_cache_home": str(cache),
    }
    baseline = resolve_template(str(template), **arguments)
    original_read = environment_templates._read_artifact_digest
    raced = False

    def racing_read(*args, **kwargs):
        nonlocal raced
        result = original_read(*args, **kwargs)
        if result is not None and not raced:
            raced = True
            source.write_text("second payload")
        return result

    monkeypatch.setattr(
        environment_templates, "_read_artifact_digest", racing_read
    )
    changed = resolve_template(str(template), **arguments)

    assert raced is True
    assert changed.digest != baseline.digest


def test_failed_cache_publication_leaves_no_partial_record(tmp_path, monkeypatch):
    source = tmp_path / "artifact"
    source.write_text("payload")
    template = write_template(
        tmp_path / "template", f'COPY "{source}" /artifact\n'
    )
    cache = tmp_path / "cache"
    monkeypatch.setattr(
        environment_templates.os,
        "replace",
        lambda *_args: (_ for _ in ()).throw(OSError("interrupted")),
    )

    resolved = resolve_template(
        str(template),
        cwd=str(tmp_path),
        home=str(tmp_path / "home"),
        xdg_config_home=None,
        xdg_cache_home=str(cache),
    )

    assert resolved.digest is not None
    cache_directory = cache / "libresbx" / "template-artifacts-v1"
    assert tuple(cache_directory.iterdir()) == ()


def test_cache_writes_can_be_disabled_for_dry_run_resolution(tmp_path):
    source = tmp_path / "artifact"
    source.write_text("payload")
    template = write_template(
        tmp_path / "template", f'COPY "{source}" /artifact\n'
    )
    cache = tmp_path / "cache"

    resolved = resolve_template(
        str(template),
        cwd=str(tmp_path),
        home=str(tmp_path / "home"),
        xdg_config_home=None,
        xdg_cache_home=str(cache),
        publish_cache=False,
    )

    assert resolved.digest is not None
    assert not cache.exists()


def test_environment_and_entrypoint_are_not_preparation_inputs(tmp_path):
    template = write_template(
        tmp_path / "template",
        'RUN setup\nENV MODE=first\nENTRYPOINT ["first"]\n',
    )
    first = resolve(template)
    template.write_text(
        'RUN setup\nENV MODE=second\nENTRYPOINT ["second"]\n'
    )
    second = resolve(template)

    assert first.preparation_digest == second.preparation_digest
    assert first.digest != second.digest
    assert first.environment != second.environment
    assert first.entrypoint != second.entrypoint


def test_run_preserves_exact_shell_payload_and_source_lines(tmp_path):
    template = write_template(
        tmp_path / "runs",
        "  # ignored\n"
        "\tRUN   printf '%s' \"$HOME\" | sed 's/x/y/' # shell comment  \n"
        "RUN\techo second\t \n",
    )

    result = resolve(template)

    assert result.runs == (
        TemplateRun("printf '%s' \"$HOME\" | sed 's/x/y/' # shell comment  ", 2),
        TemplateRun("echo second\t ", 3),
    )


def test_run_verbose_option_preserves_shell_payload_and_source_line(tmp_path):
    template = write_template(
        tmp_path / "verbose-run",
        "RUN --verbose   npm install --global package # show progress  \n",
    )

    result = resolve(template)

    assert result.runs == (
        TemplateRun(
            "npm install --global package # show progress  ",
            1,
            verbose=True,
        ),
    )


def test_run_verbose_requires_shell_command(tmp_path):
    template = write_template(tmp_path / "verbose-run", "RUN --verbose\n")

    with pytest.raises(
        InfrastructureFailure,
        match="RUN --verbose requires a nonempty shell command",
    ):
        resolve(template)


def test_run_rejects_nul_with_source_location(tmp_path):
    template = write_template(tmp_path / "nul-run", "# first\nRUN echo before\0after\n")

    with pytest.raises(InfrastructureFailure, match="NUL byte") as caught:
        resolve(template)

    assert f"{template}:2" in caught.value.message


def test_run_semantic_digest_ignores_indentation_and_separator_only(tmp_path):
    first = write_template(tmp_path / "first-run", "RUN echo hello  \n")
    second = write_template(tmp_path / "second-run", "  RUN\t  echo hello  \n")
    changed = write_template(tmp_path / "changed-run", "RUN echo hello \n")
    verbose = write_template(tmp_path / "verbose-run", "RUN --verbose echo hello  \n")

    assert resolve(first).digest == resolve(second).digest
    assert resolve(first).digest == resolve(verbose).digest
    assert resolve(first).digest != resolve(changed).digest


def test_environment_and_entrypoint_are_normalized(tmp_path):
    template = write_template(
        tmp_path / "tooling",
        'ENV EMPTY=\n'
        'ENV "MODE=quick check"\n'
        'ENTRYPOINT ["/usr/local/bin/codex", "exec", "--json"]\n',
    )

    result = resolve(template)
    assert result.environment == (("EMPTY", ""), ("MODE", "quick check"))
    assert result.entrypoint == (
        "/usr/local/bin/codex",
        "exec",
        "--json",
    )


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('ENTRYPOINT []\n', "nonempty JSON array"),
        ('ENTRYPOINT ["echo", 1]\n', "nonempty JSON array"),
        ('ENTRYPOINT ["echo"] trailing\n', "invalid JSON"),
        ('ENTRYPOINT ["echo"]\nENTRYPOINT ["other"]\n', "at most once"),
        ('ENV 1BAD=value\n', "invalid environment name"),
        ('ENV KEY=one\nENV KEY=two\n', "duplicates"),
    ],
)
def test_environment_and_entrypoint_validation_is_source_located(
    tmp_path, contents, message
):
    template = write_template(tmp_path / "bad-template", contents)

    with pytest.raises(InfrastructureFailure, match=message) as caught:
        resolve(template)

    assert str(template) in caught.value.message


def test_environment_value_is_hashed_but_never_echoed_in_errors(tmp_path):
    template = write_template(
        tmp_path / "environment-secret",
        'ENV TOKEN=literal-secret\n',
    )
    first = resolve(template)
    template.write_text('ENV TOKEN=other-secret\n')
    second = resolve(template)

    assert first.digest != second.digest

    template.write_text(
        'ENV TOKEN=literal-secret\n'
        'ENV TOKEN=other-secret\n'
    )
    with pytest.raises(InfrastructureFailure) as caught:
        resolve(template)
    assert "literal-secret" not in caught.value.message
    assert "other-secret" not in caught.value.message
