# Wish: Genie database reconciliation

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
| **Slug** | `genie-database-reconciliation` |
| **Date** | 2026-07-28 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `feature/genie-database-reconciliation` |
| **Repos touched** | `automagik/genie` (implementation); `libresbx` (planning record only) |
| **Design** | [DESIGN.md](../../brainstorms/genie-database-reconciliation/DESIGN.md) |

## Summary

Add a Genie-owned command that safely reconciles two divergent per-repository
`genie.db` files in either bidirectional or source-to-destination mode.
Compatible changes merge automatically; ambiguous two-way edits stop as
conflicts, and every write is protected by bounded SQLite snapshots, rollback,
and configurable retention without changing Genie's database schema.

## Scope

### IN

- Add direct bidirectional and directional database-merge command forms plus
  dry-run and machine-readable automation output.
- Validate and reconcile the exact current Genie task-state schema with
  table-specific rules, deterministic conflict detection, and idempotency.
- Serialize writers, revalidate planned preimages, and mutate live databases
  only through SQLite write transactions or the backup API.
- Snapshot every destination before writing, restore after partial failure,
  expose explicit rollback, and retain a configurable number of complete
  generations with a default of three.
- Preserve schema and compatibility with current task, board, checkout,
  status, done, export, and MCP reads.
- Consume LibreSBX's external sync protocol after
  `extensible-sync-integrations` ships, without adding Genie semantics to
  LibreSBX.
- Document conservative conflict behavior, one-way authority, snapshots,
  rollback, retention, concurrency limits, and automation exit categories.

### OUT

- Any table, column, index, trigger, migration, tombstone, or other Genie
  database-schema change.
- A generic SQLite merge engine, last-writer-wins policy, field-wise ancestry
  inference, or automatic deletion propagation.
- A daemon, background sync, network transport, retry queue, interactive
  conflict editor, or live shared writable database mount.
- Syncing git-tracked lifecycle documents or automatically changing wish
  status from database contents.
- LibreSBX adapter discovery, configuration, coordinator, runtime lifecycle,
  or transport implementation; those remain exclusively owned by
  `extensible-sync-integrations`.
- A version bump outside explicit release work.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Genie owns all schema-aware planning, application, snapshots, and rollback. | The schema owner can preserve compatibility; LibreSBX stays a tool-neutral transport. |
| 2 | Bidirectional same-key mutable differences conflict; directional source rows replace same-key destination rows. | Two endpoints cannot prove ancestry, while one-way mode provides explicit authority. |
| 3 | Destination-only rows are preserved and absence never implies deletion. | The schema has no tombstone or base state distinguishing deletion from an older copy. |
| 4 | Dependency edges set-union; stage events deduplicate by semantic content and receive destination-local IDs. | These rules preserve compatible fork additions despite local autoincrement collisions. |
| 5 | Exact supported `sqlite_schema` and `user_version` are mandatory and remain unchanged. | Future schemas need explicit rules; migration or guessing would violate compatibility. |
| 6 | Planning uses validation-only copies, while live apply/restore uses held SQLite write locks, preimage revalidation, transactions, and backup API only. | Replacing database/WAL files behind open SQLite connections is unsafe. |
| 7 | One manifest groups all pre-write snapshots; keep three complete generations by default with `--keep-snapshots N`. | Pair rollback and bounded configurable undo are explicit requirements. |
| 8 | The standalone command ships independently; only LibreSBX protocol consumption waits for `extensible-sync-integrations`. | Direct automation has value without duplicating the separately approved integration work. |

## Simplicity Case

- **Simplest complete design:** One Genie command, two merge directions, an
  explicit planner for the six current tables, SQLite-native mutation and
  backup, one snapshot manifest format, and one retention option.
- **Added machinery:** Table rules distinguish safe unions from conflicts; a
  pair manifest restores both destinations coherently; bounded locking and
  preimage verification prevent concurrent data loss; snapshots, rollback, and
  configurable retention are requested behavior.
- **Deferred until measured:** Common-ancestor sidecars, tombstones,
  field-wise merge, compression, remote transport, and interactive conflict
  resolution require a reproduced conflict or scale that v1 cannot handle.
- **Complexity removed:** No schema migration, generic merge DSL, daemon,
  retry state, network protocol, filesystem replacement, or deletion inference.

## Dependencies

**depends-on:** extensible-sync-integrations
**blocks:** none

The standalone direct-path command and Groups 1–3 do not require the dependency
to execute or ship. The wish-level dependency records that Group 4 and complete
sandbox automation cannot close until LibreSBX's separately owned protocol and
coordinator are implemented.

## Success Criteria

- [ ] Disjoint task, board, wish-group, dependency, and stage-history changes
  converge in both databases, and repeating the bidirectional merge is a no-op.
- [ ] A same-key differing mutable row produces a structured bidirectional
  conflict and no live logical changes.
- [ ] Directional mode copies source versions for shared mutable keys, adds
  source-only state, preserves destination-only state, and never writes source.
- [ ] Distinct stage events with colliding local IDs survive with valid local
  IDs; semantically identical events are not duplicated.
- [ ] Missing rows never propagate deletion, and uniqueness or referential
  ambiguity is reported rather than guessed.
- [ ] Canonically identical database paths return a no-op without duplicate
  locks or snapshots.
- [ ] Schema/user-version mismatch, corruption, failed integrity or foreign-key
  checks, changed preimages, busy timeout, and install/recovery failure never
  claim convergence.
- [ ] Planning, apply, immediate recovery, and rollback never rename, replace,
  or directly copy over a live database or WAL/SHM file.
- [ ] Both live inputs are write-locked in canonical order and revalidated
  before mutation; an older Genie writer either completes before the merge
  preimage is fixed or receives a bounded SQLite busy outcome.
- [ ] Every destination is backed up before its first write; pair generations
  restore coherently and recovery reports distinguish complete, partial, and
  uncertain outcomes.
- [ ] `--keep-snapshots N` retains the newest `N` complete generations after
  success; default `N=3`, and `N=0` retains no completed undo while preserving
  same-operation recovery.
- [ ] Rollback validates the selected generation, snapshots current state,
  refuses unexpected intervening preimages, and is itself recoverable.
- [ ] Dry-run performs complete validation and planning without snapshots or
  live writes.
- [ ] Stable JSON and human reports distinguish no-op, changed, conflict,
  operational failure, and partial/uncertain recovery with documented exit
  codes and no raw hostile database content in diagnostics.
- [ ] `sqlite_schema` and `user_version` are unchanged, and all existing Genie
  task/board/MCP operations read and update reconciled and restored databases.
- [ ] Once `extensible-sync-integrations` is available, its fixed protocol can
  invoke the installed Genie command for host/guest reconciliation without
  LibreSBX importing Genie code or interpreting Genie tables.
- [ ] Focused tests cover both directions, conflicts, idempotency, history-ID
  collision, invalid/corrupt input, concurrent old/new writers, WAL content,
  retention, rollback, injected partial apply/recovery, CLI output, and
  external-protocol conformance.
- [ ] Documentation clearly warns that bidirectional edits to the same
  pre-existing mutable record require manual intervention.

## Execution Strategy

### Wave 1 (sequential foundation)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — stateful merge contract (+2), multi-module schema fixtures (+1) | engineer-standard / high | Implement exact-schema loading, immutable planning, table rules, conflicts, and dry-run reports without live mutation. |

### Wave 2 (after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 5 — stateful recovery (+2), cross-database orchestration (+2), nondeterministic concurrency tests (+1) | engineer-complex / high | Implement safe write locking, preimage verification, snapshots, transactional apply, recovery, rollback, and retention. |

### Wave 3 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 3 — public CLI/automation contract (+2), CI/docs surface (+1) | engineer-standard / high | Publish direct CLI forms, stable reports/exit codes, compatibility regression coverage, and operator documentation. |

### Wave 4 (after Group 3 and cross-wish dependency)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — cross-repo protocol conformance (+1), CI/integration gate (+1), prior integration dependency (+1) | engineer-standard / high | Consume the finalized LibreSBX protocol in Genie and prove configured host/guest automation without changing LibreSBX-owned coordinator artifacts. |

## Execution Groups

### Group 1: Exact-schema merge planner

**Goal:** Produce a deterministic, independently testable reconciliation plan
without mutating either input.

**Deliverables:**
1. Add immutable database-image, logical-row, conflict, change, and report
   values plus exact current-schema and `user_version` validation.
2. Implement keyed-table, dependency-edge, and semantic-stage-event planning
   for bidirectional and directional modes.
3. Add temporary-copy integrity/foreign-key validation, canonical same-file
   detection, dry-run, and bounded hostile-input diagnostics.

**Acceptance Criteria:**
- [ ] Unit fixtures cover every current table, nullable field, constraint,
  schema object, and supported pragma relevant to compatibility.
- [ ] Disjoint changes, identical rows, destination-only rows, source-wins
  directionality, dependency unions, semantic history deduplication, and local
  ID reallocation produce deterministic plans.
- [ ] Same-key mutable differences conflict only in bidirectional mode;
  uniqueness/referential ambiguity and schema mismatch fail without a plan.
- [ ] Corrupt, oversized, symlinked/unacceptable, or canonically identical
  inputs receive bounded deterministic results without mutation.

**Validation:**
```bash
bun test tests/unit/db-reconciliation-planner.test.ts
```

**depends-on:** none

---

### Group 2: Transactional apply, snapshots, and rollback

**Goal:** Apply a valid plan with bounded concurrency and recoverable
multi-database failure behavior.

**Deliverables:**
1. Add deterministic canonical-path advisory and SQLite write-lock acquisition,
   planned-preimage revalidation, transactional application, and post-write
   integrity/reopen verification.
2. Add SQLite backup-API snapshot generations and manifests, immediate
   partial-failure recovery, explicit rollback, and `--keep-snapshots`.
3. Add injected-failure and real-concurrency tests including WAL-mode inputs
   and older writers that ignore the advisory lock.

**Acceptance Criteria:**
- [ ] No code path renames, replaces, unlinks, or copies bytes over a live
  database, WAL, or SHM file.
- [ ] Both inputs are locked and preimages revalidated before the first write;
  lock order cannot deadlock and all waits are bounded.
- [ ] Every destination has a validated backup before writing; partial apply
  restores only expected attempted postimages and reports complete, partial, or
  uncertain recovery truthfully.
- [ ] Rollback validates a complete generation, snapshots current state,
  checks preimages, restores through SQLite's backup API, and remains
  recoverable if interrupted.
- [ ] Retention prunes only oldest complete generations after success and
  implements default three, arbitrary nonnegative `N`, and `N=0` semantics.
- [ ] Older-writer races during plan, commit, immediate recovery, and rollback
  either serialize safely or fail within the documented SQLite busy bound.

**Validation:**
```bash
bun test tests/unit/db-reconciliation-apply.test.ts \
  tests/integration/db-reconciliation-concurrency.test.ts
```

**depends-on:** group-1

---

### Group 3: Standalone CLI and compatibility contract

**Goal:** Make reconciliation usable and supportable in direct automation
without waiting for LibreSBX integration.

**Deliverables:**
1. Add bidirectional, `--from/--into`, `--dry-run`, rollback, snapshot
   selection/retention, JSON, timeout, and help surfaces to the Genie CLI.
2. Define stable exit categories and sanitized human/JSON reports for no-op,
   changed, conflict, operational failure, and recovery uncertainty.
3. Document merge limits and recovery operations; prove unchanged schema and
   interoperability with every existing database-reading/mutating surface.

**Acceptance Criteria:**
- [ ] Invalid or ambiguous command forms fail before database mutation with
  actionable help; direct forms work from automation without prompts.
- [ ] Reports enumerate table-level counts and conflict identities without
  echoing arbitrary titles, notes, or corrupt database bytes.
- [ ] Existing task, board, export, and MCP tests pass against fresh,
  reconciled, and rolled-back databases with identical schema fingerprints.
- [ ] Operator docs explain source authority, conservative two-way conflicts,
  no deletion propagation, snapshot location, rollback, retention, busy
  behavior, and recovery states.
- [ ] No package version or duplicate version claim changes.

**Validation:**
```bash
bun test tests/cli/db-reconciliation.test.ts \
  tests/integration/db-reconciliation-compatibility.test.ts
bun run lint
bun run typecheck
```

**depends-on:** group-2

---

### Group 4: LibreSBX protocol consumption

**Goal:** Connect the independently shipped Genie command to LibreSBX's
tool-neutral sync hook without duplicating LibreSBX ownership.

**Deliverables:**
1. Consume the finalized protocol-v1 JSON/argv/environment contract in Genie's
   command and use its validated provider/project identities to locate and
   transport the guest database.
2. Add Genie-side protocol fixtures for explicit and lifecycle reasons,
   idempotency, concurrency across guests sharing one host database, bounded
   failures, and forward-compatible unknown fields.
3. Add configuration documentation showing how an operator registers the
   installed Genie executable through LibreSBX's host-owned sync configuration.

**Acceptance Criteria:**
- [ ] Group starts only after `extensible-sync-integrations` publishes and
  validates the exact protocol; it does not modify LibreSBX's config, runner,
  coordinator, lifecycle, or adapter fixture.
- [ ] Fixed `EXECUTABLE sync` invocation with protocol JSON reconciles the
  host and selected guest database and remains idempotent at explicit,
  post-workload, and pre-destructive boundaries.
- [ ] Guest-derived paths, names, corrupt databases, conflicts, timeouts, and
  concurrent guests produce bounded nonzero results without host-state loss.
- [ ] Protocol unknown fields are ignored, unsupported versions fail closed,
  and diagnostics satisfy both projects' trust-boundary requirements.

**Validation:**
```bash
bun test tests/integration/libresbx-sync-protocol.test.ts
```

**depends-on:** group-3, extensible-sync-integrations

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] Two forked copies with disjoint state converge bidirectionally and remain
  idempotent; same-key divergent edits conflict without mutation.
- [ ] One-way merge writes only the destination and preserves destination-only
  state while applying source authority.
- [ ] Concurrent writers, WAL content, injected partial failure, rollback, and
  every retention count preserve integrity and truthful recovery status.
- [ ] Current Genie task/board/export/MCP behavior and schema remain unchanged.
- [ ] When the external dependency ships, a real LibreSBX host/guest run
  invokes Genie at explicit and automatic lifecycle sync boundaries.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Two database transactions cannot commit as one atomic filesystem operation. | High | Hold both write locks, snapshot both, apply deterministically, and restore expected partial postimages through backup API with truthful recovery status. |
| Older Genie writers do not honor the new advisory lock. | High | SQLite write locks and bounded busy behavior remain authoritative; revalidate preimages under those locks. |
| Future schemas change merge meaning. | Medium | Require the exact supported schema/user version and add explicit rules in future releases rather than migrating here. |
| Conservative two-way rules may require manual work for common same-task edits. | Medium | Document it prominently; reconsider ancestry state only after measured conflicts justify added durable state. |
| The LibreSBX protocol may change before its wish ships. | Medium | Keep Group 4 blocked on the reviewed implemented protocol and do not guess from draft details. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

---

## Files to Create/Modify

```text
# automagik/genie implementation repository; exact existing registry paths
# are resolved during Group 1 repository inspection.
src/**/db-reconciliation*.ts
src/**/cli*.ts
tests/unit/db-reconciliation-planner.test.ts
tests/unit/db-reconciliation-apply.test.ts
tests/cli/db-reconciliation.test.ts
tests/integration/db-reconciliation-concurrency.test.ts
tests/integration/db-reconciliation-compatibility.test.ts
tests/integration/libresbx-sync-protocol.test.ts
docs/database-reconciliation.md

# libresbx owns only this planning record in this wish.
.genie/brainstorms/genie-database-reconciliation/DRAFT.md
.genie/brainstorms/genie-database-reconciliation/DESIGN.md
.genie/wishes/genie-database-reconciliation/WISH.md
.genie/INDEX.md
```
