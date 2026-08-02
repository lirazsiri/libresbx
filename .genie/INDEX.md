# Plans Index

## Raw

_None._

## Simmering

_None._

## Ready

_None._

## Poured

- [Host-controlled synchronization hooks](wishes/extensible-sync-integrations/WISH.md)
  — IN_PROGRESS replacement plan preserving built-in Git and adding trusted
  host hooks through a temporary driver-generated guest-exec wrapper.
- [Cloudflare remote sandbox provider](wishes/cloudflare-sandbox-backend/WISH.md)
  — APPROVED shutdown-first Cloudflare provider with concurrent canonical
  sessions, platform-SIGTERM Restic, exact R2 receipt handoff, bounded process
  grace, and Coordinator-pushed credential rotation.
- [Provider-neutral detachable sessions](wishes/provider-neutral-detachable-sessions/WISH.md)
  — APPROVED local-msb-first plan for multiple detachable sessions and one
  shared CWD-first/global-second sandbox selector resolver; bare `sbx attach`
  works when sandbox and session selection are unambiguous.
- [Genie database reconciliation](wishes/genie-database-reconciliation/WISH.md)
  — APPROVED source-grounded standalone Genie plan for conservative
  bidirectional and directional merge of the closed eight-table schema with
  serialized snapshots and transactional rollback. It depends on nothing;
  future LibreSBX wiring remains a separate wish.
- [Template includes](wishes/template-includes/WISH.md) — APPROVED
  single-level, project-first local fragments for sharing setup between Claude
  and Codex overlays.
- [Host-to-guest image and file paste](wishes/host-to-guest-paste/WISH.md) — APPROVED user-triggered input shim using existing Microsandbox copy and guest-path paste, with no clipboard monitoring, output proxy, or host-display exposure.

## Archived

- [Shipped and superseded planning history](archive/INDEX.md) — completed
  wishes, their brainstorms, the original KVM vision, and one retired
  index-only idea.
