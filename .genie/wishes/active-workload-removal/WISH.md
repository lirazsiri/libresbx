# Wish: Protect active workloads from accidental removal

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `active-workload-removal` |
| **Date** | 2026-07-26 |
| **Author** | Codex with user direction |
| **Appetite** | medium |
| **Branch** | `feature/active-workload-removal` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Direct-Wish Rationale

The behavior was already investigated and the user explicitly selected this
lifecycle contract, so a separate brainstorm would repeat settled discovery.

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
| 10 | Derive `SESSIONS` from Linux `/proc/locks` using the workload-lock descriptor's exact `major:minor:inode` identity from `fstat`. Count only granted `FLOCK ADVISORY READ` records with that complete identity; exclude `->` blocked waiters and `WRITE` locks. | The shared lock represents one active LibreSBX workload per independently observable open lease descriptor. Well-formed records for another identity—including the same inode on another device—are unrelated. Any malformed or ambiguous record containing the exact identity, unreadable inventory, or inventory whose PID/lock namespace cannot be established as complete yields unknown rather than a partial count. |
| 11 | In `direct_sync_guest_heads`, derive a versioned branch digest from the exact `fetched` name-to-OID mapping read immediately after the atomic fetch succeeds and before either pruning pass. Carry that digest as explicit `DirectSyncResult` evidence. Persist `sync-state.json` only after the entire existing synchronization, including host-equivalent and merged-ref pruning, succeeds. | The post-fetch/pre-prune mapping is the only exact set of guest heads returned by that fetch; the post-prune namespace intentionally omits valid returned heads. Tests must cover mutation/ABA around fetch so later guest or host changes cannot silently substitute a different mapping. |
| 12 | Snapshot persistence is best-effort metadata after successful Git return: first withhold the previously recognized baseline, then atomically publish the new result-carried digest. A snapshot write failure does not undo returned refs, fail an otherwise valid removal, or restore the old baseline; inventory remains unknown until a later synchronization successfully persists a baseline. | Git return/removal correctness must not depend on optional inventory metadata, while a stale baseline must never turn failed persistence into a false clean result. Sync failure performs no new persistence. |
| 13 | For a running isolated sandbox, evaluate branch drift and bounded porcelain worktree state independently with three-valued results. `DIRTY=yes` if either proves dirty even when the other is unknown; `no` only when both prove clean/matching against a valid baseline; otherwise `?`. A stopped isolated sandbox is always `?` without start. Live Git uses trusted host `git status` with `GIT_OPTIONAL_LOCKS=0` and reports host-workspace changes, not sandbox-only changes. Non-Git/unmanaged is `-`. | Positive evidence must not be hidden by an unrelated probe failure, and clean must require complete evidence. Running `no` is explicitly a point-in-time best-effort observation because the guest may change immediately afterward. |
| 14 | Before table layout, sanitize provider `name`, `status`, and `image` strings by replacing every code point outside printable ASCII `0x20`–`0x7e` with `?`; then truncate and pad by ASCII cell count, using only ASCII markers, and apply ANSI afterward. Default columns are `NAME STATUS SESSIONS DIRTY`; verbose adds `IMAGE`; both are at most 80 visible ASCII cells. | Replacing ESC, newlines, controls, non-ASCII wide characters, and combining characters before width calculation prevents terminal injection and ambiguous display width. ANSI is enabled only when stdout is a TTY and `NO_COLOR` is absent: cyan bold header, green bold `Running`, and dim `Stopped`; unknown or other status is plain. |
| 15 | Reject every pair or larger combination of `--json`, `--quiet`, and `--verbose` locally. Omit records without a valid string `name` consistently from table, quiet, and JSON. Missing/invalid status renders `unknown`, missing/invalid image renders `?`, and quiet emits sanitized names only. JSON preserves untruncated provider data but overwrites any provider `sessions`/`dirty` keys with LibreSBX values (`sessions`: nonnegative integer or `null`; `dirty`: string enum), with no ANSI or truncation. | Local conflict handling prevents precedence ambiguity. LibreSBX-owned keys cannot be spoofed by provider records, while all modes share one selection rule and machine output retains full valid provider fields. |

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
  atomic branch-snapshot digest carried by the existing sync result, and one
  ASCII-cell table renderer; each directly supports the requested
  session/dirty fields and no smaller existing provider field exposes either
  value. Snapshot failure never becomes a recovery protocol: the baseline is
  simply absent and inventory reports unknown until later successful
  persistence.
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
  conditional ANSI styles and aligned columns in at most 80 visible ASCII
  cells; verbose adds `IMAGE` without exceeding that bound. Provider text is
  printable-ASCII sanitized before truncation/padding and styling.
- [ ] `SESSIONS` reports all simultaneous LibreSBX workload holders on the same
  sandbox and changes as each holder releases by exact `fstat`
  `major:minor:inode` identity. Only granted `FLOCK ADVISORY READ` records
  count; blocked waiters, writers, cross-device inode collisions, malformed
  exact-identity records, and unavailable/incomplete namespaces are handled
  conservatively as specified.
- [ ] Running isolated Git sandboxes report dirty when bounded guest inspection
  finds worktree changes or a branch-head digest different from the exact
  post-fetch/pre-prune mapping from the last fully successful sync. Either
  positive result wins over unknown; clean requires both results clean.
- [ ] The exact post-fetch/pre-prune digest travels in synchronization result
  evidence and is persisted only after pruning and the full sync succeed.
  Sync failure never publishes it; persistence failure leaves DIRTY unknown
  without undoing returned refs or blocking otherwise valid removal.
- [ ] Stopped isolated Git sandboxes report unknown without being started;
  live-Git sandboxes use trusted host status with optional locks disabled and
  describe host-workspace changes, and non-Git/unmanaged sandboxes report not
  applicable. Running clean is point-in-time best effort.
- [ ] Quiet output remains sanitized names only. Any combination of JSON,
  quiet, and verbose fails locally. JSON omits invalid-name records, retains
  untruncated provider fields, and overwrites provider `sessions`/`dirty` with
  typed LibreSBX values without ANSI.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5 — lifecycle routing (+2), stateful locking (+2), prior lifecycle rework (+1) | `engineer-complex` / high | Ship workload leases, forced-removal ordering, public removal docs/help, and the sole `0.9.0` bump. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 5 — stateful sync snapshot (+2), untrusted bounded guest inspection (+2), prior sync rework (+1) | `engineer-complex` / high | Add exact session counting, sync-result snapshot evidence, and bounded guest/host DIRTY inspection with focused tests. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 4 — CLI routing (+2), subjective terminal acceptance (+2) | `engineer-complex` / high | Add list grammar, sanitized bounded rendering, JSON enrichment, inventory docs/help, and full-suite validation without another version bump. |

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
5. Update removal help, README, and manual documentation, including both
   meanings of `--force`, interrupted-client behavior, indefinite trusted-host
   wait/manual `msb` escape hatch, and possible uncommitted-change loss. Make
   the sole feature bump from `0.8.3` to `0.9.0` in this independently
   shippable group.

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
- [ ] Removal help, README, manual, docs assertions, installed entry behavior,
  and package metadata agree at version `0.9.0`; later inventory groups do not
  bump the version again.
- [ ] Focused lifecycle suites pass.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_git_return.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py tests/unit/test_sbx_compat.py tests/test_docs.py \
  tests/test_packaging.py -q -ra
```

**depends-on:** none

---

### Group 2: Collect exact session and dirty evidence

**Goal:** Produce conservative, typed inventory evidence without changing the
public `ls` renderer or parser in this group.

**Deliverables:**
1. Derive the exact workload-lock `major:minor:inode` identity from `fstat` and
   count only granted matching `FLOCK ADVISORY READ` records, returning unknown
   for malformed exact-identity records or unavailable/incomplete inventory.
2. Derive the branch digest from the exact `fetched` mapping immediately after
   atomic fetch and before pruning, carry it in sync result evidence, and
   publish the versioned `sync-state.json` only after the full existing sync
   including pruning succeeds. Withhold the old baseline before publishing so
   persistence failure leaves future DIRTY unknown without undoing Git return.
3. Add bounded read-only running-guest inspection for branch heads and
   staged/unstaged/untracked worktree changes, and trusted live-host status
   with `GIT_OPTIONAL_LOCKS=0`. Implement the explicit yes/no/unknown truth
   ordering and stopped/non-Git semantics.
4. Add focused unit, subprocess-integration, and contract coverage. Do not
   change public list rendering, docs, or package version in this group.

**Acceptance Criteria:**
- [ ] Unit and subprocess integration tests count independent child-process
  shared descriptors for one exact `major:minor:inode`, decrement on release,
  ignore well-formed unrelated records and same-inode/different-device records,
  exclude blocked `->` waiters and `WRITE` locks, and return unknown for a
  malformed/ambiguous exact-identity record, unavailable inventory, or
  namespace-incomplete visibility.
- [ ] Fetch mutation and ABA tests prove the digest is derived once from the
  exact post-atomic-fetch/pre-prune mapping carried in `DirectSyncResult`, not
  reconstructed from later guest state or the pruned host namespace.
- [ ] Sync-state tests prove no publication on any sync/pruning failure;
  successful full sync publishes atomically; injected persistence failure
  withholds the baseline so DIRTY becomes unknown while returned refs and
  otherwise valid removal remain successful.
- [ ] Dirty truth-table tests prove `yes` when branch drift or worktree state is
  dirty despite the other being unknown, `no` only when both are clean, and
  `?` otherwise. They also cover staged/unstaged/untracked changes, stopped
  isolated unknown without start, live host yes/no/? with optional locks
  disabled, non-Git/unmanaged not-applicable, and bounded/malformed guest output.
- [ ] Focused deterministic evidence-collection suites pass.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_git_return.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py -q -ra
```

**depends-on:** Group 1

---

### Group 3: Render and publish inventory

**Goal:** Replace lower-value image-first inventory with safe, bounded output
that surfaces the Group 2 session and dirty evidence.

**Deliverables:**
1. Add local `-v/--verbose`, JSON, and quiet grammar with all pairwise and
   larger combinations rejected; use one valid-name filter for every mode.
2. Render default `NAME STATUS SESSIONS DIRTY` and verbose
   `NAME STATUS SESSIONS DIRTY IMAGE` tables. Sanitize all provider strings to
   printable ASCII before ASCII-cell truncation/padding, then add conditional
   TTY/`NO_COLOR` ANSI styling.
3. Enrich JSON by overwriting provider `sessions` and `dirty` keys with typed
   LibreSBX values, without ANSI, sanitizing, or truncation; preserve quiet
   names-only behavior and specified invalid status/image fallbacks.
4. Update list help, README, manual, docs assertions, and installed behavior.
   Retain Group 1's `0.9.0`; do not bump again. Run focused and complete suites.

**Acceptance Criteria:**
- [ ] Parser tests reject any combination among JSON, quiet, and verbose and
  prove aliases/selectors route locally without provider flag ambiguity.
- [ ] All output modes omit records without a valid string name. Table renders
  missing/invalid status as plain `unknown`, missing/invalid image as `?`, and
  quiet emits sanitized names only.
- [ ] Injection/width tests replace ESC, newline, control, non-ASCII, wide, and
  combining code points with `?` before truncation; long provider values keep
  default and verbose tables within 80 visible ASCII cells.
- [ ] Style snapshots prove ANSI is added only after layout and only for TTY
  output without `NO_COLOR`: cyan bold header, green bold `Running`, dim
  `Stopped`, and plain unknown/other status. Redirected and `NO_COLOR` output
  are plain.
- [ ] JSON tests prove no ANSI/truncation, typed `sessions` integer/null and
  dirty enum, and unconditional overwrite of conflicting provider keys.
- [ ] List help, README, manual, docs assertions, installed entry behavior, and
  unchanged `0.9.0` package metadata agree.
- [ ] Focused and complete deterministic suites pass.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py \
  tests/unit/test_sbx_compat.py tests/test_docs.py tests/test_packaging.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** Group 2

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
  image identity; redirected/`NO_COLOR` output remains plain and provider text
  cannot inject terminal controls or ambiguous-width characters.
- [ ] Inventory never starts a stopped sandbox, never trusts unbounded guest
  output, and labels unknown/not-applicable states honestly.
- [ ] Live DIRTY explicitly describes trusted host-workspace changes; isolated
  DIRTY follows the positive-evidence-first truth table and treats running
  clean as a point-in-time best-effort observation.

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
| `/proc/locks` format, access, or namespace completeness is unavailable. | Medium | Match the exact `fstat` `major:minor:inode`; count only granted `FLOCK ADVISORY READ` entries. Ignore well-formed unrelated entries, exclude blocked waiters/writers, and return unknown for malformed/ambiguous exact-identity records or incomplete visibility; removal correctness still uses `flock` directly. |
| Guest state changes during inventory. | Medium | Apply the explicit three-valued truth order, document running clean as a point-in-time best-effort observation, and never use `DIRTY` as a removal authorization check. |
| Guest status or ref output is adversarial or enormous. | High | Use fixed argv, bounded capture/time/resource limits, strict ref/OID parsing, and return unknown on any failure. |
| Sync snapshot is derived from mutable guest state or advanced before pruning completes. | High | Derive it from the exact result-carried `fetched` mapping immediately after atomic fetch and before pruning; publish only after all pruning succeeds. Mutation/ABA and failure-injection tests prove the boundary. |
| Snapshot persistence fails after successful Git return. | Medium | Do not undo refs or fail valid removal. Withhold the recognized baseline before publication so failure makes future DIRTY unknown until a later successful persistence. |
| Custom rendering permits terminal injection, ambiguous width, or exceeds 80 cells. | Medium | Replace every non-printable/non-ASCII code point before ASCII-cell truncation/padding; apply conditional ANSI afterward and snapshot default/verbose long and hostile fields. |
| Provider JSON conflicts with LibreSBX inventory fields. | Medium | Omit invalid-name records consistently and overwrite provider `sessions`/`dirty` keys with typed LibreSBX values; reject JSON/quiet/verbose combinations locally. |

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

### 2026-07-26T05:59:59Z — Plan review of `92bc67d`

- **Verdict:** **FIX-FIRST**
- **[HIGH] Digest pre-sync boundary was not exact:** The plan did not bind the
  baseline to the exact `fetched` mapping immediately after atomic fetch and
  before pruning, nor define result evidence and persistence-failure behavior.
- **[HIGH] Group 2 self-dependency:** `depends-on:
  active-workload-removal` ambiguously referred to the enclosing wish instead
  of its prerequisite execution group.
- **[HIGH] Group 1 was not independently shippable:** Removal help,
  README/manual updates, and the required feature version bump were deferred to
  the inventory group.
- **[HIGH] `/proc/locks` identity and malformed-input behavior were
  underspecified:** Inode-only matching could count cross-device collisions,
  blocked waiters, writers, or partial namespace visibility.
- **[MEDIUM] Renderer sanitization and visible width were underspecified:**
  Provider controls/non-ASCII text could inject output or invalidate the
  80-column claim.
- **Questioner advisories:** Specify positive-evidence-first DIRTY truth
  ordering, stopped/live semantics, all JSON/quiet/verbose conflicts and
  LibreSBX key precedence, and split risky state collection from public
  rendering.
- **Corrective route:** Make Group 1 shippable, split evidence collection and
  rendering into sequential Groups 2 and 3, and define exact digest, lock,
  truth-table, parser, JSON, sanitization, style, and width contracts.

### 2026-07-26T06:05:02Z — Expanded plan re-review of `4db3755`

- **Verdict:** **SHIP**
- **Reviewed SHA-256:** `8ec70420df58674eb239b44a459ee3d770f52e40baecd2778a8522a87c783867`
- **Resolved:** exact post-fetch/pre-prune digest and ABA semantics,
  non-authoritative snapshot persistence failures, Group 1 → 2 → 3
  dependencies, Group 1 docs/version shippability, full `/proc/locks`
  identity, renderer sanitization/width/color, DIRTY truth/live behavior, and
  JSON/parser conflicts.
- **Verdict basis:** no CRITICAL or HIGH gaps; the compact sync snapshot is
  necessary because successful synchronization intentionally prunes some
  returned refs, and no registry, daemon, polling, or guest cooperation was
  introduced.

### 2026-07-26T06:37:09Z — Group 1 execution review of `9a73306`

- **Verdict:** **SHIP**
- **Evidence:** exact-tree focused suite `370 passed`; full suite `811 passed,
  10 skipped`; diff check clean.
- **Verified:** shared workload ownership, unforced no-mutation refusal, forced
  stop-all-before-wait ordering, same-sandbox multi-holder behavior, session
  cleanup and fallback boundaries, diagnostic precedence, removal docs, and
  package/manual version `0.9.0`.

### 2026-07-26 — Group 1 quality fix loops

- **Initial verdict on `9a73306`:** **FIX-FIRST** — idle managed live/non-Git
  targets were not stopped before plain provider removal, and direct
  concurrency evidence was incomplete.
- **Loop 1 verdict on `9392ec4`:** **FIX-FIRST** — automatic stopping
  overreached into unmanaged/provider-native targets, and managed live targets
  were not restored when provider process creation failed.
- **Loop 2 verdict on `6a0cbfe`:** **SHIP** — plain unmanaged lifecycle
  authority is preserved; managed live/non-Git targets stop only after
  exclusivity and restore after provider nonzero or spawn failure; forced
  authority, synchronization ordering, partial cancellation, lock cleanup, and
  client-owned cleanup remain intact.
- **Integrated validation:** Group 1 focused gate `384 passed` on the
  fast-forwarded wish integration tree.

### 2026-07-26 — Group 2 quality fix loops

- **Initial verdict on `cd033f6`:** **FIX-FIRST** — an apparently complete
  `/proc/locks` document could omit holders hidden by PID-namespace filtering.
- **Loop 1 verdict on `7649204`:** **FIX-FIRST** — single-value `NSpid`
  records did not distinguish the initial PID namespace from a nested procfs
  root, allowing a positive count to under-report hidden holders.
- **Loop 2 verdict on `6a9ba6b`:** **SHIP** — both procfs namespace links must
  identify Linux's initial PID namespace before lock inventory is trusted;
  unavailable, malformed, nested, or mismatched evidence remains unknown.
  Exact digest capture, atomic sync-state publication, bounded guest probes,
  and conservative dirty-state combination remain intact.
- **Validation:** exact candidate focused suite `403 passed`; full suite `865
  passed, 10 skipped`; diff check clean. Integrated Group 2 focused gate `403
  passed` on the fast-forwarded wish integration tree.

### 2026-07-26 — Group 3 quality fix loops

- **Initial verdict on `80f93e7`:** **FIX-FIRST** — unusable inspection shapes
  could be mislabeled as conclusively not applicable, and selector fragments
  named `quiet` or `verbose` collided with output-option bookkeeping.
- **Loop 1 verdict on `f1ed234`:** **SHIP** — invalid inspection evidence now
  remains unknown while a valid configuration with absent or empty labels
  proves unmanaged state; only recognized output options participate in
  duplicate/conflict tracking. The approved colored, aligned, sanitized
  80-column renderer and typed JSON contract are unchanged.
- **Validation:** targeted regressions `15 passed`; exact candidate focused
  suite `476 passed`; full suite `899 passed, 10 skipped`; diff check clean.
  Integrated Group 3 focused gate `476 passed` on the fast-forwarded wish
  integration tree.

### 2026-07-26 — Final gate and mainline rebase

- **Initial aggregate verdict on `3c5ab79`:** **SHIP** — no critical, high, or
  release-blocking medium gaps across workload ownership, forced-removal
  ordering, synchronization evidence, inventory truth, terminal rendering,
  documentation, or versioning. Full suite: `899 passed, 10 skipped`.
- **Mainline update:** rebased onto `c378d66` (`Copy global agent memories into
  built-in sandboxes`), preserving its memory-copy implementation and tests.
  The expected metadata/manual conflict retained this feature's SemVer
  `0.9.0`.
- **Post-rebase verdict on `9006295`:** **SHIP** — range and tree review found
  the feature implementation unchanged, overlapping CLI/docs composed
  correctly, and the mainline change intact. Post-rebase full suite: `906
  passed, 10 skipped`; diff check and worktree clean.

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
