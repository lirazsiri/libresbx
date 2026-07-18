# LibreSBX

LibreSBX runs coding agents and ordinary commands in isolated sandboxes. By
default it uses a persistent, hardware-isolated
[Microsandbox](https://github.com/superradcompany/microsandbox) microVM. It can
also use bubblewrap for lightweight local isolation.

The installed `sbx` command is a convenience alias for `libresbx`. The examples
below use the shorter command.

The current project is writable from the sandbox so coding agents can edit it.
Treat those changes as untrusted until you review them. LibreSBX never falls
back to running a command directly on the host.

## Install

Microsandbox mode requires Linux x86-64, access to `/dev/kvm`, and the
Microsandbox CLI:

```bash
curl -fsSL https://install.microsandbox.dev | sh
msb doctor
```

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
sbx codex                         # shorthand for: sbx run codex
sbx claude                        # shorthand for: sbx run claude
sbx python3 script.py             # run an ordinary command
sbx --no-net npm test             # run without network access
sbx --no-kvm python3 script.py    # use bubblewrap instead of a microVM
sbx --dry-run command arg         # preview without starting anything
```

The project directory is writable. Network access is allowed unless
`--no-net` is set.

Useful options:

| Option | Purpose |
|---|---|
| `--bind PATH` | Add another writable host path |
| `--ro-bind PATH` | Add a read-only bind or private microVM copy |
| `--cpus COUNT` | Set virtual CPUs |
| `--memory SIZE` | Set memory, such as `4G` |
| `--env NAME=VALUE` | Set an environment value |
| `--template NAME` | Prepare the sandbox with a template |
| `--save` | Save the supplied options for this project |
| `--verbose` | Show template preparation commands |

Run `sbx --help`, `sbx help COMMAND`, or `man sbx` for the full command
reference.

## Command model

LibreSBX has a small set of explicit commands: `run`, `ls`, `exec`, `stop`,
`rm`, `cp`, `version`, `diagnose` (alias: `doctor`), and `help`.

If the first word is not one of those commands, LibreSBX treats the whole line
as a workload to run. These pairs are equivalent:

```text
sbx python3 script.py     = sbx run -- python3 script.py
sbx codex                 = sbx run codex
sbx claude                = sbx run claude
```

`codex` and `claude` are built-in run profiles, not additional top-level
commands.

## Sandbox reuse

LibreSBX reuses a persistent sandbox when the project and its effective
sandbox settings match. The selected agent, image or template, network policy,
CPU and memory, mounts, and exposed credentials all help identify the sandbox.

Changing one of those settings selects a fresh sandbox. The previous sandbox
remains available until you remove it. With those settings unchanged, changing
an ordinary command or its arguments reuses the existing sandbox, so repeated
commands keep installed tools and other private sandbox state.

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
| `env NAME=VALUE` | Set an environment value |
| `template NAME` | Select a template from the next section |

Project settings saved with `--save` override global settings. Command-line
options override both.

Environment values are stored as plain text. Do not save bearer tokens or
other secrets in configuration files.

## Templates

Templates prepare a Microsandbox before the requested command starts. They use
a small Dockerfile-like syntax and can:

- choose a pinned base image;
- copy files or directories into the sandbox;
- run setup commands;
- define reusable command profiles.

Templates apply only to Microsandbox mode.

### Create your first template

Create a template named `dev`:

```bash
mkdir -p ~/.config/libresbx/templates
cat > ~/.config/libresbx/templates/dev <<'EOF'
RUN corepack enable
PROFILE npm-version ["npm", "--version"]
PROFILE_ENV npm-version NO_UPDATE_NOTIFIER=1
EOF
```

Preview it before running anything:

```bash
sbx --template dev --dry-run true
```

Then use the template:

```bash
sbx --verbose --template dev codex
sbx --template dev run npm-version
```

Save it as the default for the current project:

```bash
sbx --template dev --save
```

### Where templates live

Named templates live in:

```text
~/.config/libresbx/templates/
```

If `XDG_CONFIG_HOME` is set, replace `~/.config` with its value. For example,
`--template dev` selects `$XDG_CONFIG_HOME/libresbx/templates/dev`.

You can also select a file explicitly:

| Selector | Meaning |
|---|---|
| `dev` | The named template `dev` in the template directory |
| `./dev` | A template file in the current project |
| `/opt/libresbx/dev` | A template at an absolute path |

Template names do not use filename extensions.

The template directory contains templates only. Keep files used by `COPY`
elsewhere and refer to them with an absolute path or a path beginning with
`~/`.

LibreSBX also supports default template files. A project default takes
precedence over the global default. Use `--template NAME --save` instead of
editing the project default path by hand. The complete location and precedence
reference is in `man sbx`.

### Template instructions

Templates support five instructions:

```text
FROM image@sha256:<64-hex-digit-digest>
COPY /absolute/host/path /absolute/guest/path
RUN shell command
PROFILE name ["executable", "fixed-argument"]
PROFILE_ENV name KEY=value
```

Blank lines and lines beginning with `#` are ignored. Instruction names are
case-sensitive.

#### `FROM`

Selects the sandbox image. The image must include a complete SHA-256 digest:

```text
FROM node@sha256:175215a1f306ed5df592434b99cc2019f70624373fe49cb659240a618a846aed
```

`FROM` is optional and may appear once. Omit it to use LibreSBX's default
image.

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

#### `PROFILE`

Defines a reusable command. The command is a JSON array:

```text
PROFILE npm-version ["npm", "--version"]
```

Run it with:

```bash
sbx --template dev run npm-version
```

Profile names use lowercase letters, numbers, `_`, and `-`, and must start with
a letter. A template may add profiles or replace the built-in `codex` and
`claude` profiles.

#### `PROFILE_ENV`

Adds an environment value to a profile:

```text
PROFILE_ENV npm-version NO_UPDATE_NOTIFIER=1
```

For a custom profile, put `PROFILE_ENV` after its `PROFILE` instruction.

### Quoting and safety

`FROM`, `COPY`, and `PROFILE_ENV` support shell-like quoting for spaces, but do
not expand shell commands or variables. `PROFILE` uses JSON. `RUN` uses shell
syntax.

Templates are trusted configuration. `COPY` can disclose host files, and `RUN`
can execute arbitrary commands with the writable project, available network,
and credentials exposed to that sandbox. Review a template before using it.

## Docker Sandbox-style commands

LibreSBX supports a practical subset of Docker Sandbox commands without
requiring Docker:

| Command | Purpose |
|---|---|
| `sbx run ...` | Run an agent profile or arbitrary command |
| `sbx ls` | List sandboxes |
| `sbx exec ...` | Execute a command in a sandbox |
| `sbx stop ...` | Stop sandboxes |
| `sbx rm --force ...` | Remove sandboxes |
| `sbx cp ...` | Copy between the host and a sandbox |
| `sbx version` | Show version information |
| `sbx diagnose` (alias: `sbx doctor`) | Check local prerequisites |

Examples:

```bash
sbx run codex ./project -- --model gpt-5
sbx run -- python3 -m pytest -q
sbx ls --json
sbx exec -it -e TERM -w /workspace devbox -- bash
sbx stop devbox
sbx rm --force devbox
sbx cp ./report.txt devbox:/workspace/report.txt
```

For `run`, write a relative workspace as `./project`, not `project`. Arguments
after `--` are passed unchanged. Run `sbx help COMMAND` for each command's
supported options.

This is not full Docker compatibility. Features that require Docker-specific
state or services are not emulated.

## Files, credentials, and persistence

The project directory and every `--bind` path are live writable host mounts.
Sandbox code can modify project files, ignored files, build configuration, and
hooks under `.git/hooks`.

In Microsandbox mode, `--ro-bind` and template `COPY` create private copies.
Changes to those copies do not reach the source, but the copies persist in the
sandbox.

Codex and Claude use separate persistent sandboxes. When an API key is not
provided, LibreSBX may mount the agent's existing login file so subscription
authentication continues to work. Code inside that agent sandbox can read and
modify the mounted credential. Revoke it after a suspected compromise.

Removing a sandbox discards its private state but cannot undo writes already
made through live mounts.

## Development

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
