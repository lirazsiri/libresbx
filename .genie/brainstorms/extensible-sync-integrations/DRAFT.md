# Brainstorm: Staged synchronization integrations

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

External tools such as Genie need to reconcile private guest files with host
state without learning how LibreSBX's current or future sandbox driver works.

## Chosen Direction

Use one coordinator and internal driver-neutral session for built-in Git and
external adapters. Keep Git built in. External v1 adapters receive only
predeclared regular files staged from the managed guest workspace and may
produce only predeclared regular-file outputs copied back by LibreSBX.

For a Genie adapter:

```text
guest .genie/genie.db -> private input/database
genie-sync host.db input/database output/merged
private output/merged -> guest .genie/genie.db
```

The adapter owns Genie validation, host locking, snapshots, conflicts, and host
replacement. LibreSBX owns target locking, runtime preparation/restoration,
driver-neutral guest copies, staging limits/cleanup, and truthful partial
outcomes.

## Explicit Deferrals

- No live session helper, socket, RPC, inherited descriptor, or external
  `exec-stream`.
- No dynamic file requests, directories, absolute guest paths, optional files,
  deletions, retries, parallelism, or workflow/event engine.
- No external Git plugin in v1; Git remains built in behind the same internal
  driver boundary.
- No generic merge semantics or LibreSBX-owned Genie/SQLite implementation.

## Acceptance Anchors

- A Genie-shaped fixture can invoke
  `genie-sync HOST_DB GUEST_DB MERGED_DB` using a staged guest database and
  write the merged result back through both Microsandbox and a fake second
  driver.
- Existing built-in Git behavior remains lossless and cannot observe
  Microsandbox details above the driver layer.
- Adapter failure causes no guest write; partial application of multiple
  successful outputs is reported exactly and is safely retryable.
- No configured adapter means no adapter process or staging I/O.
