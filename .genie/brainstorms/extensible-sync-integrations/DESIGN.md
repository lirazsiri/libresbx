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
resolve the durable managed target
acquire exclusive workload admission and workload exclusion
open one prepared driver session; inspect/recover current writable exposures
load and validate fresh target-root configuration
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
configuration regardless of invocation CWD. The coordinator first resolves
that durable target, then establishes workload exclusion, then opens the
prepared driver session and inspects or recovers its current writable
exposures. Only after that inspection does it load and validate global and
target-project configuration fresh for this synchronization; launch-time
adapter definitions are not cached.

The coordinator holds exclusive workload admission, which blocks new workload
leases, and an exclusive workload lock across the complete Git-plus-adapter
pipeline. Lock ordering is always admission before workload. Explicit
`sbx sync` acquires exclusive admission, tries the exclusive workload lock
nonblocking, and refuses if any workload lease is active.

No process blocks for exclusive admission while retaining a shared workload
lease. At post-run/post-exec, the completed command releases its own shared
workload lease before blocking for exclusive admission. After it acquires
admission, the coordinator acquires the exclusive workload lock, waiting for
any workload that entered during that gap to drain, and revalidates the durable
target before synchronization. Two concurrent completions may therefore
serialize two idempotent automatic synchronizations. If remove wins the gap and
successfully performs its pre-sync and removal, the later post-workload
revalidation treats that boundary as superseded; if the target remains, its
post-sync proceeds.

Pre-remove reuses its existing admission and workload exclusion. Pre-stop
adopts the same ordering: acquire exclusive admission, wait for active shared
workload leases to drain, acquire exclusive workload exclusion, then perform
pre-stop sync and stop. Admission and exclusion remain held through the
prepared session and restoration and are released in reverse order. A detached
or background guest process outside LibreSBX's workload leases is the only
accepted residual race.

Both staged reads and copy-back writes resolve beneath the managed guest
workspace and do not follow the final path component. Reads accept one bounded
regular file. Writes replace one bounded regular file through a temporary
sibling and a no-follow atomic rename where the driver/filesystem supports it.
An uncertain replacement or a race with an accepted detached/background guest
process is a partial outcome. These controls bound LibreSBX's guest effects;
they do not claim containment from a sandbox-internal adversary. The trusted
adapter must still validate all staged untrusted bytes.

### One-file external adapter

Configuration has exactly:

```text
sync-hook NAME ABSOLUTE_EXECUTABLE GUEST_RELATIVE_FILE
no-sync-hook NAME
```

`NAME` matches `[a-z][a-z0-9-]{0,62}`. The executable is a nonempty absolute
host path. `GUEST_RELATIVE_FILE` is a nonempty normalized POSIX path with no
NUL, leading slash, empty/`.`/`..` component, or workspace escape. It identifies
one required regular file below the managed guest workspace. External v1
staged-file adapters are eligible only for LibreSBX-managed isolated Git
workspaces. Explicit `sbx sync` preserves the current errors for live-Git,
live-non-Git, and unmanaged targets. Automatic boundaries for those ineligible
modes remain unchanged no-ops and run no external adapter in v1.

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

with the private staging directory as its CWD and an environment containing
exactly `PATH=os.defpath`, `LANG=C`, `LC_ALL=C`, and:

```text
LIBRESBX_SYNC_REASON
LIBRESBX_HOST_PROJECT
LIBRESBX_SYNC_INPUT
LIBRESBX_SYNC_OUTPUT
```

`LIBRESBX_SYNC_REASON` is exactly one of `explicit`, `post-run`, `post-exec`,
`pre-stop`, or `pre-remove`. The three path values are absolute; the input and
output live in the private staging directory, and `LIBRESBX_HOST_PROJECT` is
the target's canonical host `source_root`. No caller environment variables are
inherited. Because the configured adapter itself is absolute, a wrapper that
needs `genie-sync` outside `os.defpath` resolves and invokes that command by an
absolute path.

For Genie, the adapter runs:

```text
/absolute/path/to/genie-sync \
  "$LIBRESBX_HOST_PROJECT/.genie/genie.db" \
  "$LIBRESBX_SYNC_INPUT" \
  "$LIBRESBX_SYNC_OUTPUT"
```

The adapter owns database validation, host locking, conflict handling,
snapshots, and atomic host replacement. On exit zero, LibreSBX requires
`output` to be one bounded, newly created, non-symlink regular file and replaces
the original guest relative path using the bounded, workspace-rooted copy-back
operation above. Staging is always cleaned.

### Total failure behavior

- Git failure records Git failed/partial, skips every external adapter, attempts
  restoration once, and makes explicit sync fail.
- Configuration or input-staging failure before adapter invocation records that
  adapter failed with host state unchanged, skips its process and all later
  adapters, attempts restoration once, and makes the boundary fail.
- Once adapter invocation begins, every timeout, signal/nonzero exit,
  diagnostic overflow, exit-zero invalid or missing output, or copy-back
  failure records the adapter partial because trusted host state may already
  have changed. Invalid or unavailable output performs no guest write. The
  coordinator skips later adapters, attempts restoration exactly once, and
  makes the boundary fail.
- An uncertain copy-back replacement, including an accepted
  detached/background-process race, is partial even when the final guest file
  cannot be determined. Retry is expected to converge through adapter-owned
  idempotency; LibreSBX does not roll host state back.
- Successful Git and adapter effects are retained when a later step fails.
- Restoration failed/uncertain is recorded alongside step facts, makes explicit
  sync fail, and prevents pending stop/remove mutation.
- Post-run/post-exec preserves workload failure precedence; a successful
  workload surfaces sync failure. Pre-stop/pre-remove sync or restoration
  failure prevents the destructive mutation.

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
| 9 | External v1 adapters run only for managed isolated Git workspaces. | Explicit sync preserves current errors for ineligible targets, while their automatic boundaries remain unchanged no-ops. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | An explicit writable exposure lets the guest replace adapter authority. | High | After workload exclusion, inspect/recover current writable exposures in the prepared session, then reject fresh config/executable resolution through them before invocation. |
| 2 | A guest database changes during staging or copy-back, or contains hostile bytes. | High | Hold exclusive admission and workload exclusion across the pipeline, use bounded workspace-rooted no-follow reads and sibling replacement, accept only detached/background-process races, classify uncertainty as partial, and require adapter validation. |
| 3 | An invoked adapter changes trusted host state but later times out, fails, overflows diagnostics, emits invalid output, or cannot complete guest replacement. | High | Classify every post-start failure as partial/host-may-have-changed, suppress guest writes without valid output, stop later adapters, restore once, retain host snapshot/idempotency responsibility in the adapter, and fail the boundary without claiming rollback. |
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
- [ ] External v1 adapters run only for LibreSBX-managed isolated Git
  workspaces; explicit sync retains current live-Git, live-non-Git, and
  unmanaged-target errors, while automatic boundaries in those modes remain
  unchanged no-ops and run no external adapter.
- [ ] Explicit sync acquires exclusive admission then refuses a busy exclusive
  workload lock. Post-run/post-exec releases the completed command's shared
  lease before blocking for admission, then drains gap entrants under admission
  and exclusive workload exclusion; pre-remove reuses existing exclusion;
  pre-stop adopts admission and drains workloads before sync and stop. Every
  path holds admission and exclusive workload exclusion through Git, adapters,
  and restoration, with only detached/background guest processes as a residual
  race.
- [ ] Two overlapping workloads can complete without a shared-to-exclusive
  lock-upgrade deadlock; their post-workload boundaries may serialize two
  idempotent automatic synchronizations.
- [ ] If remove wins the post-workload admission gap and successfully pre-syncs
  and removes the target, later target revalidation marks the post-workload
  boundary superseded; if the target remains, post-sync proceeds.
- [ ] Pre-stop blocks new admissions, waits for every active shared workload
  lease to drain, acquires exclusive workload exclusion, then performs pre-stop
  sync and stop.
- [ ] With no configured adapter, no external process or staging copy occurs;
  Git behavior changes only through the public command rename.
- [ ] Every adapter runs as `ABSOLUTE_EXECUTABLE sync` from the private staging
  CWD with exactly `PATH=os.defpath`, `LANG=C`, `LC_ALL=C`,
  `LIBRESBX_SYNC_REASON`, `LIBRESBX_HOST_PROJECT`, `LIBRESBX_SYNC_INPUT`, and
  `LIBRESBX_SYNC_OUTPUT`; the reason is exactly one of `explicit`, `post-run`,
  `post-exec`, `pre-stop`, or `pre-remove`, all path values are absolute, and
  no caller environment variable is inherited.
- [ ] A standalone Genie-shaped fixture receives one staged guest database,
  invokes a three-path merge command, snapshots/replaces host state, and emits
  one valid output without importing LibreSBX.
- [ ] Both staged read and copy-back are bounded, rooted beneath the managed
  guest workspace, and no-follow at the final component; copy-back uses a
  temporary sibling and no-follow atomic replacement where supported, and any
  uncertain/background race is partial without claiming sandbox-internal
  adversary containment.
- [ ] Adapter invalid or unavailable output changes no guest file; every
  timeout, signal/nonzero exit, diagnostic overflow, exit-zero invalid/missing
  output, copy-back failure, or uncertain replacement after invocation starts
  is partial/host-may-have-changed, skips later adapters, restores once, and
  fails the boundary. Pre-invocation config/staging failures remain failed with
  host state unchanged.
- [ ] Git, staging, adapter, guest-write, and restoration failures produce the
  exact completed/failed-or-partial/skipped facts and precedence defined above.
- [ ] Explicit, post-run, post-exec, pre-stop, and pre-remove paths use one
  lock/prepared-session envelope; initially stopped targets receive exactly one
  restoration attempt.
- [ ] Pipeline order is durable target resolution, exclusive
  admission/workload coordination, prepared-session exposure
  inspection/recovery, fresh target-root config validation, Git/adapters, then
  one restoration.
- [ ] Help, README, man page, packaging, focused/full tests, and an enabled
  real-Microsandbox Genie-shaped proof pass with no version bump.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `49bdc310c8b498f1c520293f3aef72f7894a32ac67717ff0d86b98098f80e385`
- **Reviewer:** /root/staged_sync_design_review
- **Reviewed at:** 2026-07-28T11:42:46.000Z
<!-- genie-design-review:end -->
