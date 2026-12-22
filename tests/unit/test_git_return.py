"""Git workspace policy and private-state contracts."""

import errno
import io
import json
import os
import select
import stat
import subprocess
import sys
import threading
import time
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

import libresbx.git_return as git_return
from libresbx.git_return import (
    GENERATION_LABEL,
    CWD_LABEL,
    DirtyState,
    DirectSyncResult,
    DirectSyncRef,
    HOST_CWD_LABEL,
    IDENTITY_LABEL,
    MANAGED_LABEL,
    WORKSPACE_MODE_LABEL,
    GitDependencies,
    GitWorkspaceError,
    GitSyncFailure,
    GitSeedMode,
    GuestStatusDependencies,
    GuestSyncOperations,
    GuestGitTransport,
    InboundSyncRef,
    MaskKind,
    RemoteTrackingPrefix,
    SeedHead,
    StateLayout,
    SessionHostContext,
    SyncLimits,
    SyncDependencies,
    WorkspaceMode,
    acquire_removal_admission,
    acquire_workload_exclusive,
    acquire_workload_lease,
    allocate_remote_tracking_prefix,
    create_generation,
    count_active_workloads,
    direct_sync_guest_heads,
    discover_remote_tracking_prefixes,
    discard_generation,
    discard_session_host_context,
    discard_session_host_contexts,
    discard_session_start_intent,
    discover_repository,
    guest_worktree_is_clean,
    initialize_state_layout,
    generation_sync_lock,
    load_generation,
    load_runtime_generation,
    load_session_host_context,
    list_session_host_contexts,
    load_sync_baseline_digest,
    plan_workspace,
    recover_stale_generation,
    removal_is_pending,
    session_context_catalog_is_nonempty,
    remote_ext_url,
    run_byte_proxy,
    source_repository_lock,
    probe_sandbox_dirty,
    synchronize_generation,
    synchronize_host_heads_locked,
    store_session_host_context,
    store_session_start_intent,
    try_acquire_workload_exclusive,
    update_session_host_context,
    validate_guest_repository_copy,
)


def _git(path, *arguments):
    return subprocess.run(
        ("git", "-C", str(path), *arguments),
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    ).stdout.strip()


def _repository(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Test User")
    _git(root, "config", "user.email", "test@example.invalid")
    (root / "tracked").write_text("seed\n")
    _git(root, "add", "tracked")
    _git(root, "commit", "-qm", "seed")
    return root


@pytest.mark.parametrize(
    ("status", "clean"),
    (
        (b"", True),
        (b" M tracked\0", False),
        (b"M  staged\0", False),
        (b"?? untracked\0", False),
    ),
)
def test_guest_worktree_cleanliness_uses_porcelain_status(status, clean):
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, status, b"")

    transport = GuestGitTransport(
        "/usr/bin/msb",
        "box",
        "/workspace/project",
        home="/host/home",
        msb_home="/host/msb",
    )

    assert guest_worktree_is_clean(
        transport,
        dependencies=GuestStatusDependencies(run),
    ) is clean
    argv, kwargs = calls[0]
    assert argv[:5] == (
        "/usr/bin/msb",
        "exec",
        "--no-tty",
        "--quiet",
        "box",
    )
    assert argv[-5:] == (
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    assert kwargs["env"]["MSB_HOME"] == "/host/msb"
    assert kwargs["text"] is False


def test_guest_worktree_cleanliness_fails_closed_on_status_error():
    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, b"", b"hostile guest diagnostic")

    with pytest.raises(GitSyncFailure, match=r"failed \(transport\)"):
        guest_worktree_is_clean(
            GuestGitTransport("/usr/bin/msb", "box", "/workspace"),
            dependencies=GuestStatusDependencies(run),
        )


def test_remote_tracking_prefix_common_case_uses_sbx(tmp_path):
    root = _repository(tmp_path)

    prefix = allocate_remote_tracking_prefix(str(root), "a" * 64)

    assert prefix == RemoteTrackingPrefix("sbx")
    assert prefix.namespace == "refs/remotes/sbx"
    assert discover_remote_tracking_prefixes(str(root)) == frozenset()


def test_remote_tracking_prefix_accounts_for_configured_remote_names(tmp_path):
    root = _repository(tmp_path)
    _git(root, "remote", "add", "sbx", "https://example.invalid/repository.git")

    prefix = allocate_remote_tracking_prefix(str(root), "a" * 64)

    assert prefix.value == "sbx-a"
    assert "sbx" in discover_remote_tracking_prefixes(str(root))


def test_remote_tracking_prefix_accounts_for_existing_namespace_refs(tmp_path):
    root = _repository(tmp_path)
    head = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", "refs/remotes/sbx/topic", head)

    prefix = allocate_remote_tracking_prefix(str(root), "b" * 64)

    assert prefix.value == "sbx-b"
    assert "sbx" in discover_remote_tracking_prefixes(str(root))


@pytest.mark.parametrize(
    ("source", "destination", "occupied"),
    [
        ("refs/heads/*", "refs/remotes/sbx/*", "sbx"),
        ("refs/heads/main", "refs/remotes/sbx/main", "sbx"),
        ("refs/heads/*", "refs/remotes/s*x", "s*x"),
    ],
)
def test_remote_tracking_prefix_accounts_for_wildcard_and_exact_fetch_destinations(
    tmp_path, source, destination, occupied
):
    root = _repository(tmp_path)
    _git(
        root,
        "config",
        "remote.upstream.fetch",
        f"+{source}:{destination}",
    )

    prefix = allocate_remote_tracking_prefix(str(root), "c" * 64)

    assert prefix.value == "sbx-c"
    assert occupied in discover_remote_tracking_prefixes(str(root))


def test_remote_tracking_prefix_uses_shortest_unique_identity_fragment(tmp_path):
    root = _repository(tmp_path)
    for name in ("sbx", "sbx-a", "sbx-aa"):
        _git(
            root,
            "config",
            "--add",
            "remote.reserved.fetch",
            f"+refs/heads/main:refs/remotes/{name}/main",
        )

    prefix = allocate_remote_tracking_prefix(str(root), "aab" + "c" * 61)

    assert prefix.value == "sbx-aab"


def test_remote_tracking_prefix_rejects_invalid_identity(tmp_path):
    root = _repository(tmp_path)

    with pytest.raises(GitWorkspaceError, match="lowercase hexadecimal"):
        allocate_remote_tracking_prefix(str(root), "A" * 64)
    with pytest.raises(GitWorkspaceError, match="prefix is invalid"):
        RemoteTrackingPrefix("../sbx")


def test_remote_tracking_prefix_full_namespace_exhaustion_is_deterministic(tmp_path):
    root = _repository(tmp_path)
    identity = "d" * 64
    for name in ("sbx", *(f"sbx-{identity[:length]}" for length in range(1, 65))):
        _git(
            root,
            "config",
            "--add",
            "remote.reserved.fetch",
            f"+refs/heads/main:refs/remotes/{name}/main",
        )

    with pytest.raises(
        GitWorkspaceError,
        match="all identity-derived host remote-tracking prefixes are occupied",
    ):
        allocate_remote_tracking_prefix(str(root), identity)


def test_direct_sync_uses_generated_proxy_and_exact_fetch_contract(
    monkeypatch, capsys
):
    import libresbx.git_return as git_return

    prefix = RemoteTrackingPrefix("sbx-a")
    old = "1" * 40
    new = "2" * 40
    snapshots = iter(
        (
            {
                b"refs/remotes/sbx-a/main": old,
                b"refs/remotes/sbx-a/old": old,
            },
                {
                    b"refs/remotes/sbx-a/created": new,
                    b"refs/remotes/sbx-a/main": new,
                },
                {
                    b"refs/remotes/sbx-a/created": new,
                    b"refs/remotes/sbx-a/main": new,
                },
                {
                    b"refs/remotes/sbx-a/created": new,
                    b"refs/remotes/sbx-a/main": new,
            },
        )
    )
    monkeypatch.setattr(
        git_return,
        "_read_direct_sync_refs",
        lambda source_root, active_prefix, limits: next(snapshots),
    )
    pruned = []
    monkeypatch.setattr(
        git_return,
        "_prune_host_contained_direct_sync_refs",
        lambda deps, source_root, active_prefix, refs, limits: None,
    )
    monkeypatch.setattr(
        git_return,
        "_prune_merged_direct_sync_refs",
        lambda deps, source_root, active_prefix, refs, limits: pruned.append(
            (source_root, active_prefix, refs)
        ),
    )
    commands = []

    def run(argv, **kwargs):
        commands.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    transport = GuestGitTransport(
        "/usr/bin/msb",
        "sbx-test",
        "/workspace/project",
        python_executable=sys.executable,
    )
    result = direct_sync_guest_heads(
        "/host/project",
        prefix,
        transport,
        dependencies=git_return.SyncDependencies(run),
    )

    assert result.prefix == prefix
    assert result.updated == (
        DirectSyncRef(b"refs/remotes/sbx-a/created", None, new),
        DirectSyncRef(b"refs/remotes/sbx-a/main", old, new),
    )
    assert result.removed == (
        DirectSyncRef(b"refs/remotes/sbx-a/old", old, None),
    )
    assert result.fetched_digest == git_return._canonical_ref_digest(
        {
            b"refs/remotes/sbx-a/created": new,
            b"refs/remotes/sbx-a/main": new,
        }
    )
    assert pruned == [
        (
            "/host/project",
            prefix,
            {
                b"refs/remotes/sbx-a/created": new,
                b"refs/remotes/sbx-a/main": new,
            },
        )
    ]
    assert commands == [
        (
            (
                "git",
                "-C",
                "/host/project",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "protocol.ext.allow=always",
                "-c",
                "fetch.fsckObjects=true",
                "-c",
                "transfer.fsckObjects=true",
                "fetch",
                "--no-write-fetch-head",
                "--no-prune-tags",
                "--no-write-commit-graph",
                "--no-auto-maintenance",
                "--no-tags",
                "--no-recurse-submodules",
                "--atomic",
                "--prune",
                "--",
                remote_ext_url(transport),
                "+refs/heads/*:refs/remotes/sbx-a/*",
            ),
            {
                "env": git_return._sanitized_git_environment(transport),
                "check": False,
                "capture_output": True,
                "text": True,
                "timeout": SyncLimits().wall_seconds,
            },
        )
    ]
    assert capsys.readouterr() == ("", "")


def test_direct_sync_digest_captures_post_fetch_mapping_before_prune_aba(
    monkeypatch,
):
    import libresbx.git_return as git_return

    prefix = RemoteTrackingPrefix("sbx")
    before = {b"refs/remotes/sbx/main": "a" * 40}
    fetched = {
        b"refs/remotes/sbx/main": "b" * 40,
        b"refs/remotes/sbx/topic": "c" * 40,
    }
    snapshots = iter((before, fetched, before, before))
    monkeypatch.setattr(
        git_return,
        "_read_direct_sync_refs",
        lambda *_args: next(snapshots),
    )
    monkeypatch.setattr(
        git_return,
        "_prune_host_contained_direct_sync_refs",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        git_return,
        "_prune_merged_direct_sync_refs",
        lambda *_args: None,
    )
    result = direct_sync_guest_heads(
        "/host/project",
        prefix,
        GuestGitTransport("/usr/bin/msb", "box", "/workspace"),
        dependencies=SyncDependencies(
            run=lambda argv, **_kwargs: subprocess.CompletedProcess(argv, 0, "", "")
        ),
    )

    assert result.changed is False
    assert result.fetched_digest == git_return._canonical_ref_digest(fetched)
    assert result.fetched_digest != git_return._canonical_ref_digest(before)


def test_direct_sync_rejects_unallocated_prefix_before_git_io(monkeypatch):
    import libresbx.git_return as git_return

    monkeypatch.setattr(
        git_return,
        "_read_direct_sync_refs",
        lambda *args: pytest.fail("Git I/O must not run"),
    )

    with pytest.raises(GitWorkspaceError, match="was not allocated"):
        direct_sync_guest_heads(
            "/host/project",
            "sbx",  # type: ignore[arg-type]
            GuestGitTransport("/usr/bin/msb", "sbx-test", "/workspace/project"),
        )


def _inbound_state_and_guest(tmp_path):
    root = _repository(tmp_path)
    _git(root, "branch", "-M", "main")
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="a" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-07-26T00:00:00Z",
    )
    guest = tmp_path / "guest"
    subprocess.run(
        ("git", "clone", "-q", str(root), str(guest)),
        check=True,
        capture_output=True,
    )
    copied = []

    def copy_bundle(host_path, guest_path):
        shutil.copyfile(host_path, guest_path)
        copied.append(guest_path)

    def execute(_guest_root, command):
        completed = subprocess.run(
            command,
            cwd=guest,
            check=False,
            capture_output=True,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(guest),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
            },
        )
        if completed.returncode:
            raise GitSyncFailure("transport")
        return completed.stdout

    def remove_temporary(path):
        os.unlink(path)

    return (
        root,
        state,
        guest,
        copied,
        GuestSyncOperations(copy_bundle, execute, remove_temporary),
    )


def test_inbound_host_heads_create_force_prune_and_preserve_checkout(tmp_path):
    root, state, guest, copied, operations = _inbound_state_and_guest(tmp_path)
    original_head = _git(guest, "rev-parse", "HEAD")
    _git(guest, "remote", "add", "host", "https://example.invalid/kept.git")
    config_before = (guest / ".git" / "config").read_bytes()
    (guest / "tracked").write_text("dirty guest\n")
    (guest / "untracked").write_text("untracked guest\n")
    _git(guest, "update-ref", "refs/heads/guest-only", original_head)
    _git(guest, "update-ref", "refs/remotes/other/kept", original_head)

    _git(root, "branch", "topic")
    with generation_sync_lock(state):
        result = synchronize_host_heads_locked(state, operations)

    first_main = _git(guest, "rev-parse", "refs/remotes/host/main")
    assert first_main == _git(root, "rev-parse", "refs/heads/main")
    assert _git(guest, "rev-parse", "refs/remotes/host/topic") == first_main
    assert result.guest_cleanup_failed is False
    assert result.changed is True
    assert result.updated == (
        InboundSyncRef("main", None, first_main),
        InboundSyncRef("topic", None, first_main),
    )
    assert result.removed == ()
    assert copied and all(not os.path.exists(path) for path in copied)

    tree = _git(root, "rev-parse", "HEAD^{tree}")
    rewritten = subprocess.run(
        ("git", "-C", str(root), "commit-tree", tree, "-m", "unrelated host rewrite"),
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    ).stdout.strip()
    _git(root, "update-ref", "refs/heads/main", rewritten)
    assert subprocess.run(
        ("git", "-C", str(root), "merge-base", "--is-ancestor", first_main, rewritten),
        check=False,
        capture_output=True,
    ).returncode == 1
    _git(root, "branch", "-D", "topic")
    _git(guest, "update-ref", "refs/remotes/host/guest-created", original_head)

    with generation_sync_lock(state):
        result = synchronize_host_heads_locked(state, operations)

    assert result.changed is True
    assert result.updated == (InboundSyncRef("main", first_main, rewritten),)
    assert result.removed == (
        InboundSyncRef("guest-created", original_head, None),
        InboundSyncRef("topic", first_main, None),
    )
    assert _git(guest, "rev-parse", "refs/remotes/host/main") == rewritten
    assert _git(
        guest,
        "for-each-ref",
        "--format=%(refname)",
        "refs/remotes/host",
    ) == "refs/remotes/host/main"
    assert _git(guest, "rev-parse", "HEAD") == original_head
    assert _git(guest, "rev-parse", "refs/heads/guest-only") == original_head
    assert _git(guest, "rev-parse", "refs/remotes/other/kept") == original_head
    assert _git(guest, "status", "--short") == "M tracked\n?? untracked"
    assert (guest / ".git" / "config").read_bytes() == config_before

    with generation_sync_lock(state):
        result = synchronize_host_heads_locked(state, operations)

    assert result.changed is False
    assert result.updated == ()
    assert result.removed == ()


def test_zero_host_heads_skips_bundle_and_atomically_deletes_reserved_refs(
    tmp_path,
):
    root, state, guest, copied, operations = _inbound_state_and_guest(tmp_path)
    oid = _git(root, "rev-parse", "HEAD")
    _git(root, "update-ref", "-d", "refs/heads/main")
    _git(guest, "update-ref", "refs/remotes/host/old", oid)
    _git(guest, "update-ref", "refs/remotes/other/kept", oid)
    config_before = (guest / ".git" / "config").read_bytes()

    with generation_sync_lock(state):
        synchronize_host_heads_locked(
            state,
            operations,
            dependencies=SyncDependencies(
                run=subprocess.run,
                make_temporary=lambda _directory: pytest.fail(
                    "zero host heads must not create a bundle"
                ),
            ),
        )

    assert copied == []
    assert (
        _git(
            guest,
            "for-each-ref",
            "--format=%(refname)",
            "refs/remotes/host",
        )
        == ""
    )
    assert _git(guest, "rev-parse", "refs/remotes/other/kept") == oid
    assert (guest / ".git" / "config").read_bytes() == config_before


@pytest.mark.parametrize("zero_host_heads", [False, True])
def test_inbound_never_dereferences_reserved_symrefs_into_guest_branches(
    tmp_path,
    zero_host_heads,
):
    root, state, guest, _copied, operations = _inbound_state_and_guest(tmp_path)
    guest_head = _git(guest, "rev-parse", "HEAD")
    _git(guest, "update-ref", "refs/heads/guest-only", guest_head)
    target = "main" if not zero_host_heads else "stale"
    _git(
        guest,
        "symbolic-ref",
        f"refs/remotes/host/{target}",
        "refs/heads/guest-only",
    )
    if zero_host_heads:
        _git(root, "update-ref", "-d", "refs/heads/main")

    with generation_sync_lock(state):
        synchronize_host_heads_locked(state, operations)

    assert _git(guest, "rev-parse", "refs/heads/guest-only") == guest_head
    if zero_host_heads:
        assert subprocess.run(
            (
                "git",
                "-C",
                str(guest),
                "symbolic-ref",
                "--quiet",
                "refs/remotes/host/stale",
            ),
            check=False,
            capture_output=True,
        ).returncode == 1
    else:
        assert _git(guest, "rev-parse", "refs/remotes/host/main") == _git(
            root, "rev-parse", "refs/heads/main"
        )
        assert subprocess.run(
            (
                "git",
                "-C",
                str(guest),
                "symbolic-ref",
                "--quiet",
                "refs/remotes/host/main",
            ),
            check=False,
            capture_output=True,
        ).returncode == 1


@pytest.mark.parametrize("zero_host_heads", [False, True])
def test_inbound_ref_transaction_disables_reference_transaction_hook(
    tmp_path,
    zero_host_heads,
):
    root, state, guest, _copied, operations = _inbound_state_and_guest(tmp_path)
    marker = guest / "hook-ran"
    if zero_host_heads:
        oid = _git(root, "rev-parse", "HEAD")
        _git(root, "update-ref", "-d", "refs/heads/main")
        _git(guest, "update-ref", "refs/remotes/host/stale", oid)
    hook = guest / ".git" / "hooks" / "reference-transaction"
    hook.write_text(f"#!/bin/sh\nprintf ran >{marker}\nexit 1\n")
    hook.chmod(0o755)

    with generation_sync_lock(state):
        synchronize_host_heads_locked(state, operations)

    assert not marker.exists()


@pytest.mark.parametrize("zero_host_heads", [False, True])
def test_inbound_ref_lock_failure_leaves_entire_reserved_namespace_unchanged(
    tmp_path,
    zero_host_heads,
):
    root, state, guest, _copied, operations = _inbound_state_and_guest(tmp_path)
    old = _git(guest, "rev-parse", "HEAD")
    _git(guest, "update-ref", "refs/remotes/host/main", old)
    _git(guest, "update-ref", "refs/remotes/host/stale", old)
    if zero_host_heads:
        _git(root, "update-ref", "-d", "refs/heads/main")
    else:
        (root / "tracked").write_text("new host\n")
        _git(root, "add", "tracked")
        _git(root, "commit", "-qm", "new host")
    lock = guest / ".git" / "refs" / "remotes" / "host" / "main.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("held")

    with generation_sync_lock(state), pytest.raises(GitSyncFailure):
        synchronize_host_heads_locked(state, operations)

    assert _git(guest, "rev-parse", "refs/remotes/host/main") == old
    assert _git(guest, "rev-parse", "refs/remotes/host/stale") == old


def test_inbound_imports_objects_before_one_no_deref_ref_transaction(tmp_path):
    root, state, _guest, _copied, operations = _inbound_state_and_guest(tmp_path)
    commands = []

    def execute(guest_root, command):
        commands.append(tuple(command))
        return operations.execute(guest_root, command)

    with generation_sync_lock(state):
        synchronize_host_heads_locked(
            state,
            GuestSyncOperations(
                operations.copy_bundle,
                execute,
                operations.remove_temporary,
            ),
        )

    assert len(commands) == 1
    script = commands[0][2]
    assert "bundle unbundle" in script
    assert "update-ref --no-deref --stdin" in script
    assert "git fetch" not in script
    assert "--atomic" not in script


def test_guest_bundle_cleanup_failure_does_not_invalidate_completed_refs(
    tmp_path,
):
    root, state, guest, _copied, operations = _inbound_state_and_guest(tmp_path)
    failing_cleanup = GuestSyncOperations(
        operations.copy_bundle,
        operations.execute,
        lambda _path: (_ for _ in ()).throw(GitSyncFailure("transport")),
    )

    with generation_sync_lock(state):
        result = synchronize_host_heads_locked(state, failing_cleanup)

    assert result.guest_cleanup_failed is True
    assert _git(guest, "rev-parse", "refs/remotes/host/main") == _git(
        root, "rev-parse", "refs/heads/main"
    )


def test_host_bundle_unlink_failure_is_typed_after_ref_completion(tmp_path):
    root, state, _guest, _copied, operations = _inbound_state_and_guest(tmp_path)
    unlinks = []

    def fail_final_unlink(path):
        unlinks.append(path)
        raise OSError(errno.EIO, "injected unlink failure")

    dependencies = SyncDependencies(
        run=subprocess.run,
        unlink=fail_final_unlink,
    )

    with generation_sync_lock(state), pytest.raises(GitSyncFailure) as caught:
        synchronize_host_heads_locked(
            state,
            operations,
            dependencies=dependencies,
        )

    assert caught.value.category == "host-operation"
    assert caught.value.refs_may_have_changed is True
    assert caught.value.host_cleanup_failed is True
    assert len(unlinks) == 1


def test_inbound_failure_after_copy_attempts_both_cleanups(tmp_path):
    _root, state, _guest, copied, operations = _inbound_state_and_guest(tmp_path)
    removed = []
    unlinked = []

    def fail_fetch(_guest_root, _command):
        raise GitSyncFailure("transport")

    def unlink(path):
        unlinked.append(path)
        os.unlink(path)

    dependencies = SyncDependencies(
        run=subprocess.run,
        unlink=unlink,
    )
    failing = GuestSyncOperations(
        operations.copy_bundle,
        fail_fetch,
        lambda path: (removed.append(path), os.unlink(path)),
    )

    with generation_sync_lock(state), pytest.raises(GitSyncFailure) as caught:
        synchronize_host_heads_locked(
            state,
            failing,
            dependencies=dependencies,
        )

    assert caught.value.category == "transport"
    assert removed == copied
    assert len(unlinked) == 1
    assert Path(unlinked[0]).parent == Path(state.directory)
    assert all(not os.path.exists(path) for path in (*copied, *unlinked))


def test_outbound_post_fetch_failure_is_marked_possibly_partial(monkeypatch):
    import libresbx.git_return as git_return

    prefix = RemoteTrackingPrefix("sbx-a")
    monkeypatch.setattr(
        git_return,
        "_read_direct_sync_refs",
        lambda *_args: {},
    )
    monkeypatch.setattr(
        git_return,
        "_sync_git",
        lambda *args, **kwargs: subprocess.CompletedProcess((), 0, "", ""),
    )
    monkeypatch.setattr(
        git_return,
        "_prune_host_contained_direct_sync_refs",
        lambda *_args: (_ for _ in ()).throw(
            GitSyncFailure("ref-transaction")
        ),
    )

    with pytest.raises(GitSyncFailure) as caught:
        direct_sync_guest_heads(
            "/host/project",
            prefix,
            GuestGitTransport(
                "/usr/bin/msb",
                "box",
                "/workspace",
            ),
        )

    assert caught.value.category == "ref-transaction"
    assert caught.value.refs_may_have_changed is True


def test_outbound_actual_partial_refs_converge_on_retry(tmp_path, monkeypatch):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    guest = tmp_path / "guest"
    subprocess.run(
        ("git", "clone", "-q", str(root), str(guest)),
        check=True,
        capture_output=True,
    )
    _git(guest, "config", "user.name", "Test User")
    _git(guest, "config", "user.email", "test@example.invalid")
    _git(guest, "checkout", "-qb", "topic")
    (guest / "tracked").write_text("guest topic\n")
    _git(guest, "add", "tracked")
    _git(guest, "commit", "-qm", "guest topic")
    prefix = RemoteTrackingPrefix("sbx-a")
    monkeypatch.setattr(git_return, "remote_ext_url", lambda *_args: str(guest))
    fail_prune = True

    def run(argv, **kwargs):
        nonlocal fail_prune
        if "update-ref" in argv and fail_prune:
            fail_prune = False
            return subprocess.CompletedProcess(argv, 1, b"", b"locked")
        return subprocess.run(argv, **kwargs)

    dependencies = SyncDependencies(run=run)
    transport = GuestGitTransport("/usr/bin/msb", "box", "/workspace")
    with pytest.raises(GitSyncFailure) as caught:
        direct_sync_guest_heads(
            str(root),
            prefix,
            transport,
            dependencies=dependencies,
        )

    assert caught.value.refs_may_have_changed is True
    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        prefix.namespace,
    ).splitlines() == [
        "refs/remotes/sbx-a/master",
        "refs/remotes/sbx-a/topic",
    ]

    direct_sync_guest_heads(
        str(root),
        prefix,
        transport,
        dependencies=dependencies,
    )

    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        prefix.namespace,
    ) == "refs/remotes/sbx-a/topic"


def test_direct_ref_deletion_passes_exact_binary_transaction_payload(tmp_path):
    import libresbx.git_return as git_return

    calls = []
    oid = "a" * 40

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    git_return._delete_direct_sync_refs(
        SyncDependencies(run=run),
        str(tmp_path),
        ((b"refs/remotes/sbx/topic", oid),),
        SyncLimits(),
        operation="delete synchronized ref",
    )

    assert calls == [
        (
            (
                "git",
                "-C",
                str(tmp_path),
                "update-ref",
                "--stdin",
                "-z",
            ),
            {
                "input": (
                    b"delete refs/remotes/sbx/topic\0"
                    + oid.encode("ascii")
                    + b"\0"
                ),
                "env": git_return._sanitized_git_environment(),
                "check": False,
                "capture_output": True,
                "text": False,
                "timeout": SyncLimits().wall_seconds,
            },
        )
    ]


def test_source_lock_excludes_concurrent_critical_sections(tmp_path, monkeypatch):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    alias = tmp_path / "project-alias"
    alias.symlink_to(root, target_is_directory=True)
    layout = StateLayout(str(tmp_path / "state"))
    first_entered = threading.Event()
    release_first = threading.Event()
    second_started = threading.Event()
    second_attempted_lock = threading.Event()
    second_entered = threading.Event()
    real_flock = git_return.fcntl.flock

    def observed_flock(descriptor, operation):
        if (
            threading.current_thread() is second
            and operation == git_return.fcntl.LOCK_EX
        ):
            second_attempted_lock.set()
        return real_flock(descriptor, operation)

    monkeypatch.setattr(git_return.fcntl, "flock", observed_flock)

    def hold_first():
        with source_repository_lock(layout, str(root)):
            first_entered.set()
            assert release_first.wait(timeout=5)

    def enter_second():
        assert first_entered.wait(timeout=5)
        second_started.set()
        with source_repository_lock(layout, str(alias)):
            second_entered.set()

    first = threading.Thread(target=hold_first)
    second = threading.Thread(target=enter_second)
    first.start()
    second.start()
    assert first_entered.wait(timeout=5)
    assert second_started.wait(timeout=5)
    assert second_attempted_lock.wait(timeout=5)
    assert not second_entered.wait(timeout=0.1)
    release_first.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert not first.is_alive()
    assert not second.is_alive()
    assert second_entered.is_set()


@pytest.mark.parametrize(
    "acquire,role",
    [
        (acquire_workload_lease, "admission"),
        (acquire_workload_lease, "workload"),
        (acquire_removal_admission, "admission"),
        (acquire_workload_exclusive, "workload"),
    ],
)
def test_required_sandbox_lock_failure_stops_the_operation(
    tmp_path, monkeypatch, acquire, role
):
    layout = StateLayout(str(tmp_path / "state"))
    real_lock = git_return._acquire_sandbox_lock

    def unavailable(layout, name, requested, **kwargs):
        if requested == role:
            return None
        return real_lock(layout, name, requested, **kwargs)

    monkeypatch.setattr(git_return, "_acquire_sandbox_lock", unavailable)
    with pytest.raises(GitWorkspaceError, match=f"sandbox {role} lock"):
        acquire(layout, "box")
    # A failed workload lease must release the admission lock too.
    admission = real_lock(layout, "box", "admission", exclusive=True, blocking=False)
    assert admission is not None
    admission.release()


def test_sandbox_workload_leases_are_independent_shared_descriptors(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    first = acquire_workload_lease(layout, "box")
    second = acquire_workload_lease(layout, "box")

    try:
        assert first.descriptor != second.descriptor
        assert try_acquire_workload_exclusive(layout, "box") is None
        first.release()
        assert try_acquire_workload_exclusive(layout, "box") is None
        second.release()
        exclusive = try_acquire_workload_exclusive(layout, "box")
        assert exclusive is not None
        exclusive.release()
    finally:
        first.release()
        second.release()


def test_sandbox_workload_lease_is_released_after_holder_is_killed(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    child = subprocess.Popen(
        (
            sys.executable,
            "-c",
            (
                "import signal, sys\n"
                "from libresbx.git_return import StateLayout, acquire_workload_lease\n"
                "lease = acquire_workload_lease(StateLayout(sys.argv[1]), 'box')\n"
                "print('ready', flush=True)\n"
                "signal.pause()\n"
            ),
            layout.root,
        ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None
    try:
        readable, _, _ = select.select((child.stdout,), (), (), 5)
        assert readable, child.stderr.read() if child.stderr is not None else ""
        assert child.stdout.readline().strip() == "ready"
        assert try_acquire_workload_exclusive(layout, "box") is None

        child.kill()
        assert child.wait(timeout=5) < 0
        exclusive = try_acquire_workload_exclusive(layout, "box")
        assert exclusive is not None
        exclusive.release()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def test_workload_inventory_counts_and_decrements_independent_child_leases(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    children = []
    script = (
        "import signal, sys\n"
        "from libresbx.git_return import StateLayout, acquire_workload_lease\n"
        "lease = acquire_workload_lease(StateLayout(sys.argv[1]), 'box')\n"
        "print('ready', flush=True)\n"
        "signal.pause()\n"
    )
    try:
        for _ in range(2):
            child = subprocess.Popen(
                (sys.executable, "-c", script, layout.root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            children.append(child)
            assert child.stdout is not None
            readable, _, _ = select.select((child.stdout,), (), (), 5)
            assert readable, child.stderr.read() if child.stderr is not None else ""
            assert child.stdout.readline().strip() == "ready"

        deadline = time.monotonic() + 5
        while (
            count_active_workloads(layout, "box")
            != (None if sys.platform == "darwin" else 2)
        ):
            assert time.monotonic() < deadline
            time.sleep(0.01)

        children[0].kill()
        assert children[0].wait(timeout=5) < 0
        deadline = time.monotonic() + 5
        while (
            count_active_workloads(layout, "box")
            != (None if sys.platform == "darwin" else 1)
        ):
            assert time.monotonic() < deadline
            time.sleep(0.01)

        children[1].kill()
        assert children[1].wait(timeout=5) < 0
        deadline = time.monotonic() + 5
        while (
            count_active_workloads(layout, "box")
            != 0
        ):
            assert time.monotonic() < deadline
            time.sleep(0.01)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def test_workload_inventory_matches_full_device_and_inode_and_filters_modes(
    tmp_path,
):
    layout = StateLayout(str(tmp_path / "state"))
    lease = acquire_workload_lease(layout, "box")
    proc_locks = tmp_path / "proc-locks"
    try:
        info = os.fstat(lease.descriptor)
        major = os.major(info.st_dev)
        minor = os.minor(info.st_dev)
        inode = info.st_ino
        identity = f"{major:02x}:{minor:02x}:{inode}"
        same_inode_other_device = f"{major + 1:02x}:{minor:02x}:{inode}"
        proc_locks.write_text(
            "\n".join(
                (
                    f"1: FLOCK ADVISORY READ 101 {same_inode_other_device} 0 EOF",
                    f"2: FLOCK ADVISORY WRITE 102 {identity} 0 EOF",
                    f"3: -> FLOCK ADVISORY READ 103 {identity} 0 EOF",
                    f"4: FLOCK ADVISORY READ 104 {identity} 0 EOF",
                    f"5: FLOCK ADVISORY READ 105 {identity} 0 EOF",
                    "6: FLOCK ADVISORY READ 106 00:01:999 0 EOF",
                )
            )
            + "\n"
        )

        assert (
            count_active_workloads(
                layout,
                "box",
                proc_locks_path=str(proc_locks),
            )
            == 2
        )
    finally:
        lease.release()


@pytest.mark.parametrize(
    "document",
    (
        "{identity} malformed record\n",
        "1: FLOCK ADVISORY READ 10 {identity} {identity} 0 EOF\n",
    ),
)
def test_workload_inventory_is_unknown_for_malformed_or_ambiguous_exact_record(
    tmp_path, document
):
    layout = StateLayout(str(tmp_path / "state"))
    lease = acquire_workload_lease(layout, "box")
    proc_locks = tmp_path / "proc-locks"
    try:
        info = os.fstat(lease.descriptor)
        identity = (
            f"{os.major(info.st_dev):02x}:"
            f"{os.minor(info.st_dev):02x}:{info.st_ino}"
        )
        proc_locks.write_text(document.format(identity=identity))
        assert (
            count_active_workloads(
                layout,
                "box",
                proc_locks_path=str(proc_locks),
            )
            is None
        )
    finally:
        lease.release()


def test_workload_inventory_is_unknown_when_unavailable_or_incomplete(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    lease = acquire_workload_lease(layout, "box")
    proc_locks = tmp_path / "proc-locks"
    try:
        assert (
            count_active_workloads(
                layout,
                "box",
                proc_locks_path=str(tmp_path / "missing"),
            )
            is None
        )
        proc_locks.write_bytes(b"1: FLOCK ADVISORY READ 10 00:01:999 0 EOF")
        assert (
            count_active_workloads(
                layout,
                "box",
                proc_locks_path=str(proc_locks),
            )
            is None
        )
        proc_locks.write_bytes(b"x" * 33)
        assert (
            count_active_workloads(
                layout,
                "box",
                proc_locks_path=str(proc_locks),
                proc_locks_bytes=32,
            )
            is None
        )
    finally:
        lease.release()


class _ShortReader(io.BytesIO):
    def __init__(self, chunks):
        super().__init__()
        self._chunks = iter(chunks)

    def read(self, size=-1):
        try:
            return next(self._chunks)
        except StopIteration:
            return b""


def test_bounded_proc_reader_continues_after_arbitrary_short_chunks():
    reader = _ShortReader(
        (
            b"\n",
            b"1: FLOCK ADVISORY READ 10 00:01:999 ",
            b"0 EOF\n",
        )
    )

    assert git_return._read_bounded_stream(reader, 128) == (
        b"\n1: FLOCK ADVISORY READ 10 00:01:999 0 EOF\n"
    )


def test_workload_inventory_zero_cross_checks_real_held_lock(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    lease = acquire_workload_lease(layout, "box")
    proc_locks = tmp_path / "proc-locks"
    proc_locks.write_bytes(b"")
    try:
        assert (
            count_active_workloads(
                layout,
                "box",
                proc_locks_path=str(proc_locks),
            )
            is None
        )
    finally:
        lease.release()


def test_sandbox_admission_gate_blocks_new_workload_before_lease(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    admission = acquire_removal_admission(layout, "box")
    acquired = threading.Event()
    release = threading.Event()

    def enter_workload():
        lease = acquire_workload_lease(layout, "box")
        acquired.set()
        release.wait(timeout=5)
        lease.release()

    thread = threading.Thread(target=enter_workload)
    thread.start()
    try:
        assert removal_is_pending(layout, "box")
        assert not acquired.wait(timeout=0.1)
        admission.release()
        assert acquired.wait(timeout=5)
        assert not removal_is_pending(layout, "box")
    finally:
        admission.release()
        release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_sandbox_lock_names_and_files_are_validated(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    with pytest.raises(GitWorkspaceError, match="name is unsafe"):
        acquire_workload_lease(layout, "../escape")

    lease = acquire_workload_lease(layout, "box")
    workload_path = Path(lease.path)
    lease.release()
    workload_path.unlink()
    workload_path.symlink_to(tmp_path / "elsewhere")

    with pytest.raises(OSError):
        acquire_workload_exclusive(layout, "box")


def test_session_host_context_round_trips_and_records_completion(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    initial = SessionHostContext(sync_required=True, autostop=True)

    store_session_host_context(layout, "box", "s-one", initial)
    assert load_session_host_context(layout, "box", "s-one") == initial

    update_session_host_context(
        layout, "box", "s-one", reconciled=True
    )
    assert load_session_host_context(
        layout, "box", "s-one"
    ) == SessionHostContext(
        sync_required=True,
        autostop=True,
        reconciled=True,
    )

    update_session_host_context(
        layout,
        "box",
        "s-one",
        autostop_completed=True,
    )
    assert load_session_host_context(
        layout, "box", "s-one"
    ) == SessionHostContext(
        sync_required=True,
        autostop=True,
        reconciled=True,
        autostop_completed=True,
    )


def test_missing_session_host_context_is_ordinary_pending_state(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))

    assert load_session_host_context(layout, "box", "s-missing") is None


def test_session_start_intent_is_visible_but_not_a_completed_context(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    token = "a" * 32

    store_session_start_intent(layout, "box", token)

    assert list_session_host_contexts(layout, "box") == ()
    assert session_context_catalog_is_nonempty(layout, "box") is True

    discard_session_start_intent(layout, "box", token)
    assert session_context_catalog_is_nonempty(layout, "box") is False


def test_unknown_session_start_intent_fails_closed(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    store_session_start_intent(layout, "box", "b" * 32)
    path = next(Path(layout.session_contexts, "box").iterdir())
    document = json.loads(path.read_text())
    document["version"] = 0
    path.write_text(json.dumps(document))

    with pytest.raises(GitWorkspaceError, match="invalid identity"):
        list_session_host_contexts(layout, "box")
    assert session_context_catalog_is_nonempty(layout, "box") is True


def test_completed_session_context_is_retired_individually(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    context = SessionHostContext(
        sync_required=True,
        autostop=False,
        reconciled=True,
    )
    store_session_host_context(layout, "box", "s-one", context)
    store_session_host_context(layout, "box", "s-two", context)

    discard_session_host_context(layout, "box", "s-one")
    discard_session_host_context(layout, "box", "s-one")

    assert load_session_host_context(layout, "box", "s-one") is None
    assert load_session_host_context(layout, "box", "s-two") == context


def test_session_context_catalog_is_bounded_and_identity_checked(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    context = SessionHostContext(
        sync_required=True,
        autostop=False,
        reconciled=True,
    )
    store_session_host_context(layout, "box", "s-one", context)

    assert list_session_host_contexts(layout, "box") == (("s-one", context),)

    path = next(Path(layout.session_contexts, "box").iterdir())
    document = json.loads(path.read_text())
    document["session_id"] = "s-tampered"
    path.write_text(json.dumps(document))
    with pytest.raises(GitWorkspaceError, match="invalid identity"):
        list_session_host_contexts(layout, "box")


def test_session_context_catalog_stops_at_257_entries(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    context = SessionHostContext(sync_required=False, autostop=False)
    for index in range(257):
        store_session_host_context(layout, "box", f"s-{index}", context)

    with pytest.raises(GitWorkspaceError, match="exceeds 256 records"):
        list_session_host_contexts(layout, "box")


def test_session_context_catalog_enforces_cumulative_bytes(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    context = SessionHostContext(sync_required=False, autostop=False)
    for index in range(256):
        session_id = f"s-{index}"
        store_session_host_context(layout, "box", session_id, context)
        path = next(
            path
            for path in Path(layout.session_contexts, "box").iterdir()
            if json.loads(path.read_text())["session_id"] == session_id
        )
        path.write_text(path.read_text() + (" " * 4096))

    with pytest.raises(GitWorkspaceError, match="byte bound"):
        list_session_host_contexts(layout, "box")


def test_context_removal_fails_closed_above_bound(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    directory = Path(layout.session_contexts, "box")
    directory.mkdir(parents=True)
    for index in range(257):
        (directory / f"decoy-{index}.json").write_text("{}")

    with pytest.raises(GitWorkspaceError, match="exceeds 256 records"):
        discard_session_host_contexts(layout, "box")

    assert len(tuple(directory.iterdir())) == 257


def test_removed_sandbox_discards_only_its_session_contexts(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    context = SessionHostContext(sync_required=False, autostop=False)
    store_session_host_context(layout, "one", "s-one", context)
    store_session_host_context(layout, "two", "s-two", context)

    discard_session_host_contexts(layout, "one")

    assert load_session_host_context(layout, "one", "s-one") is None
    assert load_session_host_context(layout, "two", "s-two") == context


@pytest.mark.parametrize(
    ("failure", "category"),
    [
        (
            subprocess.CompletedProcess(
                (),
                128,
                "",
                "fatal: protocol error: bad pack header\nhostile guest text",
            ),
            "object-check",
        ),
        (
            subprocess.CompletedProcess(
                (), 254, "", "error: cannot lock ref 'hostile-ref'"
            ),
            "ref-transaction",
        ),
        (OSError(errno.ENOSPC, "hostile path"), "resource-limit"),
        (
            subprocess.CompletedProcess(
                (), 128, "", "fatal: No space left on device: hostile path"
            ),
            "resource-limit",
        ),
        (OSError(errno.EIO, "hostile path"), "host-operation"),
        (GitWorkspaceError("host runner rejected operation"), "host-operation"),
        (
            subprocess.CompletedProcess((), 128, "", "hostile guest diagnostic"),
            "transport",
        ),
        (
            subprocess.CompletedProcess(
                (),
                128,
                "",
                "\n".join(
                    f"remote: {marker}"
                    for marker in (
                        "libresbx Git transport: resource limit",
                        "No space left on device",
                        "Disk quota exceeded",
                        "File too large",
                        "Cannot allocate memory",
                        "Too many open files",
                        "error: cannot lock ref hostile",
                        "fatal: cannot lock ref hostile",
                        "atomic transaction failed",
                        "unable to update local ref",
                        "fatal: protocol error: bad pack header",
                        "fatal: pack has bad object at offset 1",
                        "fatal: fetch-pack: invalid index-pack output",
                        "error: object file hostile",
                        "fsck error in hostile",
                    )
                ),
            ),
            "transport",
        ),
    ],
)
def test_direct_fetch_maps_failures_to_fixed_safe_categories(
    tmp_path, failure, category
):
    root = _repository(tmp_path)

    def fail_fetch(argv, **_kwargs):
        assert "fetch" in argv
        if isinstance(failure, BaseException):
            raise failure
        return failure

    with pytest.raises(GitSyncFailure) as caught:
        direct_sync_guest_heads(
            str(root),
            RemoteTrackingPrefix("sbx"),
            GuestGitTransport("/usr/bin/msb", "box", "/workspace"),
            dependencies=SyncDependencies(run=fail_fetch),
        )

    assert caught.value.category == category
    assert str(caught.value) == GitSyncFailure._MESSAGES[category]
    assert "hostile" not in str(caught.value)


def test_ref_enumeration_does_not_treat_display_cap_as_sync_limit(monkeypatch):
    import libresbx.git_return as git_return

    oid = b"a" * 40
    output = b"".join(
        oid + b"\0refs/remotes/sbx/branch-" + str(index).encode() + b"\n"
        for index in range(4100)
    )
    monkeypatch.setattr(
        git_return,
        "_run_bounded_command_bytes",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, output, b""
        ),
    )

    refs = git_return._read_direct_sync_refs(
        "/host/source", RemoteTrackingPrefix("sbx"), SyncLimits()
    )

    assert len(refs) == 4100


def test_ref_enumeration_accepts_raw_names_over_display_limit(monkeypatch):
    import libresbx.git_return as git_return

    name = (
        b"refs/remotes/sbx/"
        + (b"x" * 100 + b"/") * 10
        + (b"x" * 100)
    )
    monkeypatch.setattr(
        git_return,
        "_run_bounded_command_bytes",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, (b"a" * 40) + b"\0" + name + b"\n", b""
        ),
    )

    refs = git_return._read_direct_sync_refs(
        "/host/source", RemoteTrackingPrefix("sbx"), SyncLimits()
    )

    assert refs == {name: "a" * 40}


def test_empty_non_git_path_selects_warned_live_policy_and_skips_absent_masks(
    tmp_path,
):
    policy = plan_workspace(str(tmp_path))

    assert policy.mode is WorkspaceMode.LIVE_NON_GIT
    assert policy.guest_root == f"/sandboxed/{tmp_path.name}"
    assert policy.guest_cwd == f"/sandboxed/{tmp_path.name}"
    assert policy.warning == (
        "Warning: This is a live-mounted host directory; "
        "the sandbox can modify it."
    )
    assert policy.live_mask_error is None
    assert policy.masks == ()
    assert [(mask.relative_path, mask.kind) for mask in policy.skipped_masks] == [
        (".mcp.json", MaskKind.FILE),
        (".git/config", MaskKind.FILE),
        (".git/config.worktree", MaskKind.FILE),
        (".git/hooks", MaskKind.DIRECTORY),
        (".codex", MaskKind.DIRECTORY),
        (".claude", MaskKind.DIRECTORY),
        (".cursor", MaskKind.DIRECTORY),
        (".warp", MaskKind.DIRECTORY),
        (".vscode", MaskKind.DIRECTORY),
    ]
    assert not (tmp_path / ".mcp.json").exists()
    assert not (tmp_path / ".codex").exists()
    assert not (tmp_path / ".git").exists()


def test_live_policy_masks_only_existing_exact_typed_targets(tmp_path):
    (tmp_path / ".mcp.json").touch()
    (tmp_path / ".codex").mkdir()

    policy = plan_workspace(str(tmp_path))

    assert [(mask.relative_path, mask.kind) for mask in policy.masks] == [
        (".mcp.json", MaskKind.FILE),
        (".codex", MaskKind.DIRECTORY),
    ]
    assert {mask.relative_path for mask in policy.skipped_masks} == {
        ".git/config",
        ".git/config.worktree",
        ".git/hooks",
        ".claude",
        ".cursor",
        ".warp",
        ".vscode",
    }


def test_supported_repository_selects_isolated_root_and_relative_guest_cwd(tmp_path):
    root = _repository(tmp_path)
    nested = root / "src" / "pkg"
    nested.mkdir(parents=True)

    policy = plan_workspace(str(nested))

    assert policy.mode is WorkspaceMode.ISOLATED_GIT
    assert policy.source_root == str(root)
    assert policy.guest_root == "/sandboxed-git/project"
    assert policy.guest_cwd == "/sandboxed-git/project/src/pkg"
    assert policy.masks == ()
    assert policy.repository is not None
    assert policy.repository.seed_roots == (_git(root, "rev-parse", "HEAD"),)


def test_isolated_guest_root_uses_host_repository_basename(tmp_path):
    root = _repository(tmp_path)
    renamed = root.with_name("helloworld")
    root.rename(renamed)
    nested = renamed / "src" / "pkg"
    nested.mkdir(parents=True)

    policy = plan_workspace(str(nested))

    assert policy.guest_root == "/sandboxed-git/helloworld"
    assert policy.guest_cwd == "/sandboxed-git/helloworld/src/pkg"


def test_live_opt_out_uses_repository_root_and_has_distinct_policy(tmp_path):
    root = _repository(tmp_path)
    nested = root / "nested"
    nested.mkdir()

    policy = plan_workspace(str(nested), no_git_isolation=True, preview=True)

    assert policy.mode is WorkspaceMode.LIVE_GIT
    assert policy.source_root == str(root)
    assert policy.guest_root == "/sandboxed/project"
    assert policy.guest_cwd == "/sandboxed/project/nested"
    assert policy.warning == (
        "Warning: Git isolation is disabled; "
        "the sandbox can modify this repository."
    )
    assert policy.repository is None
    assert {mask.relative_path for mask in policy.masks} == {
        ".git/config",
        ".git/hooks",
    }
    assert ".mcp.json" in {mask.relative_path for mask in policy.skipped_masks}


def test_live_opt_out_bypasses_isolated_eligibility_but_preserves_nested_root(tmp_path):
    source = _repository(tmp_path)
    shallow = tmp_path / "shallow"
    subprocess.run(
        ("git", "clone", "-q", "--depth=1", f"file://{source}", str(shallow)),
        check=True,
    )
    nested = shallow / "src" / "pkg"
    nested.mkdir(parents=True)

    with pytest.raises(GitWorkspaceError, match="shallow"):
        plan_workspace(str(nested))

    policy = plan_workspace(str(nested), no_git_isolation=True)

    assert policy.mode is WorkspaceMode.LIVE_GIT
    assert policy.source_root == str(shallow)
    assert policy.guest_root == "/sandboxed/shallow"
    assert policy.guest_cwd == "/sandboxed/shallow/src/pkg"
    assert policy.repository is None


def test_detached_head_is_retained_as_a_seed_root(tmp_path):
    root = _repository(tmp_path)
    detached = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "--detach", "-q")
    for name in _git(root, "for-each-ref", "--format=%(refname)", "refs/heads").splitlines():
        _git(root, "branch", "-D", name.removeprefix("refs/heads/"))

    repository = discover_repository(str(root))

    assert repository is not None
    assert repository.seed_heads == ()
    assert repository.head_oid == detached
    assert repository.seed_roots == (detached,)


def test_unborn_repository_has_no_seed_roots(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    _git(root, "init", "-q")

    repository = discover_repository(str(root))

    assert repository is not None
    assert repository.seed_heads == ()
    assert repository.head_oid is None
    assert repository.seed_roots == ()


def test_repository_discovery_does_not_run_full_integrity_scan(tmp_path):
    root = _repository(tmp_path)
    commands = []

    def record(command, **options):
        commands.append(tuple(command))
        return subprocess.run(command, **options)

    repository = discover_repository(
        str(root), dependencies=GitDependencies(run=record)
    )

    assert repository is not None
    assert not any("fsck" in command for command in commands)


@pytest.mark.parametrize("name", ["alternates", "http-alternates"])
def test_external_object_sources_are_rejected(tmp_path, name):
    root = _repository(tmp_path)
    path = root / ".git" / "objects" / "info" / name
    path.write_text("/outside/objects\n")

    with pytest.raises(GitWorkspaceError, match="alternates"):
        discover_repository(str(root))


def test_partial_promisor_configuration_is_rejected(tmp_path):
    root = _repository(tmp_path)
    _git(root, "config", "remote.origin.promisor", "true")

    with pytest.raises(GitWorkspaceError, match="partial/promisor"):
        discover_repository(str(root))


def test_shallow_repository_is_rejected(tmp_path):
    source = _repository(tmp_path)
    shallow = tmp_path / "shallow"
    subprocess.run(
        ("git", "clone", "-q", "--depth=1", f"file://{source}", str(shallow)),
        check=True,
    )

    with pytest.raises(GitWorkspaceError, match="shallow"):
        discover_repository(str(shallow))


def test_gitlink_index_entry_is_rejected(tmp_path):
    root = _repository(tmp_path)
    oid = _git(root, "rev-parse", "HEAD")
    _git(root, "update-index", "--add", "--cacheinfo", f"160000,{oid},vendor/sub")

    with pytest.raises(GitWorkspaceError, match="submodules/gitlink"):
        discover_repository(str(root))


def test_linked_worktree_is_rejected(tmp_path):
    root = _repository(tmp_path)
    linked = tmp_path / "linked"
    _git(root, "worktree", "add", "-q", "-b", "linked", str(linked))

    assert discover_repository(str(root)) is not None

    with pytest.raises(GitWorkspaceError, match="real directory"):
        discover_repository(str(linked))

    nested = linked / "nested"
    nested.mkdir()
    policy = plan_workspace(str(nested), no_git_isolation=True)

    assert policy.mode is WorkspaceMode.LIVE_GIT
    assert policy.source_root == str(linked)
    assert policy.guest_root == "/sandboxed/linked"
    assert policy.guest_cwd == "/sandboxed/linked/nested"
    assert policy.repository is None
    assert ".git/config" in {
        mask.relative_path for mask in policy.skipped_masks
    }


def test_bare_repository_is_explicitly_rejected(tmp_path):
    bare = tmp_path / "bare.git"
    subprocess.run(("git", "init", "--bare", "-q", str(bare)), check=True)

    with pytest.raises(GitWorkspaceError, match="bare Git repositories"):
        discover_repository(str(bare))


def test_effective_worktree_promisor_configuration_is_rejected(tmp_path):
    root = _repository(tmp_path)
    _git(root, "config", "extensions.worktreeConfig", "true")
    _git(root, "config", "--worktree", "remote.cache.promisor", "true")

    with pytest.raises(GitWorkspaceError, match="partial/promisor"):
        discover_repository(str(root))


def test_broken_git_shape_fails_closed_instead_of_becoming_non_git(tmp_path):
    (tmp_path / ".git").write_text("gitdir: /does/not/exist\n")

    with pytest.raises(GitWorkspaceError, match="metadata is present"):
        discover_repository(str(tmp_path))


def test_live_mask_rejects_existing_symlink_ancestor(tmp_path):
    root = _repository(tmp_path)
    (root / ".mcp.json").touch()
    (root / ".git" / "config.worktree").touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".codex").symlink_to(outside, target_is_directory=True)

    with pytest.raises(GitWorkspaceError, match="crosses a symlink"):
        plan_workspace(str(root), no_git_isolation=True)


@pytest.mark.parametrize(
    ("relative", "make_target"),
    [
        (".mcp.json", lambda path: path.mkdir()),
        (".codex", lambda path: path.write_text("not a directory\n")),
    ],
)
def test_live_mask_rejects_existing_wrong_typed_target(
    tmp_path, relative, make_target
):
    target = tmp_path / relative
    make_target(target)

    with pytest.raises(GitWorkspaceError, match="wrong host type"):
        plan_workspace(str(tmp_path))


def test_absent_live_file_is_skipped_without_creating_it(tmp_path):
    target = tmp_path / ".mcp.json"

    policy = plan_workspace(str(tmp_path))

    assert not target.exists()
    assert ".mcp.json" in {mask.relative_path for mask in policy.skipped_masks}
    assert ".mcp.json" not in {mask.relative_path for mask in policy.masks}


def test_absent_live_directory_is_skipped_without_creating_it(tmp_path):
    root = _repository(tmp_path)
    (root / ".mcp.json").touch()
    (root / ".git" / "config.worktree").touch()
    target = root / ".codex"

    policy = plan_workspace(str(root), no_git_isolation=True)

    assert not target.exists()
    assert ".codex" in {mask.relative_path for mask in policy.skipped_masks}
    assert ".codex" not in {mask.relative_path for mask in policy.masks}


def test_fast_seed_is_default_and_records_shared_object_policy(tmp_path):
    root = _repository(tmp_path)
    oid = _git(root, "rev-parse", "HEAD")
    source_object = root / ".git" / "objects" / oid[:2] / oid[2:]
    source_mode = stat.S_IMODE(source_object.stat().st_mode)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state" / "libresbx"))
    initialize_state_layout(layout)

    state = create_generation(
        layout,
        sandbox_name="sbx-project-test",
        identity="a" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )

    document = json.loads(open(state.manifest_path, encoding="utf-8").read())
    assert document["schema_version"] == 2
    assert document["remote_tracking_prefix"] == "sbx"
    assert document["git_seed_mode"] == "fast"
    assert state.manifest.git_seed_mode is GitSeedMode.FAST
    assert document["seed_roots"] == list(policy.repository.seed_roots)
    assert dict(state.labels)[GENERATION_LABEL] == document["generation"]
    assert Path(state.directory) == Path(layout.sandboxes) / "sbx-project-test"
    assert Path(state.manifest_path).parent == Path(state.directory)
    assert not (Path(state.directory) / "tmp").exists()
    assert not (Path(layout.root) / "landings").exists()
    assert stat.S_IMODE(os.stat(state.directory).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(state.manifest_path).st_mode) == 0o600
    assert not os.path.exists(os.path.join(state.seed_git_dir, "objects", "info", "alternates"))
    assert _git(state.seed_git_dir, "rev-parse", "refs/heads/master") == _git(root, "rev-parse", "HEAD")
    seed_object = Path(state.seed_git_dir) / "objects" / oid[:2] / oid[2:]
    assert (source_object.stat().st_dev, source_object.stat().st_ino) == (
        seed_object.stat().st_dev,
        seed_object.stat().st_ino,
    )
    assert stat.S_IMODE(source_object.stat().st_mode) == source_mode


def test_fast_seed_accepts_group_writable_pack_metadata(tmp_path):
    root = _repository(tmp_path)
    _git(root, "gc", "--quiet")
    _git(root, "update-server-info")
    pack_metadata = root / ".git" / "objects" / "info" / "packs"
    pack_metadata.chmod(0o664)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))

    state = create_generation(
        layout,
        sandbox_name="sbx-project-group-writable",
        identity="b" * 64,
        policy=policy,
        created_at="2026-07-25T00:00:00Z",
    )

    assert state.manifest.git_seed_mode is GitSeedMode.FAST
    assert stat.S_IMODE(pack_metadata.stat().st_mode) == 0o664


def test_hardened_seed_does_not_share_source_object_inodes(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root), git_seed_mode="hardened")
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="sbx-project-hardened",
        identity="b" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )

    source_inodes = {
        (path.stat().st_dev, path.stat().st_ino)
        for path in (root / ".git" / "objects").rglob("*")
        if path.is_file()
    }
    seed_inodes = {
        (path.stat().st_dev, path.stat().st_ino)
        for path in (Path(state.seed_git_dir) / "objects").rglob("*")
        if path.is_file()
    }

    assert state.manifest.git_seed_mode is GitSeedMode.HARDENED
    assert source_inodes.isdisjoint(seed_inodes)


def test_concurrent_creates_persist_unique_prefixes_under_source_lock(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    start = threading.Barrier(3)
    states = []
    failures = []

    def create(name, identity):
        try:
            start.wait(timeout=5)
            states.append(
                create_generation(
                    layout,
                    sandbox_name=name,
                    identity=identity,
                    policy=policy,
                    created_at="2026-07-18T00:00:00Z",
                )
            )
        except BaseException as error:
            failures.append(error)

    first = threading.Thread(target=create, args=("box-a", "a" * 64))
    second = threading.Thread(target=create, args=("box-b", "b" * 64))
    first.start()
    second.start()
    start.wait(timeout=5)
    first.join(timeout=10)
    second.join(timeout=10)

    assert not failures
    assert not first.is_alive()
    assert not second.is_alive()
    prefixes = {state.manifest.remote_tracking_prefix.value for state in states}
    assert len(prefixes) == 2
    assert "sbx" in prefixes
    assert prefixes <= {"sbx", "sbx-a", "sbx-b"}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda document: document.update(
            {
                "session_id": "1" * 32,
                "landing_namespace": "refs/remotes/sbx-old",
                "landing_path": "/tmp/landing.git",
            }
        ),
        lambda document: document.pop("remote_tracking_prefix"),
        lambda document: document.update({"schema_version": 1}),
    ],
)
def test_landing_hybrid_and_old_generation_schemas_are_rejected(tmp_path, mutate):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="c" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    document = json.loads(Path(state.manifest_path).read_text())
    mutate(document)
    Path(state.manifest_path).write_text(json.dumps(document))
    Path(state.manifest_path).chmod(0o600)

    with pytest.raises(GitWorkspaceError, match="schema|fields"):
        load_generation(
            layout,
            sandbox_name="box",
            identity="c" * 64,
            policy=policy,
        )


def test_legacy_identity_generation_layout_is_rejected(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    identity = "f" * 64
    state = create_generation(
        layout,
        sandbox_name="box",
        identity=identity,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    legacy_parent = Path(layout.sandboxes) / identity
    legacy_parent.mkdir(mode=0o700)
    Path(state.directory).rename(legacy_parent / state.manifest.generation)

    with pytest.raises(GitWorkspaceError, match="legacy"):
        load_generation(
            layout,
            sandbox_name="box",
            identity=identity,
            policy=policy,
        )


def test_hybrid_flat_and_legacy_generation_layout_is_rejected(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    identity = "e" * 64
    create_generation(
        layout,
        sandbox_name="box",
        identity=identity,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    (Path(layout.sandboxes) / identity).mkdir(mode=0o700)

    with pytest.raises(GitWorkspaceError, match="legacy"):
        load_generation(
            layout,
            sandbox_name="box",
            identity=identity,
            policy=policy,
        )


def test_state_root_rejects_unsafe_existing_mode(tmp_path):
    root = tmp_path / "state"
    root.mkdir(mode=0o755)

    with pytest.raises(GitWorkspaceError, match="unsafe ownership or mode"):
        initialize_state_layout(StateLayout(str(root)))


def test_state_path_rejects_symlink_component(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    link = tmp_path / "state-link"
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(GitWorkspaceError, match="not a real directory"):
        initialize_state_layout(StateLayout(str(link / "libresbx")))


def test_reuse_validates_seed_refs_fsck_and_alternates(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )

    loaded = load_generation(
        layout, sandbox_name="box", identity="b" * 64, policy=policy
    )
    assert loaded.manifest.seed_heads == policy.repository.seed_heads

    alternates = Path(state.seed_git_dir) / "objects" / "info" / "alternates"
    alternates.write_text("/untrusted/objects\n")
    with pytest.raises(GitWorkspaceError, match="alternates"):
        load_generation(
            layout, sandbox_name="box", identity="b" * 64, policy=policy
        )


def test_reuse_rejects_old_guest_root_after_default_changed(tmp_path):
    root = _repository(tmp_path)
    renamed = root.with_name("libresbx")
    root.rename(renamed)
    policy = plan_workspace(str(renamed))
    legacy_policy = replace(
        policy,
        guest_root="/workspace/project",
        guest_cwd="/workspace/project",
    )
    layout = StateLayout(str(tmp_path / "state"))
    create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=legacy_policy,
        created_at="2026-07-18T00:00:00Z",
    )

    with pytest.raises(GitWorkspaceError, match="does not match this launch"):
        load_generation(
            layout,
            sandbox_name="box",
            identity="b" * 64,
            policy=policy,
        )

    assert policy.guest_root == "/sandboxed-git/libresbx"


def test_reuse_rejects_nonlegacy_guest_root_mismatch(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    mismatched_policy = replace(
        policy,
        guest_root="/workspace/unrelated",
        guest_cwd="/workspace/unrelated",
    )
    layout = StateLayout(str(tmp_path / "state"))
    create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=mismatched_policy,
        created_at="2026-07-18T00:00:00Z",
    )

    with pytest.raises(GitWorkspaceError, match="does not match this launch"):
        load_generation(
            layout,
            sandbox_name="box",
            identity="b" * 64,
            policy=policy,
        )


def test_runtime_labels_load_isolated_generation_without_rediscovery(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="f" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    labels = {
        MANAGED_LABEL: "true",
        IDENTITY_LABEL: "f" * 64,
        WORKSPACE_MODE_LABEL: "isolated-git",
        CWD_LABEL: "/sandboxed-git/project",
        HOST_CWD_LABEL: str(root),
        GENERATION_LABEL: state.manifest.generation,
    }
    (root / "tracked").write_text("host moved\n")

    loaded = load_runtime_generation(layout, sandbox_name="box", labels=labels)

    assert loaded is not None
    assert loaded.manifest.seed_heads == state.manifest.seed_heads
    with pytest.raises(GitWorkspaceError, match="no workspace-mode"):
        load_runtime_generation(
            layout,
            sandbox_name="box",
            labels={
                MANAGED_LABEL: "true",
                IDENTITY_LABEL: "f" * 64,
                CWD_LABEL: "/workspace",
                HOST_CWD_LABEL: str(root),
            },
        )
    with pytest.raises(GitWorkspaceError, match="incomplete or invalid"):
        load_runtime_generation(
            layout,
            sandbox_name="box",
            labels={**labels, GENERATION_LABEL: None},
        )
    with pytest.raises(GitWorkspaceError, match="incomplete or invalid"):
        load_runtime_generation(
            layout,
            sandbox_name="box",
            labels={name: value for name, value in labels.items() if name != CWD_LABEL},
        )
    with pytest.raises(GitWorkspaceError, match="do not match"):
        load_runtime_generation(
            layout,
            sandbox_name="box",
            labels={**labels, CWD_LABEL: "/tampered"},
        )
    with pytest.raises(GitWorkspaceError, match="unknown workspace mode"):
        load_runtime_generation(
            layout,
            sandbox_name="box",
            labels={**labels, WORKSPACE_MODE_LABEL: "future-mode"},
        )
    with pytest.raises(GitWorkspaceError, match="inconsistent with isolated state"):
        load_runtime_generation(
            layout,
            sandbox_name="box",
            labels={
                **labels,
                WORKSPACE_MODE_LABEL: "live-git",
                GENERATION_LABEL: None,
            },
        )


def test_reuse_rejects_manifest_derivation_tampering(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="c" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    document = json.loads(Path(state.manifest_path).read_text())
    document["remote_tracking_prefix"] = "../attacker"
    Path(state.manifest_path).write_text(json.dumps(document))
    Path(state.manifest_path).chmod(0o600)

    with pytest.raises(GitWorkspaceError, match="prefix is invalid"):
        load_generation(
            layout, sandbox_name="box", identity="c" * 64, policy=policy
        )


def test_stale_generation_recovery_uses_stored_identity(tmp_path):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    old_identity = "d" * 64
    new_identity = "e" * 64
    state = create_generation(
        layout,
        sandbox_name="box",
        identity=old_identity,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )

    with pytest.raises(GitWorkspaceError, match="matching labeled sandbox"):
        recover_stale_generation(
            layout,
            sandbox_name="box",
            identity=new_identity,
            policy=policy,
            runtime_labels=({IDENTITY_LABEL: old_identity},),
        )
    assert Path(state.directory).is_dir()

    with pytest.raises(GitWorkspaceError, match="matching labeled sandbox"):
        recover_stale_generation(
            layout,
            sandbox_name="box",
            identity=new_identity,
            policy=policy,
            runtime_labels=({GENERATION_LABEL: state.manifest.generation},),
        )
    assert Path(state.directory).is_dir()

    with pytest.raises(GitWorkspaceError, match="does not match this launch"):
        recover_stale_generation(
            layout,
            sandbox_name="box",
            identity=new_identity,
            policy=replace(policy, guest_root="/workspace/unrelated"),
            runtime_labels=(),
        )
    assert Path(state.directory).is_dir()

    recover_stale_generation(
        layout,
        sandbox_name="box",
        identity=new_identity,
        policy=policy,
        runtime_labels=({IDENTITY_LABEL: new_identity},),
    )
    assert not Path(state.directory).exists()
    assert Path(state.directory).parent == Path(layout.sandboxes)
    assert Path(layout.sandboxes).is_dir()


def test_successful_generation_sync_publishes_versioned_baseline_after_pruning(
    tmp_path, monkeypatch
):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="a" * 64,
        policy=policy,
        created_at="2026-07-26T00:00:00Z",
    )
    manifest_before = Path(state.manifest_path).read_bytes()
    fetched = {b"refs/remotes/sbx/topic": "b" * 40}
    result = DirectSyncResult(
        state.manifest.remote_tracking_prefix,
        (),
        (),
        git_return._canonical_ref_digest(fetched),
        git_return._canonical_ref_digest(fetched),
        git_return._canonical_ref_digest(
            {
                b"refs/heads/master": _git(
                    root, "rev-parse", "refs/heads/master"
                )
            }
        ),
    )
    events = []

    def synced(*_args, **_kwargs):
        events.append(("sync", Path(state.sync_state_path).exists()))
        return result

    real_atomic_json = git_return._atomic_json

    def published(path, document):
        events.append(("publish", Path(state.sync_state_path).exists()))
        real_atomic_json(path, document)

    monkeypatch.setattr(git_return, "direct_sync_guest_heads", synced)
    monkeypatch.setattr(git_return, "_atomic_json", published)
    monkeypatch.setattr(
        git_return,
        "_probe_guest_heads_digest",
        lambda *_args: pytest.fail("a missing baseline must not probe the guest"),
    )
    monkeypatch.setattr(
        git_return,
        "_read_sync_host_ref_maps",
        lambda *_args: pytest.fail("a missing baseline must not probe host refs"),
    )

    actual = synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    )

    assert actual == result
    assert events == [("sync", False), ("publish", False)]
    assert json.loads(Path(state.sync_state_path).read_text()) == {
        "schema_version": 2,
        "guest_heads_digest": result.fetched_digest,
        "host_heads_digest": git_return._canonical_ref_digest(
            {
                b"refs/heads/master": _git(root, "rev-parse", "refs/heads/master")
            }
        ),
        "owned_namespace_digest": result.owned_digest,
    }
    assert load_sync_baseline_digest(state) == result.fetched_digest
    assert Path(state.manifest_path).read_bytes() == manifest_before


def test_failed_generation_sync_withholds_prior_baseline(tmp_path, monkeypatch):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="b" * 64,
        policy=policy,
        created_at="2026-07-26T00:00:00Z",
    )
    Path(state.sync_state_path).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "guest_heads_digest": "c" * 64,
                "host_heads_digest": "d" * 64,
                "owned_namespace_digest": "e" * 64,
            }
        )
    )
    Path(state.sync_state_path).chmod(0o600)

    def fail(*_args, **_kwargs):
        assert not Path(state.sync_state_path).exists()
        raise GitSyncFailure("transport")

    monkeypatch.setattr(git_return, "direct_sync_guest_heads", fail)

    with pytest.raises(GitSyncFailure, match="transport"):
        synchronize_generation(
            state,
            GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
        )

    assert not Path(state.sync_state_path).exists()
    assert load_sync_baseline_digest(state) is None


def test_sync_baseline_persistence_failure_keeps_ref_result_and_unknown_state(
    tmp_path, monkeypatch
):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="c" * 64,
        policy=policy,
        created_at="2026-07-26T00:00:00Z",
    )
    Path(state.sync_state_path).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "guest_heads_digest": "d" * 64,
                "host_heads_digest": "e" * 64,
                "owned_namespace_digest": "f" * 64,
            }
        )
    )
    Path(state.sync_state_path).chmod(0o600)
    result = DirectSyncResult(
        state.manifest.remote_tracking_prefix,
        (
            DirectSyncRef(
                b"refs/remotes/sbx/topic",
                None,
                "e" * 40,
            ),
        ),
        (),
        "f" * 64,
        "a" * 64,
        "b" * 64,
    )

    def synced(*_args, **_kwargs):
        assert not Path(state.sync_state_path).exists()
        return result

    monkeypatch.setattr(git_return, "direct_sync_guest_heads", synced)
    monkeypatch.setattr(
        git_return,
        "_atomic_json",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk failed")),
    )

    actual = synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    )

    assert actual is result
    assert actual.updated
    assert not Path(state.sync_state_path).exists()
    assert load_sync_baseline_digest(state) is None


def _write_three_map_baseline(state, guest_digest, host_digest, owned_digest):
    Path(state.sync_state_path).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "guest_heads_digest": guest_digest,
                "host_heads_digest": host_digest,
                "owned_namespace_digest": owned_digest,
            }
        )
        + "\n"
    )
    Path(state.sync_state_path).chmod(0o600)


def test_generation_sync_three_map_match_skips_fetch_and_graph_cleanup(
    tmp_path, monkeypatch
):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="4" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-08-05T00:00:00Z",
    )
    prefix = state.manifest.remote_tracking_prefix
    guest_refs = {os.fsencode(f"{prefix.namespace}/topic"): "a" * 40}
    host_refs = {b"refs/heads/master": "b" * 40}
    owned_refs = {os.fsencode(f"{prefix.namespace}/topic"): "c" * 40}
    guest_digest = git_return._canonical_ref_digest(guest_refs)
    host_digest = git_return._canonical_ref_digest(host_refs)
    owned_digest = git_return._canonical_ref_digest(owned_refs)
    _write_three_map_baseline(state, guest_digest, host_digest, owned_digest)
    events = []

    monkeypatch.setattr(
        git_return,
        "_probe_guest_heads_digest",
        lambda *_args: events.append("guest-probe") or guest_digest,
    )
    monkeypatch.setattr(
        git_return,
        "_read_sync_host_ref_maps",
        lambda *_args: events.append("host-read") or (host_refs, owned_refs),
    )
    monkeypatch.setattr(
        git_return,
        "direct_sync_guest_heads",
        lambda *_args, **_kwargs: pytest.fail(
            "a complete three-map match must not fetch or prune"
        ),
    )

    result = synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    )

    assert events == ["guest-probe", "host-read"]
    assert result == DirectSyncResult(prefix, (), (), guest_digest, owned_digest)
    assert Path(state.sync_state_path).is_file()


@pytest.mark.parametrize("changed_map", ("guest", "host", "owned"))
def test_generation_sync_any_three_map_change_forces_full_sync_and_new_baseline(
    tmp_path, monkeypatch, changed_map
):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="5" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-08-05T00:00:00Z",
    )
    prefix = state.manifest.remote_tracking_prefix
    name = os.fsencode(f"{prefix.namespace}/topic")
    old_guest = git_return._canonical_ref_digest({name: "a" * 40})
    old_host = git_return._canonical_ref_digest({b"refs/heads/master": "b" * 40})
    old_owned = git_return._canonical_ref_digest({name: "c" * 40})
    _write_three_map_baseline(state, old_guest, old_host, old_owned)
    current_guest = (
        git_return._canonical_ref_digest({name: "d" * 40})
        if changed_map == "guest"
        else old_guest
    )
    current_host_refs = {
        b"refs/heads/master": "e" * 40 if changed_map == "host" else "b" * 40
    }
    current_owned_refs = {
        name: "f" * 40 if changed_map == "owned" else "c" * 40
    }
    final_owned = git_return._canonical_ref_digest({name: "9" * 40})
    synchronized = DirectSyncResult(
        prefix,
        (),
        (),
        current_guest,
        final_owned,
        git_return._canonical_ref_digest(current_host_refs),
    )
    calls = []

    monkeypatch.setattr(
        git_return,
        "_probe_guest_heads_digest",
        lambda *_args: calls.append("guest-probe") or current_guest,
    )
    monkeypatch.setattr(
        git_return,
        "_read_sync_host_ref_maps",
        lambda *_args: calls.append("host-read")
        or (current_host_refs, current_owned_refs),
    )

    def full_sync(*_args, **_kwargs):
        calls.append("full-sync")
        assert not Path(state.sync_state_path).exists()
        return synchronized

    monkeypatch.setattr(git_return, "direct_sync_guest_heads", full_sync)

    assert synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    ) is synchronized
    assert calls == (
        ["guest-probe", "full-sync"]
        if changed_map == "guest"
        else ["guest-probe", "host-read", "full-sync"]
    )
    assert json.loads(Path(state.sync_state_path).read_text()) == {
        "schema_version": 2,
        "guest_heads_digest": current_guest,
        "host_heads_digest": git_return._canonical_ref_digest(current_host_refs),
        "owned_namespace_digest": final_owned,
    }


def test_generation_sync_host_heads_aba_after_pruning_forces_repair(
    tmp_path, monkeypatch
):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="7" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-08-05T00:00:00Z",
    )
    prefix = state.manifest.remote_tracking_prefix
    name = os.fsencode(f"{prefix.namespace}/topic")
    guest_digest = git_return._canonical_ref_digest({name: "a" * 40})
    host_h0 = {b"refs/heads/master": "b" * 40}
    host_h1_digest = git_return._canonical_ref_digest(
        {b"refs/heads/master": "c" * 40}
    )
    owned_topic = {name: "a" * 40}
    owned_topic_digest = git_return._canonical_ref_digest(owned_topic)
    empty_digest = git_return._canonical_ref_digest({})
    _write_three_map_baseline(
        state,
        guest_digest,
        git_return._canonical_ref_digest(host_h0),
        "e" * 64,
    )
    host_reads = iter(((host_h0, owned_topic), (host_h0, {})))
    sync_results = iter(
        (
            DirectSyncResult(
                prefix,
                (),
                (DirectSyncRef(name, "a" * 40, None),),
                guest_digest,
                empty_digest,
                host_h1_digest,
            ),
            DirectSyncResult(
                prefix,
                (DirectSyncRef(name, None, "a" * 40),),
                (),
                guest_digest,
                owned_topic_digest,
                git_return._canonical_ref_digest(host_h0),
            ),
        )
    )
    calls = []

    monkeypatch.setattr(
        git_return, "_probe_guest_heads_digest", lambda *_args: guest_digest
    )
    monkeypatch.setattr(
        git_return, "_read_sync_host_ref_maps", lambda *_args: next(host_reads)
    )

    def full_sync(*_args, **_kwargs):
        calls.append("full-sync")
        return next(sync_results)

    monkeypatch.setattr(git_return, "direct_sync_guest_heads", full_sync)
    transport = GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root)

    synchronize_generation(state, transport)
    repaired = synchronize_generation(state, transport)

    assert calls == ["full-sync", "full-sync"]
    assert repaired.updated == (DirectSyncRef(name, None, "a" * 40),)
    assert json.loads(Path(state.sync_state_path).read_text())[
        "owned_namespace_digest"
    ] == owned_topic_digest


def test_malformed_or_unsafe_sync_baseline_forces_full_sync(tmp_path, monkeypatch):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="6" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-08-05T00:00:00Z",
    )
    Path(state.sync_state_path).write_text('{"schema_version":2,"extra":true}\n')
    Path(state.sync_state_path).chmod(0o644)
    empty = git_return._canonical_ref_digest({})
    result = DirectSyncResult(
        state.manifest.remote_tracking_prefix, (), (), empty, empty, empty
    )
    monkeypatch.setattr(
        git_return,
        "_probe_guest_heads_digest",
        lambda *_args: pytest.fail("invalid state must not enable the fast path"),
    )
    monkeypatch.setattr(
        git_return,
        "_read_sync_host_ref_maps",
        lambda *_args: pytest.fail("invalid state must not probe host refs"),
    )
    monkeypatch.setattr(
        git_return, "direct_sync_guest_heads", lambda *_args, **_kwargs: result
    )

    assert synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    ) is result
    assert Path(state.sync_state_path).stat().st_mode & 0o777 == 0o600
    assert load_sync_baseline_digest(state) == empty


@pytest.mark.parametrize("failed_probe", ("guest", "host"))
def test_generation_sync_digest_probe_failure_uses_existing_fallback(
    tmp_path, monkeypatch, failed_probe
):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    state = create_generation(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        identity="7" * 64,
        policy=plan_workspace(str(root)),
        created_at="2026-08-05T00:00:00Z",
    )
    empty = git_return._canonical_ref_digest({})
    _write_three_map_baseline(state, empty, empty, empty)
    result = DirectSyncResult(
        state.manifest.remote_tracking_prefix, (), (), empty, empty, empty
    )
    calls = []
    guest_attempts = 0
    host_attempts = 0

    def guest_probe(*_args):
        nonlocal guest_attempts
        guest_attempts += 1
        calls.append("guest-probe")
        if failed_probe == "guest" and guest_attempts == 1:
            raise GitSyncFailure("transport")
        return empty

    def host_probe(*_args):
        nonlocal host_attempts
        host_attempts += 1
        calls.append("host-read")
        if failed_probe == "host" and host_attempts == 1:
            raise GitSyncFailure("host-operation")
        return {}, {}

    monkeypatch.setattr(git_return, "_probe_guest_heads_digest", guest_probe)
    monkeypatch.setattr(git_return, "_read_sync_host_ref_maps", host_probe)
    monkeypatch.setattr(
        git_return,
        "direct_sync_guest_heads",
        lambda *_args, **_kwargs: calls.append("full-sync") or result,
    )

    assert synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    ) is result
    assert Path(state.sync_state_path).is_file()
    reused = synchronize_generation(
        state,
        GuestGitTransport("/usr/bin/msb", "box", state.manifest.guest_root),
    )
    assert reused == DirectSyncResult(
        state.manifest.remote_tracking_prefix, (), (), empty, empty
    )
    assert calls == (
        ["guest-probe", "full-sync", "guest-probe", "host-read"]
        if failed_probe == "guest"
        else [
            "guest-probe",
            "host-read",
            "full-sync",
            "guest-probe",
            "host-read",
        ]
    )


@pytest.mark.parametrize(
    ("branches", "worktree", "expected"),
    (
        (DirtyState.YES, DirtyState.YES, DirtyState.YES),
        (DirtyState.YES, DirtyState.NO, DirtyState.YES),
        (DirtyState.YES, DirtyState.UNKNOWN, DirtyState.YES),
        (DirtyState.NO, DirtyState.YES, DirtyState.YES),
        (DirtyState.UNKNOWN, DirtyState.YES, DirtyState.YES),
        (DirtyState.NO, DirtyState.NO, DirtyState.NO),
        (DirtyState.NO, DirtyState.UNKNOWN, DirtyState.UNKNOWN),
        (DirtyState.UNKNOWN, DirtyState.NO, DirtyState.UNKNOWN),
        (DirtyState.UNKNOWN, DirtyState.UNKNOWN, DirtyState.UNKNOWN),
    ),
)
def test_dirty_evidence_truth_table(branches, worktree, expected):
    import libresbx.git_return as git_return

    assert git_return._combine_dirty_states(branches, worktree) is expected


@pytest.mark.parametrize("change", ("staged", "unstaged", "untracked"))
def test_live_git_dirty_detects_staged_unstaged_and_untracked_changes(
    tmp_path, change
):
    root = _repository(tmp_path)
    if change == "staged":
        (root / "tracked").write_text("staged\n")
        _git(root, "add", "tracked")
    elif change == "unstaged":
        (root / "tracked").write_text("unstaged\n")
    else:
        (root / "untracked").write_text("untracked\n")

    assert probe_sandbox_dirty(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        status="Stopped",
        labels={
            MANAGED_LABEL: "true",
            WORKSPACE_MODE_LABEL: WorkspaceMode.LIVE_GIT.value,
            HOST_CWD_LABEL: str(root),
        },
        msb_executable="/usr/bin/msb",
        environment={},
    ) is DirtyState.YES


def test_live_git_clean_and_failure_are_no_and_unknown_with_optional_locks(
    tmp_path,
):
    root = _repository(tmp_path)
    calls = []

    def bounded(argv, environment, **kwargs):
        calls.append((tuple(argv), environment, kwargs))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    labels = {
        MANAGED_LABEL: "true",
        WORKSPACE_MODE_LABEL: WorkspaceMode.LIVE_GIT.value,
        HOST_CWD_LABEL: str(root),
    }
    assert probe_sandbox_dirty(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        status="Running",
        labels=labels,
        msb_executable="/usr/bin/msb",
        environment={},
        run_bounded=bounded,
    ) is DirtyState.NO
    assert calls[0][1]["GIT_OPTIONAL_LOCKS"] == "0"
    assert calls[0][0][:3] == ("git", "-C", str(root))

    def failed(argv, _environment, **_kwargs):
        return subprocess.CompletedProcess(argv, 128, b"", b"not a repository")

    assert probe_sandbox_dirty(
        StateLayout(str(tmp_path / "state")),
        sandbox_name="box",
        status="Running",
        labels=labels,
        msb_executable="/usr/bin/msb",
        environment={},
        run_bounded=failed,
    ) is DirtyState.UNKNOWN


def _isolated_inventory_fixture(tmp_path):
    import libresbx.git_return as git_return

    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="9" * 64,
        policy=policy,
        created_at="2026-07-26T00:00:00Z",
    )
    oid = _git(root, "rev-parse", "HEAD")
    fetched = {
        os.fsencode(f"{state.manifest.remote_tracking_prefix.namespace}/main"): oid
    }
    digest = git_return._canonical_ref_digest(fetched)
    Path(state.sync_state_path).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "guest_heads_digest": digest,
                "host_heads_digest": "a" * 64,
                "owned_namespace_digest": "b" * 64,
            }
        )
        + "\n"
    )
    Path(state.sync_state_path).chmod(0o600)
    labels = {
        MANAGED_LABEL: "true",
        WORKSPACE_MODE_LABEL: WorkspaceMode.ISOLATED_GIT.value,
        IDENTITY_LABEL: state.manifest.identity,
        GENERATION_LABEL: state.manifest.generation,
        CWD_LABEL: state.manifest.guest_root,
        HOST_CWD_LABEL: state.manifest.source_root,
    }
    return layout, state, labels, oid


def test_stopped_isolated_dirty_is_unknown_without_start_or_exec(tmp_path):
    layout, _state, labels, _oid = _isolated_inventory_fixture(tmp_path)

    assert probe_sandbox_dirty(
        layout,
        sandbox_name="box",
        status="Stopped",
        labels=labels,
        msb_executable="/usr/bin/msb",
        environment={},
        run_bounded=lambda *_args, **_kwargs: pytest.fail(
            "stopped inventory must not execute or start the guest"
        ),
    ) is DirtyState.UNKNOWN


@pytest.mark.parametrize(
    ("branch_output", "status_output", "expected"),
    (
        ("matching", b"", DirtyState.NO),
        ("drift", b"malformed", DirtyState.YES),
        ("malformed", b"M  tracked\0", DirtyState.YES),
        ("malformed", b"", DirtyState.UNKNOWN),
        ("matching", b"malformed", DirtyState.UNKNOWN),
    ),
)
def test_running_isolated_dirty_combines_strict_branch_and_worktree_evidence(
    tmp_path, branch_output, status_output, expected
):
    layout, state, labels, oid = _isolated_inventory_fixture(tmp_path)
    calls = []

    def bounded(argv, environment, **kwargs):
        calls.append((tuple(argv), environment, kwargs))
        if "for-each-ref" in argv:
            if branch_output == "matching":
                stdout = f"{oid}\0refs/heads/main\n".encode()
            elif branch_output == "drift":
                stdout = f"{'a' * 40}\0refs/heads/main\n".encode()
            else:
                stdout = b"a" * 40 + b"\0refs/heads/../bad\n"
        else:
            assert "status" in argv
            stdout = status_output
        return subprocess.CompletedProcess(argv, 0, stdout, b"")

    assert probe_sandbox_dirty(
        layout,
        sandbox_name="box",
        status="Running",
        labels=labels,
        msb_executable="/usr/bin/msb",
        environment={"HOME": str(tmp_path), "MSB_HOME": "/runtime"},
        run_bounded=bounded,
    ) is expected
    assert len(calls) == 2
    for argv, environment, kwargs in calls:
        assert argv[:7] == (
            "/usr/bin/msb",
            "exec",
            "--no-tty",
            "--quiet",
            "--timeout",
            "5s",
            "--env",
        )
        assert argv[-1] in {"refs/heads", "--ignore-submodules=none"}
        assert environment["GIT_OPTIONAL_LOCKS"] == "0"
        assert environment["MSB_HOME"] == "/runtime"
        assert kwargs["limits"].wall_seconds == 10.0
        assert kwargs["limits"].child_cpu_seconds == 5
        assert kwargs["stdout_limit"] == 1024 * 1024


def test_running_guest_probe_rejects_oversized_untrusted_output(tmp_path):
    layout, _state, labels, _oid = _isolated_inventory_fixture(tmp_path)

    def bounded(argv, _environment, **kwargs):
        stdout = (
            b"x" * (kwargs["stdout_limit"] + 1)
            if "for-each-ref" in argv
            else b""
        )
        return subprocess.CompletedProcess(argv, 0, stdout, b"")

    assert probe_sandbox_dirty(
        layout,
        sandbox_name="box",
        status="Running",
        labels=labels,
        msb_executable="/usr/bin/msb",
        environment={},
        run_bounded=bounded,
    ) is DirtyState.UNKNOWN


def test_non_git_and_unmanaged_dirty_evidence_is_not_applicable(tmp_path):
    layout = StateLayout(str(tmp_path / "state"))
    assert probe_sandbox_dirty(
        layout,
        sandbox_name="box",
        status="Running",
        labels={
            MANAGED_LABEL: "true",
            WORKSPACE_MODE_LABEL: WorkspaceMode.LIVE_NON_GIT.value,
        },
        msb_executable="/usr/bin/msb",
        environment={},
    ) is DirtyState.NOT_APPLICABLE
    assert probe_sandbox_dirty(
        layout,
        sandbox_name="foreign",
        status="Running",
        labels={},
        msb_executable="/usr/bin/msb",
        environment={},
    ) is DirtyState.NOT_APPLICABLE


@pytest.mark.parametrize("operation", ["load", "recover", "discard"])
def test_state_operations_reject_replaced_symlink_ancestor(tmp_path, operation):
    root = _repository(tmp_path)
    policy = plan_workspace(str(root))
    layout = StateLayout(str(tmp_path / "state"))
    state = create_generation(
        layout,
        sandbox_name="box",
        identity="e" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    sandboxes = Path(layout.sandboxes)
    saved = sandboxes.with_name("sandboxes-saved")
    sandboxes.rename(saved)
    sandboxes.symlink_to(saved, target_is_directory=True)

    with pytest.raises(GitWorkspaceError, match="not a real directory"):
        if operation == "load":
            load_generation(
                layout,
                sandbox_name="box",
                identity="e" * 64,
                policy=policy,
            )
        elif operation == "recover":
            recover_stale_generation(
                layout,
                sandbox_name="box",
                identity="e" * 64,
                policy=policy,
                runtime_labels=(),
            )
        else:
            discard_generation(state, layout)

    retained = saved / "box"
    assert retained.is_dir()


def test_guest_copy_must_match_seed_heads_and_head(tmp_path):
    root = _repository(tmp_path)
    repository = discover_repository(str(root))
    assert repository is not None

    def execute(arguments, _operation):
        command = tuple(arguments)
        if "--show-object-format=storage" in command:
            stdout = repository.object_format + "\n"
        elif "for-each-ref" in command:
            stdout = "".join(
                f"{head.name}\0{head.oid}\n" for head in repository.seed_heads
            )
        elif "HEAD^{commit}" in command:
            stdout = repository.head_oid + "\n"
        else:
            stdout = ""
        return subprocess.CompletedProcess(command, 0, stdout, "")

    validate_guest_repository_copy(repository, "/workspace", execute)

    def changed_heads(arguments, operation):
        result = execute(arguments, operation)
        if "for-each-ref" in arguments:
            return subprocess.CompletedProcess(arguments, 0, "", "")
        return result

    with pytest.raises(GitWorkspaceError, match="branches do not match"):
        validate_guest_repository_copy(repository, "/workspace", changed_heads)


def test_remote_ext_url_escapes_argument_spaces_and_percent_without_a_shell():
    transport = GuestGitTransport(
        "/usr/bin/msb",
        "sbx-project-abc",
        "/workspace/path with 100% coverage",
        python_executable="/usr/bin/python3",
        proxy_module="/opt/libresbx/git_return.py",
    )

    url = remote_ext_url(transport)

    assert "/workspace/path% with% 100%%% coverage" in url
    assert url.startswith("ext::/usr/bin/python3 /opt/libresbx/git_return.py proxy ")
    assert not any(character in url.split(" ", 1)[0] for character in ";$`|'\"")


@pytest.mark.parametrize(
    "executable",
    (
        "/tmp/python with-space",
        "/tmp/python%percent",
        "/tmp/python;command",
        "/tmp/python$(command)",
        "/tmp/python`command`",
        "/tmp/python|command",
    ),
)
def test_remote_ext_rejects_command_paths_that_git_might_run_through_a_shell(
    executable,
):
    transport = GuestGitTransport(
        "/usr/bin/msb",
        "box",
        "/workspace",
        python_executable=executable,
        proxy_module="/opt/libresbx/git_return.py",
    )

    with pytest.raises(GitWorkspaceError, match="shell-free"):
        remote_ext_url(transport)


def test_byte_proxy_rejects_non_upload_pack_service_before_spawning():
    def unexpected_spawn(*_args, **_kwargs):
        raise AssertionError("proxy spawned a child for receive-pack")

    with pytest.raises(GitWorkspaceError, match="other than upload-pack"):
        run_byte_proxy(
            GuestGitTransport(
                "/usr/bin/msb",
                "box",
                "/workspace",
                python_executable="/usr/bin/python3",
                proxy_module="/opt/libresbx/git_return.py",
            ),
            SyncLimits(),
            popen=unexpected_spawn,
            environment={
                "GIT_EXT_SERVICE": "git-receive-pack",
                "GIT_EXT_SERVICE_NOPREFIX": "receive-pack",
            },
        )


def test_host_git_subprocess_receives_resource_bounds_and_private_umask():
    import libresbx.git_return as git_return

    limits = SyncLimits(
        child_cpu_seconds=5,
        child_memory_bytes=512 * 1024 * 1024,
        child_file_bytes=1_234_567,
        child_open_files=64,
        idle_seconds=1.0,
        wall_seconds=3.0,
    )
    script = (
        "import json, os, resource; "
        "old=os.umask(0o077); os.umask(old); "
        "print(json.dumps({'cpu':resource.getrlimit(resource.RLIMIT_CPU),"
        "'as':resource.getrlimit(resource.RLIMIT_AS),"
        "'file':resource.getrlimit(resource.RLIMIT_FSIZE),"
        "'open':resource.getrlimit(resource.RLIMIT_NOFILE),'umask':old}))"
    )

    result = git_return._run_bounded_command(
        (sys.executable, "-c", script),
        {"PATH": os.environ["PATH"]},
        stdout_limit=4096,
        stderr_limit=4096,
        limits=limits,
        operation="probe host Git bounds",
    )
    values = json.loads(result.stdout)
    if sys.platform == "darwin":
        # Darwin uses resident-memory supervision instead of RLIMIT_AS.
        values.pop("as")

    assert values == {
        "cpu": [5, 5],
        **({} if sys.platform == "darwin" else {"as": [512 * 1024 * 1024, 512 * 1024 * 1024]}),
        "file": [1_234_567, 1_234_567],
        "open": [64, 64],
        "umask": 0o077,
    }


def test_sanitized_git_environment_uses_only_the_transport_state_selector(
    monkeypatch,
):
    import libresbx.git_return as git_return

    monkeypatch.setenv("HOME", "/ambient/home")
    monkeypatch.setenv("MSB_HOME", "/ambient/msb-state")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.ext.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    transport = GuestGitTransport(
        "/usr/bin/msb",
        "box",
        "/workspace",
        home="/selected/home",
        msb_home="/selected/msb-state",
    )

    environment = git_return._sanitized_git_environment(transport)

    assert environment["HOME"] == "/selected/home"
    assert environment["MSB_HOME"] == "/selected/msb-state"
    assert "GIT_CONFIG_COUNT" not in environment
    assert "GIT_CONFIG_KEY_0" not in environment
    assert "GIT_CONFIG_VALUE_0" not in environment


def test_host_git_wall_limit_allows_quiet_cpu_activity():
    import libresbx.git_return as git_return

    result = git_return._run_bounded_command(
        (
            sys.executable,
            "-c",
            "import time; end=time.process_time()+0.5\n"
            "while time.process_time()<end: pass",
        ),
        {"PATH": os.environ["PATH"]},
        stdout_limit=1024,
        stderr_limit=1024,
        limits=SyncLimits(idle_seconds=0.15, wall_seconds=2.0),
        operation="run quiet active Git process",
    )

    assert result.returncode == 0
    assert result.stdout == ""


def test_successful_host_git_command_does_not_scan_all_processes(monkeypatch):
    import libresbx.git_return as git_return

    original_scandir = os.scandir

    def guarded_scandir(path):
        if os.fspath(path) == "/proc":
            raise AssertionError("successful host Git command scanned all processes")
        return original_scandir(path)

    monkeypatch.setattr(git_return.os, "scandir", guarded_scandir)

    result = git_return._run_bounded_command(
        (sys.executable, "-c", "pass"),
        {"PATH": os.environ["PATH"]},
        stdout_limit=1024,
        stderr_limit=1024,
        limits=SyncLimits(wall_seconds=2.0),
        operation="run successful Git process",
    )

    assert result.returncode == 0


def test_host_git_wall_limit_kills_the_whole_inactive_process_group(tmp_path):
    import libresbx.git_return as git_return

    child_pid = tmp_path / "child.pid"
    script = (
        "import pathlib, subprocess, time; "
        "child=subprocess.Popen(['/bin/sleep','5']); "
        f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid)); "
        "time.sleep(5)"
    )

    with pytest.raises(GitWorkspaceError, match="wall-time limit"):
        git_return._run_bounded_command(
            (sys.executable, "-c", script),
            {"PATH": os.environ["PATH"]},
            stdout_limit=1024,
            stderr_limit=1024,
            limits=SyncLimits(idle_seconds=0.1, wall_seconds=0.2),
            operation="run inactive Git process group",
        )

    descendant = int(child_pid.read_text())
    deadline = time.monotonic() + 1.0
    while Path(f"/proc/{descendant}").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not Path(f"/proc/{descendant}").exists()


def test_host_git_waits_for_real_pipe_hup_until_wall_limit_and_kills_descendant(
    tmp_path,
):
    import libresbx.git_return as git_return

    child_pid = tmp_path / "orphan-child.pid"
    script = (
        "import pathlib, subprocess; "
        "child=subprocess.Popen(['/bin/sleep','5']); "
        f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))"
    )

    with pytest.raises(GitWorkspaceError, match="wall-time limit"):
        git_return._run_bounded_command(
            (sys.executable, "-c", script),
            {"PATH": os.environ["PATH"]},
            stdout_limit=1024,
            stderr_limit=1024,
            limits=SyncLimits(idle_seconds=0.1, wall_seconds=0.2),
            operation="run exited leader with inherited pipes",
        )

    descendant = int(child_pid.read_text())
    deadline = time.monotonic() + 1.0
    while Path(f"/proc/{descendant}").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not Path(f"/proc/{descendant}").exists()


def test_exited_leader_descendant_ignoring_sigterm_is_escalated_and_gone(tmp_path):
    import libresbx.git_return as git_return

    child_pid = tmp_path / "sigterm-ignoring-child.pid"
    child_script = (
        "import os, pathlib, signal, time; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f"pathlib.Path({str(child_pid)!r}).write_text(str(os.getpid())); "
        "time.sleep(5)"
    )
    leader_script = (
        "import subprocess, sys; "
        f"subprocess.Popen([sys.executable, '-c', {child_script!r}])"
    )

    with pytest.raises(GitWorkspaceError, match="wall-time limit"):
        git_return._run_bounded_command(
            (sys.executable, "-c", leader_script),
            {"PATH": os.environ["PATH"]},
            stdout_limit=1024,
            stderr_limit=1024,
            limits=SyncLimits(idle_seconds=0.1, wall_seconds=0.3),
            operation="run exited leader with SIGTERM-ignoring descendant",
        )

    descendant = int(child_pid.read_text())
    deadline = time.monotonic() + 1.0
    while Path(f"/proc/{descendant}").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not Path(f"/proc/{descendant}").exists()
