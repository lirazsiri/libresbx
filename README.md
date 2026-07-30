# LibreSBX

LibreSBX runs coding agents and ordinary commands in isolated sandboxes. By
default, it uses a persistent, hardware-isolated
[Microsandbox](https://github.com/superradcompany/microsandbox) microVM.

`libresbx` is also installed as a convenience alias. The examples use `sbx`.

In KVM mode, a conventional Git worktree is copied into a private persistent
workspace by default. Coding agents can edit and commit there without a live
write path into the host checkout. Treat returned commits as untrusted until
you review them. LibreSBX never falls back to running a command directly on
the host.

## Install

Microsandbox mode requires Linux x86-64, access to `/dev/kvm`, and
Microsandbox CLI 0.5.3 or newer:

```bash
curl -fsSL https://install.microsandbox.dev | sh
msb doctor
```

Earlier versions have a host-bind ownership bug that can make mounted project
directories appear owned by root to non-root image users.

Detachable terminal sessions additionally require `dtach` 0.9 in the selected
guest image; a host installation does not satisfy this capability. LibreSBX
probes the guest before starting a detachable workload and never installs
packages into an image automatically. For a custom Debian-derived image, add
`RUN apt-get update && apt-get install -y --no-install-recommends dtach` to a
trusted LibreSBX template (with the cleanup appropriate for that image), or
omit `--detachable`. Detachable sessions retain a live PTY but no historical
output while disconnected.

Install LibreSBX and its manual from this repository:

```bash
make install
```

This installs the commands and refreshes `man sbx` under `~/.local`. If you
install the command directly with `pipx install .`, run `make install-man` as
well.

## Quick start

```bash
sbx codex                          # run Codex in the current directory
sbx -t codex /bin/bash             # open an interactive shell in the Codex sandbox
sbx path/to/project codex          # run Codex in the provided project directory
sbx python3 script.py              # run a command in the current directory
sbx path/to/project python3 script.py
                                   # run a command in the provided project directory
sbx path/to/project                # open a shell in the provided project directory
sbx --no-net npm test              # run without network access
sbx --dry-run command arg          # preview without starting anything
sbx --cpus 4 --memory 8G --save    # make these options sticky for this project
```

`--save` updates the current project's configuration and exits without starting
a sandbox. Later commands in that project reuse the saved options; explicit
command-line options still take precedence.

Managed invocations have the form:

```text
sbx [DIRECTORY] [COMMAND [ARG...]]
```

`DIRECTORY` is the host directory to run in. Otherwise, LibreSBX uses the
current directory. The remaining arguments are the command and its arguments.

If only `DIRECTORY` is provided, its associated template entrypoint is used
when configured. Otherwise LibreSBX opens `$SHELL` when the guest provides it,
falling back to `/bin/bash` and then `/bin/sh`.

The guest workspace is writable. For a supported Git worktree it is an
isolated copy. `--disable-git-isolation` instead live-mounts the host
Git worktree, so guest changes directly affect the host. Non-Git directories
also use a live host mount. Live workspaces appear at
`/sandboxed/<directory-name>`, while isolated Git workspaces appear at
`/sandboxed-git/<repository-name>`. A launch from a nested directory preserves
that relative path inside the workspace. Network access is allowed unless
`--no-net` is set.

LibreSBX keeps a host-side Git seed only for creating an isolated workspace.
Direct synchronization never reads the seed; it fetches guest branches directly
into sandbox-owned remote-tracking refs in the host repository. The default
`--git-seed-mode fast` uses Git's local clone optimization, sharing immutable
object files with the source repository when the filesystem supports hard
links. `--git-seed-mode hardened` copies the reachable object graph into a fully
independent seed. The hardened mode uses more creation time and disk space, but
source-side in-place object corruption cannot affect it. Seed mode is saved by
`--save` and is part of sandbox identity.

After managed workloads, LibreSBX automatically mirrors guest branches into
remote-tracking refs in the host repository. Guest branches already merged
into guest `main`, or already reachable from a host local branch, are omitted.
The host checkout and local branches are left unchanged.

Managed run options must appear before the project or workload. This includes
an explicit `run`: use `sbx --no-net run codex`, not
`sbx run --no-net codex`. For Docker-style compatibility, `--name`, `--force`,
`--new`, `--cpus`, and `--memory` are also accepted immediately after `run`.

Options that can be saved:

| Option | Purpose |
|---|---|
| `-b`, `--bind PATH` | Add another writable host path |
| `-r`, `--ro-bind PATH` | Add a read-only bind or private microVM copy |
| `-c`, `--cpus COUNT` | Set virtual CPUs |
| `-m`, `--memory SIZE` | Set memory, such as `4G` |
| `-a`, `--autostop` / `-k`, `--keepalive` | Stop the reusable microVM after the session, or leave it running |
| `-e`, `--env NAME=VALUE` | Set an environment value |
| `-t`, `--template NAME` | Prepare the sandbox with a template |
| `-g`, `--git-seed-mode MODE` | Use `fast` (default) or `hardened` Git seed creation |
These options may be used for one run or saved for the current project:

```bash
sbx --cpus 4 codex
sbx --cpus 4 --save
```

Options for one run:

| Option | Purpose |
|---|---|
| `--name SELECTOR` | Select an existing sandbox for this managed run |
| `--force` | With `--name`, use the sandbox's stored workspace mode |
| `--new` | Create a distinct fresh sandbox |
| `--disable-git-isolation` | Live-mount the host Git worktree instead of creating an isolated copy |
| `--disable-credential-isolation` | Live-mount Codex or Claude host credentials |
| `-d`, `--dry-run` | Preview without acquiring resources |
| `-v`, `--verbose` | Show template preparation commands |

`-s`, `--save` saves the explicitly supplied options and exits without starting
a sandbox. `-h`, `--help` displays help and exits. Other commands have their
own options; for example, `-v` means
`--verbose` for `sbx ls`, while `-it` belongs only to `sbx exec`.

Run `sbx --help`, `sbx help COMMAND`, or `man sbx` for the full command
reference.

## Command model

LibreSBX has a small set of explicit commands: `run`, `ls`, `sessions`,
`attach`, `exec`, `sync`, `stop`, `rm`, `cp`, `version`, `diagnose`
(alias: `doctor`), and `help`.

If the first word is not one of those commands, LibreSBX treats the whole line
as a workload to run. These pairs are equivalent:

```text
sbx python3 script.py     = sbx run -- python3 script.py
sbx codex                 = sbx run codex
sbx claude                = sbx run claude
```

`codex` and `claude` are built-in template names, not additional top-level
commands.

## Host clipboard paste

On a local Linux desktop, LibreSBX can turn Ctrl+V into guest-readable image or
copied-file paths for a managed Codex or Claude session. The bridge activates
only when all four resolved-plan conditions are true: the agent is exactly
`codex` or `claude`; terminal mode is enabled; the command is nonempty; and the
basename of its first word is exactly the selected agent. A command override
such as `sbx -t codex /bin/bash` or the corresponding Claude override
therefore does not activate it.

Install `wl-paste` from `wl-clipboard` for Wayland, or `xclip` for X11.
LibreSBX supports copied local files and directories advertised as
`text/uri-list` or `x-special/gnome-copied-files`, and clipboard images
advertised as `image/png`. Each literal Ctrl+V outside an ordinary bracketed
text paste starts one discovery-and-fetch transaction. There is no polling,
no fan-out, and no watcher, clipboard history, or background daemon.

For that one key-triggered transaction, LibreSBX uses `msb copy` sequentially
and only for the active named sandbox, then inserts one generated safe
`/tmp/pasted-<6-hex-code>-...` path per successful item. Copied files and
directories retain a recognizable sanitized source basename without host
directory information; clipboard PNG bytes use a generated PNG name. Successful
guest files remain until that sandbox's `/tmp` is cleared by its normal lifetime;
temporary host PNG staging is removed after the copy attempt. No display,
Wayland, or X11 socket is exposed to the guest.

Partial file-list failures insert every successful sibling path in clipboard
order. If no copy succeeds—including an empty or unsupported clipboard, a
missing reader, a malformed list, or a read/staging/copy failure—LibreSBX
silently forwards the original Ctrl+V so the agent's native behavior remains
available. Provider output and clipboard bytes never become prompt input.

Child stdout and stderr remain connected directly to the host terminal; only
stdin passes through the input-only PTY shim, so rapidly updating TUI output
does not take an extra relay hop. Ordinary bracketed text paste,
redirected/noninteractive input, non-agent and generic commands, command
overrides, `sbx exec`, and `sbx cp` remain unchanged. Host clipboard transfer
is not supported on macOS, Windows, or remote hosts.

## Sandbox reuse

LibreSBX reconnects to a persistent sandbox for the launch directory instead
of replacing it. If that directory has several sandboxes, the most recently
created one with the requested Git-isolation mode is selected. A new sandbox
is created only when the directory has none in that mode.

For a managed run (including the implicit top-level `run`), use
`--name SELECTOR` before the workload to select an existing sandbox:

```bash
sbx --name 7486 codex
sbx run --name 7486 codex
```

The selector matches a sandbox name or name fragment. A globally unique match
works from any directory. If the fragment has several global matches, exactly
one match belonging to the current launch directory disambiguates it;
otherwise LibreSBX reports the matching names and asks for a more specific
selector. By default, the selected sandbox must match the workspace mode
requested by the current directory and `--disable-git-isolation`. On a
mismatch, LibreSBX reports both modes. Add `--force` to make the named sandbox
authoritative and use its existing workspace configuration:

```bash
sbx --name 7486 --force codex
```

`--force` requires `--name`. It overrides only the workspace-mode check;
Codex credential-boundary and agent-toolchain checks still apply.

This option still starts the requested managed workload; it is not a general
way to run a command inside an existing sandbox. For that, use `sbx exec` with
the sandbox's full name or a unique name fragment.

Pass `--new` when you intentionally want another fresh sandbox, even if the
launch directory already has one:

```bash
sbx --new codex
sbx --new --disable-git-isolation run codex
```

`--name` and `--new` are mutually exclusive invocation options and cannot be
saved.

CPU, memory, image, template, mount, and network options configure a newly
created sandbox. Reconnecting preserves the selected sandbox's existing
configuration and private state.

`--autostop` and `--keepalive` are opposite controls for one lifecycle policy.
The effective value is selected in this order: command line, project
configuration, global configuration, then the default (`keepalive`). Save
`autostop` to stop a sandbox after each command, or save `keepalive` in a
project to override a global `autostop`. On exit, a managed run that leaves its
sandbox running prints `# Microsandbox ID: NAME` for later selection with
`--name`.

## Detachable terminal sessions

Detachable terminals are opt-in for interactive managed runs and `exec`:

```bash
sbx --detachable codex
sbx exec --detachable -it devbox -- bash
```

Press Ctrl-P Ctrl-Q to return to the host without terminating the workload.
This sequence is interpreted only while LibreSBX owns the terminal attachment;
ordinary input, Ctrl-C, and host job control keep their usual meanings. Several
independent detachable sessions may run concurrently in one sandbox, sharing
its filesystem and process space while retaining separate PTYs and shell state.

List and reconnect to them with:

```text
sbx sessions [SELECTOR]
sbx attach [SELECTOR [SESSION]]
```

`sessions` defaults to sandboxes launched from the current directory; use `/`
to list every sandbox. With neither argument, `attach` first tries to select the
only sandbox for the current directory, then the only sandbox globally. With a
sandbox but no session, exactly one live detachable session must exist.
Sandbox and session selectors accept exact names or unique fragments, and
ambiguity is reported rather than guessed.

LibreSBX runs bare `dtach` inside the guest. It does not start tmux or screen,
does not add an inner prefix key, and works normally when `sbx` itself is run
inside a host tmux session. The attachment relays the live PTY, raw terminal
bytes, and window-size changes. `dtach` asks the application to redraw after
reattach, but it supplies no historical scrollback; use the outer terminal or
host tmux scrollback if history matters.

Detaching preserves the live guest process, not the sandbox independently of
its container lifetime. The session remains available only while its process
and sandbox survive; runtime loss or forced termination can end it. Ordinary
`sbx stop` and unforced `sbx rm` refuse while a detachable session is live.
`sbx rm --force` terminates live sessions. A live session keeps the sandbox
active even when the configured policy is `autostop`. Autostop is reconsidered
only after the last live session exits and required Git synchronization and
reconciliation finish.

For an isolated Git workspace, explicit `sync` reports that synchronization
is deferred while a detachable workload is live. Retry after it exits. If an
ended session is shown as pending, run `sbx sessions SELECTOR` to reconcile it,
then retry `sbx sync SELECTOR`; do not bypass coordination with raw `msb`
lifecycle commands. `sbx rm --force SELECTOR` explicitly terminates live
sessions, waits for their cleanup, performs final synchronization, and then
removes the sandbox.

The selected image must already provide compatible `dtach` 0.9. LibreSBX probes
this capability before starting a detachable workload and never installs it.
Add `dtach` in a trusted custom template as described under
[Install](#install), or omit `--detachable`.

## Isolated Git workspace

When you launch from a supported Git worktree, LibreSBX gives the sandbox its
own writable snapshot. Work normally inside it: edit files, create branches,
and commit. Those changes do not modify the host checkout. Review returned
commits before importing them, just as you would review any untrusted change.

The snapshot includes everything under the repository directory, including
untracked and ignored files. Do not keep secrets there if the sandbox should
not receive them. Paths supplied with `--bind` are separate live host mounts
and remain directly writable.

LibreSBX returns changed branches after managed `run` and `exec`, and before
managed `stop` and `rm`. It mirrors them directly into remote-tracking refs in
the host repository, while leaving the host checkout and local branches
unchanged. The usual prefix is `sbx`; if that name is already occupied,
LibreSBX allocates a collision-free variant and prints the selected
`refs/remotes/...` namespace.

```bash
git branch -r
git log sbx/main
git diff HEAD..sbx/main
```

Use the printed prefix in place of `sbx` when LibreSBX selected a variant.
Force-updated guest branches move the corresponding remote-tracking refs.
Deleted guest branches remove them, as do guest branches once merged into
guest `main`. Successful sandbox removal leaves the last returned refs
available for review. Before removal, LibreSBX also refuses an isolated Git
worktree with uncommitted Git changes. Commit wanted work to a
branch first, or use `sbx rm --force SELECTOR` to discard it explicitly. Ignored
files do not affect this Git cleanliness check. If synchronization or the
cleanliness check fails, LibreSBX refuses to stop or remove the sandbox so the
work is not silently discarded; a failed runtime removal likewise retains its
isolated state and returned refs.

Automatic lifecycle return is one-way: it publishes guest branches after
managed `run` and `exec`, and before managed `stop` and `rm`. To explicitly
exchange committed branches in both directions with an existing isolated
sandbox, use:

```bash
sbx sync [SELECTOR]
```

`SELECTOR` may be an exact sandbox name, a unique name fragment, or its existing
launch directory. When omitted, it defaults to the current directory and must
match exactly one sandbox. Run `sbx ls /` to discover an exact name when needed.

The outbound direction runs first and uses the same shipped filtering as
automatic return: eligible guest branch tips are published into that sandbox's
allocated host remote-tracking namespace. Run `git branch -r`, then use the
exact concrete prefix printed by synchronization. The usual prefix is `sbx`;
for example, review or merge `main` with `git log sbx/main` or
`git merge sbx/main`. Substitute a printed collision-free prefix such as
`sbx-<hex>` when one was allocated. The inbound direction then
replaces the reserved guest `host/*` remote-tracking namespace with the host's
local branch tips. Neither direction checks out, merges, or rebases anything,
and neither changes an index, worktree, or local branch. In the guest, merge a
host branch manually with `git merge host/branch`.

The two directions are not globally atomic. If one fails, LibreSBX reports and
retains the known partial results; a safe retry converges both owned
namespaces. A running workload and sandbox remain running. A stopped sandbox is
temporarily started and LibreSBX makes one attempt to restore it; if restoration
cannot be confirmed, its runtime state is reported as uncertain and it may
remain running. Synchronization exchanges committed branch tips only: it does
not transfer tags or uncommitted files, index state, or worktree changes.

### Synchronization hooks

Trusted host integrations can extend `sbx sync` with executable hooks while
keeping guest execution inside the existing sandbox. Hooks apply only to
eligible managed isolated Git workspaces. They do not run for live
`--disable-git-isolation` workspaces, non-Git workspaces, unmanaged sandboxes,
or detached/background work. Hook execution requires canonical Microsandbox
0.6.6 or newer (`msb --version` must print exactly `msb MAJOR.MINOR.PATCH`
followed by one newline, with no stderr).

Configure hooks with absolute host paths:

```text
sync-hook shell-example /absolute/path/to/shell_hook.sh
sync-hook python-example /absolute/path/to/python_hook.py
```

Hooks run sequentially in configuration order after built-in Git
synchronization succeeds. Global hooks establish ordered slots. A project hook
with the same name replaces that slot, `no-sync-hook NAME` removes a global
slot, and new project names append in project order. Hook names are unique in
each file. The hook is invoked as `EXECUTABLE sync`, with its CWD set to the
canonical host project.

The canonical host project is the stored launch directory: the real, absolute
directory from which the managed sandbox was originally launched (including a
launched subdirectory, rather than merely its Git worktree root). To add hooks
to that project's configuration, return to that directory, ask LibreSBX to
print and create the project configuration path, then edit exactly the printed
path:

```bash
cd /the/stored/launch/directory
sbx --save
$EDITOR /the/path/printed/by/sbx
```

Each hook receives:

| Environment | Meaning |
|---|---|
| `LIBRESBX_SYNC_REASON` | `explicit`, `post-run`, `post-exec`, `pre-stop`, or `pre-remove` |
| `LIBRESBX_SYNC_HOOK` | Current configured hook name |
| `LIBRESBX_SYNC_HOST_PROJECT` | Canonical absolute host project path |
| `LIBRESBX_SYNC_GUEST_ROOT` | Absolute corresponding guest workspace root |
| `LIBRESBX_SYNC_TMPDIR` | Private host scratch directory for this hook sequence |
| `LIBRESBX_GUEST_EXEC` | Absolute generated executable; run it followed by the exact guest argv |

Hooks inherit the trusted host environment. Before launch, LibreSBX removes
every caller-provided `LIBRESBX_SYNC_*` variable plus
`LIBRESBX_GUEST_EXEC`, then writes the reserved values above; caller values
cannot override them.

Shell hooks call `"$LIBRESBX_GUEST_EXEC" COMMAND [ARG...]`. Python hooks can
import the shipped `libresbx.sync_client` `run`, `popen`, `copy_to`, and
`copy_from` conveniences. The standalone examples in
[`tests/fixtures/sync_hooks`](tests/fixtures/sync_hooks) show both forms plus a
multi-round, Genie-shaped plan/merge/apply integration. Hooks must not invoke a
guest command through any other interface.

The host hook, generated wrapper, hook executable, and hook configuration are
trusted host-side code and state. The guest runtime, guest filesystem,
processes, command output, and copied guest data are untrusted. Validate guest
data before using it on the host. Copying is ordinary stdin/stdout streaming:
use temporary files and rename at each destination when atomic publication is
needed.

Built-in Git synchronization and hooks are not one global transaction. Hooks
own atomicity, idempotent convergence, and retry policy. A failed or timed-out
hook stops later hooks, reports that effects may be partial, and may retain
changes already made by the built-in phase or earlier hooks. Retrying `sbx sync` is
supported, so hooks should converge when invoked repeatedly. Each hook has a
300-second wall timeout and may emit at most 65,536 bytes on stdout and 65,536
bytes on stderr. Timeout or overflow fails that hook, skips later hooks,
reports partial effects once execution started, terminates the owned process
group and active guest command, and removes the private scratch directory.
Detached or surviving background work is unsupported.

If LibreSBX cannot isolate a repository, it refuses to launch and explains why.
Use `--disable-git-isolation` only when you accept direct host writes: it live-mounts
the host worktree, so sandbox changes affect it immediately. The option applies
to one invocation and cannot be saved. Non-Git directories are also live
mounted. In either live mode, treat the whole workspace as writable; any
best-effort protection of known configuration files is not a security boundary.

## Configuration

The simplest way to keep settings for the current project is `--save`:

```bash
sbx --cpus 4 --memory 8G --no-net --save
```

LibreSBX prints the file it updated. Later commands in the same project use
those defaults. Options supplied on the command line still win.

LibreSBX uses `$XDG_CONFIG_HOME` as its configuration home when set, otherwise
`~/.config`. To set defaults for every project, create:

```text
~/.config/libresbx/config
```

A configuration file contains one setting per line:

```text
# Defaults for every project
no-net
cpus 4
memory 8G
autostop
ro-bind /data/reference
env NODE_ENV=development
template dev
git-seed-mode fast
```

Available settings:

| Setting | Purpose |
|---|---|
| `no-net` | Block network access |
| `bind PATH` | Add a writable host path |
| `ro-bind PATH` | Add a read-only bind or private microVM copy |
| `cpus COUNT` | Set virtual CPUs |
| `memory SIZE` | Set memory |
| `autostop` | Stop the reusable KVM sandbox after each session |
| `keepalive` | Keep it running after each session |
| `env NAME=VALUE` | Set an environment value |
| `template NAME` | Select a template from the next section |
| `git-seed-mode MODE` | Use `fast` (default) or `hardened` Git seed creation |
| `sync-hook NAME /absolute/executable` | Add or replace an ordered trusted host synchronization hook |
| `no-sync-hook NAME` | Project only: remove an inherited global hook |

Command-line settings override project settings, which override global
settings; when none specifies lifecycle behavior, the default is `keepalive`.
Both `sbx --autostop --save` and `sbx --keepalive --save` write the project
configuration, never the global file.

Environment values are stored as plain text. Do not save bearer tokens or
other secrets in configuration files.

## Templates

A template is a named, Dockerfile-like recipe for a Microsandbox: which image
to boot, what to copy or run while preparing it, and what to run by default.
Templates prepare Microsandbox environments.

The first word of a command is looked up as a template name before anything
else. `sbx claude` looks up a template named `claude`; if found, its
`ENTRYPOINT` runs (with any trailing arguments appended). Two templates ship
built in, `claude` and `codex`, so this works with no configuration at all.
When present, the built-ins privately copy Codex's global
`~/.codex/AGENTS.md` or Claude Code's global `~/.claude/CLAUDE.md` into the
sandbox. Changing that memory selects a new sandbox with the updated copy.
The built-ins also configure a fresh sandbox with only the host's effective
Git `user.name` and `user.email`, when set. A Git workspace uses its effective
repository identity, including local overrides; a non-Git workspace uses the
host's global identity. LibreSBX does not copy other Git configuration,
credentials, signing settings, helpers, aliases, or URL rules. Changing the
host identity selects a new sandbox, while reconnecting does not overwrite
identity changes made inside an existing sandbox.
If the first word isn't a known template name, it's treated as a literal
command instead, run against whatever template your project or global config
selects by default (or a plain fallback image if none is configured).

### Create your first template

Create a template named `dev`:

```bash
mkdir -p ~/.config/libresbx/templates
cat > ~/.config/libresbx/templates/dev <<'EOF'
FROM node:22-bookworm
RUN corepack enable
ENV NO_UPDATE_NOTIFIER=1
ENTRYPOINT ["npm", "--version"]
EOF
```

Preview it before running anything:

```bash
sbx --template dev --dry-run true
```

Then use it:

```bash
sbx dev              # runs npm --version, per its ENTRYPOINT
sbx --template dev /bin/sh   # same image/setup, but /bin/sh replaces ENTRYPOINT
```

Save it as the default for the current project:

```bash
sbx --template dev --save
```

### Where templates live

Named templates are looked up in this order:

1. `<project config dir>/templates/<name>` (project-local)
2. `<configuration home>/libresbx/templates/<name>` (global; configuration
   home is defined above and normally means `~/.config`)
3. The two built-in `claude`/`codex` templates

A project-local or global template named `claude` or `codex` overlays that
built-in template. If it omits `FROM`, it keeps the corresponding built-in
image and managed agent behavior while applying its own `COPY`, `RUN`, `ENV`,
and `ENTRYPOINT` instructions. LibreSBX validates and exposes a compatible
local Linux x86-64 agent installation through a read-only mount first, then
executes the overlay's preparation. If the local agent is missing or
incompatible, LibreSBX performs the built-in network
installation before the overlay's preparation. Do not add an agent
self-install or update command to such an overlay.

An explicit `FROM` makes a `claude` or `codex` template standalone: it uses
the selected image without automatic host-agent mounting or network fallback.
Other custom templates remain standalone.

You can also select a file explicitly:

| Selector | Meaning |
|---|---|
| `dev` | The named template `dev`, resolved through the lookup order above |
| `./dev` | A template file in the current project |
| `/opt/libresbx/dev` | A template at an absolute path |

Template names do not use filename extensions, but they may contain a colon
(`claude:variant` is a valid name). A selector beginning with `docker/` is
always a raw OCI image reference and skips template lookup. Other unmatched
names are also tried as raw image references and handed to Microsandbox to pull
as needed.

The template directory contains templates only. Keep files used by `COPY`
elsewhere and refer to them with an absolute path or a path beginning with
`~/`.

LibreSBX also supports default template files, used when a command's first
word isn't a recognized template name. A project default takes precedence
over the global default. Use `--template NAME --save` instead of editing the
project default path by hand. The complete location and precedence reference
is in `man sbx`.

### Template configuration file format

Template configuration files use a small subset of Dockerfile syntax:

```text
FROM image[:tag][@sha256:<64-hex-digit-digest>]
INCLUDE fragment-name
COPY /absolute/host/path /absolute/guest/path
RUN shell command
RUN --verbose shell command
ENV NAME=value
ENTRYPOINT ["executable", "fixed-argument"]
```

Blank lines and lines beginning with `#` are ignored. Instruction names are
case-sensitive.

#### `FROM`

Selects the sandbox image:

```text
FROM node:22-bookworm
FROM node@sha256:175215a1f306ed5df592434b99cc2019f70624373fe49cb659240a618a846aed
```

A digest is optional; give one for a reproducible pin, or a bare tag to track
upstream. `FROM` may appear at most once. In a named `claude` or `codex`
overlay, omit it to retain the corresponding managed built-in template. Other
templates that omit it use LibreSBX's default image, `$SBX_DEFAULT_IMAGE` if
set, else a plain `node:22-bookworm`.

#### `INCLUDE`

Includes one reusable fragment at that position:

```text
INCLUDE common
```

A template may contain at most one top-level `INCLUDE`. The fragment name is
resolved first in `<project config dir>/templates/`, then in
`<configuration home>/libresbx/templates/`; built-in templates are not
fragments. A fragment may contain only `COPY`, `RUN`, and `ENV`. It may not
contain `FROM`, `ENTRYPOINT`, or another `INCLUDE`.

LibreSBX composes the fragment while parsing the template. Included `RUN`
instructions keep their position relative to surrounding top-level `RUN`
instructions, while `COPY` still happens during sandbox creation and `ENV`
still applies when commands execute. The effective semantic digest covers the
composed instructions, so moving an unchanged fragment or changing comments
alone does not select a new sandbox.

Managed `claude` and `codex` overlays may use `INCLUDE` and remain managed when
they omit `FROM`, just like other no-`FROM` overlays.

#### `COPY`

Copies a file or directory into the sandbox:

```text
COPY ~/projects/shared/settings.json /workspace/settings.json
COPY "/home/alice/reference data" "/opt/reference data"
```

The source must be an absolute host path or begin with `~/`. The destination
must be absolute inside the sandbox. Symlinks and overlapping destinations are
rejected.

The copy is made when a sandbox is first prepared. It is not refreshed when
LibreSBX reconnects to that sandbox. Changing the template or copied source
selects a new sandbox.

#### `RUN`

Runs a shell command while preparing a new sandbox:

```text
RUN apt-get update && apt-get install -y ripgrep
RUN printf '%s\n' "setup complete"
```

Everything after `RUN` is passed to `/bin/sh -c`. Commands run in order and
must all succeed before the requested workload starts. Completed setup is
reused when LibreSBX reconnects to the same sandbox.

Add `--verbose` immediately after `RUN` to print the instruction and stream its
output to host stderr while it runs:

```text
RUN --verbose npm install --global some-package@latest
```

Ordinary `RUN` output remains quiet on success and is included when the
instruction fails. The per-instruction option is independent of the CLI's
`--verbose` option, which announces preparation commands without exposing all
of their output. Adding or removing `RUN --verbose` does not select a new
sandbox because it changes feedback, not prepared guest state.

#### `ENV`

Sets one environment value for every command run against this template:

```text
ENV NO_UPDATE_NOTIFIER=1
```

One `NAME=value` assignment per `ENV` line; repeat the instruction for more
than one value. A name may not be set twice in the same template.

#### `ENTRYPOINT`

Sets the command used when none is supplied, as a JSON array:

```text
ENTRYPOINT ["npm", "--version"]
```

With that template named `dev`:

```bash
sbx dev                       # runs: npm --version
sbx dev --json                # runs: npm --version --json
sbx --template dev /bin/bash  # replaces the default command
```

With no `ENTRYPOINT` and no command, LibreSBX opens an interactive shell.
`ENTRYPOINT` may appear once. Changing it does not create a new sandbox;
changing `FROM`, `COPY`, `RUN`, or `ENV` does.

### Quoting and safety

`FROM`, `COPY`, and `ENV` support shell-like quoting for spaces, but do not
expand shell commands or variables. `ENTRYPOINT` uses JSON. `RUN` uses shell
syntax.

Templates are trusted configuration. `COPY` can disclose host files, and `RUN`
can execute arbitrary commands with the writable project, available network,
and credentials exposed to that sandbox. Review a template before using it.

## Docker Sandbox-style commands

LibreSBX supports a practical subset of Docker Sandbox commands without
requiring Docker:

| Command | Purpose |
|---|---|
| `sbx run ...` | Run a named template or arbitrary command |
| `sbx ls [OPTIONS] [SELECTOR]` | List sandboxes for the current directory by default |
| `sbx sessions [OPTIONS] [SELECTOR]` | List detachable sessions for the current directory by default |
| `sbx attach [SELECTOR [SESSION]]` | Reattach one live detachable terminal session |
| `sbx exec ...` | Execute a command in a sandbox |
| `sbx sync [SELECTOR]` | Synchronize one managed isolated workspace; defaults to the current directory |
| `sbx stop [SELECTOR]` | Stop sandboxes for the current directory by default; refuses live detachable sessions |
| `sbx rm [--force] SELECTOR` | Remove selected sandboxes; unforced removal refuses live detachable sessions, while `--force` terminates them |
| `sbx cp ...` | Copy between the host and a sandbox |
| `sbx version` | Show version information |
| `sbx diagnose` (alias: `sbx doctor`) | Check local prerequisites |

Examples:

```bash
sbx ./project codex --model gpt-5
sbx run -- python3 -m pytest -q
sbx ls --json
sbx ls /                       # List sandboxes from every directory
sbx exec /bin/bash             # Use the sole sandbox for this directory
sbx sessions /
sbx attach devbox
sbx exec -e TERM -w /workspace devbox -- bash
sbx sync devbox
sbx stop devbox
sbx rm --force devbox
sbx cp ./report.txt devbox:/workspace/report.txt
```

`sbx exec` runs an arbitrary command inside an existing sandbox. When the
current directory has exactly one sandbox, the selector may be omitted:
`sbx exec /bin/bash`. Otherwise, a selector resolves the ambiguity and may be
the full sandbox name, a unique name fragment, or an existing launch directory
matching exactly one sandbox.
Without `--`, the first operand is tried as a selector and becomes the first
command word when it matches no sandbox; use `sbx exec -- COMMAND [ARG...]` to
omit the selector explicitly. Ambiguous selectors are rejected with the
matching names. When stdin and stdout are terminals, `claude` and `codex`
commands automatically allocate an interactive terminal, as do bare `bash`,
`fish`, `sh`, and `zsh` commands. Explicit `-i`, `-t`, or `--no-tty` options
take precedence. Use `--no-tty` for scripted agent commands, or
`sbx exec -it SELECTOR -- COMMAND` to request an interactive terminal explicitly.

For `exec`, `ls`, `stop`, and `rm`, a selector may be a sandbox name fragment or
an existing directory. A directory selects sandboxes launched from that
directory; `.` means the current directory, and `/` selects sandboxes from all
directories. `exec` defaults to the current directory and requires exactly one
match. `ls` and `stop` also default to `.`.
Because removal is destructive, `rm` always requires an explicit selector and
rejects multiple matches unless `--force` is supplied. It also rejects
uncommitted Git changes in an isolated workspace unless `--force` explicitly
permits discarding them.

The default list is a `NAME IMAGE STATUS CREATED` table like `msb list`.
`STATUS` combines VM, workload, and Git information:

| Example | Meaning |
| --- | --- |
| `Running` | The VM is running. |
| `Running 1` | One workload is active. |
| `Running*` | The VM is running with known uncommitted Git changes. |
| `Running 1*` | One workload is active, with known uncommitted Git changes. |
| `Stopped` | The VM is stopped. |

A number after `Running` is the known active workload count. No number means
the count is unavailable, not necessarily zero. Counts are shown only for
`Running`. A trailing `*` means LibreSBX found
uncommitted Git changes in the isolated workspace. No `*` does not guarantee a
clean workspace because LibreSBX may be unable to check it. In particular,
listing never starts a stopped sandbox just to inspect it. Other Microsandbox
statuses are shown unchanged.

The table sanitizes control and non-ASCII characters. On a terminal, the header
is cyan and bold, `Running` statuses are green and bold, and `Stopped` statuses
are dim; redirected output and `NO_COLOR` are plain. `--json` preserves the full
Microsandbox fields and adds a
nonnegative integer or `null` `sessions` value plus a `dirty` value from `yes`,
`no`, `unknown`, or `n/a`. `-q` or `--quiet` prints sanitized names only. JSON
and quiet modes are mutually exclusive.

Each `run` or `exec` is a separate workload, so several may use the same
sandbox at once. Plain `rm` refuses the entire selection if any selected
sandbox has an active workload. A running keepalive sandbox with no active
workload can be removed normally.

`--force` allows multiple matches and cancels active workloads. LibreSBX blocks
new workloads, stops active ones, waits for their Git synchronization and
cleanup, then performs a final Git synchronization before deletion. The wait
has no timeout and may be indefinite if a workload client does not exit.

Removal preserves commits returned to the host, but not uncommitted guest
changes. Forced removal discards those changes. Running `msb stop` or `msb rm`
manually bypasses LibreSBX coordination and loses its final-sync guarantee.

Put a project directory before the command, as in `sbx ./project /bin/bash`.
With explicit `run AGENT`, arguments follow `AGENT` directly. An optional `--`
is accepted and removed before the remaining arguments are forwarded
unchanged. Run `sbx help COMMAND` for each command's supported options.

This is not full Docker compatibility. Features that require Docker-specific
state or services are not emulated.

## Files, credentials, and persistence

Supported Git worktrees use isolated copies as described above.
Non-Git workspaces, explicit `--disable-git-isolation`, and every `--bind` path are
live writable host mounts. Sandbox code can modify host files through them.

In Microsandbox mode, `--ro-bind` and template `COPY` create private copies.
Changes to those copies do not reach the source, but the copies persist in the
sandbox.

Codex and Claude use separate persistent sandboxes. By default, built-in Codex
never mounts or copies the host's real `auth.json`. Sign in with Codex on the
host before starting an OAuth-backed Codex sandbox, for example with
`codex login`; under the default boundary, guest login and refresh are not
supported.

Normal built-in Claude subscription OAuth also keeps the host's real
`~/.claude/.credentials.json` out of the guest. LibreSBX reads only the current
access token and account identity, requires a sufficiently fresh token without
refreshing or logging in, and maps `CLAUDE_CODE_OAUTH_TOKEN` only for
the `Authorization: Bearer` header at `api.anthropic.com`. The host credential
remains canonical. Reused sandboxes receive a reconciled current mapping for
future connections.

As a temporary, explicit fallback for a Codex or Claude agent invocation,
`--disable-credential-isolation` instead live-mounts the provider's host
credential file read-write at its fixed guest destination.
For the built-in agent images, Codex maps `~/.codex/auth.json` to
`/home/agent/.codex/auth.json` and Claude maps
`~/.claude/.credentials.json` to
`/home/agent/.claude/.credentials.json`. Other custom `FROM` images use the
fixed destinations `/root/.codex/auth.json` and
`/root/.claude/.credentials.json`, respectively. The fallback bypasses the
provider's brokered secret mapping, boundary labels, version preflight, and
credential reconciliation. The built-in Claude fallback still receives the
filtered account-metadata snapshot described below; standalone custom `FROM`
templates do not. The untrusted guest can read and modify the real host
credential, and guest changes affect the host immediately. With Claude, the
guest receives read/write/refresh authority, and surviving guest processes
retain that authority for the sandbox mount lifetime until the sandbox is
stopped or removed.

The option is invocation-only and cannot be saved. Each provider requires its
existing host credential file. It cannot be combined with `OPENAI_API_KEY` for
Codex or `ANTHROPIC_API_KEY` for Claude; `OPENAI_API_KEY` does not gate Claude.
Support is keyed to selecting the `codex` or `claude` agent template, not to
built-in template provenance. Standalone custom `FROM` templates with either
of those names are supported. Direct-projection and brokered launches use
different sandbox identities and therefore do not reuse each other.

Only when creating a fresh sandbox through a verified built-in `sbx claude`
invocation with subscription authentication, LibreSBX separately reads the
trusted host `~/.claude.json` and copies a filtered account-metadata snapshot.
This includes the shipped template, named no-`FROM` templates overlaid on it,
and both brokered and explicit live-mount authentication. It happens only when
top-level `hasCompletedOnboarding` is exactly boolean `true` and all three
account fields below are complete, non-empty strings. A missing, false, or
malformed marker or missing or incomplete account metadata keeps the launch
credential-only, so Claude may show onboarding or report incomplete identity
fields. The copy contains only `hasCompletedOnboarding: true`,
`oauthAccount.emailAddress`, `oauthAccount.organizationUuid`,
`oauthAccount.organizationName`, and a trust marker for the current guest
project; it excludes tokens, host project history, and all other Claude state.
The snapshot is copied to the guest-local `/home/agent/.claude.json`. This lets
Claude bypass login onboarding and report the existing login's identity on its
first status check.

When that complete subscription state includes a recognized built-in theme in
host `~/.claude/settings.json`, LibreSBX merges only the validated `theme`
value into Claude's inline `--settings` object. The accepted values are `dark`,
`light`, `dark-daltonized`, `light-daltonized`, `dark-ansi`, and `light-ansi`.
The existing `skipDangerousModePermissionPrompt` setting remains in place;
missing or invalid themes are ignored, and no other host setting is projected.

The filtered startup projection does not grant authentication: model access
still comes from the isolated OAuth secret mapping or the explicit direct
credential mount above. Guest changes to the metadata copy do not affect the
host file. API-key authentication, Codex, standalone custom `FROM` templates,
and arbitrary non-Claude commands launched with `--template claude` never
receive this metadata snapshot.

Built-in Codex supports two host-owned authorities. An `OPENAI_API_KEY` is
registered with Microsandbox only for `api.openai.com`. With ChatGPT OAuth,
host Codex remains the canonical authentication store, and LibreSBX registers
only the current access token for `chatgpt.com`; refresh and ID tokens do not
enter Microsandbox. The guest receives a non-secret auth facade containing a
placeholder access token, an empty refresh token, and the account metadata
Codex needs locally.

Before each new LibreSBX Codex invocation, LibreSBX rereads host Codex
authentication. During that invocation preflight only, it asks host
`codex app-server` to refresh when the access token needs it. LibreSBX supplies
the current OAuth access token to new sandboxes with
`msb create --secret-exact-header`, restricted to the
`Authorization: Bearer` header at `chatgpt.com`. New API-key sandboxes retain
the generic `msb create --secret` mapping for `api.openai.com`. Reused
sandboxes rotate either credential with `msb modify --secret` before starting
or executing Codex. There is no background refresh monitor.

Claude OAuth follows the same invocation-preflight pattern. LibreSBX rereads
host `~/.claude/.credentials.json`, and when the access token is within its
refresh window, it invokes the host `claude` CLI itself (`--safe-mode`,
non-interactive, no session persistence) so Claude's own client performs the
rotation and rewrites its credentials file, exactly as it already does the
first time a real request rejects an expired token. LibreSBX never implements
or calls Anthropic's OAuth token endpoint directly. Unlike Codex, Claude has no
metadata-only forced-rotation call, so this only succeeds once the access
token is actually invalid; a token that is merely inside the refresh window
but still server-valid is retried on the next invocation instead. There is no
background refresh monitor.

Exact-header built-in Codex and Claude OAuth require Microsandbox 0.6.7 or
newer. Codex API-key authentication retains its Microsandbox 0.6.6 floor.
The real `msb --version` command must write one canonical stable release line,
such as `msb 0.6.7`, followed by one newline to stdout and nothing to stderr.
Other LibreSBX workloads retain their ordinary Microsandbox version contract.

OAuth creation uses `msb create --secret-exact-header`; API-key creation uses
`msb create --secret`. `msb modify --secret` rotates either mapping for future
connections without stopping the sandbox or its processes. A connection
already open at the time of an update keeps its prior snapshot. If that
connection outlives the old token and a request fails, start a new LibreSBX
Codex invocation and retry; its preflight applies the current mapping. LibreSBX
does not interrupt existing Codex sessions to force a cutover.

The authority, verified-TLS, and exact-header binding prevents Microsandbox
from substituting a real OAuth credential onto an attacker-controlled
destination or outside the `Authorization: Bearer` header at the allowed
authority. Other destinations and header placements receive only the
placeholder or cause the configured block-and-terminate response. This
provides destination and header-placement isolation, not complete credential
non-exportability from an actively compromised guest. Protection
against allowed-authority response reflection and path-specific substitution
is explicitly deferred.

Managed removal keeps returned Git branches but discards sandbox state. It
cannot undo writes already made through live mounts.

## Development

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
