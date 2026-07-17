# LibreSBX

`libresbx` runs commands through one of two isolation backends. The shorter
`sbx` command is an equivalent alias:

- [Microsandbox](https://github.com/superradcompany/microsandbox), the
  default persistent, hardware-isolated microVM backend; or
- bubblewrap (`bwrap`), selected with `--no-kvm`.

There is no fallback. If the requested backend is unavailable or fails,
LibreSBX does not run the command through the other backend or directly on the
host.

## Prerequisites

Install bubblewrap only if you plan to run with `--no-kvm`:

```bash
sudo apt install bubblewrap
```

The default KVM mode is tested with the open-source Microsandbox CLI v0.6.6 on Linux
x86-64. Its official installer is rootless and verifies the release bundle:

```bash
curl -fsSL https://install.microsandbox.dev | sh
msb doctor
```

The invoking user needs read/write access to `/dev/kvm`. No daemon, Docker
account, or privileged container socket is required.

## Installation

```bash
pipx install .
```

This installs both `libresbx` and its `sbx` shortcut.

Or for development:

```bash
pipx install -e .
```

## Usage

```text
libresbx [OPTIONS] <command> [args...]
sbx      [OPTIONS] <command> [args...]
```

| Flag | Description |
|------|-------------|
| `--no-kvm` | Use bubblewrap instead of KVM |
| `--no-net` | Block network access |
| `--ptrace`, `--no-ptrace` | Allow or deny ptrace in bwrap mode |
| `--bind PATH` | Expose an existing path read-write |
| `--ro-bind PATH` | Bind read-only in bwrap; make a private copy in KVM mode |
| `--cpus COUNT` | Set KVM virtual CPUs; Codex and Claude default to all host CPUs |
| `--memory SIZE` | Set KVM memory; Codex and Claude default to 50% of host memory, capped at 32 GiB |
| `--env NAME=VALUE` | Forward one value in KVM mode; repeatable |
| `--template SELECTOR` | Apply an environment template in KVM mode |
| `--save` | Amend `.libresbx` with the supplied settings and exit |
| `--dry-run` | Preview the selected backend without acquiring resources |
| `--help`, `-h` | Show help |

Ptrace flags apply only to bwrap. Both backends allow public network access by
default; `--no-net` blocks it. Bubblewrap selection, network, binds, KVM resources, and KVM
environment values can be supplied on the command line or in `.libresbx`;
command-line values take precedence.

Without an explicit resource setting, Codex and Claude use all available host
CPUs (up to Microsandbox's 256-vCPU limit) and half of physical host memory,
capped at 32 GiB. These are the established attached-agent defaults used by
Docker SBX. The derived values are part of the persistent sandbox identity, so
changing hosts or changing an explicit override selects a correspondingly
sized VM instead of reconnecting to an undersized one.

For example:

```text
no-net
cpus 4
memory 8G
bind /data/output
ro-bind /data/reference
env NODE_ENV=development
template local-tools
```

The configuration contents are hidden inside both backends. In KVM mode,
Microsandbox places a read-only empty-file mount over `.libresbx` after the
live project mount. Ordinary files in the project remain live and writable.
Avoid putting bearer tokens in `env NAME=VALUE` directives because the host
configuration file itself may be committed to Git; prefer the automatic API
key broker or subscription credential mount for agent authentication.

## Environment templates

Environment templates are an explicit KVM-only opt-in. Select one for a
single command with `--template SELECTOR`, or put `template SELECTOR` in the
project's `.libresbx`. The command-line selector takes precedence. A template
combined with `--no-kvm`, or a project that selects both a template and
`bwrap`, is rejected before either backend acquires resources.

A simple extensionless name such as `local-tools` resolves to the user-global
file `$XDG_CONFIG_HOME/libresbx/templates/local-tools`, or
`$HOME/.config/libresbx/templates/local-tools` when `XDG_CONFIG_HOME` is unset
or empty. An absolute selector names that file directly. A selector beginning
with `./` is resolved from the project directory; other slash-containing
relative selectors, `..`, and filenames with extensions are rejected. The
template itself is one regular, flat UTF-8 file, not a directory.

The complete, case-sensitive grammar is:

```text
# blank lines and comments are ignored
FROM image@sha256:<64 hexadecimal digits>
COPY source /absolute/guest/destination
COPY "source with spaces" "/absolute/guest/path with spaces"
```

`FROM` is optional and may occur once; `COPY` is optional and repeatable.
Instructions and arguments use shell-like quoting, backslash escaping, and
`#` comments, but do not perform shell command or variable expansion. A
relative `COPY` source is relative to the template file, and `~/` uses the
invoking user's explicit `HOME`. Each source must be a regular file or
directory without symlinks or special entries. Each destination must be an
absolute guest path and may not overlap another copy, a live mount, or the
hidden `.libresbx` path.

With no selector, LibreSBX uses its pinned default image and adds no template
copies. An empty or comment-only selected template also keeps the default
image and adds no copies, but its template digest remains an explicit part of
the sandbox identity. `FROM` replaces the default image only for the selected
plan. `COPY` is an initial private copy made when that named sandbox is first
created; it is guest-mutable, persists on reconnect, and is not refreshed for
an existing sandbox.

Templates are trusted host configuration. A selected template can choose the
guest image and disclose each declared host source to that guest, so review
both the template and its sources before use. Resolution hashes the normalized
image, destinations, source bytes, tree names, kinds, and permission modes;
the digest and resulting sandbox name change when those semantics change.
The resolver detects changes while it reads a source, but it cannot freeze a
source between resolution and the later Microsandbox copy. Keep sources stable
through acquisition. A copied host executable is usable only when its CPU and
userspace ABI match the selected image; LibreSBX does not translate binaries
or bundle their dynamic-library dependencies.

`--dry-run` resolves and validates the template without invoking Microsandbox.
Its `# environment-template` block reports the selector, resolved file,
semantic digest, effective image, normalized `COPY` entries, and the exact
`--copy-file` or `--copy-dir` create plan. It reports host paths and metadata,
not copied file contents.

For example, a user-global template can opt one project into a compatible
local Genie executable without changing LibreSBX itself:

```bash
GENIE="$(readlink -f "$(command -v genie)")"
GENIE_VERSION_FILE="$(readlink -f "$(dirname "$GENIE")/VERSION")"
TEMPLATE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/templates"
mkdir -p "$TEMPLATE_DIR"
printf 'COPY "%s" /usr/local/bin/genie\nCOPY "%s" /usr/local/bin/VERSION\n' \
  "$GENIE" "$GENIE_VERSION_FILE" > "$TEMPLATE_DIR/local-genie"
printf 'template local-genie\n' > .libresbx
sbx --dry-run genie --version
sbx genie --version
```

The source-stability and ABI requirements above apply to this example.

### Examples

```bash
# Persistent Microsandbox VM for coding agents.
sbx codex
sbx claude

# Bubblewrap isolation.
sbx --no-kvm python3 script.py

# Exact arbitrary argv and an explicit environment value.
sbx --env NODE_ENV=test npm test -- --runInBand

# Live output plus a private initial input copy.
sbx --bind /data/output --ro-bind /data/reference make

# Select VM resources.
sbx --cpus 4 --memory 8G codex

# Preview without starting Microsandbox; values are redacted.
sbx --dry-run --env TOKEN=secret command arg
```

## KVM image, agents, and first-run behavior

KVM mode uses the off-the-shelf Node 22 Bookworm OCI image pinned at:

```text
node@sha256:175215a1f306ed5df592434b99cc2019f70624373fe49cb659240a618a846aed
```

Microsandbox pulls and caches that image. `sbx` never builds a kernel, root
filesystem, initramfs, appliance, or custom VM image.

During the first pull, an interactive terminal shows Microsandbox's native
per-layer download and materialization progress. When stderr is redirected or
captured, `sbx` prints a line-oriented status update every 10 seconds instead.
An agent launch with terminal input uses the single PTY allocated by
`msb exec --tty`, including when output is redirected. Piped or otherwise
nonterminal input uses Microsandbox's non-PTY streaming mode. Setup progress
does not add a terminal wrapper or a second PTY. Interactive agent sessions set
`TERM=xterm-256color` and forward
the host's `COLORTERM`, `TERM_PROGRAM`, `TERM_PROGRAM_VERSION`, and
`TERM_FEATURES` when present; an explicit `--env` value takes precedence.

On first networked use, `sbx` installs the canonical agent package inside the
persistent guest if its pinned version is absent:

- `@openai/codex@0.144.5`
- `@anthropic-ai/claude-code@2.1.211`

Later launches verify and reuse the installed version. Each agent gets a
separate persistent VM. Codex is launched with
`--dangerously-bypass-approvals-and-sandbox`; Claude is launched with
`--dangerously-skip-permissions`. Those defaults rely on Microsandbox as the
outer isolation boundary. If no matching API key is available, the host's
existing `~/.codex/auth.json` or `~/.claude/.credentials.json` is mounted as a
single live file at the matching guest path. OAuth providers rotate refresh
tokens, so writes must propagate back to the host for the host and persistent
guest login to remain usable. No other agent-home path is exposed. Other
guest-local state survives reconnects, and project-local configuration is
visible through the live project mount.

If `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` exists on the host for the matching
agent, `sbx` asks Microsandbox to expose only a placeholder in the guest and to
substitute the real key on a verified TLS connection to `api.openai.com` or
`api.anthropic.com`. The raw key is not placed in the guest or command line.
Subscription login files cannot use that API-key protection: their narrow live
mount contains bearer credentials readable and writable by malware running in
the same agent VM. Codex and Claude credentials are never mounted into the
same VM. Revoke the affected login and remove the sandbox after a suspected
compromise; malicious writes may also require logging in again on the host.

## Persistence and filesystem behavior

The sandbox name is deterministic over the project, pinned image, live and
copied paths, network mode, CPU, memory, and enabled secret references. The
same specification reconnects to the same persistent VM. Changing one of
those inputs selects another VM.

The current directory and each `--bind` path are live read-write mounts. Guest
changes appear immediately on the host. This is necessary for coding-agent
work, but a compromised dependency can modify or delete project files,
ignored files, build scripts, and repository-local hooks under `.git/hooks`.
Inspect all of them before running sandbox-produced code on the host.

Each `--ro-bind` source is copied into the guest at the same absolute path
before its VM first boots. The guest receives no live handle to the host
source. It is an initial private snapshot—not an immutable guest path—and is
not recopied on reconnect. A read-only source may not overlap the live project
or another writable mount.

Installed packages, agent state, private copies, and other guest filesystem
changes persist until the named sandbox is removed:

```bash
msb ls
msb rm sbx-<project>-<digest>
```

Removing a sandbox discards its guest state but cannot undo writes already
made through live host mounts.

## Network behavior

Both backends allow public network access by default. Microsandbox retains its
DNS-rebinding and private-address protections; `--no-net` creates a deny-all
policy. The Docker/containerd socket and host network namespace are never
mounted or shared.

## Default bwrap mounts

| Mount | Mode |
|-------|------|
| `/usr`, `/lib`, `/lib64`, `/bin`, `/sbin` | read-only |
| `/etc/alternatives`, `/etc/fonts`, `/etc/ssl`, `/etc/ca-certificates` | read-only |
| `/proc`, `/dev` | standard |
| `/tmp` | tmpfs |
| Current working directory | **read-write** |
| `~/.cargo`, `~/.rustup` when present | read-only |
| PATH directories | read-only |
| current-project Claude session and `~/.claude.json` | read-write |
| selected shared `~/.claude` configuration | read-only |

## Testing

```bash
python3 -m pip install -e ".[test]"
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -v
```

To exercise a real installed executable instead:

```bash
SANDBOX_BIN=/absolute/path/to/sbx python3 -m pytest tests/ -v
```
