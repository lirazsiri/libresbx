# Wish: Live Sandbox Port Forwarding

| Field | Value |
|-------|-------|
| **Status** | BLOCKED |
| **Slug** | `live-sandbox-port-forwarding` |
| **Date** | 2026-08-23 |
| **Author** | z |
| **Appetite** | medium |
| **Branch** | `wish/live-sandbox-port-forwarding` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Summary

LibreSBX will add a `sbx ports` command that publishes and unpublishes sticky
TCP mappings through Microsandbox's existing `msb ssh serve --stdio`
transport. A small detached LibreSBX helper will preserve each resolved host
port in desired state while its sandbox is stopped, restore the forward on
that exact port when that sandbox
restarts, and remove the desired mapping on unpublish, confirmed sandbox
absence, or successful `sbx rm`, without changing Microsandbox or installing a
system service.

## Problem

LibreSBX currently has no command that can make a sandbox's guest TCP port
reachable from the host after the initiating CLI exits or retain that mapping
across an ordinary sandbox stop and restart. A background SSH process alone
loses both the listener and the user's desired configuration when the sandbox
stops.

## Direct-Wish Rationale

The released `msb ssh serve --stdio` transport, bounded host-only helper,
explicit rejection of service-manager alternatives, and
executable publish, stop/restart restoration, removal, and unpublish criteria
make this plan testable without a separate brainstorm.

## Scope

### IN

- Add `sbx ports [SANDBOX]` with repeatable `--publish`, repeatable
  `--unpublish`, listing, and `--json` behavior modeled on `dockersbx ports`.
- Add a ports-specific singular resolver mode over the ordinary LibreSBX
  inventory. An omitted selector succeeds only when exactly one sandbox is
  associated with the current directory and never falls back globally. An
  explicit name resolves a local exact match, then local fragments; any
  remaining local ambiguity fails locally. It considers global exact and
  fragment matches only when there are zero local candidates. Explicit
  existing-directory selectors keep the shared resolver's directory meaning
  and must match exactly one associated sandbox; zero or multiple matches fail
  before mutation. `/` is invalid for this singular command.
- Accept `[[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]`, including an omitted
  host port for allocation of an ephemeral port. Require brackets around IPv6
  literals, with `[::1]:3000:8080/tcp6` as the canonical explicit form.
  Support TCP, TCP4, and TCP6; bind omitted host addresses to loopback and
  require an explicit address for broader host exposure.
- Supervise each desired mapping with one detached host helper process. While
  the sandbox is running, the helper owns an OpenSSH local forward whose
  `ProxyCommand` is the discovered absolute
  `msb ssh serve SANDBOX --stdio` invocation. While it is stopped, the same
  helper remains alive in `waiting` without holding a listener, periodically
  inspects sandbox status without invoking `msb ssh serve`, and attempts the
  exact listeners when the sandbox becomes running. An unavailable exact port
  reports `conflict`, retains desired state, and retries without reallocating.
- Generate one dedicated LibreSBX Ed25519 forwarding key in trusted host state
  and authorize its public half through the idempotent public
  `msb ssh authorize --file` command. This intentionally mutates the selected
  `MSB_HOME` authorized-keys data through its public CLI, while leaving
  Microsandbox source and runtime code untouched. Use one isolated known-hosts
  file and deterministic `HostKeyAlias` entries scoped by the canonical
  provider namespace and sandbox incarnation. Retain an entry across stop and
  restart only while that incarnation remains unchanged.
- Accept only LibreSBX-managed sandboxes whose inspected active labels contain
  `sbx.managed=true`, a validated 64-lowercase-hex `sbx.identity`, and a
  validated 32-lowercase-hex `sbx.creation`. Define the mapping owner as a
  collision-safe digest of the canonical effective `MSB_HOME`, exact sandbox
  name, validated identity, and creation label. Namespace every desired-state,
  worker, lock, key, and known-hosts lookup by that owner. Recompute and compare
  it before every reconnect. A creation mismatch is replacement: quiesce and
  retire the old desired mapping and trust entry without invoking
  `msb ssh serve` for the replacement.
- Store authoritative desired mapping state and its permanently resolved host
  port separately from the replaceable worker lease containing PID and
  `/proc` start time. Make exact republishing idempotent, retain conflicts for
  retry, clean stale leases without deleting desired mappings, and serialize
  mutation per owner.
- Integrate managed `sbx stop` and `sbx rm` with forwarding coordination. Set
  an authoritative quiesce marker and drain the owned SSH child before the
  provider lifecycle call. Stop success retains desired mappings in `waiting`;
  stop failure clears quiesce and resumes. Removal success retires mappings,
  trust, and workers; removal failure clears quiesce and resumes. A cleanup
  failure after successful removal leaves a terminal tombstone that can be
  reconciled later and can never reconnect.
- Cover selector behavior, spec parsing, state concurrency, worker lifecycle,
  reconnect behavior, CLI output, help, README, man page, packaging, and a real
  Microsandbox end-to-end publish/stop/restart/unpublish and removal flow.

### OUT

- Changes to Microsandbox source, CLI implementation, VM runtime, or network
  policy, and direct edits to `MSB_HOME` outside the public authorization CLI.
- UDP, UDP4, or UDP6 forwarding. The selected SSH direct-TCP transport cannot
  carry datagrams; those protocol suffixes fail before any host process starts.
- A systemd unit, launch service, root service, always-running global daemon,
  dependency on `autossh`, or a new host package installation.
- Persistence across host reboot or user logout. Desired configuration remains
  on disk, but unattended helper resurrection requires a later LibreSBX ports,
  run, start, or reuse lifecycle invocation in the same user session.
- Retaining mappings after confirmed sandbox absence or successful removal, or
  transferring mappings to a newly created sandbox that reuses an old name.
- Creation-time port configuration, `msb create --port` integration,
  or changes to the older `sandbox-network-management` wish.
- Implicit non-loopback exposure or automatic firewall changes.
- A package version bump; release work owns version changes.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use `msb ssh serve --stdio` through OpenSSH local forwarding. | It is the released Microsandbox interface already proven to carry host-to-guest TCP connections, so LibreSBX does not need a proxy protocol or Microsandbox patch. |
| 2 | Run one detached LibreSBX supervisor per desired mapping. | A per-mapping worker needs no global daemon or control socket. It owns at most one SSH child while running and holds no listener while stopped. Bounded measurements must precede any future shared-worker design. |
| 3 | Separate authoritative desired mapping state from a replaceable worker lease. | Listing, restoration, and exact unpublish depend on the desired record, not a process. PID plus `/proc` start time prevents signaling a reused PID. A dead or stale lease is removed and replaced without deleting desired configuration. |
| 4 | Keep stopped-sandbox mappings in `waiting` and remove them only on explicit or confirmed terminal events. | Sticky mappings preserve the exact resolved port without monopolizing it while stopped. Unpublish, confirmed absence, successful `sbx rm`, and sandbox-incarnation replacement retire desired state. Failed `sbx rm` retains it. |
| 5 | Resolve an omitted host port once and never reallocate it after initial publish succeeds. | The resolved port is permanent mapping identity. No socket is held in `waiting`. If OpenSSH cannot restore the exact bind, the helper reports `conflict`, retains desired state, and retries that port after it becomes available. |
| 6 | Represent each requested mapping as one logical mapping with an ordered concrete-listener array. | One `tcp` request can require both `127.0.0.1` and `::1`; explicit expansion makes atomic readiness, release, and output testable without pretending they are separate user mappings. |
| 7 | Add ports-specific selector resolution rather than changing the shared default. | Ports needs sole-CWD omission and strict local ambiguity behavior, while existing commands must retain their current selector contract. |
| 8 | Reject simultaneous publish and unpublish flags in v1. | Repeated flags of one mutation kind cover batch use without adding transaction planning and mixed-operation rollback rules. |
| 9 | Scope ownership and SSH trust to the canonical provider namespace and exact sandbox incarnation. | The owner digest includes the canonical effective `MSB_HOME`, exact name, validated `sbx.identity`, and fresh `sbx.creation`. It separates identical names in different namespaces and same-name, identical-config recreation. Missing or malformed managed labels are rejected. |
| 10 | Coordinate LibreSBX-managed stop and removal with an authoritative quiesce marker, and check incarnation and status before each serve spawn. | The marker and SSH-child drain provide a hard no-reconnect boundary for LibreSBX lifecycle commands. Direct external `msb stop` or `msb rm` remains best-effort because provider inspection and serve spawn are not atomic. |
| 11 | Reconcile workers from every ports invocation and managed run, start, or reuse lifecycle path. | Desired configuration is authoritative. A later LibreSBX invocation replaces a missing worker; helper death with no later LibreSBX invocation is outside the user-session restoration contract. |
| 12 | Bound one worker per mapping with implementation constants that satisfy explicit acceptance limits. | Provider inspection times out within 2 seconds, stopped-state polling is at most 1 second, reconnect delay starts at 250 milliseconds and caps at 2 seconds, and SSH readiness times out within 5 seconds. With a successful first inspection and no bind conflict, restoration is active within 8 seconds of the sandbox becoming running. |

## CLI Contract

```text
sbx ports [SANDBOX] [--json]
          [--publish [[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]]...
          [--unpublish [HOST_IP:]HOST_PORT:SANDBOX_PORT[/PROTOCOL]]...
```

Without mutation flags, the command lists the selected sandbox's desired
mappings and their current state. `--publish` and `--unpublish` may each repeat,
but using both kinds in one invocation is an error before key, state, listener,
or worker mutation.

Supported protocol suffixes are `tcp`, `tcp4`, and `tcp6`; the default is
`tcp`. With no host address, `tcp4` binds `127.0.0.1`, `tcp6` binds `::1`, and
`tcp` binds both loopbacks when IPv6 loopback is available, otherwise only
IPv4. An IPv6 host literal must be bracketed in input and canonical human
output. An explicit address must agree with the protocol family. A missing
host port allocates one host port that every concrete listener for the logical
mapping can claim, and prints the resolved mapping. That resolved host port is
the permanent identity used for listing, restoration, and exact unpublish; it
is never silently reallocated after publish succeeds.

Human listing shows host listener, guest destination, protocol, and one of
`active`, `reconnecting`, `waiting`, or `conflict`. `waiting` means the
sandbox is stopped and no concrete listener is held; `conflict` means at least
one exact listener could not be restored while the sandbox is running
and the desired mapping remains queued for retry. JSON output is one object
containing the sandbox name and an ordered `ports` array. Each logical mapping
has its resolved host port, sandbox port, protocol, status, ordered `listeners`
array, and
`ipv6_status` of `available`, `unavailable`, or `not-requested`. Concrete
listeners are ordered IPv4 before IPv6; JSON stores bare IP literals while
canonical human mapping strings bracket IPv6 literals. When plain `tcp` runs
on a host without IPv6 loopback, the mapping remains `active`, its listeners
contain only `127.0.0.1`, its `ipv6_status` is `unavailable`, and human output
adds `IPv6 unavailable`. Output is deterministic and inert when a
provider-sourced sandbox name is rendered.

Publishing requires the selected sandbox to be running and reports success
only after OpenSSH confirms every concrete listener for every new logical
mapping. Partial initial dual-loopback readiness fails atomically: the helper
stops its SSH child, releases all listeners for that logical mapping, and
removes its new desired state. If any new mapping fails, the command rolls back
mappings started by that invocation and preserves pre-existing mappings.

Each accepted mapping records an owner digest over unambiguous, length-prefixed
fields: the canonical effective `MSB_HOME`, exact sandbox name, validated
`sbx.identity`, and validated `sbx.creation`. Canonicalization uses LibreSBX's
effective provider-home resolution, expands it to an absolute path, and
resolves symlinks. All state paths, locks, dedicated client keys, known-hosts
aliases, and worker leases include the provider-namespace digest, so two
isolated `MSB_HOME` trees cannot share state or trust. Ports rejects a sandbox
unless it is marked `sbx.managed=true` and both identity labels have their
required lowercase-hex forms.

When a sandbox stops, the worker retains desired state, releases its SSH child
and listeners, and reports `waiting`. It periodically checks sandbox status
without calling `msb ssh serve`. Before every reconnect it freshly inspects the
managed labels, recomputes the owner digest, and compares all four incarnation
inputs. If `sbx.creation` or another owner field differs, it treats the sandbox
as a replacement: it sets quiesce, terminates any old SSH child, retires the
old desired mapping, worker lease, and trust entry, and never invokes serve for
the replacement. If the same owner is running, it checks status immediately
before OpenSSH claims the exact listeners. An unavailable bind reports
`conflict`; subsequent bounded retries use the same desired port and never
choose a replacement. Provider inspection times out within 2 seconds, waiting
polls occur at most 1 second apart, reconnect backoff starts at 250 milliseconds
and caps at 2 seconds, and SSH readiness times out within 5 seconds. With the
first inspection successful and no bind conflict, restoration completes within
8 seconds of the sandbox becoming running.

Unpublishing matches the canonical logical mapping in active, reconnecting,
waiting, or conflict state, validates its worker PID and `/proc` start time
against the separate worker lease, waits for every concrete listener to
release, and then removes desired state. A stale or dead worker lease is
cleaned without deleting the desired mapping before the requested mutation is
applied. A missing exact mapping is an error.

Before LibreSBX-managed `sbx stop` or `sbx rm` calls the provider, it sets a
persisted authoritative quiesce marker for the current owner and waits for the
worker to terminate and drain its SSH child. Stop success retains desired state
and a waiting worker; stop failure clears quiesce and resumes the mapping.
Removal success retires desired state, trust, and worker. Removal failure clears
quiesce and resumes. If post-removal cleanup fails, the owner remains in a
terminal cleanup tombstone that never reconnects and is retried on later
reconciliation. Direct `msb stop` or `msb rm` cannot receive this hard ordering
guarantee: the worker still checks status immediately before serve, but provider
inspect and spawn are not atomic.

Every ports listing or mutation and every managed LibreSBX run, start, or reuse
path reconciles desired mappings and restarts missing workers. Stale lease
cleanup alone never removes desired configuration. Helper death with no later
LibreSBX invocation is out of scope. Managed stop and removal with no desired
mappings take the existing path with no new provider inspections or commands;
their before-and-after median and p95 latency is measured and reported.

## Simplicity Case

- **Simplest complete design:** Parse the Docker-style TCP mapping, resolve one
  existing sandbox with the ports-specific selector mode, and launch one
  detached packaged Python helper that repeatedly runs an OpenSSH `-N -L`
  child over `msb ssh serve --stdio` while the sandbox is running. Store the
  desired mapping and enough process identity to list or stop that helper
  safely; while stopped, keep that helper in `waiting` without holding the
  port until the same sandbox incarnation runs again.
- **Added machinery:** A dedicated SSH key is required for unattended
  authentication. Per-mapping state is required for later CLI invocations.
  The retry loop is required because an unsupervised SSH process already
  demonstrated that a dropped connection silently removes the listener.
  A namespace-and-incarnation owner digest is required to reuse trust across
  restart without conflating different provider homes or replacements. One
  concrete-listener array is required because plain `tcp` can bind two host
  address families atomically. Existing stop and removal routes need small
  coordination hooks so managed lifecycle transitions cannot race reconnect.
- **Deferred until measured:** Consolidate mappings into one shared SSH master
  only if process or connection measurements show material overhead. Add host
  reboot or logout persistence only if users require a machine-session
  lifecycle beyond this feature. Consider UDP only if the provider exposes an
  off-the-shelf datagram transport.
- **Complexity removed:** No system service, shared daemon, IPC protocol,
  SQLite schema, custom TCP proxy, guest payload, provider patch, firewall
  manager, or automatic sandbox start. Status polling is confined to workers
  that already own desired mappings; no unrelated sandbox is inspected and no
  stopped mapping monopolizes a host port.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] `sbx ports --publish 8080:8080` in a directory with exactly one running
  associated sandbox makes its guest TCP service reachable at
  `127.0.0.1:8080` after the command exits.
- [ ] The selector may be omitted only for one current-directory sandbox. A
  supplied selector resolves a local exact match before local fragments;
  multiple local candidates fail without consulting global inventory. Global
  exact and fragment resolution occurs only with zero local candidates.
  Explicit existing-directory selectors preserve their shared meaning and
  require exactly one associated sandbox; `/` is invalid. Zero, ambiguous, and
  invalid cases fail before keys, state, listeners, or workers are changed,
  while selector regressions prove every existing command remains unchanged.
- [ ] Listing without mutation reports desired mappings in stable human and
  JSON formats, including the allocated host port for an ephemeral publish and
  accurate `active`, `reconnecting`, `waiting`, or `conflict` status.
- [ ] A dropped SSH child is replaced by the same detached helper and the host
  listener returns without another `sbx` invocation while the sandbox is
  running. When the sandbox stops, the helper stays alive, retains desired
  state without holding any concrete listener, reports `waiting`, and does not
  invoke `msb ssh serve`; when the same owner incarnation restarts, it restores
  the exact listeners automatically within the bounded restore contract.
- [ ] An explicitly requested or ephemeral host port is resolved once and
  never silently reallocated. While stopped, another process may bind it. A
  restore failure then reports `conflict`, retains desired state, and retries
  that exact port after later sandbox-status or port-availability checks.
- [ ] `--unpublish` terminates only the helper that owns the exact mapping in
  any state, releases every concrete host listener, and removes its desired
  state. Dead or stale worker cleanup never removes desired state by itself.
- [ ] Confirmed sandbox absence retires the worker, desired state, and that
  identity's host-key alias. Successful `sbx rm` does the same for every
  mapping after provider removal succeeds; failed `sbx rm` retains them. A
  cleanup failure after successful removal leaves a terminal tombstone that
  never reconnects and is reconciled later.
- [ ] Exact republishing is idempotent. Initial conflicting listeners, invalid
  ports, family mismatches, unsupported UDP suffixes, stopped sandboxes, SSH
  setup failures, and unavailable host listeners produce actionable errors
  without leaving a new worker or stale state; later conflicts retain the
  already accepted desired mapping as specified above.
- [ ] IPv6 literals require bracketed input and canonical human rendering. A
  logical plain-TCP mapping exposes deterministic IPv4-then-IPv6 concrete
  listeners and becomes active only when all available listeners are ready;
  an IPv4-only host reports active with `ipv6_status: unavailable` and an
  explicit human note.
- [ ] Omitted host addresses are loopback-only. Non-loopback listeners require
  an explicit host address and are never inferred from `tcp`.
- [ ] The implementation uses only the installed LibreSBX package, OpenSSH
  client tools, and public Microsandbox CLI commands. It installs no service or
  third-party supervisor and makes only the intentional
  `msb ssh authorize --file` data mutation under `MSB_HOME`, with no
  Microsandbox source or runtime modification.
- [ ] One dedicated authorized client key and one known-hosts file use a
  deterministic namespace-and-incarnation alias. Ports rejects unmanaged
  sandboxes and missing or malformed `sbx.identity` or `sbx.creation` labels.
  Tests prove same-key reconnect and stop/restart for an unchanged incarnation,
  two isolated canonical `MSB_HOME` namespaces, distinct concurrent identities,
  and identical-config same-name recreation whose fresh creation label retires
  old desired state and trust without spawning serve or inheriting old trust.
- [ ] Managed `sbx stop` and `sbx rm` set quiesce and drain the SSH child before
  the provider call. Stop success retains a waiting desired mapping, stop
  failure and removal failure clear quiesce and resume, and removal success
  retires the mapping. Tests scope this hard guarantee to LibreSBX lifecycle
  commands and prove the direct-provider path remains best-effort.
- [ ] Every ports list or mutation and managed run, start, or reuse lifecycle
  reconciliation restarts a missing worker from desired state. Tests kill the
  helper, prove desired state remains, and prove a later qualifying invocation
  restores it; no-invocation resurrection is explicitly outside scope.
- [ ] One worker per mapping obeys the 2-second provider-inspect timeout,
  1-second waiting poll, 250-millisecond-to-2-second reconnect backoff,
  5-second SSH-readiness timeout, and 8-second successful restore bound.
  N-worker idle CPU, RSS, provider-inspect rate, and list/no-op latency are
  recorded before any future shared-worker proposal.
- [ ] Stop and removal with no desired mapping issue exactly the same provider
  calls as the baseline. A repeated before-and-after benchmark records median
  and p95 latency; any regression over 10 percent or 10 milliseconds, whichever
  is smaller, requires explicit proportional justification before shipping.
- [ ] Focused tests, the full repository suite, installed-package checks, and
  real publish/stop/wait/restart/restore/unpublish plus publish/remove/cleanup
  flows pass without changing the package version.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4: CLI routing (+2), stateful worker ownership (+2) | `engineer-complex` / high | Build and package the TCP mapping model, ports-specific selector mode, desired state, SSH trust setup, and detached sticky-lifecycle helper. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3: CLI orchestration (+2), real-backend validation (+1) | `engineer-standard` / high | Complete `ports` CLI behavior, documentation, packaging checks, and real Microsandbox verification. |

Complexity scoring rubric: score each group independently and record the total plus a short rationale in **Complexity**. Add:

- **+2** each for orchestration / agent-lifecycle / routing; cost / model / escalation; stateful work; subjective acceptance.
- **+1** each for multi-package work; OTel-label dependency; no deterministic test; prior rework; prompt-skill change; CI / release work.

Route the total in **Model** by portable role and reasoning effort: **0–1** to
`engineer-trivial` / low; **2–3** to `engineer-standard` / medium or high;
**4–6** to `engineer-complex` / high; **7+** to `engineer-complex` plus an
independent `final-gate` at the highest justified effort. Codex maps these to
the `genie_*` profiles; other runtimes use their matching native roles. Keep
model and effort in runtime session/agent configuration, never skill
frontmatter.

## Execution Groups

### Group 1: Build the retained SSH forwarding core

**Goal:** Provide an installed and tested host-side component that owns one
sticky TCP mapping from spec parsing through waiting and restored SSH
forwarding.

**Deliverables:**
1. Add typed parsing and canonical formatting for Docker-style TCP, TCP4, and
   TCP6 mapping specs, including bracketed IPv6 literals, logical-to-concrete
   listener expansion, initial conflict detection, and bounded ephemeral port
   selection whose resolved port becomes permanent mapping identity.
2. Add a host-state repository under the existing `StateLayout` root with
   owner-scoped locking, atomic desired-mapping records, terminal tombstones,
   and separate worker leases with exact PID plus `/proc` start-time checks.
   Derive the owner digest from collision-safe encoding of canonical effective
   `MSB_HOME`, exact name, validated 64-hex `sbx.identity`, and fresh 32-hex
   `sbx.creation`; reject unmanaged or invalidly labeled sandboxes. Namespace
   state and trust by provider home and incarnation. Stale lease cleanup never
   deletes desired state.
3. Add idempotent dedicated-key creation and authorization through
   `ssh-keygen` and `msb ssh authorize --file`, with restrictive host file
   permissions. Retain the client key and one isolated known-hosts file, derive
   a deterministic `HostKeyAlias` from the owner digest, retain that alias
   across stop/restart of the same incarnation, and remove it on confirmed
   absence, replacement, or successful removal. Run OpenSSH with
   `BatchMode=yes`, `IdentitiesOnly=yes`,
   `StrictHostKeyChecking=accept-new`, and the state-owned
   `UserKnownHostsFile`.
4. Add the detached per-mapping helper. It checks that the sandbox is running,
   starts OpenSSH with every concrete local forward and a safely quoted
   absolute `msb ssh serve --stdio` ProxyCommand, records listener readiness,
   and retries a dropped child only after fresh running-state and owner checks.
   On stop it releases listeners, remains alive in `waiting`, and periodically
   inspects status without calling `msb ssh serve`. On restart an unavailable
   exact bind enters `conflict`, retains the exact desired mapping, and retries
   after later status and port checks. A changed creation label quiesces and
   retires old state and trust without spawning serve. Enforce the documented
   inspect, poll, backoff, readiness, and restore bounds.
5. Add a ports-specific singular selector mode with sole-CWD omission and
   strict local-first explicit name resolution. Preserve explicit
   existing-directory selector behavior with exactly-one cardinality, reject
   `/`, and leave existing command behavior unchanged.
6. Package the helper as an installed LibreSBX module with a directly
   launchable internal worker entry point, and add package-content and
   installed-launch tests in this group.
7. Add reconciliation that replaces a missing worker lease from authoritative
   desired state on every ports list or mutation and the shared managed run,
   start, and reuse lifecycle hooks.

**Acceptance Criteria:**
- [ ] Unit tests cover all accepted and rejected specs, canonical forms,
   bracketed IPv6 parsing, deterministic dual-loopback expansion, IPv6-host
   unavailability output, atomic initial partial-listener failure, explicit
   exposure, duplicate and listener conflict behavior, bounded ephemeral
   selection, and stable resolved-port identity.
- [ ] State tests cover concurrent mutation, atomic writes, stale records, PID
   reuse protection, exact termination, desired-state retention, cleanup after
   failed initial startup, cleanup after confirmed absence or successful
   removal, terminal cleanup tombstones, retention after failed removal, two
   isolated canonical `MSB_HOME` namespaces, and identical-config same-name
   recreation distinguished by fresh `sbx.creation`.
- [ ] Worker tests prove exact `ssh` and `msb` argv, safe ProxyCommand quoting,
   the intentional public-CLI key authorization mutation, retained client key,
   one known-hosts file, deterministic owner aliases, unattended
   host-key options, all-listener readiness, dropped-child retry, waiting
   without a listener or serve spawn, automatic same-port restoration,
   conflict retention and retry, bounded provider operations, and retirement
   on confirmed absence, replacement, or owned termination. Trust tests cover
   same-key reconnect and stop/restart, concurrent distinct identities, two
   provider namespaces, and same-name recreation with unchanged identity but a
   fresh creation label and host key. Reconciliation tests prove dead leases do
   not delete desired mappings and later qualifying CLI invocations restart
   workers.
- [ ] Selector tests prove omitted selection succeeds for exactly one CWD
   sandbox and fails for zero or multiple CWD sandboxes without global fallback;
   explicit local exact, local fragment, local ambiguity, zero-local global
   exact or fragment, global ambiguity, missing, explicit directory zero/one/
   multiple, and root rejection all follow the stated order and remain
   mutation-free on failure. Regression tests prove existing `attach`, `exec`,
   `stop`, and `rm` selector behavior is unchanged.
- [ ] A wheel built from Group 1 contains the worker and can launch its module
   entry point from a clean install; package tests fail if either property is
   missing.

**Validation:**
```bash
PORTS_TEST_VENV="$PWD/.venv-ports"
make test-bootstrap TEST_VENV="$PORTS_TEST_VENV"
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" \
  "$PORTS_TEST_VENV/bin/python" -m pytest \
  tests/unit/test_port_forwards.py tests/unit/test_sessions.py \
  tests/unit/test_sbx_compat.py tests/test_cli.py tests/test_cli_contract.py \
  tests/test_packaging.py \
  -q -ra

PORTS_CORE_WHEELHOUSE="$(mktemp -d)"
PORTS_CORE_INSTALL_VENV="$PWD/.venv-ports-core-installed"
"$PORTS_TEST_VENV/bin/python" -m pip wheel --no-build-isolation --no-deps \
  --wheel-dir "$PORTS_CORE_WHEELHOUSE" .
python3 -m venv "$PORTS_CORE_INSTALL_VENV"
"$PORTS_CORE_INSTALL_VENV/bin/python" -m pip install --no-deps \
  "$PORTS_CORE_WHEELHOUSE"/libresbx-*.whl
"$PORTS_CORE_INSTALL_VENV/bin/python" -m libresbx.port_forward_worker --help
```

This focused command exercises the new stateful runtime core and every shared
CLI or selector boundary it changes, then independently proves that the helper
is present and launchable from the Group 1 wheel.

**depends-on:** none

---

### Group 2: Deliver and verify the public ports command

**Goal:** Expose the forwarding core as the requested Docker-compatible sticky
mapping workflow and verify its installed behavior.

**Deliverables:**
1. Add the exact `sbx ports` route, help, repeated single-kind mutation,
   mixed-kind rejection before mutation, rollback, stable four-state table and
   JSON output, exact unpublish in every state, worker reconciliation, and the
   quiesced stop/removal behavior described above. Preserve the no-mapping
   lifecycle fast path with no added provider calls.
2. Update README, `sbx.1`, and architecture assertions without changing the
   package version.
3. Add an opt-in real Microsandbox test that publishes a loopback HTTP service,
   stops the sandbox, proves retained `waiting` state and no unintended start,
   restarts it, proves automatic same-port HTTP restoration, and unpublishes.
   Cover an omitted-host-port mapping whose resolved port remains stable and is
   used for unpublish, plain `tcp` dual-loopback when IPv6 is available, and a
   separate publish followed by successful `sbx rm` with worker and state
   cleanup. Opt-in mode requires an absolute installed `msb`, an isolated
   precreated `MSB_HOME`, an explicit test image, and an absolute installed
   candidate `SANDBOX_BIN`; every missing prerequisite or skipped case fails.
   Give every installed `sbx` process and detached worker the same temporary
   `XDG_STATE_HOME` and temporary canonical `MSB_HOME`. A failure-safe fixture
   and outer trap record and clean all detached workers, listeners, sandboxes,
   XDG state, MSB state, wheelhouse, and virtual environments. Assert every
   forwarding state, key, known-hosts, lease, and worker environment path is
   inside those roots and no forwarding artifact escapes them.
4. Add bounded measurements for 1, 10, and 25 idle mapping workers: aggregate
   RSS, CPU, provider-inspect rate, and ports-list latency. Also compare managed
   stop and removal with zero mappings against the parent baseline for provider
   call count, median latency, and p95 latency. Record the commands and results;
   do not introduce a shared worker without a later measured justification.

**Acceptance Criteria:**
- [ ] CLI contract tests cover list, JSON, repeated mutation of one kind,
  pre-mutation mixed-operation rejection, idempotent publish, exact unpublish,
  rollback, all four statuses, stopped-sandbox initial-publish rejection,
  stop/restart retention, successful-removal cleanup, failed-removal retention,
  quiesce ordering and failure recovery, tombstone cleanup, dead-worker
  reconciliation from every qualifying command, no-mapping provider call
  parity, and all selector cases through the real route.
- [ ] Documentation uses runnable local-only and ephemeral examples, states
  the TCP-only, running requirement for initial publish, and user-session
  lifecycle boundaries, and explains sticky stop/restart behavior, fixed
  resolved ports, waiting/conflict status, bracketed IPv6, and explicit
  non-loopback exposure without internal module vocabulary.
- [ ] Real end-to-end evidence covers publish, stop, retained waiting listing
  without unintended auto-start, restart, automatic restored HTTP, exact
  unpublish, and listener release against the installed local Microsandbox
  binary. It also covers stable omitted-host-port identity and unpublish,
  dual-loopback plain TCP when IPv6 is available (or explicit unavailable
  behavior without a skip), and publish followed by successful `sbx rm` with
  worker/state cleanup. It occupies the retained exact port only while the
  sandbox is stopped, restarts into `conflict`, frees the port, and observes
  exact-port restoration. It recreates an identical-config sandbox under the
  same name and proves the new creation label cannot inherit state or trust,
  then repeats namespace-sensitive ownership with two isolated `MSB_HOME`
  roots. With real-test opt-in set to `1`, every missing prerequisite or skipped
  case fails.
- [ ] The full repository suite passes without a package version change.

**Validation:**
```bash
PORTS_REAL_ROOT="$(mktemp -d)"
PORTS_TEST_VENV="$PORTS_REAL_ROOT/test-venv"
PORTS_INSTALL_VENV="$PORTS_REAL_ROOT/install-venv"
PORTS_WHEELHOUSE="$PORTS_REAL_ROOT/wheelhouse"
PORTS_MSB_HOME="$PORTS_REAL_ROOT/msb-home"
XDG_STATE_HOME="$PORTS_REAL_ROOT/xdg-state"
PORTS_REAL_REPORT="$PORTS_REAL_ROOT/report.txt"
PORTS_CLEANUP_MANIFEST="$PORTS_REAL_ROOT/cleanup.json"
mkdir -p "$PORTS_WHEELHOUSE" "$PORTS_MSB_HOME" "$XDG_STATE_HOME"
export XDG_STATE_HOME MSB_HOME="$PORTS_MSB_HOME"
ports_cleanup() {
  if test -x "$PORTS_TEST_VENV/bin/python"; then
    "$PORTS_TEST_VENV/bin/python" -c \
      'import runpy,sys; runpy.run_path(sys.argv[1])["cleanup_from_manifest"](sys.argv[2])' \
      tests/test_real_microsandbox_ports.py "$PORTS_CLEANUP_MANIFEST" || true
  fi
  rm -rf -- "$PORTS_REAL_ROOT"
}
trap ports_cleanup EXIT INT TERM

make test-bootstrap TEST_VENV="$PORTS_TEST_VENV"
make test TEST_VENV="$PORTS_TEST_VENV"
"$PORTS_TEST_VENV/bin/python" -m pip wheel --no-build-isolation --no-deps \
  --wheel-dir "$PORTS_WHEELHOUSE" .
python3 -m venv "$PORTS_INSTALL_VENV"
"$PORTS_INSTALL_VENV/bin/python" -m pip install --no-deps \
  "$PORTS_WHEELHOUSE"/libresbx-*.whl
case "$LIBRESBX_TEST_MSB" in /*) ;; *) exit 2 ;; esac
test -x "$LIBRESBX_TEST_MSB"
test -n "$LIBRESBX_TEST_MSB_IMAGE"
SANDBOX_BIN="$PORTS_INSTALL_VENV/bin/sbx"
test -x "$SANDBOX_BIN"
env LIBRESBX_REAL_MSB_PORTS=1 \
  LIBRESBX_TEST_MSB="$LIBRESBX_TEST_MSB" \
  LIBRESBX_TEST_MSB_HOME="$PORTS_MSB_HOME" \
  LIBRESBX_TEST_MSB_IMAGE="$LIBRESBX_TEST_MSB_IMAGE" \
  PORTS_CLEANUP_MANIFEST="$PORTS_CLEANUP_MANIFEST" \
  XDG_STATE_HOME="$XDG_STATE_HOME" MSB_HOME="$PORTS_MSB_HOME" \
  SANDBOX_BIN="$SANDBOX_BIN" \
  "$PORTS_TEST_VENV/bin/python" -m pytest \
  tests/test_real_microsandbox_ports.py -q -ra 2>&1 | tee "$PORTS_REAL_REPORT"
test "${PIPESTATUS[0]}" -eq 0
! rg -n '[0-9]+ skipped' "$PORTS_REAL_REPORT"
```

The full gate is proportionate because this group changes a top-level command,
packaged runtime contents, and documentation. The
separate real-provider test satisfies the repository's end-to-end command
requirement. The test fixture writes cleanup ownership to the manifest before
starting each worker or sandbox, handles normal and signal exits, verifies each
worker inherited both temporary roots, removes listeners and sandboxes, and
asserts no tagged process, listener, state, trust, MSB file, wheelhouse, or venv
remains outside or after cleanup. The outer trap calls the same idempotent
cleanup on interruption before removing the temporary root.

**depends-on:** Group 1

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] From a project directory with one running sandbox, publish guest port
  8080 and load the service from the resolved host loopback address after the
  original command has exited.
- [ ] Terminate the forwarding SSH child and observe the listener recover from
  the live helper without invoking `sbx ports` again.
- [ ] Stop the sandbox and confirm the helper stays alive, lists the same
  resolved port as `waiting`, holds no concrete listener, periodically
  inspects status without invoking `msb ssh serve`, and does not start the
  sandbox. Restart it and confirm automatic HTTP restoration on the same port.
- [ ] While the sandbox is stopped, bind the retained exact port from another
  process. Restart into `conflict`, confirm the desired mapping is retained,
  release contention, and observe exact-port recovery without reallocation.
- [ ] Unpublish active, reconnecting, waiting, and conflict mappings and
  confirm every concrete IPv4/IPv6 listener, helper state, and worker process
  is gone.
- [ ] Publish a mapping, successfully remove its sandbox with `sbx rm`, and
  confirm worker, desired state, listeners, and host-key alias are gone.
  Repeat with a failed removal and confirm they remain.
- [ ] Verify managed stop/removal quiesces and drains before the provider call,
  including failure resume and successful-removal tombstone cleanup. Verify a
  no-mapping stop/removal adds no provider call and record latency before and
  after the feature.
- [ ] Kill a worker and confirm desired state remains. Invoke ports list and
  each managed run/start/reuse reconciliation route and confirm a missing
  worker is restored.
- [ ] Recreate the same-name sandbox from identical configuration and confirm
  the fresh creation label retires old state and trust without serve. Repeat
  the same sandbox name under two isolated `MSB_HOME` roots and confirm state,
  keys, locks, workers, and known-hosts entries remain separate.
- [ ] Publish without a host port and confirm listing, stop/restart restoration,
  and unpublish all use the initially resolved port.
- [ ] On a host with IPv6 loopback unavailable, publish plain `tcp` and confirm
  IPv4 reachability, active status, the one-listener JSON array, and explicit
  IPv6-unavailable output.
- [ ] Existing `attach`, `exec`, `ls`, `stop`, `rm`, default runs, and
  detachable sessions retain their selector and lifecycle behavior.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| OpenSSH or `ssh-keygen` is absent from a supported host. | Medium | Discover both before mutation and report the missing prerequisite. Do not download or install packages. |
| OpenSSH cannot claim an initially requested listener or loses initial ephemeral allocation. | Medium | Require `ExitOnForwardFailure`, wait for readiness, retry selection only before publish succeeds, and roll back only newly started mappings. Never replace the resolved port afterward. |
| A competitor claims the retained port while the sandbox is stopped. | Medium | Hold no stopped-state listener. On restart, require forward readiness, report `conflict`, retain desired state, and retry the exact port after it becomes available. |
| A worker record points at an unrelated reused PID. | High | Match the state record's PID and `/proc` start time before signaling. Treat a mismatch as stale state and never signal that process. |
| A reconnect races a lifecycle operation. | High | LibreSBX-managed stop/removal sets authoritative quiesce and drains the child before the provider call. Direct provider commands retain a documented best-effort inspect-before-spawn race. |
| Host-key trust or desired state crosses a provider namespace or sandbox incarnation. | High | Digest canonical effective `MSB_HOME`, exact name, validated identity, and fresh creation label; key state and trust by it; verify before reconnect; reject unmanaged or malformed labels; test two namespaces and identical-config same-name recreation. |
| A worker dies or its PID is reused. | High | Keep desired configuration separate from the validated PID/start-time lease. Reconcile a new worker from later qualifying LibreSBX invocations without ever deleting desired state during stale-lease cleanup. |
| Host IPv6 loopback is unavailable or only one dual-loopback listener becomes ready. | Medium | Expand listeners deterministically, report unavailable IPv6 explicitly, and require atomic readiness for every concrete listener selected for that host. |
| An explicit host address exposes a guest service beyond loopback. | High | Keep omission loopback-only, require the address in the user's spec, render it prominently, and test that no broader bind is synthesized. |
| Multiple per-mapping SSH connections become materially expensive. | Low | Keep the simpler independent workers initially. Measure 1, 10, and 25-worker RSS, CPU, inspect rate, and no-op/list latency before considering a shared master and IPC. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review, final fix-loop gate, 2026-08-23T21:43:27+08:00

- **Target commit:** `2537cf91732318f9cf2a5afcd85186471181c038`
- **Artifact SHA-256:** `6ef225ff4ee3405b51dfe7d70fbe3e8d96cbabcdb257af1e6e176c742cfa3028`
- **Verdict:** BLOCKED
- **Validation evidence:** The reviewer verified the target commit and artifact
  digest and inspected the wish, repository guidance, provider lifecycle
  control flow, and relevant source contracts read-only. The wish linter had
  passed before dispatch. Runtime validation was not run because the review
  lane was read-only.
- **HIGH:** Lifecycle interception is absent from the execution scope.
  Provider stop and removal result handling lives in
  `src/libresbx/microsandbox_backend.py`, but that file and
  `tests/unit/test_microsandbox_backend.py` are absent from the declared file
  set. The plan must define forwarding callbacks around every provider stop
  and removal call, including forced-removal pre-stop and failure restoration.
- **HIGH:** The quiesce state machine says stop terminates the worker and then
  retains a waiting worker. It must instead quiesce each helper, wait for
  acknowledgment that every SSH child and listener is drained, keep helpers
  alive, clear quiesce after stopped-state confirmation, and enter `waiting`.
  Removal terminates workers only after provider removal succeeds. Multi-mapping
  ordering and direct subsequent-start restoration need explicit criteria.
- **HIGH:** The real-validation signal trap can return from `INT` or `TERM` and
  continue after cleanup deletes its temporary root. Signal handlers must
  terminate with the correct status, while one idempotent EXIT handler preserves
  the original status and runs cleanup exactly once.
- **Fix-loop diagnosis:** attempts `3/3`; effort escalations `0/2`; appeal
  `none`. The candidate needs a new planning pass before review can continue.

---

## Files to Create/Modify

```text
src/libresbx/port_forwards.py
src/libresbx/port_forward_worker.py
src/libresbx/sessions.py
src/libresbx/sbx_compat.py
src/libresbx/cli.py
tests/unit/test_port_forwards.py
tests/unit/test_sessions.py
tests/unit/test_sbx_compat.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_architecture.py
tests/test_packaging.py
tests/test_real_microsandbox_ports.py
README.md
sbx.1
```
