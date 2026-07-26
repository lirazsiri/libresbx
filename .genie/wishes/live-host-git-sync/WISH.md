# Wish: Exchange committed Git work with a live isolated sandbox

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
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

## Scope

### IN

- Add `sbx sync SELECTOR` to the compatibility CLI and command help. Resolve
  `SELECTOR` with the existing sandbox selector rules and require exactly one
  managed isolated Git sandbox.
- Run both directions in one invocation, in a fixed outbound-first order. Reuse
  and extend the existing `synchronize_generation` orchestration so the
  explicit call requests an inbound phase after its current guest-to-host
  publication while automatic lifecycle callers remain outbound-only. Hold its
  generation lock once across both explicit phases; do not nest/reacquire it or
  create a second outbound transport, namespace, or result model.
- Read the trusted source repository path from the sandbox's validated
  generation state. Create a temporary standard Git bundle containing current
  host `refs/heads/*`, copy it into the existing guest, and fetch it with a
  force/prune wildcard refspec into `refs/remotes/host/*`.
- Run guest Git with fixed arguments that disable hooks, tags, submodules,
  `FETCH_HEAD`, automatic maintenance, and unrelated ref updates. Use Git's
  atomic ref update so an inbound failure does not partially update `host/*`.
  Reserve all of `refs/remotes/host/*` for LibreSBX and wholly replace it on
  every successful import, including pruning guest-created entries, while
  leaving `.git/config` and all remote configuration unchanged.
- Serialize the complete outbound-then-inbound operation under the existing
  generation-level synchronization orchestration. The two directions are not
  one atomic transaction: if outbound succeeds and inbound fails, retain and
  report the completed host publication, return nonzero, and make a retry safe
  by force/pruning each owned namespace to the then-current branch sets.
- Preserve the sandbox instance. A running sandbox stays running. A stopped
  sandbox may be started for sync; afterward, attempt to stop it on every
  success/failure path. Restoration is best effort and bounded: if the provider
  stop cannot be confirmed, return bounded host-generated guidance that runtime
  state is uncertain and the sandbox may remain running.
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
  version from `0.8.3` to `0.9.0` for the user-visible feature.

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
| 2 | Extend `synchronize_generation` so explicit sync requests inbound after its existing outbound publication while automatic callers retain outbound-only behavior; hold its generation lock once across both explicit phases. | This preserves the shipped outbound boundary, avoids nested lock acquisition, makes ordering deterministic, and prevents explicit sync from racing the existing lifecycle path. |
| 3 | Import host local branches into the reserved guest `refs/remotes/host/*` namespace without configuring a remote. | `host/<branch>` is a conventional manual merge source. Reserving and wholly replacing the namespace gives force-update and deletion semantics while leaving local branches, checkout state, and remote configuration untouched. |
| 4 | Transport one temporary standard Git bundle through Microsandbox copy. | Git bundle and the provider's existing copy/exec primitives are off-the-shelf, work with a live VM, and avoid a daemon, mounted host path, custom protocol, or sandbox recycle. |
| 5 | Make each direction atomic only within its owned ref namespace, not across directions. | A completed outbound publication remains useful and truthful if inbound fails. Fixed partial-success reporting plus force/prune replacement makes retry safe without rollback or recovery machinery. |
| 6 | Restore an originally stopped sandbox on a bounded best-effort basis. | Provider failure can prevent confirmation. Reporting that state is uncertain and the sandbox may remain running is truthful; unbounded retries or a lifecycle recovery subsystem are out of scope. |
| 7 | Guarantee host temporary cleanup and make guest temporary cleanup best effort. | Host cleanup is trusted and locally controllable. A guest cleanup failure after successful ref updates must not turn successful exchange into a misleading failure. |
| 8 | Treat the host repository as trusted and guest state/output as untrusted. | Suppressing trusted host/provider detail is UX; never reflecting guest-originated diagnostics is the actual host boundary control. |

## Simplicity Case

- **Simplest complete design:** One explicit command runs the existing outbound
  `synchronize_generation`, then creates one temporary Git bundle from trusted
  host branches, copies it into the existing guest, and fetches it into the
  reserved `refs/remotes/host/*` namespace with one fixed refspec.
- **Added machinery:** A random temporary guest path prevents accidental
  collisions; bounded best-effort runtime-status restoration supports stopped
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

- [ ] One `sbx sync NAME` invocation against a running managed isolated Git
  sandbox first publishes guest `refs/heads/*` through the existing
  `synchronize_generation` mechanism into its allocated host `sbx*/*`
  namespace, then makes current host `refs/heads/*` visible as guest
  `host/<branch>`, without changing guest or host local branch tips, guest
  `HEAD`, index, working-tree files, or running processes.
- [ ] Force updates and deletions are mirrored in both owned namespaces. A
  successful inbound import wholly replaces reserved
  `refs/remotes/host/*`, including deletion of guest-created entries there,
  while guest local branches, tags, `.git/config`, configured remotes, and
  every other remote-tracking namespace remain byte-for-byte or ref-for-ref
  unchanged as applicable.
- [ ] Outbound and inbound ref updates are each atomic within their namespace,
  but the overall invocation is explicitly non-atomic. If outbound publication
  succeeds and bundle creation, copy, or guest fetch fails, the command returns
  nonzero, reports that outbound completed and inbound did not, retains the
  published `sbx*/*` refs, and a retry converges safely without rollback.
- [ ] The complete two-direction operation is serialized with the existing
  generation-level synchronization path, so explicit sync cannot interleave
  with lifecycle `synchronize_generation`.
- [ ] A stopped sandbox is temporarily started and a bounded stop is attempted
  on every completion path. If restoration succeeds it is stopped; if provider
  restoration fails, the command reports that runtime state is uncertain and
  the sandbox may remain running. No code path removes or recreates the
  sandbox, loops indefinitely, or creates rollback/recovery state.
- [ ] Host temporary bundle removal is guaranteed on success and failure. Guest
  temporary removal is attempted wherever the provider remains reachable, but
  its failure after successful refs does not change success into failure or
  obscure which directions completed.
- [ ] `sbx sync` rejects missing, ambiguous, live-mounted, unmanaged, and
  non-Git targets with bounded host-generated guidance.
- [ ] Help, README, and man-page source describe `sbx sync SELECTOR` and the
  outbound-then-inbound order, non-atomic partial-success/retry contract,
  reserved guest `host/*` namespace, manual merge workflow on both sides, and
  stopped-state uncertainty; package metadata reports `0.9.0`.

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
| 4 | reviewer | 1 — deterministic aggregate review | `reviewer` / high | Review the complete diff against the wish and project threat model. |

## Execution Groups

### Group 1: Bidirectional synchronization and runtime preservation

**Goal:** Publish guest commits through the existing outbound path, then refresh
the reserved guest host-ref namespace through existing provider primitives,
without changing the sandbox instance or either checkout.

**Deliverables:**
1. A minimal extension of `synchronize_generation` that holds its existing
   generation lock once, performs its existing outbound publication first, and
   runs an explicitly requested inbound phase only after outbound succeeds;
   existing automatic callers retain outbound-only behavior.
2. A host-side temporary bundle builder for current trusted `refs/heads/*` and
   a fixed guest fetch that atomically force/prunes and wholly replaces only
   `refs/remotes/host/*`, without changing remote configuration.
3. Structured cleanup that guarantees host temporary removal, attempts guest
   cleanup without invalidating completed refs, and bounded best-effort stopped
   runtime restoration.
4. Focused tests for both ref directions, ordering/serialization, dirty
   worktrees, runtime continuity/uncertainty, retry, cleanup, and every
   operational failure boundary.

**Acceptance Criteria:**
- [ ] One held generation-level orchestration runs the existing outbound
  publication before inbound; outbound failure skips inbound, while inbound
  failure retains outbound results and retry force/prunes safely.
- [ ] The import writes only object data and the wholly replaced reserved
  `refs/remotes/host/*` namespace. It prunes deleted or guest-created `host/*`
  refs and preserves guest checkout state, local refs, other remote refs, and
  remote configuration, including an existing configured remote named `host`.
- [ ] Running state remains running. Originally stopped state is restored when
  provider stop succeeds; bounded stop failure yields a runtime-state-uncertain
  result that admits the sandbox may remain running. No path removes/recreates
  the sandbox or adds rollback/recovery machinery.
- [ ] Host temporary artifacts are always removed. Guest cleanup is attempted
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
   runtime-state-uncertain reporting with no raw guest or provider diagnostics.
3. CLI and transport contract tests including invalid target classes and
   completed-direction reporting.

**Acceptance Criteria:**
- [ ] The command accepts exactly one selector and never forwards `sync` as a
  native Microsandbox command.
- [ ] Successful output identifies both the sandbox-owned host `sbx*/*`
  destination and guest `host/*` source. If inbound fails after outbound, fixed
  output says publication completed, import did not, published refs were
  retained, and retry is safe.
- [ ] Restoration failure identifies runtime state as uncertain and says the
  sandbox may remain running. Host/provider diagnostic suppression is a UX
  contract; guest-controlled output is never reflected as a boundary rule.
- [ ] Existing automatic lifecycle synchronization continues to call the same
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
2. `pyproject.toml` version `0.9.0` and synchronized generated package metadata
   if this repository tracks it.
3. Full deterministic test and packaging checks.

**Acceptance Criteria:**
- [ ] Documentation says one invocation publishes outbound first and then
  imports inbound, explains non-atomic partial success and safe retry, reserves
  guest `host/*`, states no merge/checkout occurs, and documents bounded
  stopped-state uncertainty.
- [ ] All package version claims agree on `0.9.0`.
- [ ] The repository's full non-opt-in test suite passes.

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
2. Fix loops for any actionable correctness, scope, or threat-model gaps.

**Acceptance Criteria:**
- [ ] The final verdict is SHIP with no unresolved high- or medium-severity gap.

**Validation:**
```bash
git diff --check main...HEAD
uv run --extra test pytest -q
```

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] A single sync from a running sandbox with a dirty worktree publishes a
  guest branch into its existing host `sbx*/*` namespace and imports a new host
  commit as `host/main`; neither checkout changes, and each side can later
  choose to merge.
- [ ] Guest and host branch rewrites/deletions are force/pruned only in their
  respective owned destinations. The entire reserved guest `host/*` namespace
  is replaced, while `.git/config`, configured remotes, other refs, local
  branches, index, and worktree remain unchanged.
- [ ] An injected inbound failure after outbound success leaves published host
  refs visible, reports partial success, returns nonzero, and a second sync
  converges both namespaces without rollback state.
- [ ] Concurrent explicit/lifecycle sync attempts serialize at generation
  level. Guest cleanup failure after successful refs remains success; host
  temporary cleanup always occurs.
- [ ] Running, stopped-restored, and provider-stop-failure cases prove the
  bounded runtime-state-uncertain/may-remain-running contract.
- [ ] Existing run/exec/stop/rm behavior and automatic guest branch return pass
  their regression suites.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Full bundles may be expensive for very large repositories. | Medium | Keep the first version conventional and measure real copy cost; add negotiated streaming only after evidence. |
| A concurrent guest Git operation may hold ref or object locks. | Medium | Rely on Git locking and make the inbound namespace update atomic; if it fails after outbound publication, report partial completion and safe retry without killing or pausing guest workloads. |
| Guest code can race with or alter the temporary guest bundle. | Low | Use an unpredictable path, fixed argv, Git's object validation, bounded output, and cleanup; the resulting effects remain inside the untrusted guest boundary. |
| A host branch changes while the bundle is created. | Low | Git bundle records a valid ref/object snapshot at command time; a later explicit sync refreshes newer state. |
| Provider failure prevents stopping an originally stopped sandbox. | Medium | Bound the restoration attempt, return fixed runtime-state-uncertain guidance that the sandbox may remain running, and do not add retry daemons or recovery state. |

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
