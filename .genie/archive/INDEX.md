# Archived Plans

These artifacts are retained as implementation history and decision evidence.
They are not active backlog and must not be routed to `work`.

## Shipped Wishes

- [Backend policy foundation](wishes/backend-policy-foundation/WISH.md)
- [Claude host-mediated OAuth boundary](wishes/claude-oauth-boundary/WISH.md)
- [Claude works immediately in fresh sandboxes](wishes/claude-auth-state/WISH.md)
- [Codex host-mediated credentials](wishes/codex-oauth-boundary/WISH.md)
- [Configurable sandbox keep-alive](wishes/configurable-sandbox-keep-alive/WISH.md)
- [Direct host Git synchronization](wishes/direct-host-git-sync/WISH.md)
- [Docker SBX interface compatibility](wishes/docker-sbx-interface-compatibility/WISH.md)
- [Dockerfile-style template provisioning](wishes/dockerfile-template-provisioning/WISH.md)
- [Exact-header secret placement proof](wishes/exact-header-secret-placement/WISH.md)
- [Exchange committed Git work with a live isolated sandbox](wishes/live-host-git-sync/WISH.md)
- [Genie database reconciliation](wishes/genie-database-reconciliation/WISH.md)
- [Global configuration store](wishes/global-config-store/WISH.md)
- [Host agent projection](wishes/host-agent-projection/WISH.md)
- [Host-controlled synchronization hooks](wishes/extensible-sync-integrations/WISH.md)
- [KVM host-mediated Git return](wishes/kvm-host-mediated-git-return/WISH.md)
  — retained as the predecessor to direct host Git synchronization.
- [OAuth exact-header placement](wishes/oauth-exact-header-placement/WISH.md)
- [Protect active workloads from accidental removal](wishes/active-workload-removal/WISH.md)
- [Remove the Bubblewrap backend](wishes/remove-bubblewrap-backend/WISH.md)
- [Sandbox environment templates](wishes/sandbox-environment-templates/WISH.md)

## Completed Brainstorms and Visions

- [Backend policy foundation](brainstorms/backend-policy-foundation/DESIGN.md)
- [Docker SBX interface compatibility](brainstorms/docker-sbx-interface-compatibility/DESIGN.md)
- [Codex bearer credential boundary](brainstorms/codex-oauth-boundary/DESIGN.md)
- [Genie database reconciliation](brainstorms/genie-database-reconciliation/DESIGN.md)
- [Host-controlled synchronization hooks](brainstorms/extensible-sync-integrations/DESIGN.md)
- [KVM host-mediated Git return](brainstorms/kvm-host-mediated-git-return/DESIGN.md)
- [Sandbox environment templates](brainstorms/sandbox-environment-templates/DESIGN.md)
- [Transparent KVM isolation vision](brainstorms/kvm-isolation-backend/VISION.md)

## Retired Index-Only Idea

- `kvm-agent-continuity` — retired after host-agent projection shipped and the
  Codex credential work moved into the now-shipped `codex-oauth-boundary`
  design. Any future Claude or project-state continuity work requires a fresh
  brainstorm with a current threat boundary.
