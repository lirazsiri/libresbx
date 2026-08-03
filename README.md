# LibreSBX

LibreSBX runs coding agents and ordinary commands in persistent,
hardware-isolated [Microsandbox](https://github.com/superradcompany/microsandbox)
microVMs. In a conventional Git worktree, the guest receives a private copy by
default, so it can edit and commit without a live write path to the host
checkout. LibreSBX never falls back to running the requested command on the
host.

`libresbx` is also installed as a convenience alias. The examples use `sbx`.

## Install

LibreSBX requires Linux x86-64, `/dev/kvm`, and Microsandbox CLI 0.5.3 or newer:

```bash
curl -fsSL https://install.microsandbox.dev | sh
msb doctor
```

Then install LibreSBX and its manual from this repository:

```bash
make install
```

This installs the commands and refreshes `man sbx` under `~/.local`. If you
install the command directly with `pipx install .`, run `make install-man` as
well.

OAuth-backed Codex and Claude sessions require Microsandbox 0.6.7 or newer. To
paste host files with Ctrl+V, also install `wl-clipboard` on Wayland or `xclip`
on X11.

## Quick start

Sign in to Codex or Claude on the host, then run the agent from a Git worktree:

```bash
cd ~/src/my-project
sbx codex
```

LibreSBX creates or reuses a sandbox for the project. Ask the agent to commit
its changes. When the session ends, LibreSBX returns committed guest branches
as remote-tracking refs without changing the host checkout or its local
branches.

Treat returned work as untrusted. LibreSBX prints the ref prefix it used; the
usual prefix is `sbx`, but it chooses a collision-free alternative when needed.
Review returned commits before importing anything:

```bash
git branch -r
git log --stat sbx/main
git diff HEAD..sbx/main
git merge sbx/main                 # only after review
```

Other runs use the same command shape:

```bash
sbx claude                         # use the built-in Claude template
sbx -t codex /bin/bash             # replace the template entrypoint
sbx python3 -m pytest -q            # run an ordinary command
sbx path/to/project codex           # choose another project directory
sbx --no-net npm test               # disable guest networking for one run
sbx --dry-run command arg           # preview without starting anything
```

## Command reference

Managed invocations have the form `sbx [DIRECTORY] [COMMAND [ARG...]]`. The
`run` command is normally implicit, and `codex` and `claude` are built-in
template names, not additional top-level commands. Put run options before the
directory or workload, including with explicit `run`: `sbx --no-net run codex`.

| Command | Task |
|---|---|
| `sbx run ...` | Run a template or arbitrary command; usually implicit |
| `sbx ls [SELECTOR]` | List sandboxes for this directory, or use `/` for all |
| `sbx sessions [SELECTOR]` | List detachable sessions |
| `sbx attach [SELECTOR [SESSION]]` | Reattach a detachable session |
| `sbx exec ...` | Run another command in an existing sandbox |
| `sbx sync [SELECTOR] [--all]` | Exchange committed branches and run sync hooks |
| `sbx stop [SELECTOR]` | Stop matching sandboxes |
| `sbx rm [--all] [--force] SELECTOR` | Remove sandboxes; force may discard work |
| `sbx cp SOURCE DESTINATION` | Copy a file to or from a sandbox |
| `sbx diagnose` | Check local prerequisites (`doctor` is an alias) |

Selectors accept a sandbox name fragment or an existing launch directory where
the command permits it. Use `sbx --help`, `sbx help COMMAND`, or `man sbx` for
complete syntax, selector rules, and options.

LibreSBX supports a practical subset of Docker Sandbox-style commands without
requiring Docker. It is not full Docker compatibility; features that require
Docker-specific state or services are not emulated.

## Work with a sandbox

### Choose the workspace boundary

For a supported Git worktree, the default workspace is an isolated writable
snapshot. It includes untracked and ignored files, so do not keep secrets in
the repository directory if the sandbox must not receive them. Guest edits do
not modify the host checkout.

`--disable-git-isolation` instead live-mounts the host Git worktree. Non-Git
directories and every `--bind` path are also live writable host mounts. In
these modes, the untrusted guest can modify host files immediately. The Git
isolation override applies to one invocation and cannot be saved. These live
mounts are intentional capabilities, not a security boundary. Use
`--ro-bind` when a private read-only copy is sufficient.

The default `--git-seed-mode fast` favors creation speed and disk sharing.
`--git-seed-mode hardened` creates a fully independent seed at greater time and
space cost. The Git seed is only for creating an isolated workspace;
synchronization reads guest branches directly.

### Reuse and inspect sandboxes

LibreSBX reconnects to the most recently created compatible sandbox for a
project. Use `--new` to create another, `--name SELECTOR` to select a specific
sandbox for a managed run, or `sbx exec` to run another command in an existing
sandbox:

The default lifecycle policy leaves the sandbox running after a workload; use
`--autostop` to stop it afterward. Reconnecting preserves the sandbox's
existing configuration, so use `--new` when you need different creation
options.

```bash
sbx --new codex
sbx --name 7486 codex
sbx exec -it 7486 -- bash
```

When finished, remove the sandbox with `sbx rm .`. Removal preserves commits
already returned to the host. `sbx rm --force .` is destructive: it discards
uncommitted changes in the guest and cannot undo writes already made through
live mounts.

### Detachable sessions

Add `--detachable` to an interactive managed run or `exec`. Press Ctrl-P Ctrl-Q
to detach, then use `sbx sessions` and `sbx attach` to reconnect. Detachable
sessions keep a live terminal but no historical output while disconnected.
Stopping or removing the sandbox requires the session to end first; forced
removal terminates it.

### Host clipboard paste

During an interactive managed `sbx codex` or `sbx claude` session on a local
Linux desktop, press Ctrl+V after copying files, directories, or an image.
LibreSBX copies them into the guest and enters their guest-readable paths.
Ordinary text paste behaves normally.

## Git synchronization

LibreSBX automatically returns committed guest branches after managed `run` and
`exec` operations and before `stop` and `rm`.

Run `sbx sync [SELECTOR] [--all]` to return eligible guest branches now and send
current host local branches back into the guest under `host/*`. It transfers
committed branch tips only, not tags, the index, uncommitted files, or worktree
state. Import a host branch deliberately inside the guest:

```bash
sbx sync .
sbx exec -- git merge host/main
```

Without `--all`, the selector must identify one sandbox and defaults to the
current directory. With `--all`, LibreSBX synchronizes every match in the
selector's scope; use `/ --all` for the complete inventory.

### Add a synchronization hook

Create a host-side executable for the hook and make it executable:

```bash
chmod +x /absolute/path/to/after-sync
```

Add it to the global or project configuration:

```text
sync-hook test /absolute/path/to/after-sync
```

LibreSBX passes the synchronization reason as the hook's argument. See the
[synchronization hooks guide](docs/sync-hooks.md) for the hook contract, guest
commands, file transfer, ordering, and failure behavior.

## Credentials

Sign in to Codex or Claude on the host before starting the corresponding
built-in agent. LibreSBX makes that authentication available to the agent
without giving the guest access to the host credential file. If authentication
expires, refresh it on the host and start a new LibreSBX invocation.

`--disable-credential-isolation` explicitly gives the guest read-write access
to the real host credential file for that invocation. Use it only when the
isolated mode cannot support the required workflow. Read [Credential isolation](docs/credential-isolation.md)
for authentication modes, runtime
requirements, custom-template behavior, and the live-mount boundary.

## Configuration

LibreSBX uses `$XDG_CONFIG_HOME` when it is an absolute path and otherwise uses
`$HOME/.config`. Global defaults live in `libresbx/config` below that directory.
Save project defaults without starting a sandbox:

```bash
sbx --cpus 4 --memory 8G --no-net --save
```

Command-line values override project configuration, which overrides global
configuration. Common settings correspond to run options for networking,
binds, CPU, memory, environment, lifecycle, templates, and Git seed mode.
Environment values are stored as plain text, so do not save secrets there. Use
`man sbx` for the complete configuration grammar and precedence rules.

## Templates

Templates are named, Dockerfile-like recipes that choose an image and prepare
the guest. Create `libresbx/templates/dev` below the configuration home:

```text
FROM node:22-bookworm
RUN corepack enable
ENV NO_UPDATE_NOTIFIER=1
ENTRYPOINT ["npm", "--version"]
```

Preview, run, override the entrypoint, or save the selection for the current
project:

```bash
sbx --template dev --dry-run true
sbx dev
sbx --template dev /bin/sh
sbx --template dev --save
```

Project templates take precedence over global templates, followed by the
built-in `claude` and `codex` templates. A no-`FROM` template with a built-in
name keeps the corresponding built-in image; an explicit `FROM` makes it
standalone.

Templates are trusted host configuration. `COPY` can disclose host files, and
`RUN` executes with the sandbox's configured workspace, network, and
credentials. Review templates before using them. The complete selector rules
and template grammar live in `man sbx`.

## Development

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
