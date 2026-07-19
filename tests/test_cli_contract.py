"""Final CLI-to-runner outcome contracts outside the retained inventory."""

import os
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from libresbx.cli import main
from libresbx.config import ConfigStore
from libresbx.git_return import (
    CWD_LABEL,
    GENERATION_LABEL,
    GitWorkspaceError,
    HOST_CWD_LABEL,
    IDENTITY_LABEL,
    MANAGED_LABEL,
    SESSION_LABEL,
    SeedHead,
    StateLayout,
    SyncResult,
    WORKSPACE_MODE_LABEL,
    create_generation,
    plan_workspace as real_plan_workspace,
)
from libresbx.microsandbox_backend import MicrosandboxDependencies
from libresbx.models import CommandOutcome


def _executable(path):
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


def _microsandbox_dependencies(run):
    def supported_run(argv, **kwargs):
        if tuple(argv)[1:] == ("--version",):
            return subprocess.CompletedProcess(argv, 0, "microsandbox 0.5.3\n", "")
        return run(argv, **kwargs)

    return MicrosandboxDependencies(run=supported_run)


def _preview_live_policy(monkeypatch):
    monkeypatch.setattr(
        "libresbx.cli.plan_workspace",
        lambda cwd, **kwargs: replace(
            real_plan_workspace(cwd, preview=True),
            masks=(),
            live_mask_error=None,
        ),
    )


def _isolated_runtime(tmp_path, *, status="Running"):
    session = "2" * 32
    generation = "1" * 32
    identity = "a" * 64
    landing = tmp_path / "state" / "landings" / session / "landing.git"
    manifest = SimpleNamespace(
        sandbox_name="box",
        identity=identity,
        generation=generation,
        session_id=session,
        source_root=str(tmp_path / "source repo"),
        guest_root="/workspace",
        relative_cwd=".",
        landing_namespace=f"refs/remotes/sbx-{session}",
        landing_path=str(landing),
    )
    state = SimpleNamespace(manifest=manifest)
    labels = {
        "sbx.managed": "true",
        "sbx.identity": identity,
        "sbx.workspace-mode": "isolated-git",
        "sbx.cwd": "/workspace",
        "sbx.host-cwd": str(tmp_path / "source repo"),
        "sbx.generation": generation,
        "sbx.git-session": session,
    }
    document = {
        "status": status,
        "active_config": {"labels": labels},
    }
    return state, document, landing


def _real_isolated_runtime(tmp_path, home, *, cwd_label="/workspace"):
    root = tmp_path / "real-source"
    root.mkdir()
    subprocess.run(("git", "init", "-q", str(root)), check=True)
    (root / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(root), "add", "tracked"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(root),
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
    policy = real_plan_workspace(str(root))
    layout = StateLayout(str(home / ".local" / "state" / "libresbx"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="c" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "c" * 64,
        WORKSPACE_MODE_LABEL: "isolated-git",
        CWD_LABEL: cwd_label,
        HOST_CWD_LABEL: str(root),
        GENERATION_LABEL: state.manifest.generation,
        SESSION_LABEL: state.manifest.session_id,
    }
    return root, state, {"status": "Running", "active_config": {"labels": labels}}


def test_config_template_is_applied_to_the_created_microsandbox(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    _preview_live_policy(monkeypatch)
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    binary = _executable(home / ".local" / "bin" / "msb")
    source_file = tmp_path / "tool file"
    source_file.write_text("tool")
    source_directory = tmp_path / "tool directory"
    source_directory.mkdir()
    template = tmp_path / "environment"
    template.write_text(
        f'COPY "{source_file}" "/opt/tool file"\n'
        f'COPY "{source_directory}" /opt/tool-directory\n'
    )
    store = ConfigStore(str(project), home=str(home))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(f"template {template}\n")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        if argv[1] == "exec":
            if "chown" in argv and any(
                argument.startswith("--reference=") for argument in argv
            ):
                return subprocess.CompletedProcess(argv, 0, "", "")
            return subprocess.CompletedProcess(argv, 29, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.chdir(project)
    result = main(
        ["true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )
    create = next(argv for argv in calls if argv[1] == "create")

    assert result == 29
    assert create[create.index("--copy-file") + 1] == (
        f"{source_file}:/opt/tool file"
    )
    assert create[create.index("--copy-dir") + 1] == (
        f"{source_directory}:/opt/tool-directory"
    )
    assert create[0] == str(binary)


def test_compatibility_lifecycle_exec_starts_stopped_target(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        stdout = '{"status":"Stopped"}' if "inspect" in argv else ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["exec", "-i", "--env", "TOKEN", "box", "--", "echo", "hello"],
        environment={"HOME": str(home), "TOKEN": "secret"},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert [call[0] for call in calls] == [
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "start", "--quiet", "box"),
        (
            str(binary), "exec", "--stream", "--env", "TOKEN=secret",
            "box", "--", "echo", "hello",
        ),
    ]
    assert "capture_output" not in calls[-1][1]


def test_sync_temporarily_starts_stopped_isolated_sandbox_and_prints_exact_git_commands(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, landing = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda loaded, transport: SyncResult(
            True,
            (SeedHead("refs/heads/topic", "b" * 40),),
            str(landing),
            True,
        ),
    )

    result = main(
        ["git-fetch", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )
    output = capsys.readouterr().out

    assert result == 0
    assert calls == [
        (str(binary), "list", "--format", "json"),
        (str(binary), "inspect", "--format", "json", "box"),
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert f"Git landing updated: {landing}" in output
    assert f"git --git-dir={landing} branch -r" in output
    assert f"sbx-{state.manifest.session_id}/topic" in output
    assert f"git -C '{state.manifest.source_root}' fetch {landing}" in output


def test_git_fetch_without_selector_fetches_unique_current_directory_match(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _landing = _isolated_runtime(tmp_path)
    document["active_config"]["labels"][HOST_CWD_LABEL] = str(project)
    calls = []
    synchronized = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(project)
    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *args: synchronized.append(args) or SyncResult(False, (), None, False),
    )

    result = main(
        ["git-fetch"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert synchronized
    assert calls[:3] == [
        (str(home / ".local" / "bin" / "msb"), "list", "--format", "json"),
        (
            str(home / ".local" / "bin" / "msb"),
            "inspect",
            "--format",
            "json",
            "box",
        ),
        (
            str(home / ".local" / "bin" / "msb"),
            "inspect",
            "--format",
            "json",
            "box",
        ),
    ]


def test_git_fetch_without_selector_rejects_ambiguous_current_directory(
    tmp_path, monkeypatch, capsys
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps([{"name": "one"}, {"name": "two"}])
        else:
            stdout = json.dumps(
                {
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.host-cwd": str(project),
                        }
                    }
                }
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(project)
    result = main(
        ["git-fetch"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    error = capsys.readouterr().err
    assert "Selector '.' matches 2 sandboxes" in error
    assert "use a more specific selector" in error
    assert all(call[1] != "start" for call in calls)


def test_successful_sync_reports_landing_before_stopped_state_restore_failure(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, landing = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        returncode = 9 if argv[1] == "stop" else 0
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: SyncResult(
            True,
            (SeedHead("refs/heads/topic", "b" * 40),),
            str(landing),
            True,
        ),
    )

    result = main(
        ["git-fetch", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )
    captured = capsys.readouterr()

    assert result == 1
    assert f"Git landing updated: {landing}" in captured.out
    assert "restore stopped sandbox" in captured.err
    assert calls[-2:] == [
        (str(home / ".local" / "bin" / "msb"), "start", "--quiet", "box"),
        (str(home / ".local" / "bin" / "msb"), "stop", "box"),
    ]


def test_sync_and_restore_failures_preserve_both_diagnostics_and_running_state(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _landing = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        returncode = 8 if argv[1] == "stop" else 0
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: (_ for _ in ()).throw(GitWorkspaceError("sync primary")),
    )

    result = main(
        ["git-fetch", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )
    error = capsys.readouterr().err

    assert result == 1
    assert "sync primary" in error
    assert "Could not restore stopped sandbox" in error
    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]


def test_failed_pre_stop_sync_refuses_stop_and_restores_stopped_target(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _landing = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: (_ for _ in ()).throw(GitWorkspaceError("guest raced")),
    )

    result = main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert calls.count((str(binary), "stop", "box")) == 1
    assert "guest raced" in capsys.readouterr().err


def test_successful_pre_stop_sync_does_not_stop_originally_stopped_target_twice(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, _landing = _isolated_runtime(tmp_path, status="Stopped")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: SyncResult(False, (), None, False),
    )

    result = main(
        ["stop", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-2:] == [
        (str(binary), "start", "--quiet", "box"),
        (str(binary), "stop", "box"),
    ]
    assert calls.count((str(binary), "stop", "box")) == 1


def test_multi_target_stop_filters_only_originally_stopped_isolated_target(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, isolated_document, _landing = _isolated_runtime(
        tmp_path, status="Stopped"
    )
    isolated_document["name"] = "target-isolated"
    live_labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "d" * 64,
        WORKSPACE_MODE_LABEL: "live-non-git",
        CWD_LABEL: "/host/live",
        HOST_CWD_LABEL: "/host/live",
    }
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            stdout = json.dumps(
                [{"name": "target-isolated"}, {"name": "target-live"}]
            )
        elif argv[1] == "inspect":
            document = (
                isolated_document
                if argv[-1] == "target-isolated"
                else {
                    "status": "Running",
                    "active_config": {"labels": live_labels},
                }
            )
            stdout = json.dumps(document)
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    def load_runtime(_layout, *, sandbox_name, labels):
        return state if labels.get(WORKSPACE_MODE_LABEL) == "isolated-git" else None

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", load_runtime)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: SyncResult(False, (), None, False),
    )

    result = main(
        ["stop", "target"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "target-live")
    assert calls.count((str(binary), "stop", "target-isolated")) == 1


@pytest.mark.parametrize("command", ["stop", "rm"])
@pytest.mark.parametrize("state_case", ["stripped-private-markers", "missing-state"])
def test_destructive_lifecycle_fails_closed_for_incomplete_isolated_binding(
    tmp_path, capsys, command, state_case
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    generation = "1" * 32
    session = "2" * 32
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "e" * 64,
        WORKSPACE_MODE_LABEL: "isolated-git",
        CWD_LABEL: "/workspace",
        HOST_CWD_LABEL: str(tmp_path / "source"),
        GENERATION_LABEL: generation,
        SESSION_LABEL: session,
    }
    if state_case == "stripped-private-markers":
        labels.pop(GENERATION_LABEL)
        labels.pop(SESSION_LABEL)
    document = {"status": "Running", "active_config": {"labels": labels}}
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert not any(call[1] == command for call in calls)
    error = capsys.readouterr().err
    assert (
        "incomplete or invalid" in error
        if state_case == "stripped-private-markers"
        else "Isolated Git state validation failed" in error
    )


@pytest.mark.parametrize("command", ["stop", "rm"])
def test_destructive_lifecycle_rejects_legacy_managed_sandbox_without_mode(
    tmp_path, capsys, command
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    _executable(home / ".local" / "bin" / "msb")
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "f" * 64,
        CWD_LABEL: "/workspace",
        HOST_CWD_LABEL: str(tmp_path),
    }

    def run(argv, **kwargs):
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Running", "active_config": {"labels": labels}}
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        [command, "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert "no workspace-mode label" in capsys.readouterr().err


@pytest.mark.parametrize("selector_kind", ["name", "directory"])
@pytest.mark.parametrize("cwd_label", [None, "/tampered"])
def test_isolated_cwd_binding_fails_closed_for_name_and_directory_selectors(
    tmp_path, capsys, selector_kind, cwd_label
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    _executable(home / ".local" / "bin" / "msb")
    root, _state, document = _real_isolated_runtime(
        tmp_path, home, cwd_label=cwd_label or "/workspace"
    )
    if cwd_label is None:
        del document["active_config"]["labels"][CWD_LABEL]

    def run(argv, **kwargs):
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    selector = "box" if selector_kind == "name" else str(root)
    result = main(
        ["git-fetch", selector],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert "workspace labels" in capsys.readouterr().err


def test_managed_rm_syncs_stops_retains_landing_and_discards_active_generation(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    state, document, landing = _isolated_runtime(tmp_path)
    calls = []
    discarded = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        stdout = json.dumps([{"name": "box"}]) if argv[1] == "list" else ""
        if argv[1] == "inspect":
            stdout = json.dumps(document)
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: SyncResult(
            False,
            (SeedHead("refs/heads/topic", "b" * 40),),
            str(landing),
            False,
        ),
    )
    monkeypatch.setattr(
        "libresbx.cli.discard_generation",
        lambda loaded, layout: discarded.append((loaded, layout)),
    )

    result = main(
        ["rm", "box"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-2:] == [
        (str(binary), "stop", "box"),
        (str(binary), "rm", "box"),
    ]
    assert discarded and discarded[0][0] is state
    assert f"Retained Git landing after removal: {landing}" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("workload_status", "expected"),
    [(0, 1), (23, 23)],
)
def test_post_exec_sync_failure_obeys_workload_exit_precedence(
    tmp_path, monkeypatch, capsys, workload_status, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, document, _landing = _isolated_runtime(tmp_path)

    def run(argv, **kwargs):
        stdout = json.dumps(document) if argv[1] == "inspect" else ""
        returncode = workload_status if argv[1] == "exec" else 0
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    monkeypatch.setattr("libresbx.cli.load_runtime_generation", lambda *a, **k: state)
    monkeypatch.setattr(
        "libresbx.cli.synchronize_generation",
        lambda *a, **k: (_ for _ in ()).throw(GitWorkspaceError("sync broke")),
    )

    result = main(
        ["exec", "box", "false"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == expected
    error = capsys.readouterr().err
    assert "sync broke" in error
    assert (
        "Isolated snapshot: unchanged; remove it and relaunch to refresh from host."
        in error
    )
    assert ("also failed after workload failure" in error) is (workload_status != 0)


@pytest.mark.parametrize(
    ("workload_status", "sync_fails", "expected"),
    [(0, False, 0), (0, True, 1), (19, True, 19)],
)
@pytest.mark.parametrize("verbose", [False, True])
def test_managed_run_post_sync_obeys_the_same_exit_precedence(
    tmp_path, monkeypatch, capsys, workload_status, sync_fails, expected, verbose
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, _document, _landing = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64)

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            return CommandOutcome(exit_code=workload_status)

        def close(self):
            pass

    def hooks(_plan, _policy, _layout, *, active):
        active.append(state)
        return None

    def synchronize(*args, **kwargs):
        if sync_fails:
            raise GitWorkspaceError("run sync broke")
        return SyncResult(False, (), None, False)

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.setattr("libresbx.cli.synchronize_generation", synchronize)
    monkeypatch.chdir(tmp_path)

    result = main(
        (["--verbose"] if verbose else []) + ["true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    )

    assert result == expected
    captured = capsys.readouterr()
    if sync_fails:
        assert "run sync broke" in captured.err
        assert ("also failed after workload failure" in captured.err) is (
            workload_status != 0
        )
    else:
        assert captured.out == ""
        assert ("Isolated snapshot:" in captured.err) is verbose
        assert "no landing repository retained" not in captured.err


@pytest.mark.parametrize("configured_at", ["global", "project", "cli"])
def test_managed_run_autostops_only_when_enabled(
    tmp_path, monkeypatch, configured_at
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64)
    events = []

    class Session:
        notices = ()

        def __init__(self, *args, **kwargs):
            pass

        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=0)

        def close(self):
            events.append("close")

        def stop(self):
            events.append("stop")

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))
    path = store.global_path if configured_at == "global" else store.path
    if configured_at != "cli":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("autostop\n")
    argv = ["--autostop", "true"] if configured_at == "cli" else ["true"]

    assert main(
        argv,
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0
    assert events == ["execute", "close", "stop"]


def test_managed_run_keeps_running_by_default(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64)
    events = []

    class Session:
        notices = ()
        def __init__(self, *args, **kwargs): pass
        def execute(self): return CommandOutcome(exit_code=0)
        def close(self): events.append("close")
        def stop(self): events.append("stop")

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0
    assert events == ["close"]


@pytest.mark.parametrize("configured_at", ["global", "project"])
def test_keepalive_overrides_configured_autostop(
    tmp_path, monkeypatch, configured_at
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    policy = SimpleNamespace(isolated=False, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64)
    events = []

    class Session:
        notices = ()
        def __init__(self, *args, **kwargs): pass
        def execute(self): return CommandOutcome(exit_code=0)
        def close(self): events.append("close")
        def stop(self): events.append("stop")

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.chdir(tmp_path)
    store = ConfigStore(str(tmp_path), home=str(home))
    path = store.global_path if configured_at == "global" else store.path
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("autostop\n")

    assert main(
        ["--keepalive", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == 0
    assert events == ["close"]


@pytest.mark.parametrize(
    ("workload_status", "sync_fails", "stop_fails", "expected"),
    [
        (0, False, False, 0),
        (0, False, True, 1),
        (0, True, False, 1),
        (0, True, True, 1),
        (17, False, False, 17),
        (17, False, True, 1),
        (17, True, False, 17),
        (17, True, True, 1),
    ],
)
def test_autostop_runs_after_sync_with_deterministic_failure_precedence(
    tmp_path, monkeypatch, capsys, workload_status, sync_fails, stop_fails, expected
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    state, _document, _landing = _isolated_runtime(tmp_path)
    policy = SimpleNamespace(isolated=True, masks=(), warning=None)
    plan = SimpleNamespace(sandbox_name="box", identity="a" * 64)
    events = []

    class Session:
        notices = ()
        def __init__(self, *args, **kwargs): pass
        def execute(self):
            events.append("execute")
            return CommandOutcome(exit_code=workload_status)
        def close(self): events.append("close")
        def stop(self):
            events.append("stop")
            if stop_fails:
                from libresbx.errors import InfrastructureFailure
                raise InfrastructureFailure("stop broke")

    def hooks(_plan, _policy, _layout, *, active):
        active.append(state)
        return None

    def synchronize(*args, **kwargs):
        events.append("sync")
        if sync_fails:
            raise GitWorkspaceError("sync broke")
        return SyncResult(False, (), None, False)

    monkeypatch.setattr("libresbx.cli.plan_workspace", lambda *a, **k: policy)
    monkeypatch.setattr("libresbx.cli.MicrosandboxPlan.build", lambda *a, **k: plan)
    monkeypatch.setattr(
        "libresbx.cli.select_microsandbox_plan", lambda value, **kwargs: (value, False)
    )
    monkeypatch.setattr("libresbx.cli.MicrosandboxSession", Session)
    monkeypatch.setattr("libresbx.cli._isolated_workspace_hooks", hooks)
    monkeypatch.setattr("libresbx.cli.synchronize_generation", synchronize)
    monkeypatch.chdir(tmp_path)

    assert main(
        ["--autostop", "true"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(subprocess.run),
    ) == expected
    assert events == ["execute", "close", "sync", "stop"]
    error = capsys.readouterr().err
    if stop_fails:
        assert "stop broke" in error
    else:
        assert "stop broke" not in error
    if sync_fails:
        assert "sync broke" in error
    else:
        assert "sync broke" not in error
    if stop_fails and workload_status:
        assert f"status {workload_status}" in error
    else:
        assert f"status {workload_status}" not in error


@pytest.mark.parametrize(
    ("guest_failure", "diagnostic"),
    [
        ("missing-git", "probe guest Git object format failed: git not found"),
        (
            "missing-upload-pack",
            "probe guest git-upload-pack failed: git-upload-pack not found",
        ),
        (
            "nonexecutable-upload-pack",
            "probe guest git-upload-pack failed: git-upload-pack is not executable",
        ),
        (
            "object-format",
            "guest Git object format does not match the immutable seed",
        ),
    ],
)
def test_new_isolated_sandbox_rejects_incompatible_guest_git_and_cleans_up(
    tmp_path, monkeypatch, capsys, guest_failure, diagnostic
):
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(("git", "init", "-q", "-b", "main", str(project)), check=True)
    (project / "tracked").write_text("seed\n")
    subprocess.run(("git", "-C", str(project), "add", "tracked"), check=True)
    subprocess.run(
        (
            "git",
            "-C",
            str(project),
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
    policy = real_plan_workspace(str(project))
    assert policy.repository is not None

    home = tmp_path / "home"
    local = home / ".local"
    (local / "bin").mkdir(parents=True)
    home.chmod(0o700)
    local.chmod(0o700)
    _executable(local / "bin" / "msb")
    state_home = tmp_path / "state"
    state_home.mkdir(mode=0o700)

    present = False
    sandbox_name = ""
    labels = {}
    workload_calls = []
    removal_calls = []

    def run(argv, **kwargs):
        nonlocal present, sandbox_name, labels
        argv = tuple(argv)
        operation = argv[1]
        if operation == "list":
            records = [{"name": sandbox_name}] if present else []
            return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")
        if operation == "create":
            present = True
            sandbox_name = argv[argv.index("--name") + 1]
            labels = {
                value.split("=", 1)[0]: value.split("=", 1)[1]
                for index, value in enumerate(argv)
                if index > 0 and argv[index - 1] == "--label"
            }
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "inspect":
            document = {
                "status": "Running",
                "active_config": {"labels": labels},
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
        if operation == "exec":
            command = argv[argv.index("--") + 1 :]
            if command == ("/bin/sh", "-c", "id -u; id -g"):
                return subprocess.CompletedProcess(argv, 0, "1000\n1000\n", "")
            if command and command[0] == "chown":
                return subprocess.CompletedProcess(argv, 0, "", "")
            if "--show-object-format=storage" in command:
                if guest_failure == "missing-git":
                    return subprocess.CompletedProcess(argv, 127, "", "git not found\n")
                guest_format = (
                    "sha256"
                    if guest_failure == "object-format"
                    else policy.repository.object_format
                )
                return subprocess.CompletedProcess(argv, 0, guest_format + "\n", "")
            if command[:2] == ("/usr/bin/test", "-x"):
                if guest_failure == "missing-upload-pack":
                    return subprocess.CompletedProcess(
                        argv, 1, "", "git-upload-pack not found\n"
                    )
                if guest_failure == "nonexecutable-upload-pack":
                    return subprocess.CompletedProcess(
                        argv, 1, "", "git-upload-pack is not executable\n"
                    )
                return subprocess.CompletedProcess(argv, 0, "", "")
            workload_calls.append(command)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if operation == "rm":
            present = False
            removal_calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"unexpected provider call: {argv}")

    monkeypatch.chdir(project)
    result = main(
        ["/bin/true"],
        environment={
            "HOME": str(home),
            "XDG_STATE_HOME": str(state_home),
            "PATH": "/usr/bin:/bin",
        },
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert workload_calls == []
    assert len(removal_calls) == 1
    assert not present
    active_root = state_home / "libresbx" / "sandboxes"
    assert not active_root.exists() or not any(active_root.iterdir())
    error = capsys.readouterr().err
    assert "Isolated Git copy validation failed" in error
    assert diagnostic in error
    assert "Use --no-git-isolation only after reviewing the risk" in error


def test_compatibility_version_preserves_nonzero_provider_exit(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 37, "", "")

    result = main(
        ["version"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    )

    assert result == 37
    assert calls == [
        (
            (str(binary), "--version"),
            {"env": {"HOME": str(home)}, "check": False},
        )
    ]


def test_exec_payload_ending_in_version_still_requires_supported_microsandbox(
    tmp_path, capsys
):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "microsandbox 0.5.2\n", "")

    result = main(
        ["exec", "box", "--", "tool", "--version"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(run=run),
    )

    assert result == 1
    assert [call[0] for call in calls] == [(str(binary), "--version")]
    assert "0.5.2 is too old" in capsys.readouterr().err


def test_ls_name_selector_filters_json_inventory(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    records = [{"name": "sbx-alpha-1"}, {"name": "sbx-beta-2"}]

    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    result = main(
        ["ls", "alpha", "--json"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert json.loads(capsys.readouterr().out) == [records[0]]


def test_ls_name_selector_preserves_native_colored_table(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    records = [{"name": "sbx-alpha-1"}, {"name": "sbx-beta-2"}]
    native = (
        "\x1b[36;1mNAME          IMAGE    STATUS\x1b[0m\n"
        "sbx-alpha-1   node     \x1b[32;1mrunning\x1b[0m\n"
        "sbx-beta-2    node     \x1b[2mstopped\x1b[0m\n"
    )

    def run(argv, **kwargs):
        stdout = json.dumps(records) if "--format" in argv else native
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["ls", "alpha"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    output = capsys.readouterr().out
    assert result == 0
    assert "\x1b[36;1mNAME" in output
    assert "\x1b[32;1mrunning" in output
    assert "sbx-alpha-1" in output
    assert "sbx-beta-2" not in output


def test_ls_directory_selector_uses_native_label_filter(tmp_path, capsys):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "native output\n", "")

    result = main(
        ["ls", str(project)],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls == [
        (
            (
                str(binary),
                "list",
                "--label",
                "sbx.managed=true",
                "--label",
                f"sbx.host-cwd={project}",
            ),
            {"env": {"HOME": str(home)}, "check": False},
        )
    ]


def test_ls_without_selector_uses_current_directory_label(
    tmp_path, monkeypatch, capsys
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "native output\n", "")

    monkeypatch.chdir(project)
    result = main(
        ["ls"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls == [
        (
            (
                str(binary),
                "list",
                "--label",
                "sbx.managed=true",
                "--label",
                f"sbx.host-cwd={project}",
            ),
            {"env": {"HOME": str(home)}, "check": False},
        )
    ]


def test_ls_root_selector_lists_all_sandboxes(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "native output\n", "")

    result = main(
        ["ls", "/"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls == [
        ((str(binary), "list"), {"env": {"HOME": str(home)}, "check": False})
    ]


def test_directory_selector_stops_every_sandbox_launched_there(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    records = [{"name": "one"}, {"name": "two"}, {"name": "other"}]
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps(records)
        elif argv[1] == "inspect":
            cwd = str(project) if argv[-1] != "other" else str(tmp_path)
            stdout = json.dumps(
                {
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.workspace-mode": "live-non-git",
                            "sbx.identity": "a" * 64,
                            "sbx.cwd": cwd,
                            "sbx.host-cwd": cwd,
                        }
                    }
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(tmp_path)
    result = main(
        ["stop", "./project"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "one", "two")


def test_stop_without_selector_stops_current_directory_sandboxes(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": "here"}, {"name": "elsewhere"}])
        elif argv[1] == "inspect":
            cwd = str(project) if argv[-1] == "here" else str(tmp_path)
            stdout = json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.workspace-mode": "live-non-git",
                            "sbx.identity": "a" * 64,
                            "sbx.cwd": cwd,
                            "sbx.host-cwd": cwd,
                        }
                    },
                }
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.chdir(project)
    result = main(
        ["stop"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "stop", "here")


def test_rm_rejects_ambiguous_name_without_force(tmp_path, capsys):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        records = [{"name": "dev-one"}, {"name": "dev-two"}]
        return subprocess.CompletedProcess(argv, 0, json.dumps(records), "")

    result = main(
        ["rm", "dev"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 1
    assert all(call[1] != "rm" for call in calls)
    assert "use --force" in capsys.readouterr().err


def test_rm_force_root_selector_removes_all_sandboxes(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    binary = _executable(home / ".local" / "bin" / "msb")
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            stdout = json.dumps([{"name": "one"}, {"name": "two"}])
        elif argv[1] == "inspect":
            stdout = json.dumps(
                {"status": "Stopped", "active_config": {"labels": {}}}
            )
        else:
            stdout = ""
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    result = main(
        ["rm", "--force", "/"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    assert calls[-1] == (str(binary), "rm", "--force", "one", "two")


def test_compatibility_missing_rm_selector_never_discovers_or_calls_provider(
    tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        ["rm"],
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    assert "requires a SELECTOR" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--detach", "codex"],
        ["ls", "--all"],
        ["exec", "--detach", "box", "true"],
        ["exec", "--privileged", "box", "true"],
        ["exec", "--env-file", "vars.env", "box", "true"],
        ["exec", "-itx", "box", "true"],
        ["stop", "--all"],
        ["rm", "--all", "--force"],
        ["cp", "--follow-link", "local", "box:/x"],
    ],
)
def test_unsupported_compatibility_options_never_reach_provider(
    argv, tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        argv,
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    error = capsys.readouterr().err
    assert "translation-only" in error
    assert "supported syntax:" in error


@pytest.mark.parametrize(
    "environment_value",
    ["BAD-NAME=value", "=value", "BAD-NAME", "1BAD"],
)
def test_malformed_exec_environment_names_never_reach_provider(
    environment_value, tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        ["exec", "--env", environment_value, "box", "true"],
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    assert "invalid exec environment name" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["-D", "diagnose", "--help"],
        ["--debug", "diagnose", "-h"],
        ["-D", "help", "diagnose"],
        ["-D", "-D", "diagnose"],
        ["diagnose", "--debug"],
        ["diagnose", "extra"],
    ],
)
def test_closed_diagnose_grammar_rejects_before_provider(
    argv, tmp_path, monkeypatch, capsys
):
    called = []
    monkeypatch.setattr(
        "libresbx.cli.discover_microsandbox",
        lambda **_kwargs: called.append("discover"),
    )

    result = main(
        argv,
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda *_args, **_kwargs: called.append("run")
        ),
    )

    assert result == 1
    assert called == []
    assert capsys.readouterr().err


def test_run_workspace_drives_kvm_template_projection_identity_and_session(
    tmp_path, monkeypatch
):
    outer = tmp_path / "outer"
    project = outer / "project"
    home = tmp_path / "home-kvm"
    (home / ".local" / "bin").mkdir(parents=True)
    home.chmod(0o700)
    (home / ".local").chmod(0o700)
    binary = _executable(home / ".local" / "bin" / "msb")
    outer.mkdir()
    _preview_live_policy(monkeypatch)
    project.mkdir()
    asset = project / "asset"
    asset.write_text("workspace asset")
    (project / "environment").write_text(
        f'COPY "{asset}" /opt/workspace-asset\n'
        'ENV WORKSPACE_TEMPLATE=enabled\n'
    )
    store = ConfigStore(str(project), home=str(home))
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "memory 2G\n"
        "template ./environment\n"
    )
    calls = []

    def run(argv, **kwargs):
        argv = tuple(argv)
        calls.append(argv)
        if argv[1] == "list":
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.chdir(outer)
    result = main(
        ["run", "codex", "./project", "--", "prompt"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=_microsandbox_dependencies(run),
    )

    assert result == 0
    create = next(argv for argv in calls if argv[1] == "create")
    sandbox_name = create[create.index("--name") + 1]
    assert sandbox_name.startswith("sbx-project-")
    assert create[create.index("--memory") + 1] == "2G"
    assert create[create.index("--mount-dir") + 1] == f"{project}:{project}"
    assert create[create.index("--copy-file") + 1] == (
        f"{project / 'asset'}:/opt/workspace-asset"
    )
    execute = calls[-1]
    assert execute[0] == str(binary)
    assert sandbox_name in execute
    assert execute[execute.index("--workdir") + 1] == str(project)
    assert "WORKSPACE_TEMPLATE=enabled" in execute
    assert execute[-2:] == ("codex", "prompt")
    assert "./project" not in execute


def test_provider_signal_is_replayed(monkeypatch, tmp_path):
    home = tmp_path / "provider-home"
    (home / ".local" / "bin").mkdir(parents=True)
    _executable(home / ".local" / "bin" / "msb")
    calls = []
    monkeypatch.setattr("libresbx.cli.signal.signal", lambda *args: calls.append(args))
    monkeypatch.setattr("libresbx.cli.os.kill", lambda *args: calls.append(args))

    result = main(
        ["version"],
        environment={"HOME": str(home)},
        microsandbox_dependencies=MicrosandboxDependencies(
            run=lambda argv, **_kwargs: subprocess.CompletedProcess(argv, -15, "", "")
        ),
    )

    assert calls[0][0] == 15
    assert calls[1] == (os.getpid(), 15)
    assert result == 143
