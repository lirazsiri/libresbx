"""Render-gated checks for the installed manual source."""

import os
import re
import shlex
import shutil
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


def test_template_overlay_and_entrypoint_identity_are_documented():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()
    readme_prose = " ".join(readme.split())
    manual_prose = " ".join(manual.split())

    assert "keeps the corresponding built-in image" in readme_prose
    assert "an explicit `FROM` makes it standalone" in readme_prose
    assert "retains that built-in image" in manual_prose
    assert "does not create a new sandbox" in manual_prose


def test_builtin_host_agent_fast_path_and_fallback_are_documented():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    for phrase in (
        "compatible local Linux x86-64 agent installation",
        "read-only mount",
        "missing or incompatible",
        "built-in network installation",
    ):
        assert phrase in readme
    for phrase in (
        "compatible local Linux x86-64 agent installation",
        "read-only mount",
        "missing or incompatible",
        "network installation before",
        "template standalone",
        "without automatic host-agent",
    ):
        assert phrase in manual


def test_automatic_dtach_fallback_boundary_is_documented():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    for document in (readme, manual):
        for phrase in (
            "prefers compatible",
            "already available in the guest",
            "first request injects the packaged fallback",
            "that sandbox only",
            "guest package manager",
            "modify the selected image",
            "Linux x86-64 guests only",
            "locating, copying, or publishing",
            "concise actionable errors",
            "actual",
            "operation failure",
            "does not trigger fallback replacement",
        ):
            assert phrase in document, phrase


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
    assert "claude and codex commands plus bare bash" in exec_help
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
        "fresh verified built-in Claude invocation",
        "complete account identity",
        "contains no token or project history",
        "grants no authentication",
        "standalone custom",
        "command override whose first word is not",
        "No other host setting is projected",
    ):
        assert phrase.casefold() in manual.casefold(), phrase


def test_host_clipboard_paste_is_actionable_without_runtime_plumbing():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme = " ".join(raw_readme.split())
    manual = " ".join(raw_manual.replace("\\-", "-").split())

    readme_contract = (
        "wl-paste",
        "wl-clipboard",
        "xclip",
        "press Ctrl+V",
        "guest-readable paths",
        "forwards the original Ctrl+V",
        "managed `sbx codex` or `sbx claude`",
        "sbx exec",
        "sbx cp",
        "macOS",
        "Windows",
        "remote hosts",
        "No display, Wayland, or X11 socket is exposed",
    )
    for phrase in readme_contract:
        assert phrase.casefold() in readme.casefold(), phrase

    actionable_contract = (
        "local Linux desktop",
        "managed interactive",
        "wl-paste",
        "wl-clipboard",
        "xclip",
        "copied file, directory, or image",
        "/tmp/pasted-...",
        "paths are entered in clipboard order",
        "first basename must match that agent",
        "Command overrides",
        "Copied names are sanitized",
        "reveal no host directory",
        "Partial transfers enter the successful paths",
        "silently forwards the original Ctrl+V",
        "Ordinary text paste",
        "redirected",
        "noninteractive",
        "sbx exec",
        "sbx cp",
        "macOS",
        "Windows",
        "remote hosts",
    )
    for phrase in actionable_contract:
        assert phrase.casefold() in manual.casefold(), phrase

    for agent in ("`codex`", "`claude`"):
        assert agent in raw_readme
    assert ".B codex\nor\n.BR claude" in raw_manual
    assert "display" in manual.casefold()
    clipboard = raw_manual.split(".SH HOST CLIPBOARD PASTE", 1)[1].split(
        "\n.SH ", 1
    )[0]
    for implementation_detail in (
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
        "rm",
        "cp",
        "diagnose",
    )
    positions = [command_reference.index(f".SS {command}\n") for command in commands]

    assert positions == sorted(positions)
    assert raw.count(".SS Shared selectors\n") == 1
    assert raw.count(".SS Managed runs\n") == 1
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


def test_documentation_heading_order_surface_roles_and_local_links_are_stable():
    root = Path(__file__).parents[1]
    readme_path = root / "README.md"
    credential_path = root / "docs" / "credential-isolation.md"
    hooks_path = root / "docs" / "sync-hooks.md"
    manual_path = root / "sbx.1"

    expected_markdown_headings = {
        readme_path: (
            "Install",
            "Quick start: run, commit, and review",
            "Choose the workspace boundary",
            "Work with a sandbox",
            "Git tasks",
            "Credentials",
            "Configuration",
            "Templates",
            "Command reference",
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
    assert "sbx -t codex /bin/bash" in prose
    assert "Managed runs" in prose
    assert "most recently created" in prose
    assert "--new" in prose
    assert "CONFIGURATION" in prose
    assert "Configuration format" in prose
    assert "/srv/user-config/libresbx/config" in prose
    assert "$HOME/.config/libresbx/config" in prose
    assert "prints the file it updated" in prose
    assert "no-net bind PATH ro-bind PATH" in prose
    assert "TEMPLATES" in prose
    assert "sbx --save" in prose
    assert "sbx sync" in prose
    assert "sbx--save" not in prose
    assert "sbxsync" not in prose
    assert "named, Dockerfile-like recipe" in prose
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
    assert "sbx --template dev --dry-run true" in prose
    assert "sbx --template dev /bin/sh" in prose
    assert "Templates are trusted host configuration" in prose
    assert "HOST CLIPBOARD PASTE" in prose
    assert "Credential boundary" in prose
    assert "docs/credential-isolation.md" in prose
    assert "EXAMPLES" not in prose
    assert "RUN AND CONFIGURATION OPTIONS" in prose
    assert "Options that can be saved" in prose
    assert "Options for one run" in prose
    assert "Standalone actions" in prose
    assert "sbx exec -it devbox -- bash" in prose
    assert "not full Docker compatibility" in prose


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


def test_public_docs_commit_to_an_off_the_shelf_open_source_runtime():
    root = Path(__file__).parents[1]
    public_docs = (root / "README.md").read_text() + (root / "sbx.1").read_text()
    public_prose = " ".join(public_docs.split())

    assert "github.com/superradcompany/microsandbox" in public_docs
    assert "not full Docker compatibility" in public_prose
    for abandoned_design in ("docker-sbx", "Kata Containers"):
        assert abandoned_design not in public_docs


def test_compatibility_contract_is_discoverable_without_bloating_top_level_help():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    shared_plain_contract = (
        "LibreSBX",
        "convenience alias",
        "not full Docker compatibility",
        "path/to/project",
        "--force",
        "Microsandbox",
        "diagnose",
        "sbx help COMMAND",
        "Features that require Docker-specific state",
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
        "rm",
        "cp",
        "version",
        "diagnose",
        "If COMMAND is not recognized, the run command is implicit",
        "man sbx",
    ):
        assert phrase.casefold() in compact_help.casefold(), phrase
    assert len(HELP_TEXT.splitlines()) <= 50

    manual_contract = (
        "not full Docker compatibility",
        "./project",
        "determines the project configuration",
        "NAME=VALUE",
        "NAME:/absolute/path",
        "is implicit",
        "built-in template names, not additional top-level commands",
        "most recently created sandbox",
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
        "the `run` command is normally implicit",
        "sbx exec -it",
        "sbx rm --force",
        "uncommitted changes",
        "sbx cp SOURCE DESTINATION",
        "`sbx help COMMAND`",
        "not full Docker compatibility",
    ):
        assert phrase.casefold() in readme.casefold(), phrase

    for phrase in (
        "appears after",
        "must precede the agent name",
        "after the agent name is removed",
        "arguments are forwarded unchanged",
        "directory also determines the project configuration",
        "copies a named host variable",
        "short terminal flags",
        "uncommitted changes or any active LibreSBX workload",
        "exactly one endpoint",
    ):
        assert phrase.casefold() in manual.casefold(), phrase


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
        "NAME IMAGE STATUS CREATED",
        "Running 1",
        "Running 1*",
        "known active workload count",
        "counts appear only for",
        "No number means unavailable",
        "does not guarantee cleanliness",
        "never starts a stopped sandbox",
        "full Microsandbox fields",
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
        "separate workload",
        "share a sandbox",
        "entire selection",
        "running keepalive sandbox",
        "may be indefinite",
        "final Git synchronization before deletion",
        "uncommitted guest changes",
        "msb rm",
        "final-sync guarantee",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    for phrase in (
        "`sbx rm --force .` is destructive",
        "discards those guest changes",
        "cannot undo writes already made through live mounts",
    ):
        assert phrase.casefold() in readme.casefold(), phrase


def test_public_docs_explain_the_isolated_git_user_contract():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme = " ".join(raw_readme.split())
    manual = " ".join(raw_manual.replace("\\-", "-").split())

    assert "Git seed is only for creating an isolated workspace" in readme
    assert "synchronization reads guest branches directly" in readme
    assert "Git seed for returning commits" not in readme

    for phrase in (
        "isolated writable snapshot",
        "do not modify the host checkout",
        "review returned commits",
        "untracked and ignored files",
        "--disable-git-isolation",
        "live-mount",
        "automatically",
        "remote-tracking refs",
        "collision-free",
        "without changing the host checkout or its local branches",
        "git branch -r",
        "force-updated or deleted guest branches",
        "successful sandbox removal",
        "cannot be saved",
        "not a security boundary",
    ):
        assert phrase.casefold() in readme.casefold(), phrase
    assert "sbx*/branch" not in readme

    for phrase in (
        "own writable snapshot",
        "modify the host checkout",
        "Review returned commits",
        "untracked and ignored files",
        "--disable-git-isolation",
        "live-mount",
        "after managed",
        "remote-tracking refs",
        "collision-free",
        "host checkout and local branches unchanged",
        "git branch -r",
        "Force-updated",
        "deleted guest branches",
        "Successful sandbox removal",
        "failed runtime removal",
        "Automatic lifecycle return is one-way",
        "refuses to launch and explains why",
        "cannot be saved",
        "not a security boundary",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    assert "sbx*/branch" not in manual

    assert "sbx*/branch" not in compatibility_help_text("sync")

    for phrase in ("git branch -r", "git log", "git merge", "collision-free"):
        assert phrase.casefold() in readme.casefold(), phrase
    for phrase in (
        "git branch -r",
        "git log sbx/main",
        "git merge sbx/main",
        "sbx-<hex>",
        "existing launch directory",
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
        "first returns eligible guest tips",
        "reserved guest",
        "host/*",
        "not one transaction",
        "retry `sbx sync`",
        "git merge host/branch",
        "not tags, uncommitted files",
    ):
        assert phrase.casefold() in readme.casefold(), phrase
    for phrase in (
        "sbx sync [SELECTOR] [--all]",
        "outbound direction runs first",
        "reserved guest",
        "host/*",
        "not globally atomic",
        "safe retry converges",
        "git merge host/branch",
        "sbx ls /",
        "does not transfer tags or uncommitted",
    ):
        assert phrase.casefold() in manual.casefold(), phrase
    for document in (readme, manual):
        for phrase in ("selector's scope", "every match"):
            assert phrase.casefold() in document.casefold(), phrase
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
        assert "sandbox identity" in document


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


@pytest.mark.parametrize("guest_supports_database_sync", (True, False))
def test_genie_database_sync_example_is_executable_and_convergent(
    tmp_path, guest_supports_database_sync
):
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

    guest_execute = private / "guest-exec"
    guest_calls = private / "guest-calls"
    unsupported_probe = (
        ""
        if guest_supports_database_sync
        else (
            'if [ "$1" = sh ] && [ "${4-}" = probe-guest-genie ] '
            '&& [ "${5-}" = genie ]; then exit 1; fi\n'
        )
    )
    guest_execute.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >>{shlex.quote(str(guest_calls))}\n"
        f"{unsupported_probe}"
        'exec "$@"\n'
    )
    guest_execute.chmod(0o700)

    fake_genie = binaries / "genie"
    fake_genie.write_text(
        "#!/usr/bin/env python3\n"
        "import shutil\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "if sys.argv[1:] == ['--no-interactive', 'db', 'sync', '--help']:\n"
        "    print('Usage: genie db sync [options] [database-a] [database-b]')\n"
        "    raise SystemExit(0)\n"
        "if sys.argv[1:] == ['--no-interactive', 'board']:\n"
        "    raise SystemExit(0)\n"
        "arguments = sys.argv[4:]\n"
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
    host_database.write_bytes(b"host database")
    environment = os.environ.copy()
    environment.update(
        {
            "PATH": f"{binaries}{os.pathsep}{environment['PATH']}",
            "LIBRESBX_SYNC_HOST_PROJECT": str(project),
            "LIBRESBX_SYNC_GUEST_ROOT": str(guest),
            "LIBRESBX_SYNC_TMPDIR": str(private),
            "LIBRESBX_GUEST_EXEC": str(guest_execute),
            "XDG_STATE_HOME": str(state),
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
            guest_database.write_bytes(f"guest change before {reason}".encode())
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
        assert guest_database.read_bytes() == host_database.read_bytes()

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

    guest_dialogue = guest_calls.read_text().splitlines()
    cache_installs = tuple(
        call for call in guest_dialogue if "cache-host-genie" in call
    )
    if guest_supports_database_sync:
        assert cache_installs == ()
    else:
        assert len(cache_installs) == 1
        cached_genie = (
            guest.parent
            / ".libresbx-cache"
            / "genie-db-sync"
        )
        assert len(tuple(cached_genie.glob("*/genie"))) == 1
        normalizations = tuple(
            call
            for call in guest_dialogue
            if "--no-interactive board" in call
        )
        assert len(normalizations) == 5

    genie_source = example.read_text().casefold()
    assert "from libresbx" not in genie_source
    assert "import libresbx" not in genie_source


def test_sync_hook_contract_is_documented_on_public_and_contributor_surfaces():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_reference = (root / "docs" / "sync-hooks.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme_section = raw_readme.split("### Automate synchronization", 1)[1].split(
        "### Recover from synchronization failure", 1
    )[0]
    reader_journey = (
        '"$LIBRESBX_GUEST_EXEC" make test',
        "/absolute/path/to/after-sync sync",
        "copy_from(",
        "no-sync-hook report",
        "300 seconds",
        "guest-derived data",
    )
    positions = tuple(raw_reference.index(item) for item in reader_journey)
    assert positions == tuple(sorted(positions))
    for surface in (readme_section, raw_reference, raw_manual):
        prose = " ".join(surface.replace("\\-", "-").split()).casefold()
        for phrase in (
            "sync-hook test /absolute/path/to/after-sync",
            "libresbx_guest_exec",
            "make test",
        ):
            assert phrase in prose, phrase
        assert "git-sync" not in surface
        assert 'test "${1-}" = sync' not in surface

    assert "/absolute/path/to/after-sync sync" in raw_reference
    assert ".I EXECUTABLE REASON" in raw_manual
    for surface in (readme_section, raw_reference, raw_manual):
        assert "LIBRESBX_SYNC_REASON" not in surface
        assert '[ "$#" -eq 1 ] && [ "$1" = sync ] || exit 0' in surface
        normalized = " ".join(surface.replace("\\-", "-").split())
        for reason, trigger in (
            ("sync", "sbx sync"),
            ("post-run", "sbx run"),
            ("post-exec", "sbx exec"),
            ("pre-stop", "sbx stop"),
            ("pre-remove", "sbx rm"),
        ):
            assert reason in normalized
            if surface is not readme_section:
                assert trigger in normalized

    assert readme_section.index("```sh") < readme_section.index("configuration order")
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

    for hand_holding in ("make the script executable", "$editor"):
        assert hand_holding not in raw_readme.casefold()
        assert hand_holding not in raw_reference.casefold()


@pytest.mark.parametrize(
    ("xdg_value", "uses_xdg"),
    ((None, False), ("absolute", True), ("relative-config", False)),
)
def test_first_sync_hook_example_runs_from_effective_configuration_home(
    tmp_path, xdg_value, uses_xdg
):
    root = Path(__file__).parents[1]
    for document in (root / "README.md", root / "docs" / "sync-hooks.md"):
        source = document.read_text()
        script = source.split("```sh", 1)[1].split("```", 1)[0]
        case = "unset" if xdg_value is None else xdg_value
        home = tmp_path / document.stem / case / "home"
        absolute_xdg = tmp_path / document.stem / case / "xdg"
        config_home = absolute_xdg if uses_xdg else home / ".config"
        environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
        if xdg_value is not None:
            environment["XDG_CONFIG_HOME"] = (
                str(absolute_xdg) if uses_xdg else xdg_value
            )
        subprocess.run(
            ["/bin/sh", "-eu", "-c", script],
            check=True,
            env=environment,
        )
        hook = config_home / "libresbx" / "hooks" / "after-sync"
        config = config_home / "libresbx" / "config"
        assert hook.stat().st_mode & 0o100
        assert config.read_text() == f"sync-hook test {hook}\n"
        assert hook.read_text().startswith("#!/bin/sh\nset -eu\n")
        store = ConfigStore(
            str(tmp_path),
            home=str(home),
            xdg_config_home=str(absolute_xdg) if uses_xdg else None,
        )
        loaded = store.load()
        assert [(item.name, item.executable) for item in loaded.sync_hooks] == [
            ("test", str(hook))
        ]


def test_sync_hook_operational_limits_and_project_workflow_are_documented():
    root = Path(__file__).parents[1]
    reference = " ".join(
        (root / "docs" / "sync-hooks.md").read_text().split()
    )
    manual = " ".join(
        (root / "sbx.1").read_text().replace("\\-", "-").split()
    )
    help_text = " ".join(compatibility_help_text("sync").split())

    for surface in (reference, manual):
        for phrase in (
            "Microsandbox 0.6.6 or newer",
            "inherit",
            "65,536",
        ):
            assert phrase.casefold() in surface.casefold(), phrase
        for word in ("300", "second"):
            assert word in surface.casefold(), word

    for surface in (reference, manual):
        for word in (
            "sbx --save",
            "stdout",
            "stderr",
        ):
            assert word.casefold() in surface.casefold(), word
        normalized = surface.casefold()
        assert "next hook" in normalized or "later hooks" in normalized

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

    for provider, mode in (
        ("Codex", "ChatGPT OAuth"),
        ("Codex", "`OPENAI_API_KEY`"),
        ("Claude", "Subscription OAuth"),
        ("Claude", "`ANTHROPIC_API_KEY`"),
    ):
        assert provider in section
        assert mode in section
    for phrase in (
        "start a new `sbx codex` invocation",
        "start a new `sbx claude` invocation",
        "Microsandbox 0.6.7 or newer",
        "`--disable-credential-isolation`",
        "untrusted guest can read, modify, and refresh",
        "docs/credential-isolation.md",
    ):
        assert phrase in normalized_section

    assert len(section.split()) < 500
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
        "do not mount or copy the host's real",
        "ChatGPT OAuth requires host sign-in",
        "Authorization Bearer header",
        "chatgpt.com",
        "OPENAI_API_KEY",
        "api.openai.com",
        "future connections",
        "existing connection keeps its prior snapshot",
        "start a new invocation and retry",
        "does not provide complete non-exportability",
        "disable\\-credential\\-isolation",
        "explicit invocation-only fallback",
        "untrusted guest",
        "docs/credential-isolation.md",
    ):
        assert phrase in manual_prose, phrase

    credential_section = manual.split(".SS Credential boundary\n", 1)[1].split(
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
        "CLAUDE_CODE_OAUTH_TOKEN",
        "api.anthropic.com",
        "filtered copy",
        "explicit live-mount fallback",
        "No other host setting is projected",
        "standalone custom",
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

    assert "<effective configuration home>/libresbx/templates/." in prose
    assert {"Resolve", "fragment", "first", "project", "then"} <= set(
        prose.split()
    )


def test_lifecycle_precedence_is_explicit_in_detailed_documentation():
    root = Path(__file__).parents[1]
    surfaces = (
        " ".join((root / "README.md").read_text().split()),
        " ".join((root / "sbx.1").read_text().split()),
    )

    for surface in surfaces:
        assert "project" in surface
        assert "global" in surface
        assert "default" in surface
        assert "keepalive" in surface


def test_template_discovery_and_quick_start_stay_aligned_on_public_surfaces():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    readme_prose = " ".join(readme.split())
    shared_contract = (
        "do not use filename extensions",
        "XDG_CONFIG_HOME",
        "global `libresbx/templates` directory below the effective configuration "
        "home",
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
    assert "<effective configuration home>/libresbx/templates/" in manual
    assert "COPY ~/projects/shared/settings.json /workspace/settings.json" in manual
    assert "Relative sources are resolved" not in manual
    assert "sbx \\--template dev \\--dry\\-run" in manual
    assert "\\--verbose" in manual
    assert readme.count("XDG_CONFIG_HOME") >= 1
    assert manual.count("XDG_CONFIG_HOME") == 6


def test_readme_uses_plain_user_paths_and_separates_configuration_from_templates():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = " ".join((root / "sbx.1").read_text().split())

    assert "`libresbx` is also installed as a convenience alias" in readme
    assert re.search(r"\bSBX\b", readme) is None
    assert "Global defaults live at `libresbx/config`" in readme
    assert "uses `$XDG_CONFIG_HOME` as its configuration home when it is an" in readme
    assert "when it is unset or relative, LibreSBX uses `$HOME/.config`" in readme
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
    assert "~/.config/libresbx" not in manual


def test_include_contract_is_documented_on_both_public_surfaces():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    readme_prose = " ".join(readme.split())
    assert "`FROM`, `INCLUDE`, `COPY`, `RUN`, `ENV`, and `ENTRYPOINT` grammar" in readme_prose
    assert "live in `man sbx`" in readme_prose
    assert "INCLUDE fragment-name" in manual
    assert "may appear once" in manual
    assert "<effective configuration home>/libresbx/templates/" in manual
    assert "COPY" in manual and "RUN" in manual and "ENV" in manual
    assert "FROM" in manual and "ENTRYPOINT" in manual
    assert "parse time" in manual
    assert "relative to surrounding" in manual
    assert "semantic digest" in manual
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
        "built-in `claude` and `codex`",
        "trusted configuration",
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


def test_public_docs_explain_implicit_run_and_configuration_specific_reuse():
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

    assert "built-in template names, not additional top-level" in readme
    assert "sbx -t codex /bin/bash" in readme
    quick_start = readme.split("## Quick start", 1)[1].split("##", 1)[0]
    assert quick_start.index("sbx codex") < quick_start.index("git branch -r")
    assert quick_start.index("git branch -r") < quick_start.index("sbx rm .")
    assert re.search(r"sbx codex[^\n]*\n\s*sbx -t codex /bin/bash", help_text)
    assert "Save a small set of project defaults" in readme
    assert "exits without starting a sandbox" in " ".join(readme.split())
    assert "most recently created compatible sandbox" in " ".join(readme.split())
    assert "--new" in readme
    assert "Reconnecting preserves the selected sandbox's existing" in " ".join(
        readme.split()
    )

    readme_template = readme.split("## Templates", 1)[1]
    assert "gitconfig" not in readme_template.casefold()
    assert "relative source" not in readme_template.casefold()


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


def test_readme_is_a_bounded_reader_journey_before_reference_inventory():
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    prose = " ".join(readme.split())

    assert len(readme.split()) <= 4000
    quick_start = readme.index("## Quick start: run, commit, and review")
    review = readme.index("git diff HEAD..sbx/main")
    removal = readme.index("sbx rm .")
    inventory = readme.index("## Command reference")
    assert quick_start < review < removal < inventory

    for contract in (
        "Treat all returned work as untrusted",
        "`--disable-git-isolation` instead live-mounts the host Git worktree",
        "`sbx rm --force .` is destructive",
        "untrusted guest can read, modify, and refresh that live credential",
    ):
        assert contract in prose

    assert "Options that can be saved" not in readme
    assert "Template configuration file format" not in readme


def test_external_genie_example_does_not_enter_production_source():
    package = Path(__file__).parents[1] / "src" / "libresbx"

    for source in package.glob("*.py"):
        assert "genie" not in source.read_text().casefold(), source
