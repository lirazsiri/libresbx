# Wish: Live Sandbox Port Forwarding

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `live-sandbox-port-forwarding` |
| **Date** | 2026-08-23 |
| **Author** | z |
| **Appetite** | medium |
| **Branch** | `wish/live-sandbox-port-forwarding` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Add `sbx ports`, a Docker-style command for publishing TCP ports from a
running LibreSBX-managed sandbox to the host. One small detached LibreSBX
helper per sandbox owns all of that sandbox's mappings through OpenSSH and the
existing `msb ssh serve --stdio` transport. Desired mappings remain sticky
while the sandbox is stopped, but no forwarding process remains alive. A
qualifying LibreSBX start or reuse restores the same host ports without
changing Microsandbox, installing a system service, or putting anything in
the guest.

## Problem

LibreSBX cannot currently keep a guest TCP service reachable from the host
after the publishing command exits or restore the same host port after an
ordinary sandbox stop and restart.

## Direct-Wish Rationale

The user supplied the command grammar, selector behavior, sticky lifecycle,
and host-helper design. Microsandbox already exposes the required SSH stdio
transport and public key-authorization command. The remaining work is bounded
LibreSBX CLI, state, process supervision, and verification, so a separate
brainstorm would not resolve an additional product decision.

## Scope

### IN

- Add `sbx ports [SANDBOX]` with listing, `--json`, repeatable `--publish`,
  and repeatable `--unpublish`.
- Accept `[[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]`. Support `tcp`,
  `tcp4`, and `tcp6`, default to `tcp`, and reject UDP before mutation.
- Allocate an ephemeral host port when `HOST_PORT` is omitted, then retain
  that resolved port as the mapping's stable identity.
- Default omitted host addresses to loopback. Plain `tcp` uses both
  `127.0.0.1` and `::1` when IPv6 loopback is available. Explicit nonloopback
  addresses remain supported and are never inferred.
- Resolve the optional sandbox selector against LibreSBX-managed sandboxes.
  Omission succeeds only when exactly one is associated with the current
  directory. Explicit selectors prefer local matches and consider global
  matches only when there are no local candidates.
- Run at most one detached host helper for each running sandbox with one or
  more desired mappings. That helper owns the sandbox's complete mapping set
  and one OpenSSH child containing all current `-L` forwards.
- Persist the complete desired mapping set, including resolved ephemeral
  ports. When the sandbox stops, terminate the helper and every forwarding
  child without reserving listeners. Restore exact ports when the same
  sandbox incarnation next runs through a qualifying LibreSBX start or reuse
  path.
- Allow publish and unpublish while the selected sandbox is stopped. Apply
  the desired-state mutation without launching a helper, so retained-port
  conflicts can be corrected before restart.
- Use one dedicated Ed25519 forwarding key per canonical effective `MSB_HOME`
  and authorize it idempotently with `msb ssh authorize --file`.
- Reconcile a missing helper on `sbx ports` and managed run, start, or reuse
  paths when desired mappings exist. Retire forwarding state after confirmed
  sandbox absence or successful `sbx rm`.
- Cover parsing, selection, state, helper protocol, process ownership,
  lifecycle, CLI output, packaging, documentation, and real Microsandbox
  behavior.

### OUT

- Any Microsandbox source, CLI, VM, or guest modification.
- A guest helper, global daemon, systemd unit, launch service, `autossh`, or a
  new host package dependency.
- UDP forwarding, creation-time ports, firewall management, or implicit
  nonloopback exposure.
- Proactive helper restoration after host reboot or user logout. Desired state
  remains, and the next qualifying LibreSBX invocation restores helpers.
- Immediate recovery from a crashed helper when no later LibreSBX command is
  invoked. A live helper still restarts its own failed SSH child.
- Guaranteed ordering against concurrent direct `msb stop` or `msb rm` calls.
  The helper observes provider state before reconnecting, but inspection and
  `msb ssh serve` startup are not one atomic provider operation.
- Retaining mappings for a removed sandbox or transferring them to a new
  sandbox that reuses the old name.
- Mixed publish and unpublish operations in one invocation, package version
  changes, or release work.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use OpenSSH local forwarding over `msb ssh serve --stdio`. | It is the existing public Microsandbox transport and avoids a provider patch or custom proxy protocol. |
| 2 | Use one host helper per sandbox, supervising all mappings for that sandbox. | Sandbox lifecycle and SSH transport are shared concerns. One helper avoids per-port polling and processes without introducing a global service or cross-sandbox control plane. |
| 3 | Run no helper when the desired mapping set is empty. | Publishing the first mapping creates the helper; unpublishing the last stops it. Users who do not publish ports pay no background-process or provider-inspection cost. |
| 4 | Make files authoritative and signals advisory. | The CLI atomically replaces `desired.json`, signals `SIGHUP`, and waits for `status.json` to report the matching revision. Lost signals are harmless because the helper also notices revisions during its loop. |
| 5 | Restart one SSH child when the mapping set changes. | One child with all `-L` arguments is the smallest complete transport. A brief interruption to existing mappings during publish or unpublish is accepted and documented. |
| 6 | Preserve desired mappings while stopped but run no forwarding process or listener. | Sticky configuration survives sandbox lifecycle without leaving idle per-sandbox processes. If an exact port is taken on restart, state becomes `conflict` and the newly started helper retries that port without reallocating. |
| 7 | Treat the resolved ephemeral port as permanent mapping identity. | Listing and unpublish remain deterministic, and restart never silently moves a service to another host port. |
| 8 | Keep one forwarding key per canonical provider namespace. | The key is host-owned authentication material shared safely across managed sandboxes in one `MSB_HOME`; process and desired state remain sandbox-scoped. |
| 9 | Use the local stdio transport as the SSH trust boundary. | `BatchMode=yes`, `IdentitiesOnly=yes`, `StrictHostKeyChecking=no`, and `UserKnownHostsFile=/dev/null` avoid persistent host-key state for a connection whose byte transport is already a local `msb` child. |
| 10 | Let Microsandbox own guest shutdown and retire only host forwarding state. | Stopping the VM closes the forwarding connection. The helper exits when it observes the stopped state, and successful `sbx stop` also retires it after provider stop returns. No guest process enumeration or waiting is added. |
| 11 | Scope mapping ownership to provider namespace and sandbox incarnation. | A digest of canonical effective `MSB_HOME`, exact sandbox name, and validated managed identity and creation labels prevents same-name sandboxes or replacements from inheriting state. |
| 12 | Reconcile only sandboxes with desired mappings. | Ports and managed launch paths replace a missing helper when useful. No-mapping paths do not inspect, launch, signal, or wait for a helper. |

## CLI Contract

```text
sbx ports [SANDBOX] [--json]
          [--publish [[HOST_IP:]HOST_PORT:]SANDBOX_PORT[/PROTOCOL]]...
          [--unpublish [HOST_IP:]HOST_PORT:SANDBOX_PORT[/PROTOCOL]]...
```

Without mutation flags, `ports` lists the selected sandbox's desired mappings
and current state. `--publish` and `--unpublish` can each repeat. Using both
kinds together fails before state, key, listener, or process mutation.

The default protocol is `tcp`. With no host address, `tcp4` binds
`127.0.0.1`, `tcp6` binds `::1`, and `tcp` binds both when IPv6 loopback is
available, otherwise IPv4 only. IPv6 literals use bracketed input and human
output, for example `[::1]:3000:8080/tcp6`. JSON stores listeners as separate
bare address and port fields. An explicit address must match the selected
protocol family. UDP suffixes fail with an actionable unsupported-protocol
error.

Initial publish requires a running LibreSBX-managed sandbox. A missing host
port is allocated once across every concrete listener for that logical
mapping. Publish succeeds only when the helper reports the requested revision
and every new mapping active. If an updated set cannot become ready, the CLI
restores the prior desired set and reports the error. Exact republish is
idempotent. Since changing the set restarts the sandbox's one SSH child,
existing mappings may pause briefly during publish or unpublish.

Human and JSON listings expose each logical mapping's resolved host address or
addresses, host port, sandbox port, protocol, and one of these states:

- `active`: every required host listener is ready.
- `reconnecting`: the sandbox is running and the helper is reestablishing SSH.
- `waiting`: the sandbox is stopped and no listener is held.
- `conflict`: the sandbox is running but an exact desired listener is busy.

Unpublish uses the canonical resolved mapping shown by listing. It updates the
complete desired set and waits for the matching helper revision. Removing the
last mapping terminates the SSH child and helper, removes its lease, desired
file, and status file, and confirms all listeners are released. A missing
exact mapping is an error.

The selector follows the existing managed inventory. With no selector, there
must be exactly one managed sandbox associated with the current directory.
An explicit name uses local exact match, local fragments, then global exact or
fragment only when no local candidate exists. Multiple local candidates fail
locally. An explicit existing directory must identify exactly one associated
sandbox; `/` is invalid for this singular command.

## Helper and State Contract

Forwarding state lives below the existing LibreSBX state root:

```text
ports/<owner-digest>/desired.json
ports/<owner-digest>/status.json
ports/<owner-digest>/helper.pid
ports/<owner-digest>/helper.lock
ports/keys/<provider-digest>/id_ed25519
```

The owner digest frames the canonical effective `MSB_HOME`, exact sandbox
name, validated `sbx.identity`, and validated `sbx.creation`. Ports rejects an
unmanaged sandbox or malformed ownership labels. Atomic JSON replacement and
the owner lock serialize mutations. `desired.json` contains the complete
ordered mapping set and a monotonically increasing revision. `status.json`
contains the applied revision, state, diagnostic, helper identity, and SSH
child identity. The lease records PID plus Linux `/proc` start time before a
later CLI signals a process. `helper.lock` enforces one helper per owner.

The installed CLI starts `python -m libresbx.port_forward_helper` detached
when the first mapping is published or a qualifying command finds desired
state without a live helper. An anonymous readiness pipe handles initial
startup. Later updates atomically replace desired state and send `SIGHUP`.
The helper reloads on `SIGHUP` and during its ordinary loop, writes status
atomically, and exits on `SIGTERM` or an empty desired set. Signals only prompt
work; files decide what work is current.

The helper runs one OpenSSH process with every concrete `-L` mapping and an
absolute, safely constructed `msb ssh serve SANDBOX --stdio` proxy command. It
freshly inspects sandbox status and ownership before each SSH start. A stopped
sandbox enters `waiting`; the helper polls no more frequently than once every
two seconds and never invokes `msb ssh serve` while the observed state is
stopped. A running sandbox reconnects with backoff from 250 milliseconds to
two seconds. Provider inspection and initial SSH readiness each have bounded
timeouts of five seconds. A successful inspection with free listeners should
restore service within ten seconds of the sandbox becoming running.

An SSH child exit does not end the helper. It rechecks the sandbox, restarts
the same full mapping set when running, or waits when stopped. A bind failure
reports `conflict` and retries the same port. Transient provider errors report
`reconnecting` and retain desired state. A successful provider inventory that
confirms the owned sandbox is absent, or shows a different incarnation at the
same name, retires that owner's state and exits without serving the
replacement.

Successful `sbx rm` performs post-provider cleanup for the removed owner.
Failed removal retains desired state. Ordinary stop needs no forwarding hook:
the VM shutdown drops SSH, and the helper's next status check enters
`waiting`. Managed run, start, or reuse reconciles only the selected sandbox
when it already has desired mappings. If there are no mappings, no helper
exists and these paths do no forwarding work.

## Simplicity Case

- **Simplest complete design:** One packaged Python helper per sandbox, one
  SSH child carrying its complete mapping set, and four small authoritative
  files under the existing state root.
- **Added machinery:** A dedicated key enables unattended SSH. Desired state
  is required for sticky restart. PID plus process start time prevents a later
  CLI from signaling a reused PID. A revisioned status handshake makes publish
  success testable after the initiating CLI exits.
- **Deferred until measured:** A global supervisor, SSH connection sharing
  across sandboxes, boot integration, UDP transport, or a richer control
  socket requires a separate demonstrated need.
- **Complexity removed:** No guest payload, system service, per-port helper,
  global daemon, custom socket protocol, database, host-key database,
  pre-stop quiesce protocol, tombstone state, port reservation while stopped,
  or repeated work on sandboxes with no desired mappings.

## Dependencies

**depends-on:** none

**blocks:** none

## Success Criteria

- [ ] `sbx ports --publish 8080:8080` from a directory with exactly one
  associated running sandbox makes its guest TCP service reachable at
  `127.0.0.1:8080` after the command exits.
- [ ] The optional selector follows sole-CWD omission, strict local-first
  disambiguation, global fallback only with zero local candidates, exact
  directory cardinality, and root rejection without changing existing
  `attach`, `exec`, `stop`, or `rm` selector behavior.
- [ ] TCP, TCP4, TCP6, bracketed IPv6, loopback defaults, explicit exposure,
  dual-loopback expansion, and unsupported UDP behavior match the CLI
  contract in human and JSON output.
- [ ] Omitted host ports are resolved once. Listing and unpublish expose the
  resolved identity, and stop/restart never silently reallocates it.
- [ ] Exactly one helper and one SSH child serve all desired mappings for a
  sandbox. Updating the set applies one complete revision and may briefly
  restart existing mappings.
- [ ] Publishing the first mapping starts the helper. Unpublishing the last
  mapping stops it, releases every listener, and removes sandbox forwarding
  state. A sandbox with zero mappings has no helper, and its ordinary ports
  list, run, stop, and removal paths perform no helper or forwarding-provider
  work.
- [ ] Killing the SSH child while the sandbox is running causes the existing
  helper to restore every mapping without another LibreSBX invocation.
- [ ] Stopping the sandbox releases listeners, reports `waiting`, retains only
  the desired set, and leaves no helper, SSH child, proxy, or listener.
  Restarting the same incarnation through a managed LibreSBX start or reuse
  path creates a new helper and restores every exact host port.
- [ ] While stopped, publish and unpublish update the retained desired set and
  report `waiting` without starting a helper. Users can replace a conflicting
  retained host port before restart.
- [ ] If a retained port is occupied while stopped, restart reports
  `conflict`, keeps the exact desired port, and restores it after the conflict
  is released.
- [ ] Killing the helper retains desired state. The next ports, managed run,
  start, or reuse invocation restarts it. No invocation-free helper recovery
  or host-boot recovery is claimed.
- [ ] Confirmed absence, replacement incarnation, and successful `sbx rm`
  stop the helper and remove desired state. Failed `sbx rm` retains both
  configuration and recoverability.
- [ ] Installed-package tests prove the helper module and command route ship
  in the wheel and work without a source-tree `PYTHONPATH`.
- [ ] Unit, CLI contract, architecture, documentation, packaging, full-suite,
  and real Microsandbox publish, reconnect, stop/restart, conflict, unpublish,
  and removal checks pass without a version change.

## Execution Strategy

### Wave 1

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5: stateful process ownership (+2), CLI and lifecycle routing (+2), packaging boundary (+1) | `engineer-complex` / high | Build the complete forwarding core, helper protocol, selector, route, and focused tests. |

### Wave 2, after Wave 1

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3: real provider validation (+1), CLI and lifecycle integration (+2) | `engineer-standard` / high | Complete public documentation, installed verification, full-suite validation, and real Microsandbox evidence. |

## Execution Groups

### Group 1: Build the retained SSH forwarding core

**Goal:** Implement the complete installed host-side runtime and CLI contract
with focused deterministic tests.

**Deliverables:**

1. Add typed mapping parsing, canonical formatting, address-family expansion,
   stable ephemeral allocation, and deterministic human and JSON models.
2. Add owner derivation, secure atomic state storage, revision handling,
   singleton locking, PID/start-time leases, and idempotent key authorization.
3. Add the installed per-sandbox helper with desired/status signaling, one SSH
   child for the full set, readiness reporting, exit on stopped state,
   reconnect and conflict behavior, and terminal owner retirement.
4. Add the ports-specific selector mode and public `ports` CLI route, including
   list, JSON, single-kind repeated mutation, rollback, exact unpublish, and
   the zero-mapping no-helper invariant.
5. Add targeted reconciliation on ports and managed launch/reuse paths,
   post-success stop retirement, and post-success removal cleanup, without
   enumerating or waiting for guest processes or adding work for no-mapping
   sandboxes.
6. Add focused unit, CLI, contract, architecture, and packaging coverage,
   including launch from an installed wheel.

**Acceptance Criteria:**

- [ ] Parser tests cover every grammar form, port range, family rule, IPv6
  bracket rule, unsupported protocol, canonical form, listener expansion,
  duplicate, conflict, and stable ephemeral identity.
- [ ] State tests cover atomic revisions, owner namespace and incarnation,
  concurrent mutation, permissions, stale and reused PID protection, missing
  helpers, and cleanup without deleting recoverable desired state.
- [ ] Helper tests prove exact `ssh` and `msb` argv, key authorization,
  startup handshake, singleton ownership, complete-set reload, one SSH child,
  child reconnect, stopped-state exit, exact-port conflict retry, bounded
  polling, transient provider failure, and confirmed absence or replacement.
- [ ] CLI tests cover selector order, list and JSON, publish rollback,
  idempotence, exact unpublish in each state, first/last mapping transitions,
  last-listener release, and no helper or helper-related provider work for an
  empty mapping set.
- [ ] Existing command selector and lifecycle tests remain unchanged, while
  targeted tests prove managed launch reconciliation and successful versus
  failed removal behavior.
- [ ] A wheel contains `libresbx.port_forward_helper`, and a clean installed
  environment can invoke both its internal help and `sbx ports --help`.

**Files:**

```text
src/libresbx/port_forwards.py
src/libresbx/port_forward_helper.py
src/libresbx/sessions.py
src/libresbx/sbx_compat.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
tests/unit/test_port_forwards.py
tests/unit/test_sessions.py
tests/unit/test_sbx_compat.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_architecture.py
tests/test_packaging.py
```

**Validation:**

```bash
PORTS_TEST_VENV="$PWD/.venv-ports"
make test-bootstrap TEST_VENV="$PORTS_TEST_VENV"
PYTHONPATH="$PWD/src" "$PORTS_TEST_VENV/bin/python" -m pytest \
  tests/unit/test_port_forwards.py \
  tests/unit/test_sessions.py \
  tests/unit/test_sbx_compat.py \
  tests/unit/test_microsandbox_backend.py \
  tests/test_cli.py tests/test_cli_contract.py \
  tests/test_architecture.py tests/test_packaging.py -q -ra

PORTS_WHEELHOUSE="$(mktemp -d)"
PORTS_INSTALL_VENV="$(mktemp -d)/venv"
"$PORTS_TEST_VENV/bin/python" -m pip wheel --no-build-isolation --no-deps \
  --wheel-dir "$PORTS_WHEELHOUSE" .
python3 -m venv "$PORTS_INSTALL_VENV"
"$PORTS_INSTALL_VENV/bin/python" -m pip install --no-deps \
  "$PORTS_WHEELHOUSE"/libresbx-*.whl
"$PORTS_INSTALL_VENV/bin/python" -m libresbx.port_forward_helper --help
"$PORTS_INSTALL_VENV/bin/sbx" ports --help
```

This validation exercises every changed shared boundary and proves the helper
is launched from installed package content.

**depends-on:** none

---

### Group 2: Deliver and verify the public ports command

**Goal:** Document the user contract and prove the installed workflow against
the current local Microsandbox checkout and full LibreSBX suite.

**Deliverables:**

1. Update README and `sbx.1` with local-only, ephemeral, listing, unpublish,
   stop/restart, conflict, IPv6, and explicit exposure examples.
2. Add a pytest-owned real Microsandbox fixture using `tmp_path`, `yield` or
   `ExitStack`, and `finally` cleanup. Give the CLI and detached helper the
   same temporary `MSB_HOME` and `XDG_STATE_HOME`; record each owned sandbox
   and process before launch and clean it even after assertion failure.
3. Prove installed publish and HTTP reachability, SSH-child reconnect,
   multi-mapping single-helper behavior, stop/wait/restart restoration,
   exact-port conflict recovery, stable ephemeral identity, dual loopback when
   available, last-unpublish helper exit, and successful removal cleanup.
4. Run the repository bootstrap and full test gate. Record no-op command
   timing and provider-call counts for a managed sandbox with no mappings to
   verify that the feature adds no helper or provider work to that path.

**Acceptance Criteria:**

- [ ] Documentation is concise, runnable, and states initial-running,
  TCP-only, loopback-default, brief set-update interruption, fixed-port,
  stopped-listener, conflict, and user-session restoration behavior.
- [ ] The real test uses an absolute installed `msb`, installed candidate
  `sbx`, isolated state roots, and an explicit image. Opt-in mode fails rather
  than skips when a prerequisite is absent.
- [ ] The fixture leaves no owned sandbox, helper, SSH child, listener, or
  forwarding artifact after success or forced mid-test failure, and every
  created path stays within its temporary roots.
- [ ] Real evidence proves one helper serves multiple mappings and the helper
  disappears after stop and after the last unpublish. Managed restart creates
  a new helper for the retained mappings. A sandbox that never receives a
  mapping has no helper before or after run, stop, list, and removal checks.
- [ ] `make test` passes after its documented bootstrap without changing the
  package version.

**Files:**

```text
README.md
sbx.1
tests/test_docs.py
tests/test_packaging.py
tests/test_real_microsandbox_ports.py
```

**Validation:**

```bash
PORTS_TEST_VENV="$PWD/.venv-ports"
make test-bootstrap TEST_VENV="$PORTS_TEST_VENV"
make test TEST_VENV="$PORTS_TEST_VENV"

PORTS_REAL_ROOT="$(mktemp -d)"
PORTS_MSB_HOME="$PORTS_REAL_ROOT/msb-home"
PORTS_XDG_STATE_HOME="$PORTS_REAL_ROOT/xdg-state"
PORTS_INSTALL_VENV="$PORTS_REAL_ROOT/install-venv"
PORTS_WHEELHOUSE="$PORTS_REAL_ROOT/wheelhouse"
mkdir -p "$PORTS_MSB_HOME" "$PORTS_XDG_STATE_HOME" "$PORTS_WHEELHOUSE"
"$PORTS_TEST_VENV/bin/python" -m pip wheel --no-build-isolation --no-deps \
  --wheel-dir "$PORTS_WHEELHOUSE" .
python3 -m venv "$PORTS_INSTALL_VENV"
"$PORTS_INSTALL_VENV/bin/python" -m pip install --no-deps \
  "$PORTS_WHEELHOUSE"/libresbx-*.whl
env LIBRESBX_REAL_MSB_PORTS=1 \
  LIBRESBX_TEST_MSB="$LIBRESBX_TEST_MSB" \
  LIBRESBX_TEST_MSB_IMAGE="$LIBRESBX_TEST_MSB_IMAGE" \
  MSB_HOME="$PORTS_MSB_HOME" XDG_STATE_HOME="$PORTS_XDG_STATE_HOME" \
  SANDBOX_BIN="$PORTS_INSTALL_VENV/bin/sbx" \
  "$PORTS_TEST_VENV/bin/python" -m pytest \
  tests/test_real_microsandbox_ports.py -q -ra
```

The real test fixture, not a shell trap, owns all cleanup. The opt-in test
validates its absolute binary inputs and fails on a skipped scenario.

**depends-on:** Group 1

---

## QA Criteria

- [ ] Publish guest port 8080 from a project with one running sandbox and load
  it through the reported host loopback port after `sbx ports` exits.
- [ ] Publish a second mapping and observe that one sandbox helper and one SSH
  child own both listeners.
- [ ] Kill the SSH child and observe both listeners return without another CLI
  invocation.
- [ ] Stop the sandbox and verify the listeners are free and listing reports
  `waiting`, with no helper or forwarding child; restart it through LibreSBX
  and verify a new helper restores the same ports.
- [ ] Occupy one retained port while stopped, verify `conflict` after restart,
  release it, and verify the original port returns.
- [ ] Unpublish one mapping without losing the other, then unpublish the last
  and verify that the helper, state, and listeners are gone.
- [ ] Run ordinary lifecycle commands for a sandbox with no mappings and
  verify that no forwarding helper is created.

## Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| A host port is claimed while the sandbox is stopped. | medium | medium | Preserve the exact desired port, report `conflict`, and retry without reallocating. |
| A stale PID points at an unrelated process. | low | high | Verify both PID and `/proc` start time before signaling, and use the owner singleton lock. |
| A mapping update disrupts existing listeners. | certain | low | Apply one complete revision, keep the interruption bounded, restore the prior set on failed publish, and document the behavior. |
| `msb ssh serve` could race a concurrent direct provider stop. | low | medium | Inspect before every SSH start and keep the race as an explicit provider-boundary limitation instead of adding lifecycle machinery that cannot make direct commands atomic. |
| Detached test workers escape temporary state. | low | high | Make the pytest fixture record ownership before launch, pass both isolated roots to every process, and clean through `finally` on all test paths. |
| Helper death leaves sticky state inactive. | low | medium | Keep desired state authoritative and restart a missing helper on the next qualifying LibreSBX invocation. |

## Review Results

### Superseded plan review, 2026-08-23

- **Reviewed target:** `2537cf91732318f9cf2a5afcd85186471181c038`
- **Verdict:** BLOCKED
- **Disposition:** Superseded by this rewrite after the user selected one
  helper per sandbox for all mappings and rejected pre-stop quiesce and shell
  trap cleanup. The retained historical evidence is committed at
  `b00064481e1467af631902a08a27bcf391b8ce18`.

### Plan review, 2026-08-23T23:29:09+08:00

- **Context:** PLAN REVIEW
- **Reviewed target:** `9061e163550e6ff98a39bd6d150ff215e2b7bc66`
- **Artifact SHA-256:**
  `c036a36280e6a8d1c8a63b518dd7529422086aff29fba791ec59fc8d44e7592f`
- **Verdict:** SHIP
- **Severity-tagged gaps:** None.
- **Validation:** The reviewer verified the pinned commit and clean snapshot,
  passed the Genie wish linter and `git diff --check`, inspected the declared
  repository boundaries, and confirmed the public Microsandbox
  `ssh authorize --file` and `ssh serve --stdio` capabilities.
- **Readiness:** The plan has a testable problem, explicit scope and
  dependencies, two ordered groups with proportional validation, installed
  package checks, the full repository gate, and real Microsandbox evidence.
  Prior lifecycle, test-cleanup, and overdesign blockers are resolved.
- **Zero-mapping invariant:** First publish starts the sandbox helper;
  unpublishing the last mapping stops it and removes sandbox forwarding state.
  Sandboxes with no desired mappings perform no helper reconciliation.
- **Escalation diagnosis:** None.

### Questioner advisory, 2026-08-23

No material gaps. One helper and one SSH child per sandbox is the simplest
complete design for automatic restoration of multiple mappings without a
global control plane. Keeping the helper while stopped is required by the
automatic sticky-restoration contract; removing it would narrow the requested
behavior. Selector precedence, provider-scoped key ownership, and the
zero-mapping no-helper rule are explicit decisions with corresponding tests.

### Group 1 execution review, 2026-08-24T01:00:03+08:00

- **Target:** `fbff5a93ce42bc83af3791f53f01e169ab31daae`
- **Base:** `df28b53bd08a80c4ca952ebd9f943a71cb1b2642`
- **Verdict:** FIX-FIRST
- **HIGH:** Helper status can become `active` after 250 milliseconds of
  process survival without proving every listener is ready or enforcing the
  five-second readiness deadline.
- **HIGH:** Malformed successful provider inventory can be mistaken for
  confirmed sandbox absence and delete sticky desired state.
- **HIGH:** Same-family wildcard and specific listeners on one port are not
  rejected as an overlapping mapping set.
- **HIGH:** Unchanged active status is atomically replaced and fsynced every
  250 milliseconds.
- **HIGH:** Cleanup can erase a helper lease after its grace period without
  proving that a slow helper has exited.
- **Validation:** Diff and AST checks passed. The declared file scope matched.
  Focused tests reported 427 passes, boundary tests reported 73 passes, and
  installed helper and CLI help checks passed. The orchestrator independently
  reran the exact ten broad-suite failures on this target and current `main`;
  both produced the same ten terminal assertions in 4.24 seconds.

### Group 1 quality review, 2026-08-24T01:01:44+08:00

- **Target:** `fbff5a93ce42bc83af3791f53f01e169ab31daae`
- **Base:** `df28b53bd08a80c4ca952ebd9f943a71cb1b2642`
- **Verdict:** FIX-FIRST
- **HIGH:** Unchanged helper states cause continuous durable status writes.
- **HIGH:** Successful removal cleanup is not serialized by the owner mutation
  lock, so a concurrent publish can recreate state after removal.
- **HIGH:** Default `tcp` unpublish matches a listener expansion recomputed
  from current IPv6 availability instead of persisted logical identity.
- **MEDIUM:** Bound and sanitize persisted provider diagnostics, close the
  helper-lock/lease handoff race, and add fresh-key-generation coverage.
- **Verified safe:** SSH arguments are parsed and quoted without `shell=True`;
  key and state permissions are restrictive; signals verify PID and process
  start time; the module graph remains acyclic; one helper and one SSH child
  own the complete mapping set; zero mappings bypass key preparation, helper
  launch, and forwarding reconciliation.
- **Fix-loop budget:** Initially three attempts under the workspace
  instruction. The user increased the budget to five on 2026-08-24.

### Group 1 fix attempt 1, 2026-08-24

- **Candidate:** `442cc91907b36cfb025230d9c53aaa5b34b51de6`
- **Subject:** `Harden sticky port forwarding lifecycle`
- **Scope:** Changed only the forwarding helper, forwarding core, and focused
  forwarding tests. The fix adds observable readiness, schema-safe absence
  confirmation, wildcard-overlap rejection, status-write suppression,
  serialized and confirmed cleanup, stable logical mapping identity, bounded
  diagnostics, race-safe helper handoff, and fresh-key concurrency coverage.
- **Validation:** 97 focused forwarding tests and 136 lifecycle, CLI,
  packaging, and architecture tests passed. Compile and diff checks passed. A
  fresh wheel installed successfully and both helper and ports help entry
  points ran. The ten independently confirmed baseline failures remained in
  untouched tests. Real-provider verification remains assigned to Group 2.
- **Budget:** Attempt 1 of 5 used. Fresh functional and quality re-reviews are
  required before integration.

### Group 1 re-review after fix attempt 1, 2026-08-24

- **Target:** `442cc91907b36cfb025230d9c53aaa5b34b51de6`
- **Functional verdict:** FIX-FIRST
- **Quality verdict:** FIX-FIRST
- **Resolved:** Observable readiness, safe inventory absence, wildcard overlap,
  status-write suppression, verified termination, primary mutation locking,
  logical identity across IPv6 availability changes, bounded diagnostics,
  helper handoff, and fresh-key coverage passed re-review.
- **HIGH:** A publish selected before successful removal can acquire the owner
  lock after cleanup and recreate state for the removed sandbox. Revalidate
  exact owner and running state after acquiring the mutation lock.
- **HIGH:** A schema-invalid successful inspect response can still collapse to
  empty labels and be treated as replacement evidence. Preserve state unless
  inspect structure and ownership fields are valid.
- **HIGH:** Add deterministic run-loop coverage for active SSH child restart,
  conflict recovery to active, and terminal retirement with state removal.
- **MEDIUM:** Convert shared selector/provider contract errors at the ports
  boundary, and bind forwarding cleanup to confirmed provider removal even if
  later Docker-volume cleanup fails.
- **Validation:** Both reviewers verified the exact clean snapshot and diff.
  The functional reviewer confirmed all original functional findings except
  the two new race/schema paths. The quality reviewer verified the prior
  performance, identity, key, and shutdown fixes.
- **Budget:** Attempt 1 of 5 completed. Attempt 2 of 5 is authorized for only
  these remaining findings.

### Execution priority update, 2026-08-24

The user increased the per-group fix-loop budget to five and required the real
end-to-end happy flows to pass before more edge-case remediation. After the
attempt 2 key-flow candidate is committed, validation must exercise installed
LibreSBX against real Microsandbox for publish and host reachability, SSH-child
recovery, stop and same-port restart, conflict recovery, last unpublish, and
successful removal cleanup. Remaining nonblocking edge cases resume only after
that evidence passes.

### Group 1 fix attempt 2 and early real E2E, 2026-08-24

- **Candidate:** `0729bed13d0b14026ab70cdb1aa6b555e8b7f486`
- **Subject:** `Close port forwarding lifecycle races`
- **Focused validation:** 105 forwarding tests passed. Three lock and removal
  ordering regressions passed, the removal-focused backend set reported 73
  passes, and the broad focused set reported 909 passes. Compile, diff,
  installed-wheel helper help, and installed ports help checks passed.
- **Real environment:** Fresh wheel in an isolated host root, Microsandbox
  0.6.8, isolated `MSB_HOME` and `XDG_STATE_HOME`, and a fresh managed
  `docker/sandbox-templates:codex` sandbox. Guest Python HTTP on port 8080 was
  verified from inside the sandbox.
- **Happy-flow pass:** Publishing guest port 8080 to an exact host TCP4 port
  returned `active`; after the CLI exited, the host received HTTP 200 through
  that listener.
- **Happy-flow failure:** Publishing a second mapping for the same sandbox
  reported an existing exact-listener conflict, changed the retained first
  mapping to `conflict`, and made the previously reachable first host port
  refuse connections. The isolated sandbox was removed and no forwarding
  helper remained.
- **Disposition:** Attempt 2 of 5 is not ready for review or integration.
  Attempt 3 must fix this multi-mapping update failure and add a regression
  that performs traffic through the first mapping before adding the second.

### Group 1 fix attempt 3 and continued real E2E, 2026-08-24

- **Candidate:** `7e85f8a3011c05ddc4aa2185f0038d53eb00b19a`
- **Subject:** `Allow forwarding listeners to rebind after traffic`
- **Root cause:** The listener reservation used `SO_REUSEADDR=0`, so reusable
  `TIME_WAIT` state after real forwarded traffic was mistaken for a live port
  conflict. The candidate matches OpenSSH's reusable bind behavior while an
  actually listening socket still fails the conflict check.
- **Focused validation:** 107 forwarding tests, 34 architecture and packaging
  tests, compile and diff checks, and fresh-wheel helper and ports help checks
  passed.
- **Real happy-flow pass:** After traffic through the first mapping, publishing
  a second mapping succeeded. Both mappings reported `active`, both returned
  HTTP 200, and process inspection showed one helper and one SSH child carrying
  both `-L` arguments. Killing the SSH child preserved the helper, created a
  new SSH child, and restored HTTP 200 through both ports.
- **Real happy-flow failure:** `sbx stop` successfully left Microsandbox in
  `Stopped`, but after more than ten seconds the helper still reported
  `active`, retained both listeners, and retained the original SSH child. The
  transport process did not exit when the VM stopped, so child liveness alone
  cannot implement sticky waiting behavior.
- **Disposition:** Attempt 3 of 5 fixes multi-mapping updates and child
  recovery but is not ready for review. Attempt 4 must observe provider status
  at a bounded per-sandbox cadence while active, release the SSH child and
  listeners on valid stopped evidence, enter `waiting`, and avoid any
  `msb ssh serve` call until the same sandbox is running again.

### Group 1 fix attempt 4 and real E2E restart, 2026-08-24

- **Candidate:** `88b97b5330c03fc2add2a8389ae6436eb5243c82`
- **Subject:** `Inspect active forwarding owners`
- **Change:** The per-sandbox helper now inspects its owning sandbox at most
  once every two seconds while forwarding is active. Valid stopped evidence
  terminates the SSH child, releases the listeners, and enters `waiting`.
- **Focused validation:** 111 forwarding tests, 13 focused CLI, contract, and
  architecture tests, a fresh-wheel installed smoke test, compile, and diff
  checks passed.
- **Real E2E blocker:** The fresh installed command failed before publishing
  its first default `tcp` mapping on this IPv4-only host. Constructing the IPv6
  probe socket raised `EAFNOSUPPORT`, which escaped instead of selecting the
  documented IPv4-only loopback fallback. No desired mapping or helper was
  created.
- **Disposition:** Attempt 4 of 5 fixes the stopped-sandbox observation gap,
  but its stop/restart behavior cannot yet be exercised through the default
  CLI flow. Attempt 5 is limited to the IPv6 probe exception boundary and its
  fallback regression. The full real happy-flow sequence restarts after that
  correction; edge-case review remains deferred until it passes.

### Group 1 fix attempt 5 and completed real E2E, 2026-08-24

- **Candidate:** `b5f105bcbf5ef0d57b9fd2482cdcf6c1b20fe15b`
- **Subject:** `Fall back when IPv6 sockets are unsupported`
- **Change:** Constructor-time IPv6 socket failures now mean IPv6 loopback is
  unavailable, matching the existing bind-failure behavior. Default `tcp`
  publishing therefore selects IPv4 loopback on an IPv4-only host.
- **Focused validation:** The constructor regression, 112 forwarding tests,
  13 focused CLI, contract, and architecture tests, a fresh-wheel installed
  smoke test, compile, and diff checks passed with no skips.
- **Real environment:** The final wheel was installed into a fresh virtual
  environment under an isolated host root and used with Microsandbox 0.6.8, an
  isolated `MSB_HOME`, isolated XDG roots, and a managed Codex sandbox. Guest
  Python HTTP services on ports 8080 and 8081 returned HTTP 200.
- **Publish and recovery:** Default `tcp` mappings from host ports 36113 and
  53269 to guest ports 8080 and 8081 both reported `active` and returned HTTP
  200 after their CLI commands exited. One helper owned one SSH child with both
  forwarding arguments. Terminating that verified SSH child preserved the
  helper, created a new SSH child, and restored HTTP 200 through both mappings.
- **Sticky lifecycle:** Stopping the sandbox changed both mappings to
  `waiting`, released both listeners, removed the SSH child, and preserved the
  same helper. Restarting the same sandbox restored the exact host ports and
  HTTP 200. Holding port 36113 during another restart changed the complete set
  to `conflict`; releasing it restored both exact mappings without a new ports
  command, after which both again returned HTTP 200.
- **Cleanup:** Unpublishing one mapping left the other active and reachable.
  Unpublishing the last mapping removed the helper and released both listeners.
  A final republish followed by `sbx rm` removed the sandbox, desired and
  runtime forwarding state, helper, SSH child, and listener. The isolated
  Microsandbox inventory was empty.
- **Disposition:** All required Group 1 key flows pass in the real environment.
  The five-attempt fix budget is exhausted. Deferred edge-case and quality
  review may now proceed; any remaining defect must be classified before
  further implementation work is authorized.

### Group 1 final review after fix attempt 5, 2026-08-24

- **Verdict:** `BLOCKED`. The functional and QA reviewers classified the
  candidate as `FIX-FIRST`, but the authorized five-attempt budget is
  exhausted. The architecture and supply-chain review returned `SHIP` with
  medium failure-path observations.
- **HIGH, helper recovery:** Abrupt helper death can orphan its OpenSSH child.
  The orphan retains the listeners, so targeted reconciliation starts a new
  helper that reports a conflict instead of recovering. This does not affect
  the proven SSH-child recovery flow, but it misses the required missing-helper
  recovery contract. Remediation needs safe parent-death coupling or verified
  orphan retirement and an abrupt-helper-death regression.
- **HIGH, removal ordering:** Successful provider removal does not guarantee
  forwarding retirement when an earlier isolated-state or session cleanup
  raises. Port retirement must run immediately after confirmed provider
  removal and independently of later cleanup failures, with regressions for
  both preceding failure points.
- **HIGH, selector cost:** An explicit exact-name selector still inspects every
  inventory record before resolution. An injected-provider measurement made
  2, 12, 102, and 1002 provider calls for 0, 10, 100, and 1000 unrelated
  sandboxes. Exact-name resolution needs a bounded provider-call path and a
  call-budget regression.
- **MEDIUM:** Reject successful inventories containing missing or non-string
  names instead of silently omitting malformed records. Normalize port cleanup
  failures so later cleanup still runs. Reconcile transient active-inspection
  failure status with the documented `reconnecting` state.
- **Broad validation:** The exact candidate suite reported 2,376 passes, 29
  skips, and 17 failures. Sixteen failing nodes reproduced on current `main`.
  The candidate-only failure is the existing 50-line compact-help budget after
  adding `ports`; Group 2 owns the public help and documentation adjustment.
- **Disposition:** Keep Group 1 task `t_mt5tbrtp1168ca6c` in progress and do
  not dispatch dependent Group 2. Further implementation requires explicit
  authorization to extend the Group 1 fix-loop budget beyond five.

### Group 1 final remediation authorization, 2026-08-24

The user authorized a focused remediation cycle after reviewing the three
remaining high-severity findings and restored the fix-review cap to three.
This cycle starts at 0 of 3 and is limited to these corrections:

1. Couple the live SSH transport to helper death. The child is not a zombie;
   it remains running after abrupt parent death. Use a conventional Linux
   parent-death mechanism or an equally small ownership-safe primitive so the
   kernel releases the listeners when the helper dies, then prove targeted
   reconciliation restores the mappings.
2. Remove the separate provider-wide ports inventory scan. Reuse the existing
   sandbox selector behavior, including its exact-name fast path and local
   disambiguation, then inspect only the selected sandbox to derive forwarding
   ownership and status. Add provider-call budget coverage for exact names.
3. Run forwarding retirement immediately after confirmed provider removal so
   unrelated Git or detachable-session cleanup failures cannot leave sticky
   host forwarding state behind. Do not introduce a cleanup framework.

The earlier attempt history remains recorded, but it does not increase this
cycle's three-attempt cap. No medium finding, new hardening mechanism,
documentation work, or Group 2 deliverable is part of this cycle. A fresh
independent review follows each focused validation.

### Group 1 final remediation attempt 1, 2026-08-24

- **Candidate:** `901e97e67dc5a99278c086aa9ad89a5e3d8896b8`
- **Subject:** `Fix forwarding ownership boundaries`
- **Selector:** Ports now uses the established Microsandbox selector and then
  inspects only the selected sandbox for managed ownership and status. The
  separate list-and-inspect-all implementation was removed. Tests cover exact
  and local resolution plus a bounded provider-call budget.
- **Helper ownership:** The host SSH child now uses Linux parent-death
  signaling with a post-arm parent check that closes the setup race. This is
  distinct from guest shutdown: Microsandbox owns guest processes, while the
  helper owns the host OpenSSH process and its listeners.
- **Removal ordering:** Forwarding retirement runs immediately after confirmed
  provider removal and before fallible isolated-Git and detachable-session
  cleanup callbacks. Regressions prove each later callback failure cannot skip
  forwarding retirement.
- **Focused validation:** 116 forwarding tests, 11 affected backend selector
  and removal tests, 16 focused session, CLI, and contract tests, and 34
  architecture and packaging tests passed. Compile, diff, and fresh-wheel
  installed helper and ports help checks passed.
- **Real validation:** An exact final wheel ran against Microsandbox 0.6.8 in
  isolated host state. The guest HTTP service returned 200 through the
  published host port. After verified `SIGKILL` of the helper, the helper, SSH
  child, `msb ssh serve` proxy, and listener disappeared while desired state
  remained. One ordinary `sbx ports` invocation created a new helper, restored
  the exact port, returned HTTP 200, and reported `active`. A final `sbx rm`
  left empty inventory, no owned processes or listener, and no forwarding
  desired, status, or lease artifact.
- **Budget:** Attempt 1 of 3 is used. Fresh independent functional and quality
  review is required before Group 1 integration.

### Group 1 remediation attempt 1 review, 2026-08-24

- **Verdict:** `FIX-FIRST` with one remaining HIGH selector-contract gap.
  Both reviewers closed abrupt helper recovery, removal ordering, and bounded
  exact-name provider work.
- **HIGH:** The shared backend seam treats `/` as a directory for the singular
  ports route, so a sandbox launched from `/` can be selected even though the
  ports contract rejects the root selector. The seam also lets a global exact
  name win before checking local fragments. Ports requires local candidates to
  resolve or fail locally, and uses global candidates only when the local set
  has no match.
- **Correction:** Reject `/` before singular delegation and preserve strict
  local-first selection through the shared backend path without restoring a
  ports-owned inventory scanner or inspecting unrelated sandboxes. Tests must
  exercise the wired `resolve_port_sandbox` or CLI route, not only the detached
  pure resolver.
- **Budget:** Attempt 1 of 3 is complete. Attempt 2 of 3 is authorized only for
  this selector correction and its focused regressions.

### Group 1 final remediation attempt 2, 2026-08-24

- **Candidate:** `0d7808985efda19272ae6a6f9d95a66bb3666d0b`
- **Subject:** `Honor local-first port selectors`
- **Change:** The shared backend selector now has a ports-only local-first
  singular mode. It rejects `/` before provider work, resolves explicit
  directory selectors through filtered managed inventory, resolves name and
  fragment matches within the current directory first, and queries global
  candidates only when there is no local match. Ordinary command semantics
  remain unchanged and ports does not inspect unrelated sandboxes.
- **Validation:** All 116 forwarding tests, 11 focused backend selector tests,
  12 focused CLI and contract tests, and 22 architecture tests passed. Compile,
  diff, and fresh-wheel installed ports help checks passed.
- **Scope:** Only the shared selector and its wired regressions changed. The
  accepted helper parent-death behavior, removal ordering, and real
  Microsandbox evidence from attempt 1 are unchanged.
- **Budget:** Attempt 2 of 3 is used. One fresh independent review of the exact
  remaining selector gap and regression surface is required.

### Group 1 remediation attempt 2 review, 2026-08-24

- **Verdict:** `FIX-FIRST` with one remaining wired CLI boundary gap. Root
  rejection, strict local-first selection, global fallback, bounded provider
  calls, and selected-only inspection pass inside the shared selector.
- **HIGH:** The public CLI discovers Microsandbox and runs its version probe
  before the backend selector rejects `/`. Reject the invalid ports root
  selector before discovery while retaining the backend guard.
- **Correction:** Add a `main(["ports", "/"], ...)` regression that fails if
  discovery or provider execution is reached. Do not change selector behavior,
  forwarding runtime, removal, documentation, or any deferred medium finding.
- **Budget:** Attempt 2 of 3 is complete. Attempt 3 of 3 is authorized only for
  this early CLI rejection and wired regression.

### Group 1 final remediation attempt 3, 2026-08-24

- **Candidate:** `0ac58c4077e651ada25d01cf1025f91e10b5e1cf`
- **Subject:** `Reject root ports selectors before discovery`
- **Change:** The CLI rejects `sbx ports /` before Microsandbox discovery or
  version probing and preserves the backend guard. No selector algorithm,
  forwarding runtime, removal, or documentation code changed.
- **Validation:** The exact wired `main()` regression passed and fails if
  discovery or provider execution is reached. Thirteen focused ports CLI and
  contract tests and 22 architecture tests passed. Compile and diff checks
  passed.
- **Budget:** Attempt 3 of 3 is used. A final independent review must return
  `SHIP`; otherwise the cycle is exhausted and Group 1 remains in progress.

### Group 1 final remediation review, 2026-08-24

- **Verdict:** `SHIP` at
  `0ac58c4077e651ada25d01cf1025f91e10b5e1cf`; no CRITICAL or HIGH finding
  remains.
- **CLI boundary:** The final gate independently confirmed `sbx ports /`
  returns exit 1 with the exact actionable diagnostic before HOME lookup,
  Microsandbox discovery, version probing, or provider execution. Normal ports
  routing still passes the parsed selector and mapping contract.
- **Selector:** Strict local-first resolution, root rejection, global fallback,
  bounded provider calls, and selected-only inspection are accepted.
- **Host lifecycle:** Linux parent-death coupling plus the real exact-wheel
  helper-kill recovery proof is accepted. Microsandbox remains responsible for
  guest processes; the helper owns only its host SSH transport and listeners.
- **Removal:** Immediate forwarding retirement after successful provider
  removal and both later-cleanup failure regressions are accepted.
- **Disposition:** Group 1 is ready for integration and integrated validation.
  Task completion still requires the clean group lane to be merged, validated,
  archived, and removed by the orchestrator.

### Group 1 integrated validation, 2026-08-24

- **Integration:** Group 1 was merged into the wish integration branch as
  `7de86ddcd89aaa23292594bb95108cb59fc83525`.
- **Feature and shared gates:** The integrated branch passed 173 focused
  forwarding, CLI, selector, removal, architecture, and packaging tests.
- **Repository suite:** The full suite completed with 18 failures, 2,389
  passes, and 29 skips. Sixteen failures reproduce on unchanged `main`; the
  compact top-level help budget is the expected Group 2 documentation and
  delivery item. The remaining synchronization timeout assertion passed on
  immediate rerun in both the integrated branch and unchanged `main`, so it is
  recorded as a timing-sensitive baseline failure rather than a forwarding
  regression.
- **Lifecycle boundary:** Stop remains delegated to Microsandbox for every
  guest process. The initial integrated implementation left an idle helper to
  observe restart; the user explicitly rejected that behavior after this
  validation, so it is superseded by the correction below.

### Post-integration lifecycle correction, 2026-08-24

- **User requirement:** A stopped sandbox must leave no live forwarding
  helper. Sticky state is configuration, not a reason to retain an idle
  process.
- **Required change:** After successful `sbx stop`, retire the host helper
  without enumerating or waiting for guest processes. A helper that observes
  a direct provider stop must also exit instead of waiting. Preserve desired
  mappings and a `waiting` listing state without a live helper.
- **Stopped mutations:** Listing, publish, and unpublish remain available while
  stopped. Mutations atomically update desired state and return without
  starting a helper, allowing a conflicting retained host port to be replaced
  before restart.
- **Restoration:** The next qualifying managed LibreSBX start or reuse path
  starts a new helper and restores the exact retained ports. Direct provider
  starts cannot restore a process that no longer exists and are outside this
  automatic restoration contract.
- **Verification:** Focused and real installed-wheel tests must prove no
  helper, SSH child, proxy, or listener remains after stop, then prove managed
  restart creates a new helper and restores HTTP reachability on the exact
  ports.
- **Execution:** Group 2 is paused until this lifecycle correction is
  implemented, independently reviewed, and integrated. The correction has a
  maximum of three fix-review loops.

### Lifecycle correction attempt 1, 2026-08-24

- **Candidate:** `29e08c530808f2ae6bc61e86a702aa32cb12c61d`
  (`Retire forwarding helpers when sandboxes stop`).
- **Behavior:** Successful stop retires host forwarding after provider stop;
  direct stopped-state observation exits the helper; stopped publish and
  unpublish retain `waiting` desired state without a helper; managed reuse
  starts a new helper.
- **Real evidence:** An isolated installed wheel returned HTTP 200 before
  stop, left no helper, SSH child, proxy, or listener after stop, changed the
  retained host port while stopped without a live process, then restored HTTP
  200 through a new helper after managed reuse. Final unpublish and removal
  left empty provider inventory.
- **Focused evidence:** 122 forwarding and lifecycle tests, 29 CLI, contract,
  managed-restart, and architecture tests, and three lifecycle lock tests
  passed. Compile, diff, and installed-wheel help checks passed.
- **Review:** One independent reviewer returned `SHIP`; the code-quality
  reviewer returned `FIX-FIRST` with two HIGH gaps, so attempt 1 is not
  accepted. Key setup happens after desired-state persistence but before the
  rollback boundary, allowing an unapplied mutation to survive key failure.
  The mutation path also treats unknown or transitional provider status as
  stopped instead of requiring confirmed stopped evidence.
- **Budget:** Attempt 1 of 3 is used. Attempt 2 is limited to restoring rollback
  coverage for key failures and distinguishing confirmed stopped states from
  unknown or transitional provider state.

### Lifecycle correction attempt 2, 2026-08-24

- **Candidate:** `43eec3fe395b1de69a7029c544aa351dfba0b325`
  (`Preserve forwarding state through provider uncertainty`).
- **Corrections:** Running mutations prepare the forwarding key before desired
  persistence, so key failures preserve the exact prior state. Confirmed
  stopped mutations bypass key work. Only `Stopped` and `Crashed` retire host
  forwarding and synthesize `waiting`; missing or transitional provider state
  rejects mutation while preserving desired, status, lease, and helper state.
- **Validation:** All 124 forwarding tests and ten exact lifecycle and ordering
  tests passed. Compile, diff, and fresh installed-wheel ports help checks
  passed. The attempt-1 installed-wheel stop, stopped-mutation, managed-reuse,
  and cleanup proof remains applicable because those confirmed running and
  stopped runtime paths are unchanged.
- **Review:** Both independent reviewers returned `SHIP` on the exact clean
  candidate. They confirmed the two attempt-1 HIGH findings are closed and
  found no CRITICAL or HIGH regression in stop ownership, stopped mutation,
  managed restoration, no-mapping cost, selector behavior, or removal.
- **Budget:** Attempt 2 of 3 is used and accepted. The lifecycle correction is
  ready for integration and integrated validation.

### Lifecycle correction integrated validation, 2026-08-24

- **Integration:** The accepted correction was merged as
  `c2fc1e9d2529fab1c30100d47946ab4248a7474d`.
- **Integrated gates:** The complete forwarding module plus successful and
  failed stop lifecycle tests passed 126 tests. Ports-focused CLI and contract
  coverage plus the architecture gate passed 14 tests with 452 unrelated
  tests deselected.
- **Disposition:** The process-free stopped lifecycle is integrated. The fix
  task can close after its clean lane is archived and removed, then Group 2
  may resume against this integration commit.

### Group 2 delivery attempt 1, 2026-08-24

- **Candidate:** `d611b460c0399819af127d863d574128b08cf60e`
  (`Document and prove sticky port publishing`).
- **Happy flow:** Focused documentation and packaging checks passed 61 tests
  with the opt-in real test skipped by default. The enabled installed-wheel
  test passed with isolated state, HTTP reachability, two mappings, SSH-child
  recovery, process-free stop, stopped port replacement, managed reuse with a
  new helper, unpublish, removal, and empty final inventory.
- **Review:** Both independent reviewers returned `FIX-FIRST`. The test avoids
  the promised retained-port conflict/retry and does not cover a never-mapped
  sandbox through run, list, stop, and removal with forwarding-call evidence.
  Its cleanup can discover helpers outside the fixture-owned sandbox set when
  given a nonfresh state root, cleanup exceptions can abort later cleanup, and
  sandbox ownership is recorded too late after launch. README and manual also
  omit conflict/retry and the explicit boundary that Microsandbox owns guest
  shutdown while LibreSBX retires only host forwarding.
- **Budget:** Attempt 1 of 3 is used. Attempt 2 is limited to these missing
  real-runtime, cleanup-ownership, failure-cleanup, and documentation proofs.

### Group 2 delivery attempt 2, 2026-08-24

- **Candidate:** `833760128159a6356de98168b794892b51bfd7fd`
  (`Prove retained port conflict recovery`).
- **Corrections:** Documentation now states exact-port conflict/retry and the
  Microsandbox guest-shutdown boundary. The installed-wheel test adds real
  conflict, same-port recovery, a never-mapped lifecycle with forwarding-call
  evidence, a provider observation shim, fresh child state, and deterministic
  cleanup-failure coverage. The enabled flow passed two tests in 139.92
  seconds and left empty provider inventory with no forwarding process.
- **Review:** Both reviewers returned `FIX-FIRST`. Cleanup still adopts the
  entire post-start inventory delta and matches forwarding ownership only by
  sandbox name, which can target an unrelated concurrent or replacement
  sandbox. Conflict recovery is polled through reconciling LibreSBX commands
  instead of proving invocation-free retry by the same live helper. The fresh
  forwarding child retains its key directory until outer temporary-root
  removal. The deterministic failure test does not inject `OSError` or prove
  owned-process cleanup continues.
- **Budget:** Attempt 2 of 3 is used. The final attempt is limited to exact
  fixture-incarnation ownership, invocation-free same-helper conflict
  recovery, complete fixture-owned forwarding-root removal, and `OSError`
  plus process-cleanup continuation evidence.

### Group 2 delivery attempt 3, 2026-08-24

- **Candidate:** `7409070b009b45af1223535628ef82884949c3f0`
  (`Tighten real port lifecycle ownership`).
- **Ownership:** Cleanup now derives sandbox ownership only from pre-exec
  logged create names plus exact managed identity and creation labels, then
  requires current inspect and forwarding status to match the complete owner
  tuple. Unlogged and replacement sandboxes remain untouched.
- **Recovery:** After releasing a retained conflict port, the test invokes no
  LibreSBX reconciliation command until raw HTTP has recovered and confirms
  the original helper remains live on the exact port.
- **Cleanup:** The complete fresh forwarding child root is removed while its
  supplied parent remains. Deterministic coverage accumulates timeout,
  nonzero, and `OSError` failures while continuing helper/process, second
  sandbox, and state-root cleanup.
- **Validation:** The default focused gate passed 61 tests with one expected
  opt-in skip and one environment-dependent packaging test deselected. A fresh
  installed wheel passed both enabled real tests in 279.95 seconds, left empty
  provider inventory, removed the fixture forwarding root, and left no
  test-root process.
- **Review:** Both final independent reviewers returned `SHIP` on the exact
  clean candidate. No CRITICAL or HIGH gap remains.
- **Budget:** Attempt 3 of 3 is used and accepted. Group 2 is ready for
  integration and integrated validation.

### Group 2 integrated validation, 2026-08-24

- **Integration:** Group 2 was merged as
  `83ce46b55bca6dcf8cf7bff934a4d04b19899e95`.
- **Focused gates:** The integrated delivery surface passed 62 tests with one
  expected default opt-in skip. The full forwarding and stop-lifecycle gate
  passed 126 tests, and ports-focused CLI, contract, and architecture coverage
  passed 23 tests.
- **Real gate:** The exact final installed wheel passed both enabled
  Microsandbox tests in 279.95 seconds with an explicit image and isolated
  roots. It left empty inventory, removed the fixture forwarding child, and
  left no test-root forwarding process.
- **Repository suite:** The full suite completed with 18 failures, 2,402
  passes, and 30 skips. Sixteen failures match the established unchanged-main
  baseline. The two additional concurrent cleanup assertions passed on
  immediate rerun in both integration and unchanged `main`, so they are
  recorded as timing-sensitive baseline noise rather than feature regressions.
- **Disposition:** Group 2 is ready to close after its clean lane is archived
  and removed. The wish then requires one aggregate final review before local
  integration into `main`.

### Aggregate final review, 2026-08-24

- **Verdict:** `SHIP` at
  `c8cbb73dbd1cd54d61a1a806ef1c8e5e818e8e45`; no CRITICAL or HIGH gap
  remains.
- **Contract:** The final gate accepted CLI grammar and selection, process-free
  stopped state, stopped mutation, managed exact-port restoration,
  same-helper conflict retry, helper and SSH ownership, removal ordering,
  no-mapping cost, packaging, documentation, and exact-incarnation real-test
  cleanup.
- **Independent checks:** 124 forwarding tests, 15 CLI and contract tests, 15
  backend lifecycle tests, 22 architecture tests, and 50 documentation and
  real-test collection checks passed with one expected opt-in skip. Diff check
  passed, and the recorded exact-wheel real flow remains two passes in 279.95
  seconds.
- **Disposition:** All wish tasks are done and their clean lanes are archived.
  The integration branch is approved for fast-forward into local `main`.
