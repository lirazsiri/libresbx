# Synchronization hooks

Synchronization hooks extend `sbx sync` with trusted host-side executables.
Built-in Git synchronization runs first. If it succeeds, LibreSBX invokes the
configured hooks sequentially in configuration order while guest commands
continue to run inside the existing sandbox.

Hooks apply only to eligible managed isolated Git workspaces. They do not run
for live `--disable-git-isolation` workspaces, non-Git workspaces, unmanaged
sandboxes, or detached/background work.

Hook execution requires canonical Microsandbox 0.6.6 or newer:
`msb --version` must print exactly `msb MAJOR.MINOR.PATCH` followed by one
newline, with no stderr.

## Configure hooks

Each entry gives a hook a name and an absolute host path:

```text
sync-hook shell-example /absolute/path/to/shell_hook.sh
sync-hook python-example /absolute/path/to/python_hook.py
```

Hook names must be unique within each configuration file. Global hooks
establish ordered slots. A project hook with the same name replaces that slot,
`no-sync-hook NAME` removes a global slot, and new project hook names append in
project order.

The hook's working directory is the canonical host project. This is the stored
launch directory: the real, absolute directory from which the managed sandbox
was originally launched. If the sandbox was launched from a subdirectory, that
subdirectory—not merely the Git worktree root—is the canonical project.

To add hooks to a project's configuration, return to its stored launch
directory, ask LibreSBX to print and create the project configuration path, and
edit exactly the printed path:

```bash
cd /the/stored/launch/directory
sbx --save
$EDITOR /the/path/printed/by/sbx
```

## Write a hook

LibreSBX invokes each hook as:

```text
EXECUTABLE sync
```

The hook receives the following environment:

| Environment | Meaning |
|---|---|
| `LIBRESBX_SYNC_REASON` | `explicit`, `post-run`, `post-exec`, `pre-stop`, or `pre-remove` |
| `LIBRESBX_SYNC_HOOK` | Current configured hook name |
| `LIBRESBX_SYNC_HOST_PROJECT` | Canonical absolute host project path |
| `LIBRESBX_SYNC_GUEST_ROOT` | Absolute corresponding guest workspace root |
| `LIBRESBX_SYNC_TMPDIR` | Private host scratch directory for this hook sequence |
| `LIBRESBX_GUEST_EXEC` | Absolute generated executable; run it followed by the exact guest argv |

Hooks inherit the trusted host environment. Before launching a hook, LibreSBX
removes every caller-provided `LIBRESBX_SYNC_*` variable plus
`LIBRESBX_GUEST_EXEC`, then writes the reserved values above. Caller values
cannot override them.

### Run guest commands

A shell hook runs an exact guest argument vector through the generated helper:

```sh
"$LIBRESBX_GUEST_EXEC" COMMAND [ARG...]
```

Python hooks can import the shipped `libresbx.sync_client` conveniences:

- `run` runs a guest command to completion and raises on a nonzero status.
- `popen` starts a guest command with caller-selected streaming or full-duplex
  standard I/O.
- `copy_to` streams one host file to a guest file.
- `copy_from` streams one guest file to a host file.

The standalone
[shell, Python, and multi-round examples](../tests/fixtures/sync_hooks) show
these forms. Hooks must not invoke a guest command through any other interface.

## Trust and data handling

The host hook, generated wrapper, hook executable, and hook configuration are
trusted host-side code and state. Treat the guest runtime, guest filesystem and
processes, command output, diagnostics, and copied guest data as untrusted guest
data. Validate guest data before using it on the host.

Copying uses ordinary stdin/stdout streaming. When publication must be atomic,
write a temporary file and rename it at each destination.

## Failure, retry, and limits

Built-in Git synchronization and hooks are not one global transaction. Hooks
own atomicity, idempotent convergence, and retry policy. A failed or timed-out
hook stops later hooks, reports that effects may be partial, and may retain
changes made by built-in synchronization or earlier hooks. Retrying `sbx sync`
is supported, so hooks should converge when invoked repeatedly.

Each hook has a 300-second wall timeout and may emit at most 65,536 bytes on
stdout and 65,536 bytes on stderr. Timeout or overflow fails that hook, skips
later hooks, reports partial effects once execution started, terminates the
owned process group and active guest command, and removes the private scratch
directory. Detached or surviving background work is unsupported.
