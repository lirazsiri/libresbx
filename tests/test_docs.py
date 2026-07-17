"""Render-gated checks for the installed manual source."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from libresbx.cli import HELP_TEXT


def test_man_page_renders_and_describes_acquisition_free_preview():
    renderer = shutil.which("groff")
    if renderer is None:
        pytest.skip("manual rendering unavailable: groff is not installed")
    manual = Path(__file__).parents[1] / "sbx.1"

    rendered = subprocess.run(
        [renderer, "-man", "-Tutf8", str(manual)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    rendered = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
    prose = " ".join(rendered.split())

    assert "without acquiring resources" in prose
    assert "command is run" in prose
    assert "Microsandbox v0.6.6" in prose
    assert "msb doctor" in prose
    assert "initial private copy" in prose
    assert "live read-write host mounts" in prose
    assert "configuration contents are hidden" in prose
    assert "--template SELECTOR" in prose
    assert "template SELECTOR" in prose
    assert "case-sensitive" in prose
    assert "empty or comment-only" in prose
    assert "trusted host configuration" in prose
    assert "userspace ABI" in prose
    assert "--copy-file" in prose


def test_public_docs_commit_to_an_off_the_shelf_open_source_runtime():
    root = Path(__file__).parents[1]
    public_docs = (root / "README.md").read_text() + (root / "sbx.1").read_text()

    assert "github.com/superradcompany/microsandbox" in public_docs
    assert "does not construct a" in public_docs
    assert "No daemon, Docker account" in public_docs
    for abandoned_design in ("Docker Sandbox", "docker-sbx", "Kata Containers"):
        assert abandoned_design not in public_docs


def test_template_option_and_directive_do_not_drift_between_public_surfaces():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    for spelling in ("--template SELECTOR", "template SELECTOR"):
        assert spelling in HELP_TEXT
        assert spelling in readme
    assert '.BI \\-\\-template " SELECTOR"' in manual
    assert '.BI template " SELECTOR"' in manual


def test_template_contract_stays_aligned_between_readme_and_manual():
    root = Path(__file__).parents[1]
    public_docs = (
        (root / "README.md").read_text(),
        (root / "sbx.1").read_text(),
    )
    shared_contract = (
        "extensionless",
        "XDG_CONFIG_HOME",
        "HOME/.config/libresbx/templates",
        "case-sensitive",
        "FROM",
        "COPY",
        "empty or comment-only",
        "default image",
        "trusted host configuration",
        "keep sources stable",
        "userspace ABI",
        "effective image",
    )
    for document in public_docs:
        for phrase in shared_contract:
            assert phrase.casefold() in document.casefold()

    template_sections = tuple(
        document.split("Environment templates", 1)[-1]
        if "Environment templates" in document
        else document.split("ENVIRONMENT TEMPLATES", 1)[-1]
        for document in public_docs
    )
    unsupported_claims = ("Dockerfile", "RUN instruction", "inheritance", "registry")
    for section in template_sections:
        for claim in unsupported_claims:
            assert claim not in section


def test_external_genie_example_does_not_enter_production_source():
    package = Path(__file__).parents[1] / "src" / "libresbx"

    for source in package.glob("*.py"):
        assert "genie" not in source.read_text().casefold(), source
