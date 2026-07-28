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
built in and first. For LibreSBX-managed isolated Git workspaces only, each
external v1 adapter declares exactly one required workspace-relative regular
file. Explicit sync retains current errors for live-Git, live-non-Git, and
unmanaged targets; their automatic boundaries remain unchanged no-ops and run
no external adapter:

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

The fixed order is durable target resolution, exclusive workload admission and
workload exclusion, prepared-session inspection/recovery of current writable
exposures, fresh target-root config validation, Git/adapters, then one
restoration. Explicit sync acquires admission before trying the exclusive
workload lock. No process blocks for exclusive admission while holding a shared
workload lease. Post-run/post-exec releases the completed command's shared
lease, acquires exclusive admission, drains any workload that entered the gap
under exclusive workload exclusion, and revalidates the target. Two completions
may serialize two idempotent automatic syncs. A removal that wins the gap and
successfully pre-syncs/removes supersedes the later boundary; if the target
remains, post-sync proceeds. Pre-remove reuses its existing exclusion. Pre-stop
adopts admission, drains workloads, takes exclusive workload exclusion, and
then syncs and stops. Only detached/background guest processes remain an
accepted race.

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
- Both file directions are bounded and rooted beneath the managed guest
  workspace with a no-follow final component; copy-back uses a temporary
  sibling plus no-follow atomic replacement where supported.
- Pre-invocation config/staging failure means failed with host unchanged. Once
  adapter invocation begins, timeout, signal/nonzero exit, diagnostic overflow,
  invalid/missing output, copy-back failure, or an uncertain background-process
  race means partial/host-may-have-changed, stops later work, restores once,
  and fails the boundary; invalid or unavailable output never reaches the
  guest.
- Project-local trusted adapters are allowed unless an active writable exposure
  makes their resolution guest-controlled.
- No configured adapter means no adapter process or staging I/O.
