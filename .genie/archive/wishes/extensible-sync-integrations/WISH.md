# Wish: Host-controlled synchronization hooks

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `extensible-sync-integrations` |
| **Date** | 2026-07-29 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `feature/extensible-sync-integrations` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/extensible-sync-integrations/DESIGN.md) |

## Summary

Replace `sbx git-sync` with one `sbx sync` command that preserves the existing
built-in Git behavior and then runs ordered trusted host hooks. Each hook gets
one temporary driver-generated `LIBRESBX_GUEST_EXEC` executable, so shell or
Python hooks can compose arbitrary full-duplex guest commands without knowing
Microsandbox invocation details.

This plan supersedes the staged-one-file plan recorded before commit
`8e754d2f`; its unmerged Git transport candidate remains historical evidence
and is not an implementation input.

## Problem

Trusted host tools cannot perform repeated full-duplex guest operations without embedding provider commands.

## Scope

### IN

- Replace `sbx git-sync [SELECTOR]` with `sbx sync [SELECTOR]`, preserving
  selector behavior and providing no alias or fallback.
- Preserve the current reason-specific outbound/inbound Git callback matrix,
  transport, ref semantics, diagnostics, and focused tests as opaque built-in
  behavior.
- Remove the superseded staged-file runner, `PreparedSyncSession`,
  `GitByteTransport`, three-field hook configuration, and their focused tests.
- Add ordered `sync-hook NAME ABSOLUTE_EXECUTABLE` and project-only
  `no-sync-hook NAME` configuration with provenance and fresh target-root
  loading.
- For managed isolated workspaces, materialize a private executable wrapper
  equivalent to `MSB exec --stream --quiet SANDBOX -- "$@"`.
- Invoke hooks after the existing Git work at explicit, post-run/post-exec,
  pre-stop, and pre-remove boundaries under the current admission, workload,
  preparation, restoration, and target-revalidation rules.
- Export the hook reason, name, canonical host project, guest root, private
  temporary directory, and wrapper path while inheriting trusted host state
  and overwriting reserved variables.
- Ship a small Python client over the same wrapper plus shell and full-duplex
  fixtures and a complete Genie database reconciliation example using
  `genie db sync`.
- Prove real Microsandbox full-duplex, exit-status, and cancellation semantics
  before treating that driver as hook-capable.

### OUT

- Refactoring or externalizing built-in Git transport or ref handling.
- Live-mounted, non-Git, or unmanaged hook eligibility.
- Sockets, brokers, RPC, inherited-descriptor protocols, context files,
  capability tokens, daemons, quarantine state, or background recovery.
- A pipeline DSL, plugin registry, installer, retries, filters, parallel
  hooks, or detached/background hook processes.
- LibreSBX-owned copy, database, merge, snapshot, rollback, or transaction
  semantics.
- A `git-sync` compatibility alias, a release/version bump, or a pull request.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Existing Git remains opaque and boundary-specific. | The feature needs composition around reliable Git behavior, not replacement plumbing. |
| 2 | One driver-generated executable is the shell and Python guest-access primitive. | Ordinary process stdio is already full duplex and needs no custom protocol. |
| 3 | The Microsandbox wrapper uses exact fixed `exec --stream --quiet SANDBOX -- "$@"` structure. | It preserves argv and uses the provider mode already used by Git streaming. |
| 4 | V1 supports only managed isolated workspaces. | Their durable identity, guest root, and lifecycle already exist. |
| 5 | Hook support requires synchronous, cancellation-proven driver execution. | Workload exclusion must not be released while a guest hook command may remain active. |
| 6 | Config, executable, private directory, and wrapper resolution must avoid active guest-writable exposures. | Trusted host execution artifacts cannot be guest-controlled. |
| 7 | Copying is hook convention and Python convenience, not a LibreSBX protocol. | `cat`, `tar`, exporters, and tool-specific safe replacement compose over the wrapper. |
| 8 | `sbx sync` replaces `sbx git-sync` with no alias. | The command now coordinates more than Git and the project is pre-1.0. |

## Simplicity Case

- **Simplest complete design:** Keep Git exactly where it is, then directly
  execute a trusted host hook with one temporary driver-generated guest-exec
  wrapper.
- **Added machinery:** Ordered hook configuration is needed for more than one
  host tool; a narrow driver materialization method hides provider argv; a
  thin Python client makes the identical wrapper readable from Python.
- **Deferred until measured:** Another driver binding or live-target
  reconstruction requires a real supported driver/target that cannot use this
  executable contract.
- **Complexity removed:** The superseded staging protocol and prepared session
  are deleted; no socket, RPC, workflow language, persistent state, recovery
  subsystem, or Git transport rewrite is introduced.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] `sbx sync [SELECTOR]` preserves existing explicit isolated-Git behavior,
  help and selector semantics; `sbx git-sync` is rejected with no alias.
- [x] Current Git source, transport/ref behavior, callback matrix, and focused
  tests remain unchanged apart from characterization or call-site composition.
- [x] The staged-file runner, staging models, staging configuration field, and
  their focused tests are removed.
- [x] Global/project hooks implement deterministic replace/append/suppress
  order, validation, and path/line provenance.
- [x] No configured hook creates no wrapper, temporary directory, hook process,
  or hook-specific provider call.
- [x] The generated wrapper is mode 0700, contains safely quoted fixed provider
  values and final `"$@"`, uses no `eval`, and preserves arbitrary argv.
- [x] Enabled real-Microsandbox tests prove exact provider argv, simultaneous
  stdin/stdout, stderr, exit status, and guest-command termination before
  supervisor cleanup or lock release after helper cancellation.
- [x] Drivers without that synchronous cancellation proof are hook-unsupported
  and receive no unsafe automatic timeout or quarantine subsystem.
- [x] The real-runtime proof captures and asserts canonical Microsandbox
  version output. Group 2 either confirms the existing admitted minimum or
  establishes the exact hook-specific minimum from the proven stable runtime,
  then enforces it through existing version-admission logic without new
  capability state.
- [x] Config, hook executable, private directory, wrapper, and resolved parent
  chains are rejected before hook start when direct, parent, or symlink
  resolution enters an active guest-writable host exposure.
- [x] Hooks receive the documented CWD, argv, inherited host environment with
  reserved values overwritten, and all required absolute path/reason values.
- [x] Shell and Python hooks use the same wrapper and observe the same proven
  status, cancellation, and diagnostic contract.
- [x] A shell fixture proves interactive full duplex and at least three
  alternating host/guest stages.
- [x] A complete Genie database synchronization example performs host/guest
  export, transfer, reconciliation with `genie db sync`, and guest apply
  through repeated helper invocations while keeping database validation,
  staging, snapshots, and reconciliation hook-owned.
- [x] Explicit, post-run/post-exec, pre-stop, and pre-remove paths preserve
  their current Git callbacks, then run hooks under one existing lifecycle
  envelope and admission/workload exclusion.
- [x] Git failure skips hooks; hook failure skips later hooks; post-start
  failure is partial/host-may-have-changed; restoration uncertainty prevents
  convergence and destructive mutation.
- [x] Live-mounted, non-Git, and unmanaged hook eligibility remains deferred.
- [x] Focused, full, architecture, docs, packaging, and enabled real-runtime
  tests pass; `[project].version` is unchanged.

## Execution Strategy

### Wave 1 (sequential feasibility gate)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — provider contract and enabled runtime proof (+2 stateful, +1 no deterministic default test) | engineer-standard / high | Characterize and prove the real Microsandbox wrapper contract before dependent implementation. |

### Wave 2 (after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — multi-module hook core (+1) and prior rework (+1), stateful process boundary (+1) | engineer-standard / high | Replace staged-file code with hook config, wrapper materialization, runner, outcomes, and Python client. |

### Wave 3 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 5 — lifecycle orchestration/state (+4) and prior sync rework (+1) | engineer-complex / high | Wire Git-then-hooks into every eligible boundary and cut the CLI to `sbx sync`. |

### Wave 4 (after Group 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — cross-surface fixtures/docs (+1), enabled runtime/packaging gates (+2) | engineer-standard / high | Publish authoring examples and complete focused/full/real-runtime QA. |

## Execution Groups

### Group 1: Microsandbox guest-exec feasibility proof

**Goal:** Establish that a standalone `msb exec --stream` helper satisfies the
full-duplex and synchronous termination contract required before hooks ship.

**Deliverables:**
1. Add an opt-in real-Microsandbox test that creates a disposable managed
   sandbox and invokes an exact wrapper-shaped command.
2. Prove arbitrary argv, simultaneous stdin/stdout, stderr, exact exit status,
   and cancellation-to-guest-termination before supervisor cleanup or
   workload/lifecycle lock release.
3. Capture and assert the canonical `msb --version` output and parsed version
   from the same enabled runtime. First test the existing admitted minimum; if
   it cannot satisfy the hook contract, record the proven stable runtime's
   exact version as the hook-specific minimum.
4. Record a clear unsupported result and stop dependent work if cancellation
   cannot be proven; do not add a broker, quarantine, or recovery state.

**Acceptance Criteria:**

- [x] The enabled test observes exact `exec --stream --quiet SANDBOX --` argv
  and bidirectional traffic without closing stdin prematurely.
- [x] After cancelling the helper, a second guest observation proves the
  command is no longer running before supervisor cleanup or workload/lifecycle
  lock release.
- [x] The ordinary suite may skip only when
  `LIBRESBX_REAL_MSB_SYNC_HOOKS=1` is absent. With opt-in enabled, missing,
  empty, or invalid `LIBRESBX_TEST_MSB`, `LIBRESBX_TEST_MSB_HOME`, or
  `LIBRESBX_TEST_MSB_IMAGE` fails the test rather than skipping; the executable
  path, state-home path, and image are validated before runtime setup.
- [x] A collected, non-skipped enabled test passes and records the three
  runtime inputs, canonical version output, parsed version, and whether that
  proves the existing minimum or establishes an exact hook-specific minimum.

**Validation:**

```bash
PYTHONPATH="$PWD/src" \
  pytest -q tests/test_real_microsandbox_sync_hooks.py -k provider_contract

export LIBRESBX_REAL_MSB_SYNC_HOOKS=1
: "${LIBRESBX_TEST_MSB:?set an absolute executable Microsandbox path}"
: "${LIBRESBX_TEST_MSB_HOME:?set an absolute usable Microsandbox state home}"
: "${LIBRESBX_TEST_MSB_IMAGE:?set a resolvable Microsandbox image}"
PYTHONPATH="$PWD/src" \
  pytest -q tests/test_real_microsandbox_sync_hooks.py -k provider_contract
```

**Hard gate:** Group 1 remains blocked and cannot satisfy Group 2's
`depends-on` edge unless the enabled invocation collects the provider contract
test, reports it passed with zero skips, and records the validated runtime
inputs plus canonical/parsed Microsandbox version evidence.

**depends-on:** none

---

### Group 2: Hook core and driver wrapper

**Goal:** Replace the staged-file prototype with the one-wrapper hook contract,
without changing built-in Git.

**Deliverables:**
1. Remove `PreparedSyncSession`, `GitByteTransport`, staged-file models,
   staging runner behavior, and their obsolete tests.
2. Implement two-field ordered hook configuration, suppression, provenance,
   fresh path validation, and immutable ordered outcomes.
3. Add the narrow driver wrapper materialization operation and Microsandbox
   mode-0700 safely quoted implementation.
   Enforce the Group 1 proven minimum (existing admitted minimum when proven,
   otherwise the recorded exact hook-specific minimum) through the existing
   Microsandbox version-admission logic.
4. Implement trusted host hook execution, reserved environment values,
   diagnostics, failure facts, exposure checks, cleanup, and no-hook fast path.
5. Ship a small Python client whose run/popen/copy conveniences invoke only
   `LIBRESBX_GUEST_EXEC`.

**Acceptance Criteria:**

- [x] No staged-file or prepared-session interface remains reachable.
- [x] Config merge order, errors, provenance, environment, wrapper quoting,
  exposure rejection, cleanup, and outcomes have focused tests.
- [x] The wrapper and Python client expose no Microsandbox-specific detail to
  hook configuration or hook code.
- [x] Existing Microsandbox version admission rejects hook use below the
  Group 1 proven minimum and admits the recorded proven version; no capability
  database, feature state, or parallel admission path is added.
- [x] Existing Git transport/ref source and focused tests have no semantic
  change.

**Validation:**

```bash
PYTHONPATH="$PWD/src" \
  pytest -q tests/unit/test_config.py tests/unit/test_synchronization.py \
  tests/unit/test_microsandbox_backend.py tests/test_architecture.py
python -m compileall -q src tests
git diff --check
```

**depends-on:** Group 1

---

### Group 3: Coordinator, lifecycle, and CLI cutover

**Goal:** Run hooks after each boundary's existing Git work under its current
durability and exclusion guarantees, exposed as `sbx sync`.

**Deliverables:**
1. Add one coordinator that composes existing boundary-specific Git callbacks
   with ordered hooks for eligible managed isolated targets.
2. Wire explicit, post-run/post-exec, pre-stop, and pre-remove paths without
   changing callback order, lock order, target revalidation, or restoration.
3. Replace parser/help/routing for `git-sync` with `sync` and no alias.
4. Add concurrency, skip, failure-precedence, no-hook, and lifecycle
   characterization tests.

**Acceptance Criteria:**

- [x] Existing explicit Git object/ref exchange and each automatic/destructive
  callback matrix remain characterized and passing.
- [x] Hooks start only after the applicable Git work succeeds and stop
  sequentially on first failure.
- [x] Admission/workload locks remain held through helper termination, hook
  exit, restoration, and destructive mutation decisions.
- [x] `sync --help` and `help sync` work; `git-sync` is rejected.

**Validation:**

```bash
PYTHONPATH="$PWD/src" \
  pytest -q tests/test_cli.py tests/test_cli_contract.py \
  tests/unit/test_microsandbox_backend.py tests/contract/test_git_return_transport.py
python -m compileall -q src tests
git diff --check
```

**depends-on:** Group 2

---

### Group 4: Hook fixtures, documentation, and release proof

**Goal:** Make shell and Python hook authoring concrete and verify the complete
surface without expanding the protocol.

**Deliverables:**
1. Add standalone shell and Python examples over `LIBRESBX_GUEST_EXEC`.
2. Add a complete Genie database synchronization example that uses repeated
   guest-helper invocations and `genie db sync` for host/guest export,
   reconciliation, and apply without adding database semantics to LibreSBX.
3. Update README, man page, CLI help, packaging smoke tests, and contributor
   guidance for configuration, environment, lifecycle, copying conventions,
   failure semantics, and v1 eligibility.
4. Run focused and full validation, then repeat a fail-closed enabled
   end-to-end real-Microsandbox proof through the production-generated wrapper
   and a configured production hook, including cancellation-to-guest
   termination.

**Acceptance Criteria:**

- [x] Fixtures demonstrate interactive full duplex, three alternating stages,
  repeated helper invocation, Python copy conveniences, and complete
  hook-owned Genie database reconciliation.
- [x] Docs explain that the hook and wrapper are trusted, guest data is
  untrusted, copy/atomicity/retries are hook-owned, and background work is
  unsupported.
- [x] Package smoke tests exercise `sbx sync` and reject `sbx git-sync`.
- [x] With `LIBRESBX_REAL_MSB_SYNC_HOOKS=1`, the collected end-to-end test uses
  production wrapper generation and configured-hook routing, asserts the Group
  1 canonical/proven Microsandbox version, and establishes guest-command
  termination before supervisor cleanup or lock release after cancellation.
  Missing, empty, or invalid required runtime variables fail rather than skip.
- [x] No project-version bump, broker, socket, capability registry, or database
  semantics are added.

**Validation:**

```bash
PYTHONPATH="$PWD/src" \
  pytest -q tests/test_docs.py tests/test_packaging.py \
  tests/test_real_microsandbox_sync_hooks.py
PYTHONPATH="$PWD/src" pytest -q
python -m compileall -q src tests
git diff --check

export LIBRESBX_REAL_MSB_SYNC_HOOKS=1
: "${LIBRESBX_TEST_MSB:?set an absolute executable Microsandbox path}"
: "${LIBRESBX_TEST_MSB_HOME:?set an absolute usable Microsandbox state home}"
: "${LIBRESBX_TEST_MSB_IMAGE:?set a resolvable Microsandbox image}"
PYTHONPATH="$PWD/src" \
  pytest -q tests/test_real_microsandbox_sync_hooks.py \
  -k production_hook_end_to_end
```

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] The Genie database synchronization example performs repeated guest/host
  export, transfer, reconciliation, and apply operations through the generated
  wrapper on a real managed isolated sandbox.
- [x] A configured Python hook performs equivalent checked execution and copy
  operations through the same wrapper.
- [x] Existing isolated Git explicit and automatic synchronization outcomes
  remain byte/ref compatible with main.
- [x] The enabled production-hook real-runtime test is collected, non-skipped,
  records the validated runtime inputs/canonical version, and proves guest
  termination before supervisor cleanup or lock release.
- [x] Hook failure and restoration uncertainty never report convergence or
  allow a blocked destructive mutation.
- [x] No-hook operation performs no new provider or host process work.
- [x] Live-mounted, non-Git, and unmanaged targets do not gain hook behavior.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Real Microsandbox cancellation may not terminate the remote command synchronously. | High | Group 1 is a hard gate; leave hooks unsupported and return to design if the enabled proof fails. |
| An opt-in real-runtime job skips because its inputs are absent or invalid. | High | Permit skips only without opt-in; preflight all three variables and require collected, zero-skip enabled passes in Groups 1 and 4. |
| The proven hook contract needs a newer Microsandbox than current admission allows. | High | Record the canonical proven version and enforce the existing minimum if proven, otherwise the exact hook-specific minimum through current version admission. |
| A trusted hook backgrounds work. | High | Document as unsupported and keep the owned process contract synchronous. |
| Guest-writable exposure reaches a trusted launch artifact. | High | Resolve and reject config, executable, temp, wrapper, parent, and symlink intersections before hook start. |
| A hook partially mutates host or guest state before failure. | High | Report partial/host-may-have-changed and leave idempotency/snapshot semantics to the hook. |
| CLI/lifecycle composition accidentally changes Git behavior. | High | Preserve source and add boundary-specific characterization before wiring hooks. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a
timestamped block here after plan, execution, and integration reviews._

The staged-one-file plan and its execution reviews are preserved in Git history
through commit `0a2ad8d7`; they are superseded by reviewed design `7dadb868`.

### Replacement plan review — 2026-07-29T03:11:51Z

- **Context:** plan review
- **Target:** `f779d1030504d8dcdbb58fb4c802f5fcc98321e5`
- **Design digest:** `7fac60d1bb99e7541307f3ac13dbbb5a4ff937294888cfa02a86c56f80478c0c`
- **Formal reviewer:** `staged_sync_design_review`
- **Formal verdict:** **SHIP**
- **Questioner lens:** `staged_sync_arch_review`
- **Advisory verdict:** **SHIP**
- **Validations:** exact commit/tree inspection, stamped-design verification,
  `git diff --check HEAD^..HEAD`, current provider-version admission tracing,
  and validation-command review all passed.
- **Gaps:** none.
- **Execution condition:** Group 1 must produce a collected, zero-skip,
  fail-closed enabled real-Microsandbox proof before Group 2 may start.

### Group 1 execution blocked — 2026-07-29

- **Task:** `t_ms5i13nl91f66f25` (`wrapper-proof`)
- **Lane candidate:** `6b1c528103963a031b90f1b4a5d6fb00b9d2001d`
  (`test: prove Microsandbox sync hook provider contract`)
- **Ordinary proof command:** `.venv/bin/python -m pytest -q
  tests/test_real_microsandbox_sync_hooks.py -k provider_contract`
- **Ordinary outcome:** exit 0, one explicit opt-in skip.
- **Enabled proof command:** the same command with
  `LIBRESBX_REAL_MSB_SYNC_HOOKS=1`.
- **Enabled outcome:** exit 1, zero skips; fail-closed rejection because
  `LIBRESBX_TEST_MSB` is unset. `LIBRESBX_TEST_MSB_HOME` and
  `LIBRESBX_TEST_MSB_IMAGE` are also unavailable and no `msb` executable is
  discoverable.
- **Cause:** `env-tool-failure` — the explicit real Microsandbox executable,
  state directory, and image inputs required by the approved gate are absent.
- **Corrective route:** provide or explicitly provision those three runtime
  inputs, rerun the enabled proof, and keep Group 1/task/lane in progress until
  a collected zero-skip pass is independently reviewed. Group 2 remains
  unstarted.

### Group 1 runtime proof and execution review — 2026-07-29

- **Commit:** `6de689a5df4752931bc6c840810f6817014ae1b0`
  (`test: record Microsandbox sync helper runtime proof`)
- **Ordinary proof:** one explicit opt-in skip, exit zero.
- **Enabled 0.6.7 proof:** one collected pass, zero skips, with canonical
  `msb 0.6.7` output and exact executable, state-home, and image evidence.
- **Enabled 0.6.6 proof:** one collected pass in a fresh isolated state home,
  zero skips, with canonical `msb 0.6.6` output. The complete full-duplex,
  stderr, exit-status, and cancellation-to-guest-termination contract passed.
- **Minimum decision:** the generic admitted minimum remains 0.5.3, whose
  checksum-verified official executable has no `exec --stream` option.
  Microsandbox 0.6.6 is therefore the proven hook-specific minimum; the
  independent 0.6.7 pass does not raise that floor.
- **Fail-closed inputs:** missing executable, state home, image, and invalid
  executable cases failed rather than skipped when opt-in was enabled.
- **Cleanup:** disposable state and exact-name sandbox inventories were clean
  after the proof.
- **Execution review:** **SHIP**, with no severity-tagged gaps. Focused
  ordinary/invalid-input checks, exact diff inspection, AST parsing, and
  `git diff --check` passed.

### Group 1 quality fix loops and final review — 2026-07-29

- **Quality review:** **FIX-FIRST** after the initial execution SHIP. The hard
  gate could falsely accept reordered guest argv or the wrong observed PID,
  and exceptional cleanup could skip exact sandbox removal.
- **Fix loop 1:** `a4c772acc2e4d68b3938a6313ef5bfb00df3f99a`
  (`test: tighten sync hook runtime proof`) added byte-exact ordered argv and
  PID assertions, non-raising cleanup diagnostics, nested exact removal, and
  deterministic regressions.
- **Re-review:** **FIX-FIRST** because guest stdout and stderr were still
  retained without a host-memory bound.
- **Fix loop 2:** `18bd960042139b07e66f47591d032b0abaaa6006`
  (`test: bound sync hook runtime output`) added concurrent bounded draining,
  stream-specific limits, bounded termination/reaping, and stdout/stderr
  overflow cleanup regressions.
- **Strict runtime proof after both fixes:** 0.6.6 passed six tests with zero
  skips in a fresh state home; 0.6.7 passed the same six tests with zero skips.
  Exact sandbox inventories were empty and temporary state was absent after
  cleanup.
- **Final execution and quality review:** **SHIP**. All HIGH and MEDIUM gaps
  were closed. One non-blocking portability observation remains: one Linux
  regression fixture uses `/usr/bin/python3` instead of `sys.executable`.

### Group 2 execution and quality review — 2026-07-29

- **Candidate:** `d3d407fe0a0b0016884041baf707eb883a8b2d04`
  (`feat: add trusted synchronization hook core`)
- **Initial review:** **FIX-FIRST**. Suppression provenance could bypass
  exposure validation; lexical paths could symlink outward from an exposure;
  Python callers could bypass `LIBRESBX_GUEST_EXEC`; expected materialization
  failures escaped immutable outcomes; and string argv was split into
  characters.
- **Fix loop 1:** `886d206102396459c13098d7d669b6461c4e90d7`
  (`fix: harden synchronization hook boundaries`) preserved and validated
  suppression provenance before the no-hook fast path, rejected lexical and
  resolved exposure-chain intersections, rejected Python shell/executable
  bypasses and string/bytes argv, and retained materialization and cleanup
  failures in immutable outcomes.
- **Final execution and quality review:** **SHIP**, with no remaining gaps.
- **Validation:** 388 focused configuration/runner/wrapper/client/architecture
  tests and 162 Git transport/model regressions passed. Compileall and
  `git diff --check` passed. Git, CLI, lifecycle, documentation, packaging,
  and version surfaces were unchanged.

### Group 3 execution and quality review — 2026-07-29

- **Candidate:** `4136dbc28b74b7efeb0f5a2188ead2c692c67235`
  (`feat(sync): wire hooks into lifecycle boundaries`)
- **Initial review:** **FIX-FIRST** because successful removal could win the
  post-workload lease gap while a delayed post-run/post-exec path still
  attempted synchronization, and one explicit-busy test used non-interacting
  fake locks.
- **Fix loop 1:** `3dd4324f1907acc7a3604e46d8273dc2af172232`
  (`fix(sync): revalidate delayed post-workload targets`) added revalidation
  and corrected the explicit-busy test, but its removal race used a fake state
  loader that did not match production generation deletion.
- **Re-review:** **FIX-FIRST** because production missing-generation failure
  still occurred before provider disappearance was checked.
- **Fix loop 2:** `e8864dc06e9c71cd843bdbf462db7b45d74aef81`
  (`fix(sync): distinguish removed generations during revalidation`) added a
  narrow typed missing-generation condition, required exact provider
  disappearance under admission/exclusive locks, propagated mismatches,
  corruption, target-present, inspection/list, and unrelated failures, and
  replaced fake races with real generation cleanup and interacting locks.
- **Final execution and quality review:** **SHIP**, with no remaining gaps.
- **Validation:** 659 Group 3 tests, 408 Group 2 tests, 207
  compatibility/architecture tests, and 135 Git-state tests passed. Compileall
  and `git diff --check` passed.

### Group 4 execution and quality review — 2026-07-29

- **Candidate:** `c16b9ab3e33a6b2e75c76a711dd8b9c8eeb4d24e`
  (`docs(sync): add hook authoring and production proof`)
- **Initial review:** **FIX-FIRST** because the production proof cancelled
  inside the hook rather than through LibreSBX supervision, and the supervisor
  could reap the hook leader before a provider helper completed its synchronous
  guest-termination handshake.
- **Fix loop 1:** `2c2dff4de5fda99ea463095462dc80429eab25ec`
  (`fix(sync): await hook process group cancellation`) retained the process
  group leader as the PGID anchor, waited for live descendants through bounded
  TERM/KILL cleanup, and changed the production proof to supervisor-driven
  cancellation.
- **Re-review:** **FIX-FIRST** because SIGKILL escalation still lacked an
  enabled proof that the guest command had terminated.
- **Fix loop 2:** `8c31827299c214385b93568fef4a7ec88d2b083b`
  (`fix(sync): admit proven hard-kill cancellation`) proved active guest PID
  termination through fresh provider observation after helper SIGKILL on
  Microsandbox 0.6.6 and 0.6.7, gated production hard-kill escalation on that
  explicit driver property, rejected unproven drivers before resource
  creation, and added forced grace/KILL/cleanup-uncertainty coverage.
- **Final execution and quality review:** **SHIP**, with no remaining gaps.
- **Validation:** the enabled production configured-hook proof passed with zero
  skips; the full suite passed 1,524 tests with 18 expected skips. Compileall,
  `git diff --check`, exact sandbox removal, wrapper/temp cleanup, and process
  cleanup passed.

### Aggregate fix loop 2 implementation evidence — 2026-07-29

- **Implementation commit:** `1e0f56302fb2fd9eb36cc4bfaa8d946739a017c7`
  (`fix(sync): unify lifecycle failure reporting`).
- **Failure classification:** structured lifecycle fact propagation/rendering
  gap. Post-run, post-exec, and combined autostop paths collapsed hook and
  restoration facts to generic messages, while destructive rendering omitted
  successful-hook `host_may_have_changed` when later restoration failed.
- **Correction:** one boundary-aware structured synchronization lifecycle
  failure and renderer now spans explicit, post-run, post-exec, pre-stop,
  pre-remove, and combined autostop paths. Workload and provider failure
  precedence remains unchanged. Focused regressions cover every named boundary,
  successful-hook plus restoration failure, failed-hook plus restoration
  failure, and workload-failure precedence.
- **Focused lifecycle/hook proof on the implementation tree:**
  `PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
  tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py
  tests/unit/test_synchronization.py` passed 580 tests with zero skips.
- **Full proof on the implementation tree:** `PYTHONPATH="$PWD/src"
  .venv/bin/python -m pytest -q` passed 1,533 tests with 18 expected skips.
- **Enabled Microsandbox 0.6.7 proof on the implementation tree:** the complete
  `tests/test_real_microsandbox_sync_hooks.py` module passed 11 tests with zero
  skips using `/home/z/.local/bin/msb`, `/home/z/.microsandbox`, and
  `docker/sandbox-templates:codex`; canonical output was `msb 0.6.7`.
- **Enabled Microsandbox 0.6.6 proof on the implementation tree:** the complete
  module passed 11 tests with zero skips using
  `/home/z/.local/opt/microsandbox/v0.6.6/bin/msb`, a fresh isolated
  `/tmp/libresbx-msb-066-proof-BO38yU` state home, and
  `docker/sandbox-templates:codex`; canonical output was `msb 0.6.6`, the final
  isolated sandbox inventory was `[]`, and the temporary state home was moved
  to trash after proof.
- **Static gates:** `python -m compileall -q src tests` and `git diff --check`
  passed. The test-only Microsandbox materialization pass-through and the
  always-true bounded-run hard-kill Boolean were removed.
- **Lifecycle:** wish status remains **IN_PROGRESS** pending independent final
  review and merge.

### Aggregate final review and integration — 2026-07-29

- **Final implementation:** `71e8742d589d0637ffb8c6407b7d1ebfa4f939c0`
  (`fix(sync): preserve restored runtime state`).
- **Independent execution and architecture reviews:** **SHIP**, with no
  remaining severity-tagged gaps.
- **Validation:** the full suite passed 1,534 tests with 18 expected skips;
  the affected lifecycle and CLI suite passed 552 tests; compileall and
  `git diff --check` passed. The provider interaction remained the exact
  implementation proven above on canonical Microsandbox 0.6.6 and 0.6.7.
- **Integration:** local `main` was fast-forwarded through the reviewed
  implementation after required QA. The wish is **SHIPPED**.

---

## Files to Create/Modify

```text
.genie/wishes/extensible-sync-integrations/WISH.md
src/libresbx/config.py
src/libresbx/models.py
src/libresbx/synchronization.py
src/libresbx/sync_client.py
src/libresbx/microsandbox_backend.py
src/libresbx/cli.py
src/libresbx/sbx_compat.py
tests/unit/test_config.py
tests/unit/test_synchronization.py
tests/unit/test_microsandbox_backend.py
tests/contract/test_git_return_transport.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_architecture.py
tests/test_docs.py
tests/test_packaging.py
tests/test_real_microsandbox_sync_hooks.py
README.md
sbx.1
```
