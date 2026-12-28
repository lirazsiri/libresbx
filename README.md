# LibreSBX

[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/lirazsiri/libresbx/badge)](https://scorecard.dev/viewer/?uri=github.com/lirazsiri/libresbx)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18518/badge)](https://www.bestpractices.dev/projects/18518)
[![Snyk advisories](https://github.com/lirazsiri/libresbx/actions/workflows/snyk.yml/badge.svg?branch=main)](https://security.snyk.io/package/pip/libresbx)
[![PyPI provenance](https://github.com/lirazsiri/libresbx/actions/workflows/provenance.yml/badge.svg?branch=main)](https://pypi.org/project/libresbx/1.1.2/#libresbx-1.1.2.tar.gz)
[![ClamAV](https://github.com/lirazsiri/libresbx/actions/workflows/clamav.yml/badge.svg?branch=main)](https://www.virustotal.com/gui/file/f82b96801e63f11e4cc1052a7ba84b8e7c855e96f187d3ebb56d02ece34bad15/detection "libresbx-1.1.2.tar.gz")

LibreSBX runs coding agents and ordinary commands in a persistent microsandbox
with its own Linux kernel. Agents work on a private copy of your Git project.

<a name="architecture"></a>

![Committed changes return as remote branches. With a ChatGPT login, the access token stays on the host. LibreSBX replaces the Codex placeholder only in the Authorization header for chatgpt.com.](docs/architecture.gif)

**Watch Codex fix a bug inside LibreSBX**

A calculator gets `2 + 3` wrong. Codex fixes it in the sandbox.
The fix returns on a separate branch, leaving the original checkout untouched.

![The calculator returns 5 instead of -1.](docs/git-demo.gif)

[Walkthrough](docs/git-demo.md)

## Install

**macOS 14+** (Apple silicon) and **Linux** (AMD64 or ARM64)

```bash
curl -fsSL https://liraz.org/libresbx.sh | sh
```

**[Windows x64](docs/installation.md#windows-x64)** (PowerShell)

```powershell
irm https://liraz.org/libresbx.ps1 | iex
```

### Package Manager

| Manager | Command |
|---|---|
| [npm](https://www.npmjs.com/package/libresbx) | `npm install -g libresbx` |
| [pip](https://pypi.org/project/libresbx/) | `pip install libresbx` |
| [Homebrew](https://github.com/lirazsiri/homebrew-tap) | `brew install lirazsiri/tap/libresbx` |
| uv | `uv tool install libresbx` |
| [Nix on NixOS](docs/nixos.md) | `nix profile add github:lirazsiri/libresbx` |

### APT (Debian/Ubuntu)

First, [add the LibreSBX repository](docs/installation.md#debian-and-ubuntu).

```bash
sudo apt install libresbx
```

### Verify

```bash
sbx doctor
```

[Installation and troubleshooting](docs/installation.md)

## Quick start

Sign in to Codex or Claude locally. From a Git worktree, run

```bash
cd ~/src/my-project
sbx codex
```

LibreSBX creates or reuses a sandbox for the project. Ask the agent to commit
its changes. When the session ends, LibreSBX fetches branches with new
commits. They appear as remote branches such as `sbx/main`. If the `sbx`
prefix is taken, LibreSBX picks a free one, such as `sbx-1/main`.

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
sbx opencode
sbx -t codex /bin/bash             # replace the template entrypoint
sbx python3 -m pytest -q            # run an ordinary command
sbx path/to/project codex           # choose another project directory
sbx --no-net npm test               # disable guest networking for one run
sbx --no-docker codex               # use the smaller non-Docker agent image
sbx --vnc claude                     # open the agent's browser desktop for takeover
sbx --dry-run command arg           # preview without starting anything
```

## Command reference

Use `sbx [DIRECTORY] [COMMAND [ARG...]]`. `libresbx` is an alias for `sbx`.

The `run` command is implicit unless you name another LibreSBX command.
`sbx codex` runs `sbx run codex`. The built-in templates are `codex`, `claude`
and `opencode`. Put run options first, as in `sbx --no-net run codex`.

New agent sandboxes use up to 2 GiB of memory by default. Windows may choose
a smaller size when other applications or VMs have reserved most of the
available memory. Reusing a sandbox keeps its original size. For a larger
build, set the size explicitly with `sbx --memory 4G opencode`.

`sbx DIRECTORY` reuses its only sandbox or creates one if none exists.
For multiple matches, narrow the selection with `sbx DIRECTORY claude`.

| Command | Task |
|---|---|
| `sbx run ...` | Run a template or command |
| `sbx ls [SELECTOR]` | List sandboxes for this directory, or use `/` for all |
| `sbx sessions [SELECTOR]` | List detachable sessions |
| `sbx attach [SELECTOR[:SESSION]]` | Reattach a detachable session |
| `sbx exec ...` | Run another command in an existing sandbox |
| `sbx sync [SELECTOR] [--all] [--fetch] [--push]` | Exchange committed branches and run sync hooks |
| `sbx stop [SELECTOR]` | Stop matching sandboxes |
| `sbx ports [SANDBOX]` | List, publish, or unpublish guest TCP ports |
| `sbx rm [--all] [--force] SELECTOR` | Remove sandboxes. `--force` can discard uncommitted work |
| `sbx cp SOURCE DESTINATION` | Copy a file to or from a sandbox |
| `sbx diagnose` | Check local prerequisites (`doctor` is an alias) |
| `sbx update` | Install the latest published stable LibreSBX release |

Selectors match sandbox names or starting directories. See `sbx --help`,
`sbx help COMMAND`, or `man sbx` for complete syntax, matching rules, and options.

LibreSBX accepts the Docker Sandbox-style commands listed above without
requiring Docker.

## Work with a sandbox

### Choose how the guest accesses your files

By default, when you run LibreSBX from a Git worktree, the sandbox gets its own
writable snapshot. It includes untracked and ignored files, so do not keep
secrets in the repository directory if the sandbox must not receive them. Guest
edits do not modify the host checkout.

`--disable-git-isolation` instead exposes the host Git worktree directly, with
read-write access. LibreSBX already uses live access outside Git worktrees and
for `--bind` paths. Guest edits affect host files immediately. This
invocation-only override cannot be saved. It can resume a live sandbox created before the directory
became a Git worktree. Use `--ro-bind` for read-only access.

The default `--git-seed-mode fast` creates sandboxes faster and uses less disk
space. `--git-seed-mode hardened` makes the sandbox's Git data fully
independent, using more time and disk space.

[OpenCode setup](docs/credential-isolation.md#opencode) and [harness caching](docs/credential-isolation.md#harness-program-cache).

### Reuse and inspect sandboxes

Ordinary runs reuse the newest compatible sandbox, including stopped ones. They
do not implicitly refresh preparation after template image/`COPY`/`RUN`
changes. Use `--refresh` to compare inputs, safely replacing stale/uncertain
preparation after final sync. Missing or invalid cache invokes an authoritative
check.

`--no-refresh` overrides saved refresh. `--new` uses current inputs;
`--new --refresh` is rejected. Use `--name SELECTOR` to select a specific sandbox;
it always resumes that sandbox with its recorded configuration, even when
refresh is configured. `--dry-run` previews without writes.
Same-generation damage is not repaired; use `--new`/removal. Earlier
development sandboxes with uncertain detachable sessions are not migrated;
refresh or recreate them.

A sandbox remains running after a command finishes; use `--autostop` to stop it.

```bash
sbx exec -it 7486 -- bash
```

`sbx rm --force .` is destructive: it discards uncommitted changes in the guest
and cannot undo changes the guest already made to host files.

### Publish a guest port

Publish, list and remove a port mapping

```bash
sbx ports --publish 8080
sbx ports --json
sbx ports -8080
```

The first publish requires a running sandbox. TCP mappings bind to host
loopback by default. Use `3000:8080/tcp4` for fixed IPv4,
`[::1]:3000:8080/tcp6` for IPv6, or an explicit nonloopback address for remote
access. Changing mappings can briefly interrupt existing forwards.

On stop, microsandbox shuts down the guest. LibreSBX stops forwarding ports
without waiting for guest processes. Mappings remain as configuration.
You can edit them without starting a forward.

```bash
sbx ports devbox +49153:8080/tcp4
sbx ports devbox -49152:8080/tcp
```

Starting or reusing the sandbox with `sbx` creates a new forward on the
retained exact ports. If a port is busy, the listing reports `conflict`, keeps
the exact port, and retries it until available rather than reallocating. A
direct `msb start` cannot restore mappings; use `sbx --name devbox ...`. The
next `sbx` run restores them after login.

### Use Docker in the guest

The built-in Codex and Claude templates come Docker-enabled by default, on
their own disk inside the sandbox. Custom templates get Docker automatically
when their image carries the `com.docker.sandboxes.start-docker=true` label;
use `docker on`/`docker off` or `--no-docker` to choose explicitly.

LibreSBX starts Docker for you automatically when the sandbox is created or
resumed. Docker state lives on the sandbox's own storage, so it survives a
stop and start. See `man sbx` for capacity, storage, and observability
details.

### Take over the browser desktop

Add `--vnc` to a built-in Claude or Codex run. Open the printed link at
<http://127.0.0.1:6901> to control the same Chrome window as the agent.
Chrome DevTools Protocol is available inside the guest at `127.0.0.1:9222`.

The first run uses the regular public agent image and installs Chrome and a
minimal desktop from Google and Ubuntu. Allow a few minutes and about 1 GB of
guest disk space. Restarts reuse the installation.

The link has no password. Keep it on loopback. Only one VNC sandbox can use
port 6901 at a time. VNC takes precedence over Docker mode. Use `--no-vnc`
to override a saved `vnc` setting.

### Detachable sessions

Add `-d` or `--detachable` to an interactive run or `exec` to keep it going
after you disconnect. Press Ctrl-P Ctrl-Q to detach, then reconnect anytime
with `sbx attach` (list what's running with `sbx sessions` first). Multiple
terminals can attach to the same session at once, but there's no historical
output while disconnected, only what happens after you reattach.

A detached session stays alive as long as its sandbox keeps running; stopping
or removing the sandbox ends it.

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

This example hook at `/absolute/path/to/after-sync` runs the project's tests
inside the sandbox.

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
authentication, required microsandbox versions, custom templates, and the
security implications of exposing the host credential file.

## Configuration

LibreSBX uses `$XDG_CONFIG_HOME` when it is an absolute path and otherwise uses
`$HOME/.config`. Global defaults live in `libresbx/config`.
Save project defaults without starting a sandbox.

Command-line values override project configuration, which overrides global
configuration; the default is no refresh. `sbx --refresh --save` or
`sbx --no-refresh --save` sets the project choice and removes its opposite.
Remove the project directive for global `refresh` or `no-refresh`; remove both
directives for the default. Saved environment is plaintext; never store secrets.

## Templates

Templates are named, Dockerfile-like recipes that choose an image and prepare
the guest. Create `libresbx/templates/dev` below the configuration home:

```text
FROM node:22-bookworm
RUN corepack enable
ENV NO_UPDATE_NOTIFIER=1
CMD ["npm", "--version"]
```

Preview, run, override or save:

```bash
sbx --template dev --dry-run true
sbx dev
sbx --template dev /bin/sh
sbx --template dev --save
```

`CMD` sets the default command, replaced by one you supply. `ENTRYPOINT` is
for the rarer case of a fixed launch prefix that always runs first, such as an
init wrapper.

Project templates take precedence over global templates, followed by the
built-in `claude`, `codex`, and `opencode` templates. A built-in agent template without
`FROM` extends the built-in template. Adding `FROM` replaces the built-in image
and setup.

Templates are trusted host configuration. `COPY` can disclose files, and
`RUN` executes with the sandbox's configured workspace, network, and
credentials. Review templates before using them. The complete selector rules
and template grammar live in `man sbx`.

[Nesting](docs/nested-sandboxes.md).

## Development

For pipx development, use `make install`. `make install-man` installs manuals.

[OSV](https://github.com/lirazsiri/libresbx/actions/workflows/osv.yml) and [Aikido](https://intel.aikido.dev/malware) check [test dependencies](requirements-test.txt).

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
