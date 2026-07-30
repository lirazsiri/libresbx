# Wish: Provider-neutral built-in Git synchronization

| Field | Value |
|-------|-------|
| **Status** | APPROVED |
| **Slug** | `provider-neutral-git-sync` |
| **Date** | 2026-07-30 |
| **Author** | User |
| **Appetite** | large |
| **Branch** | `wish/provider-neutral-git-sync` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Remove Microsandbox knowledge from LibreSBX's built-in Git synchronization
implementation while preserving its existing streaming protocol, ref behavior,
resource bounds, lifecycle ordering, and diagnostics. The Microsandbox backend
will provide the same provider-neutral guest-execution capability already
proven by generalized synchronization hooks, so a future cloud driver can
support built-in Git without changing Git policy or introducing another relay.

## Problem

Built-in Git synchronization embeds Microsandbox executable paths, environment,
target identity, and `msb exec` arguments inside `git_return.py`, so adding a
second sandbox driver requires changing trusted Git policy code even though the
driver-independent full-duplex guest-exec contract already exists.

## Direct-wish rationale

The reviewed and shipped
[extensible synchronization design](../../brainstorms/extensible-sync-integrations/DESIGN.md)
already proves the standalone executable contract, its full-duplex behavior,
and the Microsandbox adapter. This wish intentionally supersedes only that
design's decision to leave built-in Git transport opaque: Git/ref algorithms
and hook semantics remain unchanged, while built-in Git transport and the
currently MSB-shaped probes consume the proven capability. This bounded delta
is concrete enough for a direct wish and does not require another brainstorm.

## Scope

### IN

- Introduce one provider-neutral guest-execution binding that can materialize
  a short-lived absolute executable for a validated target over ordinary
  full-duplex process stdio.
- Replace `GuestGitTransport` fields and proxy arguments that name
  Microsandbox, `msb`, `MSB_HOME`, and a sandbox with a provider-neutral
  executable endpoint plus the managed guest repository path.
- Route outbound `git-upload-pack`, guest cleanliness checks, and guest
  inventory probes through the provider-neutral endpoint.
- Keep `GuestSyncOperations` as the provider-neutral inbound bundle-copy,
  execute, and cleanup boundary so drivers may retain optimized upload paths.
- Move all Microsandbox argv, environment, version admission, target identity,
  and helper materialization into `microsandbox_backend.py`.
- Preserve the existing built-in Git callback matrix, lifecycle locks,
  preparation/restoration behavior, failure facts, ref namespaces, object
  validation, resource limits, and terminal messages.
- Keep the general Microsandbox minimum at 0.5.3, add a truthful built-in
  Git-specific minimum of 0.6.6, and retain the separately evaluated 0.6.6
  cancellation proof gate for external hooks.
- Add fake-driver contract coverage, exact Microsandbox runtime proof, and a
  paired benchmark showing no meaningful startup or streaming-throughput
  regression against direct Microsandbox execution.
- Update architecture and contributor documentation to describe the ownership
  boundary and the opt-in performance/runtime proof.

### OUT

- Implementing or selecting a cloud sandbox driver.
- Turning built-in Git synchronization into a configurable hook or changing
  Git/hook ordering.
- Changing Git fetch, bundle, ref mapping, pruning, object validation,
  diagnostics, retry, or cleanup semantics.
- Replacing optimized provider copy operations with a mandatory `cat`, `tar`,
  or LibreSBX-owned file-transfer protocol.
- Adding a driver registry, plugin loader, daemon, socket broker, RPC protocol,
  cache, persistent helper, retry engine, or background synchronization.
- Broad lifecycle redesign, live-mounted/non-Git synchronization, a release
  version bump, or a compatibility path for old internal Python types.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Git remains an opaque built-in synchronization step. | Provider neutrality concerns guest process execution, not Git policy or public hook semantics. |
| 2 | Generalize the existing materialized guest-exec capability rather than introduce a prepared-session API. | A standalone executable crosses the `git remote-ext` subprocess boundary without callbacks, brokers, or provider leakage. |
| 3 | The provider helper contract is ordinary full-duplex stdin/stdout/stderr plus exact exit status. | The current Git smart protocol and hook architecture already use and prove this operating-system primitive. |
| 4 | The bounded Python `remote-ext` proxy remains in the Git module but receives only a helper path and guest root. | It owns Git service validation and resource accounting; the backend owns how a guest command is reached. |
| 5 | Existing `GuestSyncOperations` remains the inbound boundary. | Drivers can keep efficient native copy/upload operations instead of being forced through a generic byte-copy convention. |
| 6 | General, Git, and hook admission are distinct decisions over one low-level capability. | The user approved a Git-specific 0.6.6 floor; general operations remain at 0.5.3, while hook admission separately requires proven synchronous cancellation at 0.6.6. |
| 7 | The Microsandbox helper must `exec` the provider client rather than relay bytes itself. | This adds no steady-state data copy and confines any overhead to bounded process startup. |
| 8 | Performance is accepted by paired end-to-end measurement of the pinned shipped path and candidate path on the same host/runtime/image with counterbalanced order. | The user approved median throughput of at least 95% and startup overhead no greater than the larger of 10% or 15ms; structural reasoning alone cannot establish that claim. |

## Control Flow and Ownership

The model layer exposes one deep binding:

```text
GuestExecDriverBinding.materialize(private_directory) -> absolute executable
```

The returned helper embeds every provider-required trusted value, including
Microsandbox executable, target name, `HOME`, and `MSB_HOME`. Its consumer sees
only the validated executable path and managed guest root. `git_return.py`
supplies its own fixed sanitized Git environment; an arbitrary driver
environment mapping is not part of the endpoint.

Built-in Git and external hooks use separate short-lived helper instances.
They do not share temporary directories or cleanup facts:

1. For explicit and automatic/destructive lifecycle Git, the backend refreshes
   and validates the target, inspects writable exposures, then enters a generic
   materialization context before the existing Git callbacks.
2. The context creates and validates a mode-0700 private directory, asks the
   backend binding to materialize the helper, yields the endpoint through the
   lifecycle callback, and removes the helper/directory before restoration and
   before admission/workload/generation locks are released.
3. Git helper creation, execution, and cleanup failure facts are mapped into
   the existing Git/lifecycle outcome categories; no new persistent lifecycle
   state is introduced.
4. `run_sync_hooks` retains its current independent hook-only helper lifecycle.
   A Git helper may exist with no configured hooks, but no hook-specific
   helper, directory, process, or version probe exists when effective hooks are
   empty.

Inventory remains intentionally different. `sbx list` never starts, stops, or
locks a target for display evidence. For an already-running isolated target,
full inspect supplies current labels and writable exposures; an inventory-only
context may materialize a helper, run the bounded cleanliness/ref probes, and
clean locally. Target races, invalid exposures, materialization failure,
execution failure, cleanup uncertainty, or rejection by the Git-specific
version gate produce `DirtyState.UNKNOWN`; `sbx list` itself still succeeds
with general Microsandbox 0.5.3 admission.

General Microsandbox discovery performs its existing 0.5.3 admission once.
Entering a built-in Git path runs a Git-specific canonical 0.6.6 capability
gate before helper materialization. Effective nonempty hooks independently run
the existing 0.6.6 synchronous-cancellation gate. Materialization itself does
not probe versions, and tests assert probe counts and each decision boundary.

## Performance Protocol

The permanent performance machinery is one opt-in, stdlib-only harness in the
existing real Microsandbox Git-return test module. It creates no checked-in
machine baseline. Each final proof compares the pinned shipped implementation
at `80f6a9e0117d028f8a171c9ce6b78ba998f50048` with the exact candidate SHA in
one alternating session using distinct but equivalent host repositories and
targets.

Timing begins immediately before the candidate's helper-directory
materialization and at the equivalent point in the shipped control. It ends
after fetch, ref/pruning/state work, helper cleanup, and command return. Sandbox
boot, image acquisition, and fixture construction are excluded; the sandboxes
are already running and prepared.

Two scenarios are measured:

1. **Startup/no-change:** the host already contains every advertised ref and
   object, so the full operation transfers no new pack.
2. **Streaming:** the guest advertises one additional commit containing a fixed
   32 MiB deterministic high-entropy blob. Each arm receives a fresh seed-only
   host repository; the harness verifies blob size/OID, destination ref, and
   payload-object absence before timing. Effective throughput is
   `33,554,432 / full-operation elapsed`.

After two unmeasured warm-up pairs, the harness records at least 15 measured
pairs per scenario in counterbalanced `AB, BA, AB, BA...` order without
discarding outliers. It records `monotonic_ns` values, order, load average,
direct/candidate elapsed values, paired ratios/deltas, median, MAD, and p10/p90.
It fails as inconclusive when direct-arm MAD exceeds the larger of 5% of its
median or 5ms, or when cleanup/retry/error activity occurs.

For each streaming pair, `direct_elapsed / candidate_elapsed` is computed and
its median must be at least 0.95. For startup, each pair computes
`candidate_elapsed - direct_elapsed - max(0.10 * direct_elapsed, 0.015)` and
the median must be at most zero. The complete proof runs against exact
Microsandbox 0.6.6 and the current canonical supported version, presently
0.6.7, using separate resolved binaries/state homes and a pinned image digest.
When `LIBRESBX_REAL_GIT_PERF=1`, missing/wrong/symlinked inputs, wrong version or
image, insufficient samples, any skip, or nonempty final inventory is failure.

## Simplicity Case

- **Simplest complete design:** Rename/generalize the current hook-only driver
  binding into one guest-exec materializer, add one short-lived generic
  materialization context, make `git_return.py` consume only its executable
  endpoint, and leave every Git algorithm and inbound operation in place.
- **Added machinery:** One provider-neutral endpoint model and one opt-in paired
  benchmark are required respectively by the concrete cloud-driver boundary
  and the explicit performance criterion. No additional runtime service or
  persistent format is introduced.
- **Deferred until measured:** A richer driver session, direct in-process
  callback transport, reusable helper cache, or cloud-specific bulk-transfer
  capability is deferred until an implemented driver cannot supply the
  standalone helper or paired measurements show a material bottleneck.
- **Complexity removed:** `git_return.py` no longer validates or constructs
  Microsandbox paths, arguments, state-home environment, or sandbox identity.
  No legacy type alias, dual production transport, driver registry, broker,
  protocol framing, or compatibility fallback remains.

## Dependencies

**depends-on:** extensible-sync-integrations
**blocks:** none

## Success Criteria

- [ ] `git_return.py` contains no Microsandbox-specific transport type field,
  proxy argument, environment key, or provider command construction; unrelated
  existing workspace-policy prose and stable diagnostics remain unchanged.
- [ ] The `remote-ext` proxy accepts a validated absolute guest-exec endpoint,
  admits only `git-upload-pack`, and preserves simultaneous protocol
  stdin/stdout, bounded stderr, wall/idle/resource limits, process-group
  cleanup, and exact exit behavior.
- [ ] Outbound synchronization, cleanliness checks, and isolated
  branch/worktree inventory use the provider-neutral endpoint; already-generic
  creation validation is not refactored.
- [ ] Inbound host-head synchronization continues to use
  `GuestSyncOperations`, including provider-native bundle copy and best-effort
  guest cleanup.
- [ ] Microsandbox-specific helper construction, target naming, `MSB_HOME`,
  and version checks exist only in the Microsandbox adapter/composition layer.
- [ ] General operations remain admitted at Microsandbox 0.5.3; built-in Git
  fails early and clearly below its user-approved 0.6.6 minimum; configured
  hooks independently require their cancellation-proven 0.6.6 minimum.
- [ ] Existing explicit, post-run/post-exec, pre-stop, and pre-remove Git
  callback ordering and lifecycle restoration facts remain unchanged.
- [ ] Existing raw-byte ref names, remote namespace allocation, atomic fetch,
  pruning, object verification, cleanup facts, and safe diagnostic categories
  pass unchanged characterization tests.
- [ ] A fake driver executable proves the Git module can synchronize without
  an installed or named Microsandbox executable and without provider-specific
  environment.
- [ ] The Microsandbox helper is mode 0700, outside guest-writable host
  exposures, safely preserves argv, embeds only trusted provider state, and
  is removed after every success and failure path.
- [ ] Lifecycle Git helpers are created after target/exposure validation and
  removed before restoration/lock release; hook helpers remain independent.
- [ ] Inventory probes operate only on already-running isolated targets, never
  acquire lifecycle locks or start/stop a target, and convert every race or
  helper/cleanup uncertainty, including Git-specific version rejection on
  Microsandbox 0.5.3, to `DirtyState.UNKNOWN` while `sbx list` succeeds.
- [ ] Enabled real-Microsandbox tests prove explicit and automatic Git
  synchronization, exact helper/provider argv, streaming, failure propagation,
  cancellation/cleanup, and zero leaked helper processes or temporary paths.
- [ ] The exact fail-closed paired protocol above passes on Microsandbox 0.6.6
  and 0.6.7, and the helper is structurally verified to `exec` rather than
  relay.
- [ ] The full repository suite, compileall, architecture checks, documentation
  checks, `git diff --check`, and an explicit unchanged-version diff pass.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 1 — opt-in performance proof has no deterministic default runtime (+1) | engineer-trivial / low | Freeze behavior and build the paired end-to-end benchmark harness before changing production transport. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — shared streaming transport is stateful (+2) and has prior sync rework (+1) | engineer-standard / high | Add and prove the generic transport seam while the shipped production path remains intact. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 5 — lifecycle/composition orchestration (+2), stateful cleanup (+2), prior sync rework (+1) | engineer-complex / high | Atomically cut production lifecycle and inventory callers over, then remove the old transport. |

### Wave 4 (after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — real-runtime measurement lacks a deterministic default (+1) and performance acceptance is environment-sensitive (+2) | engineer-standard / high | Prove behavior and performance on real Microsandbox, update docs, and run aggregate gates. |

An independent final gate reviews the completed aggregate because the change
crosses a streaming hot path, provider boundary, lifecycle composition, and
security-sensitive helper cleanup.

## Execution Groups

### Group 1: Transport characterization and benchmark harness

**Goal:** Freeze current Git/MSB behavior and prove the paired end-to-end
measurement can disprove a costly abstraction before production code changes.

**Deliverables:**
1. Extend unit and contract characterization for exact proxy argv, environment,
   service admission, byte streaming, limits, cancellation, cleanup, probes,
   inbound operations, and boundary-specific callback ordering.
2. Add the opt-in stdlib-only harness defined by `Performance Protocol`,
   including pinned base/candidate trees, equivalent repositories, both
   scenarios, counterbalanced order, raw samples, noise checks, and cleanup.
3. Run feasibility on exact Microsandbox 0.6.6 using the shipped direct path
   and a test-only mode-0700 `exec` helper; Group 4 reruns the direct control in
   the same session as the final production candidate and never compares
   against a historical number.

**Acceptance Criteria:**
- [ ] Characterization fails on any changed Git/ref/lifecycle contract named in
  the wish.
- [ ] The harness implements every timing boundary, payload check, two-warm-up
  plus 15-pair sample rule, order, statistic, threshold, noise rule, fail-closed
  input, and cleanup requirement in `Performance Protocol`.
- [ ] The 0.6.6 feasibility run demonstrates that a standalone `exec` helper
  can meet the declared envelope before it becomes production input.

**Validation:**
```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/test_cli_contract.py -k 'git or sync or transport'
: "${LIBRESBX_TEST_MSB:?set the resolved Microsandbox 0.6.6 executable}"
: "${LIBRESBX_TEST_MSB_HOME:?set a resolved isolated 0.6.6 state home}"
: "${LIBRESBX_TEST_MSB_IMAGE:?set the pinned image@sha256 digest}"
LIBRESBX_REAL_GIT_PERF=1 \
LIBRESBX_TEST_MSB_EXPECTED_VERSION=0.6.6 \
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q -s \
  tests/test_real_microsandbox_git_return.py \
  -k 'guest_exec_performance_baseline'
```

The focused tests cover the contracts being frozen; the enabled runtime command
is necessary because process startup and streaming throughput cannot be proven
by mocks.

**depends-on:** none

### Group 2: Additive provider-neutral Git transport core

**Goal:** Add and prove the provider-neutral transport seam without switching
production composition or breaking the shipped MSB path.

**Deliverables:**
1. Add the generic binding/materialization context and endpoint model containing
   exactly a validated helper executable and guest root.
2. Add a provider-neutral proxy entry and probe functions that invoke
   `git-upload-pack`/Git through the endpoint without a shell and preserve every
   bound characterized by Group 1.
3. Retain the shipped MSB-shaped production construction unchanged for this
   intermediate commit; the generic path is exercised only through fake-driver
   contract tests until Group 3 atomically cuts over all callers.
4. Update unit, contract, architecture, CLI, and lifecycle tests, then run the
   full gate so this additive intermediate is independently shippable.

**Acceptance Criteria:**
- [ ] The new generic endpoint/proxy/probe types expose no provider path,
  environment, target identity, argument prefix, or Microsandbox vocabulary.
- [ ] Generic proxy streaming, resource bounds, service validation, cleanup,
  ref/object behavior, and diagnostics match Group 1 characterization.
- [ ] Fake executable tests complete outbound sync and probes without importing
  `microsandbox_backend` or setting provider-specific environment.
- [ ] Existing production composition still uses the shipped path in this
  intermediate; no public compatibility surface or runtime selection knob is
  added, and the full suite passes.

**Validation:**
```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/test_architecture.py \
  tests/test_cli_contract.py \
  tests/unit/test_microsandbox_backend.py
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q src tests
git diff --check
```

The focused checks prove the additive boundary; the full suite makes the
intermediate independently shippable before Group 3 removes the old path.

**depends-on:** Group 1

### Group 3: Microsandbox adapter and lifecycle integration

**Goal:** Atomically cut production Git and probes over to the generic endpoint,
make Microsandbox own the adapter, and remove the old transport path.

**Deliverables:**
1. Cut every production upload-pack, cleanliness, and isolated inventory caller
   over to the generic endpoint, then remove `GuestGitTransport` and the
   MSB-shaped proxy/parser path without an alias or fallback.
2. Implement the separate lifecycle and inventory control flows specified in
   `Control Flow and Ownership`, including exposure validation, helper cleanup,
   existing failure facts, and inventory race-to-`UNKNOWN`.
3. Keep Microsandbox argv, trusted `HOME`/`MSB_HOME`, target identity,
   executable validation, general 0.5.3 discovery, Git-specific 0.6.6
   admission, and hook-specific 0.6.6 admission in
   `microsandbox_backend.py`; materialization performs no version probe.
4. Preserve optimized `msb copy`-backed inbound operations and all existing
   lock, revalidation, restoration, partial-effect, and reporting behavior.
5. Add cleanup and exposure tests for success, Git failure, timeout,
   cancellation, restoration failure, target removal, and probe-only paths.

**Acceptance Criteria:**
- [ ] Every lifecycle Git boundary receives a valid generic endpoint only after
  target/exposure validation and releases it before restoration and lock
  release; helper cleanup uncertainty retains existing typed failure facts.
- [ ] Endpoint files and parents are mode 0700, resolved outside active
  guest-writable exposures, and removed on every tested path.
- [ ] Inventory uses its unlocked, running-target-only context, never starts,
  stops, or locks a target, and converts every race/helper/cleanup failure to
  `DirtyState.UNKNOWN`; tests prove that Git-specific version rejection on
  Microsandbox 0.5.3 does not fail `sbx list`.
- [ ] General operations remain admitted at 0.5.3; built-in Git fails clearly
  below 0.6.6; hook admission probes only for effective nonempty hooks; tests
  assert exact probe counts and no materialization-time probe.
- [ ] Callback order, workload/admission locks, generation revalidation,
  runtime restoration, result facts, and CLI output remain unchanged.
- [ ] No old transport, provider registry, persistent/shared helper,
  compatibility alias, runtime selector, or new lifecycle state remains.

**Validation:**
```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_synchronization.py \
  tests/test_cli_contract.py \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/test_architecture.py
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
if rg -n 'msb_executable|msb_home|--msb(?:-home)?' \
  src/libresbx/git_return.py; then
  exit 1
fi
.venv/bin/python -m compileall -q src tests
git diff --check
```

The full suite is proportional here because the group changes shared provider
lifecycle composition used by execution, inventory, stop/remove, hooks, and
Git transport.

**depends-on:** Group 2

### Group 4: Real runtime, performance, and documentation proof

**Goal:** Demonstrate that the abstract transport preserves production behavior
and performance, then document the supported driver contract.

**Deliverables:**
1. Extend the real Microsandbox Git-return proof to assert generated helper
   contents/permissions, exact provider argv, explicit and automatic sync,
   smart-protocol streaming, failure/cleanup behavior, and empty final
   sandbox/helper inventories.
2. Run the complete fail-closed `Performance Protocol` against the pinned
   shipped tree and exact candidate tree on both 0.6.6 and 0.6.7.
3. Update architecture, README/man-page, and contributor guidance to state
   that Git policy is provider-neutral, Microsandbox owns its adapter, cloud
   support is not yet implemented, and the performance proof is opt-in.
4. Run focused, full, packaging/documentation, architecture, and real-runtime
   aggregate gates without changing the project version.

**Acceptance Criteria:**
- [ ] Enabled real-runtime proof collects the intended tests with zero skips
  and records base/candidate SHA, exact resolved versioned executable/state
  home, image digest, host fingerprint, payload OID/digest, samples/statistics,
  and final empty inventories.
- [ ] Candidate median streaming throughput is at least 95% of the paired
  direct baseline and startup regression is within the greater of 10% or 15ms.
- [ ] Process inspection confirms the helper uses `exec` and adds no persistent
  relay, daemon, or background process.
- [ ] Documentation and architecture tests agree with the final module graph
  and make no claim that a cloud driver already exists.
- [ ] Full suite and static gates pass; `[project].version` is unchanged.

**Validation:**
```bash
: "${LIBRESBX_TEST_MSB_066:?set the resolved Microsandbox 0.6.6 executable}"
: "${LIBRESBX_TEST_MSB_HOME_066:?set a resolved isolated 0.6.6 state home}"
: "${LIBRESBX_TEST_MSB_067:?set the resolved Microsandbox 0.6.7 executable}"
: "${LIBRESBX_TEST_MSB_HOME_067:?set a resolved isolated 0.6.7 state home}"
: "${LIBRESBX_TEST_MSB_IMAGE:?set the pinned image@sha256 digest}"
LIBRESBX_REAL_GIT_PERF=1 \
LIBRESBX_TEST_MSB="$LIBRESBX_TEST_MSB_066" \
LIBRESBX_TEST_MSB_HOME="$LIBRESBX_TEST_MSB_HOME_066" \
LIBRESBX_TEST_MSB_EXPECTED_VERSION=0.6.6 \
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q -s \
  tests/test_real_microsandbox_git_return.py \
  -k 'provider_neutral or guest_exec_performance'
LIBRESBX_REAL_GIT_PERF=1 \
LIBRESBX_TEST_MSB="$LIBRESBX_TEST_MSB_067" \
LIBRESBX_TEST_MSB_HOME="$LIBRESBX_TEST_MSB_HOME_067" \
LIBRESBX_TEST_MSB_EXPECTED_VERSION=0.6.7 \
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q -s \
  tests/test_real_microsandbox_git_return.py \
  -k 'provider_neutral or guest_exec_performance'
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/test_docs.py tests/test_packaging.py tests/test_architecture.py
.venv/bin/python -m compileall -q src tests
git diff --check
git diff --exit-code \
  80f6a9e0117d028f8a171c9ce6b78ba998f50048 -- pyproject.toml
```

The enabled proof establishes provider correctness and the explicit performance
criterion; the full gate is required because the final aggregate spans shared
runtime, transport, documentation, and packaging surfaces.

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] `sbx sync`, post-run/post-exec, pre-stop, and pre-remove produce the same
  Git refs, ordering, diagnostics, and restoration outcomes as the shipped
  baseline.
- [ ] A fake provider endpoint completes outbound sync and probes with no
  Microsandbox executable, environment key, module import, or command string.
- [ ] General Microsandbox operations remain available at 0.5.3; built-in Git
  and external hooks each enforce their explicit 0.6.6 feature gates.
- [ ] Real runtime leaves no sandbox, helper, temporary directory, bundle,
  process, or lock residue after success, failure, cancellation, and removal.
- [ ] Paired benchmark thresholds pass on the same canonical runtime and host,
  and raw measurements are included in execution evidence.
- [ ] Existing hook configuration, Python binding, fixtures, and generalized
  coordinator behavior remain unchanged.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Materializing a helper adds measurable startup latency. | High | Group 1 gates implementation on paired baseline feasibility; Group 4 enforces the production threshold. If it fails, redesign the endpoint rather than cache helpers. |
| A shell helper accidentally becomes a byte relay or changes signal semantics. | High | Require fixed `exec` structure, process-topology assertions, existing proxy cleanup tests, and enabled cancellation/failure proof. |
| Generalizing the binding accidentally raises the global minimum or conflates Git and hook admission. | High | Keep general 0.5.3 discovery, Git-specific 0.6.6, and hook-specific 0.6.6 as separate tested decisions with probe-count assertions. |
| Provider transport details leak through proxy argv, environment construction, errors, or model fields. | High | Architecture tests and a source scan reject provider-specific transport fields, argv, and environment construction in `git_return.py`; fake-provider tests run without MSB state. |
| Inventory accidentally gains lifecycle locks/start-stop behavior or reports stale certainty. | High | Use the explicit unlocked running-target-only context; inspect current exposures, clean locally, and map every race/helper/cleanup uncertainty to `UNKNOWN`. |
| Refactoring changes reliable Git behavior while tests still pass at a coarse level. | High | Freeze raw-byte refs, namespace, pruning, atomicity, failure categories, cleanup, and callback ordering before implementation. |
| Performance results are noisy or machine-specific. | Medium | Use the fail-closed protocol's two warm-up and 15 measured counterbalanced pairs, fixed payload/repositories, raw samples, median/MAD/p10/p90, and inconclusive noise gate. |
| A future cloud driver cannot supply a standalone executable endpoint. | Medium | Keep that driver unsupported until concrete evidence justifies a richer binding; do not add a broker speculatively. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-30

- **Context:** plan/wish review before execution.
- **Reviewed content SHA-256:**
  `f422525390c6b14600ddaf27e3ce95d3c84ed9ffa2fe664069f27e5328ad0a1c`.
- **Base tree:** `80f6a9e0117d028f8a171c9ce6b78ba998f50048`.
- **Verdict:** **BLOCKED** (`ambiguous-spec`).
- **Blocking decision:** canonical Microsandbox 0.5.3 does not provide the
  `exec --stream` capability used by the shipped built-in Git path. The user
  must choose between a truthful Git-specific supported minimum and a new
  0.5.3-capable transport design before this wish can make one testable
  compatibility promise.
- **Additional required corrections before re-review:** add an explicit problem
  and direct-wish rationale; specify helper ownership and the unlocked
  race-to-`UNKNOWN` inventory path; make Group 2 an additive, independently
  passing intermediate or combine it with production wiring; narrow the source
  ownership scan; define an exact fail-closed paired end-to-end benchmark; and
  add an explicit no-version-bump gate.
- **Advisory architecture verdict:** **FIX-FIRST** until helper lifetime,
  inventory behavior, endpoint environment ownership, and version-admission
  timing are explicit.
- **Advisory performance verdict:** **FIX-FIRST** until the benchmark times the
  complete production operation, uses fixed repositories and payload, at least
  15 counterbalanced measured pairs after warm-up, records noise statistics,
  fails closed when enabled, and compares exact versioned runtimes.
- **User resolution — 2026-07-30:** approved the recommended contract:
  general LibreSBX remains at Microsandbox 0.5.3, built-in Git requires
  Microsandbox 0.6.6+, and performance acceptance is median throughput at
  least 95% of the shipped path with startup overhead no greater than the
  larger of 10% or 15ms. The plan was amended for re-review.

### Final plan re-review — 2026-07-30

- **Context:** final plan/wish review before execution.
- **Reviewed commit:**
  `eb19a7c754d5fed2d4c73a58339b51f9a060d607`.
- **Reviewed content SHA-256:**
  `88f5599a60de542c7ac28399a5c877c54753c6510c3e8e86ef7713df662e3509`.
- **Base tree:** `80f6a9e0117d028f8a171c9ce6b78ba998f50048`.
- **Aggregate verdict:** **SHIP**, with no severity findings.
- **Architecture verdict:** **SHIP**, with no severity findings. The two-field
  executable endpoint, separate lifecycle and hook helpers, unlocked inventory
  behavior, version gates, and staged cutover preserve the intended dependency
  direction without adding sessions, brokers, registries, or persistent state.
- **Adversarial/questioner verdict:** **SHIP**, with no severity findings. The
  final plan explicitly maps inventory Git-version rejection on Microsandbox
  0.5.3 to `DirtyState.UNKNOWN` while `sbx list` succeeds, uses a
  working-tree-aware unchanged-version gate, and narrowly defines prohibited
  provider-transport leakage.
- **Performance verdict:** **SHIP**, with no severity findings. The fail-closed
  protocol times the complete changed path, uses fixed no-change and 32 MiB
  streaming scenarios, at least 15 counterbalanced measured pairs after
  warm-up, paired noise statistics, exact isolated Microsandbox 0.6.6 and
  0.6.7 runs, and no historical-baseline substitution.
- **Decision:** approved for execution. No implementation or benchmark was run
  during this read-only plan review; the wish's execution and validation gates
  remain mandatory.

---

## Files to Create/Modify

```text
.genie/wishes/provider-neutral-git-sync/WISH.md
src/libresbx/models.py
src/libresbx/git_return.py
src/libresbx/microsandbox_backend.py
src/libresbx/cli.py
src/libresbx/synchronization.py
tests/unit/test_git_return.py
tests/contract/test_git_return_transport.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_synchronization.py
tests/test_cli_contract.py
tests/test_architecture.py
tests/test_docs.py
tests/test_packaging.py
tests/test_real_microsandbox_git_return.py
README.md
CONTRIBUTING.md
sbx.1
```
