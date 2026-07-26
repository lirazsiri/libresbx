"""Focused regression coverage for built-in agent authentication mounts."""

import json
import os
import stat
import subprocess

import pytest

from libresbx.environment_templates import BUILTIN_TEMPLATE_IMAGES, builtin_template
from libresbx.errors import InfrastructureFailure
from libresbx.git_return import StateLayout
from libresbx.microsandbox_backend import (
    MicrosandboxDependencies,
    MicrosandboxPlan,
    MicrosandboxSession,
    format_dry_run,
)


def _argument_values(argv, option):
    return tuple(
        argv[index + 1]
        for index, argument in enumerate(argv[:-1])
        if argument == option
    )


def _claude_plan(tmp_path, account, *, environment=None):
    host_home = tmp_path / "host-home"
    credentials = host_home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text("fixture-oauth-token")
    if account is not None:
        (host_home / ".claude.json").write_text(json.dumps(account))
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    values = {"HOME": str(host_home)}
    values.update(environment or {})
    template = builtin_template("claude")
    assert template is not None
    return MicrosandboxPlan.build(
        str(workspace),
        ("claude",),
        agent="claude",
        template=template,
        host_environment=values,
        state_layout=StateLayout(str(tmp_path / "state")),
        cpus="1",
        memory="1G",
    )


class _SnapshotRunner:
    def __init__(self, plan, *, create_status=0):
        self.plan = plan
        self.create_status = create_status
        self.snapshot_document = None
        self.snapshot_mode = None
        self.parent_mode = None
        self.calls = []
        self.present = False

    def __call__(self, argv, **_kwargs):
        argv = tuple(argv)
        self.calls.append(argv)
        operation = argv[1]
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


@pytest.mark.parametrize(
    ("agent", "relative_auth"),
    (
        ("codex", ".codex/auth.json"),
        ("claude", ".claude/.credentials.json"),
    ),
)
def test_builtin_agent_auth_mount_does_not_precreate_owned_parent(
    tmp_path, agent, relative_auth
):
    host_home = tmp_path / "host-home"
    auth = host_home / relative_auth
    auth.parent.mkdir(parents=True)
    auth.write_text("fixture-token")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    plan = MicrosandboxPlan.build(
        str(workspace),
        (agent,),
        agent=agent,
        image=BUILTIN_TEMPLATE_IMAGES[agent],
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
    )
    argv = plan.create_argv("/usr/bin/msb")
    guest_auth = f"/home/agent/{relative_auth}"

    assert f"{auth}:{guest_auth}" in _argument_values(argv, "--mount-file")
    assert os.path.dirname(guest_auth) not in _argument_values(argv, "--mkdir")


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
    tmp_path,
):
    expected = {
        "oauthAccount": {
            "emailAddress": "person@example.test",
            "organizationUuid": "org-uuid",
            "organizationName": "Example Org",
        }
    }
    plan = _claude_plan(
        tmp_path,
        {
            **expected,
            "oauthToken": "top-level-secret",
            "projects": {"private": True},
        },
    )
    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    source = snapshot.source
    os.makedirs(os.path.dirname(source), mode=0o700)
    os.chmod(tmp_path / "state", 0o700)
    with open(source, "w", encoding="utf-8") as stream:
        stream.write("stale")
    os.chmod(source, 0o600)
    runner = _SnapshotRunner(plan)

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    ).execute()

    argv = next(call for call in runner.calls if call[1] == "create")
    copy_values = _argument_values(argv, "--copy-file")
    assert outcome.exit_code == 0
    assert runner.snapshot_document == expected
    assert runner.snapshot_mode == 0o600
    assert runner.parent_mode == 0o700
    assert f"{source}:/home/agent/.claude.json" in copy_values
    original = tmp_path / "host-home" / ".claude.json"
    assert f"{original}:/home/agent/.claude.json" not in copy_values
    assert f"{source}:/home/agent/.claude.json" not in _argument_values(
        argv, "--mount-file"
    )
    assert not os.path.exists(source)


@pytest.mark.parametrize(
    "account",
    (
        None,
        "not-an-object",
        {},
        {"oauthAccount": None},
        {"oauthAccount": {"emailAddress": "person@example.test"}},
        {
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": "",
                "organizationName": "Example Org",
            }
        },
        {
            "oauthAccount": {
                "emailAddress": "person@example.test",
                "organizationUuid": 42,
                "organizationName": "Example Org",
            }
        },
    ),
)
def test_missing_or_incomplete_claude_metadata_keeps_credential_only_plan(
    tmp_path, account
):
    plan = _claude_plan(tmp_path, account)
    rendered = plan.create_argv("/usr/bin/msb")

    assert plan.claude_account_snapshot is None
    assert "/home/agent/.claude/.credentials.json" in " ".join(rendered)
    assert "/home/agent/.claude.json" not in " ".join(rendered)


def test_claude_account_snapshot_dry_run_is_redacted_and_write_free(tmp_path):
    values = ("person@example.test", "org-secret-uuid", "Sensitive Org")
    account = {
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
    plan = _claude_plan(tmp_path, account)
    equivalent = _claude_plan(tmp_path, account)

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert plan.identity == equivalent.identity
    assert plan.claude_account_snapshot is not None
    assert equivalent.claude_account_snapshot is not None
    assert (
        plan.claude_account_snapshot.source
        != equivalent.claude_account_snapshot.source
    )
    assert "--copy-file" in rendered
    assert "/home/agent/.claude.json" in rendered
    assert all(value not in rendered for value in values)
    assert not (tmp_path / "state").exists()


def test_claude_api_key_and_non_claude_plans_exclude_account_snapshot(tmp_path):
    account = {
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
    auth = codex_home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text("fixture-token")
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
    assert "/home/agent/.claude/.credentials.json" not in " ".join(
        api_key.create_argv("/usr/bin/msb")
    )
    assert codex.claude_account_snapshot is None
    assert "/home/agent/.claude.json" not in " ".join(
        codex.create_argv("/usr/bin/msb")
    )


def test_claude_snapshot_is_cleaned_after_create_failure(tmp_path):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {"oauthAccount": dict(zip(
            ("emailAddress", "organizationUuid", "organizationName"),
            values,
            strict=True,
        ))},
    )
    runner = _SnapshotRunner(plan, create_status=17)

    with pytest.raises(InfrastructureFailure) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    snapshot = plan.claude_account_snapshot
    assert snapshot is not None
    assert not os.path.exists(snapshot.source)
    assert all(value not in caught.value.message for value in values)


def test_claude_snapshot_serialization_failure_is_sanitized(
    tmp_path, monkeypatch
):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {"oauthAccount": dict(zip(
            ("emailAddress", "organizationUuid", "organizationName"),
            values,
            strict=True,
        ))},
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


def test_claude_snapshot_permission_failure_is_sanitized(tmp_path):
    values = ("person@example.test", "org-uuid", "Example Org")
    plan = _claude_plan(
        tmp_path,
        {"oauthAccount": dict(zip(
            ("emailAddress", "organizationUuid", "organizationName"),
            values,
            strict=True,
        ))},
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
        {"oauthAccount": dict(zip(
            ("emailAddress", "organizationUuid", "organizationName"),
            values,
            strict=True,
        ))},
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
