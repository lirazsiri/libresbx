# Plans Index

## Raw

- `kvm-agent-continuity` — advanced project-scoped Codex and Claude host-state import beyond persistent guest login and API-key brokering; depends on the shipped Microsandbox core.
- `kvm-host-mediated-git-return` — optional isolated clone/branch plus host-only inspected import; depends on `kvm-runtime-core`.

## Simmering

- [Transparent KVM isolation](brainstorms/kvm-isolation-backend/VISION.md) — high-level product vision, threat model, experience contract, architectural direction, and dependent-wish roadmap.
- [Sandbox environment templates](brainstorms/sandbox-environment-templates/DRAFT.md) — reusable built-in, user-global, and project-local environment profiles; Genie is example template data, never a hardwired integration.

## Ready

## Poured

- [Backend policy foundation](wishes/backend-policy-foundation/WISH.md) — SHIPPED locally to `main` without a pull request; unblocks `kvm-runtime-core`.
- `kvm-runtime-core` — SHIPPED locally to `main` as a thin adapter to the open-source Microsandbox runtime; no custom VM runtime, SBX, or Kata integration.
- [Sandbox tooling injection](wishes/sandbox-tooling-injection/WISH.md) — BLOCKED after user scope rejection; hardwired Genie plan is superseded by the sandbox-environment-templates brainstorm and must not execute.
