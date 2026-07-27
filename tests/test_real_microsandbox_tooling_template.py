"""Explicit opt-in proof for template-provisioned Codex tooling."""

from __future__ import annotations

import base64
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest


GENIE_INSTALL_COMMIT = "73b6daf3275dfea2f7a875d85ec49cc1b54e7881"
GENIE_INSTALL_SHA256 = (
    "3dc210b720c8236ac0c0d1ea21d267af9aa63cc61269f4416fe2f88a02484e40"
)
GENIE_INSTALL_URL = (
    "https://raw.githubusercontent.com/automagik-dev/genie/"
    f"{GENIE_INSTALL_COMMIT}/install.sh"
)
TEMPLATE_ENV_NAME = "LIBRESBX_TOOLING_TEMPLATE"
TEMPLATE_ENV_VALUE = "1"
PROOF_BRANCH = "libresbx-tooling-proof"
PROOF_COMMAND = "/usr/local/bin/libresbx-tooling-proof"
PROOF_ARTIFACT = ".libresbx-tooling-proof.json"
LAST_MESSAGE = ".libresbx-tooling-last-message.txt"
BYPASS_STATUS = (
    "`--dangerously-bypass-hook-trust` is enabled. Enabled hooks may run without "
    "review for this invocation."
)
FIXED_PROMPT = (
    f"Execute {PROOF_COMMAND} exactly once, then report completion. "
    "Do not run any other command."
)
PROVISIONING_TIMEOUT = 15 * 60
CODEX_TIMEOUT = 10 * 60
INVOKING_HOME = os.environ.get("HOME")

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
_CREDENTIAL_ENVIRONMENT_NAME = re.compile(
    r"(?:^|_)(?:API_KEY|AUTH|CREDENTIAL|PASSWORD|SECRET|TOKEN)(?:$|_)",
    re.IGNORECASE,
)


@pytest.fixture
def short_msb_home():
    with tempfile.TemporaryDirectory(prefix="lbx-msb-") as directory:
        yield Path(directory)


@pytest.fixture
def live_mounted_hello_project():
    workspace = Path(__file__).parents[1]
    with tempfile.TemporaryDirectory(
        prefix=".lbx-tooling-hello-", dir=workspace
    ) as directory:
        yield Path(directory)


def _run(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _sbx_command(*arguments: str) -> list[str]:
    return [sys.executable, "-m", "libresbx.cli", *arguments]


def _require_success(result: subprocess.CompletedProcess[str], operation: str) -> None:
    if result.returncode != 0:
        raise AssertionError(f"{operation} failed: exit={result.returncode}")


def _credential_stripped_environment(
    environment: dict[str, str],
) -> dict[str, str]:
    return {
        name: value
        for name, value in environment.items()
        if _CREDENTIAL_ENVIRONMENT_NAME.search(name) is None
    }


def _validated_gtr_version_output(result: subprocess.CompletedProcess[str]) -> str:
    _require_success(result, "git-gtr source version preflight")
    output = result.stdout.strip()
    if result.stderr or not re.fullmatch(
        r"git gtr version [0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?",
        output,
    ):
        pytest.fail("git-gtr source returned invalid version output; content withheld")
    return output


def _explicit_real_msb() -> Path:
    raw = os.environ.get("LIBRESBX_TEST_MSB")
    if not raw:
        pytest.skip("real tooling proof requires explicit LIBRESBX_TEST_MSB")
    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"LIBRESBX_TEST_MSB must be absolute: {raw!r}")
    try:
        observed = path.stat()
        resolved = path.resolve(strict=True)
    except OSError as error:
        pytest.fail(f"LIBRESBX_TEST_MSB is unavailable: {error}")
    if resolved != path:
        pytest.fail(f"LIBRESBX_TEST_MSB must already be resolved: {path} -> {resolved}")
    if not stat.S_ISREG(observed.st_mode) or not os.access(path, os.X_OK):
        pytest.fail("LIBRESBX_TEST_MSB must be a regular executable")
    return path


def _clean_gtr_source(environment: dict[str, str]) -> tuple[Path, str]:
    raw = os.environ.get("LIBRESBX_TEST_GTR_SOURCE")
    if not raw:
        pytest.skip("real tooling proof requires explicit LIBRESBX_TEST_GTR_SOURCE")
    source = Path(raw)
    if not source.is_absolute():
        pytest.fail(f"LIBRESBX_TEST_GTR_SOURCE must be absolute: {raw!r}")
    try:
        observed = source.lstat()
        resolved = source.resolve(strict=True)
    except OSError as error:
        pytest.fail(f"LIBRESBX_TEST_GTR_SOURCE is unavailable: {error}")
    if resolved != source or stat.S_ISLNK(observed.st_mode):
        pytest.fail(
            f"LIBRESBX_TEST_GTR_SOURCE must be resolved and nonsymlink: {source}"
        )
    if not stat.S_ISDIR(observed.st_mode):
        pytest.fail("LIBRESBX_TEST_GTR_SOURCE must be a directory")

    for directory, names, files in os.walk(source, followlinks=False):
        for name in (*names, *files):
            candidate = Path(directory, name)
            if stat.S_ISLNK(candidate.lstat().st_mode):
                pytest.fail(f"git-gtr source contains a symlink: {candidate}")

    status_result = _run(
        [
            "/usr/bin/git",
            "-C",
            str(source),
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
        ],
        cwd=source,
        environment=environment,
        timeout=30,
    )
    _require_success(status_result, "git-gtr source cleanliness preflight")
    assert status_result.stdout == "", "git-gtr source must have no local changes"

    version_result = _run(
        [str(source / "bin" / "git-gtr"), "version"],
        cwd=source,
        environment=environment,
        timeout=30,
    )
    return source, _validated_gtr_version_output(version_result)


def _stage_codex_auth(isolated_home: Path) -> str:
    api_key = os.environ.get("OPENAI_API_KEY")
    if api_key is not None and api_key.strip():
        return "api-key"

    if not INVOKING_HOME:
        pytest.fail("tooling proof needs OPENAI_API_KEY or invoking HOME")
    source = Path(INVOKING_HOME) / ".codex" / "auth.json"
    try:
        observed = source.lstat()
    except OSError as error:
        pytest.fail(f"Codex auth file is unavailable: {error}")
    if stat.S_ISLNK(observed.st_mode) or not stat.S_ISREG(observed.st_mode):
        pytest.fail("Codex auth file must be a regular nonsymlink")
    if observed.st_size == 0:
        pytest.fail("Codex auth file must be nonempty")
    try:
        payload = source.read_bytes()
        decoded = json.loads(payload)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pytest.fail("Codex auth file must contain readable JSON")
    if not isinstance(decoded, dict) or not decoded:
        pytest.fail("Codex auth file must contain a nonempty JSON object")

    destination = isolated_home / ".codex" / "auth.json"
    destination.parent.mkdir(parents=True)
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(payload)
    destination.chmod(0o600)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    return "auth-file"


def _write_proof_script(path: Path) -> None:
    path.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail

branch={shlex.quote(PROOF_BRANCH)}
artifact={shlex.quote(PROOF_ARTIFACT)}
temporary="${{artifact}}.tmp.$$"
trap 'rm -f "$temporary"' EXIT HUP INT TERM

[ "${{{TEMPLATE_ENV_NAME}:-}}" = {shlex.quote(TEMPLATE_ENV_VALUE)} ]
genie_output="$(genie --version)"
gtr_output="$(git gtr version)"
git config --local gtr.worktrees.dir ./.gtr-worktrees
repo_root="$(git rev-parse --show-toplevel)"
worktree_path="$repo_root/.gtr-worktrees/$branch"

git gtr new "$branch" --from-current --no-fetch --no-copy --yes
created=true
[ -d "$worktree_path" ]
list_output="$(git gtr list --porcelain)"
printf '%s\n' "$list_output" | grep -F "$worktree_path" >/dev/null
printf '%s\n' "$list_output" | grep -F "$branch" >/dev/null
listed=true
git gtr rm "$branch" --delete-branch --force --yes
[ ! -e "$worktree_path" ]
if git show-ref --verify --quiet "refs/heads/$branch"; then
  exit 1
fi
removed=true

GENIE_OUTPUT="$genie_output" \
GTR_OUTPUT="$gtr_output" \
LIST_OUTPUT="$list_output" \
WORKTREE_PATH="$worktree_path" \
ARTIFACT_TEMP="$temporary" \
ARTIFACT_FINAL="$artifact" \
TEMPLATE_VALUE="${{{TEMPLATE_ENV_NAME}}}" \
node <<'LIBRESBX_NODE'
const fs = require("fs");
const artifact = {{
  schema: "libresbx-tooling-proof/v1",
  genie_version_output: process.env.GENIE_OUTPUT,
  git_gtr_version_output: process.env.GTR_OUTPUT,
  git_gtr_list_output: process.env.LIST_OUTPUT,
  template_env: process.env.TEMPLATE_VALUE,
  branch: "{PROOF_BRANCH}",
  worktree_path: process.env.WORKTREE_PATH,
  created: true,
  listed: true,
  removed: true,
}};
fs.writeFileSync(process.env.ARTIFACT_TEMP, JSON.stringify(artifact) + "\\n", {{
  encoding: "utf8",
  flag: "wx",
  mode: 0o600,
}});
fs.renameSync(process.env.ARTIFACT_TEMP, process.env.ARTIFACT_FINAL);
LIBRESBX_NODE
trap - EXIT HUP INT TERM
"""
    )
    path.chmod(0o755)


def _write_template(path: Path, *, gtr_source: Path, proof_script: Path) -> None:
    installer = "/tmp/libresbx-genie-install.sh"
    entrypoint = json.dumps(
        [
            "codex",
            "--dangerously-bypass-approvals-and-sandbox",
            "exec",
            "--dangerously-bypass-hook-trust",
            "--json",
            "--output-last-message",
            LAST_MESSAGE,
        ],
        separators=(",", ":"),
    )
    path.write_text(
        f"COPY {shlex.quote(str(gtr_source))} /opt/libresbx/git-worktree-runner\n"
        f"COPY {shlex.quote(str(proof_script))} {PROOF_COMMAND}\n"
        "RUN /bin/bash /opt/libresbx/git-worktree-runner/install.sh\n"
        f"RUN curl -fsSL {shlex.quote(GENIE_INSTALL_URL)} -o {installer}\n"
        f"RUN printf '%s  %s\\n' {GENIE_INSTALL_SHA256} {installer} | "
        "sha256sum -c -\n"
        f"RUN /bin/bash {installer}\n"
        'RUN "$HOME/.genie/bin/genie" setup --quick --codex\n'
        'RUN "$HOME/.genie/bin/genie" init\n'
        'RUN ln -sfn "$HOME/.genie/bin/genie" /usr/local/bin/genie && '
        'ln -sfn "$HOME/bin/git-gtr" /usr/local/bin/git-gtr\n'
        f"ENTRYPOINT {entrypoint}\n"
        f"ENV {TEMPLATE_ENV_NAME}={TEMPLATE_ENV_VALUE}\n"
    )


def _sandbox_name(preview: subprocess.CompletedProcess[str]) -> str:
    _require_success(preview, "tooling template dry-run")
    try:
        create_line = preview.stdout.split("# create-if-missing\n", 1)[1].split(
            "\n\n", 1
        )[0]
        arguments = shlex.split(create_line)
        name = arguments[arguments.index("--name") + 1]
    except (IndexError, ValueError) as error:
        pytest.fail(f"dry-run has no managed sandbox name: {error}")
    assert name.startswith("sbx-")
    return name


def test_tooling_template_dry_run_preserves_named_codex_agent_contract(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    xdg_config_home = tmp_path / "xdg-config"
    template_dir = xdg_config_home / "libresbx" / "templates"
    gtr_source = tmp_path / "git-worktree-runner"
    proof_script = tmp_path / "libresbx-tooling-proof"
    for directory in (home / ".local" / "bin", project, template_dir, gtr_source):
        directory.mkdir(parents=True)
    (home / ".local" / "bin" / "msb").write_text("fixture\n")
    (home / ".local" / "bin" / "msb").chmod(0o755)
    auth = home / ".codex" / "auth.json"
    auth.parent.mkdir(parents=True)
    account_id = "synthetic-account"
    id_payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "https://api.openai.com/auth": {
                    "chatgpt_account_id": account_id,
                }
            }
        ).encode()
    ).rstrip(b"=").decode()
    auth.write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "last_refresh": "2099-01-01T00:00:00Z",
                "tokens": {
                    "id_token": f"header.{id_payload}.synthetic-id",
                    "access_token": "synthetic-access",
                    "refresh_token": "synthetic-refresh",
                    "account_id": account_id,
                },
            }
        )
    )
    (gtr_source / "install.sh").write_text("fixture\n")
    proof_script.write_text("fixture\n")
    template = template_dir / "codex"
    _write_template(template, gtr_source=gtr_source, proof_script=proof_script)

    environment = _credential_stripped_environment(os.environ.copy())
    environment.pop("CODEX_HOME", None)
    environment.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg_config_home),
            "PATH": "/usr/bin:/bin",
        }
    )
    preview = _run(
        _sbx_command("--dry-run", "codex", FIXED_PROMPT),
        cwd=project,
        environment=environment,
        timeout=30,
    )

    _require_success(preview, "named Codex tooling template dry-run")
    rendered = preview.stdout + preview.stderr
    assert "docker/sandbox-templates:codex" in preview.stdout
    assert str(auth) not in rendered
    assert "$MSB_CODEX_OAUTH_ACCESS_TOKEN" in preview.stdout
    assert "CODEX_OAUTH_ACCESS_TOKEN@chatgpt.com" in preview.stdout
    for credential in ("synthetic-access", "synthetic-refresh", "synthetic-id"):
        assert credential not in rendered
    execute_line = preview.stdout.split("# execute\n", 1)[1].splitlines()[0]
    execute_arguments = shlex.split(execute_line)
    guest_argv = execute_arguments[execute_arguments.index("--") + 1 :]
    assert guest_argv == [
        "codex",
        "--dangerously-bypass-approvals-and-sandbox",
        "exec",
        "--dangerously-bypass-hook-trust",
        "--json",
        "--output-last-message",
        LAST_MESSAGE,
        FIXED_PROMPT,
    ]
    assert f"ENV {TEMPLATE_ENV_NAME} '<redacted>'" in preview.stdout
    assert f"{TEMPLATE_ENV_NAME}=<redacted>" in preview.stdout


def _list_sandbox_names(
    msb: Path, *, cwd: Path, environment: dict[str, str]
) -> set[str]:
    listing = _run(
        [str(msb), "list", "--format", "json"],
        cwd=cwd,
        environment=environment,
        timeout=120,
    )
    _require_success(listing, "Microsandbox list")
    try:
        records = json.loads(listing.stdout)
    except json.JSONDecodeError:
        pytest.fail("Microsandbox list preflight returned invalid JSON")
    assert isinstance(records, list)
    return {
        record.get("name")
        for record in records
        if isinstance(record, dict) and isinstance(record.get("name"), str)
    }


def _preflight_microsandbox(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
    sandbox_name: str | None,
    run_command=None,
    list_names=None,
) -> set[str]:
    run_command = _run if run_command is None else run_command
    list_names = _list_sandbox_names if list_names is None else list_names
    doctor = run_command(
        [str(msb), "doctor"], cwd=cwd, environment=environment, timeout=120
    )
    if doctor.returncode != 0:
        diagnostic = f"{doctor.stdout}\n{doctor.stderr}".casefold()
        if any(denial in diagnostic for denial in KNOWN_PREFLIGHT_DENIALS):
            pytest.skip("real Microsandbox capability preflight denied")
        pytest.fail(
            "real Microsandbox capability preflight failed: "
            f"exit={doctor.returncode}; captured output is withheld"
        )
    initial_names = list_names(msb, cwd=cwd, environment=environment)
    if sandbox_name is not None:
        assert sandbox_name not in initial_names, (
            f"derived test sandbox already exists: {sandbox_name}"
        )
    return initial_names


def _run_sbx_with_phase_timeouts(
    command: list[str], *, cwd: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert process.stdout is not None
    assert process.stderr is not None
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    workload_started = threading.Event()

    def drain(
        stream,
        destination: list[str],
        *,
        watch_workload: bool = False,
    ) -> None:
        for line in iter(stream.readline, ""):
            destination.append(line)
            if watch_workload and "Executing command in Microsandbox" in line:
                workload_started.set()
        stream.close()

    readers = (
        threading.Thread(
            target=drain,
            args=(process.stdout, stdout_parts),
            daemon=True,
        ),
        threading.Thread(
            target=drain,
            args=(process.stderr, stderr_parts),
            kwargs={"watch_workload": True},
            daemon=True,
        ),
    )
    for reader in readers:
        reader.start()

    phase = "provisioning"
    limit = PROVISIONING_TIMEOUT
    deadline = time.monotonic() + limit
    try:
        while process.poll() is None:
            if phase == "provisioning" and workload_started.is_set():
                phase = "Codex workload"
                limit = CODEX_TIMEOUT
                deadline = time.monotonic() + limit
            if time.monotonic() >= deadline:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                pytest.fail(
                    f"{phase} exceeded {limit}s; captured output is withheld"
                )
            time.sleep(0.1)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        for reader in readers:
            reader.join(timeout=5)

    return subprocess.CompletedProcess(
        command,
        process.returncode,
        "".join(stdout_parts),
        "".join(stderr_parts),
    )


def _parse_codex_jsonl(stdout: str) -> list[object]:
    events: list[object] = []
    unexpected_lines: list[int] = []
    for line_number, line in enumerate(stdout.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            if not re.fullmatch(
                r"added [0-9]+ packages? in [0-9]+(?:\.[0-9]+)?s",
                line.strip(),
            ):
                unexpected_lines.append(line_number)
    if unexpected_lines:
        pytest.fail(
            "unexpected non-JSON Codex stdout at line(s) "
            f"{unexpected_lines!r}; content withheld"
        )
    assert events, "Codex emitted no JSONL events"
    return events


def _shell_tool_calls(events: list[object]) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    def visit(value: object) -> None:
        if isinstance(value, dict):
            if value.get("type") == "command_execution" and isinstance(
                value.get("command"), str
            ):
                calls.append(value)
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(events)
    return calls


def _messages(events: list[object]) -> list[str]:
    messages: list[str] = []

    def visit(value: object) -> None:
        if isinstance(value, dict):
            message = value.get("message")
            if isinstance(message, str):
                messages.append(message)
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(events)
    return messages


def _cleanup_sandbox(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
    sandbox_names: set[str],
) -> list[str]:
    problems: list[str] = []
    for name in sorted(sandbox_names):
        try:
            _run(
                [str(msb), "rm", "--force", "--quiet", name],
                cwd=cwd,
                environment=environment,
                timeout=180,
            )
        except (OSError, subprocess.SubprocessError) as error:
            problems.append(f"sandbox removal {name} raised {error!r}")
    try:
        remaining = _list_sandbox_names(msb, cwd=cwd, environment=environment)
        unexpected = sandbox_names.intersection(remaining)
        if unexpected:
            problems.append(f"sandboxes remain after cleanup: {sorted(unexpected)!r}")
    except BaseException as error:
        problems.append(f"sandbox absence verification failed: {error!r}")
    return problems


def _cleanup_new_sandboxes(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
    initial_names: set[str],
    preview_name: str,
    list_names=None,
    cleanup=None,
) -> list[str]:
    list_names = _list_sandbox_names if list_names is None else list_names
    cleanup = _cleanup_sandbox if cleanup is None else cleanup
    problems: list[str] = []
    try:
        current_names = list_names(msb, cwd=cwd, environment=environment)
    except BaseException as error:
        problems.append(f"new sandbox discovery failed: {error!r}")
        targets = {preview_name}
    else:
        targets = (current_names - initial_names) | {preview_name}
    problems.extend(
        cleanup(
            msb,
            cwd=cwd,
            environment=environment,
            sandbox_names=targets,
        )
    )
    return problems


def _cleanup_host_worktree(
    project: Path,
    *,
    environment: dict[str, str],
    run_command=None,
    path_exists=None,
) -> list[str]:
    run_command = _run if run_command is None else run_command
    path_exists = (lambda path: path.exists()) if path_exists is None else path_exists
    problems: list[str] = []
    worktree = project / ".gtr-worktrees" / PROOF_BRANCH
    commands = (
        [
            "/usr/bin/git",
            "-C",
            str(project),
            "worktree",
            "remove",
            "--force",
            str(worktree),
        ],
        [
            "/usr/bin/git",
            "-C",
            str(project),
            "worktree",
            "prune",
            "--expire",
            "now",
        ],
        [
            "/usr/bin/git",
            "-C",
            str(project),
            "update-ref",
            "-d",
            f"refs/heads/{PROOF_BRANCH}",
        ],
    )
    for command in commands:
        try:
            run_command(command, cwd=project, environment=environment, timeout=60)
        except (OSError, subprocess.SubprocessError) as error:
            problems.append(f"host cleanup command {command!r} raised {error!r}")
    try:
        if path_exists(worktree):
            shutil.rmtree(worktree)
    except OSError as error:
        problems.append(f"exact worktree directory removal failed: {error!r}")

    try:
        if path_exists(worktree):
            problems.append(f"worktree directory remains: {worktree}")
    except OSError as error:
        problems.append(f"worktree directory verification raised {error!r}")

    try:
        registry = run_command(
            [
                "/usr/bin/git",
                "-C",
                str(project),
                "worktree",
                "list",
                "--porcelain",
            ],
            cwd=project,
            environment=environment,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        problems.append(f"worktree registry verification raised {error!r}")
    else:
        if registry.returncode != 0:
            problems.append(
                f"worktree registry verification failed: {registry.stderr!r}"
            )
        elif f"worktree {worktree}\n" in registry.stdout:
            problems.append("proof worktree remains in Git registry")

    try:
        branch = run_command(
            [
                "/usr/bin/git",
                "-C",
                str(project),
                "show-ref",
                "--verify",
                "--quiet",
                f"refs/heads/{PROOF_BRANCH}",
            ],
            cwd=project,
            environment=environment,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        problems.append(f"branch absence verification raised {error!r}")
    else:
        if branch.returncode == 0:
            problems.append("proof branch remains after cleanup")
        elif branch.returncode != 1:
            problems.append(f"branch absence verification exited {branch.returncode}")
    return problems


def _finish_after_cleanup(
    primary_error: BaseException | None,
    primary_traceback,
    cleanup_problems: list[str],
) -> None:
    if primary_error is not None:
        if cleanup_problems:
            print(
                f"cleanup defects after primary failure: {cleanup_problems!r}",
                file=sys.stderr,
            )
        raise primary_error.with_traceback(primary_traceback)
    if cleanup_problems:
        pytest.fail(f"real tooling proof cleanup failed: {cleanup_problems!r}")


def test_cleanup_faults_are_contained_and_primary_failure_is_preserved(
    tmp_path, capsys
):
    project = tmp_path / "project"
    project.mkdir()
    calls: list[list[str]] = []

    def injected_run(command, **_kwargs):
        calls.append(command)
        if command[-3:] == ["worktree", "list", "--porcelain"]:
            raise OSError("registry verification fault")
        if "show-ref" in command:
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    existence_checks = 0

    def injected_exists(_path):
        nonlocal existence_checks
        existence_checks += 1
        if existence_checks == 2:
            raise OSError("directory verification fault")
        return False

    problems = _cleanup_host_worktree(
        project,
        environment={},
        run_command=injected_run,
        path_exists=injected_exists,
    )

    assert any("directory verification fault" in problem for problem in problems)
    assert any("registry verification fault" in problem for problem in problems)
    assert "proof branch remains after cleanup" in problems
    assert any("show-ref" in command for command in calls)

    primary = RuntimeError("primary workload failure")
    with pytest.raises(RuntimeError, match="primary workload failure") as caught:
        _finish_after_cleanup(primary, primary.__traceback__, problems)
    assert caught.value is primary
    assert "cleanup defects after primary failure" in capsys.readouterr().err


def test_dynamic_sandbox_cleanup_uses_isolated_state_delta(tmp_path):
    removed: list[set[str]] = []

    def injected_list(_msb, **_kwargs):
        return {"preexisting", "resolved-after-copy-change"}

    def injected_cleanup(_msb, *, sandbox_names, **_kwargs):
        removed.append(sandbox_names)
        return []

    problems = _cleanup_new_sandboxes(
        tmp_path / "msb",
        cwd=tmp_path,
        environment={},
        initial_names={"preexisting"},
        preview_name="preview-derived",
        list_names=injected_list,
        cleanup=injected_cleanup,
    )

    assert problems == []
    assert removed == [{"preview-derived", "resolved-after-copy-change"}]


def test_complete_stdout_jsonl_parsing_is_race_free_and_failure_is_secret_safe():
    first = {"type": "thread.started", "thread_id": "first-event"}
    second = {"type": "turn.completed"}
    events = _parse_codex_jsonl(
        f"{json.dumps(first)}\nadded 2 packages in 9s\n{json.dumps(second)}\n"
    )
    assert events == [first, second]

    secret = "credential-material-must-not-appear"
    failed = subprocess.CompletedProcess(["sbx"], 7, secret, secret)
    with pytest.raises(AssertionError) as caught:
        _require_success(failed, "secret-bearing run")
    assert secret not in str(caught.value)

    with pytest.raises(pytest.fail.Exception) as caught:
        _parse_codex_jsonl(f"{json.dumps(first)}\n{secret}\n")
    assert secret not in str(caught.value)


def test_source_and_doctor_preflights_strip_and_withhold_credentials(tmp_path):
    secret = "credential-material-from-preflight"
    stripped = _credential_stripped_environment(
        {
            "HOME": str(tmp_path),
            "PATH": "/usr/bin:/bin",
            "OPENAI_API_KEY": secret,
            "GH_TOKEN": secret,
            "SERVICE_PASSWORD": secret,
        }
    )
    assert stripped == {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}

    valid_version = subprocess.CompletedProcess(
        ["git-gtr", "version"], 0, "git gtr version 2.8.0\n", ""
    )
    assert _validated_gtr_version_output(valid_version) == "git gtr version 2.8.0"

    invalid_version = subprocess.CompletedProcess(
        ["git-gtr", "version"],
        0,
        f"git gtr version 2.8.0\n{secret}\n",
        secret,
    )
    with pytest.raises(pytest.fail.Exception) as caught:
        _validated_gtr_version_output(invalid_version)
    assert secret not in str(caught.value)

    def failed_doctor(command, **_kwargs):
        return subprocess.CompletedProcess(command, 9, secret, secret)

    with pytest.raises(pytest.fail.Exception) as caught:
        _preflight_microsandbox(
            tmp_path / "msb",
            cwd=tmp_path,
            environment=stripped,
            sandbox_name=None,
            run_command=failed_doctor,
            list_names=lambda *_args, **_kwargs: pytest.fail(
                "list must not run after failed doctor"
            ),
        )
    assert secret not in str(caught.value)


def test_fresh_microsandbox_provisions_genie_gtr_and_seamless_codex(
    tmp_path, short_msb_home, live_mounted_hello_project
):
    if os.environ.get("LIBRESBX_TEST_TOOLING") != "1":
        pytest.skip("set LIBRESBX_TEST_TOOLING=1 for the real tooling proof")

    msb = _explicit_real_msb()
    root = tmp_path
    home = root / "tooling-home"
    project = live_mounted_hello_project
    template_dir = root / "xdg-config" / "libresbx" / "templates"
    template_assets = root / "template-assets"
    for directory in (home, template_dir, template_assets):
        directory.mkdir(parents=True)

    environment = os.environ.copy()
    environment.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(root / "xdg-config"),
            "XDG_CACHE_HOME": str(root / "xdg-cache"),
            "XDG_DATA_HOME": str(root / "xdg-data"),
            "XDG_STATE_HOME": str(root / "xdg-state"),
            "MSB_HOME": str(short_msb_home),
            "PATH": "/usr/bin:/bin",
            "TMPDIR": str(root / "tmp"),
        }
    )
    for variable in (
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "TMPDIR",
    ):
        Path(environment[variable]).mkdir(parents=True)
    for variable in (
        "CODEX_HOME",
        "GENIE_HOME",
        "GTR_WORKTREES_DIR",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_SYSTEM",
    ):
        environment.pop(variable, None)
    preflight_environment = _credential_stripped_environment(environment)

    exposed_msb = home / ".local" / "bin" / "msb"
    exposed_msb.parent.mkdir(parents=True)
    exposed_msb.symlink_to(msb)
    gtr_source, expected_gtr_version = _clean_gtr_source(preflight_environment)
    initial_sandbox_names = _preflight_microsandbox(
        exposed_msb,
        cwd=root,
        environment=preflight_environment,
        sandbox_name=None,
    )

    init = _run(
        ["/usr/bin/git", "init", "--initial-branch=main"],
        cwd=project,
        environment=preflight_environment,
        timeout=30,
    )
    _require_success(init, "hello repository initialization")
    for key, value in (
        ("user.name", "LibreSBX tooling proof"),
        ("user.email", "tooling-proof@libresbx.invalid"),
    ):
        configured = _run(
            ["/usr/bin/git", "config", "--local", key, value],
            cwd=project,
            environment=preflight_environment,
            timeout=30,
        )
        _require_success(configured, f"hello repository {key} configuration")
    (project / "hello.txt").write_text("hello from LibreSBX\n")
    commit = _run(
        ["/usr/bin/git", "add", "hello.txt"],
        cwd=project,
        environment=preflight_environment,
        timeout=30,
    )
    _require_success(commit, "hello repository index setup")
    commit = _run(
        ["/usr/bin/git", "commit", "-m", "Initial hello"],
        cwd=project,
        environment=preflight_environment,
        timeout=30,
    )
    _require_success(commit, "hello repository initial commit")
    assert not (project / ".libresbx").exists()

    proof_script = template_assets / "libresbx-tooling-proof"
    template = template_dir / "codex"
    _write_proof_script(proof_script)
    _write_template(template, gtr_source=gtr_source, proof_script=proof_script)

    auth_mode = _stage_codex_auth(home)
    arguments = ("codex", FIXED_PROMPT)
    preview = _run(
        _sbx_command("--dry-run", *arguments),
        cwd=project,
        environment=environment,
        timeout=120,
    )
    sandbox_name = _sandbox_name(preview)
    execute_line = preview.stdout.split("# execute\n", 1)[1].splitlines()[0]
    execute_arguments = shlex.split(execute_line)
    guest_argv = execute_arguments[execute_arguments.index("--") + 1 :]
    assert guest_argv == [
        "codex",
        "--dangerously-bypass-approvals-and-sandbox",
        "exec",
        "--dangerously-bypass-hook-trust",
        "--json",
        "--output-last-message",
        LAST_MESSAGE,
        FIXED_PROMPT,
    ]
    assert guest_argv.count("--dangerously-bypass-approvals-and-sandbox") == 1
    assert f"ENV {TEMPLATE_ENV_NAME} '<redacted>'" in preview.stdout
    assert f"{TEMPLATE_ENV_NAME}=<redacted>" in preview.stdout

    assert sandbox_name not in initial_sandbox_names, (
        f"derived test sandbox already exists: {sandbox_name}"
    )
    initial_registry = _run(
        ["/usr/bin/git", "worktree", "list", "--porcelain"],
        cwd=project,
        environment=preflight_environment,
        timeout=30,
    )
    _require_success(initial_registry, "hello worktree registry preflight")
    assert PROOF_BRANCH not in initial_registry.stdout
    assert not (project / ".gtr-worktrees" / PROOF_BRANCH).exists()

    primary_error: BaseException | None = None
    primary_traceback = None
    cleanup_problems: list[str] = []
    result: subprocess.CompletedProcess[str] | None = None
    observed_genie_version = "unavailable"
    try:
        result = _run_sbx_with_phase_timeouts(
            _sbx_command(*arguments), cwd=project, environment=environment
        )
        _require_success(result, "sandboxed Codex tooling proof")

        events = _parse_codex_jsonl(result.stdout)
        exact_calls = [
            call
            for call in _shell_tool_calls(events)
            if (
                len(shlex.split(str(call.get("command")))) == 3
                and Path(shlex.split(str(call.get("command")))[0]).name == "bash"
                and shlex.split(str(call.get("command")))[1] in {"-c", "-lc"}
                and shlex.split(str(call.get("command")))[2] == PROOF_COMMAND
            )
        ]
        assert exact_calls, "Codex emitted no exact tooling proof shell payload"
        call_ids = {
            call.get("id") for call in exact_calls if isinstance(call.get("id"), str)
        }
        assert len(call_ids) == 1, f"Codex used unexpected proof call ids: {call_ids!r}"
        completed_calls = [
            call
            for call in exact_calls
            if call.get("status") == "completed" or call.get("exit_code") is not None
        ]
        assert completed_calls, "Codex proof shell call never completed"
        assert all(call.get("exit_code") in (None, 0) for call in completed_calls)

        messages = _messages(events)
        bypass_messages = [message for message in messages if "hook" in message.lower()]
        assert bypass_messages
        assert set(bypass_messages) == {BYPASS_STATUS}
        combined = f"{result.stdout}\n{result.stderr}"
        forbidden_hook_interaction = re.compile(
            r"(?:hook|hooks).{0,80}(?:approv|dialog|prompt|do you trust|\(y/n\)|\[y/n\])|"
            r"(?:approv|dialog|prompt|do you trust|\(y/n\)|\[y/n\]).{0,80}"
            r"(?:hook|hooks)",
            re.IGNORECASE,
        )
        assert forbidden_hook_interaction.search(combined) is None

        artifact_path = project / PROOF_ARTIFACT
        assert artifact_path.is_file(), "guest did not write the tooling artifact"
        artifact = json.loads(artifact_path.read_text())
        expected_worktree = str(project / ".gtr-worktrees" / PROOF_BRANCH)
        assert set(artifact) == {
            "schema",
            "genie_version_output",
            "git_gtr_version_output",
            "git_gtr_list_output",
            "template_env",
            "branch",
            "worktree_path",
            "created",
            "listed",
            "removed",
        }
        assert artifact == {
            "schema": "libresbx-tooling-proof/v1",
            "genie_version_output": artifact["genie_version_output"],
            "git_gtr_version_output": expected_gtr_version,
            "git_gtr_list_output": artifact["git_gtr_list_output"],
            "template_env": TEMPLATE_ENV_VALUE,
            "branch": PROOF_BRANCH,
            "worktree_path": expected_worktree,
            "created": True,
            "listed": True,
            "removed": True,
        }
        assert isinstance(artifact["genie_version_output"], str)
        assert re.fullmatch(
            r"(?:genie\s+)?v?[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?",
            artifact["genie_version_output"].strip(),
            flags=re.IGNORECASE,
        )
        observed_genie_version = artifact["genie_version_output"].strip()
        assert expected_worktree in artifact["git_gtr_list_output"]
        assert PROOF_BRANCH in artifact["git_gtr_list_output"]
        assert not Path(expected_worktree).exists()
        final_registry = _run(
            ["/usr/bin/git", "worktree", "list", "--porcelain"],
            cwd=project,
            environment=preflight_environment,
            timeout=30,
        )
        _require_success(final_registry, "post-proof worktree registry")
        assert expected_worktree not in final_registry.stdout
        assert f"refs/heads/{PROOF_BRANCH}" not in final_registry.stdout
    except BaseException as error:
        primary_error = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problems.extend(
            _cleanup_new_sandboxes(
                exposed_msb,
                cwd=root,
                environment=preflight_environment,
                initial_names=initial_sandbox_names,
                preview_name=sandbox_name,
            )
        )
        cleanup_problems.extend(
            _cleanup_host_worktree(project, environment=preflight_environment)
        )
        print(
            "real-tooling-proof "
            f"sandbox={sandbox_name} auth={auth_mode} "
            f"genie={observed_genie_version!r} gtr={expected_gtr_version!r} "
            f"cleanup={'ok' if not cleanup_problems else cleanup_problems!r}"
        )

    _finish_after_cleanup(primary_error, primary_traceback, cleanup_problems)
