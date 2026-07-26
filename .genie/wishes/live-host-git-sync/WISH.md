# Wish: Exchange committed Git work with a live isolated sandbox

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `live-host-git-sync` |
| **Date** | 2026-07-26 |
| **Author** | Codex + user |
| **Appetite** | medium |
| **Branch** | `feature/live-host-git-sync` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Add one explicit, bidirectional `sbx sync SELECTOR` command for an existing
managed isolated Git sandbox. Each invocation first reuses the shipped
`synchronize_generation` path to publish guest local branches into that
sandbox's already allocated host `sbx*/*` remote-tracking namespace, then
imports trusted host local branches by wholly replacing the reserved guest
`refs/remotes/host/*` namespace. The sandbox is not recycled, and neither
direction checks out or merges anything, so active workloads can later merge
the exchanged commits on either side.

## Problem

The shipped `direct-host-git-sync` path lets an active isolated sandbox publish
commits to the host but cannot import newly committed trusted host branches
without recycling the sandbox; this wish is the minimal reverse-direction
extension of that shipped path, so its bounded integration does not need a
separate brainstorm.

## Scope

### IN

- Add `sbx sync SELECTOR` to the compatibility CLI and command help. Resolve
  `SELECTOR` with the existing sandbox selector rules and require exactly one
  managed isolated Git sandbox.
- Run both directions in one invocation, in a fixed outbound-first order. Reuse
  and extend the existing synchronization orchestration so the explicit call
  requests an inbound phase after its current guest-to-host publication while
  automatic lifecycle callers remain outbound-only. In
  `microsandbox_backend`, hold the existing per-generation
  `state.directory/locks/sync.lock` once, beginning before provider
  inspect/optional start and ending after both Git directions and the one
  restore-stop attempt; call a lock-held `synchronize_generation` helper rather
  than nesting/reacquiring the lock or adding lock state, a lock protocol, a
  second outbound transport, namespace, or result model.
- Read the trusted source repository path from the sandbox's validated
  generation state. Create a temporary standard Git bundle containing current
  host `refs/heads/*`, copy it into the existing guest, and fetch it with a
  force/prune wildcard refspec into `refs/remotes/host/*`. Because Git refuses
  an empty bundle, when the host has zero local branches skip bundle
  creation/copy and atomically delete every reserved guest `host/*` ref with a
  fixed Git ref transaction.
- Run guest Git with fixed arguments that disable hooks, tags, submodules,
  `FETCH_HEAD`, automatic maintenance, and unrelated ref updates. Use Git's
  atomic ref update so an inbound failure does not partially update `host/*`.
  Reserve all of `refs/remotes/host/*` for LibreSBX and wholly replace it on
  every successful import, including pruning guest-created entries, while
  leaving `.git/config` and all remote configuration unchanged.
- Serialize provider inspect/optional start, outbound, inbound, and the one
  restore-stop attempt under the existing generation-level synchronization
  orchestration so concurrent explicit or lifecycle synchronization cannot
  race the stopped-sandbox transition. The directions are not one atomic
  transaction. The shipped outbound fetch atomically force/prunes its
  destination refspec, but its later host-equivalent and merged-ref pruning is
  separate. If one of those pruning steps fails, host refs may already have
  changed, inbound is skipped, fixed output says outbound may be partial, and a
  retry converges by force/pruning without rollback or recovery state. If
  outbound completes and inbound fails, retain and report the completed host
  publication and return nonzero.
- Preserve the sandbox instance. A running sandbox stays running. A stopped
  sandbox may be started for sync; after it has started, make exactly one
  existing lifecycle provider-stop call on every later success/failure path,
  using that call's existing limits and no retry loop or new wall timeout. If
  the stop cannot be confirmed, retain every direction outcome and append
  bounded host-generated guidance that runtime state is uncertain and the
  sandbox may remain running.
- Guarantee removal of the host temporary bundle with host-side structured
  cleanup. Attempt guest temporary-bundle cleanup on every reachable-provider
  path, but treat it as best effort: once ref updates have succeeded, cleanup
  failure must not misreport the synchronization as failed.
- Suppress trusted host Git and provider diagnostics as a stable, concise UX
  choice. Treat guest output as untrusted boundary data: never reflect it
  directly. Emit fixed host-generated full-success, outbound-only partial
  success, failure, and runtime-state-uncertain text; identify both the
  sandbox-owned host `sbx*/*` destination and guest `host/*` merge source
  without printing commit subjects.
- Add unit, contract, and CLI coverage for branch creation, force update,
  deletion/pruning in both directions, wholesale `host/*` replacement without
  remote-config mutation, dirty guest worktrees, active runtime preservation,
  stopped runtime restoration/restoration failure, partial failure and retry,
  selector validation, cleanup behavior, serialization, and output safety.
- Update README and man-page source documentation, and bump the pre-1.0 package
  version one minor release for the user-visible feature. The topic originally
  moved `0.8.3` to `0.9.0`; after current `main` advanced to `0.10.0`, the
  rebased release version is `0.11.0`.

### OUT

- No automatic, polling, daemon, background, or per-`exec` host-to-guest sync.
- No checkout, merge, rebase, cherry-pick, local branch update, index mutation,
  working-tree mutation, stash handling, or conflict resolution in the guest.
- No synchronization of host tags, notes, replacement refs, remote-tracking
  refs, worktree-only files, or uncommitted host changes.
- No new guest-to-host transport or namespace. The explicit command invokes the
  shipped outbound mechanism; existing automatic lifecycle synchronization
  remains otherwise unchanged.
- No persistent bundle, second Git repository, custom protocol, remote
  configuration entry, trust database, or manifest format change.
- No support for live-mounted or non-Git sandboxes, and no compatibility alias
  for the earlier removed guest-to-host `sync` command.
- No cross-direction transaction, rollback, journal, recovery protocol, or
  attempt to undo a completed outbound publication when inbound later fails.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Expose one explicit bidirectional `sbx sync SELECTOR` operation. | One intentional command exchanges committed branches while workloads remain active; no polling or automatic merge surprises the user. |
| 2 | Expand the existing synchronization orchestration in `microsandbox_backend` to hold the existing generation lock across inspect/start, a lock-held `synchronize_generation` outbound/inbound call, and restore-stop; automatic callers remain outbound-only under the same lock. | This preserves the shipped outbound boundary, avoids nested lock acquisition, makes ordering deterministic, and prevents explicit sync from racing lifecycle synchronization or a stopped-sandbox transition. |
| 3 | Import host local branches into the reserved guest `refs/remotes/host/*` namespace without configuring a remote. | `host/<branch>` is a conventional manual merge source. Reserving and wholly replacing the namespace gives force-update and deletion semantics while leaving local branches, checkout state, and remote configuration untouched. |
| 4 | Transport nonempty host branch sets in one temporary standard Git bundle; for zero host branches, atomically delete the reserved guest namespace without a bundle. | Git refuses empty bundles. Git bundle, a fixed ref-deletion transaction, and the provider's existing copy/exec primitives cover both branch-set shapes without a daemon, mounted host path, custom protocol, or sandbox recycle. |
| 5 | Preserve the shipped outbound phase boundaries and make inbound atomic within its owned namespace; do not claim cross-direction atomicity. | Outbound fetch is atomic, but its later pruning steps are separate and can fail after refs changed. Fixed completed/may-be-partial reporting plus force/prune replacement makes retry converge without rollback or recovery machinery. |
| 6 | Restore an originally stopped sandbox with exactly one existing lifecycle stop attempt. | Provider failure can prevent confirmation. Reporting every Git outcome followed by runtime uncertainty is truthful; a retry loop, new wall timeout, or lifecycle recovery subsystem is out of scope. |
| 7 | Guarantee host temporary cleanup and make guest temporary cleanup best effort. | Host cleanup is trusted and locally controllable. A guest cleanup failure after successful ref updates must not turn successful exchange into a misleading failure. |
| 8 | Treat the host repository as trusted and guest state/output as untrusted. | Suppressing trusted host/provider detail is UX; never reflecting guest-originated diagnostics is the actual host boundary control. |

### Outcome precedence

Direction facts are reported first, in outbound-then-inbound order; restoration
status is always reported last and never replaces a direction completion or
failure. Any direction failure or failed restoration returns nonzero.

| Outbound outcome | Inbound outcome | Restore-stop outcome | Required bounded result |
|------------------|-----------------|----------------------|-------------------------|
| Failed before completed fetch | Skipped | Succeeded | Outbound failed; inbound skipped. |
| Atomic fetch completed, later prune failed | Skipped | Succeeded | Outbound may be partial; inbound skipped; retry converges. |
| Completed | Failed | Succeeded | Outbound completed; inbound failed; published refs retained; retry converges. |
| Completed | Completed | Failed | Both directions completed; runtime state uncertain and sandbox may remain running. |
| Failed or may be partial | Skipped | Failed | Preserve the precise outbound result and skipped inbound, then add runtime-state uncertainty. |
| Completed | Failed | Failed | Preserve outbound completion and inbound failure, then add runtime-state uncertainty. |

## Simplicity Case

- **Simplest complete design:** One explicit command runs the existing outbound
  `synchronize_generation`, then creates one temporary Git bundle from trusted
  host branches, copies it into the existing guest, and fetches it into the
  reserved `refs/remotes/host/*` namespace with one fixed refspec.
- **Added machinery:** A random temporary guest path prevents accidental
  path collisions only; one existing lifecycle stop attempt supports stopped
  sandboxes; host `finally` cleanup and guest best-effort cleanup avoid
  accumulating temporary artifacts.
- **Deferred until measured:** Incremental streaming transport or bundle
  prerequisites are justified only if measured full-bundle copy cost is
  unacceptable for real repositories. Multiple selected sandboxes, configurable
  namespace names, and automatic refresh require a separate user story.
- **Complexity removed:** No new outbound engine, manifest field, allocator,
  persistent repository, remote configuration, merge engine, background
  worker, rollback/recovery protocol, or bespoke artifact format.

## Dependencies

**depends-on:** direct-host-git-sync
**blocks:** none

## Success Criteria

- [x] One `sbx sync NAME` invocation against a running managed isolated Git
  sandbox first publishes guest `refs/heads/*` through the existing
  `synchronize_generation` mechanism into its allocated host `sbx*/*`
  namespace, then makes current host `refs/heads/*` visible as guest
  `host/<branch>`, without changing guest or host local branch tips, guest
  `HEAD`, index, working-tree files, or running processes.
- [x] Force updates and deletions are mirrored in both owned namespaces. A
  successful inbound import wholly replaces reserved
  `refs/remotes/host/*`, including deletion of guest-created entries there,
  while guest local branches, tags, `.git/config`, configured remotes, and
  every other remote-tracking namespace remain byte-for-byte or ref-for-ref
  unchanged as applicable.
- [x] Inbound replacement is atomic within its reserved namespace. Shipped
  outbound fetch is atomic, while its later pruning steps remain separate. An
  outbound prune failure can leave changed host refs, skips inbound, returns
  nonzero with fixed "outbound may be partial" reporting, and retry converges
  safely without rollback or recovery. If outbound completes and bundle
  creation, copy, or guest fetch fails, reporting instead says outbound
  completed and inbound failed and retains the published `sbx*/*` refs.
- [x] A zero-host-branch inbound sync creates or copies no bundle and
  atomically deletes every reserved guest `refs/remotes/host/*` ref while
  preserving all other refs and remote configuration.
- [x] Provider inspect/optional start, outbound, inbound, and restore-stop for
  synchronization are serialized by expanding the existing per-generation
  `state.directory/locks/sync.lock` boundary, so explicit sync cannot
  interleave with lifecycle synchronization during stopped-state transitions.
  No second lock or lock protocol is added.
- [x] After a stopped sandbox is successfully started, exactly one
  provider-stop call with existing lifecycle limits is attempted on every later
  completion path. If restoration fails after an inbound failure, reporting
  retains outbound completion, inbound failure, and runtime-state uncertainty
  that the sandbox may remain running. No code path removes/recreates the
  sandbox, adds a retry loop or new wall timeout, or creates rollback/recovery
  state.
- [x] Host temporary bundle removal is guaranteed on success and failure. Guest
  temporary removal is attempted wherever the provider remains reachable, but
  its failure after successful refs does not change success into failure or
  obscure which directions completed.
- [x] `sbx sync` rejects missing, ambiguous, live-mounted, unmanaged, and
  non-Git targets with bounded host-generated guidance.
- [x] Help, README, and man-page source describe `sbx sync SELECTOR` and the
  outbound-then-inbound order, non-atomic partial-success/retry contract,
  reserved guest `host/*` namespace, manual merge workflow on both sides, and
  stopped-state uncertainty; package metadata reports `0.11.0`.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — stateful bidirectional orchestration | `engineer-standard` / high | Reuse outbound synchronization, add bundle import, and unit-test ordering, locking, cleanup, and provider lifecycle behavior. |
| 2 | engineer | 2 — CLI routing plus truthful bounded reporting | `engineer-standard` / high | Expose `sbx sync`, integrate selector/state validation, and cover full success, outbound-only partial success, and runtime uncertainty. |
| 3 | engineer | 1 — focused release/documentation surface | `engineer-trivial` / low | Update version, README, man-page source, and run regression gates. |

### Wave 2 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | reviewer | 1 — deterministic aggregate review | `reviewer` / high | Read-only review of the complete diff against the wish and project threat model; any fixes return to an engineer/fixer and then a different reviewer reruns review. |

## Execution Groups

### Group 1: Bidirectional synchronization and runtime preservation

**Goal:** Publish guest commits through the existing outbound path, then refresh
the reserved guest host-ref namespace through existing provider primitives,
without changing the sandbox instance or either checkout.

**Deliverables:**
1. A minimal extension of the `microsandbox_backend` synchronization
   orchestration that holds the existing generation lock once around provider
   inspect/optional start, a lock-held `synchronize_generation` call containing
   its existing outbound publication and the explicitly requested inbound
   phase, and restore-stop; existing automatic callers retain outbound-only
   behavior and use the same lock.
2. A host-side temporary bundle builder for current trusted `refs/heads/*` and
   a fixed guest fetch that atomically force/prunes and wholly replaces only
   `refs/remotes/host/*`, plus an explicit zero-host-branches path that
   atomically deletes that namespace without creating/copying a bundle, all
   without changing remote configuration.
3. Structured cleanup that guarantees host temporary removal, attempts guest
   cleanup without invalidating completed refs, and bounded best-effort stopped
   runtime restoration.
4. Focused tests for both ref directions, ordering/serialization, dirty
   worktrees, runtime continuity/uncertainty, retry, cleanup, and every
   operational failure boundary.

**Acceptance Criteria:**
- [x] One held existing generation lock spans inspect/start, outbound, inbound,
  and restore-stop. Outbound fetch failure or later prune failure skips
  inbound; a prune failure is reported as possibly partial because refs may
  already have changed. Inbound failure retains completed outbound results and
  retry force/prunes safely.
- [x] The import writes only object data and the wholly replaced reserved
  `refs/remotes/host/*` namespace. It prunes deleted or guest-created `host/*`
  refs and preserves guest checkout state, local refs, other remote refs, and
  remote configuration, including an existing configured remote named `host`.
- [x] With zero host local branches, the import creates/copies no bundle and
  atomically deletes all reserved `host/*` refs while preserving unrelated
  refs, checkout state, and configuration.
- [x] Running state remains running. Originally stopped state is restored when
  the one provider stop succeeds; stop failure retains outbound and inbound
  facts, then yields a runtime-state-uncertain result that admits the sandbox
  may remain running. No path adds a stop retry loop, new timeout,
  remove/recreate behavior, or rollback/recovery machinery.
- [x] Host temporary artifacts are always removed. Guest cleanup is attempted
  when reachable, and cleanup failure after successful refs is not reported as
  a synchronization failure.

**Validation:**
```bash
uv run --extra test pytest -q tests/unit/test_git_return.py tests/unit/test_microsandbox_backend.py tests/contract/test_git_return_transport.py
```

**depends-on:** none

---

### Group 2: CLI command and safe user contract

**Goal:** Make the live bidirectional exchange discoverable and safely
invokable through one selector-based command.

**Deliverables:**
1. `sbx sync SELECTOR` parsing, help, selector resolution, and isolated-state
   validation.
2. Fixed full-success, outbound-only partial-success, failure, and
   runtime-state-uncertain reporting with no raw guest or provider diagnostics;
   combined failures preserve all direction facts before runtime uncertainty.
3. CLI and transport contract tests including invalid target classes and
   completed-direction reporting.

**Acceptance Criteria:**
- [x] The command accepts exactly one selector and never forwards `sync` as a
  native Microsandbox command.
- [x] Successful output identifies both the sandbox-owned host `sbx*/*`
  destination and guest `host/*` source. If inbound fails after outbound, fixed
  output says publication completed, import did not, published refs were
  retained, and retry is safe.
- [x] If outbound fetch succeeds but later pruning fails, fixed output says
  outbound may be partial, inbound was skipped, and retry converges. If inbound
  and restore-stop both fail, output retains outbound completion and inbound
  failure before stating runtime uncertainty; every such result is nonzero.
- [x] Restoration failure identifies runtime state as uncertain and says the
  sandbox may remain running. Host/provider diagnostic suppression is a UX
  contract; guest-controlled output is never reflected as a boundary rule.
- [x] Existing automatic lifecycle synchronization continues to call the same
  outbound engine and shares generation-level serialization with explicit sync.

**Validation:**
```bash
uv run --extra test pytest -q tests/unit/test_sbx_compat.py tests/test_cli_contract.py tests/contract
```

**depends-on:** Group 1

---

### Group 3: Documentation, version, and regression gates

**Goal:** Ship the feature as a documented pre-1.0 minor release with repository
gates passing.

**Deliverables:**
1. README and man-page source workflow documentation.
2. `pyproject.toml` version `0.11.0` and synchronized generated package metadata
   if this repository tracks it.
3. Full deterministic test and packaging checks.

**Acceptance Criteria:**
- [x] Documentation says one invocation publishes outbound first and then
  imports inbound, explains non-atomic partial success and safe retry, reserves
  guest `host/*`, states no merge/checkout occurs, and documents bounded
  stopped-state uncertainty.
- [x] All package version claims agree on `0.11.0`.
- [x] The repository's full non-opt-in test suite passes.

**Validation:**
```bash
uv run --extra test pytest -q
```

**depends-on:** Group 2

---

### Group 4: Final review

**Goal:** Independently verify the complete implementation against this wish.

**Deliverables:**
1. A SHIP/FIX-FIRST/BLOCKED verdict with file-and-line evidence.
2. A read-only evidence handoff for any actionable correctness, scope, or
   threat-model gaps; an engineer/fixer owns changes and an independent reviewer
   performs the subsequent rereview.

**Acceptance Criteria:**
- [x] The final verdict is SHIP with no unresolved high- or medium-severity gap.

**Validation:**
```bash
uv run git diff --check main...HEAD
uv run --extra test pytest -q
```

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] A single sync from a running sandbox with a dirty worktree publishes a
  guest branch into its existing host `sbx*/*` namespace and imports a new host
  commit as `host/main`; neither checkout changes, and each side can later
  choose to merge.
- [x] Guest and host branch rewrites/deletions are force/pruned only in their
  respective owned destinations. The entire reserved guest `host/*` namespace
  is replaced, while `.git/config`, configured remotes, other refs, local
  branches, index, and worktree remain unchanged.
- [x] An injected inbound failure after outbound success leaves published host
  refs visible, reports partial success, returns nonzero, and a second sync
  converges both namespaces without rollback state.
- [x] An injected failure in either outbound pruning step after atomic fetch
  reports that outbound may be partial, skips inbound, returns nonzero, leaves
  no rollback state, and a second sync converges.
- [x] A host repository with zero local branches takes no bundle-copy path and
  atomically removes all reserved guest `host/*` refs without changing other
  refs, `.git/config`, checkout, index, or worktree.
- [x] Concurrent explicit/lifecycle sync attempts serialize inspect/start, both
  Git directions, and restore-stop at the existing per-generation lock. Guest
  cleanup failure after successful refs remains success; host temporary
  cleanup always occurs.
- [x] Running, stopped-restored, and provider-stop-failure cases prove the
  one-attempt runtime-state-uncertain/may-remain-running contract, including
  combined inbound plus restore-stop failure retaining outbound completion,
  inbound failure, and runtime uncertainty.
- [x] Existing run/exec/stop/rm behavior and automatic guest branch return pass
  their regression suites.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Full bundles may be expensive for very large repositories. | Medium | Keep the first version conventional and measure real copy cost; add negotiated streaming only after evidence. |
| A concurrent guest Git operation may hold ref or object locks. | Medium | Rely on Git locking and make the inbound namespace update atomic; if it fails after outbound publication, report partial completion and safe retry without killing or pausing guest workloads. |
| Guest code can race with or alter the temporary guest bundle. | Low | Use an unpredictable path only to reduce accidental collisions, plus fixed argv, Git's object validation, bounded output, and cleanup; the resulting effects remain inside the untrusted guest boundary, and the name is not a security control. |
| A host branch changes while the bundle is created. | Low | Git bundle records a valid ref/object snapshot at command time; a later explicit sync refreshes newer state. |
| Provider failure prevents stopping an originally stopped sandbox. | Medium | Make one provider-stop call with existing lifecycle limits, retain all Git outcomes, return fixed runtime-state-uncertain guidance that the sandbox may remain running, and do not add a retry loop, new wall timeout, daemon, or recovery state. |

---

## Execution Amendment

The approved inbound design named atomic `git fetch --prune` into
`refs/remotes/host/*`. Execution review proved that guest-controlled symbolic
refs beneath that namespace can make ordinary fetch destination updates
dereference into guest local branches. The safe implementation therefore uses
standard `git bundle unbundle` only to import trusted host objects, then wholly
replaces the reserved namespace through one hook-disabled
`git update-ref --no-deref --stdin` transaction. This keeps the same temporary
bundle, owned namespace, atomic ref replacement, and no-checkout contract while
closing the guest symbolic-ref boundary; it adds no persistent state, protocol,
or recovery mechanism.

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-26T05:24:32Z

- **Verdict:** **FIX-FIRST**
- **Evidence:** The plan described inbound-only sync and unconditional stopped
  restoration, used unsupported test commands, and did not define the
  clarified outbound-first two-direction contract.
- **Gaps:** Make one invocation reuse `synchronize_generation` outbound before
  inbound under generation-level serialization; document non-atomic retained
  outbound publication and safe retry; make stopped restoration bounded and
  best effort; reserve and wholly replace guest `refs/remotes/host/*` without
  remote-config changes; guarantee host temp cleanup while guest cleanup is
  best effort; distinguish trusted-host diagnostic suppression from guest
  output safety; update QA/docs/reporting and use
  `uv run --extra test pytest`.

### Plan rereview — 2026-07-26T05:39:38Z

- **Verdict:** **FIX-FIRST**
- **Evidence:** The rereview found that shipped outbound fetch is atomic but
  later pruning is separate, Git cannot create an empty bundle, stopped-state
  lifecycle operations were outside the stated lock boundary, and combined
  inbound/restoration failures had no lossless reporting precedence.
- **Gaps:** State the possibly partial outbound-prune outcome and retry tests;
  add the zero-host-branches atomic deletion path; expand the one existing
  generation lock across inspect/start, both directions, and restore-stop;
  define one-attempt restoration and combined outcome precedence; make final
  review read-only; describe random guest names only as collision avoidance;
  and record why this shipped-path extension needs no separate brainstorm.

### Plan rereview — 2026-07-26T05:50:07Z

- **Verdict:** **SHIP**
- **Target:** commit `28de6888628d3038573757a8080b69f5767b2eef`
- **Artifact SHA-256:** `54085ecbf4c7d09882bbec7c5e9510f2a69e50b76ae3b6896345eca274d883e9`
- **Evidence:** `git diff --check main...HEAD` and
  `git diff --check HEAD^ HEAD` passed. The reviewer verified the direct-wish
  rationale, outbound partial-prune and retry contract, zero-host-branch path,
  full explicit-sync lifecycle lock boundary, reserved guest `host/*`
  namespace, combined failure precedence, one-attempt restoration, read-only
  review ownership, runnable `uv` validation commands, scope discipline, and
  the `0.9.0` version policy.
- **Severity-tagged gaps:** none.

### Group 1 execution review — 2026-07-26T06:28:28Z

- **Verdict:** **FIX-FIRST**
- **Target:** commit `5f716c63eda444044fe30844cafdfe873ccef325`
- **Evidence:** `git diff --check main...HEAD` and
  `git diff --check 5f716c6^ 5f716c6` passed. Twelve new focused cases passed;
  the exact assigned unit command reproduced the same three pre-existing
  PID-1 zombie-reaping failures before and after the change.
- **CRITICAL gap:** Guest symbolic refs beneath reserved `host/*` could redirect
  nonempty inbound fetch updates or zero-host deletion into guest local
  branches. Import objects without destination updates, then wholly replace the
  reserved namespace through one no-dereference ref transaction; cover matching
  and stale symbolic refs in both nonempty and empty-host cases.
- **HIGH gap:** The zero-host ref transaction did not disable
  `reference-transaction` hooks. Disable hooks for every reserved-namespace
  transaction and add a failing/side-effecting hook regression.
- **Advisory quality gaps carried into the fix:** Hold generation serialization
  through the actual managed `stop`/`rm` provider transition, correct the
  composite-outcome reporting type, derive runtime truth from locked
  inspection, and add production-seam/atomicity/convergence coverage.

### Group 1 execution rereview — 2026-07-26T06:52:14Z

- **Verdict:** **SHIP**
- **Target:** commit `1b61b25db5a0ad50d1c4dbb44660a99ba467eb0e`
- **Evidence:** The rereview verified object-only bundle import followed by one
  hook-disabled, no-dereference atomic transaction; matching and stale symbolic
  ref safety; hook suppression; non-fast-forward replacement; ref-lock
  atomicity; outbound partial retry convergence; lifecycle locks through actual
  provider transitions; locked status truth; and distinct composite outcome
  reporting. `git diff --check main...HEAD` and
  `git diff --check 5f716c6..HEAD` passed. Supplied exact-tree results were 249
  targeted passes plus the same three pre-existing PID-1 zombie failures.
- **Severity-tagged governing gaps:** none.
- **Quality FIX-FIRST follow-up:** Architecture review found that refreshed
  state must be proven to match the initially locked generation to prevent an
  rm/recreate lock-inode ABA, and multi-target lifecycle locks require
  deterministic canonical-name acquisition to prevent AB/BA deadlock. QA also
  requested direct inbound retry convergence and stronger provider/reporter
  dispatch coverage.

### Group 1 quality rereview — 2026-07-26T07:12:44Z

- **Verdict:** **SHIP** (governing execution and architecture)
- **Target:** commit `5cfd7e8cd5b108809192ef6c1c6d2f6603eaa8f9`
- **Evidence:** The rereview verified exact locked-generation comparison,
  replacement-generation rejection, validated removal cleanup, canonical
  multi-target lock acquisition with preserved provider/report order, real
  lock retention through stop/remove cleanup, inbound retry orchestration,
  distinct reporters, and live sync during an active long-running exec.
  Read-only diff/AST checks passed; supplied execution evidence reported 258
  passes plus the same three known deselections and nine new focused passes.
- **Severity-tagged governing/architecture gaps:** none.
- **QA FIX-FIRST final loop:** Add a real temporary-repository test proving that
  one failed inbound attempt retains actual completed outbound refs and a
  second attempt converges both owned namespaces. Exercise the production
  generation comparator and remove the real-lock test's thread-scheduling
  false-positive window with an acquisition-attempt barrier.

### Group 1 final execution rereview — 2026-07-26

- **Verdict:** **SHIP**
- **Target:** commit `5ac26db7868a0cbd536561c37c48dc5db2685dae`
- **Evidence:** The final test-only candidate proves real-repository outbound
  publication retention after a one-shot inbound failure and convergence of
  both owned namespaces on retry. It directly owns every production generation
  comparator field and uses a deterministic real-lock acquisition barrier
  through provider stop/remove and removal cleanup. `git diff --check` passed.
  Supplied exact-tree validation was 259 passes and the same three pre-feature
  PID-1 zombie-process test failures; blame traces those tests to `01c4a5ec`.
- **Severity-tagged governing, architecture, and QA gaps:** none.

### Group 1 integration validation — 2026-07-26

- **Integrated tip:** `aeb59fd`
- **Validation:** The literal group command reproduced only the same three
  pre-feature `/proc/<pid>` zombie assertions (`259 passed, 3 failed`). Running
  the identical suite beneath the available subreaper with
  `tini -s -- uv run --extra test pytest -q tests/unit/test_git_return.py
  tests/unit/test_microsandbox_backend.py` passed all **262** tests in 11.22s.
- **Conclusion:** Group 1 is integrated and green; the raw-container failures
  are PID-1 reaping behavior, not feature regressions.

### Group 2 execution review — 2026-07-26T08:00:37Z

- **Verdict:** **FIX-FIRST**
- **Target:** commit `f79f149efb3ecb46d680ef24cb2fae16cccf9e25`
- **Evidence:** The assigned compatibility/contract command passed 286 tests
  and the backend regression suite passed 168 tests; diff checks passed.
- **HIGH gaps:** Reject `/` instead of allowing the all-sandbox sentinel to
  select a sole target. Suppress raw stdout/stderr for every nonzero provider
  list, inspect, or version-probe failure reached by explicit sync.
- **MEDIUM/DX/QA gaps:** Add safe retry/convergence guidance for partial
  outbound publication; preserve existing directory selector semantics while
  still requiring exactly one sandbox; make sync help explain committed-only
  ref exchange, no automatic merge/checkout, manual `host/<branch>` merge,
  partial outcomes, and runtime uncertainty; and add a real `main()` combined
  inbound/restoration-failure test owning ordered facts and exit status.

### Group 2 execution rereview — 2026-07-26

- **Verdict:** **FIX-FIRST**
- **Target:** commit `5af928aea92393b945dffb13b5bc638cafc8a245`
- **Evidence:** `/` rejection, exact/fragment/directory selection, no native
  forwarding, partial retry guidance, routed help, nonzero provider-result
  suppression, and real combined failure reporting were verified. Supplied
  validation passed 310 Group 2, 168 backend, and 75 sync-focused tests.
- **HIGH gap:** The sync-safe runner wrapper obscured the real
  `subprocess.run` identity, bypassing the bounded guest copy/exec path, and
  converted guest cleanup failure into an uncaught `InfrastructureFailure`
  before host cleanup. Preserve the original bounded runner for inbound
  operations and keep guest cleanup best effort/host cleanup attempted.
- **MEDIUM gaps:** Mask `OSError`/`ValueError` provider exception text as well as
  nonzero process output; add real-main completed/completed/uncertain and
  partial/skipped/uncertain rows; keep command help and selector recovery
  guidance actionable.

### Group 2 quality rereview — 2026-07-26

- **Verdict:** **SHIP** (governing execution and QA)
- **Target:** commit `aa54a5d80b97c0433b2daebd1abf75d9744f3943`
- **Evidence:** The provider-safe wrapper is limited to lifecycle/discovery
  operations; guest copy/exec/remove retain the original bounded runner.
  Production-default tests prove best-effort guest cleanup with host cleanup,
  bounded overflow, provider exception suppression, and real-main restoration
  matrix ordering. Supplied validation passed 310 Group 2, 168 backend, and 91
  sync-focused tests; diff checks passed.
- **Severity-tagged governing/QA gaps:** none.
- **Final DX follow-up:** Recovery guidance should use global `sbx ls /` for
  exact-name discovery rather than directory-scoped plain `sbx ls`, and a fully
  failed outbound leg should still state that retry is safe.

### Group 2 final execution rereview — 2026-07-26

- **Verdict:** **SHIP**
- **Target:** commit `3b2523272458a62470bcbec0963d009ff056f637`
- **Evidence:** Governing, QA, and DX rereviews verified global inventory
  recovery via `sbx ls /`, safe retry guidance for failed/partial publication,
  both-side merge help, exact/fragment/directory selection, provider exception
  suppression, bounded original guest runner behavior, best-effort guest
  cleanup, outcome ordering, and no native sync forwarding. Diff checks passed;
  supplied exact-tree validation passed 310 Group 2, 168 backend, and 18 final
  focused tests.
- **Severity-tagged governing, QA, and DX gaps:** none.

### Group 2 integration validation — 2026-07-26

- **Integrated tip:** `50e406b`
- **Validation:** The exact Group 2 command passed **328** tests on the combined
  tree, and `uv run --extra test pytest -q
  tests/unit/test_microsandbox_backend.py` passed **168** tests.
- **Conclusion:** Group 2 is integrated and green.

### Group 3 execution review — 2026-07-26

- **Verdict:** **FIX-FIRST**
- **Target:** commit `27fc25a5e5b5d323e78599dd98150eb96b35c6c2`
- **Evidence:** Documentation/code claims, `0.9.0` metadata, the exact
  architecture assertion, man rendering, focused checks, and the full
  subreaper suite (`891 passed, 10 skipped`) were verified.
- **HIGH gap:** Host manual examples used literal `sbx*/branch`, but Git does
  not expand `*` inside a revision. Show a valid concrete ref such as
  `sbx/main` and tell users to substitute the exact printed allocated prefix.
- **MEDIUM DX/QA gaps:** Runtime stale-snapshot guidance must point to
  `sbx sync` for committed branch exchange and reserve relaunch for data sync
  intentionally does not transfer; say **existing** launch directory; add
  source-of-truth tests for pyproject/wheel/man `0.9.0` agreement and top-level
  `sync` discoverability in source and installed-wheel help.

### Group 3 execution rereview — 2026-07-26

- **Verdict:** **FIX-FIRST**
- **Target:** commit `1d83d37bbc6e609aed7067976069acf23859bbac`
- **Evidence:** README, manual, stale-snapshot guidance, concrete allocated-ref
  examples, installed help, and `0.9.0` source-of-truth gates were corrected.
  Supplied exact-tree validation passed **346** focused tests and the full
  subreaper suite passed **892** tests with **10** skips.
- **HIGH gap:** Two new release tests imported Python 3.11-only `tomllib`,
  causing collection failure on the supported Python 3.10 CI lane.

### Group 3 final execution rereview — 2026-07-26

- **Verdict:** **SHIP**
- **Target:** commit `042ba9c45e0f6d4a1002744d475cd8402fbcb3ad`
- **Evidence:** The corrective diff changes only the two release-test imports
  to use the already declared `setuptools>=64` pyproject loader. Python 3.10
  collected all **20** focused cases, passed **19** with only the environment's
  pre-existing nested-venv smoke test deselected, and the current interpreter
  passed all **20**. Version comparisons remain anchored to
  `pyproject.toml`; corrective and cumulative diff checks passed.
- **Severity-tagged gaps:** none.

### Group 3 integration validation — 2026-07-26

- **Integrated tip:** `1a56a57`
- **Validation:** The combined tree passed all **346** focused documentation,
  CLI, packaging, and architecture tests. The full subreaper suite passed
  **892** tests with **10** expected opt-in skips in 59.95 seconds.
  `git diff --check`, Python compilation, and manual rendering also passed.
- **Conclusion:** Group 3 is integrated and green.

### Current-main rebase validation — 2026-07-26

- **Rebased onto:** `51594c9e9058184f7fb81c4db9f35af2757376d3`
- **Candidate tip:** `735ccbcb161e8f218d7d10c4fc23da96a7ea7c6d`
- **Integration:** Conflict resolution preserves current main's workload
  admission, inventory, and removal locks together with canonical sync lock
  ordering, same-generation validation, dirty-baseline publication, and
  partial-failure reporting. Because main already reports `0.10.0`, the
  feature's pre-1.0 minor release is now `0.11.0`.
- **Validation:** The affected combined suite passed **710** tests. The full
  subreaper suite passed **1001** tests with **10** expected opt-in skips;
  `git diff --check` passed and the worktree was clean.

### Group 4 final review — 2026-07-26

- **Verdict:** **FIX-FIRST**
- **Target:** commit `ac2a13a0346d15495f17187f493436b3cb03850c`
- **HIGH gap:** Generation synchronization lock entry/exit errors could escape
  the CLI as raw `GitWorkspaceError` instead of the bounded lifecycle failure
  contract shared by explicit sync, stop, and removal.
- **Other governing gaps:** none. The reviewer verified the bundle/ref
  transaction, generation ABA protection, canonical lock ordering, active
  workload continuity, selector/output contract, documentation, and `0.11.0`.

### Group 4 final rereview — 2026-07-26

- **Verdict:** **SHIP**
- **Target:** commit `6399bbd9ce51af12db867f76f703c9307631fb9f`
- **Evidence:** The production lifecycle hook now converts `OSError`,
  `ValueError`, and `GitWorkspaceError` raised during real lock entry or exit
  into one fixed `InfrastructureFailure`. A real-main **18**-case matrix covers
  sync, stop, and removal across both phases and all three exception classes.
  The CLI contract passed **192** tests, the backend passed **191**, corrective
  and aggregate diff checks passed, and the worktree was clean.
- **Severity-tagged gaps:** none.

### Final candidate validation — 2026-07-26

- **Integrated tip:** `b31a662`
- **Validation:** The merged final candidate passed **383** CLI/lifecycle
  tests and the complete subreaper suite passed **1019** tests with **10**
  expected opt-in skips in 68.35 seconds. Aggregate diff checks, Python
  compilation, manual rendering, and `0.11.0` source metadata checks passed.
- **Conclusion:** Every success, group, and QA criterion is proven; the final
  candidate is clean and ready for fast-forward integration.

### Mainline integration — 2026-07-26

- **Fast-forwarded main to:** `2d5e542`
- **Evidence:** Local `main` was clean and the validated topic branch was a
  direct descendant, so integration completed with `git merge --ff-only`.
- **Conclusion:** The reviewed and fully tested `0.11.0` feature is shipped on
  local `main`.

---

## Files to Create/Modify

```
.genie/wishes/live-host-git-sync/WISH.md
pyproject.toml
src/libresbx/git_return.py
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
src/libresbx/cli.py
README.md
sbx.1
tests/unit/test_git_return.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_sbx_compat.py
tests/test_cli_contract.py
tests/test_docs.py
tests/contract/test_git_return_transport.py
```
