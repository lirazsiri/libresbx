# Design: Genie database reconciliation

| Field | Value |
|-------|-------|
| **Slug** | `genie-database-reconciliation` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |
| **Implementation repository** | `https://github.com/automagik-dev/genie.git` |
| **Base** | `614e472c43977c3c122f1ea0410b3338f2a8f063` (`main`, `5.260727.12`) |
| **Implementation branch** | `feature/genie-database-reconciliation` in a dedicated external `git gtr` worktree |

## Problem

Genie task state lives in an ignored per-repository SQLite database, so host
and sandbox copies can diverge without Git carrying completed work, claims,
dependencies, or history between them. Automation needs to reconcile
compatible changes without guessing when both copies changed one logical
record.

## Grounded repository contract

The confirmed database and command integration points are:

- `src/lib/v5/genie-db.ts`
- `src/lib/v5/sqlite-open.ts`
- `src/lib/v5/task-state.ts`
- `src/term-commands/v5-task.ts`
- `src/genie.ts`

Tests live beside modules. New implementation is limited to
`src/lib/v5/db-reconciliation.ts`,
`src/lib/v5/db-reconciliation.test.ts`,
`src/lib/v5/db-sync-snapshots.ts`,
`src/lib/v5/db-sync-snapshots.test.ts`,
`src/term-commands/v5-db-sync.ts`,
`src/term-commands/v5-db-sync.test.ts`, `src/genie.ts`,
`docs/database-reconciliation.md`, and `README.md` only if a documentation
index entry is required. The real gates are `bun test`, `bun run lint`,
`bun run typecheck`, `bun run dead-code`, and `bun run check`.

## Scope

### IN

- A Genie-owned standalone reconciliation command that ships without
  LibreSBX.
- Bidirectional conservative merge and source-authoritative directional merge.
- Exact-current-schema rules for all eight user tables.
- Consistent serialized prewrite snapshots, transactional immediate recovery,
  explicit pair rollback, and configurable retention.
- Bounded locking, preimage verification, dry-run, stable automation output,
  focused tests, and operator documentation.
- Compatibility with the normal current Genie database open path and CLI.

### OUT

- LibreSBX protocol parsing, adapter/configuration artifacts, coordinator or
  lifecycle wiring, and cross-project integration tests.
- A generic merge engine, last-writer-wins guessing, ancestry state,
  tombstones, inferred deletion, or schema migration.
- Background work, a daemon, network transport, retry state, interactive
  conflict editing, or a live shared writable database.
- Any feature-created table, column, index, trigger, pragma, or version bump.

This wish depends on nothing. A future, separately reviewed integration wish
may depend on both the shipped Genie feature and LibreSBX's approved
`extensible-sync-integrations` wish; this design neither creates nor
pre-implements that follow-on.

## Approach

### Exact schema and merge rules

Open both inputs read-only for planning and compare a normalized structural
schema fingerprint, not raw `sqlite_schema` text or column order. The
fingerprint contains `user_version`; each required named column's normalized
type, not-null, default, and primary-key attributes sorted by table/column name
independently of `cid`; normalized `foreign_key_list`; and normalized
`index_list`/`index_xinfo` uniqueness, origin, partial, expression, and column
semantics. Known `CHECK` constraints are normalized from table DDL where
parsing is unambiguous and are otherwise exercised against an isolated
`Database.deserialize()` planning copy. All feature reads and writes use
explicit named column lists.

The confirmed user tables are `boards`, `hire_roster`, `meta`, `stage_log`,
`task_dependencies`, `task_events`, `tasks`, and `wish_groups`.
The inventory is closed: exactly those eight user tables, exactly the
supported named columns and normalized attributes per table, and exactly the
expected non-internal indexes, uniqueness rules, foreign keys, and constraints
are accepted. Any additional user table, column, index, view, trigger, virtual
table, or other non-internal `sqlite_schema` object is rejected. SQLite-owned
internal objects such as `sqlite_sequence` are allowed only when implied by
the supported schema; they are neither executed nor treated as user schema.
Rejecting every trigger before planning prevents guest-defined SQL from
executing when reconciliation later writes live tables.

`PRAGMA user_version` remains `1`, but it is insufficient by itself because
`tasks` and `boards` have gained nullable columns without a version change.
Fresh databases and every supported additive-history fixture, after opening
through Genie's normal current open path, must produce the same accepted
fingerprint. An unnormalized or unsupported shape fails with an actionable
instruction to use that path before retrying. A fixture with any extra table,
column, index, view, trigger, virtual table, or other non-internal object must
fail before logical planning or mutation-authority acquisition.
Reconciliation performs no normalization and creates no schema object.

The planner records a stable logical digest of each transaction-consistent
preimage and applies these rules:

- `boards`, `tasks`, `wish_groups`, and `hire_roster` are keyed mutable
  tables. A missing row is an addition and an equal row is converged.
  Bidirectional same-key differences conflict because two endpoints do not
  prove ancestry. Directional mode treats the source row as authoritative.
- `task_dependencies` is a set of dependency edges and is unioned.
- `task_events` and legacy `stage_log` are append-only semantic multisets.
  Each event occurrence is identified by all semantic non-ID columns. For
  every semantic value, bidirectional planned count is
  `max(left_count, right_count)` and directional destination planned count is
  `max(destination_count, source_count)`. Missing occurrences receive
  destination-local IDs. This preserves append-only destination history and
  makes repeated sync idempotent.
- `meta` is key-specific. The pinned writer emits
  `stage_log_backfill_v1` as a decimal timestamp. Equal valid values converge;
  one valid present marker fills a missing marker only after the merged
  `task_events`/`stage_log` contents satisfy the current backfill invariant.
  When both valid markers differ and that invariant holds, bidirectional mode
  deterministically chooses the numerically smaller timestamp, allowing
  independently normalized forks to converge. Directional mode may choose the
  source marker only when the same invariant holds. Invalid decimal markers
  or an invariant failure conflict. An unknown meta key adds when absent and
  converges when equal; differing values conflict bidirectionally and follow
  explicit source authority directionally.
- Destination-only rows remain in both modes. Absence never propagates
  deletion. Unique collisions, dangling references, corrupt state, or failed
  integrity checks stop rather than guess.

Dry-run completes schema validation, planning, conflict detection, and logical
result validation without locks that mutate state, snapshots, or writes.

### Locking and live mutation

Acquire stable advisory locks and bounded SQLite write locks on both live
inputs in canonical identity order, including the source in directional mode.
Under those locks, recompute the accepted structural fingerprint and logical
preimage digests. Abort or replan before snapshots if either preimage changed.

Apply the validated logical plan through transactions on the live `bun:sqlite`
`Database` handles in dependency-safe order. Run foreign-key, integrity, and
logical postimage checks before commit. An ordinary failure rolls back. An
older Genie writer may ignore the advisory lock, but it still contends with
SQLite's write locks and must finish before preimage fixation or receive the
bounded busy result. No path replaces, copies, renames, or unlinks a live
database, WAL, or SHM file.

### Executable snapshot and restore contract

The confirmed `bun:sqlite` primitive is `Database.serialize()` and
`Database.deserialize()`; there is no assumed backup API. While both live
write locks are held, serialize each destination to consistent prewrite bytes.
Validate the bytes, complete schema, logical digest, and integrity by
deserializing them into an isolated database. Snapshot bytes are recovery
inputs only. Restore reads their logical table contents and writes those
contents through transactions on live handles.

The default snapshot root is
`<dirname(first-destination-db)>/sync-snapshots`. In directional mode the sole
destination is first; in bidirectional mode the first positional database is
first. An explicitly configured root overrides the default.

Each generation ID names a directory whose manifest records:

- manifest format version `1` and reconciliation operation version;
- generation ID;
- canonical database identity;
- operation role and recorded path for each destination;
- logical preimage and planned postimage digest for each destination;
- serialized snapshot hash;
- `created_at`;
- generation state.

Publication order is exact: write payloads and a provisional manifest in a
root-local staging directory; fsync every payload; write the complete manifest
containing all final hashes; fsync that complete manifest; fsync the staging
directory; rename the staging directory to its final generation name; fsync
the snapshot root. Only that published complete manifest is a recovery or
rollback input. Incomplete staging directories are ignored and safely cleaned
on the next successful operation. Atomic rename is never used on a live SQLite
artifact.

A bidirectional operation produces one unresolved complete pair generation
before either destination commit. Before any later mutating operation, acquire
both path locks and inspect the most recent unresolved complete generation.
Classify each current logical digest against that destination's recorded
preimage and planned postimage:

- both postimages: persist state `converged`;
- one preimage and one postimage: transactionally restore the postimage side
  to its preimage, then persist state `recovered`;
- both preimages: perform no database write and persist state `recovered`;
- any other digest: persist state `uncertain`, require manual action, and
  overwrite nothing.

For a one-destination operation, postimage means `converged`, preimage means
`recovered` without a write, and any other digest means `uncertain`.
Immediate same-process recovery uses exactly this classifier. Each sidecar
state transition uses an atomic manifest rewrite: write and fsync the
replacement manifest, rename it over the manifest, then fsync the generation
directory. No new mutating work starts while an unresolved or uncertain
generation remains.

`rollback GENERATION` is an explicit user action, not crash recovery. After
canonical target/manifest validation, it snapshots arbitrary current state
into a new complete generation, then may intentionally restore the selected
older generation regardless of current logical digest. It restores both
logical images transactionally and reports user rollback rather than
`recovered`.

After success, retain the newest `--keep-snapshots N` complete generations;
the default is three. With `N=0`, create and validate a complete generation in
process-temporary storage for same-process recovery, then remove it before
successful exit. The option explicitly waives crash recovery and rollback
from a later process.

## Alternatives considered

1. Whole-file copying or replacement is unsafe with live WAL/SHM state.
2. A nonexistent backup API cannot be the implementation contract; the
   confirmed serialize/deserialize primitives plus live transactions suffice.
3. Last-writer-wins loses independent edits without ancestry.
4. Adding tombstones or base state violates the no-schema-change requirement.
5. Including LibreSBX protocol work would couple two independently shippable
   wishes and duplicate its adapter/coordinator ownership.
6. Exact multiset ancestry cannot distinguish two forks independently adding
   byte-identical semantic events. Preserving both would require snapshot/base
   ancestry or manual input, which is out of scope.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Implement from the pinned Genie commit on a dedicated external `git gtr` branch. | Execution must target the verified repository rather than guessed paths. |
| 2 | The standalone wish has no LibreSBX dependency or integration group. | A future integration wish can depend on both shipped prerequisites without blocking this feature. |
| 3 | Compare a closed normalized structural fingerprint: exactly eight tables, supported named columns, and expected non-internal schema objects only. | Raw DDL/order is not semantic, but accepting extra objects would broaden behavior and could execute guest triggers during writes. |
| 4 | Mutable rows conflict bidirectionally and source wins directionally; absence never deletes. | This is conservative without requiring ancestry. |
| 5 | Dependency edges are a set; both history tables use maximum semantic occurrence counts with local IDs. | `max` preserves append-only destination history and idempotency without inventing ancestry. |
| 6 | Require decimal `stage_log_backfill_v1` timestamps and converge valid bidirectional markers to the smaller value after invariant validation. | Independently normalized forks then converge deterministically while invalid metadata remains a conflict. |
| 7 | Serialize consistent snapshots, deserialize to validate, and restore logical rows through live transactions. | These are the confirmed Bun/SQLite primitives and avoid live-file replacement. |
| 8 | Manifest v1 records preimages and planned postimages and follows the exact payload/manifest/fsync/rename order. | Durable classification on the next invocation is deterministic. |
| 9 | `N=0` provides same-process recovery only and waives crash/later rollback. | Zero retention cannot truthfully promise durable recovery. |
| 10 | Crash recovery classifies only recorded pre/post digests; explicit rollback may restore an older generation after snapshotting arbitrary current state. | Automatic repair must never overwrite unrelated state, while intentional rollback has different user authority. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A pair apply becomes partial or uncertain. | High | Classify current digests against manifest v1 pre/post values and restore only a recorded post side. |
| 2 | Crash occurs at any generation publication or apply cut-point. | High | Follow the exact durability order, inspect the newest unresolved complete generation first, and test every cut-point. |
| 3 | Older writers ignore advisory locks. | High | SQLite write locks, preimage revalidation, and bounded busy behavior remain authoritative during apply and restore. |
| 4 | Schema normalization accidentally accepts an extra user object. | High | Enforce the closed table/column/index/constraint inventory before planning or locks; reject all views, triggers, virtual tables, and other non-internal objects. |
| 5 | Retention removes needed recovery. | High | Prune only complete non-selected generations after success; document the explicit `N=0` waiver. |
| 6 | Future schema changes semantics. | Medium | Fail exact-current validation and require new reviewed table rules. |
| 7 | Independent forks add byte-identical event occurrences. | Medium | Use maximum counts and document unavoidable undercount; ancestry/manual resolution is explicitly out. |

## Success Criteria

- [ ] All eight tables are exercised: keyed mutable `boards`, `tasks`,
  `wish_groups`, `hire_roster`; set-valued `task_dependencies`; multiset
  `task_events` and `stage_log`; key-specific `meta`.
- [ ] Disjoint state converges bidirectionally and is idempotent; same-key
  mutable differences conflict without mutation.
- [ ] Directional mode uses source authority for shared mutable and unknown
  meta keys, adds source-only state, preserves destination-only state, and
  never writes the source.
- [ ] For each history semantic value, bidirectional count is
  `max(left_count,right_count)` and directional count is
  `max(destination_count,source_count)` with destination-local IDs; repeated
  sync is idempotent and the identical-independent-addition undercount is
  documented.
- [ ] Valid decimal `stage_log_backfill_v1` markers fill missing values only
  after the invariant holds; differing bidirectional markers converge to the
  numerically smaller value; invalid/invariant-failing values conflict.
- [ ] Normalized fingerprint tests cover `user_version`, sorted named column
  attributes, foreign keys, index semantics, and CHECK constraints. Fresh and
  every supported additive-history fixture after normal open share the
  accepted fingerprint; reconciliation never normalizes schema.
- [ ] The accepted inventory is exactly eight named user tables, their exact
  supported named columns, and expected non-internal indexes/uniqueness/
  constraints. Extra columns, tables, indexes, views, triggers, virtual tables,
  and all other non-internal objects fail before planning or mutation locks.
- [ ] SQLite internal objects are accepted only when implied by the supported
  schema and are never executed or modeled as user schema; a trigger fixture
  proves guest-defined SQL cannot execute during reconciliation writes.
- [ ] Every reconciliation read and write names columns explicitly.
- [ ] Both live inputs are write-locked in canonical order and preimages are
  revalidated before mutation; all waits are bounded.
- [ ] Prewrite bytes come from `Database.serialize()` under held locks and pass
  `Database.deserialize()`, schema, hash, digest, and integrity validation.
- [ ] Apply, immediate recovery, and rollback modify live databases only
  through transactions; no live DB/WAL/SHM file is copied, replaced, renamed,
  or unlinked.
- [ ] Manifest v1 records format/operation versions plus each destination's
  preimage and planned postimage; publication tests enforce payload fsync,
  complete-manifest write/fsync, staging-dir fsync, rename, then root fsync.
- [ ] Default snapshot root, generation ID, safe stale-staging cleanup, and
  atomic manifest state rewrites with file/directory fsync are tested.
- [ ] Crash tests at each snapshot-publication, first/second apply, manifest,
  recovery, rollback, and pruning cut-point expose no incomplete rollback
  generation and never claim false convergence.
- [ ] Default retention is three; arbitrary nonnegative `N` works; `N=0`
  preserves same-process recovery and explicitly provides no crash or
  later-process rollback.
- [ ] Before new mutation, next-invocation and immediate recovery classify the
  newest unresolved complete generation exactly as both-post converged,
  mixed restored-to-pre, both-pre recovered/no-write, or other
  uncertain/manual with no overwrite.
- [ ] Explicit pair rollback validates canonical targets/manifest, snapshots
  arbitrary current state into a new complete generation, intentionally
  restores the selected older generation regardless of current digest, and
  never labels that action crash recovery.
- [ ] An older Genie writer attempting a write during apply and during restore
  either completes outside the locked interval or receives bounded busy; its
  state is never overwritten unexpectedly.
- [ ] Prior and current task, board, checkout, status, done, export, and MCP
  database operations work against fresh, reconciled, and restored databases.
- [ ] Stable human/JSON results cover no-op, changed, conflict, operational
  failure, and partial/uncertain recovery; dry-run creates no snapshots or
  writes.
- [ ] Focused module tests and `bun test`, `bun run lint`,
  `bun run typecheck`, `bun run dead-code`, and `bun run check` pass.
- [ ] No LibreSBX protocol, adapter, coordinator, lifecycle artifact, or test
  is implemented by this wish.

## Next Step

An independent reviewer must review this amended design before wish execution.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `98ae3042c4c423dd1115cc3a4b84eee24ac724d0ebb26900ec97642e3a80ae8a`
- **Reviewer:** /root/design_review
- **Reviewed at:** 2026-07-28T10:45:33.000Z
<!-- genie-design-review:end -->
