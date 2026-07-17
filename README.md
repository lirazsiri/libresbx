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
| `--cpus COUNT` | Set KVM virtual CPUs |
| `--memory SIZE` | Set KVM memory, such as `2G` or `512M` |
| `--env NAME=VALUE` | Forward one value in KVM mode; repeatable |
| `--save` | Amend `.libresbx` with the supplied settings and exit |
| `--dry-run` | Preview the selected backend without acquiring resources |
| `--help`, `-h` | Show help |

Ptrace flags apply only to bwrap. Both backends allow public network access by
default; `--no-net` blocks it. Bubblewrap selection, network, binds, KVM resources, and KVM
environment values can be supplied on the command line or in `.libresbx`;
command-line values take precedence.

For example:

```text
no-net
cpus 4
memory 8G
bind /data/output
ro-bind /data/reference
env NODE_ENV=development
```

The configuration contents are hidden inside both backends. In KVM mode,
Microsandbox places a read-only empty-file mount over `.libresbx` after the
live project mount. Ordinary files in the project remain live and writable.
Avoid putting bearer tokens in `env NAME=VALUE` directives because the host
configuration file itself may be committed to Git; prefer the automatic API
key broker or subscription credential mount for agent authentication.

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
