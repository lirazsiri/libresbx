# LibreSBX

LibreSBX runs a command in an isolated environment. The shorter `sbx` command
is an equivalent alias. By default it uses a persistent, hardware-isolated
[Microsandbox](https://github.com/superradcompany/microsandbox) microVM; pass
`--no-kvm` to use bubblewrap instead.

The current project directory is writable from the sandbox so coding tools can
edit it. Treat sandbox-produced changes as untrusted, including ignored files
and hooks under `.git/hooks`.

## Install

KVM mode requires Linux x86-64, read/write access to `/dev/kvm`, and the
open-source Microsandbox CLI (tested with v0.6.6):

```bash
curl -fsSL https://install.microsandbox.dev | sh
msb doctor
```

The installer is rootless. No daemon, Docker account, or privileged container
socket is required. Install bubblewrap separately only if you plan to use
`--no-kvm`.

Install LibreSBX from the repository with pipx:

```bash
pipx install .
```

For an editable development install, use `pipx install -e .`.

## Usage

```text
sbx [OPTIONS] <command> [args...]
```

Common examples:

```bash
sbx codex                              # persistent coding-agent VM
sbx claude                             # persistent coding-agent VM
sbx --no-kvm python3 script.py         # bubblewrap instead of KVM
sbx --no-net npm test                  # deny network access
sbx --cpus 4 --memory 8G codex         # choose VM resources
sbx --env NODE_ENV=test npm test       # set a VM environment value
sbx --bind /data/output make           # add a writable host path
sbx --ro-bind /data/reference make     # read-only bind or private VM copy
sbx --dry-run command arg              # preview without running anything
sbx --verbose codex                    # show template COPY/RUN preparation
```

Unless overridden, Codex and Claude use all host CPUs (up to 256) and half of
host memory (up to 32 GiB).

Both backends allow public network access unless `--no-net` is set. There is
no fallback: if the selected backend fails, LibreSBX never runs the command on
the host or silently switches backends. Run `sbx --help` or `man sbx` for the
complete option reference.

## Project configuration

LibreSBX does not read configuration from the project checkout. Put reusable
options in the host-owned config tree instead:

```text
${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/config
${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/projects/<encoded-project>/config
```

The project directory name is one flat path-encoded string, so the config tree
does not mirror deeply nested source paths. Command-line options override the
project config, which overrides the global config.

```text
# config
no-net
cpus 4
memory 8G
bind /data/output
ro-bind /data/reference
env NODE_ENV=development
template local-tools
```

Supported directives are `kvm`, `bwrap`, `no-net`, `ptrace`, `bind PATH`,
`ro-bind PATH`, `cpus COUNT`, `memory SIZE`, `env NAME=VALUE`, and
`template SELECTOR`. `--save` adds explicitly supplied command-line settings
to the current project's host config without replacing settings you did not
mention.

Repository-local `.libresbx` files are ignored. Do not put bearer tokens in
config files: they are host-side files and are not projected into the sandbox.

## Environment templates

Templates customize the filesystem and base image of a KVM sandbox. They are
plain, extensionless UTF-8 files. They do not apply to bubblewrap.

### Where templates live

A simple selector such as `local-tools` loads this user-global file:

```text
${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/templates/local-tools
```

When `XDG_CONFIG_HOME` is unset or empty, that is
`$HOME/.config/libresbx/templates/local-tools`.

The global default template is:

```text
${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/template
```

The per-project default template is:

```text
${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/projects/<encoded-project>/template
```

LibreSBX applies the project default template, then the global default
template, when neither `--template` nor a config file selects another template.
Precedence is command line, then project config, then global config, then
project default template, then global default template. If none exists,
commands keep the ordinary no-template behavior.

The supported selector forms are:

| Selector | Location |
|---|---|
| `local-tools` | The user-global template directory above |
| `./local-tools` | A file relative to the project directory |
| `/absolute/path/local-tools` | That exact file |

Template filenames must not have an extension. Other slash-containing relative
paths and `..` are rejected.

### Create and use a template

This example creates a small Git configuration beside the template and copies
it into the guest:

```bash
TEMPLATE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/templates"
mkdir -p "$TEMPLATE_DIR"
printf '[user]\n  name = Sandbox User\n' > "$TEMPLATE_DIR/gitconfig.txt"
printf 'COPY gitconfig.txt /root/.gitconfig\n' > "$TEMPLATE_DIR/dev"

sbx --template dev --dry-run git config --list
sbx --verbose --template dev git config --list
```

To select it for every command in the current project, save it into the
host-owned project config:

```bash
sbx --template dev --save
sbx git config --list
```

Select a template with `--template SELECTOR`. The command-line value takes
precedence over `template SELECTOR` in config, which takes precedence over the
optional host-owned default template files.

### Template format

The complete, case-sensitive grammar is:

```text
# blank lines and comments are ignored
FROM image@sha256:<64 hexadecimal digits>
COPY source /absolute/guest/destination
COPY "source with spaces" "/absolute/guest/path with spaces"
RUN command | with "$shell" syntax # passed to /bin/sh -c
PROFILE name ["executable", "fixed-argument"]
PROFILE_ENV name KEY=value
```

`FROM` is optional and may appear once. It replaces LibreSBX's default image
for the selected sandbox and must contain a complete SHA-256 digest. Without
it, LibreSBX uses its pinned Node 22 Bookworm image.

`COPY` is optional and repeatable. It accepts a regular file or directory and
makes an initial private copy at an absolute guest path. Relative sources are
resolved from the directory containing the template; sources beginning with
`~/` use the invoking user's home directory. Sources may not contain symlinks
or special files, and destinations may not overlap each other or a live mount.

`FROM`, `COPY`, and `PROFILE_ENV` arguments support shell-like quoting and
backslash escaping. They do not perform shell command or variable expansion.

`RUN` is optional and repeatable. It is the familiar Dockerfile-style shell
form: after indentation and the separating whitespace are ignored, the exact
nonempty remainder of the line—including quotes, pipes, `$`, inline `#`, and
trailing whitespace—is passed to `/bin/sh -c`. Instructions run in order at
the project working directory, after any Codex or Claude bootstrap, and must
all succeed before the requested command starts.

`PROFILE` defines a named fixed command as a nonempty JSON array of nonempty
strings. Names match `[a-z][a-z0-9_-]*`. `PROFILE_ENV` adds one environment
value to an already available profile; duplicate keys are rejected. The
built-in profiles are `codex` and `claude`, and a template can replace either
or add another profile:

```text
PROFILE codex ["codex", "exec", "--dangerously-bypass-hook-trust"]
PROFILE_ENV codex TOOLING_MODE=enabled
```

Launch a profile with `sbx run PROFILE [args...]`. The profile's fixed argv is
followed by unchanged user arguments, then the resolved executable goes
through the same agent detection, authentication, bootstrap, terminal, and
default agent-flag behavior as a direct command. Config `env` values override
profile values, and explicit `--env` values override both.
Profile environment applies only to profile launches. Dry-run shows every
profile environment name as `NAME=<redacted>` and never prints its value.

The exact first command token `run` is reserved for profile dispatch. To run a
program literally named `run`, provide a path such as
`sbx /usr/local/bin/run args`. Built-in profiles work with either backend like
their direct equivalents; template-defined profiles require their explicit
KVM-only template.

### Persistence and safety

A copied source is mutable inside the guest and persists when LibreSBX
reconnects to that sandbox. It is not refreshed on reconnect. Changing the
template or a copied source selects a different sandbox; use `--dry-run` to
inspect the resolved file, image, copies, preparation commands, effective
profile registry, selected profile, final argv, and create command before
launching. Dry-run does not create a guest or execute `RUN`.

For a template with `RUN`, LibreSBX writes one digest-keyed readiness marker
only after all instructions succeed. A ready reconnect skips them. If an
existing managed guest has no valid marker, LibreSBX warns that all
guest-private state will be lost, freshly inspects its managed and exact
identity labels, then removes and recreates it. Unsafe or malformed inspection
data fails closed and requires manual cleanup. A failed instruction prevents
later instructions and the workload and uses the same guarded cleanup. The
provider does not offer atomic inspect-and-remove, so a concurrent name change
between those adjacent operations remains a residual race.
After verifying ownership, manual cleanup uses
`msb rm --force --quiet <sandbox-name>` because prepared guests are running.

Templates are trusted host configuration. A template can select the guest
image, disclose every declared source, and execute arbitrary shell commands
with public network access, the live writable project, and any projected agent
authentication available to that sandbox. Review it and keep template sources stable
while the sandbox is being created. Host executables also need to match
the selected image's CPU and userspace ABI; LibreSBX does not bundle their
shared-library dependencies.

An empty or comment-only template is valid. It keeps the default image and
adds no copies, while remaining a distinct selected template.

## Files, credentials, and persistence

The project directory and every `--bind` path are live read-write host mounts.
In KVM mode, each `--ro-bind` is instead an initial private copy at the same
path. Guest changes to a private copy do not reach the host, but the copy is
mutable and persists in the VM.

Codex and Claude each use a separate persistent VM. When the matching
`OPENAI_API_KEY` or `ANTHROPIC_API_KEY` is present, Microsandbox substitutes it
only for verified TLS requests to the provider. Otherwise, if a matching host
login file exists, LibreSBX mounts it into that agent's VM so subscription login
and token rotation continue to work. That login file contains a bearer
credential that code in the VM can read and modify; revoke it after a suspected
compromise.

Inspect or remove persistent VMs with Microsandbox:

```bash
msb ls
msb rm --force --quiet sbx-<project>-<digest>
```

Removing a VM discards its guest state but cannot undo writes already made
through live host mounts.

## Development

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To test a separately installed executable:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
