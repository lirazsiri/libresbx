# Brainstorm: Staged synchronization integrations

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

A trusted host tool such as Genie needs to reconcile one private guest database
without learning how LibreSBX's current or future sandbox driver works.

## Chosen Direction

Use one fixed coordinator and one internal prepared driver session. Keep Git
built in and first. Each external v1 adapter declares exactly one required
workspace-relative regular file:

```text
sync-hook genie /absolute/host/adapter .genie/genie.db
```

LibreSBX stages the guest file to a private input path, invokes `adapter sync`
with host project/input/output environment values, validates one output, and
copies it back to the same guest path. The adapter can run:

```text
genie-sync HOST_DB STAGED_GUEST_DB MERGED_OUTPUT
```

The adapter owns database validation, host locking, conflict handling,
snapshots, and host replacement. LibreSBX owns target locking, fresh
target-root configuration, workload refusal, runtime preparation/restoration,
driver-neutral staging, bounds/cleanup, and truthful partial outcomes.

## Explicit Deferrals

- No live helper, socket, RPC, capability descriptor, or external streaming.
- No multiple files, aliases, directories, optional inputs, deletion, absolute
  guest paths, retries, parallelism, filters, or workflow engine.
- No external Git plugin; Git remains built in behind the same internal driver
  session.
- No generic merge semantics or LibreSBX-owned Genie/SQLite implementation.

## Acceptance Anchors

- Existing Git behavior remains lossless and provider details stay below the
  internal session.
- A Genie-shaped fixture stages `.genie/genie.db`, runs the three-path merge,
  and writes one result back without provider knowledge.
- Explicit sync refuses active workload leases; all failure stages stop later
  work, attempt restoration once, and retain completed/failed/partial/skipped
  facts.
- Project-local trusted adapters are allowed unless an active writable exposure
  makes their resolution guest-controlled.
- No configured adapter means no adapter process or staging I/O.
