# Wish: Cloudflare remote sandbox provider

| Field | Value |
|-------|-------|
| **Status** | FIX-FIRST |
| **Slug** | `cloudflare-sandbox-backend` |
| **Date** | 2026-07-28 |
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
current R2 backup preserves each remote workspace across container sleep.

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
- Maintain a single-tenant remote catalog with one current R2 backup,
  deployment-configured backup TTL, revision preconditions, and one active
  workload lease per sandbox.
- Support isolated Git import/return without a public remote, bounded RPC
  streaming, noninteractive execution, raw PTY WebSockets, copy, sync,
  stop/restore, repeatable remove, keepalive/autostop, and `--no-net`.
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
- Multi-tenancy, warm pools, snapshot history, operation journals, automatic
  workload replay, recovery/cleanup daemons, or a hosted service.
- A compatibility alias or package version bump.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `local` remains default; Cloudflare is selected explicitly or through existing host-owned config precedence. | Existing users remain unchanged and execution location stays an explicit trust/cost choice. |
| 2 | One application service owns lifecycle policy; only the local adapter understands `msb`. | A deep boundary supports two concrete providers without making Cloudflare emulate Microsandbox argv or leaking CLI policy into adapters. |
| 3 | Use a user-deployed, single-tenant gateway on the official Sandbox SDK. | The SDK supplies runtime primitives; the gateway adds only authoritative LibreSBX metadata, auth, persistence ownership, and admission. |
| 4 | The gateway is authoritative for remote inventory, active workload, current backup, and fixed compute class. | A host shadow database would drift and prevent another configured host from managing the same deployment. |
| 5 | Wrangler `containers[].instance_type` is the sole compute-class source of truth. | Cloudflare resources are deployment configuration, not a per-sandbox option; any compiled/protocol manifest value is derived from and contract-tested against Wrangler, never an independent environment label. |
| 6 | One current SDK R2 backup uses required deployment TTL; the dedicated bucket lifecycle exceeds that TTL. | Sandbox files disappear after sleep, while SDK TTL alone does not delete objects; lifecycle bounds orphan retention without backup history. |
| 7 | Revision preconditions, CAS publication, one active-workload lease, and no automatic workload replay handle concurrency and uncertainty. | This preserves durable truth and surviving PTYs without an operation journal or recovery service. |
| 8 | Stop snapshots and destroys; remove deletes the container and current backup before removing the catalog record. | These mappings preserve ordinary lifecycle; partial deletion remains visibly `deleting` and repeated `rm` is sufficient recovery. |
| 9 | Use one bounded tar/Git RPC stream and existing trusted-host Git validation. | RPC supports large streaming, so a chunk protocol, public remote, or new artifact format is unnecessary. |
| 10 | Built-in-agent API-key interception is implemented; configuring either named Worker secret remains optional. | This keeps secrets outside guest/durable catalog state while making the supported capability complete; OAuth and dynamic credentials remain separate work. |
| 11 | Unsupported options fail before DNS or gateway activity and Cloudflare never falls back to local. | Silent degradation would violate user intent and obscure the actual isolation/cost boundary. |
| 12 | Deploy `cloudflare-gateway/` from a source checkout at an exact recorded LibreSBX commit; release work later maps it to a matching tag. Do not claim it is bundled in the Python wheel. | This wish cannot create a release tag or version; the wheel contains the Python client while the gateway has its own pinned build/deployment lifecycle. |
| 13 | Public Wrangler bindings are `SANDBOX`, `COORDINATOR`/`Coordinator` with an explicit migration, and `BACKUP_BUCKET`; variables are `CLOUDFLARE_ACCOUNT_ID`, `BACKUP_BUCKET_NAME`, and `LIBRESBX_BACKUP_TTL_SECONDS`; secrets are `LIBRESBX_GATEWAY_API_KEY`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, and optional `LIBRESBX_OPENAI_API_KEY`/`LIBRESBX_ANTHROPIC_API_KEY`. | Stable names make setup, upgrades, capability preflight, tests, and support deterministic. |

## Simplicity Case

- **Simplest complete design:** One application boundary, the existing local
  runtime as an adapter, one Cloudflare adapter, and a thin SDK gateway with a
  catalog, current-backup pointer, and active-workload lease.
- **Added machinery:** The gateway is required because the stock bridge lacks
  authoritative LibreSBX inventory and persistence ownership; R2 is required
  because container files are ephemeral after sleep; the active lease is
  required because a PTY can survive client disconnect.
- **Deferred until measured:** Multiple classes, OAuth, advanced networking,
  paste, tunnels, warm pools, history, multi-tenancy, and retries require a
  concrete follow-up need or measured limitation.
- **Complexity removed:** No raw Containers controller, local shadow registry,
  scheduler, dynamic credential database, chunk protocol, operation journal,
  replay engine, background reconciliation, cleanup queue, or fallback path.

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
- [ ] `ls`, reuse, `--new`, `exec`, `sync`, `stop`, `rm`, and `cp` use
  provider-authoritative remote state and normalized output.
- [ ] Noninteractive streams preserve stdout/stderr and provider exit code;
  PTY sessions preserve raw bytes, resize, and input without claiming remote
  signal provenance or interpreting terminal bytes as control.
- [ ] A workspace larger than 32 MiB streams as one bounded RPC artifact;
  import preserves Git symlinks without following them and rejects traversal,
  hardlinks, special files, and configured limit violations.
- [ ] Guest Git data reaches only a private host staging file and passes the
  existing Git fsck, exact refspec, and atomic owned-ref boundary.
- [ ] Workspace mutation is durable only after revision-CAS publication of a
  new R2 backup; failure before publication retains the previous backup and an
  uncertain response never replays the workload.
- [ ] Backup starts only after the recorded foreground process and SDK-tracked
  process group are terminal; live descendants remain busy, force terminates
  the group, and detached/unmanaged background writers are unsupported under
  the SDK's completed-write consistency guarantee.
- [ ] Sleep or stop followed by reuse restores the last complete unexpired
  workspace; TTL/expiry are visible; superseded cleanup deletes the SDK's
  documented two keys and bucket lifecycle bounds abandoned objects.
- [ ] Stop/remove preserve active-workload refusal and force semantics after a
  PTY disconnect; partial remove stays visibly `deleting`, and repeated `rm`
  retries exact current-backup deletion.
- [ ] Later inspect/execute/stop/remove reconciles a surviving lease from the
  recorded provider process and starting revision: live stays busy, terminal
  completes or reports the backup boundary before clearing, unknown remains
  uncertain/force-only, and deadline alone never clears it.
- [ ] Wrangler's configured instance type is the only class authority;
  gateway preflight/inventory report the derived value; CPU/memory inputs fail
  before network activity.
- [ ] `--no-net` denies public guest egress before untrusted execution.
- [ ] Optional OpenAI/Anthropic Worker secrets never enter guest state,
  Coordinator storage, R2, logs, diagnostics, or dry-run, and reach only exact
  approved HTTPS hosts/ports/headers during a matching active workload.
- [ ] Gateway credentials never appear in config, argv, logs, diagnostics,
  dry-run, or exception text; origin/auth handling enforces HTTPS/WSS,
  same-origin authorization, certificate validation, and no redirects.
- [ ] Exact pinned toolchain, lockfile, image digest, and authenticated
  capability manifest fail incompatible deployments before upload/acquisition.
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
  archives, Git refs, revision conflicts, backup expiry/publication/deletion,
  truncation, timeouts, disconnects, concurrency, leases, and no fallback.
- [ ] With explicit endpoint/key/bucket prerequisites, an opt-in real
  Cloudflare run is recorded passing and proves command and PTY execution, transfer
  above 32 MiB, R2 restoration, Git return, offline denial, optional secret
  non-disclosure, stop/remove cleanup, and no local fallback; missing
  prerequisites block the final group instead of counting as a passing skip.
- [ ] README, man page, help, package description, deployment reference, and
  docs drift tests cover the complete provider UX without a version bump.
- [ ] Credential-free CI pins Node and the setup action, runs gateway
  install/test/typecheck/lint, and statically enforces those gates while the
  real-provider suite remains explicitly secret-gated.

## Execution Strategy

### Wave 1 (parallel prerequisites)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5 — lifecycle orchestration (+2), stateful parity (+2), multi-module extraction (+1) | engineer-complex / high | After the synchronization wish is integrated, extract the provider-neutral application boundary and unchanged local adapter. |
| 2 | engineer | 5 — gateway routing/auth orchestration (+2), durable catalog state (+2), second package/toolchain (+1) | engineer-complex / high | Establish the pinned gateway protocol, auth, minimal catalog, bindings, and fixed-class authority. |

### Wave 2 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 4 — process/PTY orchestration (+2), active-lease state (+2) | engineer-complex / high | Add SDK command, file, PTY, offline-policy, and bounded lease-reconciliation primitives. |

### Wave 3 (parallel after Group 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 4 — R2 lifecycle orchestration (+2), revision/CAS state (+2) | engineer-complex / high | Add one-current-backup durability, restore, stop, and repeatable removal. |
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
base while proving exact local compatibility.

**Deliverables:**
1. Record the exact integrated `extensible-sync-integrations` commit before
   editing and build against its `sync` coordinator and failure precedence.
2. Add normalized provider/application values and move provider selection,
   workspace/selector/reuse, admission, template, autostop, sync ordering, and
   presentation into `SandboxApplication`.
3. Adapt Microsandbox and Git transport behind the provider boundary.
4. Add architecture, characterization, CLI, dry-run, inventory, and Git
   transport parity tests.

**Acceptance Criteria:**

- [ ] Group start is blocked until the dependency is integrated; the recorded
  commit is an ancestor of the group branch and affected gates pass first.
- [ ] Provider selection occurs before Microsandbox discovery and `local`
  remains the default.
- [ ] Only the local adapter imports Microsandbox types or `msb`; application
  and Git exchange consume normalized provider operations.
- [ ] Local help, parsing, dry-run, selectors, lifecycle, synchronization,
  human inventory, provider-native JSON, terminal, and errors remain exact.
- [ ] Architecture tests reject provider-to-CLI/application reverse edges and
  concrete-provider cross-imports.

**Validation:**

```bash
PYTHONPATH=src python -m pytest -q \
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

**depends-on:** integrated `extensible-sync-integrations`

---

### Group 2: Gateway protocol, catalog, and deployment contract

**Goal:** Establish a pinned, authenticated gateway control boundary and the
minimal authoritative catalog without process or backup implementation.

**Deliverables:**
1. Pin Node `22.22.3`/bundled npm `10.9.8`, exact Wrangler/Sandbox SDK
   versions, the integrity lock, pinned base image digest,
   `SANDBOX`, `COORDINATOR`/`Coordinator` migration, `BACKUP_BUCKET` binding,
   and the exact gateway/R2 secrets plus account/bucket/TTL variables required
   by SDK backups.
2. Add HTTPS/WSS Bearer authentication, body/frame bounds, redaction, exact
   protocol/capability manifest, and typed errors.
3. Add sandbox identity/catalog records, revision preconditions, fixed-class
   reporting, and active-workload record shape behind injected SDK/R2 ports.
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
  backup/revision/expiry, and optional active workload with starting revision;
  tests reject history, journal, candidate backup, credential state, or queue.
- [ ] Capability mismatch fails before source upload or sandbox acquisition.

**Validation:**

```bash
npm --prefix cloudflare-gateway ci
npm --prefix cloudflare-gateway run test:control
npm --prefix cloudflare-gateway run typecheck
npm --prefix cloudflare-gateway run lint
```

**depends-on:** none

---

### Group 3: SDK execution, PTY, and active lease

**Goal:** Delegate bounded runtime operations to the official SDK while making
long-lived command state truthful across disconnects.

**Deliverables:**
1. Implement RPC file/command streaming, explicit sessions with default
   session disabled, raw PTY WebSockets/resize, copy, and provider exit mapping.
2. Implement active-workload claim/refusal/force, provider process-group
   tracking, provider-native `--no-net`, and timeout/disconnect behavior.
3. Reconcile stale leases on later inspect/mutation by querying the recorded
   process and starting revision, never by deadline or workload replay.
4. Add fake SDK/process/session/clock tests for live, terminal, unknown,
   disconnect, descendant, force, and hostile stream cases.

**Acceptance Criteria:**

- [ ] Raw terminal bytes are never interpreted as control; enhanced image/file
  paste is absent but ordinary/native/bracketed paste bytes pass through.
- [ ] Live process remains busy; terminal process advances to its pending
  durability boundary before lease clear; unknown is uncertain/force-only; a
  deadline alone never clears the lease.
- [ ] Backup readiness requires the recorded process group to be terminal.
  Live descendants remain busy and force kills the group; unmanaged/detached
  writers are explicitly unsupported.
- [ ] `--no-net` is active before untrusted execution; command/PTY/file bounds,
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

### Group 4: R2 durability and lifecycle deletion

**Goal:** Preserve one current workspace across sleep and make stop/remove
durability truthful without history or a recovery subsystem.

**Deliverables:**
1. Implement configured positive TTL, backup create/restore, revision-CAS
   publication, prior-backup retention, and expiry reporting.
2. Delete superseded documented keys and rely on a verified longer bucket
   lifecycle to bound pre-publication/cleanup orphans.
3. Implement stop snapshot/destroy and remove container/current-backup/catalog,
   retaining minimal `deleting` state for repeatable partial cleanup.
4. Add fake R2/SDK/clock tests across creation, CAS, expiry, restore, response
   loss, exact-key deletion, partial remove, and lifecycle preflight.

**Acceptance Criteria:**

- [ ] Snapshot runs only after Group 3's quiescence gate and only completed
  writes receive the documented SDK consistency claim.
- [ ] New backup becomes current only after successful CAS; failure retains
  the prior backup and response loss never triggers workload replay.
- [ ] Exact cleanup covers `backups/{id}/data.sqsh` and `meta.json`; partial
  remove stays `deleting` until repeated `rm` confirms both deletions.
- [ ] Required `LIBRESBX_BACKUP_TTL_SECONDS`, expiry, scoped credentials, and
  matching `CLOUDFLARE_ACCOUNT_ID`/`BACKUP_BUCKET_NAME`/`BACKUP_BUCKET`, plus
  exact `R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY` secrets and a longer
  `backups/` lifecycle, are capability/preflight tested.

**Validation:**

```bash
npm --prefix cloudflare-gateway ci
npm --prefix cloudflare-gateway run test:backups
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
   container identity and active-lease validation; strip guest auth and
   reject/revalidate redirects.
3. Add fake outbound and pinned-agent smoke tests for correct authentication,
   absent secrets, stale/unknown lease denial, teardown, and reflection-limit
   documentation.

**Acceptance Criteria:**

- [ ] Secrets exist only in Worker secret storage and never in catalog, guest
  env/argv/files, R2, logs, diagnostics, dry-run, or exceptions; optional
  inputs are exactly `LIBRESBX_OPENAI_API_KEY` and
  `LIBRESBX_ANTHROPIC_API_KEY`.
- [ ] A pinned Codex and Claude smoke fixture each authenticates through its
  non-secret placeholder and exact outbound placement; wrong host/header,
  stale lease, redirect, and guest-supplied auth fail closed.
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
   stop/restore, remove, force, keepalive/autostop, lease reconciliation, and
   uncertain-response guidance.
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
- [ ] Large/symlink-safe import, streaming, PTY, Git return, lease
  reconciliation, R2 restore, repeatable remove, `--no-net`, and uncertain
  response guidance pass fake-gateway tests.

**Validation:**

```bash
PYTHONPATH=src python -m pytest -q \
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
   bindings/migration/variables/secrets, dedicated R2/lifecycle, `npm ci`,
   deploy, key rotation, configure, diagnose, dry-run, first lifecycle,
   upgrade, and decommission; explain that release work later supplies a
   matching tag.
2. Complete README, man/help, package description, support/error/output
   reference, trust/retention/orphan/reflection/cost explanation, and clarify
   that the Python wheel does not contain the gateway.
3. Add a `check` target that runs
   `PYTHONPATH=src python -m pytest tests/ -q -ra`, `npm ci`, gateway tests,
   typecheck, and lint; use Node `22.22.3` through
   `actions/setup-node@48b55a011bda9f5d6aeb4c2d9c7362e8dae4041e`
   (`v6.4.0`) in GitHub CI; add static CI, docs, and packaging assertions.
4. Add strict opt-in real tests with endpoint/key/bucket prerequisites,
   uniquely prefixed disposable names, bounded cleanup, and no secret storage.
5. Run all gates without changing `[project].version`.

**Acceptance Criteria:**

- [ ] A fresh operator can use the exact recorded execution commit/tree to
  deploy/upgrade the gateway bindings and migration, configure scoped
  R2/lifecycle, rotate keys, verify compatibility, and decommission charges;
  no release tag or version is created by this wish.
- [ ] The wheel exposes client/help links but does not claim to bundle
  `cloudflare-gateway/`; source-tree/package tests enforce the distinction.
- [ ] Credential-free GitHub CI and `make check` run the exact Python and
  gateway commands above under Node `22.22.3`, npm `10.9.8`, and the pinned
  setup action; static CI tests prevent drift.
- [ ] Real prerequisites are the exact endpoint, client key, and dedicated
  test bucket/prefix configuration documented by the test; missing/partial
  values block Group 7 and never count as passing.
- [ ] A recorded real run proves command/PTY, >32 MiB import, Git return,
  destruction/R2 restore, offline denial, optional secret non-disclosure,
  stop/remove cleanup, and no fallback.

**Validation:**

```bash
make check
PYTHONPATH=src python -m pytest -q tests/test_ci.py tests/test_docs.py tests/test_packaging.py
LIBRESBX_REAL_CLOUDFLARE=1 \
LIBRESBX_CLOUDFLARE_URL="$LIBRESBX_CLOUDFLARE_URL" \
LIBRESBX_CLOUDFLARE_API_KEY="$LIBRESBX_CLOUDFLARE_API_KEY" \
LIBRESBX_CLOUDFLARE_TEST_BUCKET="$LIBRESBX_CLOUDFLARE_TEST_BUCKET" \
LIBRESBX_CLOUDFLARE_TEST_PREFIX="$LIBRESBX_CLOUDFLARE_TEST_PREFIX" \
PYTHONPATH=src python -m pytest -q tests/test_real_cloudflare.py
```

**depends-on:** Group 6

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] Default local runs and every current Microsandbox lifecycle test remain
  byte-for-byte/behavior compatible without Cloudflare configuration.
- [ ] A clean isolated Git repository with an unpublished commit completes the
  full Cloudflare run → PTY/exec → sync → stop → restore → remove lifecycle.
- [ ] Authentication, capability mismatch, unsupported options, backup
  failure, uncertain response, and gateway outage never trigger local
  acquisition or report false durable success.
- [ ] R2 object retention, exact cleanup, expiry visibility, partial delete,
  and bucket lifecycle guidance match deployed behavior.
- [ ] Source, gateway key, and optional agent API keys are absent from guest
  state, backup objects, CLI output, logs, dry-run, and diagnostics.
- [ ] Documentation commands work from a clean setup, and decommission steps
  stop remaining Cloudflare/R2 charges.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Cloudflare, the user gateway, R2, and the authenticated path become trusted with source and optional API keys. | High | Require a user-owned HTTPS deployment, dedicated scoped bucket/key, explicit trust documentation, and continued treatment of all guest output as untrusted. |
| SDK/toolchain/base-image behavior changes. | High | Pin exact versions and digest with integrity lock; authenticate and compare capability manifest before upload or acquisition. |
| A response is lost after a remote command or backup publication. | High | Use inspected revisions and CAS, retain prior backup before publication, expose current revision, and never automatically replay a workload. |
| SDK TTL does not delete backup objects or exact deletion becomes incompatible. | High | Pin/test the documented key contract, require lifecycle longer than configured TTL, fail incompatible preflight, and keep partial remove visible. |
| API interception drifts or an allowed upstream reflects the secret. | High | Pin exact hosts/ports/headers, strip guest auth, validate redirects/active identity, keep secrets only in Worker storage, and document the accepted reflection limit. |
| Remote transfer and Cloudflare/R2/Workers/egress/keepalive incur latency and cost. | Medium | Keep local default, expose deployed class/retention, stream one artifact with progress, document costs, and omit pools/caches. |
| Live host semantics cannot be equivalent remotely. | Medium | Restrict v1 to isolated Git and reject every unsupported directive before network activity with an exact alternative. |

---

## Review Results

### Dependency correction — 2026-07-29

The prior approval is no longer executable: its single active-workload lease
contradicts the required provider-neutral multi-session contract. Cloudflare
implementation is blocked on `provider-neutral-detachable-sessions`. After
that wish ships, revise this design and plan to use bounded per-session records,
keepalive while any session is live, and quiescent backup publication, then
obtain fresh design and plan reviews before execution.

### Plan review — 2026-07-28T11:25:15Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `9e986388824fc9d20e934574c34327523b72894e02688aa1ac4095edae38c6c4`
- **Governing design SHA-256:**
  `da1a3e0c57c16e41b9902d8bc1cc4438c9cbd79d0597ed4aca6689c897351835`
- **Reviewer:** `Codex /root/cloudflare_design_review`
- **Evidence:** No CRITICAL, HIGH, or MEDIUM gaps. Dependency ordering,
  seven-group ownership, validation commands, mandatory interception with
  optional secret configuration, exact-commit deployment proof, R2 lifecycle,
  CI, and real-provider prerequisites are executable and internally
  consistent.
- **Advisory lenses:** Questioner SHIP on the final digest; DX/docs SHIP after
  exact binding, variable, and secret contracts were reconciled.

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
cloudflare-gateway/src/index.ts
cloudflare-gateway/src/catalog.ts
cloudflare-gateway/src/runtime.ts
cloudflare-gateway/src/security.ts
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
