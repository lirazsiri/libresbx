"""Fail-closed contracts for removed command-line controls."""

from pathlib import Path

import pytest

from conftest import run_sandbox


REMOVED_OPTIONS = (
    "--kvm",
    "--kvm=true",
    "--no-kvm",
    "--no-kvm=true",
    "--bwrap",
    "--bwrap=true",
    "--ptrace",
    "--ptrace=true",
    "--no-ptrace",
    "--no-ptrace=true",
    "--live-workspace",
)


def _microsandbox(isolated_user_environment, body):
    path = isolated_user_environment["home"] / ".local" / "bin" / "msb"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o700)
    return path


@pytest.mark.parametrize("option", REMOVED_OPTIONS)
@pytest.mark.parametrize("prefix", [(), ("run",)])
def test_removed_option_is_rejected_before_config_or_provider_activity(
    option, prefix, isolated_user_environment, tmp_cwd, fake_command
):
    provider_marker = Path(tmp_cwd) / "provider-launched"
    fake_command("msb", f"#!/bin/sh\n: > {provider_marker}\n")
    config = isolated_user_environment["home"] / ".config" / "libresbx" / "config"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("unknown-if-loaded\n")

    result = run_sandbox([*prefix, option], cwd=tmp_cwd)

    assert result.returncode != 0
    assert option in (result.stdout + result.stderr)
    assert "unknown-if-loaded" not in (result.stdout + result.stderr)
    assert not provider_marker.exists()


@pytest.mark.parametrize("option", REMOVED_OPTIONS)
def test_removed_option_spelling_after_separator_is_a_workload_argument(
    option, tmp_cwd, isolated_user_environment
):
    _microsandbox(
        isolated_user_environment,
        "#!/bin/sh\n"
        "if [ \"$1\" = --version ]; then echo 'msb 0.6.8'; exit 0; fi\n"
        "exit 91\n",
    )
    # A writable working directory must not include the host provider.
    project = Path(tmp_cwd) / "project"
    project.mkdir()
    result = run_sandbox(
        [
            "--disable-git-isolation",
            "--dry-run",
            "run",
            "--",
            "printf",
            "%s",
            option,
        ],
        cwd=project,
    )

    assert result.returncode == 0
    assert option in result.stdout


@pytest.mark.parametrize("directive", ["kvm", "bwrap", "ptrace"])
@pytest.mark.parametrize("scope", ["global", "project"])
def test_removed_config_directive_reports_path_and_line(
    directive, scope, isolated_user_environment, tmp_cwd, fake_command
):
    provider_marker = Path(tmp_cwd) / "provider-launched"
    fake_command("msb", f"#!/bin/sh\n: > {provider_marker}\n")
    root = isolated_user_environment["home"] / ".config" / "libresbx"
    if scope == "global":
        config = root / "config"
    else:
        encoded = str(Path(tmp_cwd).resolve()).replace("/", "-").replace(".", "-")
        config = root / "projects" / encoded / "config"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f"# retained comment\n{directive}\n")

    result = run_sandbox(
        ["true"], cwd=tmp_cwd, env={"XDG_CONFIG_HOME": str(root.parent)}
    )

    assert result.returncode != 0
    assert f"{config}:2: unknown directive '{directive}'" in result.stderr
    assert not provider_marker.exists()


@pytest.mark.parametrize("mode", ["missing", "non-executable"])
def test_unavailable_microsandbox_never_runs_workload_on_host(
    mode, tmp_cwd, isolated_user_environment
):
    marker = Path(tmp_cwd) / "host-workload-ran"
    if mode == "non-executable":
        candidate = isolated_user_environment["home"] / ".local" / "bin" / "msb"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_text("#!/bin/sh\nexit 0\n")

    result = run_sandbox(
        ["sh", "-c", f"touch {marker}"],
        cwd=tmp_cwd,
    )

    assert result.returncode != 0
    assert "Microsandbox" in (result.stdout + result.stderr)
    assert not marker.exists()


def test_provider_kvm_failure_is_surfaced_without_host_fallback(
    tmp_cwd, isolated_user_environment
):
    marker = Path(tmp_cwd) / "host-workload-ran"
    recorder = Path(tmp_cwd) / "provider-argv"
    _microsandbox(
        isolated_user_environment,
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {recorder}\n"
        "if [ \"$1\" = --version ]; then echo 'msb 0.6.8'; exit 0; fi\n"
        "if [ \"$1\" = list ]; then echo '[]'; exit 0; fi\n"
        "if [ \"$1 $2\" = 'image pull' ]; then exit 0; fi\n"
        "if [ \"$1 $2\" = 'image inspect' ]; then\n"
        "  printf '{\"reference\":\"%s\",\"digest\":\"sha256:%064d\",' \"$3\" 0\n"
        "  printf '\"config\":{\"labels\":{}}}\\n'\n"
        "  exit 0\n"
        "fi\n"
        "echo 'KVM unavailable from provider' >&2\n"
        "exit 42\n",
    )

    result = run_sandbox(
        ["--no-docker", "sh", "-c", f"touch {marker}"], cwd=tmp_cwd
    )

    assert result.returncode != 0
    assert "KVM unavailable from provider" in result.stderr
    assert recorder.read_text().splitlines()[0] == "--version"
    assert any(
        line.startswith("create ") for line in recorder.read_text().splitlines()
    )
    assert not marker.exists()
