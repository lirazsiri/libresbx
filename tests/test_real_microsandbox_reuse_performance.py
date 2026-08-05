"""Opt-in installed-artifact proof for stable Microsandbox reuse.

The six public nodes are deliberately inert unless LIBRESBX_REAL_REUSE=1. Once
enabled, every missing prerequisite is a failure, never a skip. The benchmark
uses only the Python standard library beyond pytest's test runner.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pytest


REAL_MODE = "LIBRESBX_REAL_REUSE"
MSB_EXECUTABLE = "LIBRESBX_TEST_MSB"
MSB_HOME = "LIBRESBX_TEST_MSB_HOME"
MSB_IMAGE = "LIBRESBX_TEST_MSB_IMAGE"
BASELINE_COMMIT = "2b984b19a3e68638e2d41ec1296ccbf26e06b55d"
PINNED_IMAGE = "docker/sandbox-templates:codex"
SAMPLES = 20
MAXIMUM_CANDIDATE_SECONDS = 0.350
SOURCE_ROOT = Path(__file__).resolve().parents[1]
COMMAND_TIMEOUT = 15 * 60.0
_ID_PATTERN = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class InstalledArtifact:
    commit: str
    source: Path
    python: Path
    sbx: Path


@dataclass(frozen=True)
class RealRuntime:
    msb: Path
    msb_home: Path
    image: str
    baseline: InstalledArtifact
    candidate: InstalledArtifact
    root: Path


@dataclass
class Profile:
    root: Path
    environment: dict[str, str]
    template: Path
    log: Path
    git_log: Path
    trace_log: Path
    fail_rm: Path


def _run(
    argv: Iterable[str | os.PathLike[str]],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = COMMAND_TIMEOUT,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        tuple(os.fspath(item) for item in argv),
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _require_success(
    result: subprocess.CompletedProcess[str], operation: str
) -> subprocess.CompletedProcess[str]:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )
    return result


def _required_resolved_path(variable: str, *, directory: bool) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        pytest.fail(f"{variable} is required when {REAL_MODE}=1")
    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"{variable} must be absolute: {raw!r}")
    try:
        resolved = path.resolve(strict=True)
        observed = resolved.stat()
    except OSError as error:
        pytest.fail(f"{variable} is unavailable: {raw!r}: {error}")
    if resolved != path:
        pytest.fail(f"{variable} must already be resolved: {path} -> {resolved}")
    valid = (
        stat.S_ISDIR(observed.st_mode)
        if directory
        else stat.S_ISREG(observed.st_mode) and os.access(resolved, os.X_OK)
    )
    if not valid:
        expected = "directory" if directory else "executable regular file"
        pytest.fail(f"{variable} must name an {expected}: {path}")
    return resolved


def _git(
    root: Path, *arguments: str, environment: dict[str, str] | None = None
) -> str:
    env = dict(os.environ if environment is None else environment)
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
    )
    result = _run(
        ("/usr/bin/git", "-C", root, *arguments),
        cwd=root,
        environment=env,
        timeout=180,
    )
    _require_success(result, f"git {' '.join(arguments)}")
    return result.stdout.strip()


def _resolve_commit(revision: str) -> str:
    result = _run(
        ("/usr/bin/git", "rev-parse", "--verify", f"{revision}^{{commit}}"),
        cwd=SOURCE_ROOT,
        environment=dict(os.environ),
        timeout=60,
    )
    _require_success(result, f"resolve source commit {revision}")
    commit = result.stdout.strip()
    assert _ID_PATTERN.fullmatch(commit), commit
    return commit


def _export_commit(commit: str, destination: Path) -> None:
    archive = subprocess.run(
        ("/usr/bin/git", "-C", str(SOURCE_ROOT), "archive", "--format=tar", commit),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=180,
    )
    assert archive.returncode == 0, archive.stderr.decode(errors="replace")
    destination.mkdir(mode=0o700)
    with tempfile.TemporaryFile() as stream:
        stream.write(archive.stdout)
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:") as bundle:
            # The archive comes from the trusted host repository. Avoid the
            # newer filter= API so this test keeps the project's Python 3.10
            # compatibility.
            bundle.extractall(destination)
    assert (destination / "pyproject.toml").is_file()


def _install_commit(commit: str, root: Path) -> InstalledArtifact:
    source = root / "source"
    venv = root / "venv"
    _export_commit(commit, source)
    setup_environment = dict(os.environ)
    setup_environment.pop("PYTHONPATH", None)
    setup_environment.update(
        {"PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_CACHE_DIR": "1"}
    )
    commands = (
        (sys.executable, "-m", "venv", "--system-site-packages", venv),
        (venv / "bin/python", "-c", "import setuptools, wheel"),
        (
            venv / "bin/python",
            "-m",
            "pip",
            "install",
            "--no-build-isolation",
            "--no-deps",
            source,
        ),
    )
    for index, command in enumerate(commands, start=1):
        result = _run(command, cwd=source, environment=setup_environment, timeout=300)
        _require_success(result, f"install {commit} step {index}")
    sbx = (venv / "bin/sbx").resolve(strict=True)
    python = (venv / "bin/python").resolve(strict=True)
    assert os.access(sbx, os.X_OK)
    return InstalledArtifact(commit, source, python, sbx)


def _json_result(result: subprocess.CompletedProcess[str], operation: str) -> object:
    _require_success(result, operation)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        pytest.fail(f"{operation} returned invalid JSON: {error}: {result.stdout!r}")


def _inventory(runtime: RealRuntime, environment: dict[str, str]) -> dict[str, dict]:
    result = _run(
        (runtime.msb, "list", "--format", "json"),
        cwd=runtime.root,
        environment=environment,
        timeout=120,
    )
    document = _json_result(result, "Microsandbox inventory")
    assert isinstance(document, list), document
    records = {}
    for item in document:
        assert isinstance(item, dict) and isinstance(item.get("name"), str), item
        records[item["name"]] = item
    return records


def _inspect(
    runtime: RealRuntime, environment: dict[str, str], name: str
) -> dict[str, object]:
    result = _run(
        (runtime.msb, "inspect", name, "--format", "json"),
        cwd=runtime.root,
        environment=environment,
        timeout=120,
    )
    document = _json_result(result, f"inspect {name}")
    assert isinstance(document, dict), document
    return document


def _profile(
    runtime: RealRuntime,
    root: Path,
    artifact: InstalledArtifact,
    *,
    template_text: str,
) -> Profile:
    assert not root.exists(), f"profile root must begin absent: {root}"
    root.mkdir(mode=0o700)
    directories = {
        "HOME": root / "home",
        "XDG_CONFIG_HOME": root / "xdg-config",
        "XDG_CACHE_HOME": root / "xdg-cache",
        "XDG_DATA_HOME": root / "xdg-data",
        "XDG_STATE_HOME": root / "xdg-state",
    }
    assert len(set(directories.values())) == len(directories)
    for directory in directories.values():
        directory.mkdir(mode=0o700)
        assert list(directory.iterdir()) == []
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700

    template = directories["XDG_CONFIG_HOME"] / "libresbx/templates/codex"
    template.parent.mkdir(parents=True, mode=0o700)
    template.write_text(template_text)
    command_dir = directories["HOME"] / ".local/bin"
    command_dir.mkdir(parents=True, mode=0o700)
    wrapper = command_dir / "msb"
    log = root / "msb.calls"
    git_log = root / "git.calls"
    trace_log = root / "combined.calls"
    fail_rm = root / "fail-rm"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"log={shlex.quote(str(log))}\n"
        f"trace={shlex.quote(str(trace_log))}\n"
        "{ for argument do printf '%s\\037' \"$argument\"; done; printf '\\n'; } >> \"$log\"\n"
        "{ printf 'provider\\037'; for argument do printf '%s\\037' \"$argument\"; done; printf '\\n'; } >> \"$trace\"\n"
        f"if test \"$1\" = rm && test -e {shlex.quote(str(fail_rm))}; then\n"
        "  printf 'test-only refresh removal failure\\n' >&2\n"
        "  exit 97\n"
        "fi\n"
        f"exec {shlex.quote(str(runtime.msb))} \"$@\"\n"
    )
    wrapper.chmod(0o700)
    git_wrapper = command_dir / "git"
    git_wrapper.write_text(
        "#!/bin/sh\n"
        f"log={shlex.quote(str(git_log))}\n"
        f"trace={shlex.quote(str(trace_log))}\n"
        "{ for argument do printf '%s\\037' \"$argument\"; done; printf '\\n'; } >> \"$log\"\n"
        "{ printf 'host-git\\037'; for argument do printf '%s\\037' \"$argument\"; done; printf '\\n'; } >> \"$trace\"\n"
        "exec /usr/bin/git \"$@\"\n"
    )
    git_wrapper.chmod(0o700)
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("OPENAI_API_KEY", None)
    environment.pop("ANTHROPIC_API_KEY", None)
    environment.update({key: str(value) for key, value in directories.items()})
    environment.update(
        {
            "MSB_HOME": str(runtime.msb_home),
            "PATH": f"{artifact.sbx.parent}:{command_dir}:/usr/bin:/bin",
            "SBX_DEFAULT_IMAGE": runtime.image,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
    )
    assert shutil.which("sbx", path=environment["PATH"]) == str(artifact.sbx)
    assert Path(shutil.which("msb", path=environment["PATH"]) or "").resolve() == wrapper
    return Profile(root, environment, template, log, git_log, trace_log, fail_rm)


def _project(root: Path) -> Path:
    project = root / "project"
    project.mkdir(parents=True, mode=0o700)
    _git(project, "init", "-q", "-b", "main")
    (project / "tracked").write_text("seed\n")
    _git(project, "add", "tracked")
    _git(
        project,
        "-c",
        "user.name=Reuse Test",
        "-c",
        "user.email=reuse@example.invalid",
        "commit",
        "-qm",
        "seed",
    )
    return project


def _cli(
    artifact: InstalledArtifact,
    profile: Profile,
    project: Path,
    *arguments: str,
    timeout: float = COMMAND_TIMEOUT,
) -> subprocess.CompletedProcess[str]:
    return _run(
        (artifact.sbx, *arguments),
        cwd=project,
        environment=profile.environment,
        timeout=timeout,
    )


def _timed_cli(
    artifact: InstalledArtifact,
    profile: Profile,
    project: Path,
    *arguments: str,
) -> tuple[float, subprocess.CompletedProcess[str]]:
    started = time.perf_counter_ns()
    result = _cli(artifact, profile, project, *arguments)
    return (time.perf_counter_ns() - started) / 1_000_000_000, result


def _direct(
    runtime: RealRuntime,
    profile: Profile,
    name: str,
    *command: str,
) -> subprocess.CompletedProcess[str]:
    return _run(
        (
            runtime.msb,
            "exec",
            "--no-tty",
            "--quiet",
            "--user",
            "root",
            name,
            "--",
            *command,
        ),
        cwd=runtime.root,
        environment=profile.environment,
        timeout=180,
    )


def _provider_event(
    calls: list[tuple[str, ...]], command: tuple[str, ...]
) -> tuple[str, ...]:
    matches = []
    for call in calls:
        if not call or call[0] != "exec" or "--" not in call:
            continue
        separator = call.index("--")
        if call[separator + 1 :] == command:
            matches.append(call)
    assert len(matches) == 1, (command, matches, calls)
    return matches[0]


def _replace_event_command(
    event: tuple[str, ...], *command: str
) -> tuple[str, ...]:
    separator = event.index("--")
    return (*event[: separator + 1], *command)


def _run_provider_event(
    runtime: RealRuntime,
    profile: Profile,
    event: tuple[str, ...],
) -> subprocess.CompletedProcess[str]:
    wrapper = Path(profile.environment["HOME"]) / ".local/bin/msb"
    return _run(
        (wrapper, *event),
        cwd=runtime.root,
        environment=profile.environment,
        timeout=180,
    )


def _new_name(
    before: dict[str, dict], after: dict[str, dict], operation: str
) -> str:
    created = set(after).difference(before)
    assert len(created) == 1, f"{operation} created {sorted(created)!r}"
    return created.pop()


def _creation_label(document: dict[str, object]) -> str | None:
    labels = document.get("labels")
    assert isinstance(labels, dict), document
    value = labels.get("sbx.creation")
    return value if isinstance(value, str) else None


def _reuse_identity(document: dict[str, object]) -> str | None:
    labels = document.get("labels")
    assert isinstance(labels, dict), document
    value = labels.get("sbx.reuse-identity")
    return value if isinstance(value, str) else None


def _assert_completed_preparation(
    profile: Profile, *, name: str, creation_label: str
) -> dict[str, object]:
    selections = list(Path(profile.environment["XDG_STATE_HOME"]).rglob("selections/*.json"))
    assert len(selections) == 1, selections
    document = json.loads(selections[0].read_text())
    assert isinstance(document, dict), document
    assert document.get("sandbox_name") == name, document
    completed = document.get("completed_preparation")
    assert isinstance(completed, dict), document
    assert completed.get("creation_label") == creation_label, completed
    revision = completed.get("preparation_revision")
    assert isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{64}", revision)
    return document


def _generation_manifest(profile: Profile, *, name: str) -> dict[str, object]:
    path = (
        Path(profile.environment["XDG_STATE_HOME"])
        / "libresbx"
        / "sandboxes"
        / name
        / "manifest.json"
    )
    document = json.loads(path.read_text())
    assert isinstance(document, dict), document
    assert document.get("sandbox_name") == name, document
    assert isinstance(document.get("guest_root"), str), document
    assert isinstance(document.get("remote_tracking_prefix"), str), document
    return document


def _calls(profile: Profile) -> list[tuple[str, ...]]:
    if not profile.log.exists():
        return []
    return [
        tuple(field for field in line.split("\x1f") if field)
        for line in profile.log.read_text().splitlines()
    ]


def _git_calls(profile: Profile) -> list[tuple[str, ...]]:
    if not profile.git_log.exists():
        return []
    return [
        tuple(field for field in line.split("\x1f") if field)
        for line in profile.git_log.read_text().splitlines()
    ]


def _combined_calls(profile: Profile) -> list[tuple[str, ...]]:
    if not profile.trace_log.exists():
        return []
    return [
        tuple(field for field in line.split("\x1f") if field)
        for line in profile.trace_log.read_text().splitlines()
    ]


def _json_calls(calls: list[tuple[str, ...]]) -> list[list[str]]:
    return [list(call) for call in calls]


def _clear_calls(profile: Profile) -> None:
    profile.log.write_text("")
    profile.git_log.write_text("")
    profile.trace_log.write_text("")


def _contains_upload_pack(calls: list[tuple[str, ...]]) -> bool:
    return any("/usr/bin/git-upload-pack" in call for call in calls)


def _pruning_calls(calls: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    return [
        call
        for call in calls
        if "for-each-ref" in call
        and "--format=%(objectname)" in call
        and any(argument.startswith("--merged=") for argument in call)
    ]


def _assert_no_recreation(calls: list[tuple[str, ...]]) -> None:
    assert not any(call and call[0] in {"create", "rm"} for call in calls), calls


def _assert_candidate_reuse_trace(
    provider_calls: list[tuple[str, ...]],
    host_git_calls: list[tuple[str, ...]],
    combined_calls: list[tuple[str, ...]],
    *,
    project: Path,
    name: str,
    guest_root: str,
    remote_tracking_prefix: str,
    workload_event: tuple[str, ...],
) -> None:
    inspect_event = ("inspect", "--format", "json", name)
    guest_heads_event = (
        "exec",
        "--no-tty",
        "--quiet",
        "--timeout",
        "5s",
        "--env",
        "GIT_OPTIONAL_LOCKS=0",
        "--env",
        "GIT_CONFIG_NOSYSTEM=1",
        "--env",
        "GIT_CONFIG_GLOBAL=/dev/null",
        "--env",
        "GIT_TERMINAL_PROMPT=0",
        "--env",
        "LC_ALL=C",
        "--workdir",
        guest_root,
        name,
        "--",
        "git",
        "-C",
        guest_root,
        "for-each-ref",
        "--format=%(objectname)%00%(refname)",
        "refs/heads",
    )
    expected_provider = [
        ("--version",),
        inspect_event,
        workload_event,
        inspect_event,
        guest_heads_event,
    ]
    assert provider_calls == expected_provider, {
        "expected": expected_provider,
        "observed": provider_calls,
        "unclassified": [
            call for call in provider_calls if call not in expected_provider
        ],
    }
    forbidden_provider_verbs = {
        "copy",
        "create",
        "image",
        "list",
        "modify",
        "restart",
        "rm",
        "sessions",
        "start",
        "stop",
        "volume",
    }
    assert not any(
        call and call[0] in forbidden_provider_verbs for call in provider_calls
    ), provider_calls
    assert not _contains_upload_pack(provider_calls), provider_calls
    assert not any(
        argument.startswith("--merged=")
        for call in provider_calls
        for argument in call
    ), provider_calls

    root = str(project)
    expected_host_git = [
        ("-C", root, "rev-parse", "--show-toplevel"),
        ("-C", root, "rev-parse", "--is-bare-repository"),
        ("-C", root, "rev-parse", "--absolute-git-dir"),
        ("-C", root, "rev-parse", "--git-common-dir"),
        ("-C", root, "rev-parse", "--git-path", "objects"),
        ("-C", root, "rev-parse", "--is-shallow-repository"),
        ("-C", root, "config", "--null", "--list"),
        ("-C", root, "rev-parse", "--show-object-format=storage"),
        (
            "-C",
            root,
            "for-each-ref",
            "--format=%(refname)%00%(objectname)",
            "refs/heads",
        ),
        (
            "-C",
            root,
            "rev-parse",
            "--verify",
            "--quiet",
            "HEAD^{commit}",
        ),
        ("-C", root, "ls-files", "--stage", "-z"),
        ("-C", root, "config", "--null", "--get", "user.name"),
        ("-C", root, "config", "--null", "--get", "user.email"),
        (
            "-C",
            root,
            "for-each-ref",
            "--format=%(objectname)%00%(refname)",
            "refs/heads",
            f"refs/remotes/{remote_tracking_prefix}",
        ),
    ]
    assert host_git_calls == expected_host_git, {
        "expected": expected_host_git,
        "observed": host_git_calls,
        "unclassified": [
            call for call in host_git_calls if call not in expected_host_git
        ],
    }
    assert _pruning_calls(host_git_calls) == [], host_git_calls
    expected_combined = [
        *(("host-git", *call) for call in expected_host_git[:-1]),
        *(("provider", *call) for call in expected_provider),
        ("host-git", *expected_host_git[-1]),
    ]
    assert combined_calls == expected_combined, {
        "expected": expected_combined,
        "observed": combined_calls,
        "unclassified": [
            call for call in combined_calls if call not in expected_combined
        ],
    }


def _median(samples: list[float]) -> float:
    assert samples
    ordered = sorted(samples)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _cleanup(runtime: RealRuntime, profile: Profile, names: set[str]) -> None:
    failures = []
    for name in sorted(names):
        result = _run(
            (runtime.msb, "rm", "--force", "--quiet", name),
            cwd=runtime.root,
            environment=profile.environment,
            timeout=180,
        )
        if result.returncode != 0:
            failures.append((name, result.returncode, result.stdout, result.stderr))
    remaining = set(_inventory(runtime, profile.environment)).intersection(names)
    assert not failures and not remaining, (failures, remaining)


@pytest.fixture(scope="module")
def real_runtime(tmp_path_factory: pytest.TempPathFactory) -> RealRuntime:
    mode = os.environ.get(REAL_MODE)
    if mode is None:
        pytest.skip(f"real reuse proof requires {REAL_MODE}=1")
    if mode != "1":
        pytest.fail(f"{REAL_MODE} must be exactly '1' when set")
    msb = _required_resolved_path(MSB_EXECUTABLE, directory=False)
    msb_home = _required_resolved_path(MSB_HOME, directory=True)
    image = os.environ.get(MSB_IMAGE, PINNED_IMAGE)
    if image != PINNED_IMAGE:
        pytest.fail(f"{MSB_IMAGE} must be {PINNED_IMAGE!r}")
    root = tmp_path_factory.mktemp("reuse-real")
    environment = dict(os.environ)
    environment["MSB_HOME"] = str(msb_home)
    doctor = _run((msb, "doctor"), cwd=root, environment=environment, timeout=120)
    _require_success(doctor, "Microsandbox doctor preflight")
    images = _json_result(
        _run(
            (msb, "image", "list", "--format", "json"),
            cwd=root,
            environment=environment,
            timeout=120,
        ),
        "Microsandbox cached-image preflight",
    )
    assert isinstance(images, list), images
    cached = {
        item.get("reference") for item in images if isinstance(item, dict)
    }
    assert image in cached, f"real reuse proof will not pull missing image {image!r}"

    baseline_commit = _resolve_commit(BASELINE_COMMIT)
    candidate_commit = _resolve_commit("HEAD")
    assert baseline_commit != candidate_commit
    baseline = _install_commit(baseline_commit, root / "baseline-artifact")
    candidate = _install_commit(candidate_commit, root / "candidate-artifact")
    assert baseline.sbx != candidate.sbx
    print(
        "LIBRESBX_REUSE_ARTIFACTS "
        + json.dumps(
            {
                "repository": str(SOURCE_ROOT),
                "baseline_commit": baseline.commit,
                "baseline_executable": str(baseline.sbx),
                "candidate_commit": candidate.commit,
                "candidate_executable": str(candidate.sbx),
            },
            sort_keys=True,
        ),
        flush=True,
    )
    return RealRuntime(msb, msb_home, image, baseline, candidate, root)


def test_existing_sandbox_adoption_then_direct_reuse(
    real_runtime: RealRuntime, tmp_path: Path
) -> None:
    project = _project(tmp_path)
    copied = tmp_path / "prepared"
    copied.write_text("baseline\n")
    baseline = _profile(
        real_runtime,
        tmp_path / "baseline-profile",
        real_runtime.baseline,
        template_text=(
            f"FROM {real_runtime.image}\n"
            f"COPY {copied} /tmp/reuse-prepared\n"
        ),
    )
    candidate = _profile(
        real_runtime,
        tmp_path / "candidate-profile",
        real_runtime.candidate,
        template_text=(
            f"FROM {real_runtime.image}\n"
            f"COPY {copied} /tmp/reuse-prepared\n"
        ),
    )
    before = _inventory(real_runtime, baseline.environment)
    owned: set[str] = set()
    try:
        created = _require_success(
            _cli(
                real_runtime.baseline,
                baseline,
                project,
                "--no-docker",
                "-t",
                "codex",
                "/bin/cat",
                "/tmp/reuse-prepared",
            ),
            "baseline sandbox creation",
        )
        assert "baseline" in created.stdout
        after_create = _inventory(real_runtime, baseline.environment)
        name = _new_name(before, after_create, "baseline")
        owned.add(name)
        first_generation = _creation_label(
            _inspect(real_runtime, baseline.environment, name)
        )

        copied.write_text("candidate\n")
        reused = _require_success(
            _cli(
                real_runtime.candidate,
                candidate,
                project,
                "--no-docker",
                "-t",
                "codex",
                "/bin/cat",
                "/tmp/reuse-prepared",
            ),
            "candidate adoption",
        )
        assert "baseline" in reused.stdout and "candidate" not in reused.stdout
        assert set(_inventory(real_runtime, candidate.environment)) == set(after_create)

        _require_success(
            _cli(real_runtime.candidate, candidate, project, "stop", name),
            "stop adopted sandbox",
        )
        stopped_reuse = _require_success(
            _cli(
                real_runtime.candidate,
                candidate,
                project,
                "--no-docker",
                "-t",
                "codex",
                "/bin/cat",
                "/tmp/reuse-prepared",
            ),
            "stopped sandbox reuse",
        )
        assert "baseline" in stopped_reuse.stdout
        assert set(_inventory(real_runtime, candidate.environment)) == set(after_create)

        refreshed = _require_success(
            _cli(
                real_runtime.candidate,
                candidate,
                project,
                "--refresh",
                "--no-docker",
                "-t",
                "codex",
                "/bin/cat",
                "/tmp/reuse-prepared",
            ),
            "explicit refresh",
        )
        assert "candidate" in refreshed.stdout
        assert set(_inventory(real_runtime, candidate.environment)) == set(after_create)
        refreshed_generation = _creation_label(
            _inspect(real_runtime, candidate.environment, name)
        )
        assert refreshed_generation and refreshed_generation != first_generation
    finally:
        _cleanup(real_runtime, candidate, owned)


def test_same_generation_agent_corruption_fails_without_retry(
    real_runtime: RealRuntime, tmp_path: Path
) -> None:
    project = _project(tmp_path)
    profile = _profile(
        real_runtime,
        tmp_path / "agent-profile",
        real_runtime.candidate,
        template_text='ENTRYPOINT ["/bin/true"]\n',
    )
    profile.environment["OPENAI_API_KEY"] = "synthetic-real-reuse-key"
    before = _inventory(real_runtime, profile.environment)
    owned: set[str] = set()
    try:
        _require_success(
            _cli(real_runtime.candidate, profile, project, "-t", "codex", "/bin/true"),
            "agent sandbox creation",
        )
        after = _inventory(real_runtime, profile.environment)
        name = _new_name(before, after, "agent corruption setup")
        owned.add(name)
        generation = _creation_label(_inspect(real_runtime, profile.environment, name))
        location = _require_success(
            _direct(real_runtime, profile, name, "/bin/sh", "-c", "command -v codex"),
            "locate guest codex",
        ).stdout.strip()
        assert location.startswith("/")
        _require_success(
            _direct(real_runtime, profile, name, "/bin/mv", location, f"{location}.broken"),
            "corrupt guest codex",
        )
        _clear_calls(profile)
        failed = _cli(
            real_runtime.candidate,
            profile,
            project,
            "-t",
            "codex",
            "codex",
            "--version",
        )
        assert failed.returncode != 0, (failed.stdout, failed.stderr)
        calls = _calls(profile)
        _assert_no_recreation(calls)
        assert set(_inventory(real_runtime, profile.environment)) == set(after)
        assert _creation_label(_inspect(real_runtime, profile.environment, name)) == generation
    finally:
        _cleanup(real_runtime, profile, owned)


def test_same_generation_docker_corruption_fails_without_retry(
    real_runtime: RealRuntime, tmp_path: Path
) -> None:
    project = _project(tmp_path)
    profile = _profile(
        real_runtime,
        tmp_path / "docker-profile",
        real_runtime.candidate,
        template_text=f"FROM {real_runtime.image}\nENTRYPOINT [\"/bin/true\"]\n",
    )
    before = _inventory(real_runtime, profile.environment)
    owned: set[str] = set()
    try:
        _require_success(
            _cli(
                real_runtime.candidate,
                profile,
                project,
                "--docker=on",
                "-t",
                "codex",
                "/bin/true",
            ),
            "Docker sandbox creation",
        )
        after = _inventory(real_runtime, profile.environment)
        name = _new_name(before, after, "Docker corruption setup")
        owned.add(name)
        generation = _creation_label(_inspect(real_runtime, profile.environment, name))
        location = _require_success(
            _direct(real_runtime, profile, name, "/bin/sh", "-c", "command -v docker"),
            "locate guest Docker client",
        ).stdout.strip()
        assert location.startswith("/")
        _require_success(
            _direct(real_runtime, profile, name, "/bin/mv", location, f"{location}.broken"),
            "corrupt guest Docker client",
        )
        _clear_calls(profile)
        failed = _cli(
            real_runtime.candidate,
            profile,
            project,
            "--docker=on",
            "-t",
            "codex",
            "docker",
            "info",
        )
        assert failed.returncode != 0, (failed.stdout, failed.stderr)
        _assert_no_recreation(_calls(profile))
        assert set(_inventory(real_runtime, profile.environment)) == set(after)
        assert _creation_label(_inspect(real_runtime, profile.environment, name)) == generation
    finally:
        _cleanup(real_runtime, profile, owned)


def test_three_map_git_baseline_invalidates(
    real_runtime: RealRuntime, tmp_path: Path
) -> None:
    project = _project(tmp_path)
    profile = _profile(
        real_runtime,
        tmp_path / "git-profile",
        real_runtime.candidate,
        template_text=f"FROM {real_runtime.image}\n",
    )
    before = _inventory(real_runtime, profile.environment)
    owned: set[str] = set()
    common = ("--no-docker", "-t", "codex")
    try:
        _clear_calls(profile)
        _require_success(
            _cli(
                real_runtime.candidate,
                profile,
                project,
                *common,
                "/bin/sh",
                "-c",
                "printf 'guest main\\n' >> tracked && "
                "git add tracked && "
                "git -c user.name='Reuse Test' "
                "-c user.email=reuse@example.invalid "
                "commit -qm 'guest main'",
            ),
            "initial synchronized run",
        )
        initial_pruning = _pruning_calls(_git_calls(profile))
        assert len(initial_pruning) >= 2, initial_pruning
        after = _inventory(real_runtime, profile.environment)
        name = _new_name(before, after, "three-map setup")
        owned.add(name)

        _clear_calls(profile)
        _require_success(
            _cli(real_runtime.candidate, profile, project, *common, "/bin/true"),
            "unchanged three-map reuse",
        )
        unchanged_msb = _calls(profile)
        unchanged_git = _git_calls(profile)
        assert not _contains_upload_pack(unchanged_msb), unchanged_msb
        assert _pruning_calls(unchanged_git) == [], unchanged_git

        _clear_calls(profile)
        _require_success(
            _cli(
                real_runtime.candidate,
                profile,
                project,
                *common,
                "/usr/bin/git",
                "update-ref",
                "refs/heads/group4-guest",
                "HEAD",
            ),
            "guest-ref invalidation",
        )
        assert _contains_upload_pack(_calls(profile)), _calls(profile)

        (project / "tracked").write_text("host changed\n")
        _git(project, "add", "tracked", environment=profile.environment)
        _git(
            project,
            "-c",
            "user.name=Reuse Test",
            "-c",
            "user.email=reuse@example.invalid",
            "commit",
            "-qm",
            "host change",
            environment=profile.environment,
        )
        _clear_calls(profile)
        _require_success(
            _cli(real_runtime.candidate, profile, project, *common, "/bin/true"),
            "ordinary host-head invalidation",
        )
        assert _contains_upload_pack(_calls(profile)), _calls(profile)

        owned_refs = _git(
            project,
            "for-each-ref",
            "--format=%(refname)",
            "refs/remotes/sbx",
            environment=profile.environment,
        ).splitlines()
        assert owned_refs, "guest change did not publish an owned host ref"
        prior = _git(project, "rev-parse", "HEAD^", environment=profile.environment)
        _git(project, "update-ref", owned_refs[0], prior, environment=profile.environment)
        _clear_calls(profile)
        _require_success(
            _cli(real_runtime.candidate, profile, project, *common, "/bin/true"),
            "owned host-ref invalidation",
        )
        assert _contains_upload_pack(_calls(profile)), _calls(profile)
    finally:
        _cleanup(real_runtime, profile, owned)


def test_refresh_cache_loss_and_failure_fallbacks(
    real_runtime: RealRuntime, tmp_path: Path
) -> None:
    project = _project(tmp_path)
    copied = tmp_path / "refresh-source"
    copied.write_text("one\n")
    profile = _profile(
        real_runtime,
        tmp_path / "refresh-profile",
        real_runtime.candidate,
        template_text=(
            f"FROM {real_runtime.image}\nCOPY {copied} /tmp/refresh-source\n"
        ),
    )
    before = _inventory(real_runtime, profile.environment)
    owned: set[str] = set()
    common = (
        "--no-docker",
        "-t",
        "codex",
        "/bin/cat",
        "/tmp/refresh-source",
    )
    try:
        _clear_calls(profile)
        first = _require_success(
            _cli(real_runtime.candidate, profile, project, *common),
            "refresh setup",
        )
        workload_event = _provider_event(
            _calls(profile), ("/bin/cat", "/tmp/refresh-source")
        )
        assert "one" in first.stdout
        after = _inventory(real_runtime, profile.environment)
        name = _new_name(before, after, "refresh setup")
        owned.add(name)
        initial_generation = _creation_label(
            _inspect(real_runtime, profile.environment, name)
        )

        state_root = Path(profile.environment["XDG_STATE_HOME"])
        selections = [
            directory
            for directory in state_root.rglob("selections")
            if directory.is_dir()
        ]
        assert len(selections) == 1, selections
        shutil.rmtree(selections[0])
        adopted = _require_success(
            _cli(real_runtime.candidate, profile, project, *common),
            "selection-cache loss fallback",
        )
        assert "one" in adopted.stdout
        assert set(_inventory(real_runtime, profile.environment)) == set(after)

        copied.write_text("two\n")
        guest_change = _replace_event_command(
            workload_event,
            "/bin/sh",
            "-c",
            "git switch -qc group4-refresh && "
            "printf 'refresh guest change\\n' >> tracked && "
            "git add tracked && "
            "git -c user.name='Reuse Test' "
            "-c user.email=reuse@example.invalid "
            "commit -qm 'refresh guest change'",
        )
        _require_success(
            _run_provider_event(real_runtime, profile, guest_change),
            "create unsynchronized guest refresh ref",
        )
        _clear_calls(profile)
        profile.fail_rm.touch()
        failed = _cli(
            real_runtime.candidate,
            profile,
            project,
            "--refresh",
            *common,
        )
        assert failed.returncode != 0
        assert "replace" in failed.stderr.casefold() or "remov" in failed.stderr.casefold()
        failed_calls = _calls(profile)
        upload_index = next(
            index
            for index, call in enumerate(failed_calls)
            if "/usr/bin/git-upload-pack" in call
        )
        remove_index = next(
            index
            for index, call in enumerate(failed_calls)
            if call and call[0] == "rm"
        )
        assert upload_index < remove_index, failed_calls
        returned = _git(
            project,
            "for-each-ref",
            "--format=%(refname)",
            "refs/remotes",
            environment=profile.environment,
        ).splitlines()
        assert any(ref.endswith("/group4-refresh") for ref in returned), returned
        assert _creation_label(
            _inspect(real_runtime, profile.environment, name)
        ) == initial_generation
        still_old = _require_success(
            _direct(real_runtime, profile, name, "/bin/cat", "/tmp/refresh-source"),
            "old sandbox after failed refresh",
        )
        assert still_old.stdout == "one\n"
        profile.fail_rm.unlink()

        cache_root = Path(profile.environment["XDG_CACHE_HOME"])
        shutil.rmtree(cache_root)
        cache_root.mkdir(mode=0o700)
        refreshed = _require_success(
            _cli(
                real_runtime.candidate,
                profile,
                project,
                "--refresh",
                *common,
            ),
            "refresh after cache loss",
        )
        assert "two" in refreshed.stdout
        assert any(cache_root.rglob("*")), "refresh did not republish template cache"
        assert _creation_label(
            _inspect(real_runtime, profile.environment, name)
        ) != initial_generation
    finally:
        if profile.fail_rm.exists():
            profile.fail_rm.unlink()
        _cleanup(real_runtime, profile, owned)


def _template_probe(
    artifact: InstalledArtifact,
    profile: Profile,
    project: Path,
    cache: Path,
    *,
    publish: bool,
) -> tuple[float, subprocess.CompletedProcess[str]]:
    program = (
        "from libresbx.environment_templates import resolve_template; "
        "import sys; "
        "value=resolve_template(sys.argv[1],cwd=sys.argv[2],home=sys.argv[3],"
        "xdg_config_home=sys.argv[4],xdg_cache_home=sys.argv[5],"
        f"publish_cache={publish!r}); print(value.digest)"
    )
    started = time.perf_counter_ns()
    result = _run(
        (
            artifact.python,
            "-I",
            "-c",
            program,
            profile.template,
            project,
            profile.environment["HOME"],
            profile.environment["XDG_CONFIG_HOME"],
            cache,
        ),
        cwd=project,
        environment=profile.environment,
        timeout=180,
    )
    return (time.perf_counter_ns() - started) / 1_000_000_000, result


def test_reused_sandbox_performance(
    real_runtime: RealRuntime, tmp_path: Path
) -> None:
    project = _project(tmp_path)
    template_text = f"FROM {real_runtime.image}\n"
    baseline = _profile(
        real_runtime,
        tmp_path / "perf-baseline",
        real_runtime.baseline,
        template_text=template_text,
    )
    candidate = _profile(
        real_runtime,
        tmp_path / "perf-candidate",
        real_runtime.candidate,
        template_text=template_text,
    )
    before = _inventory(real_runtime, candidate.environment)
    owned: set[str] = set()
    common = ("--no-docker", "-t", "codex", "/bin/true")
    try:
        _clear_calls(candidate)
        candidate_setup, result = _timed_cli(
            real_runtime.candidate, candidate, project, *common
        )
        _require_success(result, "candidate labeled preparation setup")
        candidate_setup_calls = _calls(candidate)
        candidate_setup_git_calls = _git_calls(candidate)
        _provider_event(candidate_setup_calls, ("/bin/true",))
        after_prime = _inventory(real_runtime, candidate.environment)
        name = _new_name(before, after_prime, "candidate performance setup")
        owned.add(name)
        prepared = _inspect(real_runtime, candidate.environment, name)
        candidate_identity = _creation_label(prepared)
        reuse_identity = _reuse_identity(prepared)
        assert isinstance(candidate_identity, str) and re.fullmatch(
            r"[0-9a-f]{32}", candidate_identity
        )
        assert isinstance(reuse_identity, str) and re.fullmatch(
            r"[0-9a-f]{64}", reuse_identity
        )
        preparation_record = _assert_completed_preparation(
            candidate,
            name=name,
            creation_label=candidate_identity,
        )
        generation_manifest = _generation_manifest(candidate, name=name)
        assert generation_manifest["source_root"] == str(project)
        guest_root = generation_manifest["guest_root"]
        remote_tracking_prefix = generation_manifest["remote_tracking_prefix"]
        assert isinstance(guest_root, str)
        assert isinstance(remote_tracking_prefix, str)

        _clear_calls(baseline)
        baseline_first, result = _timed_cli(
            real_runtime.baseline, baseline, project, *common
        )
        _require_success(result, "baseline priming run")
        baseline_first_calls = _calls(baseline)
        baseline_first_git_calls = _git_calls(baseline)
        baseline_event = _provider_event(baseline_first_calls, ("/bin/true",))
        assert set(_inventory(real_runtime, baseline.environment)) == set(after_prime)
        baseline_identity = _creation_label(
            _inspect(real_runtime, baseline.environment, name)
        )
        assert baseline_identity == candidate_identity
        _clear_calls(baseline)
        baseline_samples = []
        for index in range(SAMPLES):
            duration, result = _timed_cli(
                real_runtime.baseline, baseline, project, *common
            )
            _require_success(result, f"baseline performance sample {index + 1}")
            baseline_samples.append(duration)
        baseline_calls = _calls(baseline)
        baseline_git_calls = _git_calls(baseline)
        assert sum(call == baseline_event for call in baseline_calls) == SAMPLES
        assert set(_inventory(real_runtime, baseline.environment)) == set(after_prime)
        assert _creation_label(
            _inspect(real_runtime, baseline.environment, name)
        ) == baseline_identity

        _clear_calls(candidate)
        candidate_first, result = _timed_cli(
            real_runtime.candidate, candidate, project, *common
        )
        _require_success(result, "candidate direct-reuse prime")
        candidate_first_calls = _calls(candidate)
        candidate_first_git_calls = _git_calls(candidate)
        candidate_first_combined_calls = _combined_calls(candidate)
        assert set(_inventory(real_runtime, candidate.environment)) == set(after_prime)
        assert _creation_label(
            _inspect(real_runtime, candidate.environment, name)
        ) == candidate_identity
        _assert_completed_preparation(
            candidate,
            name=name,
            creation_label=candidate_identity,
        )
        _assert_no_recreation(candidate_first_calls)
        assert not any(call and call[0] == "list" for call in candidate_first_calls)
        managed_event = _provider_event(candidate_first_calls, ("/bin/true",))
        assert managed_event == (
            "exec",
            "--quiet",
            "--stream",
            "--workdir",
            guest_root,
            name,
            "--",
            "/bin/true",
        )
        _assert_candidate_reuse_trace(
            candidate_first_calls,
            candidate_first_git_calls,
            candidate_first_combined_calls,
            project=project,
            name=name,
            guest_root=guest_root,
            remote_tracking_prefix=remote_tracking_prefix,
            workload_event=managed_event,
        )
        candidate_samples = []
        candidate_sample_traces = []
        for index in range(SAMPLES):
            _clear_calls(candidate)
            duration, result = _timed_cli(
                real_runtime.candidate, candidate, project, *common
            )
            _require_success(result, f"candidate performance sample {index + 1}")
            provider_events = _calls(candidate)
            host_git_events = _git_calls(candidate)
            combined_events = _combined_calls(candidate)
            _assert_candidate_reuse_trace(
                provider_events,
                host_git_events,
                combined_events,
                project=project,
                name=name,
                guest_root=guest_root,
                remote_tracking_prefix=remote_tracking_prefix,
                workload_event=managed_event,
            )
            candidate_samples.append(duration)
            candidate_sample_traces.append(
                {
                    "sample": index + 1,
                    "seconds": duration,
                    "provider_events": _json_calls(provider_events),
                    "host_git_events": _json_calls(host_git_events),
                    "combined_events": _json_calls(combined_events),
                }
            )
        assert len(candidate_sample_traces) == SAMPLES
        candidate_calls = [
            tuple(event)
            for trace in candidate_sample_traces
            for event in trace["provider_events"]
        ]
        candidate_git_calls = [
            tuple(event)
            for trace in candidate_sample_traces
            for event in trace["host_git_events"]
        ]
        assert sum(call == managed_event for call in candidate_calls) == SAMPLES
        assert set(_inventory(real_runtime, candidate.environment)) == set(after_prime)
        assert _creation_label(
            _inspect(real_runtime, candidate.environment, name)
        ) == candidate_identity

        _clear_calls(candidate)
        direct_samples = []
        for index in range(SAMPLES):
            started = time.perf_counter_ns()
            result = _run_provider_event(real_runtime, candidate, managed_event)
            direct_samples.append((time.perf_counter_ns() - started) / 1_000_000_000)
            _require_success(result, f"direct Microsandbox sample {index + 1}")
        direct_calls = _calls(candidate)
        direct_git_calls = _git_calls(candidate)
        assert direct_calls == [managed_event] * SAMPLES, direct_calls
        assert direct_git_calls == []
        assert set(_inventory(real_runtime, candidate.environment)) == set(after_prime)
        final_inspection = _inspect(real_runtime, candidate.environment, name)
        assert _creation_label(final_inspection) == candidate_identity
        assert _reuse_identity(final_inspection) == reuse_identity

        artifacts = tmp_path / "seven-copy-artifacts"
        artifacts.mkdir()
        payload = b"0123456789abcdef" * (2 * 1024 * 1024)
        copies = []
        for index in range(7):
            source = artifacts / f"payload-{index}"
            source.write_bytes(payload)
            copies.append(f"COPY {source} /opt/payload-{index}")
        candidate.template.write_text(
            f"FROM {real_runtime.image}\n" + "\n".join(copies) + "\n"
        )
        uncached_root = tmp_path / "uncached-template-cache"
        cached_root = tmp_path / "cached-template-cache"
        uncached_root.mkdir(mode=0o700)
        cached_root.mkdir(mode=0o700)
        uncached_samples = []
        for index in range(SAMPLES):
            duration, result = _template_probe(
                real_runtime.candidate,
                candidate,
                project,
                uncached_root,
                publish=False,
            )
            _require_success(result, f"uncached template sample {index + 1}")
            uncached_samples.append(duration)
        assert list(uncached_root.iterdir()) == []
        cached_first, result = _template_probe(
            real_runtime.candidate,
            candidate,
            project,
            cached_root,
            publish=True,
        )
        _require_success(result, "cached template prime")
        cached_samples = []
        for index in range(SAMPLES):
            duration, result = _template_probe(
                real_runtime.candidate,
                candidate,
                project,
                cached_root,
                publish=True,
            )
            _require_success(result, f"cached template sample {index + 1}")
            cached_samples.append(duration)
        cache_namespace = cached_root / "libresbx/template-artifacts-v1"
        assert cache_namespace.is_dir()
        assert sorted(path.relative_to(cached_root) for path in cached_root.rglob("*")) == [
            Path("libresbx"),
            Path("libresbx/template-artifacts-v1"),
            *sorted(
                Path("libresbx/template-artifacts-v1") / path.name
                for path in cache_namespace.iterdir()
            ),
        ]
        cache_records = sorted(cache_namespace.iterdir())
        assert len(cache_records) == 7
        observed_sources = set()
        for record_path in cache_records:
            assert record_path.is_file() and re.fullmatch(
                r"[0-9a-f]{64}\.json", record_path.name
            )
            record = json.loads(record_path.read_text())
            assert set(record) == {"schema", "source", "fingerprint", "digest"}
            assert record["schema"] == 1
            assert re.fullmatch(r"[0-9a-f]{64}", record["fingerprint"])
            assert re.fullmatch(r"[0-9a-f]{64}", record["digest"])
            observed_sources.add(record["source"])
        assert observed_sources == {
            str(artifacts / f"payload-{index}") for index in range(7)
        }

        baseline_median = _median(baseline_samples)
        candidate_median = _median(candidate_samples)
        direct_median = _median(direct_samples)
        uncached_median = _median(uncached_samples)
        cached_median = _median(cached_samples)
        assert _median([1.0, 2.0, 3.0, 4.0]) == 2.5
        report = {
            "repository": str(SOURCE_ROOT),
            "repository_commit": _resolve_commit("HEAD"),
            "baseline": {
                "commit": real_runtime.baseline.commit,
                "executable": str(real_runtime.baseline.sbx),
                "first_run_seconds": baseline_first,
                "first_run_provider_events": _json_calls(baseline_first_calls),
                "first_run_host_git_events": _json_calls(baseline_first_git_calls),
                "samples_seconds": baseline_samples,
                "median_seconds": baseline_median,
                "sample_provider_events": _json_calls(baseline_calls),
                "sample_host_git_events": _json_calls(baseline_git_calls),
            },
            "candidate": {
                "commit": real_runtime.candidate.commit,
                "executable": str(real_runtime.candidate.sbx),
                "setup_seconds": candidate_setup,
                "setup_provider_events": _json_calls(candidate_setup_calls),
                "setup_host_git_events": _json_calls(candidate_setup_git_calls),
                "first_run_seconds": candidate_first,
                "first_run_provider_events": _json_calls(candidate_first_calls),
                "first_run_host_git_events": _json_calls(candidate_first_git_calls),
                "first_run_combined_events": _json_calls(
                    candidate_first_combined_calls
                ),
                "samples_seconds": candidate_samples,
                "median_seconds": candidate_median,
                "sample_provider_events": _json_calls(candidate_calls),
                "sample_host_git_events": _json_calls(candidate_git_calls),
                "sample_traces": candidate_sample_traces,
            },
            "direct_microsandbox": {
                "executable": str(real_runtime.msb),
                "argv": [str(real_runtime.msb), *managed_event],
                "samples_seconds": direct_samples,
                "median_seconds": direct_median,
                "provider_events": _json_calls(direct_calls),
                "host_git_events": _json_calls(direct_git_calls),
            },
            "template_resolution": {
                "candidate_python": str(real_runtime.candidate.python),
                "uncached_root": str(uncached_root),
                "uncached_samples_seconds": uncached_samples,
                "uncached_median_seconds": uncached_median,
                "cached_root": str(cached_root),
                "cached_first_run_seconds": cached_first,
                "cached_samples_seconds": cached_samples,
                "cached_median_seconds": cached_median,
            },
            "sandbox": {
                "name": name,
                "creation_identity": candidate_identity,
                "reuse_identity": reuse_identity,
                "completed_preparation": preparation_record,
                "generation_manifest": generation_manifest,
                "verified_before_and_after_each_series": True,
            },
        }
        configured_report = os.environ.get("LIBRESBX_REAL_REUSE_REPORT")
        destination = (
            Path(configured_report)
            if configured_report
            else Path(tempfile.gettempdir())
            / f"libresbx-reuse-performance-{real_runtime.candidate.commit[:12]}.json"
        )
        if not destination.is_absolute():
            pytest.fail("LIBRESBX_REAL_REUSE_REPORT must be absolute")
        report["evidence_path"] = str(destination)
        rendered = json.dumps(report, sort_keys=True)
        destination.write_text(rendered + "\n")
        assert destination.read_text() == rendered + "\n"
        assert json.loads(destination.read_text()) == report
        print(
            f"LIBRESBX_REUSE_PERFORMANCE_FILE={destination}\n"
            f"LIBRESBX_REUSE_PERFORMANCE {rendered}",
            flush=True,
        )
        assert candidate_median <= baseline_median * 0.50, report
        assert candidate_median <= MAXIMUM_CANDIDATE_SECONDS, report
        assert cached_median <= uncached_median * 0.25, report
    finally:
        _cleanup(real_runtime, candidate, owned)
