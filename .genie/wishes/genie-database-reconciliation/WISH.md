# Wish: Genie database reconciliation

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
| **Slug** | `genie-database-reconciliation` |
| **Date** | 2026-07-28 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Implementation repository** | `https://github.com/automagik-dev/genie.git` |
| **Base** | `614e472c43977c3c122f1ea0410b3338f2a8f063` (`main`, package `5.260727.12`) |
| **Branch** | `feature/genie-database-reconciliation` in a dedicated external `git gtr` worktree |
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
- Exact-current-schema validation and table-specific conservative planning for
  all eight user tables.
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
| 2 | Require the complete exact current schema for eight user tables. | `user_version=1` does not distinguish stale nullable additions on `tasks` and `boards`. |
| 3 | Stale same-version additive shapes are rejected read-only with normal-current-open normalization guidance. | Reuse Genie's existing normalization path and keep reconciliation schema-neutral. |
| 4 | `boards`, `tasks`, `wish_groups`, and `hire_roster` are keyed mutable rows. | Same-key bidirectional differences lack ancestry; directional mode has explicit authority. |
| 5 | `task_dependencies` is a set; `task_events` and legacy `stage_log` are semantic multisets with destination-local IDs. | Preserve compatible edges, duplicate occurrences, and fork-local ID collisions. |
| 6 | `meta.stage_log_backfill_v1` has an invariant-aware rule; unknown differing meta values conflict bidirectionally. | Known backfill completion can be checked, while unknown metadata cannot be guessed. |
| 7 | Snapshot with `Database.serialize()`, validate with `Database.deserialize()`, and restore through live transactions. | These are the confirmed Bun primitives and never replace live DB/WAL/SHM files. |
| 8 | A complete fsynced manifest is the only rollback point; default root is adjacent to the first destination. | Crash behavior, discovery, and ownership become deterministic. |
| 9 | Default retention is three; `N=0` offers same-process recovery only. | Zero retained generations explicitly waives crash and later-process rollback. |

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

- [ ] The planner covers `boards`, `hire_roster`, `meta`, `stage_log`,
  `task_dependencies`, `task_events`, `tasks`, and `wish_groups`.
- [ ] Bidirectional disjoint changes converge and repeat as a no-op; same-key
  keyed-table differences conflict without live mutation.
- [ ] Directional mode applies source authority for shared keyed rows and
  unknown meta keys, adds source-only rows, preserves destination-only rows,
  and never writes the source.
- [ ] Dependency edges union; both history tables preserve semantic multiset
  counts with destination-local IDs despite ID collisions.
- [ ] `stage_log_backfill_v1` propagates only after its backfill invariant is
  satisfied; incompatible marker and unknown differing bidirectional metadata
  conflict.
- [ ] Absence never propagates deletion; uniqueness, reference, corrupt-state,
  and integrity ambiguity stop rather than guess.
- [ ] Complete current schema is required read-only. Stale same-version
  additive `tasks`/`boards` shapes receive normal-open normalization guidance,
  and sync creates or alters no schema object.
- [ ] Both inputs are SQLite-write-locked in canonical order and exact schema
  plus logical preimages are revalidated before mutation; waits are bounded.
- [ ] Older writers during apply and restore finish outside the locked interval
  or receive bounded busy; no unexpected write is overwritten.
- [ ] Prewrite bytes are produced by `Database.serialize()` under held locks
  and validated with `Database.deserialize()`, hash, schema, digest, and
  integrity checks.
- [ ] Apply, recovery, and rollback restore logical table contents through
  transactions on live handles only; live DB/WAL/SHM files are never copied,
  renamed, replaced, or unlinked.
- [ ] Default root is
  `<dirname(first-destination-db)>/sync-snapshots`; generation manifests record
  ID, canonical identities, roles/paths, preimage digests, snapshot hashes,
  `created_at`, and state.
- [ ] Root-local staging, fsync, and atomic sidecar-directory rename publish a
  complete generation; incomplete staging is ignored and cleaned after the
  next successful operation.
- [ ] Crash tests at snapshot, manifest, first/second apply, recovery, rollback,
  and pruning cut-points never expose an incomplete rollback point or claim
  false convergence.
- [ ] Default `N=3` and arbitrary nonnegative retention work. `N=0` uses a
  process-temporary complete generation for same-process recovery and
  explicitly waives crash and later-process rollback.
- [ ] Pair rollback selects one complete generation, snapshots current state
  first, checks expected preimage/postimage identities, transactionally
  restores both logical images, and remains recoverable.
- [ ] Dry-run performs complete read-only planning without snapshots or writes;
  stable reports cover no-op, changed, conflict, operational failure, and
  partial/uncertain recovery.
- [ ] Prior and current task, board, checkout, status, done, export, and MCP
  behavior works with fresh, reconciled, and restored databases.
- [ ] Focused tests and all real repository gates pass without a version bump.
- [ ] No LibreSBX protocol, adapter, coordinator, lifecycle artifact, fixture,
  documentation, or integration test is delivered by this wish.

## Execution Strategy

All four groups are sequential because each consumes the prior group's public
contract and tests.

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4 — exact schema and table planner | engineer-complex / high | Implement immutable planning and dry-run for all eight tables. |
| 2 | engineer | 4 — multi-handle locking and apply | engineer-complex / high | Add bounded locks, preimage checks, transactional apply, and failure states. |
| 3 | engineer | 5 — durable recovery state | engineer-complex / high | Add serialized generations, rollback, retention, crash and older-writer proof. |
| 4 | engineer | 3 — CLI/docs/compatibility | engineer-standard / high | Wire the standalone CLI, docs, compatibility tests, and full gates. |

## Execution Groups

### Group 1: Exact-schema reconciliation planner

**Goal:** Produce a deterministic immutable plan without mutating either input.

**Deliverables:**
1. Create `src/lib/v5/db-reconciliation.ts` and
   `src/lib/v5/db-reconciliation.test.ts`.
2. Load transaction-consistent read-only images and validate the complete
   current schema for all eight tables.
3. Implement keyed mutable, edge set, event multiset, and meta-specific rules,
   logical preimage/postimage digests, conflicts, same-file detection, and
   dry-run reports.

**Acceptance Criteria:**
- [ ] Fixtures exercise every table, key category, nullable current column,
  local-ID collision, meaningful duplicate, and `stage_log_backfill_v1` state.
- [ ] Bidirectional, directional, conflict, deletion-absence, idempotency, and
  bounded corrupt-input results are deterministic.
- [ ] Stale same-version additive shapes fail read-only with exact normal-open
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
2. Revalidate exact schema and both preimages under locks, then apply logical
   changes through live transactions in dependency-safe order.
3. Report ordinary rollback, partial/uncertain commit, expected postimage, and
   unexpected intervening-write states without claiming convergence.

**Acceptance Criteria:**
- [ ] Both live inputs are locked and revalidated before mutation; directional
  source remains logically unchanged.
- [ ] Foreign-key, integrity, and logical postimage checks occur before commit.
- [ ] Older writers racing planning and apply serialize or fail within the
  bound; no deadlock or overwritten intervening state occurs.
- [ ] No code copies, renames, replaces, or unlinks live DB/WAL/SHM artifacts.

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
2. Serialize consistent prewrite bytes, deserialize and validate them, and
   publish the exact generation/manifest contract through sidecar-only staging,
   fsync, and atomic rename.
3. Implement logical transactional immediate recovery, selected pair rollback,
   stale-staging cleanup, default/explicit retention, and exact `N=0` behavior.

**Acceptance Criteria:**
- [ ] Manifest fields, default/override root, hash/digest validation, complete
  publication, and incomplete staging discovery/cleanup match the design.
- [ ] Pair apply/restore checks expected preimage/postimage identities and never
  overwrites an unexpected older-writer change.
- [ ] Older writers during immediate restore and rollback serialize or fail
  within the busy bound.
- [ ] Injected crashes at every publication, apply, recovery, rollback, and
  pruning cut-point preserve truthful discoverable state.
- [ ] Default three, arbitrary `N`, and process-temporary `N=0` waiver are
  covered exactly.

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
- [ ] Invalid/ambiguous forms fail before mutation with actionable guidance;
  noninteractive automation needs no prompt.
- [ ] Reports expose bounded identities/counts, not arbitrary hostile row
  content, and distinguish every recovery state.
- [ ] Docs state conservative conflict rules, source authority, no deletion,
  snapshot root/manifest, rollback, retention including `N=0`, busy bounds,
  stale-schema normalization, and crash limitations.
- [ ] Prior/current task and database commands pass with an identical complete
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

- [ ] All eight table rules pass bidirectional, directional, conflict, and
  idempotency scenarios.
- [ ] Stale additive schema receives normalization guidance and the feature
  creates no schema object.
- [ ] Current and older writers, WAL content, partial commits, restore, crash
  cut-points, pair rollback, and every retention mode preserve integrity and
  truthful status.
- [ ] Prior/current Genie CLI, database, and MCP behavior remains compatible.
- [ ] Full real repository gates pass at the pinned-base descendant.
- [ ] No LibreSBX integration artifact appears in the implementation diff.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Two destination commits cannot be treated as one guaranteed atomic event. | High | Serialize both preimages first, hold locks, classify postimages, and restore logical contents transactionally. |
| Crash interrupts generation or recovery. | High | Publish only complete fsynced sidecars and test every cut-point; `N=0` explicitly waives post-process recovery. |
| Older writer ignores advisory lock. | High | SQLite locks and bounded busy behavior remain authoritative during apply and restore. |
| Same-version stale additive schema is mistaken for current. | High | Compare complete schema and direct normalization through the existing current open path. |
| Conservative conflicts are frequent. | Medium | Document manual resolution; add ancestry only after measured need and a separate schema decision. |

---

## Review Results

_PENDING independent review of this amended source-grounded candidate._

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
