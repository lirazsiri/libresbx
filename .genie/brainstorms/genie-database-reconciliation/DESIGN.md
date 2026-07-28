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

Open both inputs read-only for planning and require their complete
`sqlite_schema` to equal Genie's current complete schema. The confirmed user
tables are `boards`, `hire_roster`, `meta`, `stage_log`,
`task_dependencies`, `task_events`, `tasks`, and `wish_groups`.
`PRAGMA user_version` remains `1`, but it is insufficient by itself because
`tasks` and `boards` have gained nullable columns without a version change.
A stale same-version additive shape fails with an actionable instruction to
open and normalize the database through Genie's normal current open path
before sync. Reconciliation performs no normalization and creates no schema
object.

The planner records a stable logical digest of each transaction-consistent
preimage and applies these rules:

- `boards`, `tasks`, `wish_groups`, and `hire_roster` are keyed mutable
  tables. A missing row is an addition and an equal row is converged.
  Bidirectional same-key differences conflict because two endpoints do not
  prove ancestry. Directional mode treats the source row as authoritative.
- `task_dependencies` is a set of dependency edges and is unioned.
- `task_events` and legacy `stage_log` are append-only semantic multisets.
  Each event occurrence is identified by all semantic non-ID columns.
  Destination occurrence counts rise to the planned multiset count using new
  destination-local IDs; equal occurrences are not collapsed, and local ID
  collisions do not lose events.
- `meta` is key-specific. For `stage_log_backfill_v1`, equal values converge
  and a present completion marker may fill a missing marker only after the
  merged `task_events`/`stage_log` contents satisfy the current backfill
  invariant. Incompatible present marker values conflict. An unknown meta key
  adds when absent and converges when equal; differing values conflict
  bidirectionally and follow explicit source authority directionally.
- Destination-only rows remain in both modes. Absence never propagates
  deletion. Unique collisions, dangling references, corrupt state, or failed
  integrity checks stop rather than guess.

Dry-run completes schema validation, planning, conflict detection, and logical
result validation without locks that mutate state, snapshots, or writes.

### Locking and live mutation

Acquire stable advisory locks and bounded SQLite write locks on both live
inputs in canonical identity order, including the source in directional mode.
Under those locks, reread the exact schema and logical preimage digests. Abort
or replan before snapshots if either preimage changed.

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

- generation ID;
- canonical database identity;
- operation role and recorded path for each destination;
- logical preimage digest;
- serialized snapshot hash;
- `created_at`;
- generation state.

Write snapshots and a provisional manifest into a root-local staging
directory. Validate and fsync every file and the staging directory, mark the
manifest complete, then atomically rename only that sidecar directory into its
final generation name and fsync the root. Only a complete published manifest
is a rollback point. Incomplete staging directories are ignored and safely
cleaned on the next successful sync or rollback. Atomic rename is never used
on a live SQLite artifact.

A bidirectional operation produces one pair generation before either
destination commit. If a later commit is partial or uncertain, retain the
advisory locks, reacquire SQLite write locks on both inputs in canonical order,
and verify that each identity is the captured preimage or attempted postimage.
Restore only an expected changed destination by transactionally replacing its
logical contents from the validated serialized snapshot. An unexpected
intervening identity is never overwritten and yields truthful incomplete
recovery.

`rollback GENERATION` selects a complete pair generation. It locks both live
identities, verifies expected preimage/postimage relationships, snapshots the
current state first, and restores both logical images transactionally. The
current-state generation makes rollback itself recoverable.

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

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Implement from the pinned Genie commit on a dedicated external `git gtr` branch. | Execution must target the verified repository rather than guessed paths. |
| 2 | The standalone wish has no LibreSBX dependency or integration group. | A future integration wish can depend on both shipped prerequisites without blocking this feature. |
| 3 | Require all eight exact current tables and complete schema shape. | `user_version=1` does not distinguish stale additive `tasks`/`boards` shapes. |
| 4 | Mutable rows conflict bidirectionally and source wins directionally; absence never deletes. | This is conservative without requiring ancestry. |
| 5 | Dependency edges are a set; both history tables are semantic multisets with local IDs. | This preserves compatible additions and meaningful duplicate events. |
| 6 | Handle `stage_log_backfill_v1` explicitly and unknown differing meta values conservatively. | Backfill completion has known semantics; unknown metadata must not be guessed. |
| 7 | Serialize consistent snapshots, deserialize to validate, and restore logical rows through live transactions. | These are the confirmed Bun/SQLite primitives and avoid live-file replacement. |
| 8 | Publish only complete fsynced sidecar generations; default root is adjacent to the first destination. | Rollback discovery and crash behavior become deterministic. |
| 9 | `N=0` provides same-process recovery only and waives crash/later rollback. | Zero retention cannot truthfully promise durable recovery. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A pair apply becomes partial or uncertain. | High | Snapshot both first, check expected identities, and transactionally restore logical contents. |
| 2 | Crash occurs at any generation publication or apply cut-point. | High | Fsync and atomically publish sidecars only; ignore incomplete staging; test every cut-point. |
| 3 | Older writers ignore advisory locks. | High | SQLite write locks, preimage revalidation, and bounded busy behavior remain authoritative during apply and restore. |
| 4 | Same-version stale additive schema reaches planning. | High | Compare the complete schema read-only and direct users to the normal current open path for normalization. |
| 5 | Retention removes needed recovery. | High | Prune only complete non-selected generations after success; document the explicit `N=0` waiver. |
| 6 | Future schema changes semantics. | Medium | Fail exact-current validation and require new reviewed table rules. |

## Success Criteria

- [ ] All eight tables are exercised: keyed mutable `boards`, `tasks`,
  `wish_groups`, `hire_roster`; set-valued `task_dependencies`; multiset
  `task_events` and `stage_log`; key-specific `meta`.
- [ ] Disjoint state converges bidirectionally and is idempotent; same-key
  mutable differences conflict without mutation.
- [ ] Directional mode uses source authority for shared mutable and unknown
  meta keys, adds source-only state, preserves destination-only state, and
  never writes the source.
- [ ] Semantic multiset counts and destination-local IDs preserve duplicate
  events and harmless ID collisions in both history tables.
- [ ] `stage_log_backfill_v1` is propagated only when its invariant holds;
  incompatible marker and unknown differing bidirectional meta values conflict.
- [ ] Complete exact schema is checked read-only. A stale same-version
  nullable-column shape is rejected with normal-open normalization guidance,
  and reconciliation changes no schema object or `user_version`.
- [ ] Both live inputs are write-locked in canonical order and preimages are
  revalidated before mutation; all waits are bounded.
- [ ] Prewrite bytes come from `Database.serialize()` under held locks and pass
  `Database.deserialize()`, schema, hash, digest, and integrity validation.
- [ ] Apply, immediate recovery, and rollback modify live databases only
  through transactions; no live DB/WAL/SHM file is copied, replaced, renamed,
  or unlinked.
- [ ] Default snapshot root, generation ID, required manifest fields,
  staging/fsync/atomic sidecar completion, and safe stale-staging cleanup are
  executable and tested.
- [ ] Crash tests at each snapshot-publication, first/second apply, manifest,
  recovery, rollback, and pruning cut-point expose no incomplete rollback
  generation and never claim false convergence.
- [ ] Default retention is three; arbitrary nonnegative `N` works; `N=0`
  preserves same-process recovery and explicitly provides no crash or
  later-process rollback.
- [ ] Pair rollback selects a complete generation, snapshots current state,
  checks expected preimage/postimage identities, restores transactionally, and
  remains recoverable.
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

- **Verdict:** PENDING
- **Reviewed content SHA-256:** PENDING
- **Reviewer:** PENDING
- **Reviewed at:** PENDING
<!-- genie-design-review:end -->
