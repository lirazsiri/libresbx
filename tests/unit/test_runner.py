from pathlib import Path

import pytest

from bwrapwrap.errors import InfrastructureFailure
from bwrapwrap.models import (
    CommandOutcome,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)
from bwrapwrap.preparation import CommandPreparer
from bwrapwrap.projections import ProjectionPlanner
from bwrapwrap.runner import (
    RunResult,
    RunSession,
    RunSessionDependencies,
    resolve_bwrap_executable,
)


def executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


def test_resolver_uses_only_absolute_explicit_or_fixed_candidates(tmp_path):
    helper = executable(tmp_path / "trusted" / "bwrap")

    assert resolve_bwrap_executable(str(helper)) == str(helper)
    assert resolve_bwrap_executable(
        candidates=("relative/bwrap", str(helper))
    ) == str(helper)
    with pytest.raises(InfrastructureFailure, match="trusted absolute path"):
        resolve_bwrap_executable("bwrap")
    with pytest.raises(InfrastructureFailure, match="not installed"):
        resolve_bwrap_executable(candidates=("relative/bwrap",))


def test_dry_run_plans_intended_staging_and_claude_without_acquisition(tmp_path):
    helper = executable(tmp_path / "trusted" / "bwrap")
    command = executable(tmp_path / "commands" / "claude")
    home = tmp_path / "home"
    encoded_project = str(tmp_path).replace("/", "-").replace(".", "-")
    project = home / ".claude" / "projects" / encoded_project
    project.mkdir(parents=True, exist_ok=True)
    credentials = home / ".claude" / ".credentials.json"
    credentials.write_text("secret")
    staging_root = tmp_path / "staging"
    staging_root.mkdir()
    effects = []
    planner = ProjectionPlanner(str(tmp_path))
    preparer = CommandPreparer(
        canonicalize=planner.normalize_runtime_path,
        is_covered=planner.is_covered,
        environment={"PATH": str(command.parent), "TMPDIR": str(staging_root)},
        token_factory=lambda: "pure-preview",
        create_directory=lambda *_args: effects.append("mkdir"),
        copy_file=lambda *_args: effects.append("copy"),
        set_mode=lambda *_args: effects.append("chmod"),
    )
    starts = []
    runner = RunSession(
        Invocation(("claude", "--version"), str(tmp_path)),
        IsolationPolicy(),
        home=str(home),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        planner=planner,
        preparer=preparer,
        session_factory=lambda plan: starts.append(plan),
        notices=("retained notice",),
    )

    result = runner.dry_run()

    intended = staging_root / "sandbox-staging.pure-preview"
    assert result.presentation == " ".join(result.plan.argv)
    assert result.notices == ("retained notice",)
    assert str(project) in result.plan.argv
    assert str(credentials) in result.plan.argv
    assert str(intended) in result.plan.argv
    assert effects == []
    assert starts == []
    assert not intended.exists()


def test_run_result_requires_exactly_one_normal_result_form(tmp_path):
    helper = executable(tmp_path / "bwrap")
    runner = RunSession(
        Invocation(("true",), str(tmp_path)),
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        covered_roots=(str(tmp_path),),
        environment={"PATH": "/usr/bin:/bin"},
    )
    plan = runner.dry_run().plan

    with pytest.raises(ValueError, match="exactly one"):
        RunResult(plan)
    with pytest.raises(ValueError, match="exactly one"):
        RunResult(plan, CommandOutcome(exit_code=0), "display")


def test_execute_is_single_use(tmp_path):
    helper = executable(tmp_path / "bwrap")

    class Session:
        def __init__(self, _plan):
            pass

        def wait(self):
            return CommandOutcome(exit_code=0)

        def close(self):
            pass

    runner = RunSession(
        Invocation((str(helper),), str(tmp_path)),
        IsolationPolicy(),
        home=str(tmp_path),
        sandbox_path="/usr/bin:/bin",
        bwrap_executable=str(helper),
        covered_roots=(str(tmp_path),),
        session_factory=Session,
    )

    assert runner.execute().outcome == CommandOutcome(exit_code=0)
    with pytest.raises(RuntimeError, match="already started"):
        runner.execute()


def test_from_environment_derives_toolchains_and_deduplicated_path_projection(
    tmp_path,
):
    helper = executable(tmp_path / "trusted" / "bwrap")
    cwd = tmp_path / "project"
    home = tmp_path / "home"
    cargo = home / ".cargo"
    rustup = home / ".rustup"
    external = tmp_path / "external-bin"
    alias = tmp_path / "external-alias"
    shared = cwd / "shared"
    for path in (cwd / "bin", cargo / "bin", rustup, external, shared):
        path.mkdir(parents=True, exist_ok=True)
    executable(cwd / "bin" / "agent")
    alias.symlink_to(external, target_is_directory=True)
    environment = {
        "HOME": str(home),
        "PATH": ":".join(
            (
                str(cwd / "bin"),
                str(external),
                str(alias),
                str(cargo / "bin"),
                "/usr/bin",
            )
        ),
    }

    result = RunSession.from_environment(
        Invocation(("agent",), str(cwd)),
        IsolationPolicy(
            projections=(
                ProjectionIntent(
                    source="shared/../shared",
                    destination="shared",
                    mode=ProjectionMode.READ_WRITE,
                    layer=ProjectionLayer.USER_READ_WRITE,
                    origin=ProjectionOrigin("raw-config-fixture"),
                ),
            )
        ),
        environment=environment,
        dependencies=RunSessionDependencies(bwrap_executable=str(helper)),
    ).dry_run()

    argv = result.plan.argv
    assert argv.count(str(cargo)) == 2
    assert argv.count(str(rustup)) == 2
    assert argv.count(str(external)) == 2
    assert str(alias) not in argv
    assert "sandbox-staging." not in result.presentation
    shared_marker = argv.index("--bind", argv.index("--setenv", 1) + 1)
    assert argv[shared_marker : shared_marker + 3] == (
        "--bind",
        str(shared),
        str(shared),
    )
    path_marker = argv.index("PATH")
    assert argv[path_marker + 1] == ":".join(
        (
            str(cwd / "bin"),
            str(cargo / "bin"),
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            str(external),
        )
    )


def test_from_environment_dry_run_previews_external_command_without_effects(
    tmp_path,
):
    helper = executable(tmp_path / "trusted" / "bwrap")
    cwd = tmp_path / "project"
    cwd.mkdir()
    command = executable(tmp_path / "external" / "agent")
    staging = tmp_path / "staging"
    staging.mkdir()
    starts = []

    result = RunSession.from_environment(
        Invocation((str(command),), str(cwd)),
        IsolationPolicy(),
        environment={
            "HOME": str(tmp_path / "home"),
            "PATH": str(command.parent),
            "TMPDIR": str(staging),
        },
        dependencies=RunSessionDependencies(
            bwrap_executable=str(helper),
            session_factory=lambda plan: starts.append(plan),
        ),
    ).dry_run()

    assert "sandbox-staging." in result.presentation
    assert starts == []
    assert list(staging.iterdir()) == []
