# Brainstorm: Host-controlled synchronization hooks

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

A trusted host sync hook needs a driver-neutral way to compose an arbitrary
number of host and guest commands without learning or embedding the active
sandbox driver's invocation mechanics.

## Chosen Direction

LibreSBX removes the already-merged obsolete staged-file,
`PreparedSyncSession`, and `GitByteTransport` path while keeping the pre-staged
built-in Git synchronization opaque and unchanged. For v1, ordered trusted
host hooks are eligible only for LibreSBX-managed isolated workspaces. The
coordinator preserves each durability boundary's current inbound/outbound Git
callback matrix, then invokes hooks. While each hook runs, the selected driver
materializes a temporary executable wrapper and LibreSBX exports its path as
`LIBRESBX_GUEST_EXEC`.

The public explicit operation is `sbx sync [SELECTOR]`. It replaces
`sbx git-sync [SELECTOR]`, preserves selector behavior, and routes built-in Git
plus hooks through the coordinator. `git-sync` is removed with no compatibility
alias.

For Microsandbox the generated wrapper is the safely quoted equivalent of:

```sh
#!/bin/sh
exec /absolute/path/to/msb \
  exec --stream --quiet validated-sandbox-name -- "$@"
```

The wrapper's ordinary stdin/stdout/stderr and exit status are a transparent,
full-duplex guest-command channel for the behavior proven by enabled runtime
tests. No broader arbitrary-signal forwarding claim is made. A hook may invoke
it any number of times:

```sh
"$LIBRESBX_GUEST_EXEC" guest-plan |
  host-plan |
  "$LIBRESBX_GUEST_EXEC" guest-apply
```

Copying is a convention, not a protocol primitive:

```sh
"$LIBRESBX_GUEST_EXEC" cat guest/path > host/path
cat host/path | "$LIBRESBX_GUEST_EXEC" sh -c 'cat > guest/path'
```

A Python hook uses the same wrapper through a small batteries-included client
for checked run/spawn and copy conveniences. There is no in-process plugin ABI
or separate Python transport.

LibreSBX owns locks, target revalidation, runtime preparation/restoration,
fresh host config, wrapper generation/cleanup, hook process supervision,
overall bounds, and truthful ordered outcomes. The hook and host state are
trusted; guest commands, files, and output remain untrusted.

The helper is synchronous and cannot return until guest-command termination is
established. Admission/workload/lifecycle locks remain held through helper and
hook exit. Automatic hook timeout is allowed only after an enabled
Microsandbox test proves helper cancellation terminates the guest command
before return. Without that proof, Microsandbox hooks are unsupported; v1 does
not add a quarantine, broker, protocol, persistent cleanup state, or background
recovery.

The wrapper lives in a new mode-0700 private directory. Before any hook starts,
LibreSBX resolves the private directory, wrapper, hook config/executable, and
every existing parent and rejects any direct, parent, or symlink-resolved
intersection with an active guest-writable host exposure.

## Simplicity Case

- One driver-generated executable wrapper is the only new guest-access
  mechanism.
- No socket, broker, context-file protocol, token, RPC, daemon, named pipes,
  workflow DSL, plugin registry, or Git transport rewrite.
- The trusted hook does not require cryptographic capability revocation.
- A future driver that cannot reconstruct exec in a child process must present
  a real use case before another binding is added.
- Managed isolated workspaces are the complete v1 target set; live-mounted and
  non-Git eligibility wait for a concrete lifecycle/root contract.

## Acceptance Anchors

- The obsolete staged-file, `PreparedSyncSession`, and `GitByteTransport`
  implementation/tests are removed; pre-staged Git behavior remains unchanged.
- Characterization tests preserve the current boundary-specific Git callback
  matrix rather than adding the same Git callbacks everywhere.
- `sbx sync [SELECTOR]` is the sole explicit synchronization command and routes
  through the coordinator. Help, README, man page, and package smoke tests use
  it; `sbx git-sync` is rejected and has no alias.
- The wrapper uses exact `msb exec --stream --quiet SANDBOX -- ARGV` structure.
  Enabled-runtime tests prove exact argv, full-duplex stdio, exact exit status,
  and cancellation-to-guest-termination behavior.
- A driver helper is synchronous; locks remain held through helper/hook exit,
  and automatic timeout is unavailable without proven cancellation.
- Pre-hook exposure tests reject direct wrapper/private-directory placement,
  an exposed parent, and symlink resolution into an exposure.
- A shell hook performs at least three alternating guest/host stages and a
  truly interactive full-duplex exchange through ordinary helper stdio.
- A Git-style host hook can theoretically use the wrapper as the command that
  reaches guest `git-upload-pack`, without making Git an external v1 plugin.
- A complete Genie database synchronization example performs host/guest
  export, transfer, reconciliation with `genie db sync`, and guest apply.
  Database validation, staging, snapshots, and reconciliation remain
  hook-owned rather than LibreSBX semantics.
- Each hook receives exactly one positional reason argument: `sync` for
  `sbx sync`, `post-run` after an attached `sbx run`, `post-exec` after an
  attached `sbx exec`, `pre-stop` before `sbx stop`, or `pre-remove` before
  `sbx rm`. The host environment is inherited with reserved variables
  overwritten, and relevant host project, guest workspace, temporary
  directory, and wrapper paths are exported.
- Nonzero or demonstrated signal-derived exit, proven-cancellable timeout,
  output overflow, wrapper cleanup uncertainty, or restoration failure returns
  truthful failed/partial/skipped facts and never claims convergence.
- No configured hook means no wrapper, hook process, or hook-specific guest
  operation.

## Explicit Deferrals

- No persistent service, socket or descriptor broker, capability token, or
  context serialization format.
- No declarative pipeline language, retries, parallel hooks, background work,
  hook installation, registry, or package manager.
- No external Git implementation and no refactor of the working built-in Git
  transport.
- No hook eligibility for live-mounted, non-Git, or unmanaged workspaces in v1.
- No LibreSBX-owned generic copy, merge, transaction, snapshot, or rollback
  protocol.
- No timeout where guest-command cancellation is unproven, and no quarantine
  or persistent recovery subsystem.
