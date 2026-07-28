# Design: Staged synchronization integrations

| Field | Value |
|-------|-------|
| **Slug** | `extensible-sync-integrations` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |

## Problem

LibreSBX's built-in Git synchronization can exchange committed state through
Microsandbox, but an external tool such as Genie cannot reconcile a private
guest database without learning provider-specific commands. LibreSBX needs one
sync lifecycle that preserves Git while letting trusted host adapters reconcile
predeclared guest files through a driver-neutral staging boundary.

## Scope

### IN

- Replace the public `sbx git-sync` spelling with `sbx sync`.
- Keep the existing lossless committed-Git exchange as the built-in first
  synchronizer for isolated Git sandboxes.
- Put provider inspection, start/stop, guest copy, guest execution, and cleanup
  behind an internal driver/session boundary used by the coordinator.
- Configure ordered external host adapters and their workspace-relative guest
  reads/writes through LibreSBX's existing global/project host configuration.
- Before invoking an adapter, copy every declared guest input into a private
  host staging directory; after exit zero, copy every declared output back to
  its guest destination.
- Run the same coordinator for explicit sync, post-run/post-exec, and
  pre-stop/pre-remove durability boundaries.
- Ship a standalone Genie-shaped fixture that invokes a command equivalent to
  `genie-sync HOST_DB GUEST_DB MERGED_DB`.

### OUT

- A live adapter-to-guest helper, socket, RPC protocol, inherited capability
  descriptor, or external `exec-stream` API.
- Making the current Git synchronizer an external plugin in v1.
- Dynamic adapter path discovery, arbitrary guest-operation requests, or
  adapter-selected guest paths at runtime.
- Directories, symlinks, devices, deletion requests, absolute guest paths, or
  paths outside the managed guest workspace in the external staging contract.
- A built-in Genie dependency, SQLite merge logic, generic merge language,
  plugin package manager, registry, daemon, retries, parallel hooks, or
  background synchronization.
- Cross-filesystem atomicity or a LibreSBX-owned snapshot/history system.
- A `git-sync` compatibility alias or a version bump outside release work.

## Approach

LibreSBX owns one coordinator and one internal driver-neutral guest-session
interface. The coordinator selects a target, acquires its synchronization lock,
prepares its runtime once, runs built-in Git when applicable, runs configured
external adapters in order, restores the original runtime state once, and
returns ordered typed outcomes.

The internal session exposes only the operations required by current built-in
Git and staged external files: inspect, start, stop, bounded guest execution,
copy from guest, copy to guest, and remove a temporary guest file. The
Microsandbox implementation translates those operations to `msb`; synchronizers
never receive the provider executable, provider state root, or provider-specific
argv. A future driver can implement the same internal interface.

External v1 adapters use a deliberately smaller surface. Configuration defines
an absolute trusted host executable plus named workspace-relative file mappings:

```text
sync-hook genie /absolute/host/libresbx-genie-adapter
sync-read genie database .genie/genie.db
sync-write genie merged .genie/genie.db
```

`NAME` and mapping aliases use `[a-z][a-z0-9-]{0,62}`. Guest paths are normalized
relative POSIX paths: nonempty, no NUL, no empty/`.`/`..` component, no leading
slash, and no escape from the managed guest workspace. One hook cannot repeat
an alias or guest destination. Definitions are ordered by global then project
configuration; a same-name project hook replaces the global hook in place and
project `no-sync-hook NAME` suppresses it. Reads and writes attached to the
effective definition retain their document path and line provenance.

For each adapter LibreSBX creates a private temporary root containing `input/`
and `output/`. Each `sync-read` is copied from the guest workspace to
`input/ALIAS` before the executable starts. Inputs must be regular files and
must exist. Output aliases are not pre-created. The executable receives fixed
argv:

```text
/absolute/host/libresbx-genie-adapter sync
```

and a synthetic environment containing only locale/PATH plus:

```text
LIBRESBX_SYNC_REASON
LIBRESBX_HOST_PROJECT
LIBRESBX_SYNC_INPUT
LIBRESBX_SYNC_OUTPUT
```

The adapter reads only staged guest copies and its trusted host state. For the
Genie fixture it runs:

```text
genie-sync \
  "$LIBRESBX_HOST_PROJECT/.genie/genie.db" \
  "$LIBRESBX_SYNC_INPUT/database" \
  "$LIBRESBX_SYNC_OUTPUT/merged"
```

The adapter owns Genie validation, locking, conflict handling, host snapshots,
and atomic replacement of the host database. LibreSBX does not inspect SQLite.
After exit zero, LibreSBX requires every declared output alias to be one bounded
regular file created inside `output/`, then copies outputs to their declared
guest destinations in configuration order. A failed guest write reports which
earlier writes completed and which later writes were skipped. Retry is expected
to converge through adapter idempotency; LibreSBX does not claim a distributed
transaction.

The existing host configuration hierarchy remains the only source of adapter
authority. Before config content or an executable is used, its complete
resolution chain must not overlap the host project or an active guest-writable
host exposure. Outside that boundary, host configuration, executables, and the
host operating system are trusted. LibreSBX therefore validates absolute path,
regular-file type, execute permission, and forbidden-root overlap but does not
invent executable-format, shebang, signature, package, or trust-database policy.

Alternatives rejected:

- A live session helper could reproduce streaming Git externally, but adds an
  RPC/data-plane protocol, session authorization, cancellation, and cleanup for
  no present external use case.
- An in-process Python plugin ABI couples extensions to LibreSBX's environment
  and compatibility policy.
- Giving adapters `msb` and `MSB_HOME` is simple only for one provider and
  breaks the requested driver encapsulation.
- A generic bidirectional file merge DSL would duplicate tool semantics better
  owned by commands such as `genie-sync`.

## Simplicity Case

- **Simplest complete design:** Predeclare regular guest input/output files,
  stage inputs, run one trusted host command, validate declared outputs, and
  copy them back through the current driver.
- **Added machinery:** One coordinator is required because explicit and
  lifecycle sync already share locking/runtime-restoration rules; one internal
  driver boundary is required to keep both Git and staging independent of
  Microsandbox; private staging is required to invoke an ordinary three-path
  merge command.
- **Deferred until measured:** A live helper/RPC, dynamic requests,
  `exec-stream` for external adapters, directories, optional inputs, deletion,
  retries, parallelism, and phase filters require a real integration that
  cannot be expressed with declared regular files.
- **Complexity removed:** No external provider access, protocol JSON schema,
  executable-format policy, plugin registry, package installer, daemon,
  callback server, workflow engine, merge DSL, or recovery framework.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | One public `sbx sync [SELECTOR]` lifecycle replaces `git-sync`. | Users should not need a command per synchronized tool. |
| 2 | Git remains built in and runs first. | It preserves current efficient streaming/ref semantics without publishing a live plugin data plane. |
| 3 | External v1 adapters use predeclared regular-file staging only. | This directly supports Genie without speculative RPC machinery. |
| 4 | The coordinator depends on an internal driver/session interface. | Synchronizers must not know whether the sandbox uses Microsandbox or a future driver. |
| 5 | Adapter authority comes only from existing host global/project config. | Workspace or guest content must not select host code. |
| 6 | Adapters receive fixed argv, a private input/output root, and a small synthetic environment. | Ordinary host commands can integrate without importing LibreSBX or parsing provider state. |
| 7 | Adapters own host transactions and merge semantics; LibreSBX owns guest staging and lifecycle evidence. | This keeps Genie/SQLite policy out of LibreSBX while preserving driver encapsulation. |
| 8 | Output application is ordered and truthfully partial, not cross-filesystem atomic. | A distributed transaction/recovery system is disproportionate; idempotent retry is the usable contract. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Guest-controlled paths influence host executable authority. | High | Load only host config and reject config/executable resolution through project or active writable exposures. |
| 2 | A staged guest file is hostile or changes concurrently. | High | Treat staged bytes as untrusted; serialize per target; make the adapter validate its format and own conflicts. |
| 3 | Host update succeeds but guest write fails. | High | Report a typed partial outcome with completed/skipped writes; require adapter snapshot/idempotency behavior and safe retry. |
| 4 | A future driver cannot implement required copy/exec operations. | Medium | Keep the interface capability-based and fail unsupported operations before adapter invocation. |
| 5 | Large files exhaust host resources. | Medium | Bound each declared input/output and total staging bytes; clean the private directory on every path. |
| 6 | The abstraction grows into a workflow engine. | Medium | One fixed Git-then-adapters pipeline; no dynamic operations, events, retries, filters, or background state in v1. |

## Success Criteria

- [ ] Existing isolated Git synchronization retains its committed-object/ref
  behavior, namespaces, locks, bounded reporting, and lifecycle precedence
  while using no Microsandbox detail above the internal driver/session layer.
- [ ] A fake second driver proves the same coordinator can stage a guest file,
  run an adapter, and apply its output without `msb`, `MSB_HOME`, or
  Microsandbox-specific argv reaching the adapter or synchronizer.
- [ ] Global/project `sync-hook`, `sync-read`, `sync-write`, and
  `no-sync-hook` configuration has deterministic ordering, replacement,
  suppression, provenance, and strict workspace-relative path/alias grammar.
- [ ] With no configured adapter, no external process or staging copy occurs;
  Git behavior changes only through the public `git-sync` to `sync` rename.
- [ ] The Genie-shaped fixture receives one staged guest database and runs a
  three-path merge command against the host database and a declared output.
- [ ] Adapter exit failure changes neither declared guest output; successful
  exit with a missing, symlink, directory, oversized, or escaped output fails
  before any guest write.
- [ ] Multiple declared writes apply in order and retain completed, failed, and
  skipped facts after a partial failure without claiming convergence.
- [ ] Explicit, post-run, post-exec, pre-stop, and pre-remove paths use the
  same lock/runtime envelope; a stopped target is started at most once and
  receives exactly one restoration attempt.
- [ ] Workload failure keeps precedence over post-workload sync failure, while
  pre-stop/pre-remove sync failure prevents the destructive mutation.
- [ ] Adapter timeout, bounded diagnostics, staging cleanup, hostile guest
  bytes, concurrency, idempotent retry, and host-snapshot behavior are covered
  by focused tests and standalone fixture documentation.
- [ ] Help, README, man page, packaging, and enabled real-Microsandbox tests
  describe and prove the staged-file contract with no version bump.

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
