# Wish: Cloudflare remote sandbox provider

| Field | Value |
|-------|-------|
| **Status** | REVIEW REQUIRED |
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
  workspace/durable revisions, concurrent active sessions, serialized
  shutdown backup, and exclusive lifecycle modes per sandbox.
- Run a provenance-pinned Restic client inside the container against
  `restic/v1/<sandbox-id>/` using a gateway-derived repository password and
  rotated maximum-TTL prefix-scoped R2 credentials installed in runtime files.
- Mount only `prefix: "/receipts/v1/<sandbox-id>/<container-epoch>/"` through the official
  SDK R2 binding so an exit-0/completion-tagged platform backup can hand its
  resulting snapshot ID to post-exit Worker reconciliation.
- Make every explicit stop and Cloudflare-delivered container `SIGTERM` run the
  same image-owned final-backup helper after a five-second process grace,
  but publish only after bounded reconciliation verifies writer quiescence.
  Otherwise retain the prior durable revision and report the save as pending.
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
- Per-client ownership controls, force-attach, a custom collaboration protocol,
  or a provider-independent scrollback/history promise.
- A protected/append-only recovery vault, bespoke Restic SigV4 re-signing
  proxy, per-sandbox secret database, or Restic master-key rotation/rekey
  workflow.
- Mandatory periodic workspace scans or guaranteed recovery from abrupt
  no-signal container loss.
- A compatibility alias or package version bump.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `local` remains default; Cloudflare is selected explicitly or through existing host-owned config precedence. | Existing users remain unchanged and execution location stays an explicit trust/cost choice. |
| 2 | One application service owns lifecycle policy; only the local adapter understands `msb`. | A deep boundary supports two concrete providers without making Cloudflare emulate Microsandbox argv or leaking CLI policy into adapters. |
| 3 | Use a user-deployed, single-tenant gateway on the official Sandbox SDK. | The SDK supplies runtime primitives; the gateway adds only authoritative LibreSBX metadata, auth, persistence ownership, and admission. |
| 4 | The gateway is authoritative for remote inventory, active sessions, current Restic snapshot, and fixed compute class. | A host shadow database would drift and prevent another configured host from managing the same deployment. |
| 5 | Wrangler `containers[].instance_type` is the sole compute-class source of truth. | Cloudflare resources are deployment configuration, not a per-sandbox option; any compiled/protocol manifest value is derived from and contract-tested against Wrangler, never an independent environment label. |
| 6 | One current Restic snapshot lives in `restic/v1/<sandbox-id>/`; every explicit stop and platform `SIGTERM` attempts `restic backup --force` after verified writer quiescence, the official exact-prefix R2 binding mount carries one bounded post-completion receipt, no mandatory five-minute scan runs, explicit stop forgets/prunes before destroy while post-exit platform publication defers that maintenance to restore, and an informational benchmark compares cold behavior with SDK SquashFS through 1,000 mutations. | Orderly quiescent shutdown is the required durability path; the receipt is the minimum handoff for encrypted Restic metadata, while repeatedly scanning an active workspace is unnecessary I/O. |
| 7 | Native concurrent SDK sessions implement the integrated provider-neutral detachable-session contract. Stop closes admission, sends all tracked work `SIGTERM`, waits at most five seconds, force-signals survivors, and begins backup only after bounded reconciliation verifies writer quiescence; the image-owned platform shutdown helper applies the same sequence and gives Restic a 13-minute hard deadline within Cloudflare's 15-minute window. | This preserves concurrent use without publishing a snapshot while a writer remains live or unknown. Non-quiescence retains the prior durable revision and remains pending. |
| 8 | Restic reads a derived password, epoch shutdown generation, and current prefix credential from root-owned runtime files. The Coordinator rotates the maximum-seven-day R2 credential 48 hours before expiry into the canonical active container through a fixed image-owned stdin installer with epoch check and atomic replacement, and installs fresh files on restore without waking stopped sandboxes. | The shutdown handler remains self-contained; TTL is an R2 prefix-credential constraint, not an added boundary against the guest's own data. |
| 9 | Use one bounded tar/Git RPC stream and existing trusted-host Git validation. | RPC supports large streaming, so a chunk protocol, public remote, or new transfer artifact format is unnecessary. |
| 10 | Built-in-agent API-key interception is implemented; configuring either named Worker secret remains optional. | This keeps secrets outside guest/durable catalog state while making the supported capability complete; OAuth and dynamic credentials remain separate work. |
| 11 | Unsupported options fail before DNS or gateway activity and Cloudflare never falls back to local. | Silent degradation would violate user intent and obscure the actual isolation/cost boundary. |
| 12 | Deploy `cloudflare-gateway/` from a source checkout at an exact recorded LibreSBX commit; release work later maps it to a matching tag. Do not claim it is bundled in the Python wheel. | This wish cannot create a release tag or version; the wheel contains the Python client while the gateway has its own pinned build/deployment lifecycle. |
| 13 | Public Wrangler bindings are `SANDBOX`, `COORDINATOR`/`Coordinator` with an explicit migration, and `BACKUP_BUCKET`, with the SDK-required `ContainerProxy` export; variables are `CLOUDFLARE_ACCOUNT_ID`, `BACKUP_BUCKET_NAME`, and `LIBRESBX_RESTIC_MASTER_KEY_ID`; secrets are `LIBRESBX_GATEWAY_API_KEY`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `LIBRESBX_RESTIC_MASTER_KEY`, and optional `LIBRESBX_OPENAI_API_KEY`/`LIBRESBX_ANTHROPIC_API_KEY`. | Stable names make setup, upgrades, receipt mounting, capability preflight, tests, and support deterministic. |
| 14 | The gateway uses byte-exact KDF contract `1`, verifies the master-key ID, and follows Cloudflare's documented local JWT-signing flow to rotate maximum-TTL `object-read-write` credentials limited to `restic/v1/<sandbox-id>/`. | The guest already owns the persisted workspace; this contains it to its own data without a broad API token, bespoke Restic credential proxy, per-sandbox secret state, or self-renewing guest credential. The official binding mount is limited to the receipt prefix. |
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
  persistence-job slot, an optional admission-closing lifecycle gate, one
  image-owned shutdown helper, one exact R2 receipt object/mount per active
  epoch, and one credential-refresh deadline on each active keepalive sandbox.
- **Added machinery:** The gateway is required because the stock bridge lacks
  authoritative LibreSBX inventory and persistence ownership; R2 is required
  because container files are ephemeral after sleep; Restic is the
  off-the-shelf encrypted incremental filesystem backup client; deterministic
  key derivation and provider-native temporary prefix credentials avoid new
  secret state; the active map is required because PTYs can survive client
  disconnect while concurrent sessions remain supported; the Coordinator's
  image-owned shutdown helper is required because platform `SIGTERM` may arrive
  without a host request; the official R2 binding mount supplies the one
  post-exit-readable receipt that encrypted Restic metadata cannot; the existing
  Coordinator alarm rotates credentials and finalizes deletion tombstones whose
  guest-visible credentials outlive `rm`. Fixed per-invocation bounds avoid a
  second scheduler, maintenance container, or cleanup service.
- **Deferred until measured:** Multiple classes, OAuth, advanced networking,
  paste, tunnels, warm pools, user-visible history, multi-tenancy, automatic
  workload retries/replay, append-only recovery, and master-key rotation
  require a concrete follow-up need or measured limitation.
- **Complexity removed:** No raw Containers controller, local shadow registry,
  second/general scheduler, dynamic/per-sandbox credential database, bespoke
  Restic SigV4 proxy, chunk
  protocol, operation journal, replay engine, periodic workspace scan,
  background reconciliation,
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
  keepalive while any session is live, exact attachment caps of 32 per session
  and 256 per sandbox, and exact inventory limits of 256 records, 1 MiB
  encoded data, 4 KiB per display field, and 256 reconciliations.
- [ ] Admission uses a client idempotency token and gateway-preallocated stable
  session/process IDs with `starting`, `preparing`, then `launching` states.
  The one `preparing` winner enables keepalive before the transaction entering
  `launching` advances the revision and grants workload launch; duplicate-token
  losers only attach/reconcile and cannot call provider launch primitives.
  Reconciliation
  adopts the exact launched process, never replays an absent `launching`
  command, and force clears uncertain matching provider state; retries and a
  fresh host observe exactly one canonical entry. Reattaching to a live
  terminal opens a bounded attachment proxy without adding an entry or
  advancing the revision. Multiple proxies share provider input, output, and
  terminal size; closing one removes only its attachment ID, and `attached`
  remains true until the final proxy closes. A `launching` PTY without a
  recorded ready event stays
  uncertain/force-only and is not relaunched merely because its SDK session
  exists.
- [ ] Admission and the `preparing` to `launching` CAS both require no
  lifecycle gate. Stop acquisition closes admission atomically, revokes
  attachment input, and prevents any reservation from launching or advancing
  the workspace revision after shutdown begins.
- [ ] `sessions`, `attach`, `sync`, `exec`, managed `run`, `stop`, and `rm`
  each reconcile the bounded gateway/provider session set before making their
  own decision. An ended detachable session remains `ended-pending-sync` until
  eligible host sync or explicit force/discard; it is not a Restic writer but
  blocks ordinary destructive completion until stop preserves the workspace.
- [ ] Keepalive enablement succeeds before the first launch grant and remains
  enabled for preparing/live/unknown/pending-sync state. Only after
  sync/discard and attachment clear may a short lifecycle-gate transition
  block `starting` to `preparing` and `preparing` to `launching`, perform a
  serialized second reconciliation proving no
  preparing/launching/active/unknown/pending-sync record, and restore the
  user's keepalive/autostop policy while admission remains closed. Waiting
  admissions re-enable keepalive after gate release and before launch;
  failures remain visible and retryable.
- [ ] A mutating session marks the workspace dirty, but no mandatory periodic
  Restic scan runs while it remains active. Abrupt no-signal loss may revert to
  the previous successful orderly-shutdown snapshot and is documented.
- [ ] Explicit `stop` always closes admission and attempts a quiescent Restic
  publication. It sends tracked
  process groups `SIGTERM`, waits at most five seconds, force-signals
  survivors, performs one bounded observation, and starts
  `restic backup --force` only after that observation verifies writer
  quiescence. A live or unknown writer retains the prior durable revision,
  leaves the stop pending, and prevents publication.
- [ ] The pinned image keeps `/sandbox` as entrypoint and installs an
  image-owned signal-forwarded `CMD` supervisor and shutdown helper. Platform
  `SIGTERM` writes the shutdown marker, makes command/PTY wrappers reject work,
  makes no application callback or control-plane call, uses only R2 plus the
  provider-internal receipt mount, applies the same termination grace, and gives
  Restic a 13-minute hard deadline so publication and process exit retain
  headroom before Cloudflare's 15-minute `SIGKILL`. The marker is locally
  authoritative until Worker `onStop` records provider loss; `onStop` is
  post-exit reporting and never substitutes for the signal hook.
  Before admission the gateway binds that persistent supervisor's exact PID,
  start time, and immutable image executable. Explicit and platform shutdown
  may exclude it from writer scans only while all three still match; any
  replacement, unreadable identity, or executable mismatch blocks Restic.
- [ ] The helper's runtime lock records epoch/shutdown-generation/local-attempt/
  trigger, first as `terminating` with null Restic PID and then atomically as
  `backing-up` with the spawned PID. Only the owner signals guests. Racing
  explicit and platform shutdowns produce one repository writer; the loser
  never signals guests or the owning Restic process, waits only within the
  shutdown budget, and may retry once after an observed failed owner. A local
  completed receipt makes the SIGTERM forwarded during post-success explicit
  destroy exit without a duplicate backup.
- [ ] Each container epoch receives one immutable random shutdown generation
  before admission. Explicit stop and the signal path use that same generation
  without a shutdown-time Worker fetch; retries remain in that lineage and
  only a handoff at the current epoch/shutdown-generation receipt key can
  publish. This fences stale Coordinator work but does not authenticate
  guest-owned snapshot completeness or lineage.
- [ ] Before admission, the official production R2 binding mount uses only
  `prefix: "/receipts/v1/<sandbox-id>/<container-epoch>/"` at
  `/run/libresbx/receipts/`; missing mount is fatal. The gateway exports the
  SDK-required `ContainerProxy`, and fake/real tests prove no broader receipt
  prefix or public egress.
- [ ] In the image helper's ordinary flow, shutdown attempts carry container
  epoch, immutable shutdown generation,
  monotonic local attempt, and `explicit|platform` trigger. The receipt carries
  no guest-forgeable quiescence assertion. Only after backup exit 0 does
  `restic tag` add `libresbx-complete-v1`; the helper writes and fsyncs the
  resulting snapshot ID plus attempt and trigger in a strict,
  at-most-4-KiB version-1 receipt at the exact
  `<shutdown-generation>.json` key. Explicit stop publishes it before destroy
  from the SDK command response. Platform shutdown makes no Worker callback;
  post-exit `onStop` schedules an exact R2 binding read, and the next
  inspect/restore/provider-loss recovery covers a lost hook with the same
  strict parse, receipt-key/catalog lineage validation, and referenced
  snapshot-object existence check. In the ordinary helper path, absence,
  malformed/stale receipt, Restic exit `3`, fatal error, interruption, failed
  completion tagging, failed receipt write, or failed existence check retains
  the prior pointer.
- [ ] Explicit backup failure retains the dirty container for retry; platform
  shutdown failure cannot retain it and remains visible. Published backup
  inventory records only revision, snapshot ID, trigger, and capture time.
  Terminal-process status comes only from a current lifecycle/provider
  observation and is null or unknown after receipt-only recovery.
- [ ] Sleep or stop followed by reuse restores the catalog's exact Restic
  snapshot or exact lost-epoch shutdown snapshot into a fresh workspace; stop
  never skips its final backup because a prior revision was durable.
- [ ] Restoring a shutdown capture after later mutation atomically increments the
  container epoch and workspace revision, materializes the selected bytes as
  the new durable revision while retaining shutdown lineage, revokes attachments,
  converts old work to provider-lost pending sync, rebases already-pending
  results as recovery-uncertain with invalidated old Git expectations, and
  rejects stale epoch/revision operations.
- [ ] Stop, restore, and remove persist an owning generation,
  phase, deadline, exact provider IDs, and pre-operation revision. Reset tests
  at every external phase prove exact cleanup or idempotent published-phase
  completion, eventual gate release, and no guessed success. Restore
  pre-publication crashes discard only the unpublished target; post-publication
  crashes preserve the new epoch and finish cleanup without rollback. The
  keepalive policy-restoration gate has equivalent reset/retry/release tests.
- [ ] Each repository is limited to `restic/v1/<sandbox-id>/`; the gateway uses
  byte-exact KDF contract `1`, verifies the non-secret master-key ID, and gives
  Restic maximum-seven-day temporary `object-read-write` R2 credentials for
  only that prefix through Cloudflare's local-signing flow. It installs the
  password and current credential in root-owned `/run/libresbx` files before
  admission.
- [ ] The Coordinator rotates the active container's credential 48 hours
  before expiry by addressing the exact Sandbox SDK instance and passing a
  bounded bundle through `exec(..., { stdin })` to a fixed image-owned
  installer. The installer rechecks the expected epoch, fsyncs a mode-0600
  sibling temporary file, and atomically renames it. Stopped sandboxes are not
  awakened; restore installs fresh files. Failure preserves the old complete
  file, advances fairly, and retries visibly. A same-epoch atomic rename may
  finish during shutdown under an exact PID/start/executable/epoch exclusion
  because old and new complete files authorize the same prefix. Admission
  closure prevents a later installer from starting. Installer identity mismatch blocks
  Restic, and a replacement epoch cannot receive the stale rotation.
- [ ] The sandbox may see its derived password and temporary R2 credential, but
  may also persist or exfiltrate them, and may delete or forge its receipt to
  select any existing snapshot object in its own repository, including an
  incomplete or old-lineage object. The Worker cannot authenticate encrypted
  completion tags after exit; inventory/docs therefore call the catalog
  pointer guest-owned persistence, never a protected or integrity-verified
  checkpoint. Deterministic tests prove receipt forgery cannot select a sibling
  prefix. LibreSBX/gateway code never writes derived values into the workspace,
  catalog, logs, diagnostics, or dry-run; neither the credential nor receipt
  can authorize another prefix or reveal the gateway master key.
- [ ] Master-key format/entropy, exact key-ID verification, sandbox-ID grammar,
  prefix mapping, HKDF salt/info/output encoding, and the design test vector
  are contract-tested with sibling-prefix and derivation-collision cases.
- [ ] Retention explicitly preserves the catalog-selected snapshot ID and
  forgets every other snapshot, even if an unreferenced snapshot has a later
  timestamp. Explicit stop runs `prune --max-unused unlimited` after successful
  publication and before destroy. Post-exit platform publication defers
  catalog-ID-targeted forget/prune to the next restore or explicit stop.
  Failed maintenance retries there, and no age-based lifecycle deletion applies
  to a live Restic prefix.
- [ ] Stop/remove reconcile first and revoke attachment input. Stop always
  applies the bounded terminate-all and backup sequence; `--force` may discard
  pending results but cannot skip Restic. A failed explicit backup retains the
  dirty container and never claims durability; remove
  immediately sweeps only that sandbox's Restic and receipt prefixes and stays
  visibly `deleting` through maximum credential expiry plus a one-hour guard,
  aborts incomplete multipart uploads under the Restic prefix, and requires a
  later empty Restic-prefix confirmation before deleting the tombstone.
- [ ] The Coordinator's one alarm slot preserves/schedules the minimum
  lifecycle-recovery, credential-refresh, or tombstone deadline through three indexed
  `LIMIT 1` queries. Due lifecycle recovery advances or clears one gate job
  first; otherwise a persisted turn bit alternates refresh versus deletion.
  Every refresh attempt advances its deadline, and each ordinary invocation
  services at most one refresh or 16 due tombstones
  plus bounded Restic-object/receipt-object/upload pages. Stale-handler,
  multi-sandbox, hung-job, and tombstone tests prove recovery priority and
  ordinary-work starvation freedom.
- [ ] Wrangler pins `limits.subrequests` to `50000`; the alarm's worst-case
  16,080 R2 subrequests remains below it, and manifest/preflight/static tests
  fail if either the limit or batch arithmetic drifts.
- [ ] Credential-rotation alarms begin 48 hours before expiry, retry with
  bounded backoff, never leave a partial runtime file, and preserve the
  earliest lifecycle/deletion deadline. Deletion alarms keep
  the nine-minute heartbeat, 15-second R2 timeout, eight-minute start cutoff,
  and success-only Restic/receipt/upload cursors.
- [ ] Every shared-contract entry point reconciles gateway records against
  Cloudflare first: live stays writer-active, finished detachable work becomes
  pending-sync, unknown remains uncertain/force-only, deadline alone never
  clears state, and explicit/platform shutdown—not final-writer exit—owns the
  checkpoint.
- [ ] Wrangler's configured instance type is the only class authority;
  gateway preflight/inventory report the derived value; CPU/memory inputs fail
  before network activity.
- [ ] `--no-net` denies general public guest egress before untrusted execution.
  The exact R2 endpoint remains allowed for the container lifetime so platform
  shutdown never depends on a late policy transition. Restore applies the same
  policy before first workload.
- [ ] Tracked live sessions and unsupported OS-detached processes are
  documented as potentially sharing only the exact-R2/own-prefix route; they
  gain no sibling-prefix, host, gateway-secret, or general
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
| 4 | engineer | 5 — shutdown/Restic orchestration (+2), revision/credential state (+2), reproducible performance matrix (+1) | engineer-complex / high | Add the signal-driven final-backup helper, pushed credential rotation, one-current-snapshot restore/retention, benchmark, and repeatable removal. |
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
   SDK-required `ContainerProxy` export, and the exact gateway/R2/master-key
   secrets plus account/bucket variables required by Restic.
2. Add HTTPS/WSS Bearer authentication, body/frame bounds, redaction, exact
   protocol/capability manifest, and typed errors.
3. Add sandbox identity/catalog records, revision preconditions, fixed-class
   reporting, a crash-safe session map with idempotency/admission, preallocated
   provider IDs, bounded active attachment IDs, narrow ended-pending-sync
   results,
   container epoch, the exact 50,000 subrequest deployment limit, capture
   trigger/time, credential expiry/refresh deadline, persistence-job
   generation, immutable epoch shutdown generation, persisted alarm-turn bit,
   and an optional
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
  Restic snapshot/shutdown trigger/time, container epoch,
  immutable epoch shutdown generation, workspace/durable
  revisions with dirty derived only from their inequality, KDF contract
  version, credential expiry/refresh deadline, one optional persistence job carrying
  its generation, bounded
  live/uncertain/narrow ended-pending-sync session records with bounded active
  attachment IDs, and an optional admission-closing lifecycle gate; tests reject host-authoritative
  liveness, general completed-session history, journal, candidate snapshot,
  derived credential state, or general queue.
- [ ] Session inventory includes the provider-neutral bounded `command`,
  liveness, `attached`, exit, uncertainty, and pending-sync fields; attachment
  attachment IDs are redacted capabilities, never display data or host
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
   Enforce the inherited bounds; track each native provider attachment by a
   bounded ID and remove exactly the closing proxy; retain narrow
   ended-pending-sync results; route every command/PTY through an image-owned
   wrapper that refuses `/run/libresbx/shutting-down`; and expose an
   admission-closing stop mode that revokes input and prevents later launch.
3. Reconcile the gateway-side active map on later inspect/mutation by querying
   each recorded Cloudflare process, never by host state, deadline, or workload
   replay. Run this bounded pass before every shared-contract entry point.
   Record `starting`,
   one-winner keepalive `preparing`, then `launching`; use custom SDK
   session/process IDs to adopt an exact launched process, leave an absent
   `launching` entry uncertain/force-only, and never replay it. A PTY becomes
   active only after its ready event. Serialize user-policy restoration behind
   a short lifecycle gate that blocks preparation and launch until the
   provider restore call completes.
4. Add fake SDK/process/session/clock tests for parallel execs and PTYs,
   detach/list/reattach, two simultaneous clients, shared input/output/resize,
   final-client attachment state, fresh-host
   inventory, exact inherited bounds, every reconciliation entry point,
   ended-pending-sync, keepalive transitions, both admission/start crash
   windows, policy-restoration-gate reset/retry/release, idempotent retry,
   unknown, disconnect, descendant, force-all, and hostile stream cases.

**Acceptance Criteria:**

- [ ] Raw terminal bytes are never interpreted as control; enhanced image/file
  paste is absent but ordinary/native/bracketed paste bytes pass through.
- [ ] Concurrent sessions are admitted while no admission-closing lifecycle
  gate is held. Each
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
- [ ] Two simultaneous attaches both connect to one provider PTY and share
  input, output, and the most recent resize. Closing either proxy removes only
  that attachment, `attached` remains true until the final close, and attach
  never allocates a session or dirties the workspace.
- [ ] Attachment admission atomically enforces 32 open attachments per session
  and 256 per sandbox. Duplicate live tokens return the same reservation,
  closed-token reuse returns `attachment-token-closed`, either overflow returns
  `attachment-capacity` without a provider call, failed provider open closes
  only its reservation, and close immediately restores both capacity counts.
  Deterministic tests cover every boundary and prove a failed second attach
  leaves the first client's input, output, resize, and attached state intact.
- [ ] Every shared entry point reconciles before deciding. Live/unknown remain
  active or force-only; finished detachable work becomes
  `ended-pending-sync`; eligible sync clears it and unavailable host context
  keeps it visible. Ending the last writer does not itself scan the workspace;
  explicit or platform shutdown owns checkpointing.
- [ ] Starting/preparing versus stop-gate race tests prove gate ownership
  blocks admission and launch CAS, revokes attachment input, and prevents
  provider launch or revision advance after shutdown begins.
- [ ] Keepalive enable/restore ordering, preparing-crash cleanup,
  live/unknown/pending retention, post-work second reconciliation, and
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
- [ ] Stop readiness never requires sessions or descendants to finish. It
  closes admission, revokes attachment input, and exposes the canonical
  process-group state needed by Group 4's bounded termination-and-backup
  sequence without claiming persistence is already available.
- [ ] `--no-net` is active before untrusted execution with only the exact R2
  endpoint permanently excepted for shutdown persistence; command/PTY/file bounds,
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
   Install the derived password and credential environment in root-owned
   `/run/libresbx` files before admission, together with one immutable random
   shutdown generation for the new container epoch. Export `ContainerProxy`
   and mount only `prefix: "/receipts/v1/<sandbox-id>/<container-epoch>/"` from
   `BACKUP_BUCKET` at `/run/libresbx/receipts/`.
2. Extend the pinned Sandbox image with a signal-forwarded `CMD` supervisor,
   shutdown marker, command/PTY wrapper, and one image-owned shutdown helper.
   Before admission, bind the persistent supervisor's exact PID, start time,
   and immutable executable. Exclude it from explicit/platform writer scans
   only while all three values match. Permit at most one already-running
   same-epoch credential installer to finish its atomic rename under the same
   exact identity checks; admission closure prevents another from starting.
   Serialize explicit/platform races with a runtime lock carrying epoch/
   shutdown-generation/local-attempt/trigger/Restic PID so a late signal cannot
   kill an existing final backup.
   Implement explicit stop and platform `SIGTERM` through the same five-second
   TERM/force sequence and a bounded writer-quiescence observation. Start
   Restic only after quiescence is verified; otherwise retain the prior durable
   revision and report pending. Apply a 13-minute hard Restic deadline on the
   platform path, returned snapshot-ID parsing, epoch/shutdown-generation/local-attempt
   tags, ordinary-helper post-exit-0 completion tagging and CAS publication,
   and one strict at-most-4-KiB version-1 receipt written to the
   exact mounted shutdown-generation key. Recover platform results by exact R2
   binding read after `onStop` or a lost hook, strict parse/lineage validation,
   and raw existence check of the referenced snapshot object. Restore the exact
   snapshot into a fresh workspace
   with atomic epoch/revision/session-lineage transition, explicit-stop
   pre-destroy forget/prune, and deferred platform maintenance at the next
   restore or explicit stop.
   Define the quiescence universe as every PID/start-time identity in the
   container namespace except PID 1, the exact supervisor, the owning
   shutdown-helper process tree, and the exact already-running same-epoch
   installer, with attachment/control proxies outside the namespace and
   restore unable to overlap. Scan at most 4,096 identities
   twice 100 ms apart; any unreadable identity/ancestry, overflow, new process,
   live process, or unknown provider result blocks Restic publication.
3. Use the Coordinator's existing earliest-deadline alarm to rotate active
   keepalive-container credentials 48 hours before expiry without waking
   stopped sandboxes. Execute one fixed image-owned installer through the exact
   SDK instance and send the bounded credential bundle through stdin; the
   installer validates epoch, fsyncs a mode-0600 sibling temporary file, and
   atomically renames it, preserving the prior complete file on failure,
   retrying visibly with bounded backoff, and installing fresh values during
   restore. No secret appears in command text, argv, environment, output, or
   catalog state. Represent every admission-closing gate as a
   persisted owning-generation lifecycle job with operation kind, phase,
   deadline, exact provider IDs, pre-operation revision, and alarm
   continuation. Recover resets by exact cleanup or idempotent completion from
   the last published phase; never infer success from an absent process.
   Make lifecycle recovery an indexed third deadline source with priority over
   ordinary work; schedule the minimum across lifecycle recovery, credential
   refresh, and deletion. Persist an alternating turn for refresh versus
   deletion when no recovery is due. Implement stop-always-backs-up,
   `stop --force` optional result discard but mandatory checkpoint (retaining the
   container and previous durable snapshot if checkpoint fails), and immediate
   bounded prefix deletion for remove. Retain one minimal `deleting`
   tombstone through the seven-day credential-expiry boundary plus one-hour
   guard. The same single alarm schedules bounded
   tombstone/Restic-object/receipt-object/multipart pages through the pinned S3
   client, exact-Restic-prefix multipart abort, later zero-object/zero-upload
   confirmation,
   explicit failure rescheduling, and a pre-I/O continuation heartbeat with
   request/elapsed-time cutoffs below the provider alarm wall time.
4. Add deterministic fake R2/Restic/SDK/clock tests across initialization,
   derivation/test-vector/key-ID checks, identifier collision, cross-prefix
   denial, runtime-file installation, credential rotation, shutdown marker,
   five-second TERM/force ordering, immediate-exit backup, stuck-session
   non-publication and prior-revision retention,
   platform 13-minute deadline headroom, exit-3 incomplete snapshots,
   completion-tag failure, receipt write failure, malformed/stale/missing
   receipt, missing referenced snapshot object, accepted guest-forged receipt
   selection of existing incomplete/old-lineage own-prefix objects with
   guest-owned labeling, cross-prefix forgery denial, explicit versus platform
   publication, successful/lost-`onStop` exact-receipt recovery, fair
   multi-sandbox/tombstone selection, snapshot/CAS,
   shutdown-lineage restore including a post-capture finished
   pending-sync session whose commit is absent, response loss, retention
   failure, guest tampering, reset at every gated external-call phase, restore
   crashes immediately before and after catalog publication, mixed
   lifecycle/credential/deletion deadlines, stale-handler/later-deadline alarm
   replacement,
   Restic/receipt object and multi-page multipart pagination, abort
   failure/restart, upload
   completion at the expiry boundary, sibling isolation, guard timing, and
   failure/restart.
5. Add a reproducible benchmark harness for identical Restic and SDK SquashFS
   workloads at 1, 10, 100, and 1,000 mutations; record cold backup/restore
   wall time, transferred bytes, repository/object size, and forget/prune time.
   Run its local mode here; Group 7 supplies and records the real-R2 run.

**Acceptance Criteria:**

- [ ] Explicit and platform shutdown use the checksum-pinned image-owned
  `restic backup --force` helper. Stop closes admission and revokes input;
  both paths send guest processes `SIGTERM`, wait at most five seconds,
  force-signal survivors, and start backup only after bounded reconciliation
  verifies writer quiescence. Otherwise the prior durable revision remains
  current and the final save is reported pending.
- [ ] Quiescence tests cover ordinary children, daemonized/reparented guest
  processes, untracked processes, PID reuse, changing process sets, unreadable
  stat/ancestry, the 4,096-entry overflow, exact helper-tree, supervisor, and
  same-epoch-installer exclusions, and every provider `unknown` outcome.
  Supervisor or installer PID/start/executable/epoch substitution blocks
  Restic. No in-scope or unobservable writer permits Restic to start.
- [ ] The image retains `/sandbox` as entrypoint; its `CMD` supervisor receives
  forwarded platform `SIGTERM`, writes the shutdown marker, and keeps the
  container alive for backup. The platform path gives Restic a 13-minute hard
  deadline so publication and exit retain headroom before the documented
  15-minute `SIGKILL`. Command/PTY wrappers reject after the marker. Final
  image tests exercise both explicit and platform shutdown and prove the exact
  persistent supervisor identity is the only supervisor exclusion.
- [ ] Under `--no-net`, general egress is denied while exact R2 egress remains
  available for the container lifetime. Tracked guests may share that route
  and their own prefix authority but cannot reach siblings.
- [ ] Before admission, the official production R2 binding mount uses only
  `prefix: "/receipts/v1/<sandbox-id>/<container-epoch>/"` at
  `/run/libresbx/receipts/`, exports `ContainerProxy`, and fails closed if
  absent. It adds no public route or broader Restic S3 credential.
- [ ] In the ordinary image-helper flow, a backup snapshot becomes eligible
  only after exit 0, successful `libresbx-complete-v1` tagging, returned-ID
  parsing, and epoch/shutdown-generation CAS; explicit stop also checks its
  lifecycle-job owner. Its tags record the monotonic local attempt and
  trigger. The helper then writes/fsyncs the resulting ID and
  bounded metadata in the strict version-1 receipt at the exact shutdown-
  generation key. Explicit publication uses the gate-captured workspace
  revision; platform publication conservatively uses the catalog revision
  recorded at provider loss. After successful or lost `onStop`, recovery
  performs one exact R2 binding read, strict receipt-key/catalog lineage check,
  and raw existence check of the referenced snapshot object. Ordinary exit
  `3`, failed completion tagging, failed receipt write, malformed/stale
  receipt, or existence-check failure retains the prior catalog snapshot and
  never triggers workload replay.
- [ ] The current catalog or exact lost-epoch shutdown snapshot restores into a
  fresh workspace; `stop` always runs Restic. `stop --force`
  may discard pending results but still attempts Restic; failure leaves the
  container available for retry, retains the previous snapshot, and never
  claims the latest state is durable.
- [ ] Restore atomically increments container epoch and workspace revision,
  sets durable revision to the newly materialized revision, retains original
  shutdown trigger/time/revision, revokes attachments, converts old-epoch
  live/unknown sessions to provider-lost pending sync, rebases old pending-sync
  sessions as recovery-uncertain without claiming their post-capture refs, and
  rejects stale CAS, attach, or sync.
- [ ] Restore writes only to an unpublished, non-admitting target and persists
  its verified target identity before catalog publication. A pre-publication
  crash destroys that exact target and leaves the old epoch current; a
  post-publication crash preserves the new epoch and idempotently completes
  old-target cleanup. Shutdown backup, stop, and remove have equivalent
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
- [ ] `RESTIC_PASSWORD_FILE=/run/libresbx/restic-password`,
  `/run/libresbx/restic.env`, and the immutable epoch shutdown generation make
  shutdown backup independent of a late Worker fetch. The Coordinator rotates
  the credential 48 hours before expiry by addressing the exact SDK instance
  and sending a bounded bundle on stdin to the fixed image-owned installer.
  The installer rechecks epoch, fsyncs a mode-0600 sibling temporary file, and
  atomically renames it; rotation never wakes a stopped sandbox, and restore
  installs fresh files before admission. A same-epoch installer already in
  flight may complete during shutdown under its exact identity exclusion;
  admission closure prevents another installer, and an identity/epoch mismatch
  blocks Restic.
- [ ] Guest visibility or modification of its own repository is accepted and
  documented, including possible persistence/exfiltration, receipt deletion or
  forgery selecting any existing own-repository snapshot object—including an
  incomplete or old-lineage object—and recreation after `rm` until credential
  expiry. The Worker cannot authenticate the encrypted completion tag after
  exit, so inventory/docs never characterize the selected pointer as protected
  or integrity-verified. Tests prove this accepted forgery cannot cross
  sandbox prefixes. LibreSBX/gateway code never writes derived/temporary values
  to workspace, catalog, logs, diagnostics, dry-run, or exceptions.
- [ ] Retention passes the catalog-selected snapshot ID explicitly, forgets
  every other snapshot even when an unreferenced snapshot has a later
  timestamp. Explicit-stop publication runs `prune --max-unused unlimited`
  before destroy; platform publication defers that exact-ID maintenance to the
  next restore or explicit stop. Interrupted/stale locks and failed maintenance
  retry only under catalog serialization. No age-based lifecycle rule targets
  the live `restic/` prefix.
- [ ] Remove immediately sweeps without touching sibling prefixes, records
  credential expiry and `confirm_after = expiry + 1 hour`, stays `deleting`,
  processes at most one 1,000-object receipt page, uses the pinned S3 client
  with Worker parent credentials to process at most one 1,000-upload page plus
  one 1,000-object Restic page per invocation, and only a later
  zero-receipt-object/zero-Restic-object/zero-upload confirmation may delete the
  tombstone.
  A deliberate external
  expiry-boundary write remains an accepted guest-owned limitation.
- [ ] A later lifecycle, credential-refresh, or tombstone deadline never replaces an
  earlier alarm. Three indexed `LIMIT 1` queries select each source; due
  lifecycle recovery runs first and advances or clears one gate job, then a
  persisted turn bit alternates refresh versus deletion when both are due.
  Every attempted refresh deadline advances, and each ordinary invocation
  services at most one refresh or 16 due tombstones with bounded pages. Tests prove a
  stale handler cannot displace gate recovery and no sandbox or ordinary class
  starves.
- [ ] `wrangler.jsonc` configures exactly 50,000 subrequests; the bounded
  16-tombstone/1,000-upload arithmetic proves at most 16,080 R2 subrequests per
  invocation after both object-prefix pages and has deployment-manifest,
  preflight, and drift tests.
- [ ] Fake-clock/restart tests prove credential refresh begins 48 hours before
  expiry, preserves the prior complete file on interruption, rejects stale
  epochs, retries visibly, and cannot starve lifecycle or deletion work. Every
  admission-closing lifecycle operation is recovered from its persisted phase
  and owning generation without guessing external success or indefinitely
  retaining its gate.
  Deletion retains its nine-minute heartbeat, 15-second request timeout,
  eight-minute cutoff, and success-only Restic/receipt/upload cursor
  advancement.
- [ ] Local benchmark artifacts cover the stated mutation counts and metrics
  for both formats; the same harness has a strict secret-gated real-R2 mode
  consumed by Group 7. The fixed v1 policy is
  `prune --max-unused unlimited`; results are informational.
- [ ] Capability/preflight validates matching
  `CLOUDFLARE_ACCOUNT_ID`/`BACKUP_BUCKET_NAME`/`BACKUP_BUCKET`, exact
  `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` and
  `LIBRESBX_RESTIC_MASTER_KEY` secret,
  `LIBRESBX_RESTIC_MASTER_KEY_ID` variable, local temporary-credential
  signing, runtime-file atomic replacement, shutdown-supervisor capability,
  `ContainerProxy`/exact-prefix receipt-mount capability, and Restic
  version/repository format.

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
docker build --pull=false -t libresbx-cloudflare-check cloudflare-gateway
docker run --rm --entrypoint /bin/sh libresbx-cloudflare-check -n \
  /usr/local/libexec/libresbx-shutdown
docker run --rm libresbx-cloudflare-check \
  /usr/local/libexec/libresbx-image-smoke
find cloudflare-gateway/image -type f -name '*.sh' -exec sh -n {} +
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
   runtime password/credential files, 48-hour-early active-container rotation,
   shutdown supervisor/signal behavior,
   configure, diagnose, dry-run, first lifecycle, visible post-`rm` tombstone
   and expiry/multipart-abort/one-hour-guard/final-sweep timing, accepted
   expiry-boundary limitation, upgrade, and decommission; explain that release
   work later supplies a matching tag.
2. Complete README, man/help, package description, support/error/output
   reference, guest-owned-persistence/retention/prune/master-key-loss/
   reflection/cost explanation, document shutdown-first persistence,
   five-second process grace, abrupt no-signal loss, credential rotation,
   verified writer quiescence, pending non-publication, and clarify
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
  explicit stop and an actual platform `SIGTERM` while a TUI remains open,
  five-second TERM/force ordering, no publication while that session remains
  live or unknown, prior-durable-revision retention, then successful backup
  and Restic-on-R2 restore after verified writer quiescence,
  exact post-exit receipt publication including a deliberately lost `onStop`,
  offline exact-R2 exception, credential rotation, optional secret
  non-disclosure, immediate remove sweep plus post-expiry final empty proof,
  and no fallback.
- [ ] The real provider run opens two simultaneous native PTY clients on one
  session and proves shared input/output, latest resize, one-client-close
  preservation, final-client attached-state clearing, per-session capacity
  rejection at 33, and sandbox capacity rejection at 257 without disturbing
  admitted clients or advancing the workspace revision.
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
  acquisition or report operational success in the ordinary helper flow.
- [ ] Receipt-forgery tests show that an untrusted guest can select an existing
  incomplete or old-lineage object only inside its own Restic prefix; inspect
  and documentation consistently identify every selected pointer as
  guest-owned persistence rather than integrity-verified recovery.
- [ ] Restic current-snapshot retention, stale-lock/forget/prune retry,
  explicit/platform shutdown backup during an open TUI, five-second
  termination grace, verified quiescence and pending labeling, cross-prefix
  denial, 48-hour-early credential rotation, stop-always-backs-up, immediate
  sweep plus visible expiry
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
| Interrupted shutdown Restic work, concurrent file mutation, guest tampering, receipt tampering, or prefix deletion retains data or makes the guest-owned repository unrestorable. | High | Close admission, give processes a bounded grace, require verified writer quiescence before Restic publication, retain the prior durable revision while non-quiescent, make the ordinary helper tag/write only after exit 0, validate receipt-key/catalog lineage and referenced object existence after lost `onStop`, label the pointer guest-owned because a guest can forge selection within its own prefix, and retain bounded deletion tombstones through confirmation. |
| Losing or replacing `LIBRESBX_RESTIC_MASTER_KEY` makes existing repositories unrecoverable. | High | Store it as a Worker secret, verify its non-secret domain-separated ID before mutation, require a secure operator backup and preservation during upgrade, and defer rotation until a rekey design is explicitly approved. |
| A substituted Restic binary compromises workspace data and repository credentials. | High | Commit the architecture-specific official-release digest, verify it during image build, forbid runtime download/self-update, and report the exact version/digest in authenticated preflight. |
| API interception drifts or an allowed upstream reflects the secret. | High | Pin exact hosts/ports/headers, strip guest auth, validate redirects/active identity, keep secrets only in Worker storage, and document the accepted reflection limit. |
| Restic cold restore or prune degrades after many R2 backups relative to SquashFS. | Medium | Run and publish the identical informational 1/10/100/1,000-mutation local and real-R2 matrix. V1 keeps `--max-unused unlimited`; evidence for a different architecture returns to design. |
| Tracked live or unsupported OS-detached processes share the `--no-net` exact-R2 route. | Medium | Allow only the exact R2 endpoint, scope credentials to the same guest-owned prefix, and document that this is not process-exclusive egress but does not expand the guest's persistence authority. |
| A long-lived TUI is active when stop or platform shutdown begins. | High | Send `SIGTERM`, wait at most five seconds, force-signal survivors, and publish only after two bounded scans prove the exact container PID/start-time universe empty after explicit helper exclusions. Any live or unobservable identity retains the prior durable revision and reports pending. |
| Cloudflare provides no usable shutdown signal before abrupt loss. | High | Real-test the image handler, keep local credentials current, and explicitly document reversion to the previous orderly-shutdown snapshot when no handler can run. |
| Restoring a shutdown capture accepts stale revisions or sessions. | High | Tag and CAS by container epoch/shutdown-generation, increment epoch/revision atomically, materialize the restored bytes as durable, revoke attachments, convert old work to provider-lost pending sync, and reject stale epochs. |
| A Coordinator reset during restore, stop, or remove strands admission or exposes a partial restore. | High | Persist lifecycle owner/phase/deadline/provider IDs, continue through the single alarm, clean unpublished targets, and idempotently finish published transitions before releasing the gate. |
| A prefix credential expires before shutdown backup. | High | Install maximum-TTL files before admission, rotate active containers 48 hours early with epoch-checked atomic replacement, retry visibly, and install fresh files on restore. |
| Remote transfer and Cloudflare/R2/Workers/egress/keepalive incur latency and cost. | Medium | Keep local default, expose deployed class/persistence, stream one artifact with progress, document costs, and omit pools/caches. |
| Live host semantics cannot be equivalent remotely. | Medium | Restrict v1 to isolated Git and reject every unsupported directive before network activity with an exact alternative. |

---

## Review Results

### Current exact-content review status - 2026-08-04

- **Verdict:** REVIEW REQUIRED
- **Reason:** Native shared attachment and verified writer quiescence amend the
  reviewed design and plan content.
- **Boundary:** Earlier SHIP entries below document superseded revisions and do
  not approve this content. Fresh independent design and plan reviews must
  record the exact content digests before execution is approved.
- **Stamp handling:** Every approval or SHIP stamp below is superseded for the
  current design and wish content. It remains historical evidence only.

### Final shutdown-first plan review — 2026-07-29T10:06:09Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `b64b5034b8b4f18300addef80d12cca695966c3d8b88dc3ccc87767253a144cf`
- **Governing DESIGN raw SHA-256:**
  `e7e701353eceac7634b349781c2f2d163701aeef563e8ceb716176ddad63073f`
- **Governing DESIGN reviewed-content SHA-256:**
  `0a7913f6bb546c7af4c29cbe6265f9c19dc2dcff661d4b0d2fa0189e9bd8dce4`
- **Governing design evidence:** SHIP by
  `/root/cloudflare_design_review` at `2026-07-29T10:01:47.000Z`
- **Reviewer:** `/root/cloudflare_design_review`
- **Evidence:** No severity gaps. The seven groups retain concrete ownership,
  acceptance, validation, and an acyclic dependency graph. Group 3 stops at
  admission/process readiness; Group 4 owns termination and Restic. Ordinary
  helper failures retain the prior pointer, while guest-forged own-prefix
  selection is explicitly guest-owned rather than integrity-verified.

### Final shutdown-first questioner review — 2026-07-29T10:04:47Z

- **Verdict:** SHIP (CLEAR)
- **Reviewed WISH SHA-256:**
  `b64b5034b8b4f18300addef80d12cca695966c3d8b88dc3ccc87767253a144cf`
- **Governing DESIGN raw SHA-256:**
  `e7e701353eceac7634b349781c2f2d163701aeef563e8ceb716176ddad63073f`
- **Governing DESIGN reviewed-content SHA-256:**
  `0a7913f6bb546c7af4c29cbe6265f9c19dc2dcff661d4b0d2fa0189e9bd8dce4`
- **Reviewer:** `/root/cloudflare_questioner_lens`
- **Evidence:** No severity gaps or remaining skeptical questions. The review
  confirmed exact-prefix receipt isolation, honest guest-owned persistence
  semantics, concurrent-session canonicality, one-owner shutdown, credential
  rotation, cleanup bounds, and the corrected Group 3-to-4 dependency.

### Resolved shutdown-first correction — 2026-07-29

The live-checkpoint approval is superseded. V1 now backs up on every explicit
stop and Cloudflare-delivered platform `SIGTERM`: admission closes, processes
receive a five-second grace, survivors are force-signalled, and Restic starts
only after bounded reconciliation verifies writer quiescence. Non-quiescence
retains the prior durable revision and remains pending. Mandatory five-minute
scans are removed. The Restic password and maximum-TTL prefix credential live
in runtime files; the Coordinator rotates the active container's credential 48
hours before expiry and installs fresh values on restore. The older reviews
below do not approve this amendment; fresh exact-content reviews are required.

### Superseded final live-checkpoint plan review — 2026-07-29T07:46:02Z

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

### Superseded final live-checkpoint questioner advisory — 2026-07-29T07:50:24Z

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

### Superseded live-checkpoint correction — 2026-07-29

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
  16,080-request ceiling, and alarm heartbeat/restart; Group 7 owns the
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
cloudflare-gateway/image/libresbx-command
cloudflare-gateway/image/libresbx-install-restic-runtime
cloudflare-gateway/image/libresbx-shutdown
cloudflare-gateway/image/libresbx-supervisor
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
