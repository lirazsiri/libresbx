"""Render-gated checks for the installed manual source."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_man_page_renders_and_describes_acquisition_free_preview():
    renderer = shutil.which("groff")
    if renderer is None:
        pytest.skip("manual rendering unavailable: groff is not installed")
    manual = Path(__file__).parents[1] / "bww.1"

    rendered = subprocess.run(
        [renderer, "-man", "-Tutf8", str(manual)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    prose = " ".join(rendered.split())

    assert "without acquiring resources" in prose
    assert "command is run" in prose
    assert "Microsandbox v0.6.6" in prose
    assert "msb doctor" in prose
    assert "initial private copy" in prose
    assert "live read-write host mounts" in prose
    assert "configuration contents are hidden" in prose


def test_public_docs_commit_to_an_off_the_shelf_open_source_runtime():
    root = Path(__file__).parents[1]
    public_docs = (root / "README.md").read_text() + (root / "bww.1").read_text()

    assert "github.com/superradcompany/microsandbox" in public_docs
    assert "does not construct a" in public_docs
    assert "No daemon, Docker account" in public_docs
    for abandoned_design in ("Docker Sandbox", "docker-sbx", "Kata Containers"):
        assert abandoned_design not in public_docs
