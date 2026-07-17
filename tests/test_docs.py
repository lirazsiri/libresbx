"""Render-gated checks for the installed manual source."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from libresbx.cli import HELP_TEXT


def test_man_page_renders_usage_and_template_quick_start():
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
    assert "${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/templates/dev" in prose
    assert "project configuration selects another template" in prose
    assert "COPY gitconfig.txt /root/.gitconfig" in prose
    assert "sbx --template dev --dry-run git config --list" in prose
    assert "case-sensitive" in prose
    assert "trusted host configuration" in prose
    assert "RUN command" in prose
    assert "--verbose" in prose
    assert "COPY and RUN progress" in prose
    assert "PROFILE name" in prose
    assert "sbx run PROFILE" in prose
    assert "guest-private-state loss warning" in prose
    assert "msb rm --force --quiet" in prose
    assert "<redacted>" in prose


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


def test_template_discovery_and_quick_start_stay_aligned_on_public_surfaces():
    root = Path(__file__).parents[1]
    public_docs = (
        HELP_TEXT,
        (root / "README.md").read_text(),
    )
    shared_contract = (
        "extensionless",
        "XDG_CONFIG_HOME",
        "HOME/.config/libresbx/templates",
        "COPY",
        "RUN",
        "PROFILE",
        "PROFILE_ENV",
        "template dev",
        "--template dev --dry-run",
        ".libresbx",
        "default",
    )
    for document in public_docs:
        for phrase in shared_contract:
            assert phrase.casefold() in document.casefold()

    manual = (root / "sbx.1").read_text()
    assert "HOME/.config/libresbx/templates/dev" in manual
    assert "COPY gitconfig.txt /root/.gitconfig" in manual
    assert "sbx \\-\\-template dev \\-\\-dry\\-run" in manual
    assert "\\-\\-verbose" in manual


def test_readme_contains_the_complete_template_reference():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    full_contract = (
        "case-sensitive",
        "FROM",
        "COPY",
        "RUN",
        "PROFILE",
        "PROFILE_ENV",
        "sbx run PROFILE",
        "built-in profiles",
        "unchanged user arguments",
        "guest-private state will be lost",
        "fails closed",
        "msb rm --force --quiet",
        "<redacted>",
        "empty or comment-only",
        "default image",
        "trusted host configuration",
        "sources stable",
        "userspace ABI",
        "shell command or variable expansion",
        "not refreshed on reconnect",
    )
    for phrase in full_contract:
        assert phrase.casefold() in readme.casefold()

    template_section = readme.split("## Environment templates", 1)[-1]
    unsupported_claims = (
        "ENTRYPOINT",
        "CMD instruction",
        "profile inheritance",
        "trust database",
    )
    for claim in unsupported_claims:
        assert claim not in template_section


def test_readme_omits_runtime_plumbing_from_the_user_guide():
    readme = (Path(__file__).parents[1] / "README.md").read_text()

    for implementation_detail in (
        "per-layer download",
        "semantic digest",
        "--copy-file",
        "@openai/codex@",
        "@anthropic-ai/claude-code@",
        "Default bwrap mounts",
    ):
        assert implementation_detail not in readme


def test_external_genie_example_does_not_enter_production_source():
    package = Path(__file__).parents[1] / "src" / "libresbx"

    for source in package.glob("*.py"):
        assert "genie" not in source.read_text().casefold(), source
