# Wish: Cloudflare remote sandbox provider

| Field | Value |
|-------|-------|
| **Status** | APPROVED |
| **Slug** | `cloudflare-sandbox-backend` |
| **Date** | 2026-07-29 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `wish/cloudflare-sandbox-backend` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/cloudflare-sandbox-backend/DESIGN.md) |

## Summary

Add an explicit Cloudflare provider that launches isolated Git workspaces
through a user-deployed gateway on Cloudflare's official Sandbox SDK while
preserving LibreSBX's ordinary lifecycle and terminal UX. Local Microsandbox
remains the default, Cloudflare failures never fall back locally, and one
current Restic snapshot in a per-sandbox R2 prefix preserves each remote
workspace across container sleep.

## Problem

Users without local Linux x86-64 KVM cannot run LibreSBX while retaining its
managed sandbox lifecycle, and the current CLI has no explicit remote provider
that can satisfy that outcome without risking silent local execution.

## Scope

### IN

- Extract the existing lifecycle into a provider-neutral application boundary
  while retaining a behavior-identical local Microsandbox adapter.
- Add exact CLI/config/environment contracts for explicit `local|cloudflare`
  selection, a saveable non-secret gateway origin, an environment-only Bearer,
  provider-scoped management, local-only dry-run, and read-only diagnose.
- Ship a pinned, user-deployed Worker gateway around Cloudflare's official
  Sandbox SDK and base image.
- Maintain a single-tenant remote catalog with one current Restic snapshot,
  workspace/durable revisions, concurrent active sessions, serialized live
  backup, and exclusive quiescent lifecycle modes per sandbox.
- Run a provenance-pinned Restic client inside the container against
  `restic/v1/<sandbox-id>/` using a gateway-derived repository password and
  temporary prefix-scoped R2 credentials.
- Support isolated Git import/return without a public remote, bounded RPC
  streaming, noninteractive execution, raw PTY WebSockets, copy, sync,
  provider-neutral `--detachable`/`sessions`/`attach`, stop/restore, repeatable
  remove, keepalive/autostop, and `--no-net`.
- Implement isolation for OpenAI and Anthropic API keys stored as deployment
  Worker secrets for matching built-in agent workloads; setting either secret
  remains optional.
- Reject unsupported local-only behavior before remote network activity.
- Add fake-gateway, contract, documentation, packaging, credential-free Node
  CI, and required secret-gated real Cloudflare lifecycle proof without
  changing the project version.

### OUT

- Automatic migration/reuse of local sandboxes, automatic local fallback, or
  cross-provider aggregate inventory.
- Live writable binds, disabled Git isolation, and non-Git live directories.
- Host OAuth projection/refresh, dynamic credential storage, the enhanced host
  image/file paste helper, advanced outbound rules, and public ports/tunnels.
- Per-sandbox CPU/memory sizing, multi-class routing, dynamic images,
  Dockerfile/`FROM` builds, or raw Containers orchestration.
- Multi-tenancy, warm pools, user-visible snapshot history, operation journals,
  automatic workload replay, a general cleanup daemon/queue beyond the bounded
  deletion tombstone alarm, or a hosted service.
- Simultaneous multi-client collaboration on one terminal, force-attach, or a
  provider-independent scrollback/history promise.
- A protected/append-only recovery vault, SigV4 re-signing proxy, per-sandbox
  secret database, or Restic master-key rotation/rekey workflow.
- A compatibility alias or package version bump.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `local` remains default; Cloudflare is selected explicitly or through existing host-owned config precedence. | Existing users remain unchanged and execution location stays an explicit trust/cost choice. |
| 2 | One application service owns lifecycle policy; only the local adapter understands `msb`. | A deep boundary supports two concrete providers without making Cloudflare emulate Microsandbox argv or leaking CLI policy into adapters. |
| 3 | Use a user-deployed, single-tenant gateway on the official Sandbox SDK. | The SDK supplies runtime primitives; the gateway adds only authoritative LibreSBX metadata, auth, persistence ownership, and admission. |
| 4 | The gateway is authoritative for remote inventory, active sessions, current Restic snapshot, and fixed compute class. | A host shadow database would drift and prevent another configured host from managing the same deployment. |
| 5 | Wrangler `containers[].instance_type` is the sole compute-class source of truth. | Cloudflare resources are deployment configuration, not a per-sandbox option; any compiled/protocol manifest value is derived from and contract-tested against Wrangler, never an independent environment label. |
| 6 | One current Restic snapshot lives in `restic/v1/<sandbox-id>/`; `restic backup --force` targets every five minutes while tracked writers remain, every successful publication forgets non-catalog snapshots, `prune --max-unused unlimited` runs only at quiescent/stop boundaries, and an informational benchmark compares cold behavior with SDK SquashFS through 1,000 mutations. | Long-lived coding TUIs need bounded-loss recovery without exiting. Restic keeps the format off-the-shelf and incremental while measurement records its actual cost. |
| 7 | Native concurrent SDK sessions implement the integrated provider-neutral detachable-session contract and its exact bounds. One persistence-job slot serializes Restic; live backup does not acquire the lifecycle gate, while quiescent backup/restore/stop/remove close admission and supersede any live job. | This preserves local-msb multi-terminal and detach/attach behavior, protects active work, and still obtains cleaner lifecycle snapshots without a Cloudflare-only UX. |
| 8 | A live snapshot records a recoverable non-atomic file-level capture while leaving the workspace dirty; stop skips backup only when the current revision is quiescently durable. Remove immediately sweeps the exact R2 prefix, while the Coordinator's single earliest-deadline alarm serves live-backup deadlines and finalizes bounded tombstones. | A live checkpoint must never suppress the cleaner stop backup, and the existing alarm avoids a second scheduler. |
| 9 | Use one bounded tar/Git RPC stream and existing trusted-host Git validation. | RPC supports large streaming, so a chunk protocol, public remote, or new artifact format is unnecessary. |
| 10 | Built-in-agent API-key interception is implemented; configuring either named Worker secret remains optional. | This keeps secrets outside guest/durable catalog state while making the supported capability complete; OAuth and dynamic credentials remain separate work. |
| 11 | Unsupported options fail before DNS or gateway activity and Cloudflare never falls back to local. | Silent degradation would violate user intent and obscure the actual isolation/cost boundary. |
| 12 | Deploy `cloudflare-gateway/` from a source checkout at an exact recorded LibreSBX commit; release work later maps it to a matching tag. Do not claim it is bundled in the Python wheel. | This wish cannot create a release tag or version; the wheel contains the Python client while the gateway has its own pinned build/deployment lifecycle. |
| 13 | Public Wrangler bindings are `SANDBOX`, `COORDINATOR`/`Coordinator` with an explicit migration, and `BACKUP_BUCKET`; variables are `CLOUDFLARE_ACCOUNT_ID`, `BACKUP_BUCKET_NAME`, and `LIBRESBX_RESTIC_MASTER_KEY_ID`; secrets are `LIBRESBX_GATEWAY_API_KEY`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `LIBRESBX_RESTIC_MASTER_KEY`, and optional `LIBRESBX_OPENAI_API_KEY`/`LIBRESBX_ANTHROPIC_API_KEY`. | Stable names make setup, upgrades, capability preflight, tests, and support deterministic. |
| 14 | The gateway uses byte-exact KDF contract `1`, verifies the master-key ID, and follows Cloudflare's documented local JWT-signing flow to give Restic seven-day temporary `object-read-write` credentials limited to `restic/v1/<sandbox-id>/`. | The guest already owns the persisted workspace; this contains it to its own data without a broad API token, credential proxy, or per-sandbox secret state. |
| 15 | Restic persistence is guest-owned, not a protected recovery vault. | A guest may persist/exfiltrate its credential and inspect, corrupt, delete, or recreate objects in its own prefix until temporary authority expires, without gaining authority over host state, gateway secrets, or another sandbox. |

For Cloudflare, the gateway catalog plus Cloudflare-observed provider
session/process state is canonical. The host keeps no authoritative liveness
shadow: a fresh CLI process or another host configured for the deployment
receives the same active-session inventory and attach targets. The local
provider continues to use local Microsandbox authority.

## Simplicity Case

- **Simplest complete design:** One application boundary, the existing local
  runtime as an adapter, one Cloudflare adapter, and a thin SDK gateway with a
  catalog, current Restic snapshot pointer, active-session map, one serialized
  persistence-job slot, an optional admission-closing lifecycle gate, and one
  next-live-backup deadline on each active dirty sandbox.
- **Added machinery:** The gateway is required because the stock bridge lacks
  authoritative LibreSBX inventory and persistence ownership; R2 is required
  because container files are ephemeral after sleep; Restic is the
  off-the-shelf encrypted incremental filesystem backup client; deterministic
  key derivation and provider-native temporary prefix credentials avoid new
  secret state; the active map is required because PTYs can survive client
  disconnect while concurrent sessions remain supported; the Coordinator's
  single earliest-deadline alarm is the smallest way to protect a detached or
  long-lived TUI without host polling and also finalizes deletion tombstones
  whose guest-visible credentials outlive `rm`. Fixed per-invocation bounds
  avoid a second scheduler or cleanup service.
- **Deferred until measured:** Multiple classes, OAuth, advanced networking,
  paste, tunnels, warm pools, user-visible history, multi-tenancy, automatic
  workload retries/replay, append-only recovery, and master-key rotation
  require a concrete follow-up need or measured limitation.
- **Complexity removed:** No raw Containers controller, local shadow registry,
  second/general scheduler, dynamic/per-sandbox credential database, SigV4 proxy, chunk
  protocol, operation journal, replay engine, background reconciliation,
  general cleanup queue, or fallback path.

## Dependencies

**depends-on:** `extensible-sync-integrations`, `provider-neutral-detachable-sessions`
**blocks:** none

## Success Criteria

- [ ] With no provider selection, local CLI behavior, output, tests, and
  Microsandbox discovery are unchanged.
- [ ] CLI parsing produces normalized application requests; adapters do not
  import CLI orchestration; only the local adapter imports/constructs
  Microsandbox-specific values.
- [ ] Explicit or saved Cloudflare selection uses ordinary managed and
  management command syntax without probing `msb` or `/dev/kvm`; every remote
  failure remains fail-closed.
- [ ] Pre-command option placement, `provider`/`cloudflare-url` config,
  `LIBRESBX_CLOUDFLARE_URL`/`LIBRESBX_CLOUDFLARE_API_KEY`, precedence,
  provider-scoped lookup, and provider-free help/version match the design.
- [ ] The exact command grammar preserves
  `ls [--json|-q|--quiet] [SELECTOR]`, `sync [SELECTOR]`,
  `stop [SELECTOR]`, and all existing command-specific options; post-command
  provider options fail with the canonical pre-command form.
- [ ] An isolated Git repository with unpublished commits can launch, return
  provider-observable status, synchronize committed guest refs, stop, restore
  after container destruction, and remove through ordinary CLI commands.
- [ ] `ls`, reuse, `--new`, `exec`, `sync`, `stop`, `rm`, `cp`, `sessions`,
  and `attach` use provider-authoritative remote state and normalized output.
- [ ] Noninteractive streams preserve stdout/stderr and provider exit code;
  PTY sessions preserve raw bytes, resize, and input without claiming remote
  signal provenance or interpreting terminal bytes as control.
- [ ] A workspace larger than 32 MiB streams as one bounded RPC artifact;
  import preserves Git symlinks without following them and rejects traversal,
  hardlinks, special files, and configured limit violations.
- [ ] Guest Git data reaches only a private host staging file and passes the
  existing Git fsck, exact refspec, and atomic owned-ref boundary.
- [ ] Multiple noninteractive and PTY sessions run concurrently with
  independent shell state and shared filesystem/process space; Cloudflare
  gateway/provider state is canonical, so a fresh CLI or another configured
  host sees the same sessions and attach targets without a host liveness
  shadow. The native adapter implements the integrated provider-neutral
  `--detachable`/`sessions`/`attach` contract, including unattached selection,
  keepalive while any session is live, and exact limits of 256 records, 1 MiB
  encoded inventory, 4 KiB per display field, and 256 reconciliations.
- [ ] Admission uses a client idempotency token and gateway-preallocated stable
  session/process IDs with `starting`, `preparing`, then `launching` states.
  The one `preparing` winner enables keepalive before the transaction entering
  `launching` advances the revision and grants workload launch; duplicate-token
  losers only attach/reconcile and cannot call provider launch primitives.
  Reconciliation
  adopts the exact launched process, never replays an absent `launching`
  command, and force clears uncertain matching provider state; retries and a
  fresh host observe exactly one canonical entry. Reattaching to a live
  detached/unattached terminal claims a unique gateway attachment generation
  without adding an entry or advancing the revision; stale replacement revokes
  the old proxy and gates input and output in both directions before activating
  the new generation. Current-generation heartbeats/frames/closes control
  ownership and an already attached terminal is refused. A `launching` PTY without a recorded ready event stays
  uncertain/force-only and is not relaunched merely because its SDK session
  exists.
- [ ] `starting` and `preparing` reservations block final-writer quiescent-checkpoint
  acquisition. Admission and the `preparing` to `launching` CAS both require no
  lifecycle gate; gate acquisition atomically requires no writer or launch
  reservation. Race tests prove no provider call or revision advance inside
  the gate.
- [ ] `sessions`, `attach`, `sync`, `exec`, managed `run`, `stop`, and `rm`
  each reconcile the bounded gateway/provider session set before making their
  own decision. An ended detachable session remains `ended-pending-sync` until
  eligible host sync or explicit force/discard; it is not a Restic writer but
  blocks autostop, keepalive release, and ordinary destructive completion.
- [ ] Keepalive enablement succeeds before the first launch grant and remains
  enabled for preparing/live/unknown/pending-sync state. Only after checkpoint,
  sync/discard, and attachment clear may a short lifecycle-gate transition
  block `starting` to `preparing` and `preparing` to `launching`, perform a
  serialized second reconciliation proving no
  preparing/launching/active/unknown/pending-sync record, and restore the
  user's keepalive/autostop policy while admission remains closed. Waiting
  admissions re-enable keepalive after gate release and before launch;
  failures remain visible and retryable.
- [ ] A mutating session marks the workspace dirty. One ending while another
  writer remains returns its process result without a quiescent durability
  claim. While writers remain, the existing Coordinator alarm schedules one
  serialized `restic backup --force` attempt on a fixed five-minute target
  without closing exec, PTY input, or session admission.
- [ ] A verified exit-0 live backup becomes the one current snapshot with
  capture kind/time while leaving the workspace dirty and durable revision
  unchanged. Exit `3`, fatal error, interruption, or verification failure
  retains the previous snapshot and schedules retry; no TUI must exit.
- [ ] The final writer transition closes admission briefly, captures the
  current workspace revision, and publishes a quiescent snapshot by revision
  CAS. Live descendants prevent only this cleaner capture; force terminates all
  tracked groups and still attempts it.
- [ ] Persistence-job generation and exact Restic process IDs prevent overlap,
  publish only through the original `waitForExit()` handle, and prevent a
  stale live result from replacing a later quiescent result. After alarm loss,
  a matching running or absent process is killed/cleared and retried without
  publication.
- [ ] The alarm never holds `blockConcurrencyWhile` across `waitForExit()`;
  normal command/PTY events interleave and lifecycle events may atomically
  supersede the live job generation.
- [ ] Live jobs expose a ten-minute provider-call timeout and request
  continuation for minute eleven. The 15-minute alarm wall is the
  original-handler cleanup handoff, not a process-death ceiling; recovery stays
  earliest-due until the next delivered handler performs exact cleanup.
  Final-writer, stop, restore, and
  remove gates supersede a hung live job, restore denial, retain the previous
  snapshot, and proceed without waiting indefinitely.
- [ ] Sleep or stop followed by reuse restores the catalog's exact Restic
  snapshot into a fresh workspace, including the latest live recovery point;
  stop performs no backup only when the current revision is quiescently
  durable.
- [ ] Restoring a live capture after later mutation atomically increments the
  container epoch and workspace revision, materializes the selected bytes as
  the new durable revision while retaining live lineage, revokes attachments,
  converts old work to provider-lost pending sync, rebases already-pending
  results as recovery-uncertain with invalidated old Git expectations, and
  rejects stale epoch/revision operations.
- [ ] Quiescent backup, restore, stop, and remove persist an owning generation,
  phase, deadline, exact provider IDs, and pre-operation revision. Reset tests
  at every external phase prove exact cleanup or idempotent published-phase
  completion, eventual gate release, and no guessed success. Restore
  pre-publication crashes discard only the unpublished target; post-publication
  crashes preserve the new epoch and finish cleanup without rollback. The
  keepalive policy-restoration gate has equivalent reset/retry/release tests.
- [ ] Each repository is limited to `restic/v1/<sandbox-id>/`; the gateway uses
  byte-exact KDF contract `1`, verifies the non-secret master-key ID, and gives
  Restic seven-day temporary `object-read-write` R2 credentials for only that
  prefix through Cloudflare's local-signing flow.
- [ ] The sandbox may see its derived password and temporary R2 credential, but
  may also persist or exfiltrate them; LibreSBX/gateway code never writes those
  values into the workspace, catalog, logs, diagnostics, or dry-run, and they
  cannot authorize another prefix or reveal the gateway master key.
- [ ] Master-key format/entropy, exact key-ID verification, sandbox-ID grammar,
  prefix mapping, HKDF salt/info/output encoding, and the design test vector
  are contract-tested with sibling-prefix and derivation-collision cases.
- [ ] Retention explicitly preserves the catalog-selected snapshot ID and
  forgets every other snapshot, even if an unreferenced snapshot has a later
  timestamp; it runs `prune --max-unused unlimited` only after quiescent/stop
  publication, retries failed maintenance at later quiescent boundaries, and
  applies no age-based lifecycle deletion to a live Restic prefix.
- [ ] Stop/remove reconcile first, refuse live/uncertain sessions, and require
  eligible pending host sync; unavailable context remains visibly pending.
  Force closes admission, terminates all tracked work, attempts Restic, then
  applies the shared explicit sync/discard decision. A failed backup retains
  the dirty container and never claims durability; remove
  immediately sweeps only that sandbox's prefix and stays
  visibly `deleting` through maximum credential expiry plus a one-hour guard,
  aborts incomplete multipart uploads, and requires a later empty confirmation
  before deleting the tombstone.
- [ ] The Coordinator's one alarm slot preserves/schedules the minimum
  lifecycle-recovery, live-backup, or tombstone deadline through three indexed
  `LIMIT 1` queries. Due lifecycle recovery advances or clears one gate job
  first; otherwise a persisted turn bit alternates live versus deletion. Every
  live attempt advances its deadline to completion plus five minutes, and each
  ordinary invocation services at most one live backup or 16 due tombstones
  plus bounded object/upload pages. Stale-handler, multi-sandbox, hung-job, and
  tombstone tests prove recovery priority and ordinary-work starvation freedom.
- [ ] Wrangler pins `limits.subrequests` to `50000`; the alarm's worst-case
  16,048 R2 subrequests remains below it, and manifest/preflight/static tests
  fail if either the limit or batch arithmetic drifts.
- [ ] Live alarms persist an eleven-minute crash continuation and enforce a
  ten-minute provider-call timeout. Handler-loss tests run the continuation at
  minute eleven; still-hung serialized-handler tests reach the 15-minute
  alarm-wall cleanup handoff, then deliver the continuation at varied later
  times before it kills/clears a
  matching running or absent process without publishing. Deletion alarms keep
  the nine-minute heartbeat, 15-second R2 timeout, eight-minute start cutoff,
  and success-only cursors.
- [ ] Every shared-contract entry point reconciles gateway records against
  Cloudflare first: live stays writer-active, finished detachable work becomes
  pending-sync, unknown remains uncertain/force-only, deadline alone never
  clears state, live backup remains due while writers persist, and the final
  writer transition acquires the quiescent checkpoint gate once.
- [ ] Wrangler's configured instance type is the only class authority;
  gateway preflight/inventory report the derived value; CPU/memory inputs fail
  before network activity.
- [ ] `--no-net` denies general public guest egress before untrusted execution.
  Live and quiescent backup temporarily allow only exact R2 egress, and denial
  is restored before the persistence job clears and before any lifecycle gate
  releases. Restore applies the same transition before first workload.
- [ ] Tracked live sessions and unsupported OS-detached processes are
  documented as potentially sharing only the temporary exact-R2/own-prefix
  window; they gain no sibling-prefix, host, gateway-secret, or general
  Internet authority.
- [ ] Optional OpenAI/Anthropic Worker secrets never enter guest state,
  Coordinator storage, R2, logs, diagnostics, or dry-run, and reach only exact
  approved HTTPS hosts/ports/headers during a matching active session.
- [ ] Gateway credentials never appear in config, argv, logs, diagnostics,
  dry-run, or exception text; origin/auth handling enforces HTTPS/WSS,
  same-origin authorization, certificate validation, and no redirects.
- [ ] Exact pinned toolchain, lockfile, image digest, Restic
  version/checksum/repository format, and authenticated capability manifest
  fail incompatible deployments before upload/acquisition; the
  architecture-specific Restic digest is committed, verified during the image
  build, and runtime download/self-update is absent.
- [ ] Every support-matrix row has parser/config/provider tests; unsupported
  CLI or saved directives fail before network activity with provenance and a
  precise supported alternative; ordinary PTY text/native/bracketed paste stays
  byte-transparent while the enhanced image/file helper is unavailable and
  `cp` is documented.
- [ ] Dry-run is wholly local; diagnose is authenticated/read-only with zero
  acquisition/mutation; Cloudflare inventory follows its documented schema
  while selected-local human/JSON output remains byte-for-byte unchanged.
- [ ] Lost workload responses print sandbox/revision/inventory guidance, state
  that status may be unavailable, and never launch a replay.
- [ ] Fake-gateway tests cover hostile identifiers and frames, bounded
  archives, Git refs, revision conflicts, Restic init/lock/publication/
  retention/prefix-deletion failures, truncation, timeouts, disconnects,
  concurrency, active-session reconciliation, lifecycle gating, and no
  fallback.
- [ ] `tests/test_real_cloudflare.py` uses its bounded disposable real-R2
  expiry fixture to begin multipart work before the target credential-expiry
  boundary, exercise completion at that boundary, run the post-guard
  finalizer, and prove zero target objects/uploads while a sibling upload
  survives until explicit teardown.
- [ ] A reproducible harness compares Restic with SDK SquashFS locally and on
  real R2 after 1, 10, 100, and 1,000 mutations, recording cold backup/restore
  wall time, transferred bytes, repository/object size, and forget/prune time;
  informational results and fixed v1 prune policy are documented without
  making Group 7 an architecture-selection gate.
- [ ] With explicit endpoint/key/bucket prerequisites, an opt-in real
  Cloudflare run is recorded passing and proves command and PTY execution, transfer
  above 32 MiB, Restic-on-R2 restoration, the real-R2 benchmark through 1,000
  mutations, Git return, offline denial, optional secret non-disclosure,
  stop/remove cleanup, and no local fallback; missing prerequisites block the
  final group instead of counting as a passing skip.
- [ ] README, man page, help, package description, deployment reference, and
  docs drift tests cover the complete provider UX without a version bump.
- [ ] Credential-free CI pins Node and the setup action, runs gateway
  install/test/typecheck/lint, and statically enforces those gates while the
  real-provider suite remains explicitly secret-gated.

## Execution Strategy

### Wave 1 (parallel prerequisites)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5 — lifecycle orchestration (+2), stateful parity (+2), multi-module extraction (+1) | engineer-complex / high | After the synchronization and detachable-session wishes are integrated, extract the provider-neutral application boundary and unchanged local adapter. |
| 2 | engineer | 5 — gateway routing/auth orchestration (+2), durable catalog state (+2), second package/toolchain (+1) | engineer-complex / high | Establish the pinned gateway protocol, auth, minimal catalog, bindings, and fixed-class authority. |

### Wave 2 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 5 — concurrent process/PTY orchestration (+2), canonical active-session state (+2), lifecycle gate (+1) | engineer-complex / high | Add SDK command, file, concurrent PTY, offline-policy, canonical session reconciliation, and exclusive lifecycle primitives. |

### Wave 3 (parallel after Group 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 5 — Restic/R2 lifecycle orchestration (+2), revision/CAS state (+2), reproducible performance matrix (+1) | engineer-complex / high | Add one-current-snapshot durability, scoped credentials, restore/retention, benchmark, stop, and repeatable removal. |
| 5 | engineer | 3 — stateful workload authorization (+2), external agent-contract proof (+1) | engineer-standard / high | Implement built-in-agent API-key interception as an isolated gateway slice; deployment secrets remain optional. |

### Wave 4 (after Groups 1–5)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 6 | engineer | 5 — cross-provider orchestration (+2), streamed/interactive state (+2), multi-module integration (+1) | engineer-complex / high | Add the Cloudflare host adapter, CLI/config contracts, support failures, and fake-gateway end-to-end proof. |

### Wave 5 (after Group 6)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 7 | engineer | 3 — secret-gated real-provider proof (+1), CI/package surface (+1), multi-surface docs (+1) | engineer-standard / high | Publish exact-source-commit deployment docs, integrate Node CI, and complete mandatory real-provider proof. |

## Execution Groups

### Group 1: Provider-neutral application and local adapter

**Goal:** Create the minimum provider seam on the integrated synchronization
and detachable-session base while proving exact local compatibility.

**Deliverables:**
1. Record the exact integrated `extensible-sync-integrations` and
   `provider-neutral-detachable-sessions` commits before editing; build against
   their sync coordinator, failure precedence, bounded session records,
   attachment/liveness semantics, and lifecycle accounting.
2. Add normalized provider/application values and move provider selection,
   workspace/selector/reuse, admission, template, autostop, sync ordering, and
   presentation into `SandboxApplication`.
3. Adapt Microsandbox and Git transport behind the provider boundary.
4. Add architecture, characterization, CLI, dry-run, inventory, and Git
   transport parity tests.

**Acceptance Criteria:**

- [ ] Group start is blocked until both dependencies are integrated; both
  recorded commits are ancestors of the group branch and affected gates pass
  first.
- [ ] Provider selection occurs before Microsandbox discovery and `local`
  remains the default.
- [ ] Only the local adapter imports Microsandbox types or `msb`; application
  and Git exchange consume normalized provider operations.
- [ ] Local help, parsing, dry-run, selectors, lifecycle, synchronization,
  human inventory, provider-native JSON, concurrent terminal,
  `--detachable`/`sessions`/`attach`, and errors remain exact.
- [ ] Architecture tests reject provider-to-CLI/application reverse edges and
  concrete-provider cross-imports.

**Validation:**

```bash
PYTHONPATH=src python3 -m pytest -q \
  tests/characterization \
  tests/unit/test_sbx_compat.py \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_sandbox_application.py \
  tests/contract/test_provider_contract.py \
  tests/contract/test_git_return_transport.py \
  tests/test_architecture.py \
  tests/test_cli_contract.py \
  tests/test_dry_run.py
```

**depends-on:** integrated `extensible-sync-integrations`,
`provider-neutral-detachable-sessions`

---

### Group 2: Gateway protocol, catalog, and deployment contract

**Goal:** Establish a pinned, authenticated gateway control boundary and the
minimal authoritative catalog without process or persistence implementation.

**Deliverables:**
1. Pin Node `22.22.3`/bundled npm `10.9.8`, exact Wrangler/Sandbox SDK
   versions, the integrity lock, pinned base image digest, and an exact Restic
   version plus committed architecture-specific release digest verified during
   the owned `cloudflare-gateway/Dockerfile` build against
   `cloudflare-gateway/restic-checksums.json`, with no runtime
   download/self-update,
   `SANDBOX`, `COORDINATOR`/`Coordinator` migration, `BACKUP_BUCKET` binding,
   and the exact gateway/R2/master-key secrets plus account/bucket variables
   required by Restic.
2. Add HTTPS/WSS Bearer authentication, body/frame bounds, redaction, exact
   protocol/capability manifest, and typed errors.
3. Add sandbox identity/catalog records, revision preconditions, fixed-class
   reporting, a crash-safe session map with idempotency/admission, preallocated
   provider IDs, attachment generations, narrow ended-pending-sync results,
   container epoch, the exact 50,000 subrequest deployment limit, capture
   kind/time, next-live-backup deadline, persistence-job generation, persisted
   alarm-turn bit, and an optional
   admission-closing lifecycle gate behind injected SDK/R2/crypto ports.
4. Add control, auth, manifest, binding, migration, minimal-state, hostile
   metadata, and fake-clock unit tests.

**Acceptance Criteria:**

- [ ] Every stateful route authenticates before body processing and all
  provider/guest strings are bounded and treated as untrusted;
  `LIBRESBX_GATEWAY_API_KEY` is the only gateway-side client Bearer.
- [ ] Wrangler `containers[].instance_type` is the sole class authority; the
  compiled manifest is mechanically derived/validated and no environment
  variable can relabel it.
- [ ] Catalog state contains only identity, lifecycle, fixed class, current
  Restic snapshot/capture kind/time, container epoch, workspace/durable
  revisions with dirty derived only from their inequality, KDF contract
  version, next-live-backup deadline, one optional persistence job carrying
  its generation, bounded
  live/uncertain/narrow ended-pending-sync session records with attachment
  claims, and an optional admission-closing lifecycle gate; tests reject host-authoritative
  liveness, general completed-session history, journal, candidate snapshot,
  derived credential state, or general queue.
- [ ] Session inventory includes the provider-neutral bounded `command`,
  liveness, `attached`, exit, uncertainty, and pending-sync fields; attachment
  generation tokens are redacted capabilities, never display data or host
  authority.
- [ ] Capability mismatch fails before source upload or sandbox acquisition.
- [ ] The image and manifest pin one Restic binary checksum and repository
  format; the expected release digest is committed, and `latest`, runtime
  self-update, or an unverified download fails the deployment contract.
- [ ] Static provenance tests bind the Dockerfile download URL/version/
  architecture to the checksum manifest, and an actual image build verifies
  the digest before installing Restic.

**Validation:**

```bash
npm --prefix cloudflare-gateway ci
npm --prefix cloudflare-gateway run test:control
npm --prefix cloudflare-gateway run test:image-provenance
docker build --check -f cloudflare-gateway/Dockerfile cloudflare-gateway
docker build -f cloudflare-gateway/Dockerfile cloudflare-gateway
npm --prefix cloudflare-gateway run typecheck
npm --prefix cloudflare-gateway run lint
```

**depends-on:** none

---

### Group 3: Concurrent SDK sessions and lifecycle gate

**Goal:** Delegate bounded concurrent runtime operations to the official SDK
while making Cloudflare-side command state canonical across disconnects.

**Deliverables:**
1. Implement RPC file/command streaming, explicit sessions with default
   session disabled, raw PTY WebSockets/resize, copy, and provider exit mapping.
2. Implement concurrent active-session admission, provider process-group
   tracking, provider-neutral detach/list/attach and native reconnect,
   force-all, provider-native `--no-net`, and timeout/disconnect behavior.
   Enforce the inherited bounds; serialize attachment with generation claims,
   heartbeats, old-proxy revocation, and both-direction frame ownership checks; retain narrow
   ended-pending-sync results; expose a live-backup mode that serializes
   persistence without closing admission and an exclusive writer-quiescent
   mode; and restore exact-R2 denial before the persistence job clears.
3. Reconcile the gateway-side active map on later inspect/mutation by querying
   each recorded Cloudflare process, never by host state, deadline, or workload
   replay. Run this bounded pass before every shared-contract entry point; the
   last writer transition acquires the quiescent lifecycle gate only when no
   launch reservation exists. Live backup never requires zero writers or launch
   reservations. Record `starting`,
   one-winner keepalive `preparing`, then `launching`; use custom SDK
   session/process IDs to adopt an exact launched process, leave an absent
   `launching` entry uncertain/force-only, and never replay it. A PTY becomes
   active only after its ready event. Serialize user-policy restoration behind
   a short lifecycle gate that blocks preparation and launch until the
   provider restore call completes.
4. Add fake SDK/process/session/clock tests for parallel execs and PTYs,
   detach/list/unattached reattach, two-client attach races, stale-generation
   replacement and old-close ordering, attached-session refusal, fresh-host
   inventory, exact inherited bounds, every reconciliation entry point,
   ended-pending-sync, keepalive transitions, both admission/start crash
   windows, policy-restoration-gate reset/retry/release, idempotent retry,
   unknown, disconnect, descendant, force-all, and hostile stream cases.

**Acceptance Criteria:**

- [ ] Raw terminal bytes are never interpreted as control; enhanced image/file
  paste is absent but ordinary/native/bracketed paste bytes pass through.
- [ ] Concurrent sessions are admitted while no admission-closing lifecycle
  gate is held; an active `live-backup` persistence job is compatible. Each
  has independent shell state and shares the sandbox filesystem/process space.
  Gateway/Cloudflare state, not host state, controls bounded inventory and
  attach; any live session holds keepalive and prevents premature autostop.
- [ ] Crashes before provider authorization clear a `starting` entry; the one
  `preparing` winner enables keepalive before launch; crashes after `launching`
  adopt the exact custom-ID process when present or remain
  uncertain/force-only when absent. Retry/fresh-host tests prove one canonical
  session and no replay. PTY crash tests require a recorded ready event before
  reconnect.
- [ ] A concurrent duplicate-token test proves exactly one caller receives the
  launch grant and every loser avoids `createSession`, `startProcess`, and
  `terminal`; both crash windows and a fresh-host retry leave exactly one
  canonical entry without workload replay.
- [ ] Two racing attaches yield one generation winner; ready and 30-second
  heartbeat establish ownership, 90-second staleness permits replacement,
  replacement revokes/closes the old proxy, input and output both validate the
  current generation, and an old close cannot clear a newer attach. Attach
  never allocates a session or dirties the workspace.
- [ ] Every shared entry point reconciles before deciding. Live/unknown remain
  active or force-only; finished detachable work becomes
  `ended-pending-sync`; eligible sync clears it and unavailable host context
  keeps it visible. While writers remain, live backup does not close admission.
  When the last writer leaves, admission closes, captures the current revision,
  and quiescently checkpoints exactly once only after
  `starting`/`preparing` reservations also reach zero, even if pending sync
  remains.
- [ ] Starting/preparing versus final-writer quiescent-gate race tests prove
  reservations block the gate, admission-closing gate ownership blocks
  admission and launch CAS, and neither provider launch nor revision advance
  occurs during that checkpoint. The same tests prove `live-backup` permits
  admission and launch.
- [ ] Keepalive enable/restore ordering, preparing-crash cleanup,
  live/unknown/pending retention, post-checkpoint second reconciliation, and
  failure retry behavior pass deterministic tests.
- [ ] A deterministic interleaving holds admission A in `preparing` after
  keepalive succeeds while admission B's `preparing` cleanup runs; B cannot
  restore the user policy before A launches or leaves the retaining-state set.
- [ ] A deterministic interleaving pauses the provider policy-restore call
  after its zero-state reconciliation and races a new admission. The lifecycle
  gate keeps that admission in `starting` until restore completes; it then
  enables keepalive before launch, leaving provider keepalive on while active.
- [ ] A reset during the admission-closing policy-restoration call recovers
  from its persisted owning generation, phase, deadline, and provider identity;
  the alarm retries or completes the exact operation and releases admission
  without assuming an absent response means success.
- [ ] Live Restic readiness does not require sessions or descendants to finish
  and does not block PTY input, exec, or admission. Quiescent readiness does;
  force kills all tracked groups and then still attempts the cleaner
  checkpoint.
- [ ] `--no-net` is active before untrusted execution; the trusted transition
  temporarily allows only exact R2 during live or quiescent backup, failure to
  restore denial keeps the persistence job uncleared and any lifecycle gate
  unavailable, and command/PTY/file bounds,
  exit mapping, and disconnect behavior pass deterministic hostile tests.

**Validation:**

```bash
npm --prefix cloudflare-gateway ci
npm --prefix cloudflare-gateway run test:runtime
npm --prefix cloudflare-gateway run typecheck
npm --prefix cloudflare-gateway run lint
```

**depends-on:** Group 2

---

### Group 4: Restic-on-R2 durability and lifecycle deletion

**Goal:** Preserve one current workspace across sleep with Restic and make
stop/remove durability truthful without a protected recovery subsystem.

**Deliverables:**
1. Add the exact Restic S3 repository contract, initialize one repository at
   `restic/v1/<sandbox-id>/`, implement byte-exact KDF contract `1` and
   master-key ID verification, and use Cloudflare's documented local
   JWT-signing flow with pinned `jose` to mint provider-maximum seven-day
   temporary `object-read-write` credentials for only that exact prefix.
2. Implement serialized stale-lock cleanup and `restic backup --force` for
   both live and quiescent modes, returned-snapshot/exit verification,
   persistence-job-generation publication for live captures, revision-CAS
   publication for quiescent captures, exact-snapshot restore into a fresh
   workspace with atomic epoch/revision/session-lineage transition, and
   post-publication maintenance that forgets every snapshot except the
   catalog-selected ID. Run `prune --max-unused unlimited` only after
   quiescent/stop publication.
3. Use the Coordinator's existing earliest-deadline alarm to target one live
   backup every five minutes while tracked writers remain dirty, recover alarm
   interruption by killing/clearing the exact Restic process without
   publication, enforce a ten-minute provider timeout, request continuation at
   minute eleven, treat the 15-minute alarm wall as cleanup handoff rather than
   process-death proof, and retry
   failed/incomplete attempts without blocking workload admission. Allow quiescent
   backup/restore/stop/remove to acquire the lifecycle gate while a live job
   runs, close admission, supersede/kill that exact job, and prevent any new
   live job before proceeding. Represent every admission-closing gate as a
   persisted owning-generation lifecycle job with operation kind, phase,
   deadline, exact provider IDs, pre-operation revision, and alarm
   continuation. Recover resets by exact cleanup or idempotent completion from
   the last published phase; never infer success from an absent process.
   Make lifecycle recovery an indexed third deadline source with priority over
   ordinary work; schedule the minimum across all three sources. Persist an
   alternating turn for live versus deletion when no recovery is due. Implement
   quiescently-durable stop skip,
   dirty stop snapshot/destroy,
   `stop --force` terminate-all then best-effort checkpoint (retaining the
   container and previous durable snapshot if checkpoint fails), and immediate
   bounded prefix deletion for remove. Retain one minimal `deleting`
   tombstone through the seven-day credential-expiry boundary plus one-hour
   guard. The same single alarm schedules bounded
   tombstone/object/multipart pages through the pinned S3 client,
   exact-prefix multipart abort, later zero-object/zero-upload confirmation,
   explicit failure rescheduling, and a pre-I/O continuation heartbeat with
   request/elapsed-time cutoffs below the provider alarm wall time.
4. Add deterministic fake R2/Restic/SDK/clock tests across initialization,
   derivation/test-vector/key-ID checks, identifier collision, cross-prefix
   denial, lock handling, live mutation, five-minute targeting, live versus
   quiescent publication, exact-process kill/fail alarm recovery, hung-job
   lifecycle supersession, fair multi-sandbox/tombstone selection,
   snapshot/CAS, live-lineage restore including a post-capture finished
   pending-sync session whose commit is absent, response loss, retention
   failure, guest tampering, reset at every gated external-call phase, restore
   crashes immediately before and after catalog publication, mixed
   lifecycle/live-backup/deletion deadlines, stale-handler/later-deadline alarm
   replacement,
   object and multi-page multipart pagination, abort failure/restart, upload
   completion at the expiry boundary, sibling isolation, guard timing, and
   failure/restart.
5. Add a reproducible benchmark harness for identical Restic and SDK SquashFS
   workloads at 1, 10, 100, and 1,000 mutations; record cold backup/restore
   wall time, transferred bytes, repository/object size, and forget/prune time.
   Run its local mode here; Group 7 supplies and records the real-R2 run.

**Acceptance Criteria:**

- [ ] Live Restic runs with `--force` while sessions remain active, uses the
  image-owned checksum-pinned binary, serializes only against other
  persistence/lifecycle jobs, and leaves PTY input, exec, and admission open.
  Quiescent Restic uses Group 3's admission-closing gate. Live jobs have a
  ten-minute provider timeout and may publish only from the original
  `waitForExit()` result; the wait is never wrapped in
  `blockConcurrencyWhile`.
- [ ] If the final writer, stop, restore, or remove arrives during a live job,
  it atomically closes admission, kills/clears that exact Restic process and
  failed generation, restores denial, then proceeds without overlap or
  indefinite wait. No alarm starts a live job under a lifecycle gate, and a
  final-writer race cannot reopen admission between captures.
- [ ] Under `--no-net`, both modes receive only exact R2 egress. Tracked guests
  may share that route and their own prefix authority during live backup;
  denial returns before the job clears and before any lifecycle gate releases.
- [ ] A returned exit-0 Restic snapshot becomes current only after verification
  and successful owning-job CAS. A live result records capture kind/time while
  leaving dirty/durable revision unchanged; a quiescent result clears dirty by
  revision CAS. Exit `3` or failure retains the prior catalog snapshot and
  response loss never triggers workload replay.
- [ ] The current catalog snapshot, whether live or quiescent, restores into a
  fresh workspace; `stop` skips Restic only when workspace and durable
  revisions match after a quiescent capture. `stop --force`
  terminates all tracked groups and still attempts Restic; failure leaves the
  container available for retry, retains the previous snapshot, and never
  claims the latest state is durable.
- [ ] Restore atomically increments container epoch and workspace revision,
  sets durable revision to the newly materialized revision, retains original
  capture kind/time/revision, revokes attachments, converts old-epoch
  live/unknown sessions to provider-lost pending sync, rebases old pending-sync
  sessions as recovery-uncertain without claiming their post-capture refs, and
  rejects stale CAS, attach, or sync.
- [ ] Restore writes only to an unpublished, non-admitting target and persists
  its verified target identity before catalog publication. A pre-publication
  crash destroys that exact target and leaves the old epoch current; a
  post-publication crash preserves the new epoch and idempotently completes
  old-target cleanup. Quiescent backup, stop, and remove have equivalent
  persisted phase/deadline recovery, and no reset can strand admission closed.
- [ ] The master secret is 32 CSPRNG bytes encoded as 64 lowercase hex
  characters; sandbox IDs match the design's ASCII grammar; KDF salt, info,
  output length/base64url encoding, key-ID formula, and test vector match the
  governing design exactly.
- [ ] Locally signed temporary credentials require no general Cloudflare API
  token, carry `AWS_SESSION_TOKEN`, expire after seven days, use
  `object-read-write`, set the exact local-signing claim
  `paths: { prefixPaths: ["restic/v1/<sandbox-id>/"] }`, and can
  list/get/put/delete only that prefix; fake tests prove own-prefix success plus
  exact sibling/crafted-ID list/get/put/delete `403 AccessDenied`.
- [ ] Guest visibility or modification of its own repository is accepted and
  documented, including possible persistence/exfiltration and recreation after
  `rm` until credential expiry. LibreSBX/gateway code never writes
  derived/temporary values to workspace, catalog, logs, diagnostics, dry-run,
  or exceptions.
- [ ] Retention passes the catalog-selected snapshot ID explicitly, forgets
  every other snapshot even when an unreferenced snapshot has a later
  timestamp; live publication does not prune, while quiescent/stop publication
  runs `prune --max-unused unlimited`. Interrupted/stale locks and failed
  maintenance retry only under catalog serialization. No age-based lifecycle
  rule targets the live `restic/` prefix.
- [ ] Remove immediately sweeps without touching sibling prefixes, records
  credential expiry and `confirm_after = expiry + 1 hour`, stays `deleting`,
  uses the pinned S3 client with Worker parent credentials to list/abort at
  most one 1,000-upload page plus one 1,000-object page per invocation, and
  only a later zero-object/zero-upload confirmation may delete the tombstone.
  A deliberate external
  expiry-boundary write remains an accepted guest-owned limitation.
- [ ] A later lifecycle, live-backup, or tombstone deadline never replaces an
  earlier alarm. Three indexed `LIMIT 1` queries select each source; due
  lifecycle recovery runs first and advances or clears one gate job, then a
  persisted turn bit alternates live versus deletion when both are due. Every
  attempted live deadline advances, and each ordinary invocation services at
  most one live backup or 16 due tombstones with bounded pages. Tests prove a
  stale handler cannot displace gate recovery and no sandbox or ordinary class
  starves.
- [ ] `wrangler.jsonc` configures exactly 50,000 subrequests; the bounded
  16-tombstone/1,000-upload arithmetic proves at most 16,048 R2 subrequests per
  invocation and has deployment-manifest, preflight, and drift tests.
- [ ] Fake-clock/restart tests prove live jobs persist an eleven-minute
  continuation, expose ten minutes as the provider-call timeout and 15 minutes
  as the original-handler cleanup handoff, publish only from the original
  process handle, keep recovery earliest-due through delayed delivery, and
  kill/clear running or absent jobs after handler loss or hard alarm
  termination. Every
  admission-closing lifecycle operation is recovered from its persisted phase
  and owning generation without guessing external success or indefinitely
  retaining its gate.
  Deletion retains its nine-minute heartbeat, 15-second request timeout,
  eight-minute cutoff, and success-only cursor advancement.
- [ ] Local benchmark artifacts cover the stated mutation counts and metrics
  for both formats; the same harness has a strict secret-gated real-R2 mode
  consumed by Group 7. The fixed v1 policy is
  `prune --max-unused unlimited`; results are informational.
- [ ] Capability/preflight validates matching
  `CLOUDFLARE_ACCOUNT_ID`/`BACKUP_BUCKET_NAME`/`BACKUP_BUCKET`, exact
  `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` and
  `LIBRESBX_RESTIC_MASTER_KEY` secret,
  `LIBRESBX_RESTIC_MASTER_KEY_ID` variable, local temporary-credential
  signing, and Restic version/repository format.

**Validation:**

```bash
npm --prefix cloudflare-gateway ci
npm --prefix cloudflare-gateway run test:backups
npm --prefix cloudflare-gateway run bench:persistence -- \
  --backend local \
  --mutations 1,10,100,1000 \
  --output bench/results/local.json
npm --prefix cloudflare-gateway run typecheck
npm --prefix cloudflare-gateway run lint
```

**depends-on:** Group 2, Group 3

---

### Group 5: Built-in-agent API-key interception

**Goal:** Implement OpenAI/Anthropic API-key isolation without creating a
dynamic credential store; operators may leave either deployment secret unset.

**Deliverables:**
1. Add Worker-secret lookup and non-secret placeholder handshake for matching
   built-in Codex/Claude workloads, with explicit unset-secret behavior.
2. Inject only at exact approved HTTPS host/port/header placements after
   container identity and active-session validation; strip guest auth and
   reject/revalidate redirects.
3. Add fake outbound and pinned-agent smoke tests for correct authentication,
   absent secrets, stale/unknown session denial, teardown, and reflection-limit
   documentation.

**Acceptance Criteria:**

- [ ] Secrets exist only in Worker secret storage and never in catalog, guest
  env/argv/files, R2, logs, diagnostics, dry-run, or exceptions; optional
  inputs are exactly `LIBRESBX_OPENAI_API_KEY` and
  `LIBRESBX_ANTHROPIC_API_KEY`.
- [ ] A pinned Codex and Claude smoke fixture each authenticates through its
  non-secret placeholder and exact outbound placement; wrong host/header,
  stale active-session entry, redirect, and guest-supplied auth fail closed.
- [ ] Missing Worker secret gives login/explicit guest env/configure-secret/
  local guidance; host OAuth and dynamic refresh are not claimed.

**Validation:**

```bash
npm --prefix cloudflare-gateway ci
npm --prefix cloudflare-gateway run test:agent-credentials
npm --prefix cloudflare-gateway run typecheck
npm --prefix cloudflare-gateway run lint
```

**depends-on:** Group 2, Group 3

---

### Group 6: Cloudflare host adapter and equivalent CLI lifecycle

**Goal:** Connect LibreSBX to the tested gateway and deliver the supported
remote lifecycle through ordinary commands.

**Deliverables:**
1. Add bounded `aiohttp` HTTPS/WSS transport, exact preflight, TLS/redirect/auth
   rules, timeout categories, and redaction.
2. Add complete provider/config/env/command grammar, selected-provider lookup,
   exact local-output preservation, Cloudflare inventory, dry-run, diagnose,
   support validation, and what/why/next failures.
3. Implement remote acquire/reuse, import, command/PTY, copy, shared sync,
   `--detachable`/`sessions`/`attach`, stop/restore, remove, force,
   keepalive/autostop, active-session reconciliation, and uncertain-response
   guidance.
4. Adapt Git import/return to provider-neutral streams and add fake-gateway
   end-to-end CLI/transport/concurrency/durability/no-fallback tests.
5. Update concise help/man/reference claims needed for the new public syntax
   and run docs drift tests in this group.

**Acceptance Criteria:**

- [ ] Cloudflare selection never discovers/invokes Microsandbox for any
  success or failure; client Bearer remains environment-only and redacted.
- [ ] Exact pre-command grammar, optional selectors, config/env precedence,
  local byte-for-byte inventory, and Cloudflare human/JSON schema pass
  snapshots.
- [ ] Dry-run does no network and labels deployment values; diagnose is
  authenticated/read-only and performs zero acquisition/mutation.
- [ ] Unsupported live binds, non-Git workspace, CPU/memory, image build,
  OAuth, and advanced network rules fail pre-DNS. Agent PTYs still launch with
  raw paste; only the enhanced helper is absent and `cp` is recommended.
- [ ] Large/symlink-safe import, streaming, concurrent/detachable PTY,
  bounded session inventory/attach, Git return, active-session reconciliation,
  Restic restore, repeatable prefix remove, `--no-net`, and uncertain response
  guidance pass fake-gateway tests.

**Validation:**

```bash
PYTHONPATH=src python3 -m pytest -q \
  tests/unit/test_config.py \
  tests/unit/test_cloudflare_backend.py \
  tests/contract/test_cloudflare_transport.py \
  tests/contract/test_git_return_transport.py \
  tests/test_cli.py \
  tests/test_cli_contract.py \
  tests/test_docs.py \
  tests/test_dry_run.py \
  tests/test_architecture.py
```

**depends-on:** Group 1, Group 2, Group 3, Group 4, Group 5

---

### Group 7: Deployment, CI, documentation, and real proof

**Goal:** Make the provider operable from an exact recorded source commit,
enforce both toolchains in CI, and record a real end-to-end Cloudflare proof.

**Deliverables:**
1. Publish exact-source-commit deployment covering paid prerequisites, exact
   bindings/migration/variables/secrets, dedicated R2 bucket without age-based
   deletion on live Restic prefixes, `npm ci`, deploy, gateway-key rotation,
   Restic-master-key generation/key-ID derivation/secure backup/preservation,
   configure, diagnose, dry-run, first lifecycle, visible post-`rm` tombstone
   and expiry/multipart-abort/one-hour-guard/final-sweep timing, accepted
   expiry-boundary limitation, upgrade, and decommission; explain that release
   work later supplies a matching tag.
2. Complete README, man/help, package description, support/error/output
   reference, guest-owned-persistence/retention/prune/master-key-loss/
   reflection/cost explanation, document the five-minute target versus backlog,
   ten-minute live-job timeout, live/non-atomic capture lineage, and clarify
   that the Python wheel does not contain the gateway.
3. Add a `check` target that runs
   `PYTHONPATH=src python3 -m pytest tests/ -q -ra`, `npm ci`, gateway tests,
   typecheck, and lint; use Node `22.22.3` through
   `actions/setup-node@48b55a011bda9f5d6aeb4c2d9c7362e8dae4041e`
   (`v6.4.0`) in GitHub CI; add static CI, docs, and packaging assertions.
4. Add strict opt-in real tests and the Group 4 benchmark with
   endpoint/key/bucket prerequisites, uniquely prefixed disposable names,
   bounded cleanup, no secret storage, and a bounded test-only real-R2 expiry
   fixture that exercises multipart completion at the credential boundary
   without weakening the production seven-day credential contract.
5. Run all gates without changing `[project].version`.

**Acceptance Criteria:**

- [ ] A fresh operator can use the exact recorded execution commit/tree to
  deploy/upgrade the gateway bindings and migration, configure scoped
  R2 persistence, rotate the gateway key, preserve/securely back up the Restic
  master key and matching non-secret ID, verify compatibility, understand the
  post-`rm` tombstone/final-sweep window, and decommission charges; no release
  tag or version is created by this wish.
- [ ] The wheel exposes client/help links but does not claim to bundle
  `cloudflare-gateway/`; source-tree/package tests enforce the distinction.
- [ ] Credential-free GitHub CI and `make check` run the exact Python and
  gateway commands above under Node `22.22.3`, npm `10.9.8`, and the pinned
  setup action; static CI tests prevent drift.
- [ ] Real prerequisites are the exact endpoint, client key, and dedicated
  test bucket/prefix configuration documented by the test; missing/partial
  values block Group 7 and never count as passing.
- [ ] A recorded real run proves command/PTY, >32 MiB import, Git return,
  a five-minute-target live checkpoint while a TUI remains open and can still
  accept input, destruction/Restic-on-R2 restore from that live capture,
  offline exact-R2 exception/denial restoration, optional secret
  non-disclosure, immediate remove sweep plus post-expiry final empty proof,
  and no fallback.
- [ ] Real R2 proves the locally signed credential can list/get/put/delete its
  own prefix and receives exact `403 AccessDenied` for sibling/crafted-ID
  list/get/put/delete attempts.
- [ ] A real-R2 cleanup test creates an incomplete multipart upload under the
  disposable target prefix and another under a sibling prefix, runs the
  gateway finalizer, and proves the target upload is aborted while the sibling
  upload survives until explicit test teardown. The same
  `tests/test_real_cloudflare.py` fixture begins target multipart work before
  the bounded test expiry, exercises completion at the boundary, runs the
  post-guard finalizer, and proves the final target object and incomplete-upload
  listings are both empty.
- [ ] A recorded real-R2 benchmark uses the same local harness at 1, 10, 100,
  and 1,000 mutations, publishes all specified metrics for Restic and
  SquashFS, and documents the fixed v1 policy without selecting the
  architecture or silently changing prune options.

**Validation:**

```bash
make check
PYTHONPATH=src python3 -m pytest -q tests/test_ci.py tests/test_docs.py tests/test_packaging.py
LIBRESBX_REAL_CLOUDFLARE=1 \
LIBRESBX_CLOUDFLARE_URL="$LIBRESBX_CLOUDFLARE_URL" \
LIBRESBX_CLOUDFLARE_API_KEY="$LIBRESBX_CLOUDFLARE_API_KEY" \
LIBRESBX_CLOUDFLARE_TEST_BUCKET="$LIBRESBX_CLOUDFLARE_TEST_BUCKET" \
LIBRESBX_CLOUDFLARE_TEST_PREFIX="$LIBRESBX_CLOUDFLARE_TEST_PREFIX" \
PYTHONPATH=src python3 -m pytest -q tests/test_real_cloudflare.py
LIBRESBX_REAL_CLOUDFLARE=1 \
LIBRESBX_CLOUDFLARE_URL="$LIBRESBX_CLOUDFLARE_URL" \
LIBRESBX_CLOUDFLARE_API_KEY="$LIBRESBX_CLOUDFLARE_API_KEY" \
LIBRESBX_CLOUDFLARE_TEST_BUCKET="$LIBRESBX_CLOUDFLARE_TEST_BUCKET" \
LIBRESBX_CLOUDFLARE_TEST_PREFIX="$LIBRESBX_CLOUDFLARE_TEST_PREFIX" \
npm --prefix cloudflare-gateway run bench:persistence -- \
  --backend r2 \
  --mutations 1,10,100,1000 \
  --output bench/results/real-r2.json
```

**depends-on:** Group 6

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] Default local runs and every current Microsandbox lifecycle test remain
  byte-for-byte/behavior compatible without Cloudflare configuration.
- [ ] A clean isolated Git repository with an unpublished commit completes the
  full Cloudflare run → PTY/exec → sync → stop → restore → remove lifecycle.
- [ ] Authentication, capability mismatch, unsupported options, Restic
  failure, uncertain response, and gateway outage never trigger local
  acquisition or report false durable success.
- [ ] Restic current-snapshot retention, stale-lock/forget/prune retry,
  five-minute-target live backup during an open TUI, nonblocking session input,
  live/quiescent capture labeling, cross-prefix denial, quiescently-durable
  stop skip, immediate sweep plus visible expiry
  tombstone/one-hour guard/earliest-deadline alarm, multipart abort, and
  no-live-prefix-lifecycle guidance match deployed behavior.
- [ ] Source, gateway key, and optional agent API keys are absent from guest
  state, Restic objects, CLI output, logs, dry-run, and diagnostics; derived
  Restic credentials are never written by LibreSBX/gateway to durable/output
  surfaces even though the matching guest may observe, persist, or exfiltrate
  them.
- [ ] Documentation commands work from a clean setup, and decommission steps
  stop remaining Cloudflare/R2 charges.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Cloudflare, the user gateway, R2, and the authenticated path become trusted with source and optional API keys. | High | Require a user-owned HTTPS deployment, dedicated bucket/parent key, explicit trust documentation, and continued treatment of all guest output as untrusted. |
| SDK/toolchain/base-image behavior changes. | High | Pin exact versions and digest with integrity lock; authenticate and compare capability manifest before upload or acquisition. |
| A response is lost after a remote command or Restic snapshot publication. | High | Use inspected revisions and CAS, retain the prior catalog snapshot before publication, expose current revision, and never automatically replay a workload. |
| Interrupted/live Restic work, concurrent file mutation, guest tampering, or prefix deletion retains data or makes the guest-owned repository unrestorable. | High | Serialize Restic jobs, publish only verified exit-0 snapshots, label live captures as non-atomic while leaving workspace/durable revisions unequal, retry on a five-minute target, restore only the catalog snapshot, and retain bounded deletion tombstones through confirmation. |
| Losing or replacing `LIBRESBX_RESTIC_MASTER_KEY` makes existing repositories unrecoverable. | High | Store it as a Worker secret, verify its non-secret domain-separated ID before mutation, require a secure operator backup and preservation during upgrade, and defer rotation until a rekey design is explicitly approved. |
| A substituted Restic binary compromises workspace data and repository credentials. | High | Commit the architecture-specific official-release digest, verify it during image build, forbid runtime download/self-update, and report the exact version/digest in authenticated preflight. |
| API interception drifts or an allowed upstream reflects the secret. | High | Pin exact hosts/ports/headers, strip guest auth, validate redirects/active identity, keep secrets only in Worker storage, and document the accepted reflection limit. |
| Restic cold restore or prune degrades after many R2 backups relative to SquashFS. | Medium | Run and publish the identical informational 1/10/100/1,000-mutation local and real-R2 matrix. V1 keeps `--max-unused unlimited`; evidence for a different architecture returns to design. |
| Tracked live or unsupported OS-detached processes share the `--no-net` persistence window. | Medium | Allow only the exact R2 endpoint, scope credentials to the same guest-owned prefix, restore denial before clearing the persistence job or releasing a lifecycle gate, and document that this is not process-exclusive egress but does not expand the guest's persistence authority. |
| A long-lived TUI outlives the last quiescent snapshot and the container disappears. | High | Run `restic backup --force` on a fixed five-minute target while tracked writers remain, expose live capture kind/time, and retry without requiring session exit. |
| A hung/orphaned live job blocks lifecycle work or starves another alarm class. | High | Enforce a ten-minute provider timeout, request continuation for minute eleven, treat the 15-minute alarm wall as cleanup handoff rather than process-death proof, keep recovery earliest-due until exact cleanup, publish only through the original handle, let lifecycle gates kill/supersede the exact job, alternate due classes, and advance every attempted live deadline. |
| Restoring a live capture after later in-memory mutations accepts stale revisions or sessions. | High | Increment container epoch and workspace revision atomically, materialize the restored bytes as the new durable revision while retaining capture lineage, revoke attachments, convert old work to provider-lost pending sync, and reject stale epochs. |
| A Coordinator reset during quiescent backup, restore, stop, or remove strands admission or exposes a partial restore. | High | Persist lifecycle owner/phase/deadline/provider IDs, continue through the single alarm, clean unpublished targets, and idempotently finish published transitions before releasing the gate. |
| Remote transfer and Cloudflare/R2/Workers/egress/keepalive incur latency and cost. | Medium | Keep local default, expose deployed class/persistence, stream one artifact with progress, document costs, and omit pools/caches. |
| Live host semantics cannot be equivalent remotely. | Medium | Restrict v1 to isolated Git and reject every unsupported directive before network activity with an exact alternative. |

---

## Review Results

### Final live-checkpoint plan review — 2026-07-29T07:46:02Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `10c5e1f1f71d3614b6164efe3a13e23774ed1a82a6186de4b739e8b31afcaec4`
- **Governing design reviewed-content SHA-256:**
  `5d6762b5f7a8675d96ab8e77c891954cf5752a349caaab2b04c7a7afe3c4576c`
- **Governing design evidence:** SHIP by
  `/root/cloudflare_design_review` at `2026-07-29T07:39:43.000Z`
- **Reviewer:** `/root/cloudflare_design_review`
- **Evidence:** No severity gaps. All seven groups have bounded ownership,
  acceptance, validation, and an acyclic dependency graph. The reviewed plan
  covers active-TUI live checkpoints, recoverable lifecycle gates, truthful
  delayed-alarm behavior, restore/session/Git lineage, and the repository's
  threat-model, scope, worktree, and no-version-bump constraints.

### Final live-checkpoint questioner advisory — 2026-07-29T07:50:24Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `10c5e1f1f71d3614b6164efe3a13e23774ed1a82a6186de4b739e8b31afcaec4`
- **Governing design reviewed-content SHA-256:**
  `5d6762b5f7a8675d96ab8e77c891954cf5752a349caaab2b04c7a7afe3c4576c`
- **Reviewer:** `/root/cloudflare_questioner_lens`
- **Evidence:** No CRITICAL, HIGH, or MEDIUM gaps on the exact revised
  worktree. The advisory specifically challenged concurrent active TUIs,
  original-handle-only Restic publication, delayed lifecycle recovery,
  restore epoch/revision fencing, pending Git sync, R2 authority, alarm
  fairness, and execution feasibility.

### Live-checkpoint correction — 2026-07-29

The prior approval incorrectly required all tracked writers to finish before
any Restic backup. A long-lived coding TUI could therefore outlive every
durable recovery point. This revision adds serialized five-minute-target live
`restic backup --force` attempts that leave normal sessions open, retains the
cleaner quiescent checkpoint when writers naturally finish or are force
terminated, and requires fresh design and plan reviews.

### Lifecycle recovery architecture review — 2026-07-29T07:24:46Z

- **Verdict:** FIX-FIRST
- **Reviewed design SHA-256:**
  `6cfca260c13a778c37718f4a46caa6668e4b74839910fb39af931d7c0e1ba193`
- **Reviewer:** `/root/cloudflare_dx_lens`
- **HIGH:** An alarm reset during quiescent backup, restore, stop, or remove
  could leave an admission-closing gate indefinitely held.
- **Resolution:** Every such gate is now a persisted lifecycle job with an
  owning generation, phase, deadline, exact provider identities, and
  continuation. Restore uses an unpublished target and defines exact crash
  behavior immediately before and after atomic catalog publication. The
  ten-minute value is explicitly the provider-call timeout; continuation is
  requested for minute eleven, while 15 minutes is only the original-handler
  cleanup handoff. A follow-up architecture pass found that
  these deadlines were not yet part of the single-alarm selection contract;
  lifecycle recovery is now the indexed third deadline source, has priority
  over ordinary live/deletion work, and cannot be displaced by a stale handler
  or later deadline.

### Alarm-ceiling design review — 2026-07-29T07:34:09Z

- **Verdict:** FIX-FIRST
- **Reviewed design SHA-256:**
  `fa5156e1663ce0214583e7bf3cf38340e74298052d50fbd094ba1f504c16f0cb`
- **Reviewer:** `/root/cloudflare_design_review`
- **HIGH:** A minute-eleven continuation cannot run concurrently with a still
  active Durable Object alarm handler, so eleven minutes was not a guaranteed
  orphan ceiling.
- **Resolution:** The contract now distinguishes the ten-minute provider-call
  timeout, requested minute-eleven continuation, and 15-minute original-handler
  cleanup handoff; no fixed process-death time is claimed under delayed alarm
  delivery. Reset/retry/release coverage now explicitly includes the
  keepalive policy-restoration gate.

### Live-checkpoint design review — 2026-07-29T06:58:51Z

- **Verdict:** FIX-FIRST
- **Reviewed design SHA-256:**
  `b9ac7702d48d58ca2fc62fb190a76b5a07ac095561bc6a450b92d7f1fbbfc9b2`
- **Reviewer:** `/root/cloudflare_design_review`
- **HIGH:** The SDK cannot recover a finished process result after losing the
  original handle; a hung live job could block lifecycle work and starve the
  single alarm; and restore from an older live capture lacked an epoch/revision
  transition.
- **Resolution:** The revision now publishes only through the original
  `waitForExit()` result, kills/clears orphaned jobs without publication,
  bounds live jobs at ten minutes, gives lifecycle work supersession priority,
  alternates indexed due alarm classes, and defines atomic restore lineage.

### Resolved dependency correction — 2026-07-29

The prior approval is no longer executable: its single active-workload lease
contradicts the required provider-neutral multi-session contract. Cloudflare
implementation is blocked on `provider-neutral-detachable-sessions`. After
that wish ships, revise this design and plan to use bounded per-session records,
keepalive while any session is live, and quiescent backup publication, then
obtain fresh design and plan reviews before execution.

That dependency correction made the edge explicit, consumed the bounded
multi-session/attach contract, and replaced the single lease with
Cloudflare-canonical per-session state. The current correction adds live
protection without removing cleaner quiescent checkpoints.

### Superseded dependency-aware plan review — 2026-07-29T04:09:06Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `f25f0b870930f7f77e8386bcb99416956d1507a5faa8eb43119c3075ea121a7a`
- **Governing reviewed design SHA-256:**
  `5d7667e28b9afb101ea6d077f0d0f4b2d14f088ee0954899558a5d1250cb7c30`
- **Reviewer:** `/root/cloudflare_questioner_lens`
- **Evidence:** No CRITICAL, HIGH, or MEDIUM gaps. The policy-restoration
  lifecycle gate orders the external provider restore call before a waiting
  admission can prepare, re-enable keepalive, or launch. The provider-neutral
  session bounds, attachment fencing, pending-sync retention, every-entry-point
  reconciliation, launch/checkpoint exclusion, force ordering, and all seven
  groups remain aligned.

### Superseded design review — 2026-07-29T04:09:04Z

- **Verdict:** SHIP
- **Reviewed design SHA-256:**
  `5d7667e28b9afb101ea6d077f0d0f4b2d14f088ee0954899558a5d1250cb7c30`
- **Reviewer:** `/root/cloudflare_design_review`
- **Evidence:** The short lifecycle gate spans the second reconciliation and
  provider policy restore, blocks preparation and launch, and requires waiting
  work to re-enable keepalive before launch. Ordinary session concurrency and
  atomic writer/reservation checkpoint exclusion remain intact.

### Superseded final plan review — 2026-07-29T03:41:26Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `f26b5cc47c53f19f30e4595b2d3942b698fec58a3845098d5ef0d593b4c49eaf`
- **Governing reviewed design SHA-256:**
  `dc135793d17fde6cc7857f9c314f497ae97c87ed7a0e1a9ccde2fa426f9c3bf3`
- **Reviewer:** `Codex /root/cloudflare_design_review`
- **Evidence:** No severity gaps. All seven groups retain explicit ownership,
  acceptance criteria, validation commands, and dependencies. Group 3 owns
  concurrent Cloudflare-canonical session admission/reconciliation and both
  crash windows; Group 4 owns gate-based Restic, force-stop retryability, the
  16,048-request ceiling, and alarm heartbeat/restart; Group 7 owns the
  secret-gated real-R2 multipart expiry/sibling proof.

### Superseded final questioner advisory — 2026-07-29

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `1f9b3a55e40ba9253ae73d998a3b4b6e3753927415442e6b507ca0a69a665b48`
- **Governing design SHA-256:**
  `dc135793d17fde6cc7857f9c314f497ae97c87ed7a0e1a9ccde2fa426f9c3bf3`
- **Evidence:** No CRITICAL, HIGH, or MEDIUM gap remained after the
  one-winner admission grant, PTY-ready boundary, exact subrequest budget,
  crash-safe alarm heartbeat, and real-R2 target/sibling cleanup proof.

### Superseded questioner advisory — 2026-07-29

- **Verdict:** BLOCKED (`ambiguous-spec`)
- **Reviewed WISH SHA-256:**
  `925deb79060afea3a99ad8df9e0f9b707c397a28ddd03a3ffcbd1869f855f81e`
- **Gaps:** `rm` could leave post-expiry untracked objects; the benchmark
  ambiguously acted as a late architecture gate; Restic provenance lacked an
  owned image/checksum artifact; and `--no-net` omitted the trusted Restic
  egress transition.
- **Resolution:** The revision adds one bounded deletion tombstone/alarm,
  makes the benchmark informational with fixed v1 prune policy, owns and
  validates the Dockerfile/checksum manifest, and restores egress denial around
  the quiescent Restic operation.

### Plan review — 2026-07-29T02:54:02Z

- **Verdict:** FIX-FIRST
- **Reviewed WISH SHA-256:**
  `834e21e08ea28be95bdfb77b00679119546cf8eb98063c4904a16ad026842557`
- **Governing design SHA-256:**
  `f29cbfd8f2bdfa240e1faffa337fcb78281ada1661605639ee92a34f2e37a543`
- **Reviewer:** `Codex /root/cloudflare_design_review`
- **HIGH:** Group 4 improperly required real-R2 prefix-isolation proof owned by
  Group 7 and weakened exact `403 AccessDenied` to generic denial.
- **HIGH:** Neither benchmark mode had an explicit validation command proving
  the required 1/10/100/1,000-mutation artifacts.
- **HIGH:** Retention said “keep-last-one” instead of preserving the exact
  catalog-authoritative snapshot ID and forgetting all others.
- **Evidence:** Governing design verification, placeholder scan,
  `git diff --check`, and `git diff --cached --check` passed. Seven execution
  groups each contain dependency and validation sections.

### Superseded plan review — 2026-07-28T11:25:15Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `9e986388824fc9d20e934574c34327523b72894e02688aa1ac4095edae38c6c4`
- **Governing design SHA-256:**
  `da1a3e0c57c16e41b9902d8bc1cc4438c9cbd79d0597ed4aca6689c897351835`
- **Reviewer:** `Codex /root/cloudflare_design_review`
- **Evidence:** No CRITICAL, HIGH, or MEDIUM gaps. Dependency ordering,
  seven-group ownership, validation commands, mandatory interception with
  optional secret configuration, exact-commit deployment proof, the former SDK
  backup lifecycle, CI, and real-provider prerequisites were executable and
  internally consistent.
- **Advisory lenses:** Questioner SHIP on the final digest; DX/docs SHIP after
  exact binding, variable, and secret contracts were reconciled.
- **Superseded:** The 2026-07-29 Restic-on-R2 revision changed the reviewed
  persistence architecture and returned the wish to `DRAFT`.

---

## Files to Create/Modify

```text
pyproject.toml
README.md
sbx.1
Makefile
.github/workflows/tests.yml
docs/cloudflare.md
src/libresbx/cli.py
src/libresbx/config.py
src/libresbx/errors.py
src/libresbx/git_return.py
src/libresbx/models.py
src/libresbx/sbx_compat.py
src/libresbx/microsandbox_backend.py
src/libresbx/sandbox_application.py
src/libresbx/providers.py
src/libresbx/cloudflare_backend.py
src/libresbx/cloudflare_transport.py
cloudflare-gateway/package.json
cloudflare-gateway/package-lock.json
cloudflare-gateway/tsconfig.json
cloudflare-gateway/wrangler.jsonc
cloudflare-gateway/Dockerfile
cloudflare-gateway/restic-checksums.json
cloudflare-gateway/src/index.ts
cloudflare-gateway/src/catalog.ts
cloudflare-gateway/src/runtime.ts
cloudflare-gateway/src/security.ts
cloudflare-gateway/bench/
cloudflare-gateway/test/
tests/characterization/
tests/contract/test_provider_contract.py
tests/contract/test_cloudflare_transport.py
tests/contract/test_git_return_transport.py
tests/unit/test_config.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_sbx_compat.py
tests/unit/test_sandbox_application.py
tests/unit/test_cloudflare_backend.py
tests/test_architecture.py
tests/test_ci.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
tests/test_dry_run.py
tests/test_packaging.py
tests/test_real_cloudflare.py
```
