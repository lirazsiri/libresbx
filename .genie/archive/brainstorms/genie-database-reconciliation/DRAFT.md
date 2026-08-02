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

Require a normalized structural fingerprint instead of textual DDL comparison
or merely `user_version=1`. It includes sorted required named-column
type/not-null/default/PK attributes independent of `cid`, normalized foreign
keys, index uniqueness/origin/partial/column semantics, and known CHECK
constraints normalized from DDL or validated on an isolated deserialized copy.
All SQL uses explicit named columns. The allowlist is exactly the eight named
user tables, exactly their supported named columns/attributes, and exactly the
expected non-internal indexes, uniqueness rules, foreign keys, and constraints.
Any extra user table, column, index, view, trigger, virtual table, or other
non-internal `sqlite_schema` object is rejected before planning or mutation
locks. SQLite internal objects such as `sqlite_sequence` are allowed only when
implied by the supported schema and are never executed or modeled as user
schema. Rejecting triggers prevents guest-defined SQL from running during
reconciliation writes.

Fresh and every supported additive-history fixture must share the accepted
fingerprint after Genie's normal current open path. An unnormalized shape gets
that guidance; reconciliation itself never normalizes or alters schema.

Apply these table rules:

- `boards`, `tasks`, `wish_groups`, and `hire_roster` are keyed mutable rows.
  Missing rows add, equal rows converge, same-key differences conflict
  bidirectionally, and directional mode takes the source row.
- `task_dependencies` is a set of edges and unions without deletion.
- `task_events` and legacy `stage_log` are append-only semantic multisets.
  `stage_log` uses `(task_id,stage,note,created_at)` and `task_events` uses
  `(task_id,kind,note,author_kind,author,created_at)`. For every value,
  bidirectional planned count is
  `max(left_count,right_count)` and directional planned count is
  `max(destination_count,source_count)`; additions get destination-local IDs.
- Legacy kinds `comment`, `move`, `claim`, `release`, `block`, `unblock`, and
  `report` map to event `kind=stage,note=note`. Any other stage maps to
  `kind=comment` and note `stage + ': ' + note` when note is non-null, else
  `stage`. Authors are null; `task_id` and `created_at` are preserved.
- The pinned writer's `meta.stage_log_backfill_v1` value must be a decimal
  timestamp. One valid present marker fills a missing marker only after the
  merged `task_events` count for every mapped semantic event is at least its
  mapped `stage_log` count. Two valid differing markers converge
  bidirectionally to the numerically smaller timestamp; directional source
  authority also requires the invariant. Invalid or invariant-failing values
  conflict. Unknown keys add when missing, converge when equal, conflict on
  differing values bidirectionally, and follow source authority directionally.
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

Bidirectional mode sorts both canonical database paths and derives a stable
domain-separated `pair-id` from the sorted pair. Its default root is
`<dirname(lexicographically-first-canonical-db)>/sync-snapshots/<pair-id>`, so
reversing arguments finds the same unresolved generation after acquiring both
path/advisory locks. Directional mode remains adjacent to its canonical
destination because reversing authority is distinct. Manifest roles identify
each database.

Manifest v1 records format/operation versions, generation ID, canonical
identities, roles/paths, each destination's logical preimage and planned
postimage, snapshot hashes, `created_at`, and state.
Durability order is exact: write payloads/provisional manifest; fsync payloads;
write and fsync the complete manifest with final hashes; fsync staging; rename
staging to final; fsync the root. Incomplete staging is ignored and cleaned
after the next successful operation.

Before new mutating work, lock both paths and inspect the newest unresolved
complete generation. Both postimages become `converged`; mixed pre/post
transactionally restores the post side to pre and becomes `recovered`; both
preimages become `recovered` without a write; any other digest becomes
`uncertain` and is not overwritten. Immediate recovery uses the same
classification. State changes use atomic manifest rewrite plus file and
directory fsync.

Default retention is three complete generations. `--keep-snapshots 0` uses a
process-owned mode-`0700` `mkdtemp` beneath the OS temporary directory, never
publishes or discovers it from the snapshot root, and makes later recovery
impossible. Best-effort cleanup follows every exit after the recovery attempt,
and cleanup failure is reported. Explicit pair rollback remains distinct from
crash recovery: after target and manifest validation it snapshots arbitrary
current state into a new complete generation, then intentionally restores the
selected older generation regardless of current logical digest.

## Risks and mitigations

- A two-database write can become partial. Preserve validated serialized
  preimages and restore only expected postimages with live transactions.
- A crash can interrupt snapshot publication or pair apply. Test every
  cut-point; only atomically published manifests are rollback candidates, and
  incomplete staging is never mistaken for a generation.
- Reversed bidirectional arguments could hide recovery state. Derive the pair
  root/ID from sorted canonical paths and resolve it under both locks before
  every mutating run.
- Older writers ignore advisory locks. SQLite write locks and bounded busy
  handling are authoritative during apply and restore.
- Same-version databases can have stale additive shapes. Require the complete
  accepted structural fingerprint and direct normalization through Genie's
  existing open path.
- Normalization could accidentally accept a guest-defined schema object.
  Enforce the closed inventory before planning/locks; explicitly reject
  triggers so guest SQL cannot run during writes.
- Two forks can independently append byte-identical semantic events. Maximum
  counts unavoidably undercount that case; distinguishing it requires manual or
  snapshot ancestry and is out of scope.
- Serialize/deserialize might not include committed WAL state under the
  intended locks. Make it Group 3's first stop-first proof; return to design on
  failure and never fall back to copying live files.
- Conservative same-key conflicts require manual resolution. Document the
  behavior rather than invent ancestry.

## Acceptance criteria

- All eight tables follow their explicit mutable, set, multiset, or meta rule.
- Bidirectional disjoint changes converge; same-key mutable differences
  conflict; directional source rows win while destination-only rows remain.
- The normalized structural fingerprint covers named columns, foreign keys,
  indexes, and checks; normalized additive-history fixtures match fresh state,
  every query names columns, and the feature changes no schema object.
- Extra columns, tables, indexes, views, triggers, virtual tables, and other
  non-internal objects fail before planning/locks; only schema-implied SQLite
  internals are allowed, and a trigger fixture proves guest SQL never runs.
- Multiset tests assert the exact maximum-count formulas and document the
  unavoidable independently-identical-event undercount.
- History tests assert the exact two tuples, seven legacy direct mappings,
  unknown-stage mapping, nullable notes, null authors, and preserved task/time.
- Valid backfill markers converge to the smaller decimal timestamp only after
  the exact mapped-count invariant; invalid markers conflict.
- Snapshots use `Database.serialize()` and validate with
  `Database.deserialize()`; restore uses live transactions only.
- Reverse-argument bidirectional crash tests find the same sorted-path pair
  root/ID; directional roots remain destination-adjacent and role-sensitive.
- Snapshot root, manifest v1 pre/post fields, exact durability order, atomic
  state rewrites, recovery classification, staging cleanup, retention, private
  `0700` OS-temp `N=0` cleanup/reporting, and explicit rollback are tested.
- Group 3 first proves serialize/deserialize with intended locks reproduces
  committed-WAL logical state; failure stops manifest work with no copy fallback.
- Older writers during apply and restore serialize or fail within the busy
  bound without an overwritten write.
- Crash cut-points cannot expose an incomplete rollback generation or claim
  false convergence.
- Prior and current Genie CLI/database operations remain compatible.
- No LibreSBX protocol or lifecycle artifact is delivered by this wish.
