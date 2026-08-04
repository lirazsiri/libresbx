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
admission-closing lifecycle gate. One exact-prefix SDK R2 binding mount carries
the single post-exit receipt that encrypted Restic metadata cannot provide to
Worker code. The
Coordinator's existing alarm rotates active-container R2 credentials before
expiry and finalizes deletion tombstones. It does not build a periodic
workspace scanner, second scheduler, general recovery
engine, per-sandbox secret database, bespoke Restic credential proxy, or custom
runtime.

R2 is required because a Cloudflare sandbox filesystem is ephemeral after the
container sleeps. A pinned Restic client stores each sandbox in
`restic/v1/<sandbox-id>/`, publishes one current snapshot on explicit stop or
Cloudflare-delivered `SIGTERM`, and restores that exact snapshot before later
use. The gateway derives a unique repository password from one Worker master
secret and gives Restic maximum-TTL `object-read-write` R2 credentials scoped
to that prefix. The password and current credential live in runtime files so
the image-owned shutdown handler does not depend on a late Worker fetch. Each
container epoch also receives one immutable shutdown generation. For rotation,
the Coordinator addresses that exact running sandbox and passes the
replacement bundle on stdin to a fixed image-owned installer, which
epoch-checks and atomically renames the mode-0600 runtime file.
Before admission, the Coordinator mounts only the sandbox epoch's receipt
prefix at `/run/libresbx/receipts`; an exit-0/completion-tagged backup writes
its resulting snapshot ID there so `onStop` or later recovery can read one
exact R2 key after the container disk disappears. Because the untrusted guest
owns both its repository password and receipt mount, this is an operational
handoff rather than cryptographic proof: the guest can forge selection of any
existing object in its own repository, and inventory labels the result
guest-owned persistence.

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
  serialized persistence-job slot, an image-owned shutdown handler, and an
  admission-closing gate for stop/restore/remove. Session state uses the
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
- A protected/append-only recovery vault, a bespoke Restic SigV4 re-signing
  proxy, or
  master-key rotation/rekey machinery in v1.
- Mandatory periodic workspace scans or guaranteed recovery from abrupt
  no-signal container loss.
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
   key ID, and Cloudflare's local-signing flow to supply maximum-seven-day
   `object-read-write` credentials for only that prefix. It installs the
   password/current credential and epoch shutdown generation under
   `/run/libresbx` before admission and rotates active-container credentials
   48 hours before expiry through an epoch-checked stdin installer and atomic
   rename. The official SDK mounts only
   `prefix: "/receipts/v1/<sandbox-id>/<container-epoch>/"`; the helper writes one bounded
   receipt after exit 0 and completion tagging.
8. Restore/stop/remove require the inspected catalog revision. Ordinary exec
   and PTY admission is instead an atomic gateway transaction against the
   latest record, so sessions remain concurrent, use independent shell state,
   and share the sandbox filesystem/process space; an uncertain workload
   response is never replayed automatically.
9. The active-session map models processes and PTYs that can outlive client
   connections plus narrowly bounded ended-pending-sync results. Stop closes
   admission, revokes input, signals all tracked work, gives it five seconds,
   force-signals survivors, and starts backup only after two bounded scans
   verify every container PID/start identity terminal, excluding only PID 1
   and the owning shutdown-helper tree. Unreadable, changing, overflow, live,
   or provider-unknown state retains the prior durable revision and remains
   pending.
10. Later operations reconcile each entry by querying its provider process:
    live stays active, finished detachable work becomes pending-sync, unknown
    is force-only, and a deadline alone never clears it. Every shared-contract
    entry point performs this bounded pass before deciding.
    Admission preallocates stable IDs and records `starting`, one-winner
    keepalive `preparing`, then `launching`. Duplicate-token losers only
    attach/reconcile. Atomic attachment admission permits 32 open clients per
    session and 256 per sandbox, with typed duplicate-token, closed-token, and
    capacity outcomes. Each close restores capacity for only its proxy, and
    the session remains attached until the final client leaves. Higher-level
    collaboration control remains outside the shared contract.
    Starting/preparing reservations cannot pass
    their launch CAS after an admission-closing stop gate is acquired.
11. A mutating session marks the workspace dirty, but v1 performs no mandatory
    periodic scan. Every explicit stop and platform `SIGTERM` invokes one
    image-owned `restic backup --force` helper after the bounded five-second
    process grace and verified writer quiescence. A live or unknown writer
    withholds publication, retains the prior durable revision, and is reported
    pending. The custom image retains `/sandbox` as entrypoint and uses a
    signal-forwarded `CMD` supervisor, shutdown marker, and command wrappers.
    The platform helper caps Restic at 13 minutes, leaving publication and exit
    headroom before Cloudflare's documented 15-minute `SIGKILL`; Worker
    `onStop` is post-exit reporting, not the backup hook.
    Each attempt has a monotonic local number, and the ordinary helper gives
    only an exit-0 snapshot the completion tag and exact mounted R2 receipt.
    Lost-hook recovery reads that receipt directly, validates its current key/
    catalog lineage and referenced object existence, and never claims it can
    authenticate encrypted tags after container loss. Guest forgery remains
    confined to an existing object in that guest's own prefix.
    First-workload keepalive succeeds before launch; live/unknown/pending-sync
    state retains it. Only sync/discard plus a second zero-state
    reconciliation restores the user's keepalive/autostop policy.
12. Stop never skips backup. Explicit failure retains the container for retry;
    platform shutdown reports failure but cannot retain it. Remove immediately
    sweeps the exact sandbox Restic and receipt prefixes
    but keeps a visible tombstone through credential expiry plus a one-hour
    guard. The Coordinator's single alarm schedules the minimum indexed
    deadline across lifecycle recovery, credential refresh, and tombstones.
    Due lifecycle recovery runs first; otherwise it alternates credential and
    tombstone classes. It services at most one recovery, one due refresh,
    or bounded due tombstone/object/multipart pages,
    advances every attempted refresh deadline, aborts incomplete
    multipart uploads, requires zero objects and uploads, and reschedules
    remaining/failing work before records disappear. Wrangler pins
    `limits.subrequests = 50000`; the bounded worst case is 16,080 R2
    subrequests and is contract-tested below that deployment limit. Every
    admission-closing lifecycle gate is a persisted
    owning-generation job with phase, deadline, exact provider IDs, and
    continuation recovery, so a reset cannot strand admission closed.
    Deletion uses the nine-minute heartbeat, 15-second request aborts, and
    eight-minute start cutoff.
13. Wrangler `containers[].instance_type` fixes the sole instance class;
    Cloudflare rejects
    per-sandbox CPU/memory inputs before network activity.
14. `--no-net` uses provider-native outbound policy with the exact R2 endpoint
    allowed for the container lifetime so a shutdown signal never depends on a
    late policy mutation. Tracked and unsupported OS-detached processes may
    share only that R2/own-prefix route, which does not expand their persistence
    authority; no proxy or second runtime is added. Advanced rules are later.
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

Adds only authoritative metadata, one Restic snapshot pointer, one exact
post-exit receipt through the official R2 binding mount, temporary prefix
credential derivation, and concurrent-session admission around the official
SDK primitives.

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
- Explicit stop and platform `SIGTERM` both close/refuse admission, give guest
  processes five seconds after `SIGTERM`, force survivors, and start the
  image-owned Restic completion protocol only after bounded reconciliation
  verifies writer quiescence. Otherwise the prior durable revision remains
  current and the final save is pending; no five-minute scan runs.
- Shutdown trigger/time, durable revision/snapshot,
  fixed class, credential refresh/expiry, active state, and deletion final
  sweep are inspectable; stop never skips its final backup.
- Post-exit publication reads one exact bounded R2 receipt written only after
  ordinary helper exit 0 and completion tagging; lost hooks do not require a
  surviving container or a Restic metadata scan. The receipt is explicitly
  guest-owned and does not claim integrity verification against that guest.
- Restoring a shutdown capture increments the container epoch and workspace
  revision, materializes the selected snapshot as the new durable revision,
  retains its shutdown lineage, revokes old attachments, exposes old work as
  provider-lost pending sync, and rebases already-pending results as
  recovery-uncertain so their old Git expectation cannot be claimed.
- Temporary credentials cannot cross sandbox prefixes; the Coordinator
  atomically rotates the active container's runtime file 48 hours before
  expiry, while the matching guest may persist or exfiltrate its own password
  and credential.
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
