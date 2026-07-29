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

LibreSBX keeps existing Git synchronization built in and unchanged. One fixed
coordinator invokes that opaque Git step where applicable, then invokes ordered
trusted host hooks. While each hook runs, the selected driver materializes a
temporary executable wrapper and LibreSBX exports its path as
`LIBRESBX_GUEST_EXEC`.

For Microsandbox the generated wrapper is the safely quoted equivalent of:

```sh
#!/bin/sh
exec /absolute/path/to/msb \
  exec --no-tty --quiet validated-sandbox-name -- "$@"
```

The wrapper's ordinary stdin/stdout/stderr and exit status are a transparent,
full-duplex guest-command channel. A hook may invoke it any number of times:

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

## Simplicity Case

- One driver-generated executable wrapper is the only new guest-access
  mechanism.
- No socket, broker, context-file protocol, token, RPC, daemon, named pipes,
  workflow DSL, plugin registry, or Git transport rewrite.
- The trusted hook does not require cryptographic capability revocation.
- A future driver that cannot reconstruct exec in a child process must present
  a real use case before another binding is added.

## Acceptance Anchors

- Existing Git sync tests and implementation remain unchanged.
- A shell hook performs at least three alternating guest/host stages and a
  truly interactive full-duplex exchange through ordinary helper stdio.
- A Git-style host hook can theoretically use the wrapper as the command that
  reaches guest `git-upload-pack`, without making Git an external v1 plugin.
- A Genie-shaped hook performs multiple plan/merge/apply rounds without
  LibreSBX-owned database semantics.
- Hook argv is fixed, host environment is inherited with reserved variables
  overwritten, and relevant host project, guest workspace, reason, temporary
  directory, and wrapper paths are exported.
- Nonzero, signal, timeout, output overflow, wrapper cleanup uncertainty, or
  restoration failure returns truthful failed/partial/skipped facts and never
  claims convergence.
- No configured hook means no wrapper, hook process, or hook-specific guest
  operation.

## Explicit Deferrals

- No persistent service, socket or descriptor broker, capability token, or
  context serialization format.
- No declarative pipeline language, retries, parallel hooks, background work,
  hook installation, registry, or package manager.
- No external Git implementation and no refactor of the working built-in Git
  transport.
- No LibreSBX-owned generic copy, merge, transaction, snapshot, or rollback
  protocol.
