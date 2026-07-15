#!/usr/bin/env python3
"""Command-line adapter for the concrete bubblewrap application runner."""

from __future__ import annotations

import os
import signal
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .claude import encode_project_path
from .config import (
    BOOLEAN_DIRECTIVES,
    CONFIG_FILE,
    PATH_DIRECTIVES,
    ConfigAmendment,
    ConfigDocument,
    ConfigStore,
)
from .errors import InfrastructureFailure, OutputStream
from .models import (
    ExistenceBehavior,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
)
from .runner import RunResult, RunSession, RunSessionDependencies


HELP_TEXT = """\
Usage: bww [OPTIONS] <command> [args...]

Run a command inside a bubblewrap (bwrap) sandbox.

The sandbox isolates the process: network is blocked by default,
the filesystem is read-only except for the current directory, and
namespaces are unshared. PATH directories and common toolchains
(cargo/rustup) are auto-detected and bound read-only.

When the command name contains "claude", the project session directory
(~/.claude/projects/<encoded-cwd>/) and ~/.claude.json are bound read-write.
Shared config (.credentials.json, settings.json, CLAUDE.md, statsig, and
skills/) is bound read-only. Other projects' sessions are never exposed.

Options:
  --net, --no-net    Allow/block network access (default: blocked)
  --ptrace, --no-ptrace
                     Allow/deny ptrace (default: denied)
  --bind PATH        Bind-mount PATH read-write inside the sandbox
  --ro-bind PATH     Bind-mount PATH read-only inside the sandbox
  --save             Amend .bwrapwrap with current flags and exit
  --dry-run          Print the bwrap command without acquiring resources
  --help, -h         Show this help

Config file:
  If a .bwrapwrap file exists in the current directory, it is read for
  sandbox defaults. Supported directives (one per line):
    net              Allow network access
    ptrace           Allow ptrace
    bind PATH        Bind-mount PATH read-write
    ro-bind PATH     Bind-mount PATH read-only
  Blank lines and lines starting with # are ignored. CLI flags
  (including --no-* variants) always override the config file.
  The .bwrapwrap file itself is never writable inside the sandbox.

Examples:
  bww python3 script.py          # isolated, no network
  bww --net claude               # claude with this project session writable
  bww --bind /data python3 app.py  # with /data read-write
"""


# Inexpensive compatibility aliases retained for callers of the old module.
encode_claude_path = encode_project_path


@dataclass(frozen=True)
class ParsedOptions:
    net: bool | None = None
    ptrace: bool | None = None
    save: bool = False
    dry_run: bool = False
    binds: tuple[str, ...] = ()
    ro_binds: tuple[str, ...] = ()


class _HelpRequested(Exception):
    pass


def parse_args(argv: Sequence[str]) -> tuple[ParsedOptions, tuple[str, ...]]:
    """Parse the established flag grammar without performing runtime work."""

    net: bool | None = None
    ptrace: bool | None = None
    save = False
    dry_run = False
    binds: list[str] = []
    ro_binds: list[str] = []
    rest = list(argv)

    while rest and (rest[0].startswith("--") or rest[0] == "-h"):
        argument = rest.pop(0)
        if argument in ("--help", "-h"):
            raise _HelpRequested
        if argument == "--net":
            net = True
        elif argument == "--no-net":
            net = False
        elif argument == "--ptrace":
            ptrace = True
        elif argument == "--no-ptrace":
            ptrace = False
        elif argument.startswith("--bind="):
            binds.append(argument.split("=", 1)[1])
        elif argument == "--bind":
            if not rest:
                raise InfrastructureFailure(
                    "--bind requires a PATH argument",
                    stream=OutputStream.STDERR,
                )
            binds.append(rest.pop(0))
        elif argument.startswith("--ro-bind="):
            ro_binds.append(argument.split("=", 1)[1])
        elif argument == "--ro-bind":
            if not rest:
                raise InfrastructureFailure(
                    "--ro-bind requires a PATH argument",
                    stream=OutputStream.STDERR,
                )
            ro_binds.append(rest.pop(0))
        elif argument == "--save":
            save = True
        elif argument == "--dry-run":
            dry_run = True
        else:
            raise InfrastructureFailure(f"Unknown option: {argument} (try --help)")

    return (
        ParsedOptions(
            net=net,
            ptrace=ptrace,
            save=save,
            dry_run=dry_run,
            binds=tuple(binds),
            ro_binds=tuple(ro_binds),
        ),
        tuple(rest),
    )


def _user_projections(
    options: ParsedOptions,
    document: ConfigDocument,
    store: ConfigStore,
) -> tuple[ProjectionIntent, ...]:
    projections: list[ProjectionIntent] = []
    groups = (
        (
            (*options.binds, *document.binds),
            ProjectionMode.READ_WRITE,
            ProjectionLayer.USER_READ_WRITE,
            "bind",
        ),
        (
            (*options.ro_binds, *document.ro_binds),
            ProjectionMode.READ_ONLY,
            ProjectionLayer.USER_READ_ONLY,
            "ro-bind",
        ),
    )
    for paths, mode, layer, kind in groups:
        for position, path in enumerate(paths):
            projections.append(
                ProjectionIntent(
                    source=path,
                    destination=path,
                    mode=mode,
                    layer=layer,
                    origin=ProjectionOrigin(kind, position=position),
                    existence=ExistenceBehavior.OMIT,
                )
            )

    if store.exists:
        projections.append(
            ProjectionIntent(
                source="/dev/null",
                destination=store.path,
                mode=ProjectionMode.READ_ONLY,
                layer=ProjectionLayer.HIDDEN,
                origin=ProjectionOrigin("hidden-config", location=store.path),
                existence=ExistenceBehavior.OMIT,
            )
        )
    return tuple(projections)


def _policy(
    options: ParsedOptions,
    document: ConfigDocument,
    store: ConfigStore,
) -> IsolationPolicy:
    return IsolationPolicy(
        network=document.net if options.net is None else options.net,
        ptrace=document.ptrace if options.ptrace is None else options.ptrace,
        projections=_user_projections(options, document, store),
    )


def _write_failure(error: InfrastructureFailure) -> int:
    stream = sys.stderr if error.stream is OutputStream.STDERR else sys.stdout
    print(error.message, file=stream)
    return error.exit_code


def _emit_result(result: RunResult) -> int:
    for notice in result.notices:
        print(notice, file=sys.stderr)
    if result.presentation is not None:
        print(result.presentation)
        return 0

    assert result.outcome is not None
    if result.outcome.signal is None:
        assert result.outcome.exit_code is not None
        return result.outcome.exit_code

    received = result.outcome.signal
    signal.signal(received, signal.SIG_DFL)
    os.kill(os.getpid(), received)
    return 128 + received  # pragma: no cover - os.kill terminates the process


def main(
    argv: Sequence[str] | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    dependencies: RunSessionDependencies | None = None,
) -> int:
    """Run the CLI; dependency injection is reserved for test fixtures."""

    arguments = sys.argv[1:] if argv is None else argv
    runtime_environment = os.environ if environment is None else environment
    try:
        try:
            options, command = parse_args(arguments)
        except _HelpRequested:
            print(HELP_TEXT, end="")
            return 0

        cwd = os.getcwd()
        store = ConfigStore(cwd)
        if options.save:
            path = store.amend(
                ConfigAmendment(
                    net=options.net,
                    ptrace=options.ptrace,
                    binds=options.binds,
                    ro_binds=options.ro_binds,
                )
            )
            print(f"Wrote {path}")
            return 0

        if not command:
            raise InfrastructureFailure(
                "Usage: bww [--help] [--net] [--ptrace] <command> [args]"
            )

        document = store.load()
        session = RunSession.from_environment(
            Invocation(command, cwd),
            _policy(options, document, store),
            environment=runtime_environment,
            dependencies=dependencies,
        )
        result = session.dry_run() if options.dry_run else session.execute()
        return _emit_result(result)
    except InfrastructureFailure as error:
        return _write_failure(error)


if __name__ == "__main__":
    sys.exit(main())
