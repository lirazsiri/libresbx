# LibreSBX

LibreSBX runs coding agents and ordinary commands in persistent,
hardware-isolated [Microsandbox](https://github.com/superradcompany/microsandbox)
microVMs. In a Git worktree, the guest receives a private copy, so it can edit
and commit without modifying the host checkout. Afterward, new committed work
appears on the host as remote branches without changing its checkout or local
branches.

`libresbx` is also installed as a convenience alias. The examples use `sbx`.

## Install

LibreSBX requires Linux x86-64, `/dev/kvm`, and Microsandbox CLI 0.6.8 or newer:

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

LibreSBX's 0.6.8 minimum includes OAuth forwarding, introduced in Microsandbox
0.6.7. Ctrl+V host-file paste also requires `wl-clipboard` on Wayland or
`xclip` on X11.

## Quick start

Sign in to Codex or Claude on the host, then run the agent from a Git worktree:

```bash
cd ~/src/my-project
sbx codex
```

LibreSBX creates or reuses a sandbox for the project. Ask the agent to commit
its changes. When the session ends, we fetch sandbox branches containing
commits that are not already on the host. They usually appear as remote branches
such as `sbx/main`; if that name is already in use, you might see `sbx-1/main`
instead.

Treat fetched work as untrusted. Review its commits before importing anything:

```bash
git branch -r
git log --stat sbx/main
git diff HEAD..sbx/main
git merge sbx/main                 # only after review
```

More examples:

```bash
sbx claude                         # use the built-in Claude template
sbx -t codex /bin/bash             # replace the template entrypoint
sbx python3 -m pytest -q            # run an ordinary command
sbx path/to/project codex           # choose another project directory
sbx --no-net npm test               # disable guest networking for one run
sbx --no-docker codex               # use the smaller non-Docker agent image
sbx --dry-run command arg           # preview without starting anything
```

## Command reference

To run a command, use `sbx [DIRECTORY] [COMMAND [ARG...]]`. The
`run` command is normally implicit, and `codex` and `claude` are built-in
template names, not additional top-level commands. Put run options before the
directory or command, including with explicit `run`: `sbx --no-net run codex`.

| Command | Task |
|---|---|
| `sbx run ...` | Run a template or arbitrary command; usually implicit |
| `sbx ls [SELECTOR]` | List sandboxes for this directory, or use `/` for all |
| `sbx sessions [SELECTOR]` | List detachable sessions |
| `sbx attach [SELECTOR[:SESSION]]` | Reattach a detachable session |
| `sbx exec ...` | Run another command in an existing sandbox |
| `sbx sync [SELECTOR] [--all] [--fetch] [--push]` | Exchange committed branches and run sync hooks |
| `sbx stop [SELECTOR]` | Stop matching sandboxes |
| `sbx rm [--all] [--force] SELECTOR` | Remove sandboxes; force may discard work |
| `sbx cp SOURCE DESTINATION` | Copy a file to or from a sandbox |
| `sbx diagnose` | Check local prerequisites (`doctor` is an alias) |

Selectors match a sandbox name or its starting directory. Use `sbx --help`,
`sbx help COMMAND`, or `man sbx` for complete
syntax, matching rules, and options.

LibreSBX accepts the Docker Sandbox-style commands listed above without
requiring Docker.

## Work with a sandbox

### Choose how the guest accesses your files

By default, when you run LibreSBX from a Git worktree, the sandbox gets its own
writable snapshot. It includes untracked and ignored files, so do not keep
secrets in the repository directory if the sandbox must not receive them. Guest
edits do not modify the host checkout.

`--disable-git-isolation` instead exposes the host Git worktree directly to the
guest with read-write access. LibreSBX does the same when you run it outside a
Git worktree and for every `--bind` path. The guest can modify those host files
immediately. The Git isolation override applies to one invocation and cannot be
saved. Use `--ro-bind` when the guest only needs to read a path.

The default `--git-seed-mode fast` creates sandboxes faster and uses less disk
space. `--git-seed-mode hardened` makes the sandbox's Git data fully
independent, using more time and disk space.

### Reuse and inspect sandboxes

Ordinary runs reuse the newest compatible sandbox for the project, including a
stopped sandbox. They do not implicitly refresh preparation when a template's
image, `INIT`, `COPY`, or `RUN` input changes. Use `--refresh` to compare the
current preparation and safely replace a stale or uncertain sandbox after its
normal final synchronization. If preparation is already current, it is reused.
Missing or invalid host cache entries only make this check slower; LibreSBX
falls back to an authoritative observation.

Use `--no-refresh` to override a saved refresh setting for one run. Use `--new`
for a separate sandbox built from current inputs; explicit `--new --refresh` is
rejected. Use `--name SELECTOR` to select a specific sandbox; refresh keeps its
matching and safety rules. `--dry-run` previews reuse, refresh, or creation without
changing provider or cache state. Same-generation guest damage is reported by
the affected command and is not silently repaired; use `--new` or remove the
sandbox when you need a clean environment. Earlier development sandboxes with
uncertain detachable sessions are not migrated; refresh or recreate them.

By default, a sandbox remains running after a command finishes; use `--autostop`
to stop it. `sbx exec` runs another command in an existing sandbox:

```bash
sbx --new codex
sbx --name 7486 codex
sbx exec -it 7486 -- bash
```

`sbx rm --force .` is destructive: it discards uncommitted changes in the guest
and cannot undo changes the guest already made to host files. Final Git sync is
attempted; a safely restored failure may lose unsynchronized commits.

### Use Docker in the guest

The built-in Codex and Claude templates use Docker-enabled image variants by
default. Each new sandbox has a sparse 20G root and, when Docker is enabled, a
separate sparse 50G disk at `/var/lib/docker`. `docker auto` follows the exact
`com.docker.sandboxes.start-docker=true` image label; `docker on` forces the
capability, while `docker off` and `--no-docker` select the non-Docker built-in
image without that disk, `/run` tmpfs, or daemon.

LibreSBX starts labeled images with Docker as the inferred init. An explicit
template `INIT` keeps PID 1; the guest can start Docker later. Docker uses native
`overlayfs` or `overlay2`; no host Docker authority is shared. `sbx ls --json`
reports the configured Docker capacity, mount, volume, and init source without
probing the guest daemon. JSON and `--dry-run` capacities are logical. Sparse
allocation grows with writes, may remain at a high-water mark after deletion,
and is not automatically reclaimed. Removing a managed sandbox removes its
exactly owned Docker disk after verification.

### Detachable sessions

Add `-d` or `--detachable` to an interactive run or `exec`. Press Ctrl-P Ctrl-Q
to detach, then use `sbx sessions` and `sbx attach` to reconnect. Detachable
sessions keep a live terminal but no historical output while disconnected.
Multiple terminals may attach to the same session. They share input, output,
and terminal size, so the most recent resize controls the command.
Each sandbox numbers its sessions from `1`. Use `sbx attach project:2` to
select one, or `sbx attach :2` for a sandbox associated with the current
directory. Bare `sbx attach` prefers the current directory and succeeds when
exactly one matching sandbox has a live detachable session.
The session list shows the command you requested, such as `codex resume`,
without arguments LibreSBX added internally for a template entrypoint.
Stopping or removing the sandbox requires the session to end first; forced
removal terminates it.
The live terminal survives a client disconnect only while its sandbox and
provider runtime remain running. It does not survive a sandbox stop, host
reboot, provider eviction, or provider failure.

### Host clipboard paste

During an interactive `sbx codex` or `sbx claude` session on a local
Linux desktop, press Ctrl+V after copying files, directories, or an image.
LibreSBX copies them into the guest and pastes their paths inside the sandbox.
Ordinary text paste behaves normally.

## Git synchronization

After a `run` or `exec` session exits, and before `stop` or `rm`, we fetch
sandbox branches that contain commits not already in a host branch. The host
checkout and its local branches remain unchanged.

By default, `sbx sync [SELECTOR] [--all]` fetches those sandbox branches and
makes the host's local branches available inside the sandbox under `host/*`.
Use `--fetch` to do only the first or `--push` to do only the second. Sync shares
committed branches. You decide what to merge on either side:

```bash
sbx sync .
sbx exec -- git merge host/main
```

Without `--all`, the selector must identify one sandbox and defaults to the
current directory. With `--all`, LibreSBX synchronizes every matching sandbox;
use `/ --all` to synchronize all sandboxes.

### Add a synchronization hook

For example, a hook at `/absolute/path/to/after-sync` could run the project's
tests inside the sandbox:

```sh
#!/bin/sh
"$LIBRESBX_GUEST_EXEC" npm test
```

Make it executable:

```bash
chmod +x /absolute/path/to/after-sync
```

Add it to the global or project configuration:

```text
sync-hook test /absolute/path/to/after-sync
```

Running `sbx sync .` calls it as `/absolute/path/to/after-sync sync`. See the
[synchronization hooks guide](docs/sync-hooks.md) for available environment
variables, guest commands, file transfer, ordering, and failure behavior.

## Credentials

Sign in to Codex or Claude on the host before starting the corresponding
built-in agent. LibreSBX makes that authentication available to the agent
without giving the guest access to the host credential file. If authentication
expires, refresh it on the host and start a new LibreSBX invocation.

`--disable-credential-isolation` explicitly gives the guest read-write access
to the real host credential file for that invocation. Use it only when the
default authentication cannot support the required workflow. Read
[Credential isolation](docs/credential-isolation.md) for supported
authentication, required Microsandbox versions, custom templates, and the
security implications of exposing the host credential file.

## Configuration

LibreSBX uses `$XDG_CONFIG_HOME` when it is an absolute path and otherwise uses
`$HOME/.config`. Global defaults live in `libresbx/config` below that directory.
Save project defaults without starting a sandbox:

```bash
sbx --cpus 4 --memory 8G --no-net --save
```

Command-line values override project configuration, which overrides global
configuration. The default is no refresh. `sbx --refresh --save` or
`sbx --no-refresh --save` writes the project choice and removes its opposite.
Edit the global `libresbx/config` to add `refresh` or `no-refresh`; remove the
project directive to inherit the global choice, or remove both directives to
restore the default. Common settings also cover resources, access, environment,
templates, and Git seed mode.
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
built-in `claude` and `codex` templates. A `claude` or `codex` template without
`FROM` extends the built-in template. Adding `FROM` replaces the built-in image
and setup.

Use `INIT auto` when the selected image provides a standard init, or pin an
absolute guest path such as `INIT /usr/bin/dockerd`. LibreSBX passes it to
Microsandbox as persistent sandbox state, so the same PID 1 is restored when a
sandbox is stopped and started again. Templates without `INIT` keep the usual
Microsandbox agent as PID 1.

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
