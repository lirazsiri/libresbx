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
Make that ownership and Git-return state visible in the normal colored
`sbx ls` inventory so users can see concurrent workload sessions and whether
work remains only in a sandbox before choosing a lifecycle action.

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
- Replace the default provider-native `NAME IMAGE STATUS` table with a
  LibreSBX-rendered, ANSI-colored table that preserves the current visual style
  while prioritizing `NAME STATUS SESSIONS DIRTY` within 80 columns.
- Add `sbx ls -v|--verbose` for the lower-priority `IMAGE` field while keeping
  the verbose table within 80 columns; retain quiet names-only behavior and
  enrich JSON records with machine-readable `sessions` and `dirty` fields.
- Count every simultaneous LibreSBX workload lease on a sandbox, including
  multiple workloads in one sandbox, without adding a PID/session registry.
- Report `DIRTY=yes` for a managed Git workspace with staged, unstaged, or
  untracked changes, or isolated guest branch heads that differ from the last
  successfully returned snapshot. Report `no` only when that snapshot can be
  proven, `?` when safe inspection is unavailable or fails, and `-` for
  non-Git or unmanaged sandboxes.

### OUT

- A daemon, PID registry, heartbeat protocol, provider replacement, or guest
  cooperation.
- Preservation of uncommitted guest filesystem changes after forced removal;
  documentation must state that only committed Git refs can be returned.
- Changes to provider-native workloads started outside LibreSBX, because no
  trusted LibreSBX lease exists for those executions.
- General serialization of non-removal lifecycle commands or a new recovery
  framework.
- Starting a stopped sandbox merely to calculate `DIRTY`, polling inventory,
  provider-native workload discovery, or claiming that inventory is an atomic
  snapshot while workloads continue changing guest state.
- Reproducing Microsandbox output byte-for-byte; LibreSBX preserves its aligned
  layout and ANSI visual language while owning the additional columns.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use two advisory `flock` files per validated sandbox name in LibreSBX's existing private host state: an admission gate and a workload lease. | The host is trusted, all participating actors are LibreSBX processes, and off-the-shelf kernel locks give crash-safe release. The short admission lock closes the workload check-to-remove race without owner metadata, a daemon, or persistent recovery state. |
| 2 | Each workload briefly holds the admission gate shared while acquiring the workload lease shared, then releases the gate and retains its own workload-lease descriptor through all sandbox-touching cleanup. A remover acquires every selected admission gate exclusive in sorted name order and holds them through the complete operation. | Multiple simultaneous workloads on one sandbox remain supported as independent shared holders. Once the remover owns the gates, no new holder can enter while existing holders are checked, waited on, synchronized, or removed. |
| 3 | Unforced removal acquires all admission gates, tries every workload lease exclusive without blocking, and aborts before synchronization or provider mutation if any lease is busy. | The remover can release any exclusive workload leases already obtained and all gates with no target mutation, so a busy later target cannot produce partial lifecycle effects. |
| 4 | Forced removal acquires all admission gates, probes every workload lease non-blockingly, inspects every busy target, and stops every busy target reported `Running` before blocking on any busy lease. It then waits for and acquires all workload leases in sorted name order. | Stopping all active provider executions first lets their host clients unwind without deadlocking behind an earlier wait. Synchronization/removal begins only after every selected workload lease is exclusive. |
| 5 | Forced multi-target cancellation is not atomic: several running targets may be stopped before a later inspection or stop fails, although no synchronization or removal starts until every workload lease is exclusive. | This is the unavoidable emergency-cancellation boundary. The CLI and tests must distinguish it from the stronger unforced no-mutation guarantee. |
| 6 | After a provider workload returns interrupted or nonzero, its holder probes the admission gate non-blockingly. If removal holds the gate, it prints exactly `Sandbox '<name>' workload ended while removal was pending; LibreSBX will not remove it without a successful final Git synchronization.` as informational stderr, preserves the provider exit code or signal, and continues its existing sync and autostop cleanup attempt while retaining the shared workload lease. | Gate contention proves only that a removal is pending: an unforced remover can refuse the busy target, and a forced multi-target cancellation can fail before acquiring all leases. The client therefore never infers cleanup takeover or abandons its own cleanup. |
| 7 | Existing workload/cleanup precedence remains authoritative for the client: after a nonzero or interrupted provider result, a sync failure is secondary and safe state is preserved; after a successful provider result, a sync failure is primary. The forced remover waits for the client to release its workload lease and independently performs the authoritative final sync before deletion. | Informational removal detection must not change exit/signal precedence or weaken the rule that deletion requires a successful remover-owned final Git synchronization. |
| 8 | Acquire a managed session's workload lease inside `MicrosandboxSession`, after final create/reuse selection identifies the actual sandbox. Release it before retrying fallback selection, and let `session.close()` release the final selected lease only after the client's sync and autostop attempt finishes. | Unused fallback candidate names never appear active, while the actual sandbox stays protected until all client-owned sandbox-touching cleanup is finished, including when removal is pending. |
| 9 | Keep `--force` as both the multiple-match approval and active-workload cancellation approval. | It is the existing destructive opt-in and matches the user's requested emergency-cleanup UX without adding another flag. Documentation must describe both effects. |
| 10 | Derive `SESSIONS` by counting shared `FLOCK READ` holders for the validated workload-lock inode in Linux `/proc/locks`; return `?` if the kernel inventory cannot be read or validated. | The existing shared lock already represents exactly one active LibreSBX workload per open descriptor. The kernel inventory is an off-the-shelf Linux primitive and avoids a PID registry, session files, heartbeats, or stale-record recovery. |
| 11 | Store one small atomically replaced `sync-state.json` beside an isolated generation, containing a versioned digest of the guest branch-head set observed immediately before the last successful host synchronization. | On-demand comparison needs a last-known successfully returned branch snapshot. Existing immutable `manifest.json` must not become mutable, and reconstructing pruned/equivalent remote refs cannot distinguish every successfully returned guest branch. This is the minimum new artifact required by the requested `DIRTY` meaning. |
| 12 | For a running isolated sandbox, compute `DIRTY` from a bounded, read-only guest probe: current branch-head digest versus `sync-state.json`, plus porcelain worktree status including untracked files. For a stopped isolated sandbox return `?`; for live Git inspect the trusted host worktree directly; for non-Git/unmanaged return `-`. | Listing must not start or mutate stopped runtimes. Guest output is untrusted and therefore bounded and structurally validated; host-controlled live worktrees remain trusted operational input. |
| 13 | Render tables in LibreSBX with the provider's current visual language: cyan bold header, green bold running state, dim stopped state, aligned columns, and deterministic ellipsis truncation. Default columns are `NAME STATUS SESSIONS DIRTY`; verbose adds `IMAGE`. | Session and data-return risk are more actionable than image identity. Owning the renderer avoids brittle parsing/insertion into provider-formatted text while preserving the familiar look and an 80-column bound. |
| 14 | `--json` returns selected provider records enriched with `sessions` (nonnegative integer or `null`) and `dirty` (`"yes"`, `"no"`, `"unknown"`, or `"not-applicable"`); `--quiet` remains names only; `--verbose` is table-only and conflicts with JSON/quiet. | Machine output must distinguish unknown from not-applicable without ANSI/truncation, while redundant flag combinations should fail locally instead of having invisible effects. |

## Simplicity Case

- **Simplest complete design:** Two kernel-managed lock files per validated
  sandbox name in the existing private state root. The admission gate closes
  new-entry races; the workload lease represents sandbox-touching ownership.
  The thin Microsandbox adapter retains provider stop/sync/remove behavior
  while opaque lifecycle hooks implement the host locks. The workload client
  always runs its existing cleanup path; the admission probe adds only a
  diagnostic and introduces no cleanup handoff state or protocol.
- **Added machinery:** One lock-directory property, a small `flock` helper for
  the two lock roles, and narrowly scoped lifecycle callbacks. Both lock roles
  are necessary: a workload lease alone cannot prevent new shared holders from
  entering between a removal probe and exclusive acquisition. Inventory adds
  a read-only `/proc/locks` counter, one bounded guest-state probe, a compact
  atomic branch-snapshot digest, and one table renderer; each directly supports
  the requested session/dirty fields and no smaller existing provider field
  exposes either value.
- **Deferred until measured:** Lease owner metadata, timeouts, UI inspection,
  provider-native workload discovery, and stale-process recovery beyond
  kernel-managed descriptor release. Adopt only if a concrete operational case
  cannot be diagnosed or recovered with the provider CLI.
- **Complexity removed:** No PID files, signals sent to host clients, daemon,
  polling, guest protocol, mutable manifest, migration, compatibility path,
  provider-table parser, terminal UI framework, or unbounded guest output.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] A managed run and compatibility `exec` acquire the actual sandbox's
  shared workload lease under its shared admission gate, then retain the
  workload lease until their synchronization and autostop attempt finishes,
  including when they observe a pending removal.
- [ ] `sbx rm SELECTOR` fails before Git synchronization, stop, removal, or
  state discard when a selected sandbox has an active lease.
- [ ] `sbx rm --force SELECTOR` gates every selected name, probes every workload
  lease, stops all busy targets inspected as `Running` before waiting on any
  busy lease, then acquires all workload leases in sorted order, synchronizes
  managed Git state authoritatively, removes the sandboxes only after successful
  final synchronization, and discards state only after successful removal.
- [ ] Idle running keepalive sandboxes remain removable without `--force`.
- [ ] With multiple simultaneous shared workload holders on one sandbox, plain
  removal rejects while any holder remains. Forced removal closes admission,
  stops that sandbox once, waits for every holder to release, and cannot begin
  authoritative sync/removal after only the first holder releases.
- [ ] Multi-match removal acquires admission gates and workload leases in
  deterministic name order. Unforced removal cannot mutate any target merely
  because a later target is busy; forced removal may stop multiple targets
  before a later inspection or stop failure, but the remover never starts its
  sync or removal phase until every workload lease is exclusive.
- [ ] When an interrupted or nonzero workload observes removal holding its
  admission gate, managed run and compatibility `exec` emit the exact
  informational diagnostic, preserve provider exit/signal precedence, and
  continue their own final sync and autostop attempt while holding the workload
  lease.
- [ ] Client cleanup preserves existing precedence: a cleanup failure remains
  secondary to a nonzero/interrupted workload with safe state preserved, while
  a sync failure after a successful workload remains primary. A remover still
  performs its own successful authoritative final sync before deletion.
- [ ] Public help and documentation describe both meanings of `--force`, the
  active-client interruption, and possible loss of uncommitted changes.
- [ ] `[project].version` advances from `0.8.3` to `0.9.0`.
- [ ] Default `sbx ls` renders `NAME STATUS SESSIONS DIRTY` with the familiar
  ANSI styles and aligned columns in at most 80 visible columns; verbose adds
  `IMAGE` without exceeding 80 visible columns.
- [ ] `SESSIONS` reports all simultaneous LibreSBX workload holders on the same
  sandbox and changes as each holder releases; unreadable or inconsistent
  kernel lock inventory renders `?`/JSON `null`.
- [ ] Running isolated Git sandboxes report dirty when bounded guest inspection
  finds worktree changes or a branch-head digest different from the last
  successful sync; clean is reported only when both checks prove clean.
- [ ] Stopped isolated Git sandboxes report unknown without being started;
  live-Git sandboxes use the trusted host worktree, and non-Git/unmanaged
  sandboxes report not applicable.
- [ ] Quiet output remains names only. JSON retains provider fields and adds
  typed `sessions` and `dirty`; verbose conflicts with quiet and JSON locally.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5 — lifecycle routing (+2), stateful locking (+2), cross-layer behavior (+1 prior lifecycle rework) | `engineer-complex` / high | Implement workload leases and forced-removal ordering with focused tests. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 7 — stateful sync snapshot (+2), lifecycle/session integration (+2), untrusted bounded guest inspection (+2), public CLI/docs/release (+1) | `engineer-complex` / high plus `final-gate` | Add session/dirty inventory, colored bounded table and verbose/JSON grammar, docs, and the version bump. |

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
   lease until `session.close()` after the client's sync/autostop attempt even
   when removal is pending. Apply the same complete ownership boundary to
   compatibility `exec`; the admission probe is diagnostic only.
3. Acquire all sorted removal admission gates before lifecycle preparation.
   For unforced removal, try all workload exclusives non-blockingly and abort
   without mutation if any are busy. For forced removal, probe all leases,
   inspect and stop every busy `Running` target before blocking, then acquire
   all workload exclusives in sorted order and continue through the existing
   sync/removal transaction.
4. Add deterministic unit/contract coverage for the lifecycle contract.

**Acceptance Criteria:**
- [ ] Lock safety, shared compatibility, exclusive contention, crash-safe
  descriptor cleanup, admission-before-workload acquisition, and deterministic
  multi-name ordering have unit tests.
- [ ] Same-sandbox multi-holder lock tests prove independent shared ownership:
  exclusive acquisition remains blocked until the last holder releases.
- [ ] CLI contract tests prove no-sync/no-provider-mutation rejection,
  idle-unforced removal, all-forced-stops-before-any-wait ordering, the forced
  partial-cancellation boundary, and lease coverage through final sync and
  autostop.
- [ ] Managed run and compatibility `exec` contract tests prove the stable
  pending-removal diagnostic, continued client-owned final sync/autostop, and
  preservation of provider workload exit-code/signal precedence.
- [ ] An overlapping unforced refusal test proves the client retains cleanup
  ownership after the remover releases its gates. A forced multi-target
  stop/inspection-failure test proves every affected client retains cleanup
  ownership and no target is deleted without a successful authoritative final
  sync.
- [ ] Same-sandbox multi-workload contract tests prove plain removal refuses
  while any holder remains and forced removal closes admissions, issues one
  provider stop, waits through the first release, and starts neither sync nor
  removal until every shared holder releases.
- [ ] Pending-removal precedence tests prove a sync failure remains secondary
  after nonzero/interrupted provider outcomes with safe state preserved, and
  remains primary after a successful provider outcome.
- [ ] Fallback contract tests prove the discarded candidate lease is released
  before retry and the unused fallback name is never leased.
- [ ] Existing removal failure recovery and workload exit precedence remain
  intact.
- [ ] Focused lifecycle suites pass.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_git_return.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py -q -ra
```

**depends-on:** none

---

### Group 2: Expose sessions and dirty state in inventory

**Goal:** Replace lower-value image-first inventory with a bounded, familiar
colored table that surfaces active workload count and unsynchronized Git state.

**Deliverables:**
1. Count shared workload-lock holders through validated Linux `/proc/locks`
   entries without storing process or session records.
2. Create and atomically update the isolated generation's versioned
   `sync-state.json` branch-head digest only after successful synchronization;
   add bounded read-only running-guest inspection for branch heads and
   staged/unstaged/untracked worktree changes.
3. Enrich selected inventory records and render the default
   `NAME STATUS SESSIONS DIRTY` and verbose
   `NAME STATUS SESSIONS DIRTY IMAGE` tables with existing ANSI styling,
   deterministic truncation, and an 80-visible-column ceiling.
4. Add `-v/--verbose` grammar and conflicts, typed JSON enrichment, focused
   unit/contract/docs coverage, README/manual/help updates, and bump
   `[project].version` to `0.9.0`.

**Acceptance Criteria:**
- [ ] `/proc/locks` tests count two or more independent shared holders on one
  sandbox, decrement per release, ignore unrelated/malformed entries, and
  return unknown when the inventory is unavailable.
- [ ] Sync-state tests cover creation, atomic update after success only,
  rejection of unsafe/malformed state, and no compatibility/migration path.
- [ ] Dirty tests cover worktree staged/unstaged/untracked changes, branch
  digest drift, clean running isolated state, stopped unknown without start,
  live Git host status, non-Git/unmanaged not-applicable, and bounded/malformed
  guest output returning unknown.
- [ ] Default and verbose table snapshots preserve cyan bold headers, green
  running and dim stopped styles, selector filtering, deterministic ellipsis,
  field priority, and at most 80 visible columns for long names/images.
- [ ] Parser and contract tests cover verbose aliases/conflicts, quiet
  names-only output, and typed JSON enrichment without ANSI/truncation.
- [ ] Help, README, manual, version metadata, docs assertions, and installed
  entry behavior agree.
- [ ] Focused and complete deterministic suites pass, followed by the
  independent final gate required by complexity score 7.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_git_return.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py tests/unit/test_sbx_compat.py tests/test_docs.py \
  tests/test_packaging.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** active-workload-removal

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] An active `sbx codex` cannot be removed by plain `sbx rm .`.
- [ ] `sbx rm . --force` interrupts that workload, waits for its client cleanup,
  returns its final committed refs when possible, and removes the sandbox.
- [ ] Idle keepalive removal, multi-match selector behavior, failed-sync
  preservation, and provider-native lifecycle behavior remain correct.
- [ ] A forced multi-target failure may leave earlier busy targets stopped, but
  the remover performs no synchronization and removes no target unless it first
  holds every workload lease.
- [ ] Whether removal refuses, succeeds, or fails after stopping a target, each
  active client attempts its own cleanup before releasing its lease, and the
  remover never deletes without a successful independent final sync.
- [ ] Default and verbose inventories remain readable and colored in an
  80-column terminal while prioritizing session count and dirty state over
  image identity.
- [ ] Inventory never starts a stopped sandbox, never trusts unbounded guest
  output, and labels unknown/not-applicable states honestly.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Lock acquisition is placed too narrowly and releases before final sandbox-touching cleanup. | High | Assert contention from a second process during synchronization and autostop for run and exec paths; `session.close()` is the release boundary. |
| Forced removal blocks on one workload before stopping another. | High | Probe all leases first, inspect and stop every busy `Running` target, then wait for workload exclusives in sorted order; test with multiple coordinated holders. |
| A trusted host client remains wedged after provider stop. | High | Explicit `--force` may wait indefinitely because no timeout or recovery protocol is added. Document this accepted limitation and the manual `msb stop`/`msb rm` emergency alternative for operators willing to bypass LibreSBX final synchronization. |
| Forced multi-target inspection or stop fails after earlier targets were stopped. | High | Document and contract-test the non-atomic cancellation boundary; each stopped target's client retains cleanup ownership, and the remover does not begin sync/removal until every workload lease is exclusive. |
| Admission-gate `flock` does not guarantee queued-writer fairness. | Medium | Workload admissions hold the gate only long enough to acquire a shared workload lease. Accept possible starvation under an extreme continuous admission stream rather than add a scheduler, daemon, or durable queue. |
| A fallback agent plan uses a different sandbox name from the initial plan. | Medium | Acquire inside `MicrosandboxSession` only after actual create/reuse selection; release the selected lease before fallback recursion and acquire the fallback only if it is actually selected. |
| A nonzero workload overlaps an unforced removal probe. | Medium | The diagnostic states only the observable fact that the workload ended while removal was pending. The client continues cleanup, so refusal leaves no cleanup-owner gap. |
| A pending forced removal aborts before acquiring every workload lease. | High | Admission contention never authorizes delegation. Every client attempts sync/autostop and retains its shared lease through cleanup; deletion remains conditioned on a later successful remover-owned final sync. |
| Forced removal loses uncommitted guest edits. | Medium | State this unavoidable destructive boundary in help and documentation; retain final committed-ref synchronization. |
| `/proc/locks` format or access is unavailable. | Medium | Validate only Linux `FLOCK ADVISORY READ` records for the exact workload-lock inode and render unknown instead of guessing; removal correctness still uses `flock` directly. |
| Guest state changes during inventory. | Medium | Document `ls` as a point-in-time best-effort observation; never use `DIRTY` as a removal authorization check. |
| Guest status or ref output is adversarial or enormous. | High | Use fixed argv, bounded capture/time/resource limits, strict ref/OID parsing, and return unknown on any failure. |
| Sync snapshot is advanced before host refs are safely returned. | High | Observe the digest before sync but persist it only after the existing atomic host synchronization succeeds; conservative races may report dirty but cannot report unsynchronized work as clean. |
| Custom rendering loses the familiar native look or exceeds terminal width. | Medium | Lock ANSI and visible-width snapshots for default/verbose, long fields, TTY/no-color, and selector cases; allocate width to prioritized fields before truncating name/image. |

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

### 2026-07-26T05:36:21Z — Re-review of `d93a7a2`

- **Verdict:** **FIX-FIRST**
- **[HIGH] Admission contention cannot transfer cleanup ownership:** The client
  was allowed to skip sync/autostop whenever the admission gate was blocked,
  but an overlapping unforced removal may refuse the busy target and a forced
  multi-target cancellation may fail before becoming cleanup owner. Either path
  could leave an interrupted client and remover both assuming the other would
  perform final synchronization.
- **Corrective route:** Make pending-removal detection informational only,
  require every workload client to retain its lease through its existing
  cleanup attempt, and keep authoritative final sync as an independent remover
  prerequisite for deletion.

### 2026-07-26T05:39:59Z — Plan re-review of `76960bc`

- **Verdict:** **SHIP**
- **Reviewed SHA-256:** `8f372abd944a26e8675abe1914d279153215371ba42862ad547cfd781b0a094a`
- **Prior gaps resolved:** direct-wish rationale, stable client diagnostic and
  precedence coverage, forced multi-target ordering, ownership through
  synchronization/autostop, and the cleanup-delegation race.
- **Multiple workloads verified:** every workload owns a separate shared
  descriptor; plain removal refuses until all release; forced removal stops
  once and cannot synchronize or remove after only the first release.
- **Verdict basis:** no CRITICAL or HIGH gaps; the proportional two-lock design
  adds no cleanup-handoff state, daemon, owner registry, or recovery protocol.

### 2026-07-26 — User-approved inventory scope expansion

- **Prior approval invalidated:** Before production implementation began, the
  user added `SESSIONS`, Git `DIRTY`, 80-column priority, verbose overflow, and
  preservation of the existing colored/aligned look to the requested contract.
- **Execution disposition:** The clean, unimplemented Group 1 lane was removed.
  The wish returned to DRAFT and now requires a fresh whole-plan review before
  lifecycle implementation resumes.
- **Discovery evidence:** Linux `/proc/locks` exposes one validated
  `FLOCK ADVISORY READ` record for each independent shared workload holder on
  the same inode, allowing count reuse without a session registry. Exact dirty
  comparison requires a minimal last-successful-sync branch digest because the
  existing synchronization intentionally prunes host-equivalent and
  merged-into-main remote refs.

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
tests/test_packaging.py
```
