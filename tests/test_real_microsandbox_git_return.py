"""Opt-in release proof for the real Microsandbox Git isolation boundary."""

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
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
    with tempfile.TemporaryDirectory(
        prefix=".lbx-live-mask-", dir=Path(__file__).resolve().parent
    ) as directory:
        yield Path(directory)


@pytest.fixture
def real_non_git_project():
    with tempfile.TemporaryDirectory(
        prefix=".lbx-live-nongit-", dir=Path(__file__).resolve().parents[2]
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
    image = os.environ.get("LIBRESBX_TEST_MSB_IMAGE", "node:22-bookworm")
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


def _landing_path(output: str) -> Path:
    prefix = "Git landing updated: "
    matches = [line.removeprefix(prefix) for line in output.splitlines() if line.startswith(prefix)]
    assert len(matches) == 1, output
    return Path(matches[0])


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
        "--no-git-isolation",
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
            "--no-git-isolation",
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


def test_real_isolated_git_copy_return_remove_relaunch_and_explicit_promotion(
    tmp_path,
):
    msb, msb_home, image = _runtime_inputs()
    environment = _environment(tmp_path, msb, msb_home, image)
    project = tmp_path / "private-project"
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
    script = (
        "set -eu; "
        "test -L outside-link; "
        f"test \"$(readlink outside-link)\" = {shlex.quote(str(outside))}; "
        "if cat outside-link >/dev/null 2>&1; then exit 91; fi; "
        "printf 'guest commit\\n' > tracked; "
        "git config user.name 'Guest Test'; "
        "git config user.email guest@example.invalid; "
        "git add tracked; git commit -qm guest"
    )
    preview = _cli(project, environment, "--dry-run", "--no-net", "/bin/sh", "-c", script)
    sandbox_name = _sandbox_name(preview)
    _preflight(msb, cwd=tmp_path, environment=environment, sandbox_name=sandbox_name)

    try:
        executed = _cli(project, environment, "--no-net", "/bin/sh", "-c", script)
        assert executed.returncode == 0, (executed.stdout, executed.stderr)
        landing = _landing_path(executed.stdout)
        refs = _git(
            landing,
            "for-each-ref",
            "--format=%(refname)",
            "refs/remotes/",
        ).splitlines()
        assert len(refs) == 1 and refs[0].endswith("/main")
        guest_oid = _git(landing, "rev-parse", refs[0])
        first_session = refs[0].split("/", 3)[2].removeprefix("sbx-")

        assert _git(project, "rev-parse", "HEAD") == seed
        assert (project / "tracked").read_text() == "host seed\n"
        assert (project / "outside-link").is_symlink()
        assert outside.read_text() == "must not enter guest\n"

        removed = _cli(project, environment, "rm", sandbox_name)
        assert removed.returncode == 0, (removed.stdout, removed.stderr)
        assert f"Retained Git landing after removal: {landing}" in removed.stdout
        assert landing.is_dir()
        active_root = Path(environment["XDG_STATE_HOME"]) / "libresbx" / "sandboxes"
        assert not list(active_root.glob("*/*/manifest.json"))

        _git(project, "fetch", "--no-tags", "--", str(landing), f"{refs[0]}:{refs[0]}")
        assert _git(project, "rev-parse", refs[0]) == guest_oid
        assert _git(project, "rev-parse", "HEAD") == seed
        assert (project / "tracked").read_text() == "host seed\n"

        relaunched = _cli(project, environment, "--no-net", "/bin/true")
        assert relaunched.returncode == 0, (relaunched.stdout, relaunched.stderr)
        manifests = list(active_root.glob("*/*/manifest.json"))
        assert len(manifests) == 1
        second_session = json.loads(manifests[0].read_text())["session_id"]
        assert second_session != first_session
        assert landing.is_dir()

        removed_again = _cli(project, environment, "rm", sandbox_name)
        assert removed_again.returncode == 0, (
            removed_again.stdout,
            removed_again.stderr,
        )
        assert landing.is_dir()
        assert not list(active_root.glob("*/*/manifest.json"))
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
        "--no-git-isolation",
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
            "--no-git-isolation",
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
        assert "guest can modify host files directly" in executed.stderr
    finally:
        _cleanup_exact_sandbox(
            msb,
            cwd=tmp_path,
            environment=environment,
            sandbox_name=sandbox_name,
        )


@pytest.mark.parametrize("git_worktree", [False, True])
def test_real_live_launch_skips_absent_masks_without_host_creation(
    tmp_path, real_live_project, real_non_git_project, git_worktree
):
    msb, msb_home, image = _runtime_inputs()
    environment = _environment(tmp_path, msb, msb_home, image)
    project = real_live_project if git_worktree else real_non_git_project
    arguments = []
    if git_worktree:
        _git(project, "init", "-q", "-b", "main")
        arguments.append("--no-git-isolation")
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
    assert "Absent denylist paths are not protected" in preview.stderr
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
