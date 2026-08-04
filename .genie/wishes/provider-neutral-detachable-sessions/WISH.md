# Wish: Provider-neutral detachable sessions

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `provider-neutral-detachable-sessions` |
| **Date** | 2026-07-29 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `wish/provider-neutral-detachable-sessions` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/provider-neutral-detachable-sessions/DESIGN.md) |

## Summary

Add opt-in, provider-neutral detachable terminal sessions without narrowing
LibreSBX's existing ability to run several workloads in one sandbox. Prove the
contract first on local Microsandbox with transparent guest-side dtach
sessions, then make the approved Cloudflare provider consume the same
multi-session boundary through its native session API.

## Scope

### IN

- Add `--detachable` for managed interactive runs and `exec`, with client-side
  `Ctrl-P Ctrl-Q` detachment that never reaches the guest.
- Add provider-neutral `sessions` inventory and `attach` commands with existing
  sandbox-selector conventions.
- Define bounded session records and a fake provider contract for start, list,
  attach, terminate, and reconciliation.
- Implement multiple independent local Microsandbox sessions with one private
  dtach socket per workload, no inner tmux, and no host daemon.
- Integrate detached workload accounting with sync, autostop, stop, remove,
  force, exit status, and lazy reconciliation.
- Add deterministic unit/contract tests, real opt-in Microsandbox proofs, help,
  README, manual, and support guidance.
- Revise the approved Cloudflare plan before its execution to replace one
  active lease with bounded per-session records and quiescent durability.
- Consolidate explicit singular selector resolution with intentional
  CWD-first/global-second name/fragment precedence while preserving
  existing-directory selectors and multi-target cardinality. Let bare attach
  narrow an ambiguous scope to sandboxes that actually have matching sessions.

### OUT

- Default-on detachable terminals, noninteractive attachment, user-selected
  session names, terminal recording, client naming or ownership controls,
  force-steal, or provider-independent scrollback.
- A host daemon, custom PTY multiplexer, automatic command replay, cleanup
  scheduler, or cross-provider inventory.
- Package installation or modification of image-provided dtach.
- Live-session survival across sandbox stop, host reboot, provider eviction, or
  container failure.
- Cloudflare adapter implementation, release/version work, or a compatibility
  alias.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Preserve multiple active sessions per sandbox. | Concurrent workloads are current public behavior and a demonstrated user requirement. |
| 2 | Make detachable execution opt-in with `--detachable`. | Existing direct PTYs and users' host-tmux workflows remain unchanged. |
| 3 | Add `sessions` and `attach` above a narrow provider session capability. | Discovery and reconnection remain stable across local and cloud implementations. |
| 4 | Use provider-assigned sandbox-local session numbers and one shared CWD-first, global-second singular sandbox resolver; bare attach narrows an ambiguous scope by matching sessions. | Sandbox scoping keeps numbers short, shared explicit resolution prevents drift, and session-aware bare attach avoids false sandbox ambiguity. |
| 5 | Intercept `Ctrl-P Ctrl-Q` in the LibreSBX client. | The detach sequence is provider-neutral and no carrier-specific control byte reaches the workload. |
| 6 | Use private dtach sockets locally with dtach detach-key scanning disabled. | dtach preserves one raw PTY without tmux windows, prefixes, status, screen emulation, or nesting behavior. |
| 7 | Use an image-provided `dtach` when `command -v` finds one, otherwise use LibreSBX's bundled static fallback. | The fast path avoids an unnecessary copy, while custom images remain detachable without package installation or modification of image-owned software. |
| 8 | Limit one provider inventory to 256 records, 1 MiB encoded data, 4 KiB per display field, and 256 reconciliations. | Exact shared bounds make guest/provider parsing and tests deterministic at realistic single-user scale. |
| 9 | Reconcile ended detached work lazily and never replay it. | A disconnected client cannot finish host sync or autostop, while a daemon would add disproportionate machinery. |
| 10 | Promise a live PTY and redraw, not historical output. | dtach retains no screen history; Cloudflare's bounded replay remains a provider enhancement. |
| 11 | Publish remote durable state only after the exact provider writer universe is quiescent. | Per-session snapshots during concurrent workspace mutation would claim false consistency. |
| 12 | Let adapters expose stable sandbox-local numbers, with local Microsandbox atomically claiming the first free number. | Numeric targets reduce typing on narrow and mobile terminals without adding user-selected names or a host registry. |

## Simplicity Case

- **Simplest complete design:** One opt-in flag, two session commands, one
  six-operation provider capability, private dtach sockets locally, and native
  provider sessions remotely. The sixth operation acknowledges a terminal
  record only after its host effects are durably reconciled, keeping the
  bounded catalog reusable without a daemon.
- **Added machinery:** Inventory is required to choose among multiple sessions;
  a fixed guest wrapper preserves exact argv/exit status; reconciliation is
  required because work may exit without a host client. Exact bounds pay for
  parsing untrusted provider/guest results safely.
- **Deferred until measured:** Default-on wrapping may be reconsidered only
  after both local and Cloudflare implementations ship, targeted user testing
  prefers it, and nested-host-tmux regression tests remain clean. Recording,
  client naming or ownership controls, and force-steal require a separately
  approved concrete user story. Native shared dtach attachment is part of this
  wish and adds no collaboration protocol.
- **Complexity removed:** No host daemon, custom multiplexer, tmux nesting,
  output database, replay log, scheduler, global registry, background cleanup,
  or single-session admission rule.

## Dependencies

**depends-on:** none
**blocks:** cloudflare-sandbox-backend

## Success Criteria

- [ ] Without `--detachable`, current local CLI, PTY, signal, paste, concurrent
  workload, synchronization, and lifecycle behavior remains unchanged except
  for the intentional shared singular name/fragment precedence.
- [ ] Two detachable workloads run concurrently in one Microsandbox and can be
  listed, detached, and reattached independently.
- [ ] Host tmux nesting shows no inner tmux process, prefix, status, window, or
  screen model; every non-detach byte passes unchanged.
- [ ] Deliberate and abrupt detach preserve the workload; resize/`SIGWINCH`,
  raw terminal traffic, foreground signals, TUI redraw, and attached exit
  status behave correctly.
- [ ] Inventory and reconciliation enforce the exact record/byte/field/work
  limits and sanitize all untrusted display data.
- [ ] Detached sessions remain active for `ls`, stop/remove refusal, force
  termination, final sync, and autostop.
- [ ] Missing dtach and every missing/ambiguous/exited/uncertain
  selector state fail actionably without starting or replaying a workload.
- [ ] Multiple clients may attach simultaneously to one session, share raw
  input/output and the most recent size, and keep `attached` true until the
  final client disconnects.
- [ ] Bare `sbx attach` prefers exactly one CWD-associated sandbox with a live
  detachable session, otherwise exactly one such global sandbox, then requires
  exactly one live detachable session in it; ambiguity lists candidates
  without side effects.
- [ ] Managed `--name`, `exec`, `sync`, `attach`, `cp`, and future singular
  operations share one provider-neutral exact/fragment resolver; provider
  adapters contain no independent precedence logic.
- [ ] Existing host-directory selectors remain canonical launch-directory
  selectors and retain each command's documented singular or multi-target
  cardinality.
- [ ] Documentation states the no-history floor and the stop/reboot/provider
  failure boundary.
- [ ] The Cloudflare wish no longer serializes workloads behind one lease and
  instead depends on this multi-session contract.

## Execution Strategy

### Wave 1 (sequential foundation)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4 — stateful protocol and cross-lifecycle contract | engineer-complex / high | Add normalized session types, bounds, parser surface, and fake contract tests. |

### Wave 2 (sequential local proof)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 4 — PTY/process lifecycle and untrusted guest state | engineer-complex / high | Implement the local dtach adapter and terminal detach/attach transport. |
| 3 | engineer | 4 — stateful sync/removal/autostop coordination | engineer-complex / high | Integrate reconciliation and all sandbox lifecycle behavior. |

### Wave 3 (parallel validation and plan alignment)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 2 — docs, real integration tests, and plan dependency update | engineer-standard / high | Prove local behavior, document it, and revise the blocked Cloudflare plan. |

## Execution Groups

### Group 1: Session domain and CLI contract

**Goal:** Define the complete provider-neutral session model before binding it
to Microsandbox.

**Deliverables:**
1. Normalized session IDs, records, terminal connection outcomes, liveness,
   attachment, exit, uncertainty, and reconciliation results.
2. Exact 256-record, 1-MiB response, 4-KiB field, and 256-work bounds.
3. `--detachable`, `sessions`, and `attach` parsing/help with a deterministic
   fake provider.
4. One singular sandbox resolver that audits and replaces the separate
   managed-run and provider-command selector paths without changing
   multi-target command cardinality.

**Acceptance Criteria:**
- [ ] Parser and fake-provider tests cover successful multi-session flows and
  every invalid option, selector, state, and bound.
- [ ] `attach` accepts only `SELECTOR[:SESSION]`, including `:SESSION` for the
  current sandbox, and requires an exact session number when one is supplied.
- [ ] Parser/application tests pin CWD-first/global-second resolution,
  exact-name preference within each scope, bare attach narrowing by matching
  sessions, one-session success, and side-effect-free sandbox/session
  ambiguity.
- [ ] Session table columns align using their computed content widths; an empty
  table or quiet inventory emits nothing, while empty JSON emits `[]`.
- [ ] Every human table row shows `ID`, `AGE`, `STATE`, `SANDBOX`, and
  `COMMAND` in that order, even when only one sandbox matches. The command is
  the user-requested invocation without template-expanded arguments, remains
  last because it has variable width, and is not truncated for terminal width;
  JSON retains exact lifecycle fields and creation timestamps.
- [ ] Characterization tests cover managed `--name`, `exec`, `sync`, `attach`,
  and `cp` through the same resolver, while `ls`, `stop`, and forced `rm`
  preserve their documented multi-target cardinality.
- [ ] Characterization tests prove an existing-directory selector is never
  treated as a name fragment and singular commands require exactly one sandbox
  associated with that canonical directory.
- [ ] The contract does not import Microsandbox, dtach, Cloudflare, or CLI
  presentation details into provider-neutral types.
- [ ] Ordinary request normalization remains byte-for-byte compatible.

**Validation:**
```bash
PYTHONPATH=src python3 -m pytest tests/unit/test_sbx_compat.py tests/unit/test_sessions.py -q
```

**depends-on:** none

---

### Group 2: Local dtach session adapter

**Goal:** Make detachable sessions real on local Microsandbox without tmux or a
host daemon.

**Deliverables:**
1. Safe private guest socket layout, fast dtach existence lookup, exact-argv/exit
   wrapper, session start/list/attach/terminate/reconcile operations.
2. Raw PTY connection with resize, `SIGWINCH` redraw, client-side
   `Ctrl-P Ctrl-Q`, abrupt-disconnect handling, and dtach input scanning off.
3. Bounded hostile guest-output tests and bundled-fallback guidance.

**Acceptance Criteria:**
- [ ] Fake-provider and transport tests run two local dtach sessions
  concurrently and attach them independently without a real Microsandbox.
- [ ] Local IDs atomically allocate the first free sandbox-local number from
  `1` through `256`, including concurrent starts and reuse only after the prior
  record is reconciled and retired.
- [ ] Unit PTY tests prove ordinary control sequences are not interpreted by an
  inner multiplexer and only the complete detach sequence is consumed.
- [ ] Socket names and guest metadata cannot construct host paths/argv or
  select a different sandbox/session.
- [ ] Two simultaneous attachments to one session share input, output, and the
  latest terminal resize. Closing one client preserves the other and the
  workload; closing the final client clears attached state without ending the
  workload. A failed second attachment cannot detach, resize, signal, or
  consume readiness evidence from the first.
- [ ] Each shared-attachment readiness record binds the exact wrapper
  PID/start time to its dtach child PID/start time, parent relationship,
  attempt owner, session path, and argv. Successful verification removes the
  exact attempt marker. Initialization, failed-start cleanup,
  acknowledgement, and ID reuse cover bounded `.pgid`, `.pgid.new`,
  `.exit.new`, and `.attach-*.ready(.new)` artifacts.
- [ ] Force teardown rechecks the recorded workload/master tree and socket
  device/inode. Tests prove rebind without identity substitution is rejected
  and document the narrower same-UID boundary: substituting a second
  conforming dtach tree plus all guest-owned identity state may redirect the
  guest-local force signal. If later forced sync/discard fails, the original
  tree may remain alive. Effects remain inside the selected sandbox; retrying
  force and its whole-sandbox stop/removal is recovery, not a promise of
  per-session survival resistance against an adversarial guest.

**Validation:**
```bash
PYTHONPATH=src python3 -m pytest tests/unit/test_local_sessions.py tests/unit/test_host_paste.py -q
```

**depends-on:** group-1

---

### Group 3: Reconciliation and lifecycle integration

**Goal:** Preserve existing synchronization and destructive-lifecycle
guarantees when a workload outlives its initiating client.

**Deliverables:**
1. Active workload accounting that distinguishes attachment from liveness and
   supports several sessions.
2. Lazy ended-session reconciliation, deferred sync, pending host-context
   reporting, and no replay.
3. Final-workload autostop plus ordinary/forced stop and remove coordination.

**Acceptance Criteria:**
- [ ] Detached sessions count as active and prevent ordinary stop/remove and
  premature autostop.
- [ ] Each of `sessions`, `attach`, `sync`, `exec`, managed `run`, `stop`, and
  `rm` performs bounded session reconciliation before making its own admission,
  selection, synchronization, or lifecycle decision; parametrized tests pin
  every entry point.
- [ ] Autostop occurs only after the final session is terminal, deferred
  synchronization succeeds, and a second active-workload check remains zero;
  failed/pending sync leaves the sandbox running with an actionable result.
- [ ] Force first closes admission, then inventories and terminates every live
  session, observes each terminal state, completes the existing
  synchronization/discard decision, and only then stops or removes the
  sandbox; failure tests pin each transition and prove that a sync/discard
  failure can leave the sandbox and an original guest tree alive for retry.
- [ ] An unattended exit is reconciled without replay; missing host context
  remains visibly pending without losing committed guest work.
- [ ] Concurrent ordinary non-detachable workloads retain current behavior.

**Validation:**
```bash
PYTHONPATH=src python3 -m pytest \
  tests/unit/test_local_sessions.py \
  tests/unit/test_git_return.py \
  tests/unit/test_microsandbox_backend.py \
  --deselect tests/unit/test_git_return.py::test_host_git_idle_detection_allows_quiet_cpu_activity \
  --deselect tests/unit/test_git_return.py::test_host_git_idle_detection_kills_the_whole_inactive_process_group \
  --deselect tests/unit/test_git_return.py::test_host_git_waits_for_real_pipe_hup_after_leader_exits_and_kills_descendant \
  --deselect tests/unit/test_git_return.py::test_exited_leader_descendant_ignoring_sigterm_is_escalated_and_gone \
  -q
```

**depends-on:** group-2

---

### Group 4: Real proof, documentation, and Cloudflare alignment

**Goal:** Demonstrate the local contract end to end and make the future remote
plan preserve it.

**Deliverables:**
1. Opt-in real Microsandbox tests for concurrent sessions, deliberate/abrupt
   detach, reattach, redraw, exit, force, and sync.
2. README, manual, CLI help, support/dependency guidance, and no-history
   explanation.
3. Revised Cloudflare design/wish dependency, bounded per-session catalog,
   keepalive-while-active, and quiescent-backup criteria.

**Acceptance Criteria:**
- [ ] Real tests record two independently detachable sessions in one sandbox
  plus deliberate detach, abrupt disconnect, independent reattach, redraw,
  exit status, force termination, sync, and a nested host-tmux run without
  inner-tmux artifacts.
- [ ] Real and local-shell tests attach two clients simultaneously to one
  session and prove shared input/output, latest-client resize, one-client-close
  preservation, final-client attached-state clearing, and failed-second-client
  isolation.
- [ ] Docs distinguish live session persistence from sandbox/container
  persistence and never promise detached scrollback.
- [ ] The Cloudflare plan passes review after removing the one-active-lease
  contradiction and declaring this wish as a dependency.
- [ ] Full repository checks pass without a version change.

**Validation:**
```bash
: "${LIBRESBX_TEST_MSB:?absolute Microsandbox executable required}"
: "${LIBRESBX_TEST_MSB_HOME:?absolute isolated Microsandbox home required}"
: "${LIBRESBX_TEST_MSB_IMAGE:?Microsandbox image reference required}"
command -v tmux
LIBRESBX_REAL_DETACHABLE_SESSIONS=1 \
  python3 -m pytest tests/test_real_microsandbox_sessions.py -vv
make test
```

**depends-on:** group-3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] Multiple live sessions share one sandbox while remaining independently
  addressable and attachable.
- [ ] Detachment never terminates the remote process, leaks its control bytes,
  starts a replacement workload, or triggers early sync/autostop.
- [ ] Local dtach is visually and behaviorally transparent under host tmux.
- [ ] Stop/remove/force and Git return retain current data-loss protections.
- [ ] All existing non-detachable flows remain unchanged.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| The image does not provide dtach. | Low | Stage LibreSBX's bundled static fallback in a private runtime directory. |
| A TUI cannot redraw because dtach stores no screen. | Medium | Forward size and `SIGWINCH`, test supported agents, document no history. |
| Guest code tampers with sockets/status. | Medium | Restrictive path, exact safe IDs, bounded parsing, operational uncertainty, no host effects derived from guest fields. |
| A detached workload exits without a host client. | Medium | Lazy reconciliation and visibly pending sync; no daemon or false autostop claim. |
| Concurrent writers make a remote snapshot inconsistent. | High | Permit execution concurrency but publish durable remote state only at quiescence. |
| Container loss destroys live sessions. | High | Keep alive while active, retain last quiescent backup, and disclaim process checkpointing. |

---

## Review Results

### Final execution review - 2026-08-04

- **Verdict:** SHIP
- **Reviewed commit:** `0bfa368d50eee6b1cdc82d40711ba57cfb17c5dc`
- **Reviewed design SHA-256:**
  `0964c73ab37173b0fc655317e8dcd22a1b6681ed7f235dc7551fca869edb0874`
- **Reviewed wish SHA-256:**
  `760fbaa077caa3e262d106d8c41ebeed1961e153fa273b40292deb7974e57a93`
- **Reviewer:** `/root/final_review_dtach_quality`
- **Severity gaps:** None at HIGH or CRITICAL.
- **Evidence:** The runtime uses an image-provided `dtach` when `command -v`
  finds one, without a separate capability probe. Otherwise it stages the
  bundled static fallback without installing packages or modifying
  image-owned software. The full offline suite passed 2012 tests with 19
  expected opt-in skips, focused fallback coverage passed 18 tests, and the
  unchanged runtime retains the successful 11-test real Microsandbox
  lifecycle proof.
- **Scope:** Cloudflare adapter implementation remains explicitly outside this
  wish's completed runtime work.

### Session discovery UX amendment review, 2026-08-04

- **Verdict:** SHIP
- **Reviewed base:** `4f75416db4bf935ea1730c4b78592ff3d660e9e7`
- **Reviewer:** `/root/session_command_final_review`
- **Evidence:** Human session output no longer fits or truncates to terminal
  width; accepted user commands remain complete and omit template-added
  arguments; detachable managed and exec paths reject an oversized display
  command before session, selector, lifecycle, or provider effects. Numeric
  session IDs, single `SELECTOR:SESSION` attach syntax, compact state and age,
  and exact JSON fields passed independent review. Focused tests passed 836,
  the broader unit, CLI, and docs suite passed 1818 with two known man-page
  contract tests deselected, and final boundary regressions passed 3 tests.

### Session list UX execution review - 2026-08-03T08:41:39Z

- **Review context:** Execution review after fix loop 3
- **Verdict:** SHIP
- **Uncommitted diff SHA-256:**
  `91d8a634be6941815d39729c4f49314c6d9689abb0168b4799cd06f8e1bdc932`
- **Governing design reviewed-content SHA-256:**
  `a1b356c86a58f39991fcfb150eba21a02140132c06ad90e42e39e06e0d0401a9`
- **Governing wish amendment reviewed SHA-256:**
  `22704120908d50897e8072c22a37d83e343146f2cd7459d5464ed7217cc483b9`
- **Reviewer:** `/root/final_review_session_list_ux`
- **Severity gaps:** None.
- **Evidence:** Computed-width columns, exact empty output contracts, local
  command-derived first-free IDs, provider-neutral opacity, bounded atomic
  allocation, and the missing-state race correction all passed review. The
  exact focused suite passed 182 tests in 2.57 seconds. The deterministic race
  mutation returns `[0, 76]` for the former initializer and the corrected
  initializer allocates `bash` and `bash-2`.
- **Residual boundary:** The historical real Microsandbox E2E environment
  blocker remains separate and is not represented as passing.

### Session naming amendment plan review - 2026-08-03T08:37:40Z

- **Review context:** Plan amendment review
- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `22704120908d50897e8072c22a37d83e343146f2cd7459d5464ed7217cc483b9`
- **Governing design reviewed-content SHA-256:**
  `a1b356c86a58f39991fcfb150eba21a02140132c06ad90e42e39e06e0d0401a9`
- **Reviewer:** `/root/plan_review_session_naming_amendment`
- **Severity gaps:** None.
- **Evidence:** Provider-neutral IDs remain provider-assigned, sandbox-local,
  and opaque. The local Microsandbox adapter alone derives bounded IDs from
  executable names and atomically allocates the first free numeric suffix.
  Group 1 pins computed-width table alignment and exact empty table, quiet,
  and JSON behavior. The amendment adds no user-selected names, registry,
  daemon, compatibility path, or Cloudflare identity constraint.
- **Status handling:** The wish remains `IN_PROGRESS`; this amendment review
  does not regress the active execution lifecycle to `APPROVED`.

### Group 4 real-runtime execution - 2026-08-04

- **Command:** `LIBRESBX_REAL_DETACHABLE_SESSIONS=1` with executable
  `/home/z/.microsandbox/bin/msb`, a fresh private `/tmp` Microsandbox home,
  exact cached image
  `docker.io/docker/sandbox-templates@sha256:bcb94c5b1f817697d3cddef8ea7c2bf2b4319e09f0fe18cacde2540a105dbce4`,
  host tmux, a short `/tmp` pytest base, and five focused harness regressions
  deselected.
- **Outcome:** `11 passed, 5 deselected` with zero skips in `13.55s`. The five
  deselected regressions passed separately in the focused harness run.
- **Isolation:** The preflight sandbox inventory was empty. The raw cached
  image inventory SHA-256 was
  `e5158a9f44b02dd3469d7f9219438a8860c6464e1f4c92fca5809f9fed8ffe67`
  before and after the scenario, and the final sandbox inventory was `[]`.
  The harness used private HOME/XDG/TMP/tmux/Git state and removed its exact
  tmux/server/transport artifacts.
- **Evidence:** The governing scenario passed with two independently
  detachable sessions, deliberate and abrupt disconnect, independent
  reattach and redraw, simultaneous shared clients, exact exit status, live
  sync, lifecycle refusal, forced termination, final Git synchronization, and
  empty provider/session inventories after removal. The final focused rerun
  passed all 11 real tests with zero skips.
- **Corrections from real evidence:** Explicit sync remains available beside
  live detachable sessions. Forced termination validates the workload and
  dtach master process identities immediately before signaling the workload
  process group. Shared attachment readiness is proved by an attempt-specific
  live dtach client rather than the shared socket mode. The Cloudflare plan
  preserves native multiple-client attachment semantics.
- **Scope:** The wish remains `IN_PROGRESS`; this execution evidence does not
  mark the task done or replace independent review.

### Group 4 current full gate - 2026-08-04

- **Bootstrap behavior:** Before explicit bootstrap, `make test` failed with
  the actionable instruction to run `make test-bootstrap` and made no test
  environment or network request. `make test-bootstrap` installed the exact
  committed `requirements-test.txt` versions without upgrading pip and wrote
  the interpreter/input stamp.
- **Offline command and outcome:** With `PIP_NO_INDEX=1` and dead HTTP/HTTPS
  proxies, `make test` passed `2012` tests and reported `19` expected opt-in
  skips in `64.08s`. The skips are only the separately gated real Claude,
  Codex, Microsandbox Git/session/sync/template/tooling, and host-paste/agent
  proofs; none is a skipped ordinary repository test.
- **Focused evidence:** The exact selector and foreign-row, nonempty-baseline,
  cached-image, long and overlong tmux path, delayed tmux status, bootstrap,
  force-boundary, and Cloudflare governance regression tests passed `9`
  tests. All `19` embedded local-session shell programs passed `/bin/sh -n`.
- **Superseded red-gate history:** An earlier candidate run reported `20`
  failures also present on its parent baseline. That historical result did not
  weaken any criterion, but it is superseded by the current green offline full
  gate above and is not the status of this revision.

### Integration decision - 2026-07-30

- **Decision:** The user explicitly directed that all completed wish and Group
  4 work be merged to `main`.
- **Scope:** Merge the reviewed code, tests, and documentation despite the
  unavailable real Microsandbox runtime proof.
- **Evidence boundary:** This decision authorizes integration; it does not
  convert the missing `msb`, tmux, isolated home, or dtach-capable image into a
  passing result. The real E2E proof remains explicitly deferred and must not
  be reported as executed.

### Group 4 quality review — code/docs SHIP, runtime ENV-BLOCKED

- **Code/docs verdict:** SHIP
- **Reviewed commit:** `ae336aaa4bf7a9c5b202a54843704adf36095041`
- **Reviewer:** `/root/quality_pnds_group_4`
- **Evidence:** The real harness creates private HOME/XDG/TMP/tmux state before
  resolution, filters ambient configuration while retaining exactly the four
  governed inputs, isolates Git configuration, resolves tmux from trusted
  caller PATH to an absolute executable, and keeps sockets/logs/state inside
  the exact teardown root. Prior exact-process, sandbox-attribution, bounded
  cleanup, docs, dependency, version, and Cloudflare safeguards remain intact.
  Harness, contracts, CLI, docs/CI, missing-prerequisite, compile, groff, and
  diff checks passed.
- **Block diagnosis:** `env-tool-failure`. The specification and harness are
  complete and reviewed, but this host has no `msb` or `tmux`; no isolated
  Microsandbox home or dtach-capable image was supplied. The declared real E2E
  command therefore cannot run.
- **Selected route:** The user subsequently directed integration to `main` on
  2026-07-30. The reviewed code/docs were merged and their topic refs archived;
  task `t_ms5j67p3d4f35956` and the wish remain `in_progress` solely for the
  deferred real-runtime proof. Do not claim runtime success until those four
  prerequisites are available and the declared E2E command passes.

### Group 4 quality re-review — fix loop 2

- **Verdict:** FIX-FIRST; real execution remains environment-blocked
- **Reviewed commit:** `96494989db50386ffbad57702dc9bcd4e9808e7e`
- **Reviewer:** `/root/quality_pnds_group_4`
- **Findings:** The new isolation regression passed an empty controlled
  environment rather than the real `os.environ`, so it could not catch future
  ambient XDG/config copying and incorrectly excluded allowlisted MSB inputs.
  The harness also replaced caller PATH before resolving tmux, drifting from
  the declared `command -v tmux` prerequisite.
- **Required correction:** Exercise the real controlled environment, retain
  only the four explicit runtime inputs while excluding all ambient sentinels,
  and resolve tmux from the caller's trusted PATH before narrowing child
  environment (or make an absolute tmux path explicit).
- **Verified resolved:** Private directory creation/modes, production
  allowlisting, Git isolation, exact cleanup safeguards, docs, dependencies,
  version, and Cloudflare non-edits remain sound.
- **External blocker:** No real Microsandbox/tmux/image proof is available.

### Group 4 quality review — fix loop 1

- **Verdict:** FIX-FIRST; real execution remains environment-blocked
- **Reviewed commit:** `09ebdc12ac19bf962016145847effd14ab5ac757`
- **Reviewer:** `/root/quality_pnds_group_4`
- **Finding:** The real fixture isolated `HOME` but inherited ambient XDG
  config/state/cache/data and Git configuration. A developer's saved template
  or writable binds could enter the test sandbox, and test state could be
  written into the live user state directory.
- **Required correction:** Assign test-owned XDG config/state/cache/data,
  `TMPDIR`, and `TMUX_TMPDIR`; disable system/global Git configuration; and
  prove ambient sentinel config/state is neither read nor modified.
- **Verified intact:** Fail-fast prerequisites, exact/bounded cleanup and
  attribution, fake-runner integrity, docs consistency, untouched Cloudflare
  artifacts, and absence of dependency/version changes are sound.
- **External blocker:** Real runtime proof remains unavailable without
  Microsandbox, tmux, isolated home, and a dtach-capable image.

### Group 4 execution review — code/docs SHIP, runtime ENV-BLOCKED

- **Code/docs verdict:** SHIP
- **Reviewed commit:** `09ebdc12ac19bf962016145847effd14ab5ac757`
- **Reviewer:** `/root/review_pnds_group_4`
- **Evidence:** Cleanup is armed before tmux creation and uses exact atomic
  server/pane/socket identity, bounded transport waits, and no global scans or
  kills. Failure recovery compares raw Microsandbox inventory against a
  baseline, removes only one exact test-prefixed new sandbox, refuses
  ambiguity, preserves unrelated additions, and requires baseline restoration.
  Opt-in/no-skip, scenario coverage, docs, and current Cloudflare alignment
  remain intact. Harness, contracts, CLI, docs/CI, compile, groff, and diff
  checks passed.
- **Group status:** ENV-BLOCKED. The absolute Microsandbox executable,
  isolated runtime home, dtach-capable image, and tmux are unavailable, so the
  real E2E acceptance proof has not executed and no runtime success is claimed.

### Group 4 execution re-review — fix loop 2

- **Verdict:** FIX-FIRST; real execution remains environment-blocked
- **Reviewed commit:** `92cd8b0e41cdfdae16c7c8b15d9da0e20d557f5d`
- **Reviewer:** `/root/review_pnds_group_4`
- **Finding:** The harness armed tmux cleanup only after the detached server and
  CLI were already running. Failure while reading server/pane identity could
  leave the exact tmux/transport/runtime alive while both cleanup handles
  remained unset.
- **Required correction:** Arm exact-socket cleanup immediately after
  `new-session`, capture identity atomically where possible, always attempt
  bounded exact-server cleanup after possible creation, and compare raw
  Microsandbox inventory against the preflight baseline to remove only an
  exact newly created sandbox on setup failure.
- **Verified resolved:** Governing opt-in/no-skip behavior, normal transport
  identity cleanup, post-force sandbox absence, stop/removal docs, substantive
  scenario coverage, and current-main Cloudflare alignment are sound.
- **External blocker:** Real proof still lacks Microsandbox, tmux, isolated
  home, and a dtach-capable image.

### Group 4 execution review — fix loop 1

- **Verdict:** FIX-FIRST; real execution remains environment-blocked
- **Reviewed commit:** `d0b4f1f79ccacf6a1574253c0a8b51bcbd6e70ce`
- **Reviewer:** `/root/review_pnds_group_4`
- **Findings:** The real test gated on a different environment variable than
  the declared validation command, allowing a vacuous skip; forced-removal
  cleanup did not independently prove the sandbox, outer tmux server, and
  abrupt transport descendants were gone; and README incorrectly implied
  ordinary `stop` terminates a live detachable session.
- **Required correction:** Align the opt-in variable and require zero skips for
  real evidence, add bounded independent inventory/process cleanup assertions,
  and document that ordinary stop/unforced removal refuse live sessions while
  forced removal terminates them.
- **Verified intact:** Prerequisites otherwise fail before creation; the public
  CLI scenario substantively covers the required session behavior; docs cover
  selectors, multiple sessions, detach/redraw/no-history/persistence/sync/
  capability semantics; and latest main already has reviewed Cloudflare
  dependency/concurrency/keepalive/shutdown-first alignment.
- **External blocker:** This host lacks Microsandbox, tmux, an isolated
  Microsandbox home, and a dtach-capable image, so no real E2E success is
  claimed.

### Group 3 integrated validation

- **Integrated commit:** Group tip
  `d2c1298c64902fec131e4b4bf4f0a351d1f4b294` merged into the wish branch.
- **Declared command correction:** The source-layout command uses
  `PYTHONPATH=src` and explicitly deselects four environment-sensitive
  process-activity/reaping tests. Three repeatedly leave already-killed zombie
  descendants visible under this container's `/proc`; the quiet-CPU sampler
  also failed repeatedly on current main under host load. None touches the
  Group 3 lifecycle paths, and all were separately recorded/reproduced.
- **Result:** The corrected declared command passed `561` tests with `4`
  explicit deselections in `21.67s`.

### Group 3 quality review — SHIP

- **Verdict:** SHIP
- **Reviewed commit:** `d2c1298c64902fec131e4b4bf4f0a351d1f4b294`
- **Reviewer:** `/root/quality_pnds_group_3`
- **Evidence:** Runtime-consuming effects now require successful live-transport
  acknowledgement after durable marking and final proof; acknowledgement
  failure suppresses stop, retains actionable host context, and retries without
  replaying reconciliation. Direct managed and provider-exec tests admit
  `ordinary_busy` while deferring effects. All prior concurrency,
  `BaseException` restoration, force/recovery, acknowledgement/capacity,
  bounds, selector, typed-sync-reason, and no-provider guarantees remain
  intact.
- **Validation:** Exact, aggregate, architecture, and focused suites passed 6,
  693, 19, and 832 tests with documented baseline exclusions; compileall and
  diff checks passed.
- **Scope:** The final correction is limited to the coordinator and focused
  tests, with no dependency, configuration, daemon, journal, version, or
  unrelated process-idle change.

### Group 3 quality re-review — fix loop 2

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `a94037533cfc2259f12bcb51379bceb25afc7e8c`
- **Reviewer:** `/root/quality_pnds_group_3`
- **Finding:** The combined managed-autostop callback could still stop the
  sandbox before provider acknowledgement, even though local acknowledgement
  requires a live `msb exec` transport. Required order is durable mark, final
  proof, acknowledgement, runtime-consuming effect/autostop, then retirement.
  Existing tests did not cover that callback/ack cross-product.
- **Coverage gap:** Add a direct `ordinary_busy` admission regression; the
  meaningful shared-lock concurrency test reached the LIVE branch first.
- **Verified resolved:** LIVE concurrency, uncertain blocking, one shared
  CLI/backend coordinator, `BaseException` restoration, bounded context scans,
  typed sync-block reasons, and existing force/recovery/capacity/selector/
  no-provider behavior remain sound. No scope creep was found.

### Group 3 quality review — fix loop 1

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `c6065d3d1206274a1fcb906b1fe06e6c6527bf77`
- **Reviewer:** `/root/quality_pnds_group_3`
- **Findings:** Pre-workload reconciliation rejected known live detachable and
  ordinary shared workloads instead of allowing concurrency and deferring
  effects; `KeyboardInterrupt`/other `BaseException` could bypass temporary
  runtime restoration; autostop preceded guest acknowledgement even though
  acknowledgement needs the running transport; managed recovery duplicated
  backend orchestration; host-context enumeration/removal materialized
  unbounded directories; and explicit sync lost its actionable blocked reason.
- **Required correction:** Preserve concurrent admissions while deferring
  sync/autostop, restore across all interruption paths, acknowledge safely
  before stopping while retaining host intent, consolidate the workload
  sequence in the backend, bound enumeration to 257 plus bytes, and expose a
  typed retryable sync result.
- **Verified intact:** No dependency, daemon, journal, installer, or recovery
  framework was introduced; provider/guest fields remain bounded and cannot
  construct host paths or argv. Diff checking passed; supplied focused and
  architecture suites passed 815 and 19 tests.

### Group 3 execution escalation review — SHIP

- **Verdict:** SHIP
- **Reviewed commit:** `c6065d3d1206274a1fcb906b1fe06e6c6527bf77`
- **Reviewer:** `/root/review_pnds_group_3`
- **Escalation:** Higher-effort attempt `1/2` succeeded; no second escalation
  is warranted.
- **Evidence:** Restoration is re-armed only after a later successful runtime
  restart, so stopped/crashed pre-autostop followed by managed or provider-exec
  work restores the new transition exactly once. Failed starts, failed stops,
  and no-later-restart paths do not add retries. The 36-case matrix passed
  after reproducing 16 failures before the correction; focused and
  architecture suites passed 815 and 19 tests. Independent production traces,
  AST parsing, and diff checking passed.
- **Prior invariants:** Force/ordinary-busy separation, provider uncertainty,
  transactional effects, crash-intent ordering, acknowledgement/capacity,
  selectors, bounds, no replay, zero-lock release during workloads, and
  no-provider behavior remain intact.

### Group 3 execution review — fix-loop cap diagnosis

- **Verdict:** BLOCKED at the ordinary three-fix-loop cap
- **Reviewed commit:** `e1d0e10c75fd3b0be6b966239de417ac6d235640`
- **Reviewer:** `/root/review_pnds_group_3`
- **Remaining finding:** A pre-workload autostop consumes the command-wide
  restoration flag. If the following ordinary managed/exec workload restarts
  the originally stopped or crashed runtime, scope exit skips the new
  restoration obligation and leaves the sandbox running.
- **Required correction:** Track restoration consumption per runtime
  transition/epoch, or re-arm the original stopped/crashed obligation whenever
  a later workload restarts the runtime. Cover stopped/crashed ×
  context/provider intent × managed/exec, with autostop enabled/disabled and
  stop success/failure.
- **Verified intact:** The final force/ordinary-busy distinction, exact-one
  standalone autostop, production pre/post reconciliation, transactional
  effects, host-intent crash ordering, acknowledgement/capacity, bounds,
  selectors, and no-replay behavior are sound.
- **Cap diagnosis:** `model-capacity`, escalation attempt `0/2`. Context and
  specification are complete, the environment and focused tests work, and the
  new read-only production trace isolates a compositional state-model defect
  missed by the medium-effort fixer after three loops. Other causes are ruled
  out: no missing context, ambiguous criterion, or environment/tool failure is
  involved.
- **Selected route:** One fresh higher-effort engineering escalation, limited
  to the runtime-transition restoration invariant; task remains
  `in_progress`.

### Group 3 execution re-review — fix loop 3

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `d7547b4a0df91b7ae6999a1f8a595c430393e9c6`
- **Reviewer:** `/root/review_pnds_group_3`
- **Findings:** Forced removal confused an ordinary workload's zero-lock
  contention with uncertain detachable state and aborted before its intended
  stop/wait path; coordinator autostop followed by recovery restoration could
  stop the same runtime twice; and managed run/provider exec still reconciled
  only after workload admission/execution rather than before it.
- **Required correction:** Model ordinary-busy separately from provider
  uncertainty for force, mark coordinator autostop as consuming runtime
  restoration, and put production managed/exec entry through pre-admission
  reconciliation within one recovery scope while retaining post-workload
  reconciliation for deferred effects.
- **Verified improvements:** Actual sync/publication now remains inside
  admission and workload exclusivity; stop/rm retain sorted admissions; host
  intents are independently enumerable with safe effect/ack/retirement order;
  bounded contention is distinct from capacity; no replay, selector scope, and
  the six-operation contract remain intact.
- **Validation context:** Focused, architecture, and host-context suites passed
  673, 19, and 2 tests; compile/diff checks passed. A broader run encountered
  only the previously reproduced process-reaping failure.

### Group 3 execution re-review — fix loop 2

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `a05365d64c5913cbc32dc5611c55f876d4acecbf`
- **Reviewer:** `/root/review_pnds_group_3`
- **Findings:** Quiescence locks were released before actual sync/autostop and
  before stop/rm reused cached inventory; provider acknowledgement preceded
  durable autostop/context retirement without a way to enumerate orphan host
  intents; and stopped/crashed recovery still used separate cycles for
  reconciliation and several actual operations. Nonblocking admission also
  misreported ordinary contention as capacity exhaustion.
- **Required correction:** Hold one admission/quiescence transaction through
  publication or lifecycle effect, retain/re-enumerate host intent until
  autostop and retirement finish, scope recovery across reconciliation plus
  the actual operation, and distinguish capacity from bounded lock contention.
- **Contract alignment:** Terminal-record acknowledgement is an explicit sixth
  provider operation. It remains narrow cleanup, occurs only after durable host
  reconciliation, and replaces permanent catalog growth rather than adding a
  daemon or recovery subsystem.
- **Verified intact:** Acknowledgement is metadata-last and retry-idempotent;
  sequential capacity, partial cleanup, bounds, selector scope, no replay, and
  prior forced-rm ordering remain sound.
- **Validation context:** Focused, broader, and unit suites passed 685, 914,
  and 1141 tests apart from four process-reaping failures reproduced on main;
  compileall and diff checking passed.

### Group 3 execution review — fix loop 1

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `c462f0dbfe3f26207a69cdd7a1e98a066e125c25`
- **Reviewer:** `/root/review_pnds_group_3`
- **Findings:** Existing managed-run and provider-exec sync/autostop paths
  ignored live/uncertain reconciliation and could publish or stop while a
  detached writer remained; default reconciliation guest-executed before
  existing stopped/crashed runtime recovery; and terminal provider records
  were never acknowledged/retired or capacity-checked, permanently exhausting
  the 256-record bound.
- **Required correction:** Make reconciliation authoritative over ordinary
  post-workload sync/autostop, preserve runtime recovery ordering for every
  real provider-backed entry point, and add crash-safe terminal-record
  acknowledgement plus bounded admission with sequential-capacity and cleanup
  failure tests.
- **Verified intact:** Forced-rm ordering, coordinator lock ordering, and the
  durable reconciled mark before second inventory are sound. The patch is
  large but remains one coordinator, tiny host context, and thin hooks rather
  than unrelated framework creep.
- **Validation context:** Supplied required, full-unit-exclusion,
  CLI/compat/session, architecture, and lifecycle suites passed 495, 1125,
  586, 19, and 17 tests; four process-reaping failures reproduced unchanged on
  the integration base.

### Group 2 integrated validation

- **Integrated commit:** Group tip
  `8b9b5c84be5f7c03a7b6bf13b5fdca2656623882` merged into the wish branch.
- **Declared command correction:** As in Group 1, the source-layout checkout is
  not installed into ambient Python, so the validation command explicitly sets
  `PYTHONPATH=src`.
- **Result:** The declared Group 2 command passed `130` tests in `4.82s`.

### Group 2 quality review — SHIP

- **Verdict:** SHIP
- **Reviewed commit:** `8b9b5c84be5f7c03a7b6bf13b5fdca2656623882`
- **Reviewer:** `/root/quality_pnds_group_2`
- **Evidence:** The atomic blocked-pending TSTP protocol closes the former
  CONT race; nested cleanup restores terminal state and handlers before exact
  terminating-signal handoff even when resize or disconnect fails. Tests cover
  all terminating signals with production SIGINT behavior, normal and raced
  suspend/resume, durable-master survival, real guest-shell claim concurrency,
  helper cleanup, and typed terminal geometry. Focused and required suites
  passed 9, 130, and 562 tests; compileall, all 11 shell syntax checks, and
  diff checking passed.
- **Scope:** No dependency, configuration, backend, daemon, installer, tmux,
  screen, or lifecycle-policy change was introduced.

### Group 2 quality re-review — fix loop 3

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `b968ac08fb551d265d45ef69b713e4541224a6b0`
- **Reviewer:** `/root/quality_pnds_group_2`
- **Findings:** Checking pending `SIGCONT` separately from self-`SIGTSTP`
  retained a lost-wakeup window; the SIGINT test replaced Python's production
  handler with `SIG_DFL`; and setup/disconnect exceptions could bypass final
  terminating-signal redelivery.
- **Resolved findings:** HUP/INT/QUIT/TERM now detach only the client, restore
  the terminal and handlers, preserve the durable master, and normally retain
  conventional signal status. Test-helper crash cleanup is bounded; every
  earlier ownership, concurrency, duplication, and geometry correction remains
  intact.
- **Validation evidence:** Focused relay tests passed 7 tests; required suites
  passed 128 and 562 tests; compileall, all 11 shell syntax checks, and diff
  checking passed.

### Group 2 quality re-review — fix loop 2

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `7b884c0f1bd6f8d489bc972cc5f720191d7051f6`
- **Reviewer:** `/root/quality_pnds_group_2`
- **Findings:** The signal-safe relay detached and restored correctly but
  discarded HUP/INT/QUIT/TERM and therefore converted client signal
  termination into exit zero; the TSTP/CONT handshake retained a lost-wakeup
  window; and failing relay tests could orphan their separately sessioned
  helper processes.
- **Resolved findings:** Real guest-shell claim concurrency, consolidated
  ownership/cleanup paths, typed 16-bit geometry bounds, client-only signal
  targeting, and terminal/handler restoration are present and focused.
- **Validation evidence:** Exact-tree focused suites passed 112, 125, and 562
  tests; compileall, all 11 embedded shell syntax checks, and diff checking
  passed. Independent AST/shell/diff checks also passed.

### Group 2 quality review — fix loop 1

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `0ba8690c45342122eec0e67cfba0a455bbb025c8`
- **Reviewer:** `/root/quality_pnds_group_2`
- **Findings:** The raw-terminal relay owned only `SIGWINCH`, so terminating
  signals could bypass client detach and terminal restoration; the atomic
  claim race was proven only by a fake transport rather than the embedded
  guest script; claim/release and cleanup logic was duplicated between start
  and attach; and dimensions above 65535 raised an untyped local
  `OverflowError`.
- **Required correction:** Own terminating and suspend/resume signals like the
  established PTY relay while preserving the dtach master, add real-shell
  concurrency and PTY signal tests, consolidate shared ownership/cleanup
  paths, and reject unsupported geometry through the typed session contract.
- **Verified intact:** The implementation remains a bounded, narrow local
  provider/raw-PTY adapter with no tmux, screen, daemon, installer, dependency,
  or lifecycle-policy creep. Static Python parsing, all embedded `/bin/sh`
  syntax checks, and `git diff --check` passed.

### Group 2 execution review — SHIP

- **Verdict:** SHIP
- **Reviewed commit:** `0ba8690c45342122eec0e67cfba0a455bbb025c8`
- **Reviewer:** `/root/review_pnds_group_2`
- **Evidence:** Start-specific fast exits return a connection whose `wait()`
  reports exact zero or nonzero status, while all other start readiness errors
  and every exited attach remain strict. Transport-owned atomic claims,
  no-takeover behavior, exact-owner readiness/cleanup, abrupt-disconnect
  persistence, tamper handling, and namespace distinctions remain intact.
  Focused, local-session/host-paste, and session/backend/compatibility suites
  passed 4, 120, and 562 tests; compileall and diff checks passed.

### Group 2 execution re-review — fix loop 3

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `614e910be932b0a0acd6ee45354c5a08888bf79a`
- **Reviewer:** `/root/review_pnds_group_2`
- **Finding:** A fast workload could record its exit before readiness sampled
  the dtach socket. The readiness probe then returned `EXITED`, but
  `start_terminal()` converted that start-specific outcome to
  `LocalSessionError` instead of returning the connection so `wait()` could
  report the exact remote exit status. An independent exit-status-7
  counterexample reproduced the fault.
- **Resolved findings:** Timed leases, PID state, signaling, and takeover are
  gone; atomic transport-owned claims exclude competitors and fail closed when
  abandoned; exact-owner readiness/cleanup and corrupt namespace handling
  remain sound.
- **Validation evidence:** Adversarial counterexamples passed 9 tests;
  required local-session/host-paste and session/backend/compatibility suites
  passed 118 and 562 tests; compileall and diff checks passed.

### Group 2 execution re-review — fix loop 2

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `c37fdb7dad3150d9a854c9d081ba8e961083bd0a`
- **Reviewer:** `/root/review_pnds_group_2`
- **Findings:** Timed stale takeover remained unsafe: a paused old claimant
  could resume inside replacement ownership, killing its shell PID did not
  reliably kill the dtach child, and a tampered or reused guest PID could
  target an unrelated process. The ten-second lease could also expire before
  the equally bounded control call returned. The reviewer required removal of
  PID-based forced recovery and timed takeover in favor of an atomic
  claim-and-attach handshake or explicit uncertainty.
- **Resolved findings:** Start and attach now wait for a live dtach socket;
  correctly attributed immediate disconnect preserves the master; corrupt
  namespaces fail distinctly while an absent namespace and dtach capability
  errors retain their separate meanings.
- **Validation evidence:** Focused counterexamples passed 31 tests; required
  local-session/host-paste and session/backend/compatibility suites passed 112
  and 562 tests; compileall and `git diff --check` passed.

### Group 2 execution review — fix loop 1

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `8586d037ede0b3714e43bc733468c2c1ddab8628`
- **Reviewer:** `/root/review_pnds_group_2`
- **Findings:** A second client could replace a valid pending attachment claim
  before the first client opened its terminal; `start_terminal()` returned
  before the guest dtach master/socket was proven ready, so an immediate
  disconnect could lose the workload; and an invalid or inaccessible private
  namespace was reported as an empty inventory instead of operational
  uncertainty.
- **Verified intact:** The adapter uses exact structured argv, safe IDs, a
  private namespace, dtach `-E -z -r winch`, a bounded Ctrl-P Ctrl-Q parser,
  resize forwarding, bounded hostile-state parsing, and capability guidance
  without tmux, screen, installation, daemon, or lifecycle-policy creep.
- **Validation context:** The candidate's focused suites passed. Four failures
  in the full unit suite reproduced identically at the Group 2 base
  `8578af228a2d3bcb230aeeef25c6507858d28cc6`, so they are recorded as
  pre-existing rather than Group 2 regressions.

### Group 1 integrated validation

- **Integrated commit:** Group tip
  `585cd38cbc227e59a00af71ed9aa14ae8faca1d9` merged into the wish branch.
- **Declared command correction:** The source-layout checkout is not installed
  into the ambient Python, so the validation command now explicitly sets
  `PYTHONPATH=src`; the prior literal command failed collection with
  `ModuleNotFoundError: libresbx`.
- **Result:** Corrected declared command passed `268` tests in `0.42s`.

### Group 1 quality review — SHIP

- **Verdict:** SHIP
- **Reviewed commit:** `585cd38cbc227e59a00af71ed9aa14ae8faca1d9`
- **Reviewer:** `/root/quality_pnds_group_1`
- **Evidence:** Normalized name prefiltering avoids unrelated provider calls;
  attachment uses a typed atomic claim/conflict; nested provider evidence types
  fail closed; display sanitization has one implementation. Required, backend,
  focused CLI, and contract/architecture suites passed 268, 294, 157, and 38
  tests respectively, with 161 focused CLI tests deselected.

### Group 1 quality review — fix loop 1

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `edddd2aa34f25f6b9bef95d617dd8cef1d6f0813`
- **Reviewer:** `/root/quality_pnds_group_1`
- **Findings:** Explicit name/fragment resolution amplified into inspection of
  every sandbox; attachment exclusivity was a non-atomic list-then-attach
  snapshot; nested exit/uncertainty result types were not enforced. A low
  duplication in ASCII display sanitization was also identified.
- **Verified intact:** Provider-neutral imports, safe IDs/structured argv,
  bounded fields/work, sanitized diagnostics, and the absence of new
  dependencies, secrets, daemons, or provider coupling.

### Group 1 execution review — SHIP

- **Verdict:** SHIP
- **Reviewed commit:** `edddd2aa34f25f6b9bef95d617dd8cef1d6f0813`
- **Reviewed at:** `2026-07-29T06:43:29Z`
- **Reviewer:** `/root/review_pnds_group_1`
- **Evidence:** All prior selector, mixed-state, sanitization, and diagnostic
  gaps are resolved. Group contract tests passed 258 tests; backend tests
  passed 292; focused CLI selector/session tests passed 157 with 161
  deselected; AST/counterexample, compileall, and diff checks passed.

### Group 1 execution re-review — fix loop 2

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `def7a721a318fd6e7516303161b432dfd04898a6`
- **Reviewer:** `/root/review_pnds_group_1`
- **Remaining findings:** Provider commands classified an existing-directory
  selector before shared NFC normalization; bare attach excluded attached live
  sessions before uniqueness instead of counting all live detachable sessions
  and then validating the selected session's attachment state.
- **Resolved findings:** Mixed live-detached/exited selection, control
  sanitization, candidate-bearing ambiguity diagnostics, and name-fragment NFC
  normalization.

### Group 1 execution review — fix loop 1

- **Verdict:** FIX-FIRST
- **Reviewed commit:** `d375a1c3f835ea820f7d4e88e0f25465cb3e2def`
- **Reviewer:** `/root/review_pnds_group_1`
- **Findings:** Adapter-owned selector prefiltering still bypassed the shared
  normalized resolver; exited records could make one live session ambiguous;
  untrusted session display fields were printed unsanitized; ambiguity
  diagnostics omitted candidate names.
- **Validation evidence:** `git diff --check` and provider-neutral import/AST
  checks passed. The reviewer did not run pytest because of its read-only
  worktree policy; the engineer recorded 251 focused and 624 expanded tests
  passing with `PYTHONPATH=src`.

### Selector amendment review — 2026-07-29T03:56:37Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `3a6992c79a44776ec53502d4acf0a82cb29e1d4299fec1a9041eb63b29abbad6`
- **Governing design reviewed-content SHA-256:**
  `a283b0be8b4ce13d2bb5be9b611cb3ddefbd273fa249762b8db463db11159e05`
- **Reviewer:** `/root/review_attach_selector_wish`
- **Evidence:** The plan covers bare attach's empty selector, shared
  CWD-first/global-second exact/fragment resolution, canonical directory
  selectors, common singular-command reuse, preserved multi-target
  cardinality, and prohibition of adapter or attach-specific resolver copies.

### Plan review — 2026-07-29T03:40:15Z

- **Verdict:** SHIP
- **Reviewed WISH SHA-256:**
  `2b7f7fc0fca1130a52243d853042703b82980dbba4b2b022027033c5121c075f`
- **Governing design reviewed-content SHA-256:**
  `bd777df9d5a8bba61252d0b3b7a84303ed063732f264394b8f91a98641d88a0f`
- **Reviewer:** `/root/review_detachable_sessions_wish`
- **Evidence:** No remaining gaps. The review verified independently
  shippable fake/local/lifecycle/real-proof groups, reconciliation at every
  lifecycle entry point, exact autostop and force ordering, fail-fast real-msb
  prerequisites, and the durable Cloudflare dependency correction.

---

## Files to Create/Modify

```text
.genie/brainstorms/provider-neutral-detachable-sessions/
.genie/wishes/provider-neutral-detachable-sessions/WISH.md
.genie/brainstorms/cloudflare-sandbox-backend/DESIGN.md
.genie/wishes/cloudflare-sandbox-backend/WISH.md
README.md
sbx.1
src/libresbx/cli.py
src/libresbx/sbx_compat.py
src/libresbx/sessions.py
src/libresbx/local_sessions.py
src/libresbx/microsandbox_backend.py
src/libresbx/git_return.py
tests/unit/test_sessions.py
tests/unit/test_local_sessions.py
tests/test_real_microsandbox_sessions.py
```
