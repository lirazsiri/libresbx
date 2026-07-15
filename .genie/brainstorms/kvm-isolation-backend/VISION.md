# Vision: Transparent KVM Isolation for Coding Agents

| Field | Value |
|-------|-------|
| **Slug** | `kvm-isolation-backend` |
| **Date** | 2026-07-15 |
| **Artifact** | Product vision and roadmap; not an executable wish |

## North Star

`bww --kvm <command>` should feel like launching a local shell command while placing agent-run build tools and dependencies behind a hardware-virtualized Linux boundary. Users should keep deliberate project persistence, authenticated Codex and Claude Code sessions, familiar paths, terminal behavior, and exit semantics without learning to administer a VM.

The feature is optional. Bubblewrap remains the default, and direct writable-directory mode remains available even after stronger isolated-worktree workflows exist.

## Audience and Primary Scenario

The primary audience is a developer on an Ubuntu workstation who runs Codex or Claude Code with broad autonomy and allows those agents to install and execute repository dependencies. The motivating adversary is a malicious or compromised package, install script, build tool, or agent-invoked command that attempts to escape the project and take over the host user account.

The first supported platform is Ubuntu 24.04 x86_64 with KVM. Additional distributions, architectures, and hypervisors follow only after the core contract is proven.

## Threat Model

### What the KVM mode should protect

- Untrusted workload code runs on a guest kernel, not the host kernel.
- Host filesystem visibility is deny-by-default and derived from an explicit, inspectable projection plan.
- Read-only host inputs are copied or otherwise staged so the guest has no write channel to their originals.
- Only the current directory and explicitly persistent paths reflect guest filesystem changes on the host.
- QEMU, filesystem daemons, image builders, network helpers, and guest-control parsers are treated as attack surfaces and confined with least privilege.
- Repository-controlled files cannot silently grant new host paths, credentials, networking, or backend capabilities. Capability-widening approval belongs to host-owned state and is bound to the reviewed policy.
- Guest shutdown or launch failure discards unspecified changes and leaves no helper processes, mounts, sockets, or partial artifacts.

### What projected capabilities still allow

- A guest can read, delete, corrupt, or replace any path deliberately exposed read-write.
- A networked guest can steal and exfiltrate source, environment values, or bearer credentials deliberately projected into it.
- Directly sharing a Git checkout lets a guest alter worktree files, `.git` metadata, hooks, refs, and configuration available through that share.
- User-mode networking may reach services bound on host addresses unless a later filtered-egress mechanism blocks them.
- KVM, QEMU, virtio-fs, host-kernel, firmware, or CPU vulnerabilities can still permit escape.

The useful initial guarantee is containment of ordinary malicious dependency code to the guest, declared writable projections, deliberately projected secrets, and permitted network destinations, assuming no virtualization/filesystem escape. The feature does not initially guarantee repository integrity, source confidentiality, agent-account safety, hostile multi-tenancy, or an escape-proof VM.

## Experience Contract

- Bubblewrap remains the global default.
- KVM selection is explicit (`--kvm`/`--backend=kvm`) or a host-approved directory default, with an explicit bwrap override.
- Existing supported command argv, cwd, stdio, TTY resize, signals, exit status, bind modes, network default, ptrace intent, and save/dry-run behavior have an explicit compatibility matrix. The unused experimental Claude fork workflow is removed before KVM work and is not a compatibility requirement.
- First launch may prepare trusted artifacts and caches with visible progress; warm launches should feel shell-like.
- Missing packages or capabilities fail before launch with exact Ubuntu remediation.
- Dry-run and verbose output show modes, origins, cache decisions, and helper plans while redacting secret values.
- Network and credential warnings state residual risks once, clearly, without turning every launch into ceremony.

## Architectural Direction

The host side is organized around small explicit contracts rather than a second copy of the current CLI logic:

1. An invocation model carries exact argv, cwd, terminal state, and intentionally projected environment.
2. An isolation policy carries network, ptrace, hidden paths, and projection intents with their origin/provenance.
3. One projection planner canonicalizes paths, rejects ambiguity, establishes precedence, and returns a validated ordered plan used by every backend and provider.
4. Pure backend plans are separate from stateful backend sessions. Sessions own materialization, process lifecycle, signals, wait, and idempotent cleanup.
5. The guest controller is self-contained in a reserved namespace that workload projections cannot shadow. Its versioned protocol treats every guest frame as hostile and defines bounds, state transitions, backpressure, and exit semantics.
6. Agent adapters are versioned compatibility components. They authenticate trusted launchers, select only project-attributable state, separate host-owned credentials/config from guest-writable sessions, and fail closed on unknown schemas.
7. Workspace providers separate direct writable sharing from a later isolated Git checkout/export lease whose host-only finalization can inspect and import an allowed result.

## Security Principles Across All Wishes

- Repository policy may narrow permissions freely; widening host capabilities requires an explicit host-side approval keyed to policy digest and source path.
- Host helpers are resolved to trusted absolute paths and validated before any attacker-influenced execution.
- Guest/bootstrap/kernel images have reproducible build inputs, pinned digests/signatures, a release-bound manifest, and verification before every use.
- Image construction and state synchronization use descriptor-relative no-follow traversal, reject unexpected file types/hardlinks, strip unsafe metadata, and publish atomically after verification.
- QEMU uses no user config, no default/legacy devices, a documented minimal allowlist, a private control socket, and host-side bwrap/seccomp confinement.
- Filesystem daemons run unprivileged with one synthetic least-privilege export and no access to unrelated user files.
- Environment projection is default-deny for credential-like and host-IPC values; compatibility overrides are explicit and inspectable.
- Host code never interprets guest-writable plugins, hooks, config, or state with greater authority than the guest already had.

## Roadmap of Executable Wishes

### 1. `backend-policy-foundation`

Refactor the current Python CLI into explicit invocation, policy, projection, supported direct-Claude adapter, bwrap plan/session, provenance, and typed-error boundaries without changing supported public behavior. Remove the unused fork experiment rather than carrying its UI or overlay machinery into the new architecture. This creates the seam every later wish depends on and establishes behavioral parity tests.

### 2. `kvm-runtime-core`

Deliver a generic interactive KVM shell vertical slice: capability preflight, trusted guest artifacts, direct boot, reserved controller, versioned transport, disposable root, immutable read-only inputs, explicit persistent shares, no-network mode, optional compatible egress, lifecycle cleanup, and confinement of all host helpers. It depends on `backend-policy-foundation`.

Before committing to cached EROFS and a host-kernel strategy, this wish begins with measured feasibility spikes comparing a versioned guest root plus narrow read-only virtio-fs, an uncached staged block image, and content-addressed immutable images. The simplest approach that meets the threat model and compatibility evidence wins.

### 3. `kvm-agent-continuity`

Add trusted-launcher detection and versioned project-scoped adapters for Codex and Claude Code. Separate read-only host-owned auth/config from writable isolated sessions, define file-backed versus keyring behavior, control environment projection, and test resumable project sessions with synthetic state fixtures rather than real secrets. It does not implement or preserve the experimental bwrap fork feature. It depends on `kvm-runtime-core`.

### 4. `kvm-host-mediated-git-return`

Add the optional isolated clone/branch provider. The guest gets no path to arbitrary refs in the original repository; after exit, a host-only step previews changes and imports only an allowed isolated ref or rejects the result. Direct writable-directory mode remains supported. It depends on the workspace lease from `kvm-runtime-core`.

### 5. Later hardening and portability

Filtered egress/credential brokering, broader Ubuntu versions, other distributions/architectures, alternative VMMs, performance pools, and advanced device passthrough are separate evidence-driven work.

## Outcome Measures

- Existing bwrap behavior remains regression-free across the roadmap.
- A KVM guest cannot change undeclared host canaries or read unrelated agent/project state in integration and fault-injection tests.
- Directly persistent changes have correct UID/GID and filesystem semantics; unspecified guest changes disappear.
- Codex and Claude can authenticate, start, and resume project-scoped sessions without live access to the real agent homes.
- Every capability exposed to the guest appears in a redacted projection/policy manifest with an origin and approval state.
- Forced failure at each lifecycle phase leaves the host clean and the next launch recoverable.
- Warm launch latency and cold preparation time/disk usage are measured on the reference Ubuntu host and documented with the commands that produced them.

## Upstream Grounding

- QEMU direct boot, networking, and security guidance: https://www.qemu.org/docs/master/system/linuxboot.html, https://www.qemu.org/docs/master/system/devices/net.html, https://www.qemu.org/docs/master/system/security.html
- Upstream virtiofsd privilege, sandbox, UID/GID, read-only, and export guidance: https://gitlab.com/virtio-fs/virtiofsd/-/blob/main/README.md
- Firecracker's API, block/TAP device, and jailer model: https://github.com/firecracker-microvm/firecracker/blob/main/docs/design.md
- Codex state and credential-storage contracts: https://learn.chatgpt.com/docs/config-file/config-advanced, https://learn.chatgpt.com/docs/auth

## Status

Vision recorded. Execution starts with `backend-policy-foundation`; later wishes must link back to this document and may refine techniques without weakening its threat-model claims.
