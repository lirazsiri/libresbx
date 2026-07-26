# KVM Isolation Backend — Brainstorm Draft

## Seed

Add an optional KVM-backed execution mode to `libresbx` for people running Codex and Claude Code with broad autonomy. Preserve the shell-like `sbx [OPTIONS] <command>` experience, current bind semantics, project-specific agent session continuity, and authenticated network access while placing untrusted build tools and dependencies behind a hardware-virtualization boundary.

The related host-enforced Git return flow should be supported as an optional workflow, not imposed on direct writable-directory users.

## Problem

Bubblewrap reduces accidental and opportunistic host access but still shares the host kernel; users running autonomous coding agents need an optional stronger boundary that does not make their normal agent workflow feel like managing a VM.

## Current Contract Observed

- `sbx [OPTIONS] <command> [args...]` launches one command in the current working directory.
- Network access is allowed by default, ptrace is denied, and the current directory is writable.
- `--bind` and `--ro-bind` expose same-path host directories read-write or read-only.
- Claude detection exposes only the current project's session directory read-write and selected configuration/credential files read-only.
- `--fork` is an unused experiment that will be removed before KVM work; it is not a requirement for the KVM design.
- `.libresbx` stores directory-local defaults and is hidden from the sandbox.
- The implementation is a small Python CLI with no runtime Python dependencies.

## Candidate Decomposition

1. **KVM execution backend (primary):** backend selection, guest lifecycle, immutable/copy-in inputs, explicit persistent shares, command/TTY/env/exit-code compatibility, and Codex/Claude credential/session projections.
2. **Host-mediated Git return (follow-on):** an optional isolated clone/branch workflow whose guest cannot update arbitrary refs in the original repository and whose host side previews then imports the result.

The second depends on the first backend contract but can ship independently and must not be required for direct writable binds.

## Early Design Options

### A. QEMU/KVM + cached guest image + virtio-fs shares

Boot a small Linux guest using QEMU with KVM acceleration. Maintain a cached, versioned base image and use a disposable overlay per launch. Project and explicitly persistent paths cross the VM boundary through separate virtio-fs exports; read-only host inputs are copied into a launch snapshot or image layer rather than live-shared.

- Strengths: mature VM boundary; broad Linux compatibility; flexible TTY/network/device support; read-only and read-write semantics can be modeled explicitly.
- Costs: QEMU/image/kernel provisioning and virtiofsd availability; boot latency; careful UID/path mapping required.

### B. Firecracker/KVM microVM + guest agent + virtio block staging

Use Firecracker and stage all inputs into block images, with a small guest control agent handling command launch and result synchronization.

- Strengths: small device model and fast boot; narrower attack surface.
- Costs: less transparent filesystem sharing; more custom image, networking, and guest-agent machinery; higher compatibility burden for interactive coding-agent use.

### C. Delegate to an installed VM/container manager

Translate `sbx` policy into libvirt, Incus, or another host manager.

- Strengths: lifecycle and image management already exist.
- Costs: heavy/system-specific prerequisites, privilege and daemon assumptions, and weaker control over a stable `sbx`-level contract.

## Provisional Recommendation

Prefer option A, behind an explicit `--backend=kvm`/`--kvm` selector, with the current bubblewrap backend unchanged by default. Treat QEMU, KVM, guest image tooling, and virtio-fs support as capability-checked optional prerequisites. Keep the backend-neutral policy model separate from backend-specific command construction.

## Threat Model Notes

### Intended protections

- Malicious packages, install scripts, and agent-run commands should not execute against the host kernel.
- Guest access to host files should be limited to explicit projections; copied read-only inputs must not provide a write channel to the host.
- Guest persistence should be limited to named paths or an isolated Git return artifact.
- VM teardown must discard unspecified filesystem changes.

### Non-goals / residual exposure

- KVM/QEMU/virtio-fs escape vulnerabilities cannot be eliminated.
- A guest given a writable host share can maliciously change every file in that share; KVM does not make that share safe.
- A networked guest given bearer credentials can exfiltrate those credentials and source code. Read-only mounting prevents mutation, not theft.
- This feature does not promise hostile multi-tenant isolation or defense against a compromised host.
- Protecting remote Git hosting or agent accounts from stolen credentials may require a later credential-broker design and cannot be claimed merely from VM isolation.

## Resolved Decisions

- The initial backend is QEMU with mandatory KVM acceleration on Ubuntu 24.04 x86_64. Firecracker and general cross-distribution/architecture support are out of the first wish.
- A small versioned guest bootstrap image boots the host's trusted Ubuntu kernel directly. Host userland inputs needed to reproduce current bwrap visibility are copied into cached EROFS images and attached read-only; they are never live host shares.
- The current working directory and explicit `--bind` paths remain direct persistent shares by default for interface compatibility. Each share is exported through a synthetic least-privilege virtio-fs tree; `--ro-bind` paths are copied into immutable images.
- QEMU and virtiofsd run as the invoking user under bubblewrap namespaces, with QEMU seccomp sandboxing and access limited to `/dev/kvm`, launch artifacts, sockets, and explicitly exported paths.
- A backend-neutral normalized sandbox specification separates existing policy parsing from bwrap and KVM renderers.
- `--kvm` is additive shorthand for `--backend=kvm`; `--bwrap`/`--backend=bwrap` can override a saved `backend kvm` directory default. Existing bwrap behavior remains the global default.
- A tiny guest bootstrap/control component mounts projections at their original absolute paths, establishes the invoking UID/GID, launches the exact argv without a shell, connects stdio/TTY and signals over a private virtio-serial channel, and returns the command exit status.
- Codex and Claude receive project-scoped private agent homes under `~/.local/state/sbx/kvm/`, seeded from minimum host config/auth and only sessions attributable to the current project. Guest writes persist there, not in the real `~/.codex` or `~/.claude`; the experimental `--fork` mechanism is not carried into KVM mode.
- Codex file-backed authentication is supported initially. OS keyring-backed credentials fail preflight with instructions to use a dedicated file-backed KVM profile or authenticate within the isolated state; the host keyring/socket is never projected.
- `--no-net` creates no guest NIC. The default uses rootless QEMU-compatible egress with no inbound forwarding, disables gateway-to-host-loopback mapping, and warns that the host's externally bound addresses and bearer-credential exfiltration are residual risks unless a later filtered-egress broker is selected.
- The initial support target is Ubuntu 24.04 x86_64 with installable QEMU/KVM, virtiofsd, passt, EROFS, and image utilities. Missing capabilities are reported before any stateful launch work.
- The optional host-mediated Git return workflow is a separate dependent wish. The KVM backend exposes an internal workspace-provider boundary so direct shares and a later isolated-clone provider can coexist.

## Initial Acceptance Signals

- Existing bwrap behavior and tests remain unchanged when KVM mode is not selected.
- `sbx --kvm claude` and `sbx --kvm codex` launch interactively in the same current-working-directory path and return the guest command's exit code.
- Read-only projections cannot alter their host sources; designated persistent projections make guest writes visible on the host.
- Unshared guest writes disappear at teardown.
- Missing KVM/backend prerequisites fail before launch with actionable diagnostics.
- A malicious guest process cannot update the original repository through the optional Git-return mode; only a host-side import step can update an allowed isolated ref.

## Wish Readiness

WRS: ██████████ 100/100

Problem ✅ | Scope ✅ | Decisions ✅ | Risks ✅ | Criteria ✅
