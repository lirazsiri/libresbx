# Brainstorm: Genie database reconciliation

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

Genie task state lives in an ignored per-repository SQLite database, so host
and sandbox copies can diverge without Git carrying completed work, claims,
dependencies, or stage history between them.

## Scope

### In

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
- Idempotency, concurrency serialization, dry-run reporting, and actionable
  automation exit codes.

### Out

- A generic SQLite merge engine or schema-migration framework.
- Last-writer-wins conflict guessing for two independently edited rows.
- Synchronizing git-tracked Genie lifecycle documents; Git remains their
  transport.
- Background synchronization, a daemon, remote/network transport, or live
  shared writable database mounts.
- Deletion propagation, conflict editing UI, or automatic lifecycle-policy
  changes.
- LibreSBX-owned knowledge of Genie tables or merge semantics.
- A second external-hook adapter, lifecycle coordinator, configuration format,
  or automatic integration path owned by this design.

## Chosen approach

Add the reconciliation command, planner, snapshots/rollback, and database
tests to the Genie package/repository, whose current schema and mutation
semantics are the contract. It can ship independently. LibreSBX configuration,
protocol-v1 adapter/example, general coordinator, runtime envelope, and
automatic lifecycle wiring remain owned by the approved
`extensible-sync-integrations` wish. This design does not duplicate those
artifacts; once that wish ships, a configured external adapter may invoke the
standalone Genie command.

The command compares two transaction-consistent SQLite views after validating
that their complete schemas match the supported Genie schema. For keyed
mutable tables, missing rows are additions and byte-for-byte equal rows are
already converged. In bidirectional mode, differing rows with the same logical
key are conflicts because two databases alone cannot prove which fields came
from the common ancestor. Append-only stage history is matched by semantic
content rather than its local autoincrement identifier, so harmless integer-ID
collisions can be reallocated. Dependency edges are set-unioned. Schema/meta
incompatibilities and uniqueness collisions abort without modifying either
live database.

Directional mode treats the source as authoritative for rows sharing a
logical key, adds source-only rows and edges, preserves destination-only rows,
and writes only the destination. It does not infer or propagate deletions.
The planner records both logical preimages and validates the proposed result in
a temporary SQLite database that is never installed over a live file.

Before mutation, the command takes advisory locks and bounded SQLite write
locks on both inputs in canonical-path order, then verifies that both schema
and logical preimages still match the plan. It snapshots every destination
through SQLite's backup API and replays the validated row plan directly into
live SQLite transactions. If a bidirectional commit is partial or uncertain,
it reacquires SQLite write access to both databases, refuses to overwrite an
unexpected identity, and restores expected committed postimages through the
backup API. An older Genie binary may ignore advisory locks, but it still
contends with SQLite's write locks during commit and restore. No path replaces,
renames, unlinks, or copies a live database or its WAL/shared-memory files.

`rollback` uses the same lock and preimage-verification protocol, snapshots the
current destinations, and restores a validated generation through SQLite's
backup API. Successful operations prune oldest complete generations beyond
`--keep-snapshots N`; the default is three, and zero disables retained
snapshots only when explicitly selected.

## Alternatives

1. **Timestamp/last-writer-wins two-way merge.** Smaller, but it can silently
   erase independent edits to different columns of one task and wall-clock
   ordering is not ancestry. Rejected.
2. **Persist row ancestry or tombstones in new Genie tables.** Enables richer
   three-way merges and deletion propagation, but violates the explicit
   no-schema-change requirement and adds migration/compatibility state.
   Rejected.
3. **Build the merge inside LibreSBX.** Couples LibreSBX to Genie's private
   schema and duplicates ownership of locking and compatibility. Rejected;
   the approved sync-hook protocol is the narrower integration point.
4. **Copy the whole newer database.** Easy but loses legitimate changes on
   the other side and cannot provide safe bidirectional reconciliation.
   Rejected.

## Simplicity gate

- **Simplest complete design:** one Genie command with two merge modes, a
  conservative table-specific planner, SQLite transactions/backups, and a
  bounded local snapshot directory.
- **Added machinery:** table-specific rules are required to distinguish safe
  unions from conflicts; a pair manifest is required to roll back both sides
  of a bidirectional write; one retention option is explicitly requested.
- **Deferred until measured:** common-ancestor sidecars, tombstones, field-wise
  merges, interactive conflict resolution, compression, and remote transport
  require a demonstrated conflict or scale that this conservative version
  cannot handle.
- **Complexity removed:** no daemon, generic merge DSL, migration, schema
  addition, retry queue, network protocol, or automatic deletion.

## Risks and mitigations

- A bidirectional multi-database commit can become partial or uncertain.
  Verify both preimages under SQLite write locks, snapshot with SQLite, mutate
  with transactions, and restore only expected partial postimages with the
  backup API; never replace live files.
- An older Genie process may write concurrently. SQLite write locks on both
  inputs exclude it during apply and restore even though it ignores advisory
  locks; surface bounded `SQLITE_BUSY`, and refuse recovery over an unexpected
  intervening identity.
- Autoincrement stage-log IDs can collide across forks. Treat the ID as local
  storage identity and deduplicate by the complete semantic event, allocating
  destination-local IDs for missing events.
- Foreign keys and unique constraints make insertion order significant. Build
  in schema dependency order and run `foreign_key_check`, `integrity_check`,
  and read verification before the live transaction commits.
- Snapshot pruning or rollback could remove the only recovery copy. Prune only
  complete, validated generations after successful convergence; never prune
  the generation currently being restored.
- Future Genie schema versions may change merge semantics. Fail with an
  unsupported-schema diagnostic rather than migrating or guessing.

## Acceptance criteria

- Disjoint host and guest task/dependency/history changes converge in both
  databases, and a second bidirectional run reports no changes.
- A same-key differing mutable row in bidirectional mode reports a structured
  conflict and leaves both database files logically unchanged.
- Directional mode applies the source version of same-key rows, adds
  source-only state, preserves destination-only state, and never writes the
  source.
- Harmless `stage_log.id` collisions preserve both distinct events with valid
  destination-local IDs; identical events are not duplicated.
- Unsupported or unequal schema, changed planned preimage, invalid foreign
  keys, integrity failure, uniqueness collision, busy timeout, and injected
  transaction/commit failure never claim convergence and report whether
  restoration completed.
- Every mutating run snapshots each destination before its first write;
  `rollback` restores a selected complete generation, and successful pruning
  retains exactly the configured newest generation count.
- Snapshot creation uses SQLite's backup API so committed WAL content is
  included; snapshots and validation-only temporary results pass integrity and
  foreign-key checks.
- Mutating sync and rollback lock both live inputs, reverify planned preimages,
  and apply or restore only through SQLite transactions or the backup API,
  never filesystem replacement.
- An older Genie writer attempting mutation during commit and failure restore
  is busy within the bound or completes only outside the locked interval; its
  write is never overwritten.
- The live Genie schema is byte-for-byte unchanged by the feature, and current
  Genie task/board commands can read and update a reconciled or restored
  database.
- Dry-run performs the complete validation and merge plan without creating a
  snapshot or writing either database.
- Standalone Genie tests cover bidirectional, directional, conflict,
  idempotency, concurrent and older-writer invocation, snapshot retention,
  rollback, recovery failure, and hostile/corrupt input.
- After `extensible-sync-integrations` ships, its LibreSBX-owned integration
  proof invokes the standalone command at explicit and automatic lifecycle
  boundaries without duplicating its adapter/coordinator or merge semantics.
