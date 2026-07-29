# Plans Index

## Raw

_None._

## Simmering

_None._

## Ready

_None._

## Poured

- [Provider-neutral detachable sessions](wishes/provider-neutral-detachable-sessions/WISH.md)
  — APPROVED local-msb-first plan for multiple detachable sessions and one
  shared CWD-first/global-second sandbox selector resolver; bare `sbx attach`
  works when sandbox and session selection are unambiguous.
- [Genie database reconciliation](wishes/genie-database-reconciliation/WISH.md)
  — APPROVED source-grounded standalone Genie plan for conservative
  bidirectional and directional merge of the closed eight-table schema with
  serialized snapshots and transactional rollback. It depends on nothing;
  future LibreSBX wiring remains a separate wish.
- [Cloudflare remote sandbox provider](wishes/cloudflare-sandbox-backend/WISH.md)
  — FIX-FIRST plan blocked on provider-neutral detachable sessions; its
  single-workload lease must become bounded multi-session state and receive
  fresh design/plan review before execution.
- [Extensible synchronization integrations](wishes/extensible-sync-integrations/WISH.md)
  — APPROVED plan for one trusted host-controlled `sync` lifecycle: Git
  remains built in by default, while optional niche integrations are
  configured only from LibreSBX user/project configuration.
- [Template includes](wishes/template-includes/WISH.md) — APPROVED
  single-level, project-first local fragments for sharing setup between Claude
  and Codex overlays.
- [Codex host-mediated credentials](wishes/codex-oauth-boundary/WISH.md)
  — revised plan for invocation-preflight host refresh and destination-bound
  API-key/OAuth use through exact MSB 0.6.6, without interrupting existing
  guest work. Header/path enforcement at allowed OpenAI authorities is
  explicitly deferred.
- [Host-to-guest image and file paste](wishes/host-to-guest-paste/WISH.md) — APPROVED user-triggered input shim using existing Microsandbox copy and guest-path paste, with no clipboard monitoring, output proxy, or host-display exposure.

## Archived

- [Shipped and superseded planning history](archive/INDEX.md) — completed
  wishes, their brainstorms, the original KVM vision, and one retired
  index-only idea.
