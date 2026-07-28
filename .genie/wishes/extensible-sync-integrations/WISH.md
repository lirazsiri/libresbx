# Wish: Staged synchronization integrations

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
| **Slug** | `extensible-sync-integrations` |
| **Date** | 2026-07-28 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `feature/extensible-sync-integrations` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/extensible-sync-integrations/DESIGN.md) |

## Summary

Replace the Git-specific public command with one `sbx sync` lifecycle that
preserves built-in Git and adds simple external adapters for one predeclared
guest file. LibreSBX stages that file through an internal driver session, runs
a trusted host command such as a Genie database reconciler, and copies one
validated result back without exposing Microsandbox details.

## Problem

LibreSBX lacks a driver-neutral way for a trusted host tool to reconcile one
private guest file at the same durability boundaries as built-in Git sync.

## Scope

### IN

- Add a fixed synchronization coordinator shared by explicit, post-workload,
  and destructive lifecycle boundaries.
- Preserve the current lossless Git synchronizer as the built-in first step.
- Move provider preparation/restoration, Git streaming, guest execution, and
  guest file copies below an internal prepared driver-session interface.
- Rename the public `git-sync` command to `sync`.
- Add ordered global/project
  `sync-hook NAME ABSOLUTE_EXECUTABLE GUEST_RELATIVE_FILE` and project-only
  `no-sync-hook NAME` configuration.
- Stage one required workspace-relative regular file per external adapter,
  invoke fixed `adapter sync`, validate one output, and replace the same guest
  path.
- Publish a standalone Genie-shaped fixture and adapter-author documentation.

### OUT

- A live external helper, socket/RPC, inherited capability descriptor, dynamic
  guest operations, or external streaming.
- External Git plugins, multiple files per adapter, aliases, directories,
  optional inputs, deletion, absolute guest paths, or adapter-selected paths.
- A built-in Genie/SQLite implementation, generic merge language, registry,
  installer, daemon, retries, filters, parallel adapters, or background sync.
- Live-Git/non-Git external adapters, cross-filesystem atomicity, or a
  LibreSBX-owned snapshot/recovery framework.
- A `git-sync` alias or a version bump outside release work.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `sbx sync [SELECTOR]` replaces `git-sync`. | One lifecycle should cover built-in and configured synchronization. |
| 2 | Git remains built in and first. | Preserve efficient streaming/ref semantics without publishing a live plugin data plane. |
| 3 | Each external v1 adapter owns one required workspace-relative regular file. | This fully supports the current Genie database use case without speculative mapping machinery. |
| 4 | A prepared internal driver session owns provider operations and restoration. | Coordinator, Git, and adapters must not depend on Microsandbox. |
| 5 | Fresh target-root config is loaded after current writable exposures are inspected. | Named and lifecycle sync must not depend on invocation CWD, stale launch config, or guest-controlled authority. |
| 6 | Explicit and automatic synchronization hold admission then exclusive workload exclusion. | Staged databases must not race another LibreSBX workload, and lock ordering must be deadlock-free. |
| 7 | Every post-adapter-start failure is partial/host-may-have-changed. | A trusted adapter may update host state before failing; guest rollback is not promised. |
| 8 | Trusted project-local adapters are allowed unless actively guest-writable. | This matches the repository threat model and supports simple checked-in wrappers. |

## Simplicity Case

- **Simplest complete design:** Declare one guest file beside one trusted host
  executable, stage it, run `adapter sync`, validate one output, and copy it
  back to the same path.
- **Added machinery:** One coordinator removes existing lifecycle duplication;
  one internal prepared driver session preserves Git streaming and makes the
  new staged copies independent of Microsandbox; existing admission/workload
  locks provide a coherent staging boundary.
- **Deferred until measured:** Multiple files, directories, optional inputs,
  deletion, live helper/RPC, external streaming, retries, filters, and
  parallelism require a real adapter that one staged file cannot support.
- **Complexity removed:** No provider exposure to adapters, protocol JSON,
  executable-format policy, plugin registry, package system, daemon, callback
  server, workflow engine, merge DSL, or recovery framework.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] `sbx sync [SELECTOR]` preserves current isolated-Git object/ref exchange,
  namespaces, selector behavior, bounded reporting, and error categories.
- [ ] `sync --help` and `help sync` resolve to the new command, and no
  compatibility alias or fallback preserves the removed public command.
- [ ] Provider inspection, lifecycle preparation/restoration, Git full-duplex
  transport, guest execution, and guest copy/remove live behind one prepared
  driver session; no higher layer receives `msb`, `MSB_HOME`, or
  Microsandbox-specific argv.
- [ ] Global/project `sync-hook` definitions and project `no-sync-hook`
  implement exact grammar, whole-definition replacement, append/suppression
  order, duplicate errors, and config path/line provenance.
- [ ] The durable target `source_root`, not invocation CWD, selects freshly
  loaded project config after current writable host exposures are inspected.
- [ ] Trusted project-local adapters work unless their config/executable
  resolution crosses an active guest-writable exposure; guest/workspace data
  cannot select host execution.
- [ ] External adapters are eligible only for LibreSBX-managed isolated-Git
  workspaces. Explicit live-Git/live-non-Git/unmanaged requests preserve
  current errors; their automatic boundaries remain no-ops.
- [ ] Explicit sync acquires exclusive admission then tries exclusive workload
  exclusion without waiting and refuses a busy target.
- [ ] Post-run/post-exec releases its shared lease before blocking for admission,
  then acquires exclusive workload exclusion, revalidates the target, and holds
  both locks through restoration. Two concurrent completions serialize without
  deadlock; successful removal can supersede a later post-workload boundary.
- [ ] Pre-remove reuses its admission/exclusion; pre-stop adopts the same
  admission-first order, waits for active workloads to drain, and holds
  exclusion through sync and stop.
- [ ] Each adapter stages exactly one bounded, rooted, final-component-no-follow
  regular guest file into a private input path and receives one absent output
  path plus reason and host-project environment values.
- [ ] The adapter runs as `ABSOLUTE_EXECUTABLE sync` with the private staging
  directory as CWD and exactly `PATH=os.defpath`, `LANG=C`, `LC_ALL=C`,
  `LIBRESBX_SYNC_REASON`, `LIBRESBX_HOST_PROJECT`, `LIBRESBX_SYNC_INPUT`, and
  `LIBRESBX_SYNC_OUTPUT`; reason is one of `explicit`, `post-run`, `post-exec`,
  `pre-stop`, or `pre-remove`, all paths are absolute, and no caller variable
  is inherited.
- [ ] Adapter exit zero is accepted only when the output is one newly created,
  bounded, non-symlink regular file; copy-back performs a rooted no-follow
  sibling replacement of the same guest path.
- [ ] Config/staging failures before adapter start are failed/host-unchanged;
  every timeout, signal/nonzero, diagnostic overflow, invalid output, or
  copy-back failure after start is partial/host-may-have-changed.
- [ ] Git or adapter failure skips later adapters, retains prior successful
  effects, attempts restoration once, and never claims convergence.
- [ ] Workload failure retains precedence over post-workload sync failure;
  pre-stop/pre-remove sync or restoration failure prevents mutation.
- [ ] With no configured adapter, no adapter process or staging copy runs.
- [ ] A standalone fixture stages `.genie/genie.db`, invokes a three-path merge,
  validates hostile guest bytes, snapshots/replaces host state, emits one
  output, and proves idempotent serialized retries without importing LibreSBX.
- [ ] Focused unit, CLI contract, architecture, docs, packaging, full, and
  enabled real-Microsandbox tests pass with no version bump.

## Execution Strategy

### Wave 1 (sequential foundation)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — config/staging contract (+2), multi-module (+1) | engineer-standard / high | Add one-file adapter configuration, immutable outcomes, staging runner, and internal driver-session contracts without lifecycle wiring. |

### Wave 2 (after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 5 — orchestration/stateful session (+4), prior sync rework (+1) | engineer-complex / high | Build the internal coordinator and driver-session Microsandbox implementation while preserving public behavior. |

### Wave 3 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 5 — lifecycle orchestration (+2), stateful concurrency (+2), public cutover (+1) | engineer-complex / high | Atomically activate explicit/post-workload/pre-stop/pre-remove synchronization, reporting, CLI, and public docs. |

### Wave 4 (after Group 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — real-runtime gate (+1), CI/docs surface (+1), standalone fixture (+1) | engineer-standard / high | Deliver the Genie-shaped fixture, documentation, packaging alignment, and real/full validation. |

## Execution Groups

### Group 1: One-file adapter configuration and staging

**Goal:** Build the independently testable configuration, staged-file runner,
and driver-session contracts without changing current lifecycle behavior.

**Deliverables:**
1. Add provenance-carrying `sync-hook` definitions and project suppression to
   `ConfigStore`, including fresh target-root loading and writable-exposure
   authority checks.
2. Add immutable target, prepared-session, step, restoration, and aggregate
   outcome values behind an acyclic module boundary.
3. Add the bounded one-file staging runner: rooted input copy seam, fixed
   environment/argv, process supervision, output validation, rooted copy-back
   seam, cleanup, and typed pre-start versus post-start failures.

**Acceptance Criteria:**
- [ ] Config tests own grammar, whole-definition replacement, ordering,
  suppression, provenance, trusted project-local executables, and active
  writable-exposure rejection.
- [ ] Staging tests own relative-path validation, input/output size and type,
  no-follow seams, synthetic environment, timeout/output bounds, cleanup, and
  failed versus partial classification.
- [ ] Runner tests pin exact `ABSOLUTE_EXECUTABLE sync` argv, private staging
  CWD, exact set equality for the seven-variable environment, five reason
  values, absolute path values, `PATH=os.defpath`, and absence of inherited
  caller variables; a wrapper locates any non-default `genie-sync` executable
  itself.
- [ ] `models.py` remains dependency-free; config imports no coordinator,
  provider, or CLI; synchronization imports no CLI or Microsandbox backend;
  architecture tests encode the intended graph.
- [ ] No public CLI/lifecycle behavior changes and no version bump occurs.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/unit/test_config.py \
  tests/unit/test_synchronization.py \
  tests/test_architecture.py
```

**depends-on:** none

---

### Group 2: Internal coordinator and driver session

**Goal:** Build the driver-neutral coordinator behind current behavior without
activating adapters or changing the public CLI or lifecycle surface.

**Deliverables:**
1. Extract Microsandbox inspection/preparation/restoration, bounded Git
   full-duplex transport, guest execution, and file operations behind the
   internal prepared-session implementation.
2. Build the Git-then-adapters coordinator with fresh exposure/config recovery,
   stop-first failure semantics, typed outcomes, and one restoration attempt.
3. Adapt existing internal Git synchronization to the session abstraction while
   leaving adapter activation, public parsing/help, and lifecycle cutover for
   Group 3.

**Acceptance Criteria:**
- [ ] Existing Git exchange and exact ref outcomes pass unchanged through the
  session abstraction.
- [ ] Fake-session tests prove no Microsandbox/provider value crosses into the
  coordinator, Git synchronizer, or external adapter.
- [ ] Git synchronizer unit/contract tests use the generic fake-session
  boundary; Microsandbox argv/environment assertions move below that boundary,
  and no provider-bearing `git_return` compatibility alias remains.
- [ ] Every stage failure skips later steps, attempts restoration once, and
  preserves exact failed/partial/completed/skipped facts.
- [ ] Architecture tests pin session ownership after the real provider
  implementation lands, and current `git-sync`, run/exec, stop/remove, help,
  docs, and packaging behavior remains unchanged.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/contract/test_git_return_transport.py \
  tests/unit/test_git_return.py \
  tests/unit/test_synchronization.py \
  tests/unit/test_microsandbox_backend.py \
  tests/test_architecture.py
```

**depends-on:** Group 1

---

### Group 3: Atomic lifecycle and public cutover

**Goal:** Activate the complete sync lifecycle, user-visible reporting, and
public command only once every durability boundary is wired.

**Deliverables:**
1. Route explicit sync and post-run/post-exec through admission/workload
   handoff, target revalidation, and the Group 2 coordinator.
2. Reuse existing removal admission/workload exclusion, add equivalent
   admission-first workload draining to stop, and integrate single/multi-target
   stop/remove including removal-winning post-workload handoff.
3. Replace public parsing/help/routing with `sync`, render bounded
   adapter/restoration outcomes, and update README/man/help plus affected
   package assertions in the same cutover.

**Acceptance Criteria:**
- [ ] Stop blocks new admissions, drains workloads, syncs, then stops; sync or
  uncertain restoration failure prevents stop.
- [ ] Remove keeps its existing admission/exclusion order; successful removal
  supersedes a later post-workload sync without error, while failed removal
  leaves the target eligible for that sync.
- [ ] Multi-target failure retains earlier completed, current failed/partial,
  and later skipped facts and performs no requested destructive mutation after
  failed preflight.
- [ ] Existing dirty isolated workspace, force, and active-workload behavior
  remains covered and deterministic.
- [ ] Explicit sync busy refusal is nonblocking with no provider/adapter
  activity; live/non-Git/unmanaged errors remain local and unchanged.
- [ ] Concurrent post-workload completions release shared leases before
  admission, serialize without deadlock, revalidate, and retain workload/sync
  exit precedence.
- [ ] CLI-contract tests render adapter name and config provenance, distinguish
  host-unchanged failure from host-may-have-changed partial failure, identify
  skipped later adapters, retain restoration uncertainty, recommend only an
  idempotent retry after partial outcomes, and safely bound/escape diagnostics.
- [ ] Help, README, man page, docs gates, package smoke tests, and architecture
  tests agree at the same commit that activates `sync`; no alias, fallback, or
  transitional public state exists.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_synchronization.py \
  tests/unit/test_sbx_compat.py \
  tests/test_cli.py \
  tests/test_cli_contract.py \
  tests/test_architecture.py \
  tests/test_docs.py \
  tests/test_packaging.py
```

**depends-on:** Group 2

---

### Group 4: Genie fixture, documentation, and release proof

**Goal:** Make the one-file adapter usable without LibreSBX internals and prove
it against packaged and real Microsandbox behavior.

**Deliverables:**
1. Publish the complete configuration/staging and adapter-author reference in
   `docs/sync-adapters.md`.
2. Publish a standalone fixture that exercises a
   three-path Genie-shaped reconciliation from outside the checkout.
3. Update docs/packaging drift gates and add enabled real-Microsandbox proof for
   explicit and automatic adapter boundaries.

**Acceptance Criteria:**
- [ ] Help, README, man page, diagnostics, and package smoke tests agree on
  `sync`, isolated-Git eligibility, one-file config, environment, and failure
  semantics; no compatibility behavior preserves the removed public command.
- [ ] The standalone fixture imports no LibreSBX code, validates hostile input,
  snapshots/replaces host state, emits one regular output, and is idempotent.
- [ ] The real-runtime test proves explicit, post-run, post-exec, pre-stop, and
  pre-remove adapter invocation and fails—not skips—for partial or invalid
  declared runtime prerequisites.
- [ ] Full tests pass and `[project].version` is unchanged.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/test_docs.py \
  tests/test_packaging.py \
  tests/test_real_microsandbox_git_return.py
PYTHONPATH=src pytest -q
test -n "${LIBRESBX_TEST_MSB:-}"
test -n "${LIBRESBX_TEST_MSB_HOME:-}"
PYTHONPATH=src pytest -q -m real_microsandbox_sync \
  tests/test_real_microsandbox_git_return.py::test_real_sync_adapter_runs_at_explicit_and_lifecycle_boundaries
```

The enabled-lane command is mandatory evidence. If the execution host lacks
the declared runtime prerequisites, Group 4 records exact-tree CI evidence
from an enabled lane instead of treating a local skip as proof.

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] `sbx sync` preserves current committed Git exchange and reporting.
- [ ] A configured one-file adapter stages and replaces `.genie/genie.db`
  without provider knowledge; no adapter means no staging or subprocess.
- [ ] Concurrent workloads, explicit busy refusal, removal races, stopped
  targets, and multi-target failure retain safe deterministic state.
- [ ] Trusted host project wrappers work unless explicitly guest-writable.
- [ ] Help/docs/package/real-runtime behavior agree with the staged-file
  contract and no version changed.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Guest writable exposure changes adapter authority. | High | Inspect current exposures before fresh config validation and reject overlapping config/executable resolution. |
| Guest database is hostile or raced by a detached process. | High | Hold LibreSBX workload exclusion, use bounded rooted copies, and require adapter validation; detached guest processes remain an explicit residual risk. |
| Adapter updates host then guest copy-back fails. | High | Classify every post-start failure as partial/host-may-have-changed; adapter owns snapshots/idempotency and retry. |
| Lock choreography deadlocks concurrent completion/removal. | High | Never block for admission while retaining a shared workload lease; test completion/completion and completion/removal races. |
| Driver abstraction grows beyond current needs. | Medium | Expose only capabilities already required by built-in Git and one-file staging; no public live session. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Staged plan review — 2026-07-28T11:33:28Z

- **Target:** `214346341b4810a104343d7cebc16f6839a006eb`
- **WISH SHA-256:** `c3bd67b57199d89d089b47ad5cebc3d9bd5c7b16ab7be0340dc9c7dedd5b96dd`
- **Verdict:** **FIX-FIRST**
- **Evidence:** The linked design stamp verified and the one-file/provider-neutral
  scope was sound. Review required an internal-only Group 2 followed by one
  atomic lifecycle/public cutover, removal of migration behavior, a testable
  problem sentence, exact adapter environment/CWD/reason values, explicit
  adapter outcome reporting, Git transport/ref gates, architecture gates at
  the real provider cutover, mandatory enabled-runtime evidence, and
  `models.py` in the file inventory.
- **Advisory lenses:** Architecture and adversarial questioner reviews also
  returned **FIX-FIRST** on those concrete validation and reporting gaps; no
  deferred RPC, multi-file, registry, or recovery machinery was requested.

### Staged plan re-review — 2026-07-28T11:46:30Z

- **Target:** `6ac4aea4fa5dfa6de419e55b974abcc3366944ff`
- **WISH SHA-256:** `cc9593b999b4fbff138326d0c256cb3d141136450bc44140ad62e6d97cc7e809`
- **Verdict:** **FIX-FIRST**
- **Evidence:** Formal review returned SHIP. Architecture and adversarial
  advisory reviews found two concrete scope-consistency gaps: Group 1 called
  the enumerated seven-variable environment “eight-variable,” and Group 2's
  provider-boundary tests were absent from the file inventory and did not
  explicitly move Microsandbox assertions below the generic session.

### Final staged plan re-review — 2026-07-28T11:50:22Z

- **Target:** `a61dee49a49958fc20f0816a82f6300052c33efc`
- **WISH SHA-256:** `c3cf28dc3783a881c30ff41d15e14ee08eaab403624e689566ce6fd6a98815e0`
- **Governing design digest:** `49bdc310c8b498f1c520293f3aef72f7894a32ac67717ff0d86b98098f80e385`
- **Verdict:** **SHIP**
- **Evidence:** Formal, architecture, and adversarial reviews found no
  severity-tagged gaps. The exact seven-variable environment, generic Git
  session boundary, provider-specific test ownership, internal-only Group 2,
  atomic lifecycle/public Group 3, reporting, enabled-runtime evidence, file
  inventory, dependencies, and validation commands are complete.

### Group 1 execution review — 2026-07-28T12:14:53Z

- **Base:** `11552056cf733e1ce81811300f2a6e510be0a21c`
- **Candidate:** `a3b5612d2998a140478c91004eb2b5c3eb7663c8`
- **Functional verdict:** **SHIP**
- **Quality verdict:** **FIX-FIRST**
- **Validation:** Required exact-tree suite passed: `107 passed in 1.61s`;
  independent engineer run passed `107 passed in 1.58s`. `git diff --check`
  passed.
- **Evidence:** Config, immutable models, one-file staging, exact process
  contract, classification, cleanup, and architecture scope passed functional
  review. Quality review found one HIGH process-supervision gap: a successful
  leader or `BaseException` could leave an owned same-group descendant alive.
  It also found one MEDIUM interface gap: mandatory no-follow and sibling
  replacement guarantees were caller-selected booleans.
- **Fix route:** Add all-terminal-path process-group cleanup plus successful
  leader/closed-stdio-descendant and interruption regressions; make the
  driver-operation safety invariants intrinsic instead of optional.

### Group 1 fix-loop 1 re-review — 2026-07-28T12:32:29Z

- **Candidate:** `84c493ec4040d41fbd3bf0435eea4ff0eb0a0385`
- **Functional verdict:** **SHIP**
- **Quality verdict:** **FIX-FIRST**
- **Validation:** Required exact-tree suite passed `110 passed in 2.66s`;
  `git diff --check` passed.
- **Evidence:** Process groups now receive cleanup on success, failure, and
  base exceptions; regressions cover a zero-exit leader with a closed-stdio
  descendant plus `KeyboardInterrupt` and `SystemExit`. Session file-operation
  safety is intrinsic. Quality re-review found one remaining HIGH identity
  race: the leader is reaped before `killpg`, so its numeric PGID could be
  reused for an unrelated host group.
- **Fix route:** Keep the leader unreaped as the owned-group identity anchor
  through signaling, reap it exactly once afterward, and add a deterministic
  signal-before-reap regression.

### Group 1 fix-loop 2 final review — 2026-07-28

- **Candidate:** `63de3376cd32ca2174a9f8bded0acbbff4d91473`
- **Functional verdict:** **SHIP**
- **Quality verdict:** **SHIP**
- **Validation:** Required exact-tree suite passed `111 passed in 2.19s`;
  `git diff --check` passed.
- **Evidence:** `waitid(..., WNOWAIT)` preserves the leader as the PGID identity
  anchor through bounded TERM/KILL cleanup, then reaps exactly once.
  Deterministic ordering, successful-leader descendant, `KeyboardInterrupt`,
  and `SystemExit` regressions pass. Session file operations retain intrinsic
  no-follow and sibling-replacement guarantees. No public, lifecycle, version,
  or out-of-scope machinery changed.

### Group 2 execution review — 2026-07-28

- **Base:** `d779764fcbb380f84a70bb9374c146b23725184b`
- **Candidate:** `631eba2b710d8a4f403e4dbcb1897c4c1f75e5af`
- **Verdict:** **FIX-FIRST**
- **Validation:** Required suite produced `498 passed, 3 failed`; the identical
  three process-group tests fail on base and leave already-killed PID-1-adopted
  zombies, so they are recorded as an environment baseline rather than a
  candidate regression. Compatibility suite reported `494 passed`;
  `git diff --check` passed.
- **Evidence:** Provider ownership, generic-session Git tests, pipeline order,
  restoration, and unchanged public/version surface were sound. Review found
  four candidate gaps: provider Git stderr must drain concurrently and whole
  process groups must receive identity-anchored bounded cleanup; rooted atomic
  copy-back must loop through short writes; config failure must retain a known
  skipped Git fact; and large dirty porcelain output must remain classified as
  dirty rather than resource-limit failure.

### Group 2 fix-loop 1 re-review — 2026-07-28

- **Candidate:** `f8c39f0f54206fc271fe0527171c3a266795c193`
- **Functional verdict:** **SHIP**
- **Quality verdict:** **FIX-FIRST**
- **Validation:** Required suite produced `504 passed` plus only the identical
  three base PID-1-zombie failures; `git diff --check` passed.
- **Evidence:** The four prior transport, short-write, outcome, and dirty-state
  gaps are closed. Quality review found two remaining transactional-lifecycle
  gaps: `BaseException` during provider preparation can bypass restoration, and
  transport/FIFO ownership can leak when thread startup or identity capture
  fails. Verification loss can also skip bounded fallback signaling and
  cleanup failure is not surfaced.
- **Fix route:** Put preparation inside the restoration boundary; make process,
  FIFO, and thread acquisition transactionally cleanup-safe; bound exact-child
  fallback cleanup when group identity is unavailable; surface cleanup failure;
  add deterministic interruption/startup/identity-loss/deadline regressions.

### Group 2 fix-loop 2 re-review — 2026-07-28

- **Candidate:** `8c081aae091cdd2fbdd28323e57ac05d71f20ce5`
- **Verdict:** **FIX-FIRST**
- **Validation:** Required suite produced `513 passed` plus only the identical
  three base PID-1-zombie failures; focused ownership tests passed `27`, the
  deadline regression passed five runs, and `git diff --check` passed.
- **Evidence:** Preparation/restoration, transactional acquisition, aggregate
  deadlines, and prior fixes are sound. One HIGH uncertainty-reporting gap
  remains: after provider-group identity verification is lost, bounded
  exact-child cleanup is incorrectly recorded as whole-group success even
  though a same-group descendant may remain.
- **Fix route:** Continue avoiding unverifiable group signals and clean/reap the
  exact owned child, but retain cleanup as unverified, make close fail, attach
  or surface the uncertainty from constructor/finish, and add a deterministic
  regression proving no group signal plus truthful cleanup failure.

### Group 2 fix-loop 3 final review — 2026-07-28

- **Candidate:** `9aa7c0ff2870a06664639df3b12328fc5fc6e802`
- **Functional verdict:** **SHIP**
- **Quality verdict:** **BLOCKED**
- **Validation:** Fixer gate produced `514 passed` plus only the three base
  PID-1-zombie failures; orchestrator produced `513 passed`, the same three,
  and one unchanged timing-sensitive idle test that immediately passed alone.
  Focused supervision passed `13`; `git diff --check` passed.
- **Closed:** Verification loss now avoids unverifiable group signals,
  boundedly cleans the exact child/resources, retains cleanup as unverified,
  and surfaces or attaches that uncertainty on every relevant path.
- **Remaining HIGH gaps:** A bridge cleanup/late-finish failure after successful
  fetch can report `refs_may_have_changed=false`, and a real provider
  start/restart that changes runtime state before failing can leave
  `_temporarily_started=false`, making the coordinator's restoration attempt a
  false `NOT_REQUIRED`.
- **Diagnosis:** Concrete reproducible correctness gaps after fix loop 3/3;
  not missing context, ambiguous specification, environment failure,
  overdesign, or model capacity. Group 2 remains in progress and its clean lane
  is preserved pending explicit authorization for an additional fix iteration.

### Superseded execution — 2026-07-28

- The prior provider-aware one-shot hook plan and Group 1 candidate
  `cc5214f166d804f626348f7b620aa4d96b188f12` were rejected after the user
  clarified the required driver-neutral Genie staging use case.
- The candidate remains preserved on
  `feature/extensible-sync-integrations-g1` but is not merged into this
  integration branch. Its plan/review evidence is superseded by the reviewed
  staged-file design.

---

## Files to Create/Modify

```text
.genie/brainstorms/extensible-sync-integrations/DESIGN.md
.genie/brainstorms/extensible-sync-integrations/DRAFT.md
.genie/wishes/extensible-sync-integrations/WISH.md
.genie/INDEX.md
src/libresbx/config.py
src/libresbx/models.py
src/libresbx/synchronization.py
src/libresbx/git_return.py
src/libresbx/sbx_compat.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
tests/unit/test_config.py
tests/unit/test_git_return.py
tests/unit/test_synchronization.py
tests/unit/test_sbx_compat.py
tests/unit/test_microsandbox_backend.py
tests/contract/test_git_return_transport.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_architecture.py
tests/test_docs.py
tests/test_packaging.py
tests/test_real_microsandbox_git_return.py
tests/fixtures/sync_adapters/reconcile.py
docs/sync-adapters.md
README.md
sbx.1
pyproject.toml
```
