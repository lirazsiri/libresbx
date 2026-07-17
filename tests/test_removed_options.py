"""Regression coverage for options removed with the abandoned experiment."""

from pathlib import Path

import pytest

from conftest import run_sandbox


def _tree_contents(root):
    """Return a stable snapshot of paths and file contents below root."""
    root = Path(root)
    return [
        (path.relative_to(root), path.is_dir(), None if path.is_dir() else path.read_bytes())
        for path in sorted(root.rglob("*"))
    ]


@pytest.mark.parametrize(
    "option",
    ["--fork", "--fork=name", "--fork-cleanup", "--bwrap", "--kvm"],
)
def test_removed_option_is_rejected_without_side_effects(
    option, isolated_user_environment, tmp_cwd, fake_command
):
    marker = Path(tmp_cwd) / "helper-launched"
    fake_command("bwrap", f"#!/bin/sh\n: > {marker}\n")
    before = _tree_contents(tmp_cwd)

    result = run_sandbox([option], cwd=tmp_cwd)

    assert result.returncode == 1
    assert f"Unknown option: {option}" in (result.stdout + result.stderr)
    assert not marker.exists()
    assert _tree_contents(tmp_cwd) == before
