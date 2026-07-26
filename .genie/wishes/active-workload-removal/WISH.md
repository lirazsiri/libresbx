# Wish: Protect active workloads from accidental removal

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
| **Slug** | `active-workload-removal` |
| **Date** | 2026-07-26 |
| **Author** | Codex with user direction |
| **Appetite** | medium |
| **Branch** | `feature/active-workload-removal` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish; the behavior was already investigated and the user explicitly selected this lifecycle contract, so a separate brainstorm would repeat settled discovery._ |

## Summary

Prevent ordinary `sbx rm` from stopping and deleting a sandbox while a
LibreSBX-managed workload is still executing. Preserve explicit emergency
cleanup through `sbx rm --force`, with deterministic cancellation, final Git
synchronization, removal ordering, and diagnostics for the interrupted client.

## Scope

### IN

- Hold trusted host-side advisory admission and workload leases for each
  sandbox across managed workload execution and every sandbox-touching
  post-workload action.
- Make unforced removal fail before synchronization or provider mutation when
  any selected sandbox has an active LibreSBX workload.
- Make forced removal stop all busy selected running sandboxes before waiting
  for any busy workload lease, then acquire every workload lease, perform the
  existing final synchronization, and remove.
- Cover managed runs, compatibility `exec`, isolated and live workspace modes,
  multi-match selectors, user-facing diagnostics, documentation, and the
  required `0.x` feature version bump.

### OUT

- A daemon, PID registry, heartbeat protocol, provider replacement, or guest
  cooperation.
- Preservation of uncommitted guest filesystem changes after forced removal;
  documentation must state that only committed Git refs can be returned.
- Changes to provider-native workloads started outside LibreSBX, because no
  trusted LibreSBX lease exists for those executions.
- General serialization of non-removal lifecycle commands or a new recovery
  framework.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use two advisory `flock` files per validated sandbox name in LibreSBX's existing private host state: an admission gate and a workload lease. | The host is trusted, all participating actors are LibreSBX processes, and off-the-shelf kernel locks give crash-safe release. The short admission lock closes the workload check-to-remove race without owner metadata, a daemon, or persistent recovery state. |
| 2 | A workload briefly holds the admission gate shared while acquiring the workload lease shared, then releases the gate and retains the workload lease through all sandbox-touching cleanup. A remover acquires every selected admission gate exclusive in sorted name order and holds them through the complete operation. | Once the remover owns the gates, no new workload can enter while leases are checked, waited on, synchronized, or removed. Existing concurrent workloads remain supported by shared workload leases. |
| 3 | Unforced removal acquires all admission gates, tries every workload lease exclusive without blocking, and aborts before synchronization or provider mutation if any lease is busy. | The remover can release any exclusive workload leases already obtained and all gates with no target mutation, so a busy later target cannot produce partial lifecycle effects. |
| 4 | Forced removal acquires all admission gates, probes every workload lease non-blockingly, inspects every busy target, and stops every busy target reported `Running` before blocking on any busy lease. It then waits for and acquires all workload leases in sorted name order. | Stopping all active provider executions first lets their host clients unwind without deadlocking behind an earlier wait. Synchronization/removal begins only after every selected workload lease is exclusive. |
| 5 | Forced multi-target cancellation is not atomic: several running targets may be stopped before a later inspection or stop fails, although no synchronization or removal starts until every workload lease is exclusive. | This is the unavoidable emergency-cancellation boundary. The CLI and tests must distinguish it from the stronger unforced no-mutation guarantee. |
| 6 | After a provider workload returns interrupted or nonzero, its holder probes the admission gate non-blockingly. If removal holds the gate, it prints `Sandbox '<name>' workload ended while removal was pending; final Git synchronization is being completed by the removing process.` and delegates final sync and autostop to the remover while preserving the provider exit code or signal. | Gate contention proves a removal is pending but, without extra durable state, does not precisely attribute the provider result to `--force`; the diagnostic therefore says `removal`, not `forced removal`, and does not claim causation. |
| 7 | Acquire a managed session's workload lease inside `MicrosandboxSession`, after final create/reuse selection identifies the actual sandbox. Release it before retrying fallback selection, and let `session.close()` release the final selected lease only after normal sync and autostop, or after interruption detection/delegation. | Unused fallback candidate names never appear active, while the actual sandbox stays protected until all caller-owned sandbox-touching cleanup is finished. |
| 8 | Keep `--force` as both the multiple-match approval and active-workload cancellation approval. | It is the existing destructive opt-in and matches the user's requested emergency-cleanup UX without adding another flag. Documentation must describe both effects. |

## Simplicity Case

- **Simplest complete design:** Two kernel-managed lock files per validated
  sandbox name in the existing private state root. The admission gate closes
  new-entry races; the workload lease represents sandbox-touching ownership.
  The thin Microsandbox adapter retains provider stop/sync/remove behavior
  while opaque lifecycle hooks implement the host locks.
- **Added machinery:** One lock-directory property, a small `flock` helper for
  the two lock roles, and narrowly scoped lifecycle callbacks. Both lock roles
  are necessary: a workload lease alone cannot prevent new shared holders from
  entering between a removal probe and exclusive acquisition.
- **Deferred until measured:** Lease owner metadata, timeouts, UI inspection,
  provider-native workload discovery, and stale-process recovery beyond
  kernel-managed descriptor release. Adopt only if a concrete operational case
  cannot be diagnosed or recovered with the provider CLI.
- **Complexity removed:** No PID files, signals sent to host clients, daemon,
  polling, guest protocol, new state schema, migration, or compatibility path.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] A managed run and compatibility `exec` acquire the actual sandbox's
  shared workload lease under its shared admission gate, then retain the
  workload lease until normal synchronization and autostop finish, or until
  interruption detection delegates that work to a remover.
- [ ] `sbx rm SELECTOR` fails before Git synchronization, stop, removal, or
  state discard when a selected sandbox has an active lease.
- [ ] `sbx rm --force SELECTOR` gates every selected name, probes every workload
  lease, stops all busy targets inspected as `Running` before waiting on any
  busy lease, then acquires all workload leases in sorted order, synchronizes
  managed Git state, removes the sandboxes, and discards state only after
  successful removal.
- [ ] Idle running keepalive sandboxes remain removable without `--force`.
- [ ] Multi-match removal acquires admission gates and workload leases in
  deterministic name order. Unforced removal cannot mutate any target merely
  because a later target is busy; forced removal may stop multiple targets
  before a later inspection or stop failure, but never syncs or removes until
  every workload lease is exclusive.
- [ ] When an interrupted or nonzero workload observes removal holding its
  admission gate, managed run and compatibility `exec` emit the stable removal
  diagnostic, preserve provider exit/signal precedence, and skip their own
  final sync and autostop because the remover owns those actions.
- [ ] Public help and documentation describe both meanings of `--force`, the
  active-client interruption, and possible loss of uncommitted changes.
- [ ] `[project].version` advances from `0.8.3` to `0.9.0`.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5 — lifecycle routing (+2), stateful locking (+2), cross-layer behavior (+1 prior lifecycle rework) | `engineer-complex` / high | Implement leases, forced-removal ordering, tests, docs, and version bump as one coupled lifecycle contract. |

Complexity scoring rubric: score each group independently and record the total plus a short rationale in **Complexity**. Add:

- **+2** each for orchestration / agent-lifecycle / routing; cost / model / escalation; stateful work; subjective acceptance.
- **+1** each for multi-package work; OTel-label dependency; no deterministic test; prior rework; prompt-skill change; CI / release work.

Route the total in **Model** by portable role and reasoning effort: **0–1** →
`engineer-trivial` / low; **2–3** → `engineer-standard` / medium or high;
**4–6** → `engineer-complex` / high; **7+** → `engineer-complex` plus an
independent `final-gate` at the highest justified effort. Codex maps these to
the `genie_*` profiles; other runtimes use their matching native roles. Keep
model and effort in runtime session/agent configuration, never skill frontmatter.

## Execution Groups

### Group 1: Implement active-workload removal protection

**Goal:** Make sandbox removal mutually exclusive with active LibreSBX
workloads while preserving explicit forced cleanup and final Git return.

**Deliverables:**
1. Add validated per-sandbox admission-gate and workload-lease `flock` files to
   the existing host-state module and thread opaque lock callbacks through the
   lifecycle adapter.
2. For managed sessions, acquire only the actual create/reuse selection inside
   `MicrosandboxSession`, release before fallback recursion, and keep the final
   lease until `session.close()` after sync/autostop or
   interruption/delegation. Apply the same complete ownership boundary to
   compatibility `exec`.
3. Acquire all sorted removal admission gates before lifecycle preparation.
   For unforced removal, try all workload exclusives non-blockingly and abort
   without mutation if any are busy. For forced removal, probe all leases,
   inspect and stop every busy `Running` target before blocking, then acquire
   all workload exclusives in sorted order and continue through the existing
   sync/removal transaction.
4. Add deterministic unit/contract coverage, update help/README/manual, and
   bump the package version to `0.9.0`.

**Acceptance Criteria:**
- [ ] Lock safety, shared compatibility, exclusive contention, crash-safe
  descriptor cleanup, admission-before-workload acquisition, and deterministic
  multi-name ordering have unit tests.
- [ ] CLI contract tests prove no-sync/no-provider-mutation rejection,
  idle-unforced removal, all-forced-stops-before-any-wait ordering, the forced
  partial-cancellation boundary, and lease coverage through final sync and
  autostop.
- [ ] Managed run and compatibility `exec` contract tests prove the stable
  pending-removal diagnostic, final-sync/autostop delegation, and preservation
  of provider workload exit-code/signal precedence.
- [ ] Fallback contract tests prove the discarded candidate lease is released
  before retry and the unused fallback name is never leased.
- [ ] Existing removal failure recovery and workload exit precedence remain
  intact.
- [ ] Focused and complete deterministic suites pass.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_git_return.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py tests/unit/test_sbx_compat.py tests/test_docs.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] An active `sbx codex` cannot be removed by plain `sbx rm .`.
- [ ] `sbx rm . --force` interrupts that workload, waits for its client cleanup,
  returns its final committed refs when possible, and removes the sandbox.
- [ ] Idle keepalive removal, multi-match selector behavior, failed-sync
  preservation, and provider-native lifecycle behavior remain correct.
- [ ] A forced multi-target failure may leave earlier busy targets stopped, but
  leaves every target unsynchronized and unremoved until all leases are held.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Lock acquisition is placed too narrowly and releases before final sandbox-touching cleanup. | High | Assert contention from a second process during synchronization and autostop for run and exec paths; `session.close()` is the release boundary. |
| Forced removal blocks on one workload before stopping another. | High | Probe all leases first, inspect and stop every busy `Running` target, then wait for workload exclusives in sorted order; test with multiple coordinated holders. |
| A trusted host client remains wedged after provider stop. | High | Explicit `--force` may wait indefinitely because no timeout or recovery protocol is added. Document this accepted limitation and the manual `msb stop`/`msb rm` emergency alternative for operators willing to bypass LibreSBX final synchronization. |
| Forced multi-target inspection or stop fails after earlier targets were stopped. | High | Document and contract-test the non-atomic cancellation boundary; do not begin sync/removal until every workload lease is exclusive. |
| Admission-gate `flock` does not guarantee queued-writer fairness. | Medium | Workload admissions hold the gate only long enough to acquire a shared workload lease. Accept possible starvation under an extreme continuous admission stream rather than add a scheduler, daemon, or durable queue. |
| A fallback agent plan uses a different sandbox name from the initial plan. | Medium | Acquire inside `MicrosandboxSession` only after actual create/reuse selection; release the selected lease before fallback recursion and acquire the fallback only if it is actually selected. |
| A nonzero workload overlaps an unforced removal probe. | Medium | The diagnostic states only the observable fact that the workload ended while removal was pending; it does not claim that forced removal caused the provider result. |
| Forced removal loses uncommitted guest edits. | Medium | State this unavoidable destructive boundary in help and documentation; retain final committed-ref synchronization. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### 2026-07-26T05:24:31Z — Initial plan review

- **Verdict:** **FIX-FIRST**
- **[HIGH] Direct-wish rationale missing:** The plan skipped brainstorm without
  recording why discovery was already complete or why the contract was settled.
- **[HIGH] Interrupted-client diagnostic underspecified and untested:** The plan
  neither defined a stable diagnostic and exact attribution boundary nor
  contract-tested managed run and compatibility `exec` exit/signal precedence.
- **[HIGH] Forced multi-target ordering contradiction:** The plan promised no
  partial mutation while also requiring forced cancellation, and its
  acquire-before-stop ordering could wait on one target before stopping other
  active targets.
- **[HIGH] Workload ownership ended too early:** The lease covered final Git
  synchronization but not all sandbox-touching cleanup, especially autostop and
  interruption/delegation.
- **Advisories:** A single `flock` has no admission-fairness contract; a
  host-only lock cannot precisely attribute cancellation without another
  signal; pre-locking fallback names creates false activity.
- **Corrective route:** Revise the wish around separate admission/workload
  locks, explicit forced cancellation boundaries, exact client contracts, and
  final-session ownership, then submit the committed plan for independent
  re-review.

---

## Files to Create/Modify

```
.genie/wishes/active-workload-removal/WISH.md
pyproject.toml
src/libresbx/cli.py
src/libresbx/git_return.py
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
README.md
sbx.1
tests/unit/test_git_return.py
tests/unit/test_microsandbox_backend.py
tests/test_cli_contract.py
tests/unit/test_sbx_compat.py
tests/test_docs.py
```
