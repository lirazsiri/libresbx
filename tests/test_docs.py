"""Render-gated checks for the installed manual source."""

import json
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
from libresbx.sbx_compat import help_text as compatibility_help_text


def test_template_overlay_and_entrypoint_identity_are_documented():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()
    readme_prose = " ".join(readme.split())
    manual_prose = " ".join(manual.split())

    assert "keeps the corresponding built-in image" in readme_prose
    assert "Changing it does not create a new sandbox" in readme_prose
    assert "retains that built-in image" in manual_prose
    assert "does not create a new sandbox" in manual_prose


def test_builtin_host_agent_fast_path_and_fallback_are_documented():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())

    for document in (readme, manual):
        assert "compatible local Linux x86-64 agent installation" in document
        assert "read-only mount" in document
        assert "missing or incompatible" in document
        assert "network installation before" in document
        assert "template standalone" in document
        assert "without automatic host-agent" in document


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


from libresbx.sbx_compat import help_text as compatibility_help_text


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
    assert "managed run (including the implicit top-level `run`)" in readme
    assert "existing launch directory matching exactly one sandbox" in readme
    assert "existing launch directory matching one sandbox" in exec_help
    assert "automatically allocate an interactive terminal" in readme
    assert "claude and codex commands plus bare bash" in exec_help
    assert "automatically receive a terminal" in exec_help
    assert "--no-tty" in exec_help
    assert "Explicit -i, -t, or --no-tty options take precedence" in exec_help


def test_claude_account_snapshot_boundary_is_precise_on_public_surfaces():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join(
        (root / "sbx.1").read_text().replace("\\-", "-").split()
    )

    for document in (readme, manual):
        for phrase in (
            "fresh sandbox",
            "built-in",
            "sbx claude",
            "subscription authentication",
            "hasCompletedOnboarding",
            "exactly boolean",
            "missing, false, or malformed marker",
            "all three account fields",
            "complete, non-empty strings",
            "guest-local",
            "/home/agent/.claude.json",
            "credential-only",
            "show onboarding",
            "identity fields",
            "incomplete",
            "bypass login onboarding",
            "does not grant authentication",
            "isolated OAuth secret mapping",
            "API-key authentication",
            "Codex",
            "custom templates",
            "arbitrary commands",
            "--template claude",
        ):
            assert phrase.casefold() in document.casefold(), phrase


def test_host_clipboard_paste_contract_is_documented_on_both_public_surfaces():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme = " ".join(raw_readme.split())
    manual = " ".join(raw_manual.replace("\\-", "-").split())

    shared_contract = (
        "all four resolved-plan conditions are true",
        "terminal mode is enabled",
        "the command is nonempty",
        "basename of its first word is exactly the selected agent",
        "wl-paste",
        "wl-clipboard",
        "xclip",
        "text/uri-list",
        "x-special/gnome-copied-files",
        "image/png",
        "one key-triggered transaction",
        "no polling",
        "no fan-out",
        "only for the active named sandbox",
        "pasted-<6-hex-code>-",
        "recognizable sanitized source basename",
        "without host directory information",
        "generated PNG name",
        "normal lifetime",
        "Partial file-list failures",
        "silently forwards the original Ctrl+V",
        "stdout and stderr remain connected directly",
        "input-only PTY shim",
        "ordinary bracketed text paste",
        "redirected",
        "noninteractive",
        "non-agent and generic commands",
        "command overrides",
        "sbx exec",
        "sbx cp",
        "macOS",
        "Windows",
        "remote hosts",
    )
    for document in (readme, manual):
        for phrase in shared_contract:
            assert phrase.casefold() in document.casefold(), phrase

    for agent in ("`codex`", "`claude`"):
        assert agent in raw_readme
    assert ".B codex\nor\n.BR claude" in raw_manual
    for document in (readme, manual):
        assert "display" in document.casefold()
        assert "temporary host PNG staging is removed" in document
        assert "Provider output and clipboard bytes never become prompt input" in document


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

    assert "COMMANDS" in prose
    assert "COMMAND MODEL" in prose
    assert "sbx codex = sbx run codex" in prose
    assert "built-in template names, not additional top-level commands" in prose
    assert "sbx -t codex /bin/bash" in prose
    assert "SANDBOX REUSE" in prose
    assert "most recently created one" in prose
    assert "--new" in prose
    assert "CONFIGURATION" in prose
    assert "Configuration format" in prose
    assert "~/.config/libresbx/config" in prose
    assert "prints the file it updated" in prose
    assert "no-net bind PATH ro-bind PATH" in prose
    assert "TEMPLATES" in prose
    assert "sbx --save" in prose
    assert "sbx sync" in prose
    assert "sbx--save" not in prose
    assert "sbxsync" not in prose
    assert "named, Dockerfile-like recipe" in prose
    assert "~/.config/libresbx/templates/" in prose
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
    assert "EXAMPLES" in prose
    assert "sbx --cpus 4 --memory 8G --no-net --save" in prose
    assert "Make options sticky for the current project" in prose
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
        "./project",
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
        "most recently created one",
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
        "sbx ./project codex --model gpt-5",
        "With explicit `run AGENT`",
        "optional `--` is accepted and removed",
        "sbx exec -it",
        "sbx rm --force",
        "uncommitted Git changes",
        "sbx cp ./report.txt",
        "Run `sbx help COMMAND`",
        "not full Docker compatibility",
    ):
        assert phrase.casefold() in readme.casefold(), phrase

    for phrase in (
        "appears after",
        "must come before the agent name",
        "LibreSBX removes it and forwards",
        "put the directory before the command",
        "directory also determines the project configuration",
        "bare environment name copied from the host",
        "short flags may be combined",
        "refuses multiple matches or uncommitted Git changes",
        "exactly one endpoint must be inside a sandbox",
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
                "exec",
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
    status_section = manual_source.split(".SH LS STATUS OUTPUT\n", 1)[1].split(
        "\n.SH ", 1
    )[0]
    manual = " ".join(status_section.split())

    assert manual_source.count(".SH LS STATUS OUTPUT\n") == 1
    assert "Running 1" not in manual_source.split(
        ".SH LS STATUS OUTPUT\n", 1
    )[0]
    assert "Running 1" not in manual_source.split(
        ".SH LS STATUS OUTPUT\n", 1
    )[1].split("\n.SH ", 1)[1]

    for document in (readme, manual):
        assert "Running ?" not in document
        assert "Stopped 1" not in document

    for document in (readme, manual):
        for phrase in (
            "NAME IMAGE STATUS CREATED",
            "Running 1",
            "Running 1*",
            "known active workload count",
            "Counts are shown only for",
            "No number means the count is unavailable",
            "does not guarantee a clean workspace",
            "never starts a stopped sandbox",
            "full Microsandbox fields",
            "sanitizes control and non-ASCII characters",
            "NO_COLOR",
            "sanitized names only",
            "JSON and quiet modes are mutually exclusive",
        ):
            assert phrase.casefold() in document.casefold(), phrase

    assert "nonnegative integer or `null` `sessions`" in readme
    assert "`yes`, `no`, `unknown`, or `n/a`" in readme
    assert "sbx ls --verbose" not in readme
    assert "sbx ls \\--verbose" not in (root / "sbx.1").read_text()


def test_removal_coordination_and_data_loss_boundaries_are_documented():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join(
        (root / "sbx.1").read_text().replace("\\-", "-").split()
    )

    for document in (readme, manual):
        for phrase in (
            "separate workload",
            "same sandbox",
            "entire selection",
            "running keepalive sandbox",
            "may be indefinite",
            "final Git synchronization before deletion",
            "uncommitted guest changes",
            "msb stop",
            "msb rm",
            "final-sync guarantee",
        ):
            assert phrase.casefold() in document.casefold(), phrase


def test_public_docs_explain_the_isolated_git_user_contract():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme = " ".join(raw_readme.split())
    manual = " ".join(raw_manual.replace("\\-", "-").split())

    assert "Git seed only for creating an isolated workspace" in readme
    assert "Direct synchronization never reads the seed" in readme
    assert "Git seed for returning commits" not in readme

    for document in (readme, manual):
        for phrase in (
            "own writable snapshot",
            "modify the host checkout",
            "Review returned commits",
            "untracked and ignored files",
            "--disable-git-isolation",
            "live-mount",
            "automatically" if document is readme else "after managed",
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
            assert phrase.casefold() in document.casefold(), phrase
        assert "sbx*/branch" not in document

    assert "sbx*/branch" not in compatibility_help_text("sync")

    for document in (readme, manual):
        for phrase in (
            "git branch -r",
            "git log sbx/main",
            "git merge sbx/main",
            "sbx-<hex>",
            "existing launch directory",
        ):
            assert phrase.casefold() in document.casefold(), phrase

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
    for document in (readme, manual):
        for phrase in (
            "sbx sync [SELECTOR] [--all]",
            "selector's scope",
            "outbound direction runs first",
            "reserved guest",
            "host/*",
            "not globally atomic",
            "safe retry converges",
            "git merge host/branch",
            "sbx ls /",
            "does not transfer tags or uncommitted",
        ):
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
        'GENIE_FAKE_CONTEXT=guest exec "$@"\n'
    )
    guest_execute.chmod(0o700)

    fake_genie = binaries / "genie"
    genie_calls = private / "genie-calls"
    fake_genie.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "import os\n"
        "import shutil\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "with Path(os.environ['GENIE_FAKE_CALLS']).open('a') as calls:\n"
        "    call = [os.environ.get('GENIE_FAKE_CONTEXT', 'host'), *sys.argv[1:]]\n"
        "    calls.write(json.dumps(call) + '\\n')\n"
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
        "    destination.parent.mkdir(parents=True, exist_ok=True)\n"
        "    shutil.copyfile(source, destination)\n"
        "else:\n"
        "    source, destination = map(Path, arguments[:2])\n"
        "    if os.environ.get('GENIE_FAKE_CONFLICT') == '1':\n"
        "        raise SystemExit(3)\n"
        "    left = source.read_bytes()\n"
        "    right = destination.read_bytes()\n"
        "    reconciled = (\n"
        "        right\n"
        "        if right.startswith(b'tombstone:')\n"
        "        else b'reconciled:' + left + b':' + right\n"
        "    )\n"
        "    source.write_bytes(reconciled)\n"
        "    destination.write_bytes(reconciled)\n"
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
            "GENIE_FAKE_CALLS": str(genie_calls),
            "XDG_STATE_HOME": str(state),
        }
    )

    assert example.stat().st_mode & 0o111
    mirror = next(
        (state / "libresbx" / "genie-db-sync").glob("*/guest.sqlite"),
        None,
    )
    assert mirror is None
    for reason in (
        "sync",
        "post-run",
        "post-exec",
        "pre-stop",
        "pre-remove",
    ):
        if guest_database.exists():
            guest_change = (
                b"tombstone:roster-unhire"
                if reason == "post-run"
                else f"guest change before {reason}".encode()
            )
            guest_database.write_bytes(guest_change)
        calls_before = (
            len(genie_calls.read_text().splitlines())
            if genie_calls.exists()
            else 0
        )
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
        if reason == "post-run":
            assert host_database.read_bytes() == b"tombstone:roster-unhire"
        if reason != "sync":
            calls = [
                json.loads(line)
                for line in genie_calls.read_text().splitlines()[calls_before:]
            ]
            sync_calls = [
                call
                for call in calls
                if call[1:4] == ["--no-interactive", "db", "sync"]
                and call[4:] != ["--help"]
            ]
            mirror = next(
                (state / "libresbx" / "genie-db-sync").glob(
                    "*/guest.sqlite"
                )
            )
            snapshot_root = mirror.parent / "snapshots"
            assert [call[0] for call in sync_calls] == [
                "guest",
                "host",
                "host",
                "guest",
            ]
            assert sync_calls[1] == [
                "host",
                "--no-interactive",
                "db",
                "sync",
                str(host_database),
                str(mirror),
                "--snapshot-root",
                str(snapshot_root),
            ]
            assert "--source" in sync_calls[0]
            assert "--source" in sync_calls[2]
            assert "--source" in sync_calls[3]

    host_database.unlink()
    guest_database.write_bytes(b"guest-only bootstrap")
    guest_bootstrap = subprocess.run(
        (sys.executable, str(example), "sync"),
        cwd=project,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert guest_bootstrap.returncode == 0
    assert guest_bootstrap.stderr == ""
    assert host_database.read_bytes() == b"guest-only bootstrap"
    assert guest_database.read_bytes() == host_database.read_bytes()

    host_database.write_bytes(b"host conflict")
    guest_database.write_bytes(b"guest conflict")
    genie_calls.write_text("")
    conflict_environment = environment | {"GENIE_FAKE_CONFLICT": "1"}
    conflict = subprocess.run(
        (sys.executable, str(example), "sync"),
        cwd=project,
        env=conflict_environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert conflict.returncode == 1
    assert conflict.stdout == ""
    assert conflict.stderr.endswith(
        "bidirectional database reconciliation failed (Genie exit 3)\n"
    )
    assert host_database.read_bytes() == b"host conflict"
    assert guest_database.read_bytes() == b"guest conflict"
    conflict_calls = [
        json.loads(line) for line in genie_calls.read_text().splitlines()
    ]
    conflict_sync_calls = [
        call
        for call in conflict_calls
        if call[1:4] == ["--no-interactive", "db", "sync"]
        and call[4:] != ["--help"]
    ]
    assert [call[0] for call in conflict_sync_calls] == ["guest", "host"]
    assert conflict_sync_calls[1] == [
        "host",
        "--no-interactive",
        "db",
        "sync",
        str(host_database),
        str(mirror),
        "--snapshot-root",
        str(snapshot_root),
    ]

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
        assert len(normalizations) == 7

    genie_source = example.read_text().casefold()
    assert "from libresbx" not in genie_source
    assert "import libresbx" not in genie_source


def test_sync_hook_contract_is_documented_on_public_and_contributor_surfaces():
    root = Path(__file__).parents[1]
    raw_readme = (root / "README.md").read_text()
    raw_reference = (root / "docs" / "sync-hooks.md").read_text()
    raw_manual = (root / "sbx.1").read_text()
    readme_section = raw_readme.split("### Synchronization hooks", 1)[1].split(
        "## Configuration", 1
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
        for phrase in ("bidirectional", "tombstone", "conflict"):
            assert phrase in prose, phrase
        assert "shared mutable rows use host authority" not in prose
        assert "git-sync" not in surface
        assert 'test "${1-}" = sync' not in surface

    assert "EXECUTABLE REASON" in readme_section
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
            assert trigger in normalized

    assert readme_section.index("```sh") < readme_section.index("```text")
    assert readme_section.index("make test") < readme_section.index(
        "configuration order"
    )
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


def test_readme_documents_the_bounded_codex_credential_contract():
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    prose = " ".join(readme.split())

    for phrase in (
        "By default, built-in Codex never mounts or copies the host's real "
        "`auth.json`",
        "Sign in with Codex on the host before starting an OAuth-backed Codex "
        "sandbox, for example with `codex login`",
        "`OPENAI_API_KEY` is registered with Microsandbox only for "
        "`api.openai.com`",
        "registers only the current access token for `chatgpt.com`",
        "During that invocation preflight only",
        "`codex app-server` to refresh when the access token needs it",
        "`msb create --secret-exact-header`, restricted to the "
        "`Authorization: Bearer` header at `chatgpt.com`",
        "New API-key sandboxes retain the generic `msb create --secret`",
        "rotate either credential with `msb modify --secret`",
        "There is no background refresh monitor",
        "Exact-header built-in Codex and Claude OAuth require Microsandbox "
        "0.6.7 or newer",
        "Codex API-key authentication retains its Microsandbox 0.6.6 floor",
        "such as `msb 0.6.7`, followed by one newline to stdout and nothing "
        "to stderr",
        "OAuth creation uses `msb create --secret-exact-header`",
        "`msb modify --secret` rotates either mapping for future connections",
        "connection already open at the time of an update keeps its prior "
        "snapshot",
        "start a new LibreSBX Codex invocation and retry",
        "authority, verified-TLS, and exact-header binding prevents "
        "Microsandbox from substituting a real OAuth credential onto an "
        "attacker-controlled destination",
        "destination and header-placement isolation, not complete credential "
        "non-exportability",
        "allowed-authority response reflection and path-specific substitution "
        "is explicitly deferred",
        "`--disable-credential-isolation` instead live-mounts the provider's "
        "host credential file read-write",
        "The untrusted guest can read and modify the real host credential",
        "Direct-projection and brokered launches use different sandbox "
        "identities",
    ):
        assert phrase in prose, phrase

    assert (
        "Codex and Claude use separate persistent sandboxes. When an API key"
        not in prose
    )


def test_codex_run_help_and_manual_cover_preflight_rotation_and_retry():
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
        "By default, built-in Codex never mounts or copies the host's real",
        "Sign in on the host with",
        "asks host Codex app-server to refresh when needed",
        "New OAuth sandboxes use",
        "Reused sandboxes in either mode use",
        "future connections",
        "existing connection keeps its prior snapshot",
        "new LibreSBX Codex invocation and retry",
        "does not provide complete credential non-exportability",
        "Authorization Bearer header",
        "disable\\-credential\\-isolation",
        "explicit temporary fallback",
        "untrusted guest can read and modify the real host credential",
    ):
        assert phrase in manual_prose, phrase
    assert "msb create \\--secret\\-exact\\-header" in manual
    assert "msb create \\--secret" in manual
    assert "msb modify \\--secret" in manual
    assert "codex login" in manual


def test_public_docs_cover_isolated_and_live_mount_claude_credentials():
    root = Path(__file__).parents[1]
    readme = " ".join((root / "README.md").read_text().split())
    manual = " ".join((root / "sbx.1").read_text().split())
    run_help = " ".join(compatibility_help_text("run").split())

    for phrase in (
        "Normal built-in Claude subscription OAuth",
        "keeps the host's real `~/.claude/.credentials.json` out of the guest",
        "maps `CLAUDE_CODE_OAUTH_TOKEN` only for the `Authorization: Bearer` "
        "header at `api.anthropic.com`",
        "without refreshing or logging in",
        "The built-in Claude fallback still receives the filtered "
        "account-metadata snapshot",
        "merges only the validated `theme` value",
        "read/write/refresh authority",
        "surviving guest processes retain that authority for the sandbox mount "
        "lifetime until the sandbox is stopped or removed",
        "`OPENAI_API_KEY` does not gate Claude",
        "Standalone custom `FROM` templates with either of those names are "
        "supported",
        "Other custom `FROM` images use the fixed destinations "
        "`/root/.codex/auth.json` and `/root/.claude/.credentials.json`",
    ):
        assert phrase in readme, phrase

    for phrase in (
        "Normal built-in Claude subscription OAuth",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "api.anthropic.com",
        "without refreshing or logging in",
        "The built-in Claude fallback still receives the filtered "
        "account-metadata snapshot",
        "no other host setting is projected",
        "surviving guest processes retain that authority for the sandbox mount "
        "lifetime until the sandbox is stopped or removed",
        "ANTHROPIC_API_KEY",
        "Standalone custom FROM templates with those names are supported",
        "/root/.codex/auth.json",
        "/root/.claude/.credentials.json",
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
    assert "--template NAME" in readme
    assert "template NAME" in readme
    assert '.BI "\\-t, \\--template " "SELECTOR"' in manual
    assert '.BI template " SELECTOR"' in manual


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
    shared_contract = (
        "do not use filename extensions",
        "XDG_CONFIG_HOME",
        "~/.config/libresbx/templates",
        "COPY",
        "RUN",
        "ENV",
        "ENTRYPOINT",
        "template dev",
        "--template dev --dry-run",
        "default",
    )
    for phrase in shared_contract:
        assert phrase.casefold() in readme.casefold()

    assert "--template SELECTOR" in HELP_TEXT
    assert HELP_TEXT.count("man sbx") == 1

    manual = (root / "sbx.1").read_text()
    assert "~/.config/libresbx/templates/" in manual
    assert "COPY ~/projects/shared/settings.json /workspace/settings.json" in manual
    assert "Relative sources are resolved" not in manual
    assert "sbx \\--template dev \\--dry\\-run" in manual
    assert "\\--verbose" in manual
    assert readme.count("XDG_CONFIG_HOME") == 1
    assert manual.count("XDG_CONFIG_HOME") == 1


def test_readme_uses_plain_user_paths_and_separates_configuration_from_templates():
    readme = (Path(__file__).parents[1] / "README.md").read_text()

    assert "`libresbx` is also installed as a convenience alias" in readme
    assert re.search(r"\bSBX\b", readme) is None
    assert "~/.config/libresbx/config" in readme
    assert "uses `$XDG_CONFIG_HOME` as its configuration home" in readme
    assert "${XDG_CONFIG_HOME:-$HOME/.config}" not in readme
    assert ".libresbx" not in readme
    assert "UTF-8" not in readme
    assert readme.index("## Configuration") < readme.index("## Templates")
    configuration = readme.split("## Configuration", 1)[1].split("## Templates", 1)[0]
    assert "templates/" not in configuration
    assert "encoded-project" not in configuration


def test_include_contract_is_documented_on_both_public_surfaces():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    manual = (root / "sbx.1").read_text()

    for document in (readme, manual):
        assert "INCLUDE fragment-name" in document
        assert "at most one" in document or "may appear once" in document
        assert "~/.config/libresbx/templates/" in document
        assert "COPY" in document and "RUN" in document and "ENV" in document
        assert "FROM" in document and "ENTRYPOINT" in document
        assert "parse time" in document or "parsing" in document
        assert "relative to surrounding" in document
        assert "semantic digest" in document
        assert "comments" in document


def test_readme_contains_the_complete_template_reference():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    readme_prose = " ".join(readme.split())
    full_contract = (
        "Dockerfile-like",
        "case-sensitive",
        "FROM",
        "COPY",
        "RUN",
        "ENV",
        "ENTRYPOINT",
        "sbx --template dev /bin/sh",
        "built-in `claude`/`codex` templates",
        "default image",
        "trusted configuration",
        "do not expand shell commands or variables",
        "not refreshed when LibreSBX reconnects",
        "Everything after `RUN` is passed to `/bin/sh -c`",
        "One `NAME=value` assignment per `ENV` line",
        "source must be an absolute host path or begin with `~/`",
        "template directory contains templates only",
    )
    for phrase in full_contract:
        assert phrase.casefold() in readme_prose.casefold()

    template_section = readme.split("## Templates", 1)[-1]
    unsupported_claims = (
        "CMD instruction",
        "profile inheritance",
        "PROFILE_ENV",
        "trust database",
    )
    for claim in unsupported_claims:
        assert claim not in template_section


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
    assert re.search(r"sbx codex[^\n]*\nsbx -t codex /bin/bash", quick_start)
    assert re.search(r"sbx codex[^\n]*\n\s*sbx -t codex /bin/bash", help_text)
    assert "make these options sticky for this project" in readme
    assert "exits without starting a sandbox" in " ".join(readme.split())
    assert "most recently created one" in " ".join(readme.split())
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


def test_external_genie_example_does_not_enter_production_source():
    package = Path(__file__).parents[1] / "src" / "libresbx"

    for source in package.glob("*.py"):
        assert "genie" not in source.read_text().casefold(), source
