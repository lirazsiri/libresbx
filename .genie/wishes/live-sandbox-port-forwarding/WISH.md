# Wish: Live Sandbox Port Forwarding

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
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
port while its sandbox is stopped, restore the forward when that sandbox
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

The released `msb ssh serve --stdio` transport, bounded host-only helper and
reservation surface, explicit rejection of service-manager alternatives, and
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
  helper remains alive in `waiting`, reserves every concrete host listener
  with ordinary bound sockets, periodically inspects sandbox status without
  invoking `msb ssh serve`, and restores the exact listeners when the sandbox
  becomes running. Confirmed sandbox absence retires the helper and desired
  state.
- Generate one dedicated LibreSBX Ed25519 forwarding key in trusted host state
  and authorize its public half through the idempotent public
  `msb ssh authorize --file` command. This intentionally mutates the selected
  `MSB_HOME` authorized-keys data through its public CLI, while leaving
  Microsandbox source and runtime code untouched. Use one isolated known-hosts
  file and a deterministic `HostKeyAlias` derived from the managed sandbox
  identity. Retain its host-key entry across stop and restart, and remove that
  entry on confirmed absence or successful `sbx rm`.
- Store desired mapping state, its permanently resolved host port, and worker
  PID plus `/proc` start time under the existing LibreSBX state root. Make
  exact republishing idempotent, retain conflicts for retry, clean stale worker
  records, and serialize mutation per sandbox.
- Integrate successful `sbx rm` with forwarding cleanup so it terminates that
  sandbox's workers in every status, releases listeners or reservations,
  removes desired state, and removes its host-key alias. A failed removal
  retains all desired mappings and their lifecycle behavior.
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
- Persistence across host reboot or user logout. The retained helper and state
  cover the current user session only.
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
| 2 | Run one detached LibreSBX supervisor per desired mapping. | A per-mapping worker needs no global daemon or control socket. It can own one SSH child while running, reserve its listeners while stopped, and exit when that mapping is unpublished or its sandbox is confirmed absent. The extra process per mapping is smaller than a shared mutable service. |
| 3 | Persist desired mapping state with worker PID and `/proc` start time in the existing state root. | Listing, restart restoration, unpublish, and `rm` cleanup need the exact resolved mapping and enough evidence to identify its worker without signaling a reused PID. Random tokens, executable checks, UID checks, and a new database do not protect an additional boundary here. |
| 4 | Keep stopped-sandbox mappings in a waiting worker and remove them only on explicit or confirmed terminal events. | Sticky mappings are the user-facing contract. Status inspection avoids calling `msb ssh serve` while stopped; unpublish, confirmed absence, and successful `sbx rm` are the events that retire desired state. Failed `sbx rm` is not terminal and retains the mapping. |
| 5 | Resolve an omitted host port once, then preserve that exact port with ordinary socket reservations while waiting. | The resolved port is part of mapping identity and must not silently change across restart. Bound reservations prevent ordinary competing binds while the sandbox is stopped. The helper closes them immediately before OpenSSH binds, uses `ExitOnForwardFailure`, and reports `conflict` while retaining and retrying the same desired mapping if the bounded handoff race loses. |
| 6 | Represent each requested mapping as one logical mapping with an ordered concrete-listener array. | One `tcp` request can require both `127.0.0.1` and `::1`; explicit expansion makes atomic readiness, release, and output testable without pretending they are separate user mappings. |
| 7 | Add ports-specific selector resolution rather than changing the shared default. | Ports needs sole-CWD omission and strict local ambiguity behavior, while existing commands must retain their current selector contract. |
| 8 | Reject simultaneous publish and unpublish flags in v1. | Repeated flags of one mutation kind cover batch use without adding transaction planning and mixed-operation rollback rules. |
| 9 | Use one known-hosts file with a deterministic alias per managed sandbox identity. | A stable identity alias accepts the same key across stop and restart, separates concurrent sandboxes, and prevents a newly created sandbox with the same display name from inheriting the old sandbox's host-key trust. |
| 10 | Check running status immediately before each `msb ssh serve` spawn. | This minimizes unintended starts through a transport that can start a stopped sandbox. Provider status inspection and process spawn are not atomic, so this is a best-effort lifecycle guard rather than a hard prevention boundary. |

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
sandbox is stopped and every concrete port is reserved for restoration;
`conflict` means at least one exact listener could not be reserved or restored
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

When a sandbox stops, the worker retains desired state and stays alive. After
the SSH child exits, it binds ordinary reservation sockets for every concrete
listener and reports `waiting`. It periodically checks sandbox status without
calling `msb ssh serve`. When the same managed sandbox identity is running
again, it checks status immediately before the spawn, closes reservations
immediately before OpenSSH claims the exact listeners, and restores the
forward. The inspection and spawn cannot be atomic with provider lifecycle.
If a reservation or restored OpenSSH bind loses the bounded handoff race, the
worker reports `conflict`, preserves the same host port and desired state, and
retries after subsequent status and port-availability checks. It never chooses
a replacement port.

Unpublishing matches the canonical logical mapping in active, reconnecting,
waiting, or conflict state, validates its worker PID and `/proc` start time
against the owning state record, waits for every concrete listener or
reservation to release, and removes desired state only after the owned worker
exits. A missing exact mapping is an error. After provider removal succeeds,
`sbx rm` performs the same cleanup for every mapping and the managed sandbox's
host-key alias before returning; failed provider removal leaves workers,
reservations, and desired state intact.

## Simplicity Case

- **Simplest complete design:** Parse the Docker-style TCP mapping, resolve one
  existing sandbox with the ports-specific selector mode, and launch one
  detached packaged Python helper that repeatedly runs an OpenSSH `-N -L`
  child over `msb ssh serve --stdio` while the sandbox is running. Store the
  desired mapping and enough process identity to list or stop that helper
  safely; while stopped, keep that helper alive with bound reservations until
  the same sandbox identity runs again.
- **Added machinery:** A dedicated SSH key is required for unattended
  authentication. Per-mapping state is required for later CLI invocations.
  The retry loop is required because an unsupervised SSH process already
  demonstrated that a dropped connection silently removes the listener.
  Reservation sockets are required to keep the resolved host port sticky while
  stopped. A deterministic per-identity host-key alias is required to reuse
  trust across restart without conflating distinct sandboxes. One
  concrete-listener array is required because plain `tcp` can bind two host
  address families atomically. The existing `rm` route needs a cleanup hook so
  successful removal is a terminal lifecycle event.
- **Deferred until measured:** Consolidate mappings into one shared SSH master
  only if process or connection measurements show material overhead. Add host
  reboot or logout persistence only if users require a machine-session
  lifecycle beyond this feature. Consider UDP only if the provider exposes an
  off-the-shelf datagram transport.
- **Complexity removed:** No system service, shared daemon, IPC protocol,
  SQLite schema, custom TCP proxy, guest payload, provider patch, firewall
  manager, or automatic sandbox start. Status polling is confined to workers
  that already own desired mappings; no unrelated sandbox is inspected.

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
  state, reserves the exact concrete listeners, reports `waiting`, and does not
  invoke `msb ssh serve`; when the same identity restarts, it restores the
  exact listeners automatically.
- [ ] An explicitly requested or ephemeral host port is resolved once and
  never silently reallocated. A reservation or restore failure reports
  `conflict`, retains desired state, and retries that exact port after later
  sandbox-status or port-availability checks. Tests exercise the bounded race
  between closing reservations and OpenSSH binding.
- [ ] `--unpublish` terminates only the helper that owns the exact mapping in
  any state, releases every concrete host listener or reservation, and removes
  its desired state.
- [ ] Confirmed sandbox absence retires the worker, desired state, and that
  identity's host-key alias. Successful `sbx rm` does the same for every
  mapping after provider removal succeeds; failed `sbx rm` retains them.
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
  deterministic alias per managed sandbox identity. Tests prove same-key
  reconnect and stop/restart for an unchanged host key, distinct concurrent
  identities, and same-name recreation with a new identity and host key without
  inheriting old trust.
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
   per-sandbox locking, atomic desired-mapping records, stale-state
   reconciliation, and exact worker PID plus `/proc` start-time identity checks
   bound to the owning mapping record. Provide cleanup operations used by
   unpublish, confirmed absence, and successful removal while leaving state
   intact on failed removal.
3. Add idempotent dedicated-key creation and authorization through
   `ssh-keygen` and `msb ssh authorize --file`, with restrictive host file
   permissions. Retain the client key and one isolated known-hosts file, derive
   a deterministic `HostKeyAlias` from managed sandbox identity, retain that
   alias across stop/restart, and remove it on confirmed absence or successful
   removal. Run OpenSSH with `BatchMode=yes`, `IdentitiesOnly=yes`,
   `StrictHostKeyChecking=accept-new`, and the state-owned
   `UserKnownHostsFile`.
4. Add the detached per-mapping helper. It checks that the sandbox is running,
   starts OpenSSH with every concrete local forward and a safely quoted
   absolute `msb ssh serve --stdio` ProxyCommand, records listener readiness,
   and retries a dropped child only after a fresh running-state check. On stop,
   it binds every concrete listener with ordinary reservation sockets, remains
   alive in `waiting`, and periodically inspects status without calling
   `msb ssh serve`. On restart, it closes reservations immediately before
   OpenSSH binds. Reservation or restore failure enters `conflict`, retains the
   exact desired mapping, and retries after later status and port checks. The
   status check immediately before spawn reduces but cannot eliminate the
   provider inspect/spawn race. Confirmed absence retires state and trust.
5. Add a ports-specific singular selector mode with sole-CWD omission and
   strict local-first explicit name resolution. Preserve explicit
   existing-directory selector behavior with exactly-one cardinality, reject
   `/`, and leave existing command behavior unchanged.
6. Package the helper as an installed LibreSBX module with a directly
   launchable internal worker entry point, and add package-content and
   installed-launch tests in this group.

**Acceptance Criteria:**
- [ ] Unit tests cover all accepted and rejected specs, canonical forms,
   bracketed IPv6 parsing, deterministic dual-loopback expansion, IPv6-host
   unavailability output, atomic initial partial-listener failure, explicit
   exposure, duplicate and listener conflict behavior, bounded ephemeral
   selection, and stable resolved-port identity.
- [ ] State tests cover concurrent mutation, atomic writes, stale records, PID
   reuse protection, exact termination, desired-state retention, cleanup after
   failed initial startup, cleanup after confirmed absence or successful
   removal, and retention after failed removal.
- [ ] Worker tests prove exact `ssh` and `msb` argv, safe ProxyCommand quoting,
   the intentional public-CLI key authorization mutation, retained client key,
   one known-hosts file, deterministic per-identity aliases, unattended
   host-key options, all-listener readiness, dropped-child retry, waiting
   reservations without a serve spawn, automatic same-port restoration,
   conflict retention and retry, and retirement on confirmed absence or owned
   termination. Trust tests cover same-key reconnect and stop/restart,
   concurrent distinct identities, and same-name recreation with a new
   identity and host key.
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
   JSON output, exact unpublish in every state, and successful-versus-failed
   `sbx rm` cleanup behavior described above.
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

**Acceptance Criteria:**
- [ ] CLI contract tests cover list, JSON, repeated mutation of one kind,
  pre-mutation mixed-operation rejection, idempotent publish, exact unpublish,
  rollback, all four statuses, stopped-sandbox initial-publish rejection,
  stop/restart retention, successful-removal cleanup, failed-removal retention,
  and all selector cases through the real route.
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
  worker/state cleanup. With real-test opt-in set to `1`, every missing
  prerequisite or skipped case fails.
- [ ] The full repository suite passes without a package version change.

**Validation:**
```bash
PORTS_TEST_VENV="$PWD/.venv-ports"
make test-bootstrap TEST_VENV="$PORTS_TEST_VENV"
make test TEST_VENV="$PORTS_TEST_VENV"

PORTS_WHEELHOUSE="$(mktemp -d)"
PORTS_INSTALL_VENV="$PWD/.venv-ports-installed"
"$PORTS_TEST_VENV/bin/python" -m pip wheel --no-build-isolation --no-deps \
  --wheel-dir "$PORTS_WHEELHOUSE" .
python3 -m venv "$PORTS_INSTALL_VENV"
"$PORTS_INSTALL_VENV/bin/python" -m pip install --no-deps \
  "$PORTS_WHEELHOUSE"/libresbx-*.whl
case "$LIBRESBX_TEST_MSB" in /*) ;; *) exit 2 ;; esac
test -x "$LIBRESBX_TEST_MSB"
test -n "$LIBRESBX_TEST_MSB_IMAGE"
PORTS_MSB_HOME="$(mktemp -d)"
PORTS_REAL_REPORT="$(mktemp)"
SANDBOX_BIN="$PORTS_INSTALL_VENV/bin/sbx"
test -x "$SANDBOX_BIN"
env LIBRESBX_REAL_MSB_PORTS=1 \
  LIBRESBX_TEST_MSB="$LIBRESBX_TEST_MSB" \
  LIBRESBX_TEST_MSB_HOME="$PORTS_MSB_HOME" \
  LIBRESBX_TEST_MSB_IMAGE="$LIBRESBX_TEST_MSB_IMAGE" \
  SANDBOX_BIN="$SANDBOX_BIN" \
  "$PORTS_TEST_VENV/bin/python" -m pytest \
  tests/test_real_microsandbox_ports.py -q -ra 2>&1 | tee "$PORTS_REAL_REPORT"
test "${PIPESTATUS[0]}" -eq 0
! rg -n '[0-9]+ skipped' "$PORTS_REAL_REPORT"
```

The full gate is proportionate because this group changes a top-level command,
packaged runtime contents, and documentation. The
separate real-provider test satisfies the repository's end-to-end command
requirement.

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
  resolved port as `waiting`, reserves every concrete listener, periodically
  inspects status without invoking `msb ssh serve`, and does not start the
  sandbox. Restart it and confirm automatic HTTP restoration on the same port.
- [ ] Force reservation and restore contention, confirm `conflict` retains the
  exact desired mapping, release contention, and observe recovery without port
  reallocation.
- [ ] Unpublish active, reconnecting, waiting, and conflict mappings and
  confirm every concrete IPv4/IPv6 listener or reservation, helper state, and
  worker process is gone.
- [ ] Publish a mapping, successfully remove its sandbox with `sbx rm`, and
  confirm worker, desired state, reservations, and host-key alias are gone.
  Repeat with a failed removal and confirm they remain.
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
| A competitor claims a listener between reservation close and OpenSSH bind during restore. | Medium | Keep the handoff window bounded, require forward readiness, report `conflict`, retain desired state, and retry the same port after later status and availability checks. |
| A worker record points at an unrelated reused PID. | High | Match the state record's PID and `/proc` start time before signaling. Treat a mismatch as stale state and never signal that process. |
| A reconnect starts a sandbox the user intentionally stopped. | High | Inspect status immediately before every serve spawn and, while stopped, poll only status while holding reservations. The inspection and provider spawn cannot be atomic, so document and test this as a reduced race rather than claiming hard prevention. |
| Host-key trust for one sandbox is reused by another with the same name. | High | Key known-hosts entries by deterministic managed identity, retain them across stop/restart, remove them on confirmed absence or successful removal, and test same-name recreation with a new identity and host key. |
| Host IPv6 loopback is unavailable or only one dual-loopback listener becomes ready. | Medium | Expand listeners deterministically, report unavailable IPv6 explicitly, and require atomic readiness for every concrete listener selected for that host. |
| An explicit host address exposes a guest service beyond loopback. | High | Keep omission loopback-only, require the address in the user's spec, render it prominently, and test that no broader bind is synthesized. |
| Multiple per-mapping SSH connections become materially expensive. | Low | Keep the simpler independent workers initially. Measure process and connection overhead before considering a shared master and IPC. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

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
