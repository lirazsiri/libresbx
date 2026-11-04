"""Focused regression coverage for built-in agent authentication mounts."""

import base64
import json
import os
import stat
import subprocess
from dataclasses import replace

import pytest

from libresbx.environment_templates import (
    BUILTIN_TEMPLATE_IMAGES,
    ResolvedTemplate,
    TemplateCopy,
    builtin_template,
    overlay_builtin_template,
)
from libresbx.errors import InfrastructureFailure
from libresbx.git_return import StateLayout
from libresbx.microsandbox_backend import (
    MicrosandboxDependencies,
    MicrosandboxInvocationFacts,
    MicrosandboxPlan,
    MicrosandboxProjection,
    MicrosandboxSession,
    format_dry_run,
)
from libresbx.models import ProjectionMode


def _argument_values(argv, option):
    return tuple(
        argv[index + 1]
        for index, argument in enumerate(argv[:-1])
        if argument == option
    )


def _builtin_memory_plan(tmp_path, agent, relative_memory):
    host_home = tmp_path / "host-home"
    memory = host_home / relative_memory
    memory.parent.mkdir(parents=True)
    memory.write_text("fixture memory")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template(agent, home=str(host_home))
    assert template is not None
    plan = MicrosandboxPlan.build(
        str(workspace),
        (agent,),
        agent=agent,
        template=template,
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
    )
    return plan, memory, f"/home/agent/{relative_memory}"


def _claude_plan(
    tmp_path,
    account,
    *,
    environment=None,
    profile_bytes=None,
    settings=None,
    template=None,
    template_selector=None,
    command=("claude",),
    disable_credential_isolation=False,
):
    host_home = tmp_path / "host-home"
    credentials = host_home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": "fixture-oauth-token",
                    "expiresAt": 9_999_999_999_999,
                    "refreshToken": "fixture-refresh-token",
                }
            }
        )
    )
    profile = host_home / ".claude.json"
    if account is not None:
        if isinstance(account, dict) and isinstance(
            account.get("oauthAccount"), dict
        ):
            account = {
                **account,
                "oauthAccount": {
                    "accountUuid": "fixture-account-uuid",
                    **account["oauthAccount"],
                },
            }
        profile.write_text(json.dumps(account))
    elif profile_bytes is not None:
        profile.write_bytes(profile_bytes)
    if settings is not None:
        (host_home / ".claude" / "settings.json").write_text(
            json.dumps(settings)
        )
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    values = {"HOME": str(host_home)}
    values.update(environment or {})
    template = template or builtin_template("claude")
    assert template is not None
    return MicrosandboxPlan.build(
        str(workspace),
        command,
        agent="claude",
        template=template,
        template_selector=template_selector,
        host_environment=values,
        state_layout=StateLayout(str(tmp_path / "state")),
        cpus="1",
        memory="1G",
        disable_credential_isolation=disable_credential_isolation,
    )


def test_builtin_claude_projects_keychain_login_without_a_host_credential_file(
    tmp_path, monkeypatch
):
    file_plan = _claude_plan(tmp_path, {
        "hasCompletedOnboarding": True,
        "oauthAccount": {
            "organizationUuid": "fixture-org-uuid",
            "organizationName": "Fixture Org",
            "emailAddress": "fixture@example.test",
        },
    })
    credentials = tmp_path / "host-home/.claude/.credentials.json"
    stored = credentials.read_bytes()
    credentials.unlink()
    reads = []

    def read_keychain(path):
        reads.append(path)
        return stored

    monkeypatch.setattr(
        "libresbx.claude_credentials._read_keychain_credentials", read_keychain,
    )
    facts = MicrosandboxInvocationFacts()
    for _attempt in range(2):
        plan = MicrosandboxPlan.build(
            str(tmp_path / "workspace"), ("claude",),
            agent="claude", template=builtin_template("claude"),
            host_environment={"HOME": str(tmp_path / "host-home")},
            state_layout=StateLayout(str(tmp_path / "state")), facts=facts,
        )
        assert plan.claude_credential_boundary == file_plan.claude_credential_boundary
        assert plan.secrets == (("CLAUDE_CODE_OAUTH_TOKEN", "api.anthropic.com"),)
        assert dict(plan.environment)["CLAUDE_CODE_OAUTH_TOKEN"] == "$MSB_CLAUDE_CODE_OAUTH_TOKEN"
        assert dict(plan.secret_environment)["CLAUDE_CODE_OAUTH_TOKEN"] == "fixture-oauth-token"
        assert plan.claude_account_snapshot is not None
        assert not any(item.source == str(credentials) for item in plan.projections)
        assert "fixture-oauth-token" not in "\0".join(plan.create_argv("/usr/bin/msb"))
    assert reads == [str(credentials)]
    assert not credentials.exists()


def _tree_inventory(root):
    inventory = {}
    for path in (root, *sorted(root.rglob("*"))):
        info = path.lstat()
        kind = stat.S_IFMT(info.st_mode)
        if stat.S_ISREG(info.st_mode):
            content = path.read_bytes()
        elif stat.S_ISLNK(info.st_mode):
            content = os.readlink(path)
        else:
            content = None
        inventory[str(path.relative_to(root))] = (
            kind,
            stat.S_IMODE(info.st_mode),
            content,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    return inventory


class _SnapshotRunner:
    def __init__(
        self,
        plan,
        *,
        create_status=0,
        copy_status=0,
        copy_error=None,
        rm_status=0,
    ):
        self.plan = plan
        self.create_status = create_status
        self.copy_status = copy_status
        self.copy_error = copy_error
        self.rm_status = rm_status
        self.snapshot_document = None
        self.snapshot_mode = None
        self.parent_mode = None
        self.snapshot_present_during_copy = None
        self.copy_kwargs = None
        self.calls = []
        self.present = False

    def __call__(self, argv, **_kwargs):
        argv = tuple(argv)
        self.calls.append(argv)
        operation = argv[1]
        if operation == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if operation == "list":
            records = (
                f'[{{"name": {json.dumps(self.plan.sandbox_name)}}}]'
                if self.present
                else "[]"
            )
            return subprocess.CompletedProcess(argv, 0, records, "")
        if operation == "create":
            snapshot = self.plan.claude_account_snapshot
            assert snapshot is not None
            with open(snapshot.source, encoding="utf-8") as stream:
                self.snapshot_document = json.load(stream)
            self.snapshot_mode = stat.S_IMODE(os.stat(snapshot.source).st_mode)
            self.parent_mode = stat.S_IMODE(
                os.stat(os.path.dirname(snapshot.source)).st_mode
            )
            self.present = self.create_status == 0
            return subprocess.CompletedProcess(
                argv, self.create_status, "", "provider create failed"
            )
        if operation == "copy":
            snapshot = self.plan.claude_account_snapshot
            assert snapshot is not None
            self.snapshot_present_during_copy = os.path.isfile(snapshot.source)
            self.copy_kwargs = dict(_kwargs)
            if self.copy_error is not None:
                raise self.copy_error
            return subprocess.CompletedProcess(
                argv,
                self.copy_status,
                "guest identity must not be reported",
                "copy failure included person@example.test and fixture-oauth-token",
            )
        if operation == "inspect":
            labels = {
                value.split("=", 1)[0]: value.split("=", 1)[1]
                for value in _argument_values(
                    self.plan.create_argv("/usr/bin/msb"), "--label"
                )
            }
            document = {
                "status": "Running",
                "active_config": {
                    "labels": labels,
                },
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "rm":
            if self.rm_status == 0:
                self.present = False
            return subprocess.CompletedProcess(argv, self.rm_status, "", "")
        if operation == "exec":
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


class _MemoryCopyRunner:
    def __init__(self, plan, *, copy_status=0):
        self.plan = plan
        self.copy_status = copy_status
        self.calls = []
        self.copy_kwargs = None
        self.present = False

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append(argv)
        operation = argv[1]
        if operation == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if operation == "list":
            records = (
                f'[{{"name": {json.dumps(self.plan.sandbox_name)}}}]'
                if self.present
                else "[]"
            )
            return subprocess.CompletedProcess(argv, 0, records, "")
        if operation == "create":
            self.present = True
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "copy":
            self.copy_kwargs = dict(kwargs)
            return subprocess.CompletedProcess(
                argv, self.copy_status, "provider stdout", "provider stderr"
            )
        if operation == "inspect":
            document = {
                "status": "Running",
                "active_config": {
                    "labels": {
                        "sbx.managed": "true",
                        "sbx.identity": self.plan.identity,
                    }
                },
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "rm":
            self.present = False
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec":
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


def _oauth_auth(path):
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "https://api.openai.com/auth": {
                    "chatgpt_account_id": "synthetic-account"
                }
            }
        ).encode()
    ).rstrip(b"=").decode()
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "last_refresh": "2099-01-01T00:00:00Z",
                "tokens": {
                    "id_token": f"header.{payload}.synthetic-id",
                    "access_token": "synthetic-access",
                    "refresh_token": "synthetic-refresh",
                    "account_id": "synthetic-account",
                },
            }
        )
    )
    return path


def test_claude_auth_mount_does_not_precreate_owned_parent(tmp_path):
    host_home = tmp_path / "host-home"
    relative_auth = ".claude/.credentials.json"
    auth = host_home / relative_auth
    auth.parent.mkdir(parents=True)
    auth.write_text("fixture-token")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    plan = MicrosandboxPlan.build(
        str(workspace),
        ("claude",),
        agent="claude",
        image=BUILTIN_TEMPLATE_IMAGES["claude"],
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
    )
    argv = plan.create_argv("/usr/bin/msb")
    guest_auth = f"/home/agent/{relative_auth}"

    assert f"{auth}:{guest_auth}" in _argument_values(argv, "--mount-file")
    assert os.path.dirname(guest_auth) not in _argument_values(argv, "--mkdir")


@pytest.mark.parametrize(
    ("agent", "relative_memory"),
    (
        ("codex", ".codex/AGENTS.md"),
        ("claude", ".claude/CLAUDE.md"),
    ),
)
def test_builtin_agent_memory_uses_post_create_copy_without_preboot_parent_change(
    tmp_path, agent, relative_memory
):
    plan, memory, guest_memory = _builtin_memory_plan(
        tmp_path, agent, relative_memory
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert f"{memory}:{guest_memory}" not in _argument_values(argv, "--copy-file")
    assert os.path.dirname(guest_memory) not in _argument_values(argv, "--mkdir")
    guest_parent = os.path.dirname(guest_memory)
    assert plan.builtin_agent_state_copy_argv("/usr/bin/msb") == (
        (
            (
                "/usr/bin/msb",
                "exec",
                "--no-tty",
                "--quiet",
                plan.sandbox_name,
                "--",
                "/bin/sh",
                "-c",
                f"mkdir -p {guest_parent}",
            ),
            (
                "/usr/bin/msb",
                "copy",
                "--quiet",
                str(memory),
                f"{plan.sandbox_name}:{guest_memory}",
            ),
            (
                "/usr/bin/msb",
                "exec",
                "--no-tty",
                "--quiet",
                "--user",
                "root",
                plan.sandbox_name,
                "--",
                "/bin/sh",
                "-c",
                f"chown -h --reference={guest_parent} -- {guest_memory}"
                f" && chmod u+rw -- {guest_memory}",
            ),
        ),
    )
    rendered = format_dry_run(plan, "/usr/bin/msb")
    assert f"COPY {memory} {guest_memory}" in rendered
    assert "# prepare-built-in-agent-state-directory" in rendered
    assert f"mkdir -p {guest_parent}" in rendered
    assert "# copy-built-in-agent-state-after-create" in rendered
    assert f"copy --quiet {memory} {plan.sandbox_name}:{guest_memory}" in rendered
    assert "--copy-file" not in rendered


@pytest.mark.parametrize(
    ("agent", "relative_memory"),
    (
        ("codex", ".codex/AGENTS.md"),
        ("claude", ".claude/CLAUDE.md"),
    ),
)
def test_builtin_agent_memory_is_copied_between_create_and_execute(
    tmp_path, agent, relative_memory
):
    plan, memory, guest_memory = _builtin_memory_plan(
        tmp_path, agent, relative_memory
    )
    runner = _MemoryCopyRunner(plan)
    progress = []

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        verbose=True,
        dependencies=MicrosandboxDependencies(run=runner),
    ).execute()

    copy_argv = (
        "/usr/bin/msb",
        "copy",
        "--quiet",
        str(memory),
        f"{plan.sandbox_name}:{guest_memory}",
    )
    assert outcome.exit_code == 0
    assert runner.calls.index(plan.create_argv("/usr/bin/msb")) < runner.calls.index(
        copy_argv
    ) < runner.calls.index(plan.exec_argv("/usr/bin/msb"))
    assert runner.copy_kwargs == {
        "env": {},
        "check": False,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "timeout": 30,
    }
    assert f"COPY {memory} {guest_memory}" in progress


def test_builtin_agent_memory_copy_failure_removes_created_sandbox(tmp_path):
    plan, _memory, _guest_memory = _builtin_memory_plan(
        tmp_path, "codex", ".codex/AGENTS.md"
    )
    runner = _MemoryCopyRunner(plan, copy_status=23)

    with pytest.raises(
        InfrastructureFailure,
        match="Could not copy built-in agent state into Microsandbox",
    ):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert runner.present is False
    assert (
        "/usr/bin/msb",
        "rm",
        "--force",
        "--quiet",
        plan.sandbox_name,
    ) in runner.calls
    assert plan.exec_argv("/usr/bin/msb") not in runner.calls


@pytest.mark.parametrize(
    ("agent", "relative_memory"),
    (
        ("codex", ".codex/AGENTS.md"),
        ("claude", ".claude/CLAUDE.md"),
    ),
)
def test_custom_builtin_overlay_state_copy_remains_preboot(
    tmp_path, agent, relative_memory
):
    source = tmp_path / "custom-memory"
    source.write_text("custom")
    destination = f"/home/agent/{relative_memory}"
    overlay = ResolvedTemplate(
        None,
        None,
        (TemplateCopy(str(source), destination, "file"),),
        "d" * 64,
    )
    template = overlay_builtin_template(agent, overlay)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    plan = MicrosandboxPlan.build(
        str(workspace),
        (agent,),
        agent=agent,
        template=template,
        cpus="1",
        memory="1G",
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert f"{source}:{destination}" in _argument_values(argv, "--copy-file")
    assert os.path.dirname(destination) in _argument_values(argv, "--mkdir")
    assert plan.builtin_agent_state_copy_argv("/usr/bin/msb") == ()


@pytest.mark.parametrize(
    ("agent", "state_directory"),
    (("codex", ".codex"), ("claude", ".claude")),
)
def test_non_auth_writable_agent_state_file_still_precreates_parent(
    tmp_path, agent, state_directory
):
    source = tmp_path / "settings.json"
    source.write_text("{}")
    template = builtin_template(agent)
    assert template is not None
    plan = MicrosandboxPlan.build(
        str(tmp_path),
        (agent,),
        agent=agent,
        template=template,
        cpus="1",
        memory="1G",
    )
    destination = f"/home/agent/{state_directory}/settings.json"
    projection = MicrosandboxProjection(
        str(source), destination, ProjectionMode.READ_WRITE, False
    )
    plan = replace(plan, projections=(*plan.projections, projection))

    argv = plan.create_argv("/usr/bin/msb")

    assert f"{source}:{destination}" in _argument_values(argv, "--mount-file")
    assert os.path.dirname(destination) in _argument_values(argv, "--mkdir")


def test_codex_oauth_auth_is_never_mounted_or_copied(tmp_path):
    host_home = tmp_path / "host-home"
    auth = _oauth_auth(host_home / ".codex" / "auth.json")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("codex")
    assert template is not None

    plan = MicrosandboxPlan.build(
        str(workspace),
        ("codex",),
        agent="codex",
        template=template,
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
    )
    argv = plan.create_argv("/usr/bin/msb")
    rendered = "\0".join(argv)

    assert str(auth) not in rendered
    assert "synthetic-access" not in rendered
    assert "synthetic-refresh" not in rendered
    assert "/home/agent/.codex/auth.json" not in _argument_values(
        argv, "--mount-file"
    )
    assert "/home/agent/.codex/auth.json" not in _argument_values(
        argv, "--copy-file"
    )
    assert _argument_values(argv, "--secret") == ()
    assert _argument_values(argv, "--secret-exact-header") == (
        "CODEX_OAUTH_ACCESS_TOKEN@chatgpt.com;"
        "header=Authorization;scheme=Bearer",
    )


def test_codex_direct_auth_opt_out_restores_live_host_projection(tmp_path):
    host_home = tmp_path / "host-home"
    auth = _oauth_auth(host_home / ".codex" / "auth.json")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("codex")
    assert template is not None

    brokered = MicrosandboxPlan.build(
        str(workspace),
        ("codex",),
        agent="codex",
        template=template,
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
    )
    direct = MicrosandboxPlan.build(
        str(workspace),
        ("codex",),
        agent="codex",
        template=template,
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
        disable_credential_isolation=True,
    )
    argv = direct.create_argv("/usr/bin/msb")
    guest_auth = "/home/agent/.codex/auth.json"

    assert f"{auth}:{guest_auth}" in _argument_values(argv, "--mount-file")
    assert os.path.dirname(guest_auth) not in _argument_values(argv, "--mkdir")
    assert direct.secrets == ()
    assert direct.secret_environment == ()
    assert direct.codex_credential_boundary is None
    assert direct.codex_auth_path is None
    assert direct.codex_account_id is None
    assert direct.template == template
    assert not any("sbx.codex-" in argument for argument in argv)
    assert direct.identity != brokered.identity
    assert direct.sandbox_name != brokered.sandbox_name


def test_claude_direct_auth_opt_out_restores_filtered_account_snapshot(tmp_path):
    host_home = tmp_path / "host-home"
    credentials = host_home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True)
    credentials.write_text("direct projection does not parse credentials")
    (host_home / ".claude.json").write_text(
        '{"hasCompletedOnboarding":true,'
        '"oauthAccount":{"accountUuid":"account-uuid",'
        '"emailAddress":"person@example.test",'
        '"organizationUuid":"org-uuid",'
        '"organizationName":"Example Org"}}'
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("claude")
    assert template is not None

    direct = MicrosandboxPlan.build(
        str(workspace),
        ("claude",),
        agent="claude",
        template=template,
        host_environment={
            "HOME": str(host_home),
            "OPENAI_API_KEY": "codex-only-key",
        },
        state_layout=StateLayout(str(tmp_path / "state")),
        cpus="1",
        memory="1G",
        disable_credential_isolation=True,
    )
    argv = direct.create_argv("/usr/bin/msb")
    guest_credentials = "/home/agent/.claude/.credentials.json"

    assert (
        f"{credentials}:{guest_credentials}"
        in _argument_values(argv, "--mount-file")
    )
    assert os.path.dirname(guest_credentials) not in _argument_values(
        argv, "--mkdir"
    )
    assert direct.secrets == ()
    assert direct.secret_environment == ()
    assert direct.claude_credential_boundary is None
    assert direct.claude_direct_credentials is True
    assert direct.claude_credentials_path is None
    assert direct.claude_profile_path is None
    assert direct.claude_account_snapshot is not None
    assert direct.claude_account_snapshot.document() == {
        "hasCompletedOnboarding": True,
        "oauthAccount": {
            "emailAddress": "person@example.test",
            "organizationUuid": "org-uuid",
            "organizationName": "Example Org",
        },
        "projects": {
            str(workspace): {
                "hasTrustDialogAccepted": True,
            },
        },
    }
    assert direct.template == template
    assert "sbx.claude-direct-credentials=true" in argv
    assert not any("sbx.claude-boundary" in argument for argument in argv)


@pytest.mark.parametrize(
    ("agent", "relative_auth", "guest_auth"),
    (
        ("codex", ".codex/auth.json", "/root/.codex/auth.json"),
        (
            "claude",
            ".claude/.credentials.json",
            "/root/.claude/.credentials.json",
        ),
    ),
)
def test_direct_auth_opt_out_supports_standalone_agent_template(
    tmp_path, agent, relative_auth, guest_auth
):
    host_home = tmp_path / "host-home"
    auth = host_home / relative_auth
    auth.parent.mkdir(parents=True)
    auth.write_text("standalone-template-credential")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template(agent)
    assert template is not None
    template = replace(
        template,
        path=f"/host/custom/{agent}",
        image=f"custom/{agent}:latest",
        builtin_agent=None,
        agent_fallback_run=None,
    )

    direct = MicrosandboxPlan.build(
        str(workspace),
        (agent,),
        agent=agent,
        template=template,
        host_environment={"HOME": str(host_home)},
        state_layout=StateLayout(str(tmp_path / "state")),
        disable_credential_isolation=True,
    )

    assert f"{auth}:{guest_auth}" in _argument_values(
        direct.create_argv("/usr/bin/msb"), "--mount-file"
    )
    assert direct.claude_account_snapshot is None


@pytest.mark.parametrize(
    ("agent", "template_agent"),
    (("codex", "claude"), ("claude", "codex")),
)
def test_direct_auth_opt_out_rejects_mismatched_builtin_agent(
    tmp_path, agent, template_agent
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template(template_agent)
    assert template is not None

    with pytest.raises(ValueError, match="provenance does not match agent"):
        MicrosandboxPlan.build(
            str(workspace),
            (agent,),
            agent=agent,
            template=template,
            host_environment={"HOME": str(tmp_path / "host-home")},
            disable_credential_isolation=True,
        )


@pytest.mark.parametrize(
    ("agent", "environment", "error"),
    (
        (
            "codex",
            {"OPENAI_API_KEY": "synthetic-api-key"},
            "cannot be used when OPENAI_API_KEY is set",
        ),
    ),
)
def test_codex_direct_auth_opt_out_rejects_inapplicable_modes(
    tmp_path, agent, environment, error
):
    host_home = tmp_path / "host-home"
    _oauth_auth(host_home / ".codex" / "auth.json")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template(agent)
    assert template is not None

    with pytest.raises(ValueError, match=error):
        MicrosandboxPlan.build(
            str(workspace),
            (agent,),
            agent=agent,
            template=template,
            host_environment={"HOME": str(host_home), **environment},
            disable_credential_isolation=True,
        )


@pytest.mark.parametrize("source", ("forwarded", "template"))
def test_codex_direct_auth_opt_out_rejects_effective_forwarded_api_key(
    tmp_path, source
):
    host_home = tmp_path / "host-home"
    auth = host_home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text("credential-secret-sentinel")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("codex")
    assert template is not None
    environment = (("OPENAI_API_KEY", "forwarded-api-key-sentinel"),)
    if source == "template":
        template = replace(template, environment=environment)
        environment = template.environment

    with pytest.raises(
        ValueError,
        match="cannot be used when OPENAI_API_KEY is set",
    ) as caught:
        MicrosandboxPlan.build(
            str(workspace),
            ("codex",),
            agent="codex",
            template=template,
            environment=environment,
            host_environment={"HOME": str(host_home)},
            disable_credential_isolation=True,
        )

    assert "forwarded-api-key-sentinel" not in str(caught.value)
    assert "credential-secret-sentinel" not in str(caught.value)


@pytest.mark.parametrize(
    ("command", "template_factory", "environment", "error"),
    (
        (
            ("claude",),
            lambda: builtin_template("claude"),
            {"ANTHROPIC_API_KEY": "synthetic-api-key"},
            "cannot be used when ANTHROPIC_API_KEY is set",
        ),
    ),
)
def test_claude_direct_auth_opt_out_rejects_inapplicable_modes(
    tmp_path, command, template_factory, environment, error
):
    host_home = tmp_path / "host-home"
    credentials = host_home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True)
    credentials.write_text("credential-secret-sentinel")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = template_factory()
    assert template is not None

    with pytest.raises(ValueError, match=error) as caught:
        MicrosandboxPlan.build(
            str(workspace),
            command,
            agent="claude",
            template=template,
            host_environment={"HOME": str(host_home), **environment},
            disable_credential_isolation=True,
        )

    assert "credential-secret-sentinel" not in str(caught.value)
    assert "synthetic-api-key" not in str(caught.value)


@pytest.mark.parametrize("source", ("forwarded", "template"))
def test_claude_direct_auth_opt_out_rejects_effective_forwarded_api_key(
    tmp_path, source
):
    host_home = tmp_path / "host-home"
    credentials = host_home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True)
    credentials.write_text("credential-secret-sentinel")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("claude")
    assert template is not None
    environment = (("ANTHROPIC_API_KEY", "forwarded-api-key-sentinel"),)
    if source == "template":
        template = replace(template, environment=environment)
        environment = template.environment

    with pytest.raises(
        ValueError,
        match="cannot be used when ANTHROPIC_API_KEY is set",
    ) as caught:
        MicrosandboxPlan.build(
            str(workspace),
            ("claude",),
            agent="claude",
            template=template,
            environment=environment,
            host_environment={"HOME": str(host_home)},
            disable_credential_isolation=True,
        )

    assert "forwarded-api-key-sentinel" not in str(caught.value)
    assert "credential-secret-sentinel" not in str(caught.value)


@pytest.mark.parametrize(
    ("environment", "error"),
    (
        ({}, "requires HOME"),
        ({"HOME": "/missing-host-home"}, r"requires host ~/.claude/.credentials.json"),
    ),
)
def test_claude_direct_auth_opt_out_requires_host_credentials(
    tmp_path, environment, error
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("claude")
    assert template is not None

    with pytest.raises(ValueError, match=error):
        MicrosandboxPlan.build(
            str(workspace),
            ("claude",),
            agent="claude",
            template=template,
            host_environment=environment,
            disable_credential_isolation=True,
        )


def test_codex_direct_auth_opt_out_requires_host_auth(tmp_path):
    host_home = tmp_path / "host-home"
    host_home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("codex")
    assert template is not None

    with pytest.raises(ValueError, match=r"requires host ~/.codex/auth.json"):
        MicrosandboxPlan.build(
            str(workspace),
            ("codex",),
            agent="codex",
            template=template,
            host_environment={"HOME": str(host_home)},
            disable_credential_isolation=True,
        )


def test_codex_api_key_precedence_never_reads_or_projects_host_auth(tmp_path):
    host_home = tmp_path / "host-home"
    auth = host_home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text("malformed-sentinel")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("codex")
    assert template is not None

    plan = MicrosandboxPlan.build(
        str(workspace),
        ("codex",),
        agent="codex",
        template=template,
        host_environment={
            "HOME": str(host_home),
            "OPENAI_API_KEY": "synthetic-api-key",
        },
    )
    rendered = "\0".join(plan.create_argv("/usr/bin/msb"))

    assert plan.secrets == (("OPENAI_API_KEY", "api.openai.com"),)
    assert str(auth) not in rendered
    assert "malformed-sentinel" not in rendered
    assert "synthetic-api-key" not in rendered


def test_other_read_write_file_mount_still_precreates_parent(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shared = tmp_path / "shared" / "settings.json"
    shared.parent.mkdir()
    shared.write_text("fixture")

    plan = MicrosandboxPlan.build(
        str(workspace),
        binds=(str(shared),),
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert str(shared.parent) in _argument_values(argv, "--mkdir")
    assert f"{shared}:{shared}" in _argument_values(argv, "--mount-file")


def test_builtin_claude_oauth_plan_filters_and_privately_copies_account_metadata(
    tmp_path, monkeypatch
):
    expected = {
        "hasCompletedOnboarding": True,
        "oauthAccount": {
            "emailAddress": "person@example.test",
            "organizationUuid": "org-uuid",
            "organizationName": "Example Org",
        },
        "projects": {
            str(tmp_path / "workspace"): {
                "hasTrustDialogAccepted": True,
            },
        },
    }
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                **expected["oauthAccount"],
                "accessToken": "nested-token-secret",
                "settings": {
                    "apiKey": "nested-api-key-secret",
                    "permissions": ["private"],
                },
            },
            "oauthToken": "top-level-secret",
            "projects": {
                "/host/private": {
                    "hasTrustDialogAccepted": False,
                    "history": ["private"],
                },
            },
            "settings": {"apiKey": "top-level-api-key-secret"},
        },
    )
    argv = plan.create_argv("/usr/bin/msb")
    assert _argument_values(argv, "--secret") == ()
    assert _argument_values(argv, "--secret-exact-header") == (
        "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
        "header=Authorization;scheme=Bearer",
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    source = snapshot.source
    os.makedirs(os.path.dirname(source), mode=0o700)
    os.chmod(tmp_path / "state", 0o700)
    with open(source, "w", encoding="utf-8") as stream:
        stream.write("stale")
    os.chmod(source, 0o600)
    sibling = os.path.join(os.path.dirname(source), "unrelated-sibling")
    with open(sibling, "wb") as stream:
        stream.write(b"keep sibling unchanged")
    os.chmod(sibling, 0o640)
    sibling_before = os.lstat(sibling)
    real_replace = os.replace
    replace_calls = []

    def observe_atomic_replace(temporary, destination):
        replace_calls.append((temporary, destination))
        if destination != source:
            real_replace(temporary, destination)
            return
        assert destination == source
        assert temporary != source
        with open(source, encoding="utf-8") as stream:
            assert stream.read() == "stale"
        with open(temporary, encoding="utf-8") as stream:
            assert json.load(stream) == expected
        assert stat.S_IMODE(os.stat(temporary).st_mode) == 0o600
        real_replace(temporary, destination)

    monkeypatch.setattr(
        "libresbx.microsandbox_backend.os.replace", observe_atomic_replace
    )
    runner = _SnapshotRunner(plan)

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    ).execute()

    argv = next(call for call in runner.calls if call[1] == "create")
    copy_values = _argument_values(argv, "--copy-file")
    account_copy = next(call for call in runner.calls if call[1] == "copy")
    assert outcome.exit_code == 0
    assert runner.snapshot_document == expected
    assert runner.snapshot_mode == 0o600
    assert runner.parent_mode == 0o700
    assert runner.snapshot_present_during_copy is True
    assert runner.copy_kwargs is not None
    assert "capture_output" not in runner.copy_kwargs
    assert runner.copy_kwargs.get("stdin") is subprocess.DEVNULL
    assert runner.copy_kwargs.get("stdout") is subprocess.DEVNULL
    assert runner.copy_kwargs.get("stderr") is subprocess.DEVNULL
    assert runner.copy_kwargs.get("timeout") == 30
    assert sum(destination == source for _temporary, destination in replace_calls) == 1
    assert f"{source}:/home/agent/.claude.json" not in copy_values
    assert all(source not in argument for argument in argv)
    assert account_copy == (
        "/usr/bin/msb",
        "copy",
        "--quiet",
        source,
        f"{plan.sandbox_name}:/home/agent/.claude.json",
    )
    operations = [call[1] for call in runner.calls]
    assert operations.index("create") < operations.index("copy")
    assert operations.index("copy") < operations.index("exec")
    original = tmp_path / "host-home" / ".claude.json"
    assert all(str(original) not in argument for argument in argv)
    assert f"{source}:/home/agent/.claude.json" not in _argument_values(
        argv, "--mount-file"
    )
    assert not os.path.exists(source)
    for representation in (repr(snapshot), repr(plan)):
        assert source not in representation
        assert str(original) not in representation
        assert all(
            value not in representation
            for value in expected["oauthAccount"].values()
        )
    sibling_after = os.lstat(sibling)
    with open(sibling, "rb") as stream:
        assert stream.read() == b"keep sibling unchanged"
    assert (
        stat.S_IMODE(sibling_after.st_mode),
        sibling_after.st_mtime_ns,
        sibling_after.st_ctime_ns,
    ) == (
        stat.S_IMODE(sibling_before.st_mode),
        sibling_before.st_mtime_ns,
        sibling_before.st_ctime_ns,
    )


def test_named_builtin_claude_overlay_receives_filtered_account_snapshot(tmp_path):
    overlay_path = tmp_path / "named-claude-template"
    overlay_path.write_text("ENV TEAM_CLAUDE=true\n")
    overlay = ResolvedTemplate(
        str(overlay_path),
        None,
        (),
        "d" * 64,
        environment=(("TEAM_CLAUDE", "true"),),
    )
    template = overlay_builtin_template("claude", overlay)
    account = {
        "hasCompletedOnboarding": True,
        "oauthAccount": {
            "emailAddress": "person@example.test",
            "organizationUuid": "org-uuid",
            "organizationName": "Example Org",
            "accessToken": "must-not-cross",
        },
        "projects": {"/private/host/project": {"history": ["must-not-cross"]}},
    }

    plan = _claude_plan(
        tmp_path,
        account,
        template=template,
        template_selector="claude",
    )

    assert plan.template is not None
    assert plan.template.builtin_agent == "claude"
    assert plan.template.path == str(overlay_path)
    assert plan.claude_account_snapshot is not None
    assert plan.claude_account_snapshot.document() == {
        "hasCompletedOnboarding": True,
        "oauthAccount": {
            "emailAddress": "person@example.test",
            "organizationUuid": "org-uuid",
            "organizationName": "Example Org",
        },
        "projects": {
            str(tmp_path / "workspace"): {
                "hasTrustDialogAccepted": True,
            },
        },
    }


@pytest.mark.parametrize(
    "disable_credential_isolation",
    (False, True),
    ids=("brokered", "direct"),
)
def test_builtin_claude_subscription_forwards_only_allowlisted_theme(
    tmp_path, disable_credential_isolation
):
    template = builtin_template("claude")
    assert template is not None
    assert template.command is not None
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            },
        },
        settings={
            "theme": "dark-ansi",
            "apiKey": "must-not-cross",
            "permissions": {"allow": ["must-not-cross"]},
        },
        template=template,
        command=(*template.command, "-p", "fixture prompt"),
        disable_credential_isolation=disable_credential_isolation,
    )

    settings_index = plan.command.index("--settings") + 1
    assert json.loads(plan.command[settings_index]) == {
        "skipDangerousModePermissionPrompt": True,
        "theme": "dark-ansi",
    }
    assert plan.command[-2:] == ("-p", "fixture prompt")
    assert "must-not-cross" not in "\0".join(plan.command)


def test_standalone_claude_template_excludes_complete_host_snapshot(tmp_path):
    template = builtin_template("claude")
    assert template is not None
    template = replace(
        template,
        path="/host/custom/claude",
        image="custom/claude:latest",
        builtin_agent=None,
        agent_fallback_run=None,
    )

    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            },
        },
        template=template,
        template_selector="claude",
    )

    assert plan.claude_account_snapshot is None
    assert "/home/agent/.claude.json" not in "\0".join(
        plan.create_argv("/usr/bin/msb")
    )


@pytest.mark.parametrize(
    "settings",
    (
        {},
        {"theme": "private-custom-theme"},
        {"theme": True},
        {"theme": ["dark"]},
    ),
    ids=("missing", "unknown", "boolean", "array"),
)
def test_invalid_or_missing_claude_theme_is_not_forwarded(tmp_path, settings):
    template = builtin_template("claude")
    assert template is not None
    assert template.command is not None

    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            },
        },
        settings=settings,
        template=template,
        command=template.command,
    )

    assert plan.command == template.command


def test_claude_snapshot_fresh_parent_is_created_private(tmp_path):
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            }
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    parent = os.path.dirname(snapshot.source)
    assert not os.path.exists(parent)
    runner = _SnapshotRunner(plan)

    MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    ).execute()

    assert runner.parent_mode == 0o700
    assert stat.S_IMODE(os.stat(parent).st_mode) == 0o700
    assert not os.path.exists(snapshot.source)


@pytest.mark.parametrize(
    "account",
    (
        None,
        "not-an-object",
        {},
        {"hasCompletedOnboarding": True, "oauthAccount": None},
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {"emailAddress": "person@example.test"},
        },
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "",
                "organizationName": "Example Org",
            }
        },
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": 42,
                "organizationName": "Example Org",
            }
        },
    ),
)
def test_missing_or_incomplete_claude_identity_fails_closed(
    tmp_path, account
):
    with pytest.raises((OSError, ValueError)) as caught:
        _claude_plan(tmp_path, account)

    assert "fixture-oauth-token" not in str(caught.value)
    assert "fixture-refresh-token" not in str(caught.value)


@pytest.mark.parametrize(
    "profile",
    (
        {
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            }
        },
        {
            "hasCompletedOnboarding": False,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            },
        },
        {
            "hasCompletedOnboarding": 1,
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            },
        },
        {
            "hasCompletedOnboarding": "true",
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "org-uuid",
                "organizationName": "Example Org",
            },
        },
    ),
    ids=("missing", "false", "integer", "string"),
)
def test_claude_onboarding_marker_must_be_exact_boolean_true(
    tmp_path, profile
):
    plan = _claude_plan(tmp_path, profile)
    rendered = plan.create_argv("/usr/bin/msb")

    assert plan.claude_account_snapshot is None
    assert "/home/agent/.claude/.credentials.json" not in " ".join(rendered)
    assert "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com" in " ".join(rendered)
    assert "/home/agent/.claude.json" not in " ".join(rendered)


@pytest.mark.parametrize(
    "profile_bytes", (b"{not valid json", b'{"oauthAccount":"\xff"}')
)
def test_malformed_claude_profile_fails_closed(
    tmp_path, profile_bytes
):
    with pytest.raises(ValueError) as caught:
        _claude_plan(tmp_path, None, profile_bytes=profile_bytes)

    assert "fixture-oauth-token" not in str(caught.value)
    assert "fixture-refresh-token" not in str(caught.value)


def test_claude_account_snapshot_dry_run_is_redacted_and_write_free(tmp_path):
    values = ("person@example.test", "org-secret-uuid", "Sensitive Org")
    account = {
        "hasCompletedOnboarding": True,
        "oauthAccount": dict(
            zip(
                (
                    "emailAddress",
                    "organizationUuid",
                    "organizationName",
                ),
                values,
                strict=True,
            )
        )
    }
    state = tmp_path / "state"
    snapshot_parent = state / "claude-account-snapshots"
    snapshot_parent.mkdir(parents=True)
    state.chmod(0o700)
    snapshot_parent.chmod(0o700)
    sentinel = snapshot_parent / "preexisting-state"
    sentinel.write_bytes(b"state must not change")
    sentinel.chmod(0o640)
    before = _tree_inventory(state)

    plan = _claude_plan(tmp_path, account)
    equivalent = _claude_plan(tmp_path, account)

    rendered = format_dry_run(plan, "/usr/bin/msb")
    after = _tree_inventory(state)

    assert plan.identity == equivalent.identity
    assert plan.claude_account_snapshot is not None
    assert equivalent.claude_account_snapshot is not None
    assert (
        plan.claude_account_snapshot.source
        != equivalent.claude_account_snapshot.source
    )
    assert "# copy-account-metadata-after-create" in rendered
    assert "copy --quiet '<private-claude-account-snapshot>'" in rendered
    assert "--copy-file" not in rendered
    assert "/home/agent/.claude.json" in rendered
    assert plan.claude_account_snapshot.source not in rendered
    assert all(value not in rendered for value in values)
    assert after == before


def test_claude_api_key_and_non_claude_plans_exclude_account_snapshot(tmp_path):
    account = {
        "hasCompletedOnboarding": True,
        "oauthAccount": {
            "emailAddress": "person@example.test",
            "organizationUuid": "org-uuid",
            "organizationName": "Example Org",
        }
    }
    api_key = _claude_plan(
        tmp_path / "api-key",
        account,
        environment={"ANTHROPIC_API_KEY": "fixture-api-key"},
    )

    codex_root = tmp_path / "codex"
    codex_home = codex_root / "host-home"
    codex_home.mkdir(parents=True)
    (codex_home / ".claude.json").write_text(json.dumps(account))
    workspace = codex_root / "workspace"
    workspace.mkdir()
    codex_template = builtin_template("codex")
    assert codex_template is not None
    codex = MicrosandboxPlan.build(
        str(workspace),
        ("codex",),
        agent="codex",
        template=codex_template,
        host_environment={"HOME": str(codex_home)},
        state_layout=StateLayout(str(codex_root / "state")),
    )

    assert api_key.claude_account_snapshot is None
    assert api_key.secrets == (("ANTHROPIC_API_KEY", "api.anthropic.com"),)
    assert api_key.claude_credential_boundary is None
    assert api_key.claude_direct_credentials is False
    assert not any(
        argument.startswith("sbx.claude-")
        for argument in api_key.create_argv("/usr/bin/msb")
    )
    assert "/home/agent/.claude/.credentials.json" not in " ".join(
        api_key.create_argv("/usr/bin/msb")
    )
    assert codex.claude_account_snapshot is None
    assert "/home/agent/.claude.json" not in " ".join(
        codex.create_argv("/usr/bin/msb")
    )


def test_forwarded_claude_api_key_preserves_unbounded_environment_mode(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("claude")
    assert template is not None

    plan = MicrosandboxPlan.build(
        str(workspace),
        ("claude",),
        agent="claude",
        template=template,
        environment=(("ANTHROPIC_API_KEY", "forwarded-api-key-sentinel"),),
        host_environment={},
    )

    assert plan.claude_credential_boundary is None
    assert plan.claude_direct_credentials is False
    assert plan.claude_credentials_path is None
    assert plan.secret_environment == ()
    assert dict(plan.environment)["ANTHROPIC_API_KEY"] == (
        "forwarded-api-key-sentinel"
    )
    assert not any(
        argument.startswith("sbx.claude-")
        for argument in plan.create_argv("/usr/bin/msb")
    )


def test_claude_snapshot_is_cleaned_after_create_failure(tmp_path):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    parent = os.path.dirname(snapshot.source)
    os.makedirs(parent, mode=0o700)
    os.chmod(tmp_path / "state", 0o700)
    sibling = os.path.join(parent, "unrelated-sibling")
    with open(sibling, "wb") as stream:
        stream.write(b"keep sibling unchanged")
    os.chmod(sibling, 0o640)
    sibling_before = os.lstat(sibling)
    runner = _SnapshotRunner(plan, create_status=17)

    with pytest.raises(InfrastructureFailure) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert not os.path.exists(snapshot.source)
    sibling_after = os.lstat(sibling)
    with open(sibling, "rb") as stream:
        assert stream.read() == b"keep sibling unchanged"
    assert (
        stat.S_IMODE(sibling_after.st_mode),
        sibling_after.st_mtime_ns,
        sibling_after.st_ctime_ns,
    ) == (
        stat.S_IMODE(sibling_before.st_mode),
        sibling_before.st_mtime_ns,
        sibling_before.st_ctime_ns,
    )
    assert all(value not in caught.value.message for value in values)
    assert all(call[1] != "copy" for call in runner.calls)


def test_claude_snapshot_copy_failure_is_sanitized_and_removes_sandbox(
    tmp_path,
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    runner = _SnapshotRunner(plan, copy_status=23)

    with pytest.raises(
        InfrastructureFailure,
        match="Could not copy private Claude account snapshot into Microsandbox",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    operations = [call[1] for call in runner.calls]
    assert operations.index("create") < operations.index("copy")
    assert operations.index("copy") < operations.index("rm")
    assert "exec" not in operations
    assert runner.present is False
    assert not os.path.exists(snapshot.source)
    assert all(value not in caught.value.message for value in values)
    assert "fixture-oauth-token" not in caught.value.message
    assert "guest identity" not in caught.value.message
    rm_calls = [call for call in runner.calls if call[1] == "rm"]
    assert len(rm_calls) == 1
    assert rm_calls[0][-1] == plan.sandbox_name
    assert runner.copy_kwargs is not None
    assert "capture_output" not in runner.copy_kwargs
    assert runner.copy_kwargs["stdout"] is subprocess.DEVNULL
    assert runner.copy_kwargs["stderr"] is subprocess.DEVNULL
    assert runner.copy_kwargs["timeout"] == 30


@pytest.mark.parametrize(
    "copy_error",
    (
        subprocess.TimeoutExpired(
            ("msb", "copy"),
            30,
            output=b"person@example.test",
            stderr=b"fixture-oauth-token",
        ),
        OSError("spawn exposed person@example.test"),
        ValueError("spawn exposed Example Org"),
    ),
    ids=("timeout", "os-spawn-error", "invalid-spawn-arguments"),
)
def test_claude_snapshot_copy_exception_is_sanitized_and_cleans_owned_state(
    tmp_path, copy_error
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    runner = _SnapshotRunner(plan, copy_error=copy_error)

    with pytest.raises(
        InfrastructureFailure,
        match="Could not copy private Claude account snapshot into Microsandbox",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    operations = [call[1] for call in runner.calls]
    assert operations.index("create") < operations.index("copy")
    assert operations.index("copy") < operations.index("rm")
    assert "exec" not in operations
    assert runner.present is False
    assert not os.path.exists(snapshot.source)
    assert all(value not in caught.value.message for value in values)
    assert "fixture-oauth-token" not in caught.value.message
    rm_calls = [call for call in runner.calls if call[1] == "rm"]
    assert len(rm_calls) == 1
    assert rm_calls[0][-1] == plan.sandbox_name


def test_claude_snapshot_copy_and_removal_failure_reports_sanitized_cleanup(
    tmp_path,
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    runner = _SnapshotRunner(plan, copy_status=23, rm_status=29)

    with pytest.raises(InfrastructureFailure) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert "Could not copy private Claude account snapshot" in caught.value.message
    assert "Cleanup also failed:" in caught.value.message
    assert all(value not in caught.value.message for value in values)
    assert "fixture-oauth-token" not in caught.value.message
    assert "guest identity" not in caught.value.message
    assert not os.path.exists(snapshot.source)
    assert all(call[1] != "exec" for call in runner.calls)


def test_claude_snapshot_serialization_failure_is_sanitized(
    tmp_path, monkeypatch
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    runner = _SnapshotRunner(plan)

    def fail_serialization(*_args, **_kwargs):
        raise TypeError("serialization included person@example.test")

    monkeypatch.setattr(
        "libresbx.microsandbox_backend.json.dumps", fail_serialization
    )
    with pytest.raises(
        InfrastructureFailure,
        match="Could not materialize private Claude account snapshot",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert all(value not in caught.value.message for value in values)
    assert all(call[1] != "create" for call in runner.calls)
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    assert not os.path.exists(snapshot.source)
    parent = os.path.dirname(snapshot.source)
    assert not os.path.exists(parent) or not list(os.scandir(parent))


@pytest.mark.parametrize(
    ("target", "operation"),
    (
        ("tempfile.mkstemp", "mkstemp"),
        ("os.fchmod", "fchmod"),
        ("os.replace", "replace"),
    ),
)
def test_claude_snapshot_materialization_failures_are_sanitized_and_clean(
    tmp_path, monkeypatch, target, operation
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    runner = _SnapshotRunner(plan)

    def fail_operation(*_args, **_kwargs):
        raise OSError(f"{operation} exposed {snapshot.source} {values[0]}")

    monkeypatch.setattr(
        f"libresbx.microsandbox_backend.{target}", fail_operation
    )
    with pytest.raises(
        InfrastructureFailure,
        match="Could not materialize private Claude account snapshot",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert all(value not in caught.value.message for value in values)
    assert snapshot.source not in caught.value.message
    assert all(call[1] != "create" for call in runner.calls)
    assert not os.path.exists(snapshot.source)
    parent = os.path.dirname(snapshot.source)
    assert os.path.isdir(parent)
    assert not list(os.scandir(parent))


def test_claude_snapshot_staging_cleanup_failure_is_sanitized(
    tmp_path, monkeypatch
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    runner = _SnapshotRunner(plan)
    real_unlink = os.unlink
    staging = None

    def fail_replace(temporary, _destination):
        nonlocal staging
        staging = temporary
        raise OSError(f"replace exposed {temporary} {values[0]}")

    def fail_staging_cleanup(path, *args, **kwargs):
        if path == staging:
            raise PermissionError(f"unlink exposed {path} {values[1]}")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(
        "libresbx.microsandbox_backend.os.replace", fail_replace
    )
    monkeypatch.setattr(
        "libresbx.microsandbox_backend.os.unlink", fail_staging_cleanup
    )
    with pytest.raises(
        InfrastructureFailure,
        match="Could not remove private Claude account snapshot staging file",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert staging is not None
    assert all(value not in caught.value.message for value in values)
    assert staging not in caught.value.message
    assert snapshot.source not in caught.value.message
    assert all(call[1] != "create" for call in runner.calls)
    assert not os.path.exists(snapshot.source)
    assert os.path.exists(staging)
    real_unlink(staging)


def test_claude_snapshot_permission_failure_is_sanitized(tmp_path):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    os.makedirs(os.path.dirname(snapshot.source), mode=0o755)
    os.chmod(tmp_path / "state", 0o700)
    os.chmod(os.path.dirname(snapshot.source), 0o755)
    runner = _SnapshotRunner(plan)

    with pytest.raises(
        InfrastructureFailure,
        match="Could not materialize private Claude account snapshot",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert all(value not in caught.value.message for value in values)
    assert all(call[1] != "create" for call in runner.calls)


def test_claude_snapshot_cleanup_failure_is_sanitized(
    tmp_path, monkeypatch
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {
            "hasCompletedOnboarding": True,
            "oauthAccount": dict(zip(
                ("emailAddress", "organizationUuid", "organizationName"),
                values,
                strict=True,
            )),
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    runner = _SnapshotRunner(plan)
    real_unlink = os.unlink

    def deny_snapshot_cleanup(path, *args, **kwargs):
        if path == snapshot.source:
            raise PermissionError("cleanup included person@example.test")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(
        "libresbx.microsandbox_backend.os.unlink", deny_snapshot_cleanup
    )
    with pytest.raises(
        InfrastructureFailure,
        match="Could not remove private Claude account snapshot",
    ) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert all(value not in caught.value.message for value in values)
    assert any(call[1] == "create" for call in runner.calls)
    assert any(call[1] == "rm" for call in runner.calls)
