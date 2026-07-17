"""Explicit opt-in proof for real Microsandbox environment templates."""

import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from libresbx.config import ConfigStore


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


@pytest.fixture
def isolated_workspaces():
    workspace = Path(__file__).parents[1]
    with (
        tempfile.TemporaryDirectory(prefix="lbx-") as root,
        tempfile.TemporaryDirectory(
            prefix=".lbx-selected-", dir=workspace
        ) as selected,
        tempfile.TemporaryDirectory(
            prefix=".lbx-default-", dir=workspace
        ) as default,
    ):
        yield Path(root), Path(selected), Path(default)


def _explicit_executable(variable: str, *, elf: bool = False) -> Path:
    raw = os.environ.get(variable)
    if not raw:
        pytest.skip(f"real template proof requires explicit {variable}")

    path = Path(raw)
    if not path.is_absolute():
        pytest.fail(f"{variable} must be an absolute path: {raw!r}")
    try:
        observed = path.stat()
        resolved = path.resolve(strict=True)
    except OSError as error:
        pytest.fail(f"{variable} is unavailable: {raw!r}: {error}")
    if resolved != path:
        pytest.fail(f"{variable} must already be resolved: {raw!r} -> {resolved}")
    if not stat.S_ISREG(observed.st_mode) or not os.access(path, os.X_OK):
        pytest.fail(f"{variable} must name a regular executable: {raw!r}")
    if elf:
        try:
            with path.open("rb") as executable:
                header = executable.read(4)
        except OSError as error:
            pytest.fail(f"cannot validate {variable} ELF input: {error}")
        if header != b"\x7fELF":
            pytest.fail(f"{variable} must name the real Genie ELF executable")
    return path


def _required_version_metadata(executable: Path) -> Path:
    metadata = executable.with_name("VERSION")
    try:
        observed = metadata.lstat()
    except OSError as error:
        pytest.fail(f"Genie VERSION metadata is unavailable: {metadata}: {error}")
    if stat.S_ISLNK(observed.st_mode) or not stat.S_ISREG(observed.st_mode):
        pytest.fail(f"Genie VERSION metadata must be a regular non-symlink: {metadata}")
    return metadata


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


def _run_libresbx(
    project: Path,
    environment: dict[str, str],
    *arguments: str,
    timeout: float = 900,
) -> subprocess.CompletedProcess[str]:
    return _run(
        [sys.executable, "-m", "libresbx.cli", *arguments],
        cwd=project,
        environment=environment,
        timeout=timeout,
    )


def _require_success(result: subprocess.CompletedProcess[str], operation: str) -> None:
    assert result.returncode == 0, (
        f"{operation} failed: exit={result.returncode}, "
        f"stdout={result.stdout!r}, stderr={result.stderr!r}"
    )


def _sandbox_name(preview: subprocess.CompletedProcess[str]) -> str:
    _require_success(preview, "template dry-run")
    try:
        create_line = preview.stdout.split("# create-if-missing\n", 1)[1].split(
            "\n\n", 1
        )[0]
        arguments = shlex.split(create_line)
        name = arguments[arguments.index("--name") + 1]
    except (IndexError, ValueError) as error:
        pytest.fail(f"dry-run has no managed sandbox name: {preview.stdout!r}: {error}")
    assert name.startswith("sbx-")
    return name


def _preflight(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
    names: tuple[str, str],
) -> None:
    """Skip only recognized host denials before any guest acquisition."""

    for description, command in (
        ("capability", [str(msb), "doctor"]),
        ("list", [str(msb), "list", "--format", "json"]),
    ):
        result = _run(command, cwd=cwd, environment=environment, timeout=120)
        if result.returncode != 0:
            detail = f"stdout={result.stdout!r}, stderr={result.stderr!r}"
            diagnostic = f"{result.stdout}\n{result.stderr}".casefold()
            if any(denial in diagnostic for denial in KNOWN_PREFLIGHT_DENIALS):
                pytest.skip(
                    f"real Microsandbox {description} preflight denied: {detail}"
                )
            pytest.fail(
                f"real Microsandbox {description} preflight failed: "
                f"exit={result.returncode}, {detail}"
            )
        if description == "list":
            try:
                records = json.loads(result.stdout)
            except json.JSONDecodeError as error:
                pytest.fail(
                    f"Microsandbox preflight returned invalid list JSON: {error}"
                )
            assert isinstance(records, list)
            listed = {
                record.get("name") for record in records if isinstance(record, dict)
            }
            assert listed.isdisjoint(names), (
                "randomly named real-test sandboxes already exist",
                listed.intersection(names),
            )


def _normalized_version(output: str, *, source: str) -> str:
    normalized = " ".join(output.split())
    versions = re.findall(r"(?<![0-9])(?:[0-9]+\.){2,}[0-9]+(?![0-9])", normalized)
    assert len(versions) == 1, f"{source} has no unique normalized version: {output!r}"
    return versions[0]


def _cleanup_sandboxes(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
    names: dict[str, str],
) -> tuple[str | None, str]:
    removals: dict[str, tuple[int | None, str]] = {}
    for project, name in names.items():
        try:
            result = _run(
                [str(msb), "rm", "--force", "--quiet", name],
                cwd=cwd,
                environment=environment,
                timeout=180,
            )
            removals[project] = (result.returncode, result.stderr)
        except (OSError, subprocess.SubprocessError) as error:
            removals[project] = (None, repr(error))

    try:
        listing = _run(
            [str(msb), "list", "--format", "json"],
            cwd=cwd,
            environment=environment,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as error:
        evidence = f"removals={removals!r}; final-list-exception={error!r}"
        return f"cleanup could not verify sandbox absence: {evidence}", evidence

    evidence = (
        f"removals={removals!r}; final-list-exit={listing.returncode}; "
        f"final-list-stderr={listing.stderr!r}"
    )
    if listing.returncode != 0:
        return f"cleanup list failed: {evidence}", evidence
    try:
        records = json.loads(listing.stdout)
    except json.JSONDecodeError as error:
        return f"cleanup list returned invalid JSON ({error}): {evidence}", evidence
    if not isinstance(records, list):
        return f"cleanup list returned a non-list document: {evidence}", evidence

    listed = {record.get("name") for record in records if isinstance(record, dict)}
    remaining = {
        project: name for project, name in names.items() if name in listed
    }
    if remaining:
        diagnostics = {project: removals[project] for project in remaining}
        return (
            f"managed sandboxes remain after cleanup: {remaining!r}; "
            f"removal diagnostics={diagnostics!r}; {evidence}",
            evidence,
        )
    return None, evidence


def test_real_user_global_genie_template_is_opt_in_and_cleanup_is_complete(
    isolated_workspaces,
):
    msb_input = _explicit_executable("LIBRESBX_TEST_MSB")
    genie_input = _explicit_executable("LIBRESBX_TEST_GENIE", elf=True)
    genie_version_metadata = _required_version_metadata(genie_input)

    root, selected_project, default_project = isolated_workspaces
    home = root / "home"
    xdg_config = root / "xdg-config"
    for directory in (home, xdg_config, selected_project, default_project):
        directory.mkdir(parents=True, exist_ok=True)

    exposed_msb = home / ".local" / "bin" / "msb"
    exposed_msb.parent.mkdir(parents=True)
    exposed_msb.symlink_to(msb_input)
    template = xdg_config / "libresbx" / "templates" / "local-genie"
    template.parent.mkdir(parents=True)
    template.write_text(
        f"COPY {shlex.quote(str(genie_input))} /usr/local/bin/genie\n"
        f"COPY {shlex.quote(str(genie_version_metadata))} /usr/local/bin/VERSION\n"
    )
    selected_config = Path(
        ConfigStore(
            str(selected_project), home=str(home), xdg_config_home=str(xdg_config)
        ).path
    )
    selected_config.parent.mkdir(parents=True)
    selected_config.write_text("template local-genie\n")
    assert not (default_project / ".libresbx").exists()

    environment = os.environ.copy()
    environment.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(root / "xdg-cache"),
            "XDG_DATA_HOME": str(root / "xdg-data"),
            "XDG_STATE_HOME": str(root / "xdg-state"),
            "MSB_HOME": str(root / "m"),
            "PATH": "/usr/bin:/bin",
            "TMPDIR": str(root / "tmp"),
        }
    )
    for variable in (
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "MSB_HOME",
        "TMPDIR",
    ):
        Path(environment[variable]).mkdir(parents=True)

    selected_preview = _run_libresbx(
        selected_project, environment, "--dry-run", "genie", "--version"
    )
    default_preview = _run_libresbx(
        default_project, environment, "--dry-run", "true"
    )
    default_missing_preview = _run_libresbx(
        default_project, environment, "--dry-run", "genie", "--version"
    )
    selected_name = _sandbox_name(selected_preview)
    default_name = _sandbox_name(default_preview)
    assert _sandbox_name(default_missing_preview) == default_name
    assert selected_name != default_name
    assert f"# resolved-file {template}" in selected_preview.stdout
    assert f"COPY {genie_input} /usr/local/bin/genie" in selected_preview.stdout
    assert (
        f"COPY {genie_version_metadata} /usr/local/bin/VERSION"
        in selected_preview.stdout
    )
    assert f"--copy-file {genie_input}:/usr/local/bin/genie" in selected_preview.stdout
    assert (
        f"--copy-file {genie_version_metadata}:/usr/local/bin/VERSION"
        in selected_preview.stdout
    )
    assert "# environment-template" not in default_preview.stdout

    names = {"selected": selected_name, "default": default_name}
    _preflight(
        exposed_msb,
        cwd=root,
        environment=environment,
        names=(selected_name, default_name),
    )

    host_version_result = _run(
        [str(genie_input), "--version"],
        cwd=root,
        environment=environment,
        timeout=30,
    )
    _require_success(host_version_result, "exact host Genie version probe")
    expected_version = _normalized_version(
        host_version_result.stdout, source="exact host Genie executable"
    )

    primary_error: BaseException | None = None
    primary_traceback = None
    cleanup_problem: str | None = None
    cleanup_evidence = "cleanup did not run"
    try:
        selected = _run_libresbx(
            selected_project, environment, "genie", "--version"
        )
        _require_success(selected, "selected-template Genie workload")
        guest_version = _normalized_version(
            selected.stdout, source="selected-template guest Genie"
        )
        assert guest_version == expected_version

        default_true = _run_libresbx(default_project, environment, "true")
        _require_success(default_true, "no-template true workload")
        default_missing = _run_libresbx(
            default_project, environment, "genie", "--version"
        )
        missing_evidence = f"{default_missing.stdout}\n{default_missing.stderr}"
        assert default_missing.returncode != 0, (
            "no-template Genie probe unexpectedly succeeded: "
            f"evidence={missing_evidence!r}"
        )
        lowered = missing_evidence.casefold()
        for provider_evidence in ("genie", "execfailed", "notfound", "enoent"):
            assert provider_evidence in lowered, (
                "nonzero result lacked Microsandbox spawn missing-executable "
                f"evidence {provider_evidence!r}: {missing_evidence!r}"
            )
    except BaseException as error:
        primary_error = error
        primary_traceback = error.__traceback__
    finally:
        cleanup_problem, cleanup_evidence = _cleanup_sandboxes(
            exposed_msb,
            cwd=root,
            environment=environment,
            names=names,
        )
        print(
            "real-template-cleanup "
            f"selected={selected_name} default={default_name} {cleanup_evidence}"
        )

    if primary_error is not None:
        if cleanup_problem is not None:
            print(
                f"cleanup failure after primary workload failure: {cleanup_problem}",
                file=sys.stderr,
            )
        raise primary_error.with_traceback(primary_traceback)
    if cleanup_problem is not None:
        pytest.fail(cleanup_problem)
