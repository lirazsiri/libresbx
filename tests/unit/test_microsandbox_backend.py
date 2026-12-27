"""Pure and fake-process coverage for the Microsandbox adapter."""

import base64
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from libresbx import microsandbox_backend, vnc
from libresbx.codex_credentials import (
    CodexCredentialDependencies,
)
from libresbx.claude_credentials import ClaudeCredentialDependencies
from libresbx.environment_templates import (
    ResolvedTemplate,
    TemplateCopy,
    TemplateRun,
    builtin_template,
)
from libresbx.errors import InfrastructureFailure
from libresbx.git_return import (
    acquire_removal_admission,
    acquire_workload_lease,
    create_generation,
    DirectSyncResult,
    DirtyState,
    generation_sync_lock,
    GitSyncFailure,
    InboundSyncResult,
    initialize_state_layout,
    RemoteTrackingPrefix,
    StateLayout,
    SessionHostContext,
    WorkspaceMode,
    plan_workspace,
    removal_is_pending,
    try_acquire_workload_exclusive,
)
from libresbx.host_agents import (
    BoundedOutputExceeded,
    HostAgentPayload,
    HostAgentVersion,
    VERSION_OUTPUT_LIMIT,
)
from libresbx.host_paste import HostPasteDependencies, HostPasteResult
from libresbx.local_sessions import LocalDtachSessionProvider
from libresbx.microsandbox_backend import (
    DockerLabelOutcome,
    DockerInitSource,
    DockerMode,
    DockerState,
    _InventoryRecord,
    _inventory_display_status,
    MicrosandboxDependencies,
    MicrosandboxInventoryHooks,
    MicrosandboxInvocationFacts,
    MicrosandboxLifecycleHooks,
    MicrosandboxLifecycleSyncFailure,
    MicrosandboxPlan,
    ResolvedMicrosandboxImage,
    MicrosandboxSession,
    MicrosandboxSyncOutcome,
    SyncBlockedReason,
    SyncDirectionState,
    SyncRuntimeState,
    coordinate_managed_workload,
    MicrosandboxWorkspaceHooks,
    default_image,
    discover_microsandbox,
    execute_provider_command,
    format_dry_run,
    fresh_microsandbox_plan,
    admit_microsandbox_sync_hook_driver,
    recorded_agent_kind,
    render_microsandbox_sync_failure,
    replace_microsandbox_for_refresh,
    resolve_host_git_identity,
    resolve_microsandbox_image,
    select_microsandbox_plan,
    reconcile_detachable_sessions,
    _guest_sync_operations,
    _run_with_bounded_output,
)
from libresbx.models import CommandOutcome, ProjectionMode, SyncHooksOutcome
from test_host_agents import _dependencies, _elf
from libresbx.sbx_compat import ListOutput
from libresbx.sessions import (
    ReconciliationItem,
    ReconciliationResult,
    ReconciliationState,
    SandboxRecord,
    SandboxResolutionError,
    SandboxResolutionReason,
    SessionApplication,
    SessionAttachResult,
    SessionAttachment,
    SessionExit,
    SessionId,
    SessionInventory,
    SessionLiveness,
    SessionRecord,
    SessionUncertainty,
    SessionUncertaintyReason,
    TerminalSpec,
    TerminalConnectionOutcome,
)


def _empty_sync_result() -> DirectSyncResult:
    return DirectSyncResult(RemoteTrackingPrefix("sbx"), (), (), "0" * 64)


def _unused_workload_hooks():
    return {
        "acquire_workload": lambda _name: object(),
        "acquire_removal_admission": lambda _name: object(),
        "try_acquire_workload_exclusive": lambda _name: object(),
        "acquire_workload_exclusive": lambda _name: object(),
        "removal_is_pending": lambda _name: False,
        "release_lock": lambda _token: None,
    }


def _plan(tmp_path, command=("python3", "-V"), **kwargs):
    return MicrosandboxPlan.build(
        str(tmp_path),
        command,
        **kwargs,
    )


def _supported_microsandbox_version(argv):
    if tuple(argv)[1:] != ("--version",):
        return None
    return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")


def test_host_git_identity_uses_repo_override_and_global_non_repo_fallback(
    tmp_path,
):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    subprocess.run(
        ("git", "config", "--file", str(home / ".gitconfig"), "user.name", "Global"),
        check=True,
    )
    subprocess.run(
        (
            "git",
            "config",
            "--file",
            str(home / ".gitconfig"),
            "user.email",
            "global@example.invalid",
        ),
        check=True,
    )
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(("git", "-C", str(project), "init", "-q"), check=True)
    subprocess.run(
        ("git", "-C", str(project), "config", "user.name", "Repository"),
        check=True,
    )
    subprocess.run(
        (
            "git",
            "-C",
            str(project),
            "config",
            "user.email",
            "repository@example.invalid",
        ),
        check=True,
    )
    environment = {
        "HOME": str(home),
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    assert resolve_host_git_identity(
        str(project), environment=environment
    ) == (
        ("user.name", "Repository"),
        ("user.email", "repository@example.invalid"),
    )
    assert resolve_host_git_identity(
        str(tmp_path), environment=environment
    ) == (
        ("user.name", "Global"),
        ("user.email", "global@example.invalid"),
    )


def _template(
    path,
    *copies,
    image=None,
    digest="1" * 64,
    runs=(),
    environment=(),
    entrypoint=None,
    command=None,
    init=None,
):
    return ResolvedTemplate(
        str(path),
        image,
        tuple(copies),
        digest,
        tuple(runs),
        tuple(environment),
        entrypoint,
        command,
        init=init,
    )


def _selection_dependencies(records, labels_by_name):
    def run(argv, **kwargs):
        argv = tuple(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1] == "inspect":
            name = argv[-1]
            document = {
                "status": "Running",
                "active_config": {"labels": labels_by_name[name]},
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        raise AssertionError(argv)

    return MicrosandboxDependencies(run=run)


def _managed_labels(plan, *, identity, host_cwd=None, guest_cwd=None):
    return {
        "sbx.managed": "true",
        "sbx.identity": identity,
        "sbx.host-cwd": host_cwd or plan.host_cwd,
        "sbx.cwd": guest_cwd or plan.cwd,
    }


def _write_selection_state(plan, *, creation_label=None, completed=True):
    assert plan.state_root is not None
    initialize_state_layout(StateLayout(plan.state_root))
    directory = Path(plan.state_root) / "selections"
    directory.mkdir(mode=0o700, exist_ok=True)
    revision = plan.preparation_revision
    assert revision is not None
    document = {
        "schema": 2,
        "reuse_identity": plan.reuse_identity,
        "sandbox_name": plan.sandbox_name,
        "completed_preparation": (
            {
                "identity": plan.identity,
                "creation_label": creation_label,
                "preparation_revision": revision,
            }
            if completed
            else None
        ),
    }
    path = directory / f"{plan.reuse_identity}.json"
    path.write_text(json.dumps(document))
    return path


def _payload(agent, source="/host/agent", fingerprint="f" * 64, directory=False):
    guest = (
        "/opt/libresbx/host-tools/codex"
        if directory
        else "/opt/libresbx/host-tools/codex/bin/codex"
        if agent == "codex"
        else "/opt/libresbx/host-tools/claude/claude"
    )
    executable = f"{guest}/bin/codex" if directory else guest
    return HostAgentPayload(
        agent,
        source,
        directory,
        executable,
        guest,
        HostAgentVersion(0, f"{agent}-cli 1.2.3\n".encode(), b""),
        fingerprint,
    )


def _builtin_plan(
    tmp_path, agent, *, local=False, command=None, git_identity=()
):
    template = builtin_template(agent)
    assert template is not None
    payload = _payload(agent, directory=agent == "codex") if local else None
    if not local:
        assert template.agent_fallback_run is not None
        template = replace(template, runs=(template.agent_fallback_run,))
    return _plan(
        tmp_path,
        command=command or (agent, "prompt"),
        agent=agent,
        template=template,
        agent_payload=payload,
        git_identity=git_identity,
    )


def _guest_path_is_projected(argv, guest_path):
    candidate = os.path.normpath(guest_path)
    for index, argument in enumerate(argv[:-1]):
        if argument not in {"--mount-dir", "--mount-file"}:
            continue
        specification = argv[index + 1].rsplit(":", 2)
        destination = specification[1]
        destination = os.path.normpath(destination)
        if argument == "--mount-file" and candidate == destination:
            return True
        if argument == "--mount-dir" and (
            candidate == destination
            or candidate.startswith(f"{destination}{os.path.sep}")
        ):
            return True
    return False


def _oauth_access_token(expiry):
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": expiry}).encode()
    ).rstrip(b"=").decode()
    return f"header.{payload}.synthetic-access-signature"


def _write_oauth_auth(
    home,
    *,
    account_id="synthetic-account",
    access_token="synthetic-access-sentinel",
):
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "https://api.openai.com/auth": {
                    "chatgpt_account_id": account_id,
                    "chatgpt_plan_type": "team",
                }
            }
        ).encode()
    ).rstrip(b"=").decode()
    auth = home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True, exist_ok=True)
    auth.write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "last_refresh": "2099-01-01T00:00:00Z",
                "tokens": {
                    "id_token": f"header.{payload}.synthetic-id-sentinel",
                    "access_token": access_token,
                    "refresh_token": "synthetic-refresh-sentinel",
                    "account_id": account_id,
                },
            }
        )
    )
    return auth


def _write_claude_oauth(
    home,
    *,
    access_token="synthetic-claude-access",
    expires_at=9_999_999_999_999,
    account_uuid="synthetic-claude-account",
    organization_uuid="synthetic-claude-organization",
):
    credentials = home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": access_token,
                    "expiresAt": expires_at,
                    "refreshToken": "synthetic-claude-refresh",
                    "refreshTokenExpiresAt": 1_900_000_000_000,
                }
            }
        )
    )
    profile = home / ".claude.json"
    profile.write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "oauthAccount": {
                    "accountUuid": account_uuid,
                    "organizationUuid": organization_uuid,
                    "emailAddress": "person@example.test",
                    "organizationName": "Synthetic Organization",
                },
            }
        )
    )
    return credentials, profile


class FakeCodexRefreshProcess:
    def __init__(self, callback=None, *, initialize_error=False):
        self.callback = callback
        self.initialize_error = initialize_error
        self.messages = []

    def send(self, message):
        self.messages.append(message)

    def receive(self, _timeout):
        method = self.messages[-1]["method"]
        if method == "initialize":
            if self.initialize_error:
                return {"id": 0, "error": {"message": "synthetic failure"}}
            return {"id": 0, "result": {"userAgent": "synthetic"}}
        assert method == "account/read"
        if self.callback is not None:
            self.callback()
            self.callback = None
        return {
            "id": 1,
            "result": {
                "account": {"type": "chatgpt"},
                "requiresOpenaiAuth": True,
            },
        }

    def finish(self, _timeout):
        return 0

    def abort(self):
        pass


@pytest.mark.parametrize("descriptor", [1, 2])
def test_untrusted_probe_overflow_raises_with_only_bounded_output(descriptor):
    with pytest.raises(BoundedOutputExceeded) as raised:
        _run_with_bounded_output(
            (
                sys.executable,
                "-c",
                f"import os; os.write({descriptor}, b'x' * 100000)",
            ),
            env={},
            timeout=5,
            output_limit=1024,
        )

    output = raised.value.output if descriptor == 1 else raised.value.stderr
    assert len(output) == 1024
    assert len(raised.value.output) + len(raised.value.stderr) == 1024


def test_fresh_plan_has_distinct_persistent_name_and_identity(tmp_path):
    plan = _plan(tmp_path)

    fresh = fresh_microsandbox_plan(plan, nonce="abc123")

    project_name, plan_digest = plan.sandbox_name.rsplit("-", 1)
    assert fresh.sandbox_name == f"{project_name}-abc123"
    assert plan_digest not in fresh.sandbox_name
    assert fresh.identity != plan.identity
    assert fresh.reuse_identity == plan.reuse_identity
    assert fresh.host_cwd == plan.host_cwd
    assert fresh.command == plan.command


@pytest.mark.parametrize("nonce", ["UPPER", "with-dash", "with space", ""])
def test_fresh_plan_rejects_invalid_explicit_nonce(tmp_path, nonce):
    plan = _plan(tmp_path)

    with pytest.raises(ValueError, match="lowercase alphanumeric"):
        fresh_microsandbox_plan(plan, nonce=nonce)


@pytest.mark.parametrize(
    ("agent", "directory", "expected_option", "expected_target"),
    [
        ("codex", True, "--mount-dir", "/opt/libresbx/host-tools/codex"),
        (
            "codex",
            False,
            "--mount-file",
            "/opt/libresbx/host-tools/codex/bin/codex",
        ),
        (
            "claude",
            False,
            "--mount-file",
            "/opt/libresbx/host-tools/claude/claude",
        ),
    ],
)
def test_local_builtin_create_mounts_only_payload_read_only_and_registers_script(
    tmp_path, agent, directory, expected_option, expected_target
):
    source = str(tmp_path / f"{agent}-payload")
    payload = _payload(agent, source=source, directory=directory)
    forwarded = ("", "two words", "--option-like")
    template = builtin_template(agent)
    assert template is not None
    plan = _plan(
        tmp_path,
        command=(agent, *forwarded),
        agent=agent,
        template=replace(template, runs=()),
        agent_payload=payload,
    )

    argv = plan.create_argv("/usr/bin/msb")

    mounted = [
        argv[index + 1]
        for index, argument in enumerate(argv)
        if argument == expected_option
    ]
    assert f"{source}:{expected_target}:ro" in mounted
    script = argv[argv.index("--script") + 1]
    assert script == f'{agent}=exec {payload.executable} "$@"'
    assert f"sbx.agent-kind={agent}" in argv
    assert "sbx.agent-mode=local" in argv
    assert f"sbx.agent-payload={payload.fingerprint}" in argv
    assert "sbx.agent-compatibility-version=1" in argv
    parent = os.path.dirname(expected_target)
    assert ("--mkdir", parent) in tuple(zip(argv, argv[1:]))
    assert plan.template is not None and plan.template.runs == ()
    assert all("npm install" not in argument for argument in argv)
    assert plan.command == (agent, *forwarded)
    assert plan.exec_argv("/usr/bin/msb")[-len(plan.command) :] == plan.command
    assert payload.executable not in plan.exec_argv("/usr/bin/msb")


@pytest.mark.parametrize(
    ("agent", "directory"),
    [("codex", True), ("codex", False), ("claude", False)],
    ids=["official-codex-directory", "direct-codex-elf", "claude-elf"],
)
def test_bounded_local_payload_hides_sibling_at_corresponding_guest_path(
    tmp_path, agent, directory
):
    source = tmp_path / f"{agent}-payload"
    if directory:
        source.mkdir()
    else:
        source.write_bytes(b"ELF fixture")
    sentinel = source.with_name("host-sibling-sentinel")
    sentinel.write_text("must stay outside the guest projection")
    payload = _payload(agent, source=str(source), directory=directory)
    template = builtin_template(agent)
    assert template is not None
    plan = _plan(
        tmp_path,
        command=(agent,),
        agent=agent,
        template=replace(template, runs=()),
        agent_payload=payload,
    )

    argv = plan.create_argv("/usr/bin/msb")
    guest_sentinel = os.path.join(
        os.path.dirname(payload.guest_source), sentinel.name
    )

    assert payload.mount_specification in argv
    assert str(sentinel) not in argv
    assert not _guest_path_is_projected(argv, guest_sentinel)


def test_local_builtin_leaves_a_custom_overlay_entrypoint_unchanged(tmp_path):
    payload = _payload("codex", directory=True)
    template = builtin_template("codex")
    assert template is not None

    plan = _plan(
        tmp_path,
        command=("custom-agent-wrapper", "prompt"),
        agent="codex",
        template=replace(template, runs=()),
        agent_payload=payload,
    )

    assert plan.command == ("custom-agent-wrapper", "prompt")


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_builtin_network_fallback_preserves_conditional_verbose_install(tmp_path, agent):
    plan = _builtin_plan(tmp_path, agent)
    package = {
        "codex": "@openai/codex@latest",
        "claude": "@anthropic-ai/claude-code@latest",
    }[agent]

    assert plan.agent_compatibility is not None
    assert plan.agent_compatibility[:2] == (agent, "fallback")
    assert len(plan.agent_compatibility[2]) == 64
    assert plan.template is not None
    assert plan.template.runs == (plan.template.agent_fallback_run,)
    assert plan.template.runs[0].verbose
    assert f"{agent} --version" in plan.template.runs[0].command
    assert f"npm install --global {package}" in plan.template.runs[0].command
    assert f"sbx.agent-kind={agent}" in plan.create_argv("/usr/bin/msb")
    assert "sbx.agent-mode=fallback" in plan.create_argv("/usr/bin/msb")
    assert "sbx.agent-compatibility-version=1" in plan.create_argv("/usr/bin/msb")
    assert plan.agent_probe_argv("/usr/bin/msb") is None


def test_fallback_fingerprint_covers_exact_recipe_and_effective_image(tmp_path):
    template = builtin_template("codex")
    assert template is not None
    baseline = _plan(tmp_path, agent="codex", template=template)
    changed_fallback = TemplateRun(
        "npm install --global @openai/codex@1.2.3", 1
    )
    changed_recipe = _plan(
        tmp_path,
        agent="codex",
        template=replace(
            template,
            runs=(changed_fallback,),
            agent_fallback_run=changed_fallback,
        ),
    )
    changed_image = _plan(
        tmp_path,
        agent="codex",
        template=replace(template, image="node:other"),
    )

    assert baseline.agent_compatibility is not None
    assert changed_recipe.agent_compatibility is not None
    assert changed_image.agent_compatibility is not None
    assert len(
        {
            baseline.agent_compatibility[2],
            changed_recipe.agent_compatibility[2],
            changed_image.agent_compatibility[2],
        }
    ) == 3


def test_agent_kind_and_mode_change_identity_while_payload_changes_preparation(
    tmp_path,
):
    codex_local = _builtin_plan(tmp_path, "codex", local=True)
    codex_changed = _plan(
        tmp_path,
        command=("codex", "prompt"),
        agent="codex",
        template=replace(builtin_template("codex"), runs=()),
        agent_payload=_payload("codex", fingerprint="2" * 64, directory=True),
    )
    codex_fallback = _builtin_plan(tmp_path, "codex")
    claude_local = _builtin_plan(tmp_path, "claude", local=True)

    assert codex_local.identity != codex_changed.identity
    assert codex_local.reuse_identity == codex_changed.reuse_identity
    assert codex_local.preparation_revision != codex_changed.preparation_revision
    assert len(
        {
            codex_local.identity,
            codex_fallback.identity,
            claude_local.identity,
        }
    ) == 3


def test_compatibility_representation_version_changes_identity(
    tmp_path, monkeypatch
):
    baseline = _builtin_plan(tmp_path, "codex", local=True)
    monkeypatch.setattr(
        "libresbx.microsandbox_backend._AGENT_COMPATIBILITY_VERSION", "2"
    )
    changed = _builtin_plan(tmp_path, "codex", local=True)

    assert changed.agent_compatibility == baseline.agent_compatibility
    assert changed.identity != baseline.identity
    assert "sbx.agent-compatibility-version=2" in changed.create_argv(
        "/usr/bin/msb"
    )


def test_custom_template_is_not_given_builtin_compatibility_or_host_payload(tmp_path):
    custom = _template(
        tmp_path / "codex",
        runs=(TemplateRun("echo custom", 1),),
    )
    plan = _plan(tmp_path, agent="codex", template=custom)

    assert plan.agent_compatibility is None
    assert all(
        not argument.startswith("sbx.agent-")
        for argument in plan.create_argv("/usr/bin/msb")
    )

    with pytest.raises(ValueError, match="built-in provenance"):
        _plan(
            tmp_path,
            agent="codex",
            template=custom,
            agent_payload=_payload("codex"),
        )


def test_default_selection_reuses_newest_sandbox_for_current_workspace(tmp_path):
    plan = _plan(tmp_path)
    records = [
        {"name": "sbx-project-old111", "created_at": "2026-07-18T10:00:00Z"},
        {"name": "sbx-project-new222", "created_at": "2026-07-19T10:00:00Z"},
        {"name": "sbx-other-new333", "created_at": "2026-07-20T10:00:00Z"},
    ]
    labels = {
        "sbx-project-old111": _managed_labels(plan, identity="1" * 64),
        "sbx-project-new222": _managed_labels(plan, identity="2" * 64),
        "sbx-other-new333": _managed_labels(
            plan, identity="3" * 64, host_cwd="/another/project"
        ),
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is True
    assert selected.sandbox_name == "sbx-project-new222"
    assert selected.identity == "2" * 64


@pytest.mark.parametrize("schema", ["1", "obsolete"])
def test_named_shell_reconnect_preserves_only_valid_credential_labels(tmp_path, schema):
    plan = _plan(tmp_path)
    name = "sbx-existing"
    labels = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.codex-boundary-schema": schema,
        "sbx.codex-auth-mode": "api-key",
        "sbx.codex-account-id": "none",
    }

    def select():
        return select_microsandbox_plan(
            plan, selector=name, reuse_selected_configuration=True,
            executable="/usr/bin/msb", environment={},
            dependencies=_selection_dependencies([{"name": name}], {name: labels}),
        )

    if schema == "obsolete":
        with pytest.raises(InfrastructureFailure, match="incompatible credential labels"):
            select()
    else:
        selected, existing = select()
        assert existing
        assert selected.codex_credential_boundary == (schema, "api-key", "none")
        assert selected.secret_environment == ()


def test_named_selection_uses_selected_docker_identity(tmp_path):
    plan = replace(
        _plan(tmp_path),
        image_manifest_digest="sha256:" + "1" * 64,
        docker_label=DockerLabelOutcome.ENABLED,
        docker_mode=DockerMode.ON,
        docker_capable=True,
        init="/usr/bin/dockerd",
        init_source=DockerInitSource.INFERRED,
    )
    name = "sbx-existing"
    selected_identity = "9" * 64
    stored = replace(
        plan,
        identity=selected_identity,
        image_manifest_digest="sha256:" + "2" * 64,
    )
    labels = {
        **_managed_labels(stored, identity=selected_identity),
        **dict(stored.docker_identity_labels()),
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        reuse_selected_configuration=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
            {name: labels},
        ),
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.identity == selected_identity
    assert selected.image_manifest_digest == stored.image_manifest_digest
    assert dict(selected.docker_identity_labels()) == dict(
        stored.docker_identity_labels()
    )


def test_stable_selection_reuses_changed_preparation_without_refresh(tmp_path):
    plan = _plan(tmp_path, template=_template(tmp_path / "template"))
    assert plan.preparation_revision is not None
    name = "sbx-existing"
    labels = {
        name: {
            **_managed_labels(plan, identity="e" * 64),
            "sbx.reuse-schema": "1",
            "sbx.reuse-identity": plan.reuse_identity,
            "sbx.preparation-revision": plan.preparation_revision,
        }
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": name, "created_at": "2026-08-05T00:00:00Z"}],
            labels,
        ),
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.identity == "e" * 64
    assert selected.preparation_revision == plan.preparation_revision
    assert selected.selected_preparation_revision == plan.preparation_revision


def test_new_plan_labels_stable_reuse_and_planned_preparation_revision(tmp_path):
    plan = _plan(tmp_path, template=_template(tmp_path / "template"))
    other = _plan(tmp_path, template=_template(tmp_path / "template"))

    argv = plan.create_argv("/usr/bin/msb")

    assert "sbx.reuse-schema=1" in argv
    assert f"sbx.identity={plan.identity}" in argv
    assert f"sbx.reuse-identity={plan.reuse_identity}" in argv
    assert f"sbx.force-reuse-identity={plan.force_reuse_identity}" in argv
    assert f"sbx.preparation-revision={plan.preparation_revision}" in argv
    assert f"sbx.creation={plan.creation_label}" in argv
    assert plan.creation_label != other.creation_label


def test_named_managed_run_can_reuse_a_fresh_sandbox_by_stable_identity(tmp_path):
    requested = _plan(tmp_path)
    fresh = fresh_microsandbox_plan(requested, nonce="abc123")
    labels = {
        fresh.sandbox_name: {
            **_managed_labels(fresh, identity=fresh.identity),
            "sbx.reuse-schema": "1",
            "sbx.reuse-identity": fresh.reuse_identity,
        }
    }

    selected, existing = select_microsandbox_plan(
        requested,
        selector=fresh.sandbox_name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": fresh.sandbox_name}], labels
        ),
    )

    assert existing is True
    assert selected.sandbox_name == fresh.sandbox_name
    assert selected.identity == fresh.identity
    assert selected.reuse_identity == requested.reuse_identity


@pytest.mark.parametrize("requested_agent", ["codex", "claude"])
@pytest.mark.parametrize("requested_local", [False, True])
@pytest.mark.parametrize("candidate_agent", ["codex", "claude"])
@pytest.mark.parametrize("candidate_mode", ["fallback", "local"])
def test_selection_requires_exact_builtin_agent_toolchain(
    tmp_path,
    requested_agent,
    requested_local,
    candidate_agent,
    candidate_mode,
):
    plan = _builtin_plan(tmp_path, requested_agent, local=requested_local)
    assert plan.agent_compatibility is not None
    candidate_fingerprint = (
        plan.agent_compatibility[2]
        if candidate_agent == requested_agent
        and candidate_mode == plan.agent_compatibility[1]
        else "c" * 64
    )
    matches = (candidate_agent, candidate_mode) == plan.agent_compatibility[:2]
    name = "sbx-candidate"
    records = [{"name": name, "created_at": "2026-07-20T10:00:00Z"}]
    labels = {
        name: {
            **_managed_labels(plan, identity="9" * 64),
            "sbx.agent-kind": candidate_agent,
            "sbx.agent-mode": candidate_mode,
            "sbx.agent-payload": candidate_fingerprint,
            "sbx.agent-compatibility-version": "1",
        }
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is matches
    assert selected.sandbox_name == (name if matches else plan.sandbox_name)
    if not matches:
        if candidate_agent == requested_agent:
            expected = f"different {requested_agent.capitalize()} toolchain mode"
            with pytest.raises(InfrastructureFailure, match=expected):
                select_microsandbox_plan(
                    plan,
                    selector=name,
                    executable="/usr/bin/msb",
                    environment={},
                    dependencies=_selection_dependencies(records, labels),
                )
        else:
            expected = "different agent toolchain"
            with pytest.raises(InfrastructureFailure, match=expected):
                select_microsandbox_plan(
                    plan,
                    selector=name,
                    executable="/usr/bin/msb",
                    environment={},
                    dependencies=_selection_dependencies(records, labels),
                )


def test_default_directory_selection_uses_requested_agent_to_disambiguate(
    tmp_path,
):
    requested = _builtin_plan(tmp_path, "claude")
    other = _builtin_plan(tmp_path, "codex")
    names = ("sbx-project-codex", "sbx-project-claude")
    records = [
        {"name": name, "created_at": f"2026-08-16T00:00:0{index}Z"}
        for index, name in enumerate(names)
    ]

    def labels(plan, identity):
        assert plan.agent_compatibility is not None
        return {
            **_managed_labels(plan, identity=identity),
            "sbx.agent-kind": plan.agent_compatibility[0],
            "sbx.agent-mode": plan.agent_compatibility[1],
            "sbx.agent-payload": plan.agent_compatibility[2],
            "sbx.agent-compatibility-version": "1",
        }

    selected, existing = select_microsandbox_plan(
        requested,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            records,
            {
                names[0]: labels(other, "1" * 64),
                names[1]: labels(requested, "2" * 64),
            },
        ),
    )

    assert existing is True
    assert selected.sandbox_name == names[1]
    assert selected.identity == "2" * 64


@pytest.mark.parametrize("version", [None, "", "0", "2"])
def test_selection_rejects_missing_or_unknown_compatibility_version(tmp_path, version):
    plan = _builtin_plan(tmp_path, "codex", local=True)
    assert plan.agent_compatibility is not None
    name = "sbx-candidate"
    candidate = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.agent-kind": plan.agent_compatibility[0],
        "sbx.agent-mode": plan.agent_compatibility[1],
        "sbx.agent-payload": plan.agent_compatibility[2],
    }
    if version is not None:
        candidate["sbx.agent-compatibility-version"] = version
    dependencies = _selection_dependencies(
        [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
        {name: candidate},
    )

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is False
    assert selected is plan

    with pytest.raises(InfrastructureFailure, match="different Codex toolchain mode"):
        select_microsandbox_plan(
            plan,
            selector=name,
            executable="/usr/bin/msb",
            environment={},
            dependencies=dependencies,
        )


@pytest.mark.parametrize(
    "boundary",
    (
        None,
        ("0", "api-key", "none"),
        ("1", "oauth", "different-account"),
        ("1", "api-key", "different-account"),
    ),
)
@pytest.mark.parametrize("preserve_configuration", [True, False])
def test_selection_requires_exact_codex_credential_boundary(tmp_path, boundary, preserve_configuration):
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex", "resume"),
        agent="codex",
        template=template,
        host_environment={"OPENAI_API_KEY": "synthetic-api-key"},
    )
    assert plan.agent_compatibility is not None
    name = "69"
    labels = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.agent-kind": plan.agent_compatibility[0],
        "sbx.agent-mode": plan.agent_compatibility[1],
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    if boundary is not None:
        schema, auth_mode, account_identity = boundary
        labels.update(
            {
                "sbx.codex-boundary-schema": schema,
                "sbx.codex-auth-mode": auth_mode,
                "sbx.codex-account-id": account_identity,
            }
        )
    dependencies = _selection_dependencies(
        [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
        {name: labels},
    )

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is False
    assert selected is plan
    with pytest.raises(
        InfrastructureFailure,
        match="credential boundary",
    ) as caught:
        select_microsandbox_plan(
            plan,
            selector=name,
            reuse_selected_configuration=preserve_configuration,
            executable="/usr/bin/msb",
            environment={},
            dependencies=dependencies,
        )
    assert (
        "run `sbx exec 69 -- codex resume` to execute the "
        "requested command in that sandbox"
    ) in str(caught.value)


def test_selection_reuses_exact_codex_credential_boundary(tmp_path):
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        agent="codex",
        template=template,
        host_environment={"OPENAI_API_KEY": "synthetic-api-key"},
    )
    assert plan.agent_compatibility is not None
    assert plan.codex_credential_boundary is not None
    name = "sbx-candidate"
    schema, auth_mode, account_identity = plan.codex_credential_boundary
    labels = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.agent-kind": plan.agent_compatibility[0],
        "sbx.agent-mode": plan.agent_compatibility[1],
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
        "sbx.codex-boundary-schema": schema,
        "sbx.codex-auth-mode": auth_mode,
        "sbx.codex-account-id": account_identity,
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
            {name: labels},
        ),
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.identity == "9" * 64


@pytest.mark.parametrize(
    "boundary",
    (
        None,
        ("0", "oauth", "different-account"),
        ("1", "direct", "different-account"),
        ("1", "oauth", "different-account"),
    ),
)
@pytest.mark.parametrize("preserve_configuration", [True, False])
def test_selection_requires_exact_claude_credential_boundary(
    tmp_path, boundary, preserve_configuration
):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude", "--continue"),
        agent="claude",
        template=template,
        host_environment={"HOME": str(home)},
    )
    assert plan.agent_compatibility is not None
    name = "sbx-candidate"
    labels = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.agent-kind": plan.agent_compatibility[0],
        "sbx.agent-mode": plan.agent_compatibility[1],
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    if boundary is not None:
        schema, auth_mode, account_identity = boundary
        labels.update(
            {
                "sbx.claude-boundary-schema": schema,
                "sbx.claude-auth-mode": auth_mode,
                "sbx.claude-account-id": account_identity,
            }
        )
    dependencies = _selection_dependencies(
        [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
        {name: labels},
    )

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is False
    assert selected is plan
    with pytest.raises(
        InfrastructureFailure,
        match="Claude credential boundary",
    ) as caught:
        select_microsandbox_plan(
            plan,
            selector=name,
            reuse_selected_configuration=preserve_configuration,
            executable="/usr/bin/msb",
            environment={},
            dependencies=dependencies,
        )
    assert (
        "run `sbx exec sbx-candidate -- claude --continue` to execute the "
        "requested command in that sandbox"
    ) in str(caught.value)


def test_selection_reuses_exact_claude_credential_boundary(tmp_path):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        agent="claude",
        template=template,
        host_environment={"HOME": str(home)},
    )
    assert plan.agent_compatibility is not None
    assert plan.claude_credential_boundary is not None
    name = "sbx-candidate"
    schema, auth_mode, account_identity = plan.claude_credential_boundary
    labels = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.agent-kind": plan.agent_compatibility[0],
        "sbx.agent-mode": plan.agent_compatibility[1],
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
        "sbx.claude-boundary-schema": schema,
        "sbx.claude-auth-mode": auth_mode,
        "sbx.claude-account-id": account_identity,
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
            {name: labels},
        ),
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.identity == "9" * 64


@pytest.mark.parametrize("requested_mode", ("direct", "api-key"))
@pytest.mark.parametrize("selector", (None, "sbx-candidate"))
def test_selection_rejects_claude_direct_api_key_cross_reuse_before_mutation(
    tmp_path, requested_mode, selector
):
    home = tmp_path / "direct-home"
    credentials = home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True)
    credentials.write_text("direct projection does not parse credentials")
    template = builtin_template("claude")
    assert template is not None

    def build(mode):
        return _plan(
            tmp_path,
            command=("claude",),
            agent="claude",
            template=template,
            host_environment=(
                {"HOME": str(home)}
                if mode == "direct"
                else {"ANTHROPIC_API_KEY": "synthetic-api-key-sentinel"}
            ),
            disable_credential_isolation=mode == "direct",
        )

    requested = build(requested_mode)
    candidate = build(
        "api-key" if requested_mode == "direct" else "direct"
    )
    assert requested.agent_compatibility == candidate.agent_compatibility
    assert requested.agent_compatibility is not None
    name = "sbx-candidate"
    labels = {
        **_managed_labels(requested, identity="9" * 64),
        "sbx.agent-kind": requested.agent_compatibility[0],
        "sbx.agent-mode": requested.agent_compatibility[1],
        "sbx.agent-payload": requested.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    if candidate.claude_direct_credentials:
        labels["sbx.claude-direct-credentials"] = "true"
    dependencies = _selection_dependencies(
        [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
        {name: labels},
    )

    if selector is None:
        selected, existing = select_microsandbox_plan(
            requested,
            selector=None,
            executable="/usr/bin/msb",
            environment={},
            dependencies=dependencies,
        )
        assert existing is False
        assert selected is requested
    else:
        with pytest.raises(
            InfrastructureFailure,
            match="different Claude direct credential mode",
        ) as caught:
            select_microsandbox_plan(
                requested,
                selector=selector,
                executable="/usr/bin/msb",
                environment={},
                dependencies=dependencies,
            )
        assert (
            "run `sbx exec sbx-candidate -- claude` to execute the requested "
            "command in that sandbox"
        ) in str(caught.value)


def test_exact_managed_selector_refreshes_same_agent_payload_mismatch(tmp_path):
    plan = _builtin_plan(tmp_path, "codex", local=True)
    assert plan.agent_compatibility is not None
    records = [
        {"name": "foo", "created_at": "2026-07-20T10:00:00Z"},
        {"name": "foo-old", "created_at": "2026-07-19T10:00:00Z"},
    ]
    compatible = {
        **_managed_labels(plan, identity="8" * 64),
        "sbx.agent-kind": plan.agent_compatibility[0],
        "sbx.agent-mode": plan.agent_compatibility[1],
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    incompatible = {
        **compatible,
        "sbx.identity": "9" * 64,
        "sbx.agent-payload": "a" * 64,
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector="foo",
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            records,
            {"foo": incompatible, "foo-old": compatible},
        ),
    )

    assert existing is True
    assert selected.sandbox_name == "foo"
    assert selected.identity == "9" * 64
    assert selected.refresh_agent_payload is True
    assert selected.agent_payload is not None
    assert selected.agent_payload.guest_source == (
        "/opt/libresbx/refreshed-host-agents/codex-" + "f" * 64
    )
    assert selected.command == (
        selected.agent_payload.executable,
        "prompt",
    )


def test_selected_payload_refresh_precedes_probe_and_workload(tmp_path):
    plan = _builtin_plan(
        tmp_path,
        "codex",
        local=True,
        command=("codex", "--version"),
    )
    assert plan.agent_compatibility is not None
    name = "sbx-candidate"
    labels = {
        **_managed_labels(plan, identity="9" * 64),
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": "a" * 64,
        "sbx.agent-compatibility-version": "1",
    }
    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": name, "created_at": "2026-07-20T10:00:00Z"}],
            {name: labels},
        ),
    )
    assert existing is True
    assert selected.refresh_agent_payload is True
    assert selected.agent_payload is not None
    refresh = selected.agent_payload_refresh_argv("/usr/bin/msb")
    probe = selected.agent_probe_argv("/usr/bin/msb")
    workload = selected.exec_argv("/usr/bin/msb")
    assert refresh is not None
    assert probe is not None
    assert selected.command[0] == selected.agent_payload.executable
    assert refresh[-2:] == (
        plan.agent_payload.source,
        f"{name}:{selected.agent_payload.guest_source}",
    )
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        version = _supported_microsandbox_version(argv)
        if version is not None:
            return version
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps([{"name": name}]),
                "",
            )
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {"labels": labels},
                    }
                ),
                "",
            )
        if argv == probe:
            return subprocess.CompletedProcess(
                argv,
                selected.agent_payload.version.status,
                selected.agent_payload.version.stdout,
                selected.agent_payload.version.stderr,
            )
        if argv == refresh:
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if argv == workload:
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    session = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert session.execute().exit_code == 0
    commands = [argv for argv, _kwargs in calls]
    assert commands.index(refresh) < commands.index(probe) < commands.index(workload)


@pytest.mark.parametrize(
    "recorded_agent",
    (
        pytest.param(None, id="missing"),
        pytest.param(("codex", "local", "not-a-digest", "1"), id="malformed"),
        pytest.param(("codex", "fallback", "a" * 64, "1"), id="fallback"),
        pytest.param(("claude", "local", "a" * 64, "1"), id="different-agent"),
        pytest.param(("codex", "local", "f" * 64, "1"), id="unchanged"),
    ),
)
def test_authoritative_reuse_excludes_non_stale_local_payload_identities(
    tmp_path,
    recorded_agent,
):
    plan = _builtin_plan(tmp_path, "codex", local=True)
    name = "sbx-candidate"
    labels = _managed_labels(plan, identity="9" * 64)
    if recorded_agent is not None:
        kind, mode, fingerprint, version = recorded_agent
        labels.update(
            {
                "sbx.agent-kind": kind,
                "sbx.agent-mode": mode,
                "sbx.agent-payload": fingerprint,
                "sbx.agent-compatibility-version": version,
            }
        )

    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        reuse_selected_configuration=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies([{"name": name}], {name: labels}),
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.refresh_agent_payload is False
    assert selected.agent_payload is plan.agent_payload
    assert selected.agent_payload_refresh_argv("/usr/bin/msb") is None


def test_completed_preparation_stale_payload_runs_only_refresh_probe_and_workload(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    unrelated = TemplateRun("echo unrelated-preparation", 2)
    template = builtin_template("codex")
    assert template is not None
    template = replace(template, runs=(unrelated,))
    plan = _plan(
        tmp_path,
        command=("codex", "--version"),
        agent="codex",
        agent_payload=_payload("codex", directory=True),
        template=template,
        state_layout=layout,
    )
    assert plan.creation_label is not None
    _write_selection_state(plan, creation_label=plan.creation_label)
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.creation": plan.creation_label,
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": "a" * 64,
        "sbx.agent-compatibility-version": "1",
    }
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        version = _supported_microsandbox_version(argv)
        if version is not None:
            return version
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": labels}}
                ),
                "",
            )
        if argv[1] == "copy":
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if argv[1] == "exec":
            return subprocess.CompletedProcess(
                argv, 0, b"codex-cli 1.2.3\n", b""
            )
        raise AssertionError(argv)

    dependencies = MicrosandboxDependencies(run=run)
    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
        facts=facts,
    )
    refresh = selected.agent_payload_refresh_argv("/usr/bin/msb")
    probe = selected.agent_probe_argv("/usr/bin/msb")
    workload = selected.exec_argv("/usr/bin/msb")
    assert refresh is not None
    assert probe is not None
    assert selected.sandbox_name == plan.sandbox_name

    outcome = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=dependencies,
        facts=facts,
        existing=existing,
    ).execute()

    assert outcome.exit_code == 0
    commands = [argv for argv, _kwargs in calls]
    assert commands[1:] == [
        ("/usr/bin/msb", "--version"),
        refresh,
        probe,
        workload,
    ]
    assert commands[0][1] == "inspect"
    assert plan.preparation_argv("/usr/bin/msb", unrelated) not in commands
    assert not {"create", "rm", "start", "restart", "stop"}.intersection(
        command[1] for command in commands
    )


def test_recorded_agent_kind_reads_the_managed_label(tmp_path):
    name = "sbx-fb69-existing"
    plan = _plan(tmp_path, command=())
    labels = {
        **_managed_labels(plan, identity="a" * 64),
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
    }

    kind = recorded_agent_kind(
        name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies([{"name": name}], {name: labels}),
    )

    assert kind == "codex"


def test_recorded_agent_kind_is_none_without_the_label(tmp_path):
    name = "sbx-fb69-existing"
    plan = _plan(tmp_path, command=())
    labels = _managed_labels(plan, identity="a" * 64)

    kind = recorded_agent_kind(
        name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies([{"name": name}], {name: labels}),
    )

    assert kind is None


def test_recorded_agent_kind_is_none_when_inspection_fails(tmp_path):
    def run(argv, **_kwargs):
        return subprocess.CompletedProcess(argv, 1, "", "sandbox not found")

    kind = recorded_agent_kind(
        "sbx-missing",
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert kind is None


def test_selector_reconnect_reconstructs_local_agent_payload_for_refresh_and_probe(
    tmp_path,
):
    """A bare `sbx <selector>` reconnect must still verify the host agent.

    Regression: selecting an existing sandbox by selector alone never
    re-resolved a host-agent payload (no template/agent was re-specified on
    the command line), so `agent_probe_argv` stayed `None` and the readiness
    probe that would catch a stale or missing host-agent mount never ran —
    the guest's persisted script failed with a raw, unhelpful shell error
    instead.
    """
    plan = _plan(tmp_path, command=())
    name = "sbx-fb69-existing"
    host_binary = _elf(tmp_path / "host-codex")
    labels = {
        **_managed_labels(plan, identity="a" * 64),
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": "a" * 64,
        "sbx.agent-compatibility-version": "1",
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        reuse_selected_configuration=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(
            run=_selection_dependencies([{"name": name}], {name: labels}).run,
            host_agents=_dependencies(host_binary),
        ),
    )

    assert existing is True
    assert selected.agent == "codex"
    assert selected.agent_payload is not None
    assert selected.agent_payload.source == str(host_binary)
    assert selected.refresh_agent_payload is True
    assert selected.agent_payload.guest_source.startswith(
        "/opt/libresbx/refreshed-host-agents/codex-"
    )
    assert selected.agent_payload_refresh_argv("/usr/bin/msb") is not None
    assert selected.agent_probe_argv("/usr/bin/msb") is not None


def test_stopped_selector_reconnect_probe_failure_restores_stopped_without_exec(
    tmp_path,
):
    """A broken host-agent mount on reconnect must fail cleanly, not silently.

    Regression companion to the reconstruction test above: once the probe
    runs and fails (mirroring the guest's `exec: ... not found` when a
    reconnect leaves a stale or missing host-agent mount), the existing,
    already-tested non-destructive recovery must apply — the sandbox is
    restored to `Stopped` and a clear `InfrastructureFailure` is raised,
    never a raw exec attempt and never sandbox removal.
    """
    plan = _plan(tmp_path, command=("codex",))
    name = "sbx-fb69-existing"
    host_binary = _elf(tmp_path / "host-codex")
    labels = {
        **_managed_labels(plan, identity="a" * 64),
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": "recorded-fingerprint",
        "sbx.agent-compatibility-version": "1",
    }
    status = "Stopped"
    calls = []

    def run(argv, **kwargs):
        nonlocal status
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": name}]), ""
            )
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": status, "active_config": {"labels": labels}}
                ),
                "",
            )
        if argv[1] == "start":
            status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "stop":
            status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        # The agent readiness probe: emulate the guest-side failure a stale
        # or missing host-agent mount produces after reconnect.
        return subprocess.CompletedProcess(
            argv, 127, b"", b"exec: .../codex: not found\n"
        )

    dependencies = MicrosandboxDependencies(
        run=run, host_agents=_dependencies(host_binary)
    )
    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        reuse_selected_configuration=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )
    assert existing is True

    session = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=dependencies,
    )

    with pytest.raises(InfrastructureFailure, match="codex"):
        session.execute()

    assert status == "Stopped"
    assert not any(argv[1] == "rm" for argv in calls)
    assert selected.exec_argv("/usr/bin/msb") not in calls


def test_selected_shallow_auto_docker_plan_restores_readiness_probe(tmp_path):
    prepared = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    shallow = _plan(
        tmp_path,
        image="example/image:latest",
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    assert shallow.docker_capable is None
    labels = {
        **_managed_labels(prepared, identity=prepared.identity),
        **dict(prepared.docker_identity_labels()),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": shallow.reuse_identity,
        "sbx.preparation-revision": prepared.preparation_revision,
    }

    selected, existing = select_microsandbox_plan(
        shallow,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": prepared.sandbox_name}],
            {prepared.sandbox_name: labels},
        ),
    )

    assert existing is True
    assert selected.docker_capable is True
    assert selected.init is None
    assert selected.init_arguments == ()
    assert selected.docker_probe_argv("/usr/bin/msb") is not None


def test_legacy_adoption_publishes_exact_selection_for_bounded_next_lookup(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    plan = _plan(tmp_path, state_layout=layout)
    name = "sbx-existing-legacy"
    labels = _managed_labels(plan, identity="a" * 64)
    records = [{"name": name, "created_at": "2026-08-05T00:00:00Z"}]
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1] == "inspect" and argv[-1] == name:
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {"labels": labels},
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    dependencies = MicrosandboxDependencies(run=run)
    first, first_existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )
    second, second_existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert first_existing is second_existing is True
    assert first.sandbox_name == second.sandbox_name == name
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", name),
        ("/usr/bin/msb", "inspect", "--format", "json", name),
    ]


@pytest.mark.parametrize("record_kind", ("malformed", "mismatched"))
def test_invalid_selection_record_falls_back_once_and_republishes(
    tmp_path, record_kind
):
    layout = StateLayout(str(tmp_path / "state"))
    plan = _plan(tmp_path, state_layout=layout)
    initialize_state_layout(layout)
    directory = Path(layout.root) / "selections"
    directory.mkdir(mode=0o700)
    record = directory / f"{plan.reuse_identity}.json"
    if record_kind == "malformed":
        record.write_text("{not-json")
    else:
        record.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "reuse_identity": "f" * 64,
                    "sandbox_name": "sbx-stale",
                }
            )
        )
    name = "sbx-adopted"
    labels = _managed_labels(plan, identity="a" * 64)
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": name}]), ""
            )
        if argv[1] == "inspect" and argv[-1] == name:
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {"labels": labels},
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    dependencies = MicrosandboxDependencies(run=run)
    first, first_existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )
    second, second_existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert first_existing is second_existing is True
    assert first.sandbox_name == second.sandbox_name == name
    assert [call[1] for call in calls] == ["list", "inspect", "inspect"]
    assert json.loads(record.read_text()) == {
        "completed_preparation": None,
        "reuse_identity": plan.reuse_identity,
        "sandbox_name": name,
        "schema": 2,
    }


def test_completed_preparation_reuse_is_one_exact_status_then_workload(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    instruction = TemplateRun("echo prepare-once", 2)
    template = _template(tmp_path / "template", runs=(instruction,))
    created_plan = _plan(tmp_path, template=template, state_layout=layout)
    runner = PreparationRunner(created_plan)
    first_facts = MicrosandboxInvocationFacts()
    first = MicrosandboxSession(
        created_plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=first_facts,
        existing=False,
    )

    assert first.execute().exit_code == 0
    record_path = (
        Path(layout.root)
        / "selections"
        / f"{created_plan.reuse_identity}.json"
    )
    completed = json.loads(record_path.read_text())["completed_preparation"]
    assert completed == {
        "identity": created_plan.identity,
        "creation_label": created_plan.creation_label,
        "preparation_revision": created_plan.preparation_revision,
    }

    labels = {
        **_managed_labels(created_plan, identity=created_plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": created_plan.reuse_identity,
        "sbx.preparation-revision": created_plan.preparation_revision,
        "sbx.creation": created_plan.creation_label,
    }
    runner.inspect_documents = [
        {
            "status": "Running",
            "active_config": {"labels": labels},
        }
    ]
    runner.calls.clear()
    baseline_plan = _plan(tmp_path, template=template, state_layout=layout)
    baseline_selected, _baseline_existing = select_microsandbox_plan(
        baseline_plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )
    baseline = MicrosandboxSession(
        baseline_selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )
    assert baseline.execute().exit_code == 0
    baseline_operations = [call[0][1] for call in runner.calls]
    assert baseline_operations == ["inspect", "list", "inspect", "exec"]

    runner.calls.clear()
    next_plan = _plan(tmp_path, template=template, state_layout=layout)
    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        next_plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=facts,
    )
    second = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=facts,
        existing=existing,
    )

    assert second.execute().exit_code == 0
    commands = [call[0] for call in runner.calls]
    assert [command[1] for command in commands] == ["inspect", "exec"]
    plan_preparation = created_plan.preparation_argv(
        "/usr/bin/msb", instruction
    )
    assert plan_preparation not in commands


def test_generation_replacement_rejects_stale_completion_and_rechecks_agent(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex", "prompt"),
        agent="codex",
        agent_payload=_payload("codex", directory=True),
        template=template,
        state_layout=layout,
    )
    stale_creation = "a" * 32
    current_creation = "b" * 32
    record_path = _write_selection_state(
        plan, creation_label=stale_creation
    )
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.creation": current_creation,
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": labels}}
                ),
                "",
            )
        if argv == plan.agent_probe_argv("/usr/bin/msb"):
            payload = plan.agent_payload
            assert payload is not None
            return subprocess.CompletedProcess(
                argv,
                payload.version.status,
                payload.version.stdout,
                payload.version.stderr,
            )
        if argv == plan.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
    )
    session = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
        existing=existing,
    )

    assert session.execute().exit_code == 0
    assert calls.count(plan.agent_probe_argv("/usr/bin/msb")) == 1
    assert all(call[1] != "list" for call in calls)
    assert json.loads(record_path.read_text())["completed_preparation"][
        "creation_label"
    ] == stale_creation


def test_matching_generation_agent_corruption_is_ordinary_workload_failure(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex", "prompt"),
        agent="codex",
        agent_payload=_payload("codex", directory=True),
        template=template,
        state_layout=layout,
    )
    creation = "c" * 32
    _write_selection_state(plan, creation_label=creation)
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.creation": creation,
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": labels}}
                ),
                "",
            )
        if argv == plan.agent_probe_argv("/usr/bin/msb"):
            pytest.fail("matching completed preparation must not probe the agent")
        if argv == plan.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 73, "", "missing agent")
        raise AssertionError(argv)

    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
    )
    outcome = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
        existing=existing,
    ).execute()

    assert outcome.exit_code == 73
    assert [call[1] for call in calls] == ["inspect", "--version", "exec"]


def test_start_and_workload_invalidate_the_shared_status_fact(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template"),
        state_layout=layout,
    )
    creation = "d" * 32
    _write_selection_state(plan, creation_label=creation)
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.creation": creation,
    }
    status = "Stopped"
    calls = []

    def run(argv, **kwargs):
        nonlocal status
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "inspect":
            config = "config" if status == "Stopped" else "active_config"
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": status, config: {"labels": labels}}),
                "",
            )
        if argv[1] == "start":
            status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv == plan.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
    )
    session = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
        existing=existing,
    )

    assert session.execute().exit_code == 0
    inspected = microsandbox_backend._inspect_lifecycle_target(
        run,
        "/usr/bin/msb",
        {},
        plan.sandbox_name,
        facts=facts,
    )
    assert inspected.status == "Running"
    assert [call[1] for call in calls] == [
        "inspect",
        "start",
        "exec",
        "inspect",
    ]


def test_matching_generation_docker_corruption_is_ordinary_workload_failure(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    plan = _plan(
        tmp_path,
        command=("docker", "info"),
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        state_layout=layout,
    )
    creation = "e" * 32
    _write_selection_state(plan, creation_label=creation)
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        **dict(plan.docker_identity_labels()),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.creation": creation,
    }
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": labels}}
                ),
                "",
            )
        if argv == plan.docker_probe_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 0, "overlay2\n", "")
        if argv == plan.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 61, "", "daemon missing")
        raise AssertionError(argv)

    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
    )
    outcome = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
        existing=existing,
    ).execute()

    assert outcome.exit_code == 61
    assert calls[-1] == plan.exec_argv("/usr/bin/msb")
    assert calls.count(plan.docker_probe_argv("/usr/bin/msb")) == 1


def test_unlabeled_legacy_exact_reuse_keeps_live_agent_check(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex", "prompt"),
        agent="codex",
        agent_payload=_payload("codex", directory=True),
        template=template,
        state_layout=layout,
    )
    record_path = _write_selection_state(plan, completed=False)
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.agent-kind": "codex",
        "sbx.agent-mode": "local",
        "sbx.agent-payload": plan.agent_compatibility[2],
        "sbx.agent-compatibility-version": "1",
    }
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        version = _supported_microsandbox_version(argv)
        if version is not None:
            return version
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": labels}}
                ),
                "",
            )
        if argv == plan.agent_probe_argv("/usr/bin/msb"):
            payload = plan.agent_payload
            assert payload is not None
            return subprocess.CompletedProcess(
                argv,
                payload.version.status,
                payload.version.stdout,
                payload.version.stderr,
            )
        if argv == plan.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
    )
    session = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
        existing=existing,
    )

    assert session.execute().exit_code == 0
    assert calls.count(plan.agent_probe_argv("/usr/bin/msb")) == 1
    assert json.loads(record_path.read_text())["completed_preparation"] is None


def test_preparation_failure_never_publishes_completed_state(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    instruction = TemplateRun("exit 19", 3)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(instruction,)),
        state_layout=layout,
    )
    runner = PreparationRunner(
        plan, fail_instruction_once=instruction.command
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=MicrosandboxInvocationFacts(),
        existing=False,
    )

    with pytest.raises(InfrastructureFailure, match="status 17"):
        session.execute()

    assert not (
        Path(layout.root)
        / "selections"
        / f"{plan.reuse_identity}.json"
    ).exists()


def test_interrupted_template_preparation_is_not_certified_on_reconnect(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    instruction = TemplateRun("echo interrupted", 3)
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        agent="codex",
        agent_payload=_payload("codex", directory=True),
        template=replace(template, runs=(instruction,)),
        state_layout=layout,
    )
    runner = PreparationRunner(
        plan, interrupt_instruction_once=instruction.command
    )
    record_path = (
        Path(layout.root)
        / "selections"
        / f"{plan.reuse_identity}.json"
    )

    with pytest.raises(KeyboardInterrupt):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            facts=MicrosandboxInvocationFacts(),
            existing=False,
        ).prepare()

    assert runner.present is True
    assert not record_path.exists()
    first_call_count = len(runner.calls)

    assert MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=MicrosandboxInvocationFacts(),
        existing=True,
    ).prepare() == "Reconnected to"

    retry_commands = [call[0] for call in runner.calls[first_call_count:]]
    assert plan.agent_probe_argv("/usr/bin/msb") in retry_commands
    assert plan.preparation_argv("/usr/bin/msb", instruction) not in retry_commands
    assert not record_path.exists()


def test_fresh_completion_write_failure_is_not_cached_as_success(
    tmp_path, monkeypatch
):
    layout = StateLayout(str(tmp_path / "state"))
    instruction = TemplateRun("echo prepared", 3)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(instruction,)),
        state_layout=layout,
    )
    runner = PreparationRunner(plan)
    facts = MicrosandboxInvocationFacts()

    def fail_write(selected, name, *, completed=None):
        assert selected is plan
        assert name == plan.sandbox_name
        assert completed is not None
        assert plan.preparation_argv("/usr/bin/msb", instruction) in [
            call[0] for call in runner.calls
        ]
        return None

    monkeypatch.setattr(
        microsandbox_backend, "_write_selection_record", fail_write
    )

    assert MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=facts,
        existing=False,
    ).prepare() == "Created"

    assert facts._selection_record is None
    assert not (
        Path(layout.root)
        / "selections"
        / f"{plan.reuse_identity}.json"
    ).exists()


def test_invocation_version_observation_is_shared_across_requirements(tmp_path):
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(
            argv, 0, "msb 0.6.8\n", ""
        )

    facts = MicrosandboxInvocationFacts()
    dependencies = MicrosandboxDependencies(run=run)
    microsandbox_backend._require_supported_microsandbox(
        "/usr/bin/msb",
        environment={},
        dependencies=dependencies,
        minimum_version=(0, 6, 6),
        facts=facts,
    )
    microsandbox_backend._require_supported_microsandbox(
        "/usr/bin/msb",
        environment={},
        dependencies=dependencies,
        minimum_version=(0, 6, 8),
        facts=facts,
    )

    assert calls == [("/usr/bin/msb", "--version")]


def test_matching_custom_selection_remains_reusable(tmp_path):
    plan = _plan(tmp_path, template=_template(tmp_path / "custom"))
    name = "sbx-custom"
    records = [{"name": name, "created_at": "2026-07-20T10:00:00Z"}]
    labels = {name: _managed_labels(plan, identity="8" * 64)}

    selected, existing = select_microsandbox_plan(
        plan,
        selector=name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is True
    assert selected.sandbox_name == name


def test_default_selection_reuses_only_the_requested_workspace_mode(tmp_path):
    policy = plan_workspace(str(tmp_path), no_git_isolation=True)
    plan = _plan(tmp_path, workspace_policy=policy)
    records = [
        {"name": "sbx-project-isolated", "created_at": "2026-07-20T10:00:00Z"},
        {"name": "sbx-project-live", "created_at": "2026-07-19T10:00:00Z"},
    ]
    labels = {
        "sbx-project-isolated": {
            **_managed_labels(plan, identity="1" * 64),
            "sbx.workspace-mode": "isolated-git",
        },
        "sbx-project-live": {
            **_managed_labels(plan, identity="2" * 64),
            "sbx.workspace-mode": policy.mode.value,
        },
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is True
    assert selected.sandbox_name == "sbx-project-live"


def test_explicit_selector_rejects_a_different_workspace_mode(tmp_path):
    policy = plan_workspace(str(tmp_path), no_git_isolation=True)
    plan = _plan(tmp_path, workspace_policy=policy)
    records = [
        {"name": "sbx-project-isolated", "created_at": "2026-07-20T10:00:00Z"},
    ]
    labels = {
        "sbx-project-isolated": {
            **_managed_labels(plan, identity="1" * 64),
            "sbx.workspace-mode": "isolated-git",
        },
    }

    with pytest.raises(
        InfrastructureFailure,
        match=(
            "has workspace mode 'isolated-git', but this launch requests "
            "'live-non-git'; retry with --force"
        ),
    ):
        select_microsandbox_plan(
            plan,
            selector="isolated",
            executable="/usr/bin/msb",
            environment={},
            dependencies=_selection_dependencies(records, labels),
        )


def test_force_uses_named_sandbox_workspace_mode_as_authoritative(tmp_path):
    policy = plan_workspace(str(tmp_path), no_git_isolation=True)
    plan = _plan(tmp_path, workspace_policy=policy)
    name = "sbx-project-isolated"
    records = [{"name": name, "created_at": "2026-07-20T10:00:00Z"}]
    labels = {
        name: {
            **_managed_labels(plan, identity="1" * 64),
            "sbx.workspace-mode": "isolated-git",
        },
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector="isolated",
        force_workspace_mode=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.workspace_policy is not None
    assert selected.workspace_policy.mode.value == "isolated-git"


def test_force_resolves_live_git_to_live_non_git_mismatch(tmp_path):
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True)
    policy = plan_workspace(str(tmp_path), no_git_isolation=True)
    assert policy.mode is WorkspaceMode.LIVE_GIT
    plan = _plan(
        tmp_path,
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    name = "sbx-project-live"
    records = [{"name": name, "created_at": "2026-07-20T10:00:00Z"}]
    labels = {
        name: {
            **_managed_labels(plan, identity="2" * 64),
            "sbx.workspace-mode": "live-non-git",
        },
    }
    dependencies = _selection_dependencies(records, labels)

    with pytest.raises(
        InfrastructureFailure,
        match=(
            "has workspace mode 'live-non-git', but this launch requests "
            "'live-git'; retry with --force"
        ),
    ):
        select_microsandbox_plan(
            plan,
            selector="project-live",
            executable="/usr/bin/msb",
            environment={},
            dependencies=dependencies,
        )

    selected, existing = select_microsandbox_plan(
        plan,
        selector="project-live",
        force_workspace_mode=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is True
    assert selected.workspace_policy is not None
    assert selected.workspace_policy.mode is WorkspaceMode.LIVE_NON_GIT


def test_explicit_live_git_mode_reuses_workspace_created_before_git(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    pre_git_policy = plan_workspace(
        str(project), no_git_isolation=True
    )
    layout = StateLayout(str(tmp_path / "state"))
    stored = _plan(
        project,
        workspace_policy=pre_git_policy,
        state_layout=layout,
    )
    subprocess.run(("git", "init", "-q", str(project)), check=True)
    requested_policy = plan_workspace(
        str(project), no_git_isolation=True
    )
    requested = _plan(
        project,
        workspace_policy=requested_policy,
        state_layout=layout,
    )
    name = "sbx-project-before-git"
    records = [{"name": name, "created_at": "2026-07-20T10:00:00Z"}]
    labels = {
        name: {
            **_managed_labels(stored, identity=stored.identity),
            "sbx.reuse-schema": "1",
            "sbx.reuse-identity": stored.reuse_identity,
            "sbx.force-reuse-identity": stored.force_reuse_identity,
            "sbx.workspace-mode": pre_git_policy.mode.value,
        }
    }
    dependencies = _selection_dependencies(records, labels)

    unchanged, existing = select_microsandbox_plan(
        requested,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )
    assert existing is False
    assert unchanged is requested

    selected, existing = select_microsandbox_plan(
        requested,
        selector=None,
        reuse_pre_git_live_workspace=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is True
    assert selected.sandbox_name == name
    assert selected.workspace_policy is not None
    assert selected.workspace_policy.mode is WorkspaceMode.LIVE_NON_GIT


def test_force_on_labeled_sandbox_changes_only_workspace_mode(tmp_path):
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True)
    isolated_policy = plan_workspace(str(tmp_path))
    live_policy = plan_workspace(str(tmp_path), no_git_isolation=True)
    layout = StateLayout(str(tmp_path / "state"))
    stored = _plan(
        tmp_path, workspace_policy=isolated_policy, state_layout=layout
    )
    requested = _plan(
        tmp_path, workspace_policy=live_policy, state_layout=layout
    )
    assert stored.force_reuse_identity == requested.force_reuse_identity
    name = "sbx-labeled-isolated"
    labels = {
        name: {
            **_managed_labels(stored, identity=stored.identity),
            "sbx.reuse-schema": "1",
            "sbx.reuse-identity": stored.reuse_identity,
            "sbx.force-reuse-identity": stored.force_reuse_identity,
            "sbx.workspace-mode": isolated_policy.mode.value,
        }
    }
    dependencies = _selection_dependencies([{"name": name}], labels)

    selected, existing = select_microsandbox_plan(
        requested,
        selector=name,
        force_workspace_mode=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is True
    assert selected.workspace_policy is not None
    assert selected.workspace_policy.mode is isolated_policy.mode

    with pytest.raises(InfrastructureFailure, match="stable reuse configuration"):
        select_microsandbox_plan(
            replace(requested, force_reuse_identity="f" * 64),
            selector=name,
            force_workspace_mode=True,
            executable="/usr/bin/msb",
            environment={},
            dependencies=dependencies,
        )

    selected, existing = select_microsandbox_plan(
        replace(requested, force_reuse_identity="f" * 64),
        selector=name,
        force_workspace_mode=True,
        reuse_selected_configuration=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=dependencies,
    )

    assert existing is True
    assert selected.workspace_policy is not None
    assert selected.workspace_policy.mode is isolated_policy.mode


def test_unique_selector_can_select_a_sandbox_from_another_workspace(tmp_path):
    plan = _plan(tmp_path)
    records = [{"name": "sbx-other-74862ed911fe", "created_at": "2026-07-19T10:00:00Z"}]
    labels = {
        records[0]["name"]: _managed_labels(
            plan,
            identity="4" * 64,
            host_cwd="/another/project",
            guest_cwd="/workspace/other",
        )
    }

    selected, existing = select_microsandbox_plan(
        plan,
        selector="7486",
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is True
    assert selected.sandbox_name == records[0]["name"]
    assert selected.host_cwd == "/another/project"
    assert selected.cwd == "/workspace/other"


def test_named_selection_normalizes_selector_before_matching_provider_names(
    tmp_path,
):
    plan = _plan(tmp_path)
    name = "sbx-café"
    labels = {name: _managed_labels(plan, identity="4" * 64)}

    selected, existing = select_microsandbox_plan(
        plan,
        selector="sbx-cafe\u0301",
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": name, "created_at": "2026-07-19T10:00:00Z"}],
            labels,
        ),
    )

    assert existing is True
    assert selected.sandbox_name == name


def test_named_selection_does_not_inspect_unrelated_inventory(tmp_path):
    plan = _plan(tmp_path)
    target = "sbx-café"
    records = [
        {"name": target, "created_at": "2026-07-19T10:00:00Z"},
        *(
            {
                "name": f"unrelated-{index}",
                "created_at": "2026-07-18T10:00:00Z",
            }
            for index in range(255)
        ),
    ]
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            output = json.dumps(records)
        elif argv[-1] == target:
            output = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": _managed_labels(
                            plan, identity="4" * 64
                        )
                    },
                }
            )
        else:
            raise AssertionError(f"unexpected unrelated inspection: {argv!r}")
        return subprocess.CompletedProcess(argv, 0, output, "")

    selected, existing = select_microsandbox_plan(
        plan,
        selector="sbx-cafe\u0301",
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert existing is True
    assert selected.sandbox_name == target
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", target),
    ]


def test_ambiguous_selector_is_disambiguated_by_current_workspace(tmp_path):
    plan = _plan(tmp_path)
    records = [
        {"name": "sbx-project-ab11", "created_at": "2026-07-18T10:00:00Z"},
        {"name": "sbx-other-ab22", "created_at": "2026-07-19T10:00:00Z"},
    ]
    labels = {
        records[0]["name"]: _managed_labels(plan, identity="5" * 64),
        records[1]["name"]: _managed_labels(
            plan, identity="6" * 64, host_cwd="/another/project"
        ),
    }

    selected, _existing = select_microsandbox_plan(
        plan,
        selector="ab",
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert selected.sandbox_name == records[0]["name"]


def test_selector_remains_ambiguous_with_multiple_current_workspace_matches(tmp_path):
    plan = _plan(tmp_path)
    records = [
        {"name": "sbx-project-ab11", "created_at": "2026-07-18T10:00:00Z"},
        {"name": "sbx-project-ab22", "created_at": "2026-07-19T10:00:00Z"},
    ]
    labels = {
        record["name"]: _managed_labels(plan, identity=str(index) * 64)
        for index, record in enumerate(records, start=7)
    }

    with pytest.raises(InfrastructureFailure, match="ambiguous"):
        select_microsandbox_plan(
            plan,
            selector="ab",
            executable="/usr/bin/msb",
            environment={},
            dependencies=_selection_dependencies(records, labels),
        )


def test_provider_command_inspects_then_executes_with_inherited_io():
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Running"}', "")
        return subprocess.CompletedProcess(argv, 23, "", "")

    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "echo", "hi"),
        executable="/usr/bin/msb",
        inspect_target="box",
        environment={"TOKEN": "value"},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert calls[0][0] == ("/usr/bin/msb", "inspect", "--format", "json", "box")
    assert calls[0][1]["capture_output"] is True
    assert calls[1][0] == (
        "/usr/bin/msb",
        "exec",
        "--no-tty",
        "box",
        "--",
        "echo",
        "hi",
    )
    assert calls[1][1] == {
        "env": {"TOKEN": "value"},
        "check": False,
    }
    assert outcome.exit_code == 23


def test_provider_exec_resolves_unique_name_fragment_after_cwd_inventory():
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1:] == ("list", "--format", "json"):
            return subprocess.CompletedProcess(
                argv,
                0,
                '[{"name":"sbx-project-587fcb38c2ec"}]',
                "",
            )
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Running"}', "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    execute_provider_command(
        (
            "exec",
            "--no-tty",
            "--env",
            "VALUE=587",
            "587",
            "--",
            "echo",
            "587",
        ),
        executable="/usr/bin/msb",
        inspect_target="587",
        selector="587",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        (
            "/usr/bin/msb",
            "inspect",
            "--format",
            "json",
            "sbx-project-587fcb38c2ec",
        ),
        (
            "/usr/bin/msb",
            "exec",
            "--no-tty",
            "--env",
            "VALUE=587",
            "sbx-project-587fcb38c2ec",
            "--",
            "echo",
            "587",
        ),
    ]


def test_provider_exec_rejects_ambiguous_name_fragment_after_read_only_cwd_inventory():
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(
            argv,
            0,
            '[{"name":"sbx-one-587a"},{"name":"sbx-two-587b"}]',
            "",
        )

    with pytest.raises(
        InfrastructureFailure,
        match=(
            "Sandbox selector '587' is ambiguous: "
            "sbx-one-587a, sbx-two-587b"
        ),
    ):
        execute_provider_command(
            ("exec", "--no-tty", "587", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="587",
            selector="587",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        (
            "/usr/bin/msb",
            "inspect",
            "--format",
            "json",
            "sbx-one-587a",
        ),
        (
            "/usr/bin/msb",
            "inspect",
            "--format",
            "json",
            "sbx-two-587b",
        ),
    ]


def test_provider_exec_normalizes_selector_before_matching_provider_names():
    calls = []
    name = "sbx-café"

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": name}])
        else:
            stdout = '{"status":"Running"}'
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    outcome = execute_provider_command(
        ("exec", "--no-tty", "sbx-cafe\u0301", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="sbx-cafe\u0301",
        selector="sbx-cafe\u0301",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert outcome.exit_code == 0
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", name),
        ("/usr/bin/msb", "exec", "--no-tty", name, "--", "true"),
    ]


def test_provider_unique_fragment_does_not_inspect_unrelated_inventory():
    target = "sbx-target"
    records = [
        {"name": target},
        *({"name": f"unrelated-{index}"} for index in range(255)),
    ]
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            output = json.dumps(records)
        elif argv[1] == "inspect":
            assert argv[-1] == target
            output = '{"status":"Running"}'
        else:
            output = ""
        return subprocess.CompletedProcess(argv, 0, output, "")

    outcome = execute_provider_command(
        ("exec", "--no-tty", "target", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="target",
        selector="target",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert outcome.exit_code == 0
    assert [
        call for call in calls if call[1] == "inspect"
    ] == [
        ("/usr/bin/msb", "inspect", "--format", "json", target)
    ]


@pytest.mark.parametrize("singular", [False, True])
def test_provider_directory_selector_is_normalized_before_inventory_loading(
    tmp_path, singular
):
    directory = tmp_path / "café"
    directory.mkdir()
    selector = str(tmp_path / "cafe\u0301")
    records = [{"name": "box"}]
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps(records)
        else:
            stdout = json.dumps(
                {
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(directory),
                        }
                    }
                }
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    _records, names = microsandbox_backend._resolve_selector(
        run,
        ("/usr/bin/msb",),
        {},
        selector,
        singular=singular,
        current_directory=str(tmp_path),
    )

    assert names == ["box"]
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", "box"),
    ]


def test_provider_ambiguity_diagnostic_sanitizes_candidate_names():
    records = [{"name": "box-one\n\x1b"}, {"name": "box-two"}]

    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    with pytest.raises(InfrastructureFailure) as caught:
        execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="box",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert str(caught.value).endswith(
        "Sandbox selector 'box' is ambiguous: box-one??, box-two"
    )
    assert "\n" not in str(caught.value)
    assert "\x1b" not in str(caught.value)


def test_provider_exec_prefers_sole_current_directory_fragment_match():
    calls = []
    local_name = "sbx-libresbx-690afddee667"

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list" and "--label" not in argv:
            stdout = json.dumps(
                [
                    {"name": "sbx-helloworld-7f1d54db69f3"},
                    {"name": local_name},
                    {"name": "sbx-turnkey2-b69450b5e8e1"},
                ]
            )
        elif argv[1] == "list":
            assert argv[-4:] == (
                "--label",
                "sbx.managed=true",
                "--label",
                f"sbx.host-cwd={os.path.realpath('/home/z/projects/libresbx')}",
            )
            stdout = json.dumps([{"name": local_name}])
        elif argv[1] == "inspect":
            assert argv[-1] == local_name
            stdout = '{"status":"Running"}'
        else:
            assert argv[1] == "exec"
            assert local_name in argv
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    execute_provider_command(
        ("exec", "--no-tty", "69", "--", "codex"),
        executable="/usr/bin/msb",
        inspect_target="69",
        selector="69",
        current_directory="/home/z/projects/libresbx",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert [call[1] for call in calls] == ["list", "list", "inspect", "exec"]


def test_port_selector_reuses_local_fragment_disambiguation():
    calls = []
    local_name = "sbx-libresbx-690afddee667"

    def run(argv, **_kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if "--label" not in argv:
            output = json.dumps(
                [
                    {"name": "sbx-other-690000000000"},
                    {"name": local_name},
                ]
            )
        else:
            output = json.dumps([{"name": local_name}])
        return subprocess.CompletedProcess(argv, 0, output, "")

    assert microsandbox_backend.resolve_port_sandbox(
        "69",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        current_directory="/project",
    ) == local_name
    assert [call[1] for call in calls] == ["list"]


def test_port_selector_rejects_root_even_if_provider_has_root_owner():
    calls = []

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(
            argv,
            0,
            json.dumps([{"name": "root-owned"}]),
            "",
        )

    with pytest.raises(SandboxResolutionError) as caught:
        microsandbox_backend.resolve_port_sandbox(
            "/",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            current_directory="/project",
        )

    assert caught.value.reason is SandboxResolutionReason.INVALID
    assert calls == []


def test_port_selector_local_ambiguity_beats_global_exact():
    calls = []
    local_names = ("local-box-one", "local-box-two")

    def run(argv, **_kwargs):
        argv = tuple(argv)
        calls.append(argv)
        output = json.dumps(
            [{"name": name} for name in local_names]
            if "--label" in argv
            else [{"name": "box"}, *({"name": name} for name in local_names)]
        )
        return subprocess.CompletedProcess(argv, 0, output, "")

    with pytest.raises(SandboxResolutionError) as caught:
        microsandbox_backend.resolve_port_sandbox(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            current_directory="/project",
        )

    assert caught.value.reason is SandboxResolutionReason.AMBIGUOUS
    assert caught.value.candidates == local_names
    assert [call[1] for call in calls] == ["list"]


def test_port_selector_one_local_match_beats_global_exact():
    calls = []

    def run(argv, **_kwargs):
        argv = tuple(argv)
        calls.append(argv)
        output = json.dumps(
            [{"name": "local-box"}]
            if "--label" in argv
            else [{"name": "box"}, {"name": "local-box"}]
        )
        return subprocess.CompletedProcess(argv, 0, output, "")

    assert microsandbox_backend.resolve_port_sandbox(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        current_directory="/project",
    ) == "local-box"
    assert [call[1] for call in calls] == ["list"]


@pytest.mark.parametrize(
    ("selector", "global_names", "expected"),
    [
        ("box", ("box", "other-box"), "box"),
        ("needle", ("prefix-needle", "other"), "prefix-needle"),
    ],
)
def test_port_selector_falls_back_to_global_when_local_has_no_match(
    selector, global_names, expected
):
    calls = []

    def run(argv, **_kwargs):
        argv = tuple(argv)
        calls.append(argv)
        output = json.dumps(
            [{"name": "unrelated"}]
            if "--label" in argv
            else [{"name": name} for name in global_names]
        )
        return subprocess.CompletedProcess(argv, 0, output, "")

    assert microsandbox_backend.resolve_port_sandbox(
        selector,
        run=run,
        executable="/usr/bin/msb",
        environment={},
        current_directory="/project",
    ) == expected
    assert [call[1] for call in calls] == ["list", "list"]


def test_port_selector_preserves_fragment_ambiguity():
    names = ("box-one", "box-two")

    def run(argv, **_kwargs):
        argv = tuple(argv)
        if argv[1] == "list":
            output = json.dumps(
                [] if "--label" in argv else [{"name": name} for name in names]
            )
        else:
            output = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": "/elsewhere",
                        }
                    },
                }
            )
        return subprocess.CompletedProcess(argv, 0, output, "")

    with pytest.raises(SandboxResolutionError) as caught:
        microsandbox_backend.resolve_port_sandbox(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            current_directory="/project",
        )

    assert caught.value.reason is SandboxResolutionReason.AMBIGUOUS
    assert caught.value.candidates == names


def test_provider_exec_reinterprets_unmatched_selector_as_local_command(tmp_path):
    calls = []
    local_name = "sbx-turnkey2-b69450b5e8e1"

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": local_name}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(tmp_path),
                        }
                    },
                }
            )
        else:
            assert argv == (
                "/usr/bin/msb",
                "exec",
                "--no-tty",
                local_name,
                "--",
                "/bin/bash",
            )
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    execute_provider_command(
        ("exec", "--no-tty", ".", "--", "/bin/bash"),
        executable="/usr/bin/msb",
        inspect_target=".",
        selector=".",
        selector_optional=True,
        current_directory=str(tmp_path),
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert [call[1] for call in calls] == ["list", "inspect", "inspect", "exec"]


def test_provider_exec_falls_back_to_local_command_with_arguments(tmp_path):
    calls = []
    local_name = "sbx-turnkey2-b69450b5e8e1"

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": local_name}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(tmp_path),
                        }
                    },
                }
            )
        else:
            assert argv == (
                "/usr/bin/msb",
                "exec",
                "--no-tty",
                local_name,
                "--",
                "python3",
                "-V",
            )
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    execute_provider_command(
        ("exec", "--no-tty", "python3", "--", "-V"),
        executable="/usr/bin/msb",
        inspect_target="python3",
        selector="python3",
        selector_optional=True,
        current_directory=str(tmp_path),
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert [call[1] for call in calls] == [
        "list",
        "list",
        "inspect",
        "inspect",
        "exec",
    ]


@pytest.mark.parametrize(
    ("provider", "labels"),
    [
        (
            "Codex",
            {"sbx.codex-auth-mode": "oauth", "sbx.codex-boundary-schema": "1"},
        ),
        (
            "Claude",
            {"sbx.claude-auth-mode": "oauth", "sbx.claude-boundary-schema": "1"},
        ),
    ],
)
def test_forced_lifecycle_oauth_schema_admission_warns_and_continues(
    provider, labels, capsys
):
    inspected = microsandbox_backend._InspectedSandbox(
        name="sbx-legacy",
        status="Running",
        labels=labels,
    )

    microsandbox_backend._require_lifecycle_oauth_admission(
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("legacy forced admission must not probe version")
        ),
        "/usr/bin/msb",
        {},
        inspected,
        force_incompatible=True,
    )

    warning = capsys.readouterr().err
    assert f"incompatible {provider} OAuth credential boundary" in warning
    assert "Continuing because --force was supplied" in warning


def test_unforced_lifecycle_oauth_guidance_preserves_user_selector():
    resolved = "sbx-libresbx-690afddee667"

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": resolved}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.codex-auth-mode": "oauth",
                            "sbx.codex-boundary-schema": "1",
                        }
                    },
                }
            )
        else:
            raise AssertionError(argv)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda *_args: None,
        revalidate_isolated=lambda *_args: None,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lambda _isolated: nullcontext(),
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda _isolated: _empty_sync_result(),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        **_unused_workload_hooks(),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        execute_provider_command(
            ("exec", "--no-tty", "690", "--", "codex"),
            executable="/usr/bin/msb",
            inspect_target="690",
            selector="690",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
            lifecycle_hooks=hooks,
        )

    assert "`sbx exec --force 690 -- codex`" in caught.value.message
    assert f"sbx exec --force {resolved}" not in caught.value.message
    assert "msb rm" not in caught.value.message


def test_inventory_json_filters_names_and_overwrites_typed_owned_fields(capsys):
    long_image = "node:" + "x" * 120
    records = [
        {
            "name": "box-one",
            "status": "Running",
            "image": long_image,
            "sessions": "provider-value",
            "dirty": False,
            "extra": {"kept": True},
            "provider-text": "\x1b[31mfull界",
        },
        {"name": "box-two", "status": "Stopped", "sessions": 99, "dirty": "yes"},
        {"name": ""},
        {"name": None},
        {"name": 7},
        {"status": "Running"},
    ]
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        assert argv[1] == "inspect"
        return subprocess.CompletedProcess(
            argv,
            0,
            json.dumps(
                {
                    "status": "Running",
                    "active_config": {"labels": {"inventory-name": argv[-1]}},
                }
            ),
            "",
        )

    session_queries = []

    def sessions(name):
        session_queries.append(name)
        return 4

    hooks = MicrosandboxInventoryHooks(
        sessions=sessions,
        dirty=lambda name, _status, _labels: (
            DirtyState.YES
            if name == "box-one"
            else DirtyState.NOT_APPLICABLE
        ),
    )

    outcome = execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=hooks,
        list_output=ListOutput.JSON,
    )

    assert outcome.exit_code == 0
    assert json.loads(capsys.readouterr().out) == [
        {
            "name": "box-one",
            "status": "Running",
            "image": long_image,
            "sessions": 4,
            "dirty": "yes",
            "extra": {"kept": True},
            "provider-text": "\x1b[31mfull界",
        },
        {
            "name": "box-two",
            "status": "Stopped",
            "sessions": None,
            "dirty": "n/a",
        },
    ]
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", "box-one"),
        ("/usr/bin/msb", "inspect", "--format", "json", "box-two"),
    ]
    assert session_queries == ["box-one"]


@pytest.mark.parametrize(
    ("inspection", "expected_dirty"),
    [
        ({"status": "Running"}, "unknown"),
        ({"status": "Running", "active_config": []}, "unknown"),
        (
            {
                "status": "Running",
                "active_config": {"labels": ["not", "a", "mapping"]},
            },
            "unknown",
        ),
        ({"status": "Running", "active_config": {}}, "n/a"),
        ({"status": "Running", "active_config": {"labels": {}}}, "n/a"),
        ({"status": "Stopped", "config": {}}, "n/a"),
        ({"status": "Stopped", "config": {"labels": {}}}, "n/a"),
        (
            {"status": "Stopped", "config": {"labels": "malformed"}},
            "unknown",
        ),
    ],
)
def test_inventory_inspect_config_distinguishes_unknown_from_unmanaged(
    inspection, expected_dirty, capsys
):
    def run(argv, **kwargs):
        stdout = (
            json.dumps([{"name": "box", "status": inspection["status"]}])
            if argv[1] == "list"
            else json.dumps(inspection)
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=MicrosandboxInventoryHooks(
            sessions=lambda _name: 0,
            dirty=lambda _name, _status, labels: (
                DirtyState.NOT_APPLICABLE
                if labels == {}
                else pytest.fail(f"unexpected labels: {labels!r}")
            ),
        ),
        list_output=ListOutput.JSON,
    )

    assert json.loads(capsys.readouterr().out) == [
        {
            "name": "box",
            "status": inspection["status"],
            "sessions": 0 if inspection["status"] == "Running" else None,
            "dirty": expected_dirty,
        }
    ]


def _managed_docker_inventory_run(argv, **_kwargs):
    argv = tuple(argv)
    if argv[1] == "list":
        return subprocess.CompletedProcess(
            argv,
            0,
            json.dumps(
                [{"name": "docker-box", "status": "Running", "image": "codex"}]
            ),
            "",
        )
    assert argv[1] == "inspect"
    return subprocess.CompletedProcess(
        argv,
        0,
        json.dumps(
            {
                "status": "Running",
                "active_config": {
                    "labels": {
                        "sbx.docker-schema": "1",
                        "sbx.docker-effective": "on",
                        "sbx.docker-volume": "libresbx-docker-observed",
                    },
                    "mounts": [
                        {
                            "type": "Named",
                            "name": "libresbx-docker-observed",
                            "guest": "/var/lib/docker",
                            "options": {"readonly": False},
                        }
                    ],
                },
            }
        ),
        "",
    )


def test_inventory_docker_metadata_does_not_probe_guest_daemon(capsys):
    execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        environment={},
        dependencies=MicrosandboxDependencies(
            run=_managed_docker_inventory_run,
            bounded_run=lambda *_args, **_kwargs: pytest.fail(
                "Docker inventory must not execute a guest command"
            ),
            monotonic=lambda: pytest.fail(
                "Docker inventory must not start a probe deadline"
            ),
            sleep=lambda _duration: pytest.fail(
                "Docker inventory must not retry a guest probe"
            ),
        ),
        inventory_hooks=MicrosandboxInventoryHooks(
            sessions=lambda _name: 0,
            dirty=lambda _name, _status, _labels: DirtyState.NO,
        ),
        list_output=ListOutput.JSON,
    )
    docker = json.loads(capsys.readouterr().out)[0]["libresbx"]["docker"]
    assert docker == {
        "state": "available",
        "logical_capacity": None,
        "physical_allocation": "not-observable",
        "mount": "/var/lib/docker",
        "volume": "libresbx-docker-observed",
        "init_source": None,
    }


def test_inventory_quiet_sanitizes_names_without_running_evidence_probes(capsys):
    records = [
        {"name": "box\n\x1b\t界e\u0301"},
        {"name": ""},
        {"name": None},
        {"status": "Running"},
    ]

    def run(argv, **kwargs):
        assert tuple(argv) == ("/usr/bin/msb", "list", "--format", "json")
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    hooks = MicrosandboxInventoryHooks(
        sessions=lambda _name: pytest.fail("quiet mode requested session evidence"),
        dirty=lambda _name, _status, _labels: pytest.fail(
            "quiet mode requested dirty evidence"
        ),
    )

    outcome = execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=hooks,
        list_output=ListOutput.QUIET,
    )

    assert outcome.exit_code == 0
    assert capsys.readouterr().out == "box????e?\n"


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (
            {"sbx.managed": "true", "sbx.host-cwd": "/host/project with spaces",
             "sbx.cwd": "/guest/project"},
            "/host/project with spaces",
        ),
        ({"sbx.managed": "true", "sbx.cwd": "/guest/only"}, "-"),
        ({"sbx.managed": "false", "sbx.host-cwd": "/host/other"}, "-"),
        ({"sbx.managed": "true", "sbx.host-cwd": "relative"}, "-"),
        ({"sbx.managed": "true", "sbx.host-cwd": 7}, "-"),
        (None, "-"),
    ],
)
def test_inventory_table_reuses_existing_inspection_for_host_cwd(
    labels, expected, capsys
):
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": "box", "status": "Stopped"}]), ""
            )
        return subprocess.CompletedProcess(
            argv, 1 if labels is None else 0,
            json.dumps({"active_config": {"labels": labels}}), "",
        )

    outcome = execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=MicrosandboxInventoryHooks(
            sessions=lambda _name: 0,
            dirty=lambda _name, _status, _labels: DirtyState.UNKNOWN,
        ),
        list_output=ListOutput.TABLE,
    )

    assert outcome.exit_code == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split()[-1] == "CWD"
    assert lines[1].endswith("  " + expected)
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", "box"),
    ]


def test_inventory_table_sanitizes_without_truncating_native_values(
    capsys,
):
    records = [
        {
            "name": "start\x1b\n\t界e\u0301" + "n" * 100,
            "status": "Run\x00ning" + "s" * 100,
            "image": "node\x7f界\u0301:" + "i" * 150,
        },
        {"name": "missing", "status": 3, "image": None},
        {"name": None, "status": "Running"},
        {"status": "Stopped"},
    ]

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps(records)
        else:
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {"labels": {
                        "sbx.managed": "true",
                        "sbx.host-cwd": "/project\n\x1b\t界e\u0301" + "p" * 150,
                    }},
                }
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    outcome = execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=MicrosandboxInventoryHooks(
            sessions=lambda _name: 12,
            dirty=lambda _name, _status, _labels: DirtyState.UNKNOWN,
        ),
        list_output=ListOutput.TABLE,
    )

    rendered = capsys.readouterr().out
    lines = rendered.splitlines()
    assert outcome.exit_code == 0
    assert tuple(lines[0].split()) == ("NAME", "AGE", "IMAGE", "STATUS", "CWD")
    assert len(lines) == 3
    assert all(
        character == "\n" or "\x20" <= character <= "\x7e"
        for character in rendered
    )
    assert "\x1b" not in rendered
    assert "?" in rendered
    assert "i" * 150 in rendered
    assert "/project????e?" + "p" * 150 in rendered
    assert "unknown" in lines[-1]


def test_inventory_table_tty_style_snapshot_is_applied_after_layout(
    monkeypatch, capsys
):
    created_at = "2026-07-26T09:15:23.216865324+00:00"
    age = microsandbox_backend._format_inventory_age(created_at)
    records = [
        {"name": "run", "status": "Running", "created_at": created_at},
        {"name": "stop", "status": "Stopped"},
        {"name": "unknown", "status": None},
        {"name": "paused", "status": "Paused"},
    ]

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps(records)
        else:
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    sessions = {"run": 1, "stop": 1}
    dirty = {
        "run": DirtyState.YES,
        "stop": DirtyState.UNKNOWN,
        "unknown": DirtyState.NOT_APPLICABLE,
        "paused": DirtyState.NO,
    }
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=MicrosandboxInventoryHooks(
            sessions=lambda name: sessions.get(name),
            dirty=lambda name, _status, _labels: dirty[name],
        ),
        list_output=ListOutput.TABLE,
    )

    assert capsys.readouterr().out == (
        "\x1b[36;1mNAME     AGE  IMAGE  STATUS      CWD\x1b[0m\n"
        f"run      {age:<3}  ?      \x1b[32;1mRunning 1*\x1b[0m  -\n"
        "stop     ?    ?      \x1b[2mStopped   \x1b[0m  -\n"
        "unknown  ?    ?      unknown     -\n"
        "paused   ?    ?      Paused      -\n"
    )


@pytest.mark.parametrize(
    ("age", "expected"),
    (
        (timedelta(seconds=59), "<1m"),
        (timedelta(minutes=37), "37m"),
        (timedelta(hours=9), "9h"),
        (timedelta(days=8), "8d"),
        (timedelta(days=35), "5w"),
        (timedelta(days=730), "2y"),
    ),
)
def test_inventory_uses_compact_session_age_format(age, expected):
    now = datetime(2026, 8, 4, 12, tzinfo=timezone.utc)

    assert microsandbox_backend._format_inventory_age(
        (now - age).isoformat(), now=now
    ) == expected


def test_inventory_table_renders_single_record():
    record = _InventoryRecord(
        provider={},
        name="box",
        status="Running",
        image="ubuntu",
        age="5d",
        sessions=0,
        dirty=DirtyState.NOT_APPLICABLE,
    )

    assert microsandbox_backend._render_inventory_table(
        [record], color=False
    ) == (
        "NAME  AGE  IMAGE   STATUS\n"
        "box   5d   ubuntu  Running\n"
    )


@pytest.mark.parametrize(
    ("status", "sessions", "expected"),
    (
        ("Running", None, "Running"),
        ("Running", 0, "Running"),
        ("Running", 2, "Running 2"),
        ("Stopped", 2, "Stopped"),
        ("Paused", 2, "Paused"),
    ),
)
def test_inventory_status_only_counts_known_running_workloads(
    status, sessions, expected
):
    record = _InventoryRecord(
        provider={},
        name="box",
        status=status,
        image="?",
        age="?",
        sessions=sessions,
        dirty=DirtyState.UNKNOWN,
    )

    assert _inventory_display_status(record) == expected


@pytest.mark.parametrize(
    ("tty", "environment"),
    [(False, {}), (True, {"NO_COLOR": ""})],
)
def test_inventory_table_is_plain_when_redirected_or_no_color(
    tty, environment, monkeypatch, capsys
):
    records = [{"name": "box", "status": "Running"}]

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps(records)
        else:
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(sys.stdout, "isatty", lambda: tty)
    execute_provider_command(
        ("list",),
        executable="/usr/bin/msb",
        selector="/",
        environment=environment,
        dependencies=MicrosandboxDependencies(run=run),
        inventory_hooks=MicrosandboxInventoryHooks(
            sessions=lambda _name: 0,
            dirty=lambda _name, _status, _labels: DirtyState.NOT_APPLICABLE,
        ),
        list_output=ListOutput.TABLE,
    )

    rendered = capsys.readouterr().out
    assert "\x1b" not in rendered
    assert re.sub(r" +", " ", rendered.splitlines()[0]) == (
        "NAME AGE IMAGE STATUS CWD"
    )


def test_forced_rm_acquires_reversed_selection_locks_in_sorted_order():
    events = []

    def run(argv, **kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box-b"}, {"name": "box-a"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Stopped", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def acquire(kind, name):
        token = f"{kind}:{name}"
        events.append(f"acquire:{token}")
        return token

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda _name, _labels: None,
        revalidate_isolated=lambda _name, _labels: None,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lambda _isolated: nullcontext(),
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda _isolated: _empty_sync_result(),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda _name, _result: None,
        report_explicit_sync=lambda _name, _result: None,
        report_stale_snapshot=lambda _name, _isolated: None,
        removed=lambda _isolated, _result: None,
        acquire_workload=lambda name: acquire("workload", name),
        acquire_removal_admission=lambda name: acquire("admission", name),
        try_acquire_workload_exclusive=lambda name: acquire("probe", name),
        acquire_workload_exclusive=lambda name: acquire("exclusive", name),
        removal_is_pending=lambda _name: False,
        release_lock=lambda token: events.append(f"release:{token}"),
    )

    outcome = execute_provider_command(
        ("rm", "--force"),
        executable="/usr/bin/msb",
        selector="box",
        selector_all=True,
        selector_force=True,
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert events == [
        "acquire:admission:box-a",
        "acquire:admission:box-b",
        "acquire:probe:box-a",
        "acquire:probe:box-b",
        "release:probe:box-b",
        "release:probe:box-a",
        "acquire:exclusive:box-a",
        "acquire:exclusive:box-b",
        "release:exclusive:box-b",
        "release:exclusive:box-a",
        "release:admission:box-b",
        "release:admission:box-a",
    ]


def test_forced_rm_releases_prior_locks_when_mid_acquisition_raises():
    events = []

    def run(argv, **kwargs):
        assert argv[1] == "list"
        return subprocess.CompletedProcess(
            argv, 0, json.dumps([{"name": "box-b"}, {"name": "box-a"}]), ""
        )

    def acquire(kind, name):
        token = f"{kind}:{name}"
        events.append(f"acquire:{token}")
        return token

    def probe(name):
        if name == "box-b":
            events.append("raise:probe:box-b")
            raise InfrastructureFailure("probe broke")
        return acquire("probe", name)

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda _name, _labels: None,
        revalidate_isolated=lambda _name, _labels: None,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lambda _isolated: nullcontext(),
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda _isolated: _empty_sync_result(),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda _name, _result: None,
        report_explicit_sync=lambda _name, _result: None,
        report_stale_snapshot=lambda _name, _isolated: None,
        removed=lambda _isolated, _result: None,
        acquire_workload=lambda name: acquire("workload", name),
        acquire_removal_admission=lambda name: acquire("admission", name),
        try_acquire_workload_exclusive=probe,
        acquire_workload_exclusive=lambda name: acquire("exclusive", name),
        removal_is_pending=lambda _name: False,
        release_lock=lambda token: events.append(f"release:{token}"),
    )

    with pytest.raises(InfrastructureFailure, match="probe broke"):
        execute_provider_command(
            ("rm", "--force"),
            executable="/usr/bin/msb",
            selector="box",
            selector_all=True,
            selector_force=True,
            dependencies=MicrosandboxDependencies(run=run),
            lifecycle_hooks=hooks,
        )

    assert events == [
        "acquire:admission:box-a",
        "acquire:admission:box-b",
        "acquire:probe:box-a",
        "raise:probe:box-b",
        "release:probe:box-a",
        "release:admission:box-b",
        "release:admission:box-a",
    ]


def _session_hooks(**overrides):
    values = {
        "load_isolated": lambda _name, _labels: None,
        "worktree_is_clean": lambda _isolated: True,
        "synchronization_lock": lambda _isolated: nullcontext(),
        "same_generation": lambda left, right: left is right,
        "synchronize_locked": lambda _isolated: _empty_sync_result(),
        "synchronize_inbound_locked": lambda *_args: InboundSyncResult(),
        "report_sync": lambda _name, _result: None,
        "report_explicit_sync": lambda _name, _result: None,
        "report_stale_snapshot": lambda _name, _isolated: None,
        "removed": lambda _isolated, _result: None,
        "acknowledge_session": lambda _name, _session: None,
        "retire_session_context": lambda _name, _session: None,
        "session_context_catalog_nonempty": lambda _name: False,
        **_unused_workload_hooks(),
    }
    values.update(overrides)
    return MicrosandboxLifecycleHooks(**values)


def test_successful_rm_runs_post_provider_port_cleanup():
    cleaned = []
    runner = LifecycleSyncRunner()
    hooks = _session_hooks(
        ports_removed=lambda name, labels: cleaned.append((name, dict(labels)))
    )

    outcome = execute_provider_command(
        ("rm",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert cleaned == [("box", runner.labels)]


def test_successful_stop_retires_ports_only_after_provider_success():
    cleaned = []
    runner = LifecycleSyncRunner()
    hooks = _session_hooks(
        ports_stopped=lambda name, labels: cleaned.append(
            (name, dict(labels), runner.status)
        )
    )

    outcome = execute_provider_command(
        ("stop",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert cleaned == [("box", runner.labels, "Stopped")]


def test_failed_stop_preserves_ports_without_post_provider_cleanup():
    cleaned = []
    runner = LifecycleSyncRunner(stop_returncode=9)

    outcome = execute_provider_command(
        ("stop",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=_session_hooks(
            ports_stopped=lambda name, labels: cleaned.append(name)
        ),
    )

    assert outcome.exit_code == 9
    assert cleaned == []


def test_successful_rm_retires_ports_before_removed_hook_failure():
    events = []
    runner = LifecycleSyncRunner()

    def fail_removed(*_args):
        events.append("removed")
        raise RuntimeError("removed hook failed")

    hooks = replace(
        _sync_hooks([], []),
        removed=fail_removed,
        ports_removed=lambda *_args: events.append("ports"),
    )

    with pytest.raises(RuntimeError, match="removed hook failed"):
        execute_provider_command(
            ("rm",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            lifecycle_hooks=hooks,
        )

    assert events == ["ports", "removed"]


def test_successful_rm_retires_ports_before_session_cleanup_failure():
    events = []

    def fail_session_cleanup(_name):
        events.append("sessions")
        raise RuntimeError("session cleanup failed")

    with pytest.raises(RuntimeError, match="session cleanup failed"):
        execute_provider_command(
            ("rm",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=LifecycleSyncRunner()),
            lifecycle_hooks=_session_hooks(
                clear_session_contexts=fail_session_cleanup,
                ports_removed=lambda *_args: events.append("ports"),
            ),
        )

    assert events == ["ports", "sessions"]


def test_failed_rm_retains_ports_without_post_provider_cleanup():
    cleaned = []

    class FailedRemovalRunner(LifecycleSyncRunner):
        def __call__(self, argv, **kwargs):
            if tuple(argv)[1] == "rm":
                return subprocess.CompletedProcess(argv, 9, "", "remove failed")
            return super().__call__(argv, **kwargs)

    outcome = execute_provider_command(
        ("rm",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=FailedRemovalRunner()),
        lifecycle_hooks=_session_hooks(
            ports_removed=lambda name, labels: cleaned.append(name)
        ),
    )

    assert outcome.exit_code == 9
    assert cleaned == []


def test_successful_rm_cleans_ports_before_owned_volume_cleanup_failure():
    cleaned = []
    runner = LifecycleSyncRunner()
    identity = "a" * 64
    volume = f"libresbx-docker-{identity}"
    runner.labels.update(
        {
            "sbx.identity": identity,
            "sbx.docker-schema": "2",
            "sbx.docker-effective": "on",
            "sbx.docker-volume": volume,
        }
    )
    original = runner.__call__

    def run(argv, **kwargs):
        if tuple(argv[1:3]) == ("volume", "rm"):
            return subprocess.CompletedProcess(argv, 1, "", "volume busy")
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": runner.status,
                        "active_config": {
                            "labels": runner.labels,
                            "mounts": [
                                {
                                    "type": "Named",
                                    "name": volume,
                                    "guest": "/var/lib/docker",
                                },
                                {"type": "Tmpfs", "guest": "/run"},
                            ],
                        },
                    }
                ),
                "",
            )
        return original(argv, **kwargs)

    with pytest.raises(InfrastructureFailure, match="Docker volume"):
        execute_provider_command(
            ("rm",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
            lifecycle_hooks=_session_hooks(
                ports_removed=lambda name, labels: cleaned.append(name)
            ),
        )

    assert cleaned == ["box"]


def test_terminal_autostop_invalidates_cached_selection_before_managed_run(
    tmp_path,
):
    events = []
    plan = _plan(tmp_path)
    labels = {
        **_managed_labels(plan, identity=plan.identity),
        "sbx.reuse-schema": "1",
        "sbx.reuse-identity": plan.reuse_identity,
        "sbx.preparation-revision": plan.preparation_revision,
        "sbx.creation": plan.creation_label,
    }
    current_status = "Running"

    def run(argv, **_kwargs):
        nonlocal current_status
        operation = argv[1]
        if operation == "list":
            events.append("list")
            stdout = json.dumps([{"name": plan.sandbox_name}])
        elif operation == "inspect":
            events.append(f"inspect:{current_status}")
            stdout = json.dumps(
                {
                    "status": current_status,
                    "active_config": (
                        {"labels": labels}
                        if current_status == "Running"
                        else None
                    ),
                    "config": {"labels": labels},
                }
            )
        else:
            events.append(operation)
            stdout = ""
            if operation == "stop":
                current_status = "Stopped"
            elif operation == "start":
                current_status = "Running"
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    class TerminalSessionTransport:
        pending = True

        def capture(self, sandbox, command, *, timeout, output_limit):
            label = command[3]
            if label == "libresbx-session-list":
                events.append("session:list")
                if not self.pending:
                    stdout = b""
                else:
                    document = json.dumps(
                        {
                            "version": 1,
                            "session_id": "1",
                            "sandbox": sandbox,
                            "command": "true",
                            "created_at": "2026-08-05T00:00:00+00:00",
                            "metadata": {},
                        }
                    ).encode()
                    stdout = b"\0".join(
                        (b"1", document, b"0", b"0", b"1", b"0")
                    ) + b"\0"
                return subprocess.CompletedProcess(command, 0, stdout, b"")
            if label == "libresbx-session-acknowledge":
                events.append("session:ack")
                self.pending = False
                return subprocess.CompletedProcess(command, 0, b"", b"")
            raise AssertionError(label)

    provider = LocalDtachSessionProvider(TerminalSessionTransport())
    session_id = SessionId("1")
    contexts = {
        session_id: SessionHostContext(
            sync_required=False,
            autostop=True,
        )
    }

    def mark_reconciled(_name, selected):
        contexts[selected] = replace(contexts[selected], reconciled=True)

    def mark_autostopped(_name, selected):
        contexts[selected] = replace(
            contexts[selected],
            reconciled=True,
            autostop_completed=True,
        )

    facts = MicrosandboxInvocationFacts()
    selected, existing = select_microsandbox_plan(
        plan,
        selector=plan.sandbox_name,
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        facts=facts,
    )
    assert existing is True
    hooks = _session_hooks(
        session_inventory=provider.reconcile_sessions,
        load_session_context=lambda _name, selected: contexts.get(selected),
        list_session_contexts=lambda _name: tuple(contexts.items()),
        mark_session_reconciled=mark_reconciled,
        mark_session_autostopped=mark_autostopped,
        acknowledge_session=provider.acknowledge_reconciled,
        retire_session_context=lambda _name, selected: contexts.pop(
            selected, None
        ),
    )
    session = MicrosandboxSession(
        selected,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
        facts=facts,
        existing=True,
    )

    outcome, reconciliation = coordinate_managed_workload(
        selected.sandbox_name,
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        workload=lambda _recovery: session.execute(),
        facts=facts,
    )

    assert outcome.exit_code == 0
    assert reconciliation == ReconciliationResult(())
    assert events == [
        "list",
        "inspect:Running",
        "session:list",
        "session:list",
        "session:ack",
        "stop",
        "inspect:Stopped",
        "start",
        "exec",
    ]


@pytest.mark.parametrize(
    "item",
    (
        ReconciliationItem(SessionId("1"), ReconciliationState.LIVE),
        ReconciliationItem(
            SessionId("1"),
            ReconciliationState.UNCERTAIN,
            uncertainty=SessionUncertainty(
                SessionUncertaintyReason.MALFORMED_STATE,
                "injected uncertainty",
            ),
        ),
    ),
)
def test_trusted_session_context_requires_live_or_uncertain_inventory(item):
    inventory_calls = 0

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        return ReconciliationResult((item,))

    context = SessionHostContext(sync_required=False, autostop=False)
    result = reconcile_detachable_sessions(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail("provider run is unexpected"),
        executable="/usr/bin/msb",
        environment={},
        hooks=_session_hooks(
            session_inventory=inventory,
            list_session_contexts=lambda _name: ((item.session_id, context),),
        ),
    )

    assert result == ReconciliationResult((item,))
    assert inventory_calls == 1


def test_new_trusted_session_context_after_workload_gets_fresh_inventory():
    session_id = SessionId("1")
    context = SessionHostContext(sync_required=False, autostop=False)
    contexts = {}
    inventory_calls = 0

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        return ReconciliationResult(
            (ReconciliationItem(session_id, ReconciliationState.LIVE),)
        )

    hooks = _session_hooks(
        session_inventory=inventory,
        list_session_contexts=lambda _name: tuple(contexts.items()),
    )
    facts = MicrosandboxInvocationFacts()
    facts._inspections["box"] = {
        "status": "Running",
        "active_config": {"labels": {}},
    }

    def workload(_recovery):
        contexts[session_id] = context
        return "executed"

    value, result = coordinate_managed_workload(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail("provider run is unexpected"),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        workload=workload,
        facts=facts,
    )

    assert value == "executed"
    assert result == ReconciliationResult(
        (ReconciliationItem(session_id, ReconciliationState.LIVE),)
    )
    assert inventory_calls == 1


def test_pending_session_start_forces_inventory_and_preserves_live_work():
    item = ReconciliationItem(SessionId("1"), ReconciliationState.LIVE)
    inventory_calls = 0

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        return ReconciliationResult((item,))

    result = reconcile_detachable_sessions(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail("provider run is unexpected"),
        executable="/usr/bin/msb",
        environment={},
        hooks=_session_hooks(
            session_inventory=inventory,
            list_session_contexts=lambda _name: (),
            session_context_catalog_nonempty=lambda _name: True,
        ),
    )

    assert result == ReconciliationResult((item,))
    assert inventory_calls == 1


def test_unknown_pending_start_capability_fails_safe_to_inventory():
    inventory_calls = 0

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        return ReconciliationResult(())

    result = reconcile_detachable_sessions(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail("provider run is unexpected"),
        executable="/usr/bin/msb",
        environment={},
        hooks=_session_hooks(
            session_inventory=inventory,
            list_session_contexts=lambda _name: (),
            session_context_catalog_nonempty=None,
        ),
    )

    assert result == ReconciliationResult(())
    assert inventory_calls == 2


@pytest.mark.parametrize(
    "entrypoint",
    ("sessions", "attach", "sync", "exec", "managed-run", "stop", "rm"),
)
def test_every_session_sensitive_entrypoint_reconciles_before_its_decision(
    entrypoint, monkeypatch, tmp_path
):
    events = []

    if entrypoint in {"sessions", "attach"}:
        session_id = SessionId("1")
        record = SessionRecord(
            sandbox="box",
            session_id=session_id,
            command="bash",
            created_at=datetime.now().astimezone(),
            liveness=SessionLiveness.LIVE,
            attachment=SessionAttachment.DETACHED,
        )

        class Provider:
            def reconcile_sessions(self, name):
                events.append(("reconcile", name))
                return ReconciliationResult(())

            def list_sessions(self, name):
                events.append(("list", name))
                return SessionInventory((record,), 1)

            def attach_terminal(self, name, selected, _terminal):
                events.append(("decision", "attach"))
                return SessionAttachResult.claimed(
                    SimpleNamespace(session_id=selected)
                )

        application = SessionApplication(
            lambda: (SandboxRecord("box", str(tmp_path)),), Provider()
        )
        if entrypoint == "sessions":
            application.sessions("box", current_directory=str(tmp_path))
            events[-1] = ("decision", "sessions")
        else:
            application.attach(
                "box",
                "1",
                TerminalSpec(24, 80, "xterm"),
                current_directory=str(tmp_path),
            )
        assert events[0] == ("reconcile", "box")
        assert events[-1] == ("decision", entrypoint)
        return

    if entrypoint == "managed-run":
        plan = _plan(tmp_path)
        records = [
            {"name": "box-one", "created_at": "2026-07-18T10:00:00Z"},
            {"name": "unrelated", "created_at": "2026-07-19T10:00:00Z"},
        ]
        labels = {
            records[0]["name"]: _managed_labels(plan, identity="1" * 64),
            records[1]["name"]: _managed_labels(
                plan, identity="2" * 64, host_cwd="/unrelated"
            ),
        }
        selected, existing = select_microsandbox_plan(
            plan,
            selector="box-one",
            executable="/usr/bin/msb",
            environment={},
            dependencies=_selection_dependencies(records, labels),
            reconcile_session=lambda name: (
                events.append(("reconcile", name))
                or ReconciliationResult(())
            ),
        )
        events.append(("decision", "managed-run"))
        assert existing is True
        assert selected.sandbox_name == "box-one"
        assert events == [
            ("reconcile", "box-one"),
            ("decision", "managed-run"),
        ]
        return

    def run(argv, **_kwargs):
        assert argv[1] == "list"
        return subprocess.CompletedProcess(
            argv, 0, json.dumps([{"name": "box"}]), ""
        )

    monkeypatch.setattr(
        microsandbox_backend,
        "_reconcile_detachable_sessions_with_recovery",
        lambda name, **_kwargs: (
            events.append(("reconcile", name)) or ReconciliationResult(())
        ),
    )
    def reconcile_then_decide(kind):
        microsandbox_backend._reconcile_detachable_sessions_with_recovery(
            "box"
        )
        events.append(("decision", kind))

    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_lifecycle_exec",
        lambda *_args, **_kwargs: (
            reconcile_then_decide("exec") or CommandOutcome(exit_code=0)
        ),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_lifecycle_sync",
        lambda *_args, **_kwargs: (
            reconcile_then_decide("sync")
            or MicrosandboxSyncOutcome(
                SyncDirectionState.COMPLETED,
                SyncDirectionState.COMPLETED,
                SyncRuntimeState.RUNNING,
            )
        ),
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_lifecycle_operation",
        lambda command, *_args, **_kwargs: (
            reconcile_then_decide(command) or CommandOutcome(exit_code=0)
        ),
    )
    operations = {
        "sync": (("sync",), {}),
        "exec": (
            ("exec", "--no-tty", "box", "--", "true"),
            {"inspect_target": "box"},
        ),
        "stop": (("stop",), {}),
        "rm": (("rm",), {}),
    }
    operation, options = operations[entrypoint]

    execute_provider_command(
        operation,
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=_session_hooks(),
        **options,
    )

    assert events == [
        ("reconcile", "box"),
        ("decision", entrypoint),
    ]


def test_final_detachable_session_syncs_once_then_rechecks_and_autostops(
    monkeypatch
):
    session_id = SessionId("1")
    exit = SessionExit(CommandOutcome(exit_code=0))
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id, ReconciliationState.PENDING, exit=exit
            ),
        )
    )
    inventories = iter((pending, ReconciliationResult(())))
    events = []

    def run(argv, **_kwargs):
        events.append(("provider", argv[1]))
        stdout = (
            json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
            if argv[1] == "inspect"
            else ""
        )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def synchronize(*_args, reason, **_kwargs):
        events.append(("sync", "box", reason))

    monkeypatch.setattr(
        microsandbox_backend, "_synchronize_lifecycle_target", synchronize
    )
    hooks = _session_hooks(
        load_isolated=lambda _name, _labels: object(),
        acquire_removal_admission=lambda name: (
            events.append(("admission", name)) or "admission"
        ),
        try_acquire_workload_exclusive=lambda name: (
            events.append(("exclusive", name)) or "exclusive"
        ),
        release_lock=lambda lock: events.append(("release", lock)),
        session_inventory=lambda name: (
            events.append(("inventory", name)) or next(inventories)
        ),
        load_session_context=lambda _name, _session: SessionHostContext(
            sync_required=True, autostop=True
        ),
        mark_session_reconciled=lambda name, session: events.append(
            ("reconciled", name, session.value)
        ),
        mark_session_autostopped=lambda name, session: events.append(
            ("autostopped", name, session.value)
        ),
        acknowledge_session=lambda name, session: events.append(
            ("acknowledged", name, session.value)
        ),
    )

    result = reconcile_detachable_sessions(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.work_items[0].state is ReconciliationState.RECONCILED
    assert events == [
        ("admission", "box"),
        ("inventory", "box"),
        ("exclusive", "box"),
        ("provider", "inspect"),
        ("sync", "box", "post-run"),
        ("reconciled", "box", "1"),
        ("inventory", "box"),
        ("acknowledged", "box", "1"),
        ("provider", "stop"),
        ("autostopped", "box", "1"),
        ("release", "exclusive"),
        ("release", "admission"),
    ]


@pytest.mark.parametrize("failure", ("missing-context", "sync", "second-live"))
def test_pending_reconciliation_never_autostops_or_replays_workload(
    failure, monkeypatch
):
    session_id = SessionId("1")
    exit = SessionExit(CommandOutcome(exit_code=0))
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id, ReconciliationState.PENDING, exit=exit
            ),
        )
    )
    live = ReconciliationResult(
        (ReconciliationItem(SessionId("2"), ReconciliationState.LIVE),)
    )
    inventories = iter((pending, live if failure == "second-live" else pending))
    events = []

    def sync(*_args, **_kwargs):
        events.append("sync")
        if failure == "sync":
            raise InfrastructureFailure("injected sync failure")

    monkeypatch.setattr(
        microsandbox_backend, "_synchronize_lifecycle_target", sync
    )
    hooks = _session_hooks(
        acquire_removal_admission=lambda _name: "admission",
        try_acquire_workload_exclusive=lambda _name: "exclusive",
        release_lock=lambda _lock: None,
        session_inventory=lambda _name: next(inventories),
        load_session_context=lambda _name, _session: (
            None
            if failure == "missing-context"
            else SessionHostContext(sync_required=True, autostop=True)
        ),
        load_isolated=lambda _name, _labels: object(),
        mark_session_reconciled=lambda _name, _session: events.append(
            "reconciled"
        ),
        mark_session_autostopped=lambda _name, _session: events.append(
            "autostop"
        ),
        report_session_pending=lambda _name, detail: events.append(detail),
    )

    reconcile_detachable_sessions(
        "box",
        run=lambda argv, **_kwargs: subprocess.CompletedProcess(
            argv,
            0,
            json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            ),
            "",
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert "autostop" not in events
    if failure == "missing-context":
        assert "sync" not in events
    elif failure == "sync":
        assert "reconciled" not in events
    else:
        assert events.count("sync") == 1


def test_acknowledgement_failure_never_autostops_or_loses_durable_mark():
    session_id = SessionId("1")
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id,
                ReconciliationState.PENDING,
                exit=SessionExit(CommandOutcome(exit_code=0)),
            ),
        )
    )
    events = []
    hooks = _session_hooks(
        acquire_removal_admission=lambda _name: "admission",
        try_acquire_workload_exclusive=lambda _name: "exclusive",
        release_lock=lambda _lock: None,
        session_inventory=lambda _name: pending,
        load_session_context=lambda _name, _session: SessionHostContext(
            sync_required=False, autostop=True
        ),
        mark_session_reconciled=lambda _name, _session: events.append(
            "durable-mark"
        ),
        acknowledge_session=lambda _name, _session: (
            events.append("ack")
            or (_ for _ in ()).throw(
                InfrastructureFailure("injected acknowledgement failure")
            )
        ),
        mark_session_autostopped=lambda *_args: events.append("autostop"),
        report_session_pending=lambda _name, _detail: events.append("pending"),
    )

    result = reconcile_detachable_sessions(
        "box",
        run=lambda argv, **_kwargs: (
            events.append("stop")
            or subprocess.CompletedProcess(argv, 0, "", "")
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.more_pending is True
    assert result.work_items[0].state is ReconciliationState.RECONCILED
    assert events == ["durable-mark", "ack", "pending"]


@pytest.mark.parametrize(
    ("context", "expected"),
    [
        (
            SessionHostContext(
                sync_required=True,
                autostop=False,
                reconciled=True,
            ),
            ["inventory", "inventory", "retire"],
        ),
        (
            SessionHostContext(
                sync_required=True,
                autostop=True,
                reconciled=True,
                autostop_completed=True,
            ),
            ["inventory", "inventory", "retire"],
        ),
    ],
)
def test_enumerated_context_finishes_cleanup_after_provider_evidence_is_gone(
    context, expected
):
    session_id = SessionId("1")
    events = []
    hooks = _session_hooks(
        session_inventory=lambda _name: (
            events.append("inventory") or ReconciliationResult(())
        ),
        list_session_contexts=lambda _name: ((session_id, context),),
        acknowledge_session=lambda *_args: events.append("ack"),
        retire_session_context=lambda *_args: events.append("retire"),
    )

    result = reconcile_detachable_sessions(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail(
            "completed context cleanup must not replay host effects"
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.more_pending is False
    assert events == expected


def test_enumerated_autostop_failure_remains_visibly_pending():
    session_id = SessionId("1")
    context = SessionHostContext(
        sync_required=True,
        autostop=True,
        reconciled=True,
    )
    events = []
    hooks = _session_hooks(
        session_inventory=lambda _name: ReconciliationResult(()),
        list_session_contexts=lambda _name: ((session_id, context),),
        mark_session_autostopped=lambda *_args: events.append("mark"),
        acknowledge_session=lambda *_args: events.append("ack"),
        retire_session_context=lambda *_args: events.append("retire"),
        report_session_pending=lambda *_args: events.append("pending"),
    )

    result = reconcile_detachable_sessions(
        "box",
        run=lambda argv, **_kwargs: subprocess.CompletedProcess(
            argv, 9, "", "stop failed"
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.more_pending is True
    assert events == ["pending"]


def test_reconciled_unattended_exit_is_not_synchronized_or_replayed_again():
    session_id = SessionId("1")
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id,
                ReconciliationState.PENDING,
                exit=SessionExit(CommandOutcome(exit_code=0)),
            ),
        )
    )
    inventories = iter((pending, ReconciliationResult(())))
    events = []
    hooks = _session_hooks(
        acquire_removal_admission=lambda _name: "admission",
        release_lock=lambda _lock: None,
        session_inventory=lambda _name: (
            events.append("inventory") or next(inventories)
        ),
        load_session_context=lambda _name, _session: SessionHostContext(
            sync_required=True,
            autostop=False,
            reconciled=True,
        ),
        acknowledge_session=lambda _name, _session: events.append("ack"),
    )

    result = reconcile_detachable_sessions(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail(
            "reconciled exit must not invoke the provider"
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.work_items[0].state is ReconciliationState.RECONCILED
    assert events == ["inventory", "inventory", "ack"]


@pytest.mark.parametrize("state", ("live", "uncertain"))
def test_provider_exec_syncs_with_live_session_but_blocks_uncertain_inventory(
    state,
):
    events = []
    isolated = object()
    session_id = SessionId("1")
    result = (
        ReconciliationResult(
            (ReconciliationItem(session_id, ReconciliationState.LIVE),)
        )
        if state == "live"
        else ReconciliationResult(
            (
                ReconciliationItem(
                    session_id,
                    ReconciliationState.UNCERTAIN,
                    uncertainty=SessionUncertainty(
                        SessionUncertaintyReason.PROVIDER_UNAVAILABLE,
                        "inventory unavailable",
                    ),
                ),
            )
        )
    )

    def run(argv, **_kwargs):
        events.append(argv[1])
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        load_isolated=lambda _name, _labels: isolated,
        session_inventory=lambda _name: result,
        synchronize_locked=lambda _isolated: (
            events.append("sync") or _empty_sync_result()
        ),
    )
    if state == "uncertain":
        with pytest.raises(InfrastructureFailure, match="uncertain"):
            execute_provider_command(
                ("exec", "--no-tty", "box", "--", "true"),
                executable="/usr/bin/msb",
                inspect_target="box",
                dependencies=MicrosandboxDependencies(run=run),
                lifecycle_hooks=hooks,
            )
        assert events == ["inspect"]
    else:
        outcome = execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="box",
            dependencies=MicrosandboxDependencies(run=run),
            lifecycle_hooks=hooks,
        )
        assert outcome.exit_code == 0
        assert events.count("exec") == 1
        assert events.count("sync") == 1


@pytest.mark.parametrize(
    ("configured", "override", "expected_stop"),
    [(True, None, True), (False, None, False), (True, False, False), (False, True, True)],
)
def test_provider_exec_honors_autostop_and_override(configured, override, expected_stop):
    events = []

    def run(argv, **_kwargs):
        events.append(argv[1])
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": "Running", "active_config": {"labels": {}}}),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        session_inventory=lambda _name: ReconciliationResult(()),
        exec_autostop=lambda _isolated, _labels: configured,
    )
    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="box",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
        exec_autostop_override=override,
    )
    assert outcome.exit_code == 0
    assert ("stop" in events) is expected_stop
    if expected_stop:
        assert events.index("exec") < events.index("stop")


def test_provider_exec_autostop_waits_for_active_workload():
    events = []

    def run(argv, **_kwargs):
        events.append(argv[1])
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": "Running", "active_config": {"labels": {}}}),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        session_inventory=lambda _name: ReconciliationResult(()),
        exec_autostop=lambda *_args: True,
        try_acquire_workload_exclusive=lambda _name: None,
    )
    execute_provider_command(
        ("exec", "box", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="box",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )
    assert "exec" in events
    assert "stop" not in events


def test_provider_exec_syncs_beside_an_active_workload():
    events = []
    isolated = object()

    def run(argv, **_kwargs):
        events.append(argv[1])
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        load_isolated=lambda *_args: isolated,
        session_inventory=lambda _name: ReconciliationResult(()),
        try_acquire_workload_exclusive=lambda _name: pytest.fail(
            "post-exec synchronization must not require workload exclusivity"
        ),
        synchronize_locked=lambda *_args: events.append("sync")
        or _empty_sync_result(),
    )

    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="box",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert events.count("exec") == 1
    assert events.count("sync") == 1


@pytest.mark.parametrize(
    ("consumes_runtime", "requires_workload_exclusive"),
    ((True, False), (False, True)),
)
def test_managed_coordinator_defers_exclusive_effect_beside_active_workload(
    consumes_runtime,
    requires_workload_exclusive,
):
    events = []
    hooks = _session_hooks(
        session_inventory=lambda _name: ReconciliationResult(()),
        try_acquire_workload_exclusive=lambda _name: None,
    )

    value, result = coordinate_managed_workload(
        "box",
        run=lambda argv, **_kwargs: subprocess.CompletedProcess(
            argv,
            0,
            json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            ),
            "",
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        workload=lambda _recovery: events.append("managed") or 7,
        coordinated_effect=microsandbox_backend._CoordinatedEffect(
            lambda: pytest.fail("exclusive effect must wait for peer workloads"),
            consumes_runtime=consumes_runtime,
            requires_workload_exclusive=requires_workload_exclusive,
        ),
    )

    assert value == 7
    assert result.ordinary_busy is True
    assert events == ["managed"]


@pytest.mark.parametrize(
    ("override", "expected_status"), [(None, "Stopped"), (False, "Running")]
)
def test_provider_exec_reconciles_before_and_after_workload_in_one_recovery(
    override, expected_status
):
    events = []
    current_status = "Stopped"

    def run(argv, **_kwargs):
        nonlocal current_status
        operation = argv[1]
        if operation == "inspect":
            events.append("inspect")
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            current_status = "Running"
            events.append(operation)
        elif operation == "stop":
            current_status = "Stopped"
            events.append("stop")
        elif operation == "exec":
            events.append("execute")
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        acquire_workload=lambda _name: (
            events.append("workload-admit") or "workload"
        ),
        acquire_removal_admission=lambda _name: (
            events.append("admission") or "admission"
        ),
        try_acquire_workload_exclusive=lambda _name: (
            events.append("zero") or "zero"
        ),
        release_lock=lambda lock: events.append(f"release:{lock}"),
        session_inventory=lambda _name: (
            events.append("inventory") or ReconciliationResult(())
        ),
    )

    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="box",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
        exec_autostop_override=override,
    )

    assert outcome.exit_code == 0
    assert events.count("start") == 1
    assert events.count("stop") == (1 if expected_status == "Stopped" else 0)
    assert events.index("inventory") < events.index("workload-admit")
    assert events.index("workload-admit") < events.index("execute")
    assert events.index("execute") < len(events) - 1 - events[::-1].index("inventory")
    assert current_status == expected_status


@pytest.mark.parametrize("autostop", (False, True))
@pytest.mark.parametrize(
    ("initial_status", "recovery_verb"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
def test_provider_exec_admits_terminal_sandbox_with_orphaned_host_context(
    autostop, initial_status, recovery_verb
):
    events = []
    current_status = initial_status
    session_id = SessionId("1")
    contexts = {
        session_id: SessionHostContext(
            sync_required=False,
            autostop=autostop,
        )
    }

    def run(argv, **_kwargs):
        nonlocal current_status
        operation = argv[1]
        events.append(operation)
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            current_status = "Running"
        elif operation == "stop":
            current_status = "Stopped"
        return subprocess.CompletedProcess(argv, 0, "", "")

    def mark_reconciled(_name, selected):
        contexts[selected] = replace(contexts[selected], reconciled=True)

    def mark_autostopped(_name, selected):
        contexts[selected] = replace(
            contexts[selected],
            reconciled=True,
            autostop_completed=True,
        )

    hooks = _session_hooks(
        session_inventory=lambda _name: ReconciliationResult(()),
        list_session_contexts=lambda _name: tuple(contexts.items()),
        mark_session_reconciled=mark_reconciled,
        mark_session_autostopped=mark_autostopped,
        retire_session_context=lambda _name, selected: contexts.pop(
            selected, None
        ),
        report_session_pending=lambda *_args: pytest.fail(
            "a terminal sandbox is evidence for the orphaned context"
        ),
    )

    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="box",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert events.count("exec") == 1
    assert events.count(recovery_verb) == 1
    assert events.count("stop") == 1
    assert contexts == {}
    assert current_status == "Stopped"


@pytest.mark.parametrize(
    ("status", "initial_recovery"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
@pytest.mark.parametrize("evidence", ("context-only", "provider-record"))
@pytest.mark.parametrize(
    ("stop_failure", "expected_execs", "expected_status"),
    (
        (None, 1, "Stopped"),
        ("pre", 0, "Running"),
        ("post", 1, "Running"),
    ),
)
def test_provider_exec_rearms_recovery_after_pre_session_autostop(
    status,
    initial_recovery,
    evidence,
    stop_failure,
    expected_execs,
    expected_status,
):
    provider_events = []
    current_status = status
    stop_calls = 0
    inventory_calls = 0
    context_present = True
    session_id = SessionId("1")
    context = SessionHostContext(
        sync_required=False,
        autostop=True,
        reconciled=evidence == "context-only",
    )
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id,
                ReconciliationState.PENDING,
                exit=SessionExit(CommandOutcome(exit_code=0)),
            ),
        )
    )

    def run(argv, **_kwargs):
        nonlocal current_status, stop_calls
        operation = argv[1]
        provider_events.append(operation)
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            current_status = "Running"
        elif operation == "stop":
            stop_calls += 1
            failed = stop_failure == (
                "pre" if stop_calls == 1 else "post"
            )
            if failed:
                return subprocess.CompletedProcess(
                    argv, 1, "", f"injected {stop_failure} stop failure"
                )
            current_status = "Stopped"
        return subprocess.CompletedProcess(argv, 0, "", "")

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        if evidence == "provider-record" and inventory_calls == 1:
            return pending
        return ReconciliationResult(())

    def retire_context(_name, _session):
        nonlocal context_present
        context_present = False

    hooks = _session_hooks(
        session_inventory=inventory,
        list_session_contexts=lambda _name: (
            ((session_id, context),)
            if context_present
            else ()
        ),
        load_session_context=lambda _name, _session: (
            context if context_present else None
        ),
        mark_session_reconciled=lambda *_args: None,
        mark_session_autostopped=lambda *_args: None,
        acknowledge_session=lambda *_args: None,
        retire_session_context=retire_context,
    )

    if stop_failure is None:
        outcome = execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="box",
            dependencies=MicrosandboxDependencies(run=run),
            lifecycle_hooks=hooks,
        )
        assert outcome.exit_code == 0
    else:
        with pytest.raises(InfrastructureFailure):
            execute_provider_command(
                ("exec", "--no-tty", "box", "--", "true"),
                executable="/usr/bin/msb",
                inspect_target="box",
                dependencies=MicrosandboxDependencies(run=run),
                lifecycle_hooks=hooks,
            )

    assert provider_events[1] == initial_recovery
    assert provider_events.count("exec") == expected_execs
    assert provider_events.count("stop") == (1 if stop_failure == "pre" else 2)
    expected_transitions = 1 if stop_failure == "pre" else 2
    assert (
        provider_events.count("start") + provider_events.count("restart")
        == expected_transitions
    )
    assert current_status == expected_status


@pytest.mark.parametrize(
    ("status", "recovery_verb"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
@pytest.mark.parametrize(
    "interruption",
    (KeyboardInterrupt, SystemExit, GeneratorExit),
)
@pytest.mark.parametrize("phase", ("inventory", "synchronization"))
def test_temporary_runtime_restores_on_base_exception(
    status, recovery_verb, interruption, phase
):
    operations = []
    isolated = object()

    def run(argv, **_kwargs):
        operation = argv[1]
        operations.append(operation)
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": status,
                        "config": {"labels": {}},
                        "active_config": None,
                    }
                ),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        load_isolated=lambda *_args: isolated,
        same_generation=lambda left, right: left is right,
    )
    inspected = microsandbox_backend._InspectedSandbox(
        "box", status, {}
    )

    with pytest.raises(interruption):
        if phase == "inventory":
            with microsandbox_backend._session_inventory_runtime(
                "box",
                run=run,
                executable="/usr/bin/msb",
                environment={},
                hooks=hooks,
            ):
                raise interruption()
        else:
            with microsandbox_backend._coordinated_locked_runtime(
                inspected,
                isolated,
                run=run,
                executable="/usr/bin/msb",
                environment={},
                hooks=hooks,
            ):
                raise interruption()

    assert operations.count(recovery_verb) == 1
    assert operations.count("stop") == 1


@pytest.mark.parametrize("phase", ("inventory", "synchronization"))
def test_restoration_cleanup_failure_preserves_interruption(phase):
    isolated = object()

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Stopped",
                        "config": {"labels": {}},
                        "active_config": None,
                    }
                ),
                "",
            )
        if argv[1] == "stop":
            return subprocess.CompletedProcess(
                argv, 1, "", "injected restoration failure"
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        load_isolated=lambda *_args: isolated,
        same_generation=lambda left, right: left is right,
    )
    inspected = microsandbox_backend._InspectedSandbox(
        "box", "Stopped", {}
    )

    with pytest.raises(KeyboardInterrupt) as raised:
        if phase == "inventory":
            with microsandbox_backend._session_inventory_runtime(
                "box",
                run=run,
                executable="/usr/bin/msb",
                environment={},
                hooks=hooks,
            ):
                raise KeyboardInterrupt()
        else:
            with microsandbox_backend._coordinated_locked_runtime(
                inspected,
                isolated,
                run=run,
                executable="/usr/bin/msb",
                environment={},
                hooks=hooks,
            ):
                raise KeyboardInterrupt()

    assert isinstance(raised.value.__cause__, InfrastructureFailure)


def test_explicit_sync_skips_both_directions_when_inventory_is_uncertain():
    session_id = SessionId("1")
    result = ReconciliationResult(
        (
            ReconciliationItem(
                session_id,
                ReconciliationState.UNCERTAIN,
                uncertainty=SessionUncertainty(
                    SessionUncertaintyReason.MALFORMED_STATE,
                    "tampered record",
                ),
            ),
        )
    )

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.workspace-mode": "isolated-git",
                            }
                        },
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    hooks = _session_hooks(
        load_isolated=lambda _name, _labels: object(),
        session_inventory=lambda _name: result,
        synchronize_locked=lambda _isolated: pytest.fail(
            "blocked explicit sync published guest refs"
        ),
        synchronize_inbound_locked=lambda *_args: pytest.fail(
            "blocked explicit sync published host refs"
        ),
    )
    outcome = microsandbox_backend._execute_lifecycle_sync(
        "box",
        run=run,
        guest_sync_run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert outcome.outbound is SyncDirectionState.SKIPPED
    assert outcome.inbound is SyncDirectionState.SKIPPED
    assert outcome.blocked_reason is SyncBlockedReason.UNCERTAIN_SESSION


def test_explicit_sync_runs_both_directions_beside_live_session():
    session_id = SessionId("1")
    isolated = object()
    events = []

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.workspace-mode": "isolated-git",
                            }
                        },
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    hooks = _session_hooks(
        load_isolated=lambda _name, _labels: isolated,
        session_inventory=lambda _name: ReconciliationResult(
            (ReconciliationItem(session_id, ReconciliationState.LIVE),)
        ),
        try_acquire_workload_exclusive=lambda _name: (
            events.append("probe-workload") or None
        ),
        acquire_workload=lambda _name: (
            events.append("acquire-workload") or "workload"
        ),
        release_lock=lambda lock: events.append(f"release-{lock}"),
        synchronize_locked=lambda _isolated: (
            events.append("outbound") or _empty_sync_result()
        ),
        synchronize_inbound_locked=lambda *_args: (
            events.append("inbound") or InboundSyncResult()
        ),
        run_sync_hooks_locked=lambda *_args: (
            events.append("hooks") or SyncHooksOutcome()
        ),
    )
    outcome = microsandbox_backend._execute_lifecycle_sync(
        "box",
        run=run,
        guest_sync_run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert outcome.succeeded
    assert events == [
        "probe-workload",
        "acquire-workload",
        "outbound",
        "inbound",
        "hooks",
        "release-workload",
    ]


def test_explicit_sync_runs_beside_detached_live_session_without_host_lease():
    session_id = SessionId("1")
    isolated = object()
    events = []

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.workspace-mode": "isolated-git",
                            }
                        },
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    hooks = _session_hooks(
        load_isolated=lambda _name, _labels: isolated,
        session_inventory=lambda _name: ReconciliationResult(
            (ReconciliationItem(session_id, ReconciliationState.LIVE),)
        ),
        try_acquire_workload_exclusive=lambda _name: (
            events.append("probe-workload") or "exclusive"
        ),
        acquire_removal_admission=lambda _name: "admission",
        acquire_workload=lambda _name: (
            events.append("acquire-workload") or "workload"
        ),
        release_lock=lambda lock: events.append(f"release-{lock}"),
        synchronize_locked=lambda _isolated: (
            events.append("outbound") or _empty_sync_result()
        ),
        synchronize_inbound_locked=lambda *_args: (
            events.append("inbound") or InboundSyncResult()
        ),
        run_sync_hooks_locked=lambda *_args: (
            events.append("hooks") or SyncHooksOutcome()
        ),
    )

    outcome = microsandbox_backend._execute_lifecycle_sync(
        "box",
        run=run,
        guest_sync_run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert outcome.succeeded
    assert events == [
        "probe-workload",
        "release-exclusive",
        "release-admission",
        "acquire-workload",
        "outbound",
        "inbound",
        "hooks",
        "release-workload",
    ]


def test_provider_exec_without_detachable_capability_keeps_existing_sync():
    syncs = []
    isolated = object()

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        load_isolated=lambda _name, _labels: isolated,
        synchronize_locked=lambda _isolated: (
            syncs.append("sync") or _empty_sync_result()
        ),
    )
    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "true"),
        executable="/usr/bin/msb",
        inspect_target="box",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert syncs == ["sync"]


@pytest.mark.parametrize(
    "effect_class",
    ("managed-run", "provider-exec", "explicit-sync"),
)
def test_ordinary_coordinated_effect_does_not_acquire_zero_workload_lock(
    effect_class,
):
    events = []
    hooks = _session_hooks(
        acquire_removal_admission=lambda _name: (
            events.append("admission-acquire") or "admission"
        ),
        try_acquire_workload_exclusive=lambda _name: (
            events.append("zero-acquire") or "zero"
        ),
        release_lock=lambda lock: events.append(f"release:{lock}"),
        session_inventory=lambda _name: (
            events.append("inventory") or ReconciliationResult(())
        ),
    )

    effect = microsandbox_backend._CoordinatedEffect(
        lambda: events.append(f"effect:{effect_class}")
    )
    result = (
        microsandbox_backend._reconcile_detachable_sessions_with_recovery(
            "box",
            run=lambda argv, **_kwargs: subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            ),
            executable="/usr/bin/msb",
            environment={},
            hooks=hooks,
            coordinated_effect=effect,
        )
    )

    assert result.more_pending is False
    assert events == [
        "admission-acquire",
        "inventory",
        "inventory",
        f"effect:{effect_class}",
        "release:admission",
    ]


@pytest.mark.parametrize(
    ("status", "recovery"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
def test_session_inventory_recovers_before_guest_probe_and_restores(
    status, recovery
):
    events = []
    current_status = status

    def run(argv, **_kwargs):
        nonlocal current_status
        operation = argv[1]
        events.append(operation)
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            current_status = "Running"
        elif operation == "stop":
            current_status = "Stopped"
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = _session_hooks(
        session_inventory=lambda _name: (
            events.append("inventory") or ReconciliationResult(())
        ),
    )
    result = (
        microsandbox_backend._reconcile_detachable_sessions_with_recovery(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            hooks=hooks,
        )
    )

    assert result == ReconciliationResult(())
    assert events == [
        "inspect",
        recovery,
        "inventory",
        "inventory",
        "stop",
    ]
    assert current_status == "Stopped"


def test_session_inventory_recovery_failure_uses_sanitized_start_stderr():
    calls = []

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": "Stopped", "config": {"labels": {}}}),
                "",
            )
        if argv[1] == "start":
            return subprocess.CompletedProcess(
                argv, 1, "", "agent startup failed\x1b[31m"
            )
        assert argv[1] == "logs"
        return subprocess.CompletedProcess(argv, 1, "", "log read failed")

    with pytest.raises(InfrastructureFailure) as raised:
        with microsandbox_backend._session_inventory_runtime(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            hooks=_session_hooks(),
        ):
            pytest.fail("failed recovery must not expose guest inventory")

    assert str(raised.value) == (
        "Could not temporarily start sandbox for session reconciliation; "
        "Microsandbox exited with status 1: agent startup failed?[31m"
    )
    assert [call[1] for call in calls] == ["inspect", "start", "logs"]
    assert all(call[1] not in {"create", "rm", "stop"} for call in calls)


def test_session_inventory_recovery_failure_prefers_system_log_cause():
    calls = []

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": "Stopped", "config": {"labels": {}}}),
                "",
            )
        if argv[1] == "start":
            return subprocess.CompletedProcess(
                argv,
                1,
                "",
                "sandbox process exited before agent relay became available",
            )
        assert argv[1] == "logs"
        return subprocess.CompletedProcess(
            argv,
            0,
            "rtc probe failed\n"
            "agentd: init failed: could not write resolv.conf\x1b[31m\n",
            "",
        )

    with pytest.raises(InfrastructureFailure) as raised:
        with microsandbox_backend._session_inventory_runtime(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={"TOKEN": "value"},
            hooks=_session_hooks(),
        ):
            pytest.fail("failed recovery must not expose guest inventory")

    assert str(raised.value) == (
        "Could not temporarily start sandbox for session reconciliation; "
        "Microsandbox exited with status 1: "
        "agentd: init failed: could not write resolv.conf?[31m"
    )
    assert "sandbox process exited" not in str(raised.value)
    assert calls[-1] == (
        "/usr/bin/msb",
        "logs",
        "--error",
        "--source",
        "system",
        "--since",
        "5m",
        "--tail",
        "20",
        "--grep",
        "(?i)(error|fail|fatal|panic)",
        "--no-color",
        "box",
    )


def test_session_inventory_recovery_system_log_diagnostic_is_bounded():
    limit = microsandbox_backend._PROVIDER_DIAGNOSTIC_DISPLAY_LIMIT

    def run(argv, **_kwargs):
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": "Crashed", "config": {"labels": {}}}),
                "",
            )
        if argv[1] == "restart":
            return subprocess.CompletedProcess(argv, 1, "", "generic failure")
        assert argv[1] == "logs"
        return subprocess.CompletedProcess(argv, 0, "x" * (limit + 1), "")

    with pytest.raises(InfrastructureFailure) as raised:
        with microsandbox_backend._session_inventory_runtime(
            "box",
            run=run,
            executable="/usr/bin/msb",
            environment={},
            hooks=_session_hooks(),
        ):
            pytest.fail("failed recovery must not expose guest inventory")

    prefix = (
        "Could not temporarily restart sandbox for session reconciliation; "
        "Microsandbox exited with status 1: "
    )
    diagnostic = str(raised.value).removeprefix(prefix)
    assert len(diagnostic) == limit
    assert diagnostic == "x" * (limit - 3) + "..."


@pytest.mark.parametrize(
    ("status", "recovery_verb"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
@pytest.mark.parametrize("evidence", ("context-only", "provider-record"))
def test_session_autostop_consumes_one_command_recovery_restoration(
    status, recovery_verb, evidence
):
    events = []
    current_status = status
    session_id = SessionId("1")
    exit = SessionExit(CommandOutcome(exit_code=0))
    pending = ReconciliationResult(
        (
            ReconciliationItem(
                session_id, ReconciliationState.PENDING, exit=exit
            ),
        )
    )
    inventory_calls = 0
    context = SessionHostContext(
        sync_required=False,
        autostop=True,
        reconciled=evidence == "context-only",
    )

    def run(argv, **_kwargs):
        nonlocal current_status
        operation = argv[1]
        events.append(operation)
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        if operation in {"start", "restart"}:
            current_status = "Running"
        elif operation == "stop":
            current_status = "Stopped"
        return subprocess.CompletedProcess(argv, 0, "", "")

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        events.append("inventory")
        if evidence == "provider-record" and inventory_calls == 1:
            return pending
        return ReconciliationResult(())

    hooks = _session_hooks(
        session_inventory=inventory,
        list_session_contexts=lambda _name: (
            ((session_id, context),)
            if evidence == "context-only"
            else ()
        ),
        load_session_context=lambda _name, _session: context,
        mark_session_reconciled=lambda *_args: events.append("mark-sync"),
        mark_session_autostopped=lambda *_args: events.append("mark-autostop"),
        acknowledge_session=lambda *_args: events.append("ack"),
        retire_session_context=lambda *_args: events.append("retire"),
    )

    result = microsandbox_backend._reconcile_detachable_sessions_with_recovery(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.more_pending is False
    assert events.count("stop") == 1
    assert events[:2] == ["inspect", recovery_verb]
    assert current_status == "Stopped"


def test_failed_session_autostop_does_not_retry_recovery_stop():
    events = []
    session_id = SessionId("1")
    context = SessionHostContext(
        sync_required=False,
        autostop=True,
        reconciled=True,
    )

    def run(argv, **_kwargs):
        operation = argv[1]
        events.append(operation)
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Stopped", "config": {"labels": {}}}
                ),
                "",
            )
        return subprocess.CompletedProcess(
            argv, 1 if operation == "stop" else 0, "", "injected stop failure"
        )

    hooks = _session_hooks(
        session_inventory=lambda _name: (
            events.append("inventory") or ReconciliationResult(())
        ),
        list_session_contexts=lambda _name: ((session_id, context),),
    )

    result = microsandbox_backend._reconcile_detachable_sessions_with_recovery(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
    )

    assert result.more_pending is True
    assert events.count("stop") == 1


@pytest.mark.parametrize("entrypoint", ("sessions", "attach"))
def test_session_application_recovers_stopped_local_inventory_before_use(
    entrypoint, tmp_path
):
    events = []
    current_status = "Stopped"
    session_id = SessionId("1")
    record = SessionRecord(
        sandbox="box",
        session_id=session_id,
        command="bash",
        created_at=datetime.now().astimezone(),
        liveness=SessionLiveness.LIVE,
        attachment=SessionAttachment.DETACHED,
    )

    def run(argv, **_kwargs):
        nonlocal current_status
        events.append(argv[1])
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": current_status,
                        "config": {"labels": {}},
                        "active_config": (
                            {"labels": {}}
                            if current_status == "Running"
                            else None
                        ),
                    }
                ),
                "",
            )
        current_status = (
            "Running" if argv[1] in {"start", "restart"} else "Stopped"
        )
        return subprocess.CompletedProcess(argv, 0, "", "")

    class Provider:
        def reconcile_sessions(self, _name):
            events.append("inventory")
            return ReconciliationResult(())

        def list_sessions(self, _name):
            events.append("list")
            return SessionInventory((record,), 1)

        def attach_terminal(self, _name, selected, _terminal):
            events.append("attach")
            return SessionAttachResult.claimed(
                SimpleNamespace(session_id=selected)
            )

    provider = Provider()
    hooks = _session_hooks(session_inventory=provider.reconcile_sessions)
    application = SessionApplication(
        lambda: (SandboxRecord("box", str(tmp_path)),),
        provider,
        reconcile_sandbox=lambda _name: pytest.fail(
            "listing and attach use the scoped reconciliation path"
        ),
        session_scope=lambda name: (
            microsandbox_backend._session_inventory_runtime(
                name,
                run=run,
                executable="/usr/bin/msb",
                environment={},
                hooks=hooks,
            )
        ),
        scoped_reconcile_sandbox=lambda name, recovery: reconcile_detachable_sessions(
            name,
            run=run,
            executable="/usr/bin/msb",
            environment={},
            hooks=hooks,
            admission_held=True,
            recovery=recovery,
        ),
    )

    if entrypoint == "sessions":
        application.sessions("box", current_directory=str(tmp_path))
    else:
        application.attach(
            "box",
            "1",
            TerminalSpec(24, 80, "xterm"),
            current_directory=str(tmp_path),
        )

    assert events[:4] == [
        "inspect",
        "start",
        "inventory",
        "inventory",
    ]
    assert events[4:] == (
        ["list", "stop"]
        if entrypoint == "sessions"
        else ["list", "attach", "stop"]
    )
    assert current_status == "Stopped"


def test_session_inventory_marks_only_running_sandboxes_active(tmp_path):
    names = ("running", "stopped")

    def run(argv, **_kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": name} for name in names])
        else:
            name = argv[-1]
            status = "Running" if name == "running" else "Stopped"
            stdout = json.dumps(
                {
                    "status": status,
                    "config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(tmp_path),
                        }
                    },
                    "active_config": (
                        {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.host-cwd": str(tmp_path),
                            }
                        }
                        if status == "Running"
                        else None
                    ),
                }
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    records = microsandbox_backend.session_sandbox_inventory(
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert tuple(
        (record.name, record.session_runtime_active) for record in records
    ) == (("running", True), ("stopped", False))


def test_session_inventory_can_select_both_live_workspace_modes(tmp_path):
    modes = ("live-non-git", "live-git", "isolated-git")

    def run(argv, **_kwargs):
        if argv[1] == "list":
            stdout = json.dumps([{"name": mode} for mode in modes])
        else:
            mode = argv[-1]
            stdout = json.dumps(
                {
                    "status": "Stopped",
                    "config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(tmp_path),
                            "sbx.workspace-mode": mode,
                        }
                    },
                }
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    records = microsandbox_backend.session_sandbox_inventory(
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        workspace_modes=("live-git", "live-non-git"),
    )

    assert tuple(record.name for record in records) == (
        "live-non-git",
        "live-git",
    )


def test_forced_rm_quiesces_every_session_before_sync_and_provider_stop(
    monkeypatch
):
    first = SessionId("1")
    second = SessionId("2")
    exit = SessionExit(CommandOutcome(signal=2))
    initial = ReconciliationResult(
        (
            ReconciliationItem(first, ReconciliationState.LIVE),
            ReconciliationItem(second, ReconciliationState.LIVE),
        )
    )
    observed = ReconciliationResult(
        (
            ReconciliationItem(
                first, ReconciliationState.PENDING, exit=exit
            ),
            ReconciliationItem(
                second, ReconciliationState.PENDING, exit=exit
            ),
        )
    )
    inventories = iter((initial, observed))
    events = []

    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_prepared_lifecycle_operation",
        lambda *_args, **_kwargs: (
            events.append(("sync-discard-stop-remove", "box"))
            or CommandOutcome(exit_code=0)
        ),
    )

    def acquire(kind, name):
        events.append((kind, name))
        return f"{kind}:{name}"

    hooks = _session_hooks(
        acquire_removal_admission=lambda name: acquire("admission", name),
        try_acquire_workload_exclusive=lambda name: acquire("probe", name),
        acquire_workload_exclusive=lambda name: acquire("exclusive", name),
        release_lock=lambda lock: events.append(("release", lock)),
        session_inventory=lambda name: (
            events.append(("inventory", name)) or next(inventories)
        ),
        terminate_session=lambda name, session: (
            events.append(("terminate", name, session.value))
            or TerminalConnectionOutcome.exited(exit)
        ),
    )

    outcome = execute_provider_command(
        ("rm", "--force"),
        executable="/usr/bin/msb",
        selector="box",
        selector_force=True,
        dependencies=MicrosandboxDependencies(
            run=lambda argv, **_kwargs: subprocess.CompletedProcess(
                argv,
                0,
                (
                    json.dumps([{"name": "box"}])
                    if argv[1] == "list"
                    else json.dumps(
                        {
                            "status": "Running",
                            "active_config": {"labels": {}},
                        }
                    )
                ),
                "",
            )
        ),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert events == [
        ("admission", "box"),
        ("inventory", "box"),
        ("terminate", "box", "1"),
        ("terminate", "box", "2"),
        ("inventory", "box"),
        ("probe", "box"),
        ("release", "probe:box"),
        ("exclusive", "box"),
        ("sync-discard-stop-remove", "box"),
        ("release", "exclusive:box"),
        ("release", "admission:box"),
    ]


def test_forced_rm_models_ordinary_busy_separately_from_provider_uncertainty(
    monkeypatch,
):
    events = []
    zero_attempts = 0

    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_prepared_lifecycle_operation",
        lambda *_args, **_kwargs: (
            events.append("sync-discard-remove")
            or CommandOutcome(exit_code=0)
        ),
    )

    def run(argv, **_kwargs):
        events.append(f"provider:{argv[1]}")
        if argv[1] == "list":
            stdout = json.dumps([{"name": "box"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def try_zero(_name):
        nonlocal zero_attempts
        zero_attempts += 1
        events.append(f"try-zero:{zero_attempts}")
        return None

    hooks = _session_hooks(
        acquire_removal_admission=lambda _name: (
            events.append("admission") or "admission"
        ),
        try_acquire_workload_exclusive=try_zero,
        acquire_workload_exclusive=lambda _name: (
            events.append("wait-zero") or "exclusive"
        ),
        release_lock=lambda lock: events.append(f"release:{lock}"),
        session_inventory=lambda _name: (
            events.append("inventory") or ReconciliationResult(())
        ),
    )

    outcome = execute_provider_command(
        ("rm", "--force"),
        executable="/usr/bin/msb",
        selector="box",
        selector_force=True,
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert events == [
        "provider:list",
        "admission",
        "provider:inspect",
        "inventory",
        "inventory",
        "try-zero:1",
        "provider:inspect",
        "provider:stop",
        "wait-zero",
        "sync-discard-remove",
        "release:exclusive",
        "release:admission",
    ]


@pytest.mark.parametrize(
    "failure", ("inventory", "terminate", "observe", "sync-discard")
)
def test_forced_rm_failure_transitions_never_reach_a_later_stage(
    failure, monkeypatch
):
    session_id = SessionId("1")
    live = ReconciliationResult(
        (ReconciliationItem(session_id, ReconciliationState.LIVE),)
    )
    terminal = ReconciliationResult(
        (
            ReconciliationItem(
                session_id,
                ReconciliationState.PENDING,
                exit=SessionExit(CommandOutcome(signal=2)),
            ),
        )
    )
    events = []
    inventory_calls = 0

    def prepared(*_args, **_kwargs):
        events.append("sync-discard")
        if failure == "sync-discard":
            raise InfrastructureFailure("injected sync/discard failure")
        return CommandOutcome(exit_code=0)

    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_prepared_lifecycle_operation",
        prepared,
    )

    def inventory(_name):
        nonlocal inventory_calls
        inventory_calls += 1
        events.append(f"inventory-{inventory_calls}")
        if failure == "inventory" and inventory_calls == 1:
            raise InfrastructureFailure("injected inventory failure")
        if failure == "observe" and inventory_calls == 2:
            return live
        return live if inventory_calls == 1 else terminal

    def terminate(_name, _session):
        events.append("terminate")
        if failure == "terminate":
            return TerminalConnectionOutcome.detached()
        return TerminalConnectionOutcome.exited(
            SessionExit(CommandOutcome(signal=2))
        )

    hooks = _session_hooks(
        acquire_removal_admission=lambda _name: (
            events.append("admission") or "admission"
        ),
        release_lock=lambda _lock: None,
        session_inventory=inventory,
        terminate_session=terminate,
        try_acquire_workload_exclusive=lambda _name: "probe",
        acquire_workload_exclusive=lambda _name: "exclusive",
    )

    with pytest.raises(InfrastructureFailure):
        execute_provider_command(
            ("rm", "--force"),
            executable="/usr/bin/msb",
            selector="box",
            selector_force=True,
                dependencies=MicrosandboxDependencies(
                    run=lambda argv, **_kwargs: subprocess.CompletedProcess(
                        argv,
                        0,
                        (
                            json.dumps([{"name": "box"}])
                            if argv[1] == "list"
                            else json.dumps(
                                {
                                    "status": "Running",
                                    "active_config": {"labels": {}},
                                }
                            )
                        ),
                        "",
                    )
            ),
            lifecycle_hooks=hooks,
        )

    if failure == "inventory":
        assert events == ["admission", "inventory-1"]
    elif failure == "terminate":
        assert events == [
            "admission",
            "inventory-1",
            "terminate",
        ]
    elif failure == "observe":
        assert events == [
            "admission",
            "inventory-1",
            "terminate",
            "inventory-2",
        ]
    else:
        assert events[-1] == "sync-discard"


def test_debug_provider_command_starts_stopped_target_before_exact_argv():
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = '{"status":"Stopped"}' if "inspect" in argv else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    execute_provider_command(
        ("--debug", "exec", "--no-tty", "box", "--", "true"),
        executable="/opt/msb",
        inspect_target="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert calls == [
        ("/opt/msb", "--debug", "inspect", "--format", "json", "box"),
        ("/opt/msb", "--debug", "start", "--quiet", "box"),
        ("/opt/msb", "--debug", "exec", "--no-tty", "box", "--", "true"),
    ]


def test_session_stop_preserves_sandbox_with_stop_command(tmp_path):
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    session = MicrosandboxSession(
        _plan(tmp_path),
        executable="/opt/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )
    session.stop()

    assert calls == [("/opt/msb", "stop", "--quiet", session.plan.sandbox_name)]
    assert all("rm" not in call for call in calls)


def test_provider_exec_nonzero_inspect_fails_before_start_or_exec():
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 7, "", "sandbox not found")

    with pytest.raises(
        InfrastructureFailure,
        match="Could not inspect sandbox: sandbox not found",
    ):
        execute_provider_command(
            ("exec", "--no-tty", "missing", "--", "true"),
            executable="/opt/msb",
            inspect_target="missing",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert [call[0] for call in calls] == [
        ("/opt/msb", "inspect", "--format", "json", "missing")
    ]


def test_provider_exec_nonzero_start_fails_before_workload():
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Stopped"}', "")
        return subprocess.CompletedProcess(argv, 9, "", "")

    with pytest.raises(
        InfrastructureFailure,
        match="Could not start sandbox; Microsandbox exited with status 9",
    ):
        execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/opt/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert [call[0] for call in calls] == [
        ("/opt/msb", "inspect", "--format", "json", "box"),
        ("/opt/msb", "start", "--quiet", "box"),
    ]


def test_provider_exec_nonzero_start_includes_sanitized_stderr_diagnostic():
    def run(argv, **kwargs):
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Stopped"}', "")
        return subprocess.CompletedProcess(
            argv,
            1,
            "",
            "provider context\nagentd: disk mount failed: EINVAL\x1b[31m\n",
        )

    with pytest.raises(InfrastructureFailure) as raised:
        execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/opt/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    rendered = str(raised.value)
    assert rendered == (
        "Could not start sandbox; Microsandbox exited with status 1: "
        "agentd: disk mount failed: EINVAL?[31m"
    )
    assert "\x1b" not in rendered
    assert "provider context" not in rendered


def test_provider_exec_nonzero_start_bounds_stderr_diagnostic():
    limit = microsandbox_backend._PROVIDER_DIAGNOSTIC_DISPLAY_LIMIT

    def run(argv, **kwargs):
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Stopped"}', "")
        return subprocess.CompletedProcess(argv, 1, "", "x" * (limit + 1))

    with pytest.raises(InfrastructureFailure) as raised:
        execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/opt/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    prefix = "Could not start sandbox; Microsandbox exited with status 1: "
    diagnostic = str(raised.value).removeprefix(prefix)
    assert len(diagnostic) == limit
    assert diagnostic == "x" * (limit - 3) + "..."


def test_provider_exec_nonzero_start_without_stderr_keeps_status_only():
    def run(argv, **kwargs):
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"status":"Stopped"}', "")
        return subprocess.CompletedProcess(argv, 9, "guest-controlled stdout", "")

    with pytest.raises(InfrastructureFailure) as raised:
        execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/opt/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert str(raised.value) == (
        "Could not start sandbox; Microsandbox exited with status 9"
    )


class LifecycleSyncRunner:
    def __init__(self, *, status="Running", stop_returncode=0, events=None):
        self.status = status
        self.stop_returncode = stop_returncode
        self.calls = []
        self.events = [] if events is None else events
        self.labels = {
            "sbx.managed": "true",
            "sbx.workspace-mode": "isolated-git",
        }

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append(argv)
        operation = argv[1]
        self.events.append(operation)
        if operation == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": "box"}]), ""
            )
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": self.status,
                        "active_config": {"labels": self.labels},
                    }
                ),
                "",
            )
        if operation == "start":
            self.status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            if self.stop_returncode == 0:
                self.status = "Stopped"
            return subprocess.CompletedProcess(
                argv, self.stop_returncode, "", "provider detail"
            )
        return subprocess.CompletedProcess(argv, 0, "", "")


def _sync_hooks(
    events,
    reported,
    *,
    synchronize=None,
    inbound=None,
    run_hooks=None,
    shared_lock=None,
):
    isolated = object()
    lock = shared_lock or threading.Lock()

    @contextmanager
    def synchronization_lock(value):
        assert value is isolated
        with lock:
            events.append("lock-enter")
            try:
                yield
            finally:
                events.append("lock-exit")

    def default_synchronize(value):
        assert value is isolated
        events.append("outbound")
        return _empty_sync_result()

    def default_inbound(value, _operations):
        assert value is isolated
        events.append("inbound")
        return InboundSyncResult()

    def load_isolated(name, labels):
        return (
            isolated
            if name == "box"
            and labels.get("sbx.workspace-mode") == "isolated-git"
            else None
        )

    return MicrosandboxLifecycleHooks(
        load_isolated=load_isolated,
        revalidate_isolated=load_isolated,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=synchronization_lock,
        same_generation=lambda left, right: left is right,
        synchronize_locked=synchronize or default_synchronize,
        synchronize_inbound_locked=inbound or default_inbound,
        report_sync=lambda name, result: reported.append((name, result)),
        report_explicit_sync=lambda name, result: reported.append((name, result)),
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        run_sync_hooks_locked=(
            run_hooks
            or (
                lambda _isolated, _reason, _exposures: (
                    SyncHooksOutcome()
                )
            )
        ),
        **_unused_workload_hooks(),
    )


def _raise_infrastructure_sync_failure(failure):
    try:
        raise failure
    except GitSyncFailure as cause:
        raise InfrastructureFailure(str(cause)) from cause


def test_refresh_replacement_uses_guarded_sync_and_preserves_exact_name(tmp_path):
    selected = replace(_plan(tmp_path), sandbox_name="box")
    replacement = _plan(tmp_path, memory="4G")
    events = []
    reported = []
    runner = LifecycleSyncRunner(events=events)
    hooks = _sync_hooks(events, reported)

    refreshed = replace_microsandbox_for_refresh(
        selected,
        replacement,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert refreshed.sandbox_name == "box"
    assert refreshed.identity == replacement.identity
    assert events.index("outbound") < events.index("rm")


def test_refresh_sync_failure_never_removes_selected_sandbox(tmp_path):
    selected = replace(_plan(tmp_path), sandbox_name="box")
    replacement = _plan(tmp_path, memory="4G")
    events = []
    runner = LifecycleSyncRunner(events=events)

    def fail_sync(_isolated):
        events.append("sync-failed")
        raise InfrastructureFailure("injected final sync failure")

    hooks = _sync_hooks([], [], synchronize=fail_sync)

    with pytest.raises(InfrastructureFailure, match="synchronization failed"):
        replace_microsandbox_for_refresh(
            selected,
            replacement,
            executable="/usr/bin/msb",
            environment={},
            hooks=hooks,
            dependencies=MicrosandboxDependencies(run=runner),
        )

    assert "rm" not in runner.events


def test_explicit_sync_running_continuity_and_lock_held_order():
    events = []
    reported = []
    runner = LifecycleSyncRunner(events=events)

    def run_hooks(_isolated, reason, exposures):
        events.append(("hooks", reason, tuple(exposures)))
        return SyncHooksOutcome()

    hooks = _sync_hooks(events, reported, run_hooks=run_hooks)

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert [call[1] for call in runner.calls].count("start") == 0
    assert [call[1] for call in runner.calls].count("stop") == 0
    assert events.index("lock-enter") < events.index("outbound")
    assert events.index("outbound") < events.index("inbound")
    hook_event = ("hooks", "sync", ())
    assert events.index("inbound") < events.index(hook_event)
    assert events.index(hook_event) < events.index("lock-exit")
    result = reported[-1][1]
    assert result.outbound is SyncDirectionState.COMPLETED
    assert result.inbound is SyncDirectionState.COMPLETED
    assert result.runtime is SyncRuntimeState.RUNNING


@pytest.mark.parametrize(
    ("fetch", "push", "expected", "outbound", "inbound"),
    [
        (
            True,
            False,
            ["outbound", "hooks"],
            SyncDirectionState.COMPLETED,
            SyncDirectionState.NOT_REQUESTED,
        ),
        (
            False,
            True,
            ["inbound", "hooks"],
            SyncDirectionState.NOT_REQUESTED,
            SyncDirectionState.COMPLETED,
        ),
        (
            True,
            True,
            ["outbound", "inbound", "hooks"],
            SyncDirectionState.COMPLETED,
            SyncDirectionState.COMPLETED,
        ),
    ],
)
def test_explicit_sync_runs_only_selected_directions(
    fetch, push, expected, outbound, inbound
):
    events = []
    reported = []

    def run_hooks(_isolated, _reason, _exposures):
        events.append("hooks")
        return SyncHooksOutcome()

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        sync_fetch=fetch,
        sync_push=push,
        environment={},
        dependencies=MicrosandboxDependencies(
            run=LifecycleSyncRunner(events=events)
        ),
        lifecycle_hooks=_sync_hooks(
            events,
            reported,
            run_hooks=run_hooks,
        ),
    )

    assert outcome.exit_code == 0
    selected_events = [
        event
        for event in events
        if event in {"outbound", "inbound", "hooks"}
    ]
    assert selected_events == expected
    result = reported[-1][1]
    assert result.outbound is outbound
    assert result.inbound is inbound
    assert result.succeeded


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ((), []),
        (("other",), []),
        (("box-a", "other"), ["box-a"]),
        (("box-b", "other", "box-a"), ["box-b", "box-a"]),
    ],
)
def test_explicit_sync_all_uses_every_match_in_selector_scope(
    monkeypatch, names, expected
):
    reported = []
    synchronized = []

    def run(argv, **_kwargs):
        argv = tuple(argv)
        assert argv[1:] == ("list", "--format", "json")
        return subprocess.CompletedProcess(
            argv,
            0,
            json.dumps([{"name": name} for name in names]),
            "",
        )

    success = MicrosandboxSyncOutcome(
        outbound=SyncDirectionState.COMPLETED,
        inbound=SyncDirectionState.COMPLETED,
        runtime=SyncRuntimeState.RUNNING,
    )

    def synchronize(name, **_kwargs):
        synchronized.append(name)
        return success

    monkeypatch.setattr(
        microsandbox_backend, "_execute_lifecycle_sync", synchronize
    )
    hooks = replace(
        _sync_hooks([], []),
        report_explicit_sync=lambda name, result: reported.append((name, result)),
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        selector_all=True,
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert synchronized == expected
    assert [name for name, _result in reported] == expected


def test_explicit_sync_all_includes_exact_name_and_fragment_matches(monkeypatch):
    names = ("box", "box-extra", "other")
    synchronized = []

    def run(argv, **_kwargs):
        return subprocess.CompletedProcess(
            argv, 0, json.dumps([{"name": name} for name in names]), ""
        )

    success = MicrosandboxSyncOutcome(
        outbound=SyncDirectionState.COMPLETED,
        inbound=SyncDirectionState.COMPLETED,
        runtime=SyncRuntimeState.RUNNING,
    )
    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_lifecycle_sync",
        lambda name, **_kwargs: synchronized.append(name) or success,
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        selector_all=True,
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=_sync_hooks([], []),
    )

    assert outcome.exit_code == 0
    assert synchronized == ["box", "box-extra"]


def test_explicit_sync_root_all_selects_complete_inventory(monkeypatch):
    names = ("box-b", "other", "box-a")
    synchronized = []

    def run(argv, **_kwargs):
        return subprocess.CompletedProcess(
            argv, 0, json.dumps([{"name": name} for name in names]), ""
        )

    monkeypatch.setattr(
        microsandbox_backend,
        "_execute_lifecycle_sync",
        lambda name, **_kwargs: (
            synchronized.append(name)
            or MicrosandboxSyncOutcome(
                outbound=SyncDirectionState.COMPLETED,
                inbound=SyncDirectionState.COMPLETED,
                runtime=SyncRuntimeState.RUNNING,
            )
        ),
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="/",
        selector_all=True,
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=_sync_hooks([], []),
    )

    assert outcome.exit_code == 0
    assert synchronized == list(names)


def test_explicit_sync_all_continues_after_unsuccessful_outcome(monkeypatch):
    names = ("box-a", "box-b")
    synchronized = []
    reported = []

    def run(argv, **_kwargs):
        return subprocess.CompletedProcess(
            argv, 0, json.dumps([{"name": name} for name in names]), ""
        )

    outcomes = {
        "box-a": MicrosandboxSyncOutcome(
            outbound=SyncDirectionState.FAILED,
            inbound=SyncDirectionState.SKIPPED,
            runtime=SyncRuntimeState.RUNNING,
        ),
        "box-b": MicrosandboxSyncOutcome(
            outbound=SyncDirectionState.COMPLETED,
            inbound=SyncDirectionState.COMPLETED,
            runtime=SyncRuntimeState.RUNNING,
        ),
    }

    def synchronize(name, **_kwargs):
        synchronized.append(name)
        return outcomes[name]

    monkeypatch.setattr(
        microsandbox_backend, "_execute_lifecycle_sync", synchronize
    )
    hooks = replace(
        _sync_hooks([], []),
        report_explicit_sync=lambda name, result: reported.append((name, result)),
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        selector_all=True,
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 1
    assert synchronized == ["box-a", "box-b"]
    assert reported == [(name, outcomes[name]) for name in names]


def test_explicit_sync_all_reports_eligibility_failure_and_continues():
    names = ("unmanaged-box", "other", "box")
    calls = []
    events = []
    reported = []

    def run(argv, **_kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": name} for name in names])
        elif argv[1] == "inspect":
            labels = (
                {
                    "sbx.managed": "true",
                    "sbx.workspace-mode": "isolated-git",
                }
                if argv[-1] == "box"
                else {}
            )
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {"labels": labels},
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    hooks = replace(
        _sync_hooks(events, []),
        report_explicit_sync=lambda name, result: reported.append(
            ("success", name, result)
        ),
        report_explicit_sync_failure=lambda name, error: reported.append(
            ("failure", name, error.message)
        ),
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        selector_all=True,
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 1
    assert reported[0] == (
        "failure",
        "unmanaged-box",
        "sync requires a LibreSBX-managed sandbox; launch it with 'sbx run' first",
    )
    assert reported[1][0:2] == ("success", "box")
    assert reported[1][2].succeeded
    assert "outbound" in events
    assert "inbound" in events
    inspected = [call[-1] for call in calls if call[1] == "inspect"]
    assert inspected[0] == "unmanaged-box"
    assert "box" in inspected
    assert "other" not in inspected


def test_explicit_sync_stopped_runtime_is_started_and_restored_once():
    events = []
    reported = []
    runner = LifecycleSyncRunner(status="Stopped", events=events)

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=_sync_hooks(events, reported),
    )

    assert outcome.exit_code == 0
    operations = [call[1] for call in runner.calls]
    assert operations.count("start") == 1
    assert operations.count("stop") == 1
    assert events.index("lock-enter") < events.index("start")
    assert events.index("stop") < events.index("lock-exit")
    assert reported[-1][1].runtime is SyncRuntimeState.RESTORED_STOPPED


def test_explicit_sync_crashed_runtime_is_restarted_and_restored_once():
    events = []
    reported = []
    runner = LifecycleSyncRunner(status="Crashed", events=events)

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=_sync_hooks(events, reported),
    )

    assert outcome.exit_code == 0
    operations = [call[1] for call in runner.calls]
    assert operations.count("restart") == 1
    assert operations.count("stop") == 1
    assert events.index("lock-enter") < events.index("restart")
    assert events.index("stop") < events.index("lock-exit")
    assert reported[-1][1].runtime is SyncRuntimeState.RESTORED_STOPPED


def test_explicit_sync_busy_target_runs_git_and_hooks_under_shared_lease():
    events = []
    reported = []
    runner = LifecycleSyncRunner(events=events)
    workload = object()
    hooks = replace(
        _sync_hooks(
            events,
            reported,
            run_hooks=lambda *_args: (
                events.append("hooks") or SyncHooksOutcome()
            ),
        ),
        acquire_workload=lambda name: (
            events.append(("workload", name)) or workload
        ),
        try_acquire_workload_exclusive=lambda name: (
            events.append(("busy", name)) or None
        ),
        release_lock=lambda token: events.append(("release", token is workload)),
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert ("busy", "box") in events
    assert ("workload", "box") in events
    assert "outbound" in events
    assert "inbound" in events
    assert "hooks" in events
    assert events[-1] == ("release", True)


def test_backend_rejects_retired_git_sync_without_provider_activity():
    calls = []

    with pytest.raises(InfrastructureFailure, match="renamed to 'sync'"):
        execute_provider_command(
            ("git-sync",),
            executable="/usr/bin/msb",
            dependencies=MicrosandboxDependencies(
                run=lambda argv, **_kwargs: calls.append(tuple(argv))
            ),
        )

    assert calls == []


def test_explicit_hook_failure_preserves_completed_git_facts_and_skips_success():
    events = []
    reported = []

    def run_hooks(_isolated, reason, _exposures):
        events.append(("hooks", reason))
        return SyncHooksOutcome(
            failure="hook 'publish' exited with status 7",
            host_may_have_changed=True,
        )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(
            run=LifecycleSyncRunner(events=events)
        ),
        lifecycle_hooks=_sync_hooks(
            events,
            reported,
            run_hooks=run_hooks,
        ),
    )

    assert outcome.exit_code == 1
    result = reported[-1][1]
    assert result.outbound is SyncDirectionState.COMPLETED
    assert result.inbound is SyncDirectionState.COMPLETED
    assert result.hook_outcome.failure == "hook 'publish' exited with status 7"
    assert result.hook_outcome.host_may_have_changed is True
    assert result.runtime is SyncRuntimeState.RUNNING
    assert result.lifecycle_failure is not None
    assert result.lifecycle_failure.runtime_restored is True
    assert events.index("outbound") < events.index("inbound")
    assert events.index("inbound") < events.index(("hooks", "sync"))
    assert events.index(("hooks", "sync")) < events.index("lock-exit")


def test_explicit_hook_failure_restores_temporarily_started_runtime():
    events = []
    reported = []

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(
            run=LifecycleSyncRunner(status="Stopped", events=events)
        ),
        lifecycle_hooks=_sync_hooks(
            events,
            reported,
            run_hooks=lambda *_args: SyncHooksOutcome(
                failure="hook 'publish' exited with status 7",
                host_may_have_changed=True,
            ),
        ),
    )

    assert outcome.exit_code == 1
    result = reported[-1][1]
    assert result.runtime is SyncRuntimeState.RESTORED_STOPPED
    assert result.lifecycle_failure is not None
    assert result.lifecycle_failure.runtime_restored is True
    operations = [event for event in events if event in {"start", "stop"}]
    assert operations == ["start", "stop"]


def test_outbound_partial_failure_skips_inbound_and_retry_converges():
    events = []
    reported = []
    runner = LifecycleSyncRunner(events=events)
    attempts = 0
    inbound_calls = 0
    hook_calls = 0

    def synchronize(_isolated):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            _raise_infrastructure_sync_failure(
                GitSyncFailure(
                    "ref-transaction",
                    refs_may_have_changed=True,
                )
            )
        return _empty_sync_result()

    def inbound(_isolated, _operations):
        nonlocal inbound_calls
        inbound_calls += 1
        return InboundSyncResult()

    def run_hooks(*_args):
        nonlocal hook_calls
        hook_calls += 1
        return SyncHooksOutcome()

    hooks = _sync_hooks(
        events,
        reported,
        synchronize=synchronize,
        inbound=inbound,
        run_hooks=run_hooks,
    )
    dependencies = MicrosandboxDependencies(run=runner)

    first = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=dependencies,
        lifecycle_hooks=hooks,
    )
    second = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=dependencies,
        lifecycle_hooks=hooks,
    )

    assert first.exit_code == 1
    assert reported[0][1].outbound is SyncDirectionState.MAY_BE_PARTIAL
    assert reported[0][1].inbound is SyncDirectionState.SKIPPED
    assert second.exit_code == 0
    assert inbound_calls == 1
    assert hook_calls == 1


def test_inbound_one_shot_failure_retries_without_losing_outbound_publication():
    events = []
    ordinary_reports = []
    explicit_reports = []
    runner = LifecycleSyncRunner(events=events)
    outbound_results = [
        DirectSyncResult(
            RemoteTrackingPrefix("sbx"),
            (),
            (),
            "0" * 64,
        ),
        DirectSyncResult(
            RemoteTrackingPrefix("sbx"),
            (),
            (),
            "0" * 64,
        ),
    ]
    inbound_attempts = 0

    def synchronize(_isolated):
        return outbound_results.pop(0)

    def inbound(_isolated, _operations):
        nonlocal inbound_attempts
        inbound_attempts += 1
        if inbound_attempts == 1:
            _raise_infrastructure_sync_failure(GitSyncFailure("transport"))
        return InboundSyncResult()

    hooks = replace(
        _sync_hooks(events, [], synchronize=synchronize, inbound=inbound),
        report_sync=lambda name, result: ordinary_reports.append((name, result)),
        report_explicit_sync=lambda name, result: explicit_reports.append(
            (name, result)
        ),
    )
    dependencies = MicrosandboxDependencies(run=runner)

    first = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=dependencies,
        lifecycle_hooks=hooks,
    )
    first_publication = explicit_reports[0][1].outbound_result
    second = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=dependencies,
        lifecycle_hooks=hooks,
    )

    assert first.exit_code == 1
    assert first_publication is not None
    assert first_publication.prefix.namespace == "refs/remotes/sbx"
    assert explicit_reports[0][1].outbound is SyncDirectionState.COMPLETED
    assert explicit_reports[0][1].inbound is SyncDirectionState.FAILED
    assert second.exit_code == 0
    assert explicit_reports[1][1].outbound is SyncDirectionState.COMPLETED
    assert explicit_reports[1][1].inbound is SyncDirectionState.COMPLETED
    assert ordinary_reports == []


def test_real_git_inbound_retry_preserves_outbound_and_converges(tmp_path):
    from pathlib import Path

    from libresbx.cli import _provider_lifecycle_hooks

    def git(repository, *arguments):
        return subprocess.run(
            ("git", "-C", str(repository), *arguments),
            check=True,
            capture_output=True,
            text=True,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(repository),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
            },
        ).stdout.strip()

    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "tracked").write_text("seed\n")
    git(root, "add", "tracked")
    git(root, "commit", "-qm", "seed")
    git(root, "branch", "-M", "main")

    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="d" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    guest = tmp_path / "guest"
    git(tmp_path, "clone", "-q", str(root), str(guest))
    git(guest, "config", "user.name", "Test User")
    git(guest, "config", "user.email", "test@example.invalid")
    git(guest, "checkout", "-qb", "guest-topic")
    (guest / "guest-only").write_text("guest\n")
    git(guest, "add", "guest-only")
    git(guest, "commit", "-qm", "guest branch")
    guest_topic = git(guest, "rev-parse", "refs/heads/guest-topic")
    git(guest, "checkout", "-q", "main")

    (root / "host-only").write_text("host\n")
    git(root, "add", "host-only")
    git(root, "commit", "-qm", "host branch")
    host_main = git(root, "rev-parse", "refs/heads/main")

    outbound_log = tmp_path / "outbound-commands"
    fake_msb = tmp_path / "msb"
    fake_msb.write_text(
        "#!/usr/bin/python3\n"
        "import os, pathlib, sys\n"
        f"log = pathlib.Path({str(outbound_log)!r})\n"
        "command = sys.argv[sys.argv.index('--') + 1:]\n"
        "if command[0] == '/usr/bin/git-upload-pack':\n"
        "    log.open('a').write('fetch\\n')\n"
        f"    os.execv('/usr/bin/git-upload-pack', "
        f"['git-upload-pack', {str(guest)!r}])\n"
        "if command[:2] == ['git', '-C'] and command[3:] == "
        "['for-each-ref', '--format=%(objectname)%00%(refname)', "
        "'refs/heads']:\n"
        "    log.open('a').write('probe\\n')\n"
        f"    os.execv('/usr/bin/git', ['git', '-C', {str(guest)!r}, "
        "*command[3:]])\n"
        "raise AssertionError(sys.argv)\n"
    )
    fake_msb.chmod(0o755)
    labels = {
        "sbx.managed": "true",
        "sbx.workspace-mode": "isolated-git",
        "sbx.identity": state.manifest.identity,
        "sbx.cwd": state.manifest.guest_root,
        "sbx.host-cwd": state.manifest.source_root,
        **dict(state.labels),
    }
    copied_guest_bundles = []
    inbound_attempts = 0

    def run(argv, **kwargs):
        nonlocal inbound_attempts
        argv = tuple(argv)
        operation = argv[1]
        if operation == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": "box"}]), ""
            )
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Running",
                        "active_config": {"labels": labels},
                    }
                ),
                "",
            )
        if operation == "copy":
            guest_path = argv[3].split(":", 1)[1]
            shutil.copyfile(argv[2], guest_path)
            copied_guest_bundles.append(guest_path)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec":
            command = argv[argv.index("--") + 1 :]
            if command[0] == "/bin/sh":
                inbound_attempts += 1
                if inbound_attempts == 1:
                    return subprocess.CompletedProcess(
                        argv, 1, "", "injected one-shot failure"
                    )
            if sys.platform == "darwin" and command[:2] == ("chmod", "0444"):
                command = ("chmod", "0444", *command[3:])
            completed = subprocess.run(
                command,
                cwd=guest,
                check=False,
                capture_output=True,
                text=True,
                env=kwargs["env"],
            )
            return subprocess.CompletedProcess(
                argv,
                completed.returncode,
                completed.stdout,
                completed.stderr,
            )
        raise AssertionError(argv)

    environment = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    hooks = _provider_lifecycle_hooks(layout, str(fake_msb), environment)
    dependencies = MicrosandboxDependencies(run=run)

    first = execute_provider_command(
        ("sync",),
        executable=str(fake_msb),
        selector="box",
        environment=environment,
        dependencies=dependencies,
        lifecycle_hooks=hooks,
    )

    published = f"{state.manifest.remote_tracking_prefix.namespace}/guest-topic"
    assert first.exit_code == 1
    assert inbound_attempts == 1
    assert outbound_log.read_text().splitlines() == ["fetch"]
    assert git(root, "rev-parse", published) == guest_topic
    assert (
        git(
            guest,
            "for-each-ref",
            "--format=%(refname)",
            "refs/remotes/host",
        )
        == ""
    )
    assert all(not os.path.exists(path) for path in copied_guest_bundles)

    second = execute_provider_command(
        ("sync",),
        executable=str(fake_msb),
        selector="box",
        environment=environment,
        dependencies=dependencies,
        lifecycle_hooks=hooks,
    )

    assert second.exit_code == 0
    assert inbound_attempts == 2
    assert outbound_log.read_text().splitlines() == ["fetch", "probe"]
    assert git(root, "rev-parse", published) == guest_topic
    assert git(guest, "rev-parse", "refs/remotes/host/main") == host_main
    assert (
        git(
            guest,
            "for-each-ref",
            "--format=%(refname)",
            "refs/remotes/host",
        )
        == "refs/remotes/host/main"
    )
    assert all(not os.path.exists(path) for path in copied_guest_bundles)
    assert not [
        path
        for path in Path(state.directory).rglob("*")
        if "rollback" in path.name.lower() or "recovery" in path.name.lower()
    ]


def test_inbound_and_restore_failures_preserve_all_outcome_facts():
    events = []
    reported = []
    runner = LifecycleSyncRunner(
        status="Stopped",
        stop_returncode=9,
        events=events,
    )

    def inbound(_isolated, _operations):
        _raise_infrastructure_sync_failure(GitSyncFailure("transport"))

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=_sync_hooks(
            events,
            reported,
            inbound=inbound,
        ),
    )

    assert outcome.exit_code == 1
    assert [call[1] for call in runner.calls].count("stop") == 1
    result = reported[-1][1]
    assert result.outbound is SyncDirectionState.COMPLETED
    assert result.inbound is SyncDirectionState.FAILED
    assert result.inbound_failure_category == "transport"
    assert result.runtime is SyncRuntimeState.UNCERTAIN


def test_cleanup_outcomes_distinguish_best_effort_guest_from_host_failure():
    guest_events = []
    guest_reported = []
    guest_runner = LifecycleSyncRunner(events=guest_events)

    def guest_cleanup_failed(_isolated, _operations):
        return InboundSyncResult(guest_cleanup_failed=True)

    guest = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=guest_runner),
        lifecycle_hooks=_sync_hooks(
            guest_events,
            guest_reported,
            inbound=guest_cleanup_failed,
        ),
    )

    assert guest.exit_code == 0
    assert guest_reported[-1][1].guest_cleanup_failed is True

    host_events = []
    host_reported = []
    host_runner = LifecycleSyncRunner(events=host_events)

    def host_cleanup_failed(_isolated, _operations):
        _raise_infrastructure_sync_failure(
            GitSyncFailure(
                "host-operation",
                refs_may_have_changed=True,
                host_cleanup_failed=True,
            )
        )

    host = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=host_runner),
        lifecycle_hooks=_sync_hooks(
            host_events,
            host_reported,
            inbound=host_cleanup_failed,
        ),
    )

    assert host.exit_code == 1
    result = host_reported[-1][1]
    assert result.inbound is SyncDirectionState.COMPLETED
    assert result.host_cleanup_failed is True


def test_explicit_and_lifecycle_sync_critical_sections_serialize():
    events = []
    reported = []
    runner = LifecycleSyncRunner(events=events)
    shared_lock = threading.Lock()
    first_entered = threading.Event()
    release_first = threading.Event()
    active = 0
    maximum_active = 0
    calls = 0
    guard = threading.Lock()

    def synchronize(_isolated):
        nonlocal active, maximum_active, calls
        with guard:
            calls += 1
            active += 1
            maximum_active = max(maximum_active, active)
            current = calls
        if current == 1:
            first_entered.set()
            assert release_first.wait(timeout=5)
        with guard:
            active -= 1
        return _empty_sync_result()

    hooks = _sync_hooks(
        events,
        reported,
        synchronize=synchronize,
        shared_lock=shared_lock,
    )
    dependencies = MicrosandboxDependencies(run=runner)
    outcomes = []

    def explicit():
        outcomes.append(
            execute_provider_command(
                ("sync",),
                executable="/usr/bin/msb",
                selector="box",
                environment={},
                dependencies=dependencies,
                lifecycle_hooks=hooks,
            )
        )

    def lifecycle():
        outcomes.append(
            execute_provider_command(
                ("stop",),
                executable="/usr/bin/msb",
                selector="box",
                environment={},
                dependencies=dependencies,
                lifecycle_hooks=hooks,
            )
        )

    first = threading.Thread(target=explicit)
    second = threading.Thread(target=lifecycle)
    first.start()
    assert first_entered.wait(timeout=5)
    second.start()
    second.join(timeout=0.1)
    assert second.is_alive()
    release_first.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert maximum_active == 1
    assert calls == 2
    assert len(outcomes) == 2


def test_lifecycle_locks_are_canonical_but_sync_and_provider_order_are_preserved():
    class OrderedRunner:
        def __init__(self):
            self.calls = []

        def __call__(self, argv, **_kwargs):
            argv = tuple(argv)
            self.calls.append(argv)
            if argv[1] == "list":
                records = [
                    {"name": "zeta"},
                    {"name": "alpha"},
                    {"name": "zeta"},
                ]
                return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
            if argv[1] == "inspect":
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "status": "Running",
                            "active_config": {
                                "labels": {"generation": argv[-1]}
                            },
                        }
                    ),
                    "",
                )
            return subprocess.CompletedProcess(argv, 0, "", "")

    runner = OrderedRunner()
    isolated = {"alpha": object(), "zeta": object()}
    acquired = []
    synchronized = []
    reported = []

    @contextmanager
    def lock(value):
        acquired.append(next(name for name, item in isolated.items() if item is value))
        yield

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda name, _labels: isolated[name],
        revalidate_isolated=lambda name, _labels: isolated[name],
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lock,
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda value: (
            synchronized.append(
                next(name for name, item in isolated.items() if item is value)
            )
            or _empty_sync_result()
        ),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda name, _result: reported.append(name),
        report_explicit_sync=lambda *_args: pytest.fail("wrong reporter"),
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        **_unused_workload_hooks(),
    )

    outcome = execute_provider_command(
        ("stop",),
        executable="/usr/bin/msb",
        selector="/",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert acquired == ["alpha", "zeta"]
    assert synchronized == ["zeta", "alpha"]
    assert reported == ["zeta", "alpha"]
    assert runner.calls[-1] == (
        "/usr/bin/msb",
        "stop",
        "zeta",
        "alpha",
    )


@pytest.mark.parametrize(
    ("command", "reason"),
    [("stop", "pre-stop"), ("rm", "pre-remove")],
)
def test_destructive_boundaries_keep_outbound_only_then_hooks_before_mutation(
    command,
    reason,
):
    events = []

    def run_hooks(_isolated, observed_reason, _exposures):
        events.append(("hooks", observed_reason))
        return SyncHooksOutcome()

    runner = LifecycleSyncRunner(events=events)
    outcome = execute_provider_command(
        (command,),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=_sync_hooks(events, [], run_hooks=run_hooks),
    )

    assert outcome.exit_code == 0
    assert events.count("outbound") == 1
    assert "inbound" not in events
    assert ("hooks", reason) in events, events
    assert events.index("outbound") < events.index(("hooks", reason)), events
    assert events.index(("hooks", reason)) < events.index(command)
    assert events.index(command) < events.index("lock-exit")


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_destructive_hook_failure_blocks_provider_mutation(command):
    events = []

    hooks = _sync_hooks(
        events,
        [],
        run_hooks=lambda *_args: SyncHooksOutcome(
            failure="hook 'guard' exited with status 9",
            host_may_have_changed=True,
        ),
    )
    runner = LifecycleSyncRunner(events=events)

    with pytest.raises(MicrosandboxLifecycleSyncFailure) as captured:
        execute_provider_command(
            (command,),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            lifecycle_hooks=hooks,
        )

    assert captured.value.command == command
    assert captured.value.reason == (
        "pre-remove" if command == "rm" else "pre-stop"
    )
    assert captured.value.hook_outcome == SyncHooksOutcome(
        failure="hook 'guard' exited with status 9",
        host_may_have_changed=True,
    )
    assert captured.value.runtime_restored is True
    assert captured.value.restoration_failure is None
    rendered = render_microsandbox_sync_failure(captured.value)
    assert "Synchronization hook failed" in rendered
    if command == "rm":
        assert rendered.endswith("Sandbox was not removed.")
    else:
        assert "Managed stop failed before the requested operation" in rendered
    provider_operations = [call[1] for call in runner.calls]
    assert provider_operations.count(command) == 0
    assert events.index("outbound") < events.index("lock-exit")


@pytest.mark.parametrize("force", [False, True])
def test_hook_failure_with_restoration_uncertainty_prevents_removal(force):
    events = []
    runner = LifecycleSyncRunner(
        status="Stopped",
        stop_returncode=9,
        events=events,
    )
    def run_hooks(_isolated, reason, _exposures):
        events.append(("hooks", reason))
        return SyncHooksOutcome(
            failure="hook 'guard' exited with status 9",
            host_may_have_changed=True,
        )

    hooks = _sync_hooks(
        events,
        [],
        run_hooks=run_hooks,
    )

    with pytest.raises(MicrosandboxLifecycleSyncFailure) as captured:
        execute_provider_command(
            ("rm", "--force") if force else ("rm",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            lifecycle_hooks=hooks,
        )

    assert captured.value.hook_outcome == SyncHooksOutcome(
        failure="hook 'guard' exited with status 9",
        host_may_have_changed=True,
    )
    assert captured.value.runtime_restored is False
    assert isinstance(
        captured.value.restoration_failure,
        InfrastructureFailure,
    )
    operations = [call[1] for call in runner.calls]
    assert operations.count("start") == 1
    assert operations.count("stop") == 1
    assert operations.count("rm") == 0
    assert events.index(("hooks", "pre-remove")) < events.index("stop")
    assert events.index("stop") < events.index("lock-exit")
    rendered = render_microsandbox_sync_failure(captured.value)
    assert "Synchronization hook effects may have been retained." in rendered
    assert "sandbox runtime restoration failed" in rendered


def test_successful_hook_effects_survive_failed_restoration_in_explicit_outcome():
    events = []
    reported = []
    runner = LifecycleSyncRunner(
        status="Stopped",
        stop_returncode=9,
        events=events,
    )
    hooks = _sync_hooks(
        events,
        reported,
        run_hooks=lambda *_args: SyncHooksOutcome(
            host_may_have_changed=True
        ),
    )

    outcome = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 1
    explicit = reported[-1][1]
    assert isinstance(explicit, MicrosandboxSyncOutcome)
    assert explicit.runtime is SyncRuntimeState.UNCERTAIN
    assert explicit.lifecycle_failure is not None
    assert explicit.lifecycle_failure.reason == "sync"
    assert explicit.lifecycle_failure.runtime_restored is False
    assert explicit.lifecycle_failure.hook_outcome == SyncHooksOutcome(
        host_may_have_changed=True
    )
    rendered = render_microsandbox_sync_failure(
        explicit.lifecycle_failure
    )
    assert (
        "Synchronization hooks completed, but their effects may have been "
        "retained."
    ) in rendered
    assert "Sandbox runtime restoration failed" in rendered


def test_successful_hook_effects_survive_failed_restoration_before_remove():
    events = []
    runner = LifecycleSyncRunner(
        status="Stopped",
        stop_returncode=9,
        events=events,
    )
    hooks = _sync_hooks(
        events,
        [],
        run_hooks=lambda *_args: SyncHooksOutcome(
            host_may_have_changed=True
        ),
    )

    with pytest.raises(MicrosandboxLifecycleSyncFailure) as captured:
        execute_provider_command(
            ("rm",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            lifecycle_hooks=hooks,
        )

    assert captured.value.reason == "pre-remove"
    assert captured.value.runtime_restored is False
    assert captured.value.restoration_failure is not None
    rendered = render_microsandbox_sync_failure(captured.value)
    assert (
        "Synchronization hooks completed, but their effects may have been "
        "retained."
    ) in rendered
    assert "sandbox runtime restoration failed" in rendered


def test_pre_stop_admission_and_workload_exclusion_span_hooks_and_mutation():
    events = []
    admission = object()
    workload = object()

    def run_hooks(_isolated, reason, _exposures):
        events.append(("hooks", reason))
        return SyncHooksOutcome()

    hooks = replace(
        _sync_hooks(events, [], run_hooks=run_hooks),
        acquire_removal_admission=lambda name: (
            events.append(("acquire-admission", name)) or admission
        ),
        acquire_workload_exclusive=lambda name: (
            events.append(("acquire-exclusive", name)) or workload
        ),
        release_lock=lambda token: events.append(
            (
                "release-admission"
                if token is admission
                else "release-exclusive"
            )
        ),
    )
    runner = LifecycleSyncRunner(events=events)

    execute_provider_command(
        ("stop",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert events.index(("acquire-admission", "box")) < events.index(
        ("acquire-exclusive", "box")
    )
    assert events.index(("hooks", "pre-stop")) < events.index("stop")
    assert events.index("stop") < events.index("release-exclusive")
    assert events.index("release-exclusive") < events.index(
        "release-admission"
    )


def test_recreated_generation_is_rejected_before_sync_provider_or_cleanup():
    old = object()
    replacement = object()
    events = []

    class RecreatedRunner:
        def __init__(self):
            self.inspections = 0

        def __call__(self, argv, **_kwargs):
            argv = tuple(argv)
            if argv[1] == "list":
                return subprocess.CompletedProcess(
                    argv, 0, json.dumps([{"name": "box"}]), ""
                )
            if argv[1] == "inspect":
                self.inspections += 1
                generation = "old" if self.inspections == 1 else "replacement"
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "status": "Running",
                            "active_config": {
                                "labels": {"generation": generation}
                            },
                        }
                    ),
                    "",
                )
            events.append(("provider", argv[1]))
            return subprocess.CompletedProcess(argv, 0, "", "")

    @contextmanager
    def lock(value):
        assert value is old
        events.append(("lock", "old"))
        yield

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda _name, labels: (
            old if labels["generation"] == "old" else replacement
        ),
        revalidate_isolated=lambda _name, labels: (
            old if labels["generation"] == "old" else replacement
        ),
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lock,
        same_generation=lambda left, right: left is right,
        synchronize_locked=lambda _value: events.append(("sync", "called")),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda *_args: events.append(("report", "called")),
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda value, _result: events.append(
            ("removed", "old" if value is old else "replacement")
        ),
        **_unused_workload_hooks(),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        execute_provider_command(
            ("rm",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=RecreatedRunner()),
            lifecycle_hooks=hooks,
        )

    causes = []
    current = caught.value
    while current is not None:
        causes.append(str(current))
        current = current.__cause__
    assert any(
        "generation changed before synchronization" in message
        for message in causes
    )
    assert events == [("lock", "old")]


@pytest.mark.parametrize("force", [False, True])
def test_rm_cleanup_receives_successful_sync_result_and_validated_generation(
    force,
):
    initial = object()
    validated = object()
    loads = iter((initial, validated))
    synchronized = []
    removed = []
    sync_result = _empty_sync_result()

    @contextmanager
    def lock(value):
        assert value is initial
        yield

    runner = LifecycleSyncRunner()
    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda *_args: next(loads),
        revalidate_isolated=lambda *_args: next(loads),
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lock,
        same_generation=lambda left, right: (
            left is initial and right is validated
        ),
        synchronize_locked=lambda value: (
            synchronized.append(value)
            or sync_result
        ),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda value, result: removed.append((value, result)),
        **_unused_workload_hooks(),
    )

    outcome = execute_provider_command(
        ("rm", "--force") if force else ("rm",),
        executable="/usr/bin/msb",
        selector="box",
        selector_force=force,
        environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 0
    assert synchronized == [validated]
    assert removed == [(validated, sync_result)]


def test_execute_provider_command_uses_distinct_sync_reporters():
    ordinary_reports = []
    explicit_reports = []
    hooks = replace(
        _sync_hooks([], []),
        report_sync=lambda name, result: ordinary_reports.append((name, result)),
        report_explicit_sync=lambda name, result: explicit_reports.append(
            (name, result)
        ),
    )

    sync = execute_provider_command(
        ("sync",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=LifecycleSyncRunner()),
        lifecycle_hooks=hooks,
    )

    assert sync.exit_code == 0
    assert ordinary_reports == []
    assert len(explicit_reports) == 1
    assert isinstance(explicit_reports[0][1], MicrosandboxSyncOutcome)

    explicit_reports.clear()
    stop = execute_provider_command(
        ("stop",),
        executable="/usr/bin/msb",
        selector="box",
        environment={},
        dependencies=MicrosandboxDependencies(run=LifecycleSyncRunner()),
        lifecycle_hooks=hooks,
    )

    assert stop.exit_code == 0
    assert len(ordinary_reports) == 1
    assert isinstance(ordinary_reports[0][1], DirectSyncResult)
    assert explicit_reports == []


def test_explicit_sync_runs_while_exec_workload_is_active(tmp_path):
    import libresbx.git_return as git_return

    workload_entered = threading.Event()
    release_workload = threading.Event()
    errors = []
    git_activity = []
    hook_activity = []

    class ActiveWorkloadRunner(LifecycleSyncRunner):
        def __call__(self, argv, **kwargs):
            argv = tuple(argv)
            if argv[1] == "exec" and "sleep" in argv:
                workload_entered.set()
                assert release_workload.wait(timeout=5)
            return super().__call__(argv, **kwargs)

    layout = StateLayout(str(tmp_path / "state"))
    runner = ActiveWorkloadRunner()
    hooks = replace(
        _sync_hooks(
            [],
            [],
            synchronize=lambda value: (
                git_activity.append(value) or _empty_sync_result()
            ),
            run_hooks=lambda *_args: (
                hook_activity.append("hook") or SyncHooksOutcome()
            ),
        ),
        acquire_workload=lambda name: git_return.acquire_workload_lease(
            layout, name
        ),
        acquire_removal_admission=lambda name: (
            git_return.acquire_removal_admission(layout, name)
        ),
        try_acquire_workload_exclusive=lambda name: (
            git_return.try_acquire_workload_exclusive(layout, name)
        ),
        acquire_workload_exclusive=lambda name: (
            git_return.acquire_workload_exclusive(layout, name)
        ),
        removal_is_pending=lambda name: git_return.removal_is_pending(
            layout, name
        ),
        release_lock=lambda lock: lock.release(),
    )
    dependencies = MicrosandboxDependencies(run=runner)

    def invoke_exec():
        try:
            execute_provider_command(
                ("exec", "box", "--", "sleep", "60"),
                executable="/usr/bin/msb",
                inspect_target="box",
                environment={},
                dependencies=dependencies,
                lifecycle_hooks=hooks,
            )
        except BaseException as error:
            errors.append(error)

    workload = threading.Thread(target=invoke_exec)
    workload.start()
    assert workload_entered.wait(timeout=5)

    try:
        outcome = execute_provider_command(
            ("sync",),
            executable="/usr/bin/msb",
            selector="box",
            environment={},
            dependencies=dependencies,
            lifecycle_hooks=hooks,
        )
        assert outcome.exit_code == 0
        assert len(git_activity) == 1
        assert hook_activity == ["hook"]
    finally:
        release_workload.set()
        workload.join(timeout=5)

    assert errors == []
    assert not workload.is_alive()


def test_shared_coordinator_admits_ordinary_workloads_beside_live_session(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    detachable_live = True
    detachable = acquire_workload_lease(layout, "box")
    entered = [threading.Event(), threading.Event()]
    release = threading.Event()
    effects = []
    errors = []
    session_id = SessionId("1")

    def run(argv, **_kwargs):
        assert argv[1] == "inspect"
        return subprocess.CompletedProcess(
            argv,
            0,
            json.dumps(
                {"status": "Running", "active_config": {"labels": {}}}
            ),
            "",
        )

    hooks = _session_hooks(
        acquire_workload=lambda name: acquire_workload_lease(layout, name),
        acquire_removal_admission=lambda name: acquire_removal_admission(
            layout, name
        ),
        try_acquire_workload_exclusive=lambda name: (
            try_acquire_workload_exclusive(layout, name)
        ),
        release_lock=lambda lock: lock.release(),
        removal_is_pending=lambda name: removal_is_pending(layout, name),
        session_inventory=lambda _name: (
            ReconciliationResult(
                (
                    ReconciliationItem(
                        session_id, ReconciliationState.LIVE
                    ),
                )
            )
            if detachable_live
            else ReconciliationResult(())
        ),
    )

    def invoke(index):
        try:
            def workload(_recovery):
                lease = hooks.acquire_workload("box")
                try:
                    entered[index].set()
                    assert release.wait(timeout=5)
                    return index
                finally:
                    hooks.release_lock(lease)

            coordinate_managed_workload(
                "box",
                run=run,
                executable="/usr/bin/msb",
                environment={},
                hooks=hooks,
                workload=workload,
                coordinated_effect=microsandbox_backend._CoordinatedEffect(
                    lambda: effects.append("ordinary-finalize")
                ),
            )
        except BaseException as error:
            errors.append(error)

    threads = [
        threading.Thread(target=invoke, args=(index,)) for index in range(2)
    ]
    for thread in threads:
        thread.start()
    assert all(event.wait(timeout=5) for event in entered)
    assert try_acquire_workload_exclusive(layout, "box") is None

    release.set()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert errors == []
    assert effects == []

    detachable.release()
    detachable_live = False
    microsandbox_backend._reconcile_detachable_sessions_with_recovery(
        "box",
        run=run,
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        coordinated_effect=microsandbox_backend._CoordinatedEffect(
            lambda: effects.extend(("sync", "autostop"))
        ),
    )

    assert effects == ["sync", "autostop"]


def test_shared_coordinator_preserves_ordinary_no_session_behavior(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    events = []
    hooks = replace(
        _session_hooks(),
        acquire_workload=lambda name: acquire_workload_lease(layout, name),
        acquire_removal_admission=lambda name: acquire_removal_admission(
            layout, name
        ),
        try_acquire_workload_exclusive=lambda name: (
            try_acquire_workload_exclusive(layout, name)
        ),
        release_lock=lambda lock: lock.release(),
        session_inventory=None,
    )

    def workload(_recovery):
        lease = hooks.acquire_workload("box")
        try:
            events.append("workload")
            return CommandOutcome(exit_code=0)
        finally:
            hooks.release_lock(lease)

    value, result = coordinate_managed_workload(
        "box",
        run=lambda *_args, **_kwargs: pytest.fail(
            "ordinary running workload should not inspect provider sessions"
        ),
        executable="/usr/bin/msb",
        environment={},
        hooks=hooks,
        workload=workload,
        coordinated_effect=microsandbox_backend._CoordinatedEffect(
            lambda: events.append("finalize")
        ),
    )

    assert value == CommandOutcome(exit_code=0)
    assert result == ReconciliationResult(())
    assert events == ["workload", "finalize"]


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_real_generation_lock_covers_provider_lifecycle_and_removed_callback(
    tmp_path,
    command,
    monkeypatch,
):
    import libresbx.git_return as git_return

    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "config", "user.name", "Test User"),
        check=True,
    )
    subprocess.run(
        ("git", "-C", str(root), "config", "user.email", "test@example.invalid"),
        check=True,
    )
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "commit", "-qm", "seed"), check=True
    )
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="c" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    provider_entered = threading.Event()
    release_provider = threading.Event()
    removed_entered = threading.Event()
    release_removed = threading.Event()
    explicit_synced = threading.Event()
    explicit_lock_attempted = threading.Event()
    errors = []
    real_flock = git_return.fcntl.flock

    def observed_flock(descriptor, operation):
        if (
            threading.current_thread().name == "explicit-sync"
            and operation == git_return.fcntl.LOCK_EX
        ):
            explicit_lock_attempted.set()
        return real_flock(descriptor, operation)

    monkeypatch.setattr(git_return.fcntl, "flock", observed_flock)

    class BlockingRunner(LifecycleSyncRunner):
        def __call__(self, argv, **kwargs):
            argv = tuple(argv)
            if argv[1] == command and (
                command == "stop" or len(argv) == 3
            ):
                provider_entered.set()
                assert release_provider.wait(timeout=5)
            return super().__call__(argv, **kwargs)

    runner = BlockingRunner()
    sync_calls = 0

    def synchronize(value):
        nonlocal sync_calls
        assert value is state
        sync_calls += 1
        if sync_calls == 2:
            explicit_synced.set()
        return _empty_sync_result()

    def removed(value, _result):
        assert value is state
        removed_entered.set()
        assert release_removed.wait(timeout=5)

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda *_args: state,
        revalidate_isolated=lambda *_args: state,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=generation_sync_lock,
        same_generation=lambda left, right: left is right,
        synchronize_locked=synchronize,
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=removed,
        **_unused_workload_hooks(),
    )
    dependencies = MicrosandboxDependencies(run=runner)

    def invoke(operation):
        try:
            execute_provider_command(
                (operation,),
                executable="/usr/bin/msb",
                selector="box",
                environment={},
                dependencies=dependencies,
                lifecycle_hooks=hooks,
            )
        except BaseException as error:
            errors.append(error)

    lifecycle = threading.Thread(target=invoke, args=(command,))
    explicit = threading.Thread(
        target=invoke,
        args=("sync",),
        name="explicit-sync",
    )
    lifecycle.start()
    assert provider_entered.wait(timeout=5)
    explicit.start()
    assert explicit_lock_attempted.wait(timeout=5)
    assert not explicit_synced.wait(timeout=0.1)
    release_provider.set()
    if command == "rm":
        assert removed_entered.wait(timeout=5)
        assert not explicit_synced.wait(timeout=0.1)
        release_removed.set()
    lifecycle.join(timeout=5)
    explicit.join(timeout=5)

    assert errors == []
    assert not lifecycle.is_alive()
    assert not explicit.is_alive()
    assert explicit_synced.is_set()


def test_production_generation_lock_blocks_provider_stop_during_explicit_sync(
    tmp_path,
):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "config", "user.name", "Test User"),
        check=True,
    )
    subprocess.run(
        ("git", "-C", str(root), "config", "user.email", "test@example.invalid"),
        check=True,
    )
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "commit", "-qm", "seed"), check=True
    )
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="a" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    runner = LifecycleSyncRunner()
    entered = threading.Event()
    release = threading.Event()
    outcomes = []

    def synchronize(value):
        assert value is state
        entered.set()
        assert release.wait(timeout=5)
        return _empty_sync_result()

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda *_args: state,
        revalidate_isolated=lambda *_args: state,
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=generation_sync_lock,
        same_generation=lambda left, right: (
            left.manifest.sandbox_name,
            left.manifest.identity,
            left.manifest.generation,
        )
        == (
            right.manifest.sandbox_name,
            right.manifest.identity,
            right.manifest.generation,
        ),
        synchronize_locked=synchronize,
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda *_args: None,
        report_explicit_sync=lambda *_args: None,
        report_stale_snapshot=lambda *_args: None,
        removed=lambda *_args: None,
        **_unused_workload_hooks(),
    )
    dependencies = MicrosandboxDependencies(run=runner)

    explicit = threading.Thread(
        target=lambda: outcomes.append(
            execute_provider_command(
                ("sync",),
                executable="/usr/bin/msb",
                selector="box",
                environment={},
                dependencies=dependencies,
                lifecycle_hooks=hooks,
            )
        )
    )
    lifecycle = threading.Thread(
        target=lambda: outcomes.append(
            execute_provider_command(
                ("stop",),
                executable="/usr/bin/msb",
                selector="box",
                environment={},
                dependencies=dependencies,
                lifecycle_hooks=hooks,
            )
        )
    )
    explicit.start()
    assert entered.wait(timeout=5)
    lifecycle.start()
    lifecycle.join(timeout=0.1)
    assert lifecycle.is_alive()
    assert not any(call[1] == "stop" for call in runner.calls)
    release.set()
    explicit.join(timeout=5)
    lifecycle.join(timeout=5)

    assert not explicit.is_alive()
    assert not lifecycle.is_alive()
    assert any(call[1] == "stop" for call in runner.calls)
    assert len(outcomes) == 2


def test_lifecycle_hooks_have_separate_explicit_sync_reporting_seam(tmp_path):
    from libresbx.cli import _provider_lifecycle_hooks

    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "config", "user.name", "Test User"),
        check=True,
    )
    subprocess.run(
        ("git", "-C", str(root), "config", "user.email", "test@example.invalid"),
        check=True,
    )
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "commit", "-qm", "seed"), check=True
    )
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    labels = {
        "sbx.managed": "true",
        "sbx.workspace-mode": "isolated-git",
        "sbx.identity": state.manifest.identity,
        "sbx.cwd": state.manifest.guest_root,
        "sbx.host-cwd": state.manifest.source_root,
        **dict(state.labels),
    }
    hooks = _provider_lifecycle_hooks(
        layout, "/usr/bin/msb", {"HOME": str(tmp_path)}
    )
    isolated = hooks.load_isolated("box", labels)
    assert isolated is not None
    equal = replace(isolated, state=replace(state))
    assert hooks.same_generation(isolated, equal)
    for field, value in (
        ("sandbox_name", "other-box"),
        ("identity", "e" * 64),
        ("generation", "different-generation"),
    ):
        different = replace(
            isolated,
            state=replace(
                state,
                manifest=replace(state.manifest, **{field: value}),
            ),
        )
        assert not hooks.same_generation(isolated, different)
    hooks.report_explicit_sync(
        "box",
        MicrosandboxSyncOutcome(
            outbound=SyncDirectionState.COMPLETED,
            inbound=SyncDirectionState.COMPLETED,
            runtime=SyncRuntimeState.RUNNING,
            outbound_result=DirectSyncResult(
                state.manifest.remote_tracking_prefix, (), (), "0" * 64
            ),
        ),
    )


def test_production_lifecycle_wires_stopped_port_cleanup(tmp_path, monkeypatch):
    import libresbx.cli as cli

    observed = []
    environment = {
        "HOME": str(tmp_path / "home"),
        "MSB_HOME": str(tmp_path / "msb"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }
    monkeypatch.setattr(
        cli,
        "cleanup_stopped_sandbox",
        lambda name, labels, **kwargs: observed.append(
            (name, dict(labels), kwargs["environment"])
        ),
    )
    hooks = cli._provider_lifecycle_hooks(
        StateLayout(str(tmp_path / "state")),
        "/usr/bin/msb",
        environment,
    )

    assert hooks.ports_stopped is not None
    hooks.ports_stopped("box", {"sbx.managed": "true"})

    assert observed == [("box", {"sbx.managed": "true"}, environment)]


def test_production_lifecycle_no_hook_fast_path_never_materializes_helper(
    tmp_path,
):
    from libresbx.cli import _provider_lifecycle_hooks

    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    labels = {
        "sbx.managed": "true",
        "sbx.workspace-mode": "isolated-git",
        "sbx.identity": state.manifest.identity,
        "sbx.cwd": state.manifest.guest_root,
        "sbx.host-cwd": state.manifest.source_root,
        **dict(state.labels),
    }
    hooks = _provider_lifecycle_hooks(
        layout, "/usr/bin/msb", {"HOME": str(tmp_path)}
    )
    isolated = hooks.load_isolated("box", labels)
    assert isolated is not None

    outcome = hooks.run_sync_hooks_locked(
        isolated,
        "sync",
        (),
    )

    assert outcome == SyncHooksOutcome()


def test_production_lifecycle_loads_fresh_target_config_and_exposures(
    tmp_path,
    monkeypatch,
):
    import libresbx.cli as cli
    from libresbx.cli import _provider_lifecycle_hooks
    from libresbx.config import ConfigStore

    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    labels = {
        "sbx.managed": "true",
        "sbx.workspace-mode": "isolated-git",
        "sbx.identity": state.manifest.identity,
        "sbx.cwd": state.manifest.guest_root,
        "sbx.host-cwd": state.manifest.source_root,
        **dict(state.labels),
    }
    store = ConfigStore(str(root), home=str(tmp_path))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("sync-hook publish /trusted/publish\n")
    captured = {}
    admission_events = []

    def run_hooks(configured, **kwargs):
        admission_events.append("hook-runner")
        captured["configured"] = configured
        captured.update(kwargs)
        return SyncHooksOutcome()

    monkeypatch.setattr(cli, "run_sync_hooks", run_hooks)
    provider = tmp_path / "msb"
    provider.write_text("#!/bin/sh\nexit 0\n")
    provider.chmod(0o700)
    hooks = _provider_lifecycle_hooks(
        layout,
        str(provider),
        {"HOME": str(tmp_path)},
        MicrosandboxDependencies(
            run=lambda argv, **kwargs: (
                admission_events.append("provider-admission")
                or subprocess.CompletedProcess(argv, 0, "msb 0.6.6\n", "")
            ),
        ),
    )
    isolated = hooks.load_isolated("box", labels)
    assert isolated is not None

    share = tmp_path / "writable"
    share.mkdir()
    outcome = hooks.run_sync_hooks_locked(
        isolated,
        "pre-stop",
        (str(share),),
    )

    assert outcome.succeeded
    assert [hook.name for hook in captured["configured"]] == ["publish"]
    assert captured["reason"] == "pre-stop"
    assert captured["host_project"] == str(root)
    assert captured["guest_root"] == state.manifest.guest_root
    assert captured["writable_exposures"] == (str(share),)
    assert captured["driver"] is not None
    assert admission_events == ["provider-admission", "hook-runner"]


def test_lifecycle_inspection_selects_only_active_writable_bind_sources():
    active = {
        "mounts": [
            {
                "type": "Bind",
                "host": "/writable-directory",
                "guest": "/guest/write",
                "options": {"readonly": False},
            },
            {
                "type": "Bind",
                "host": "/read-only-directory",
                "guest": "/guest/read",
                "options": {"readonly": True},
            },
            {
                "type": "Tmpfs",
                "host": "/not-a-host-bind",
                "guest": "/guest/tmp",
            },
        ]
    }

    assert microsandbox_backend._inspection_writable_host_exposures(active) == (
        "/writable-directory",
    )


def test_guest_sync_operations_use_exact_production_provider_argv():
    calls = []

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    operations = _guest_sync_operations(
        run,
        "/usr/bin/msb",
        {"HOME": "/host/home"},
        "box",
    )
    operations.copy_bundle("/host/heads.bundle", "/tmp/heads.bundle")
    operations.execute("/workspace/project", ("git", "status"))
    operations.remove_temporary("/tmp/heads.bundle")

    assert calls == [
        (
            "/usr/bin/msb",
            "copy",
            "/host/heads.bundle",
            "box:/tmp/heads.bundle",
        ),
        (
            "/usr/bin/msb",
            "exec",
            "--no-tty",
            "--quiet",
            "--user",
            "root",
            "box",
            "--",
            "chmod",
            "0444",
            "--",
            "/tmp/heads.bundle",
        ),
        (
            "/usr/bin/msb",
            "exec",
            "--no-tty",
            "--quiet",
            "--workdir",
            "/workspace/project",
            "box",
            "--",
            "git",
            "status",
        ),
        (
            "/usr/bin/msb",
            "exec",
            "--no-tty",
            "--quiet",
            "--user",
            "root",
            "box",
            "--",
            "rm",
            "-f",
            "--",
            "/tmp/heads.bundle",
        ),
    ]


def test_guest_sync_operations_classify_aggregate_output_overflow_as_limit(
    monkeypatch,
):
    def aggregate_overflow(argv, **kwargs):
        half = kwargs["output_limit"] // 2
        return subprocess.CompletedProcess(
            argv,
            0,
            b"o" * half,
            b"e" * (half + 1),
        )

    monkeypatch.setattr(
        microsandbox_backend,
        "_run_with_bounded_output",
        aggregate_overflow,
    )
    operations = _guest_sync_operations(
        microsandbox_backend.subprocess.run,
        "/usr/bin/msb",
        {"HOME": "/host/home"},
        "box",
    )

    with pytest.raises(GitSyncFailure) as caught:
        operations.execute("/workspace/project", ("git", "status"))

    assert caught.value.category == "resource-limit"


@pytest.mark.parametrize("command", ["chmod", "rm"])
def test_guest_sync_operations_classify_privileged_temp_failures_as_transport(
    command,
):
    calls = []

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(
            argv,
            17 if command in argv else 0,
            "",
            "",
        )

    operations = _guest_sync_operations(
        run,
        "/usr/bin/msb",
        {"HOME": "/host/home"},
        "box",
    )

    with pytest.raises(GitSyncFailure) as caught:
        if command == "chmod":
            operations.copy_bundle("/host/heads.bundle", "/tmp/heads.bundle")
        else:
            operations.remove_temporary("/tmp/heads.bundle")

    assert caught.value.category == "transport"
    privileged = calls[-1]
    assert privileged[privileged.index("--user") + 1] == "root"
    assert privileged[-4:] == (
        command,
        "0444" if command == "chmod" else "-f",
        "--",
        "/tmp/heads.bundle",
    )


@pytest.mark.parametrize("stdout", ["not-json", "[]", "{}", '{"status":"Paused"}'])
def test_provider_exec_rejects_malformed_or_unrunnable_state(stdout):
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    with pytest.raises(InfrastructureFailure):
        execute_provider_command(
            ("exec", "--no-tty", "box", "--", "true"),
            executable="/opt/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )
    assert len(calls) == 1


def test_plan_maps_live_writes_private_copies_resources_and_network(tmp_path):
    writable = tmp_path / "output"
    copied = tmp_path.parent / f"{tmp_path.name}-reference"
    writable.mkdir()
    copied.mkdir()

    plan = _plan(
        tmp_path,
        binds=(str(writable),),
        ro_binds=(str(copied),),
        network=True,
        cpus="4",
        memory="2048m",
        environment=(("MODE", "test"),),
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert plan.image == default_image({})
    assert plan.cpus == 4
    assert plan.memory == "2048M"
    assert "--no-net" not in argv
    assert f"sbx.cwd={tmp_path}" in argv
    assert ("--mount-dir", f"{tmp_path}:{tmp_path}") == tuple(
        argv[argv.index("--mount-dir") : argv.index("--mount-dir") + 2]
    )
    assert "--copy-dir" in argv
    assert f"{copied}:{copied}" in argv
    assert plan.projections[-1].mode is ProjectionMode.READ_ONLY
    assert plan.exec_argv("/usr/bin/msb")[-2:] == ("python3", "-V")


def test_agent_defaults_use_host_cpus_and_half_memory_before_identity(
    tmp_path, monkeypatch
):
    gib = 1024**3
    page_size = 4096
    host = {"SC_PHYS_PAGES": 16 * gib // page_size, "SC_PAGE_SIZE": page_size}
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    monkeypatch.setattr(os, "sysconf", host.__getitem__)

    first = _plan(tmp_path, command=("codex",), agent="codex")
    first_create = first.create_argv("/usr/bin/msb")

    assert first.cpus == 8
    assert first.memory == "8192M"
    assert first_create[first_create.index("--cpus") + 1] == "8"
    assert first_create[first_create.index("--memory") + 1] == "8192M"

    host["SC_PHYS_PAGES"] = 8 * gib // page_size
    second = _plan(tmp_path, command=("codex",), agent="codex")

    assert second.memory == "4096M"
    assert second.identity != first.identity
    assert second.sandbox_name != first.sandbox_name


def test_agent_default_memory_is_capped_at_32_gib(tmp_path, monkeypatch):
    gib = 1024**3
    page_size = 4096
    host = {"SC_PHYS_PAGES": 128 * gib // page_size, "SC_PAGE_SIZE": page_size}
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    monkeypatch.setattr(os, "sysconf", host.__getitem__)

    plan = _plan(tmp_path, command=("claude",), agent="claude")

    assert plan.cpus == 4
    assert plan.memory == "32768M"


def test_explicit_agent_resources_override_host_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(
        os,
        "cpu_count",
        lambda: (_ for _ in ()).throw(AssertionError("unexpected CPU lookup")),
    )
    monkeypatch.setattr(
        os,
        "sysconf",
        lambda _name: (_ for _ in ()).throw(
            AssertionError("unexpected memory lookup")
        ),
    )

    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        cpus="3",
        memory="2G",
    )

    assert plan.cpus == 3
    assert plan.memory == "2G"


@pytest.mark.parametrize(
    ("tty", "mode"),
    ((True, "--tty"), (False, "--stream")),
)
def test_agent_exec_uses_one_native_microsandbox_terminal_mode(
    tmp_path, tty, mode
):
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        cpus="2",
        memory="2G",
        tty=tty,
    )

    argv = plan.exec_argv("/usr/bin/msb")

    assert argv[:4] == ("/usr/bin/msb", "exec", "--quiet", mode)
    assert argv.count("--tty") == (1 if tty else 0)
    assert argv.count("--stream") == (0 if tty else 1)


def test_interactive_agent_gets_attached_terminal_environment_with_overrides(
    tmp_path,
):
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        cpus="2",
        memory="2G",
        tty=True,
        host_environment={
            "TERM": "host-term-is-not-forwarded",
            "COLORTERM": "truecolor",
            "TERM_PROGRAM": "ghostty",
            "TERM_PROGRAM_VERSION": "1.2.3",
            "TERM_FEATURES": "sixel",
            "DISPLAY": ":0",
        },
        environment=(("TERM", "screen-256color"), ("COLORTERM", "explicit")),
    )

    argv = plan.exec_argv("/usr/bin/msb")
    forwarded = tuple(
        argv[index + 1]
        for index, argument in enumerate(argv[:-1])
        if argument == "--env"
    )

    assert forwarded == (
        "TERM=screen-256color",
        "COLORTERM=explicit",
        "TERM_PROGRAM=ghostty",
        "TERM_PROGRAM_VERSION=1.2.3",
        "TERM_FEATURES=sixel",
    )
    assert all(not item.startswith("DISPLAY=") for item in forwarded)


def test_redirected_agent_does_not_add_terminal_environment(tmp_path):
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        cpus="2",
        memory="2G",
        tty=False,
        host_environment={"COLORTERM": "truecolor"},
    )

    assert "--env" not in plan.exec_argv("/usr/bin/msb")


def test_terminal_metadata_does_not_change_persistent_identity(tmp_path):
    common = {
        "command": ("codex",),
        "agent": "codex",
        "cpus": "2",
        "memory": "2G",
        "tty": True,
    }
    first = _plan(
        tmp_path,
        host_environment={"TERM_PROGRAM": "first"},
        **common,
    )
    second = _plan(
        tmp_path,
        host_environment={"TERM_PROGRAM": "second"},
        **common,
    )

    assert first.identity == second.identity
    assert first.sandbox_name == second.sandbox_name
    assert first.exec_argv("/usr/bin/msb") != second.exec_argv("/usr/bin/msb")


def test_project_destination_is_created_before_mount_and_exec_uses_workdir(tmp_path):
    plan = _plan(tmp_path)
    identity = plan.identity

    argv = plan.create_argv("/usr/bin/msb")
    mkdir = next(
        index
        for index, argument in enumerate(argv[:-1])
        if argument == "--mkdir" and argv[index + 1] == str(tmp_path)
    )
    mount = next(
        index
        for index, argument in enumerate(argv[:-1])
        if argument == "--mount-dir"
        and argv[index + 1] == f"{tmp_path}:{tmp_path}"
    )

    assert "--workdir" not in argv
    assert mkdir < mount
    assert plan.create_argv("/usr/bin/msb") == argv
    assert plan.identity == identity
    exec_argv = plan.exec_argv("/usr/bin/msb")
    exec_workdir = exec_argv.index("--workdir")
    assert exec_argv[exec_workdir + 1] == str(tmp_path)


def test_plan_masks_hidden_project_file_after_live_directory_mount(tmp_path):
    config = tmp_path / ".libresbx"
    config.write_text("secret fixture")

    plan = _plan(tmp_path, hidden_paths=(str(config),))
    argv = plan.create_argv("/usr/bin/msb")
    mount_directory = argv.index("--mount-dir")
    mask = max(
        index for index, argument in enumerate(argv) if argument == "--mount-file"
    )

    assert mount_directory < mask
    assert argv[mask + 1].endswith(f":{config}:ro")


def test_git_workspace_plan_copies_isolated_root_and_preserves_relative_cwd(tmp_path):
    root = tmp_path / "project"
    nested = root / "src" / "pkg"
    nested.mkdir(parents=True)
    reference = tmp_path / "reference"
    reference.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(nested))

    plan = MicrosandboxPlan.build(
        str(nested),
        ("pwd",),
        ro_binds=(str(reference),),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert policy.mode is WorkspaceMode.ISOLATED_GIT
    assert plan.cwd == "/sandboxed-git/project/src/pkg"
    assert "sbx.cwd=/sandboxed-git/project/src/pkg" in argv
    assert f"sbx.host-cwd={nested}" in argv
    assert "sbx.workspace-mode=isolated-git" in argv
    assert f"{root}:/sandboxed-git/project" not in argv
    assert ("--mkdir", "/sandboxed-git") == tuple(
        argv[argv.index("--mkdir") : argv.index("--mkdir") + 2]
    )
    assert f"{reference}:{reference}" in argv
    assert argv[argv.index(f"{reference}:{reference}") - 1] == "--copy-dir"
    assert plan.isolated_workspace_copy_argv("/usr/bin/msb") == (
        "/usr/bin/msb",
        "copy",
        "--quiet",
        str(root),
        f"{plan.sandbox_name}:/sandboxed-git/project",
    )
    assert f"{root}:{root}" not in argv
    assert plan.exec_argv("/usr/bin/msb")[5:7] == (
        "/sandboxed-git/project/src/pkg",
        plan.sandbox_name,
    )


def test_no_git_isolation_plan_renders_exact_file_and_directory_masks(tmp_path):
    (tmp_path / ".mcp.json").touch()
    (tmp_path / ".codex").mkdir()
    policy = plan_workspace(str(tmp_path))
    layout = StateLayout(str(tmp_path.parent / "state"))

    plan = MicrosandboxPlan.build(
        str(tmp_path),
        workspace_policy=policy,
        state_layout=layout,
    )
    argv = plan.create_argv("/usr/bin/msb")

    guest_root = f"/sandboxed/{tmp_path.name}"
    file_spec = f"{os.path.dirname(__import__('libresbx').__file__)}/_empty:{guest_root}/.mcp.json:ro"
    directory_spec = f"{layout.mask_directory}:{guest_root}/.codex:ro"
    assert file_spec in argv
    assert argv[argv.index(file_spec) - 1] == "--mount-file"
    assert directory_spec in argv
    assert argv[argv.index(directory_spec) - 1] == "--mount-dir"
    assert argv.index(f"{tmp_path}:{guest_root}") < argv.index(file_spec)
    assert "sbx.workspace-mode=live-non-git" in argv


def test_workspace_mode_changes_persistent_identity(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    isolated_policy = plan_workspace(str(root))
    no_isolation_policy = plan_workspace(
        str(root), no_git_isolation=True, preview=True
    )
    layout = StateLayout(str(tmp_path / "state"))

    private = MicrosandboxPlan.build(
        str(root), workspace_policy=isolated_policy, state_layout=layout
    )
    live = MicrosandboxPlan.build(
        str(root), workspace_policy=no_isolation_policy, state_layout=layout
    )

    assert private.identity != live.identity
    assert private.sandbox_name != live.sandbox_name
    assert "sbx.workspace-mode=live-git" in live.create_argv("/usr/bin/msb")


def test_git_seed_mode_changes_persistent_identity(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    layout = StateLayout(str(tmp_path / "state"))

    fast = MicrosandboxPlan.build(
        str(root),
        workspace_policy=plan_workspace(str(root), git_seed_mode="fast"),
        state_layout=layout,
    )
    hardened = MicrosandboxPlan.build(
        str(root),
        workspace_policy=plan_workspace(str(root), git_seed_mode="hardened"),
        state_layout=layout,
    )

    assert fast.identity != hardened.identity
    assert fast.sandbox_name != hardened.sandbox_name


def test_live_workspace_inherits_matching_immediate_parent_ownership(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    policy = plan_workspace(str(project))
    plan = MicrosandboxPlan.build(
        str(project),
        command=("workload",),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )

    assert plan.workspace_parent_ownership == (
        "/sandboxed/project",
        "/sandboxed",
    )
    assert plan.workspace_parent_ownership_argv("/usr/bin/msb")[-4:] == (
        "chown",
        "--reference=/sandboxed/project",
        "--",
        "/sandboxed",
    )


def test_live_workspace_keeps_differently_owned_host_parent(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    policy = plan_workspace(str(project))
    actual = os.stat(project)

    def stat_path(path):
        if path == str(tmp_path):
            return SimpleNamespace(st_uid=actual.st_uid + 1, st_gid=actual.st_gid)
        return actual

    plan = MicrosandboxPlan.build(
        str(project),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
        stat_path=stat_path,
    )

    assert plan.workspace_parent_ownership is None


def test_new_live_sandbox_aligns_parent_before_workload(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    policy = plan_workspace(str(project))
    plan = MicrosandboxPlan.build(
        str(project),
        command=("workload",),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    ).execute()

    assert outcome.exit_code == 0
    assert calls == [
        ("/usr/bin/msb", "list", "--format", "json"),
        plan.create_argv("/usr/bin/msb"),
        plan.workspace_parent_ownership_argv("/usr/bin/msb"),
        plan.exec_argv("/usr/bin/msb"),
    ]


@pytest.mark.parametrize(
    ("agent", "tty", "command", "uses_pty"),
    (
        ("codex", True, ("codex",), True),
        ("claude", True, ("/opt/bin/claude", "--resume"), True),
        ("codex", False, ("codex",), False),
        (None, True, ("codex",), False),
        ("codex", True, (), False),
        ("codex", True, ("bash",), False),
        ("claude", True, ("bash",), False),
        ("codex", True, ("/opt/bin/not-codex",), False),
    ),
)
def test_host_paste_pty_has_exact_four_part_workload_guard(
    tmp_path, agent, tty, command, uses_pty
):
    plan = _plan(
        tmp_path,
        command=command,
        agent=agent,
        tty=tty,
        host_environment={},
    )
    ordinary_calls = []
    pty_calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        ordinary_calls.append((argv, kwargs))
        stdout = "[]" if argv[1] == "list" else ""
        returncode = 31 if argv == plan.exec_argv("/usr/bin/msb") else 0
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    def pty_run(argv, **kwargs):
        pty_calls.append((tuple(argv), kwargs))
        return 23

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"TERM": "xterm"},
        dependencies=MicrosandboxDependencies(run=run, pty_run=pty_run),
    ).execute()

    if uses_pty:
        assert outcome.exit_code == 23
        assert len(pty_calls) == 1
        assert pty_calls[0][0] == plan.exec_argv("/usr/bin/msb")
        assert pty_calls[0][1]["environment"] == {"TERM": "xterm"}
        assert callable(pty_calls[0][1]["paste"])
        assert not any(
            argv == plan.exec_argv("/usr/bin/msb") for argv, _kwargs in ordinary_calls
        )
    else:
        assert outcome.exit_code == 31
        assert pty_calls == []
        workload = next(
            kwargs
            for argv, kwargs in ordinary_calls
            if argv == plan.exec_argv("/usr/bin/msb")
        )
        assert workload == {"env": {"TERM": "xterm"}, "check": False}


def test_host_paste_pty_uses_the_configured_clipboard_dependency_seam(
    tmp_path, monkeypatch
):
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        tty=True,
        host_environment={},
    )
    paste_dependencies = HostPasteDependencies(which=lambda _command: None)
    observed = []

    def fake_host_paste(sandbox_name, *, msb_executable, dependencies):
        observed.append((sandbox_name, msb_executable, dependencies))
        return HostPasteResult((), True)

    def run(argv, **kwargs):
        argv = tuple(argv)
        stdout = "[]" if argv[1] == "list" else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def pty_run(_argv, **kwargs):
        result = kwargs["paste"]()
        assert result == HostPasteResult((), True)
        return 0

    monkeypatch.setattr(
        "libresbx.microsandbox_backend.host_paste", fake_host_paste
    )
    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=run,
            pty_run=pty_run,
            host_paste=paste_dependencies,
        ),
    ).execute()

    assert outcome.exit_code == 0
    assert observed == [
        (plan.sandbox_name, "/usr/bin/msb", paste_dependencies)
    ]


def test_provider_copy_never_uses_managed_host_paste_pty():
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 19, "", "")

    def forbidden_pty(*_args, **_kwargs):
        raise AssertionError("provider copy entered managed PTY runner")

    outcome = execute_provider_command(
        ("copy", "local", "box:/tmp/item"),
        executable="/usr/bin/msb",
        environment={"HOME": "/host"},
        dependencies=MicrosandboxDependencies(
            run=run,
            pty_run=forbidden_pty,
        ),
    )

    assert outcome.exit_code == 19
    assert calls == [
        (
            ("/usr/bin/msb", "copy", "local", "box:/tmp/item"),
            {"env": {"HOME": "/host"}, "check": False},
        )
    ]


def test_session_holds_actual_workload_lease_until_explicit_close(tmp_path):
    plan = _plan(tmp_path)
    events = []
    lease = object()

    def run(argv, **kwargs):
        argv = tuple(argv)
        events.append(argv[1])
        stdout = "[]" if argv[1] == "list" else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    hooks = SimpleNamespace(
        acquire_workload=lambda name: (
            events.append(f"acquire:{name}") or lease
        ),
        release_lock=lambda value: events.append(
            f"release:{value is lease}"
        ),
        removal_is_pending=lambda _name: False,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
    )

    assert session.execute().exit_code == 0
    assert events[0] == f"acquire:{plan.sandbox_name}"
    assert not any(str(event).startswith("release:") for event in events)
    session.close()
    session.close()

    assert events[-1] == "release:True"
    assert events.count("release:True") == 1


def _production_lifecycle_state(tmp_path):
    from libresbx.cli import _provider_lifecycle_hooks

    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "config", "user.name", "Test User"),
        check=True,
    )
    subprocess.run(
        ("git", "-C", str(root), "config", "user.email", "test@example.invalid"),
        check=True,
    )
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        ("git", "-C", str(root), "commit", "-qm", "seed"), check=True
    )
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="9" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-29T00:00:00Z",
    )
    labels = {
        "sbx.managed": "true",
        "sbx.workspace-mode": "isolated-git",
        "sbx.identity": state.manifest.identity,
        "sbx.cwd": state.manifest.guest_root,
        "sbx.host-cwd": state.manifest.source_root,
        **dict(state.labels),
    }
    hooks = _provider_lifecycle_hooks(
        layout, "/usr/bin/msb", {"HOME": str(tmp_path)}
    )
    return root, layout, state, labels, hooks


def _run_real_post_boundary_removal_race(tmp_path, boundary):
    _root, _layout, state, labels, base_hooks = _production_lifecycle_state(
        tmp_path
    )
    isolated = base_hooks.load_isolated("box", labels)
    assert isolated is not None
    probe_finished = threading.Event()
    admission_acquired = threading.Event()
    provider_removed = threading.Event()
    events = []
    errors = []

    class RemovalRaceRunner(LifecycleSyncRunner):
        def __init__(self):
            super().__init__(events=events)
            self.labels = labels

        def __call__(self, argv, **kwargs):
            argv = tuple(argv)
            if argv[1] == "list" and provider_removed.is_set():
                events.append("verify-provider-absent")
                return subprocess.CompletedProcess(argv, 0, "[]", "")
            if argv[1] == "inspect" and provider_removed.is_set():
                raise AssertionError("removed provider target was inspected")
            return super().__call__(argv, **kwargs)

    runner = RemovalRaceRunner()
    production_pending = base_hooks.removal_is_pending

    def pending_after_removal_starts(name):
        assert production_pending(name) is False
        events.append("probe-finished")
        probe_finished.set()
        assert admission_acquired.wait(timeout=5)
        return False

    def synchronize_locked(_value):
        events.append(f"{boundary}-sync")
        return _empty_sync_result()

    def run_sync_hooks_locked(*_args):
        return SyncHooksOutcome()

    hooks = replace(
        base_hooks,
        removal_is_pending=pending_after_removal_starts,
        synchronize_locked=synchronize_locked,
        run_sync_hooks_locked=run_sync_hooks_locked,
    )

    def remove_after_probe():
        try:
            assert probe_finished.wait(timeout=5)
            admission = hooks.acquire_removal_admission("box")
            admission_acquired.set()
            events.append("removal-admission")
            exclusive = hooks.acquire_workload_exclusive("box")
            events.append("removal-exclusive")
            try:
                provider_removed.set()
                events.append("provider-removed")
                hooks.removed(isolated, _empty_sync_result())
                events.append("generation-removed")
            finally:
                hooks.release_lock(exclusive)
                hooks.release_lock(admission)
        except BaseException as error:
            errors.append(error)
            admission_acquired.set()

    remover = threading.Thread(target=remove_after_probe)
    remover.start()
    if boundary == "post-run":
        session = MicrosandboxSession(
            replace(_plan(tmp_path), sandbox_name="box"),
            executable="/usr/bin/msb",
            host_environment={"HOME": str(tmp_path)},
            dependencies=MicrosandboxDependencies(run=runner),
            lifecycle_hooks=hooks,
        )
        session._workload_lease = hooks.acquire_workload("box")
        result = session.synchronize_after_workload()
        assert result is not None
    else:
        outcome = execute_provider_command(
            ("exec", "box", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="box",
            environment={"HOME": str(tmp_path)},
            dependencies=MicrosandboxDependencies(run=runner),
            lifecycle_hooks=hooks,
        )
        assert outcome.exit_code == 0
    remover.join(timeout=5)

    assert not remover.is_alive()
    assert errors == []
    assert not os.path.lexists(state.directory)
    assert events.index("probe-finished") < events.index("removal-admission")
    assert events.index("removal-admission") < events.index("removal-exclusive")
    assert events.index(f"{boundary}-sync") < events.index("provider-removed")
    assert "verify-provider-absent" not in events


def test_post_run_preserves_session_lease_through_sync(
    tmp_path,
):
    events = []
    shared = object()

    def run_hooks(_isolated, reason, _exposures):
        events.append(("hooks", reason))
        return SyncHooksOutcome()

    hooks = replace(
        _sync_hooks(events, [], run_hooks=run_hooks),
        acquire_workload=lambda name: pytest.fail(
            f"post-run sync replaced the existing lease for {name}"
        ),
        release_lock=lambda token: events.append("release-session-lease"),
    )
    plan = replace(_plan(tmp_path), sandbox_name="box")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=LifecycleSyncRunner(events=events)
        ),
        lifecycle_hooks=hooks,
    )
    session._workload_lease = shared

    session.synchronize_after_workload()

    assert events.index("outbound") < events.index(("hooks", "post-run"))
    assert events.index(("hooks", "post-run")) < events.index(
        "release-session-lease"
    )


def test_post_run_without_session_lease_acquires_before_initial_probe(tmp_path):
    events = []
    lease = object()

    class ProbeRunner(LifecycleSyncRunner):
        def __call__(self, argv, **kwargs):
            if tuple(argv)[1] == "inspect":
                events.append("inspect")
            return super().__call__(argv, **kwargs)

    hooks = replace(
        _sync_hooks(events, []),
        acquire_workload=lambda name: (
            events.append(("acquire-shared", name)) or lease
        ),
        release_lock=lambda token: events.append("release-shared"),
    )
    session = MicrosandboxSession(
        replace(_plan(tmp_path), sandbox_name="box"),
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=ProbeRunner(events=events)),
        lifecycle_hooks=hooks,
    )

    session.synchronize_after_workload()

    assert events.index(("acquire-shared", "box")) < events.index("inspect")
    assert events.index("outbound") < events.index("release-shared")


def test_post_run_hook_failure_propagates_structured_lifecycle_facts(tmp_path):
    events = []
    lease = object()
    hooks = replace(
        _sync_hooks(
            events,
            [],
            run_hooks=lambda *_args: SyncHooksOutcome(
                failure="hook 'after' exited with status 4",
                host_may_have_changed=True,
            ),
        ),
        acquire_workload=lambda _name: lease,
        release_lock=lambda token: events.append(("release", token)),
    )
    session = MicrosandboxSession(
        replace(_plan(tmp_path), sandbox_name="box"),
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=LifecycleSyncRunner(events=events)
        ),
        lifecycle_hooks=hooks,
    )
    session._workload_lease = hooks.acquire_workload("box")

    with pytest.raises(MicrosandboxLifecycleSyncFailure) as captured:
        session.synchronize_after_workload()

    assert captured.value.reason == "post-run"
    assert captured.value.runtime_restored is True
    assert captured.value.restoration_failure is None
    assert captured.value.hook_outcome == SyncHooksOutcome(
        failure="hook 'after' exited with status 4",
        host_may_have_changed=True,
    )
    rendered = render_microsandbox_sync_failure(captured.value)
    assert "Synchronization hook failed" in rendered
    assert "Synchronization hook effects may have been retained." in rendered
    assert events[-1] == ("release", lease)


def test_post_run_shared_sync_lease_precedes_removal_after_probe(tmp_path):
    _run_real_post_boundary_removal_race(tmp_path, "post-run")


def test_post_exec_hook_failure_propagates_structured_lifecycle_facts():
    events = []
    hooks = _sync_hooks(
        events,
        [],
        run_hooks=lambda *_args: SyncHooksOutcome(
            failure="hook 'after' exited with status 4",
            host_may_have_changed=True,
        ),
    )

    with pytest.raises(MicrosandboxLifecycleSyncFailure) as captured:
        execute_provider_command(
            ("exec", "box", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(
                run=LifecycleSyncRunner(events=events)
            ),
            lifecycle_hooks=hooks,
        )

    assert captured.value.reason == "post-exec"
    assert captured.value.runtime_restored is True
    assert captured.value.restoration_failure is None
    assert captured.value.hook_outcome == SyncHooksOutcome(
        failure="hook 'after' exited with status 4",
        host_may_have_changed=True,
    )


def test_post_exec_hook_failure_still_autostops():
    events = []
    hooks = replace(
        _sync_hooks(
            events,
            [],
            run_hooks=lambda *_args: SyncHooksOutcome(failure="hook failed"),
        ),
        exec_autostop=lambda *_args: True,
    )
    with pytest.raises(MicrosandboxLifecycleSyncFailure):
        execute_provider_command(
            ("exec", "box", "--", "true"),
            executable="/usr/bin/msb",
            inspect_target="box",
            environment={},
            dependencies=MicrosandboxDependencies(
                run=LifecycleSyncRunner(events=events)
            ),
            lifecycle_hooks=hooks,
        )
    assert "stop" in events


def test_post_exec_hook_failure_keeps_workload_failure_precedence_and_lock_order(
    capsys,
):
    events = []
    shared = object()

    class FailedWorkloadRunner(LifecycleSyncRunner):
        def __call__(self, argv, **kwargs):
            completed = super().__call__(argv, **kwargs)
            if tuple(argv)[1] == "exec":
                return subprocess.CompletedProcess(argv, 23, "", "")
            return completed

    def run_hooks(_isolated, reason, _exposures):
        events.append(("hooks", reason))
        return SyncHooksOutcome(
            failure="hook 'after' exited with status 4",
            host_may_have_changed=True,
        )

    hooks = replace(
        _sync_hooks(events, [], run_hooks=run_hooks),
        acquire_workload=lambda name: (
            events.append(("acquire-shared", name)) or shared
        ),
        release_lock=lambda token: events.append(
            "release-shared" if token is shared else "release-other"
        ),
    )

    outcome = execute_provider_command(
        ("exec", "box", "--", "false"),
        executable="/usr/bin/msb",
        inspect_target="box",
        environment={},
        dependencies=MicrosandboxDependencies(
            run=FailedWorkloadRunner(events=events)
        ),
        lifecycle_hooks=hooks,
    )

    assert outcome.exit_code == 23
    assert events.index("outbound") < events.index(("hooks", "post-exec"))
    assert events.index(("hooks", "post-exec")) < events.index(
        "release-shared"
    )
    error = capsys.readouterr().err
    assert "Synchronization hook failed" in error
    assert "Synchronization hook effects may have been retained." in error


def test_post_exec_shared_sync_lease_precedes_removal_after_probe(tmp_path):
    _run_real_post_boundary_removal_race(tmp_path, "post-exec")


def test_post_boundary_rejects_present_target_with_removed_generation(tmp_path):
    _root, _layout, _state, labels, hooks = _production_lifecycle_state(
        tmp_path
    )
    isolated = hooks.load_isolated("box", labels)
    assert isolated is not None
    hooks.removed(isolated, _empty_sync_result())
    runner = LifecycleSyncRunner()
    runner.labels = labels

    with pytest.raises(
        InfrastructureFailure,
        match="state disappeared before post-workload synchronization",
    ):
        microsandbox_backend._revalidate_post_workload_target(
            microsandbox_backend._InspectedSandbox("box", "Running", labels),
            isolated,
            run=runner,
            executable="/usr/bin/msb",
            environment={"HOME": str(tmp_path)},
            hooks=hooks,
        )


def test_post_boundary_propagates_recreated_generation_mismatch(tmp_path):
    root, layout, state, labels, hooks = _production_lifecycle_state(tmp_path)
    isolated = hooks.load_isolated("box", labels)
    assert isolated is not None
    hooks.removed(isolated, _empty_sync_result())
    replacement = create_generation(
        layout,
        sandbox_name="box",
        identity=state.manifest.identity,
        policy=plan_workspace(str(root)),
        created_at="2026-07-29T00:01:00Z",
    )

    with pytest.raises(
        InfrastructureFailure,
        match="generation manifest does not match its path",
    ):
        microsandbox_backend._revalidate_post_workload_target(
            microsandbox_backend._InspectedSandbox("box", "Running", labels),
            isolated,
            run=LifecycleSyncRunner(),
            executable="/usr/bin/msb",
            environment={"HOME": str(tmp_path)},
            hooks=hooks,
        )

    assert replacement.manifest.generation != state.manifest.generation


@pytest.mark.parametrize("operation", ["inspect", "list"])
def test_post_boundary_propagates_provider_revalidation_failure(
    tmp_path, operation
):
    _root, _layout, _state, labels, hooks = _production_lifecycle_state(
        tmp_path
    )
    isolated = hooks.load_isolated("box", labels)
    assert isolated is not None
    if operation == "list":
        hooks.removed(isolated, _empty_sync_result())

    def run(argv, **_kwargs):
        argv = tuple(argv)
        if argv[1] == operation:
            return subprocess.CompletedProcess(
                argv, 7, "", f"{operation} failed"
            )
        raise AssertionError(argv)

    with pytest.raises(
        InfrastructureFailure,
        match=f"Could not {operation} sandbox",
    ):
        microsandbox_backend._revalidate_post_workload_target(
            microsandbox_backend._InspectedSandbox("box", "Running", labels),
            isolated,
            run=run,
            executable="/usr/bin/msb",
            environment={"HOME": str(tmp_path)},
            hooks=hooks,
        )


@pytest.mark.parametrize("workload_status", [0, 19, -15])
def test_compat_exec_pending_removal_diagnostic_preserves_sync_precedence(
    capsys, workload_status
):
    lease = object()
    events = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {"status": "Running", "active_config": {"labels": {}}}
                ),
                "",
            )
        if argv[1] == "exec":
            return subprocess.CompletedProcess(argv, workload_status, "", "")
        raise AssertionError(argv)

    hooks = MicrosandboxLifecycleHooks(
        load_isolated=lambda _name, _labels: object(),
        revalidate_isolated=lambda _name, _labels: object(),
        worktree_is_clean=lambda _isolated: True,
        synchronization_lock=lambda _isolated: nullcontext(),
        same_generation=lambda _left, _right: True,
        synchronize_locked=lambda _isolated: (_ for _ in ()).throw(
            InfrastructureFailure("sync failed")
        ),
        synchronize_inbound_locked=lambda *_args: InboundSyncResult(),
        report_sync=lambda _name, _result: None,
        report_explicit_sync=lambda _name, _result: None,
        report_stale_snapshot=lambda _name, _isolated: events.append("stale"),
        removed=lambda _isolated, _result: None,
        acquire_workload=lambda name: events.append(f"acquire:{name}") or lease,
        acquire_removal_admission=lambda _name: object(),
        try_acquire_workload_exclusive=lambda _name: object(),
        acquire_workload_exclusive=lambda _name: object(),
        removal_is_pending=lambda _name: True,
        release_lock=lambda value: events.append(f"release:{value is lease}"),
    )

    outcome = execute_provider_command(
        ("exec", "--no-tty", "box", "--", "true"),
        executable="/usr/bin/msb",
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=hooks,
        inspect_target="box",
    )
    if workload_status < 0:
        assert outcome.signal == -workload_status
    else:
        assert outcome.exit_code == workload_status

    assert events[0] == "acquire:box"
    assert events.count("release:True") == 1
    assert events[-1] == "release:True"
    error = capsys.readouterr().err
    assert (
        "Sandbox 'box' workload ended while removal was pending; LibreSBX will "
        "not remove it without a successful final Git synchronization."
    ) in error
    assert "Git synchronization also failed after workload failure" not in error
    assert "stale" not in events


class IsolatedOwnershipRunner:
    def __init__(
        self,
        plan,
        *,
        identity="1000\n1001\n",
        chown_returncode=0,
        copy_returncode=0,
    ):
        self.plan = plan
        self.identity = identity
        self.chown_returncode = chown_returncode
        self.copy_returncode = copy_returncode
        self.present = False
        self.calls = []
        self.events = []

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append((argv, kwargs))
        operation = argv[1]
        if operation == "list":
            records = [{"name": self.plan.sandbox_name}] if self.present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "create":
            self.present = True
            self.events.append("create")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "copy":
            self.events.append("copy")
            return subprocess.CompletedProcess(
                argv,
                self.copy_returncode,
                "",
                "copy denied" if self.copy_returncode else "",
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
            self.events.append("remove")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[-3:] == ("/bin/sh", "-c", "id -u; id -g"):
            self.events.append("identity")
            return subprocess.CompletedProcess(argv, 0, self.identity, "")
        if "chown" in argv:
            self.events.append("chown" if "-hR" in argv else "chown-parent")
            return subprocess.CompletedProcess(
                argv,
                self.chown_returncode,
                "",
                "ownership denied" if self.chown_returncode else "",
            )
        if argv == self.plan.exec_argv("/usr/bin/msb"):
            self.events.append("workload")
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"unexpected provider command: {argv}")


def test_new_isolated_workspace_is_owned_before_validation_and_workload(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(root))
    plan = MicrosandboxPlan.build(
        str(root),
        ("workload",),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    runner = IsolatedOwnershipRunner(plan)
    hooks = MicrosandboxWorkspaceHooks(
        before_create=lambda _labels: (),
        validate_created=lambda _execute: runner.events.append("validate"),
        validate_reuse=lambda _labels: None,
        creation_failed=lambda: runner.events.append("creation-failed"),
    )

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        workspace_hooks=hooks,
    ).execute()

    assert outcome.exit_code == 0
    assert runner.events == [
        "create",
        "copy",
        "identity",
        "chown",
        "chown-parent",
        "validate",
        "workload",
    ]
    identity_call = next(call for call in runner.calls if call[0][-1] == "id -u; id -g")
    chown_call = next(call for call in runner.calls if "chown" in call[0])
    parent_call = next(
        call for call in runner.calls if "chown" in call[0] and "-hR" not in call[0]
    )
    assert "--user" not in identity_call[0]
    assert identity_call[1]["stdin"] is subprocess.DEVNULL
    assert chown_call[0][-5:] == (
        "chown",
        "-hR",
        "1000:1001",
        "--",
        policy.guest_root,
    )
    assert chown_call[0][chown_call[0].index("--user") + 1] == "root"
    assert chown_call[1]["stdin"] is subprocess.DEVNULL
    assert parent_call[0][-4:] == (
        "chown",
        "1000:1001",
        "--",
        "/sandboxed-git",
    )
    assert parent_call[1]["stdin"] is subprocess.DEVNULL


def test_isolated_workspace_chown_failure_removes_new_sandbox(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(root))
    plan = MicrosandboxPlan.build(
        str(root),
        ("workload",),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    runner = IsolatedOwnershipRunner(plan, chown_returncode=17)
    hooks = MicrosandboxWorkspaceHooks(
        before_create=lambda _labels: (),
        validate_created=lambda _execute: runner.events.append("validate"),
        validate_reuse=lambda _labels: None,
        creation_failed=lambda: runner.events.append("creation-failed"),
    )

    with pytest.raises(
        InfrastructureFailure,
        match="Could not make the isolated workspace writable.*ownership denied",
    ):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            workspace_hooks=hooks,
        ).execute()

    assert runner.events == [
        "create",
        "copy",
        "identity",
        "chown",
        "remove",
        "creation-failed",
    ]
    assert runner.present is False


def test_isolated_workspace_copy_failure_removes_new_sandbox_before_validation(
    tmp_path,
):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(root))
    plan = MicrosandboxPlan.build(
        str(root),
        ("workload",),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    runner = IsolatedOwnershipRunner(plan, copy_returncode=17)
    hooks = MicrosandboxWorkspaceHooks(
        before_create=lambda _labels: (),
        validate_created=lambda _execute: runner.events.append("validate"),
        validate_reuse=lambda _labels: None,
        creation_failed=lambda: runner.events.append("creation-failed"),
    )

    with pytest.raises(
        InfrastructureFailure,
        match="Could not copy the isolated workspace into Microsandbox",
    ):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
            workspace_hooks=hooks,
        ).execute()

    assert runner.events == [
        "create",
        "copy",
        "remove",
        "creation-failed",
    ]
    copy_call = next(call for call in runner.calls if call[0][1] == "copy")
    assert copy_call[0] == plan.isolated_workspace_copy_argv("/usr/bin/msb")
    assert copy_call[1]["timeout"] == 600
    assert copy_call[1]["stdout"] is subprocess.DEVNULL
    assert copy_call[1]["stderr"] is subprocess.DEVNULL
    assert runner.present is False


def test_live_workspace_never_runs_recursive_ownership_change(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(root), no_git_isolation=True, preview=True)
    calls = []
    session = MicrosandboxSession(
        MicrosandboxPlan.build(
            str(root),
            workspace_policy=policy,
            state_layout=StateLayout(str(tmp_path / "state")),
        ),
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=lambda argv, **kwargs: calls.append((argv, kwargs))
        ),
    )

    session._prepare_isolated_workspace_ownership()

    assert calls == []


def test_isolated_workspace_parent_owner_is_not_changed_when_host_owners_differ(
    tmp_path, monkeypatch
):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(root))
    plan = MicrosandboxPlan.build(
        str(root),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    runner = IsolatedOwnershipRunner(plan)
    real_stat = os.stat
    observed = real_stat(root)

    class DifferentOwner:
        st_uid = observed.st_uid + 1
        st_gid = observed.st_gid

    def mismatched_owner(path, *args, **kwargs):
        if os.fspath(path) == str(root):
            return DifferentOwner()
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", mismatched_owner)
    MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )._prepare_isolated_workspace_ownership()

    assert runner.events == ["identity", "chown"]


@pytest.mark.parametrize(
    "identity",
    ("", "1000\n", "user\n1000\n", "4294967295\n1000\n"),
)
def test_isolated_workspace_rejects_invalid_guest_identity(tmp_path, identity):
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(root))
    plan = MicrosandboxPlan.build(
        str(root),
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
    )
    runner = IsolatedOwnershipRunner(plan, identity=identity)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match="invalid isolated workspace"):
        session._prepare_isolated_workspace_ownership()

    assert runner.events == ["identity"]


def test_failed_new_sandbox_removal_preserves_host_workspace_state(tmp_path):
    plan = _plan(tmp_path)
    creation_failed = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        if argv[1] == "inspect":
            document = {
                "active_config": {
                    "labels": {
                        "sbx.managed": "true",
                        "sbx.identity": plan.identity,
                    }
                },
                "status": "Running",
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if argv[1] == "rm":
            return subprocess.CompletedProcess(argv, 9, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    hooks = MicrosandboxWorkspaceHooks(
        before_create=lambda _labels: (("sbx.generation", "1" * 32),),
        validate_created=lambda _execute: (_ for _ in ()).throw(
            InfrastructureFailure("guest copy rejected")
        ),
        validate_reuse=lambda _labels: None,
        creation_failed=lambda: creation_failed.append(True),
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
        workspace_hooks=hooks,
    )

    with pytest.raises(InfrastructureFailure, match="Cleanup also failed"):
        session.execute()

    assert creation_failed == []


def test_live_mask_mount_mismatch_fails_before_workload_and_removes_new_sandbox(
    tmp_path,
):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    calls = []
    present = False

    def run(argv, **kwargs):
        nonlocal present
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            records = [{"name": plan.sandbox_name}] if present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1] == "create":
            present = True
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "inspect":
            document = {
                "status": "Running",
                "active_config": {
                    "labels": {
                        "sbx.managed": "true",
                        "sbx.identity": plan.identity,
                    },
                    "mounts": [],
                },
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if argv[1] == "rm":
            present = False
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"workload reached provider after mask mismatch: {argv}")

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    with pytest.raises(InfrastructureFailure, match="required read-only file mask"):
        session.execute()

    assert present is False
    assert [argv[1] for argv in calls].count("create") == 1
    assert [argv[1] for argv in calls].count("rm") == 1
    assert plan.exec_argv("/usr/bin/msb") not in calls


def test_live_mask_readiness_retries_only_probe_and_runs_workload_once(tmp_path):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    calls = []
    present = False
    readiness_attempts = 0

    def run(argv, **kwargs):
        nonlocal present, readiness_attempts
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            records = [{"name": plan.sandbox_name}] if present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1] == "create":
            present = True
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "inspect":
            mask = plan.masks[0]
            document = {
                "status": "Running",
                "active_config": {
                    "labels": {
                        "sbx.managed": "true",
                        "sbx.identity": plan.identity,
                    },
                    "mounts": [
                        {
                            "type": "Bind",
                            "host": mask.source,
                            "guest": mask.destination,
                            "options": {"readonly": True},
                        }
                    ],
                },
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if argv == plan.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "exec" and "/bin/sh" in argv and "--timeout" in argv:
            readiness_attempts += 1
            if readiness_attempts == 1:
                return subprocess.CompletedProcess(argv, 127, "", "not ready")
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"unexpected provider command: {argv}")

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    ).execute()

    assert outcome.exit_code == 0
    assert readiness_attempts == 2
    assert calls.count(plan.exec_argv("/usr/bin/msb")) == 1


def test_live_mask_readiness_stream_probe_detaches_inherited_stdin(tmp_path):
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    session = MicrosandboxSession(
        _plan(tmp_path),
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    session._validate_mask_readiness()

    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert "--stream" in argv
    assert kwargs["stdin"] is subprocess.DEVNULL


def test_workspace_validation_stream_probe_detaches_inherited_stdin(tmp_path):
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "sha256\n", "")

    session = MicrosandboxSession(
        _plan(tmp_path),
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    completed = session._execute_workspace_probe(
        ("git", "rev-parse", "--show-object-format"),
        "probe guest Git object format",
    )

    assert completed.stdout == "sha256\n"
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert "--stream" in argv
    assert kwargs["stdin"] is subprocess.DEVNULL


class MaskedRuntimeRunner:
    def __init__(
        self,
        plan,
        *,
        present,
        status="Running",
        mounts=(),
        readiness_results=((0, "", ""),),
        stop_returncode=0,
    ):
        self.plan = plan
        self.present = present
        self.status = status
        self.mounts = list(mounts)
        self.readiness_results = list(readiness_results)
        self.stop_returncode = stop_returncode
        self.calls = []
        self.workloads = 0
        self.removals = 0

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append(argv)
        operation = argv[1]
        if operation == "list":
            records = [{"name": self.plan.sandbox_name}] if self.present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "create":
            self.present = True
            self.status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "inspect":
            document = {
                "status": self.status,
                "active_config": {
                    "labels": {
                        "sbx.managed": "true",
                        "sbx.identity": self.plan.identity,
                    },
                    "mounts": self.mounts,
                },
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "start":
            self.status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            if self.stop_returncode == 0:
                self.status = "Stopped"
            return subprocess.CompletedProcess(
                argv,
                self.stop_returncode,
                "",
                "restore stop failed" if self.stop_returncode else "",
            )
        if operation == "rm":
            self.removals += 1
            self.present = False
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv == self.plan.exec_argv("/usr/bin/msb"):
            self.workloads += 1
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec" and "--timeout" in argv:
            result = (
                self.readiness_results.pop(0)
                if len(self.readiness_results) > 1
                else self.readiness_results[0]
            )
            return subprocess.CompletedProcess(argv, *result)
        raise AssertionError(f"unexpected provider command: {argv}")


def _valid_mask_mount(mask):
    return {
        "type": "Bind",
        "host": mask.source,
        "guest": mask.destination,
        "options": {"readonly": True},
    }


def test_new_sandbox_conflicting_duplicate_mask_destination_is_removed(tmp_path):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    valid = _valid_mask_mount(plan.masks[0])
    conflicting = {
        **valid,
        "host": str(tmp_path / "attacker-controlled"),
        "options": {"readonly": False},
    }
    runner = MaskedRuntimeRunner(
        plan,
        present=False,
        mounts=(valid, conflicting),
    )

    with pytest.raises(InfrastructureFailure, match="exactly one mount"):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert runner.present is False
    assert runner.removals == 1
    assert runner.workloads == 0


def test_reused_sandbox_conflicting_duplicate_mask_stays_stopped(tmp_path):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    valid = _valid_mask_mount(plan.masks[0])
    conflicting = {**valid, "type": "Tmpfs", "host": None}
    runner = MaskedRuntimeRunner(
        plan,
        present=True,
        status="Stopped",
        mounts=(valid, conflicting),
    )

    with pytest.raises(InfrastructureFailure, match="exactly one mount"):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert runner.present is True
    assert runner.status == "Stopped"
    assert runner.removals == 0
    assert runner.workloads == 0
    assert all(call[1] != "start" for call in runner.calls)


def test_stopped_reuse_readiness_success_runs_workload_once(tmp_path):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    runner = MaskedRuntimeRunner(
        plan,
        present=True,
        status="Stopped",
        mounts=(_valid_mask_mount(plan.masks[0]),),
        readiness_results=((127, "", "not ready"), (0, "", "")),
    )

    outcome = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    ).execute()

    assert outcome.exit_code == 0
    assert runner.status == "Running"
    assert runner.workloads == 1
    assert runner.removals == 0
    assert [call[1] for call in runner.calls].count("stop") == 0


def test_stopped_reuse_readiness_failure_restores_stopped_without_workload(tmp_path):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    runner = MaskedRuntimeRunner(
        plan,
        present=True,
        status="Stopped",
        mounts=(_valid_mask_mount(plan.masks[0]),),
        readiness_results=((127, "", "guest not ready"),),
    )

    with pytest.raises(InfrastructureFailure, match="guest not ready"):
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert runner.present is True
    assert runner.status == "Stopped"
    assert runner.workloads == 0
    assert runner.removals == 0
    assert [call[1] for call in runner.calls].count("stop") == 1


def test_stopped_reuse_readiness_and_restore_failures_preserve_both_diagnostics(
    tmp_path,
):
    masked = tmp_path / ".mcp.json"
    masked.write_text("host\n")
    plan = _plan(tmp_path, command=("workload",), hidden_paths=(str(masked),))
    runner = MaskedRuntimeRunner(
        plan,
        present=True,
        status="Stopped",
        mounts=(_valid_mask_mount(plan.masks[0]),),
        readiness_results=((127, "", "guest not ready"),),
        stop_returncode=9,
    )

    with pytest.raises(InfrastructureFailure) as caught:
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={},
            dependencies=MicrosandboxDependencies(run=runner),
        ).execute()

    assert "guest not ready" in caught.value.message
    assert "State restoration also failed" in caught.value.message
    assert "status 9" in caught.value.message
    assert runner.present is True
    assert runner.status == "Running"
    assert runner.workloads == 0
    assert runner.removals == 0


def test_equivalent_inputs_reuse_identity_and_policy_changes_do_not(tmp_path):
    first = _plan(tmp_path, memory="1024m", cpus="2")
    equivalent = _plan(tmp_path, memory="1024M", cpus="02")
    offline = _plan(tmp_path, memory="1024M", cpus="2", network=False)

    assert first.sandbox_name == equivalent.sandbox_name
    assert first.sandbox_name != offline.sandbox_name


def test_template_host_tcp_port_is_a_narrow_persistent_network_rule(tmp_path):
    template = replace(_template(tmp_path / "template"), host_tcp_ports=(8093,))
    plan = _plan(tmp_path, template=template)
    without_host_access = _plan(tmp_path)
    argv = plan.create_argv("/usr/bin/msb")
    dry_run = format_dry_run(plan, "/usr/bin/msb")

    assert plan.host_tcp_ports == (8093,)
    assert ("--net", "public") in tuple(zip(argv, argv[1:]))
    assert ("--net-rule", "allow@host:tcp:8093") in tuple(zip(argv, argv[1:]))
    assert "ALLOW_HOST_TCP 8093" in dry_run
    assert plan.sandbox_name != without_host_access.sandbox_name
    with pytest.raises(ValueError, match="ALLOW_HOST_TCP requires network access"):
        _plan(tmp_path, template=template, network=False)


def test_template_published_tcp_port_is_loopback_only_and_part_of_identity(tmp_path):
    template = replace(
        _template(tmp_path / "template"),
        published_tcp_ports=((6901, 6901),),
    )
    plan = _plan(tmp_path, template=template)
    without_published_port = _plan(tmp_path)
    argv = plan.create_argv("/usr/bin/msb")
    dry_run = format_dry_run(plan, "/usr/bin/msb")

    assert plan.published_tcp_ports == ((6901, 6901),)
    assert ("--port", "127.0.0.1:6901:6901") in tuple(zip(argv, argv[1:]))
    assert "PUBLISH_TCP 6901 6901" in dry_run
    assert not plan.vnc_enabled
    assert plan.sandbox_name != without_published_port.sandbox_name
    with pytest.raises(ValueError, match="published TCP ports require network access"):
        _plan(tmp_path, template=template, network=False)


def test_plan_accepts_image_tags_and_rejects_read_only_overlap(tmp_path):
    child = tmp_path / "child"
    child.mkdir()

    assert _plan(tmp_path, image="node:22").image == "node:22"
    with pytest.raises(ValueError, match="overlap"):
        _plan(tmp_path, ro_binds=(str(child),))


def test_template_image_and_file_directory_copies_are_exact_create_arguments(
    tmp_path,
):
    source_file = tmp_path.parent / f"{tmp_path.name} file"
    source_file.write_text("file")
    source_directory = tmp_path.parent / f"{tmp_path.name} directory"
    source_directory.mkdir()
    image = "python@sha256:" + "b" * 64
    template = _template(
        tmp_path / "template",
        TemplateCopy(str(source_file), "/opt/file target", "file"),
        TemplateCopy(str(source_directory), "/srv/tree", "directory"),
        image=image,
    )

    plan = _plan(
        tmp_path,
        template=template,
        template_selector="dev environment",
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert plan.template is template
    assert plan.template_selector == "dev environment"
    assert plan.image == image
    assert argv[argv.index("--copy-file") + 1] == (
        f"{source_file}:/opt/file target"
    )
    assert argv[argv.index("--copy-dir") + 1] == f"{source_directory}:/srv/tree"
    assert ("--mkdir", "/opt") in tuple(zip(argv, argv[1:]))
    assert ("--mkdir", "/srv") in tuple(zip(argv, argv[1:]))
    assert argv[-1] == image


def test_template_selector_is_stable_identity_and_digest_is_preparation(
    tmp_path,
):
    first = _template(
        tmp_path / "first-template",
        TemplateCopy("/host/first", "/opt/tool", "file"),
        digest="a" * 64,
    )
    equivalent = _template(
        tmp_path / "second-template",
        TemplateCopy("/different/source", "/opt/tool", "file"),
        digest="a" * 64,
    )
    mutated = _template(
        tmp_path / "first-template",
        TemplateCopy("/host/first", "/opt/tool", "file"),
        digest="b" * 64,
    )

    first_plan = _plan(tmp_path, template=first, template_selector="first")
    equivalent_plan = _plan(
        tmp_path, template=equivalent, template_selector="second"
    )
    mutated_plan = _plan(tmp_path, template=mutated, template_selector="first")

    assert first_plan.identity == equivalent_plan.identity
    assert first_plan.reuse_identity != equivalent_plan.reuse_identity
    assert first_plan.sandbox_name != equivalent_plan.sandbox_name
    assert first_plan.identity != mutated_plan.identity
    assert first_plan.reuse_identity == mutated_plan.reuse_identity
    assert first_plan.preparation_revision != mutated_plan.preparation_revision


@pytest.mark.parametrize("init", ("auto", "/sbin/init"))
def test_template_init_is_exactly_one_persistent_create_argument(tmp_path, init):
    plan = _plan(tmp_path, template=_template(tmp_path / "template", init=init))

    argv = plan.create_argv("/usr/bin/msb")

    assert plan.init == init
    assert argv.count("--init") == 1
    assert argv[argv.index("--init") + 1] == init
    assert argv.index("--init") < len(argv) - 1


def test_template_init_arguments_are_persistent_create_arguments(tmp_path):
    plan = _plan(
        tmp_path,
        template=replace(
            _template(tmp_path / "template", init="/usr/bin/tini"),
            init_arguments=("--", "/usr/bin/dockerd"),
        ),
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert plan.init_arguments == ("--", "/usr/bin/dockerd")
    assert argv[argv.index("--init") + 1] == "/usr/bin/tini"
    assert argv.count("--init-arg") == 3
    assert tuple(
        argv[index + 1]
        for index, value in enumerate(argv)
        if value == "--init-arg"
    ) == ("-s", "--", "/usr/bin/dockerd")


def test_template_init_tini_gets_subreaper_flag(tmp_path):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init="/usr/bin/tini"),
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert argv.count("--init") == 1
    init_index = argv.index("--init")
    assert argv[init_index + 1] == "/usr/bin/tini"
    assert "--init-arg" in argv
    init_arg_index = argv.index("--init-arg", init_index)
    assert argv[init_arg_index + 1] == "-s"


@pytest.mark.parametrize("agent", ("codex", "claude"))
@pytest.mark.parametrize("docker", (False, True))
def test_builtin_agent_init_reaps_orphans_and_changes_reuse_identity(
    tmp_path, agent, docker
):
    template = builtin_template(agent, docker=docker)
    assert template is not None

    plan = _plan(
        tmp_path,
        agent=agent,
        template=template,
        docker_mode="on" if docker else "off",
    )
    argv = plan.create_argv("/usr/bin/msb")
    init_arguments = tuple(
        argv[index + 1]
        for index, value in enumerate(argv)
        if value == "--init-arg"
    )
    legacy_plan = _plan(
        tmp_path,
        agent=agent,
        template=replace(template, init=None, init_arguments=()),
        docker_mode="on" if docker else "off",
    )

    assert template.init == "/usr/bin/tini"
    assert template.init_arguments == ("--", "/bin/sleep", "infinity")
    assert argv[argv.index("--init") + 1] == "/usr/bin/tini"
    assert init_arguments == ("-s", "--", "/bin/sleep", "infinity")
    assert plan.reuse_identity != legacy_plan.reuse_identity
    assert plan.sandbox_name != legacy_plan.sandbox_name


def test_internal_init_and_arguments_are_stable_reuse_boundaries(tmp_path):
    plain = _template(tmp_path / "template", digest="a" * 64)
    initialized = replace(plain, init="/usr/bin/tini")
    configured = replace(initialized, init_arguments=("--", "service"))

    plain_plan = _plan(tmp_path, template=plain)
    initialized_plan = _plan(tmp_path, template=initialized)
    configured_plan = _plan(tmp_path, template=configured)

    assert len(
        {
            plain_plan.reuse_identity,
            initialized_plan.reuse_identity,
            configured_plan.reuse_identity,
        }
    ) == 3
    assert len(
        {
            plain_plan.sandbox_name,
            initialized_plan.sandbox_name,
            configured_plan.sandbox_name,
        }
    ) == 3


def _resolved_image(*, docker_label=DockerLabelOutcome.ABSENT, digest="d" * 64):
    return ResolvedMicrosandboxImage(
        reference="example/image:latest",
        manifest_digest=f"sha256:{digest}",
        docker_label=docker_label,
    )


def test_docker_capable_plan_projects_owned_storage_without_command_override(
    tmp_path,
):
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        root_size="20g",
        docker_mode="auto",
        docker_size="50g",
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert plan.root_size == "20G"
    assert plan.docker_mode is DockerMode.AUTO
    assert plan.docker_state is DockerState.AVAILABLE
    assert plan.docker_volume_name == f"libresbx-docker-{plan.identity}"
    assert argv.count("--root-disk") == 1
    assert argv[argv.index("--root-disk") + 1] == "20G"
    assert argv.count("--mount-named") == 1
    assert argv[argv.index("--mount-named") + 1] == (
        f"{plan.docker_volume_name}:/var/lib/docker:kind=disk,size=50G"
    )
    assert argv.count("--tmpfs") == 1
    assert argv[argv.index("--tmpfs") + 1] == "/run"
    assert "--init" not in argv
    assert "/usr/bin/dockerd" not in argv
    assert plan.init_source.value == "none"
    assert (
        dict(plan.docker_identity_labels())["sbx.docker-init-source"]
        == "none"
    )
    assert argv.count("--pull") == 1
    assert argv[argv.index("--pull") + 1] == "never"


def test_non_docker_plan_has_root_disk_but_no_docker_mount_tmpfs_or_init(tmp_path):
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(),
        docker_mode="auto",
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert plan.docker_state is DockerState.UNAVAILABLE
    assert plan.docker_volume_name is None
    assert argv.count("--root-disk") == 1
    assert "--mount-named" not in argv
    assert "--tmpfs" not in argv
    assert "--init" not in argv


def test_docker_start_argv_backgrounds_dockerd_without_taking_pid_1(tmp_path):
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(docker_label=DockerLabelOutcome.ENABLED),
        docker_mode="auto",
    )

    argv = plan.docker_start_argv("/usr/bin/msb")

    assert argv is not None
    assert argv[:9] == (
        "/usr/bin/msb",
        "exec",
        "--quiet",
        "--stream",
        "--timeout",
        "30s",
        "--user",
        "root",
        plan.sandbox_name,
    )
    assert argv[9:11] == ("--", "sh")
    assert argv[11] == "-c"
    script = argv[12]
    assert "/usr/bin/dockerd" in script
    assert "docker info" in script
    # Never PID 1: this is an ordinary exec call, not a create-time --init.
    assert "--init" not in plan.create_argv("/usr/bin/msb")


def test_non_docker_plan_has_no_docker_start_argv(tmp_path):
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(),
        docker_mode="auto",
    )

    assert plan.docker_start_argv("/usr/bin/msb") is None


@pytest.mark.parametrize(
    ("mode", "label", "capable"),
    (
        ("auto", DockerLabelOutcome.ENABLED, True),
        ("auto", DockerLabelOutcome.ABSENT, False),
        ("auto", DockerLabelOutcome.OTHER, False),
        ("on", DockerLabelOutcome.ABSENT, True),
        ("off", DockerLabelOutcome.ENABLED, False),
    ),
)
def test_requested_docker_mode_and_exact_label_control_projection(
    tmp_path, mode, label, capable
):
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(docker_label=label),
        docker_mode=mode,
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert plan.docker_capable is capable
    assert ("--mount-named" in argv) is capable
    assert ("--tmpfs" in argv) is capable
    assert "/usr/bin/dockerd" not in argv


def test_explicit_template_init_wins_while_docker_storage_remains_available(tmp_path):
    template = _template(tmp_path / "template", init="/usr/bin/tini")
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        template=template,
        docker_mode="auto",
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert plan.init == "/usr/bin/tini"
    assert plan.init_source.value == "explicit"
    assert plan.docker_state is DockerState.AVAILABLE
    assert argv[argv.index("--init") + 1] == "/usr/bin/tini"
    assert "/usr/bin/dockerd" not in argv
    assert "--mount-named" in argv
    assert "--tmpfs" in argv


@pytest.mark.parametrize(
    "change",
    (
        {"root_size": "21G"},
        {"docker_mode": "off"},
        {"docker_size": "51G"},
        {"image_resolution": _resolved_image(digest="e" * 64)},
        {
            "image_resolution": _resolved_image(
                docker_label=DockerLabelOutcome.OTHER
            )
        },
        {"template": _template("/template", init="/sbin/init")},
    ),
)
def test_docker_policy_changes_identity_and_preparation_changes_revision(
    tmp_path, change
):
    options = {
        "image": "example/image:latest",
        "image_resolution": _resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        "docker_mode": "auto",
    }
    baseline = _plan(tmp_path, **options)
    changed = _plan(tmp_path, **{**options, **change})

    stable_change = set(change).intersection(
        {"root_size", "docker_mode", "docker_size", "template"}
    )
    if stable_change:
        assert changed.reuse_identity != baseline.reuse_identity
    else:
        assert changed.reuse_identity == baseline.reuse_identity
        assert changed.preparation_revision != baseline.preparation_revision
    assert changed.identity != baseline.identity


def test_default_reuse_requires_exact_docker_storage_and_manifest_identity(
    tmp_path,
):
    requested = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
    )
    incompatible = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        docker_size="60G",
    )
    records = [
        {
            "name": incompatible.sandbox_name,
            "created_at": "2026-08-04T12:00:00+00:00",
        },
        {
            "name": requested.sandbox_name,
            "created_at": "2026-08-04T11:00:00+00:00",
        },
    ]
    labels = {
        incompatible.sandbox_name: {
            **_managed_labels(incompatible, identity=incompatible.identity),
            **dict(incompatible.docker_identity_labels()),
        },
        requested.sandbox_name: {
            **_managed_labels(requested, identity=requested.identity),
            **dict(requested.docker_identity_labels()),
        },
    }

    selected, existing = select_microsandbox_plan(
        requested,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )

    assert existing is True
    assert selected.sandbox_name == requested.sandbox_name


def test_default_reuse_equates_auto_and_on_when_both_enable_docker(tmp_path):
    automatic = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        docker_mode="auto",
    )
    explicit = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        docker_mode="on",
    )
    labels = {
        automatic.sandbox_name: {
            **_managed_labels(automatic, identity=automatic.identity),
            **dict(automatic.docker_identity_labels()),
            "sbx.reuse-schema": "1",
            "sbx.reuse-identity": automatic.reuse_identity,
        }
    }

    selected, existing = select_microsandbox_plan(
        explicit,
        selector=None,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(
            [{"name": automatic.sandbox_name}], labels
        ),
    )

    assert automatic.reuse_identity != explicit.reuse_identity
    assert set(automatic.docker_reuse_identities) == set(
        explicit.docker_reuse_identities
    )
    assert existing is True
    assert selected.sandbox_name == automatic.sandbox_name
    assert selected.identity == automatic.identity


@pytest.mark.parametrize(
    ("label_value", "expected"),
    (
        ("true", DockerLabelOutcome.ENABLED),
        (None, DockerLabelOutcome.ABSENT),
        ("TRUE", DockerLabelOutcome.OTHER),
        (True, DockerLabelOutcome.OTHER),
    ),
)
def test_image_resolution_pulls_then_inspects_and_uses_exact_label_semantics(
    label_value, expected
):
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1:3] == ("image", "pull"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:3] == ("image", "inspect"):
            labels = (
                {}
                if label_value is None
                else {"com.docker.sandboxes.start-docker": label_value}
            )
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "reference": "example/image:latest",
                        "digest": "sha256:" + "a" * 64,
                        "config": {"labels": labels},
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    resolved = resolve_microsandbox_image(
        "example/image:latest",
        executable="/usr/bin/msb",
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    assert resolved.docker_label is expected
    assert calls == [
        ("/usr/bin/msb", "image", "pull", "example/image:latest"),
        (
            "/usr/bin/msb",
            "image",
            "inspect",
            "example/image:latest",
            "--format",
            "json",
        ),
    ]


@pytest.mark.parametrize(
    ("document", "message"),
    (
        ("[]", "not an object"),
        ("{}", "unexpected reference"),
        (
            json.dumps({"reference": "other/image:latest"}),
            "unexpected reference",
        ),
        (
            json.dumps({"reference": "example/image:latest"}),
            "no valid manifest digest",
        ),
    ),
)
def test_image_resolution_rejects_invalid_provider_identity(document, message):
    calls = []

    def run(argv, **kwargs):
        del kwargs
        argv = tuple(argv)
        calls.append(argv)
        if argv[1:3] == ("image", "pull"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, document, "")

    with pytest.raises(InfrastructureFailure, match=message):
        resolve_microsandbox_image(
            "example/image:latest",
            executable="/usr/bin/msb",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert [call[1:3] for call in calls] == [
        ("image", "pull"),
        ("image", "inspect"),
    ]


@pytest.mark.parametrize("status", [0, 9])
def test_image_pull_shows_native_output_and_ongoing_progress_even_when_silent(status):
    messages = []
    waiting_seen = threading.Event()

    def progress(message):
        messages.append(message)
        if message.startswith("Still preparing image"):
            waiting_seen.set()

    def run(argv, **kwargs):
        if argv[1:3] == ("image", "pull"):
            assert messages[0].startswith("Preparing Microsandbox image")
            assert kwargs["stdout"] is sys.stderr
            assert kwargs["stderr"] is sys.stderr
            assert not kwargs.get("capture_output")
            assert waiting_seen.wait(2), "silent image pull has no progress indication"
            return subprocess.CompletedProcess(argv, status, "", "pull diagnostic")
        return subprocess.CompletedProcess(argv, 0, json.dumps({
            "reference": "example/image:latest",
            "digest": "sha256:" + "a" * 64,
            "config": {"labels": {}},
        }), "")

    kwargs = dict(
        executable="/usr/bin/msb", environment={},
        dependencies=MicrosandboxDependencies(run=run),
        progress=progress, progress_interval=0.01,
    )
    if status:
        with pytest.raises(InfrastructureFailure, match="pull diagnostic"):
            resolve_microsandbox_image("example/image:latest", **kwargs)
        assert not any("is ready" in message for message in messages)
    else:
        resolve_microsandbox_image("example/image:latest", **kwargs)
        assert messages[-1] == "Microsandbox image 'example/image:latest' is ready."


def test_image_pull_failure_stops_before_inspection():
    calls = []

    def run(argv, **kwargs):
        del kwargs
        argv = tuple(argv)
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 9, "", "provider diagnostic")

    with pytest.raises(InfrastructureFailure, match="status 9"):
        resolve_microsandbox_image(
            "example/image:latest",
            executable="/usr/bin/msb",
            environment={},
            dependencies=MicrosandboxDependencies(run=run),
        )

    assert len(calls) == 1
    assert calls[0][1:3] == ("image", "pull")


def test_image_resolution_rejects_successful_aggregate_bounded_overflow():
    def run(argv, **_kwargs):
        return subprocess.CompletedProcess(argv, 0, "", "")

    def bounded_run(argv, **kwargs):
        half = kwargs["output_limit"] // 2
        return subprocess.CompletedProcess(
            argv,
            0,
            b"o" * half,
            b"e" * (half + 1),
        )

    with pytest.raises(InfrastructureFailure, match="aggregate.*limit"):
        resolve_microsandbox_image(
            "example/image:latest",
            executable="/usr/bin/msb",
            environment={},
            dependencies=MicrosandboxDependencies(
                run=run,
                bounded_run=bounded_run,
            ),
        )


class _DockerLifecycleRunner:
    def __init__(
        self,
        plan,
        *,
        volume_present=False,
        sandbox_status=None,
        health=(0,),
        interrupt_create=False,
        fail_volume_remove=False,
        fail_create_after_start=False,
        fail_inventory_after_create=False,
        docker_mount_name=None,
        fail_sandbox_remove=False,
        fail_template_prepare=False,
        fail_docker_start=False,
    ):
        self.plan = plan
        self.volume_present = volume_present
        self.sandbox_status = sandbox_status
        self.health = list(health)
        self.interrupt_create = interrupt_create
        self.fail_volume_remove = fail_volume_remove
        self.fail_create_after_start = fail_create_after_start
        self.fail_inventory_after_create = fail_inventory_after_create
        self.docker_mount_name = docker_mount_name
        self.fail_sandbox_remove = fail_sandbox_remove
        self.fail_template_prepare = fail_template_prepare
        self.fail_docker_start = fail_docker_start
        self.calls = []
        self.workloads = 0

    def _inspection(self):
        config_key = (
            "active_config"
            if self.sandbox_status == "Running"
            else "config"
        )
        return {
            "status": self.sandbox_status,
            config_key: {
                "labels": {
                    "sbx.managed": "true",
                    "sbx.identity": self.plan.identity,
                    **dict(self.plan.docker_identity_labels()),
                },
                "mounts": [
                    {
                        "type": "Named",
                        "name": (
                            self.plan.docker_volume_name
                            if self.docker_mount_name is None
                            else self.docker_mount_name
                        ),
                        "guest": "/var/lib/docker",
                        "options": {"readonly": False},
                    },
                    {"type": "Tmpfs", "guest": "/run", "options": {}},
                ],
            },
        }

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append(argv)
        operation = argv[1]
        if operation == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if operation == "list":
            if (
                self.fail_inventory_after_create
                and self.sandbox_status is not None
            ):
                return subprocess.CompletedProcess(
                    argv, 9, "", "inventory unavailable"
                )
            records = (
                []
                if self.sandbox_status is None
                else [{"name": self.plan.sandbox_name}]
            )
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1:3] == ("volume", "list"):
            records = (
                [{"name": self.plan.docker_volume_name}]
                if self.volume_present
                else []
            )
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if argv[1:3] == ("volume", "create"):
            self.volume_present = True
            return subprocess.CompletedProcess(argv, 0, self.plan.docker_volume_name, "")
        if argv[1:3] == ("volume", "rm"):
            if self.fail_volume_remove:
                return subprocess.CompletedProcess(argv, 9, "", "retained")
            self.volume_present = False
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "create":
            if self.interrupt_create:
                interruption = (
                    self.interrupt_create
                    if isinstance(self.interrupt_create, type)
                    else KeyboardInterrupt
                )
                raise interruption()
            self.sandbox_status = "Running"
            if self.fail_create_after_start:
                return subprocess.CompletedProcess(
                    argv, 9, "", "create uncertain"
                )
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps(self._inspection()), ""
            )
        if operation in {"start", "restart"}:
            self.sandbox_status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            self.sandbox_status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "rm":
            if self.fail_sandbox_remove:
                return subprocess.CompletedProcess(
                    argv, 9, "", "sandbox retained"
                )
            self.sandbox_status = None
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv == self.plan.docker_start_argv("/usr/bin/msb"):
            if self.fail_docker_start:
                return subprocess.CompletedProcess(
                    argv, 1, "", "dockerd did not become ready"
                )
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec" and "docker" in argv:
            status = self.health.pop(0) if self.health else 0
            return subprocess.CompletedProcess(argv, status, "overlay2\n", "")
        if operation == "exec":
            if self.fail_template_prepare:
                return subprocess.CompletedProcess(
                    argv, 17, "", "template failed"
                )
            self.workloads += 1
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


def _docker_plan(tmp_path, *, explicit_init=None, preparation_failure=False):
    template = (
        _template(tmp_path / "template", init=explicit_init)
        if explicit_init is not None
        else None
    )
    if preparation_failure:
        template = _template(tmp_path / "template", runs=(TemplateRun("false", 1),))
    return _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        docker_mode="auto",
        template=template,
    )


def test_docker_volume_collision_is_refused_without_create_or_cleanup(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(plan, volume_present=True)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match="Refusing to reuse or remove"):
        session.prepare()

    assert not any(call[1:3] == ("volume", "create") for call in runner.calls)
    assert not any(call[1:3] == ("volume", "rm") for call in runner.calls)
    assert not any(call[1] == "create" for call in runner.calls)


def test_implicit_docker_init_waits_for_health_before_workload(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(plan, health=(1, 0))
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=runner,
            sleep=lambda _seconds: None,
        ),
    )

    outcome = session.execute()

    assert outcome.exit_code == 0
    assert session.docker_state is DockerState.RUNNING
    operations = [call[1:3] for call in runner.calls]
    assert operations.index(("volume", "list")) < operations.index(
        ("volume", "create")
    )
    assert operations.index(("volume", "create")) < operations.index(
        ("create", "--name")
    )
    docker_probes = [call for call in runner.calls if "docker" in call]
    workload = next(call for call in runner.calls if call[-2:] == plan.command)
    assert len(docker_probes) == 2
    assert runner.calls.index(docker_probes[-1]) < runner.calls.index(workload)


def test_interrupted_create_rolls_back_only_confirmed_invocation_volume(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(plan, interrupt_create=True)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(KeyboardInterrupt):
        session.prepare()

    assert runner.volume_present is False
    assert runner.sandbox_status is None
    assert [call[1:3] for call in runner.calls].count(("volume", "rm")) == 1


@pytest.mark.parametrize("interruption", (KeyboardInterrupt, SystemExit))
def test_interrupted_create_preserves_primary_when_owned_volume_cleanup_fails(
    tmp_path, interruption
):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan,
        interrupt_create=interruption,
        fail_volume_remove=True,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(interruption) as caught:
        session.prepare()

    assert isinstance(caught.value.__cause__, InfrastructureFailure)
    assert plan.docker_volume_name in caught.value.__cause__.message
    assert "retained" in caught.value.__cause__.message
    assert runner.volume_present is True
    assert runner.sandbox_status is None
    assert [call[1:3] for call in runner.calls].count(("volume", "rm")) == 1


def test_failed_required_preparation_removes_sandbox_then_owned_volume(tmp_path):
    plan = _docker_plan(tmp_path, preparation_failure=True)
    runner = _DockerLifecycleRunner(plan, health=(0,), fail_template_prepare=True)
    clock = [0.0]

    def monotonic():
        return clock[0]

    def sleep(_seconds):
        clock[0] += 60.0

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=runner, monotonic=monotonic, sleep=sleep
        ),
    )

    with pytest.raises(InfrastructureFailure, match="Environment template"):
        session.prepare()

    sandbox_remove = next(
        call for call in runner.calls if call[1] == "rm"
    )
    volume_remove = next(
        call for call in runner.calls if call[1:3] == ("volume", "rm")
    )
    assert runner.calls.index(sandbox_remove) < runner.calls.index(volume_remove)
    assert runner.sandbox_status is None
    assert runner.volume_present is False


def test_failed_volume_cleanup_reports_retained_orphan_after_sandbox_removal(
    tmp_path,
):
    plan = _docker_plan(tmp_path, preparation_failure=True)
    runner = _DockerLifecycleRunner(
        plan, health=(0,), fail_template_prepare=True, fail_volume_remove=True
    )
    clock = [0.0]
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=runner,
            monotonic=lambda: clock[0],
            sleep=lambda _seconds: clock.__setitem__(0, 60.0),
        ),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.prepare()

    assert "Environment template" in caught.value.message
    assert "Cleanup also failed" in caught.value.message
    assert "Docker volume" in caught.value.message
    assert "retained" in caught.value.message
    assert runner.sandbox_status is None
    assert runner.volume_present is True


def test_failed_sandbox_removal_reports_safe_exact_volume_recovery_and_retry(
    tmp_path,
):
    plan = _docker_plan(tmp_path, preparation_failure=True)
    runner = _DockerLifecycleRunner(
        plan,
        health=(0,), fail_template_prepare=True,
        fail_sandbox_remove=True,
    )
    clock = [0.0]
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=runner,
            monotonic=lambda: clock[0],
            sleep=lambda _seconds: clock.__setitem__(0, 60.0),
        ),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.prepare()

    message = caught.value.message
    sandbox_remove = f"msb rm --force --quiet {plan.sandbox_name}"
    volume_remove = f"msb volume rm --quiet {plan.docker_volume_name}"
    assert plan.sandbox_name in message
    assert plan.docker_volume_name in message
    assert sandbox_remove in message
    assert "msb list --format json" in message
    assert volume_remove in message
    assert message.index(sandbox_remove) < message.index(
        "msb list --format json"
    )
    assert message.index("msb list --format json") < message.index(
        volume_remove
    )
    assert runner.sandbox_status == "Running"
    assert runner.volume_present is True
    assert not any(call[1:3] == ("volume", "rm") for call in runner.calls)

    runner.fail_sandbox_remove = False
    runner.sandbox_status = None
    retry = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )
    with pytest.raises(InfrastructureFailure, match="Refusing to reuse or remove"):
        retry.prepare()
    assert runner.volume_present is True
    assert not any(call[1:3] == ("volume", "rm") for call in runner.calls)


def test_post_handoff_cleanup_failure_retains_volume_identity_for_diagnostics(
    tmp_path,
):
    failed = TemplateRun("exit 17", 7)
    plan = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        template=_template(
            tmp_path / "template",
            runs=(failed,),
        ),
    )
    runner = _DockerLifecycleRunner(
        plan,
        fail_sandbox_remove=True,
        fail_template_prepare=True,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.prepare()

    message = caught.value.message
    assert "template failed" in message
    assert plan.sandbox_name in message
    assert plan.docker_volume_name in message
    assert f"msb rm --force --quiet {plan.sandbox_name}" in message
    assert "msb list --format json" in message
    assert f"msb volume rm --quiet {plan.docker_volume_name}" in message
    assert runner.sandbox_status == "Running"
    assert runner.volume_present is True
    assert session._owned_docker_volume is False
    assert not any(call[1:3] == ("volume", "rm") for call in runner.calls)


def test_docker_readiness_does_not_reprobe_after_workload(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(plan, health=(1,))
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Created"
    assert session.docker_state is DockerState.RUNNING
    calls_after_prepare = len(runner.calls)
    session.execute()
    assert session.docker_state is DockerState.RUNNING
    assert len(runner.calls) == calls_after_prepare + 1


def test_automatic_docker_start_never_takes_pid_1(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(plan, health=(1,))
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Created"
    assert session.docker_state is DockerState.RUNNING
    assert runner.calls.count(plan.docker_start_argv("/usr/bin/msb")) == 1
    create_call = next(call for call in runner.calls if call[1] == "create")
    assert "--init" not in create_call


def test_completed_docker_reuse_restarts_a_stopped_daemon(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan,
        volume_present=True,
        sandbox_status="Running",
        health=(1, 0),
    )
    facts = MicrosandboxInvocationFacts()
    facts._selection_record = microsandbox_backend._SelectionRecord(
        plan.sandbox_name,
        microsandbox_backend._CompletedPreparationRecord(
            plan.identity,
            plan.creation_label,
            plan.preparation_revision,
        ),
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        facts=facts,
        existing=True,
    )

    assert session.prepare() == "Reconnected to"
    assert session.docker_state is DockerState.RUNNING
    assert runner.calls.count(plan.docker_start_argv("/usr/bin/msb")) == 1


@pytest.mark.parametrize("status", ["Running", "Stopped", "Crashed"])
@pytest.mark.parametrize("healthy", [True, False])
def test_preserved_configuration_ensures_docker_before_workload(
    tmp_path, status, healthy
):
    plan = replace(_docker_plan(tmp_path), reuse_existing_configuration=True)
    runner = _DockerLifecycleRunner(
        plan,
        volume_present=True,
        sandbox_status=status,
        health=(0,) if healthy else (1, 0),
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        existing=True,
    )

    assert session.prepare() == "Reconnected to"
    assert session.docker_state is DockerState.RUNNING
    assert runner.calls.count(plan.docker_start_argv("/usr/bin/msb")) == (
        0 if healthy else 1
    )
    assert session.execute().exit_code == 0
    assert runner.calls.index(plan.docker_probe_argv("/usr/bin/msb")) < (
        runner.calls.index(plan.exec_argv("/usr/bin/msb"))
    )


def test_failed_automatic_docker_start_stays_available_without_failing_creation(
    tmp_path,
):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan, health=(1, 1), fail_docker_start=True
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Created"
    assert session.docker_state is DockerState.AVAILABLE
    assert runner.calls.count(plan.docker_start_argv("/usr/bin/msb")) == 1
    assert runner.sandbox_status == "Running"
    assert runner.volume_present is True


def test_failed_automatic_docker_start_reports_a_warning(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan, health=(1, 1), fail_docker_start=True
    )
    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Created"

    assert any(
        "Docker did not start automatically" in message
        and plan.sandbox_name in message
        for message in progress
    )


def test_failed_automatic_docker_start_on_restart_stays_available(tmp_path):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan,
        volume_present=True,
        sandbox_status="Crashed",
        health=(1, 1),
        fail_docker_start=True,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Reconnected to"
    assert session.docker_state is DockerState.AVAILABLE
    assert [call[1] for call in runner.calls].count("restart") == 1
    assert runner.calls.count(plan.docker_start_argv("/usr/bin/msb")) == 1
    assert runner.sandbox_status == "Running"


def test_named_reuse_keeps_docker_without_overriding_init_until_explicit_refresh(tmp_path):
    digest = "a" * 64
    inferred = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        template=_template(tmp_path / "inferred", digest=digest),
    )
    explicit = _plan(
        tmp_path,
        image="example/image:latest",
        image_resolution=_resolved_image(
            docker_label=DockerLabelOutcome.ENABLED
        ),
        template=_template(
            tmp_path / "explicit",
            digest=digest,
            init="/usr/bin/dockerd",
        ),
    )
    records = [
        {
            "name": "shared-docker-name",
            "created_at": "2026-08-04T12:00:00+00:00",
        }
    ]
    labels = {
        "shared-docker-name": {
            **_managed_labels(inferred, identity=inferred.identity),
            **dict(inferred.docker_identity_labels()),
        }
    }

    assert explicit.identity != inferred.identity
    assert explicit.preparation_revision != inferred.preparation_revision
    selected, existing = select_microsandbox_plan(
        explicit,
        selector="shared-docker-name",
        reuse_selected_configuration=True,
        executable="/usr/bin/msb",
        environment={},
        dependencies=_selection_dependencies(records, labels),
    )
    assert existing is True
    assert selected.identity == inferred.identity
    assert selected.init_source is DockerInitSource.NONE
    assert selected.sandbox_name == "shared-docker-name"


def test_uncertain_post_create_inventory_names_retained_exact_docker_volume(
    tmp_path,
):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan,
        fail_create_after_start=True,
        fail_inventory_after_create=True,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.prepare()

    assert plan.docker_volume_name in caught.value.message
    assert "inventory" in caught.value.message
    assert plan.sandbox_name in caught.value.message
    assert "volume rm" in caught.value.message
    assert not any(call[1] == "rm" for call in runner.calls)
    assert not any(call[1:3] == ("volume", "rm") for call in runner.calls)


def test_guarded_removal_verification_names_retained_exact_docker_volume(
    tmp_path,
):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(plan, docker_mount_name="collision")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.prepare()

    assert plan.docker_volume_name in caught.value.message
    assert "verification" in caught.value.message
    assert plan.sandbox_name in caught.value.message
    assert "volume rm" in caught.value.message
    assert not any(call[1] == "rm" for call in runner.calls)
    assert not any(call[1:3] == ("volume", "rm") for call in runner.calls)


@pytest.mark.parametrize("status,verb", (("Stopped", "start"), ("Crashed", "restart")))
def test_docker_reuse_restarts_native_init_and_reestablishes_readiness_once(
    tmp_path, status, verb
):
    plan = _docker_plan(tmp_path)
    runner = _DockerLifecycleRunner(
        plan,
        volume_present=True,
        sandbox_status=status,
        health=(0,),
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Reconnected to"

    assert session.docker_state is DockerState.RUNNING
    assert [call[1] for call in runner.calls].count(verb) == 1
    assert len([call for call in runner.calls if "docker" in call]) == 1
    assert not any(call[1:3] == ("volume", "create") for call in runner.calls)


def _run_managed_docker_removal(
    plan, *, mount_name=None, volume_status=0, calls=None
):
    calls = [] if calls is None else calls
    mount_name = plan.docker_volume_name if mount_name is None else mount_name

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": plan.sandbox_name}]), ""
            )
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Stopped",
                        "config": {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.identity": plan.identity,
                                **dict(plan.docker_identity_labels()),
                            },
                            "mounts": [
                                {
                                    "type": "Named",
                                    "name": mount_name,
                                    "guest": "/var/lib/docker",
                                },
                                {"type": "Tmpfs", "guest": "/run"},
                            ],
                        },
                    }
                ),
                "",
            )
        if argv[1] == "rm":
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:3] == ("volume", "rm"):
            return subprocess.CompletedProcess(
                argv, volume_status, "", "retained"
            )
        raise AssertionError(argv)

    outcome = execute_provider_command(
        ("rm", "--force"),
        executable="/usr/bin/msb",
        selector=plan.sandbox_name,
        selector_force=True,
        environment={},
        dependencies=MicrosandboxDependencies(run=run),
        lifecycle_hooks=_session_hooks(),
    )
    return outcome, calls


def test_managed_rm_validates_mount_then_removes_sandbox_before_exact_volume(
    tmp_path,
):
    plan = _docker_plan(tmp_path)

    outcome, calls = _run_managed_docker_removal(plan)

    assert outcome.exit_code == 0
    sandbox_remove = next(call for call in calls if call[1] == "rm")
    volume_remove = next(
        call for call in calls if call[1:3] == ("volume", "rm")
    )
    assert calls.index(sandbox_remove) < calls.index(volume_remove)
    assert volume_remove[-1] == plan.docker_volume_name


def test_managed_rm_refuses_docker_mount_collision_before_any_removal(tmp_path):
    plan = _docker_plan(tmp_path)
    calls = []

    with pytest.raises(InfrastructureFailure, match="exact Docker mounts"):
        _run_managed_docker_removal(
            plan, mount_name="unrelated-volume", calls=calls
        )

    assert not any(call[1] == "rm" for call in calls)
    assert not any(call[1:3] == ("volume", "rm") for call in calls)


def test_managed_rm_reports_retained_volume_after_second_step_failure(tmp_path):
    plan = _docker_plan(tmp_path)

    with pytest.raises(InfrastructureFailure, match="volume.*retained"):
        _run_managed_docker_removal(plan, volume_status=9)


def test_effective_init_changes_reuse_and_preparation_but_entrypoint_changes_neither(
    tmp_path,
):
    template_path = tmp_path / "template"
    plain = _template(template_path, digest="a" * 64)
    first_entrypoint = _template(
        template_path,
        digest="a" * 64,
        entrypoint=("first",),
    )
    second_entrypoint = _template(
        template_path,
        digest="a" * 64,
        entrypoint=("second",),
    )
    initialized = _template(
        template_path,
        digest="a" * 64,
        entrypoint=("second",),
        init="auto",
    )

    plain_plan = _plan(tmp_path, template=plain)
    first_plan = _plan(tmp_path, template=first_entrypoint)
    second_plan = _plan(tmp_path, template=second_entrypoint)
    initialized_plan = _plan(tmp_path, template=initialized)

    assert plain_plan.identity == first_plan.identity == second_plan.identity
    assert initialized_plan.identity != second_plan.identity
    assert (
        plain_plan.reuse_identity
        == first_plan.reuse_identity
        == second_plan.reuse_identity
    )
    assert initialized_plan.reuse_identity != second_plan.reuse_identity
    assert plain_plan.preparation_revision == first_plan.preparation_revision
    assert first_plan.preparation_revision == second_plan.preparation_revision
    assert initialized_plan.preparation_revision != second_plan.preparation_revision


def test_template_environment_changes_invocation_without_identity_or_preparation(
    tmp_path,
):
    template_path = tmp_path / "template"
    first = _plan(
        tmp_path,
        template=_template(
            template_path,
            digest="a" * 64,
            environment=(("MODE", "first"),),
        ),
        environment=(("MODE", "first"),),
    )
    second = _plan(
        tmp_path,
        template=_template(
            template_path,
            digest="a" * 64,
            environment=(("MODE", "second"),),
        ),
        environment=(("MODE", "second"),),
    )

    assert first.identity == second.identity
    assert first.reuse_identity == second.reuse_identity
    assert first.preparation_revision == second.preparation_revision
    assert first.environment == (("MODE", "first"),)
    assert second.environment == (("MODE", "second"),)


def test_init_requires_microsandbox_0_6_8_before_inventory_or_create(tmp_path):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init="auto"),
    )
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        assert argv[1:] == ("--version",)
        return subprocess.CompletedProcess(argv, 0, "msb 0.6.7\n", "")

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    with pytest.raises(
        InfrastructureFailure,
        match=r"Sandbox init requires Microsandbox 0\.6\.8 or newer",
    ):
        session.prepare()

    assert calls == [("/usr/bin/msb", "--version")]


def test_native_init_create_state_survives_stop_and_start_reuse(tmp_path):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init="/sbin/init"),
    )
    calls = []
    status = None

    def run(argv, **kwargs):
        nonlocal status
        argv = tuple(argv)
        calls.append(argv)
        operation = argv[1]
        if operation == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if operation == "list":
            records = [] if status is None else [{"name": plan.sandbox_name}]
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "create":
            status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "inspect":
            config_key = "active_config" if status == "Running" else "config"
            document = {
                "status": status,
                config_key: {
                    "labels": {
                        "sbx.managed": "true",
                        "sbx.identity": plan.identity,
                        "sbx.cwd": plan.cwd,
                        "sbx.host-cwd": plan.host_cwd,
                    }
                },
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "stop":
            status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "start":
            status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    dependencies = MicrosandboxDependencies(run=run)
    first = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=dependencies,
    )
    assert first.prepare() == "Created"
    first.stop()
    resumed = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=dependencies,
    )
    assert resumed.prepare() == "Reconnected to"

    creates = [argv for argv in calls if argv[1] == "create"]
    assert creates == [plan.create_argv("/usr/bin/msb")]
    assert creates[0].count("--init") == 1
    assert all("--init" not in argv for argv in calls if argv[1] in {"stop", "start"})


def test_missing_guest_init_surfaces_native_create_diagnostic(tmp_path):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init="/missing/init"),
    )
    create_attempted = False

    def run(argv, **kwargs):
        nonlocal create_attempted
        argv = tuple(argv)
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        if argv[1] == "create":
            create_attempted = True
            return subprocess.CompletedProcess(
                argv,
                1,
                "",
                "handoff init binary not found at /missing/init",
            )
        raise AssertionError(argv)

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )

    with pytest.raises(
        InfrastructureFailure,
        match="handoff init binary not found at /missing/init",
    ):
        session.prepare()

    assert create_attempted


def test_init_create_sanitizes_hostile_native_diagnostic_controls(tmp_path):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init="/missing/init"),
    )
    bounded_calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        raise AssertionError(argv)

    def bounded_run(argv, **kwargs):
        argv = tuple(argv)
        bounded_calls.append((argv, kwargs))
        assert argv[1] == "create"
        return subprocess.CompletedProcess(
            argv,
            1,
            b"",
            b"handoff init binary not found at /missing/init\x1b[2J\rforged",
        )

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=run,
            bounded_run=bounded_run,
        ),
    )

    with pytest.raises(InfrastructureFailure) as raised:
        session.prepare()

    rendered = str(raised.value)
    assert "handoff init binary not found at /missing/init?[2J?forged" in rendered
    assert "\x1b" not in rendered
    assert "\r" not in rendered
    assert len(bounded_calls) == 1
    _argv, options = bounded_calls[0]
    assert options["output_limit"] == microsandbox_backend._INIT_CREATE_OUTPUT_LIMIT
    assert options["timeout"] == float("inf")


def test_init_create_suppresses_oversized_native_diagnostic(tmp_path):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init="/missing/init"),
    )
    limit = microsandbox_backend._INIT_CREATE_OUTPUT_LIMIT

    def run(argv, **kwargs):
        argv = tuple(argv)
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        raise AssertionError(argv)

    def bounded_run(argv, **kwargs):
        argv = tuple(argv)
        assert kwargs["output_limit"] == limit
        return subprocess.CompletedProcess(argv, 1, b"", b"x" * (limit + 1))

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=run,
            bounded_run=bounded_run,
        ),
    )

    with pytest.raises(
        InfrastructureFailure,
        match=rf"provider output exceeded the {limit}-byte limit",
    ) as raised:
        session.prepare()

    assert len(str(raised.value)) < 256


def test_create_without_init_keeps_provider_output_streaming(tmp_path):
    plan = _plan(tmp_path)
    runner = PreparationRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.prepare() == "Created"

    create_options = next(
        options
        for argv, options in runner.calls
        if argv == plan.create_argv("/usr/bin/msb")
    )
    assert "capture_output" not in create_options
    assert "stdout" not in create_options
    assert "stderr" not in create_options


def test_init_create_bounded_reaps_child_before_propagating_interrupt(
    tmp_path, monkeypatch
):
    pid_file = tmp_path / "interrupted.pid"
    command = (
        sys.executable,
        "-c",
        "import os,pathlib,time;"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        "time.sleep(60)",
    )
    real_sleep = time.sleep
    sleep_calls = 0

    def interrupt_after_start(duration):
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 1:
            deadline = time.monotonic() + 2
            while not pid_file.exists() and time.monotonic() < deadline:
                real_sleep(0.01)
            raise KeyboardInterrupt()
        real_sleep(duration)

    monkeypatch.setattr(microsandbox_backend.time, "sleep", interrupt_after_start)

    with pytest.raises(KeyboardInterrupt):
        microsandbox_backend._run_init_create_bounded(
            command,
            env=dict(os.environ),
            timeout=float("inf"),
            output_limit=128,
        )

    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


@pytest.mark.parametrize("trigger", ("overflow", "timeout"))
def test_init_create_bounded_escalates_ignored_term_and_reaps_group(
    tmp_path, monkeypatch, trigger
):
    pid_file = tmp_path / f"ignored-term-{trigger}.pid"
    output = "os.write(1, b'x' * 4096);" if trigger == "overflow" else ""
    command = (
        sys.executable,
        "-c",
        "import os,pathlib,signal,time;"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()));"
        f"{output}"
        "time.sleep(60)",
    )
    real_killpg = os.killpg
    signals = []

    def record_signal(process_group, signum):
        signals.append((process_group, signum))
        real_killpg(process_group, signum)

    monkeypatch.setattr(microsandbox_backend, "_INIT_CREATE_CLEANUP_SECONDS", 0.1)
    monkeypatch.setattr(microsandbox_backend.os, "killpg", record_signal)

    if trigger == "timeout":
        with pytest.raises(subprocess.TimeoutExpired):
            microsandbox_backend._run_init_create_bounded(
                command,
                env=dict(os.environ),
                timeout=0.5,
                output_limit=128,
            )
    else:
        completed = microsandbox_backend._run_init_create_bounded(
            command,
            env=dict(os.environ),
            timeout=5,
            output_limit=128,
        )
        assert len(completed.stdout) == 129

    pid = int(pid_file.read_text())
    assert signals == [(pid, signal.SIGTERM), (pid, signal.SIGKILL)]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


def test_no_template_retains_pre_split_identity_for_bounded_adoption(tmp_path):
    plan = _plan(tmp_path)
    identity_document = {
        "cwd": str(tmp_path),
        "image": default_image({}),
        "image_manifest_digest": None,
        "root_size": "20G",
        "docker": {
            "requested": "auto",
            "effective": "unresolved",
            "size": "50G",
            "label": "unresolved",
        },
        "init": None,
        "init_source": "none",
        "network": True,
        "cpus": None,
        "memory": None,
        "agent": None,
        "projections": [
            {
                "source": str(tmp_path),
                "destination": str(tmp_path),
                "mode": "read-write",
                "directory": True,
            }
        ],
        "hidden_paths": (),
        "secrets": [],
    }
    encoded = json.dumps(
        identity_document, sort_keys=True, separators=(",", ":")
    ).encode()

    assert plan.template is None
    assert plan.template_selector is None
    assert plan.identity == hashlib.sha256(encoded).hexdigest()
    assert plan.reuse_identity != plan.identity


def test_template_destinations_reject_cwd_user_hidden_and_internal_overlaps(
    tmp_path,
):
    shared = tmp_path.parent / f"{tmp_path.name}-shared"
    shared.mkdir()
    hidden = tmp_path / ".libresbx"
    hidden.write_text("fixture")

    with pytest.raises(ValueError, match="template destination overlaps sandbox path"):
        _plan(
            tmp_path,
            template=_template(
                tmp_path / "template",
                TemplateCopy("/host/source", str(tmp_path / "child"), "file"),
            ),
        )
    with pytest.raises(ValueError, match="template destination overlaps sandbox path"):
        _plan(
            tmp_path,
            ro_binds=(str(shared),),
            template=_template(
                tmp_path / "template",
                TemplateCopy("/host/source", str(shared / "child"), "file"),
            ),
        )
    with pytest.raises(ValueError, match="overlaps hidden path"):
        _plan(
            tmp_path,
            hidden_paths=(str(hidden),),
            template=_template(
                tmp_path / "template",
                TemplateCopy("/host/source", str(hidden), "file"),
            ),
        )
    with pytest.raises(ValueError, match="template destinations overlap"):
        _plan(
            tmp_path,
            template=_template(
                tmp_path / "template",
                TemplateCopy("/host/one", "/opt", "directory"),
                TemplateCopy("/host/two", "/opt/child", "file"),
            ),
        )


def test_codex_plan_rejects_malformed_host_oauth_without_echoing_it(tmp_path):
    home = tmp_path / "home"
    auth = home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text("malformed-auth-sentinel")
    template = builtin_template("codex")
    assert template is not None

    with pytest.raises(ValueError) as caught:
        _plan(
            tmp_path,
            command=("codex",),
            agent="codex",
            host_environment={"HOME": str(home)},
            template=template,
        )

    assert "malformed-auth-sentinel" not in str(caught.value)


def test_agent_plan_requires_network_and_uses_host_side_secret_reference(tmp_path):
    with pytest.raises(ValueError, match="requires network access"):
        _plan(tmp_path, command=("codex",), agent="codex", network=False)

    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        host_environment={"OPENAI_API_KEY": "must-not-appear"},
    )
    rendered = " ".join(plan.create_argv("/usr/bin/msb"))

    assert plan.secrets == (("OPENAI_API_KEY", "api.openai.com"),)
    assert plan.exact_header_secrets == ()
    assert "--secret" in plan.create_argv("/usr/bin/msb")
    assert "--secret-exact-header" not in plan.create_argv("/usr/bin/msb")
    assert "OPENAI_API_KEY@api.openai.com" in rendered
    assert "must-not-appear" not in rendered
    assert "must-not-appear" not in repr(plan)
    assert plan.codex_credential_boundary == ("1", "api-key", "none")
    assert plan.secret_child_environment({"PATH": "/bin"}) == {
        "PATH": "/bin",
        "OPENAI_API_KEY": "must-not-appear",
    }
    assert plan.modify_secret_argv("/usr/bin/msb", "OPENAI_API_KEY") == (
        "/usr/bin/msb",
        "modify",
        "--secret",
        "OPENAI_API_KEY@api.openai.com",
        plan.sandbox_name,
    )


def test_builtin_codex_trusts_only_isolated_guest_root_for_this_launch(tmp_path):
    root = tmp_path / 'sample.app "v2"'
    nested = root / "src"
    nested.mkdir(parents=True)
    subprocess.run(("git", "-C", str(root), "init", "-q"), check=True)
    policy = plan_workspace(str(nested))
    template = builtin_template("codex")
    assert template is not None and template.command
    args = ("--model", "test", "--", "hello world")
    options = dict(
        agent="codex",
        template=template,
        workspace_policy=policy,
        state_layout=StateLayout(str(tmp_path / "state")),
        host_environment={"OPENAI_API_KEY": "test-key"},
    )

    plan = _plan(nested, command=(*template.command, *args), **options)
    override = 'projects={' + json.dumps(policy.guest_root) + '={trust_level="trusted"}}'
    assert plan.command == (*template.command, "-c", override, *args)
    assert override in plan.exec_argv("msb")
    assert "trust_level" not in " ".join(plan.create_argv("msb"))
    shell = _plan(nested, command=("/bin/bash",), **options)
    assert shell.command == ("/bin/bash",)
    assert plan.sandbox_name == shell.sandbox_name

    custom = (*template.command, "exec")
    explicit = _plan(
        nested,
        command=custom,
        **{**options, "template": replace(template, entrypoint=custom)},
    )
    assert explicit.command == custom

    options["workspace_policy"] = plan_workspace(str(nested), no_git_isolation=True)
    live = _plan(nested, command=template.command, **options)
    assert live.command == template.command


def test_agent_plan_preserves_the_resolved_command(tmp_path):
    command = ("codex", "--dangerously-bypass-approvals-and-sandbox", "status")

    plan = _plan(tmp_path, command=command, agent="codex")

    assert plan.command == command


def test_subscription_auth_uses_facade_and_chatgpt_bound_secret(tmp_path):
    home = tmp_path / "home"
    auth = _write_oauth_auth(home)
    template = builtin_template("codex")
    assert template is not None

    codex = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        network=True,
        host_environment={"HOME": str(home)},
        template=template,
    )
    rendered = codex.create_argv("/usr/bin/msb")
    joined = " ".join(rendered)

    assert codex.secrets == (("CODEX_OAUTH_ACCESS_TOKEN", "chatgpt.com"),)
    assert (
        "CODEX_OAUTH_ACCESS_TOKEN@chatgpt.com;"
        "header=Authorization;scheme=Bearer"
    ) in rendered
    assert "--secret-exact-header" in rendered
    assert "--secret" not in rendered
    assert "sbx.codex-boundary-schema=2" in rendered
    assert "sbx.codex-auth-mode=oauth" in rendered
    assert any(
        argument.startswith("sbx.codex-account-id=") for argument in rendered
    )
    assert str(auth) not in joined
    assert "synthetic-access-sentinel" not in joined
    assert "synthetic-refresh-sentinel" not in joined
    assert codex.template is not None
    facade_run = codex.template.runs[-1].command
    assert "$MSB_CODEX_OAUTH_ACCESS_TOKEN" in facade_run
    assert "synthetic-access-sentinel" not in facade_run
    assert "synthetic-refresh-sentinel" not in facade_run


def test_oauth_facade_preparation_replaces_live_auth_mount(tmp_path):
    home = tmp_path / "home"
    auth = _write_oauth_auth(home)
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        host_environment={"HOME": str(home)},
        template=template,
    )

    argv = plan.create_argv("/usr/bin/msb")

    assert str(auth) not in argv
    assert all(
        not value.endswith(":.codex/auth.json")
        for value in argv
    )
    assert plan.template is not None
    assert "/home/agent/.codex/auth.json" in plan.template.runs[-1].command


def test_brokered_api_key_takes_precedence_over_subscription_auth(tmp_path):
    home = tmp_path / "home"
    auth = home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text("malformed-auth-sentinel")

    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        network=True,
        host_environment={
            "HOME": str(home),
            "OPENAI_API_KEY": "fixture-api-key",
        },
    )
    rendered = " ".join(plan.create_argv("/usr/bin/msb"))

    assert plan.secrets == (("OPENAI_API_KEY", "api.openai.com"),)
    assert "/root/.codex/auth.json" not in rendered
    assert "malformed-auth-sentinel" not in rendered
    assert plan.codex_credential_boundary == ("1", "api-key", "none")


def test_dry_run_redacts_environment_values(tmp_path):
    plan = _plan(tmp_path, environment=(("TOKEN", "very-secret"),))

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert "TOKEN=<redacted>" in rendered
    assert "very-secret" not in rendered


def test_template_dry_run_shows_preparation_entrypoint_and_redacts_values(tmp_path):
    secret = "profile-literal-must-not-render"
    entrypoint = ("codex", "exec", "--dangerously-bypass-hook-trust")
    template = _template(
        tmp_path / "template",
        runs=(TemplateRun("echo '$HOME' | tee /tmp/home # shell", 1),),
        environment=(("HOOK_MODE", secret),),
        entrypoint=entrypoint,
    )
    plan = _plan(
        tmp_path,
        command=(*entrypoint, "prompt"),
        cpus="2",
        memory="2G",
        environment=(("HOOK_MODE", secret),),
        template=template,
        template_selector="tooling",
        agent="codex",
    )

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert "# environment-template" in rendered
    assert "ENTRYPOINT" not in rendered
    assert "# entrypoint" in rendered
    assert "ENV HOOK_MODE '<redacted>'" in rendered
    assert "# prepare-if-needed 1" in rendered
    assert "/bin/sh -c" in rendered
    assert "# mark-template-ready" not in rendered
    assert rendered.count("--dangerously-bypass-approvals-and-sandbox") == 0
    assert "--dangerously-bypass-hook-trust" in rendered
    assert secret not in rendered


@pytest.mark.parametrize("init", ("auto", "/sbin/init"))
def test_internal_init_dry_run_renders_plan_and_create_once(tmp_path, init):
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", init=init),
    )

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert f"# init {init}" in rendered
    assert f"INIT {init}" not in rendered
    create = rendered.split("# create-if-missing\n", 1)[1].split("\n\n", 1)[0]
    assert create.count("--init") == 1
    assert f"--init {init}" in create


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_builtin_git_identity_is_preparation_only_and_redacted_in_dry_run(
    tmp_path, agent
):
    identity = (
        ("user.name", "Host Person"),
        ("user.email", "host-person@example.invalid"),
    )
    plan = _builtin_plan(tmp_path, agent, git_identity=identity)
    changed = _builtin_plan(
        tmp_path,
        agent,
        git_identity=(
            ("user.name", "Other Person"),
            ("user.email", "other@example.invalid"),
        ),
    )

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert plan.identity != changed.identity
    assert plan.reuse_identity == changed.reuse_identity
    assert plan.preparation_revision != changed.preparation_revision
    assert rendered.count("# configure-host-git-identity-after-create") == 2
    assert "/usr/bin/git config --global user.name '<redacted>'" in rendered
    assert "/usr/bin/git config --global user.email '<redacted>'" in rendered
    assert "Host Person" not in rendered
    assert "host-person@example.invalid" not in rendered


def test_template_dry_run_renders_verbose_run_option(tmp_path):
    instruction = TemplateRun("npm install package", 3, verbose=True)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(instruction,)),
    )

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert "RUN --verbose 'npm install package'" in rendered
    preparation = rendered.split("# prepare-if-needed 3\n", 1)[1].split(
        "\n\n", 1
    )[0]
    assert preparation.endswith("-- /bin/sh -c 'npm install package'")


def test_template_dry_run_labels_included_run_with_fragment_source(tmp_path):
    template_path = tmp_path / "template"
    fragment_path = tmp_path / "fragments" / "common"
    top = TemplateRun("echo top", 1, path=str(template_path))
    included = TemplateRun("echo shared", 7, path=str(fragment_path))
    plan = _plan(
        tmp_path,
        template=_template(
            template_path,
            runs=(top, included),
        ),
    )

    rendered = format_dry_run(plan, "/usr/bin/msb")

    assert "# prepare-if-needed 1\n" in rendered
    assert f"# prepare-if-needed {fragment_path}:7\n" in rendered
    assert rendered.index("echo top") < rendered.index("echo shared")


def test_dry_run_uses_comment_labels_and_blank_lines_between_commands(tmp_path):
    plan = _plan(tmp_path, command=("codex",))

    rendered = format_dry_run(plan, "/usr/bin/msb")
    blocks = rendered.split("\n\n")

    assert [block.splitlines()[0] for block in blocks] == [
        "# refresh-policy",
        "# docker-capability",
        "# create-if-missing",
        "# execute",
    ]
    assert len(blocks[1].splitlines()) == 10
    assert "# init-source none" in blocks[1]
    assert all(len(block.splitlines()) == 2 for block in (blocks[0], *blocks[2:]))


def test_template_dry_run_quotes_diagnostics_and_precedes_exact_create_args(tmp_path):
    source = tmp_path.parent / f"{tmp_path.name} source file"
    source.write_text("data")
    template_path = tmp_path.parent / f"{tmp_path.name} template file"
    image = "python@sha256:" + "c" * 64
    template = _template(
        template_path,
        TemplateCopy(str(source), "/opt/tool file", "file"),
        image=image,
        digest="d" * 64,
    )
    plan = _plan(
        tmp_path,
        template=template,
        template_selector="dev environment",
    )

    rendered = format_dry_run(plan, "/usr/bin/msb")
    blocks = rendered.split("\n\n")

    assert blocks[0].splitlines() == [
        "# refresh-policy",
        "# effective preserve-existing",
    ]
    assert blocks[1].splitlines() == [
        "# environment-template",
        "# selector 'dev environment'",
        f"# resolved-file '{template_path}'",
        f"# digest {'d' * 64}",
        f"# effective-image {image}",
        f"COPY '{source}' '/opt/tool file'",
    ]
    assert blocks[2].startswith("# docker-capability\n")
    assert blocks[3].startswith("# create-if-missing\n")
    assert f"--copy-file '{source}:/opt/tool file'" in blocks[3]


def test_dry_run_escapes_controls_and_backslashes_without_forging_lines(tmp_path):
    project = tmp_path / "project\n# create-if-missing"
    project.mkdir()
    source = tmp_path / "source\n# execute\t\x1b\\artifact"
    template_path = tmp_path / "xdg\n# forged-section" / "templates" / "dev"
    image = "python\n# effective-image forged@sha256:" + "c" * 64
    digest = "d" * 64 + "\n# digest forged"
    destination = "/opt/tool\r\n# environment-template"
    template = _template(
        template_path,
        TemplateCopy(str(source), destination, "file"),
        image=image,
        digest=digest,
    )
    plan = _plan(
        project,
        command=("echo", "payload\n# execute forged", "tab\tvalue", r"slash\value"),
        template=template,
        template_selector="dev\n# selector forged",
    )
    executable = "/opt/msb\n# create-forged"

    create_argv = plan.create_argv(executable)
    exec_argv = plan.exec_argv(executable)
    rendered = format_dry_run(plan, executable)
    lines = rendered.splitlines()

    assert "\n" in next(value for value in create_argv if "# execute" in value)
    assert "\n" in next(value for value in exec_argv if "# execute" in value)
    assert sum(line.startswith("# digest ") for line in lines) == 1
    assert "# digest forged" not in lines
    assert "# forged-section" not in lines
    assert [
        line
        for line in lines
        if line
        in {
            "# environment-template",
            "# create-if-missing",
            "# execute",
        }
    ] == ["# environment-template", "# create-if-missing", "# execute"]
    assert len([line for line in lines if line.startswith("COPY ")]) == 1
    assert r"\n# execute" in rendered
    assert r"\r\n# environment-template" in rendered
    assert r"\t\x1b\\artifact" in rendered
    assert r"slash\\value" in rendered
    assert all(character == "\n" or character.isprintable() for character in rendered)


@pytest.mark.parametrize("expected", ["private", "/opt/homebrew/bin/msb", "/home/linuxbrew/.linuxbrew/bin/msb"])
def test_installed_runtime_discovery(tmp_path, monkeypatch, expected):
    module = sys.modules[discover_microsandbox.__module__]
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(module, "__file__", str(tmp_path / "lib/libresbx/microsandbox_backend.py"))
    private = str(tmp_path / "bin/msb")
    available = {private, str(tmp_path / ".local/bin/msb")} if expected == "private" else {expected}
    result = discover_microsandbox(
        home=str(tmp_path), is_file=available.__contains__,
        is_executable=lambda path, mode: True, probe_version=False,
    )
    assert result == (private if expected == "private" else expected)


def test_discovery_checks_only_conventional_absolute_paths(tmp_path):
    observed = []
    expected = str(tmp_path / ".local" / "bin" / "msb")

    result = discover_microsandbox(
        home=str(tmp_path),
        is_file=lambda path: observed.append(path) or path == expected,
        is_executable=lambda path, mode: path == expected and mode == os.X_OK,
        dependencies=MicrosandboxDependencies(
            run=lambda argv, **kwargs: subprocess.CompletedProcess(
                argv, 0, "microsandbox 0.6.8\n", ""
            )
        ),
    )

    assert result == expected
    assert observed == [expected]


def test_sync_hook_wrapper_preserves_exact_provider_argv_and_fixed_state_home(
    tmp_path,
):
    provider_dir = tmp_path / "provider's bin"
    provider_dir.mkdir()
    provider = provider_dir / "msb runtime"
    record = tmp_path / "provider-call.json"
    provider.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        f"record = pathlib.Path({str(record)!r})\n"
        "record.write_text(json.dumps("
        "{'argv': sys.argv[1:], 'home': os.environ.get('MSB_HOME')}))\n"
    )
    provider.chmod(0o700)
    private = tmp_path / "private wrapper"
    private.mkdir(mode=0o700)
    state_home = str(tmp_path / "state home's value")
    probes = []

    def run(argv, **kwargs):
        probes.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "msb 0.6.6\n", "")

    binding = admit_microsandbox_sync_hook_driver(
        executable=str(provider),
        sandbox_name="sbx-safe_name.1",
        environment={"MSB_HOME": state_home},
        dependencies=MicrosandboxDependencies(run=run),
    )
    wrapper = binding.materialize_guest_exec(str(private))

    arguments = ("literal space", "", "'; touch /tmp/not-run", "line\nbreak")
    completed = subprocess.run(
        (wrapper, *arguments),
        env={**os.environ, "MSB_HOME": "/caller/must-not-win"},
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0
    assert probes[0][0] == (str(provider.resolve()), "--version")
    assert json.loads(record.read_text()) == {
        "argv": [
            "exec",
            "--stream",
            "--quiet",
            "sbx-safe_name.1",
            "--",
            *arguments,
        ],
        "home": state_home,
    }
    wrapper_path = Path(wrapper)
    assert stat.S_IMODE(wrapper_path.stat().st_mode) == 0o700
    source = wrapper_path.read_text()
    assert source.startswith("#!/bin/sh\n")
    assert source.rstrip().endswith('-- "$@"')
    assert "eval" not in source
    assert "/bin/sh -c" not in source


@pytest.mark.parametrize(
    ("version", "accepted"),
    (("msb 0.6.5\n", False), ("msb 0.6.6\n", True), ("msb 0.6.7\n", True)),
)
def test_sync_hook_wrapper_has_a_hook_specific_0_6_6_floor(
    tmp_path, version, accepted
):
    provider = tmp_path / "msb"
    provider.write_text("#!/bin/sh\nexit 0\n")
    provider.chmod(0o700)
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    dependencies = MicrosandboxDependencies(
        run=lambda argv, **kwargs: subprocess.CompletedProcess(
            argv, 0, version, ""
        )
    )

    if accepted:
        binding = admit_microsandbox_sync_hook_driver(
            executable=str(provider),
            sandbox_name="sandbox",
            environment={},
            dependencies=dependencies,
        )
        wrapper = binding.materialize_guest_exec(str(private))
        assert Path(wrapper).is_file()
    else:
        with pytest.raises(
            InfrastructureFailure,
            match=r"Synchronization hooks.*0\.6\.6",
        ):
            admit_microsandbox_sync_hook_driver(
                executable=str(provider),
                sandbox_name="sandbox",
                environment={},
                dependencies=dependencies,
            )
        assert not (private / "guest-exec").exists()


@pytest.mark.parametrize("version", ("0.6.8", "0.7.0", "1.0.0", "12.4.1"))
def test_discovery_accepts_supported_microsandbox_versions(tmp_path, version):
    executable = str(tmp_path / ".local" / "bin" / "msb")

    result = discover_microsandbox(
        home=str(tmp_path),
        is_file=lambda path: path == executable,
        is_executable=lambda path, mode: path == executable and mode == os.X_OK,
        dependencies=MicrosandboxDependencies(
            run=lambda argv, **kwargs: subprocess.CompletedProcess(
                argv, 0, f"microsandbox {version}\n", ""
            )
        ),
    )

    assert result == executable


def test_discovery_rejects_microsandbox_before_0_6_8(tmp_path):
    executable = str(tmp_path / ".local" / "bin" / "msb")

    with pytest.raises(InfrastructureFailure, match=r"0\.6\.7 is too old.*0\.6\.8"):
        discover_microsandbox(
            home=str(tmp_path),
            is_file=lambda path: path == executable,
            is_executable=lambda path, mode: True,
            dependencies=MicrosandboxDependencies(
                run=lambda argv, **kwargs: subprocess.CompletedProcess(
                    argv, 0, "microsandbox 0.6.7\n", ""
                )
            ),
        )


def test_discovery_rejects_malformed_microsandbox_version(tmp_path):
    executable = str(tmp_path / ".local" / "bin" / "msb")

    with pytest.raises(InfrastructureFailure, match=r"Could not determine.*0\.6\.8"):
        discover_microsandbox(
            home=str(tmp_path),
            is_file=lambda path: path == executable,
            is_executable=lambda path, mode: True,
            dependencies=MicrosandboxDependencies(
                run=lambda argv, **kwargs: subprocess.CompletedProcess(
                    argv, 0, "microsandbox development build\n", ""
                )
            ),
        )


def test_discovery_reports_microsandbox_version_probe_failure(tmp_path):
    executable = str(tmp_path / ".local" / "bin" / "msb")

    with pytest.raises(InfrastructureFailure, match="version: probe failed"):
        discover_microsandbox(
            home=str(tmp_path),
            is_file=lambda path: path == executable,
            is_executable=lambda path, mode: True,
            dependencies=MicrosandboxDependencies(
                run=lambda argv, **kwargs: subprocess.CompletedProcess(
                    argv, 1, "", "probe failed"
                )
            ),
        )


class CredentialBoundaryRunner:
    def __init__(
        self,
        plan,
        version_output=None,
        version_error="",
    ):
        self.plan = plan
        self.version_output = version_output or "msb 0.6.8\n"
        self.version_error = version_error
        self.calls = []

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append((argv, kwargs))
        if argv[1] == "--version":
            return subprocess.CompletedProcess(
                argv, 0, self.version_output, self.version_error
            )
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        if argv[1] in {"create", "exec"}:
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


def _credential_reuse_inspection(plan, *, status):
    labels = {
        "sbx.managed": "true",
        "sbx.identity": plan.identity,
    }
    if plan.codex_credential_boundary is not None:
        schema, auth_mode, account_identity = plan.codex_credential_boundary
        labels.update(
            {
                "sbx.codex-boundary-schema": schema,
                "sbx.codex-auth-mode": auth_mode,
                "sbx.codex-account-id": account_identity,
            }
        )
    if plan.claude_credential_boundary is not None:
        schema, auth_mode, account_identity = plan.claude_credential_boundary
        labels.update(
            {
                "sbx.claude-boundary-schema": schema,
                "sbx.claude-auth-mode": auth_mode,
                "sbx.claude-account-id": account_identity,
            }
        )
    if plan.claude_direct_credentials:
        labels["sbx.claude-direct-credentials"] = "true"
    key = "config" if status == "Stopped" else "active_config"
    return {
        "status": status,
        key: {"labels": labels},
    }


class CredentialReuseRunner:
    def __init__(
        self,
        plan,
        *,
        status="Running",
        modify_status=0,
        modify_stderr="",
    ):
        self.plan = plan
        self.status = status
        self.modify_status = modify_status
        self.modify_stderr = modify_stderr
        self.calls = []
        self.filesystem_sentinel = object()

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append((argv, kwargs))
        operation = argv[1]
        if operation == "--version":
            version = _supported_microsandbox_version(argv)
            assert version is not None
            return version
        if operation == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": self.plan.sandbox_name}]), ""
            )
        if operation == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    _credential_reuse_inspection(
                        self.plan,
                        status=self.status,
                    )
                ),
                "",
            )
        if operation == "modify":
            return subprocess.CompletedProcess(
                argv, self.modify_status, "", self.modify_stderr
            )
        if operation in {"start", "restart"}:
            self.status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec":
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


def test_invocation_credential_input_is_loaded_once_across_plan_and_reuse(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(4_000_000_000))
    template = builtin_template("codex")
    assert template is not None
    loads = 0
    original = microsandbox_backend.load_codex_oauth_credentials

    def load(path):
        nonlocal loads
        loads += 1
        return original(path)

    monkeypatch.setattr(
        microsandbox_backend, "load_codex_oauth_credentials", load
    )
    facts = MicrosandboxInvocationFacts()
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
        facts=facts,
    )
    _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
        facts=facts,
    )
    runner = CredentialReuseRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 2_000_000_000,
            ),
        ),
        facts=facts,
        existing=True,
    )

    assert session.execute().exit_code == 0
    assert loads == 1


def test_codex_secret_create_uses_narrow_child_environment(tmp_path):
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={
            "PATH": "/bin",
            "OPENAI_API_KEY": "synthetic-api-key-sentinel",
        },
    )
    runner = CredentialBoundaryRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={
            "PATH": "/bin",
            "OPENAI_API_KEY": "synthetic-api-key-sentinel",
        },
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.execute().exit_code == 0

    create_call = next(call for call in runner.calls if call[0][1] == "create")
    assert create_call[1]["env"]["OPENAI_API_KEY"] == "synthetic-api-key-sentinel"
    for argv, options in runner.calls:
        if argv[1] != "create":
            assert "OPENAI_API_KEY" not in options["env"]
        assert "synthetic-api-key-sentinel" not in " ".join(argv)


def test_oauth_secret_source_is_child_environment_only(tmp_path):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(10_000))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    runner = CredentialBoundaryRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    create_call = next(call for call in runner.calls if call[0][1] == "create")
    assert (
        create_call[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"]
        == _oauth_access_token(10_000)
    )
    for argv, options in runner.calls:
        if argv[1] != "create":
            assert "CODEX_OAUTH_ACCESS_TOKEN" not in options["env"]
        rendered = " ".join(argv)
        assert _oauth_access_token(10_000) not in rendered
        assert "synthetic-refresh-sentinel" not in rendered
        assert "synthetic-id-sentinel" not in rendered


def test_claude_oauth_plan_uses_placeholder_secret_and_exact_labels(tmp_path):
    home = tmp_path / "home"
    credentials, _profile = _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None

    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )

    assert plan.secrets == (
        ("CLAUDE_CODE_OAUTH_TOKEN", "api.anthropic.com"),
    )
    assert dict(plan.environment)["CLAUDE_CODE_OAUTH_TOKEN"] == (
        "$MSB_CLAUDE_CODE_OAUTH_TOKEN"
    )
    assert plan.claude_credential_boundary is not None
    schema, auth_mode, account_identity = plan.claude_credential_boundary
    assert (schema, auth_mode) == ("2", "oauth")
    assert re.fullmatch(r"[0-9a-f]{64}", account_identity)
    rendered = plan.create_argv("/usr/bin/msb")
    labels = set(
        rendered[index + 1]
        for index, argument in enumerate(rendered[:-1])
        if argument == "--label"
    )
    assert {
        "sbx.claude-boundary-schema=2",
        "sbx.claude-auth-mode=oauth",
        f"sbx.claude-account-id={account_identity}",
    } <= labels
    assert (
        "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
        "header=Authorization;scheme=Bearer"
    ) in rendered
    assert "--secret-exact-header" in rendered
    assert "--secret" not in rendered
    assert "--on-secret-violation" in rendered
    assert "block-and-terminate" in rendered
    joined = " ".join(rendered)
    assert str(credentials) not in joined
    assert "/home/agent/.claude/.credentials.json" not in joined
    assert "synthetic-claude-access" not in joined
    assert "synthetic-claude-refresh" not in joined
    assert "synthetic-claude-account" not in repr(plan)
    assert "synthetic-claude-organization" not in repr(plan)


def test_tls_bypass_renders_create_flags_and_selects_its_own_sandbox(tmp_path):
    baseline = _plan(tmp_path)
    bypassed = _plan(
        tmp_path, tls_bypass=("api.example.com", "*.internal.example")
    )

    assert "--tls-bypass" not in baseline.create_argv("/usr/bin/msb")
    argv = bypassed.create_argv("/usr/bin/msb")
    pairs = list(zip(argv, argv[1:]))
    assert ("--tls-bypass", "api.example.com") in pairs
    assert ("--tls-bypass", "*.internal.example") in pairs
    assert bypassed.sandbox_name != baseline.sandbox_name
    assert _plan(tmp_path).sandbox_name == baseline.sandbox_name


@pytest.mark.parametrize("pattern", ("api.anthropic.com", "*.anthropic.com"))
def test_tls_bypass_rejects_credential_authority(tmp_path, pattern):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None

    with pytest.raises(ValueError, match="credential substitution"):
        _plan(
            tmp_path,
            command=("claude",),
            agent="claude",
            template=replace(template, runs=()),
            host_environment={"HOME": str(home)},
            tls_bypass=(pattern,),
        )


def test_claude_oauth_create_uses_access_only_in_secret_child_environment(
    tmp_path,
):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home), "PATH": "/bin"},
    )
    runner = CredentialBoundaryRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home), "PATH": "/bin"},
        dependencies=MicrosandboxDependencies(
            run=runner,
            claude_credentials=ClaudeCredentialDependencies(
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    create = next(call for call in runner.calls if call[0][1] == "create")
    assert create[1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == (
        "synthetic-claude-access"
    )
    assert "synthetic-claude-refresh" not in repr(runner.calls)
    for argv, options in runner.calls:
        if argv[1] != "create":
            assert "CLAUDE_CODE_OAUTH_TOKEN" not in options["env"]
        assert "synthetic-claude-access" not in " ".join(argv)


@pytest.mark.parametrize(
    ("version_output", "secret", "violation"),
    (
        (
            "msb 0.6.8\n",
            (
                "--secret-exact-header",
                "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
                "header=Authorization;scheme=Bearer",
            ),
            "--on-secret-violation",
        ),
        (
            "msb 0.7.11\n",
            (
                "--secret",
                "CLAUDE_CODE_OAUTH_TOKEN:headers=[Authorization]"
                "@api.anthropic.com",
            ),
            "--secret-violation-action",
        ),
    ),
)
def test_claude_oauth_create_uses_installed_microsandbox_secret_syntax(
    tmp_path, version_output, secret, violation
):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home), "PATH": "/bin"},
    )
    runner = CredentialBoundaryRunner(plan, version_output=version_output)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home), "PATH": "/bin"},
        dependencies=MicrosandboxDependencies(
            run=runner,
            claude_credentials=ClaudeCredentialDependencies(
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    create = next(argv for argv, _options in runner.calls if argv[1] == "create")
    pairs = set(zip(create, create[1:]))
    assert secret in pairs
    assert (violation, "block-and-terminate") in pairs


@pytest.mark.parametrize("status", ("Running", "Stopped"))
def test_claude_oauth_reuse_reconciles_before_start_or_exec(tmp_path, status):
    home = tmp_path / "home"
    _write_claude_oauth(home, access_token="initial-claude-access")
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    _write_claude_oauth(home, access_token="current-claude-access")
    runner = CredentialReuseRunner(plan, status=status)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            claude_credentials=ClaudeCredentialDependencies(
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    operations = [argv[1] for argv, _options in runner.calls]
    modify_index = operations.index("modify")
    assert modify_index < operations.index("exec")
    if status == "Stopped":
        assert modify_index < operations.index("start")
    modify = runner.calls[modify_index]
    assert modify[0] == (
        "/usr/bin/msb",
        "modify",
        "--secret",
        "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com",
        plan.sandbox_name,
    )
    assert modify[1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == (
        "current-claude-access"
    )
    assert "initial-claude-access" not in repr(runner.calls)
    assert "synthetic-claude-refresh" not in repr(runner.calls)


def test_claude_oauth_create_refreshes_near_expiry_token_via_host_cli(tmp_path):
    home = tmp_path / "home"
    _write_claude_oauth(
        home,
        access_token="near-expiry-claude-access",
        expires_at=1_700_000_100_000,
    )
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home), "PATH": "/bin"},
    )
    runner = CredentialBoundaryRunner(plan)
    refresh_calls = []

    def run(argv, environment, cwd):
        refresh_calls.append((argv, environment, cwd))
        _write_claude_oauth(
            home,
            access_token="rotated-claude-access",
            expires_at=9_999_999_999_999,
        )
        return subprocess.CompletedProcess(argv, 0)

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home), "PATH": "/bin"},
        dependencies=MicrosandboxDependencies(
            run=runner,
            claude_credentials=ClaudeCredentialDependencies(
                run=run,
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    assert len(refresh_calls) == 1
    create = next(call for call in runner.calls if call[0][1] == "create")
    assert create[1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "rotated-claude-access"
    assert "near-expiry-claude-access" not in repr(runner.calls)
    assert "synthetic-claude-refresh" not in repr(runner.calls)


@pytest.mark.parametrize(
    "failure",
    ("near-expiry", "account-change"),
)
def test_claude_oauth_reconcile_failure_prevents_runtime_mutation(
    tmp_path, failure
):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    if failure == "near-expiry":
        _write_claude_oauth(home, expires_at=1_700_000_300_000)
    else:
        _write_claude_oauth(home, account_uuid="different-account")
    runner = CredentialReuseRunner(plan, status="Stopped")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            claude_credentials=ClaudeCredentialDependencies(
                run=lambda _argv, _environment, _cwd: pytest.fail(
                    "account mismatch invoked claude"
                )
                if failure != "near-expiry"
                else subprocess.CompletedProcess((), 0),
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.execute()

    message = str(caught.value)
    assert "synthetic-claude-access" not in message
    assert "synthetic-claude-refresh" not in message
    assert "different-account" not in message
    operations = [argv[1] for argv, _options in runner.calls]
    assert "modify" not in operations
    assert "start" not in operations
    assert "exec" not in operations


@pytest.mark.parametrize("status", ("Running", "Stopped"))
def test_api_key_reuse_modifies_secret_before_exec_or_start(tmp_path, status):
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        host_environment={"OPENAI_API_KEY": "changed-synthetic-api-key"},
    )
    runner = CredentialReuseRunner(plan, status=status)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"OPENAI_API_KEY": "changed-synthetic-api-key"},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.execute().exit_code == 0

    operations = [argv[1] for argv, _options in runner.calls]
    modify_index = operations.index("modify")
    assert modify_index < operations.index("exec")
    if status == "Stopped":
        assert modify_index < operations.index("start")
    modify_call = runner.calls[modify_index]
    assert (
        modify_call[1]["env"]["OPENAI_API_KEY"]
        == "changed-synthetic-api-key"
    )
    assert modify_call[1]["timeout"] == 15.0
    assert modify_call[1]["capture_output"] is True
    assert modify_call[1]["text"] is True
    assert "changed-synthetic-api-key" not in " ".join(modify_call[0])


@pytest.mark.parametrize("status", ("Running", "Stopped"))
def test_api_key_modify_failure_neither_starts_nor_executes(tmp_path, status):
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        host_environment={"OPENAI_API_KEY": "changed-synthetic-api-key"},
    )
    runner = CredentialReuseRunner(
        plan,
        status=status,
        modify_status=9,
        modify_stderr="synthetic modify failure",
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"OPENAI_API_KEY": "changed-synthetic-api-key"},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(
        InfrastructureFailure,
        match="reconcile Codex secret.*synthetic modify failure",
    ):
        session.execute()

    operations = [argv[1] for argv, _options in runner.calls]
    assert "modify" in operations
    assert "start" not in operations
    assert "exec" not in operations


def test_oauth_reuse_refreshes_and_modifies_before_start(tmp_path):
    home = tmp_path / "home"
    auth = _write_oauth_auth(
        home,
        access_token=_oauth_access_token(1_100),
    )
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    runner = CredentialReuseRunner(plan, status="Stopped")
    refreshes = []

    def start(_argv, environment):
        refreshes.append(environment)
        return FakeCodexRefreshProcess(
            lambda: _write_oauth_auth(
                home,
                access_token=_oauth_access_token(10_000),
            )
        )

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                app_server=start,
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    operations = [argv[1] for argv, _options in runner.calls]
    assert operations.index("modify") < operations.index("start")
    assert operations.index("start") < operations.index("exec")
    modify = next(call for call in runner.calls if call[0][1] == "modify")
    assert (
        modify[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"]
        == _oauth_access_token(10_000)
    )
    assert refreshes == [{"HOME": str(home)}]
    rendered = repr(runner.calls)
    assert _oauth_access_token(1_100) not in rendered
    assert "synthetic-refresh-sentinel" not in rendered
    assert str(auth) not in rendered


@pytest.mark.parametrize(
    ("status", "recovery_verb"),
    (("Stopped", "start"), ("Crashed", "restart")),
)
def test_oauth_recovery_uses_secret_child_environment(
    tmp_path, status, recovery_verb
):
    home = tmp_path / "home"
    access_token = _oauth_access_token(10_000)
    _write_oauth_auth(home, access_token=access_token)
    template = builtin_template("codex")
    assert template is not None
    plan_environment = {"HOME": str(home)}
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment=plan_environment,
    )
    host_environment = {
        **plan_environment,
        "CODEX_OAUTH_ACCESS_TOKEN": access_token,
    }
    runner = CredentialReuseRunner(plan, status=status)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment=host_environment,
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    recovery = next(
        call for call in runner.calls if call[0][1] == recovery_verb
    )
    assert recovery[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"] == access_token
    for argv, options in runner.calls:
        if argv[1] not in {"modify", recovery_verb}:
            assert "CODEX_OAUTH_ACCESS_TOKEN" not in options["env"]
        assert access_token not in " ".join(argv)


def test_running_oauth_reuse_modifies_for_future_connections_without_stop(tmp_path):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(1_100))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    runner = CredentialReuseRunner(plan, status="Running")
    filesystem_sentinel = runner.filesystem_sentinel

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                app_server=lambda _argv, _environment: FakeCodexRefreshProcess(
                    lambda: _write_oauth_auth(
                        home, access_token=_oauth_access_token(10_000)
                    )
                ),
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    operations = [argv[1] for argv, _options in runner.calls]
    assert operations.index("modify") < operations.index("exec")
    assert "stop" not in operations
    assert "start" not in operations
    assert runner.status == "Running"
    assert runner.plan.sandbox_name == plan.sandbox_name
    assert runner.filesystem_sentinel is filesystem_sentinel
    modify = next(call for call in runner.calls if call[0][1] == "modify")
    assert (
        modify[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"]
        == _oauth_access_token(10_000)
    )


@pytest.mark.parametrize("failure", ("mismatch", "refresh"))
def test_oauth_reconciliation_failure_neither_modifies_starts_nor_executes(
    tmp_path, failure
):
    home = tmp_path / "home"
    _write_oauth_auth(
        home,
        access_token=_oauth_access_token(1_100),
    )
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    runner = CredentialReuseRunner(plan, status="Stopped")

    if failure == "mismatch":
        _write_oauth_auth(
            home,
            account_id="different-synthetic-account",
            access_token=_oauth_access_token(10_000),
        )
        app_server = lambda _argv, _environment: pytest.fail(
            "mismatch started app-server"
        )
    else:
        app_server = lambda _argv, _environment: FakeCodexRefreshProcess(
            initialize_error=True
        )

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                app_server=app_server,
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    with pytest.raises(InfrastructureFailure, match="host Codex authentication"):
        session.execute()

    operations = [argv[1] for argv, _options in runner.calls]
    assert "modify" not in operations
    assert "start" not in operations
    assert "exec" not in operations
    assert "different-synthetic-account" not in repr(runner.calls)


@pytest.mark.parametrize("status", ("Running", "Stopped"))
def test_unknown_oauth_expiry_prevents_modify_start_and_exec(tmp_path, status):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(10_000))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    _write_oauth_auth(home, access_token="synthetic-opaque-access")
    runner = CredentialReuseRunner(plan, status=status)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.execute()

    message = str(caught.value)
    assert "sign in with host Codex again or update host Codex" in message
    assert "synthetic-opaque-access" not in message
    operations = [argv[1] for argv, _options in runner.calls]
    assert "modify" not in operations
    assert "start" not in operations
    assert "exec" not in operations


@pytest.mark.parametrize("status", ("Running", "Stopped"))
def test_oauth_modify_failure_neither_starts_nor_executes(tmp_path, status):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(10_000))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    runner = CredentialReuseRunner(plan, status=status, modify_status=9)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    with pytest.raises(InfrastructureFailure, match="reconcile Codex secret"):
        session.execute()

    operations = [argv[1] for argv, _options in runner.calls]
    assert "modify" in operations
    assert "stop" not in operations
    assert "start" not in operations
    assert "exec" not in operations


def test_concurrent_oauth_invocations_refresh_once_and_reconcile_selected_sandboxes(
    tmp_path,
):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(1_100))
    template = builtin_template("codex")
    assert template is not None
    base_plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    plans = (
        fresh_microsandbox_plan(base_plan, nonce="first"),
        fresh_microsandbox_plan(base_plan, nonce="second"),
    )
    runners = tuple(CredentialReuseRunner(plan) for plan in plans)
    refresh_count = 0
    refresh_started = threading.Event()

    def refresh():
        time.sleep(0.02)
        _write_oauth_auth(home, access_token=_oauth_access_token(10_000))

    def start(_argv, _environment):
        nonlocal refresh_count
        refresh_count += 1
        refresh_started.set()
        return FakeCodexRefreshProcess(refresh)

    dependencies = CodexCredentialDependencies(
        app_server=start,
        wall_clock=lambda: 1_000,
    )
    sessions = tuple(
        MicrosandboxSession(
            plan,
            executable="/usr/bin/msb",
            host_environment={"HOME": str(home)},
            dependencies=MicrosandboxDependencies(
                run=runner,
                codex_credentials=dependencies,
            ),
        )
        for plan, runner in zip(plans, runners, strict=True)
    )
    outcomes = []
    failures = []

    def execute(session):
        try:
            outcomes.append(session.execute())
        except Exception as error:
            failures.append(error)

    threads = tuple(
        threading.Thread(target=execute, args=(session,))
        for session in sessions
    )
    for thread in threads:
        thread.start()
    assert refresh_started.wait(1)
    for thread in threads:
        thread.join(1)

    assert all(not thread.is_alive() for thread in threads)
    assert failures == []
    assert refresh_count == 1
    assert len(outcomes) == 2
    assert all(outcome.exit_code == 0 for outcome in outcomes)
    for plan, runner in zip(plans, runners, strict=True):
        operations = [argv[1] for argv, _options in runner.calls]
        assert operations.index("modify") < operations.index("exec")
        assert "stop" not in operations
        modify = next(call for call in runner.calls if call[0][1] == "modify")
        assert plan.sandbox_name in modify[0]
        assert (
            modify[1]["env"]["CODEX_OAUTH_ACCESS_TOKEN"]
            == _oauth_access_token(10_000)
        )


def test_codex_preflight_has_no_monitor_or_process_control_seams(tmp_path):
    fields = MicrosandboxDependencies.__dataclass_fields__
    assert "exec_process" not in fields

    session = MicrosandboxSession(
        _plan(tmp_path),
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: None
        ),
    )

    assert not hasattr(session, "_codex_exec_process")
    assert not hasattr(session, "_codex_resume_required")
    assert not hasattr(session, "_supervise_codex_exec")
    assert not hasattr(session, "_disconnect_codex_client")
    assert not hasattr(session, "important_notices")

@pytest.mark.parametrize(
    ("version_output", "version_error"),
    (
        ("msb 0.6.5\n", ""),
        ("msb 0.6.6-rc1\n", ""),
        ("warning: update from 0.6.6 to 0.7.0", ""),
        ("msb 0.6.6 v0.7.0\n", ""),
        ("msb 0.6.6\nmsb 0.6.6\n", ""),
        ("msb 0.6.6", ""),
        ("msb 0.6.6\n\n", ""),
        (" msb 0.6.6\n", ""),
        ("unrelated component 0.6.6", ""),
        ("development build", ""),
        ("msb 0.6.6\n", "msb 0.7.0\n"),
        ("msb 0.6.6\n", "warning: unrelated"),
        ("msb 0.6.6\n", "arbitrary diagnostic"),
        ("", "msb 0.6.6\n"),
    ),
)
def test_codex_credential_boundary_requires_msb_0_6_6_or_newer(
    tmp_path, version_output, version_error
):
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        agent="codex",
        template=template,
        host_environment={"OPENAI_API_KEY": "synthetic-api-key-sentinel"},
    )
    runner = CredentialBoundaryRunner(
        plan,
        version_output=version_output,
        version_error=version_error,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"OPENAI_API_KEY": "synthetic-api-key-sentinel"},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match=r"0\.6\.6"):
        session.execute()

    assert [argv[1] for argv, _options in runner.calls] == ["--version"]
    assert "synthetic-api-key-sentinel" not in str(runner.calls)


@pytest.mark.parametrize(
    "version_output", ("msb 0.6.6\n", "msb 0.6.7\n", "msb 1.0.0\n")
)
def test_codex_credential_boundary_accepts_newer_stable_msb_versions(
    tmp_path, version_output
):
    template = builtin_template("codex")
    assert template is not None
    template = replace(template, init=None, init_arguments=())
    plan = _plan(
        tmp_path,
        agent="codex",
        template=template,
        host_environment={"OPENAI_API_KEY": "synthetic-api-key-sentinel"},
    )
    runner = CredentialBoundaryRunner(plan, version_output=version_output)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"OPENAI_API_KEY": "synthetic-api-key-sentinel"},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.execute().exit_code == 0
    assert [argv[1] for argv, _options in runner.calls] == [
        "--version",
        "list",
        "create",
        "exec",
        "exec",
    ]


@pytest.mark.parametrize("agent", ("codex", "claude"))
def test_oauth_exact_header_requires_msb_0_6_7_before_runtime_mutation(
    tmp_path, agent
):
    home = tmp_path / "home"
    if agent == "codex":
        _write_oauth_auth(home, access_token=_oauth_access_token(10_000))
    else:
        _write_claude_oauth(home)
    template = builtin_template(agent)
    assert template is not None
    plan = _plan(
        tmp_path,
        command=(agent,),
        agent=agent,
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    runner = CredentialBoundaryRunner(plan, version_output="msb 0.6.6\n")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 1_000,
            ),
            claude_credentials=ClaudeCredentialDependencies(
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    with pytest.raises(InfrastructureFailure, match=r"0\.6\.7"):
        session.execute()

    assert [argv[1] for argv, _options in runner.calls] == ["--version"]


def test_claude_credential_boundary_accepts_newer_stable_msb_versions(tmp_path):
    home = tmp_path / "home"
    _write_claude_oauth(home)
    template = builtin_template("claude")
    assert template is not None
    template = replace(template, init=None, init_arguments=())
    plan = _plan(
        tmp_path,
        agent="claude",
        template=template,
        host_environment={"HOME": str(home)},
    )
    runner = CredentialBoundaryRunner(plan, version_output="msb 0.6.7\n")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=runner,
            claude_credentials=ClaudeCredentialDependencies(
                wall_clock=lambda: 1_700_000_000,
            ),
        ),
    )

    assert session.execute().exit_code == 0

    assert [argv[1] for argv, _options in runner.calls][:2] == ["--version", "list"]


def test_noncredential_plan_does_not_require_credential_boundary_version(tmp_path):
    plan = _plan(tmp_path, command=("true",))
    runner = CredentialBoundaryRunner(plan, version_output="malformed")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session.execute().exit_code == 0
    assert all(argv[1] != "--version" for argv, _options in runner.calls)


def test_direct_codex_auth_projection_skips_boundary_preflight_but_checks_init(
    tmp_path,
):
    home = tmp_path / "home"
    auth = home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text("direct projection does not parse this file")
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
        disable_credential_isolation=True,
    )
    runner = CredentialBoundaryRunner(plan, version_output="msb 0.6.8\n")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session._codex_preflight is None
    assert session.execute().exit_code == 0
    assert [argv[1] for argv, _options in runner.calls].count("--version") == 1
    assert all(argv[1] != "modify" for argv, _options in runner.calls)


def test_direct_claude_auth_projection_skips_boundary_preflight_but_checks_init(
    tmp_path,
):
    home = tmp_path / "home"
    credentials = home / ".claude" / ".credentials.json"
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text("direct projection does not parse this file")
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={
            "HOME": str(home),
            "OPENAI_API_KEY": "codex-only-key",
        },
        disable_credential_isolation=True,
    )
    runner = CredentialBoundaryRunner(plan, version_output="msb 0.6.8\n")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert session._claude_preflight is None
    assert session.execute().exit_code == 0
    assert [argv[1] for argv, _options in runner.calls].count("--version") == 1
    assert all(argv[1] != "modify" for argv, _options in runner.calls)


def test_claude_api_key_skips_boundary_reconcile_but_checks_init(tmp_path):
    template = builtin_template("claude")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("claude",),
        agent="claude",
        template=replace(template, runs=()),
        host_environment={"ANTHROPIC_API_KEY": "synthetic-api-key-sentinel"},
    )
    runner = CredentialBoundaryRunner(plan, version_output="msb 0.6.8\n")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={
            "ANTHROPIC_API_KEY": "synthetic-api-key-sentinel"
        },
        dependencies=MicrosandboxDependencies(run=runner),
    )

    assert plan.claude_credential_boundary is None
    assert plan.claude_direct_credentials is False
    assert session._claude_preflight is None
    assert session.execute().exit_code == 0
    assert [argv[1] for argv, _options in runner.calls].count("--version") == 1
    assert all(argv[1] != "modify" for argv, _options in runner.calls)


@pytest.mark.parametrize("preserve_configuration", [True, False])
def test_direct_reuse_rejects_legacy_codex_boundary_before_start_or_exec(
    tmp_path, preserve_configuration
):
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        agent="codex",
        template=template,
        host_environment={"OPENAI_API_KEY": "synthetic-api-key-sentinel"},
    )
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        if argv[1] == "--version":
            return subprocess.CompletedProcess(
                argv, 0, "msb 0.6.8\n", ""
            )
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": plan.sandbox_name}]), ""
            )
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Stopped",
                        "config": {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.identity": plan.identity,
                            }
                        },
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    session = MicrosandboxSession(
        replace(plan, reuse_existing_configuration=preserve_configuration),
        executable="/usr/bin/msb",
        host_environment={"OPENAI_API_KEY": "synthetic-api-key-sentinel"},
        dependencies=MicrosandboxDependencies(run=run),
    )

    with pytest.raises(InfrastructureFailure, match="credential boundary"):
        session.execute()

    assert [argv[1] for argv, _options in calls] == [
        "--version",
        "list",
        "inspect",
    ]
    assert "synthetic-api-key-sentinel" not in str(calls)


def test_oauth_reuse_rejects_destination_only_schema_before_secret_reload(
    tmp_path,
):
    home = tmp_path / "home"
    _write_oauth_auth(home, access_token=_oauth_access_token(10_000))
    template = builtin_template("codex")
    assert template is not None
    plan = _plan(
        tmp_path,
        command=("codex",),
        agent="codex",
        template=replace(template, runs=()),
        host_environment={"HOME": str(home)},
    )
    assert plan.codex_credential_boundary is not None
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append((argv, kwargs))
        if argv[1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
        if argv[1] == "list":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": plan.sandbox_name}]), ""
            )
        if argv[1] == "inspect":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": "Stopped",
                        "config": {
                            "labels": {
                                "sbx.managed": "true",
                                "sbx.identity": plan.identity,
                                "sbx.codex-boundary-schema": "1",
                                "sbx.codex-auth-mode": "oauth",
                                "sbx.codex-account-id": (
                                    plan.codex_credential_boundary[2]
                                ),
                            }
                        },
                    }
                ),
                "",
            )
        raise AssertionError(argv)

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={"HOME": str(home)},
        dependencies=MicrosandboxDependencies(
            run=run,
            codex_credentials=CodexCredentialDependencies(
                wall_clock=lambda: 1_000,
            ),
        ),
    )

    with pytest.raises(InfrastructureFailure, match="credential boundary"):
        session.execute()

    assert [argv[1] for argv, _options in calls] == [
        "--version",
        "list",
        "inspect",
    ]


class FakeRunner:
    def __init__(self, plan, *, records=None, inspect=None, exit_code=0):
        self.plan = plan
        self.records = [] if records is None else records
        self.inspect = inspect
        self.exit_code = exit_code
        self.calls = []

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append((argv, kwargs))
        operation = argv[1]
        if operation == "list":
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.records), "")
        if operation == "inspect":
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.inspect), "")
        if operation == "exec" and "--version" in argv and kwargs.get("capture_output"):
            return subprocess.CompletedProcess(argv, 127, "", "missing")
        if operation == "exec" and "npm" in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec":
            return subprocess.CompletedProcess(argv, self.exit_code, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")


class PreparationRunner:
    def __init__(
        self,
        plan,
        *,
        present=False,
        ready=False,
        status="Running",
        inspect_documents=None,
        fail_instruction_once=None,
        interrupt_instruction_once=None,
        rm_returncode=0,
        readiness_response=None,
    ):
        self.plan = plan
        self.present = present
        self.ready = ready
        self.status = status
        self.fail_instruction_once = fail_instruction_once
        self.interrupt_instruction_once = interrupt_instruction_once
        self.rm_returncode = rm_returncode
        self.readiness_response = readiness_response
        self.calls = []
        safe = {
            "status": status,
            "active_config": {
                "labels": {
                    "sbx.managed": "true",
                    "sbx.identity": plan.identity,
                }
            },
        }
        self.inspect_documents = list(inspect_documents or [safe])

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append((argv, kwargs))
        operation = argv[1]
        version = _supported_microsandbox_version(argv)
        if version is not None:
            return version
        if operation == "list":
            records = [{"name": self.plan.sandbox_name}] if self.present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "inspect":
            document = (
                self.inspect_documents.pop(0)
                if len(self.inspect_documents) > 1
                else self.inspect_documents[0]
            )
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "create":
            self.present = True
            self.ready = False
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "rm":
            if self.status == "Running" and "--force" not in argv:
                return subprocess.CompletedProcess(
                    argv, 2, "", "running sandbox removal requires --force"
                )
            if self.rm_returncode == 0:
                self.present = False
                self.ready = False
            return subprocess.CompletedProcess(argv, self.rm_returncode, "", "rm failed")
        if operation == "start":
            self.status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "exec":
            command = argv[-1]
            if (
                self.interrupt_instruction_once is not None
                and command == self.interrupt_instruction_once
            ):
                self.interrupt_instruction_once = None
                raise KeyboardInterrupt
            if argv == self.plan.agent_probe_argv("/usr/bin/msb"):
                payload = self.plan.agent_payload
                assert payload is not None
                return subprocess.CompletedProcess(
                    argv,
                    payload.version.status,
                    payload.version.stdout,
                    payload.version.stderr,
                )
            if (
                self.fail_instruction_once is not None
                and command == self.fail_instruction_once
            ):
                self.fail_instruction_once = None
                return subprocess.CompletedProcess(argv, 17, "", "provider detail")
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.mark.parametrize("status", (None, "Running", "Stopped"))
def test_vnc_installs_once_and_waits_before_takeover(tmp_path, status):
    plan = _plan(tmp_path, template=builtin_template("codex", vnc=True), agent="codex")
    if status:
        plan = replace(plan, template=None)
    runner = PreparationRunner(plan, present=status is not None, status=status or "Running")
    ready = []
    session = MicrosandboxSession(
        plan, executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        ready=lambda _: ready.append(len(runner.calls)),
    )

    session.execute()

    commands = [argv for argv, _ in runner.calls]
    installs = [argv for argv in commands if argv[-1] == vnc.INSTALL]
    assert len(installs) == (1 if status is None else 0)
    if installs:
        assert "root" in installs[0]
    waits = [i for i, argv in enumerate(commands) if argv[-1] == vnc.WAIT]
    assert len(waits) == 1 and waits[0] < ready[0]
    if installs:
        assert commands.index(installs[0]) < waits[0]
    assert commands[ready[0]] == plan.exec_argv("/usr/bin/msb")


@pytest.mark.parametrize("step", [vnc.INSTALL, vnc.WAIT], ids=["install", "ready"])
def test_failed_vnc_creation_removes_only_new_guest_and_skips_takeover(tmp_path, step):
    plan = _plan(tmp_path, template=builtin_template("codex", vnc=True), agent="codex")
    runner = PreparationRunner(plan, fail_instruction_once=step)
    ready = []
    session = MicrosandboxSession(
        plan, executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=runner), ready=ready.append,
    )
    with pytest.raises(InfrastructureFailure, match="VNC desktop"):
        session.execute()
    assert not runner.present
    assert not ready
    assert not any(argv == plan.exec_argv("/usr/bin/msb") for argv, _ in runner.calls)


def test_vnc_failed_restart_restores_stopped_guest_without_reinstalling(tmp_path):
    plan = _plan(tmp_path, template=builtin_template("codex", vnc=True), agent="codex")
    runner = PreparationRunner(
        plan, present=True, status="Stopped", fail_instruction_once=vnc.WAIT,
    )
    session = MicrosandboxSession(
        plan, executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )
    with pytest.raises(InfrastructureFailure, match="VNC desktop"):
        session.execute()
    assert runner.present
    assert [argv[1] for argv, _ in runner.calls][-3:] == ["start", "exec", "stop"]
    assert not any(argv[-1] == vnc.INSTALL for argv, _ in runner.calls)


def test_session_creates_agent_sandbox_and_preserves_workload_exit(tmp_path):
    plan = _plan(
        tmp_path,
        command=("codex", "--version"),
        agent="codex",
        network=True,
    )
    runner = FakeRunner(plan, exit_code=23)
    progress = []
    ready = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        ready=ready.append,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    outcome = session.execute()
    commands = [call[0] for call in runner.calls]

    assert outcome.exit_code == 23
    assert any(command[1] == "create" for command in commands)
    assert commands[-1] == plan.exec_argv("/usr/bin/msb")
    assert ready == [plan]
    assert progress == [
        f"Creating persistent Microsandbox '{plan.sandbox_name}'. "
        "First run may take a while.",
        f"Executing command in Microsandbox '{plan.sandbox_name}'.",
    ]
    assert plan.sandbox_name in session.notices[0]


class AgentFallbackRunner:
    def __init__(
        self,
        local,
        fallback,
        *,
        local_present=False,
        local_status="Running",
        fail_local_probe=True,
        local_probe_status=None,
        local_probe_stdout=None,
        local_probe_stderr=None,
        fail_local_create=False,
        local_workload_status=0,
        rm_status=0,
    ):
        self.local = local
        self.fallback = fallback
        self.present = {local.sandbox_name: local_present, fallback.sandbox_name: False}
        self.local_status = local_status
        self.fail_local_probe = fail_local_probe
        self.local_probe_status = local_probe_status
        self.local_probe_stdout = local_probe_stdout
        self.local_probe_stderr = local_probe_stderr
        self.fail_local_create = fail_local_create
        self.local_workload_status = local_workload_status
        self.rm_status = rm_status
        self.calls = []

    def __call__(self, argv, **kwargs):
        argv = tuple(argv)
        self.calls.append((argv, kwargs))
        operation = argv[1]
        version = _supported_microsandbox_version(argv)
        if version is not None:
            return version
        if operation == "list":
            records = [
                {"name": name}
                for name, present in self.present.items()
                if present
            ]
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "create":
            name = argv[argv.index("--name") + 1]
            if name == self.local.sandbox_name and self.fail_local_create:
                return subprocess.CompletedProcess(argv, 7, "", "")
            self.present[name] = True
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "inspect":
            name = argv[-1]
            plan = self.local if name == self.local.sandbox_name else self.fallback
            labels = {
                "sbx.managed": "true",
                "sbx.identity": plan.identity,
            }
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "status": (
                            self.local_status
                            if plan is self.local
                            else "Running"
                        ),
                        "active_config": {"labels": labels},
                    }
                ),
                "",
            )
        if operation == "start":
            self.local_status = "Running"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "stop":
            self.local_status = "Stopped"
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "rm":
            if self.rm_status == 0:
                self.present[argv[-1]] = False
            return subprocess.CompletedProcess(argv, self.rm_status, "", "")
        if argv == self.local.agent_probe_argv("/usr/bin/msb"):
            expected = self.local.agent_payload
            assert expected is not None
            return subprocess.CompletedProcess(
                argv,
                (
                    self.local_probe_status
                    if self.local_probe_status is not None
                    else 19
                    if self.fail_local_probe
                    else expected.version.status
                ),
                (
                    self.local_probe_stdout
                    if self.local_probe_stdout is not None
                    else b""
                    if self.fail_local_probe
                    else expected.version.stdout
                ),
                (
                    self.local_probe_stderr
                    if self.local_probe_stderr is not None
                    else b"local probe failed"
                    if self.fail_local_probe
                    else expected.version.stderr
                ),
            )
        for plan in (self.local, self.fallback):
            if plan.template is None:
                continue
            if any(
                argv == plan.preparation_argv("/usr/bin/msb", instruction)
                for instruction in plan.template.runs
            ):
                return subprocess.CompletedProcess(argv, 0, "", "")
        if argv == self.local.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(
                argv, self.local_workload_status, "", ""
            )
        if argv == self.fallback.exec_argv("/usr/bin/msb"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)


def _overlay_agent_plans(tmp_path):
    base = builtin_template("codex")
    assert base is not None
    assert base.agent_fallback_run is not None
    custom_run = TemplateRun("echo custom-overlay", 20, verbose=True)
    fallback_template = replace(
        base, runs=(base.agent_fallback_run, custom_run)
    )
    local_template = replace(base, runs=(custom_run,))
    local = _plan(
        tmp_path,
        command=("codex", "prompt"),
        agent="codex",
        template=local_template,
        agent_payload=_payload("codex", directory=True),
    )
    fallback = _plan(
        tmp_path,
        command=("codex", "prompt"),
        agent="codex",
        template=fallback_template,
    )
    return local, fallback, custom_run


def test_local_overlay_probes_before_custom_preparation(tmp_path):
    local, fallback, custom_run = _overlay_agent_plans(tmp_path)
    runner = AgentFallbackRunner(local, fallback, fail_local_probe=False)
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    assert session.execute().exit_code == 0
    commands = [call[0] for call in runner.calls]
    custom = local.preparation_argv("/usr/bin/msb", custom_run)
    fallback_install = fallback.preparation_argv(
        "/usr/bin/msb", fallback.template.runs[0]
    )

    assert commands.index(local.agent_probe_argv("/usr/bin/msb")) < commands.index(
        custom
    ) < commands.index(local.exec_argv("/usr/bin/msb"))
    assert fallback_install not in commands


def test_successful_local_overlay_never_acquires_unused_fallback_lease(tmp_path):
    local, fallback, _custom_run = _overlay_agent_plans(tmp_path)
    runner = AgentFallbackRunner(local, fallback, fail_local_probe=False)
    events = []
    hooks = SimpleNamespace(
        acquire_workload=lambda name: events.append(f"acquire:{name}") or name,
        release_lock=lambda name: events.append(f"release:{name}"),
        removal_is_pending=lambda _name: False,
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
        lifecycle_hooks=hooks,
    )

    assert session.execute().exit_code == 0
    assert events == [f"acquire:{local.sandbox_name}"]
    session.close()
    assert events == [
        f"acquire:{local.sandbox_name}",
        f"release:{local.sandbox_name}",
    ]


def test_failed_local_overlay_probe_runs_fallback_install_then_custom_setup(
    tmp_path,
):
    local, fallback, custom_run = _overlay_agent_plans(tmp_path)
    runner = AgentFallbackRunner(local, fallback)
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    assert session.execute().exit_code == 0
    commands = [call[0] for call in runner.calls]
    local_custom = local.preparation_argv("/usr/bin/msb", custom_run)
    fallback_install = fallback.preparation_argv(
        "/usr/bin/msb", fallback.template.runs[0]
    )
    fallback_custom = fallback.preparation_argv("/usr/bin/msb", custom_run)

    assert local_custom not in commands
    assert commands.index(fallback_install) < commands.index(
        fallback_custom
    ) < commands.index(fallback.exec_argv("/usr/bin/msb"))


def test_new_local_probe_failure_removes_then_runs_one_network_fallback(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(local, fallback)
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    outcome = session.execute()
    commands = [call[0] for call in runner.calls]

    assert outcome.exit_code == 0
    assert session.plan is fallback
    assert commands.count(local.create_argv("/usr/bin/msb")) == 1
    assert commands.count(local.agent_probe_argv("/usr/bin/msb")) == 1
    assert commands.count(fallback.create_argv("/usr/bin/msb")) == 1
    assert commands.count(
        fallback.preparation_argv("/usr/bin/msb", fallback.template.runs[0])
    ) == 1
    assert fallback.agent_probe_argv("/usr/bin/msb") is None
    assert commands.count(fallback.exec_argv("/usr/bin/msb")) == 1
    removal = (
        "/usr/bin/msb",
        "rm",
        "--force",
        "--quiet",
        local.sandbox_name,
    )
    assert commands.index(local.agent_probe_argv("/usr/bin/msb")) < commands.index(
        removal
    )
    assert commands.index(removal) < commands.index(
        fallback.create_argv("/usr/bin/msb")
    )
    assert local.exec_argv("/usr/bin/msb") not in commands
    probe = local.agent_probe_argv("/usr/bin/msb")
    assert probe is not None
    assert probe[-2:] == (local.agent_payload.executable, "--version")
    probe_options = dict(runner.calls)[probe]
    assert probe_options["capture_output"] is True
    assert probe_options["stdin"] is subprocess.DEVNULL
    assert probe_options["timeout"] == 15
    assert "text" not in probe_options


def test_fallback_releases_local_lease_before_acquiring_actual_fallback(
    tmp_path,
):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(local, fallback)
    events = []
    hooks = SimpleNamespace(
        acquire_workload=lambda name: events.append(f"acquire:{name}") or name,
        release_lock=lambda name: events.append(f"release:{name}"),
        removal_is_pending=lambda _name: False,
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
        lifecycle_hooks=hooks,
    )

    assert session.execute().exit_code == 0
    assert events == [
        f"acquire:{local.sandbox_name}",
        f"release:{local.sandbox_name}",
        f"acquire:{fallback.sandbox_name}",
    ]
    session.close()
    assert events[-1] == f"release:{fallback.sandbox_name}"


def test_failed_local_probe_rechecks_existing_fallback_instead_of_creating(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(local, fallback)
    runner.present[fallback.sandbox_name] = True
    reused = []
    hooks = MicrosandboxWorkspaceHooks(
        before_create=lambda _labels: pytest.fail(
            "existing fallback Git state must not enter stale-state recovery"
        ),
        validate_created=lambda _execute: pytest.fail("fallback was recreated"),
        validate_reuse=reused.append,
        creation_failed=lambda: pytest.fail("fallback state was discarded"),
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
        fallback_workspace_hooks=hooks,
        existing=False,
    )

    assert session.execute().exit_code == 0
    commands = [call[0] for call in runner.calls]
    assert session.plan is fallback
    assert reused == [{"sbx.managed": "true", "sbx.identity": fallback.identity}]
    assert fallback.create_argv("/usr/bin/msb") not in commands
    assert fallback.preparation_argv(
        "/usr/bin/msb", fallback.template.runs[0]
    ) not in commands
    assert commands.count(fallback.exec_argv("/usr/bin/msb")) == 1
    assert runner.present[fallback.sandbox_name]


@pytest.mark.parametrize("warning_on_host", [False, True])
@pytest.mark.parametrize("line_ending", [b"\n", b"\r\n", b""])
def test_codex_probe_accepts_only_the_known_cross_device_cleanup_warning(
    tmp_path, warning_on_host, line_ending
):
    local = _builtin_plan(tmp_path, "codex", local=True)
    warning = (
        b"WARNING: failed to clean up stale arg0 temp dirs: "
        b"Cross-device link (os error 18)" + line_ending
    )
    if warning_on_host:
        local = replace(local, agent_payload=replace(
            local.agent_payload,
            version=replace(local.agent_payload.version, stderr=warning),
        ))
    runner = AgentFallbackRunner(
        local,
        _builtin_plan(tmp_path, "codex"),
        fail_local_probe=False,
        local_probe_stderr=b"" if warning_on_host else warning,
    )
    session = MicrosandboxSession(
        local, executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session._probe_agent()


@pytest.mark.parametrize("agent,status,stdout,extra", [
    ("codex", 1, b"codex-cli 1.2.3\n", b""),
    ("codex", 0, b"codex-cli wrong\n", b""),
    ("codex", 0, b"codex-cli 1.2.3\n", b"unexpected error\n"),
    ("claude", 0, b"claude-cli 1.2.3\n", b""),
])
def test_cleanup_warning_does_not_hide_other_probe_mismatches(
    tmp_path, agent, status, stdout, extra
):
    local = _builtin_plan(tmp_path, agent, local=True)
    runner = AgentFallbackRunner(
        local, _builtin_plan(tmp_path, agent), fail_local_probe=False,
        local_probe_status=status, local_probe_stdout=stdout,
        local_probe_stderr=(
            b"WARNING: failed to clean up stale arg0 temp dirs: "
            b"Cross-device link (os error 18)\n" + extra
        ),
    )
    session = MicrosandboxSession(
        local, executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match="version result mismatch"):
        session._probe_agent()


def test_new_local_status_zero_wrong_output_removes_then_falls_back(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(
        local,
        fallback,
        fail_local_probe=False,
        local_probe_status=0,
        local_probe_stdout=b"codex-cli wrong\n",
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    outcome = session.execute()
    commands = [call[0] for call in runner.calls]

    assert outcome.exit_code == 0
    assert commands.count(local.agent_probe_argv("/usr/bin/msb")) == 1
    assert commands.count(fallback.create_argv("/usr/bin/msb")) == 1
    assert local.exec_argv("/usr/bin/msb") not in commands


def test_new_local_status_zero_wrong_stderr_removes_then_falls_back(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(
        local,
        fallback,
        fail_local_probe=False,
        local_probe_status=0,
        local_probe_stdout=local.agent_payload.version.stdout,
        local_probe_stderr=b"unexpected\n",
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    outcome = session.execute()

    assert outcome.exit_code == 0
    assert session.plan is fallback


def test_new_local_oversized_probe_output_removes_then_falls_back(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(
        local,
        fallback,
        fail_local_probe=False,
        local_probe_status=0,
        local_probe_stdout=b"x" * (VERSION_OUTPUT_LIMIT + 1),
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    outcome = session.execute()

    assert outcome.exit_code == 0
    assert session.plan is fallback


def test_guest_agent_probe_rejects_successful_aggregate_bounded_overflow(
    tmp_path,
):
    local = _builtin_plan(tmp_path, "codex", local=True)

    def bounded_run(argv, **kwargs):
        half = kwargs["output_limit"] // 2
        return subprocess.CompletedProcess(
            argv,
            0,
            b"o" * half,
            b"e" * (half + 1),
        )

    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: pytest.fail(
                "guest probe must use the bounded runner"
            ),
            bounded_run=bounded_run,
        ),
    )

    with pytest.raises(InfrastructureFailure, match="aggregate.*limit"):
        session._probe_agent()


def test_reused_local_probe_failure_never_removes_or_runs_npm(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(local, fallback, local_present=True)
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    with pytest.raises(InfrastructureFailure, match="local probe failed"):
        session.execute()

    commands = [call[0] for call in runner.calls]
    assert all(command[1] != "rm" for command in commands)
    assert fallback.create_argv("/usr/bin/msb") not in commands
    assert fallback.preparation_argv(
        "/usr/bin/msb", fallback.template.runs[0]
    ) not in commands


def test_stopped_reused_local_probe_failure_restores_stopped_state(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(
        local,
        fallback,
        local_present=True,
        local_status="Stopped",
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    with pytest.raises(InfrastructureFailure, match="local probe failed"):
        session.execute()

    commands = [call[0] for call in runner.calls]
    probe = local.agent_probe_argv("/usr/bin/msb")
    start = ("/usr/bin/msb", "start", "--quiet", local.sandbox_name)
    stop = ("/usr/bin/msb", "stop", "--quiet", local.sandbox_name)
    assert commands.index(start) < commands.index(probe) < commands.index(stop)
    assert runner.local_status == "Stopped"
    assert fallback.create_argv("/usr/bin/msb") not in commands
    assert local.exec_argv("/usr/bin/msb") not in commands


def test_local_probe_cleanup_failure_aborts_without_network_fallback(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(local, fallback, rm_status=9)
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.execute()

    commands = [call[0] for call in runner.calls]
    assert "Cleanup also failed" in caught.value.message
    assert "status 9" in caught.value.message
    assert fallback.create_argv("/usr/bin/msb") not in commands
    assert fallback.preparation_argv(
        "/usr/bin/msb", fallback.template.runs[0]
    ) not in commands


def test_local_create_failure_never_runs_network_fallback(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(local, fallback, fail_local_create=True)
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    with pytest.raises(InfrastructureFailure, match="create sandbox"):
        session.execute()

    commands = [call[0] for call in runner.calls]
    assert fallback.create_argv("/usr/bin/msb") not in commands
    assert all(
        "npm install" not in " ".join(command)
        for command in commands
    )


def test_local_workload_failure_is_not_replayed_with_network_fallback(tmp_path):
    local = _builtin_plan(tmp_path, "codex", local=True)
    fallback = _builtin_plan(tmp_path, "codex")
    runner = AgentFallbackRunner(
        local,
        fallback,
        fail_local_probe=False,
        local_workload_status=23,
    )
    session = MicrosandboxSession(
        local,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
        fallback_plan=fallback,
    )

    outcome = session.execute()

    commands = [call[0] for call in runner.calls]
    assert outcome.exit_code == 23
    assert commands.count(local.exec_argv("/usr/bin/msb")) == 1
    assert fallback.create_argv("/usr/bin/msb") not in commands
    assert fallback.exec_argv("/usr/bin/msb") not in commands


def test_new_guest_runs_template_in_order_and_executes(tmp_path):
    template = _template(
        tmp_path / "template",
        runs=(TemplateRun("echo first", 4), TemplateRun("echo second", 9)),
    )
    plan = _plan(
        tmp_path,
        command=("codex", "prompt"),
        cpus="2",
        memory="2G",
        template=template,
        template_selector="dev",
    )
    runner = PreparationRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()
    commands = [call[0] for call in runner.calls]

    assert commands.index(plan.preparation_argv("/usr/bin/msb", template.runs[0])) > next(
        index for index, command in enumerate(commands) if command[1] == "create"
    )
    assert commands.index(plan.preparation_argv("/usr/bin/msb", template.runs[0])) < commands.index(
        plan.preparation_argv("/usr/bin/msb", template.runs[1])
    )
    assert commands[-1] == plan.exec_argv("/usr/bin/msb")


def test_included_run_nonzero_exit_reports_fragment_source(tmp_path):
    fragment = tmp_path / "fragments" / "common"
    instruction = TemplateRun("exit 17", 8, path=str(fragment))
    template = _template(
        tmp_path / "template",
        runs=(instruction,),
    )
    plan = _plan(
        tmp_path,
        template=template,
        template_selector="dev",
    )
    runner = PreparationRunner(
        plan,
        fail_instruction_once=instruction.command,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match="failed with status 17") as caught:
        session.execute()

    assert f"{fragment}:8" in caught.value.message
    assert f"{template.path}:8" not in caught.value.message


@pytest.mark.parametrize("error_type", [OSError, ValueError])
def test_included_run_start_error_reports_fragment_source(tmp_path, error_type):
    fragment = tmp_path / "fragments" / "common"
    instruction = TemplateRun("echo prepare", 9, path=str(fragment))
    template = _template(
        tmp_path / "template",
        runs=(instruction,),
    )
    plan = _plan(
        tmp_path,
        template=template,
        template_selector="dev",
    )
    runner = PreparationRunner(plan)

    def failing_run(argv, **kwargs):
        if tuple(argv) == plan.preparation_argv("/usr/bin/msb", instruction):
            raise error_type("process start failed")
        return runner(argv, **kwargs)

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=failing_run),
    )

    with pytest.raises(InfrastructureFailure, match="could not run") as caught:
        session.execute()

    assert f"{fragment}:9" in caught.value.message
    assert f"{template.path}:9" not in caught.value.message


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_new_builtin_guest_configures_git_identity_before_template_and_workload(
    tmp_path, agent
):
    identity = (
        ("user.name", "Host Person"),
        ("user.email", "host-person@example.invalid"),
    )
    plan = _builtin_plan(tmp_path, agent, git_identity=identity)
    runner = PreparationRunner(plan)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()
    commands = [call[0] for call in runner.calls]
    configured = plan.git_identity_argv("/usr/bin/msb")
    preparation = plan.preparation_argv(
        "/usr/bin/msb", plan.template.runs[0]
    )

    assert all(command in commands for command in configured)
    assert commands.index(configured[0]) < commands.index(configured[1])
    assert commands.index(configured[1]) < commands.index(preparation)
    assert commands.index(preparation) < commands.index(
        plan.exec_argv("/usr/bin/msb")
    )


@pytest.mark.parametrize("exit_code", (0, 1))
def test_builtin_installation_reports_progress_during_a_quiet_download(
    tmp_path, monkeypatch, exit_code
):
    progress_seen = threading.Event()
    class ProgressOutput(io.StringIO):
        def write(self, value):
            if "Still preparing Linux Codex" in value:
                progress_seen.set()
            return super().write(value)
    stream = ProgressOutput()
    monkeypatch.setattr("libresbx.microsandbox_backend.sys.stderr", stream)
    def run(argv, **kwargs):
        assert progress_seen.wait(3), "installer produced no ongoing status"
        return subprocess.CompletedProcess(argv, exit_code, "", "download failed")
    session = MicrosandboxSession(
        _builtin_plan(tmp_path, "codex"),
        executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=run), progress_interval=0.01,
    )
    if exit_code:
        with pytest.raises(InfrastructureFailure, match="download failed"):
            session._prepare_template()
    else:
        session._prepare_template()
    assert "A missing CLI is downloaded once" in stream.getvalue()
    assert ("Linux Codex is ready" in stream.getvalue()) is (exit_code == 0)


def test_verbose_template_run_streams_to_stderr_while_normal_run_is_captured(
    tmp_path, monkeypatch
):
    quiet = TemplateRun("echo quiet", 2)
    verbose = TemplateRun("echo visible", 3, verbose=True)
    template = _template(tmp_path / "template", runs=(quiet, verbose))
    plan = _plan(tmp_path, template=template, template_selector="dev")
    runner = PreparationRunner(plan)
    stream = io.StringIO()
    monkeypatch.setattr("libresbx.microsandbox_backend.sys.stderr", stream)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()
    calls = dict(runner.calls)
    quiet_options = calls[plan.preparation_argv("/usr/bin/msb", quiet)]
    verbose_options = calls[plan.preparation_argv("/usr/bin/msb", verbose)]

    assert "--stream" not in plan.preparation_argv("/usr/bin/msb", quiet)
    assert "--stream" in plan.preparation_argv("/usr/bin/msb", verbose)
    assert quiet_options["capture_output"] is True
    assert "stdout" not in quiet_options
    assert "stderr" not in quiet_options
    assert "capture_output" not in verbose_options
    assert verbose_options["stdin"] is subprocess.DEVNULL
    assert verbose_options["stdout"] is stream
    assert verbose_options["stderr"] is stream
    assert stream.getvalue() == "# RUN --verbose echo visible\n"


def test_new_guest_reports_template_copies_as_template_lines(tmp_path):
    copy = TemplateCopy("/host/tool source", "/opt/tool target", "directory")
    template = _template(
        tmp_path / "template",
        copy,
        runs=(TemplateRun("true", 2),),
    )
    plan = _plan(tmp_path, template=template, template_selector="dev")
    runner = PreparationRunner(plan)
    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        verbose=True,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()

    create_line = (
        f"Creating persistent Microsandbox '{plan.sandbox_name}'. "
        "First run may take a while."
    )
    template_line = "# environment template: dev"
    copy_line = "COPY '/host/tool source' '/opt/tool target'"
    run_line = "RUN true"
    assert progress.index(create_line) < progress.index(template_line)
    assert progress.index(template_line) < progress.index(copy_line)
    assert progress.index(copy_line) < progress.index(run_line)


def test_new_guest_hides_template_transcript_by_default(tmp_path):
    copy = TemplateCopy("/host/tool", "/opt/tool", "file")
    template = _template(
        tmp_path / "template",
        copy,
        runs=(TemplateRun("true", 2),),
    )
    plan = _plan(tmp_path, template=template, template_selector="dev")
    runner = PreparationRunner(plan)
    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()

    assert all(
        not message.startswith("# environment template:") for message in progress
    )
    assert all(not message.startswith("COPY ") for message in progress)
    assert all(not message.startswith("RUN ") for message in progress)


def test_reconnect_skips_template_runs_without_a_readiness_probe(tmp_path):
    instruction = TemplateRun("echo must-not-run", 2)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(instruction,)),
    )
    runner = PreparationRunner(plan, present=True, ready=True)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()
    commands = [call[0] for call in runner.calls]

    assert [command[1] for command in commands] == ["list", "inspect", "exec"]
    assert plan.preparation_argv("/usr/bin/msb", instruction) not in commands
    assert commands[-1] == plan.exec_argv("/usr/bin/msb")


def test_reconnect_does_not_overwrite_guest_git_identity(tmp_path):
    plan = _builtin_plan(
        tmp_path,
        "codex",
        git_identity=(
            ("user.name", "Host Person"),
            ("user.email", "host-person@example.invalid"),
        ),
    )
    runner = PreparationRunner(plan, present=True, ready=True)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()
    commands = [call[0] for call in runner.calls]

    assert all(
        command not in commands
        for command in plan.git_identity_argv("/usr/bin/msb")
    )
    assert [command[1] for command in commands] == [
        "--version",
        "list",
        "inspect",
        "exec",
    ]


def test_reconnect_never_removes_a_sandbox_for_missing_internal_state(tmp_path):
    instruction = TemplateRun("echo prepare", 3)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(instruction,)),
    )
    runner = PreparationRunner(plan, present=True, ready=False)
    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        verbose=True,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()
    operations = [call[0][1] for call in runner.calls]

    assert operations == ["list", "inspect", "exec"]
    assert "rm" not in operations
    assert plan.preparation_argv("/usr/bin/msb", instruction) not in [
        call[0] for call in runner.calls
    ]
    assert all("discard" not in message for message in progress)
    assert runner.calls[-1][0] == plan.exec_argv("/usr/bin/msb")


def test_stopped_guest_starts_and_skips_creation_template_runs(tmp_path):
    instruction = TemplateRun("echo skipped", 1)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(instruction,)),
    )
    runner = PreparationRunner(plan, present=True, ready=True, status="Stopped")
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()

    assert [call[0][1] for call in runner.calls] == [
        "list",
        "inspect",
        "start",
        "exec",
    ]


def test_later_run_failure_removes_guest_and_next_attempt_is_fresh(tmp_path):
    early = TemplateRun("test ! -e /tmp/once && touch /tmp/once", 2)
    later = TemplateRun("exit 17", 3)
    template = _template(tmp_path / "template", runs=(early, later))
    plan = _plan(tmp_path, template=template, template_selector="dev")
    runner = PreparationRunner(plan, fail_instruction_once=later.command)
    progress = []

    first = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        verbose=True,
        dependencies=MicrosandboxDependencies(run=runner),
    )
    with pytest.raises(InfrastructureFailure, match="provider detail") as caught:
        first.execute()

    first_commands = [call[0] for call in runner.calls]
    assert f"{template.path}:{later.line}" in caught.value.message
    assert "'dev'" in caught.value.message
    assert first_commands[-2][1] == "inspect"
    assert first_commands[-1] == (
        "/usr/bin/msb",
        "rm",
        "--force",
        "--quiet",
        plan.sandbox_name,
    )
    assert plan.exec_argv("/usr/bin/msb") not in first_commands
    assert f"# environment template: dev" in progress
    assert f"RUN {early.command}" in progress
    assert f"RUN {later.command}" in progress
    assert runner.present is False

    second = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )
    second.execute()
    all_commands = [call[0] for call in runner.calls]

    assert sum(command[1] == "create" for command in all_commands) == 2
    assert all_commands.count(plan.preparation_argv("/usr/bin/msb", early)) == 2


@pytest.mark.parametrize("error_type", [OSError, ValueError])
@pytest.mark.parametrize(
    ("seam", "present", "cleanup_expected"),
    [
        ("preparation", False, True),
    ],
)
def test_template_process_seam_errors_are_infrastructure_failures(
    tmp_path, error_type, seam, present, cleanup_expected
):
    instruction = TemplateRun("echo prepare", 4)
    template = _template(tmp_path / "template", runs=(instruction,))
    plan = _plan(tmp_path, template=template, template_selector="dev")
    runner = PreparationRunner(plan, present=present, ready=True)

    def failing_run(argv, **kwargs):
        command = tuple(argv)
        if seam == "preparation" and command == plan.preparation_argv(
            "/usr/bin/msb", instruction
        ):
            raise error_type("process seam failed")
        return runner(command, **kwargs)

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=failing_run),
    )

    with pytest.raises(InfrastructureFailure, match="process seam failed") as caught:
        session.execute()

    assert caught.value.__cause__ is not None
    commands = [call[0] for call in runner.calls]
    removals = [command for command in commands if command[1] == "rm"]
    if cleanup_expected:
        assert removals == [
            (
                "/usr/bin/msb",
                "rm",
                "--force",
                "--quiet",
                plan.sandbox_name,
            )
        ]
        assert plan.exec_argv("/usr/bin/msb") not in commands
    else:
        assert removals == []
        assert [command[1] for command in commands] == ["list", "inspect"]


def test_selected_template_without_run_reconnects_directly(tmp_path):
    template = _template(
        tmp_path / "template",
        TemplateCopy("/host/tool", "/usr/local/bin/tool", "file"),
    )
    plan = _plan(tmp_path, template=template, template_selector="tools")
    runner = PreparationRunner(plan, present=True)
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()

    commands = [call[0] for call in runner.calls]
    assert [command[1] for command in commands] == ["list", "inspect", "exec"]
    assert commands[-1] == plan.exec_argv("/usr/bin/msb")


def test_run_failure_reports_cleanup_failure_without_masking_original(tmp_path):
    failed = TemplateRun("exit 17", 7)
    plan = _plan(
        tmp_path,
        template=_template(tmp_path / "template", runs=(failed,)),
    )
    runner = PreparationRunner(
        plan,
        fail_instruction_once=failed.command,
        rm_returncode=9,
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.execute()

    assert "provider detail" in caught.value.message
    assert "Cleanup also failed" in caught.value.message
    assert "status 9" in caught.value.message


@pytest.mark.parametrize("error_type", [OSError, ValueError])
def test_run_failure_preserves_primary_when_cleanup_inspect_process_fails(
    tmp_path, error_type
):
    failed = TemplateRun("exit 17", 7)
    template = _template(tmp_path / "template", runs=(failed,))
    plan = _plan(tmp_path, template=template, template_selector="dev")
    runner = PreparationRunner(plan, fail_instruction_once=failed.command)

    def failing_inspect(argv, **kwargs):
        command = tuple(argv)
        if command[1] == "inspect":
            raise error_type("inspect process seam failed")
        return runner(command, **kwargs)

    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=failing_inspect),
    )

    with pytest.raises(InfrastructureFailure) as caught:
        session.execute()

    assert f"{template.path}:{failed.line}" in caught.value.message
    assert "provider detail" in caught.value.message
    assert "Cleanup also failed" in caught.value.message
    assert "inspect process seam failed" in caught.value.message
    assert "msb rm --force --quiet" in caught.value.message
    assert all(call[0][1] != "rm" for call in runner.calls)


def test_session_reports_long_setup_when_terminal_progress_is_unavailable(tmp_path):
    plan = _plan(tmp_path)
    runner = FakeRunner(plan)

    def slow_runner(argv, **kwargs):
        if argv[1] == "create":
            threading.Event().wait(0.03)
        return runner(argv, **kwargs)

    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        progress_interval=0.01,
        dependencies=MicrosandboxDependencies(run=slow_runner),
    )

    session.execute()

    assert progress[1] == (
        f"Still preparing Microsandbox '{plan.sandbox_name}'; "
        "the image may be downloading or materializing (0.01s elapsed)."
    )


def test_session_rejects_nonpositive_progress_interval(tmp_path):
    with pytest.raises(ValueError, match="progress interval must be positive"):
        MicrosandboxSession(
            _plan(tmp_path),
            executable="/usr/bin/msb",
            host_environment={},
            progress_interval=0,
        )


def test_session_reconnects_owned_stopped_sandbox(tmp_path):
    plan = _plan(tmp_path)
    inspected = {
        "status": "Stopped",
        "active_config": None,
        "config": {
            "labels": {"sbx.managed": "true", "sbx.identity": plan.identity}
        },
    }
    runner = FakeRunner(
        plan,
        records=[{"name": plan.sandbox_name, "status": "Stopped"}],
        inspect=inspected,
    )
    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()

    assert [call[0][1] for call in runner.calls] == ["list", "inspect", "start", "exec"]
    assert progress == [
        f"Starting persistent Microsandbox '{plan.sandbox_name}'.",
        f"Executing command in Microsandbox '{plan.sandbox_name}'.",
    ]
    assert session.notices[0].startswith("Reconnected to")


def test_session_reconnects_owned_crashed_sandbox_via_restart(tmp_path):
    plan = _plan(tmp_path)
    inspected = {
        "status": "Crashed",
        "active_config": None,
        "config": {
            "labels": {"sbx.managed": "true", "sbx.identity": plan.identity}
        },
    }
    runner = FakeRunner(
        plan,
        records=[{"name": plan.sandbox_name, "status": "Crashed"}],
        inspect=inspected,
    )
    progress = []
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        progress=progress.append,
        dependencies=MicrosandboxDependencies(run=runner),
    )

    session.execute()

    assert [call[0][1] for call in runner.calls] == ["list", "inspect", "restart", "exec"]
    assert progress == [
        f"Restarting persistent Microsandbox '{plan.sandbox_name}'.",
        f"Executing command in Microsandbox '{plan.sandbox_name}'.",
    ]
    assert session.notices[0].startswith("Reconnected to")


def test_session_refuses_foreign_name_collision(tmp_path):
    plan = _plan(tmp_path)
    runner = FakeRunner(
        plan,
        records=[{"name": plan.sandbox_name}],
        inspect={"status": "Running", "active_config": {"labels": {}}},
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match="unowned"):
        session.execute()


def test_session_rejects_malformed_inspection_data(tmp_path):
    plan = _plan(tmp_path)
    runner = FakeRunner(
        plan,
        records=[{"name": plan.sandbox_name}],
        inspect={"status": "Running", "active_config": None},
    )
    session = MicrosandboxSession(
        plan,
        executable="/usr/bin/msb",
        host_environment={},
        dependencies=MicrosandboxDependencies(run=runner),
    )

    with pytest.raises(InfrastructureFailure, match="no active config"):
        session.execute()


def test_nested_virtualization_is_a_boot_and_reuse_requirement(tmp_path):
    ordinary = _plan(tmp_path)
    nested = _plan(tmp_path, nested_virt=True)
    assert "--nested-virt" not in ordinary.create_argv("msb")
    assert "--nested-virt" in nested.create_argv("msb")
    assert nested.identity != ordinary.identity
    assert nested.reuse_identity != ordinary.reuse_identity
    assert nested.force_reuse_identity != ordinary.force_reuse_identity


def test_nested_virtualization_rejects_old_runtime_before_creation(tmp_path):
    calls = []
    def run(argv, **kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, "msb 0.7.12\n", "")
    session = MicrosandboxSession(
        _plan(tmp_path, nested_virt=True), executable="/usr/bin/msb", host_environment={},
        dependencies=MicrosandboxDependencies(run=run),
    )
    with pytest.raises(InfrastructureFailure, match="Nested virtualization requires Microsandbox 0.7.13"):
        session.prepare()
    assert calls == [("/usr/bin/msb", "--version")]


@pytest.mark.parametrize("provider", ["codex", "claude"])
def test_recovery_rejects_a_different_host_account(monkeypatch, provider):
    backend = microsandbox_backend
    secret = (backend.CODEX_OAUTH_SECRET_ENV if provider == "codex"
              else backend.CLAUDE_OAUTH_SECRET_ENV)
    monkeypatch.setattr(
        backend, f"load_{provider}_oauth_credentials",
        lambda *_: SimpleNamespace(account_identity="other", access_token="fixture"),
    )
    inspected = backend._InspectedSandbox(
        "box", "Stopped",
        {f"sbx.{provider}-auth-mode": "oauth", f"sbx.{provider}-account-id": "selected"},
        ((secret, backend._PROVIDER_SECRET_HOSTS[secret]),),
    )
    with pytest.raises(InfrastructureFailure, match="account does not match"):
        backend._lifecycle_reconcile_secrets(
            lambda *_a, **_kw: pytest.fail("must not rotate a secret"),
            "/msb", "box", {"HOME": "/fixture"}, inspected,
        )


@pytest.mark.parametrize("hosts", [[], [{"exact": "wrong.invalid"}],
                                   [{"exact": "openrouter.ai"}, {"exact": "other.invalid"}]])
def test_recovery_requires_one_expected_provider_destination(monkeypatch, hosts):
    backend = microsandbox_backend
    monkeypatch.setattr(backend, "load_openrouter_key", lambda *_: pytest.fail("must not load a key"))
    entry = {"env_var": backend.OPENROUTER_SECRET, "allowed_hosts": hosts}
    secrets = backend._inspection_declared_secrets({"network": {"secrets": {"secrets": [entry]}}})
    inspected = backend._InspectedSandbox(
        "box", "Stopped", {backend._AGENT_KIND_LABEL: "opencode"}, secrets,
    )
    with pytest.raises(InfrastructureFailure, match="Invalid sandbox destination"):
        backend._lifecycle_reconcile_secrets(
            lambda *_a, **_kw: pytest.fail("must not rotate a secret"),
            "/msb", "box", {}, inspected,
        )
