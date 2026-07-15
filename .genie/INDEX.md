# Plans Index

## Raw

- `kvm-runtime-core` — generic interactive KVM shell, trusted guest artifacts, immutable/read-write projection mechanisms, network modes, and lifecycle confinement; depends on `backend-policy-foundation`.
- `kvm-agent-continuity` — versioned project-scoped Codex and Claude authentication/session adapters; depends on `kvm-runtime-core`.
- `kvm-host-mediated-git-return` — optional isolated clone/branch plus host-only inspected import; depends on `kvm-runtime-core`.

## Simmering

- [Transparent KVM isolation](brainstorms/kvm-isolation-backend/VISION.md) — high-level product vision, threat model, experience contract, architectural direction, and dependent-wish roadmap.

## Ready

## Poured

- [Backend policy foundation](wishes/backend-policy-foundation/WISH.md) — SHIPPED locally to `main` without a pull request; unblocks `kvm-runtime-core`.
