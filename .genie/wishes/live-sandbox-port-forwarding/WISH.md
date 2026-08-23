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

LibreSBX will add a `sbx ports` command that publishes and unpublishes TCP
ports on an already-running Microsandbox through its existing
`msb ssh serve --stdio` transport. A small detached LibreSBX helper will keep
each forward available after the initiating command exits and reconnect after
an SSH transport failure while the sandbox remains running, without changing
Microsandbox source or runtime code or installing a systemd unit.

## Problem

LibreSBX currently has no command that can make a running sandbox's guest TCP
port reachable from the host after the initiating CLI process exits.

## Direct-Wish Rationale

The released `msb ssh serve --stdio` transport, bounded host-only helper
surface, explicit rejection of service-manager alternatives, and executable
publish, recovery, and unpublish criteria make this plan testable without a
separate brainstorm.

## Scope

### IN

- Add `sbx ports [SANDBOX]` with repeatable `--publish`, repeatable
  `--unpublish`, listing, and `--json` behavior modeled on `dockersbx ports`.
- Add a ports-specific singular resolver mode over the ordinary LibreSBX
  inventory. An omitted selector succeeds only when exactly one sandbox is
  associated with the current directory and never falls back globally. An
  explicit selector resolves a local exact match, then local fragments; any
  remaining local ambiguity fails locally. It considers global exact and
  fragment matches only when there are zero local candidates.
- Accept `[[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]`, including an omitted
  host port for allocation of an ephemeral port. Require brackets around IPv6
  literals, with `[::1]:3000:8080/tcp6` as the canonical explicit form.
  Support TCP, TCP4, and TCP6; bind omitted host addresses to loopback and
  require an explicit address for broader host exposure.
- Supervise each published mapping with one detached host helper process. The
  helper owns an OpenSSH local forward whose `ProxyCommand` is the discovered
  absolute `msb ssh serve SANDBOX --stdio` invocation, detects a dropped SSH
  child, and reconnects only after confirming that the selected sandbox is
  still running. A confirmed stopped or absent sandbox makes the helper exit
  and retire that mapping's state.
- Generate one dedicated LibreSBX Ed25519 forwarding key in trusted host state
  and authorize its public half through the idempotent public
  `msb ssh authorize --file` command. This intentionally mutates the selected
  `MSB_HOME` authorized-keys data through its public CLI, while leaving
  Microsandbox source and runtime code untouched. Retain the key and an
  isolated known-hosts file for reuse, and use unattended OpenSSH options.
- Store only active mapping state and worker PID plus `/proc` start time under
  the existing LibreSBX state root. Make exact republishing idempotent, reject
  listener conflicts, clean stale worker records, and serialize mutation per
  sandbox.
- Cover selector behavior, spec parsing, state concurrency, worker lifecycle,
  reconnect behavior, CLI output, help, README, man page, packaging, and a real
  Microsandbox end-to-end publish/list/unpublish flow.

### OUT

- Changes to Microsandbox source, CLI implementation, VM runtime, or network
  policy, and direct edits to `MSB_HOME` outside the public authorization CLI.
- UDP, UDP4, or UDP6 forwarding. The selected SSH direct-TCP transport cannot
  carry datagrams; those protocol suffixes fail before any host process starts.
- A systemd unit, launch service, root service, always-running global daemon,
  dependency on `autossh`, or a new host package installation.
- Persistence across host reboot or user logout. Microsandbox VMs and their
  user-owned transport processes do not provide that lifecycle contract.
- Retained desired mappings across sandbox stop, absence, removal, or later
  reuse, including `sbx stop` or `sbx rm` integration.
- Creation-time desired port configuration, `msb create --port` integration,
  or changes to the older `sandbox-network-management` wish.
- Implicit non-loopback exposure or automatic firewall changes.
- A package version bump; release work owns version changes.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use `msb ssh serve --stdio` through OpenSSH local forwarding. | It is the released Microsandbox interface already proven to carry host-to-guest TCP connections, so LibreSBX does not need a proxy protocol or Microsandbox patch. |
| 2 | Run one detached LibreSBX supervisor per published mapping. | A per-mapping worker needs no global daemon or control socket. It can own one SSH child, retry it, and exit when that mapping is unpublished. The extra process per mapping is smaller than a shared mutable service. |
| 3 | Persist active mapping state with worker PID and `/proc` start time in the existing state root. | Later `list` and `unpublish` commands need enough evidence to identify the exact worker and detect PID reuse. Random tokens, executable checks, UID checks, and a new database do not protect an additional boundary here. |
| 4 | Retire the mapping when a dropped SSH child reveals that the sandbox is stopped or absent. | `msb ssh serve` may start a stopped sandbox, so the helper performs one running-state inspection before reconnecting and exits on confirmed stop or absence instead of retaining desired state or polling. |
| 5 | Allocate ephemeral ports with a bind-probe and bounded retry. | OpenSSH rejects local port zero. The host is trusted, so a short bind-close-launch window plus retry on `ExitOnForwardFailure` is proportionate and avoids implementing a custom socket relay. |
| 6 | Represent each requested mapping as one logical mapping with an ordered concrete-listener array. | One `tcp` request can require both `127.0.0.1` and `::1`; explicit expansion makes atomic readiness, release, and output testable without pretending they are separate user mappings. |
| 7 | Add ports-specific selector resolution rather than changing the shared default. | Ports needs sole-CWD omission and strict local ambiguity behavior, while existing commands must retain their current selector contract. |
| 8 | Reject simultaneous publish and unpublish flags in v1. | Repeated flags of one mutation kind cover batch use without adding transaction planning and mixed-operation rollback rules. |

## CLI Contract

```text
sbx ports [SANDBOX] [--json]
          [--publish [[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]]...
          [--unpublish [HOST_IP:]HOST_PORT:SANDBOX_PORT[/PROTOCOL]]...
```

Without mutation flags, the command lists the selected sandbox's live
mappings and their actual state. `--publish` and `--unpublish` may each repeat,
but using both kinds in one invocation is an error before key, state, listener,
or worker mutation.

Supported protocol suffixes are `tcp`, `tcp4`, and `tcp6`; the default is
`tcp`. With no host address, `tcp4` binds `127.0.0.1`, `tcp6` binds `::1`, and
`tcp` binds both loopbacks when IPv6 loopback is available, otherwise only
IPv4. An IPv6 host literal must be bracketed in input and canonical human
output. An explicit address must agree with the protocol family. A missing
host port allocates one host port that every concrete listener for the logical
mapping can claim, and prints the resolved mapping.

Human listing shows host listener, guest destination, protocol, and one of
`active` or `reconnecting`. JSON output is one object containing the sandbox
name and an ordered `ports` array. Each logical mapping has its actual host
port, sandbox port, protocol, status, ordered `listeners` array, and
`ipv6_status` of `available`, `unavailable`, or `not-requested`. Concrete
listeners are ordered IPv4 before IPv6; JSON stores bare IP literals while
canonical human mapping strings bracket IPv6 literals. When plain `tcp` runs
on a host without IPv6 loopback, the mapping remains `active`, its listeners
contain only `127.0.0.1`, its `ipv6_status` is `unavailable`, and human output
adds `IPv6 unavailable`. Output is deterministic and inert when a
provider-sourced sandbox name is rendered.

Publishing requires the selected sandbox to be running and reports success
only after OpenSSH confirms every concrete listener for every new logical
mapping. Partial dual-loopback readiness fails atomically: the helper stops its
SSH child, releases all listeners for that logical mapping, and removes its
mapping state. If any new mapping fails, the command rolls back mappings
started by that invocation and preserves pre-existing mappings. Unpublishing
matches the canonical logical mapping, validates its worker PID and `/proc`
start time against the owning state record, waits for every concrete listener
to release, and removes state only after the owned worker exits. A missing
exact mapping is an error.

## Simplicity Case

- **Simplest complete design:** Parse the Docker-style TCP mapping, resolve one
  existing sandbox with the ports-specific selector mode, and launch one
  detached packaged Python helper that repeatedly runs an OpenSSH `-N -L`
  child over
  `msb ssh serve --stdio`. Store only the mapping and enough process identity
  to list or stop that helper safely.
- **Added machinery:** A dedicated SSH key is required for unattended
  authentication. Per-mapping state is required for later CLI invocations.
  The retry loop is required because an unsupervised SSH process already
  demonstrated that a dropped connection silently removes the listener. One
  concrete-listener array is required because plain `tcp` can bind two host
  address families atomically.
- **Deferred until measured:** Consolidate mappings into one shared SSH master
  only if process or connection measurements show material overhead. Consider
  durable mappings only if Microsandbox gains a matching lifecycle. Consider
  UDP only if the provider exposes an off-the-shelf datagram transport.
- **Complexity removed:** No system service, shared daemon, IPC protocol,
  SQLite schema, custom TCP proxy, guest payload, provider patch, firewall
  manager, automatic sandbox start, stop polling, or removal hook.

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
  Missing and ambiguous cases fail before keys, state, listeners, or workers
  are changed, while selector regressions prove every existing command remains
  unchanged.
- [ ] Listing without mutation reports active mappings in stable human and
  JSON formats, including the allocated host port for an ephemeral publish and
  accurate active or reconnecting status.
- [ ] A dropped SSH child is replaced by the same detached helper and the host
  listener returns without another `sbx` invocation while the sandbox is
  running. A confirmed stopped or absent sandbox makes the helper exit and
  retire its mapping state without starting or polling the sandbox.
- [ ] `--unpublish` terminates only the helper that owns the exact mapping,
  releases every concrete host listener, and removes its mapping state.
- [ ] Exact republishing is idempotent. Conflicting listeners, invalid ports,
  family mismatches, unsupported UDP suffixes, stopped sandboxes, SSH setup
  failures, and unavailable host listeners produce actionable errors without
  leaving a new worker or stale state.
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
- [ ] Focused tests, the full repository suite, installed-package checks, and a
  real publish/list/drop-reconnect/unpublish flow pass without changing the
  package version.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4: CLI routing (+2), stateful worker ownership (+2) | `engineer-complex` / high | Build the TCP mapping model, ports-specific selector mode, active state, SSH key setup, and detached reconnecting helper. |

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

### Group 1: Build the live SSH forwarding core

**Goal:** Provide a tested host-side component that owns one TCP mapping from
spec parsing through reliable detached SSH forwarding.

**Deliverables:**
1. Add typed parsing and canonical formatting for Docker-style TCP, TCP4, and
   TCP6 mapping specs, including bracketed IPv6 literals, logical-to-concrete
   listener expansion, conflict detection, and bounded ephemeral port
   selection.
2. Add a host-state repository under the existing `StateLayout` root with
   per-sandbox locking, atomic mapping records, stale-state reconciliation, and
   exact worker PID plus `/proc` start-time identity checks bound to the owning
   mapping record.
3. Add idempotent dedicated-key creation and authorization through
   `ssh-keygen` and `msb ssh authorize --file`, with restrictive host file
   permissions. Retain the key and isolated known-hosts file for reuse, and run
   OpenSSH with `BatchMode=yes`, `IdentitiesOnly=yes`,
   `StrictHostKeyChecking=accept-new`, and the state-owned
   `UserKnownHostsFile`.
4. Add the detached per-mapping helper. It checks that the sandbox is running,
   starts OpenSSH with every concrete local forward and a safely quoted
   absolute `msb ssh serve --stdio` ProxyCommand, records atomic listener
   readiness, and retries a dropped child only after one running-state check.
   It exits and retires mapping state on owned termination or confirmed sandbox
   stop or absence.
5. Add a ports-specific singular selector mode with sole-CWD omission and
   strict local-first explicit resolution, leaving existing command behavior
   unchanged.

**Acceptance Criteria:**
- [ ] Unit tests cover all accepted and rejected specs, canonical forms,
  bracketed IPv6 parsing, deterministic dual-loopback expansion, IPv6-host
  unavailability output, atomic partial-listener failure, explicit exposure,
  duplicate and listener conflict behavior, and bounded ephemeral retry.
- [ ] State tests cover concurrent mutation, atomic writes, stale records, PID
  reuse protection, exact termination, and cleanup after failed startup.
- [ ] Worker tests prove exact `ssh` and `msb` argv, safe ProxyCommand quoting,
  the intentional public-CLI key authorization mutation, retained key and
  known-hosts state, unattended host-key options, all-listener readiness,
  dropped-child retry, state retirement on sandbox stop or absence, and no
  restart after termination.
- [ ] Selector tests prove omitted selection succeeds for exactly one CWD
  sandbox and fails for zero or multiple CWD sandboxes without global fallback;
  explicit local exact, local fragment, local ambiguity, zero-local global
  exact or fragment, global ambiguity, and missing cases all follow the stated
  order and remain mutation-free on failure. Regression tests prove existing
  `attach`, `exec`, `stop`, and `rm` selector behavior is unchanged.

**Validation:**
```bash
PORTS_TEST_VENV="$PWD/.venv-ports"
make test-bootstrap TEST_VENV="$PORTS_TEST_VENV"
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" \
  "$PORTS_TEST_VENV/bin/python" -m pytest \
  tests/unit/test_port_forwards.py tests/unit/test_sessions.py \
  tests/unit/test_sbx_compat.py tests/test_cli.py tests/test_cli_contract.py \
  -q -ra
```

This focused command exercises the new stateful runtime core and every shared
CLI or selector boundary it changes.

**depends-on:** none

---

### Group 2: Deliver and verify the public ports command

**Goal:** Expose the forwarding core as the requested Docker-compatible
running-sandbox workflow and verify its installed behavior.

**Deliverables:**
1. Add the exact `sbx ports` route, help, repeated single-kind mutation,
   mixed-kind rejection before mutation, rollback, stable table output, and
   JSON contract described above.
2. Update README, `sbx.1`, architecture assertions, and package-content tests
   without changing the package version.
3. Add an opt-in real Microsandbox test that publishes a loopback HTTP service,
   checks the detached listener, forces one SSH child failure and observes
   recovery, lists the mapping, unpublishes it, and verifies listener release
   and state cleanup. Opt-in mode requires an absolute installed `msb`, an isolated
   precreated `MSB_HOME`, an explicit test image, and an absolute installed
   candidate `SANDBOX_BIN`; every missing prerequisite fails rather than
   skipping.

**Acceptance Criteria:**
- [ ] CLI contract tests cover list, JSON, repeated mutation of one kind,
  pre-mutation mixed-operation rejection, idempotent publish, exact unpublish,
  rollback, stopped-sandbox
  rejection, and all selector cases through the real route.
- [ ] Documentation uses runnable local-only and ephemeral examples, states
  the TCP-only, running-sandbox, and user-session lifecycle boundaries, and
  explains bracketed IPv6 and explicit non-loopback exposure without internal
  module vocabulary.
- [ ] The installed wheel contains the helper module and can launch it through
  the installed `sbx` entry point.
- [ ] Real end-to-end evidence covers publish, HTTP reachability, SSH-child
  recovery while running, list, unpublish, and listener release against the
  installed local Microsandbox binary. With real-test opt-in set to `1`, the
  test fails on every missing prerequisite and the validation command rejects
  any skipped test.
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
- [ ] Stop the sandbox and confirm the helper exits, retires mapping state, and
  does not start or poll the sandbox.
- [ ] Unpublish the mapping and confirm every concrete IPv4/IPv6 listener,
  helper state, and worker process is gone.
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
| OpenSSH cannot claim an explicitly requested listener or loses the ephemeral allocation race. | Medium | Require `ExitOnForwardFailure`, wait for readiness, retry ephemeral selection a bounded number of times, and roll back only newly started mappings. |
| A worker record points at an unrelated reused PID. | High | Match the state record's PID and `/proc` start time before signaling. Treat a mismatch as stale state and never signal that process. |
| A reconnect starts a sandbox the user intentionally stopped. | High | After an SSH child drops, inspect running state once before invoking `msb ssh serve`; retire state and exit on confirmed stop or absence. |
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
