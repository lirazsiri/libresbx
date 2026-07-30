# Design: Host-controlled synchronization hooks

| Field | Value |
|-------|-------|
| **Slug** | `extensible-sync-integrations` |
| **Date** | 2026-07-29 |
| **WRS** | 100/100 |

## Problem

LibreSBX has reliable built-in Git synchronization but no driver-neutral way
for a trusted host hook to compose an arbitrary number of host and guest
commands during the same synchronization boundary. Tool-specific state such as
a Genie database therefore drifts between host and guest unless LibreSBX grows
tool-specific merge logic or exposes Microsandbox commands.

## Scope

### IN

- Keep existing Git synchronization implementation, transport, ref semantics,
  reporting, and tests unchanged as the built-in first synchronization step
  where it is already applicable.
- Remove the already-merged obsolete staged-file synchronization path and its
  `PreparedSyncSession`/`GitByteTransport` abstractions and focused tests. This
  restores the pre-staged built-in Git boundary; it does not replace or
  externalize Git.
- Add ordered trusted host sync hooks through the existing global/project
  configuration hierarchy:

  ```text
  sync-hook NAME ABSOLUTE_EXECUTABLE
  no-sync-hook NAME
  ```

- Replace the public `sbx git-sync [SELECTOR]` command with
  `sbx sync [SELECTOR]`. The renamed explicit operation routes through the
  Git-then-hooks coordinator while preserving selector behavior. Remove
  `git-sync`; the 0.x release gets no compatibility alias.
- Give each hook a temporary driver-generated executable through
  `LIBRESBX_GUEST_EXEC`. Invoking it with guest argv provides transparent
  full-duplex stdin/stdout/stderr and the guest command's exit status.
- Permit any number of sequential or pipelined guest-exec invocations inside
  one hook; the hook owns its tool-specific protocol and host commands.
- Pass the synchronization reason as the hook's sole positional argument.
  Export the canonical host project, managed guest workspace, private hook
  temporary directory, and guest-exec path while inheriting the trusted host
  environment and overwriting reserved `LIBRESBX_SYNC_*` values.
- Provide a small Python client over the same helper executable for checked
  run/spawn and copy conveniences; Python is a binding, not a separate plugin
  ABI or transport.
- Support hooks in v1 only for LibreSBX-managed isolated workspaces. Invoke the
  coordinator at explicit sync and applicable post-run/post-exec and
  pre-stop/pre-remove durability boundaries under existing
  admission/workload exclusion and one runtime preparation/restoration
  envelope.
- Publish shell and Python fixtures, including a complete Genie database
  reconciliation hook using `genie db sync` and an interactive full-duplex
  proof.

### OUT

- Refactoring or externalizing the existing Git transport, fetch, bundle, ref,
  lifecycle, or reporting mechanics.
- A socket, socketpair, named-pipe, callback broker, RPC service, inherited
  descriptor protocol, context-file format, capability token, daemon, or
  persistent helper.
- A declarative pipeline/workflow language, hook registry/installer, package
  manager, retries, filters, parallel hooks, background synchronization, or
  detached hook/helper processes.
- LibreSBX-owned file-copy semantics, merge algorithms, database validation,
  conflict handling, snapshots, rollback, or cross-system transactions.
- Treating the trusted host hook, host environment, or driver-generated
  wrapper as adversarial. Active guest-writable host exposure remains the
  boundary that can invalidate hook authority.
- A `git-sync` compatibility alias or a version bump outside release work.
- Hook eligibility for live-mounted, non-Git, or unmanaged workspaces. V1 does
  not invent target lifecycle or guest-root reconstruction for those modes.

## Approach

### One coordinator, opaque Git, then hooks

The coordinator owns fixed ordering and outcomes:

```text
resolve and revalidate durable target
acquire admission and exclusive workload exclusion
prepare target through the existing driver/lifecycle path
inspect current writable host exposures
load fresh target-root hook configuration
run the existing boundary-specific built-in Git callback(s)
run configured host hooks sequentially
restore the target once
return ordered Git/hook/restoration facts
```

Built-in Git remains opaque. The coordinator preserves the current callback
matrix rather than homogenizing boundaries: each explicit, post-workload,
pre-stop, and pre-remove path calls exactly the outbound/inbound Git callbacks
it calls today, in today's order, and hooks start only after that boundary's
applicable Git work succeeds. No Git type accepts a new session, transport,
wrapper, FIFO, or hook object. Existing isolated-Git outbound/inbound mechanics
remain where they are.

Hooks run only after successful or not-applicable Git. First hook failure stops
later hooks. Successful earlier effects are retained. With no configured hook,
the coordinator creates no wrapper and starts no hook-specific process.

### Driver-generated guest-exec wrapper

For an eligible managed isolated target, the driver interface gains one narrow
operation:

```text
materialize_guest_exec(prepared_target, private_directory) -> absolute_path
```

The returned path is an executable ordinary file in a newly created
LibreSBX-owned mode-0700 private hook directory. The fully resolved private
directory, wrapper, and every existing parent component must be outside every
active guest-writable host exposure. Resolution follows symlinks before the
hook starts; a direct match, exposed parent, or symlink into an exposure is a
pre-hook rejection. It has one purpose: synchronously execute the hook-supplied
argv in the already-prepared guest while relaying stdin, stdout, stderr, and
the demonstrated exit status.

For Microsandbox, LibreSBX writes a mode-0700 shell wrapper with validated and
shell-quoted fixed host arguments:

```sh
#!/bin/sh
exec '/absolute/path/to/msb' \
  exec --stream --quiet \
  'validated-sandbox-name' -- "$@"
```

Required driver environment such as the effective state root is embedded or
exported using safely quoted trusted values. The wrapper never uses `eval`,
joins hook argv into a string, or invokes an implicit shell. The explicit
`"$@"` preserves argument boundaries. If a hook wants guest shell syntax, it
must explicitly invoke `/bin/sh -c ...`.

No IPC returns to the parent. The parent holds lifecycle and workload locks
through every helper invocation, hook exit, and verified guest-command
termination. Each wrapper process independently invokes the driver's ordinary
exec surface against that target.

Driver hook support requires a synchronous helper: it cannot return until the
guest command's termination is established. Killing or timing out only the
host wrapper is insufficient. Automatic hook timeout is enabled only when an
enabled-runtime test proves that cancellation of the provider helper
terminates the corresponding guest command before control returns. The
Microsandbox v1 is gated on that proof for `msb exec --stream`; if the proof
fails, Microsandbox hooks remain unsupported rather than adding a quarantine,
broker, background cleanup state, or an unsafe timeout. No stronger claim is
made about arbitrary POSIX signal forwarding.

Wrapper deletion is cleanup, not a security claim. The trusted hook could copy
the wrapper or its trusted arguments; v1 adds no token or revocation protocol.
The guest never receives the host wrapper path or host configuration.

### Hook contract

LibreSBX invokes each configured absolute executable directly, without a shell:

```text
/absolute/hook REASON
```

`REASON` is the hook's sole positional argument. It identifies the trigger:
`sync` for `sbx sync`, `post-run` after an attached `sbx run`, `post-exec`
after an attached `sbx exec`, `pre-stop` before `sbx stop`, or `pre-remove`
before `sbx rm`.

The hook CWD is the canonical host project. It inherits the trusted host
environment after LibreSBX removes any caller-supplied reserved
`LIBRESBX_SYNC_*` keys and sets:

```text
LIBRESBX_SYNC_HOOK         configured hook name
LIBRESBX_SYNC_HOST_PROJECT canonical absolute host project
LIBRESBX_SYNC_GUEST_ROOT   managed absolute guest workspace
LIBRESBX_SYNC_TMPDIR       private absolute host temporary directory
LIBRESBX_GUEST_EXEC        driver-generated absolute executable
```

The hook may run any number of guest commands. Ordinary process stdio is the
contract:

```text
hook/helper stdin  -> guest command stdin
hook/helper stdout <- guest command stdout
hook/helper stderr <- guest command stderr
helper exit status <- guest command status
```

This is full duplex: stdin and stdout remain simultaneously active. Linear
shell pipes are only one composition style. Interactive tools such as Git may
drive the helper directly through both streams.

Copying is intentionally not a LibreSBX protocol primitive. Shell hooks may use
`cat`, `tar`, database exporters, or their own safe temporary/rename scheme.
The Python client wraps the same executable and provides checked `run`,
`popen`, `copy_from`, and `copy_to` conveniences without promising generic
atomicity or database semantics.

Hook stdout and stderr are bounded diagnostics. Hooks that internally stream
large data must consume it within their own pipelines rather than emit it as
final diagnostic output. For a driver with proven synchronous cancellation,
the parent may supervise the hook and all non-detached host descendants as one
owned process group with one wall deadline. Without that proof, the driver is
not hook-capable and LibreSBX does not start the hook. Detached/background
execution is unsupported.

### Configuration and authority

Global definitions establish ordered slots. A project definition with the same
name wholly replaces the executable in that slot. New project names append in
project order. Project-only `no-sync-hook NAME` suppresses one global slot.
Duplicate names within one document, suppression of an undefined global name,
extra fields, malformed names, and non-absolute executables are configuration
errors. Effective definitions retain config path and line provenance.

The host project, host environment, global/project configuration, driver
state, and generated wrapper are trusted. Project-local hook executables are
allowed. After workload exclusion and current exposure inspection, LibreSBX
rejects config, hook executable, private temporary directory, wrapper, or any
resolved parent chain that intersects an active guest-writable host exposure.
Direct paths, exposed parents, and symlink resolution into an exposure are
checked before hook invocation. Guest labels, files, output, or argv never
select the host hook executable or wrapper location.

### Lifecycle and failure facts

Existing admission-before-workload ordering remains authoritative. No process
blocks for admission while retaining a shared workload lease. Explicit sync
refuses a busy target without hook activity. Post-run/post-exec releases its
shared lease before admission, drains gap entrants under exclusive workload
exclusion, and revalidates the target. Pre-remove reuses its existing
exclusion; pre-stop adopts the same admission-first drain. Successful removal
supersedes a later post-workload boundary.

The existing lifecycle code prepares/restores the sandbox; external hooks do
not introduce a replacement `PreparedSyncSession`. Runtime transition
uncertainty remains a lifecycle outcome and receives at most one conservative
restoration attempt.

Failure before hook invocation records failed/host-unchanged. Once the hook
starts, any nonzero or demonstrated signal-derived exit, proven-cancellable
timeout, diagnostic overflow, wrapper-file or owned host-process cleanup
uncertainty, or later restoration failure records
partial/host-may-have-changed because arbitrary host or guest commands may
already have committed effects. The synchronous guest helper does not return a
"guest termination uncertain" result. Later hooks are skipped. Workload
failure keeps precedence over post-workload sync failure;
pre-stop/pre-remove failure blocks the requested destructive mutation.

The hook owns semantic idempotency, retries, host locking, validation,
snapshots, conflict handling, and safe replacement. LibreSBX never rolls back
hook effects or claims cross-host/guest atomicity.

### Alternatives rejected

- **One predeclared staged file:** simple for Genie but prevents repeated
  export/reconciliation/apply operations and interactive protocols, and leaves
  the hook unable to access the live guest.
- **Generic `PreparedSyncSession` exposed to all synchronizers:** keeps drivers
  hidden but needlessly rewrites working Git transport and exports lifecycle,
  execution, and file operations as a broad in-process interface.
- **Private Unix-socket broker:** supports non-reconstructable in-process driver
  state but adds framing, authentication/lifetime, multiplexing, cancellation,
  and broker cleanup without a current driver that needs it.
- **Inherited file descriptor/socketpair:** avoids a filesystem endpoint but
  complicates repeated shell invocations and still requires a protocol.
- **Named pipes or Bash `coproc`:** technically full duplex but make descriptor
  ordering, portability, and cleanup part of the public hook contract.
- **Declarative workflow plan:** avoids callbacks but creates a new DSL and
  cannot naturally host arbitrary interactive protocols.

## Simplicity Case

- **Simplest complete design:** Run a trusted host hook with one
  driver-generated executable that transparently execs guest argv over ordinary
  stdio; keep Git opaque and unchanged.
- **Added machinery:** Ordered hook configuration is required for multiple
  tools; one generated wrapper is required to hide the active driver from shell
  hooks; existing locks/lifecycle supervision are reused; a thin Python client
  is required only to provide the requested readable binding over the same
  executable.
- **Deferred until measured:** Another driver binding is considered only when a
  real supported driver cannot generate a reconstructable exec helper.
  Live-mounted/non-Git eligibility, persistent brokers, retries, parallelism,
  installation, and workflow machinery require concrete adoption evidence.
- **Complexity removed:** No Git transport rewrite, prepared-session capability
  bundle, staging artifact protocol, mapping schema, socket/RPC, token,
  context-file format, daemon, registry, or rollback framework.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Existing Git sync remains opaque with its boundary-specific callback matrix. | The feature needs lifecycle composition, not a rewrite or homogenization of reliable Git plumbing. |
| 2 | Guest execution over ordinary process stdio is the sole shell primitive. | It is naturally full duplex and composes with existing host tools. |
| 3 | Each driver materializes a temporary executable wrapper. | It hides provider mechanics without IPC or a public driver command string. |
| 4 | The Microsandbox wrapper uses exact validated `exec --stream --quiet SANDBOX -- "$@"` structure. | This preserves argv, uses the proven full-duplex mode, and avoids `eval`, word splitting, or implicit shell execution. |
| 5 | Hooks inherit trusted host environment with reserved values overwritten. | General-purpose host tools should work without reconstructing their environment; host state is trusted. |
| 6 | Copy is convention/client sugar, not a LibreSBX protocol. | `cat`, `tar`, and tool-specific exporters already compose over guest exec. |
| 7 | The hook controls arbitrary rounds; LibreSBX controls lifecycle and total outcome. | Tool semantics stay outside LibreSBX while durability boundaries remain consistent. |
| 8 | No cryptographic revocation protects the wrapper from the trusted hook. | It adds no protection at the actual guest/host trust boundary. |
| 9 | Shell and Python are bindings over the same wrapper. | One execution model avoids divergent plugin protocols. |
| 10 | V1 hook eligibility is limited to managed isolated workspaces. | This reuses an established target identity, lifecycle, and guest root without inventing live-target reconstruction. |
| 11 | A driver is hook-capable only with a synchronous, cancellation-proven helper. | Locks cannot be released while an unverified guest command may still be running. |
| 12 | Wrapper and private-directory resolved chains must avoid all active writable exposures. | Trusted wrapper authority must not be placed under guest-writable host state. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Hook backgrounds or detaches work that outlives supervision. | High | Unsupported; keep lifecycle/workload locks through synchronous helper and hook exit. |
| 2 | Provider exec cancellation does not prove the guest command stopped. | High | Gate driver support on an enabled-runtime cancellation proof; without it, do not run hooks or add an automatic timeout. |
| 3 | Hook or guest command changes host/guest state before later failure. | High | Every post-start failure is partial; hook owns idempotency/snapshots and retry safety. |
| 4 | Active guest-writable exposure replaces hook authority. | High | Before invocation, reject direct, parent, or symlink-resolved intersection for config, executable, private directory, and wrapper chains. |
| 5 | Generated wrapper corrupts argv or enables shell injection. | High | Validate trusted fixed values, use a tested shell-quote encoder, exact `msb exec --stream --quiet` argv, direct `exec`, and final `"$@"`; never `eval`. |
| 6 | Final hook stdout/stderr or runtime exhausts resources. | Medium | Bound diagnostics; enable a wall timeout only after cancellation is proven; hook consumes internal data streams itself. |
| 7 | A future driver cannot implement a standalone helper. | Medium | Mark external hooks unsupported for that driver until a concrete binding is designed. |
| 8 | Shell copy convention follows guest symlinks or writes partially. | Medium | Treat copy semantics as hook-owned; document safer temp/rename patterns and provide explicit Python conveniences without a false generic-atomicity guarantee. |
| 9 | A uniform coordinator accidentally changes when inbound/outbound Git runs. | Medium | Characterize and preserve the current boundary-specific Git callback matrix; add hooks after, not inside, applicable Git callbacks. |

## Success Criteria

- [ ] The wish removes the already-merged obsolete staged-file implementation,
  `PreparedSyncSession`, `GitByteTransport`, and their focused tests, while the
  pre-staged built-in Git synchronization implementation, transport, ref
  semantics, and focused tests remain opaque and unchanged.
- [ ] The Microsandbox driver produces a mode-0700 private directory and
  executable wrapper whose exact resolved argv is the safely quoted equivalent
  of `MSB exec --stream --quiet SANDBOX -- "$@"`; fixed environment and
  arbitrary argv are preserved without `eval`, implicit shell parsing, or
  provider details in hook configuration.
- [ ] Enabled real-Microsandbox tests assert the wrapper's exact provider argv,
  simultaneous full-duplex stdin/stdout, stderr, exact demonstrated exit
  status, and cancellation behavior. Cancellation passes only when terminating
  the helper establishes guest-command termination before return; no broader
  arbitrary-signal forwarding claim is required.
- [ ] The helper is synchronous, and admission/workload/lifecycle locks remain
  held through each helper invocation, hook exit, established guest-command
  termination, and restoration. A driver without the enabled cancellation
  proof is hook-unsupported and receives no automatic hook timeout.
- [ ] Before any hook starts, fully resolved config/executable and private
  directory/wrapper paths, including every existing parent, are checked against
  every active guest-writable exposure. Focused tests reject direct placement,
  an exposed parent, and a symlink resolving into an exposure.
- [ ] A shell fixture proves simultaneous stdin/stdout full duplex through the
  wrapper and at least three alternating guest/host pipeline stages.
- [ ] A complete Genie database synchronization example performs host/guest
  export, transfer, reconciliation with `genie db sync`, and guest apply
  through repeated helper invocations. Database validation, staging,
  snapshots, and reconciliation remain hook-owned rather than LibreSBX
  semantics.
- [ ] A Python fixture uses the shipped client over the same helper for checked
  execution and copy conveniences; shell and Python observe the same proven
  exit, cancellation, and diagnostic behavior.
- [ ] Global/project hook definitions, replacement/append/suppression,
  provenance, fresh target-root loading, and active writable-exposure checks
  are deterministic and tested.
- [ ] Characterization tests preserve the current boundary-specific Git
  callback matrix for sync, post-run, post-exec, pre-stop, and pre-remove
  paths; hooks run afterward under admission/workload exclusion, target
  revalidation, and one preparation/restoration envelope without adding Git
  callback(s) to a boundary that does not have them today.
- [ ] `sbx sync [SELECTOR]` is the sole public explicit synchronization
  command, preserves existing selector behavior, and routes built-in Git plus
  configured hooks through the coordinator. `sbx git-sync` is removed and
  rejected; no alias or fallback remains.
- [ ] Git failure skips every hook; hook failure skips later hooks; every
  post-start failure is partial/host-may-have-changed; restoration uncertainty
  prevents convergence and destructive mutation.
- [ ] V1 hooks run only for LibreSBX-managed isolated workspaces.
  Live-mounted, non-Git, and unmanaged hook eligibility is explicitly deferred
  and no lifecycle/root reconstruction is added for those modes.
- [ ] With no configured hook, no wrapper, hook process, hook-specific provider
  command, or hook temporary directory is created.
- [ ] Help, README, man page, and package smoke tests document and exercise
  `sbx sync [SELECTOR]`, contain no `git-sync` command, and agree with focused,
  full, and enabled real-Microsandbox hook proofs; project version is unchanged.
- [ ] No socket, broker, protocol, persistent cleanup state, quarantine, or
  background recovery subsystem is added.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `7fac60d1bb99e7541307f3ac13dbbb5a4ff937294888cfa02a86c56f80478c0c`
- **Reviewer:** staged_sync_design_review
- **Reviewed at:** 2026-07-29T02:58:37.000Z
<!-- genie-design-review:end -->
