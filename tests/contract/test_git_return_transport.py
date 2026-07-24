"""Real Git 2.43 transport/publication contracts for guest return."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from libresbx.git_return import (
    DirectSyncRef,
    GitWorkspaceError,
    GuestGitTransport,
    RemoteTrackingPrefix,
    SeedHead,
    StateLayout,
    SyncLimits,
    create_generation,
    direct_sync_guest_heads,
    plan_workspace,
    remote_ext_url,
    synchronize_generation,
)


def _git(path, *arguments, check=True):
    completed = subprocess.run(
        ("git", "-C", str(path), *arguments),
        check=False,
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )
    if check and completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return completed.stdout.strip()


def _seed_repository(tmp_path):
    root = tmp_path / "host"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Test User")
    _git(root, "config", "user.email", "test@example.invalid")
    (root / "tracked").write_text("seed\n")
    _git(root, "add", "tracked")
    _git(root, "commit", "-qm", "seed")
    return root


def _private_state(tmp_path, root):
    policy = plan_workspace(str(root))
    state = create_generation(
        StateLayout(str(tmp_path / "state" / "libresbx")),
        sandbox_name="sbx-test",
        identity="a" * 64,
        policy=policy,
        created_at="2026-07-18T00:00:00Z",
    )
    guest = tmp_path / "guest"
    shutil.copytree(root, guest, symlinks=True)
    _git(guest, "config", "user.name", "Guest User")
    _git(guest, "config", "user.email", "guest@example.invalid")
    return state, guest


def _fake_msb(
    tmp_path, guest, expected_guest_root="/workspace/project", directory=None
):
    tool_directory = tmp_path if directory is None else directory
    tool_directory.mkdir(parents=True, exist_ok=True)
    executable = tool_directory / "fake-msb%tool"
    executable.write_text(
        "#!/usr/bin/python3\n"
        "import os, sys\n"
        f"assert sys.argv == [sys.argv[0], 'exec', '--quiet', '--stream', "
        f"'sbx-test', '--', '/usr/bin/git-upload-pack', {expected_guest_root!r}]\n"
        f"os.execv('/usr/bin/git-upload-pack', "
        f"['git-upload-pack', {str(guest)!r}])\n"
    )
    executable.chmod(0o700)
    return str(executable)


def _transport(tmp_path, guest, guest_root="/workspace/project"):
    return GuestGitTransport(
        _fake_msb(tmp_path, guest, guest_root),
        "sbx-test",
        guest_root,
        python_executable=sys.executable,
    )


def _landing_ref(state, branch):
    return f"{state.manifest.landing_namespace}/{branch}"


def _direct_ref(prefix, branch):
    return f"{prefix.namespace}/{branch}"


def _host_snapshot(root):
    git_dir = root / ".git"
    fetch_head = git_dir / "FETCH_HEAD"
    worktree = tuple(
        (str(path.relative_to(root)), path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    )
    return {
        "FETCH_HEAD": (
            fetch_head.read_bytes() if fetch_head.exists() else None
        ),
        "tags": _git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/tags"),
        "remotes": _git(root, "remote", "-v"),
        "config": (git_dir / "config").read_bytes(),
        "unrelated_refs": _git(
            root,
            "for-each-ref",
            "--format=%(refname) %(objectname)",
            "refs/heads",
            "refs/remotes/upstream",
        ),
        "HEAD": (git_dir / "HEAD").read_bytes(),
        "index": (git_dir / "index").read_bytes(),
        "worktree": worktree,
        "status": _git(root, "status", "--porcelain=v2", "--branch"),
    }


def _host_snapshot_with_fetch_head_sentinel(root):
    sentinel = b"existing FETCH_HEAD sentinel\n"
    (root / ".git" / "FETCH_HEAD").write_bytes(sentinel)
    snapshot = _host_snapshot(root)
    assert snapshot["FETCH_HEAD"] == sentinel
    return snapshot


def _update_refs(path, updates):
    payload = "".join(f"update {name} {oid}\n" for name, oid in updates)
    completed = subprocess.run(
        ("git", "-C", str(path), "update-ref", "--stdin"),
        input=payload,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)


def _ref_report_size(root, namespace):
    return len(
        subprocess.run(
            (
                "git",
                "-C",
                str(root),
                "for-each-ref",
                "--format=%(objectname)%00%(refname)",
                namespace,
            ),
            check=True,
            capture_output=True,
        ).stdout
    )


class _RaceBeforePush:
    def __init__(self, mutation):
        self.mutation = mutation
        self.mutated = False

    def __call__(self, argv, **kwargs):
        if "push" in argv and not self.mutated:
            self.mutated = True
            self.mutation()
        return subprocess.run(argv, **kwargs)


def test_real_remote_ext_stream_preserves_spaces_and_percent_in_arguments(tmp_path):
    root = _seed_repository(tmp_path)
    _state, guest = _private_state(tmp_path, root)
    guest_root = "/workspace/a path/100%"
    tools = tmp_path / "tools with 100% coverage"
    proxy_module = tools / "git return%proxy.py"
    tools.mkdir()
    import libresbx.git_return as git_return

    shutil.copy2(git_return.__file__, proxy_module)
    transport = GuestGitTransport(
        _fake_msb(tmp_path, guest, guest_root, directory=tools),
        "sbx-test",
        guest_root,
        python_executable=sys.executable,
        proxy_module=str(proxy_module),
    )

    completed = subprocess.run(
        (
            "git",
            "-c",
            "protocol.ext.allow=always",
            "ls-remote",
            "--heads",
            "--refs",
            remote_ext_url(transport),
        ),
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )

    assert "refs/heads/main" in completed.stdout


def test_direct_fetch_mirrors_create_advance_rewrite_and_delete(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    host_before = _host_snapshot_with_fetch_head_sentinel(root)
    created = direct_sync_guest_heads(str(root), prefix, transport)
    assert created.updated == (
        DirectSyncRef(os.fsencode(_direct_ref(prefix, "main")), None, seed),
    )
    assert created.removed == ()
    assert _host_snapshot(root) == host_before

    (guest / "tracked").write_text("advance\n")
    _git(guest, "commit", "-qam", "advance")
    advanced_oid = _git(guest, "rev-parse", "HEAD")
    advanced = direct_sync_guest_heads(str(root), prefix, transport)
    assert advanced.updated == (
        DirectSyncRef(
            os.fsencode(_direct_ref(prefix, "main")), seed, advanced_oid
        ),
    )
    assert _host_snapshot(root) == host_before

    _git(guest, "reset", "--hard", seed)
    rewritten = direct_sync_guest_heads(str(root), prefix, transport)
    assert rewritten.updated == (
        DirectSyncRef(
            os.fsencode(_direct_ref(prefix, "main")), advanced_oid, seed
        ),
    )
    assert _host_snapshot(root) == host_before

    _git(guest, "branch", "feature", advanced_oid)
    branch_created = direct_sync_guest_heads(str(root), prefix, transport)
    assert branch_created.updated == (
        DirectSyncRef(
            os.fsencode(_direct_ref(prefix, "feature")), None, advanced_oid
        ),
    )
    assert _host_snapshot(root) == host_before
    _git(guest, "branch", "-D", "feature")
    branch_deleted = direct_sync_guest_heads(str(root), prefix, transport)
    assert branch_deleted.removed == (
        DirectSyncRef(
            os.fsencode(_direct_ref(prefix, "feature")), advanced_oid, None
        ),
    )
    assert _git(root, "rev-parse", _direct_ref(prefix, "main")) == seed
    assert _host_snapshot(root) == host_before


def test_direct_fetch_does_not_access_seed_git(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    seed_path = Path(state.seed_git_dir)
    host_before = _host_snapshot_with_fetch_head_sentinel(root)
    seed_path.chmod(0)
    try:
        direct_sync_guest_heads(
            str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
        )
    finally:
        seed_path.chmod(0o700)
    assert _host_snapshot(root) == host_before


def test_direct_fetch_reports_non_utf8_ref_names_as_raw_bytes(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    raw_head = b"refs/heads/raw-\xff"
    subprocess.run(
        (
            b"git",
            b"-C",
            os.fsencode(guest),
            b"update-ref",
            raw_head,
            seed.encode("ascii"),
        ),
        check=True,
        capture_output=True,
    )
    host_before = _host_snapshot_with_fetch_head_sentinel(root)

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
    )

    assert (
        DirectSyncRef(b"refs/remotes/sbx/raw-\xff", None, seed)
        in result.updated
    )
    assert _host_snapshot(root) == host_before


def test_direct_fetch_accepts_guest_head_pointing_to_non_commit_object(tmp_path):
    root = _seed_repository(tmp_path)
    _state, guest = _private_state(tmp_path, root)
    blob = subprocess.run(
        ("git", "-C", str(guest), "hash-object", "-w", "--stdin"),
        input="ordinary Git blob\n",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    (guest / ".git" / "refs" / "heads" / "blob-tip").write_text(blob + "\n")
    host_before = _host_snapshot_with_fetch_head_sentinel(root)

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
    )

    assert (
        DirectSyncRef(b"refs/remotes/sbx/blob-tip", None, blob)
        in result.updated
    )
    assert _git(root, "cat-file", "-t", "refs/remotes/sbx/blob-tip") == "blob"
    assert _host_snapshot(root) == host_before


def test_direct_fetch_reports_ref_set_larger_than_advertisement_limit(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    limits = SyncLimits()
    names = tuple(f"{index:04d}-" + ("x" * 235) for index in range(3508))
    _update_refs(
        root,
        (
            ("refs/remotes/sbx/main", seed),
            *(
                (f"refs/remotes/sbx/{name}", seed)
                for name in names[:3500]
            ),
        ),
    )
    _update_refs(
        guest,
        ((f"refs/heads/{name}", seed) for name in names),
    )
    before_size = _ref_report_size(root, "refs/remotes/sbx")
    assert before_size < limits.advertisement_bytes
    host_before = _host_snapshot_with_fetch_head_sentinel(root)

    result = direct_sync_guest_heads(
        str(root),
        RemoteTrackingPrefix("sbx"),
        _transport(tmp_path, guest),
        limits=limits,
    )

    after_size = _ref_report_size(root, "refs/remotes/sbx")
    assert limits.advertisement_bytes < after_size < limits.protocol_bytes
    assert result.updated == tuple(
        DirectSyncRef(
            os.fsencode(f"refs/remotes/sbx/{name}"),
            None,
            seed,
        )
        for name in names[3500:]
    )
    assert _host_snapshot(root) == host_before


def test_direct_fetch_prunes_only_owned_prefix_and_preserves_host_state(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _git(root, "tag", "host-tag")
    _git(root, "remote", "add", "upstream", "https://example.invalid/repo.git")
    _git(root, "update-ref", "refs/remotes/upstream/keep", seed)
    _git(root, "update-ref", "refs/remotes/sbx/stale", seed)
    (root / "untracked").write_text("host only\n")
    _state, guest = _private_state(tmp_path, root)
    before = _host_snapshot_with_fetch_head_sentinel(root)

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
    )

    assert result.removed == (
        DirectSyncRef(b"refs/remotes/sbx/stale", seed, None),
    )
    assert _git(root, "rev-parse", "refs/remotes/upstream/keep") == seed
    assert _host_snapshot(root) == before


def test_direct_fetch_protocol_failure_preserves_old_refs(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    direct_sync_guest_heads(str(root), prefix, transport)
    (guest / "tracked").write_text("changed\n")
    _git(guest, "commit", "-qam", "changed")
    host_before = _host_snapshot_with_fetch_head_sentinel(root)
    limits = SyncLimits(protocol_bytes=128)
    assert _ref_report_size(root, prefix.namespace) < limits.protocol_bytes

    with pytest.raises(GitWorkspaceError, match="protocol"):
        direct_sync_guest_heads(
            str(root),
            prefix,
            transport,
            limits=limits,
        )

    assert _git(root, "rev-parse", _direct_ref(prefix, "main")) == seed
    assert _host_snapshot(root) == host_before


def test_direct_fetch_rejects_incomplete_guest_object_graph_atomically(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    direct_sync_guest_heads(str(root), prefix, transport)
    missing = "f" * 40
    tree = subprocess.run(
        ("git", "-C", str(guest), "mktree", "--missing"),
        input=f"100644 blob {missing}\tmissing\n",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    commit = _git(guest, "commit-tree", tree, "-m", "incomplete")
    _git(guest, "update-ref", "refs/heads/main", commit)
    host_before = _host_snapshot_with_fetch_head_sentinel(root)

    with pytest.raises(GitWorkspaceError):
        direct_sync_guest_heads(str(root), prefix, transport)

    assert _git(root, "rev-parse", _direct_ref(prefix, "main")) == seed
    assert _host_snapshot(root) == host_before


def test_direct_fetch_ref_lock_failure_is_atomic(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    _git(guest, "branch", "feature")
    direct_sync_guest_heads(str(root), prefix, transport)
    old_feature = _git(root, "rev-parse", _direct_ref(prefix, "feature"))
    (guest / "tracked").write_text("changed\n")
    _git(guest, "commit", "-qam", "changed")
    _git(guest, "branch", "-D", "feature")
    host_before = _host_snapshot_with_fetch_head_sentinel(root)
    lock = root / ".git" / "refs" / "remotes" / "sbx" / "main.lock"
    lock.write_text("occupied")
    try:
        with pytest.raises(GitWorkspaceError):
            direct_sync_guest_heads(str(root), prefix, transport)
    finally:
        lock.unlink()

    assert _git(root, "rev-parse", _direct_ref(prefix, "main")) == seed
    assert _git(root, "rev-parse", _direct_ref(prefix, "feature")) == old_feature
    assert _host_snapshot(root) == host_before


def test_changed_heads_publish_to_isolated_landing_and_reuse_unchanged_result(
    tmp_path,
):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("guest\n")
    _git(guest, "commit", "-qam", "guest")
    changed = _git(guest, "rev-parse", "HEAD")

    first = synchronize_generation(state, transport)
    second = synchronize_generation(state, transport)

    assert first.changed is True
    assert first.transferred_guest_pack is True
    assert second.changed is False
    assert second.transferred_guest_pack is False
    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "main"),
    ) == changed
    assert _git(root, "rev-parse", "HEAD") == seed
    assert (root / "tracked").read_text() == "seed\n"


def test_aliases_are_suppressed_descendants_import_and_return_to_seed_cleans(
    tmp_path,
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    _git(guest, "branch", "alias")

    alias = synchronize_generation(state, transport)

    assert alias.desired_heads == ()
    assert not Path(state.manifest.landing_path).exists()

    _git(guest, "checkout", "-qb", "feature")
    (guest / "feature").write_text("feature\n")
    _git(guest, "add", "feature")
    _git(guest, "commit", "-qm", "feature")
    feature = _git(guest, "rev-parse", "HEAD")

    imported = synchronize_generation(state, transport)

    assert [head.name for head in imported.desired_heads] == ["refs/heads/feature"]
    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "feature"),
    ) == feature

    _git(guest, "checkout", "-q", "main")
    _git(guest, "branch", "-f", "feature", "main")
    cleaned = synchronize_generation(state, transport)

    assert cleaned.changed is True
    assert cleaned.desired_heads == ()
    assert not Path(state.manifest.landing_path).exists()


def test_detached_seed_alias_is_suppressed_but_its_descendant_is_returned(tmp_path):
    root = _seed_repository(tmp_path)
    detached = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "--detach", "-q")
    _git(root, "branch", "-D", "main")
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    _git(guest, "branch", "alias", detached)

    alias = synchronize_generation(state, transport)

    assert state.manifest.seed_heads == ()
    assert state.manifest.seed_roots == (detached,)
    assert alias.desired_heads == ()
    assert not Path(state.manifest.landing_path).exists()

    _git(guest, "checkout", "-q", "alias")
    (guest / "descendant").write_text("guest descendant\n")
    _git(guest, "add", "descendant")
    _git(guest, "commit", "-qm", "descendant")
    descendant = _git(guest, "rev-parse", "HEAD")

    imported = synchronize_generation(state, transport)

    assert imported.desired_heads == (SeedHead("refs/heads/alias", descendant),)
    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "alias"),
    ) == descendant


def test_failed_atomic_publication_preserves_last_good_landing(tmp_path, monkeypatch):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("first\n")
    _git(guest, "commit", "-qam", "first")
    first_oid = _git(guest, "rev-parse", "HEAD")
    synchronize_generation(state, transport)
    (guest / "tracked").write_text("second\n")
    _git(guest, "commit", "-qam", "second")

    import libresbx.git_return as git_return

    original = git_return._sync_git

    def fail_push(deps, cwd, arguments, limits, operation, **kwargs):
        if operation == "atomically publish guest branches":
            raise GitWorkspaceError("injected receive failure")
        return original(deps, cwd, arguments, limits, operation, **kwargs)

    monkeypatch.setattr(git_return, "_sync_git", fail_push)

    with pytest.raises(GitWorkspaceError, match="injected receive failure"):
        synchronize_generation(state, transport)

    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "main"),
    ) == first_oid


def test_active_receive_limit_mismatch_retains_last_good_landing(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("first\n")
    _git(guest, "commit", "-qam", "first")
    first_oid = _git(guest, "rev-parse", "HEAD")
    synchronize_generation(state, transport)
    (guest / "tracked").write_text("second\n")
    _git(guest, "commit", "-qam", "second")

    with pytest.raises(GitWorkspaceError, match="receive protections"):
        synchronize_generation(
            state,
            transport,
            limits=SyncLimits(protocol_bytes=32, advertisement_bytes=1024),
        )

    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "main"),
    ) == first_oid


def test_existing_branch_rewind_is_published_even_when_tip_is_seed_history(tmp_path):
    root = _seed_repository(tmp_path)
    first = _git(root, "rev-parse", "HEAD")
    (root / "tracked").write_text("second seed\n")
    _git(root, "commit", "-qam", "second seed")
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    _git(guest, "reset", "--hard", first)

    result = synchronize_generation(state, transport)

    assert result.transferred_guest_pack is False
    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "main"),
    ) == first


def test_deletion_is_reconciled_atomically_with_remaining_changed_heads(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("changed main\n")
    _git(guest, "commit", "-qam", "changed main")
    _git(guest, "checkout", "-qb", "feature")
    (guest / "feature").write_text("feature\n")
    _git(guest, "add", "feature")
    _git(guest, "commit", "-qm", "feature")
    _git(guest, "checkout", "-q", "main")
    synchronize_generation(state, transport)
    _git(guest, "branch", "-D", "feature")

    result = synchronize_generation(state, transport)

    refs = _git(
        state.manifest.landing_path,
        "for-each-ref",
        "--format=%(refname)",
        state.manifest.landing_namespace,
    ).splitlines()
    assert result.changed is True
    assert refs == [_landing_ref(state, "main")]


def test_non_commit_branch_tip_is_rejected_and_last_good_ref_survives(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("good\n")
    _git(guest, "commit", "-qam", "good")
    good = _git(guest, "rev-parse", "HEAD")
    synchronize_generation(state, transport)
    blob = _git(guest, "hash-object", "-w", "tracked")
    (guest / ".git" / "refs" / "heads" / "main").write_text(blob + "\n")

    with pytest.raises(GitWorkspaceError, match="not a complete fetched commit"):
        synchronize_generation(state, transport)

    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "main"),
    ) == good


def test_corrupt_guest_commit_object_is_disposable_and_last_good_ref_survives(
    tmp_path,
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("good\n")
    _git(guest, "commit", "-qam", "good")
    good = _git(guest, "rev-parse", "HEAD")
    synchronize_generation(state, transport)

    (guest / "tracked").write_text("corrupt\n")
    _git(guest, "commit", "-qam", "corrupt")
    corrupt = _git(guest, "rev-parse", "HEAD")
    corrupt_object = guest / ".git" / "objects" / corrupt[:2] / corrupt[2:]
    assert corrupt_object.is_file(), "fixture expects a loose commit object"
    corrupt_object.chmod(0o600)
    corrupt_object.write_bytes(b"not a zlib-compressed Git object\n")

    with pytest.raises(GitWorkspaceError):
        synchronize_generation(state, transport)

    assert _git(
        state.manifest.landing_path,
        "rev-parse",
        _landing_ref(state, "main"),
    ) == good
    assert not (
        Path(state.manifest.landing_path) / "objects" / corrupt[:2] / corrupt[2:]
    ).exists()


def test_sync_rejects_replaced_symlinked_landing_ancestor(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("good\n")
    _git(guest, "commit", "-qam", "good")
    synchronize_generation(state, transport)
    landings = Path(state.manifest.landing_path).parents[1]
    saved = landings.with_name("landings-saved")
    landings.rename(saved)
    landings.symlink_to(saved, target_is_directory=True)

    with pytest.raises(GitWorkspaceError, match="not a real directory"):
        synchronize_generation(state, transport)

    retained = saved / state.manifest.session_id / "landing.git"
    assert retained.is_dir()


def test_staging_cleanup_rejects_replaced_tmp_ancestor(tmp_path):
    root = _seed_repository(tmp_path)
    state, _guest = _private_state(tmp_path, root)
    temporary = Path(state.directory) / "tmp"
    staging = temporary / "sync-owned"
    staging.mkdir()
    saved = temporary.with_name("tmp-saved")
    temporary.rename(saved)
    temporary.symlink_to(saved, target_is_directory=True)

    import libresbx.git_return as git_return

    with pytest.raises(GitWorkspaceError, match="not a real directory"):
        git_return._guarded_remove_staging(state, str(staging))

    assert (saved / staging.name).is_dir()


def test_stale_update_lease_blocks_real_atomic_rewind(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("first\n")
    _git(guest, "commit", "-qam", "first")
    synchronize_generation(state, transport)
    (guest / "tracked").write_text("second\n")
    _git(guest, "commit", "-qam", "second")
    destination = _landing_ref(state, "main")

    from libresbx.git_return import SyncDependencies

    racing = _RaceBeforePush(
        lambda: _git(state.manifest.landing_path, "update-ref", destination, seed)
    )
    with pytest.raises(GitWorkspaceError, match="stale info|atomic|push"):
        synchronize_generation(
            state, transport, dependencies=SyncDependencies(run=racing)
        )

    assert racing.mutated is True
    assert _git(state.manifest.landing_path, "rev-parse", destination) == seed


def test_stale_create_lease_blocks_real_atomic_publication(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("main changed\n")
    _git(guest, "commit", "-qam", "main changed")
    synchronize_generation(state, transport)
    _git(guest, "checkout", "-qb", "feature")
    (guest / "feature").write_text("feature\n")
    _git(guest, "add", "feature")
    _git(guest, "commit", "-qm", "feature")
    destination = _landing_ref(state, "feature")
    existing = _git(
        state.manifest.landing_path, "rev-parse", _landing_ref(state, "main")
    )

    from libresbx.git_return import SyncDependencies

    racing = _RaceBeforePush(
        lambda: _git(state.manifest.landing_path, "update-ref", destination, existing)
    )
    with pytest.raises(GitWorkspaceError, match="stale info|atomic|push"):
        synchronize_generation(
            state, transport, dependencies=SyncDependencies(run=racing)
        )

    assert _git(state.manifest.landing_path, "rev-parse", destination) == existing


def test_stale_deletion_lease_blocks_real_atomic_publication(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("main changed\n")
    _git(guest, "commit", "-qam", "main changed")
    _git(guest, "checkout", "-qb", "feature")
    (guest / "feature").write_text("feature\n")
    _git(guest, "add", "feature")
    _git(guest, "commit", "-qm", "feature")
    _git(guest, "checkout", "-q", "main")
    synchronize_generation(state, transport)
    _git(guest, "branch", "-D", "feature")
    destination = _landing_ref(state, "feature")
    external = _git(
        state.manifest.landing_path, "rev-parse", _landing_ref(state, "main")
    )

    from libresbx.git_return import SyncDependencies

    racing = _RaceBeforePush(
        lambda: _git(state.manifest.landing_path, "update-ref", destination, external)
    )
    with pytest.raises(GitWorkspaceError, match="stale info|atomic|push"):
        synchronize_generation(
            state, transport, dependencies=SyncDependencies(run=racing)
        )

    assert _git(state.manifest.landing_path, "rev-parse", destination) == external


def test_existing_landing_has_no_fallible_step_after_receive_commit(tmp_path, monkeypatch):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("first\n")
    _git(guest, "commit", "-qam", "first")
    synchronize_generation(state, transport)
    (guest / "tracked").write_text("second\n")
    _git(guest, "commit", "-qam", "second")
    second = _git(guest, "rev-parse", "HEAD")

    import libresbx.git_return as git_return

    original = git_return._harden_tree

    def reject_post_receive_hardening(path):
        if path == state.manifest.landing_path:
            raise AssertionError("fallible hardening ran after receive commit")
        return original(path)

    monkeypatch.setattr(git_return, "_harden_tree", reject_post_receive_hardening)

    result = synchronize_generation(state, transport)

    assert result.changed is True
    assert _git(
        state.manifest.landing_path, "rev-parse", _landing_ref(state, "main")
    ) == second


def test_lock_open_rejects_symlinked_state_ancestor_without_creating_lock(tmp_path):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    sandboxes = Path(state.directory).parent
    saved = sandboxes.with_name("sandboxes-saved-before-lock")
    sandboxes.rename(saved)
    sandboxes.symlink_to(saved, target_is_directory=True)
    retained_generation = saved / state.manifest.sandbox_name

    with pytest.raises(GitWorkspaceError, match="not a real directory"):
        synchronize_generation(state, transport)

    assert not (retained_generation / "locks" / "sync.lock").exists()


def test_exact_seed_fast_path_retries_then_deletes_only_after_stable_second_read(
    tmp_path, monkeypatch
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("changed\n")
    _git(guest, "commit", "-qam", "changed")
    changed_oid = _git(guest, "rev-parse", "HEAD")
    synchronize_generation(state, transport)
    seed = state.manifest.seed_heads
    changed = (SeedHead("refs/heads/main", changed_oid),)
    advertisements = iter((seed, changed, seed, seed))

    import libresbx.git_return as git_return

    monkeypatch.setattr(
        git_return,
        "_advertise",
        lambda *_args, **_kwargs: next(advertisements),
    )

    result = synchronize_generation(state, transport)

    assert result.changed is True
    assert not Path(state.manifest.landing_path).exists()


def test_persistently_racing_exact_seed_fast_path_preserves_landing(
    tmp_path, monkeypatch
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("changed\n")
    _git(guest, "commit", "-qam", "changed")
    changed_oid = _git(guest, "rev-parse", "HEAD")
    synchronize_generation(state, transport)
    seed = state.manifest.seed_heads
    changed = (SeedHead("refs/heads/main", changed_oid),)
    advertisements = iter((seed, changed, seed, changed))

    import libresbx.git_return as git_return

    monkeypatch.setattr(
        git_return,
        "_advertise",
        lambda *_args, **_kwargs: next(advertisements),
    )

    with pytest.raises(GitWorkspaceError, match="kept changing"):
        synchronize_generation(state, transport)

    assert Path(state.manifest.landing_path).is_dir()
    assert _git(
        state.manifest.landing_path, "rev-parse", _landing_ref(state, "main")
    ) == changed_oid
