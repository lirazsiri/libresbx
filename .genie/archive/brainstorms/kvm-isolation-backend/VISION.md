# Vision: Transparent KVM Isolation for Coding Agents

| Field | Value |
|-------|-------|
| **Slug** | `kvm-isolation-backend` |
| **Updated** | 2026-07-16 |
| **Artifact** | Product vision and roadmap |

## The intention

`sbx --kvm <command>` should feel like launching a local shell command while
putting agent-run build tools and dependencies behind a real virtual-machine
boundary. Bubblewrap remains the default. The KVM mode is optional and is
implemented as a thin adapter to the open-source
[Microsandbox](https://github.com/superradcompany/microsandbox) runtime.

The target user runs Codex or Claude Code with broad autonomy on an Ubuntu
workstation. A malicious package, install script, compiler plugin, or other
agent-invoked program should encounter a guest kernel and only the host paths
the user deliberately exposed.

## Product contract

- `--kvm` selects Microsandbox explicitly; `--bwrap` selects the existing
  default explicitly. A backend failure never falls back to the host or the
  other backend.
- The exact command, arguments, working directory, terminal behavior, output,
  and exit status remain recognizable as an ordinary shell launch.
- The current directory and each `--bind` path are live writable mounts, so
  useful changes appear immediately on the host.
- Each `--ro-bind` is copied privately into the guest before its first boot.
  Guest changes to that copy cannot change the host original.
- Network access is allowed unless `--no-net` is selected. Explicitly forwarded
  environment values are deny-by-default and visible in a redacted dry-run.
- A deterministic project-and-policy identity reconnects compatible launches
  to persistent guest state. The user removes that state explicitly with
  `msb rm`.
- The workload uses an off-the-shelf Node OCI image pinned by digest and cached
  by Microsandbox. First launch may pull it; warm launches should feel like a
  shell.
- Canonical pinned Codex and Claude packages are installed inside separate
  agent VMs on demand. Without a matching API key, only that agent's host
  subscription credential file is live-mounted into its VM so OAuth refresh
  rotation stays synchronized. Guest-local state survives reconnects.
- When a matching host provider API key exists, Microsandbox substitutes it on
  verified provider TLS connections rather than placing the raw value in the
  guest or command line.
- Backend, network, projection, resource, and environment settings work through
  both command-line flags and `.libresbx`, with command-line precedence. The
  configuration contents are masked inside either sandbox. Ptrace remains
  bwrap-only. The discarded fork and fork-cleanup experiment is not part of
  this interface.

## What this protects

- Untrusted workload code runs on a guest kernel, not directly on the host
  kernel.
- Host filesystem visibility comes only from the explicit projection plan.
- Private input copies retain no live handle through which the guest can
  modify their host originals.
- Guest-internal packages, tools, login state, and other changes stay in the
  named VM until it is removed.
- The Docker/containerd socket, host network namespace, unrelated home
  directories, and undeclared host paths are not shared.

The useful guarantee is containment of ordinary malicious dependency code to
the guest, declared writable mounts, deliberately provided secrets, and
permitted network destinations, assuming no virtualization or filesystem
escape.

## What this does not protect

- A guest can read, delete, corrupt, or replace anything deliberately exposed
  read-write, including ignored files and `.git/hooks` inside a shared checkout.
- A networked guest can exfiltrate source, forwarded environment values, or
  the subscription credential mounted into that agent VM. It can also corrupt
  that host credential file and force a new login.
- Removing a sandbox cannot undo writes already made through live host mounts.
- KVM, libkrun, Microsandbox, filesystem-sharing, host-kernel, firmware, and
  CPU vulnerabilities remain possible escape paths.
- This first version does not guarantee repository integrity, source
  confidentiality, hostile multi-tenancy, or an escape-proof VM.

## Architecture boundary

`sbx` owns only a small host-side plan and session adapter:

1. The plan validates exact argv, cwd, TTY mode, intentionally forwarded
   environment, network mode, resources, and filesystem projections.
2. It turns writable projections into Microsandbox live mounts and read-only
   projections into private pre-boot copies.
3. It gives the sandbox a deterministic identity, refuses foreign or
   mismatched state, creates or reconnects it, bootstraps a pinned agent when
   necessary, and executes the command.
4. It resolves `msb` only from conventional absolute install paths and never
   interprets a repository-controlled helper as the runtime.

Microsandbox owns KVM/libkrun boot, the guest kernel, OCI-image caching,
storage, networking, streaming/TTY transport, and VM lifecycle. `sbx` does not
contain a kernel builder, root-filesystem builder, initramfs, QEMU launcher,
guest controller, package-repository rollback system, or VM protocol.

Docker Sandbox/SBX was rejected because the usable integration is proprietary.
Kata was considered and deliberately not future-proofed into this adapter.
Either decision can be revisited later as an actual replacement, not as a
speculative abstraction in the current implementation.

## Remaining optional work

### Advanced agent continuity

The core supports pinned agents, persistent guest-local login, and brokered
host API keys. If needed later, a separate feature can import project-scoped
session history or configuration beyond the single subscription credential.
It must be opt-in, distinguish host-owned material from guest-writable
sessions, and use synthetic fixtures in tests rather than real credentials.

### Host-mediated Git return

A separate optional mode can give the guest an isolated clone and branch
without access to arbitrary refs in the original repository. After the guest
exits, a host-only step can preview and import the allowed result. Direct live
writable-directory mode must remain available.

## Outcome measures

- Existing bwrap behavior remains regression-free.
- A real KVM smoke test demonstrates a guest kernel, correct cwd, live writes,
  private copies, network modes, exact exit status, and persistent reconnect.
- Codex and Claude install and run inside the VM without live access to their
  real host homes.
- Every exposed capability appears in a redacted plan.
- Cold-pull cost is paid once through the digest-addressed cache; warm launch
  behavior is suitable for ordinary agent sessions.

## Current status

The backend-policy foundation and Microsandbox runtime core are implemented
locally on `main`. Development is local and does not use pull requests unless
that workflow is explicitly restored. Remaining work is optional agent-state
import and host-mediated Git return, not more VM-runtime construction.
