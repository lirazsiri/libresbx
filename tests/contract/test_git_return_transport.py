"""Real Git 2.43 transport/publication contracts for guest return."""

import builtins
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
    StateLayout,
    SyncDependencies,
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
    tmp_path,
    guest,
    expected_guest_root="/sandboxed-git/host",
    directory=None,
    expected_home=None,
    expected_msb_home=None,
    command_log=None,
):
    tool_directory = tmp_path if directory is None else directory
    tool_directory.mkdir(parents=True, exist_ok=True)
    executable = tool_directory / "fake-msb%tool"
    upload_log = (
        f"open({str(command_log)!r}, 'a').write('fetch\\n')"
        if command_log is not None
        else "pass"
    )
    probe_log = (
        f"open({str(command_log)!r}, 'a').write('probe\\n')"
        if command_log is not None
        else "pass"
    )
    executable.write_text(
        "#!/usr/bin/python3\n"
        "import os, sys\n"
        f"assert {expected_home!r} is None or os.environ.get('HOME') == "
        f"{expected_home!r}\n"
        f"assert {expected_msb_home!r} is None or os.environ.get('MSB_HOME') == "
        f"{expected_msb_home!r}\n"
        "upload = [sys.argv[0], 'exec', '--quiet', '--stream', 'sbx-test', "
        f"'--', '/usr/bin/git-upload-pack', {expected_guest_root!r}]\n"
        "probe = [sys.argv[0], 'exec', '--no-tty', '--quiet', '--timeout', "
        "'5s', '--env', 'GIT_OPTIONAL_LOCKS=0', '--env', "
        "'GIT_CONFIG_NOSYSTEM=1', '--env', 'GIT_CONFIG_GLOBAL=/dev/null', "
        "'--env', 'GIT_TERMINAL_PROMPT=0', '--env', 'LC_ALL=C', "
        f"'--workdir', {expected_guest_root!r}, 'sbx-test', '--', 'git', "
        f"'-C', {expected_guest_root!r}, 'for-each-ref', "
        "'--format=%(objectname)%00%(refname)', 'refs/heads']\n"
        "if sys.argv == upload:\n"
        f"    {upload_log}\n"
        f"    os.execv('/usr/bin/git-upload-pack', "
        f"['git-upload-pack', {str(guest)!r}])\n"
        "if sys.argv == probe:\n"
        f"    {probe_log}\n"
        f"    os.execv('/usr/bin/git', ['git', '-C', {str(guest)!r}, "
        "'for-each-ref', '--format=%(objectname)%00%(refname)', 'refs/heads'])\n"
        "raise AssertionError(sys.argv)\n"
    )
    executable.chmod(0o700)
    return str(executable)


def _transport(tmp_path, guest, guest_root="/sandboxed-git/host"):
    return GuestGitTransport(
        _fake_msb(tmp_path, guest, guest_root),
        "sbx-test",
        guest_root,
        python_executable=sys.executable,
    )


def _diagnostic_msb(tmp_path, diagnostic):
    executable = tmp_path / "hostile-diagnostic-msb"
    executable.write_text(
        "#!/usr/bin/python3\n"
        "import sys\n"
        f"sys.stderr.write({diagnostic!r})\n"
        "raise SystemExit(9)\n"
    )
    executable.chmod(0o700)
    return str(executable)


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


def test_generation_synchronization_uses_persisted_direct_prefix(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    state, guest = _private_state(tmp_path, root)

    result = synchronize_generation(state, _transport(tmp_path, guest))

    assert result.prefix == state.manifest.remote_tracking_prefix
    assert not result.changed
    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        f"{result.prefix.namespace}/main",
    ) == ""


def test_generation_sync_reuses_with_non_utf8_host_head(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "refs/heads/main")
    state, guest = _private_state(tmp_path, root)
    if sys.platform == "darwin":
        for repository in (root, guest):
            _git(repository, "refs", "migrate", "--ref-format=reftable")
    raw_host_head = b"refs/heads/raw-\xff"
    subprocess.run(
        (
            b"git",
            b"-C",
            os.fsencode(root),
            b"update-ref",
            raw_host_head,
            seed.encode("ascii"),
        ),
        check=True,
        capture_output=True,
    )
    command_log = tmp_path / "guest-commands"
    transport = GuestGitTransport(
        _fake_msb(tmp_path, guest, command_log=command_log),
        "sbx-test",
        state.manifest.guest_root,
        python_executable=sys.executable,
    )

    first = synchronize_generation(state, transport)
    second = synchronize_generation(state, transport)

    assert not first.changed
    assert not second.changed
    assert command_log.read_text().splitlines() == ["fetch", "probe"]
    assert (
        subprocess.run(
            (
                b"git",
                b"-C",
                os.fsencode(root),
                b"show-ref",
                b"--verify",
                raw_host_head,
            ),
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )


def test_direct_sync_omits_differently_named_ref_at_host_branch_tip(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "refs/heads/main")
    _git(root, "branch", "same-tip", seed)
    _git(root, "update-ref", "refs/remotes/upstream/same-tip", seed)
    _state, guest = _private_state(tmp_path, root)
    _git(guest, "branch", "guest-name", seed)
    _git(guest, "checkout", "--detach", "-q")
    _git(guest, "branch", "-D", "main")

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
    )

    assert not result.changed
    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        "refs/remotes/sbx",
    ) == ""
    assert _git(root, "rev-parse", "refs/heads/same-tip") == seed
    assert _git(root, "rev-parse", "refs/remotes/upstream/same-tip") == seed


def test_direct_sync_removes_guest_main_after_host_merge(tmp_path):
    root = _seed_repository(tmp_path)
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    (guest / "tracked").write_text("guest\n")
    _git(guest, "commit", "-qam", "guest change")
    guest_main = _git(guest, "rev-parse", "HEAD")
    (root / "host-only").write_text("host\n")
    _git(root, "add", "host-only")
    _git(root, "commit", "-qm", "host change")

    first = direct_sync_guest_heads(str(root), prefix, transport)

    remote_main = _direct_ref(prefix, "main")
    assert first.updated == (
        DirectSyncRef(os.fsencode(remote_main), None, guest_main),
    )
    _git(root, "merge", "--no-ff", "-m", "merge guest main", remote_main)

    second = direct_sync_guest_heads(str(root), prefix, transport)

    assert second.removed == (
        DirectSyncRef(os.fsencode(remote_main), guest_main, None),
    )
    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        prefix.namespace,
    ) == ""


def test_direct_sync_uses_transport_state_environment_not_process_globals(
    tmp_path, monkeypatch
):
    root = _seed_repository(tmp_path)
    _state, guest = _private_state(tmp_path, root)
    selected_home = str(tmp_path / "selected-home")
    selected_msb_home = str(tmp_path / "selected-msb-home")
    monkeypatch.setenv("HOME", str(tmp_path / "ambient-home"))
    monkeypatch.setenv("MSB_HOME", str(tmp_path / "ambient-msb-home"))
    transport = GuestGitTransport(
        _fake_msb(
            tmp_path,
            guest,
            expected_home=selected_home,
            expected_msb_home=selected_msb_home,
        ),
        "sbx-test",
        "/sandboxed-git/host",
        python_executable=sys.executable,
        home=selected_home,
        msb_home=selected_msb_home,
    )

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), transport
    )

    assert not result.changed


def test_generation_synchronization_accepts_long_ref_after_fetch_and_on_reuse(
    tmp_path,
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    if sys.platform == "darwin":
        for repository in (root, guest):
            _git(repository, "refs", "migrate", "--ref-format=reftable")
    seed = _git(guest, "rev-parse", "HEAD")
    (guest / "tracked").write_text("long branch\n")
    _git(guest, "commit", "-qam", "long branch")
    oid = _git(guest, "rev-parse", "HEAD")
    _git(guest, "reset", "--hard", seed)
    branch = "/".join(
        f"segment-{index:02d}-" + ("x" * 90) for index in range(11)
    )
    guest_ref = f"refs/heads/{branch}"
    destination = f"{state.manifest.remote_tracking_prefix.namespace}/{branch}"
    assert len(os.fsencode(destination)) > SyncLimits().ref_name_bytes
    _git(guest, "update-ref", guest_ref, oid)

    first = synchronize_generation(state, _transport(tmp_path, guest))

    assert DirectSyncRef(os.fsencode(destination), None, oid) in first.updated
    assert _git(root, "rev-parse", destination) == oid

    second = synchronize_generation(state, _transport(tmp_path, guest))

    assert not second.changed


def test_generation_synchronization_unchanged_fast_path_uses_only_digest_probes(
    tmp_path,
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    command_log = tmp_path / "msb-commands"
    transport = GuestGitTransport(
        _fake_msb(tmp_path, guest, command_log=command_log),
        "sbx-test",
        "/sandboxed-git/host",
        python_executable=sys.executable,
    )

    first = synchronize_generation(state, transport)
    first_commands = command_log.read_text().splitlines()

    def reject_full_sync(argv, **_kwargs):
        pytest.fail(f"unchanged synchronization ran fallback Git: {argv}")

    second = synchronize_generation(
        state,
        transport,
        dependencies=SyncDependencies(run=reject_full_sync),
    )
    second_commands = command_log.read_text().splitlines()

    assert first_commands == ["fetch"]
    assert second_commands == ["fetch", "probe"]
    assert first.changed is False
    assert second.changed is False
    sync_state = Path(state.sync_state_path)
    assert sync_state.stat().st_mode & 0o777 == 0o600
    assert sync_state.stat().st_size < 1024


def test_generation_synchronization_ref_map_changes_fallback_and_converge(
    tmp_path,
):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)
    command_log = tmp_path / "msb-commands"
    transport = GuestGitTransport(
        _fake_msb(tmp_path, guest, command_log=command_log),
        "sbx-test",
        "/sandboxed-git/host",
        python_executable=sys.executable,
    )
    prefix = state.manifest.remote_tracking_prefix
    destination = f"{prefix.namespace}/topic"

    synchronize_generation(state, transport)
    seed = _git(guest, "rev-parse", "HEAD")
    (guest / "tracked").write_text("guest topic\n")
    _git(guest, "commit", "-qam", "guest topic")
    first_topic = _git(guest, "rev-parse", "HEAD")
    _git(guest, "branch", "topic")
    _git(guest, "reset", "--hard", seed)
    created = synchronize_generation(state, transport)
    assert DirectSyncRef(os.fsencode(destination), None, first_topic) in created.updated
    assert _git(root, "rev-parse", destination) == first_topic

    _git(guest, "checkout", "topic")
    (guest / "tracked").write_text("moved topic\n")
    _git(guest, "commit", "-qam", "move topic")
    moved_topic = _git(guest, "rev-parse", "HEAD")
    _git(guest, "checkout", "main")
    moved = synchronize_generation(state, transport)
    assert DirectSyncRef(
        os.fsencode(destination), first_topic, moved_topic
    ) in moved.updated

    _git(guest, "branch", "-D", "topic")
    removed = synchronize_generation(state, transport)
    assert DirectSyncRef(os.fsencode(destination), moved_topic, None) in removed.removed
    assert _git(root, "for-each-ref", "--format=%(refname)", destination) == ""

    host_tree = _git(root, "rev-parse", "HEAD^{tree}")
    host_commit = subprocess.run(
        ("git", "-C", str(root), "commit-tree", host_tree, "-m", "host move"),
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
    _git(root, "update-ref", "refs/heads/main", host_commit)
    synchronize_generation(state, transport)

    _git(root, "update-ref", destination, host_commit)
    repaired = synchronize_generation(state, transport)
    assert DirectSyncRef(os.fsencode(destination), host_commit, None) in repaired.removed
    assert _git(root, "for-each-ref", "--format=%(refname)", destination) == ""

    blob = subprocess.run(
        ("git", "-C", str(guest), "hash-object", "-w", "--stdin"),
        input="non-commit ref\n",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    (guest / ".git" / "refs" / "heads" / "blob-ref").write_text(blob + "\n")
    non_commit = synchronize_generation(state, transport)
    blob_destination = f"{prefix.namespace}/blob-ref"
    assert DirectSyncRef(os.fsencode(blob_destination), None, blob) in non_commit.updated
    assert _git(root, "cat-file", "-t", blob_destination) == "blob"
    unchanged = synchronize_generation(state, transport)
    assert unchanged.changed is False

    commands = command_log.read_text().splitlines()
    assert commands.count("fetch") == 7
    assert commands[-1] == "probe"


def test_generation_synchronization_never_performs_seed_io(tmp_path, monkeypatch):
    root = _seed_repository(tmp_path)
    state, guest = _private_state(tmp_path, root)

    def reject_seed_path(path):
        try:
            value = os.fsdecode(os.fspath(path))
        except TypeError:
            return
        if "seed.git" in value:
            pytest.fail(f"synchronization performed seed I/O: {value}")

    real_open = builtins.open
    real_os_open = os.open
    real_lstat = os.lstat
    real_walk = os.walk

    def guarded_open(path, *args, **kwargs):
        reject_seed_path(path)
        return real_open(path, *args, **kwargs)

    def guarded_os_open(path, *args, **kwargs):
        reject_seed_path(path)
        return real_os_open(path, *args, **kwargs)

    def guarded_lstat(path, *args, **kwargs):
        reject_seed_path(path)
        return real_lstat(path, *args, **kwargs)

    def guarded_walk(path, *args, **kwargs):
        reject_seed_path(path)
        return real_walk(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    monkeypatch.setattr(os, "lstat", guarded_lstat)
    monkeypatch.setattr(os, "walk", guarded_walk)

    result = synchronize_generation(state, _transport(tmp_path, guest))

    assert result.prefix == state.manifest.remote_tracking_prefix


def test_direct_fetch_mirrors_create_advance_rewrite_and_delete(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    host_before = _host_snapshot_with_fetch_head_sentinel(root)
    created = direct_sync_guest_heads(str(root), prefix, transport)
    assert created.updated == ()
    assert created.removed == ()
    assert _host_snapshot(root) == host_before

    (guest / "tracked").write_text("advance\n")
    _git(guest, "commit", "-qam", "advance")
    advanced_oid = _git(guest, "rev-parse", "HEAD")
    advanced = direct_sync_guest_heads(str(root), prefix, transport)
    assert advanced.updated == (
        DirectSyncRef(
            os.fsencode(_direct_ref(prefix, "main")), None, advanced_oid
        ),
    )
    assert _host_snapshot(root) == host_before

    _git(guest, "reset", "--hard", seed)
    rewritten = direct_sync_guest_heads(str(root), prefix, transport)
    assert rewritten.removed == (
        DirectSyncRef(
            os.fsencode(_direct_ref(prefix, "main")), advanced_oid, None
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
    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        _direct_ref(prefix, "main"),
    ) == ""
    assert _host_snapshot(root) == host_before


def test_direct_fetch_omits_and_removes_branches_merged_into_guest_main(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    if sys.platform == "darwin":
        for repository in (root, guest):
            _git(repository, "refs", "migrate", "--ref-format=reftable")
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    _git(guest, "branch", "already-merged", "main")
    raw_merged = b"refs/heads/already-merged-\xff"
    subprocess.run(
        (
            b"git",
            b"-C",
            os.fsencode(guest),
            b"update-ref",
            raw_merged,
            seed.encode("ascii"),
        ),
        check=True,
        capture_output=True,
    )

    first = direct_sync_guest_heads(str(root), prefix, transport)

    assert first.updated == ()
    assert (
        subprocess.run(
            (
                "git",
                "-C",
                str(root),
                "show-ref",
                "--verify",
                "--quiet",
                _direct_ref(prefix, "already-merged"),
            )
        ).returncode
        == 1
    )
    assert (
        subprocess.run(
            (
                b"git",
                b"-C",
                os.fsencode(root),
                b"show-ref",
                b"--verify",
                b"--quiet",
                b"refs/remotes/sbx/already-merged-\xff",
            )
        ).returncode
        == 1
    )

    _git(guest, "checkout", "-qb", "topic")
    (guest / "tracked").write_text("topic\n")
    _git(guest, "commit", "-qam", "topic")
    topic = _git(guest, "rev-parse", "HEAD")
    _git(guest, "checkout", "-q", "main")
    unmerged = direct_sync_guest_heads(str(root), prefix, transport)
    assert unmerged.updated == (
        DirectSyncRef(os.fsencode(_direct_ref(prefix, "topic")), None, topic),
    )

    _git(guest, "merge", "--ff-only", "topic")
    merged = direct_sync_guest_heads(str(root), prefix, transport)

    assert merged.updated == (
        DirectSyncRef(os.fsencode(_direct_ref(prefix, "main")), None, topic),
    )
    assert merged.removed == (
        DirectSyncRef(os.fsencode(_direct_ref(prefix, "topic")), topic, None),
    )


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
    if sys.platform == "darwin":
        for repository in (root, guest):
            _git(repository, "refs", "migrate", "--ref-format=reftable")
    raw_head = b"refs/heads/raw-\xff"
    (guest / "tracked").write_text("unmerged raw branch\n")
    _git(guest, "commit", "-qam", "unmerged raw branch")
    raw_oid = _git(guest, "rev-parse", "HEAD")
    _git(guest, "reset", "--hard", seed)
    subprocess.run(
        (
            b"git",
            b"-C",
            os.fsencode(guest),
            b"update-ref",
            raw_head,
            raw_oid.encode("ascii"),
        ),
        check=True,
        capture_output=True,
    )
    host_before = _host_snapshot_with_fetch_head_sentinel(root)

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
    )

    assert (
        DirectSyncRef(b"refs/remotes/sbx/raw-\xff", None, raw_oid)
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


def test_direct_fetch_reports_large_ref_set_within_protocol_limit(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    (root / "tracked").write_text("guest-only\n")
    _git(root, "commit", "-qam", "guest-only")
    guest_only = _git(root, "rev-parse", "HEAD")
    _git(root, "reset", "--hard", seed)
    _state, guest = _private_state(tmp_path, root)
    limits = SyncLimits()
    names = tuple(f"{index:04d}-" + ("x" * 235) for index in range(3508))
    _update_refs(
        root,
        (
            (f"refs/remotes/sbx/{name}", guest_only)
            for name in names[:3500]
        ),
    )
    _git(guest, "update-ref", "-d", "refs/heads/main")
    _update_refs(
        guest,
        ((f"refs/heads/{name}", guest_only) for name in names),
    )
    before_size = _ref_report_size(root, "refs/remotes/sbx")
    assert before_size < 1024 * 1024
    host_before = _host_snapshot_with_fetch_head_sentinel(root)

    result = direct_sync_guest_heads(
        str(root),
        RemoteTrackingPrefix("sbx"),
        _transport(tmp_path, guest),
        limits=limits,
    )

    after_size = _ref_report_size(root, "refs/remotes/sbx")
    assert 1024 * 1024 < after_size < limits.protocol_bytes
    assert result.updated == tuple(
            DirectSyncRef(
                os.fsencode(f"refs/remotes/sbx/{name}"),
                None,
                guest_only,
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

    with pytest.raises(GitWorkspaceError, match="resource limit"):
        direct_sync_guest_heads(
            str(root),
            prefix,
            transport,
            limits=limits,
        )

    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        _direct_ref(prefix, "main"),
    ) == ""
    assert _host_snapshot(root) == host_before


def test_guest_stderr_cannot_spoof_any_fetch_failure_category(tmp_path):
    root = _seed_repository(tmp_path)
    _state, _guest = _private_state(tmp_path, root)
    diagnostic = "\n".join(
        (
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
    )
    transport = GuestGitTransport(
        _diagnostic_msb(tmp_path, diagnostic),
        "sbx-test",
        "/workspace/project",
        python_executable=sys.executable,
    )

    with pytest.raises(GitWorkspaceError, match=r"\(transport\)"):
        direct_sync_guest_heads(
            str(root), RemoteTrackingPrefix("sbx"), transport
        )


def test_hostile_commit_subject_is_absent_from_direct_sync_output(tmp_path, capfd):
    root = _seed_repository(tmp_path)
    _state, guest = _private_state(tmp_path, root)
    hostile_subject = (
        "subject\x1b[31m No space left on device "
        "fatal: cannot lock ref fatal: protocol error: bad pack header"
    )
    (guest / "tracked").write_text("guest change\n")
    _git(guest, "add", "tracked")
    _git(guest, "commit", "-qm", hostile_subject)

    result = direct_sync_guest_heads(
        str(root), RemoteTrackingPrefix("sbx"), _transport(tmp_path, guest)
    )

    captured = capfd.readouterr()
    assert result.changed
    assert captured.out == ""
    assert captured.err == ""
    assert hostile_subject not in captured.out + captured.err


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

    with pytest.raises(GitWorkspaceError, match="object check"):
        direct_sync_guest_heads(str(root), prefix, transport)

    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        _direct_ref(prefix, "main"),
    ) == ""
    assert _host_snapshot(root) == host_before


def test_direct_fetch_ref_lock_failure_is_atomic(tmp_path):
    root = _seed_repository(tmp_path)
    seed = _git(root, "rev-parse", "HEAD")
    _state, guest = _private_state(tmp_path, root)
    prefix = RemoteTrackingPrefix("sbx")
    transport = _transport(tmp_path, guest)
    _git(guest, "checkout", "-qb", "feature")
    (guest / "tracked").write_text("feature\n")
    _git(guest, "commit", "-qam", "feature")
    _git(guest, "checkout", "-q", "main")
    direct_sync_guest_heads(str(root), prefix, transport)
    old_feature = _git(root, "rev-parse", _direct_ref(prefix, "feature"))
    (guest / "tracked").write_text("changed\n")
    _git(guest, "commit", "-qam", "changed")
    _git(guest, "branch", "-D", "feature")
    host_before = _host_snapshot_with_fetch_head_sentinel(root)
    lock = root / ".git" / "refs" / "remotes" / "sbx" / "main.lock"
    lock.write_text("occupied")
    try:
        with pytest.raises(GitWorkspaceError, match="ref transaction"):
            direct_sync_guest_heads(str(root), prefix, transport)
    finally:
        lock.unlink()

    assert _git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        _direct_ref(prefix, "main"),
    ) == ""
    assert _git(root, "rev-parse", _direct_ref(prefix, "feature")) == old_feature
    assert _host_snapshot(root) == host_before
