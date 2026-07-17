# Plans Index

## Raw

- `kvm-agent-continuity` — advanced project-scoped Codex and Claude host-state import beyond persistent guest login and API-key brokering; depends on the shipped Microsandbox core.
- `kvm-host-mediated-git-return` — optional isolated clone/branch plus host-only inspected import; depends on `kvm-runtime-core`.

## Simmering

- [Transparent KVM isolation](brainstorms/kvm-isolation-backend/VISION.md) — high-level product vision, threat model, experience contract, architectural direction, and dependent-wish roadmap.

## Ready

## Poured

- [Backend policy foundation](wishes/backend-policy-foundation/WISH.md) — SHIPPED locally to `main` without a pull request; unblocks `kvm-runtime-core`.
- `kvm-runtime-core` — SHIPPED locally to `main` as a thin adapter to the open-source Microsandbox runtime; no custom VM runtime, SBX, or Kata integration.
- [Sandbox tooling injection](wishes/sandbox-tooling-injection/WISH.md) — APPROVED plan for repeatable, opt-in guest-native Genie provisioning inside persistent Microsandbox guests.
