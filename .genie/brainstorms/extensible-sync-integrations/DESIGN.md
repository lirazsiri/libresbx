# Design: Staged synchronization integrations

| Field | Value |
|-------|-------|
| **Slug** | `extensible-sync-integrations` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |

## Problem

LibreSBX's built-in Git synchronization can exchange committed state through
Microsandbox, but a trusted host tool such as Genie cannot reconcile one
private guest database without learning provider-specific commands. LibreSBX
needs one sync lifecycle that preserves Git and stages one declared guest file
for each external adapter through a driver-neutral boundary.

## Scope

### IN

- Replace the public `sbx git-sync` spelling with `sbx sync`.
- Keep the current committed-Git exchange as the built-in first synchronizer
  for isolated Git sandboxes.
- Put runtime preparation/restoration, bounded guest execution/streaming, and
  guest file copy/remove behind an internal driver session.
- Configure ordered external host adapters through the existing global/project
  host configuration, with one workspace-relative guest file per adapter.
- Stage that guest file into a private host directory, run the adapter, validate
  one output file, and copy it back to the same guest path.
- Run the coordinator under explicit sync, post-run/post-exec, and
  pre-stop/pre-remove boundaries.
- Ship a standalone Genie-shaped fixture that invokes a command equivalent to
  `genie-sync HOST_DB GUEST_DB MERGED_DB`.

### OUT

- A live external helper, socket, RPC, inherited capability descriptor, or
  external `exec-stream`.
- Making Git an external plugin in v1.
- Multiple files per adapter, aliases, dynamic requests, directories, optional
  inputs, symlinks, devices, deletion, or absolute/out-of-workspace guest paths.
- A built-in Genie dependency, SQLite merge logic, generic merge language,
  registry, installer, daemon, retries, parallel adapters, phase filters, or
  background synchronization.
- Cross-filesystem atomicity or a LibreSBX-owned snapshot/history framework.
- A `git-sync` compatibility alias or a version bump outside release work.

## Approach

### Fixed coordinator

LibreSBX owns one fixed pipeline:

```text
resolve target and fresh target project config
acquire the target synchronization lock
open one prepared driver session
run built-in Git when applicable
run configured file adapters in order
close the session and attempt one restoration
return ordered step and restoration facts
```

The driver session—not the coordinator or synchronizers—owns provider
inspection, one preparation/restoration context, bounded guest execution,
Git's bounded full-duplex byte transport, copy from guest, copy to guest, and
temporary guest-file removal. Its Microsandbox implementation translates those
capabilities to `msb`. Git and external staging receive no provider executable,
provider state root, provider environment, or provider-specific argv. A future
driver may implement the same internal capabilities.

The durable managed target's canonical host `source_root` selects project
configuration regardless of invocation CWD. Global and target-project config
are loaded fresh for each synchronization after current writable exposures are
inspected; launch-time adapter definitions are not cached.

Explicit `sbx sync` refuses while a LibreSBX workload lease is active for the
selected target. Automatic post-run/post-exec synchronization occurs only after
that workload has exited. Pre-stop/pre-remove retains the current admission and
workload-lease safeguards. A guest background process outside LibreSBX's
workload lease can still race staged data; this is an accepted guest-data risk,
not host authority. The driver makes one bounded, no-follow regular-file copy,
and the trusted adapter must validate the resulting untrusted bytes.

### One-file external adapter

Configuration has exactly:

```text
sync-hook NAME ABSOLUTE_EXECUTABLE GUEST_RELATIVE_FILE
no-sync-hook NAME
```

`NAME` matches `[a-z][a-z0-9-]{0,62}`. The executable is a nonempty absolute
host path. `GUEST_RELATIVE_FILE` is a nonempty normalized POSIX path with no
NUL, leading slash, empty/`.`/`..` component, or workspace escape. It identifies
one required regular file below the managed guest workspace.

Global definitions establish ordered slots. A project definition with the same
name wholly replaces the executable and guest path in that slot. New project
names append in project order. Project-only `no-sync-hook NAME` removes one
existing global slot. Duplicate names within one document, suppression of an
undefined global name, extra fields, and malformed paths are config errors.
Each effective definition retains its config document path and line.

The host source repository and host-controlled configuration are trusted.
LibreSBX does not reject a project-local adapter merely because it is inside the
trusted project. It rejects a config document or executable only when its
complete resolution crosses an active guest-writable host exposure, because
that explicit exposure would let the guest influence host execution. Accepted
executables need only resolve to an ordinary executable regular file; the host
OS owns executable/shebang semantics.

For each adapter, LibreSBX creates a private temporary directory:

```text
input     # staged copy of the declared guest file
output    # path the adapter must create
```

The input must exist and be a bounded regular file. LibreSBX invokes:

```text
/absolute/host/adapter sync
```

with a synthetic environment containing minimal locale/PATH plus:

```text
LIBRESBX_SYNC_REASON
LIBRESBX_HOST_PROJECT
LIBRESBX_SYNC_INPUT
LIBRESBX_SYNC_OUTPUT
```

For Genie, the adapter runs:

```text
genie-sync \
  "$LIBRESBX_HOST_PROJECT/.genie/genie.db" \
  "$LIBRESBX_SYNC_INPUT" \
  "$LIBRESBX_SYNC_OUTPUT"
```

The adapter owns database validation, host locking, conflict handling,
snapshots, and atomic host replacement. On exit zero, LibreSBX requires
`output` to be one bounded, newly created, non-symlink regular file and copies
it back to the original guest relative path. Staging is always cleaned.

### Total failure behavior

- Git failure records Git failed/partial, skips every external adapter, attempts
  restoration once, and makes explicit sync fail.
- Input staging failure records that adapter failed, skips its process and all
  later adapters, attempts restoration once, and makes explicit sync fail.
- Adapter timeout, signal/nonzero exit, excessive diagnostics, or invalid or
  missing output performs no guest write, records the adapter failed, skips
  later adapters, attempts restoration once, and makes explicit sync fail.
- Guest write failure records the adapter partial because trusted host state
  may already have changed, skips later adapters, attempts restoration once,
  and makes explicit sync fail. Retry is expected to converge through
  adapter-owned idempotency; LibreSBX does not roll host state back.
- Successful Git and adapter effects are retained when a later step fails.
- Restoration failed/uncertain is recorded alongside step facts, makes explicit
  sync fail, and prevents pending stop/remove mutation.
- Post-run/post-exec preserves workload failure precedence; a successful
  workload surfaces sync failure. Pre-stop/pre-remove sync or restoration
  failure prevents the destructive mutation.
- No applicable Git and no configured adapter is a successful no-op.

Adapters run sequentially in configured order and stop on the first failure.
Every target result preserves completed, failed/partial, and skipped step facts;
the coordinator never claims cross-filesystem atomicity or convergence after a
failure.

## Simplicity Case

- **Simplest complete design:** Declare one guest file beside one trusted host
  command, stage it, run `adapter sync`, validate one output, and copy it back.
- **Added machinery:** One coordinator is required because current explicit and
  lifecycle Git paths duplicate lock/runtime/failure policy. One internal
  driver session is required to keep current Git streaming and the new file
  staging independent of Microsandbox.
- **Deferred until measured:** Multiple files, aliases, directories, optional
  inputs, deletion, live helper/RPC, external streaming, retries, parallelism,
  and filters require a real adapter that one staged file cannot support.
- **Complexity removed:** No provider exposure to adapters, protocol JSON,
  executable-format policy, plugin registry, package system, daemon, callback
  server, workflow engine, merge DSL, or recovery framework.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | One public `sbx sync [SELECTOR]` replaces `git-sync`. | Users should not need one command per synchronized tool. |
| 2 | Git remains built in and runs first. | Preserve its efficient streaming/ref semantics without a public broker. |
| 3 | Each external v1 adapter owns exactly one required workspace-relative regular file. | This is the complete current Genie use case and removes speculative mapping machinery. |
| 4 | A prepared internal driver session owns provider operations and restoration. | Coordinator and synchronizers remain independent of Microsandbox and future drivers. |
| 5 | Target `source_root` selects fresh project configuration on every sync. | Named/lifecycle sync must not depend on invocation CWD or stale launch config. |
| 6 | Trusted project-local adapters are allowed unless actively guest-writable. | This matches the repository threat model and keeps simple wrappers usable. |
| 7 | Adapters own host transactions and semantics; LibreSBX owns guest staging and lifecycle facts. | Genie/SQLite policy stays outside LibreSBX. |
| 8 | Stop on first failure and preserve truthful partial facts. | This is deterministic without a distributed transaction or rollback platform. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | An explicit writable exposure lets the guest replace adapter authority. | High | Inspect current writable exposures and reject config/executable resolution through them before config use or invocation. |
| 2 | A guest database changes during staging or contains hostile bytes. | High | Refuse active workload leases, make a bounded no-follow regular-file copy, document residual background-process races, and require adapter validation. |
| 3 | Host replacement succeeds but guest write fails. | High | Record partial outcome, retain host snapshot/idempotency responsibility in the adapter, and make retry safe without claiming rollback. |
| 4 | A future driver lacks one required capability. | Medium | Fail session preparation before adapter invocation; do not expose provider fallbacks. |
| 5 | A large database exhausts host resources. | Medium | Bound input, output, diagnostics, runtime, and staging cleanup. |
| 6 | The coordinator grows into a workflow engine. | Medium | One fixed Git-then-adapters pipeline; defer dynamic operations, events, retries, filters, and background state. |

## Success Criteria

- [ ] Existing isolated Git synchronization retains its committed-object/ref
  behavior, namespaces, locks, bounded streaming/reporting, and lifecycle
  precedence behind the internal driver session.
- [ ] No adapter, coordinator, or built-in synchronizer above the driver
  session observes `msb`, `MSB_HOME`, or Microsandbox-specific argv; focused
  tests substitute a fake session for staging and Git transport operations.
- [ ] Global/project `sync-hook` and `no-sync-hook` implement the exact
  whole-definition replacement/suppression algorithm, fresh target-root config
  selection, grammar, and path/line provenance.
- [ ] Trusted project-local adapters work unless their resolution crosses a
  current guest-writable exposure; workspace or guest content cannot select or
  replace adapter authority.
- [ ] Explicit sync refuses an active workload lease; automatic boundaries and
  residual guest-background-process behavior match the design.
- [ ] With no configured adapter, no external process or staging copy occurs;
  Git behavior changes only through the public command rename.
- [ ] A standalone Genie-shaped fixture receives one staged guest database,
  invokes a three-path merge command, snapshots/replaces host state, and emits
  one valid output without importing LibreSBX.
- [ ] Adapter exit failure changes no guest file; missing, symlink, directory,
  oversized, escaped, or stale output fails before guest write.
- [ ] Git, staging, adapter, guest-write, and restoration failures produce the
  exact completed/failed-or-partial/skipped facts and precedence defined above.
- [ ] Explicit, post-run, post-exec, pre-stop, and pre-remove paths use one
  lock/prepared-session envelope; initially stopped targets receive exactly one
  restoration attempt.
- [ ] Help, README, man page, packaging, focused/full tests, and an enabled
  real-Microsandbox Genie-shaped proof pass with no version bump.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** PENDING
- **Reviewed content SHA-256:** PENDING
- **Reviewer:** PENDING
- **Reviewed at:** PENDING
<!-- genie-design-review:end -->
