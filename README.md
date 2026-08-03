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

The OAuth-backed Codex and Claude quick start below requires Microsandbox CLI
0.6.7 or newer. The 0.5.3 baseline remains sufficient for ordinary commands
that do not use the newer credential-isolation features.

## Quick start: run, commit, and review

Start in a conventional Git worktree with Codex or Claude already signed in on
the host:

```bash
cd ~/src/my-project
sbx codex
```

LibreSBX creates or reuses a sandbox for this project and runs the built-in
Codex template. Ask the agent to make its changes and commit them to a guest
branch. When the workload exits, LibreSBX returns committed guest branches as
remote-tracking refs without changing the host checkout or its local branches.

Treat all returned work as untrusted. Inspect the concrete ref prefix printed
by LibreSBX—the usual prefix is `sbx`, but a collision-free variant may be
chosen—and review before importing anything:

```bash
git branch -r
git log --stat sbx/main
git diff HEAD..sbx/main
git merge sbx/main                 # only after review
```

To send later host commits into the same guest, synchronize and merge the
reserved ref from inside the guest:

```bash
sbx sync [SELECTOR] [--all]
sbx exec -- git merge host/main
```

Without `--all`, the selector must identify one sandbox and defaults to the
current directory. With `--all`, LibreSBX synchronizes every match in the
selector's scope; use `/ --all` for the complete inventory.

When finished, remove the sandbox explicitly:

```bash
sbx rm .
```

Removal preserves commits already returned to the host. It refuses an isolated
workspace with uncommitted changes; `sbx rm --force .` is destructive and
discards those guest changes. It cannot undo writes already made through live
mounts.

Other normal runs follow the same shape:

```bash
sbx claude                         # use the built-in Claude template
sbx -t codex /bin/bash             # replace the template entrypoint
sbx python3 -m pytest -q            # run an ordinary command
sbx path/to/project codex           # choose another project directory
sbx --no-net npm test               # disable guest networking for one run
sbx --dry-run command arg           # preview without starting anything
```

`codex` and `claude` are built-in template names, not additional top-level
commands. Managed invocations have the form `sbx [DIRECTORY] [COMMAND [ARG...]]`;
the `run` command is normally implicit. Run options precede the directory or
workload, including with explicit `run`: use `sbx --no-net run codex`.

## Choose the workspace boundary

For a supported Git worktree, the default workspace is an isolated writable
snapshot. It includes untracked and ignored files, so do not keep secrets in
the repository directory if the sandbox must not receive them. Guest edits do
not modify the host checkout, and committed branches are returned automatically
after managed `run` and `exec` operations and before `stop` and `rm`.

`--disable-git-isolation` instead live-mounts the host Git worktree. Non-Git
directories and every `--bind` path are also live writable host mounts. In
these modes, the untrusted guest can modify host files immediately; any
best-effort protection of known configuration files is not a security
boundary. The Git isolation override applies to one invocation and cannot be
saved. Use `--ro-bind` when a private read-only copy is sufficient.

The default `--git-seed-mode fast` favors creation speed and disk sharing.
`--git-seed-mode hardened` creates a fully independent seed at greater time and
space cost. Seed mode is part of sandbox identity. The Git seed is only for
creating an isolated workspace; synchronization reads guest branches directly.

## Work with a sandbox

LibreSBX normally reconnects to the most recently created compatible sandbox
for a project. Use `--new` for another sandbox, or `--name SELECTOR` to select a
specific sandbox for a managed run. Reconnecting preserves the selected
sandbox's existing configuration and private state. Use `sbx exec` for an
additional command inside an existing sandbox:

```bash
sbx --new codex
sbx --name 7486 codex
sbx exec -it 7486 -- bash
```

Save a small set of project defaults without starting a sandbox:

```bash
sbx --cpus 4 --memory 8G --no-net --save
```

Explicit command-line values override project configuration, then global
configuration; lifecycle defaults to `keepalive`. Save `autostop` to stop the
microVM after each session or `keepalive` to keep it available. `--save` exits
without starting a sandbox.

Interactive managed runs and `exec` can use `--detachable`. LibreSBX prefers
compatible `dtach` 0.9 already available in the guest. When it is absent, the
first request injects the packaged fallback into that sandbox only; later
requests reuse it. Injection does not use a guest package manager or modify
the selected image, and the packaged fallback currently supports Linux x86-64
guests only. Failures while locating, copying, or publishing the fallback are
reported with concise actionable errors. Once an executable is selected, an
actual `dtach` operation failure is reported as an operation error and does not
trigger fallback replacement.

Press Ctrl-P Ctrl-Q to detach, then use `sbx sessions` and `sbx attach` to find
and reconnect. Detachable sessions retain a live PTY but no historical output
while disconnected. `sbx stop` and unforced removal refuse while a detachable
session is live; forced removal terminates it.

### Host clipboard paste

On a local Linux desktop, install `wl-paste` from `wl-clipboard` for Wayland or
`xclip` for X11. During an interactive managed `sbx codex` or `sbx claude`
session, press Ctrl+V after copying local files, directories, or an image.
LibreSBX copies supported items into the active guest and inserts their
guest-readable paths; ordinary text paste keeps the agent's normal behavior.

If the clipboard reader is absent, the content is empty or unsupported, or a
transfer fails, LibreSBX forwards the original Ctrl+V so the agent can handle
it. This bridge is limited to those exact managed agent sessions: command
overrides, ordinary commands, `sbx exec`, and `sbx cp` do not use it. It is not
supported on macOS, Windows, or remote hosts. No display, Wayland, or X11
socket is exposed to the guest.

## Git tasks

### Review returned work

LibreSBX mirrors eligible guest branches into sandbox-owned remote-tracking
refs. Force-updated or deleted guest branches update that namespace, and
successful sandbox removal leaves the last returned refs available. Use the
exact prefix printed by synchronization:

```bash
git branch -r
git log sbx/feature
git diff HEAD..sbx/feature
git merge sbx/feature
```

Neither automatic return nor `sbx sync` checks out, merges, rebases, or changes
a host local branch. Review returned commits as you would any other untrusted
change.

### Send host branches to the guest

`sbx sync [SELECTOR] [--all]` first returns eligible guest tips, then replaces the
reserved guest `host/*` remote-tracking namespace with current host local
branches. It transfers committed branch tips only—not tags, uncommitted files,
the index, or worktree state. In the guest, import deliberately with a command
such as `git merge host/branch`.

Without `--all`, synchronization requires one sandbox. With `--all`, it runs
independently for every match in the selector's scope and fails if any result
fails.

### Automate synchronization

Trusted host-side hooks can run after built-in synchronization succeeds. This
example installs a hook under the effective configuration home and adds the
exact absolute path required by the current configuration grammar:

```sh
case ${XDG_CONFIG_HOME-} in
  /*) config_home=$XDG_CONFIG_HOME ;;
  *) config_home=$HOME/.config ;;
esac
hook="$config_home/libresbx/hooks/after-sync"
mkdir -p "$(dirname "$hook")"
cat >"$hook" <<'EOF'
#!/bin/sh
set -eu
[ "$#" -eq 1 ] && [ "$1" = sync ] || exit 0
"$LIBRESBX_GUEST_EXEC" make test
EOF
chmod +x "$hook"
mkdir -p "$config_home/libresbx"
printf 'sync-hook test %s\n' "$hook" >>"$config_home/libresbx/config"
```

If the configuration already has a hook named `test`, replace that line instead
of appending another; duplicate hook names are invalid.

The resulting line is `sync-hook test /absolute/path/to/after-sync` in form,
with the actual absolute configuration-home path substituted. Hooks receive a
reason such as `sync`, `post-run`, `post-exec`, `pre-stop`, or `pre-remove` and
run in configuration order. See the [synchronization hooks
guide](docs/sync-hooks.md) for guest commands, file transfer, composition,
limits, and trust requirements.

### Recover from synchronization failure

The two Git directions and configured hooks are not one transaction. LibreSBX
reports known partial results; repair the failure and retry `sbx sync`, which
converges the namespaces and reruns hooks. Hooks should therefore be safe to
retry. A failed synchronization or cleanliness check prevents ordinary stop or
removal so work is not silently discarded.

## Credentials

Sign in on the host before starting an OAuth-backed agent. Built-in agent
templates and their no-`FROM` overlays broker the current credential at
invocation boundaries instead of mounting the real host credential file.

| Provider | Host authentication | Default guest boundary | If authentication fails |
|---|---|---|---|
| Codex | ChatGPT OAuth from `codex login` | Current access token is bound to `chatgpt.com`; the real `auth.json` stays on the host | Exit the guest session, confirm host login, start a new `sbx codex` invocation, and retry |
| Codex | `OPENAI_API_KEY` | Key is bound to `api.openai.com` | Correct the host environment, start a new invocation, and retry |
| Claude | Subscription OAuth from host `claude` | Built-in and no-`FROM` Claude templates bind the current access token to `api.anthropic.com`; a standalone custom `FROM` Claude template instead projects the real credentials file read-write | Run the host Claude client to refresh if needed, start a new `sbx claude` invocation, and retry |
| Claude | `ANTHROPIC_API_KEY` | Key authentication does not use the subscription credential file | Correct the host environment, start a new invocation, and retry |

An already-open connection keeps its previous credential snapshot after a
rotation, so retry from a new LibreSBX invocation rather than waiting inside a
failed session. OAuth exact-header isolation requires Microsandbox 0.6.7 or
newer; Codex API-key authentication requires 0.6.6 or newer.

Selecting the `claude` template selects Claude credential handling even when
the command is overridden. Such an override keeps the selected template's
credential boundary, but only a built-in/no-`FROM` invocation whose first
command word is `claude` can receive the filtered account-metadata snapshot.

`--disable-credential-isolation` is an explicit temporary escape hatch for
Codex or Claude agent invocations. It live-mounts the provider's real host
credential file read-write. The untrusted guest can read, modify, and refresh
that live credential, and surviving guest processes retain the authority until
the sandbox stops or is removed. The option cannot be saved and the live-mount
and isolated modes use different sandbox identities.

Read [Credential isolation](docs/credential-isolation.md) for the stable
provider boundary, runtime requirements, refresh and retry behavior, Claude
startup metadata, custom-template behavior, and the exact live-mount paths.

## Configuration

LibreSBX uses `$XDG_CONFIG_HOME` as its configuration home when it is an
absolute path; when it is unset or relative, LibreSBX uses `$HOME/.config`.
Global defaults live at `libresbx/config` below that effective configuration
home; `--save` writes the project configuration and prints its path.
Configuration contains one setting per line, for example:

```text
no-net
cpus 4
memory 8G
autostop
template dev
```

Common storable settings correspond to the run options for network, `bind`,
`ro-bind`, CPU, memory, environment, lifecycle, template, and Git seed mode.
Environment values are stored as plain text, so do not save bearer tokens or
other secrets there. Use `man sbx` for the full configuration grammar and
precedence rules.

## Templates

Templates are named, Dockerfile-like recipes that choose an image and describe
guest preparation. Create `libresbx/templates/dev` below the effective
configuration home (template names do
not use filename extensions):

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

Named templates are selected from the project configuration directory, then
the global `libresbx/templates` directory below the effective configuration
home, then the built-in `claude` and `codex` templates. A no-`FROM` template
with one of those built-in names keeps the corresponding built-in image and
managed agent behavior; an explicit `FROM` makes it standalone. LibreSBX can
use a compatible local Linux x86-64 agent installation through a read-only
mount or perform the built-in network installation when it is missing or
incompatible.

Templates are trusted configuration. Their `COPY` instructions can disclose
host files and their `RUN` instructions execute commands with the sandbox's
writable project, network, and exposed credentials. Review templates before
using them. The complete selector rules and the `FROM`, `INCLUDE`, `COPY`,
`RUN`, `ENV`, and `ENTRYPOINT` grammar live in `man sbx`.

## Command reference

LibreSBX supports a practical subset of Docker Sandbox-style commands without
requiring Docker:

| Command | Task |
|---|---|
| `sbx run ...` | Run a template or arbitrary command; usually implicit |
| `sbx ls [SELECTOR]` | List sandboxes for this directory, or use `/` for all |
| `sbx sessions [SELECTOR]` | List detachable sessions |
| `sbx attach [SELECTOR [SESSION]]` | Reattach a detachable session |
| `sbx exec ...` | Run another command in an existing sandbox |
| `sbx sync [SELECTOR] [--all]` | Exchange committed branches for one sandbox, or every scoped match with `--all`, and run sync hooks |
| `sbx stop [SELECTOR]` | Stop matching sandboxes when no live session blocks it |
| `sbx rm [--all] [--force] SELECTOR` | Remove sandboxes; force may discard work |
| `sbx cp SOURCE DESTINATION` | Copy a file to or from a sandbox |
| `sbx diagnose` | Check local prerequisites (`doctor` is an alias) |

Selectors can be a sandbox name fragment or an existing launch directory where
the command permits it. The singular `attach`, `exec`, `sync` without `--all`,
and `cp` commands prefer an exact name and otherwise require one match. The
multi-match `ls`, `sessions`, and `stop` commands use every permitted substring
or directory match, even when one name is exact. `sync --all` uses every match
in its selector's scope. Removal is destructive, so `rm` requires an explicit
selector and refuses multiple matches unless `--all` is given.
`rm --all` uses every match. Forced removal terminates active workloads,
performs final Git synchronization, and discards uncommitted guest changes.

This is not full Docker compatibility. Features that require Docker-specific
state or services are not emulated. Run `sbx --help`, `sbx help COMMAND`, or
`man sbx` for the complete option and behavior reference.

## Development

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
