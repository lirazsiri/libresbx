"""Opt-in release proof for the real Microsandbox Git isolation boundary."""

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
PINNED_IMAGE = "docker/sandbox-templates:codex"
KNOWN_PREFLIGHT_DENIALS = (
    "/dev/kvm",
    "hardware virtualization is not available",
    "kvm is not available",
    "no such device",
    "operation not permitted",
    "permission denied",
    "requires linux",
    "virtualization is not supported",
)
MASK_FILES = (".mcp.json", ".git/config", ".git/config.worktree")
MASK_DIRECTORIES = (
    ".git/hooks",
    ".codex",
    ".claude",
    ".cursor",
    ".warp",
    ".vscode",
)


@pytest.fixture
def real_live_project():
    raw_home = os.environ.get("LIBRESBX_TEST_MSB_HOME")
    if not raw_home:
        pytest.skip(
            "real Git isolation proof requires explicit LIBRESBX_TEST_MSB_HOME"
        )
    with tempfile.TemporaryDirectory(
        prefix=".lbx-live-mask-", dir=Path(raw_home).resolve().parent
    ) as directory:
        yield Path(directory)


@pytest.fixture
def real_non_git_project():
    raw_home = os.environ.get("LIBRESBX_TEST_MSB_HOME")
    if not raw_home:
        pytest.skip(
            "real Git isolation proof requires explicit LIBRESBX_TEST_MSB_HOME"
        )
    with tempfile.TemporaryDirectory(
        prefix=".lbx-live-nongit-", dir=Path(raw_home).resolve().parent
    ) as directory:
        yield Path(directory)


def _git(path: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ("git", "-C", str(path), *arguments),
        check=False,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _runtime_inputs() -> tuple[Path, Path, str]:
    raw_msb = os.environ.get("LIBRESBX_TEST_MSB")
    if not raw_msb:
        pytest.skip("real Git isolation proof requires explicit LIBRESBX_TEST_MSB")
    raw_home = os.environ.get("LIBRESBX_TEST_MSB_HOME")
    if not raw_home:
        pytest.skip(
            "real Git isolation proof requires explicit LIBRESBX_TEST_MSB_HOME"
        )
    msb = Path(raw_msb)
    msb_home = Path(raw_home)
    if not msb.is_absolute() or not msb_home.is_absolute():
        pytest.fail("real Microsandbox inputs must be absolute paths")
    try:
        observed = msb.stat()
        resolved = msb.resolve(strict=True)
        home_resolved = msb_home.resolve(strict=True)
    except OSError as error:
        pytest.fail(f"real Microsandbox input is unavailable: {error}")
    if resolved != msb or home_resolved != msb_home:
        pytest.fail("real Microsandbox inputs must already be resolved")
    if not stat.S_ISREG(observed.st_mode) or not os.access(msb, os.X_OK):
        pytest.fail("LIBRESBX_TEST_MSB must name an executable regular file")
    image = os.environ.get("LIBRESBX_TEST_MSB_IMAGE", PINNED_IMAGE)
    if image != PINNED_IMAGE:
        pytest.fail(f"real Git isolation proof requires {PINNED_IMAGE}")
    return msb, msb_home, image


def _environment(tmp_path: Path, msb: Path, msb_home: Path, image: str) -> dict[str, str]:
    root = tmp_path / "runtime-environment"
    home = root / "home"
    exposed = home / ".local" / "bin" / "msb"
    root.mkdir(mode=0o700)
    home.mkdir(mode=0o700)
    exposed.parent.mkdir(parents=True, mode=0o700)
    exposed.symlink_to(msb)
    values = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(root / "xdg-config"),
        "XDG_CACHE_HOME": str(root / "xdg-cache"),
        "XDG_DATA_HOME": str(root / "xdg-data"),
        "XDG_STATE_HOME": str(root / "xdg-state"),
        "MSB_HOME": str(msb_home),
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(SOURCE_ROOT),
        "SBX_DEFAULT_IMAGE": image,
    }
    for key in (
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    ):
        directory = Path(values[key])
        directory.mkdir(parents=True, mode=0o700)
        directory.chmod(0o700)
    environment = os.environ.copy()
    environment.update(values)
    return environment


def _run(
    argv: tuple[str, ...] | list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = 900,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _cli(
    cwd: Path, environment: dict[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
    return _run(
        (sys.executable, "-m", "libresbx.cli", *arguments),
        cwd=cwd,
        environment=environment,
    )


def _cli_under_pty(
    cwd: Path, environment: dict[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
    script = shutil.which("script")
    if script is None:
        pytest.skip("real terminal regression requires util-linux script")
    command = shlex.join((sys.executable, "-m", "libresbx.cli", *arguments))
    return _run(
        (script, "-qefc", command, "/dev/null"),
        cwd=cwd,
        environment=environment,
    )


def _sandbox_name(preview: subprocess.CompletedProcess[str]) -> str:
    assert preview.returncode == 0, (preview.stdout, preview.stderr)
    create_line = preview.stdout.split("# create-if-missing\n", 1)[1].split(
        "\n\n", 1
    )[0]
    arguments = shlex.split(create_line)
    return arguments[arguments.index("--name") + 1]


def _preflight(
    msb: Path, *, cwd: Path, environment: dict[str, str], sandbox_name: str
) -> None:
    for description, command in (
        ("doctor", (str(msb), "doctor")),
        ("list", (str(msb), "list", "--format", "json")),
    ):
        result = _run(command, cwd=cwd, environment=environment, timeout=120)
        if result.returncode != 0:
            evidence = f"{result.stdout}\n{result.stderr}".casefold()
            if any(reason in evidence for reason in KNOWN_PREFLIGHT_DENIALS):
                pytest.skip(
                    f"real Microsandbox {description} preflight denied: {evidence}"
                )
            pytest.fail(
                f"real Microsandbox {description} preflight failed: "
                f"exit={result.returncode}, stdout={result.stdout!r}, "
                f"stderr={result.stderr!r}"
            )
        if description == "list":
            records = json.loads(result.stdout)
            assert isinstance(records, list)
            names = {
                record.get("name") for record in records if isinstance(record, dict)
            }
            assert sandbox_name not in names


def _cleanup_exact_sandbox(
    msb: Path, *, cwd: Path, environment: dict[str, str], sandbox_name: str
) -> None:
    removal = _run(
        (str(msb), "rm", "--force", "--quiet", sandbox_name),
        cwd=cwd,
        environment=environment,
        timeout=180,
    )
    listing = _run(
        (str(msb), "list", "--format", "json"),
        cwd=cwd,
        environment=environment,
        timeout=120,
    )
    assert listing.returncode == 0, (
        f"cleanup list failed after rm exit={removal.returncode}: {listing.stderr}"
    )
    records = json.loads(listing.stdout)
    names = {record.get("name") for record in records if isinstance(record, dict)}
    assert sandbox_name not in names, (
        f"cleanup left {sandbox_name}; rm exit={removal.returncode}, "
        f"stderr={removal.stderr!r}"
    )


def _sync_prefix(output: str) -> str:
    matches = re.findall(
        r"^Git refs synchronized for .+ under (refs/remotes/[^:]+):$",
        output,
        flags=re.MULTILINE,
    )
    assert len(matches) == 1, output
    return matches[0]


def _install_msb_wrapper(
    environment: dict[str, str],
    msb: Path,
    *,
    capture_directory: Path | None = None,
    fail_rm_marker: Path | None = None,
) -> None:
    """Install a test-only pass-through executable at the discovery path."""

    exposed = Path(environment["HOME"]) / ".local" / "bin" / "msb"
    exposed.unlink()
    lines = ["#!/bin/bash", "set -o pipefail"]
    if fail_rm_marker is not None:
        lines.extend(
            (
                f"if [[ \"$1\" == rm && -e {shlex.quote(str(fail_rm_marker))} ]]; then",
                "  echo 'test-only forced removal failure' >&2",
                "  exit 97",
                "fi",
            )
        )
    if capture_directory is not None:
        capture_directory.mkdir(mode=0o700)
        lines.extend(
            (
                "for argument in \"$@\"; do",
                "  if [[ \"$argument\" == /usr/bin/git-upload-pack ]]; then",
                f"    {shlex.quote(str(msb))} \"$@\" | "
                f"/usr/bin/tee {shlex.quote(str(capture_directory))}/upload-pack.$$.protocol",
                "    exit \"${PIPESTATUS[0]}\"",
                "  fi",
                "done",
            )
        )
    lines.append(f"exec {shlex.quote(str(msb))} \"$@\"")
    exposed.write_text("\n".join(lines) + "\n")
    exposed.chmod(0o700)


def _observed_pack(capture_directory: Path) -> bytes:
    captures = list(capture_directory.glob("upload-pack.*.protocol"))
    assert captures
    packs = []
    for capture in captures:
        protocol = capture.read_bytes()
        capture.unlink()
        pack = _extract_pack(protocol)
        if pack:
            packs.append(pack)
    assert len(packs) <= 1, [len(pack) for pack in packs]
    return packs[0] if packs else b""


def _extract_pack(protocol: bytes) -> bytes:
    sideband = bytearray()
    cursor = 0
    while cursor + 4 <= len(protocol):
        header = protocol[cursor : cursor + 4]
        if any(byte not in b"0123456789abcdefABCDEF" for byte in header):
            break
        length = int(header, 16)
        cursor += 4
        if length in {0, 1, 2}:
            continue
        if length < 4 or cursor + length - 4 > len(protocol):
            break
        payload = protocol[cursor : cursor + length - 4]
        cursor += length - 4
        if payload.startswith(b"\x01"):
            sideband.extend(payload[1:])
    if sideband:
        start = sideband.find(b"PACK")
        assert start >= 0, sideband[:80]
        return bytes(sideband[start:])
    start = protocol.find(b"PACK")
    return b"" if start < 0 else protocol[start:]


def _decode_pack(
    object_database: Path, pack: bytes, *, expected_objects: set[str]
) -> set[str]:
    if not pack:
        assert not expected_objects
        return set()
    indexed = subprocess.run(
        ("git", "-C", str(object_database), "index-pack", "--stdin", "--fix-thin"),
        input=pack,
        check=False,
        capture_output=True,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(object_database),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )
    assert indexed.returncode == 0, indexed.stderr.decode(errors="replace")
    pack_hash = indexed.stdout.decode().strip().removeprefix("pack\t")
    index = object_database / "objects" / "pack" / f"pack-{pack_hash}.idx"
    verified = _git(object_database, "verify-pack", "-v", str(index))
    members = {
        fields[0]
        for line in verified.splitlines()
        if len(fields := line.split()) >= 2
        and len(fields[0]) in {40, 64}
        and all(character in "0123456789abcdef" for character in fields[0])
    }
    assert expected_objects <= members
    return members


def test_real_nonroot_codex_image_succeeds_under_pty_with_private_and_live_git(
    tmp_path, real_live_project
):
    msb, msb_home, _image = _runtime_inputs()
    codex_image = "docker/sandbox-templates:codex"
    environment = _environment(tmp_path, msb, msb_home, codex_image)
    project = real_live_project
    _git(project, "init", "-q", "-b", "main")
    (project / "tracked").write_text("host seed\n")
    _git(project, "add", "tracked")
    _git(
        project,
        "-c",
        "user.name=Host Test",
        "-c",
        "user.email=host@example.invalid",
        "commit",
        "-qm",
        "seed",
    )
    workload = (
        "set -eu; sibling=../.libresbx-parent-write-proof; "
        "trap 'rmdir \"$sibling\" 2>/dev/null || true' EXIT; "
        "test \"$(id -u)\" -ne 0; test -w .; "
        "mkdir \"$sibling\"; rmdir \"$sibling\"; trap - EXIT; "
        "git status --porcelain"
    )
    common = ("--template", codex_image, "/bin/sh", "-c", workload)
    private_preview = _cli(project, environment, "--dry-run", *common)
    live_preview = _cli(
        project,
        environment,
        "--dry-run",
        "--disable-git-isolation",
        *common,
    )
    names = (_sandbox_name(private_preview), _sandbox_name(live_preview))
    assert names[0] != names[1]
    for name in names:
        _preflight(msb, cwd=tmp_path, environment=environment, sandbox_name=name)

    try:
        private = _cli_under_pty(project, environment, *common)
        assert private.returncode == 0, (private.stdout, private.stderr)
        live = _cli_under_pty(
            project,
            environment,
            "--disable-git-isolation",
            *common,
        )
        assert live.returncode == 0, (live.stdout, live.stderr)
    finally:
        for name in names:
            _cleanup_exact_sandbox(
                msb,
                cwd=tmp_path,
                environment=environment,
                sandbox_name=name,
            )


def test_real_helloworld_direct_refs_cover_lifecycle_and_failed_removal(tmp_path):
    msb, msb_home, image = _runtime_inputs()
    environment = _environment(tmp_path, msb, msb_home, image)
    project = tmp_path / "helloworld"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    _git(project, "config", "user.name", "Host Test")
    _git(project, "config", "user.email", "host@example.invalid")
    (project / "tracked").write_text("host seed\n")
    outside = tmp_path / "outside-host-secret"
    outside.write_text("must not enter guest\n")
    (project / "outside-link").symlink_to(outside)
    _git(project, "add", "tracked", "outside-link")
    _git(project, "commit", "-qm", "seed")
    seed = _git(project, "rev-parse", "HEAD")
    _git(project, "update-ref", "refs/remotes/sbx/existing", seed)
    script = (
        "set -eu; "
        "test -L outside-link; "
        f"test \"$(readlink outside-link)\" = {shlex.quote(str(outside))}; "
        "if cat outside-link >/dev/null 2>&1; then exit 91; fi; "
        "printf 'guest commit\\n' > tracked; "
        "git config user.name 'Guest Test'; "
        "git config user.email guest@example.invalid; "
        "git add tracked; git commit -qm guest; "
        "git branch topic"
    )
    preview = _cli(project, environment, "--dry-run", "--no-net", "/bin/sh", "-c", script)
    sandbox_name = _sandbox_name(preview)
    _preflight(msb, cwd=tmp_path, environment=environment, sandbox_name=sandbox_name)
    removal_failure = tmp_path / "force-rm-failure"

    try:
        executed = _cli(project, environment, "--no-net", "/bin/sh", "-c", script)
        assert executed.returncode == 0, (executed.stdout, executed.stderr)
        assert "git-fetch" not in executed.stdout
        prefix = _sync_prefix(executed.stdout)
        assert prefix.startswith("refs/remotes/sbx-")
        refs = _git(
            project,
            "for-each-ref",
            "--format=%(refname)",
            prefix,
        ).splitlines()
        assert refs == [f"{prefix}/main", f"{prefix}/topic"]
        guest_oid = _git(project, "rev-parse", f"{prefix}/main")
        assert f"created {prefix}/main {guest_oid[:12]}" in executed.stdout
        assert {
            line.strip() for line in _git(project, "branch", "-r").splitlines()
        } == {
            "sbx/existing",
            f"{prefix.removeprefix('refs/remotes/')}/main",
            f"{prefix.removeprefix('refs/remotes/')}/topic",
        }
        assert _git(project, "log", "-1", "--format=%s", f"{prefix}/main") == "guest"
        assert "guest commit" in _git(project, "diff", f"{seed}..{prefix}/main", "--", "tracked")

        assert _git(project, "rev-parse", "HEAD") == seed
        assert (project / "tracked").read_text() == "host seed\n"
        assert (project / "outside-link").is_symlink()
        assert outside.read_text() == "must not enter guest\n"

        rewritten = _cli(
            project,
            environment,
            "exec",
            "-w",
            "/sandboxed-git/project",
            sandbox_name,
            "--",
            "bash",
            "-c",
            (
                f"git reset --hard {seed}; "
                "printf 'rebased guest commit\\n' >tracked; "
                "git add tracked; git commit -qm rebased"
            ),
        )
        assert rewritten.returncode == 0, (rewritten.stdout, rewritten.stderr)
        rewritten_oid = _git(project, "rev-parse", f"{prefix}/main")
        assert rewritten_oid != guest_oid
        ancestry = subprocess.run(
            ("git", "-C", str(project), "merge-base", "--is-ancestor", guest_oid, rewritten_oid),
            check=False,
        )
        assert ancestry.returncode == 1
        assert (
            f"updated {prefix}/main {guest_oid[:12]} -> {rewritten_oid[:12]}"
            in rewritten.stdout
        )
        assert _git(project, "log", "-1", "--format=%s", f"{prefix}/main") == "rebased"

        deleted = _cli(
            project,
            environment,
            "exec",
            "-w",
            "/sandboxed-git/project",
            sandbox_name,
            "--",
            "git",
            "branch",
            "-D",
            "topic",
        )
        assert deleted.returncode == 0, (deleted.stdout, deleted.stderr)
        assert f"removed {prefix}/topic {guest_oid[:12]}" in deleted.stdout
        assert _git(project, "for-each-ref", "--format=%(refname)", prefix) == (
            f"{prefix}/main"
        )

        active_root = Path(environment["XDG_STATE_HOME"]) / "libresbx" / "sandboxes"
        manifests = list(active_root.glob("*/manifest.json"))
        assert len(manifests) == 1
        _install_msb_wrapper(
            environment,
            msb,
            fail_rm_marker=removal_failure,
        )
        removal_failure.touch()
        failed_removal = _cli(project, environment, "rm", sandbox_name)
        assert failed_removal.returncode != 0
        assert "test-only forced removal failure" not in failed_removal.stderr
        assert manifests[0].is_file()
        assert _git(project, "rev-parse", f"{prefix}/main") == rewritten_oid
        listed = _run(
            (str(msb), "list", "--format", "json"),
            cwd=tmp_path,
            environment=environment,
            timeout=120,
        )
        assert sandbox_name in {
            record.get("name")
            for record in json.loads(listed.stdout)
            if isinstance(record, dict)
        }

        removal_failure.unlink()
        removed = _cli(project, environment, "rm", sandbox_name)
        assert removed.returncode == 0, (removed.stdout, removed.stderr)
        assert not manifests[0].exists()
        assert _git(project, "rev-parse", f"{prefix}/main") == rewritten_oid
    finally:
        _cleanup_exact_sandbox(
            msb,
            cwd=tmp_path,
            environment=environment,
            sandbox_name=sandbox_name,
        )


def test_real_upload_pack_is_incremental_and_unchanged_sync_has_no_pack(tmp_path):
    msb, msb_home, image = _runtime_inputs()
    environment = _environment(tmp_path, msb, msb_home, image)
    captures = tmp_path / "upload-pack-captures"
    _install_msb_wrapper(environment, msb, capture_directory=captures)
    project = tmp_path / "incremental-project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    _git(project, "config", "user.name", "Host Test")
    _git(project, "config", "user.email", "host@example.invalid")
    (project / "tracked").write_text("seed\n")
    _git(project, "add", "tracked")
    _git(project, "commit", "-qm", "seed")
    observer = tmp_path / "observer.git"
    _git(observer.parent, "init", "--bare", "-q", str(observer))
    _git(observer, "fetch", "-q", "--no-tags", str(project), "HEAD:refs/heads/seed")
    first_script = (
        "set -eu; "
        "git config user.name 'Guest Test'; "
        "git config user.email guest@example.invalid; "
        "head -c 4194304 /dev/urandom >large.bin; "
        "git add large.bin; git commit -qm large-first"
    )
    preview = _cli(project, environment, "--dry-run", "--no-net", "/bin/sh", "-c", first_script)
    sandbox_name = _sandbox_name(preview)
    _preflight(msb, cwd=tmp_path, environment=environment, sandbox_name=sandbox_name)

    try:
        first = _cli(project, environment, "--no-net", "/bin/sh", "-c", first_script)
        assert first.returncode == 0, (first.stdout, first.stderr)
        prefix = _sync_prefix(first.stdout)
        first_commit = _git(project, "rev-parse", f"{prefix}/main")
        first_blob = _git(project, "rev-parse", f"{prefix}/main:large.bin")
        first_pack = _observed_pack(captures)
        first_members = _decode_pack(
            observer,
            first_pack,
            expected_objects={first_commit, first_blob},
        )

        state_root = Path(environment["XDG_STATE_HOME"]) / "libresbx" / "sandboxes"
        git_directories = sorted(
            path.name for path in state_root.rglob("*.git") if path.is_dir()
        )
        assert git_directories == ["seed.git"]
        assert not list(state_root.rglob("sync.git"))
        assert not (state_root.parent / "landings").exists()

        second = _cli(
            project,
            environment,
            "exec",
            "-w",
            "/sandboxed-git/project",
            sandbox_name,
            "--",
            "bash",
            "-c",
            "printf 'small second\\n' >small.txt; git add small.txt; git commit -qm small-second",
        )
        assert second.returncode == 0, (second.stdout, second.stderr)
        second_commit = _git(project, "rev-parse", f"{prefix}/main")
        second_blob = _git(project, "rev-parse", f"{prefix}/main:small.txt")
        second_pack = _observed_pack(captures)
        second_members = _decode_pack(
            observer,
            second_pack,
            expected_objects={second_commit, second_blob},
        )
        assert {first_commit, first_blob}.isdisjoint(second_members)
        assert len(second_pack) < len(first_pack)
        assert first_members

        unchanged = _cli(
            project,
            environment,
            "exec",
            sandbox_name,
            "--",
            "true",
        )
        assert unchanged.returncode == 0, (unchanged.stdout, unchanged.stderr)
        assert "Git refs synchronized" not in unchanged.stdout
        third_pack = _observed_pack(captures)
        assert third_pack == b""
        assert _decode_pack(observer, third_pack, expected_objects=set()) == set()
    finally:
        _cleanup_exact_sandbox(
            msb,
            cwd=tmp_path,
            environment=environment,
            sandbox_name=sandbox_name,
        )


def test_real_live_masks_block_writes_without_host_mutation(
    tmp_path, real_live_project
):
    msb, msb_home, image = _runtime_inputs()
    environment = _environment(tmp_path, msb, msb_home, image)
    project = real_live_project
    _git(project, "init", "-q", "-b", "main")
    _git(project, "config", "user.name", "Host Test")
    _git(project, "config", "user.email", "host@example.invalid")
    (project / ".mcp.json").write_text("host mcp\n")
    (project / ".git" / "config.worktree").write_text("# host worktree config\n")
    for relative in MASK_DIRECTORIES:
        directory = project / relative
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "host-marker").write_text(f"host {relative}\n")
    (project / "unmasked").write_text("host unmasked\n")
    file_snapshot = {relative: (project / relative).read_bytes() for relative in MASK_FILES}
    directory_snapshot = {
        relative: sorted(
            (path.relative_to(project / relative).as_posix(), path.read_bytes())
            for path in (project / relative).rglob("*")
            if path.is_file()
        )
        for relative in MASK_DIRECTORIES
    }
    script = (
        "set -eu; "
        "for path in .mcp.json .git/config .git/config.worktree; do "
        "if printf hacked >\"$path\" 2>/dev/null; then exit 71; fi; done; "
        "for path in .git/hooks .codex .claude .cursor .warp .vscode; do "
        "if printf hacked >\"$path/guest-write\" 2>/dev/null; then exit 72; fi; done; "
        "printf 'guest unmasked\\n' > unmasked"
    )
    preview = _cli(
        project,
        environment,
        "--dry-run",
        "--disable-git-isolation",
        "--no-net",
        "/bin/sh",
        "-c",
        script,
    )
    sandbox_name = _sandbox_name(preview)
    assert "# launch-blocked:" not in preview.stderr
    _preflight(msb, cwd=tmp_path, environment=environment, sandbox_name=sandbox_name)

    try:
        executed = _cli(
            project,
            environment,
            "--disable-git-isolation",
            "--no-net",
            "/bin/sh",
            "-c",
            script,
        )
        assert {
            relative: (project / relative).read_bytes() for relative in MASK_FILES
        } == file_snapshot
        assert {
            relative: sorted(
                (path.relative_to(project / relative).as_posix(), path.read_bytes())
                for path in (project / relative).rglob("*")
                if path.is_file()
            )
            for relative in MASK_DIRECTORIES
        } == directory_snapshot
        assert executed.returncode == 0, (executed.stdout, executed.stderr)
        assert (project / "unmasked").read_text() == "guest unmasked\n"
        assert executed.stderr.count("Read-only file system") == len(MASK_FILES) + len(
            MASK_DIRECTORIES
        )
        assert (
            "# Warning: Git isolation is disabled; "
            "the sandbox can modify this repository.\n"
        ) in executed.stderr
    finally:
        _cleanup_exact_sandbox(
            msb,
            cwd=tmp_path,
            environment=environment,
            sandbox_name=sandbox_name,
        )


@pytest.mark.parametrize(
    ("git_worktree", "expected_warning"),
    [
        (
            False,
            "# Warning: This is a live-mounted host directory; "
            "the sandbox can modify it.\n",
        ),
        (
            True,
            "# Warning: Git isolation is disabled; "
            "the sandbox can modify this repository.\n",
        ),
    ],
)
def test_real_live_launch_skips_absent_masks_without_host_creation(
    tmp_path,
    real_live_project,
    real_non_git_project,
    git_worktree,
    expected_warning,
):
    msb, msb_home, image = _runtime_inputs()
    environment = _environment(tmp_path, msb, msb_home, image)
    project = real_live_project if git_worktree else real_non_git_project
    arguments = []
    if git_worktree:
        _git(project, "init", "-q", "-b", "main")
        arguments.append("--disable-git-isolation")
    absent = (project / ".mcp.json", project / ".codex")
    script = "test ! -e .mcp.json && test ! -e .codex"
    preview = _cli(
        project,
        environment,
        "--dry-run",
        *arguments,
        "--no-net",
        "/bin/sh",
        "-c",
        script,
    )
    sandbox_name = _sandbox_name(preview)
    assert preview.returncode == 0, (preview.stdout, preview.stderr)
    assert f"# mask-skipped absent file {absent[0]}" in preview.stdout
    assert f"# mask-skipped absent directory {absent[1]}" in preview.stdout
    assert expected_warning in preview.stderr
    _preflight(msb, cwd=tmp_path, environment=environment, sandbox_name=sandbox_name)

    try:
        executed = _cli(
            project,
            environment,
            *arguments,
            "--no-net",
            "/bin/sh",
            "-c",
            script,
        )
        assert executed.returncode == 0, (executed.stdout, executed.stderr)
        assert executed.stderr == expected_warning
        assert all(not path.exists() for path in absent)

        written = _cli(
            project,
            environment,
            *arguments,
            "--no-net",
            "/bin/sh",
            "-c",
            "mkdir .codex && printf guest >.mcp.json && printf guest >.codex/proof",
        )
        assert written.returncode == 0, (written.stdout, written.stderr)
        assert (project / ".mcp.json").read_text() == "guest"
        assert (project / ".codex" / "proof").read_text() == "guest"
    finally:
        _cleanup_exact_sandbox(
            msb,
            cwd=tmp_path,
            environment=environment,
            sandbox_name=sandbox_name,
        )
