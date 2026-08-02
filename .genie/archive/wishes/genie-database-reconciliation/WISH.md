# Wish: Genie database reconciliation

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `genie-database-reconciliation` |
| **Date** | 2026-07-28 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Implementation repository** | `https://github.com/automagik-dev/genie.git` |
| **Base** | `614e472c43977c3c122f1ea0410b3338f2a8f063` (`main`, package `5.260727.12`) |
| **Branch** | integrated into local `main` at `a05837bc58dc8cfab3ede8ac928032485544aba3`; topic archived as `refs/archived/feature/genie-database-reconciliation` |
| **Repos touched** | `automagik/genie` (implementation); `libresbx` (planning record only) |
| **Design** | [DESIGN.md](../../brainstorms/genie-database-reconciliation/DESIGN.md) |

## Summary

Add a standalone Genie command that reconciles divergent `genie.db` files in
conservative bidirectional or source-authoritative directional mode. It covers
the complete current eight-table schema, takes consistent serialized prewrite
snapshots, restores logical contents through live SQLite transactions, and
provides explicit rollback and bounded retention without changing schema.

## Authoritative implementation context

Execution starts from the exact base commit above in a fresh external
`git gtr` worktree. Confirmed existing integration points are
`src/lib/v5/genie-db.ts`, `src/lib/v5/sqlite-open.ts`,
`src/lib/v5/task-state.ts`, `src/term-commands/v5-task.ts`, and `src/genie.ts`.
Tests live beside modules. The package scripts are:

```bash
bun test
bun run lint
bun run typecheck
bun run dead-code
bun run check
```

`bun:sqlite` supplies `Database.serialize()` and `Database.deserialize()`.
This wish does not assume or introduce a SQLite backup API.

## Scope

### IN

- Bidirectional and directional reconciliation, dry-run, rollback, retention,
  timeout, human output, and stable JSON/exit categories.
- Normalized structural schema fingerprinting and table-specific conservative
  planning for all eight user tables.
- Canonically ordered bounded SQLite locking, preimage revalidation, and
  transactional apply/restore on live handles.
- Serialized sidecar snapshots, executable manifest completion, crash-safe
  discovery, pair rollback, and configurable retention.
- Compatibility tests for prior/current Genie database and CLI surfaces.
- Standalone documentation for conflict, authority, snapshot, rollback,
  retention, and recovery behavior.

### OUT

- LibreSBX protocol consumption, adapter/configuration artifacts, coordinator,
  lifecycle wiring, runtime transport, or integration tests.
- Any table, column, index, trigger, migration, tombstone, pragma, or other
  database-schema change.
- Generic merge machinery, last-writer-wins, field ancestry, inferred deletion,
  background work, daemon, network transport, retries, or interactive editing.
- Syncing Git-tracked lifecycle documents or changing wish status from database
  content.
- A version bump outside explicit release work.

A future separate integration wish may depend on both this feature after it
ships and LibreSBX's approved `extensible-sync-integrations` wish. That
follow-on is neither specified nor created here.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | This is a standalone Genie wish with no LibreSBX dependency. | Direct reconciliation can ship independently; cross-project wiring needs its own later review. |
| 2 | Require a closed normalized inventory: exactly eight user tables, their supported named columns, and expected non-internal schema objects. | Raw DDL/order is not semantic, but extra objects are unsupported and guest triggers must never execute during writes. |
| 3 | Stale same-version additive shapes are rejected read-only with normal-current-open normalization guidance. | Reuse Genie's existing normalization path and keep reconciliation schema-neutral. |
| 4 | `boards`, `tasks`, `wish_groups`, and `hire_roster` are keyed mutable rows. | Same-key bidirectional differences lack ancestry; directional mode has explicit authority. |
| 5 | `task_dependencies` is a set; history semantic counts use maximum endpoint counts with destination-local IDs. | Exact maximum formulas preserve append-only destination history and idempotency without inventing ancestry. |
| 6 | Valid decimal `stage_log_backfill_v1` timestamps converge bidirectionally to the smaller value after invariant validation. | Independently normalized forks converge; invalid and invariant-failing markers remain conflicts. |
| 7 | Snapshot with `Database.serialize()`, validate with `Database.deserialize()`, and restore through live transactions. | These are the confirmed Bun primitives and never replace live DB/WAL/SHM files. |
| 8 | Manifest v1 records operation version and each destination's pre/post digest and follows an exact durability order. | Next-invocation crash classification becomes deterministic. |
| 9 | Default retention is three; `N=0` offers same-process recovery only. | Zero retained generations explicitly waives crash and later-process rollback. |
| 10 | Crash recovery is pre/post classification; explicit rollback may restore older state only after snapshotting arbitrary current state. | Automatic repair and intentional user authority must not be conflated. |
| 11 | Bidirectional root and pair ID derive from both sorted canonical paths; directional root remains destination-adjacent. | Argument order cannot hide pair recovery, while reversed source authority is a distinct operation. |
| 12 | Legacy history uses pinned exact tuples/mapping and the marker requires mapped event counts to cover legacy counts. | Backfill convergence must match the real writer rather than an abstract event relation. |
| 13 | Group 3 begins with a stop-first committed-WAL serialize/deserialize proof under intended locks. | Failure invalidates the snapshot design and must not trigger a live-file-copy fallback. |

## Simplicity Case

- **Simplest complete design:** Two merge directions, explicit rules for eight
  tables, one transactional apply path, one serialized snapshot format, pair
  rollback, and one retention option.
- **Added machinery:** Preimage locks prevent concurrent overwrite; manifests
  make requested rollback and crash behavior executable.
- **Deferred until measured:** Ancestry, tombstones, compression, remote
  transport, interactive resolution, and cross-project integration.
- **Complexity removed:** No backup API abstraction, schema migration, generic
  merge DSL, daemon, filesystem database replacement, or LibreSBX group.

## Dependencies

**depends-on:** none

**blocks:** none

## Success Criteria

- [x] The planner covers `boards`, `hire_roster`, `meta`, `stage_log`,
  `task_dependencies`, `task_events`, `tasks`, and `wish_groups`.
- [x] Bidirectional disjoint changes converge and repeat as a no-op; same-key
  keyed-table differences conflict without live mutation.
- [x] Directional mode applies source authority for shared keyed rows and
  unknown meta keys, adds source-only rows, preserves destination-only rows,
  and never writes the source.
- [x] Dependency edges union. For each history semantic value, bidirectional
  count is `max(left_count,right_count)` and directional count is
  `max(destination_count,source_count)`, with destination-local IDs.
- [x] Documentation calls out unavoidable undercount when both forks
  independently add byte-identical semantic events; manual/snapshot ancestry
  needed to distinguish them remains out.
- [x] `stage_log` identity is exactly `(task_id,stage,note,created_at)` and
  `task_events` identity is exactly
  `(task_id,kind,note,author_kind,author,created_at)`.
- [x] Legacy `comment/move/claim/release/block/unblock/report` map to
  `kind=stage,note=note`; other stages map to `kind=comment` and the exact
  prefixed/fallback note, with null authors and preserved task/time.
- [x] A valid decimal `stage_log_backfill_v1` marker fills a missing marker
  only when every mapped event occurrence count covers the mapped legacy
  count; two valid bidirectional markers converge to the numerically smaller
  timestamp; invalid/invariant-failing markers conflict.
- [x] Absence never propagates deletion; uniqueness, reference, corrupt-state,
  and integrity ambiguity stop rather than guess.
- [x] The accepted fingerprint contains `user_version`; required named columns
  with type/not-null/default/PK attributes sorted independent of `cid`; normalized
  foreign-key and index semantics; and normalized or isolated-copy-validated
  CHECK constraints.
- [x] The inventory contains exactly the eight named tables, exact supported
  named columns, and expected non-internal indexes/uniqueness/constraints.
  Extra tables, columns, indexes, views, triggers, virtual tables, or other
  non-internal `sqlite_schema` objects fail before planning or mutation locks.
- [x] Schema-implied SQLite internal objects such as `sqlite_sequence` are
  allowed but never executed or treated as user schema; trigger rejection
  proves guest-defined SQL cannot execute during reconciliation writes.
- [x] Fresh and every supported additive-history fixture after the normal
  current open path share the accepted fingerprint; stale shapes receive that
  normalization guidance, but sync never normalizes or alters schema.
- [x] Every feature read/write uses explicit named columns. Both inputs are
  SQLite-write-locked in canonical order and fingerprint plus logical
  preimages are revalidated before mutation; waits are bounded.
- [x] Older writers during apply and restore finish outside the locked interval
  or receive bounded busy; no unexpected write is overwritten.
- [x] Prewrite bytes are produced by `Database.serialize()` under held locks
  and validated with `Database.deserialize()`, hash, schema, digest, and
  integrity checks.
- [x] Apply, recovery, and rollback restore logical table contents through
  transactions on live handles only; live DB/WAL/SHM files are never copied,
  renamed, replaced, or unlinked.
- [x] Bidirectional canonical paths are sorted and domain-separated into one
  stable `pair-id`; default root is
  `<dirname(lexicographically-first-canonical-db)>/sync-snapshots/<pair-id>`.
  Reversing A/B yields the same root/ID and manifest roles identify each DB.
- [x] Before any mutating bidirectional run, both path/advisory locks are held
  while that canonical root recovers or refuses its newest unresolved complete
  generation. Directional root stays canonical-destination-adjacent and
  role-sensitive.
- [x] Manifest v1 records format/operation version, ID, canonical identities,
  roles/paths, per-target preimage and planned postimage digests, snapshot
  hashes, `created_at`, and state.
- [x] Publication order is payloads/provisional manifest, payload fsync,
  complete manifest with final hashes, complete-manifest fsync, staging-dir
  fsync, staging-to-final rename, and snapshot-root fsync.
- [x] Incomplete staging is ignored and cleaned after the next success; each
  sidecar state transition uses atomic manifest rewrite and file/dir fsync.
- [x] Crash tests at snapshot, manifest, first/second apply, recovery, rollback,
  and pruning cut-points never expose an incomplete rollback point or claim
  false convergence.
- [x] Default `N=3` and arbitrary nonnegative retention work. `N=0` uses a
  private mode-`0700` OS-temp `mkdtemp`, never publishes/discovers it at the
  snapshot root, cleans best-effort after every recovery exit, reports cleanup
  failure, and makes later recovery impossible.
- [x] Before new mutation, immediate and next-invocation recovery inspect the
  newest unresolved complete generation under both locks: both post becomes
  converged; mixed restores post to pre; both pre becomes recovered/no-write;
  any other digest becomes uncertain/manual without overwrite.
- [x] Explicit rollback is reported separately from crash recovery: after
  canonical target/manifest validation and a new complete snapshot of arbitrary
  current state, it may intentionally restore the selected older generation
  regardless of current logical digest.
- [x] Dry-run performs complete read-only planning without snapshots or writes;
  stable reports cover no-op, changed, conflict, operational failure, and
  partial/uncertain recovery.
- [x] Prior and current task, board, checkout, status, done, export, and MCP
  behavior works with fresh, reconciled, and restored databases.
- [x] Focused tests and all real repository gates pass without a version bump.
- [x] No LibreSBX protocol, adapter, coordinator, lifecycle artifact, fixture,
  documentation, or integration test is delivered by this wish.
- [x] Group 3's first gate proves serialize/deserialize under intended locks
  reproduces committed-WAL logical state; failure returns to design before
  manifest work, with no live-file-copy fallback.

## Execution Strategy

All four groups are sequential because each consumes the prior group's public
contract and tests.

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4 — normalized schema and table planner | engineer-complex / high | Implement structural fingerprinting, immutable planning, and dry-run for all eight tables. |
| 2 | engineer | 4 — multi-handle locking and apply | engineer-complex / high | Add bounded locks, preimage checks, transactional apply, and failure states. |
| 3 | engineer | 5 — durable recovery state | engineer-complex / high | Add serialized generations, rollback, retention, crash and older-writer proof. |
| 4 | engineer | 3 — CLI/docs/compatibility | engineer-standard / high | Wire the standalone CLI, docs, compatibility tests, and full gates. |

## Execution Groups

### Group 1: Structural-schema reconciliation planner

**Goal:** Produce a deterministic immutable plan without mutating either input.

**Deliverables:**
1. Create `src/lib/v5/db-reconciliation.ts` and
   `src/lib/v5/db-reconciliation.test.ts`.
2. Build the closed normalized fingerprint from `user_version`, exactly eight
   tables and their supported sorted named-column attributes, expected foreign
   keys/indexes/constraints, and no additional non-internal schema objects;
   use explicit columns for every query.
3. Implement keyed mutable, edge set, exact maximum-count event multiset, and
   decimal backfill-marker rules plus logical pre/post digests, conflicts,
   same-file detection, and dry-run reports.

**Acceptance Criteria:**
- [x] Fixtures exercise every table, key category, nullable current column,
  local-ID collision, meaningful duplicate, and `stage_log_backfill_v1` state.
- [x] Fresh and every supported additive-history fixture after normal current
  open share the accepted fingerprint despite nonsemantic DDL/cid ordering.
- [x] Separate extra-column, table, index, view, trigger, virtual-table, and
  other-object fixtures fail before planning or mutation authority.
- [x] Only supported-schema-implied SQLite internal objects pass; the rejected
  trigger fixture records that its guest-defined SQL never executes.
- [x] Exact multiset count formulas, identical-independent-addition undercount,
  smaller valid backfill timestamp, invalid marker, and invariant failure are
  explicit tests.
- [x] Tests cover the exact history tuples, all seven direct legacy mappings,
  unknown-stage/non-null and null-note mapping, null authors, preserved
  task/time, and the exact marker mapped-count invariant.
- [x] Bidirectional, directional, conflict, deletion-absence, idempotency, and
  bounded corrupt-input results are deterministic.
- [x] Stale same-version additive shapes fail read-only with exact normal-open
  normalization guidance; no planner path alters schema.

**Validation:**

```bash
bun test src/lib/v5/db-reconciliation.test.ts
bun run typecheck
```

**depends-on:** none

---

### Group 2: Locking and transactional apply

**Goal:** Apply a valid plan safely under concurrent current and older writers.

**Deliverables:**
1. Extend `src/lib/v5/db-reconciliation.ts` and its colocated test with
   canonical advisory/SQLite lock ordering and bounded busy behavior.
2. Revalidate the structural fingerprint and both preimages under locks, then
   apply explicit named-column changes through live transactions in
   dependency-safe order.
3. Report ordinary rollback, partial/uncertain commit, expected postimage, and
   unexpected intervening-write states without claiming convergence.

**Acceptance Criteria:**
- [x] Both live inputs are locked and revalidated before mutation; directional
  source remains logically unchanged.
- [x] Foreign-key, integrity, and logical postimage checks occur before commit.
- [x] Older writers racing planning and apply serialize or fail within the
  bound; no deadlock or overwritten intervening state occurs.
- [x] No code copies, renames, replaces, or unlinks live DB/WAL/SHM artifacts.

**Validation:**

```bash
bun test src/lib/v5/db-reconciliation.test.ts
bun run lint
bun run typecheck
```

**depends-on:** group-1

---

### Group 3: Snapshots, rollback, and retention

**Goal:** Make immediate recovery and later pair rollback executable and
truthful across crashes.

**Deliverables:**
1. Create `src/lib/v5/db-sync-snapshots.ts` and
   `src/lib/v5/db-sync-snapshots.test.ts`.
2. First prove, under intended write locks and with committed WAL content,
   that serialize/deserialize reproduces the complete logical image; stop and
   return to design on failure without file-copy fallback.
3. Serialize consistent prewrite bytes, deserialize and validate them, and
   publish manifest v1 using the exact payload/provisional, payload-fsync,
   complete-manifest, manifest-fsync, staging-fsync, rename, root-fsync order.
4. Implement sorted-canonical-path pair discovery, newest-unresolved pre/post
   classification, atomic durable state
   transitions, logical transactional recovery, distinct explicit pair
   rollback, stale-staging cleanup, retention, and exact `N=0` behavior.

**Acceptance Criteria:**
- [x] The first test proves committed-WAL logical parity under intended locks;
  failure stops the group before manifest code and permits no copy fallback.
- [x] Manifest format/operation versions, per-destination pre/post digests,
  default/override root, hashes, and exact durability order match the design.
- [x] Reversed-argument crash tests resolve the same pair ID/root and newest
  unresolved generation under both locks; directional reversal does not.
- [x] Both-post, mixed, both-pre, and unexpected next-invocation/immediate
  classifications persist safely and never overwrite unrelated state.
- [x] Explicit rollback snapshots arbitrary current state into a new complete
  generation before restoring the selected older generation and is never
  reported as crash recovery.
- [x] Older writers during immediate restore and rollback serialize or fail
  within the busy bound.
- [x] Injected crashes at every publication, apply, recovery, rollback, and
  pruning cut-point preserve truthful discoverable state.
- [x] Default three, arbitrary `N`, and private `0700` OS-temp `N=0`
  ownership/non-publication/cleanup-failure/later-impossibility are exact.

**Validation:**

```bash
bun test src/lib/v5/db-sync-snapshots.test.ts
bun test src/lib/v5/db-reconciliation.test.ts
bun run typecheck
```

**depends-on:** group-2

---

### Group 4: Standalone CLI, docs, and compatibility

**Goal:** Publish the direct Genie workflow and prove prior/current behavior.

**Deliverables:**
1. Create `src/term-commands/v5-db-sync.ts` and
   `src/term-commands/v5-db-sync.test.ts`; register it in `src/genie.ts`.
2. Add bidirectional, source/destination, dry-run, rollback generation,
   snapshot root, retention, timeout, JSON, help, and stable exit surfaces.
3. Publish `docs/database-reconciliation.md`; update `README.md` only if the
   repository requires a documentation index link.
4. Run focused and full compatibility gates against fresh, reconciled,
   restored, stale-shape, and prior/current command fixtures.

**Acceptance Criteria:**
- [x] Invalid/ambiguous forms fail before mutation with actionable guidance;
  noninteractive automation needs no prompt.
- [x] Reports expose bounded identities/counts, not arbitrary hostile row
  content, and distinguish every recovery state.
- [x] Docs state conservative conflict rules, source authority, no deletion,
  snapshot root/manifest, rollback, retention including `N=0`, busy bounds,
  stale-schema normalization, and crash limitations.
- [x] Prior/current task and database commands pass with an identical complete
  schema; no package version or duplicate claim changes.

**Validation:**

```bash
bun test src/term-commands/v5-db-sync.test.ts
bun test
bun run lint
bun run typecheck
bun run dead-code
bun run check
```

**depends-on:** group-3

---

## QA Criteria

- [x] All eight table rules pass bidirectional, directional, conflict, and
  idempotency scenarios.
- [x] Structural fingerprint fixtures cover fresh and normalized additive
  history, explicit-column SQL, normalization guidance, and no schema mutation.
- [x] Maximum multiset counts and valid smaller-timestamp backfill convergence
  are deterministic and idempotent.
- [x] Exact legacy tuple mapping and marker mapped-count invariant pass.
- [x] Current and older writers, WAL content, partial commits, restore, crash
  cut-points including reversed arguments, pair rollback, and every retention
  mode preserve integrity and truthful status.
- [x] Prior/current Genie CLI, database, and MCP behavior remains compatible.
- [x] Full real repository gates pass at the pinned-base descendant.
- [x] No LibreSBX integration artifact appears in the implementation diff.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Two destination commits cannot be treated as one guaranteed atomic event. | High | Record both pre/post digests, classify newest unresolved state, and restore only a recorded post side. |
| Crash interrupts generation or recovery. | High | Enforce exact publication/state-rewrite durability and test every cut-point; `N=0` explicitly waives post-process recovery. |
| Older writer ignores advisory lock. | High | SQLite locks and bounded busy behavior remain authoritative during apply and restore. |
| Schema normalization accepts extra user objects. | High | Enforce an exact closed inventory before planning/locks and reject all triggers, views, virtual tables, and unexpected user objects. |
| Conservative conflicts are frequent. | Medium | Document manual resolution; add ancestry only after measured need and a separate schema decision. |
| Independent forks append byte-identical events. | Medium | Use maximum counts and document unavoidable undercount; distinguishing them requires out-of-scope ancestry/manual input. |
| Reversed arguments select a different pair root. | High | Sort canonical paths, derive one stable domain-separated pair ID, and recover/refuse under both locks before mutation. |
| Serialize/deserialize omits committed WAL content. | High | Make parity the first Group 3 feasibility gate and return to design without file-copy fallback. |
| `N=0` temporary state appears durable or leaks. | Medium | Use private `0700` OS-temp `mkdtemp`, never publish it, clean after every recovery exit, and report cleanup failure. |

---

## Review Results

### Plan review — 2026-07-28T10:55:28Z

- **Context:** Plan review
- **Target commit:** `c81ef3cd7b6e8a9379b2b0711c958f8d3dffac8c`
- **WISH SHA-256:** `4621c61b254a82992aa7ba0bf14f990e66c9c360022de265be2076ff10883824`
- **Reviewer:** `/root/design_review`
- **Verdict:** SHIP
- **Gaps:** none
- **Evidence:** Verified fresh digest-bound design SHIP evidence; four
  sequential groups each have concrete deliverables, acceptance criteria,
  validations, and dependencies; authoritative repository/base/files/gates,
  closed schema, canonical pair discovery, recovery, rollback, retention,
  `N=0`, WAL feasibility, no-schema-change, and LibreSBX exclusion contracts
  are executable.

### Questioner lens — final advisory

- Canonical pair discovery, private `N=0` lifecycle, exact history identity,
  the stop-first WAL feasibility gate, source grounding, and standalone scope
  resolve all prior advisory gaps.
- No remaining execution-blocking assumption was identified.

### Group 1 execution review — 2026-07-28

- **Integrated commit:** `42da61fd00b7a7755d46d3b715536692b3370cb2`
- **Functional review:** SHIP after fixes for directional marker authority,
  dependency invariants, alias validation, and path-specific WAL ambiguity.
- **Quality review:** SHIP after fixes for closed-schema fingerprinting,
  bounded resource use and diagnostics, wish-group graph validation, and
  physical-alias safety.
- **Integrated validation:** `bun install --frozen-lockfile` reported no
  changes; `bun test src/lib/v5/db-reconciliation.test.ts` passed 44 tests;
  `bun run typecheck` passed; the reviewed worktree was clean at the exact
  integrated commit.
- **Scope:** only `src/lib/v5/db-reconciliation.ts` and its focused test were
  added; no snapshot, CLI, documentation, schema, version, or LibreSBX
  integration work entered the implementation.

### Group 2 execution review — 2026-07-28

- **Integrated commit:** `9baad974757ecd9d6c2202cd8656bbec543cc86a`
- **Functional review:** SHIP after correcting asymmetric no-op/rollback
  classification and making advisory locking portable to supported musl
  builds without import-time native loading.
- **Quality review:** SHIP after binding opened SQLite handles to canonical
  identities, replacing racy pathname reaping with bounded descriptor locks,
  validating identity after serialization, preserving cleanup failures, and
  moving collision-resistant lock artifacts outside repository directories.
- **Integrated validation:** `bun install --frozen-lockfile` reported no
  changes; `bun test src/lib/v5/db-reconciliation.test.ts` passed 73 tests;
  `bun run typecheck` passed. Biome, Knip, complexity, diff-check, and musl
  cross-compilation also passed on the candidate; native musl execution was
  unavailable because the validation host has neither a musl loader nor a
  Docker daemon.
- **Scope:** the cumulative Group 2 delta remains limited to
  `src/lib/v5/db-reconciliation.ts` and its focused test; snapshots, CLI,
  documentation, schema, version, and LibreSBX integration remain untouched.

### Group 3 execution review — blocked after fix cap, 2026-07-28

- **Current candidate:** `9006480dee1e4f54fb7d7819164069a09bb1bfe9`
- **Fix attempts:** `8c62e00`, `0baeb29`, and `9006480` (3/3 allowed).
- **Quality review:** SHIP. Descriptor-relative publication, rewrite, cleanup,
  pruning, bounded reads, errno-aware enumeration, trusted-anchor root
  traversal, cleanup reporting, and snapshot-handle ownership passed review.
- **Functional review:** BLOCKED by one HIGH Darwin `N=0` edge. Darwin
  `mkdtemp()` commonly returns a lexical path beneath `/var` or `/tmp`, which
  are OS symlink aliases. The strict no-follow root walker rejects that alias
  after the private directory is created, before cleanup ownership is
  recorded, so the temporary recovery directory can leak.
- **Evidence:** 118 focused tests passed with 783 assertions; typecheck,
  Biome, Knip, complexity, and diff-check passed; Darwin x64/arm64 and Linux
  musl cross-compilation passed; native Darwin and musl execution were not
  available on this host.
- **Diagnosis:** environment/tool validation plus exhausted fix cap. The
  smallest corrective route is to bind the physical/canonical path of the
  newly created private directory, own cleanup before binding can fail, add a
  symlink-aliased-temp regression, and obtain native Darwin `N=0` lifecycle
  evidence. Group 3 stays `in_progress`; Group 4 remains dependency-blocked.
- **Human resolution — 2026-07-29:** the user explicitly authorized one
  additional surgical fix beyond the normal three-loop cap and directed
  execution to finish. The extra attempt is limited to the Darwin `N=0`
  physical-path/cleanup defect and its regression evidence; it does not reopen
  Group 3 scope.

### Group 3 final execution review — 2026-07-29

- **Integrated commit:** `46f67729a88bd9696e660f0aff2d1092a973e2d4`
- **Functional review:** SHIP. Darwin-style symlink-aliased temporary paths are
  canonicalized and identity-bound, every setup failure owns exact cleanup,
  victim substitutions are preserved, and `N=0` remains private,
  unpublished, undiscoverable, and later-unrecoverable.
- **Quality review:** SHIP. Persistent roots retain strict no-symlink
  traversal; descriptor-relative publication, recovery, cleanup, pruning,
  bounded reads, errno-aware enumeration, durability ordering, and SQLite
  handle cleanup remain intact.
- **Integrated validation:** `bun install --frozen-lockfile` reported no
  changes; snapshot tests passed 49/49 with 487 assertions; reconciliation
  tests passed 74/74 with 325 assertions; `bun run typecheck` passed. The
  candidate also passed Biome, Knip, complexity, diff-check, Darwin x64/arm64
  cross-compilation, and Linux-musl cross-compilation.
- **Scope:** Group 3 changed only the approved reconciliation/snapshot source
  and tests; CLI, documentation, schema, version, and LibreSBX integration
  remain untouched.

### Group 4 execution review — 2026-07-29

- **Integrated commit:** `a05837bc58dc8cfab3ede8ac928032485544aba3`
- **Dependency regression fix:** `3cf4f9a0cd9ef783d9fd27b594b75d49b75754a7`
  makes an absent persistent root a zero-retention no-op while still pruning
  existing retained generations and reporting genuine prune failures.
- **Functional review:** SHIP. `genie db sync` is registered without workspace
  prompts, validates all addressing/options before mutation, delegates to the
  reviewed reconciliation APIs, exposes stable bounded JSON/human reports and
  exits, and covers fresh, prior/current, reconciled, restored, stale, busy,
  rollback, recovery, uncertain, and cleanup outcomes.
- **Quality review:** SHIP after rejecting every repeated singleton option
  before execution, correcting active-database documentation, and expanding
  subprocess evidence for exits 1/4/5/6, same-database/human output, hostile
  content bounds, and exact logical plus DB/WAL/SHM no-mutation behavior.
- **Documentation adaptation:** the repository's tracked `docs` path is a
  symlink into the separately owned `.docs-vendor` submodule. Per explicit
  execution direction, complete operator documentation was published in the
  repository-owned README without mutating the external documentation
  repository; README, CLAUDE.md, and release-doc inventories consistently list
  15 commands.
- **Integrated validation:** focused CLI tests passed 15/15; lint, typecheck,
  dead-code, and `check:fast` passed with two pre-existing doctor complexity
  warnings and the unavailable Omni CLI check skipped. The full suite passed
  2,946 tests with 11 expected skips and 9 host-environment failures caused by
  absent `ss` and existing process-descendant reaping behavior; reviewers
  found no candidate-regression signal in those failures.
- **Scope:** no schema, package-version, lockfile, docs submodule, LibreSBX
  integration, or external-system change entered the implementation.

### Final execution gate and integration — 2026-07-29

- **Final gate:** SHIP with no CRITICAL, HIGH, MEDIUM, or LOW findings for the
  cumulative base-to-candidate diff.
- **Final implementation commit:** `a05837bc58dc8cfab3ede8ac928032485544aba3`
- **Repository integration:** local Genie `main` fast-forwarded from pinned base
  `614e472c43977c3c122f1ea0410b3338f2a8f063` to the final reviewed commit.
  The clean feature worktree was detached and removed, and its branch was
  atomically archived at
  `refs/archived/feature/genie-database-reconciliation`.
- **Final validation:** the final gate independently reproduced 180 focused
  passes, Biome, and diff-check. Orchestrator validation passed the 15 CLI
  tests and every `check:fast` stage. Full tests passed 2,946 with 11 skips and
  the same 9 documented host-environment failures; no reviewer found a
  candidate-regression signal.
- **Publication:** no remote branch, pull request, or push was created because
  the user did not request external publication.

---

## Files to Create/Modify

```text
# automagik/genie implementation repository
src/lib/v5/db-reconciliation.ts
src/lib/v5/db-reconciliation.test.ts
src/lib/v5/db-sync-snapshots.ts
src/lib/v5/db-sync-snapshots.test.ts
src/term-commands/v5-db-sync.ts
src/term-commands/v5-db-sync.test.ts
src/genie.ts
docs/database-reconciliation.md
README.md  # only if a documentation index entry is required

# libresbx planning record only
.genie/brainstorms/genie-database-reconciliation/DRAFT.md
.genie/brainstorms/genie-database-reconciliation/DESIGN.md
.genie/wishes/genie-database-reconciliation/WISH.md
.genie/INDEX.md
```
