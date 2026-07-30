# Wish: Provider-neutral built-in Git synchronization

| Field | Value |
|-------|-------|
| **Status** | BLOCKED |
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

## Scope

### IN

- Introduce one provider-neutral, pre-admitted guest-execution binding that can
  materialize an absolute executable for a prepared target over ordinary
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
- Preserve the generic Microsandbox 0.5.3 minimum for built-in Git while
  retaining the separate 0.6.6 cancellation proof gate for external hooks.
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
| 6 | Git admission and hook admission remain distinct uses of one low-level capability. | Built-in Git must not inherit the hook-specific Microsandbox 0.6.6 cancellation gate or regress the documented 0.5.3 minimum. |
| 7 | The Microsandbox helper must `exec` the provider client rather than relay bytes itself. | This adds no steady-state data copy and confines any overhead to bounded process startup. |
| 8 | Performance is accepted by paired real-runtime measurement on the same host, runtime, image, repository, and alternating run order. | The user explicitly requires no performance hit; structural reasoning alone cannot establish that claim. |

## Simplicity Case

- **Simplest complete design:** Rename/generalize the current hook-only driver
  binding into one guest-exec materializer, make `git_return.py` consume only
  its executable endpoint, and leave every Git algorithm and inbound operation
  in place.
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

- [ ] `git_return.py` contains no Microsandbox-specific type field, CLI
  argument, environment key, command construction, error label, or help text.
- [ ] The `remote-ext` proxy accepts a validated absolute guest-exec endpoint,
  admits only `git-upload-pack`, and preserves simultaneous protocol
  stdin/stdout, bounded stderr, wall/idle/resource limits, process-group
  cleanup, and exact exit behavior.
- [ ] Outbound synchronization, cleanliness checks, branch/worktree inventory,
  and other guest Git probes use the provider-neutral endpoint.
- [ ] Inbound host-head synchronization continues to use
  `GuestSyncOperations`, including provider-native bundle copy and best-effort
  guest cleanup.
- [ ] Microsandbox-specific helper construction, target naming, `MSB_HOME`,
  and version checks exist only in the Microsandbox adapter/composition layer.
- [ ] Built-in Git remains admitted at the generic Microsandbox minimum while
  configured synchronization hooks still require their separately proven
  cancellation-capable minimum.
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
- [ ] Enabled real-Microsandbox tests prove explicit and automatic Git
  synchronization, exact helper/provider argv, streaming, failure propagation,
  cancellation/cleanup, and zero leaked helper processes or temporary paths.
- [ ] A paired alternating-order benchmark reports candidate median streaming
  throughput no worse than 5% below direct Microsandbox execution and median
  startup latency no worse by more than the greater of 10% or 15 milliseconds;
  the helper is also structurally verified to `exec` rather than relay.
- [ ] The full repository suite, compileall, architecture checks, documentation
  checks, and `git diff --check` pass with no version bump.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 1 — opt-in performance proof has no deterministic default runtime (+1) | engineer-trivial / low | Freeze behavioral and paired-performance baselines before changing the transport boundary. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — shared streaming transport is stateful (+2) and has prior sync rework (+1) | engineer-standard / high | Make Git transport and probes provider-neutral without changing Git algorithms. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 5 — lifecycle/composition orchestration (+2), stateful cleanup (+2), prior sync rework (+1) | engineer-complex / high | Wire the Microsandbox adapter and shared guest-exec capability through every Git lifecycle boundary. |

### Wave 4 (after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — real-runtime measurement lacks a deterministic default (+1) and performance acceptance is environment-sensitive (+2) | engineer-standard / high | Prove behavior and performance on real Microsandbox, update docs, and run aggregate gates. |

An independent final gate reviews the completed aggregate because the change
crosses a streaming hot path, provider boundary, lifecycle composition, and
security-sensitive helper cleanup.

## Execution Groups

### Group 1: Transport characterization and performance baseline

**Goal:** Freeze the current Git/MSB behavior and provide a paired measurement
that can disprove a costly abstraction before production code changes.

**Deliverables:**
1. Extend unit and contract characterization for exact proxy argv, environment,
   service admission, byte streaming, limits, cancellation, cleanup, probes,
   inbound operations, and boundary-specific callback ordering.
2. Add an opt-in real-runtime paired benchmark fixture that alternates direct
   Microsandbox execution and a mode-0700 `exec` helper against the same
   repository payload, reporting raw samples, medians, and ratios.
3. Record the exact canonical Microsandbox version, image, repository payload,
   iteration count, startup median, and throughput median used as the baseline.

**Acceptance Criteria:**
- [ ] Characterization fails on any changed Git/ref/lifecycle contract named in
  the wish.
- [ ] The benchmark compares identical commands and payloads, alternates order,
  includes at least five measured pairs after warm-up, fails closed when
  runtime inputs are requested but unavailable, and cleans every sandbox/path.
- [ ] The baseline demonstrates that the standalone `exec` helper can meet the
  declared startup and throughput envelope before it becomes production input.

**Validation:**
```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/test_cli_contract.py -k 'git or sync or transport'
: "${LIBRESBX_TEST_MSB:?set an absolute canonical Microsandbox executable}"
: "${LIBRESBX_TEST_MSB_HOME:?set an absolute usable Microsandbox state home}"
: "${LIBRESBX_TEST_MSB_IMAGE:?set the pinned LibreSBX test image}"
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q -rs \
  tests/test_real_microsandbox_git_return.py \
  -k 'guest_exec_performance_baseline'
```

The focused tests cover the contracts being frozen; the enabled runtime command
is necessary because process startup and streaming throughput cannot be proven
by mocks.

**depends-on:** none

### Group 2: Provider-neutral Git transport core

**Goal:** Remove provider knowledge from Git transport and probes while keeping
the current bounded smart-protocol implementation intact.

**Deliverables:**
1. Replace the MSB-shaped `GuestGitTransport` with a provider-neutral endpoint
   model containing only a validated helper executable, guest root, and generic
   child environment required by the Git proxy.
2. Replace `--msb`, `--msb-home`, and `--sandbox` proxy inputs with the endpoint
   path; execute `git-upload-pack` through that endpoint without a shell.
3. Route cleanliness and inventory probes through the same endpoint and retain
   `GuestSyncOperations` for inbound synchronization.
4. Update unit, contract, architecture, and import-boundary tests so a fake
   driver proves `git_return.py` has no Microsandbox dependency.

**Acceptance Criteria:**
- [ ] No case-insensitive `microsandbox`, `msb`, `MSB_HOME`, or MSB-shaped
  sandbox invocation remains in `git_return.py` or its public/internal types.
- [ ] Proxy streaming, resource bounds, service validation, process cleanup,
  ref/object behavior, and diagnostics match Group 1 characterization.
- [ ] Fake executable tests complete outbound sync and probes without importing
  `microsandbox_backend` or setting provider-specific environment.
- [ ] No legacy `GuestGitTransport` alias or dual production path remains.

**Validation:**
```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/test_architecture.py
if rg -ni 'microsandbox|msb_executable|msb_home|MSB_HOME|--msb|--sandbox' \
  src/libresbx/git_return.py; then
  exit 1
fi
python -m compileall -q src tests
git diff --check
```

These checks directly exercise the refactored module and enforce the ownership
boundary; broader lifecycle validation belongs to Group 3.

**depends-on:** Group 1

### Group 3: Microsandbox adapter and lifecycle integration

**Goal:** Make Microsandbox supply the generic endpoint across built-in Git and
hooks without changing lifecycle, admission, or version behavior.

**Deliverables:**
1. Generalize the low-level hook-only binding/materializer name and contract,
   while keeping feature-specific admission policy outside the generic model.
2. Materialize and clean the endpoint inside the existing trusted lifecycle
   envelope for explicit, automatic, destructive, cleanliness, and inventory
   operations.
3. Keep Microsandbox argv, state-home environment, sandbox identity, executable
   validation, generic 0.5.3 admission, and hook-specific 0.6.6 admission in
   `microsandbox_backend.py`.
4. Preserve optimized `msb copy`-backed inbound operations and all existing
   lock, revalidation, restoration, partial-effect, and reporting behavior.
5. Add cleanup and exposure tests for success, Git failure, timeout,
   cancellation, restoration failure, target removal, and probe-only paths.

**Acceptance Criteria:**
- [ ] Every eligible Git boundary receives a valid generic endpoint only after
  current target validation and releases it before current locks are released.
- [ ] Endpoint files and parents are mode 0700, resolved outside active
  guest-writable exposures, and removed on every tested path.
- [ ] Built-in Git works under the generic minimum without enabling external
  hooks on an unproven runtime.
- [ ] Callback order, workload/admission locks, generation revalidation,
  runtime restoration, result facts, and CLI output remain unchanged.
- [ ] No provider registry, persistent helper, compatibility alias, or new
  lifecycle state is introduced.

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
python -m compileall -q src tests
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
2. Run the paired alternating benchmark against direct Microsandbox execution
   and the production generic endpoint, emitting raw samples and enforcing the
   declared startup and throughput thresholds.
3. Update architecture, README/man-page, and contributor guidance to state
   that Git policy is provider-neutral, Microsandbox owns its adapter, cloud
   support is not yet implemented, and the performance proof is opt-in.
4. Run focused, full, packaging/documentation, architecture, and real-runtime
   aggregate gates without changing the project version.

**Acceptance Criteria:**
- [ ] Enabled real-runtime proof collects the intended tests with zero skips
  and records the exact implementation SHA, runtime version, image, inputs, and
  cleanup inventory.
- [ ] Candidate median streaming throughput is at least 95% of the paired
  direct baseline and startup regression is within the greater of 10% or 15ms.
- [ ] Process inspection confirms the helper uses `exec` and adds no persistent
  relay, daemon, or background process.
- [ ] Documentation and architecture tests agree with the final module graph
  and make no claim that a cloud driver already exists.
- [ ] Full suite and static gates pass; `[project].version` is unchanged.

**Validation:**
```bash
: "${LIBRESBX_TEST_MSB:?set an absolute canonical Microsandbox executable}"
: "${LIBRESBX_TEST_MSB_HOME:?set an absolute usable Microsandbox state home}"
: "${LIBRESBX_TEST_MSB_IMAGE:?set the pinned LibreSBX test image}"
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q -rs \
  tests/test_real_microsandbox_git_return.py \
  -k 'provider_neutral or guest_exec_performance'
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/test_docs.py tests/test_packaging.py tests/test_architecture.py
python -m compileall -q src tests
git diff --check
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
- [ ] Microsandbox sync works at its generic supported minimum while hooks
  remain separately gated by their proven cancellation minimum.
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
| Generalizing hook admission raises the Git minimum to 0.6.6. | High | Keep generic Git and cancellation-proven hook admission separate and test both version boundaries. |
| Provider details leak through proxy argv, environment, errors, or model names. | High | Architecture test and source scan enforce zero provider vocabulary in `git_return.py`; fake-provider tests run without MSB state. |
| Inventory and cleanliness paths acquire helpers outside the existing lifecycle safety boundary. | High | Map and test each path before refactoring; materialize only after current target validation and clean up under current locks. |
| Refactoring changes reliable Git behavior while tests still pass at a coarse level. | High | Freeze raw-byte refs, namespace, pruning, atomicity, failure categories, cleanup, and callback ordering before implementation. |
| Performance results are noisy or machine-specific. | Medium | Use paired alternating order, warm-up, at least five samples, raw output, medians, same host/runtime/image/payload, and conservative dual thresholds. |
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
