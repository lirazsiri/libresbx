# Brainstorm: Cloudflare remote sandbox provider

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

LibreSBX requires local KVM and Microsandbox. Users need an explicit
Cloudflare-hosted option that keeps the ordinary CLI and lifecycle experience
where Cloudflare provides equivalent primitives, without any silent fallback
to local execution.

## Current Direction

Add `local` and `cloudflare` providers behind one provider-neutral application
lifecycle. Local remains the default. Cloudflare is selected explicitly with
`--provider cloudflare` or saved host configuration, after which ordinary
`run`, `ls`, `exec`, `sync`, `stop`, `rm`, `cp`, `--detachable`, `sessions`,
`attach`, dry-run, selection, and terminal concepts remain the interface.

The remote adapter talks over authenticated HTTPS/WSS to a user-deployed,
version-pinned Worker gateway built on Cloudflare's official Sandbox SDK and
base image. The gateway adds only the pieces the stock bridge does not provide:
provider-authoritative LibreSBX inventory, one current Restic snapshot pointer,
an active-session map, one persistence-job slot, and an optional
admission-closing lifecycle gate. The
Coordinator's existing alarm also targets five-minute live backups for active
dirty workspaces. It does not build a second scheduler, general recovery
engine, per-sandbox secret database, credential proxy, or custom runtime.

R2 is required because a Cloudflare sandbox filesystem is ephemeral after the
container sleeps. A pinned Restic client stores each sandbox in
`restic/v1/<sandbox-id>/`, publishes one current snapshot during long-lived
sessions and a cleaner one when writers naturally finish, and restores that
exact snapshot before later use. The gateway
derives a unique repository password from one Worker master secret and gives
Restic temporary `object-read-write` R2 credentials scoped to that prefix.

## Repository and Platform Fit

The current code centralizes Microsandbox launch and management in
`microsandbox_backend.py`, compatibility parsing in `sbx_compat`, and Git return
in `git_return.py`. Implementation must extract application-owned lifecycle
policy and normalized provider requests rather than make Cloudflare emulate
`msb` arguments.

Execution depends on the approved `extensible-sync-integrations` and
`provider-neutral-detachable-sessions` wishes being integrated first.
Cloudflare consumes their sync/failure and bounded
detach/list/attach/liveness contracts rather than defining a parallel UX.

Cloudflare's official Sandbox SDK provides Containers/VMs, streamed command and
file operations, sessions, PTY WebSockets, and outbound policy/interception.
Restic uses R2's S3-compatible API. RPC transport supports streaming beyond the
earlier bridge file limit. A thin gateway is therefore sufficient; raw
Containers orchestration would duplicate the SDK.

## Scope

### In

- Explicit `local|cloudflare` provider selection using CLI and existing
  project/global config precedence.
- A provider-neutral boundary for managed launch, inventory, execution,
  synchronization, copy, detachable session list/attach, stop, and remove.
- A pinned, user-deployed Cloudflare gateway with HTTPS Bearer authentication,
  exact capability preflight, bounded transport, and secret redaction.
- Isolated Git workspace import and committed-Git return without a public
  remote, using one bounded RPC stream.
- A single-tenant authoritative catalog, one current Restic snapshot in a
  per-sandbox R2 prefix, concurrent SDK sessions, revision preconditions, one
  serialized persistence-job slot, and an admission-closing gate for
  quiescent checkpoint/restore/stop/remove. Session state uses the
  inherited 256-record, 1-MiB inventory, 4-KiB field, and 256-reconciliation
  limits.
- Provider-native `--no-net`.
- OpenAI/Anthropic API-key interception from deployment-owned Worker secrets
  for matching built-in agent workloads; configuring either secret is optional.
- Fake-gateway tests, credential-free Node CI, required secret-gated real
  lifecycle proof, exact-source-commit setup/upgrade/decommission documentation, a
  support reference, and trust/retention/cost explanation.

### Out

- Local-to-remote migration, local fallback, and cross-provider inventory.
- Live writable binds, disabled Git isolation, and non-Git live directories.
- Host OAuth projection/refresh, dynamic host credential storage, the enhanced
  host image/file paste helper, advanced network rules, and public tunnels.
- Per-sandbox resource sizing, multi-class routing, dynamic images, or guest
  image builds.
- Raw Containers control, a custom VMM, Kubernetes, a generic remote execution
  protocol, multi-tenancy, warm pools, user-visible snapshot history,
  background reconciliation, a general cleanup queue beyond the bounded
  deletion tombstone alarm, or automatic workload replay.
- A protected/append-only recovery vault, a SigV4 re-signing proxy, or
  master-key rotation/rekey machinery in v1.
- A package version bump outside release work.

## Settled Decisions

1. Local remains default and Cloudflare selection is explicit.
2. Management targets exactly one selected provider and never probes another.
3. The application owns lifecycle policy; provider adapters own runtime
   mechanics; only the local adapter understands Microsandbox.
4. One user-deployed gateway and Bearer key is one v1 tenant.
5. The gateway is authoritative for remote inventory, fixed deployment class,
   current Restic snapshot, active sessions, and lifecycle gate.
   Host state is never authoritative for Cloudflare liveness; a fresh CLI or
   another configured host reads and reconciles the same provider session and
   process IDs through the gateway. Local msb retains local authority.
6. One bounded tar/Git artifact streams over SDK RPC; no chunk protocol.
7. One current Restic snapshot uses `restic/v1/<sandbox-id>/`. The gateway uses
   byte-exact KDF contract `1`, a 32-byte CSPRNG master key plus non-secret
   key ID, and Cloudflare's local-signing flow to supply seven-day temporary
   `object-read-write` credentials for only that prefix.
8. Restore/stop/remove require the inspected catalog revision. Ordinary exec
   and PTY admission is instead an atomic gateway transaction against the
   latest record, so sessions remain concurrent, use independent shell state,
   and share the sandbox filesystem/process space; an uncertain workload
   response is never replayed automatically.
9. The active-session map models processes and PTYs that can outlive client
   connections plus narrowly bounded ended-pending-sync results. Stop/remove
   reconcile first and refuse live/uncertain or ineligible pending work unless
   explicitly forced; force terminates tracked groups, checkpoints, then uses
   the shared sync/discard decision.
10. Later operations reconcile each entry by querying its provider process:
    live stays active, finished detachable work becomes pending-sync, unknown
    is force-only, and a deadline alone never clears it. Every shared-contract
    entry point performs this bounded pass before deciding.
    Admission preallocates stable IDs and records `starting`, one-winner
    keepalive `preparing`, then `launching`. Duplicate-token losers only
    attach/reconcile. Gateway attachment generations, heartbeat staleness, and
    both-direction frame checks plus old-proxy revocation enforce one client
    even though Cloudflare permits more; simultaneous collaboration remains
    outside the shared contract. Starting/preparing reservations block the
    final-writer quiescent-checkpoint gate, which in turn blocks
    admission/launch CAS.
11. A mutating session marks the workspace dirty. A session ending while
    another remains returns without a quiescent durability claim, but the
    existing alarm runs serialized `restic backup --force` attempts on a fixed
    five-minute target while tracked writers remain. Live backups leave
    admission and PTY input open, publish only verified exit-0 snapshots,
    record `capture_kind=live`, and leave the workspace dirty. When the set
    reaches zero, the gateway briefly closes admission and publishes a
    quiescent snapshot by revision CAS. Detached or unmanaged writers remain
    unsupported but do not suppress best-effort backup.
    A live alarm retains its original process handle for at most ten minutes;
    handler loss never guesses completion, and lifecycle work kills/supersedes
    the exact live job rather than waiting indefinitely. Dirty is derived from
    workspace/durable revision inequality. Live publication forgets obsolete
    snapshots but prune waits for a quiescent boundary.
    First-live keepalive succeeds before launch; live/unknown/pending-sync
    state retains it. Only checkpoint plus sync/discard plus a second zero-state
    reconciliation restores the user's keepalive/autostop policy.
12. Stop skips backup only when the workspace revision is quiescently durable;
    a live snapshot never suppresses the final cleaner save. Otherwise stop
    snapshots and destroys. Remove immediately sweeps the exact sandbox prefix
    but keeps a visible tombstone through credential expiry plus a one-hour
    guard. The Coordinator's single alarm schedules the minimum indexed
    deadline across lifecycle recovery, live backup, and tombstones. Due
    lifecycle recovery runs first; otherwise it alternates live-backup and
    tombstone classes. It services at most one recovery, one due live backup,
    or bounded due tombstone/object/multipart pages,
    advances every attempted live deadline, aborts incomplete
    multipart uploads, requires zero objects and uploads, and reschedules
    remaining/failing work before records disappear. Wrangler pins
    `limits.subrequests = 50000`; the bounded worst case is 16,048 R2
    subrequests and is contract-tested below that deployment limit. Live jobs
    use a ten-minute provider timeout, request continuation for minute eleven,
    and treat the 15-minute alarm wall as the original-handler cleanup handoff,
    not a process-death ceiling. Every admission-closing
    lifecycle gate is a persisted
    owning-generation job with phase, deadline, exact provider IDs, and
    continuation recovery, so a reset cannot strand admission closed.
    Deletion uses the nine-minute heartbeat, 15-second request aborts, and
    eight-minute start cutoff.
13. Wrangler `containers[].instance_type` fixes the sole instance class;
    Cloudflare rejects
    per-sandbox CPU/memory inputs before network activity.
14. `--no-net` uses provider-native outbound policy. Live and quiescent Restic
    temporarily receive exact R2 egress; denial returns afterward. Tracked
    live and unsupported OS-detached processes may share only that
    R2/own-prefix window, which does not expand their persistence authority; no
    proxy or second runtime is added. Advanced rules are later.
15. Built-in-agent API-key interception is implemented with Worker secrets
    injected only at exact approved HTTPS destinations/headers during a
    matching active session; configuring either secret is optional. Host
    OAuth is later.
16. HTTPS/WSS, same-origin authorization, exact pinned capability preflight,
    and no local fallback are mandatory.
17. Deploy the gateway from `cloudflare-gateway/` at an exact recorded commit with
    stable `SANDBOX`, `COORDINATOR`/`Coordinator`, and `BACKUP_BUCKET` bindings;
    production persistence configuration includes account ID, bucket name,
    parent R2 keys, `LIBRESBX_RESTIC_MASTER_KEY`, and its non-secret ID; the
    Python wheel does not bundle it and release work later maps the commit to a
    tag.
18. Cloudflare, the gateway, R2, and the network path become trusted with host
    source and optional API keys; guest data remains untrusted.
19. Restic persistence is guest-owned rather than a protected recovery vault:
    the guest may persist/exfiltrate its own repository credential and modify
    its prefix, but cannot reach another sandbox or derive the gateway master
    key. The deletion finalizer handles ordinary recreation and multipart
    residue; a deliberate external write at the expiry boundary remains an
    accepted guest-owned limitation.
20. A reproducible informational local and real-R2 benchmark compares Restic
    with SDK SquashFS after 1, 10, 100, and 1,000 mutations and documents the
    fixed v1 `prune --max-unused unlimited` policy without deferring the Restic
    choice to the final execution group.

## Alternatives

### Stock bridge plus host registry

Smaller deployed code, but remote inventory and persistence ownership would
depend on the originating host and drift from provider state.

### Thin SDK gateway (chosen)

Adds only authoritative metadata, one Restic snapshot pointer, temporary
prefix credential derivation, and concurrent-session admission around the
official SDK primitives.

### Raw Containers controller

Would recreate process, file, PTY, network, and persistence machinery already
provided by the Sandbox SDK.

## Risks

- Cloudflare and the user deployment become trusted with source and optional
  API keys; setup and docs must state this changed boundary.
- SDK/toolchain/image contracts may change; pin them and fail exact preflight
  before upload or acquisition.
- A response can be lost after a command or snapshot publication; expose
  revisions and inventory, retain the prior snapshot before publication, and
  never replay uncertain workloads.
- Interrupted Restic/prune work can leave locks or unreferenced packs; serialize
  repository operations, clear only stale locks, retry retention, and benchmark
  cold behavior after long histories.
- Losing or replacing the gateway master key makes existing repositories
  unrecoverable; require exact key-ID preflight, an operator-held secure copy,
  and defer rotation until a rekey design is explicitly needed.
- Restic provenance can drift; own the Dockerfile and checksum manifest, commit
  the architecture-specific release digest, verify it during the image build,
  and forbid runtime download/self-update.
- Allowed upstreams can reflect an injected API key; pin destination/header
  placement and document the limitation rather than scanning output.
- Remote transfer, fixed compute, keepalive, R2, Workers, and egress cost more
  than local use; keep remote selection explicit and make deployed settings
  inspectable.

## Acceptance Criteria Summary

- Default local behavior and Microsandbox discovery remain unchanged.
- Cloudflare uses ordinary CLI concepts without probing or falling back to
  local.
- Isolated Git workspaces, streamed commands, raw PTY, sync, stop/restore,
  repeatable remove, and inventory work through the remote catalog.
- More than 32 MiB streams without a public remote or custom chunk protocol.
- A long-lived TUI receives verified live Restic recovery snapshots on a fixed
  five-minute target without exiting or blocking normal input/admission.
  Live captures are labeled non-atomic and leave the workspace dirty; the last
  writer produces the cleaner quiescent durability claim.
- Capture kind/time, durable revision/snapshot, fixed class, active state, and
  the deletion tombstone's final-sweep time are inspectable; stop skips rescan
  only for a quiescently durable current revision.
- Restoring a live capture increments the container epoch and workspace
  revision, materializes the selected snapshot as the new durable revision,
  retains its live lineage, revokes old attachments, exposes old work as
  provider-lost pending sync, and rebases already-pending results as
  recovery-uncertain so their old Git expectation cannot be claimed.
- Temporary credentials cannot cross sandbox prefixes; LibreSBX/gateway never
  writes derived passwords or temporary keys to workspace/catalog/log/
  diagnostic output, while the matching guest may persist or exfiltrate them.
- Local and real-R2 benchmarks inform operators about Restic and SquashFS cold
  backup/restore behavior through 1,000 mutations; v1's prune policy is fixed
  rather than selected in the final execution group.
- Offline mode applies before execution; optional Worker-secret interception
  keeps API keys out of guest and durable state.
- Unsupported local-only capabilities fail before network activity with an
  exact alternative.
- Fake tests and a recorded secret-gated real run prove lifecycle, transfer,
  Git return, PTY, persistence, credential isolation, cleanup, and no fallback.
- Documentation covers deployment, upgrade, gateway-key rotation,
  Restic-master-key preservation, decommission,
  support boundaries, uncertainty, trust, retention, and cost without a
  version bump.
