# Plans Index

## Raw

- `kvm-agent-continuity` — advanced project-scoped Codex and Claude host-state import beyond persistent guest login and API-key brokering; depends on the shipped Microsandbox core.

## Simmering

- [Transparent KVM isolation](brainstorms/kvm-isolation-backend/VISION.md) — high-level product vision, threat model, experience contract, architectural direction, and dependent-wish roadmap.

## Poured

- [Host-to-guest image and file paste](wishes/host-to-guest-paste/WISH.md) — APPROVED user-triggered input shim using existing Microsandbox copy and guest-path paste, with no clipboard monitoring, output proxy, or host-display exposure.

- [Remove the Bubblewrap backend](wishes/remove-bubblewrap-backend/WISH.md) — SHIPPED locally as a Microsandbox/KVM-only runtime with no backend-selection surface.

- [Git-aware private KVM workspaces with host-mediated return](wishes/kvm-host-mediated-git-return/WISH.md) — APPROVED; 4 execution groups ready.

- [Backend policy foundation](wishes/backend-policy-foundation/WISH.md) — SHIPPED locally to `main` without a pull request; unblocks `kvm-runtime-core`.
- `kvm-runtime-core` — SHIPPED locally to `main` as a thin adapter to the open-source Microsandbox runtime; no custom VM runtime, SBX, or Kata integration.
- [Sandbox environment templates](wishes/sandbox-environment-templates/WISH.md) — APPROVED flat extensionless `FROM`/`COPY` templates; real local Genie injection is the generic end-to-end proof.
- [Docker SBX interface compatibility](wishes/docker-sbx-interface-compatibility/WISH.md) — SHIPPED stable 80/20 Docker-style CLI surface over existing LibreSBX/Microsandbox contracts while preserving prioritized wrapper shorthand.
