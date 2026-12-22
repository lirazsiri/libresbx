"""CLI argument parsing and help/usage output."""

import json
import shlex
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
from pathlib import Path

import pytest

from conftest import run_sandbox
from libresbx import cli
from libresbx.cli import (
    _configured_refresh,
    _requested_session_command,
    main,
    parse_args,
)
from libresbx.config import ConfigDocument, ConfigStore
from libresbx.environment_templates import ResolvedTemplate, builtin_template
from libresbx.errors import InfrastructureFailure
from libresbx.git_return import (
    WorkspaceMode,
    plan_workspace as real_plan_workspace,
)
from libresbx.host_agents import HostAgentDependencies, fallback_compatibility
from libresbx.microsandbox_backend import (
    DockerInitSource,
    DockerLabelOutcome,
    MicrosandboxDependencies,
    ResolvedMicrosandboxImage,
)
from libresbx.models import CommandOutcome
from libresbx.sessions import ReconciliationResult, SandboxRecord


def _microsandbox(home):
    binary = Path(home) / ".local" / "bin" / "msb"
    binary.parent.mkdir(parents=True, exist_ok=True)
    Path(home).chmod(0o700)
    (Path(home) / ".local").chmod(0o700)
    binary.write_text("fixture")
    binary.chmod(0o755)
    return binary


def _microsandbox_dependencies(run):
    def supported_run(argv, **kwargs):
        if tuple(argv)[1:] == ("--version",):
            return subprocess.CompletedProcess(argv, 0, "microsandbox 0.6.8\n", "")
        if tuple(argv)[1:3] == ("image", "pull"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if tuple(argv)[1:3] == ("image", "inspect"):
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(
                    {
                        "reference": tuple(argv)[3],
                        "digest": "sha256:" + "d" * 64,
                        "config": {"labels": {}},
                    }
                ),
                "",
            )
        return run(argv, **kwargs)

    return MicrosandboxDependencies(run=supported_run)


def _preview_live_policy(monkeypatch):
    """Keep unrelated CLI execution tests independent of the real-msb mask gate."""

    monkeypatch.setattr(
        "libresbx.cli.plan_workspace",
        lambda cwd, **kwargs: replace(
            real_plan_workspace(cwd, preview=True),
            masks=(),
            live_mask_error=None,
        ),
    )


def _named_template(xdg, name, contents=""):
    path = Path(xdg) / "libresbx" / "templates" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return path


def _store(project, home, xdg=None):
    return ConfigStore(
        str(project),
        home=str(home),
        xdg_config_home=None if xdg is None else str(xdg),
    )


def _write_project_config(project, home, xdg, contents):
    store = _store(project, home, xdg)
    path = Path(store.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return path


def _write_global_config(home, xdg, contents):
    store = _store(Path.cwd(), home, xdg)
    path = Path(store.global_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return path


@pytest.mark.parametrize(
    ("requested", "resolved", "template_selector", "agent", "expected"),
    (
        (
            ("codex",),
            ("codex", "--dangerously-bypass-approvals-and-sandbox"),
            None,
            "codex",
            ("codex",),
        ),
        (
            ("run", "codex", "resume"),
            (
                "codex",
                "--dangerously-bypass-approvals-and-sandbox",
                "resume",
            ),
            None,
            "codex",
            ("codex", "resume"),
        ),
        ((), ("codex", "--internal"), "codex", "codex", ("codex",)),
        ((), ("/bin/bash",), None, None, ("/bin/bash",)),
    ),
)
def test_requested_session_command_hides_template_expansion(
    requested, resolved, template_selector, agent, expected
):
    assert _requested_session_command(
        requested,
        resolved,
        template_selector=template_selector,
        agent=agent,
    ) == expected


def _default_template(project, home, xdg, contents="", *, project_level=False):
    store = _store(project, home, xdg)
    path = Path(store.project_template_path if project_level else store.global_template_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return path


class TestUsage:
    def test_no_args_shows_usage(self, sandbox_bin):
        r = run_sandbox([])
        assert r.returncode == 1
        assert r.stdout.startswith(
            "Usage: sbx [OPTIONS] [DIRECTORY] [COMMAND [ARG...]]"
        )
        assert "libresbx [OPTIONS]" not in r.stdout
        assert "cd path/to/project" in r.stdout
        assert "sbx codex    # or: sbx claude" in r.stdout
        assert "Run 'sbx --help' for more options." in r.stdout

    def test_help_flag(self, sandbox_bin):
        r = run_sandbox(["--help"])
        assert r.returncode == 0
        assert r.stdout.startswith(
            "Usage: sbx [OPTIONS] [DIRECTORY] [COMMAND [ARG...]]"
        )
        assert "libresbx [OPTIONS]" not in r.stdout
        assert "Run options:" in r.stdout
        assert "Examples" in r.stdout
        assert "--template SELECTOR" in r.stdout
        assert "--docker[=MODE] / --no-docker" in r.stdout
        assert "Bare --docker means on" in r.stdout
        assert "--docker=auto|on|off selects" in r.stdout
        assert "--no-docker means off" in r.stdout
        assert "--autostop" in r.stdout
        assert "--keepalive" in r.stdout
        assert "--detachable" in r.stdout
        assert "detach with Ctrl-P Ctrl-Q" in r.stdout
        assert "sessions  List detachable terminal sessions" in r.stdout
        assert "attach    Attach to a detachable terminal session" in r.stdout
        assert "--disable-git-isolation" in r.stdout
        assert (
            "  --disable-credential-isolation    "
            "Live-mount Codex/Claude credentials\n"
            in r.stdout
        )
        assert "Other actions:" not in r.stdout
        assert "  -h, --help                        Show this help" in r.stdout
        assert "\n\nExamples:\n" in r.stdout
        assert "Commands:" in r.stdout
        assert "the run command is implicit" in r.stdout
        assert r.stdout.count("man sbx") == 1
        assert (
            "  sbx -t codex /bin/bash          Run a shell in the Codex template\n"
            in r.stdout
        )
        assert r.stdout.endswith(
            "Lifecycle: CLI > project config > global config > default "
            "keepalive; global file is libresbx/config under absolute "
            "$XDG_CONFIG_HOME, otherwise $HOME/.config.\n"
        )
        assert len(r.stdout.splitlines()) <= 53
        option_lines = [
            line
            for line in r.stdout.splitlines()
            if line.startswith("  -") and "  " in line[2:]
        ]
        assert all(line[34:36] == "  " and not line[36].isspace() for line in option_lines)

    def test_help_command_matches_help_flag(self, sandbox_bin):
        assert run_sandbox(["help"]).stdout == run_sandbox(["--help"]).stdout

    def test_help_short_flag(self, sandbox_bin):
        r = run_sandbox(["-h"])
        assert r.returncode == 0
        assert "Run options:" in r.stdout

    def test_run_help_explains_codex_credential_preflight(self, sandbox_bin):
        r = run_sandbox(["help", "run"])
        prose = " ".join(r.stdout.split())

        assert r.returncode == 0
        assert (
            "For OAuth-backed Codex, sign in on the host with 'codex login'"
            in prose
        )
        assert "Before each OAuth-backed Codex invocation" in prose
        assert "asks host codex app-server to refresh when needed" in prose
        assert "New OAuth sandboxes use" in prose
        assert "'msb create --secret-exact-header'" in prose
        assert "API-key sandboxes use" in prose
        assert "'msb create --secret'" in prose
        assert "Reused sandboxes in both modes use 'msb modify --secret'" in prose
        assert "future connections" in prose
        assert "existing connection keeps its prior snapshot" in prose
        assert "new LibreSBX Codex invocation and retry" in prose

    def test_detachable_session_help_states_terminal_contract(self, sandbox_bin):
        sessions = " ".join(
            run_sandbox(["help", "sessions"]).stdout.split()
        )
        attach = " ".join(run_sandbox(["help", "attach"]).stdout.split())
        run = " ".join(run_sandbox(["help", "run"]).stdout.split())
        exec_help = " ".join(
            run_sandbox(["help", "exec"]).stdout.split()
        )
        stop = " ".join(run_sandbox(["help", "stop"]).stdout.split())
        rm = " ".join(run_sandbox(["help", "rm"]).stdout.split())

        assert "sbx sessions [OPTIONS] [SELECTOR]" in sessions
        assert (
            "Several independent sessions may be live in one sandbox"
            in sessions
        )
        assert "sbx attach [SELECTOR[:SESSION]]" in attach
        assert "SELECTOR:SESSION" in attach
        assert ":SESSION" in attach
        assert (
            "prefer the only sandbox launched from the current directory"
            in attach
        )
        assert "then the only global sandbox" in attach
        assert "Ctrl-P Ctrl-Q" in attach
        assert "live PTY and resize/redraw events" in attach
        assert "do not provide historical scrollback" in attach
        assert "guest dtach directly, not tmux or screen" in attach
        assert "--detachable" in run and "Ctrl-P Ctrl-Q" in run
        assert "--detachable" in exec_help and "Ctrl-P Ctrl-Q" in exec_help
        assert "refuses a sandbox with a live detachable session" in stop
        assert "terminate live detachable sessions" in rm

    def test_unknown_flag(self, sandbox_bin):
        r = run_sandbox(["--bogus"])
        assert r.returncode == 1
        assert "Unknown option" in r.stdout or "Unknown option" in r.stderr

    @pytest.mark.parametrize("option", ["-n", "--no-git-isolation"])
    def test_ambiguous_or_removed_git_short_flag_is_rejected(
        self, sandbox_bin, option
    ):
        r = run_sandbox([option, "true"])
        assert r.returncode == 1
        assert f"Unknown option: {option}" in (r.stdout + r.stderr)

    def test_net_flag_is_not_part_of_the_interface(self, sandbox_bin):
        r = run_sandbox(["--net", "true"])
        assert r.returncode == 1
        assert "Unknown option: --net" in r.stdout or "Unknown option: --net" in r.stderr

    def test_kvm_options_preserve_exact_command(self):
        options, command = parse_args(
            [
                "--no-net",
                "--cpus=4",
                "--memory",
                "2g",
                "-v",
                "--env",
                "MODE=test",
                "command",
                "argument with spaces",
            ]
        )

        assert options.net is False
        assert options.cpus == "4"
        assert options.memory == "2g"
        assert options.verbose is True
        assert options.environment == (("MODE", "test"),)
        assert command == ("command", "argument with spaces")

    def test_codex_credential_isolation_opt_out_is_invocation_only(self):
        options, command = parse_args(
            ["--disable-credential-isolation", "codex"]
        )

        assert options.disable_credential_isolation is True
        assert command == ("codex",)

    def test_unambiguous_short_options_match_long_options(self):
        options, command = parse_args(
            [
                "-b",
                "/writable",
                "-r",
                "/readonly",
                "-c",
                "3",
                "-m",
                "4G",
                "-a",
                "-k",
                "-g",
                "hardened",
                "-e",
                "MODE=test",
                "-t",
                "codex",
                "-s",
                "-d",
                "-v",
                "true",
            ]
        )

        assert options.binds == ("/writable",)
        assert options.ro_binds == ("/readonly",)
        assert options.cpus == "3"
        assert options.memory == "4G"
        assert options.autostop is False
        assert options.git_seed_mode == "hardened"
        assert options.environment == (("MODE", "test"),)
        assert options.template == "codex"
        assert options.save is True
        assert options.dry_run is False
        assert options.detachable is True
        assert options.verbose is True
        assert command == ("true",)

    def test_d_short_option_is_detachable_and_dry_run_is_long_only(self):
        short, short_command = parse_args(["-d", "true"])
        dry_run, dry_command = parse_args(["--dry-run", "true"])

        assert short.detachable is True
        assert short.dry_run is False
        assert short_command == ("true",)
        assert dry_run.detachable is False
        assert dry_run.dry_run is True
        assert dry_command == ("true",)

    def test_template_accepts_separate_and_equals_forms(self):
        separate, command = parse_args(
            ["--template", "dev environment", "command"]
        )
        equals, _ = parse_args(["--template=ci environment", "command"])

        assert separate.template == "dev environment"
        assert equals.template == "ci environment"
        assert command == ("command",)

    def test_git_seed_mode_accepts_separate_and_equals_forms(self):
        fast, command = parse_args(["--git-seed-mode", "fast", "command"])
        hardened, _ = parse_args(["--git-seed-mode=hardened", "command"])

        assert fast.git_seed_mode == "fast"
        assert hardened.git_seed_mode == "hardened"
        assert command == ("command",)

        with pytest.raises(InfrastructureFailure, match="'fast' or 'hardened'"):
            parse_args(["--git-seed-mode=quick", "command"])

    def test_tls_bypass_accepts_repeated_normalized_hosts(self):
        options, command = parse_args(
            [
                "--tls-bypass",
                "API.Example.com.",
                "--tls-bypass=*.internal.example",
                "--tls-bypass",
                "api.example.com",
                "command",
            ]
        )

        assert options.tls_bypass == ("api.example.com", "*.internal.example")
        assert command == ("command",)

        for value in ("", "*", "a.*.example", "https://api.example.com"):
            with pytest.raises(InfrastructureFailure, match="--tls-bypass"):
                parse_args(["--tls-bypass", value, "command"])
        with pytest.raises(InfrastructureFailure, match="requires a HOST"):
            parse_args(["--tls-bypass"])

    def test_autostop_and_keepalive_toggle_one_lifecycle_option(self):
        default, _ = parse_args(["true"])
        autostop, command = parse_args(["--keepalive", "--autostop", "true"])
        keepalive, _ = parse_args(["--autostop", "--keepalive", "true"])

        assert default.autostop is None
        assert autostop.autostop is True
        assert keepalive.autostop is False
        assert command == ("true",)
        with pytest.raises(InfrastructureFailure, match="Unknown option"):
            parse_args(["--no-autostop", "true"])

    def test_refresh_and_no_refresh_are_explicit_inverse_options(self):
        default, _ = parse_args(["true"])
        refresh, command = parse_args(["--refresh", "true"])
        preserve, _ = parse_args(["--no-refresh", "true"])

        assert default.refresh is None
        assert refresh.refresh is True
        assert preserve.refresh is False
        assert command == ("true",)
        with pytest.raises(InfrastructureFailure, match="cannot be used together"):
            parse_args(["--refresh", "--no-refresh", "true"])
        with pytest.raises(InfrastructureFailure, match="cannot be used together"):
            parse_args(["--no-refresh", "--refresh", "true"])

    def test_explicit_new_refresh_is_rejected_but_no_refresh_is_allowed(self):
        options, command = parse_args(["--new", "--no-refresh", "true"])

        assert options.new is True
        assert options.refresh is False
        assert command == ("true",)
        with pytest.raises(InfrastructureFailure, match="cannot be used together"):
            parse_args(["--new", "--refresh", "true"])

    def test_new_refresh_rejection_never_reaches_provider(
        self, tmp_path, monkeypatch, capsys
    ):
        calls = []
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--new", "--refresh", "true"],
            environment={"HOME": str(tmp_path / "home")},
            microsandbox_dependencies=MicrosandboxDependencies(
                run=lambda *_args, **_kwargs: calls.append("provider")
            ),
        )

        assert result == 1
        assert calls == []
        assert "cannot be used together" in capsys.readouterr().out

    def test_name_and_new_options_are_mutually_exclusive(self):
        options, command = parse_args(["--new", "codex"])
        assert options.new is True
        assert command == ("codex",)

        with pytest.raises(InfrastructureFailure, match="cannot be used together"):
            parse_args(["--name", "7486", "--new", "codex"])

    def test_force_requires_name_and_marks_named_selection_authoritative(self):
        options, command = parse_args(["--force", "--name", "7486", "codex"])

        assert options.force is True
        assert options.name == "7486"
        assert command == ("codex",)

        with pytest.raises(InfrastructureFailure, match="requires --name"):
            parse_args(["--force", "codex"])

    @pytest.mark.parametrize(
        "selector",
        [
            "",
            " leading",
            "trailing ",
            "line\rbreak",
            "line\nbreak",
            "nul\x00byte",
            "vertical\vtab",
        ],
    )
    def test_template_rejects_non_round_trippable_selector_in_both_forms(
        self, selector
    ):
        message = "requires a SELECTOR" if not selector else "round-trippable"
        for arguments in (
            [f"--template={selector}", "command"],
            ["--template", selector, "command"],
        ):
            with pytest.raises(InfrastructureFailure, match=message):
                parse_args(arguments)

    def test_template_without_separated_value_is_rejected(self):
        with pytest.raises(InfrastructureFailure, match="requires a SELECTOR"):
            parse_args(["--template"])

    def test_disable_git_isolation_is_invocation_only_and_cannot_be_saved(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--disable-git-isolation", "--save"],
            environment={"HOME": str(tmp_path)},
        )

        assert result == 1
        assert "invocation-only" in capsys.readouterr().err
        assert not (tmp_path / ".config" / "libresbx" / "config").exists()

    def test_disable_credential_isolation_cannot_be_saved(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--disable-credential-isolation", "--save"],
            environment={"HOME": str(tmp_path)},
        )

        assert result == 1
        assert "--disable-credential-isolation is invocation-only" in (
            capsys.readouterr().err
        )
        assert not (tmp_path / ".config" / "libresbx" / "config").exists()

    @pytest.mark.parametrize("arguments", [["--new", "--save"], ["--name", "7486", "--save"]])
    def test_sandbox_selection_options_cannot_be_saved(
        self, tmp_path, monkeypatch, capsys, arguments
    ):
        monkeypatch.chdir(tmp_path)

        result = main(arguments, environment={"HOME": str(tmp_path)})

        assert result == 1
        assert "invocation-only" in capsys.readouterr().err
        assert not (tmp_path / ".config" / "libresbx" / "config").exists()

    def test_kvm_dry_run_is_provider_free_and_redacts_environment(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "--env", "TOKEN=secret", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "# create-if-missing\n" in captured.out
        assert "# execute\n" in captured.out
        assert "--no-net" not in captured.out
        assert "TOKEN=<redacted>" in captured.out
        assert "secret" not in captured.out

    def test_kvm_is_default_backend(self, tmp_path, monkeypatch, capsys):
        binary = tmp_path / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "# create-if-missing\n" in captured.out
        assert "# execute\n" in captured.out

    @pytest.mark.parametrize("verbose", [False, True])
    @pytest.mark.parametrize("interactive", [False, True])
    def test_kvm_run_shows_startup_progress_without_requiring_verbose_mode(
        self, tmp_path, monkeypatch, capsys, verbose, interactive
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys.stderr, "isatty", lambda: interactive)

        def run(argv, **kwargs):
            argv = tuple(argv)
            if argv[1] == "list":
                return subprocess.CompletedProcess(argv, 0, "[]", "")
            if argv[1] == "exec" and "chown" not in argv:
                print("command output")
            return subprocess.CompletedProcess(argv, 0, "", "")

        arguments = (["-v"] if verbose else []) + ["true"]
        result = main(
            arguments,
            environment={"HOME": str(home)},
            microsandbox_dependencies=_microsandbox_dependencies(run),
        )
        captured = capsys.readouterr()

        assert result == 0
        assert captured.out == "command output\n"
        assert not (tmp_path / ".mcp.json").exists()
        assert not (tmp_path / ".codex").exists()
        assert not (tmp_path / ".git").exists()
        assert "# Preparing Microsandbox image" in captured.err
        assert "is ready." in captured.err
        assert "# Creating persistent Microsandbox" in captured.err
        assert "# Executing command in Microsandbox" in captured.err
        assert "# Microsandbox ID: sbx-" in captured.err
        if verbose:
            assert "# Created persistent Microsandbox" in captured.err
            assert "\n\n# Created persistent Microsandbox" in captured.err
            assert all(
                not line or line.startswith("# ") for line in captured.err.splitlines()
            )
        else:
            assert "# Created persistent Microsandbox" not in captured.err

    def test_opencode_cli_preferences_follow_explicit_xdg_config_home(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        xdg = tmp_path / "config-root"
        preferences = xdg / "opencode" / "cli.json"
        preferences.parent.mkdir(parents=True)
        preferences.write_text('{"session":{"thinking":"show"}}')
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "opencode"],
            environment={
                "HOME": str(home), "XDG_CONFIG_HOME": str(xdg),
                "OPENROUTER_API_KEY": "fixture-provider-key",
            },
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda *_args: None,
                ),
            ),
        )
        rendered = capsys.readouterr().out
        assert result == 0
        assert str(preferences) in rendered
        assert "/home/agent/.config/opencode/cli.json" in rendered
        assert "fixture-provider-key" not in rendered

    def test_codex_api_key_reaches_only_msb_create_secret_environment(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)
        _preview_live_policy(monkeypatch)
        sentinel = "synthetic-api-key-sentinel"
        calls = []

        def run(argv, **kwargs):
            argv = tuple(argv)
            calls.append((argv, kwargs))
            if argv[1] == "--version":
                return subprocess.CompletedProcess(
                    argv, 0, "msb 0.6.8\n", ""
                )
            if argv[1:3] == ("image", "pull"):
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[1:3] == ("image", "inspect"):
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "reference": argv[3],
                            "digest": "sha256:" + "d" * 64,
                            "config": {"labels": {}},
                        }
                    ),
                    "",
                )
            if argv[1] == "list":
                return subprocess.CompletedProcess(argv, 0, "[]", "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        result = main(
            ["codex"],
            environment={
                "HOME": str(home),
                "OPENAI_API_KEY": sentinel,
            },
            microsandbox_dependencies=MicrosandboxDependencies(
                run=run,
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",which=lambda *_args: None),
            ),
        )

        assert result == 0
        assert {"--version", "list", "create", "exec"} <= {
            argv[1] for argv, _options in calls
        }
        create_calls = [call for call in calls if call[0][1] == "create"]
        assert len(create_calls) == 1
        assert create_calls[0][1]["env"]["OPENAI_API_KEY"] == sentinel
        for argv, options in calls:
            if argv[1] != "create":
                assert "OPENAI_API_KEY" not in options["env"]
            assert sentinel not in argv
        assert sentinel not in capsys.readouterr().out

    def test_named_reuse_does_not_apply_invocation_api_key(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)
        workspace_mode = real_plan_workspace(
            str(tmp_path), preview=True
        ).mode.value
        _preview_live_policy(monkeypatch)
        sentinel = "synthetic-api-key-sentinel"
        template = builtin_template("codex")
        assert template is not None
        fallback_run = template.agent_fallback_run
        assert fallback_run is not None
        assert template.image is not None
        kind, mode, fingerprint = fallback_compatibility(
            "codex",
            recipe=fallback_run.command,
            image=template.image,
        )
        labels = {
            "sbx.managed": "true",
            "sbx.identity": "1" * 64,
            "sbx.cwd": "/workspace",
            "sbx.host-cwd": str(tmp_path),
            "sbx.workspace-mode": workspace_mode,
            "sbx.codex-boundary-schema": "1",
            "sbx.codex-auth-mode": "api-key",
            "sbx.codex-account-id": "none",
            "sbx.agent-compatibility-version": "1",
            "sbx.agent-kind": kind,
            "sbx.agent-mode": mode,
            "sbx.agent-payload": fingerprint,
            "sbx.docker-schema": "1",
            "sbx.root-size": "20G",
            "sbx.docker-request": "auto",
            "sbx.docker-effective": "off",
            "sbx.docker-size": "50G",
            "sbx.docker-init": "none",
            "sbx.docker-init-source": "none",
            "sbx.image-manifest": "sha256:" + "d" * 64,
            "sbx.docker-oci-label": "absent",
        }
        calls = []

        def run(argv, **kwargs):
            argv = tuple(argv)
            calls.append((argv, kwargs))
            if argv[1] == "--version":
                return subprocess.CompletedProcess(
                    argv, 0, "msb 0.6.8\n", ""
                )
            if argv[1:3] == ("image", "pull"):
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[1:3] == ("image", "inspect"):
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "reference": argv[3],
                            "digest": "sha256:" + "d" * 64,
                            "config": {"labels": {}},
                        }
                    ),
                    "",
                )
            if argv[1] == "list":
                return subprocess.CompletedProcess(
                    argv, 0, '[{"name": "selected"}]', ""
                )
            if argv[1] == "inspect":
                return subprocess.CompletedProcess(
                    argv,
                    0,
                    json.dumps(
                        {
                            "status": "Stopped",
                            "config": {"labels": labels},
                        }
                    ),
                    "",
                )
            return subprocess.CompletedProcess(argv, 0, "", "")

        result = main(
            ["--name", "selected", "codex"],
            environment={
                "HOME": str(home),
                "OPENAI_API_KEY": sentinel,
            },
            microsandbox_dependencies=MicrosandboxDependencies(
                run=run,
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",which=lambda *_args: None),
            ),
        )

        assert result == 0
        assert {"--version", "list", "inspect", "start", "exec"} <= {
            argv[1] for argv, _options in calls
        }
        assert all(argv[1] not in {"create", "modify"} for argv, _options in calls)
        operations = [argv[1] for argv, _options in calls]
        assert operations.index("start") < operations.index("exec")
        for argv, options in calls:
            assert "OPENAI_API_KEY" not in options["env"]
            assert sentinel not in " ".join(argv)
        captured = capsys.readouterr()
        assert sentinel not in captured.out
        assert sentinel not in captured.err

    def test_non_git_warning_is_concise_flushed_and_precedes_execution(
        self, tmp_path, monkeypatch
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)
        warning = (
            "# Warning: This is a live-mounted host directory; "
            "the sandbox can modify it.\n"
        )

        class RecordingStderr:
            def __init__(self):
                self.text = ""
                self.flushes = []

            def write(self, text):
                self.text += text
                return len(text)

            def flush(self):
                self.flushes.append(self.text)

            def isatty(self):
                return False

        stderr = RecordingStderr()
        monkeypatch.setattr(sys, "stderr", stderr)

        def run(argv, **kwargs):
            argv = tuple(argv)
            if argv[1] == "list":
                return subprocess.CompletedProcess(argv, 0, "[]", "")
            if argv[1] == "exec" and "chown" not in argv:
                assert warning in stderr.text
                assert any(text.endswith(warning) for text in stderr.flushes)
                print("# workload started", file=sys.stderr)
            return subprocess.CompletedProcess(argv, 0, "", "")

        result = main(
            ["true"],
            environment={"HOME": str(home)},
            microsandbox_dependencies=_microsandbox_dependencies(run),
        )

        assert result == 0
        assert stderr.text.index(warning) < stderr.text.index("# workload started\n")
        assert "\n\n# Microsandbox ID: sbx-" in stderr.text
        assert stderr.text.splitlines()[-1].startswith("# Microsandbox ID: sbx-")
        assert stderr.text.count(warning) == 1

    def test_named_template_entrypoint_appends_args_and_redacts_environment(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        template = _named_template(
            tmp_path / "xdg",
            "tooling",
            'ENTRYPOINT ["codex", "exec", '
            '"--dangerously-bypass-hook-trust", "--json"]\n'
            'ENV HOOK_TOKEN=profile-literal\n',
        )
        monkeypatch.chdir(project)

        result = main(
            [
                "--cpus",
                "2",
                "--memory",
                "2G",
                "--dry-run",
                "tooling",
                "--model",
                "gpt-5",
                "prompt with spaces",
            ],
            environment={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            },
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"# resolved-file {template}" in rendered
        assert "HOOK_TOKEN=<redacted>" in rendered
        assert "profile-literal" not in rendered
        execute = rendered.split("# execute\n", 1)[1]
        assert "--dangerously-bypass-approvals-and-sandbox" not in execute
        assert "--dangerously-bypass-hook-trust" in execute
        assert "--model gpt-5 'prompt with spaces'" in execute

    def test_named_agent_template_entrypoint_is_a_transparent_override(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        template = _named_template(
            tmp_path / "xdg",
            "codex",
            'ENTRYPOINT ["codex", "--dangerously-bypass-hook-trust"]\n',
        )
        monkeypatch.chdir(project)

        result = main(
            [
                "--dry-run",
                "codex",
                "--yolo",
                "--model",
                "gpt-5",
            ],
            environment={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            },
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"# resolved-file {template}" in rendered
        execute = rendered.split("# execute\n", 1)[1]
        assert "--dangerously-bypass-hook-trust" in execute
        assert "--yolo" in execute
        assert "--model gpt-5" in execute

    @pytest.mark.parametrize(
        ("agent", "supplied", "injected"),
        (
            (
                "codex",
                "--yolo",
                "--dangerously-bypass-approvals-and-sandbox",
            ),
            (
                "codex",
                "--dangerously-bypass-approvals-and-sandbox",
                "--dangerously-bypass-approvals-and-sandbox",
            ),
            (
                "claude",
                "--dangerously-skip-permissions",
                "--dangerously-skip-permissions",
            ),
        ),
    )
    def test_builtin_agent_permissive_flags_are_not_duplicated(
        self, tmp_path, monkeypatch, capsys, agent, supplied, injected
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", agent, supplied, "--model", "test"],
            environment={"HOME": str(home)},
        ) == 0
        execute = capsys.readouterr().out.split("# execute\n", 1)[1]

        if supplied == "--yolo":
            assert supplied not in execute
        assert execute.count(injected) == 1
        assert "--model test" in execute

    @pytest.mark.parametrize("arguments, expected", [
        (("--model", "openrouter/openrouter/free"), "opencode --standalone --auto --model openrouter/openrouter/free"),
        (("run", "-m", "openrouter/openrouter/free", "hello"), "opencode --standalone run --auto -m openrouter/openrouter/free hello"),
        (("run", "--auto", "hello"), "opencode --standalone run --auto hello"),
    ])
    def test_opencode_permission_flags_follow_subcommand_grammar(
        self, tmp_path, monkeypatch, capsys, arguments, expected
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)
        assert main(
            ["--dry-run", "opencode", *arguments],
            environment={"HOME": str(home), "OPENROUTER_API_KEY": "fixture-key"},
        ) == 0
        execute = capsys.readouterr().out.split("# execute\n", 1)[1]
        assert expected in execute
        assert execute.count("--auto") == 1
        assert "fixture-key" not in execute

    def test_custom_codex_entrypoint_does_not_duplicate_yolo(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        _named_template(
            xdg,
            "codex",
            'ENTRYPOINT ["codex", "--dangerously-bypass-hook-trust", "--yolo"]\n',
        )
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", "codex", "--yolo", "resume"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        ) == 0
        execute = capsys.readouterr().out.split("# execute\n", 1)[1]

        assert execute.count("--yolo") == 1
        assert "--dangerously-bypass-hook-trust" in execute
        assert execute.rstrip().endswith(" resume")

    def test_custom_codex_command_replaces_builtin_command(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        _named_template(
            xdg,
            "codex",
            'CMD ["codex", "--dangerously-bypass-hook-trust", "--yolo"]\n',
        )
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", "codex", "--yolo", "--model", "gpt-5"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        ) == 0
        execute = capsys.readouterr().out.split("# execute\n", 1)[1]

        assert shlex.split(execute)[-5:] == [
            "codex",
            "--dangerously-bypass-hook-trust",
            "--yolo",
            "--model",
            "gpt-5",
        ]

    def test_template_environment_precedence_reaches_kvm_exec(
        self, tmp_path, monkeypatch
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        _preview_live_policy(monkeypatch)
        template = _named_template(
            tmp_path / "xdg",
            "tooling",
            'ENTRYPOINT ["echo", "fixed"]\n'
            'ENV ORDER=template\n'
            'ENV TEMPLATE_ONLY=yes\n',
        )
        _write_project_config(
            project, home, tmp_path / "xdg", "env ORDER=project\n"
        )
        calls = []

        def run(argv, **kwargs):
            argv = tuple(argv)
            calls.append(argv)
            stdout = "[]" if argv[1] == "list" else ""
            return subprocess.CompletedProcess(argv, 0, stdout, "")

        monkeypatch.chdir(project)
        result = main(
            [
                "--env",
                "ORDER=cli",
                "tooling",
                "user",
            ],
            environment={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            },
            microsandbox_dependencies=_microsandbox_dependencies(run),
        )

        assert result == 0
        workload = calls[-1]
        assert "ORDER=cli" in workload
        assert "TEMPLATE_ONLY=yes" in workload
        assert "ORDER=template" not in workload
        assert "ORDER=project" not in workload
        assert workload[-3:] == ("echo", "fixed", "user")

    def test_missing_run_command_fails_before_backend_acquisition(
        self, tmp_path, monkeypatch, capsys
    ):
        calls = []
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            "libresbx.cli.discover_microsandbox",
            lambda **kwargs: calls.append(kwargs) or "/usr/bin/msb",
        )

        missing = main(["run"], environment={"HOME": str(tmp_path)})
        captured = capsys.readouterr()

        assert missing == 1
        assert calls == []
        assert "'run' requires a command" in captured.err

    def test_named_agent_overlay_without_from_uses_fallback_then_custom_runs(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        _named_template(
            xdg,
            "codex",
            "RUN echo custom-overlay\nENV OVERLAY=enabled\n",
        )
        monkeypatch.chdir(tmp_path)
        discoveries = []

        result = main(
            ["--dry-run", "codex"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda *args: discoveries.append(args) or None
                )
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert discoveries == [("codex", None)]
        assert "docker/sandbox-templates:codex" in rendered
        assert "OVERLAY=<redacted>" in rendered
        assert rendered.index(
            "npm install --global @openai/codex@latest"
        ) < rendered.index("echo custom-overlay")

    @pytest.mark.parametrize(
        ("agent", "guest_target"),
        [
            ("codex", "/opt/libresbx/host-tools/codex/bin/codex"),
            ("claude", "/opt/libresbx/host-tools/claude/claude"),
        ],
    )
    @pytest.mark.parametrize("explicit_template", [False, True])
    def test_named_agent_overlay_without_from_mounts_host_and_keeps_custom_runs(
        self,
        tmp_path,
        monkeypatch,
        capsys,
        agent,
        guest_target,
        explicit_template,
    ):
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        _named_template(
            xdg,
            agent,
            f'RUN echo custom-{agent}\nENTRYPOINT ["{agent}", "--custom"]\n',
        )
        command = tmp_path / "host-bin" / agent
        command.parent.mkdir()
        header = bytearray(64)
        header[:7] = b"\x7fELF\x02\x01\x01"
        header[18:20] = (62).to_bytes(2, "little")
        command.write_bytes(header)
        command.chmod(0o755)
        version = f"{agent} 1.2.3\n".encode()
        monkeypatch.chdir(tmp_path)
        invocation = (
            ["--template", agent, agent]
            if explicit_template
            else [agent]
        )

        result = main(
            ["--dry-run", *invocation, "prompt"],
            environment={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg),
                "PATH": str(command.parent),
            },
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda _name, _path: str(command),
                    bounded_run=lambda argv, **kwargs: subprocess.CompletedProcess(
                        argv, 0, version, b""
                    ),
                )
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"{command}:{guest_target}:ro" in rendered
        assert f"RUN 'echo custom-{agent}'" in rendered
        assert "npm install --global" not in rendered
        execute = rendered.split("# execute\n", 1)[1]
        expected = (
            [agent, "prompt"]
            if explicit_template
            else [agent, "--custom", "prompt"]
        )
        assert shlex.split(execute)[-len(expected) :] == expected

    def test_named_agent_template_with_from_remains_standalone(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        _named_template(
            xdg,
            "codex",
            'FROM node:22-bookworm\nENTRYPOINT ["codex", "--custom"]\n',
        )
        discoveries = []
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "codex"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda *args: discoveries.append(args) or None
                )
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert discoveries == []
        assert "node:22-bookworm" in rendered
        assert "/opt/libresbx/host-tools" not in rendered
        assert "npm install --global" not in rendered

    @pytest.mark.parametrize(
        ("agent", "guest_target"),
        [
            ("codex", "/opt/libresbx/host-tools/codex/bin/codex"),
            ("claude", "/opt/libresbx/host-tools/claude/claude"),
        ],
    )
    @pytest.mark.parametrize("explicit_template", [False, True])
    def test_builtin_dry_run_prefers_injected_local_agent(
        self,
        tmp_path,
        monkeypatch,
        capsys,
        agent,
        guest_target,
        explicit_template,
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        command = tmp_path / "host-bin" / agent
        command.parent.mkdir()
        header = bytearray(64)
        header[:7] = b"\x7fELF\x02\x01\x01"
        header[18:20] = (62).to_bytes(2, "little")
        command.write_bytes(header)
        command.chmod(0o755)
        version = f"{agent}-cli 1.2.3\n".encode()
        host_calls = []

        def host_run(argv, **kwargs):
            host_calls.append((tuple(argv), kwargs))
            return subprocess.CompletedProcess(argv, 0, version, b"")

        monkeypatch.chdir(tmp_path)
        invocation = (
            ["--dry-run", "--template", agent, agent]
            if explicit_template
            else ["--dry-run", agent]
        )
        result = main(
            [*invocation, "", "two words", "--option-like"],
            environment={"HOME": str(home), "PATH": str(command.parent)},
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda _name, _path: str(command),
                    bounded_run=host_run,
                )
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert len(host_calls) == 1
        assert f"{command}:{guest_target}:ro" in rendered
        assert f'{agent}=exec {guest_target} "$@"' in rendered
        assert "npm install --global" not in rendered
        execute = rendered.split("# execute\n", 1)[1]
        assert guest_target not in execute
        injected = {
            "codex": ["--dangerously-bypass-approvals-and-sandbox"],
            "claude": [
                "--dangerously-skip-permissions",
                "--settings",
                '{"skipDangerousModePermissionPrompt":true}',
            ],
        }
        expected = (
            [agent, "", "two words", "--option-like"]
            if explicit_template
            else [agent, *injected[agent], "", "two words", "--option-like"]
        )
        assert shlex.split(execute)[-len(expected) :] == expected

    @pytest.mark.parametrize(
        ("agent", "recipe"),
        [
            ("codex", "npm install --global @openai/codex@latest"),
            (
                "claude",
                "npm install --global @anthropic-ai/claude-code@latest",
            ),
        ],
    )
    def test_builtin_dry_run_uses_network_fallback_when_injected_lookup_is_missing(
        self, tmp_path, monkeypatch, capsys, agent, recipe
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", agent],
            environment={"HOME": str(home), "PATH": "/missing"},
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda _name, _path: None
                )
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert recipe in rendered
        assert "/opt/libresbx/host-tools" not in rendered

    @pytest.mark.parametrize(
        ("agent", "relative_memory", "guest_memory"),
        [
            ("codex", ".codex/AGENTS.md", "/home/agent/.codex/AGENTS.md"),
            ("claude", ".claude/CLAUDE.md", "/home/agent/.claude/CLAUDE.md"),
        ],
    )
    def test_builtin_dry_run_copies_global_agent_memory(
        self,
        tmp_path,
        monkeypatch,
        capsys,
        agent,
        relative_memory,
        guest_memory,
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        memory = home / relative_memory
        memory.parent.mkdir(parents=True, exist_ok=True)
        memory.write_text("# global memory\n")
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", agent],
            environment={"HOME": str(home), "PATH": "/missing"},
            microsandbox_dependencies=MicrosandboxDependencies(
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda _name, _path: None
                )
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"COPY {memory} {guest_memory}" in rendered
        assert f"--copy-file {memory}:{guest_memory}" not in rendered

    @pytest.mark.parametrize("agent", ["codex", "claude"])
    @pytest.mark.parametrize(
        ("workspace_kind", "arguments", "expected_mode"),
        [
            ("git", (), "isolated-git"),
            ("git", ("--disable-git-isolation",), "live-git"),
            ("directory", (), "live-non-git"),
        ],
    )
    def test_builtin_inherits_git_identity_for_every_workspace_mode(
        self,
        tmp_path,
        monkeypatch,
        capsys,
        agent,
        workspace_kind,
        arguments,
        expected_mode,
    ):
        project = tmp_path / "project"
        project.mkdir()
        if workspace_kind == "git":
            subprocess.run(("git", "-C", str(project), "init", "-q"), check=True)
            (project / "tracked").write_text("seed\n")
            subprocess.run(
                ("git", "-C", str(project), "add", "tracked"), check=True
            )
            subprocess.run(
                (
                    "git",
                    "-C",
                    str(project),
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "commit",
                    "-qm",
                    "seed",
                ),
                check=True,
            )
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(project)
        git_calls = []

        def git_run(argv, **kwargs):
            argv = tuple(argv)
            git_calls.append((argv, kwargs))
            values = {
                "user.name": "Host Person\nafter-control",
                "user.email": "host-person@example.invalid",
            }
            return subprocess.CompletedProcess(
                argv, 0, values[argv[-1]] + "\0", ""
            )

        result = main(
            [*arguments, "--dry-run", agent],
            environment={"HOME": str(home), "PATH": "/missing"},
            microsandbox_dependencies=MicrosandboxDependencies(
                git_run=git_run,
                host_agents=HostAgentDependencies(
                    system=lambda: "Linux", machine=lambda: "x86_64",
                    which=lambda _name, _path: None
                ),
            ),
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"# mode {expected_mode}" in rendered
        assert [call[0][-1] for call in git_calls] == [
            "user.name",
            "user.email",
        ]
        assert all(call[0][1:3] == ("-C", str(project)) for call in git_calls)
        assert rendered.count("# configure-host-git-identity-after-create") == 2
        assert "Host Person" not in rendered
        assert "after-control" not in rendered
        assert "host-person@example.invalid" not in rendered

    def test_named_claude_template_retains_agent_behavior(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        credentials = home / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text(
            '{"claudeAiOauth":{"accessToken":"fixture-oauth-token",'
            '"expiresAt":9999999999999,"refreshToken":"refresh-sentinel"}}'
        )
        (home / ".claude.json").write_text(
            '{"hasCompletedOnboarding":true,'
            '"oauthAccount":{"accountUuid":"account-secret-uuid",'
            '"organizationUuid":"org-secret-uuid"}}'
        )
        template = _named_template(
            tmp_path / "xdg",
            "claude",
            'ENTRYPOINT ["claude", "--dangerously-skip-permissions", '
            '"--model", "opus"]\n',
        )
        monkeypatch.chdir(project)

        result = main(
            [
                "--cpus",
                "2",
                "--memory",
                "2G",
                "--dry-run",
                "claude",
                "--resume",
                "session with spaces",
            ],
            environment={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            },
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert "docker/sandbox-templates:claude-code" in rendered
        assert str(credentials) not in rendered
        assert "--secret-exact-header" in rendered
        assert (
            "CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;"
            "header=Authorization;scheme=Bearer"
        ) in rendered
        assert "--secret CLAUDE_CODE_OAUTH_TOKEN" not in rendered
        assert "fixture-oauth-token" not in rendered
        execute = rendered.split("# execute\n", 1)[1]
        assert execute.count("--dangerously-skip-permissions") == 1
        assert "claude --dangerously-skip-permissions --model opus" in execute
        assert "--resume 'session with spaces'" in execute

    def test_absolute_run_path_escapes_reserved_token(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)
        command = "/absolute/path/to/run"

        assert main(
            ["--dry-run", command, "argument"], environment={"HOME": str(home)}
        ) == 0
        output = capsys.readouterr().out

        assert output.rstrip().endswith(f"{command} argument")

    def test_directory_operand_opens_preferred_available_shell(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", str(project)],
            environment={"HOME": str(home), "SHELL": "/opt/bin/fish"},
        ) == 0
        rendered = capsys.readouterr().out
        execute = rendered.split("# execute\n", 1)[1]

        assert f"--workdir /sandboxed/{project.name}" in execute
        assert "libresbx-shell" in execute
        assert "/opt/bin/fish /bin/bash /bin/sh" in execute

    def test_directory_operand_uses_associated_template_entrypoint(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        template = _default_template(
            project,
            home,
            xdg,
            'ENTRYPOINT ["project-tool", "--interactive"]\n',
            project_level=True,
        )
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", str(project)],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        ) == 0
        rendered = capsys.readouterr().out
        execute = rendered.split("# execute\n", 1)[1]

        assert f"# resolved-file {template}" in rendered
        assert execute.rstrip().endswith("project-tool --interactive")
        assert "libresbx-shell" not in execute

    def test_directory_operand_precedes_executable_and_arguments(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", "project", "python3", "script.py", "--verbose"],
            environment={"HOME": str(home)},
        ) == 0
        rendered = capsys.readouterr().out
        execute = rendered.split("# execute\n", 1)[1]

        assert f"--workdir /sandboxed/{project.name}" in execute
        assert execute.rstrip().endswith("python3 script.py --verbose")

    def test_directory_operand_precedes_named_template_and_arguments(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        template = _named_template(
            xdg,
            "tooling",
            'ENTRYPOINT ["project-tool", "--interactive"]\n',
        )
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", "project", "tooling", "--session", "one"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        ) == 0
        rendered = capsys.readouterr().out
        execute = rendered.split("# execute\n", 1)[1]

        assert f"# resolved-file {template}" in rendered
        assert f"--workdir /sandboxed/{project.name}" in execute
        assert execute.rstrip().endswith(
            "project-tool --interactive --session one"
        )

    @pytest.mark.parametrize(
        ("stdin_tty", "stdout_tty", "mode"),
        (
            (True, False, "--tty"),
            (False, True, "--stream"),
        ),
    )
    def test_kvm_terminal_mode_follows_stdin_at_cli_boundary(
        self,
        tmp_path,
        monkeypatch,
        capsys,
        stdin_tty,
        stdout_tty,
        mode,
    ):
        _microsandbox(tmp_path)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys.stdin, "isatty", lambda: stdin_tty)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout_tty)

        result = main(
            ["--cpus", "2", "--memory", "2G", "--dry-run", "codex"],
            environment={"HOME": str(tmp_path)},
        )
        execute = capsys.readouterr().out.split("# execute\n", 1)[1]

        assert result == 0
        assert f" exec --quiet {mode} " in execute
        assert ("--stream" if mode == "--tty" else "--tty") not in execute

    def test_kvm_no_net_overrides_microsandbox_default(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--no-net", "--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "--no-net" in captured.out

    def test_kvm_no_net_config_overrides_default(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / "home" / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        _write_project_config(
            tmp_path,
            tmp_path / "home",
            tmp_path / "home" / ".config",
            "no-net\n",
        )
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path / "home")},
        )
        captured = capsys.readouterr()

        assert result == 0
        assert "--no-net" in captured.out

    def test_project_local_dot_libresbx_does_not_configure_sandbox(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / "home" / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        (tmp_path / ".libresbx").write_text("no-net\ntemplate malicious\n")
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "echo", "hello"],
            environment={"HOME": str(tmp_path / "home")},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert "--no-net" not in rendered
        assert "malicious" not in rendered

    def test_save_records_kvm_resources_without_backend_directive(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)

        result = main(
            [
                "--cpus",
                "3",
                "--memory",
                "2G",
                "--env",
                "MODE=test",
                "--save",
            ],
            environment={"HOME": str(tmp_path / "home")},
        )

        assert result == 0
        config = Path(
            ConfigStore(
                str(tmp_path), home=str(tmp_path / "home")
            ).path
        )
        assert config.read_text() == (
            "cpus 3\nmemory 2G\nenv MODE=test\n"
        )

    def test_autostop_save_writes_only_project_config(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        home = tmp_path / "home"
        store = ConfigStore(str(tmp_path), home=str(home))
        global_path = Path(store.global_path)
        global_path.parent.mkdir(parents=True)
        global_path.write_text("# global\n")

        assert main(["--autostop", "--save"], environment={"HOME": str(home)}) == 0
        assert global_path.read_text() == "# global\n"
        assert Path(store.path).read_text() == "autostop\n"

    def test_git_seed_mode_can_be_saved(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        home = tmp_path / "home"
        store = ConfigStore(str(tmp_path), home=str(home))

        assert main(
            ["--git-seed-mode", "hardened", "--save"],
            environment={"HOME": str(home)},
        ) == 0
        assert Path(store.path).read_text() == "git-seed-mode hardened\n"

    def test_keepalive_save_writes_project_override(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        home = tmp_path / "home"
        store = ConfigStore(str(tmp_path), home=str(home))
        Path(store.global_path).parent.mkdir(parents=True)
        Path(store.global_path).write_text("autostop\n")

        assert main(
            ["--keepalive", "--save"],
            environment={"HOME": str(home)},
        ) == 0
        assert Path(store.path).read_text() == "keepalive\n"
        assert store.load().autostop is False

    def test_refresh_save_replaces_its_inverse(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        home = tmp_path / "home"
        store = ConfigStore(str(tmp_path), home=str(home))
        path = Path(store.path)
        path.parent.mkdir(parents=True)
        path.write_text("# retained\nrefresh\n")

        assert main(
            ["--no-refresh", "--save"], environment={"HOME": str(home)}
        ) == 0
        assert path.read_text() == "# retained\nno-refresh\n"
        assert store.load().refresh is False

        assert main(
            ["--refresh", "--save"], environment={"HOME": str(home)}
        ) == 0
        assert path.read_text() == "# retained\nrefresh\n"
        assert store.load().refresh is True

    def test_refresh_configuration_precedence_and_default(self, tmp_path):
        home = tmp_path / "home"
        store = ConfigStore(str(tmp_path), home=str(home))
        global_path = Path(store.global_path)
        project_path = Path(store.path)
        global_path.parent.mkdir(parents=True)
        project_path.parent.mkdir(parents=True)

        assert _configured_refresh(parse_args(["true"])[0], ConfigDocument()) is False
        global_path.write_text("refresh\n")
        assert store.load().refresh is True
        project_path.write_text("no-refresh\n")
        configured = store.load()
        assert configured.refresh is False
        assert _configured_refresh(
            parse_args(["--refresh", "true"])[0], configured
        ) is True

        global_path.write_text("no-refresh\n")
        project_path.write_text("refresh\n")
        configured = store.load()
        assert configured.refresh is True
        assert _configured_refresh(
            parse_args(["--no-refresh", "true"])[0], configured
        ) is False

    @pytest.mark.parametrize(
        "contents",
        ("refresh\nno-refresh\n", "no-refresh\nrefresh\n", "refresh\nrefresh\n"),
    )
    def test_config_rejects_duplicate_refresh_directives(self, tmp_path, contents):
        store = ConfigStore(str(tmp_path), home=str(tmp_path / "home"))
        path = Path(store.path)
        path.parent.mkdir(parents=True)
        path.write_text(contents)

        with pytest.raises(InfrastructureFailure, match="mutually exclusive"):
            store.load()

    @pytest.mark.parametrize(
        ("requested_mode", "selected_mode", "changed_preparation"),
        (
            (WorkspaceMode.LIVE_GIT, WorkspaceMode.ISOLATED_GIT, False),
            (WorkspaceMode.ISOLATED_GIT, WorkspaceMode.LIVE_GIT, False),
            (WorkspaceMode.LIVE_GIT, WorkspaceMode.ISOLATED_GIT, True),
            (WorkspaceMode.ISOLATED_GIT, WorkspaceMode.LIVE_GIT, True),
        ),
        ids=(
            "live-to-isolated-unchanged",
            "isolated-to-live-unchanged",
            "live-to-isolated-changed",
            "isolated-to-live-changed",
        ),
    )
    def test_named_selection_uses_selected_workspace_policy_for_plan_and_hooks(
        self,
        tmp_path,
        monkeypatch,
        requested_mode,
        selected_mode,
        changed_preparation,
    ):
        project = tmp_path / "project"
        project.mkdir()
        subprocess.run(("git", "init", "-q", str(project)), check=True)
        isolated = real_plan_workspace(str(project), preview=True)
        live = real_plan_workspace(
            str(project), no_git_isolation=True, preview=True
        )
        policies = {
            WorkspaceMode.ISOLATED_GIT: isolated,
            WorkspaceMode.LIVE_GIT: live,
        }
        requested_policy = policies[requested_mode]
        captured = {"replacement": [], "hooks": [], "sessions": []}

        monkeypatch.setattr(
            cli,
            "plan_workspace",
            lambda *_args, **_kwargs: requested_policy,
        )
        monkeypatch.setattr(
            cli,
            "discover_microsandbox",
            lambda **_kwargs: "/usr/bin/msb",
        )
        monkeypatch.setattr(
            cli,
            "resolve_microsandbox_image",
            lambda image, **_kwargs: ResolvedMicrosandboxImage(
                image,
                "sha256:" + "d" * 64,
                DockerLabelOutcome.ENABLED,
            ),
        )

        real_select = cli.select_microsandbox_plan

        def select(plan, **kwargs):
            stored = replace(plan, identity="a" * 64)
            labels = {
                "sbx.managed": "true",
                "sbx.identity": "a" * 64,
                "sbx.host-cwd": plan.host_cwd,
                "sbx.cwd": plan.cwd,
                "sbx.workspace-mode": selected_mode.value,
                "sbx.reuse-schema": "1",
                "sbx.force-reuse-identity": plan.force_reuse_identity,
                "sbx.preparation-revision": (
                    "b" * 64
                    if changed_preparation
                    else plan.preparation_revision
                ),
                **dict(stored.docker_identity_labels()),
            }

            def run(argv, **_options):
                if argv[1] == "list":
                    document = [{"name": "sbx-selected"}]
                elif argv[1] == "inspect":
                    document = {
                        "status": "Running",
                        "active_config": {"labels": labels},
                    }
                else:
                    raise AssertionError(argv)
                return subprocess.CompletedProcess(
                    argv, 0, json.dumps(document), ""
                )

            kwargs["dependencies"] = MicrosandboxDependencies(run=run)
            return real_select(plan, **kwargs)

        monkeypatch.setattr(cli, "select_microsandbox_plan", select)

        def refresh(*_args, **_kwargs):
            pytest.fail("named selection must not replace its selected sandbox")

        monkeypatch.setattr(cli, "replace_microsandbox_for_refresh", refresh)

        def hooks(_plan, policy, *_args, **_kwargs):
            captured["hooks"].append(policy)
            return None

        monkeypatch.setattr(cli, "_isolated_workspace_hooks", hooks)
        monkeypatch.setattr(
            cli,
            "coordinate_managed_workload",
            lambda _name, *, workload, **_kwargs: (
                workload(None),
                ReconciliationResult(()),
            ),
        )

        class FakeSession:
            notices = ()

            def __init__(self, plan, **_kwargs):
                self.plan = plan
                captured["sessions"].append(plan)

            def execute(self):
                return CommandOutcome(exit_code=0)

            def synchronize_after_workload(self):
                return None

            def close(self):
                return None

        monkeypatch.setattr(cli, "MicrosandboxSession", FakeSession)
        options, _command = parse_args(
            ["--name", "sbx-selected", "--force", "--refresh", "true"]
        )

        result = cli._run_microsandbox(
            str(project),
            ("true",),
            ("true",),
            options,
            ConfigDocument(),
            None,
            None,
            None,
            None,
            {
                "HOME": str(tmp_path / "home"),
                "XDG_STATE_HOME": str(tmp_path / "state"),
            },
            MicrosandboxDependencies(),
            store=ConfigStore(str(project), home=str(tmp_path / "home")),
        )

        assert result == 0
        assert [policy.mode for policy in captured["hooks"]] == [selected_mode]
        assert captured["replacement"] == []
        assert len(captured["sessions"]) == 1
        session_plan = captured["sessions"][0]
        assert session_plan.workspace_policy is not None
        assert session_plan.workspace_policy.mode is selected_mode
        assert session_plan.docker_capable is True
        assert session_plan.init is None
        assert session_plan.init_source is DockerInitSource.NONE
        assert session_plan.image_manifest_digest == "sha256:" + "d" * 64
        assert session_plan.selected_preparation_revision == (
            "b" * 64 if changed_preparation else session_plan.preparation_revision
        )

    def test_unchanged_refresh_reuses_with_current_environment_and_entrypoint(
        self, tmp_path, monkeypatch
    ):
        captured = []
        policy = real_plan_workspace(str(tmp_path), preview=True)
        template = ResolvedTemplate(
            str(tmp_path / "template"),
            None,
            (),
            "a" * 64,
            environment=(("MODE", "current"),),
            entrypoint=("current-entrypoint",),
        )
        monkeypatch.setattr(
            cli, "plan_workspace", lambda *_args, **_kwargs: policy
        )
        monkeypatch.setattr(
            cli,
            "discover_microsandbox",
            lambda **_kwargs: "/usr/bin/msb",
        )
        monkeypatch.setattr(
            cli,
            "resolve_microsandbox_image",
            lambda image, **_kwargs: ResolvedMicrosandboxImage(
                image,
                "sha256:" + "d" * 64,
                DockerLabelOutcome.ABSENT,
            ),
        )

        def select(plan, **_kwargs):
            return (
                replace(
                    plan,
                    sandbox_name="sbx-selected",
                    selected_preparation_revision=plan.preparation_revision,
                ),
                True,
            )

        monkeypatch.setattr(cli, "select_microsandbox_plan", select)
        monkeypatch.setattr(
            cli,
            "replace_microsandbox_for_refresh",
            lambda *_args, **_kwargs: pytest.fail(
                "unchanged refresh must not remove the selected sandbox"
            ),
        )
        monkeypatch.setattr(
            cli,
            "_isolated_workspace_hooks",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            cli,
            "coordinate_managed_workload",
            lambda _name, *, workload, **_kwargs: (
                workload(None),
                ReconciliationResult(()),
            ),
        )

        class FakeSession:
            notices = ()

            def __init__(self, plan, **_kwargs):
                self.plan = plan
                captured.append(plan)

            def execute(self):
                return CommandOutcome(exit_code=0)

            def synchronize_after_workload(self):
                return None

            def close(self):
                return None

        monkeypatch.setattr(cli, "MicrosandboxSession", FakeSession)
        options, _command = parse_args(["--refresh", "current-entrypoint"])

        result = cli._run_microsandbox(
            str(tmp_path),
            ("current-entrypoint",),
            ("current-entrypoint",),
            options,
            ConfigDocument(),
            "dev",
            template,
            None,
            None,
            {
                "HOME": str(tmp_path / "home"),
                "XDG_STATE_HOME": str(tmp_path / "state"),
            },
            MicrosandboxDependencies(),
            store=ConfigStore(str(tmp_path), home=str(tmp_path / "home")),
        )

        assert result == 0
        assert len(captured) == 1
        assert captured[0].command == ("current-entrypoint",)
        assert captured[0].environment == (("MODE", "current"),)

    def test_bare_selector_reconnect_reconstructs_custom_template_command(
        self, tmp_path, monkeypatch
    ):
        """A bare `sbx <fragment>` reconnect must relaunch with the same CMD
        an explicit `sbx codex` would have used, custom overlay included.

        Regression: reconnecting to an existing sandbox by selector fragment
        alone (no template/agent re-specified on the command line) left
        `plan.command` empty, since the CLI never learns what to relaunch
        until the selector is resolved against live sandboxes mid-flight.
        `exec_argv` then omits `-- <command>` entirely, so the guest falls
        back to the image's own baked-in default CMD, silently dropping any
        custom CMD/ENTRYPOINT override (e.g. a hook-trust bypass flag)
        declared in the user's own template.
        """
        home = tmp_path / "home"
        project = tmp_path / "project"
        project.mkdir(parents=True)
        _named_template(
            home / ".config",
            "codex",
            'CMD ["codex", "--dangerously-bypass-hook-trust"]\n',
        )
        store = _store(project, home)
        policy = real_plan_workspace(str(project), preview=True)
        captured = []

        monkeypatch.setattr(
            cli, "plan_workspace", lambda *_args, **_kwargs: policy
        )
        monkeypatch.setattr(
            cli, "discover_microsandbox", lambda **_kwargs: "/usr/bin/msb"
        )
        monkeypatch.setattr(
            cli,
            "resolve_microsandbox_image",
            lambda image, **_kwargs: ResolvedMicrosandboxImage(
                image, "sha256:" + "d" * 64, DockerLabelOutcome.ABSENT
            ),
        )
        monkeypatch.setattr(
            cli,
            "session_sandbox_inventory",
            lambda **_kwargs: (
                SandboxRecord(
                    "sbx-project-dbd164655e4b", launch_directory=str(project)
                ),
            ),
        )
        monkeypatch.setattr(
            cli,
            "recorded_agent_kind",
            lambda name, **_kwargs: "codex" if "dbd1" in name else None,
        )
        monkeypatch.setattr(
            cli,
            "select_microsandbox_plan",
            lambda plan, **_kwargs: (
                replace(plan, sandbox_name="sbx-project-dbd164655e4b"),
                True,
            ),
        )
        monkeypatch.setattr(
            cli, "_isolated_workspace_hooks", lambda *_args, **_kwargs: None
        )
        monkeypatch.setattr(
            cli,
            "coordinate_managed_workload",
            lambda _name, *, workload, **_kwargs: (
                workload(None),
                ReconciliationResult(()),
            ),
        )

        class FakeSession:
            notices = ()

            def __init__(self, plan, **_kwargs):
                captured.append(plan)

            def execute(self):
                return CommandOutcome(exit_code=0)

            def synchronize_after_workload(self):
                return None

            def close(self):
                return None

        monkeypatch.setattr(cli, "MicrosandboxSession", FakeSession)
        options, _command = parse_args(["dbd1"])

        result = cli._run_microsandbox(
            str(project),
            ("dbd1",),
            ("dbd1",),
            options,
            ConfigDocument(),
            None,
            None,
            None,
            None,
            {
                "HOME": str(home),
                "PATH": "",
                "XDG_STATE_HOME": str(tmp_path / "state"),
            },
            MicrosandboxDependencies(),
            store=store,
        )

        assert result == 0
        assert len(captured) == 1
        assert captured[0].command == (
            "codex",
            "--dangerously-bypass-hook-trust",
        )

    @pytest.mark.parametrize(
        ("records", "expected_selector", "expected_existing"),
        (
            ((), None, False),
            (("sbx-project-existing",), "sbx-project-existing", True),
        ),
        ids=("no-associated-sandbox-creates", "one-associated-sandbox-reuses"),
    )
    def test_directory_run_selects_only_associated_sandbox_before_reuse_filtering(
        self,
        tmp_path,
        monkeypatch,
        records,
        expected_selector,
        expected_existing,
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        policy = real_plan_workspace(str(project), preview=True)
        captured = {}

        monkeypatch.setattr(
            cli, "plan_workspace", lambda *_args, **_kwargs: policy
        )
        monkeypatch.setattr(
            cli, "discover_microsandbox", lambda **_kwargs: "/usr/bin/msb"
        )
        monkeypatch.setattr(
            cli,
            "resolve_microsandbox_image",
            lambda image, **_kwargs: ResolvedMicrosandboxImage(
                image, "sha256:" + "d" * 64, DockerLabelOutcome.ABSENT
            ),
        )
        monkeypatch.setattr(
            cli,
            "session_sandbox_inventory",
            lambda **_kwargs: tuple(
                SandboxRecord(name, launch_directory=str(project))
                for name in records
            ),
        )

        def select(plan, **kwargs):
            captured["selector"] = kwargs["selector"]
            captured["reuse_pre_git_live_workspace"] = kwargs[
                "reuse_pre_git_live_workspace"
            ]
            captured["reuse_selected_configuration"] = kwargs[
                "reuse_selected_configuration"
            ]
            if kwargs["selector"] is None:
                return plan, False
            return replace(plan, sandbox_name=kwargs["selector"]), True

        monkeypatch.setattr(cli, "select_microsandbox_plan", select)
        monkeypatch.setattr(
            cli, "_isolated_workspace_hooks", lambda *_args, **_kwargs: None
        )
        monkeypatch.setattr(
            cli,
            "coordinate_managed_workload",
            lambda _name, *, workload, **_kwargs: (
                workload(None),
                ReconciliationResult(()),
            ),
        )

        class FakeSession:
            notices = ()

            def __init__(self, plan, **kwargs):
                captured["plan"] = plan
                captured["existing"] = kwargs["existing"]

            def execute(self):
                return CommandOutcome(exit_code=0)

            def synchronize_after_workload(self):
                return None

            def close(self):
                return None

        monkeypatch.setattr(cli, "MicrosandboxSession", FakeSession)
        options, _command = parse_args(["/bin/true"])

        result = cli._run_microsandbox(
            str(project),
            ("/bin/true",),
            ("/bin/true",),
            options,
            ConfigDocument(),
            None,
            None,
            None,
            None,
            {
                "HOME": str(home),
                "XDG_STATE_HOME": str(tmp_path / "state"),
            },
            MicrosandboxDependencies(),
            store=ConfigStore(str(project), home=str(home)),
            directory_selector=True,
        )

        assert result == 0
        assert captured["selector"] == expected_selector
        assert captured["reuse_pre_git_live_workspace"] is False
        assert captured["reuse_selected_configuration"] is expected_existing
        assert captured["existing"] is expected_existing
        assert captured["plan"].command == ("/bin/true",)

    def test_directory_run_rejects_multiple_associated_sandboxes(
        self, tmp_path, monkeypatch
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        policy = real_plan_workspace(str(project), preview=True)

        monkeypatch.setattr(
            cli, "plan_workspace", lambda *_args, **_kwargs: policy
        )
        monkeypatch.setattr(
            cli, "discover_microsandbox", lambda **_kwargs: "/usr/bin/msb"
        )
        monkeypatch.setattr(
            cli,
            "resolve_microsandbox_image",
            lambda image, **_kwargs: ResolvedMicrosandboxImage(
                image, "sha256:" + "d" * 64, DockerLabelOutcome.ABSENT
            ),
        )
        monkeypatch.setattr(
            cli,
            "session_sandbox_inventory",
            lambda **_kwargs: tuple(
                SandboxRecord(name, launch_directory=str(project))
                for name in ("sbx-project-one", "sbx-project-two")
            ),
        )
        monkeypatch.setattr(
            cli,
            "select_microsandbox_plan",
            lambda *_args, **_kwargs: pytest.fail(
                "ambiguous directory must fail before reuse filtering"
            ),
        )
        options, _command = parse_args(["/bin/true"])

        with pytest.raises(InfrastructureFailure, match="ambiguous") as caught:
            cli._run_microsandbox(
                str(project),
                ("/bin/true",),
                ("/bin/true",),
                options,
                ConfigDocument(),
                None,
                None,
                None,
                None,
                {
                    "HOME": str(home),
                    "XDG_STATE_HOME": str(tmp_path / "state"),
                },
                MicrosandboxDependencies(),
                store=ConfigStore(str(project), home=str(home)),
                directory_selector=True,
            )

        assert "sbx-project-one, sbx-project-two" in str(caught.value)

    def test_disabled_git_isolation_reuses_pre_git_directory_sandbox(
        self, tmp_path, monkeypatch
    ):
        project = tmp_path / "project"
        project.mkdir()
        subprocess.run(("git", "init", "-q", str(project)), check=True)
        home = tmp_path / "home"
        policy = real_plan_workspace(
            str(project), no_git_isolation=True, preview=True
        )
        captured = {}

        monkeypatch.setattr(
            cli, "plan_workspace", lambda *_args, **_kwargs: policy
        )
        monkeypatch.setattr(
            cli, "discover_microsandbox", lambda **_kwargs: "/usr/bin/msb"
        )
        monkeypatch.setattr(
            cli,
            "resolve_microsandbox_image",
            lambda image, **_kwargs: ResolvedMicrosandboxImage(
                image, "sha256:" + "d" * 64, DockerLabelOutcome.ABSENT
            ),
        )

        def inventory(**kwargs):
            captured["workspace_modes"] = kwargs["workspace_modes"]
            return (
                SandboxRecord(
                    "sbx-project-before-git",
                    launch_directory=str(project),
                ),
            )

        monkeypatch.setattr(cli, "session_sandbox_inventory", inventory)

        def select(plan, **kwargs):
            captured["selector"] = kwargs["selector"]
            captured["reuse_pre_git_live_workspace"] = kwargs[
                "reuse_pre_git_live_workspace"
            ]
            captured["reuse_selected_configuration"] = kwargs[
                "reuse_selected_configuration"
            ]
            return replace(plan, sandbox_name=kwargs["selector"]), True

        monkeypatch.setattr(cli, "select_microsandbox_plan", select)
        monkeypatch.setattr(
            cli, "_isolated_workspace_hooks", lambda *_args, **_kwargs: None
        )
        monkeypatch.setattr(
            cli,
            "coordinate_managed_workload",
            lambda _name, *, workload, **_kwargs: (
                workload(None),
                ReconciliationResult(()),
            ),
        )

        class FakeSession:
            notices = ()

            def __init__(self, plan, **kwargs):
                captured["existing"] = kwargs["existing"]

            def execute(self):
                return CommandOutcome(exit_code=0)

            def synchronize_after_workload(self):
                return None

            def close(self):
                return None

        monkeypatch.setattr(cli, "MicrosandboxSession", FakeSession)
        options, _command = parse_args(
            ["--disable-git-isolation", "/bin/true"]
        )

        result = cli._run_microsandbox(
            str(project),
            ("/bin/true",),
            ("/bin/true",),
            options,
            ConfigDocument(),
            None,
            None,
            None,
            None,
            {
                "HOME": str(home),
                "XDG_STATE_HOME": str(tmp_path / "state"),
            },
            MicrosandboxDependencies(),
            store=ConfigStore(str(project), home=str(home)),
            directory_selector=True,
        )

        assert result == 0
        assert captured == {
            "workspace_modes": ("live-git", "live-non-git"),
            "selector": "sbx-project-before-git",
            "reuse_pre_git_live_workspace": True,
            "reuse_selected_configuration": True,
            "existing": True,
        }

    def test_kvm_config_resources_apply_without_mounting_config_in_dry_run(
        self, tmp_path, monkeypatch, capsys
    ):
        binary = tmp_path / "home" / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        project = tmp_path / "project"
        project.mkdir()
        writable = tmp_path / "output"
        writable.mkdir()
        config = _write_project_config(
            project,
            tmp_path / "home",
            tmp_path / "home" / ".config",
            f"cpus 3\nmemory 2G\nenv MODE=config\nbind {writable}\n"
        )
        monkeypatch.chdir(project)

        result = main(
            ["--dry-run", "--env", "MODE=cli", "echo", "hello"],
            environment={"HOME": str(tmp_path / "home")},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert "# create-if-missing\n" in rendered
        assert "--cpus 3" in rendered
        assert "--memory 2G" in rendered
        assert f"--mount-dir {writable}:{writable}" in rendered
        assert str(config) not in rendered
        assert "MODE=<redacted>" in rendered
        assert "MODE=config" not in rendered

    def test_autostop_does_not_change_dry_run_identity_or_create_argv(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        binary = home / ".local" / "bin" / "msb"
        binary.parent.mkdir(parents=True)
        binary.write_text("fixture")
        binary.chmod(0o755)
        monkeypatch.chdir(tmp_path)

        assert main(
            ["--dry-run", "echo", "hello"], environment={"HOME": str(home)}
        ) == 0
        without_autostop = capsys.readouterr()
        store = ConfigStore(str(tmp_path), home=str(home))
        Path(store.path).parent.mkdir(parents=True)
        Path(store.path).write_text("autostop\n")

        assert main(
            ["--dry-run", "echo", "hello"], environment={"HOME": str(home)}
        ) == 0
        with_autostop = capsys.readouterr()

        assert with_autostop.out == without_autostop.out
        assert with_autostop.err == without_autostop.err

    def test_template_resolution_uses_injected_home_and_xdg_not_ambient(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        injected_home = tmp_path / "runtime home"
        injected_xdg = tmp_path / "runtime xdg"
        source = injected_home / "tool file"
        source.parent.mkdir(parents=True)
        source.write_text("tool")
        template = _named_template(
            injected_xdg,
            "dev",
            'COPY "~/tool file" "/opt/tool file"\n',
        )
        _microsandbox(injected_home)
        ambient = tmp_path / "ambient"
        ambient.mkdir()
        monkeypatch.setenv("HOME", str(ambient))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(ambient / "xdg"))
        monkeypatch.chdir(project)

        result = main(
            ["--template", "dev", "--dry-run", "echo"],
            environment={
                "HOME": str(injected_home),
                "XDG_CONFIG_HOME": str(injected_xdg),
            },
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert str(template) in rendered
        assert f"COPY '{source}' '/opt/tool file'" in rendered
        assert str(ambient) not in rendered

    def test_template_resolution_never_falls_back_to_ambient_home(
        self, tmp_path, monkeypatch, capsys
    ):
        template = _named_template(tmp_path / "xdg", "dev")
        ambient_home = tmp_path / "ambient-home"
        ambient_home.mkdir()
        monkeypatch.setenv("HOME", str(ambient_home))

        result = main(
            ["--template", str(template), "echo"],
            environment={},
        )

        assert result == 1
        assert "config home must be an absolute path" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "top_level",
        ["explicit", "project", "user"],
    )
    def test_all_top_level_selectors_use_project_first_include_precedence(
        self, tmp_path, monkeypatch, capsys, top_level
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        store = _store(project, home, xdg)
        project_templates = Path(store.project_dir) / "templates"
        project_templates.mkdir(parents=True)
        (project_templates / "common").write_text("RUN project-fragment\n")
        _named_template(xdg, "common", "RUN user-fragment\n")
        if top_level == "explicit":
            template = tmp_path / "explicit-top"
            template.write_text("INCLUDE common\n")
            selector = str(template)
        elif top_level == "project":
            template = project_templates / "project-top"
            template.write_text("INCLUDE common\n")
            selector = "project-top"
        else:
            template = _named_template(xdg, "user-top", "INCLUDE common\n")
            selector = "user-top"
        monkeypatch.chdir(project)

        result = main(
            ["--template", selector, "--dry-run", "echo"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"# resolved-file {template}" in rendered
        assert "RUN project-fragment" in rendered
        assert "RUN user-fragment" not in rendered
        assert f"# prepare-if-needed {project_templates / 'common'}:1" in rendered

    def test_existing_default_template_is_selected_for_literal_kvm_command(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        template = _default_template(
            project,
            home,
            xdg,
            'ENV DEFAULT_TEMPLATE=enabled\n',
        )
        monkeypatch.chdir(project)

        result = main(
            ["--dry-run", "run", "echo", "user-argument"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"# selector {template}" in rendered
        assert str(template) in rendered
        assert "DEFAULT_TEMPLATE=<redacted>" in rendered
        assert rendered.rstrip().endswith("echo user-argument")

    def test_project_template_takes_precedence_over_existing_default(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        _microsandbox(home)
        default = _default_template(project, home, xdg)
        configured = _default_template(project, home, xdg, project_level=True)
        monkeypatch.chdir(project)

        result = main(
            ["--dry-run", "true"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert f"# selector {configured}" in rendered
        assert str(configured) in rendered
        assert str(default) not in rendered

    def test_missing_default_preserves_no_template_kvm_plan(
        self, tmp_path, monkeypatch, capsys
    ):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(project)

        result = main(
            ["--dry-run", "true"],
            environment={
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(tmp_path / "empty-xdg"),
            },
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert "# environment-template" not in rendered

    def test_optional_default_does_not_activate_invalid_xdg_for_no_template_plan(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        _microsandbox(home)
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--dry-run", "true"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": "relative"},
        )

        assert result == 0
        assert "# environment-template" not in capsys.readouterr().out

    def test_no_template_discovery_never_falls_back_to_ambient_home(
        self, tmp_path, monkeypatch, capsys
    ):
        ambient_home = tmp_path / "ambient-home"
        ambient_home.mkdir()
        discovery_calls = []
        process_calls = []
        monkeypatch.setenv("HOME", str(ambient_home))
        monkeypatch.setattr(
            "libresbx.cli.discover_microsandbox",
            lambda **kwargs: discovery_calls.append(kwargs) or "/usr/bin/msb",
        )

        result = main(
            ["true"],
            environment={},
            microsandbox_dependencies=MicrosandboxDependencies(
                run=lambda *args, **kwargs: process_calls.append((args, kwargs))
            ),
        )

        assert result == 1
        assert "config home must be an absolute path" in capsys.readouterr().err
        assert discovery_calls == []
        assert process_calls == []

    def test_cli_template_overrides_project_config(self, tmp_path, monkeypatch, capsys):
        project = tmp_path / "project"
        project.mkdir()
        home = tmp_path / "home"
        xdg = tmp_path / "xdg"
        config_template = _named_template(xdg, "configured")
        cli_template = _named_template(xdg, "selected")
        default_template = _default_template(project, home, xdg)
        _write_project_config(project, home, xdg, "template configured\n")
        _microsandbox(home)
        monkeypatch.chdir(project)

        result = main(
            ["--template=selected", "--dry-run", "echo"],
            environment={"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)},
        )
        rendered = capsys.readouterr().out

        assert result == 0
        assert "# selector selected" in rendered
        assert str(cli_template) in rendered
        assert str(config_template) not in rendered
        assert f"# resolved-file {default_template}\n" not in rendered

    def test_save_persists_only_explicit_cli_template(
        self, tmp_path, monkeypatch, capsys
    ):
        config = _write_project_config(
            tmp_path,
            tmp_path / "home",
            tmp_path / "home" / ".config",
            "# keep\ntemplate configured\n",
        )
        monkeypatch.chdir(tmp_path)

        assert main(["--save"], environment={"HOME": str(tmp_path / "home")}) == 0
        assert config.read_text() == "# keep\ntemplate configured\n"

        assert (
            main(
                ["--template", "selected", "--save"],
                environment={"HOME": str(tmp_path / "home")},
            )
            == 0
        )
        assert config.read_text() == "# keep\ntemplate selected\n"
        capsys.readouterr()

    @pytest.mark.parametrize("option", ["equals", "separate"])
    def test_invalid_template_save_preserves_existing_document_bytes(
        self, tmp_path, monkeypatch, capsys, option
    ):
        config = _write_project_config(
            tmp_path,
            tmp_path / "home",
            tmp_path / "home" / ".config",
            "",
        )
        original = b"# keep exact bytes\r\ncpus 2\r\n"
        config.write_bytes(original)
        selector = "dev\n# digest forged"
        arguments = (
            [f"--template={selector}", "--save"]
            if option == "equals"
            else ["--template", selector, "--save"]
        )
        monkeypatch.chdir(tmp_path)

        result = main(arguments, environment={"HOME": str(tmp_path / "home")})
        captured = capsys.readouterr()

        assert result == 1
        assert "round-trippable" in captured.err
        assert config.read_bytes() == original

    def test_multiline_template_cannot_forge_dry_run_metadata(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)

        result = main(
            ["--template", "dev\n# digest forged", "--dry-run", "true"],
            environment={"HOME": str(tmp_path)},
        )
        captured = capsys.readouterr()

        assert result == 1
        assert captured.out == ""
        assert "# digest forged" not in captured.err

    def test_conflicting_template_fails_before_discovery(
        self, tmp_path, monkeypatch, capsys
    ):
        home = tmp_path / "home"
        project = tmp_path / "project"
        project.mkdir()
        calls = []
        monkeypatch.setattr(
            "libresbx.cli.discover_microsandbox",
            lambda **kwargs: calls.append(kwargs) or "/usr/bin/msb",
        )
        _preview_live_policy(monkeypatch)
        monkeypatch.chdir(project)

        source = tmp_path / "source"
        source.write_text("data")
        conflicting = tmp_path / "conflicting"
        conflicting.write_text(f"COPY {source} /sandboxed/project\n")
        overlap = main(
            ["--template", str(conflicting), "echo"],
            environment={"HOME": str(home)},
        )
        captured = capsys.readouterr()

        assert overlap == 1
        assert "overlaps sandbox path" in captured.err
        assert calls == []


def test_ports_route_stays_local_and_passes_parsed_contract(
    tmp_path, monkeypatch
):
    captured = []
    monkeypatch.setattr(
        cli,
        "discover_microsandbox",
        lambda **kwargs: "/usr/bin/msb",
    )
    monkeypatch.setattr(
        cli,
        "execute_ports_command",
        lambda command, **kwargs: captured.append((command, kwargs)) or 0,
    )

    assert main(
        ["ports", "box", "--publish", "3000:8080/tcp4"],
        environment={"HOME": str(tmp_path)},
    ) == 0

    command, kwargs = captured[0]
    assert command.selector == "box"
    assert command.publish == ("3000:8080/tcp4",)
    assert command.unpublish == ()
    assert kwargs["executable"] == "/usr/bin/msb"
    assert kwargs["dependencies"].resolve_sandbox is not None


def test_ports_root_selector_fails_before_discovery_or_provider(
    tmp_path, monkeypatch, capsys
):
    def unexpected(*args, **kwargs):
        pytest.fail(f"invalid ports selector reached runtime: {args} {kwargs}")

    monkeypatch.setattr(cli, "discover_microsandbox", unexpected)

    assert main(
        ["ports", "/"],
        environment={"HOME": str(tmp_path)},
        microsandbox_dependencies=MicrosandboxDependencies(run=unexpected),
    ) == 1
    assert capsys.readouterr().err == (
        "ports requires one sandbox; '/' is not valid\n"
    )


def test_managed_run_port_reconciliation_is_skipped_when_no_mappings(
    tmp_path, monkeypatch
):
    plan = SimpleNamespace(
        sandbox_name="box",
        identity="a" * 64,
        creation_label="b" * 32,
    )
    owner = object()
    calls = []
    monkeypatch.setattr(cli, "owner_from_plan", lambda **kwargs: owner)
    monkeypatch.setattr(
        cli,
        "has_desired_mappings",
        lambda selected, **kwargs: False,
    )
    monkeypatch.setattr(
        cli,
        "reconcile_owned_ports",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    assert not cli._reconcile_managed_port_forwards(
        plan,
        executable="/usr/bin/msb",
        environment={"HOME": str(tmp_path)},
    )
    assert calls == []


def test_managed_run_restarts_missing_helper_when_desired_mappings_exist(
    tmp_path, monkeypatch
):
    plan = SimpleNamespace(
        sandbox_name="box",
        identity="a" * 64,
        creation_label="b" * 32,
    )
    owner = object()
    calls = []
    monkeypatch.setattr(cli, "owner_from_plan", lambda **kwargs: owner)
    monkeypatch.setattr(cli, "has_desired_mappings", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        cli,
        "reconcile_owned_ports",
        lambda selected, **kwargs: calls.append((selected, kwargs)) or True,
    )

    assert cli._reconcile_managed_port_forwards(
        plan,
        executable="/usr/bin/msb",
        environment={"HOME": str(tmp_path)},
    )
    assert calls[0][0] is owner


def test_nested_virtualization_option():
    options, command = parse_args(["--nested", "sh"])
    assert options.nested_virt is True
    assert command == ("sh",)
    assert parse_args(["sh"])[0].nested_virt is False
