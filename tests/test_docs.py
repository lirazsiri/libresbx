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
    assert "No executable is copied" in prose
