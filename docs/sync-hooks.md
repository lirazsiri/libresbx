# Synchronization hooks

Synchronization hooks run your host-side automation after LibreSBX
synchronizes an isolated Git workspace. A hook can run commands in the
existing sandbox and move results between the guest and host without adding
that workflow to LibreSBX itself.

## Start with one guest command

This hook runs `make test` in the guest:

```sh
#!/bin/sh
set -eu

test "${1-}" = sync
"$LIBRESBX_GUEST_EXEC" make test
```

Save it somewhere on the host, make it executable, and note its absolute path:

```bash
chmod +x /absolute/path/to/after-sync
```

From the directory where you launched the sandbox, ask LibreSBX to create and
print the current project's configuration file:

```bash
sbx --save
$EDITOR /the/path/printed/by/sbx
```

Add the hook:

```text
sync-hook test /absolute/path/to/after-sync
```

Now `sbx sync` performs its built-in Git synchronization and then invokes:

```text
/absolute/path/to/after-sync sync
```

The hook's working directory is the host directory from which the sandbox was
launched. If you launched from a subdirectory of a Git worktree, it is that
subdirectory.

## Run commands and copy files

`LIBRESBX_GUEST_EXEC` is the hook's interface to the existing guest. Put it
before the command and pass each guest argument separately:

```sh
"$LIBRESBX_GUEST_EXEC" python -m pytest tests/unit
```

For Python hooks, `libresbx.sync_client` provides the same interface in a more
convenient form:

```python
import os

from libresbx.sync_client import copy_from, copy_to, run

guest_root = os.environ["LIBRESBX_SYNC_GUEST_ROOT"]
run(("python", "-m", "pytest", "tests/unit"))
copy_from(f"{guest_root}/build/report.json", "./report.json")
copy_to("./settings.json", f"{guest_root}/settings.json")
```

`run` waits for the guest command and raises if it fails. Use `popen` when you
need streaming or two-way standard I/O. `copy_from` and `copy_to` each copy
one file.

The executable
[shell, Python, and multi-round examples](../tests/fixtures/sync_hooks) show
longer workflows. Use the generated helper or the Python conveniences for all
guest operations; hooks do not call the sandbox provider directly.

## Use synchronization context

Most hooks need only `LIBRESBX_GUEST_EXEC`. When a hook needs paths or needs to
distinguish an explicit sync from an automatic one, LibreSBX also sets:

| Variable | Use it for |
|---|---|
| `LIBRESBX_SYNC_HOST_PROJECT` | The absolute host launch directory |
| `LIBRESBX_SYNC_GUEST_ROOT` | The corresponding absolute guest workspace |
| `LIBRESBX_SYNC_REASON` | Why synchronization is happening |
| `LIBRESBX_SYNC_HOOK` | The configured name of the current hook |
| `LIBRESBX_SYNC_TMPDIR` | Host scratch space shared by this hook sequence |

The reason is one of:

| Value | Trigger |
|---|---|
| `explicit` | `sbx sync` |
| `post-run` | An attached `sbx run` finishes |
| `post-exec` | An attached `sbx exec` finishes |
| `pre-stop` | Before `sbx stop` |
| `pre-remove` | Before `sbx rm` |

Hooks otherwise inherit the host environment. LibreSBX owns every
`LIBRESBX_SYNC_*` variable and `LIBRESBX_GUEST_EXEC`; do not set or repurpose
them yourself.

## Share and override hooks

Put hooks in the global configuration when every project should use them:

```text
~/.config/libresbx/config
```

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

Names must be unique within each configuration file, and executable paths must
be absolute.

## Know when hooks run

Hooks run one at a time, in effective configuration order, after built-in Git
synchronization succeeds. They apply to LibreSBX-managed isolated Git
workspaces. They do not run for live `--disable-git-isolation` workspaces,
non-Git workspaces, unmanaged sandboxes, or detached/background work.

Synchronization hooks require Microsandbox 0.6.6 or newer.

## Make retries safe

Built-in synchronization and hooks are not one transaction. If a hook fails,
LibreSBX stops before the next hook, but built-in synchronization and earlier
hooks may already have changed the host or guest. Repair the failure and retry
`sbx sync`.

Design each hook to converge on the same result when it runs again. When
publishing a file, for example, write to a temporary path, validate the result,
and rename it into place only after it is complete.

Each hook may run for up to 300 seconds and may write up to 65,536 bytes to
each of stdout and stderr. Exceeding a limit fails the hook. A hook must finish
its work before exiting; detached or surviving background work is unsupported.

## Keep the trust boundary clear

Hook executables and configuration are trusted host-side code and state. The
guest, guest command output, diagnostics, and files copied from the guest are
untrusted. Validate guest-derived data before using or publishing it on the
host.

Keep hook executables and their configuration outside host paths that you
explicitly expose as guest-writable. LibreSBX rejects hooks whose trusted files
are reachable through such an exposure.
