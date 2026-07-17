"""Render-gated checks for the installed manual source."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from libresbx.cli import HELP_TEXT
from libresbx.sbx_compat import help_text as compatibility_help_text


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
    assert "host-owned config files are not projected" in prose
    assert "--template SELECTOR" in prose
    assert "template SELECTOR" in prose
    assert "${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/templates/dev" in prose
    assert "global default template" in prose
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
    assert "not full Docker compatibility" in prose
    assert "./project instead of project" in prose
    assert "effective project cwd" in prose
    assert "host-owned project configuration" in prose
    assert "identity under" in prose
    assert "Repository-local .libresbx remains ignored" in prose
    assert "not Docker output schemas" in prose
    assert "sbx --debug diagnose" in prose
    assert "Unknown operands remain managed workloads" in prose
    assert "create and clone state" in prose


def test_public_docs_commit_to_an_off_the_shelf_open_source_runtime():
    root = Path(__file__).parents[1]
    public_docs = (root / "README.md").read_text() + (root / "sbx.1").read_text()

    assert "github.com/superradcompany/microsandbox" in public_docs
    assert "does not construct a" in public_docs
    assert "No daemon, Docker account" in public_docs
    assert "not full Docker compatibility" in public_docs
    assert "translation-only" in public_docs
    for abandoned_design in ("docker-sbx", "Kata Containers"):
        assert abandoned_design not in public_docs


def test_compatibility_contract_is_discoverable_on_every_public_surface():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    shared_plain_contract = (
        "not full Docker compatibility",
        "./project",
        ".libresbx",
        "host-owned project configuration",
        "default-template identity",
        "effective",
        "--interactive",
        "--tty",
        "--workdir",
        "--user",
        "NAME=VALUE",
        "--force",
        "NAME:/absolute/path",
        "Microsandbox",
        "diagnose",
        "provider-free help",
        "Unknown",
        "managed",
        "deferred",
    )
    for document in (HELP_TEXT, readme):
        document = " ".join(document.split())
        for phrase in shared_plain_contract:
            assert phrase.casefold() in document.casefold(), phrase

    manual_contract = (
        "not full Docker compatibility",
        "./project",
        "effective project cwd",
        "host-owned project configuration",
        "default-template identity",
        "NAME=VALUE",
        "NAME:/absolute/path",
        "existing Microsandbox authority",
        "Unknown operands remain managed",
        "output/upload flags",
        "\\-\\-fix",
        "\\-y",
        "create and clone state",
    )
    manual_prose = " ".join(manual.split())
    for phrase in manual_contract:
        assert phrase.casefold() in manual_prose.casefold(), phrase

    for document in (HELP_TEXT, readme, manual):
        assert "Docker runtime is required" not in document
        assert "full Docker Sandbox compatibility" not in document


def test_compatibility_help_and_docs_pin_the_exact_edge_rules():
    root = Path(__file__).parents[1]
    help_text = " ".join(HELP_TEXT.split())
    run_help = " ".join(compatibility_help_text("run").split())
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    assert "post-run cpu/memory options must use the split" in help_text.casefold()
    assert "With no WORKSPACE, the invocation cwd remains effective" in help_text
    assert "host-owned project configuration/default-template identity" in help_text
    assert "repository-local .libresbx remains ignored" in help_text.casefold()
    assert "host-owned project configuration/default-template identity" in run_help
    assert "repository-local .libresbx remains ignored" in run_help.casefold()
    assert "an unset name fails locally" in help_text
    assert "-t, -it, and -ti" in help_text
    assert "Force may appear among the names" in help_text
    assert "semantic" in help_text.casefold()
    assert "LibreSBX global options before the command" in help_text
    assert "repair flags (--fix/-y)" in help_text

    for phrase in (
        "Attached forms",
        "Bare tokens",
        "outer invocation directory",
        "host-owned project configuration and default-template identity",
        "Repository-local `.libresbx` remains ignored",
        "fails locally if it is malformed or unset",
        "force may appear before, between, or after names",
        "Exactly one endpoint",
        "existing Microsandbox authority",
        "output/upload options",
        "unrecognized commands remain managed workloads",
    ):
        assert phrase.casefold() in readme.casefold(), phrase

    for phrase in (
        "Attached forms",
        "Bare relative tokens",
        "outer invocation directory",
        "host-owned project configuration and default-template identity",
        "Repository-local",
        "malformed or unset",
        "before, between, or after names",
        "exactly one sandbox endpoint",
        "existing Microsandbox authority",
        "output/upload flags",
        "global option before the first operand",
    ):
        assert phrase.casefold() in manual.casefold(), phrase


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
        "projects/",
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
