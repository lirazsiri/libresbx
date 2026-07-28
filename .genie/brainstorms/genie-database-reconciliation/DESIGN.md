# Design: Genie database reconciliation

| Field | Value |
|-------|-------|
| **Slug** | `genie-database-reconciliation` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |

## Problem

Genie task state lives in an ignored per-repository SQLite database, so host
and sandbox copies can diverge without Git carrying completed work, claims,
dependencies, or stage history between them. Automation needs to reconcile
compatible changes in either one or both directions without silently choosing
a winner when both copies changed the same logical record.

## Scope

### IN

- A Genie-owned, dependency-free database reconciliation command that can ship
  and run independently of LibreSBX.
- Bidirectional merge that updates both databases when their rows are
  compatible.
- Directional merge that updates only a selected destination while preserving
  destination-only records.
- Conservative, table-aware conflict detection for the current Genie schema.
- Transaction-consistent pre-write snapshots, explicit rollback, and bounded
  snapshot retention controlled by an option.
- Exact-schema compatibility checks without adding or changing database
  tables, columns, indexes, triggers, or pragmas relied on by existing Genie.
- Idempotency, concurrency serialization, dry-run reporting, actionable exit
  codes, focused tests, and Genie command documentation.

### OUT

- A generic SQLite merge engine or schema-migration framework.
- Last-writer-wins conflict guessing for two independently edited rows.
- Synchronizing git-tracked Genie lifecycle documents; Git remains their
  transport.
- Background synchronization, a daemon, remote/network transport, or live
  shared writable database mounts.
- Deletion propagation, a conflict editing UI, or automatic lifecycle-policy
  changes.
- LibreSBX-owned knowledge of Genie tables or merge semantics.
- A second external-hook adapter, lifecycle coordinator, configuration format,
  or automatic integration path owned by this design.

## Approach

Add the reconciliation command, planner, snapshot/rollback implementation, and
focused database tests to the Genie package/repository, whose current schema
and mutation semantics are the contract. That standalone Genie artifact can
ship independently.

LibreSBX automatic invocation is a separate, dependent integration. The
approved `extensible-sync-integrations` wish owns LibreSBX's host configuration,
protocol-v1 adapter contract and example artifact, general synchronization
coordinator, runtime envelope, and explicit and automatic lifecycle call
sites. Once that wish is delivered, a host-configured external adapter may
invoke the installed Genie command. This design neither duplicates that
adapter/coordinator nor blocks the standalone Genie release on LibreSBX work.

The command accepts two explicit database paths. `merge A B` plans one
bidirectional result and writes both databases; `merge --from SOURCE --into
DESTINATION` plans a directional result and writes only the destination.
`--dry-run` performs the full validation and merge plan without snapshots or
writes. Machine-readable output and distinct success, conflict, operational
failure, and partial-recovery exit categories make both forms suitable for
automation.

Before planning, the command opens transaction-consistent SQLite views and
requires both complete `sqlite_schema` definitions and `PRAGMA user_version`
to match the supported Genie schema. It uses explicit rules for that schema:

- For keyed mutable tables (`tasks`, `boards`, `wish_groups`, and `meta`),
  missing keys are additions and byte-for-byte equal rows are already
  converged. A same-key differing row is a conflict in bidirectional mode,
  because two endpoints alone cannot prove ancestry. In directional mode the
  source row is authoritative for that key.
- `task_dependencies` is a set of edges and is unioned.
- `stage_log.id` is local storage identity. Events are compared by
  `(task_id, stage, note, created_at)`; missing semantic events are inserted
  with destination-local IDs so harmless integer collisions do not lose
  history.
- Destination-only rows are preserved in both modes. Deletions are not
  inferred from absence.
- Unique-key collisions, dangling references, incompatible meta/schema state,
  and any result that fails SQLite integrity checks are conflicts or
  operational failures, never guessed resolutions.

The planner records a stable logical preimage identity for each
transaction-consistent input view and validates each proposed result in a
temporary SQLite database. The temporary database is validation-only: it is
never renamed, copied, or otherwise installed over a live database or its
`-wal`/`-shm` files.

Before any mutating sync, the command acquires stable advisory locks in
canonical-path order, then bounded SQLite write locks on both live input
databases, including the source in directional mode. Under those write locks
it rereads the complete schema and logical preimage identity and aborts or
replans if either differs from the planned preimage. It then creates every
pre-write snapshot through SQLite's backup API and records one generation
manifest; a bidirectional generation contains both preimages. The command
replays the already validated logical row plan directly into each destination
with SQLite transactions, in foreign-key order, and runs
`foreign_key_check`, `integrity_check`, and read verification before commit.
Current Genie commands remain compatible with the unchanged schema. Older
Genie binaries do not honor the advisory lock, but their writes still contend
with the held SQLite write locks and receive the bounded SQLite busy outcome.

An ordinary apply failure rolls back the live SQLite transactions. If a
multi-database commit is partial or uncertain, recovery retains the advisory
locks, reacquires bounded SQLite write access to both databases in canonical
order, verifies that each live identity is an expected preimage or attempted
postimage, and restores already committed destinations from their snapshots
through SQLite's backup API. It refuses to overwrite an unexpected intervening
write and reports incomplete recovery without claiming convergence. No sync or
recovery path replaces, renames, unlinks, or copies a live database, WAL, or
shared-memory file at the filesystem layer.

`rollback` validates one selected complete generation, plans the restoration,
then uses the same two-database lock and preimage-verification protocol. It
first snapshots the current destination state, making rollback itself
recoverable, and restores snapshot contents only through SQLite's backup API.
After a successful sync or rollback, complete generations older than
`--keep-snapshots N` are pruned; the default is three. `N=0` explicitly
disables retained undo generations but does not skip the temporary pre-write
backup needed for same-operation failure recovery. Incomplete, corrupt, or
currently selected generations are never silently treated as valid rollback
points.

Alternatives considered:

1. Timestamp or last-writer-wins two-way merge is smaller but can silently
   erase independent edits and wall-clock order is not ancestry.
2. Persisting common-ancestor rows or tombstones would support field-wise
   merges and deletion propagation, but violates the no-schema-change
   constraint and creates migration state.
3. Implementing the merge inside LibreSBX couples it to Genie's private schema
   and duplicates ownership of locking and compatibility.
4. Copying whichever whole database looks newer loses legitimate changes from
   the other endpoint.

## Simplicity Case

- **Simplest complete design:** One Genie command with two merge modes, a
  conservative table-specific planner, SQLite transactions/backups, and a
  bounded local snapshot directory.
- **Added machinery:** Table-specific rules are required to distinguish safe
  unions from conflicts; a pair manifest is required to roll back both sides
  of a bidirectional write; one retention option is explicitly requested.
- **Deferred until measured:** Common-ancestor sidecars, tombstones, field-wise
  merges, interactive conflict resolution, compression, and remote transport
  require a demonstrated conflict or scale that this conservative version
  cannot handle.
- **Complexity removed:** No daemon, generic merge DSL, migration, schema
  addition, retry queue, network protocol, or automatic deletion.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Genie owns the standalone reconciliation command; the approved `extensible-sync-integrations` wish exclusively owns LibreSBX adapter/coordinator and lifecycle wiring. | The schema owner can preserve compatibility without duplicating LibreSBX's already-approved integration artifacts. |
| 2 | Bidirectional same-key differences conflict; directional source rows win. | This automates provably safe unions while giving one-way automation explicit, predictable authority. |
| 3 | Absence never propagates deletion. | The current schema has no tombstone or ancestry that distinguishes deletion from an older copy. |
| 4 | Stage history is deduplicated by semantic event, not autoincrement ID. | Forks can allocate the same local integer to distinct append-only events. |
| 5 | Validate exact supported schema and keep it unchanged. | The user requires backward compatibility and no schema change; future schemas must define their own merge rules. |
| 6 | Snapshot every destination before writing and retain three generations by default. | Recovery is required, while a small bounded default meets the stated low undo demand. |
| 7 | A pair manifest is the rollback unit for bidirectional sync. | Restoring only one side of a two-destination operation would recreate divergence unpredictably. |
| 8 | Verify planned preimages while holding SQLite write locks on both inputs, and apply or restore only through SQLite transactions or the backup API. | These off-the-shelf primitives include committed WAL state and avoid corrupting a live database by replacing files behind SQLite. |
| 9 | Standalone Genie delivery is independent; LibreSBX automatic invocation depends on `extensible-sync-integrations`. | The command is useful on its own, while configuration, protocol, coordination, and lifecycle execution remain one LibreSBX-owned integration. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A bidirectional multi-database commit can become partial or uncertain. | High | Hold write locks on both after verifying preimages, snapshot through SQLite, apply through transactions, and restore expected partial postimages only through the backup API; never replace live files. |
| 2 | An older Genie process writes during planning, commit, or restoration. | High | Reverify both preimages under bounded SQLite write locks before mutation; SQLite locks, rather than only the new advisory lock, exclude the older writer during apply and backup-API restore, and unexpected intervening identities block overwrite. |
| 3 | Autoincrement history IDs collide after a fork. | Medium | Treat IDs as local and allocate new destination IDs for distinct semantic events. |
| 4 | Foreign keys or unique constraints make merge order unsafe. | High | Apply in schema dependency order and validate foreign keys, integrity, and readability before the live transaction commits. |
| 5 | Snapshot pruning removes the only recovery point. | High | Prune only complete validated generations after success and never prune the selected/current recovery generation. |
| 6 | A future Genie schema changes semantics. | Medium | Require the exact supported schema and fail without migration or guessing. |
| 7 | Host and guest paths may refer to the same database. | Medium | Canonicalize identities and return an idempotent no-op rather than taking duplicate locks or snapshots. |

## Success Criteria

- [ ] Disjoint host and guest task, dependency, and history changes converge in
  both databases, and a second bidirectional run reports no changes.
- [ ] A same-key differing mutable row in bidirectional mode reports a
  structured conflict and leaves both database files logically unchanged.
- [ ] Directional mode applies the source version of same-key rows, adds
  source-only state, preserves destination-only state, and never writes the
  source.
- [ ] Harmless `stage_log.id` collisions preserve both distinct events with
  valid destination-local IDs; identical events are not duplicated.
- [ ] Unsupported or unequal schema, changed planned preimage, invalid foreign
  keys, integrity failure, uniqueness collision, busy timeout, and injected
  transaction/commit failure never claim convergence and report whether
  restoration completed.
- [ ] Every mutating run snapshots each destination before its first write;
  `rollback` restores a selected complete generation, and successful pruning
  retains exactly the configured newest generation count.
- [ ] `--keep-snapshots 0` retains no completed undo generations but still
  permits same-operation restoration if a write or commit fails.
- [ ] Snapshot creation uses SQLite's backup API so committed WAL content is
  included; snapshots and validation-only temporary results pass integrity and
  foreign-key checks.
- [ ] Mutating sync and rollback hold SQLite write locks on both live inputs,
  reverify planned preimages before the first mutation, and apply or restore
  only through SQLite transactions or the backup API; tests prove no live
  database, WAL, or shared-memory file is replaced at the filesystem layer.
- [ ] A test starts an older Genie writer that ignores advisory locks during
  commit and during failure restoration; it receives a bounded busy result (or
  completes only outside the locked interval), and no intervening write is
  overwritten by recovery.
- [ ] The live Genie schema is byte-for-byte unchanged by the feature, and
  current Genie task/board commands can read and update a reconciled or
  restored database.
- [ ] Dry-run performs complete validation and planning without creating a
  snapshot or writing either database.
- [ ] Canonically identical input paths are an idempotent no-op, concurrent
  invocations serialize or fail within the documented bound, and reports use
  stable automation exit categories.
- [ ] Standalone Genie focused tests cover bidirectional, directional,
  conflict, idempotency, concurrent and older-writer invocation, snapshot
  retention, rollback, recovery failure, and hostile/corrupt input.
- [ ] Dependent integration criterion: after the approved
  `extensible-sync-integrations` wish ships, its LibreSBX-owned configured
  adapter/coordinator proof invokes the standalone Genie command at explicit
  and automatic lifecycle boundaries without adding Genie schema knowledge or
  a second reconciliation implementation to LibreSBX.

## Next Step

After an independent design review returns SHIP, persist the evidence below
and verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `5adc800df3b46668f4a0e15530b3bd0545d55f85fff2356e5a5f913aaf4419d4`
- **Reviewer:** /root/design_review
- **Reviewed at:** 2026-07-28T10:17:56.000Z
<!-- genie-design-review:end -->
