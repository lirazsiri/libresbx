"""Static contracts for the Python matrix and immutable workflow inputs."""

import re
import runpy
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"


def test_test_workflow_pins_third_party_actions_to_full_commit_shas():
    source = WORKFLOW.read_text()
    action_lines = re.findall(
        r"uses: (actions/(?:checkout|setup-python))@([^\s]+)\s+#\s+v[^\s]+",
        source,
    )

    assert {action for action, _revision in action_lines} == {
        "actions/checkout",
        "actions/setup-python",
    }
    assert all(re.fullmatch(r"[0-9a-f]{40}", revision) for _, revision in action_lines)


def test_restricted_path_gates_keep_the_setup_python_matrix_interpreter():
    source = WORKFLOW.read_text()
    assert 'python-version: ["3.10", "3.11", "3.12", "3.13"]' in source
    assert "id: selected_python" in source
    assert "print(sys.executable)" in source

    restricted_commands = [
        line.strip()
        for line in source.splitlines()
        if "run:" in line and "PATH=/usr/bin:/bin" in line
    ]
    assert restricted_commands
    assert all(
        '"${{ steps.selected_python.outputs.executable }}" -m' in command
        for command in restricted_commands
    )
    assert not any(re.search(r"PATH=/usr/bin:/bin.*\spython3?\s+-m", command) for command in restricted_commands)


def test_readme_test_command_does_not_bypass_an_active_virtualenv():
    readme = (ROOT / "README.md").read_text()
    assert 'PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v' in readme
    assert 'PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3' not in readme


def test_test_workflow_uses_the_scanned_wheels_and_builds_offline():
    source = WORKFLOW.read_text()
    assert "--require-hashes -r requirements-test.txt" in source
    assert "--no-index --no-deps --no-build-isolation -e ." in source
    assert "pip check" in source


def test_only_the_upload_jobs_receive_publishing_tokens():
    source = (WORKFLOW.parent / "publish.yml").read_text()
    build, publish = source.split("\n  publish:\n")
    assert "id-token:" not in build
    assert "gh release view" in build and "isDraft" in build
    assert "ref: refs/tags/" in build
    assert "bash distribution/wheel.sh" in build
    builder = (ROOT / "distribution" / "wheel.sh").read_text()
    for lock in ("build", "runtime"):
        assert f"--only-binary=:all: --require-hashes -r distribution/{lock}.txt" in builder
    assert "--no-index --no-deps dist/*.whl" in builder
    assert "path: dist/" in build
    assert "needs: build" in publish
    assert "environment: pypi" in publish
    assert "id-token: write" in publish
    assert "actions/download-artifact@" in publish
    assert "pypa/gh-action-pypi-publish@" in publish
    assert "actions/checkout@" not in publish and "run:" not in publish


def test_windows_wheel_publication_does_not_wait_for_other_platforms():
    source = (WORKFLOW.parent / "publish.yml").read_text()
    build, publish = source.split("\n  publish:\n")
    assert "python-${{ runner.os }}-${{ runner.arch }}" in build
    assert "pattern: ${{ env.ARTIFACTS }}" in publish
    assert "ARTIFACTS: python-Linux-*" in publish
    for system, runner, artifact in (
        ("windows", "windows-2025", "Windows-X64"),
        ("macos", "macos-15", "macOS-ARM64"),
    ):
        builder = build.split(f"  build-{system}:\n")[1].split("\n\n")[0]
        assert f"runs-on: {runner}" in builder and "steps: *build-wheel" in builder
        assert "needs:" not in builder
        uploader = publish.split(f"  publish-{system}:\n")[1].split("\n\n")[0]
        assert f"needs: build-{system}\n" in uploader
        assert f"ARTIFACTS: python-{artifact}\n" in uploader
        assert "environment: pypi" in uploader and "steps: *upload" in uploader


def test_feed_checks_validate_hashes_and_include_platform_pins(tmp_path):
    pins = runpy.run_path(str(ROOT / ".github/scripts/check_pins.py"))["pins"]
    lock = tmp_path / "requirements.txt"
    pin = 'example==1.0 ; sys_platform == "darwin"'
    digest = " --hash=sha256:" + "a" * 64
    lock.write_text(pin + digest * 2)
    assert pins(lock) == [("example", "1.0")]
    for invalid in (pin, pin + digest + " --hash=sha256:abc", pin + digest + "x"):
        lock.write_text(invalid)
        with pytest.raises(ValueError, match="SHA-256"):
            pins(lock)
