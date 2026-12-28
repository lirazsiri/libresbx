# Synchronization hooks

Synchronization hooks extend LibreSBX synchronization with trusted host-side
automation. A hook can run commands in the existing guest and exchange files
with it.

On Windows, use an absolute path to an executable, Python script, PowerShell
script, or Git for Windows shell script. For example, a configuration line
can read `sync-hook check C:\Tools\check.py`. Python hooks run with the
interpreter that runs LibreSBX.

On Linux and macOS, create the hook at a stable absolute path and make it executable.

```sh
chmod +x /absolute/path/to/after-sync
```

Add the executable to the global configuration or the project configuration
printed by `sbx --save`:

```text
sync-hook test /absolute/path/to/after-sync
```

On a synchronization boundary, LibreSBX completes built-in Git synchronization
and then invokes:

```text
/absolute/path/to/after-sync sync
```

## Invocation and context

Hooks are host executables. Each receives the synchronization reason as its
single argument and runs with the host launch directory as its working
directory. Hooks run one at a time in effective configuration order, and only
after built-in synchronization succeeds.

By default, `sbx sync` fetches guest branches to the host and pushes host
branches into the guest. `--fetch` or `--push` alone selects one direction.
Specifying both flags performs both directions in fetch-then-push order. Hooks
run after the selected direction or directions succeed.

LibreSBX runs hooks for managed, isolated Git workspaces at these boundaries:

| Reason | Trigger |
|---|---|
| `sync` | `sbx sync` |
| `post-run` | After an attached `sbx run` finishes |
| `post-exec` | After an attached `sbx exec` finishes |
| `pre-stop` | Before `sbx stop` |
| `pre-remove` | Before `sbx rm` |

Hooks do not run for live `--disable-git-isolation` workspaces, non-Git
workspaces, unmanaged sandboxes, or detached/background work.

The hook inherits the host environment, with these values supplied by
LibreSBX:

| Variable | Value |
|---|---|
| `LIBRESBX_GUEST_EXEC` | Executable for running a command in the existing guest |
| `LIBRESBX_SYNC_HOOK` | Configured name of the current hook |
| `LIBRESBX_SYNC_HOST_PROJECT` | Absolute host launch directory |
| `LIBRESBX_SYNC_GUEST_ROOT` | Absolute path of the corresponding guest workspace |
| `LIBRESBX_SYNC_TMPDIR` | Temporary host directory shared by the hooks in this synchronization |

The variables listed above are reserved for LibreSBX.

## Guest commands and file transfer

Pass the guest command and its arguments directly to `LIBRESBX_GUEST_EXEC`:

```sh
"$LIBRESBX_GUEST_EXEC" python -m pytest tests/unit
```

It forwards standard input, output, and error, and exits with the guest
command's status. Python hooks can use `libresbx.sync_client`:

```python
import os

from libresbx.sync_client import copy_from, copy_to, run

guest_root = os.environ["LIBRESBX_SYNC_GUEST_ROOT"]
run(("python", "-m", "pytest", "tests/unit"))
copy_from(f"{guest_root}/build/report.json", "./report.json")
copy_to("./settings.json", f"{guest_root}/settings.json")
```

`run()` accepts an argument sequence, waits for completion, and raises on a
nonzero status. `popen()` exposes a `subprocess.Popen` interface for streaming
or full-duplex protocols. `copy_from()` and `copy_to()` each transfer one file.

The executable
[Genie database synchronization example](../examples/sync-hooks/genie_db_sync.py)
is a complete hook for reconciling a project's host and guest Genie databases
with `genie db sync`. It handles a missing database on either side, uses
Genie's export mode for WAL-safe copies, and records both databases' physical
fingerprints after a successful reconciliation. At each supported reason it
first compares those fingerprints and skips the database round trip when
neither side changed. The guest database and its write-ahead log must each
be regular files of at most 256 MiB. Each guest read has a two-minute limit.
The supported reasons are `sync`, `post-run`,
`post-exec`, `pre-stop`, and `pre-remove`. The
example owns those database, staging, snapshot, and reconciliation decisions;
LibreSBX only supplies the synchronization boundary and guest-command
interface.

The host must provide a `genie` executable with `db sync` support. The hook
copies that executable into a persistent digest-addressed sandbox cache, uses
the exact host version to normalize supported older guest schemas, and compares
schema metadata before normalizing the host only when needed. It then performs
guest database export and apply. This keeps host and guest schema handling
consistent across Genie upgrades. When both databases exist, it reconciles
them bidirectionally: additions flow both ways and Genie's tombstones propagate
supported deletions. A shared mutable-row conflict fails the hook before it
exports or applies a reconciled image instead of choosing host authority.
Install the example at a stable trusted path, make it executable, and configure
it as:

```text
sync-hook genie-db /absolute/path/to/genie_db_sync.py
```

Use these interfaces rather than calling the sandbox provider directly.

## Configuration and ordering

`sync-hook` has this grammar:

```text
sync-hook NAME /absolute/path/to/executable
```

Add it to the global configuration or the project configuration printed by
`sbx --save`. Names must be unique within a configuration file. Hook order is
the effective configuration order.

Hooks in the global configuration apply to every project.

Global hooks establish the execution order. A project configuration can:

- replace a global hook by declaring `sync-hook` with the same name;
- remove a global hook with `no-sync-hook NAME`; or
- append a project-only hook by using a new name.

For example, given this global configuration:

```text
sync-hook test /opt/libresbx/test
sync-hook report /opt/libresbx/report
```

a project can keep the `test` position, replace its executable, and omit
`report`:

```text
sync-hook test /home/me/project-hooks/test
no-sync-hook report
```

Synchronization hooks require Microsandbox 0.6.6 or newer.

## Failure, limits, and trust

Built-in synchronization and hooks are not one transaction. If a hook fails,
LibreSBX stops before the next hook, but built-in synchronization and earlier
hooks may already have changed the host or guest. Repair the failure and retry
`sbx sync`; hooks should be idempotent or otherwise converge when repeated.

Each hook may run for up to 300 seconds and may write up to 65,536 bytes to
each of stdout and stderr. Exceeding a limit fails the hook. A hook must finish
its work before exiting; detached or surviving background work is unsupported.

Hook executables and configuration are trusted host-side code and state. The
guest, guest command output, diagnostics, and files copied from the guest are
untrusted. Validate guest-derived data before using or publishing it on the
host.

Keep the host `msb` binary, hook executables and their configuration outside
paths that the guest can write to. LibreSBX rejects hooks whose trusted files
are reachable through such an exposure.
Use single-link files for hooks and their configuration when sharing a writable
directory on the same filesystem. An additional hard link could give the guest
write access to a trusted file.
