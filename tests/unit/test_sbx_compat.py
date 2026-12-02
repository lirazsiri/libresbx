"""Pure argv contracts for Docker-style compatibility glue."""

import pytest

from libresbx.sbx_compat import (
    CompatibilityError,
    HelpRequest,
    ListOutput,
    ManagedRequest,
    ProviderRequest,
    classify,
    help_text,
    resolve_workspace,
)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["--nested", "run", "--", "sh"], ManagedRequest(("--nested", "run", "--", "sh"))),
        (["echo", "hello"], ManagedRequest(("echo", "hello"))),
        (["claude", "--continue"], ManagedRequest(("claude", "--continue"))),
        (["run", "claude", "--", "--continue"], ManagedRequest(("run", "claude", "--continue"))),
        (["run", "--", "python", "x y"], ManagedRequest(("python", "x y"))),
        (
            ["run", "--cpus", "2", "-m", "4G", "codex", "--", "prompt"],
            ManagedRequest(("--cpus", "2", "--memory", "4G", "run", "codex", "prompt")),
        ),
        (["run", "custom", "./legacy"], ManagedRequest(("run", "custom", "./legacy"))),
    ],
)
def test_managed_normalization(argv, expected):
    assert classify(argv) == expected


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ([], None),
        (["--autostop"], True),
        (["-k"], False),
        (["-a", "-k"], False),
        (["-k", "-a"], True),
    ],
)
def test_exec_lifecycle_options(options, expected):
    request = classify(["exec", *options, "box", "--", "true"])
    assert isinstance(request, ProviderRequest)
    assert request.autostop is expected
    assert request.argv == ("exec", "--no-tty", "box", "--", "true")


@pytest.mark.parametrize(
    "option",
    ["-a", "-b", "-c", "-d", "-e", "-g", "-k", "-m", "-r", "-s", "-t", "-v"],
)
def test_unambiguous_short_global_options_route_to_managed_parser(option):
    assert classify([option, "value"]) == ManagedRequest((option, "value"))


def test_run_short_cpu_alias_is_normalized():
    assert classify(["run", "-c", "2", "codex"]) == ManagedRequest(
        ("--cpus", "2", "run", "codex")
    )


@pytest.mark.parametrize("token", ["project", "README.md", "prompt"])
def test_bare_relative_agent_arguments_never_become_workspaces(token):
    assert classify(["run", "codex", token]) == ManagedRequest(("run", "codex", token))


@pytest.mark.parametrize("agent", ["claude", "codex"])
@pytest.mark.parametrize("separator", [[], ["--"]])
def test_run_forwards_all_postfix_arguments_without_selecting_a_workspace(
    agent, separator
):
    arguments = (".", "..", "./project", "../project", "/project", "prompt")

    assert classify(["run", agent, *separator, *arguments]) == ManagedRequest(
        ("run", agent, *arguments),
        workspace=None,
    )


def test_prefix_directory_is_resolved_against_outer_cwd(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    request = ManagedRequest(("codex",), "./project")

    assert resolve_workspace(request, outer_cwd=str(tmp_path)).workspace == str(project)


@pytest.mark.parametrize("path_kind", ["missing", "file"])
def test_prefix_directory_must_exist(tmp_path, path_kind):
    candidate = tmp_path / path_kind
    if path_kind == "file":
        candidate.write_text("not a directory")
    request = ManagedRequest(("codex",), f"./{path_kind}")
    with pytest.raises(CompatibilityError, match="existing directory"):
        resolve_workspace(request, outer_cwd=str(tmp_path))


def test_optional_workspace_resolution_distinguishes_commands_from_directories(
    tmp_path,
):
    project = tmp_path / "project"
    project.mkdir()

    directory = resolve_workspace(
        ManagedRequest((), "project"), outer_cwd=str(tmp_path), optional=True
    )
    command = resolve_workspace(
        ManagedRequest((), "python3"), outer_cwd=str(tmp_path), optional=True
    )

    assert directory.workspace == str(project)
    assert command.workspace is None


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--detach", "codex"],
        ["run", "--cpus=2", "codex"],
        ["run", "--memory=4G", "codex"],
        ["run", "--"],
    ],
)
def test_invalid_new_run_forms_fail_locally(argv):
    with pytest.raises(CompatibilityError):
        classify(argv)


def test_run_name_selector_is_translated_as_a_managed_global():
    assert classify(["run", "--name", "7486", "codex"]) == ManagedRequest(
        ("--name", "7486", "run", "codex")
    )


def test_run_force_is_translated_with_a_named_selector():
    assert classify(["run", "--force", "--name", "7486", "codex"]) == ManagedRequest(
        ("--force", "--name", "7486", "run", "codex")
    )


def test_run_new_is_translated_as_a_managed_global():
    assert classify(["run", "--new", "codex"]) == ManagedRequest(
        ("--new", "run", "codex")
    )


@pytest.mark.parametrize(
    "argv",
    (
        ["--root-size", "20G", "codex"],
        ["--docker", "codex"],
        ["--docker=auto", "codex"],
        ["--no-docker", "codex"],
        ["--docker-size", "50G", "codex"],
        ["--vnc", "codex"],
        ["--no-vnc", "codex"],
    ),
)
def test_docker_storage_globals_route_to_the_managed_parser(argv):
    assert classify(argv) == ManagedRequest(tuple(argv))


@pytest.mark.parametrize("mode", ("auto", "on", "off"))
def test_split_docker_mode_is_rejected_before_managed_parser_handoff(mode):
    with pytest.raises(CompatibilityError, match=rf"--docker={mode}"):
        classify(["--docker", mode, "codex"])


def test_detachable_managed_run_normalization_is_opt_in_and_position_stable():
    assert classify(["--detachable", "codex"]) == ManagedRequest(
        ("--detachable", "codex")
    )
    assert classify(["run", "--detachable", "codex"]) == ManagedRequest(
        ("--detachable", "run", "codex")
    )
    assert classify(["run", "-d", "codex"]) == ManagedRequest(
        ("--detachable", "run", "codex")
    )


@pytest.mark.parametrize(
    ("argv", "provider"),
    [
        (["ls"], ("list",)),
        (["sessions"], ("sessions",)),
        (["attach"], ("attach",)),
        (["ls", "--json"], ("list",)),
        (["ls", "-q"], ("list",)),
        (["sync", "box"], ("sync",)),
        (["stop", "box"], ("stop",)),
        (["rm", "box", "--force"], ("rm", "--force")),
        (["cp", "local", "box:/tmp/x"], ("copy", "local", "box:/tmp/x")),
        (["cp", "box:/tmp/x", "local"], ("copy", "box:/tmp/x", "local")),
        (["version"], ("--version",)),
        (["diagnose"], ("doctor",)),
        (["-D", "diagnose"], ("--debug", "doctor")),
        (["doctor"], ("doctor",)),
        (["-D", "doctor"], ("--debug", "doctor")),
        (["--debug", "ls"], ("--debug", "list")),
    ],
)
def test_direct_provider_argv(argv, provider):
    request = classify(argv)
    assert isinstance(request, ProviderRequest)
    assert request.argv == provider


@pytest.mark.parametrize(
    ("argv", "selector", "session"),
    [
        (["attach"], "", None),
        (["attach", "box"], "box", None),
        (["attach", "box:2"], "box", "2"),
        (["attach", ":2"], "", "2"),
    ],
)
def test_attach_preserves_omitted_empty_selector_and_optional_session(
    argv, selector, session
):
    request = classify(argv)

    assert request.selector == selector
    assert request.session_selector == session


def test_attach_rejected_two_operand_form_points_to_single_target_syntax():
    with pytest.raises(CompatibilityError) as caught:
        classify(["attach", "box", "2"])

    assert str(caught.value) == (
        "attach accepts one target; use 'sbx attach SANDBOX:SESSION'"
    )


@pytest.mark.parametrize(
    ("argv", "output", "selector"),
    [
        (["sessions"], ListOutput.TABLE, "."),
        (["sessions", "--json", "/"], ListOutput.JSON, "/"),
        (["sessions", "-q", "box"], ListOutput.QUIET, "box"),
    ],
)
def test_sessions_output_and_selector_options_are_owned_locally(
    argv, output, selector
):
    request = classify(argv)

    assert request.argv == ("sessions",)
    assert request.list_output is output
    assert request.selector == selector


@pytest.mark.parametrize(
    ("argv", "output"),
    [
        (["ls"], ListOutput.TABLE),
        (["ls", "--json", "box"], ListOutput.JSON),
        (["ls", "box", "-q"], ListOutput.QUIET),
    ],
)
def test_ls_output_modes_and_selectors_are_owned_locally(argv, output):
    request = classify(argv)

    assert isinstance(request, ProviderRequest)
    assert request.argv in {("list",), ("--debug", "list")}
    assert request.selector == ("." if argv == ["ls"] else "box")
    assert request.list_output is output


@pytest.mark.parametrize(
    ("argv", "selector", "output"),
    [
        (["ls", "quiet", "--quiet"], "quiet", ListOutput.QUIET),
        (["ls", "-q", "quiet"], "quiet", ListOutput.QUIET),
        (["ls", "verbose"], "verbose", ListOutput.TABLE),
    ],
)
def test_ls_selector_text_never_collides_with_canonical_option_aliases(
    argv, selector, output
):
    request = classify(argv)

    assert isinstance(request, ProviderRequest)
    assert request.selector == selector
    assert request.list_output is output


@pytest.mark.parametrize(
    "options",
    [
        ("--json", "--quiet"),
        ("--json", "-q"),
    ],
)
def test_ls_output_modes_are_mutually_exclusive_before_provider_routing(options):
    with pytest.raises(CompatibilityError, match="mutually exclusive"):
        classify(("ls", *options, "box"))


@pytest.mark.parametrize(
    "options",
    [
        ("-q", "--quiet"),
        ("--json", "--json"),
    ],
)
def test_ls_recognized_output_aliases_still_share_duplicate_tracking(options):
    with pytest.raises(CompatibilityError, match="specified more than once"):
        classify(("ls", *options, "box"))


@pytest.mark.parametrize("command", ["ls", "sync", "stop"])
def test_contextual_lifecycle_commands_default_to_current_directory(command):
    request = classify([command])
    assert isinstance(request, ProviderRequest)
    assert request.selector == "."


@pytest.mark.parametrize(
    ("argv", "selector", "all_matches", "force"),
    [
        (["ls", "project"], "project", False, False),
        (["stop", "./project"], "./project", False, False),
        (["ls", "/"], "/", False, False),
        (["stop", "/"], "/", False, False),
        (["sync", "7486"], "7486", False, False),
        (["rm", "project"], "project", False, False),
        (["rm", "--all", "project"], "project", True, False),
        (["rm", "--all", "--force", "project"], "project", True, True),
    ],
)
def test_lifecycle_selectors_are_preserved(argv, selector, all_matches, force):
    request = classify(argv)
    assert request.selector == selector
    assert request.selector_all is all_matches
    assert request.selector_force is force


def test_sync_all_defaults_to_current_directory_and_differs_from_root_scope():
    implicit = classify(["sync", "--all"])
    explicit = classify(["sync", ".", "--all"])
    root = classify(["sync", "/", "--all"])

    assert implicit == explicit == ProviderRequest(
        ("sync",), selector=".", selector_all=True
    )
    assert root == ProviderRequest(("sync",), selector="/", selector_all=True)
    assert implicit != root


@pytest.mark.parametrize(
    "argv", [["sync", "box", "--all"], ["sync", "--all", "box"]]
)
def test_sync_all_accepts_conventional_option_placement(argv):
    assert classify(argv) == ProviderRequest(
        ("sync",), selector="box", selector_all=True
    )


@pytest.mark.parametrize(
    ("argv", "fetch", "push"),
    [
        (["sync", "box"], True, True),
        (["sync", "--fetch", "box"], True, False),
        (["sync", "box", "--push"], False, True),
        (["sync", "--push", "box", "--fetch"], True, True),
        (["sync", "--all", "--fetch", "box"], True, False),
    ],
)
def test_sync_direction_flags_select_requested_transfers(argv, fetch, push):
    request = classify(argv)

    assert request.sync_fetch is fetch
    assert request.sync_push is push


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["sync", "--all", "--all"], "sync --all"),
        (["sync", "--fetch", "--fetch"], "sync --fetch"),
        (["sync", "--push", "--push"], "sync --push"),
    ],
)
def test_sync_rejects_duplicate_options(argv, message):
    with pytest.raises(
        CompatibilityError,
        match=f"{message} may be specified only once",
    ):
        classify(argv)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["sync", "box", "other", "--all"], "at most one SELECTOR"),
        (["sync", "--all", "--force"], "does not support option '--force'"),
    ],
)
def test_sync_all_rejects_extra_operands_and_unrelated_options(argv, message):
    with pytest.raises(CompatibilityError, match=message):
        classify(argv)


@pytest.mark.parametrize(
    ("options", "mode"),
    [
        ([], "--no-tty"),
        (["-i"], "--stream"),
        (["--interactive"], "--stream"),
        (["-t"], "--tty"),
        (["--tty"], "--tty"),
        (["--no-tty"], "--no-tty"),
        (["-it"], "--tty"),
        (["-ti"], "--tty"),
        (["-i", "-t"], "--tty"),
    ],
)
def test_exec_transport_mode(options, mode):
    request = classify(["exec", *options, "box", "--", "echo", "hi"])
    assert request.argv == ("exec", mode, "box", "--", "echo", "hi")
    assert request.inspect_target == "box"
    assert request.selector == "box"


@pytest.mark.parametrize("option", ["-f", "--force"])
def test_exec_force_is_preserved_for_backend_admission(option):
    request = classify(["exec", option, "box", "--", "codex"])

    assert request.selector_force is True
    assert request.argv == ("exec", "--no-tty", "box", "--", "codex")


def test_exec_bare_command_uses_the_current_directory_sandbox():
    request = classify(
        ["exec", "/bin/bash"],
        interactive_terminal=True,
    )

    assert request.argv == ("exec", "--tty", ".", "--", "/bin/bash")
    assert request.inspect_target == "."
    assert request.selector == "."
    assert request.selector_optional is True


def test_exec_unseparated_first_operand_can_fall_back_from_selector_to_command():
    request = classify(["exec", "python3", "-V"])

    assert request.argv == ("exec", "--no-tty", "python3", "--", "-V")
    assert request.inspect_target == "python3"
    assert request.selector == "python3"
    assert request.selector_optional is True


def test_exec_leading_separator_explicitly_omits_selector():
    request = classify(["exec", "--", "echo", "hello"])

    assert request.argv == ("exec", "--no-tty", ".", "--", "echo", "hello")
    assert request.selector == "."
    assert request.selector_optional is True


@pytest.mark.parametrize("option", ["-d", "--detachable"])
def test_detachable_exec_requires_and_preserves_a_terminal_request(option):
    request = classify(
        ["exec", option, "-t", "box", "--", "bash"]
    )

    assert request.argv == ("exec", "--tty", "box", "--", "bash")
    assert request.detachable is True


@pytest.mark.parametrize(
    "argv",
    [
        ["exec", "--detachable", "box", "true"],
        ["exec", "--detachable", "--no-tty", "box", "bash"],
        ["exec", "--detachable", "--detachable", "-t", "box", "bash"],
        ["exec", "-d", "--detachable", "-t", "box", "bash"],
    ],
)
def test_invalid_detachable_exec_states_fail_before_provider_activity(argv):
    with pytest.raises(CompatibilityError):
        classify(argv)


def test_copy_exposes_its_sandbox_selector_for_shared_resolution():
    request = classify(["cp", "local", "box:/tmp/item"])

    assert request.selector == "box"
    assert request.sandbox_endpoint_index == 2


@pytest.mark.parametrize(
    "command",
    [
        "bash",
        "/bin/bash",
        "claude",
        "/opt/bin/claude",
        "codex",
        "/usr/local/bin/codex",
        "fish",
        "/usr/bin/sh",
        "zsh",
    ],
)
def test_exec_bare_interactive_command_uses_attached_terminal(command):
    request = classify(
        ["exec", "box", "--", command],
        interactive_terminal=True,
    )

    assert request.argv == ("exec", "--tty", "box", "--", command)


@pytest.mark.parametrize(
    "command",
    [
        ("claude", "--resume", "session"),
        ("codex", "resume"),
        ("/opt/bin/codex", "exec", "prompt"),
    ],
)
def test_exec_agent_command_with_arguments_uses_attached_terminal(command):
    request = classify(
        ["exec", "box", "--", *command],
        interactive_terminal=True,
    )

    assert request.argv == ("exec", "--tty", "box", "--", *command)


@pytest.mark.parametrize(
    ("interactive_terminal", "command"),
    [
        (False, ("bash",)),
        (True, ("bash", "-l")),
        (True, ("sh", "-c", "echo hi")),
        (True, ("python3",)),
    ],
)
def test_exec_does_not_infer_tty_without_a_bare_command_on_attached_terminal(
    interactive_terminal,
    command,
):
    request = classify(
        ["exec", "box", "--", *command],
        interactive_terminal=interactive_terminal,
    )

    assert request.argv == ("exec", "--no-tty", "box", "--", *command)


@pytest.mark.parametrize(
    ("option", "mode"),
    [
        ("-i", "--stream"),
        ("-t", "--tty"),
        ("--no-tty", "--no-tty"),
    ],
)
def test_exec_explicit_transport_overrides_agent_inference(option, mode):
    request = classify(
        ["exec", option, "box", "--", "codex", "resume"],
        interactive_terminal=True,
    )

    assert request.argv == ("exec", mode, "box", "--", "codex", "resume")


def test_exec_options_preserve_order_and_resolve_host_environment():
    request = classify(
        [
            "exec",
            "-e",
            "LITERAL=value",
            "--workdir",
            "/work",
            "--env",
            "FROM_HOST",
            "-u",
            "1000",
            "box",
            "command",
        ],
        environment={"FROM_HOST": "resolved"},
    )
    assert request.argv == (
        "exec",
        "--no-tty",
        "--env",
        "LITERAL=value",
        "--workdir",
        "/work",
        "--env",
        "FROM_HOST=resolved",
        "--user",
        "1000",
        "box",
        "--",
        "command",
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["ls", "one", "two"],
        ["ls", ""],
        ["sessions", "one", "two"],
        ["sessions", ""],
        ["attach", ""],
        ["attach", "one", ""],
        ["attach", "one:"],
        ["attach", "one:zero"],
        ["attach", "one:0"],
        ["attach", "one:257"],
        ["attach", "one", "two"],
        ["attach", "one", "two", "three"],
        ["attach", "--force"],
        ["exec", "--detach", "box", "cmd"],
        ["exec", "--env", "MISSING", "box", "cmd"],
        ["sync", ""],
        ["sync", "one", "two"],
        ["sync", "/"],
        ["stop", "--all"],
        ["rm", "one", "two"],
        ["rm", "--unsupported", "--force"],
        ["cp", "one", "two"],
        ["cp", "a:/one", "b:/two"],
        ["cp", "box:relative", "local"],
        ["cp", "-L", "local", "box:/x"],
        ["version", "extra"],
        ["diagnose", "--output", "report"],
        ["diagnose", "--fix"],
        ["diagnose", "-y"],
        ["-D", "-D", "diagnose"],
        ["-D", "diagnose", "--help"],
        ["--debug", "diagnose", "-h"],
        ["-D", "help", "diagnose"],
        ["diagnose", "--debug"],
        ["diagnose", "extra"],
        ["doctor", "--fix"],
        ["doctor", "--debug"],
        ["doctor", "extra"],
        ["-D", "-D", "doctor"],
        ["-D", "doctor", "--help"],
    ],
)
def test_unsupported_lifecycle_forms_fail_before_execution(argv):
    with pytest.raises(CompatibilityError):
        classify(argv, environment={})


@pytest.mark.parametrize(
    "argv",
    [
        *(
            [option, "exec", "box", "cmd"]
            for option in (
                "--no-kvm",
                "--no-net",
                "--ptrace",
                "--no-ptrace",
                "--save",
                "--dry-run",
                "--help",
                "-h",
            )
        ),
        *(
            [option, value, "stop", "box"]
            for option, value in (
                ("--bind", "/tmp"),
                ("--ro-bind", "/tmp"),
                ("--cpus", "2"),
                ("--memory", "4G"),
                ("--env", "A=B"),
                ("--template", "dev"),
                ("--git-seed-mode", "hardened"),
            )
        ),
        *(
            [f"{option}={value}", "rm", "--force", "box"]
            for option, value in (
                ("--bind", "/tmp"),
                ("--ro-bind", "/tmp"),
                ("--cpus", "2"),
                ("--memory", "4G"),
                ("--env", "A=B"),
                ("--template", "dev"),
                ("--git-seed-mode", "hardened"),
            )
        ),
    ],
)
def test_libresbx_global_prefix_keeps_whole_invocation_managed(argv):
    assert classify(argv) == ManagedRequest(tuple(argv))


@pytest.mark.parametrize("command", ["create", "login", "setup", "daemon"])
def test_known_docker_commands_are_actionably_unsupported(command):
    with pytest.raises(CompatibilityError, match="translation-only"):
        classify([command])


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["run", "--detach", "codex"],
            "Docker run option or operand '--detach' is outside LibreSBX's "
            "translation-only boundary; supported syntax: sbx [OPTIONS] run "
            "AGENT [ARG...] or sbx [OPTIONS] run -- COMMAND "
            "[ARG...]. This form is deferred; use the Microsandbox CLI directly "
            "if it provides the needed primitive.",
        ),
        (
            ["ls", "--all"],
            "Docker ls option or operand '--all' is outside LibreSBX's "
            "translation-only boundary; supported syntax: sbx ls "
            "[--json|-q|--quiet] [SELECTOR]. This form is deferred; "
            "use the Microsandbox CLI "
            "directly if it provides the needed primitive.",
        ),
        (
            ["exec", "--detach", "box", "true"],
            "Docker exec option or operand '--detach' is outside LibreSBX's "
            "translation-only boundary; supported syntax: sbx exec "
            "[-f|--force] [-a|--autostop|-k|--keepalive] "
            "[-d|--detachable] [-i|--interactive] "
            "[-t|--tty|--no-tty] [-e ENV|--env ENV] "
            "[-w DIR|--workdir DIR] [-u USER|--user USER] [SELECTOR] [--] "
            "COMMAND [ARG...]. This form is deferred; use the Microsandbox CLI "
            "directly if it provides the needed primitive.",
        ),
        (
            ["stop", "--all"],
            "Docker stop option or operand '--all' is outside LibreSBX's "
            "translation-only boundary; supported syntax: sbx stop [SELECTOR]. "
            "This form is deferred; use the Microsandbox CLI directly "
            "if it provides the needed primitive.",
        ),
        (
            ["rm", "--unsupported", "--force"],
            "Docker rm option or operand '--unsupported' is outside LibreSBX's "
            "translation-only boundary; supported syntax: sbx rm [--all] [-f|--force] "
            "SELECTOR. This form is deferred; use the Microsandbox CLI "
            "directly if it provides the needed primitive.",
        ),
        (
            ["cp", "--follow-link", "local", "box:/x"],
            "Docker cp option or operand '--follow-link' is outside LibreSBX's "
            "translation-only boundary; supported syntax: sbx cp SRC DST. This "
            "form is deferred; use the Microsandbox CLI directly if it provides "
            "the needed primitive.",
        ),
    ],
)
def test_unsupported_options_lock_actionable_translation_boundary(argv, message):
    with pytest.raises(CompatibilityError) as caught:
        classify(argv)
    assert str(caught.value) == message


@pytest.mark.parametrize("option", ["--cpus=2", "--memory=4G"])
def test_post_run_attached_resource_option_suggests_split_form(option):
    split = option.replace("=", " ")
    with pytest.raises(CompatibilityError) as caught:
        classify(["run", option, "codex"])
    assert str(caught.value) == (
        f"Docker run option {option!r} is outside LibreSBX's translation-only "
        f"post-run grammar; use split form {split!r}"
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["help", "exec"],
        ["help", "sync"],
        ["exec", "--help"],
        ["sync", "--help"],
        ["diagnose", "-h"],
        ["--debug", "exec", "--help"],
        ["doctor", "-h"],
        ["doctor", "--help"],
        ["help", "doctor"],
    ],
)
def test_per_command_help_is_local(argv):
    assert isinstance(classify(argv), HelpRequest)


def test_doctor_help_resolves_to_diagnose():
    assert classify(["doctor", "-h"]) == classify(["diagnose", "-h"])
    assert classify(["help", "doctor"]) == classify(["help", "diagnose"])


def test_sync_help_owns_the_complete_exchange_contract():
    expected = help_text("sync")
    normalized = " ".join(expected.split())
    assert classify(["sync", "--help"]) == HelpRequest("sync")
    assert classify(["help", "sync"]) == HelpRequest("sync")
    for fact in (
        "committed branches",
        "publish first",
        "host/*",
        "Neither phase checks out or merges",
        "existing launch directory",
        "git branch -r",
        "git log sbx/main",
        "git merge sbx/main",
        "sbx-<hex>",
        "host/<branch> in the guest",
        "not atomic",
        "retrying is safe",
        "may remain running",
        "every sandbox matched by SELECTOR",
    ):
        assert fact in normalized


@pytest.mark.parametrize(
    "argv",
    [
        ["git-sync"],
        ["git-sync", "--help"],
        ["help", "git-sync"],
    ],
)
def test_retired_git_sync_spelling_is_rejected_with_migration_guidance(argv):
    with pytest.raises(CompatibilityError) as caught:
        classify(argv)

    message = str(caught.value)
    assert "'git-sync' was renamed to 'sync'" in message
    assert "sbx" in message
    assert "sync" in message


def test_help_is_command_oriented_with_only_required_run_detail():
    top_level = help_text(None)
    assert top_level.startswith("Commands:\n")
    assert "diagnose  Check sandbox prerequisites" in top_level
    assert "If COMMAND is not recognized, the run command is implicit" in top_level
    assert "See 'man sbx' for command details" in top_level
    command_list = top_level.split("\n\n", 1)[0]
    assert "\n  codex " not in command_list
    assert "\n  claude " not in command_list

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
    ):
        local = help_text(command)
        assert local.startswith("Usage: sbx ")
        for implementation_detail in (
            "Microsandbox",
            "msb",
            "provider",
            "schema",
            "XDG_CONFIG_HOME",
            ".libresbx",
            "translation",
        ):
                if command == "run" and implementation_detail == "msb":
                    continue
                if command == "sync" and implementation_detail == "Microsandbox":
                    continue
                assert implementation_detail.casefold() not in local.casefold()

    run_help = help_text("run")
    assert "'msb create --secret'" in run_help
    assert "'msb modify --secret'" in run_help
    assert "--root-size SIZE" in run_help
    assert "--docker                   Set Docker mode to on" in run_help
    assert "--docker=auto|on|off" in run_help
    assert "--no-docker                Set Docker mode to off" in run_help
    assert "--docker-size SIZE" in run_help
    assert "--vnc                      Use the browser takeover environment" in run_help
    assert "--no-vnc" in run_help


def test_diagnose_repair_rejection_points_to_read_only_form():
    with pytest.raises(CompatibilityError) as caught:
        classify(["diagnose", "--fix"])
    assert "use plain 'sbx diagnose'" in str(caught.value)


def test_doctor_is_an_alias_for_diagnose():
    assert classify(["doctor"]) == classify(["diagnose"])
    assert classify(["-D", "doctor"]) == classify(["-D", "diagnose"])


def test_ports_parses_repeatable_single_kind_mutations_and_optional_selector():
    request = classify(
        [
            "ports",
            "box",
            "--publish",
            "8080",
            "--publish=3000:8081/tcp4",
        ]
    )

    assert request.argv == ("ports",)
    assert request.selector == "box"
    assert request.port_publish == ("8080", "3000:8081/tcp4")
    assert request.port_unpublish == ()
    assert classify(["ports", "--json"]).port_json


def test_ports_parses_publish_and_unpublish_shorthand():
    publish = classify(["ports", "+8080", "box", "+3000:8081/tcp4"])
    unpublish = classify(
        ["ports", "box", "-49152:8080/tcp", "-3000:8081/tcp4"]
    )

    assert publish.selector == "box"
    assert publish.port_publish == ("8080", "3000:8081/tcp4")
    assert publish.port_unpublish == ()
    assert unpublish.selector == "box"
    assert unpublish.port_publish == ()
    assert unpublish.port_unpublish == ("49152:8080/tcp", "3000:8081/tcp4")


@pytest.mark.parametrize("token", ["+", "-"])
def test_ports_rejects_empty_shorthand_spec(token):
    with pytest.raises(CompatibilityError, match="SPEC must not be empty"):
        classify(["ports", token])


def test_ports_rejects_mixed_mutations_and_json_mutation_before_runtime():
    with pytest.raises(CompatibilityError, match="cannot be used together"):
        classify(["ports", "+8080", "-3000:8080"])
    with pytest.raises(CompatibilityError, match="only for listing"):
        classify(["ports", "--json", "+8080"])


def test_ports_help_presents_docker_style_contract():
    text = help_text("ports")
    assert "[[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]" in text
    assert "--publish SPEC" in text
    assert "--unpublish SPEC" in text
    assert "+SPEC" in text
    assert "-SPEC" in text
    assert classify(["ports", "--help"]) == HelpRequest("ports")
