# Brainstorm: Genie database reconciliation

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Grounded source

The standalone feature belongs in
`https://github.com/automagik-dev/genie.git`, based on
`614e472c43977c3c122f1ea0410b3338f2a8f063` (`main`, package
`5.260727.12`). Execution will create a dedicated external `git gtr` worktree
on `feature/genie-database-reconciliation` from that exact commit. Confirmed
integration points are `src/lib/v5/genie-db.ts`,
`src/lib/v5/sqlite-open.ts`, `src/lib/v5/task-state.ts`,
`src/term-commands/v5-task.ts`, and `src/genie.ts`, with tests beside their
modules. Planned additions are `src/lib/v5/db-reconciliation.ts`,
`src/lib/v5/db-reconciliation.test.ts`,
`src/lib/v5/db-sync-snapshots.ts`,
`src/lib/v5/db-sync-snapshots.test.ts`,
`src/term-commands/v5-db-sync.ts`,
`src/term-commands/v5-db-sync.test.ts`, and
`docs/database-reconciliation.md`, plus `src/genie.ts` and `README.md` only
for registration/indexing. The repository gates are `bun test`,
`bun run lint`, `bun run typecheck`, `bun run dead-code`, and
`bun run check`.

## Problem

Genie task state lives in an ignored per-repository SQLite database, so host
and sandbox copies can diverge without Git carrying completed work, claims,
dependencies, or history between them.

## Scope

### In

- A Genie-owned standalone command for conservative bidirectional merge and
  source-authoritative directional merge.
- Exact-current-schema planning for all eight user tables: `boards`,
  `hire_roster`, `meta`, `stage_log`, `task_dependencies`, `task_events`,
  `tasks`, and `wish_groups`.
- Prewrite snapshots, transactional restore, rollback, configurable retention,
  dry-run, bounded concurrency, stable automation results, and documentation.
- No feature-created schema object or schema mutation.

### Out

- Any LibreSBX protocol adapter, coordinator, lifecycle wiring, configuration,
  fixture, or integration proof.
- A generic SQLite merge engine, schema migration, last-writer-wins policy,
  inferred deletion, daemon, remote transport, or live shared database.
- A version bump outside release work.

A future separate integration wish may depend on both this shipped feature and
LibreSBX's approved `extensible-sync-integrations` wish. It is not part of this
wish and is not created now.

## Chosen approach

Require the complete exact current schema, not merely `user_version=1`.
`tasks` and `boards` have additive nullable columns while the version remains
one, so a stale same-version shape fails read-only validation with instructions
to open and normalize that database through Genie's normal current open path
before retrying sync. Reconciliation itself adds or alters no schema object.

Apply these table rules:

- `boards`, `tasks`, `wish_groups`, and `hire_roster` are keyed mutable rows.
  Missing rows add, equal rows converge, same-key differences conflict
  bidirectionally, and directional mode takes the source row.
- `task_dependencies` is a set of edges and unions without deletion.
- `task_events` and legacy `stage_log` are append-only semantic multisets.
  Occurrence counts use every semantic non-ID column; missing occurrences get
  destination-local IDs, preserving meaningful duplicates and harmless local
  ID collisions.
- `meta.stage_log_backfill_v1` is handled explicitly: equal values converge;
  a present completion marker may fill a missing marker only after merged
  event/history rows satisfy the current backfill invariant; incompatible
  present values conflict. Unknown keys add when missing, converge when equal,
  conflict on differing values bidirectionally, and follow source authority
  directionally.
- Destination-only state remains. Absence never means deletion.

Planning uses read-only consistent views and stable logical preimage digests.
For mutation, acquire advisory locks and bounded SQLite write locks on both
live inputs in canonical order, then revalidate both schema and preimages.
Replay the logical plan through transactions on the live `bun:sqlite`
`Database` handles. Older writers that ignore advisory locks still contend
with SQLite locks.

The confirmed runtime has `Database.serialize()` and
`Database.deserialize()`, not a backup API. While locks are held, serialize
each destination to consistent prewrite bytes and validate those bytes by
deserializing into a separate database. Snapshot sidecar files alone may use a
staging directory, fsync, and atomic rename. Live database, WAL, and SHM files
are never copied, replaced, renamed, or unlinked. Apply and restore logical
table contents only through transactions on live handles.

The default snapshot root is
`<dirname(first-destination-db)>/sync-snapshots`, where directional mode's
first destination is its sole destination and bidirectional mode uses the
first positional database. Each generation has an ID and manifest recording
canonical database identity, role/path, logical preimage digest, serialized
snapshot hash, `created_at`, and state. A staging directory becomes a complete
generation only after every snapshot and the manifest are validated, fsynced,
and atomically published. Incomplete staging directories are ignored for
rollback and safely cleaned after the next successful operation.

Default retention is three complete generations. `--keep-snapshots 0` keeps a
complete generation only in process-temporary storage for same-process
recovery, then removes it; the user explicitly waives crash and later-process
rollback. Pair rollback selects one complete generation, snapshots current
state first, checks expected preimage/postimage identities, and transactionally
restores all logical table contents.

## Risks and mitigations

- A two-database write can become partial. Preserve validated serialized
  preimages and restore only expected postimages with live transactions.
- A crash can interrupt snapshot publication or pair apply. Test every
  cut-point; only atomically published manifests are rollback candidates, and
  incomplete staging is never mistaken for a generation.
- Older writers ignore advisory locks. SQLite write locks and bounded busy
  handling are authoritative during apply and restore.
- Same-version databases can have stale additive shapes. Require the complete
  current schema and direct normalization through Genie's existing open path.
- Conservative same-key conflicts require manual resolution. Document the
  behavior rather than invent ancestry.

## Acceptance criteria

- All eight tables follow their explicit mutable, set, multiset, or meta rule.
- Bidirectional disjoint changes converge; same-key mutable differences
  conflict; directional source rows win while destination-only rows remain.
- Exact current schema is required read-only; stale `user_version=1` additive
  shapes receive normal-open normalization guidance; the feature changes no
  schema object.
- Snapshots use `Database.serialize()` and validate with
  `Database.deserialize()`; restore uses live transactions only.
- Snapshot root, manifest fields, atomic completion, staging cleanup, default
  retention, `N=0` waiver, and pair rollback behavior are tested.
- Older writers during apply and restore serialize or fail within the busy
  bound without an overwritten write.
- Crash cut-points cannot expose an incomplete rollback generation or claim
  false convergence.
- Prior and current Genie CLI/database operations remain compatible.
- No LibreSBX protocol or lifecycle artifact is delivered by this wish.
