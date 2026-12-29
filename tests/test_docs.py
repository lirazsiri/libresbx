"""Render-gated checks for the installed manual source."""

import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from setuptools.config.pyprojecttoml import load_file

from libresbx.cli import HELP_TEXT
from libresbx.config import (
    BOOLEAN_DIRECTIVES,
    PATH_DIRECTIVES,
    SCALAR_DIRECTIVES,
    ConfigStore,
)
from libresbx.sbx_compat import help_text as compatibility_help_text


def test_high_level_descriptions_highlight_private_git_sync():
    root = Path(__file__).parents[1]
    readme_intro = (root / "README.md").read_text().split("## Install", 1)[0]
    manual_description = (root / "sbx.1").read_text().split(
        ".SH DESCRIPTION\n", 1
    )[1].split("\n.SH ", 1)[0]
    project = load_file(root / "pyproject.toml")["project"]

    for surface in (
        " ".join(readme_intro.split()),
        " ".join(manual_description.replace("\\-", "-").split()),
        " ".join(HELP_TEXT.split()),
        project["description"],
    ):
        normalized = surface.casefold()
        assert (
            "private" in normalized
            or "isolated copy" in normalized
            or "own writable copy" in normalized
        )
        assert "committed" in normalized or "automatic return" in normalized
        assert "host" in normalized
        assert (
            "remote branch" in normalized
            or "remote-tracking ref" in normalized
        )

    manual_paragraphs = manual_description.split(".PP\n")
    happy_path = manual_paragraphs[1]
    direct_host_access = manual_paragraphs[2]
    assert "By default" in happy_path
    assert "Git worktree" in happy_path
    assert "disable\\-git\\-isolation" not in happy_path
    assert "outside a Git worktree" in direct_host_access
    assert "disable\\-git\\-isolation" in direct_host_access
    assert "affect host files immediately" in direct_host_access


def test_man_run_subsection_states_that_run_is_implicit():
    manual = (Path(__file__).parents[1] / "sbx.1").read_text()
    run_section = manual.split(".SS run\n", 1)[1].split("\n.SS ls", 1)[0]
    run_prose = " ".join(run_section.split())

    assert (
        "The .B run command is implicit unless another supported command is "
        "explicitly named" in run_prose
    )


def test_readme_and_manual_avoid_internal_shorthand():
    root = Path(__file__).parents[1]
    public_docs = "\n".join(
        (root / name).read_text().casefold() for name in ("README.md", "sbx.1")
    )

    for jargon in (
        "non-git launches",
        "managed invocation",
        "managed run",
        "launch directory",
        "workload",
        "live write path",
        "selector's scope",
        "complete inventory",
        "known partial results",
        "sandbox identity",
        "runtime state",
        "credential boundary",
        "automatic lifecycle return",
        "outbound direction",
        "owned namespace",
        "converges both",
        "template standalone",
        "host-agent provisioning",
        "effective configuration home",
        "supported git worktree",
        "automatic lifecycle return",
        "are also accepted immediately after",
        "may also appear immediately after",
        "executable reason",
        "use the printed prefix",
        "force-updated and deleted guest branches",
        "live host mounts",
        "git isolation and seed settings",
        "authentication must also be compatible",
        "credential compatibility checks",
    ):
        assert jargon not in public_docs, jargon


def test_template_extension_and_entrypoint_reuse_are_documented():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()
    readme_prose = " ".join(readme.split())
    manual_prose = " ".join(manual.split())

    assert "without `FROM` extends the built-in template" in readme_prose
    assert "Adding `FROM` replaces the built-in image and setup" in readme_prose
    assert "keeping the built-in image and agent" in manual_prose
    assert "does not create a new sandbox" in manual_prose


def test_builtin_agent_template_contract_omits_internal_setup_details():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    for phrase in (
        "extends the corresponding built-in template",
        "should not install or update the agent itself",
        "replace the built-in image and setup",
        "does not install the agent automatically",
    ):
        assert phrase in manual
    for implementation_detail in (
        "compatible local Linux x86-64 agent installation",
        "read-only mount",
        "built-in network installation",
    ):
        assert implementation_detail not in manual
        assert implementation_detail not in readme


def test_detachable_session_contract_omits_helper_implementation():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    for implementation_detail in (
        "dtach",
        "packaged fallback",
        "guest package manager",
        "fallback replacement",
    ):
        assert implementation_detail not in manual.casefold()
        assert implementation_detail not in readme.casefold()
    for phrase in ("--detachable", "Ctrl-P Ctrl-Q", "sbx attach"):
        assert phrase in manual
        assert phrase in readme


def test_command_syntax_uses_canonical_names_without_alias_duplication():
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    manual = (Path(__file__).parents[1] / "sbx.1").read_text()
    run_help = compatibility_help_text("run")

    for document in (readme, manual, run_help):
        assert "RUN_OPTIONS" not in document
        assert "[WORKSPACE]" not in document
        assert "PROJECT_DIR" not in document
    assert "\nlibresbx [OPTIONS]" not in manual
    assert "\nsbx doctor\n" not in manual
    assert "run AGENT [ARG...]" in manual
    assert "run AGENT [DIRECTORY]" not in manual
    assert "DIRECTORY COMMAND [ARG...]" in run_help
    assert "DIRECTORY AGENT" not in run_help
    assert "sbx cp SOURCE DESTINATION" in manual
    assert "sbx help COMMAND" in manual


def test_name_help_distinguishes_managed_run_selection_from_exec():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    run_help = " ".join(compatibility_help_text("run").split())
    exec_help = " ".join(compatibility_help_text("exec").split())

    assert "Select a sandbox for this managed run" in HELP_TEXT
    assert "Select a sandbox for this managed run" in run_help
    assert "Use the named sandbox's stored workspace mode" in run_help
    assert "`--name SELECTOR` to select a specific sandbox" in readme
    assert "existing launch directory matching one sandbox" in exec_help
    assert "claude, codex, and opencode plus bare bash" in exec_help
    assert "automatically receive a terminal" in exec_help
    assert "--no-tty" in exec_help
    assert "Explicit -i, -t, or --no-tty options take precedence" in exec_help


def test_claude_account_snapshot_boundary_is_precise_in_deep_reference():
    root = Path(__file__).parents[1]
    guide = " ".join(
        (root / "docs" / "credential-isolation.md").read_text().split()
    )
    manual = " ".join(
        (root / "sbx.1").read_text().replace("\\-", "-").split()
    )

    for phrase in (
        "fresh sandbox",
        "built-in `sbx claude`",
        "subscription authentication",
        "hasCompletedOnboarding: true",
        "complete non-empty account",
        "guest-local",
        "/home/agent/.claude.json",
        "credential-only",
        "show onboarding",
        "incomplete identity fields",
        "does not grant authentication",
        "API-key authentication",
        "standalone custom `FROM` templates",
        "command overrides whose first word is not `claude`",
    ):
        assert phrase.casefold() in guide.casefold(), phrase
    for phrase in (
        "fresh built-in Claude invocation",
        "non-secret account and onboarding settings",
        "docs/credential-isolation.md",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    for implementation_detail in (
        "complete account identity",
        "validated theme",
        "command override whose first word is not",
        "No other host setting is projected",
    ):
        assert implementation_detail.casefold() not in manual.casefold()


def test_host_clipboard_paste_is_actionable_without_runtime_plumbing():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme = " ".join(raw_readme.split())
    manual = " ".join(raw_manual.replace("\\-", "-").split())

    installation = (root / "docs/installation.md").read_text()
    assert "(docs/installation.md)" in raw_readme
    for package in ("wl-clipboard", "xclip"):
        assert package in installation

    readme_contract = (
        "press Ctrl+V",
        "paths inside the sandbox",
        "interactive `sbx codex` or `sbx claude`",
    )
    for phrase in readme_contract:
        assert phrase.casefold() in readme.casefold(), phrase

    actionable_contract = (
        "local Linux desktop",
        "file paste is available",
        "interactive",
        "copying a file, directory, or image",
        "without a command override",
        "copies it into the guest",
        "pastes its path into the session",
        "Ordinary text paste",
        "sbx cp",
    )
    for phrase in actionable_contract:
        assert phrase.casefold() in manual.casefold(), phrase

    for agent in ("`codex`", "`claude`"):
        assert agent in raw_readme
    assert ".B sbx codex" in raw_manual
    assert ".B sbx claude" in raw_manual
    clipboard = raw_manual.split(".SH HOST CLIPBOARD PASTE", 1)[1].split(
        "\n.SH ", 1
    )[0]
    requirements = raw_manual.split(".SH REQUIREMENTS", 1)[1].split(
        "\n.SH ", 1
    )[0]
    for prerequisite in ("wl-paste", "wl-clipboard", "xclip"):
        assert prerequisite in requirements
    for implementation_detail in (
        "wl-paste",
        "wl-clipboard",
        "xclip",
        "/tmp/pasted-...",
        "paths in clipboard order",
        "sanitizes copied names",
        "Partial transfers enter the successful paths",
        "leaves Ctrl+V for the agent",
        "text/uri-list",
        "x-special/gnome-copied-files",
        "image/png",
        "msb copy",
        "input-only PTY shim",
        "Provider output",
    ):
        assert implementation_detail.casefold() not in clipboard.casefold()
    clipboard = raw_readme.split("### Host clipboard paste", 1)[1].split("##", 1)[0]
    for excluded_detail in (
        "resolved-plan",
        "advertised as",
        "msb copy",
        "staging",
        "input-only PTY shim",
    ):
        assert excluded_detail.casefold() not in clipboard.casefold()
    for installation_detail in ("install", "wl-clipboard", "xclip"):
        assert installation_detail.casefold() not in clipboard.casefold()


def test_manual_command_reference_is_local_and_single_sources_shared_rules():
    raw = (Path(__file__).parents[1] / "sbx.1").read_text()
    command_reference = raw.split(".SH COMMAND REFERENCE\n", 1)[1].split(
        "\n.SH HOST CLIPBOARD PASTE", 1
    )[0]
    commands = (
        "run",
        "ls",
        "sessions",
        "attach",
        "exec",
        "sync",
        "stop",
        "ports",
        "rm",
        "cp",
        "diagnose",
    )
    positions = [command_reference.index(f".SS {command}\n") for command in commands]

    assert positions == sorted(positions)
    assert raw.count(".SS Selecting sandboxes\n") == 1
    assert raw.count(".SS Reusing sandboxes\n") == 1
    for stale_section in (
        ".SH COMMAND SYNTAX\n",
        ".SH DETACHABLE TERMINAL SESSIONS\n",
        ".SH LS STATUS OUTPUT\n",
        ".SH SANDBOX REUSE\n",
        ".SH EXAMPLES\n",
    ):
        assert stale_section not in raw

    for index, command in enumerate(commands):
        start = positions[index]
        end = positions[index + 1] if index + 1 < len(positions) else len(
            command_reference
        )
        section = command_reference[start:end]
        assert section.count(".nf\n") >= 2, command
        assert section.count(".fi\n") >= 2, command

    assert raw.index(".SH HOST CLIPBOARD PASTE\n") > raw.index(".SS diagnose\n")
    assert raw.index(".SH HOST CLIPBOARD PASTE\n") < raw.index(
        ".SH RUN AND CONFIGURATION OPTIONS\n"
    )


def test_readme_shows_architecture_and_demo_before_install():
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    intro = readme.split("## Install", 1)[0]

    assert "<details" not in intro
    assert (
        intro.index("(docs/architecture.gif)")
        < intro.index("Watch Codex")
        < intro.index("(docs/git-demo.gif)")
        < intro.index("(docs/git-demo.md)")
    )


def test_documentation_heading_order_surface_roles_and_local_links_are_stable():
    root = Path(__file__).parents[1]
    readme_path = root / "README.md"
    credential_path = root / "docs" / "credential-isolation.md"
    hooks_path = root / "docs" / "sync-hooks.md"
    manual_path = root / "sbx.1"

    expected_markdown_headings = {
        readme_path: (
            "Install",
            "Quick start",
            "Command reference",
            "Work with a sandbox",
            "Git synchronization",
            "Credentials",
            "Configuration",
            "Templates",
            "Development",
        ),
        credential_path: (
            "Choose the authentication mode",
            "Stable isolated boundary",
            "Refresh and retry",
            "Runtime requirements",
            "Explicit live-mount fallback",
        ),
        hooks_path: (
            "Invocation and context",
            "Guest commands and file transfer",
            "Configuration and ordering",
            "Failure, limits, and trust",
        ),
    }
    for path, expected in expected_markdown_headings.items():
        actual = tuple(
            line.removeprefix("## ")
            for line in path.read_text().splitlines()
            if line.startswith("## ")
        )
        assert actual == expected, path

    expected_manual_headings = (
        "NAME",
        "SYNOPSIS",
        "DESCRIPTION",
        "REQUIREMENTS",
        "COMMAND MODEL",
        "COMMAND REFERENCE",
        "HOST CLIPBOARD PASTE",
            "RUN AND CONFIGURATION OPTIONS",
            "CONFIGURATION",
            "HARNESS STARTUP",
            "DOCKER CAPABILITY",
            "TEMPLATES",
        "ISOLATED GIT WORKSPACE",
        "FILES, NETWORK, AND PERSISTENCE",
        "FILES",
        "SEE ALSO",
        "AUTHORS",
    )
    actual_manual_headings = tuple(
        line.removeprefix(".SH ")
        for line in manual_path.read_text().splitlines()
        if line.startswith(".SH ")
    )
    assert actual_manual_headings == expected_manual_headings

    markdown_link = re.compile(r"(?<!!)\[[^]]+\]\(([^)]+)\)")
    checked_links = set()
    for source in expected_markdown_headings:
        for target in markdown_link.findall(source.read_text()):
            path_text = target.partition("#")[0]
            if not path_text or "://" in path_text:
                continue
            destination = (source.parent / path_text).resolve()
            assert destination.exists(), (source, target)
            checked_links.add(
                (source.relative_to(root), destination.relative_to(root))
            )

    required_role_links = {
        (Path("README.md"), Path("docs/credential-isolation.md")),
        (Path("README.md"), Path("docs/sync-hooks.md")),
        (
            Path("docs/sync-hooks.md"),
            Path("examples/sync-hooks/genie_db_sync.py"),
        ),
    }
    assert required_role_links <= checked_links

    manual = manual_path.read_text()
    for documented_source_path in (
        "docs/credential-isolation.md",
        "examples/sync-hooks/genie_db_sync.py",
    ):
        assert documented_source_path in manual
        assert (root / documented_source_path).exists()

    readme = readme_path.read_text()
    assert "man sbx" in readme
    assert "Template configuration file format" not in readme
    assert "Destination, verified-TLS authority" not in readme
    assert "LIBRESBX_SYNC_TMPDIR" not in readme


def test_manual_configuration_grammar_matches_the_config_parser_registry():
    manual = (Path(__file__).parents[1] / "sbx.1").read_text()
    block = manual.split("The supported directives are:\n.PP\n.nf\n", 1)[1].split(
        "\n.fi", 1
    )[0]
    documented = {line.split(maxsplit=1)[0] for line in block.splitlines()}
    expected = {
        *BOOLEAN_DIRECTIVES,
        *PATH_DIRECTIVES,
        *SCALAR_DIRECTIVES,
        "env",
        "template",
        "sync-hook",
        "no-sync-hook",
    }

    assert documented == expected
    for grammar in (
        "env NAME=VALUE",
        "template SELECTOR",
        "sync-hook NAME /absolute/executable",
        "no-sync-hook NAME",
    ):
        assert grammar in block


def test_man_page_renders_user_configuration_template_format_and_examples():
    renderer = shutil.which("groff")
    if renderer is None:
        pytest.skip("manual rendering unavailable: groff is not installed")
    manual = Path(__file__).parents[1] / "sbx.1"

    result = subprocess.run(
        [renderer, "-man", "-Tutf8", str(manual)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stderr == ""
    rendered = result.stdout
    rendered = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
    prose = " ".join(rendered.split())

    assert "COMMAND REFERENCE" in prose
    assert "COMMAND MODEL" in prose
    assert "sbx codex = sbx run codex" in prose
    assert "built-in template names, not additional top-level commands" in prose
    assert "Reusing sandboxes" in prose
    assert "newest sandbox for the project" in prose
    assert "--new" in prose
    assert "CONFIGURATION" in prose
    assert "Configuration format" in prose
    assert "/srv/user-config/libresbx/config" in prose
    assert "$HOME/.config/libresbx/config" in prose
    assert "prints the file it updated" in prose
    assert "no-net bind PATH ro-bind PATH" in prose
    assert "TEMPLATES" in prose
    assert "sbx --template npmdev --save" in prose
    assert "sbx sync" in prose
    assert "sbx--save" not in prose
    assert "sbxsync" not in prose
    assert "named, Dockerfile-like sandbox recipe" in prose
    assert "/srv/user-config/libresbx/templates/name" in prose
    assert "$HOME/.config/libresbx/templates/name" in prose
    assert "Template names may contain a colon" in prose
    assert "Template configuration file format" in prose
    assert "small subset of Dockerfile syntax" in prose
    assert "FROM image[:tag][@sha256:<64-hex-digit-digest>]" in prose
    assert "COPY /absolute/host/path /absolute/guest/path" in prose
    assert "RUN --verbose shell command" in prose
    assert "ENV NAME=value" in prose
    assert 'ENTRYPOINT ["executable", "fixed-argument"]' in prose
    assert "shell-like quoting and backslash" in prose
    assert "do not perform shell or variable expansion" in prose
    assert "source must be an absolute host path" in prose
    assert "source beginning with ~/ is resolved" in prose
    assert "COPY ~/projects/shared/settings.json /workspace/settings.json" in prose
    assert "sbx --dry-run npmdev" in prose
    assert "sbx --template npmdev /bin/sh" in prose
    assert "Templates are trusted host configuration" in prose
    assert "HOST CLIPBOARD PASTE" in prose
    assert "Credentials" in prose
    assert "docs/credential-isolation.md" in prose
    assert "EXAMPLES" not in prose
    assert "RUN AND CONFIGURATION OPTIONS" in prose
    assert "Options that can be saved" in prose
    assert "Options for one run" in prose
    assert "Actions that exit immediately" in prose
    assert "sbx exec -it devbox -- bash" in prose


def test_man_page_does_not_restore_checkout_configuration_or_runtime_plumbing():
    manual = (Path(__file__).parents[1] / "sbx.1").read_text()

    for stale_claim in (
        "Amend .libresbx",
        "Project .libresbx supports",
        "configuration contents are hidden",
        "read-only empty file",
        "@openai/codex@",
        "@anthropic-ai/claude-code@",
        "inspect-and-remove",
        "readiness marker",
        "relative sources are resolved",
        "projects/<encoded-project>",
        "UTF-8",
    ):
        assert stale_claim not in manual


def test_readme_explains_isolation_before_runtime_details():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    public_docs = readme + (root / "sbx.1").read_text()
    public_prose = " ".join(public_docs.split())

    intro = readme.split("## Install", 1)[0]
    intro_prose = " ".join(intro.split())
    for benefit in (
        "a persistent microsandbox with its own Linux kernel",
        "private copy",
        "access token stays on the host",
    ):
        assert benefit in intro_prose
    assert "github.com/superradcompany/microsandbox" not in readme
    assert "runs coding agents and ordinary commands" in public_prose
    for abandoned_design in ("docker-sbx", "Kata Containers"):
        assert abandoned_design not in public_docs


def test_compatibility_contract_is_discoverable_without_bloating_top_level_help():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    shared_plain_contract = (
        "LibreSBX",
        "Docker Sandbox-style commands listed above",
        "path/to/project",
        "--force",
        "Microsandbox",
        "diagnose",
        "sbx help COMMAND",
    )
    readme_prose = " ".join(readme.split())
    for phrase in shared_plain_contract:
        assert phrase.casefold() in readme_prose.casefold(), phrase

    compact_help = " ".join(HELP_TEXT.split())
    assert "  sync      Synchronize managed isolated workspaces" in HELP_TEXT
    assert "git-sync" not in HELP_TEXT
    for phrase in (
        "Commands:",
        "Run options",
        "Invocation-only options",
        "run",
        "ls",
        "exec",
        "stop",
        "ports",
        "rm",
        "cp",
        "version",
        "diagnose",
        "If COMMAND is not recognized, the run command is implicit",
        "man sbx",
    ):
        assert phrase.casefold() in compact_help.casefold(), phrase
    assert "  update    Install the latest published stable LibreSBX release" in HELP_TEXT
    assert len(HELP_TEXT.splitlines()) <= 53

    manual_contract = (
        "Docker Sandbox-style commands without requiring Docker",
        "./project",
        "determines the project configuration",
        "NAME=VALUE",
        "NAME:/absolute/path",
        "is implicit",
        "built-in template names, not additional top-level commands",
        "newest sandbox for the project",
        "Configuration format",
        "Template configuration file format",
        "Working example",
    )
    manual_prose = " ".join(manual.split())
    for phrase in manual_contract:
        assert phrase.casefold() in manual_prose.casefold(), phrase

    for document in (HELP_TEXT, readme, manual):
        assert "Docker runtime is required" not in document
        assert "full Docker Sandbox compatibility" not in document


def test_ports_contract_is_documented_without_guest_process_supervision_claims():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual_source = (root / "sbx.1").read_text().replace("\\-", "-")
    manual = " ".join(
        re.sub(r"(?m)^\.[A-Z][A-Z]?\s*", "", manual_source).split()
    )

    for phrase in (
        "sbx ports --publish 8080",
        "TCP mappings bind to host loopback by default",
        "microsandbox shuts down the guest",
        "stops forwarding ports without waiting for guest processes",
        "remain as configuration",
        "without starting a forward",
        "Starting or reusing the sandbox with `sbx` creates a new forward",
        "listing reports `conflict`",
        "keeps the exact port",
        "retries it until available rather than reallocating",
        "A direct `msb start` cannot restore mappings",
    ):
        assert phrase.casefold() in readme.casefold(), phrase

    for phrase in (
        "[[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]",
        "tcp4 binds 127.0.0.1",
        "tcp6 binds ::1",
        "UDP is not supported",
        "first publish requires the sandbox to be running",
        "Changing the mapping set may briefly interrupt existing mappings",
        "Microsandbox owns guest shutdown",
        "does not enumerate or wait for guest processes",
        "retires only the host forwarding process and published listeners",
        "publishing, and unpublishing while stopped do not start",
        "Starting or reusing the same sandbox through LibreSBX starts a new forwarding process",
        "listing reports conflict",
        "mapping keeps that port",
        "retries it automatically until it is available rather than reallocating",
        "direct msb start does not perform LibreSBX restoration",
    ):
        assert phrase.casefold() in manual.casefold(), phrase

    for implementation_claim in (
        "manages guest processes",
        "supervises guest processes",
        "keeps guest processes alive",
    ):
        assert implementation_claim not in readme.casefold()
        assert implementation_claim not in manual.casefold()


def test_compatibility_help_and_docs_pin_the_exact_edge_rules():
    root = Path(__file__).parents[1]
    help_text = " ".join(HELP_TEXT.split())
    run_help = " ".join(compatibility_help_text("run").split())
    ls_help = " ".join(compatibility_help_text("ls").split())
    exec_help = " ".join(compatibility_help_text("exec").split())
    rm_help = " ".join(compatibility_help_text("rm").split())
    diagnose_help = " ".join(compatibility_help_text("diagnose").split())
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    assert help_text.startswith("Usage: sbx [OPTIONS] [DIRECTORY]")
    assert "libresbx [OPTIONS]" not in help_text
    assert "Commands:" in help_text
    assert "Options are scoped as follows" not in help_text
    assert "Run options: --no-net" in help_text
    assert "Invocation-only run options" not in help_text
    assert "Invocation-only options" in help_text
    assert "Other actions" not in help_text
    assert "Save supplied run options, then exit" in help_text
    assert "Run an agent or command in a sandbox" in run_help
    assert "put these before 'run'" in run_help
    assert "Add --save to save explicitly supplied options" in run_help
    assert "omit explicit run" in run_help
    assert "optional -- after AGENT is accepted and removed" in run_help
    assert "arguments are forwarded unchanged" in run_help
    assert "-m, --memory SIZE" in run_help
    assert "--json Print enriched JSON" in ls_help
    assert "-q, --quiet Print sanitized names only" in ls_help
    assert "--verbose" not in ls_help
    assert "--json and --quiet are mutually exclusive" in ls_help
    assert "copy NAME from the host" in exec_help
    assert "Short flags -it and -ti may be combined" in exec_help
    assert "synchronized to host remote-tracking refs" in exec_help
    assert "Synchronize managed isolated Git branches" in compatibility_help_text(
        "stop"
    )
    assert "Returned host remote-tracking refs remain available" in rm_help
    assert "Remove every sandbox matched by SELECTOR" in rm_help
    assert "discard uncommitted Git changes" in rm_help
    assert "stop and wait for active" in rm_help
    assert "Check local sandbox prerequisites" in diagnose_help
    assert "This command is read-only" in diagnose_help

    for phrase in (
        "sbx path/to/project codex",
        "the `run` command is implicit unless you name another LibreSBX command",
        "sbx exec -it",
        "sbx rm --force",
        "uncommitted changes",
        "sbx cp SOURCE DESTINATION",
        "`sbx help COMMAND`",
        "Docker Sandbox-style commands listed above",
    ):
        assert phrase.casefold() in readme.casefold(), phrase

    for phrase in (
        "directory also determines the project configuration",
        "copies a named host variable",
        "short terminal flags",
        "uncommitted changes or any running LibreSBX command",
        "Exactly one path",
    ):
        assert phrase.casefold() in manual.casefold(), phrase


def test_docker_defaults_observability_and_storage_contract_are_in_parity():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()
    run_help = compatibility_help_text("run")
    list_help = compatibility_help_text("ls")
    diagnose_help = compatibility_help_text("diagnose")
    combined = " ".join((readme + manual).replace("\\-", "-").split())

    for document in (readme, manual):
        assert "—" not in document
    for phrase in (
        "Microsandbox CLI 0.6.8 or newer",
        "docker/sandbox-templates:codex-docker",
        "docker/sandbox-templates:claude-code-docker",
        "com.docker.sandboxes.start-docker=true",
        "20G",
        "50G",
        "/var/lib/docker",
        "/run",
        "overlayfs",
        "overlay2",
        "high-water",
        "does not promise automatic reclamation",
        "does not mount the host Docker socket",
    ):
        assert phrase.casefold() in combined.casefold(), phrase
    for mode in ("docker auto", "docker on", "docker off", "--no-docker"):
        assert mode.casefold() in combined.casefold(), mode
    assert "starts Docker" in combined
    assert "ENTRYPOINT" in combined
    assert "CMD" in combined
    assert "exactly owned Docker disk" in combined

    assert "Docker defaults to auto" in run_help
    assert "logical sparse sizes" in run_help
    assert "without probing the guest Docker daemon" in " ".join(
        list_help.split()
    )
    assert "unobserved physical allocation" in list_help
    assert "KVM, firmware, and host storage" in diagnose_help

def test_manual_synopses_match_cli_help_usage():
    root = Path(__file__).parents[1]
    manual = " ".join(
        (root / "sbx.1").read_text().replace("\\-", "-").split()
    )
    help_pages = (
        HELP_TEXT,
        *(
            compatibility_help_text(command)
            for command in (
                "run",
                "ls",
                "sessions",
                "attach",
                "exec",
                "sync",
                "stop",
                "rm",
                "cp",
                "version",
                "diagnose",
            )
        ),
    )
    usage_lines = (
        line
        for help_page in help_pages
        for line in help_page.split("\n\n", 1)[0].splitlines()
        if line.startswith(("Usage: ", "       "))
    )

    for line in usage_lines:
        synopsis = line.removeprefix("Usage: ").strip()
        assert synopsis in manual, synopsis


def test_inventory_help_and_docs_publish_the_operational_status_contract():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual_source = (root / "sbx.1").read_text().replace("\\-", "-")
    status_section = manual_source.split(".SS ls\n", 1)[1].split("\n.SS ", 1)[0]
    manual = " ".join(status_section.split())

    assert manual_source.count(".SS ls\n") == 1
    assert "Running 1" not in manual_source.split(".SS ls\n", 1)[0]
    assert "Running 1" not in manual_source.split(".SS ls\n", 1)[1].split(
        "\n.SS ", 1
    )[1]

    assert "Running ?" not in readme
    assert "Stopped 1" not in readme
    for phrase in (
        "NAME AGE IMAGE STATUS",
        "Only the global listing",
        "Running 1",
        "Running 1*",
        "known running command count",
        "counts appear only for",
        "No number means unavailable",
        "Stopped sandboxes may have unknown cleanliness",
        "fields reported by Microsandbox",
        "sanitizes control and non-ASCII characters",
        "NO_COLOR",
        "sanitized names only",
        "output modes are mutually exclusive",
    ):
        assert phrase.casefold() in manual.casefold(), phrase

    assert "`sbx ls [SELECTOR]`" in readme
    assert "List sandboxes for this directory" in readme
    assert "sbx ls --verbose" not in readme
    assert "sbx ls \\--verbose" not in (root / "sbx.1").read_text()


def test_removal_coordination_and_data_loss_boundaries_are_documented():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual_source = (root / "sbx.1").read_text().replace("\\-", "-")
    manual = " ".join(
        manual_source.split(".SS rm\n", 1)[1].split("\n.SS ", 1)[0].split()
    )

    for phrase in (
        "separate command",
        "share a sandbox",
        "entire selection",
        "running sandbox",
        "may be indefinite",
        "final Git synchronization before deletion",
        "uncommitted guest changes",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    for phrase in (
        "`sbx rm --force .` is destructive",
        "discards uncommitted changes in the guest",
        "cannot undo changes the guest already made to host files",
    ):
        assert phrase.casefold() in readme.casefold(), phrase


def test_public_docs_explain_the_isolated_git_user_contract():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme = " ".join(raw_readme.split())
    manual = " ".join(raw_manual.replace("\\-", "-").split())

    assert "`--git-seed-mode fast` creates sandboxes faster" in readme
    assert "`--git-seed-mode hardened` makes the sandbox's Git data fully" in readme
    assert "Git seed for returning commits" not in readme

    for phrase in (
        "writable snapshot",
        "do not modify the host checkout",
        "Treat fetched work as untrusted",
        "untracked and ignored files",
        "--disable-git-isolation",
        "exposes the host Git worktree directly",
        "remote branches",
        "sbx-1/main",
        "host checkout and its local branches remain unchanged",
        "git branch -r",
        "cannot be saved",
    ):
        assert phrase.casefold() in readme.casefold(), phrase
    assert "sbx*/branch" not in readme

    for phrase in (
        "gets its own writable snapshot",
        "modify the host checkout",
        "Review fetched commits",
        "untracked and ignored files",
        "--disable-git-isolation",
        "changes affect host files immediately",
        "session exits",
        "remote branches",
        "sbx-1/main",
        "host checkout and its local branches remain unchanged",
        "git branch -r",
        "branches with commits you may still want",
        "already merged",
        "last fetched branches available for review",
        "automatic fetch described above only brings branches from the sandbox",
        "refuses to launch and explains why",
        "cannot be saved",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    assert "sbx*/branch" not in manual

    assert "sbx*/branch" not in compatibility_help_text("sync")

    for phrase in ("git branch -r", "git log", "git merge", "sbx-1/main"):
        assert phrase.casefold() in readme.casefold(), phrase
    for phrase in (
        "git branch -r",
        "git log sbx/main",
        "git merge sbx-1/main",
        "sbx-1/main",
        "directory used to create the sandbox",
    ):
        assert phrase.casefold() in manual.casefold(), phrase

    for stale_guidance in (
        "git-fetch",
        "Git landing",
        "landing repository",
        "manual promotion",
        "prints the Git commands needed",
        "keeps the result separate",
    ):
        assert stale_guidance.casefold() not in raw_readme.casefold()
        assert stale_guidance.casefold() not in raw_manual.casefold()
        assert stale_guidance.casefold() not in HELP_TEXT.casefold()

    assert "--live-workspace" not in raw_readme
    assert "live\\-workspace" not in raw_manual
    for phrase in (
        "sbx sync [SELECTOR] [--all]",
        "--fetch",
        "--push",
        "Use `--fetch` to do only the first",
        "`--push` to do only the second",
        "host/*",
        "Sync shares committed branches",
        "git merge host/main",
        "decide what to merge on either side",
    ):
        assert phrase.casefold() in readme.casefold(), phrase
    for phrase in (
        "sbx sync [SELECTOR] [--all]",
        "--fetch",
        "--push",
        "fetch committed sandbox branches",
        "host's local branches available inside the sandbox",
        "do only the first",
        "do only the second",
        "host/*",
        "Each sandbox and each step is synchronized separately",
        "Retrying updates the branches again",
        "hooks may also run again",
        "git merge host/main",
        "sbx ls /",
        "shares committed branches",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    assert "every matching sandbox" in readme.casefold()
    assert "every matching sandbox" in manual.casefold()
    for hidden_detail in (
        "git-upload-pack",
        "disposable staging",
        "XDG_STATE_HOME",
        "mask-skipped absent",
    ):
        assert hidden_detail.casefold() not in raw_readme.casefold()
        assert hidden_detail.casefold() not in raw_manual.casefold()

    for document in (readme, manual):
        assert "fast" in document
        assert "hardened" in document
    assert "Changing this setting selects a different sandbox" in manual


def test_sync_hook_fixture_examples_are_executable_and_convergent(tmp_path):
    root = Path(__file__).parents[1]
    fixtures = root / "tests" / "fixtures" / "sync_hooks"
    project = tmp_path / "project"
    guest = tmp_path / "guest"
    private = tmp_path / "private"
    for directory in (project, guest, private):
        directory.mkdir()
    wrapper = private / "guest-exec"
    helper_calls = private / "guest-exec-calls"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"printf 'call\\n' >>{shlex.quote(str(helper_calls))}\n"
        "exec \"$@\"\n"
    )
    wrapper.chmod(0o700)
    environment = os.environ.copy()
    environment.update(
        {
            "PYTHONPATH": str(root / "src"),
            "LIBRESBX_SYNC_HOOK": "fixture",
            "LIBRESBX_SYNC_HOST_PROJECT": str(project),
            "LIBRESBX_SYNC_GUEST_ROOT": str(guest),
            "LIBRESBX_SYNC_TMPDIR": str(private),
            "LIBRESBX_GUEST_EXEC": str(wrapper),
        }
    )

    examples = (
        fixtures / "shell_hook.sh",
        fixtures / "python_hook.py",
    )
    for example in examples:
        assert example.stat().st_mode & 0o111
        command = (
            (str(example), "sync")
            if example.suffix == ".sh"
            else (sys.executable, str(example), "sync")
        )
        for _round in range(2):
            completed = subprocess.run(
                command,
                cwd=project,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
            assert completed.returncode == 0, (
                example.name,
                completed.stdout,
                completed.stderr,
            )
        if example.name == "shell_hook.sh":
            assert helper_calls.read_text().splitlines() == ["call", "call"]

    shell_dialogue = (
        "guest-three:host-three:guest-two:host-two:"
        "guest-one:host-one:shell:sync\n"
    )
    assert (project / ".libresbx-shell-sync").read_text() == shell_dialogue
    assert (guest / ".libresbx-shell-sync").read_text() == shell_dialogue
    assert (project / ".libresbx-python-sync").read_text() == "python:sync\n"


def test_genie_guest_limits_database_and_wal_before_hashing(tmp_path):
    import importlib.util

    example = Path(__file__).resolve().parents[1] / "examples/sync-hooks/genie_db_sync.py"
    spec = importlib.util.spec_from_file_location("genie_sync_example", example)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.MAX_DATABASE_BYTES = 16
    guest = module.GenieDatabaseSync._Guest("/usr/bin/env", lambda: None, tmp_path)
    database = tmp_path / "guest.db"
    assert guest.database_fingerprint(database) == "missing:missing"
    for path in (database, tmp_path / "guest.db-wal"):
        path.write_bytes(b"x" * 17)
        with pytest.raises(module.HookError, match="regular files"):
            guest.database_fingerprint(database)
        path.unlink()
        os.mkfifo(path)
        with pytest.raises(module.HookError, match="regular files"):
            guest.database_fingerprint(database)
        path.unlink()

    database.write_bytes(b"x" * 17)
    destination = tmp_path / "mirror"
    with pytest.raises(module.HookError, match="exceeds"):
        guest.copy_from(database, destination)
    assert not destination.exists()
    destination.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        guest.copy_from(database, destination)
    assert destination.read_bytes() == b"existing"

    stalled = tmp_path / "stalled"
    stalled.write_text("#!/bin/sh\nexec sleep 10\n")
    stalled.chmod(0o700)
    module.GUEST_READ_TIMEOUT = 0.1
    guest = module.GenieDatabaseSync._Guest(str(stalled), lambda: None, tmp_path)
    with pytest.raises(module.HookError, match="timed out"):
        guest.database_fingerprint(database)


def test_genie_database_sync_serializes_sandboxes_for_one_project(tmp_path):
    import fcntl
    import importlib.util
    import threading

    example = Path(__file__).resolve().parents[1] / "examples/sync-hooks/genie_db_sync.py"
    spec = importlib.util.spec_from_file_location("genie_sync_example", example)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    project = tmp_path / "project"
    (project / ".genie").mkdir(parents=True)
    state = tmp_path / "state"
    state.mkdir()
    sync = object.__new__(module.GenieDatabaseSync)
    sync._host_project = project
    sync._state_directory = lambda: state
    entered = threading.Event()
    sync._synchronize_locked = lambda _state: entered.set() or "done"

    with (state / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        thread = threading.Thread(target=sync.synchronize)
        thread.start()
        assert not entered.wait(0.1)
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert entered.is_set()


def test_genie_database_sync_example_is_executable_and_convergent(tmp_path):
    root = Path(__file__).parents[1]
    example = root / "examples" / "sync-hooks" / "genie_db_sync.py"
    project = tmp_path / "project"
    guest = tmp_path / "guest"
    private = tmp_path / "private"
    binaries = private / "bin"
    state = private / "state"
    for directory in (
        project / ".genie",
        guest,
        binaries,
        state,
    ):
        directory.mkdir(parents=True)

    def create_database(path, value, *, normalized):
        path.unlink(missing_ok=True)
        with sqlite3.connect(path) as database:
            database.execute("CREATE TABLE payload (value TEXT NOT NULL)")
            database.execute("INSERT INTO payload VALUES (?)", (value,))
            if normalized:
                database.execute(
                    "ALTER TABLE payload ADD COLUMN normalized INTEGER "
                    "NOT NULL DEFAULT 1"
                )

    def update_database(path, value):
        with sqlite3.connect(path) as database:
            database.execute("UPDATE payload SET value = ?", (value,))

    def database_value(path):
        with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as database:
            return database.execute("SELECT value FROM payload").fetchone()[0]

    guest_execute = private / "guest-exec"
    guest_calls = private / "guest-calls"
    guest_execute.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "arguments = sys.argv[1:]\n"
        f"with Path({str(guest_calls)!r}).open('a') as calls:\n"
        "    print(json.dumps(arguments), file=calls)\n"
        "os.execvp(arguments[0], arguments)\n"
    )
    guest_execute.chmod(0o700)

    # The fake guest executes locally; supply its Linux checksum command on macOS.
    checksum = binaries / "sha256sum"
    checksum.write_text(
        f"#!{sys.executable}\n"
        "import hashlib, pathlib, sys\n"
        "path = sys.argv[-1]\n"
        "print(hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest(), path)\n"
    )
    checksum.chmod(0o700)

    fake_genie = binaries / "genie"
    fake_genie.write_text(
        "#!/usr/bin/env python3\n"
        "import os\n"
        "import json\n"
        "import shutil\n"
        "import sqlite3\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "with Path(os.environ['GENIE_CALLS']).open('a') as calls:\n"
        "    print(json.dumps({\n"
        "        'argv': sys.argv,\n"
        "        'cwd': os.getcwd(),\n"
        "    }), file=calls)\n"
        "if sys.argv[1:] == ['--no-interactive', 'db', 'sync', '--help']:\n"
        "    print('Usage: genie db sync [options] [database-a] [database-b]')\n"
        "    print('  --busy-timeout-ms MILLISECONDS')\n"
        "    raise SystemExit(0)\n"
        "if sys.argv[1:] == ['--no-interactive', 'board']:\n"
        "    database = Path.cwd() / '.genie' / 'genie.db'\n"
        "    if database.is_file():\n"
        "        with sqlite3.connect(database) as connection:\n"
        "            columns = {\n"
        "                row[1] for row in connection.execute(\n"
        "                    'PRAGMA table_info(payload)'\n"
        "                )\n"
        "            }\n"
        "            if 'normalized' not in columns:\n"
        "                connection.execute(\n"
        "                    'ALTER TABLE payload ADD COLUMN normalized '\n"
        "                    'INTEGER NOT NULL DEFAULT 1'\n"
        "                )\n"
        "    raise SystemExit(0)\n"
        "arguments = sys.argv[sys.argv.index('sync') + 1:]\n"
        "if arguments[:1] == ['--busy-timeout-ms']:\n"
        "    arguments = arguments[2:]\n"
        "if os.environ.get('GENIE_TEST_FAILURE') and '--snapshot-root' in arguments:\n"
        "    print('Failure: stale-current-schema')\n"
        "    print('Guidance: normalize the database and retry')\n"
        "    raise SystemExit(4)\n"
        "if '--source' in arguments:\n"
        "    source = Path(arguments[arguments.index('--source') + 1])\n"
        "    destination = Path(\n"
        "        arguments[arguments.index('--destination') + 1]\n"
        "    )\n"
        "else:\n"
        "    source, destination = map(Path, arguments[:2])\n"
        "destination.parent.mkdir(parents=True, exist_ok=True)\n"
        "shutil.copyfile(source, destination)\n"
    )
    fake_genie.chmod(0o700)

    host_database = project / ".genie" / "genie.db"
    guest_database = guest / ".genie" / "genie.db"
    create_database(host_database, "host database", normalized=False)
    environment = os.environ.copy()
    environment.update(
        {
            "PATH": f"{binaries}{os.pathsep}{environment['PATH']}",
            "LIBRESBX_SYNC_HOST_PROJECT": str(project),
            "LIBRESBX_SYNC_GUEST_ROOT": str(guest),
            "LIBRESBX_SYNC_TMPDIR": str(private),
            "LIBRESBX_GUEST_EXEC": str(guest_execute),
            "XDG_STATE_HOME": str(state),
            "GENIE_CALLS": str(private / "genie-calls"),
        }
    )

    assert example.stat().st_mode & 0o111
    for reason in (
        "sync",
        "post-run",
        "post-exec",
        "pre-stop",
        "pre-remove",
    ):
        if guest_database.exists():
            update_database(guest_database, f"guest change before {reason}")
        completed = subprocess.run(
            (sys.executable, str(example), reason),
            cwd=project,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
        )
        assert completed.returncode == 0, (
            reason,
            completed.stdout,
            completed.stderr,
        )
        assert database_value(guest_database) == database_value(host_database)

    assert database_value(host_database) == "host database"
    initial_genie_dialogue = tuple(
        json.loads(call)
        for call in (private / "genie-calls").read_text().splitlines()
    )
    assert sum(
        entry["argv"][1:] == ["--no-interactive", "board"]
        and entry["cwd"] == str(project)
        for entry in initial_genie_dialogue
    ) == 1

    calls_before_unchanged_sync = guest_calls.read_text().splitlines()
    genie_calls = private / "genie-calls"
    genie_calls_before_unchanged_sync = genie_calls.read_text().splitlines()
    unchanged = subprocess.run(
        (sys.executable, str(example), "post-run"),
        cwd=project,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert unchanged.returncode == 0, (unchanged.stdout, unchanged.stderr)
    assert unchanged.stdout == "genie-db-sync: already synchronized\n"
    unchanged_calls = guest_calls.read_text().splitlines()[
        len(calls_before_unchanged_sync) :
    ]
    (probe,) = [json.loads(call) for call in unchanged_calls]
    assert probe[:2] == ["sh", "-c"]
    assert probe[3:] == [
        "fingerprint-guest-genie-database", str(guest_database), str(256 * 1024 * 1024)
    ]
    assert genie_calls.read_text().splitlines() == (
        genie_calls_before_unchanged_sync
    )

    create_database(
        host_database,
        "host change after cached synchronization",
        normalized=False,
    )
    changed = subprocess.run(
        (sys.executable, str(example), "post-run"),
        cwd=project,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert changed.returncode == 0, (changed.stdout, changed.stderr)
    assert changed.stdout == "genie-db-sync: reconciled host and guest databases\n"
    assert database_value(guest_database) == database_value(host_database)

    update_database(host_database, "host change before diagnostic failure")
    failure_environment = environment.copy()
    failure_environment["GENIE_TEST_FAILURE"] = "1"
    failed = subprocess.run(
        (sys.executable, str(example), "post-run"),
        cwd=project,
        env=failure_environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert failed.returncode == 1
    assert failed.stdout == ""
    assert failed.stderr == (
        "genie-db-sync: bidirectional database reconciliation failed "
        "(Genie exit 4): Failure: stale-current-schema Guidance: normalize "
        "the database and retry\n"
    )

    invalid = subprocess.run(
        (sys.executable, str(example), "unknown"),
        cwd=project,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert invalid.returncode == 64
    assert invalid.stdout == ""
    assert invalid.stderr == "usage: genie_db_sync.py REASON\n"

    guest_dialogue = tuple(
        json.loads(call) for call in guest_calls.read_text().splitlines()
    )
    genie_dialogue = tuple(
        json.loads(call) for call in genie_calls.read_text().splitlines()
    )
    database_sync_calls = tuple(
        entry["argv"]
        for entry in genie_dialogue
        if "sync" in entry["argv"] and "--help" not in entry["argv"]
    )
    assert database_sync_calls
    assert all(call.count("--busy-timeout-ms") == 1 for call in database_sync_calls)
    assert all(
        call[call.index("--busy-timeout-ms") + 1] == "5000"
        for call in database_sync_calls
    )
    guest_probes = tuple(
        call
        for call in guest_dialogue
        if "probe-guest-genie" in call
    )
    assert guest_probes
    assert all(
        len(call) == 5
        and call[:2] == ["sh", "-c"]
        and call[3] == "probe-guest-genie"
        for call in guest_probes
    )
    assert all(call[4] != "genie" for call in guest_probes)
    assert len(guest_probes) == 7
    help_invocations = tuple(
        entry
        for entry in genie_dialogue
        if entry["argv"][1:]
        == ["--no-interactive", "db", "sync", "--help"]
    )
    assert help_invocations
    cache_installs = tuple(
        call for call in guest_dialogue if "cache-host-genie" in call
    )
    assert len(cache_installs) == 1
    cached_genie = guest.parent / ".libresbx-cache" / "genie-db-sync"
    assert len(tuple(cached_genie.glob("*/genie"))) == 1
    normalizations = tuple(
        call
        for call in guest_dialogue
        if "normalize-guest-genie-database" in call
    )
    assert len(normalizations) == 7
    host_normalizations = tuple(
        entry
        for entry in genie_dialogue
        if entry["argv"][1:] == ["--no-interactive", "board"]
        and entry["cwd"] == str(project)
    )
    assert len(host_normalizations) == 2

    genie_source = example.read_text().casefold()
    assert "from libresbx" not in genie_source
    assert "import libresbx" not in genie_source


def test_sync_hook_contract_is_documented_on_public_and_contributor_surfaces():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_reference = (root / "docs" / "sync-hooks.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme_section = raw_readme.split("### Add a synchronization hook", 1)[1].split(
        "## Credentials", 1
    )[0]
    reader_journey = (
        "/absolute/path/to/after-sync sync",
        '"$LIBRESBX_GUEST_EXEC" python -m pytest tests/unit',
        "copy_from(",
        "no-sync-hook report",
        "300 seconds",
        "guest-derived data",
    )
    positions = tuple(raw_reference.index(item) for item in reader_journey)
    assert positions == tuple(sorted(positions))
    for surface in (raw_reference, raw_manual):
        prose = " ".join(surface.replace("\\-", "-").split()).casefold()
        for phrase in (
            "sync-hook test /absolute/path/to/after-sync",
            "libresbx_guest_exec",
        ):
            assert phrase in prose, phrase
        assert "git-sync" not in surface
        assert 'test "${1-}" = sync' not in surface

    assert "/absolute/path/to/after-sync sync" in raw_reference
    assert "`--fetch` or `--push` alone selects one direction" in raw_reference
    assert "both directions in fetch-then-push order" in raw_reference
    assert "selected direction or directions succeed" in raw_reference
    assert "path/to/hook $REASON" in raw_manual
    assert "LIBRESBX_SYNC_REASON" not in raw_reference
    normalized_reference = " ".join(raw_reference.replace("\\-", "-").split())
    for reason, trigger in (
        ("sync", "sbx sync"),
        ("post-run", "sbx run"),
        ("post-exec", "sbx exec"),
        ("pre-stop", "sbx stop"),
        ("pre-remove", "sbx rm"),
    ):
        assert reason in normalized_reference
        assert trigger in normalized_reference

    compact_readme_contract = " ".join(readme_section.split()).casefold()
    for phrase in (
        "chmod +x /absolute/path/to/after-sync",
        "sync-hook test /absolute/path/to/after-sync",
        "/absolute/path/to/after-sync sync",
    ):
        assert phrase.casefold() in compact_readme_contract
    for excess in (
        "make test",
        "xdg_config_home",
        "configuration order",
        "duplicate hook names",
    ):
        assert excess.casefold() not in compact_readme_contract
    assert "docs/sync-hooks.md" in readme_section

    contributor = (root / "CONTRIBUTING.md").read_text().casefold()
    for phrase in ("trusted host", "untrusted guest", "configuration order"):
        assert phrase in contributor, phrase

    for implementation_detail in (
        "must print exactly",
        "caller-provided",
        "process group",
        "private scratch state",
        "scrubbed",
    ):
        for surface in (
            raw_readme,
            raw_reference,
            raw_manual,
            compatibility_help_text("sync"),
        ):
            assert implementation_detail not in surface.casefold()

    manual_hook_section = raw_manual.split(".SS Synchronization hooks", 1)[1].split(
        "\n.SS ", 1
    )[0]
    for embedded_installer in ("cat >", "set -eu"):
        for surface in (raw_readme, raw_reference, manual_hook_section):
            assert embedded_installer not in surface

    for hand_holding in ("$editor",):
        assert hand_holding not in raw_readme.casefold()
        assert hand_holding not in raw_reference.casefold()


def test_sync_hook_setup_uses_a_small_concrete_example():
    root = Path(__file__).parents[1]
    for document in (root / "README.md", root / "docs" / "sync-hooks.md"):
        source = document.read_text()
        assert "chmod +x /absolute/path/to/after-sync" in source
        assert "sync-hook test /absolute/path/to/after-sync" in source
    assert '"$LIBRESBX_GUEST_EXEC" npm test' in (root / "README.md").read_text()
    source = (root / "docs" / "sync-hooks.md").read_text()
    for embedded_installer in (
        "cat >",
        "case ${XDG_CONFIG_HOME-}",
        "mkdir -p",
        "printf 'sync-hook",
        "#!/bin/sh",
    ):
        assert embedded_installer not in source


def test_sync_hook_operational_limits_and_project_workflow_are_documented():
    root = Path(__file__).parents[1]
    reference = " ".join(
        (root / "docs" / "sync-hooks.md").read_text().split()
    )
    manual = " ".join(
        (root / "sbx.1").read_text().replace("\\-", "-").split()
    )
    help_text = " ".join(compatibility_help_text("sync").split())

    for phrase in (
        "Microsandbox 0.6.6 or newer",
        "inherit",
        "65,536",
        "sbx --save",
        "stdout",
        "stderr",
    ):
        assert phrase.casefold() in reference.casefold(), phrase
    for word in ("300", "second"):
        assert word in reference.casefold(), word
    assert (
        "next hook" in reference.casefold()
        or "later hooks" in reference.casefold()
    )

    for phrase in (
        "Microsandbox 0.6.6 or newer",
        "failed hook stops later hooks",
        "completed synchronization",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    for implementation_detail in ("65,536", "stdout", "stderr", "300-second"):
        assert implementation_detail not in manual

    for phrase in (
        "host-side scripts",
        "LIBRESBX_GUEST_EXEC",
        "configuration order",
        "later hooks do not run",
    ):
        assert phrase.casefold() in help_text.casefold(), phrase

    contributing = (root / "CONTRIBUTING.md").read_text()
    for phrase in (
        "tests/test_docs.py",
        "tests/test_packaging.py",
        "tests/unit/test_synchronization.py",
        "tests/unit/test_microsandbox_backend.py",
        'PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q',
        "LIBRESBX_REAL_MSB_SYNC_HOOKS=1",
        "LIBRESBX_TEST_MSB=",
        "LIBRESBX_TEST_MSB_HOME=",
        "LIBRESBX_TEST_MSB_IMAGE=",
    ):
        assert phrase in contributing


def test_readme_routes_credential_decisions_to_the_deep_reference():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    section = readme.split("## Credentials", 1)[1].split("## Configuration", 1)[0]
    guide = (root / "docs" / "credential-isolation.md").read_text()
    normalized_section = " ".join(section.split())
    normalized_guide = " ".join(guide.split())

    for phrase in (
        "Sign in to Codex or Claude on the host",
        "without giving the guest access to the host credential file",
        "refresh it on the host and start a new LibreSBX invocation",
        "`--disable-credential-isolation`",
        "docs/credential-isolation.md",
    ):
        assert phrase in normalized_section

    assert len(section.split()) < 120
    for excess in (
        "ChatGPT OAuth",
        "OPENAI_API_KEY",
        "Subscription OAuth",
        "ANTHROPIC_API_KEY",
        "chatgpt.com",
        "api.anthropic.com",
        "account-metadata snapshot",
        "first command word",
    ):
        assert excess.casefold() not in normalized_section.casefold()
    for phrase in (
        "host credential store remains canonical",
        "codex app-server",
        "no background refresh monitor",
        "existing network connection keeps the credential snapshot",
        "destination and header-placement isolation",
        "explicit live-mount fallback",
        "/root/.codex/auth.json",
        "/root/.claude/.credentials.json",
    ):
        assert phrase.casefold() in normalized_guide.casefold(), phrase


def test_codex_run_help_and_manual_preserve_credential_semantics_at_right_depth():
    run_help = " ".join(compatibility_help_text("run").split())
    manual = (Path(__file__).parents[1] / "sbx.1").read_text()
    manual_prose = " ".join(manual.split())

    for phrase in (
        "For OAuth-backed Codex, sign in on the host with 'codex login'",
        "Before each OAuth-backed Codex invocation",
        "asks host codex app-server to refresh when needed",
        "New OAuth sandboxes use 'msb create --secret-exact-header'",
        "API-key sandboxes use 'msb create --secret'",
        "Reused sandboxes in both modes use 'msb modify --secret'",
        "future connections",
        "existing connection keeps its prior snapshot",
        "new LibreSBX Codex invocation and retry",
        "--disable-credential-isolation live-mounts the host credential file "
        "read-write",
        "Codex or Claude agent invocations, including standalone custom FROM "
        "templates",
        "untrusted guest can modify and refresh the host credential",
    ):
        assert phrase in run_help, phrase

    for phrase in (
        "Built-in Codex",
        "keep the host's real",
        "out of the guest",
        "Sign in on the host",
        "chatgpt.com",
        "OPENAI_API_KEY",
        "api.openai.com",
        "Each new agent invocation uses the current host credentials",
        "existing connection keeps the credentials it started with",
        "start a new invocation and retry",
        "does not prevent a compromised guest from exporting it another way",
        "disable\\-credential\\-isolation",
        "exposes the real host credential read-write",
        "untrusted guest",
        "docs/credential-isolation.md",
    ):
        assert phrase in manual_prose, phrase

    credential_section = manual.split(".SS Credentials\n", 1)[1].split(
        "\n.SH FILES", 1
    )[0]
    assert len(credential_section.split()) < 400
    for mechanism in (
        "app-server",
        "msb create",
        "msb modify",
        "--safe-mode",
        "OAuth token endpoint",
    ):
        assert mechanism.casefold() not in manual.casefold()


def test_deep_reference_covers_isolated_and_live_mount_claude_credentials():
    root = Path(__file__).parents[1]
    guide = " ".join(
        (root / "docs" / "credential-isolation.md").read_text().split()
    )
    manual = " ".join((root / "sbx.1").read_text().split())
    run_help = " ".join(compatibility_help_text("run").split())

    for phrase in (
        "Built-in Claude subscription OAuth and no-`FROM` Claude overlays",
        "keep the host's real `~/.claude/.credentials.json` out of the guest",
        "exposed as `CLAUDE_CODE_OAUTH_TOKEN` only for the `Authorization: Bearer` "
        "header at `api.anthropic.com`",
        "No other host setting is projected",
        "read, write, and refresh authority",
        "surviving guest processes retain that authority for the mount lifetime",
        "`OPENAI_API_KEY` does not affect Claude",
        "standalone custom template with that name",
        "`/root/.codex/auth.json`",
        "`/root/.claude/.credentials.json`",
    ):
        assert phrase.casefold() in guide.casefold(), phrase

    for phrase in (
        "command override with `--template claude` is therefore still a Claude "
        "agent invocation",
        "standalone custom `FROM` template keeps its read-write credential "
        "projection",
        "subscription authentication without `ANTHROPIC_API_KEY`",
        "projects the real host `~/.claude/.credentials.json` read-write",
        "command overrides whose first word is not `claude` do not receive the "
        "Claude metadata snapshot",
        "no-`FROM` Claude overlay retains the verified built-in behavior",
    ):
        assert phrase.casefold() in guide.casefold(), phrase

    for phrase in (
        "Built-in Claude subscription OAuth",
        "no-FROM",
        "api.anthropic.com",
        "non-secret account and onboarding settings",
        "A custom",
        "/root/.claude/.credentials.json",
        "read-write",
        "command is overridden",
        "ANTHROPIC_API_KEY",
        "/root/.codex/auth.json",
        "surviving guest processes",
        "until the sandbox stops or is removed",
        "docs/credential-isolation.md",
    ):
        assert phrase in manual, phrase

    for implementation_detail in (
        "CLAUDE_CODE_OAUTH_TOKEN",
        "Authorization Bearer header",
        "filtered copy",
        "No other host setting is projected",
    ):
        assert implementation_detail not in manual

    for phrase in (
        "Built-in Claude subscription OAuth normally keeps the host credentials "
        "file isolated",
        "passes only the current access token through destination-bound secret "
        "mapping",
        "--disable-credential-isolation live-mounts the host credential file "
        "read-write",
        "Codex or Claude agent invocations, including standalone custom FROM "
        "templates",
    ):
        assert phrase in run_help, phrase


def test_template_option_and_directive_do_not_drift_between_public_surfaces():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    assert "--template SELECTOR" in HELP_TEXT
    assert "--template dev" in readme
    assert "template dev" in readme
    assert '.BI "\\-t, \\--template " "SELECTOR"' in manual
    assert '.BI template " SELECTOR"' in manual


@pytest.mark.parametrize("line_length", (72, 80))
def test_man_page_renders_include_global_template_path_with_spaces(line_length):
    renderer = shutil.which("groff")
    if renderer is None:
        pytest.skip("manual rendering unavailable: groff is not installed")
    manual = Path(__file__).parents[1] / "sbx.1"

    result = subprocess.run(
        [
            renderer,
            "-man",
            "-Tutf8",
            f"-rLL={line_length}n",
            "-rHY=0",
            str(manual),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stderr == ""
    rendered = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    prose = " ".join(rendered.split())

    assert "<configuration directory>/libresbx/templates/." in prose
    assert {"Resolve", "fragment", "first", "project", "then"} <= set(
        prose.split()
    )


def test_lifecycle_precedence_is_explicit_in_detailed_documentation():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    for phrase in ("project configuration", "global configuration"):
        assert phrase in readme
    for phrase in ("project", "global", "default", "keepalive"):
        assert phrase in manual


def test_template_discovery_and_quick_start_stay_aligned_on_public_surfaces():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    readme_prose = " ".join(readme.split())
    shared_contract = (
        "XDG_CONFIG_HOME",
        "COPY",
        "RUN",
        "ENV",
        "ENTRYPOINT",
        "template dev",
        "--template dev --dry-run",
        "default",
    )
    for phrase in shared_contract:
        assert phrase.casefold() in readme_prose.casefold()

    assert "--template SELECTOR" in HELP_TEXT
    assert HELP_TEXT.count("man sbx") == 1

    manual = (root / "sbx.1").read_text()
    assert "<configuration directory>/libresbx/templates/" in manual
    assert "COPY ~/projects/shared/settings.json /workspace/settings.json" in manual
    assert "Relative sources are resolved" not in manual
    assert "cat > ~/.config/libresbx/templates/npmdev" in manual
    assert "sbx \\--dry\\-run npmdev" in manual
    working_example = manual.split(".SS Working example", 1)[1].split(
        ".SS Persistence and trust", 1
    )[0]
    for setup_noise in ("case ${XDG_CONFIG_HOME-}", "template_dir=", "mkdir \\-p"):
        assert setup_noise not in working_example
    assert readme.count("XDG_CONFIG_HOME") >= 1
    assert manual.count("XDG_CONFIG_HOME") == 4


def test_readme_uses_plain_user_paths_and_separates_configuration_from_templates():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = " ".join((root / "sbx.1").read_text().split())

    assert re.search(r"\bSBX\b", readme) is None
    assert "Global defaults live in `$HOME/.config/libresbx/config`" in readme
    assert r"`$HOME\.config\libresbx\config` in PowerShell" in readme
    assert "uses `$XDG_CONFIG_HOME` when it is an absolute path" in readme
    assert "otherwise uses `$HOME/.config`" in " ".join(readme.split())
    assert (
        "XDG_CONFIG_HOME as its configuration home when it is an absolute path"
        in manual
    )
    assert "When it is unset or relative" in manual
    assert "${XDG_CONFIG_HOME:-$HOME/.config}" not in readme
    assert ".libresbx" not in readme
    assert "UTF-8" not in readme
    assert readme.index("## Configuration") < readme.index("## Templates")
    configuration = readme.split("## Configuration", 1)[1].split("## Templates", 1)[0]
    assert "templates/" not in configuration
    assert "encoded-project" not in configuration


def test_manual_global_paths_follow_the_effective_configuration_home():
    manual = (Path(__file__).parents[1] / "sbx.1").read_text().replace("\\-", "-")

    relative_paths = (
        "libresbx/config",
        "libresbx/templates/name",
        "libresbx/hooks/after-sync",
    )
    documented_paths = {
        line
        for line in manual.splitlines()
        if line.startswith(("/srv/user-config/", "$HOME/.config/"))
    }

    assert {f"/srv/user-config/{path}" for path in relative_paths} <= documented_paths
    assert {f"$HOME/.config/{path}" for path in relative_paths} <= documented_paths
    assert "cat > ~/.config/libresbx/templates/npmdev" in manual


def test_include_contract_is_documented_in_the_complete_reference():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    readme_prose = " ".join(readme.split())
    assert "template grammar live in `man sbx`" in readme_prose
    assert "INCLUDE fragment-name" not in readme
    assert "INCLUDE fragment-name" in manual
    assert "may appear once" in manual
    assert "<configuration directory>/libresbx/templates/" in manual
    assert "COPY" in manual and "RUN" in manual and "ENV" in manual
    assert "FROM" in manual and "ENTRYPOINT" in manual
    assert "behave as if written at the" in manual
    assert "Preparation changes take effect on a new sandbox" in manual
    assert "comments" in manual


def test_readme_keeps_one_template_journey_without_full_grammar_reference():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    readme_prose = " ".join(readme.split())
    journey_contract = (
        "Dockerfile-like",
        "FROM",
        "COPY",
        "RUN",
        "ENV",
        "ENTRYPOINT",
        "sbx --template dev /bin/sh",
        "built-in `claude`, `codex`, and `opencode`",
        "trusted host configuration",
        "Review templates before using them",
        "complete selector rules",
        "live in `man sbx`",
    )
    for phrase in journey_contract:
        assert phrase.casefold() in readme_prose.casefold()

    template_section = readme.split("## Templates", 1)[-1]
    exhaustive_details = (
        "case-sensitive",
        "do not expand shell commands or variables",
        "Everything after `RUN` is passed to `/bin/sh -c`",
        "One `NAME=value` assignment per `ENV` line",
        "source must be an absolute host path or begin with `~/`",
        "template directory contains templates only",
    )
    for detail in exhaustive_details:
        assert detail.casefold() not in template_section.casefold()


def test_public_docs_explain_implicit_run_and_sandbox_reuse():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()
    help_text = HELP_TEXT

    for document in (readme, manual):
        assert "sbx codex" in document
        assert "sbx claude" in document
    assert "sbx codex                 = sbx run codex" in manual
    assert "sbx python3 script.py     = sbx run -- python3 script.py" in manual
    assert "sbx codex" in help_text
    assert "the run command is implicit" in help_text

    assert "The built-in templates are `codex`, `claude` and `opencode`" in " ".join(
        readme.split()
    )
    assert "sbx -t codex /bin/bash" in readme
    quick_start = readme.split("## Quick start", 1)[1].split("##", 1)[0]
    assert quick_start.index("sbx codex") < quick_start.index("git branch -r")
    assert re.search(r"sbx codex[^\n]*\n\s*sbx -t codex /bin/bash", help_text)
    assert "Save project defaults without starting a sandbox" in readme
    readme_prose = " ".join(readme.split())
    assert "Ordinary runs reuse the newest compatible sandbox" in readme_prose
    assert "resume a live sandbox created before" in readme_prose
    for phrase in (
        "sandbox stops after the last command or session exits",
        "`--keepalive` to leave it running",
        "They do not implicitly refresh preparation",
        "Use `--refresh`",
    ):
        assert phrase in readme_prose
    assert "--new" in readme

    readme_template = readme.split("## Templates", 1)[1]
    assert "gitconfig" not in readme_template.casefold()
    assert "relative source" not in readme_template.casefold()


def test_public_docs_define_explicit_refresh_and_fallback_contract():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()
    help_text = HELP_TEXT
    normalized = tuple(
        " ".join(document.replace("\\-", "-").split())
        for document in (readme, manual)
    )

    for prose, no_implicit in zip(
        normalized,
        ("do not implicitly refresh preparation", "do not refresh template preparation implicitly"),
        strict=True,
    ):
        for phrase in (
            no_implicit,
            "--refresh",
            "--no-refresh",
            "--new --refresh",
            "--name",
            "--dry-run",
            "Missing or invalid",
            "authoritative",
        ):
            assert phrase.casefold() in prose.casefold()

    combined = " ".join(normalized)
    assert (
        "Earlier development sandboxes with uncertain detachable sessions "
        "are not migrated"
    ) in normalized[0]
    assert combined.casefold().count("not migrated") == 1
    assert "pending-start" not in combined.casefold()

    for phrase in (
        "command-line values override project configuration",
        "project configuration, which overrides global",
        "default is no refresh",
        "--refresh --save",
        "--no-refresh --save",
        "removes its opposite",
        "remove the project directive",
        "remove both directives",
    ):
        assert phrase.casefold() in normalized[0].casefold()

    for phrase in (
        "--refresh / --no-refresh",
        "default no",
        "suppress configured refresh",
        "--new",
        "--name",
        "--dry-run",
        "--save",
    ):
        assert phrase in help_text


def test_run_help_routes_publish_current_refresh_contract():
    root = Path(__file__).parents[1]
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(root / "src")

    def live(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (sys.executable, "-m", "libresbx.cli", *arguments),
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    named = live("help", "run")
    flagged = live("run", "--help")
    assert named.returncode == flagged.returncode == 0
    assert named.stderr == flagged.stderr == ""
    assert named.stdout == flagged.stdout == compatibility_help_text("run")
    prose = " ".join(named.stdout.split())
    for phrase in (
        "--refresh Replace stale preparation after safe synchronization",
        "--no-refresh Preserve the sandbox despite configured refresh",
        "--new Create fresh; explicit --refresh is rejected",
        "--dry-run Preview reuse, refresh, or create without writes",
        "command line, project, global, then the no-refresh default",
        "Saving refresh or no-refresh replaces its opposite",
    ):
        assert phrase in prose


def test_manual_partitions_preparation_and_invocation_template_changes():
    manual = " ".join(
        (Path(__file__).parents[1] / "sbx.1")
        .read_text()
        .replace("\\-", "-")
        .split()
    )

    assert (
        "Changes to .BR ENV , .BR ENTRYPOINT , or .B CMD apply to the next "
        "invocation" in manual
    )
    assert "without creating a sandbox" in manual
    assert (
        "Changes to .BR FROM , .BR ALLOW_HOST_TCP , .BR COPY , or .B RUN require"
        in manual
    )
    assert ".B --new or an effective .B --refresh" in manual


def test_readme_omits_runtime_plumbing_from_the_user_guide():
    readme = (Path(__file__).parents[1] / "README.md").read_text()

    for implementation_detail in (
        "per-layer download",
        "--copy-file",
        "@openai/codex@",
        "@anthropic-ai/claude-code@",
        "Default bwrap mounts",
        "readiness marker",
        "inspect-and-remove",
        "encoded-project",
    ):
        assert implementation_detail not in readme


def test_apt_instructions_pin_the_published_source_file():
    root = Path(__file__).parents[1]
    source = (root / "distribution/apt/libresbx.sources").read_bytes()
    guide = (root / "docs/installation.md").read_text()
    assert f"{hashlib.sha256(source).hexdigest()}  libresbx.sources" in guide


def test_readme_is_a_bounded_reader_journey_before_reference_inventory():
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    prose = " ".join(readme.split())

    assert len(readme.split()) <= 2000
    quick_start = readme.index("## Quick start")
    install = readme[readme.index("## Install"):quick_start]
    intro, alternatives = install.split("### Package Manager")
    shell, windows = intro.split("**[Windows](docs/installation.md#windows-x64)** (PowerShell)")
    assert "macOS" in shell and "Linux" in shell
    guide = (Path(__file__).parents[1] / "docs/installation.md").read_text()
    shell_command = "curl -fsSL https://liraz.org/libresbx.sh | sh"
    windows_command = "irm https://liraz.org/libresbx.ps1 | iex"
    assert f"```bash\n{shell_command}\n```" in shell
    assert f"```powershell\n{windows_command}\n```" in windows
    assert "-Source" not in intro
    assert guide.index(shell_command) < guide.index(windows_command)
    methods, apt = alternatives.split("### APT (Debian/Ubuntu)")
    for command in (
        "npm install", "pip install", "brew install", "uv tool install", "nix profile add"
    ):
        assert command in methods
    assert apt.index("docs/installation.md#debian-and-ubuntu") < apt.index(
        "sudo apt install libresbx"
    )
    assert "alias" not in install
    review = readme.index("git diff HEAD..sbx/main")
    inventory = readme.index("## Command reference")
    specialized = readme.index("## Work with a sandbox")
    assert "`libresbx` is an alias for `sbx`" in readme[inventory:specialized]
    assert quick_start < review < inventory < specialized

    for contract in (
        "Treat fetched work as untrusted",
        "`--disable-git-isolation` instead exposes the host Git worktree directly",
        "`sbx rm --force .` is destructive",
        "without giving the guest access to the host credential file",
    ):
        assert contract in prose

    for implementation_detail in (
        "first request injects the packaged fallback",
        "account-metadata snapshot",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "case ${XDG_CONFIG_HOME-}",
    ):
        assert implementation_detail not in readme

    assert "Options that can be saved" not in readme
    assert "Template configuration file format" not in readme


def test_external_genie_example_does_not_enter_production_source():
    package = Path(__file__).parents[1] / "src" / "libresbx"

    for source in package.glob("*.py"):
        assert "genie" not in source.read_text().casefold(), source
