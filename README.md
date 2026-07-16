# bwrapwrap

`bww` runs commands through one of two explicit isolation backends:

- bubblewrap (`bwrap`), the compatible default; or
- [Microsandbox](https://github.com/superradcompany/microsandbox), selected
  with `--kvm` for a persistent, hardware-isolated microVM.

There is no fallback. If the requested backend is unavailable or fails, `bww`
does not run the command through the other backend or directly on the host.

## Prerequisites

Install bubblewrap for the default backend:

```bash
sudo apt install bubblewrap
```

KVM mode is tested with the open-source Microsandbox CLI v0.6.6 on Linux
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

Or for development:

```bash
pipx install -e .
```

## Usage

```text
bww [OPTIONS] <command> [args...]
```

| Flag | Description |
|------|-------------|
| `--kvm` | Use Microsandbox hardware isolation |
| `--bwrap` | Explicitly use bubblewrap, which is the default |
| `--net` | Allow public network access |
| `--no-net` | Block network access, which is the default |
| `--ptrace`, `--no-ptrace` | Allow or deny ptrace in bwrap mode |
| `--bind PATH` | Expose an existing path read-write |
| `--ro-bind PATH` | Bind read-only in bwrap; make a private copy in KVM mode |
| `--cpus COUNT` | Set KVM virtual CPUs |
| `--memory SIZE` | Set KVM memory, such as `2G` or `512M` |
| `--env NAME=VALUE` | Forward one value in KVM mode; repeatable |
| `--save` | Amend bwrap's `.bwrapwrap` configuration and exit |
| `--dry-run` | Preview the selected backend without acquiring resources |
| `--help`, `-h` | Show help |

`--save`, ptrace flags, and `.bwrapwrap` configuration apply only to bwrap.
KVM host paths, network, resources, and environment must be explicit on the
invocation.

### Examples

```bash
# Existing bwrap behavior: isolated with no network.
bww python3 script.py

# Persistent Microsandbox VM for coding agents.
bww --kvm --net codex
bww --kvm --net claude

# Exact arbitrary argv and an explicit environment value.
bww --kvm --net --env NODE_ENV=test npm test -- --runInBand

# Live output plus a private initial input copy.
bww --kvm --bind /data/output --ro-bind /data/reference make

# Select VM resources.
bww --kvm --cpus 4 --memory 8G --net codex

# Preview without starting Microsandbox; values are redacted.
bww --kvm --dry-run --env TOKEN=secret command arg
```

## KVM image, agents, and first-run behavior

KVM mode uses the off-the-shelf Node 22 Bookworm OCI image pinned at:

```text
node@sha256:175215a1f306ed5df592434b99cc2019f70624373fe49cb659240a618a846aed
```

Microsandbox pulls and caches that image. `bww` never builds a kernel, root
filesystem, initramfs, appliance, or custom VM image.

On first networked use, `bww` installs the canonical agent package inside the
persistent guest if its pinned version is absent:

- `@openai/codex@0.144.5`
- `@anthropic-ai/claude-code@2.1.211`

Later launches verify and reuse the installed version. Codex and Claude may
perform their ordinary interactive login inside the guest; their guest-local
state survives reconnects. Project-local configuration is visible through the
live project mount.

If `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` exists on the host for the matching
agent, `bww` asks Microsandbox to expose only a placeholder in the guest and to
substitute the real key on a verified TLS connection to `api.openai.com` or
`api.anthropic.com`. The raw key is not placed in the guest or command line.
Guest login/session files do not receive this protection and can be stolen by
malware running in the same VM; revoke them and remove the sandbox after a
suspected compromise.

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
msb rm bww-<project>-<digest>
```

Removing a sandbox discards its guest state but cannot undo writes already
made through live host mounts.

## Network behavior

Network is denied by default. `--no-net` creates a deny-all Microsandbox
policy. `--net` uses Microsandbox's default public-egress policy, including DNS
rebinding protection; private and link-local destinations are not implicitly
opened. The Docker/containerd socket and host network namespace are never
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
SANDBOX_BIN=/absolute/path/to/bww python3 -m pytest tests/ -v
```
