# LibreSBX

LibreSBX runs coding agents and ordinary commands in isolated sandboxes. By
default it uses a persistent, hardware-isolated
[Microsandbox](https://github.com/superradcompany/microsandbox) microVM. It can
also use bubblewrap for lightweight local isolation.

The installed `sbx` command is a convenience alias for `libresbx`. The examples
below use the shorter command.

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

Install LibreSBX and its manual from this repository:

```bash
make install
```

This installs the commands and refreshes `man sbx` under `~/.local`. If you
install the command directly with `pipx install .`, run `make install-man` as
well.

Install bubblewrap separately only if you intend to use `--no-kvm`.

## Quick start

```bash
sbx codex                          # run the built-in Codex template's default entrypoint
sbx --template codex /bin/bash     # open a shell in that template instead
sbx claude                         # shorthand for: sbx run claude
sbx python3 script.py              # run an ordinary command
sbx --no-net npm test              # run without network access
sbx --no-kvm python3 script.py     # use bubblewrap instead of a microVM
sbx --dry-run command arg          # preview without starting anything
sbx --cpus 4 --memory 8G --save    # make these options sticky for this project
```

`--save` updates the current project's configuration and exits without starting
a sandbox. Later commands in that project reuse the saved options; explicit
command-line options still take precedence.

The guest workspace is writable. For a supported Git worktree in KVM mode it
is a private creation snapshot; for non-Git directories, explicit
`--live-workspace`, and bubblewrap it is a live host mount. Network access is
allowed unless `--no-net` is set.

Useful options:

| Option | Purpose |
|---|---|
| `--bind PATH` | Add another writable host path |
| `--ro-bind PATH` | Add a read-only bind or private microVM copy |
| `--cpus COUNT` | Set virtual CPUs |
| `--memory SIZE` | Set memory, such as `4G` |
| `--autostop` | Stop the reusable microVM after the session |
| `--env NAME=VALUE` | Set an environment value |
| `--template NAME` | Prepare the sandbox with a template |
| `--live-workspace` | Opt a Git launch into an unsafe live host mount for this invocation |
| `--save` | Save the supplied options for this project |
| `--verbose` | Show template preparation commands |

Run `sbx --help`, `sbx help COMMAND`, or `man sbx` for the full command
reference.

## Command model

LibreSBX has a small set of explicit commands: `run`, `ls`, `exec`, `sync`,
`stop`, `rm`, `cp`, `version`, `diagnose` (alias: `doctor`), and `help`.

If the first word is not one of those commands, LibreSBX treats the whole line
as a workload to run. These pairs are equivalent:

```text
sbx python3 script.py     = sbx run -- python3 script.py
sbx codex                 = sbx run codex
sbx claude                = sbx run claude
```

`codex` and `claude` are built-in template names, not additional top-level
commands.

## Sandbox reuse

LibreSBX reuses a persistent sandbox when the project and its effective
sandbox settings match. The selected agent, image or template, network policy,
CPU and memory, mounts, and exposed credentials all help identify the sandbox.

Changing one of those settings selects a fresh sandbox. The previous sandbox
remains available until you remove it. With those settings unchanged, changing
an ordinary command or its arguments reuses the existing sandbox, so repeated
commands keep installed tools and other private sandbox state.

A reused private Git workspace remains the snapshot taken when that sandbox was
created, even if the host checkout advances. Run `sbx sync SELECTOR`, remove it
with managed `sbx rm SELECTOR`, and relaunch to take a fresh snapshot. The new
sandbox receives a new Git landing session and cannot overwrite an older
retained landing.

## Private Git workspaces and return

KVM launches default to private mode for complete, ordinary, non-bare Git
worktrees whose `.git` is a real directory inside the worktree. Version 1 does
not support linked worktrees, shallow or partial/promisor repositories,
submodules/gitlinks, alternates or external object directories, bare launch
roots, or external common directories. Ambiguous or unsupported Git-shaped
directories fail closed in private mode. `--live-workspace` first recognizes
only a non-bare worktree root and therefore remains available for recognizable
linked, shallow, partial/promisor, gitlink, alternate, or external-metadata
worktrees after you review why private copying is unsupported. Genuinely broken
or ambiguous Git discovery still fails closed.

The initial copy includes tracked, dirty, untracked, and ignored files beneath
the repository root. It can therefore copy source-root secrets into the guest.
The guest cannot write the original worktree or its `.git`, but any explicitly
supplied `--bind` remains a live writable host path.

After managed `run` and `exec`, LibreSBX asks the guest's `git-upload-pack` for
its current branches. It imports only the current branch set that differs from
the creation seed into a separate bare host landing. It never changes the
original repository automatically. Synchronization also runs before managed
`stop` and `rm`; a failed sync refuses either destructive action. Use the
explicit form at any time:

```bash
sbx sync SELECTOR
```

If a stopped sandbox is synchronized, LibreSBX starts it temporarily and
restores the stopped state. A successful managed removal deletes active private
seed and temporary state but retains a non-empty landing. Native `msb stop` and
`msb rm` bypass these safeguards and are expert escape hatches.
Managed lifecycle commands refuse legacy sandboxes that have no explicit
workspace-mode label; use native `msb` only as a deliberate bypass, or remove
and relaunch the sandbox under the current LibreSBX.

The command prints the actual landing path and exact commands. Landing refs are
not visible in the original repository's `git branch -r` until explicitly
fetched. The ordinary Git workflow is:

```bash
git --git-dir=/actual/landing.git branch -r
git --git-dir=/actual/landing.git log sbx-SESSION/BRANCH
git -C /original/repository fetch /actual/landing.git \
  refs/remotes/sbx-SESSION/BRANCH:refs/remotes/sbx-SESSION/BRANCH
```

Active state lives below
`${XDG_STATE_HOME:-$HOME/.local/state}/libresbx/sandboxes/`; retained landings
live below the adjacent `landings/` directory. Synchronization has fixed
internal limits for ref advertisements, protocol/stderr bytes, time, process
resources, and staging/landing disk use. They are intentionally not a public
configuration surface in version 1. The first changed result may transfer the
branch's full reachable history; unchanged seed-equivalent branches transfer no
pack.

`--live-workspace` is invocation-only, affects sandbox identity, and cannot be
combined with `--save`. Non-Git KVM launches also remain live for compatibility.
By default, a reusable KVM sandbox keeps running after the session exits. Set
`autostop` globally or per project, or pass `--autostop`, to stop (but not
remove) it after the workload and any private-workspace synchronization. This
lifecycle preference does not change sandbox identity.
Both live modes mask an entry from this denylist read-only only when that host
path already exists with the expected file or directory type:

- files: `.mcp.json`, `.git/config`, `.git/config.worktree`
- directories: `.git/hooks`, `.codex`, `.claude`, `.cursor`, `.warp`, `.vscode`

These masks are defense in depth, not a security boundary. Absent denylist paths
are skipped without creating host placeholders and are not protected: guest code
may create them through the live mount. The warning lists every skipped path, and
`--dry-run` distinguishes active `mask` entries from `mask-skipped absent`
entries. Unlisted files such as shell startup files, build/task configuration,
tool-version files, generated binaries, and future host-consumed project
configuration remain writable. An existing destination or ancestor symlink, a
wrong-typed existing target, or a runtime mount that does not exactly realize an
active read-only mask blocks launch; dry-run reports that as `launch-blocked`.

## Configuration

The simplest way to keep settings for the current project is `--save`:

```bash
sbx --cpus 4 --memory 8G --no-net --save
```

LibreSBX prints the file it updated. Later commands in the same project use
those defaults. Options supplied on the command line still win.

To set defaults for every project, create:

```text
~/.config/libresbx/config
```

If you have set `XDG_CONFIG_HOME`, LibreSBX uses
`$XDG_CONFIG_HOME/libresbx/config` instead.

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
```

Available settings:

| Setting | Purpose |
|---|---|
| `kvm` | Use a Microsandbox microVM |
| `bwrap` | Use bubblewrap |
| `no-net` | Block network access |
| `ptrace` | Allow ptrace with bubblewrap |
| `bind PATH` | Add a writable host path |
| `ro-bind PATH` | Add a read-only bind or private microVM copy |
| `cpus COUNT` | Set virtual CPUs |
| `memory SIZE` | Set memory |
| `autostop` | Stop the reusable KVM sandbox after each session |
| `env NAME=VALUE` | Set an environment value |
| `template NAME` | Select a template from the next section |

Project settings saved with `--save` override global settings. Command-line
options override both. `autostop` is intentionally one-way: if enabled in the
global file, a project cannot disable it. `sbx --autostop --save` always writes
the project configuration, never the global file.

Environment values are stored as plain text. Do not save bearer tokens or
other secrets in configuration files.

## Templates

A template is a named, Dockerfile-like recipe for a Microsandbox: which image
to boot, what to copy or run while preparing it, and what to run by default.
Templates apply only to Microsandbox mode.

The first word of a command is looked up as a template name before anything
else. `sbx claude` looks up a template named `claude`; if found, its
`ENTRYPOINT` runs (with any trailing arguments appended). Two templates ship
built in, `claude` and `codex`, so this works with no configuration at all.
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
2. `~/.config/libresbx/templates/<name>` (global; replace `~/.config` with
   `$XDG_CONFIG_HOME` if set)
3. The two built-in `claude`/`codex` templates

A project-local or global template named `claude` or `codex` overlays that
built-in template. If it omits `FROM`, it keeps the corresponding built-in
agent image while applying its own `COPY`, `RUN`, `ENV`, and `ENTRYPOINT`
instructions.

You can also select a file explicitly:

| Selector | Meaning |
|---|---|
| `dev` | The named template `dev`, resolved through the lookup order above |
| `./dev` | A template file in the current project |
| `/opt/libresbx/dev` | A template at an absolute path |

Template names do not use filename extensions, but they may contain a colon
(`claude:variant` is a valid name). If `--template NAME` doesn't match any
local template, and `NAME` isn't already unambiguous (containing `docker/`
always means an image), it's tried as a raw OCI image reference instead —
handed straight to Microsandbox, which pulls it as needed. This mirrors how
Docker Sandboxes' own `--template` flag works.

Template names do not use filename extensions.

The template directory contains templates only. Keep files used by `COPY`
elsewhere and refer to them with an absolute path or a path beginning with
`~/`.

LibreSBX also supports default template files, used when a command's first
word isn't a recognized template name. A project default takes precedence
over the global default. Use `--template NAME --save` instead of editing the
project default path by hand. The complete location and precedence reference
is in `man sbx`.

### Template instructions

Templates support five instructions, mirroring Dockerfile directives:

```text
FROM image[:tag][@sha256:<64-hex-digit-digest>]
COPY /absolute/host/path /absolute/guest/path
RUN shell command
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
upstream. `FROM` may appear at most once. Omit it to use LibreSBX's default
image, `$SBX_DEFAULT_IMAGE` if set, else a plain `node:22-bookworm`.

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

#### `ENV`

Sets one environment value for every command run against this template:

```text
ENV NO_UPDATE_NOTIFIER=1
```

One `NAME=value` assignment per `ENV` line; repeat the instruction for more
than one value. A name may not be set twice in the same template.

#### `ENTRYPOINT`

Defines the default command, as a JSON array:

```text
ENTRYPOINT ["npm", "--version"]
```

Used whenever the template is selected with no command of its own (`sbx dev`,
or bare `sbx --template dev`). Any command given on the line replaces it
entirely rather than extending it, except when the template was resolved by
name with no `--template` flag, in which case trailing arguments are appended
(`sbx dev --json` runs `npm --version --json`). A template with no
`ENTRYPOINT` and no command falls back to an interactive shell. `ENTRYPOINT`
may appear at most once. Because it changes only the command used to launch an
existing sandbox, changing `ENTRYPOINT` alone does not create a new sandbox;
changes to `FROM`, `COPY`, `RUN`, or `ENV` do.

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
| `sbx ls [SELECTOR]` | List sandboxes, optionally filtered |
| `sbx exec ...` | Execute a command in a sandbox |
| `sbx sync SELECTOR` | Return changed private Git branches to an isolated landing |
| `sbx stop SELECTOR` | Stop selected sandboxes |
| `sbx rm [--force] SELECTOR` | Remove selected sandboxes |
| `sbx cp ...` | Copy between the host and a sandbox |
| `sbx version` | Show version information |
| `sbx diagnose` (alias: `sbx doctor`) | Check local prerequisites |

Examples:

```bash
sbx run codex ./project -- --model gpt-5
sbx run -- python3 -m pytest -q
sbx ls --json
sbx exec -it -e TERM -w /workspace devbox -- bash
sbx sync devbox
sbx stop devbox
sbx rm --force devbox
sbx cp ./report.txt devbox:/workspace/report.txt
```

For `ls`, `sync`, `stop`, and `rm`, a selector is either a name fragment or an existing
directory. A directory selects sandboxes launched from that directory. `rm`
rejects selectors with multiple matches unless `--force` is supplied.

For `run`, write a relative workspace as `./project`, not `project`. Arguments
after `--` are passed unchanged. Run `sbx help COMMAND` for each command's
supported options.

This is not full Docker compatibility. Features that require Docker-specific
state or services are not emulated.

## Files, credentials, and persistence

Supported KVM Git worktrees are private creation snapshots as described above.
Non-Git KVM workspaces, explicit `--live-workspace`, bubblewrap workspaces, and
every `--bind` path are live writable host mounts. Sandbox code can modify any
unmasked project file through a live mount, including creating a denylist path
that was absent and explicitly reported as skipped at launch.

In Microsandbox mode, `--ro-bind` and template `COPY` create private copies.
Changes to those copies do not reach the source, but the copies persist in the
sandbox.

Codex and Claude use separate persistent sandboxes. When an API key is not
provided, LibreSBX may mount the agent's existing login file so subscription
authentication continues to work. Code inside that agent sandbox can read and
modify the mounted credential. Revoke it after a suspected compromise.

Managed removal retains a non-empty private Git landing but discards active
guest and seed state. It cannot undo writes already made through live mounts.

## Development

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
