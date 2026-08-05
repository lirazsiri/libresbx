# Wish: Fast, Explicit Sandbox Reuse

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
| **Slug** | `fast-sandbox-reuse` |
| **Date** | 2026-08-05 |
| **Author** | Liraz Siri |
| **Appetite** | medium |
| **Branch** | `wish/fast-sandbox-reuse` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm, direct wish_ |

## Summary

Make repeated commands against an existing Microsandbox fast and predictable.
LibreSBX keeps the selected sandbox unless refresh is explicitly enabled with
`--refresh` or configuration, avoids repeated discovery and readiness work,
memoizes expensive template hashing, and skips unchanged guest-to-host Git
synchronization without weakening its fallback behavior.

The shipped steady-state path measured a 697.5 ms median over ten
`sbx -t codex /bin/true` runs on 2026-08-05, while ten direct
`msb exec --no-tty sbx-libresbx-b786437fd4c6 -- /bin/true` runs measured a
7 ms median on the same running sandbox. The ordered LibreSBX samples were
691, 692, 694, 697, 697, 698, 703, 708, 708, and 713 ms; the ordered direct
samples were 6 ms followed by nine 7 ms samples. Each sample used nanosecond
timestamps immediately around the displayed command with stdout redirected.

The optimization mechanisms also have direct evidence. A current installed
`cProfile` run of
`/home/z/.local/share/pipx/venvs/libresbx/bin/python -m cProfile -s cumulative /home/z/.local/bin/sbx -t codex /bin/true`
measured 159 ms in actual user-template resolution, including 341 file hashes;
172 ms in `direct_sync_guest_heads`; 315 ms in the repeated Docker probe; 32 ms
in the agent probe; 48 ms in image resolution; and 29 ms in sandbox selection.
Profiler overhead means these cumulative figures are attribution evidence and
must not be added or compared directly with the unprofiled median. A process
trace of the pre-optimization path issued two full sandbox lists, thirteen
inspections, three version probes, eight guest executions, two image commands,
and one secret modification for one `/bin/true`. These observations justify
the individual mechanisms below; each group must remeasure its own affected
phase before and after implementation.

## Scope

### IN

- Make refresh opt-in through the exact positive CLI spelling `--refresh`, with
  `--no-refresh` as its override; project/global configuration uses mutually
  exclusive `refresh` and `no-refresh` directives. Effective precedence is
  CLI, project, global, then the false default.
- Reuse the already selected compatible sandbox when refresh is false, even
  when mutable template preparation inputs have changed. New sandboxes still
  use current template inputs.
- Memoize copied-artifact content digests behind a cheap recursive metadata
  fingerprint whenever template identity must actually be calculated.
- Resolve a known sandbox by exact name instead of listing and inspecting the
  complete Microsandbox inventory. Adopt an existing pre-change sandbox once
  without replacing it, then retain enough private host state for direct
  lookup on later runs.
- Persist generation-bound facts proving that LibreSBX completed preparation.
  Do not cache claims about current guest health; same-generation guest
  mutation is allowed and an affected workload fails normally without retry.
- Give every newly created managed sandbox a creation-unique instance label and
  bind selection/preparation state to that label. A legacy sandbox without the
  label may be adopted for exact lookup but receives no persisted preparation
  shortcut until refresh or recreation produces a labeled instance.
- Share runtime, sandbox, session, Docker, agent, credential, and related probe
  results within one invocation so each distinct fact is observed at most once.
- Persist guest-head, ordinary host-head, and final owned-host-namespace
  digests after successful Git synchronization; skip fetch and both pruning
  passes only when all three live ref maps match the persisted baseline.
- Add focused unit, contract, documentation, and real Microsandbox performance
  coverage for the optimized steady-state path and every fallback.

### OUT

- A daemon, filesystem watcher, database, background refresh service, or new
  general-purpose cache framework.
- Automatic refresh by default, in-place replay of template `RUN` instructions,
  or silent replacement of an existing sandbox.
- Caching dynamic sandbox status, agent availability, Docker health, or other
  claims about the guest's current mutable state.
- Cached Git reachability results, changes to merged-ref pruning semantics, or
  skipping fetch when only one side of the synchronization baseline matches.
- Python import/startup optimization, Microsandbox runtime changes, Genie hook
  changes, or broad diagnostic scans on ordinary run and exec paths.
- Recovery or migration for detachable guest sessions orphaned by development
  builds that predate the pending-start marker. This feature is unreleased;
  users with uncertain legacy sandboxes refresh or recreate them.
- Version bumps, release work, remote pushes, or pull requests.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `--refresh` is the exact positive spelling; `--no-refresh` is its inverse, and saved configuration uses `refresh`/`no-refresh` with CLI over project over global over false-default precedence. | Refresh is a lifecycle choice, and every broader setting needs a narrower off switch. Users who did not request it keep their current sandbox. |
| 2 | Partition inputs explicitly as shown below: the stable reuse key selects a sandbox; the preparation revision records what was installed; invocation inputs affect only the command. | Template content changes must be observable without making them an unconditional sandbox-selection change. |
| 3 | An explicit refresh performs the existing safe final synchronization/removal boundary before replacing a stale sandbox, then prepares from current inputs. | Replaying arbitrary preparation commands in place is not generally idempotent; explicit replacement has a clear data-loss boundary. |
| 4 | Store one small private host selection/completed-preparation record for the exact sandbox generation and use one bounded legacy adoption pass only when that record is absent. | This preserves the user's current sandbox across the behavior change and removes repeated all-sandbox discovery afterward. |
| 5 | Store disposable template digest memoization under the XDG cache directory, keyed by hashing schema and absolute COPY source, with recursive path/type/mode/size/time metadata. | The host inputs are trusted; metadata is a cheap invalidation hint while the retained content digest preserves identity semantics. |
| 6 | Treat every cache or completed-preparation record as an optimization hint. Missing, malformed, mismatched, or uncertain state runs the authoritative slow path and republishes state only after success. | Optimization must not convert stale state into false preparation or a false synchronization success. |
| 7 | Extend the existing generation `sync-state.json` with guest-head, ordinary host-head, and final owned-host-namespace digests and write them atomically under the existing synchronization lock. | All three ref maps feed current synchronization and pruning; the baseline belongs to one isolated generation and needs no additional Git state store. |
| 8 | Keep current fetch validation and both pruning passes on every slow-path synchronization. | The untrusted guest boundary still requires validation; pruning cannot be inferred safely after any relevant ref map changes. |
| 9 | Measure the installed CLI against direct Microsandbox on the same host and already-running sandbox, and also assert deterministic provider-call counts. | Wall-clock evidence proves user benefit while call-count tests prevent the redundant work from returning. |
| 10 | Add a creation-unique label to every new managed sandbox and require it to match before using persisted preparation facts. | Deterministic plan identity is reused after remove/create and is not a generation identifier, especially outside isolated Git mode. |
| 11 | Pending-start markers protect detachable sessions started by this implementation; do not add rollout state or recovery for sessions orphaned by earlier development builds. | LibreSBX is unreleased and the user explicitly accepts this edge case. A one-time legacy inventory marker would add compatibility state for behavior with no supported consumer. |

### Input partition

| Class | Inputs | Behavior when changed |
|-------|--------|-----------------------|
| Stable reuse key | Canonical host workspace and workspace mode; explicit template selector; requested CPU, memory, network, binds, masks, Docker policy/capacity, and root capacity; credential/account boundary; agent kind/mode; Git seed policy; other explicitly requested isolation boundaries. | Selects a different compatible sandbox because the invocation itself requests a different runtime or trust boundary. This is not template refresh. |
| Preparation revision | Effective template `FROM` image and manifest, `INIT`, `COPY`, and `RUN`; prepared agent payload/version facts; any other resolved input applied only while creating the sandbox. | Recorded on successful creation. Default reuse keeps the existing revision; `--refresh` compares with current inputs and safely replaces only on a mismatch or unknown adopted revision. |
| Invocation-local | Template `ENTRYPOINT` and template `ENV`; explicit command arguments, terminal/session choices, and credentials or environment values intentionally reconciled for the next connection without recreation. | Applied to the current invocation and never causes refresh. A changed template `ENV` is visible on the next reused command without replacement. |

`--name` keeps its exact-target and compatibility rules; `--refresh` may replace
that managed target only after the normal guarded synchronization/removal
boundary. `--new` always creates from the current preparation revision and
makes configured refresh irrelevant; an explicit `--new --refresh` is rejected
as contradictory, while `--new --no-refresh` remains an ordinary fresh create.
`--refresh` never bypasses `--name` compatibility or existing `--force` rules.
Dry-run reports reuse, refresh, or creation without provider or cache writes.
If legacy adoption finds multiple compatible
candidates, it preserves the current ambiguity error. If final synchronization
or guarded removal fails, refresh stops and leaves the old sandbox selected.
`--refresh` reconciles preparation revision and is not an unconditional repair
or rebuild command. Same-revision guest corruption remains an ordinary workload
failure; users request a fresh environment with `--new` or explicit removal.

## Simplicity Case

- **Simplest complete design:** one explicit refresh boolean, one stable
  generation-scoped selection/preparation record, one disposable template
  digest memo, one invocation-local fact cache, and the complete three-map
  baseline in the existing Git synchronization marker.
- **Added machinery:** the selection record is required to keep the current
  sandbox while enabling exact future lookup; the current user `codex` template
  resolves seven COPY operations and hashes 341 files, including the configured
  95 MiB Genie release tree; the three-map Git baseline is required because
  guest refs, ordinary host heads, and the final owned namespace all influence
  current behavior.
- **Deferred until measured:** Python import restructuring requires a separate
  profile after these hot-path calls are removed; a daemon or watcher requires
  evidence that bounded on-demand metadata checks remain material; Git graph
  caching requires evidence that slow-path pruning is still frequent enough to
  matter. Recovery of pre-marker orphaned sessions is deferred until a released
  version creates a real compatibility obligation.
- **Complexity removed:** no periodic validation, cache eviction policy beyond
  disposable/versioned entries, template replay protocol, reachability cache,
  persistent service, compatibility alias, or second synchronization format.

This is a direct wish because the user contract, measured hot phases, existing
state locations, and fallback semantics were resolved in the preceding
profiling discussion. The review gate remains responsible for rejecting any
state whose measured benefit or invalidation boundary is still unclear.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] Without `--refresh` or `refresh` configuration, a changed preparation
  revision does not select, create, remove, or reprepare another sandbox.
- [ ] `--refresh` and `--no-refresh` are mutually exclusive on managed runs;
  save writes `refresh` or `no-refresh` while removing its counterpart; every
  CLI/project/global precedence pair is tested; and the final default is false.
- [ ] A requested refresh with a changed preparation revision completes the
  existing safe final Git synchronization boundary before replacement and
  prepares the replacement from current inputs; an unchanged revision reuses
  the existing sandbox.
- [ ] Changed template `ENV` and `ENTRYPOINT` values apply immediately to a
  reused invocation because they are not preparation revision inputs.
- [ ] The first run after upgrading can adopt the existing compatible sandbox
  without replacing it; subsequent runs address its exact name without a full
  Microsandbox list or N+1 inspection sequence.
- [ ] Default steady-state reuse performs no template COPY content reads.
- [ ] When identity calculation is required, unchanged COPY metadata reuses
  cached content digests; changed metadata rehashes only affected artifacts;
  missing, malformed, or interrupted cache state safely rehashes.
- [ ] Completed-preparation facts are reused only for the exact sandbox
  creation label and preparation revision. One current status observation
  remains authoritative; no persisted record claims that the mutable guest
  agent or Docker service is currently healthy.
- [ ] External remove/recreate under the same sandbox name cannot reuse a stale
  preparation marker. Legacy instances without a creation label can be adopted
  for exact selection but retain live preparation checks until labeled
  refresh/recreation.
- [ ] Each distinct runtime capability, sandbox inspection, session inventory,
  Docker readiness, agent readiness, and credential-input fact is probed no
  more than once per invocation.
- [ ] An unchanged three-map Git baseline skips guest fetch, host-contained
  pruning, and guest-main pruning; guest, ordinary host-head, or owned-namespace
  changes and all uncertain cases run the current checked atomic fetch and
  pruning path.
- [ ] Failed preparation, refresh, authoritative status observation, and
  synchronization never publish a successful cache marker or ref baseline.
- [ ] On the same host and running sandbox, twenty warm
  `sbx -t codex /bin/true` runs have a candidate median no greater than half
  the baseline median measured immediately before the candidate run, with raw
  samples and the matching direct `msb exec` control retained in test output.
- [ ] The same candidate median is no greater than 350 ms, and cached template
  resolution on an unchanged seven-COPY fixture is no greater than 25 percent
  of its immediately measured uncached baseline median.
- [ ] Existing explicit `--name`, `--new`, dry-run, stopped-sandbox recovery,
  credential reconciliation, Docker, masks, isolated Git return, and removal
  behavior remain covered and passing.

## Execution Strategy

### Wave 1 (parallel)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4: stateful selection/refresh contract (+2), cache state (+2) | engineer-complex / high | Add explicit refresh semantics, stable reuse selection, and memoized template content digests. |
| 3 | engineer | 2: stateful synchronization baseline (+2) | engineer-standard / high | Add the three-map ref baseline and unchanged Git fast path. |

### Wave 2 (sequential, after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 4: stateful preparation reuse (+2), cross-lifecycle probe orchestration (+2) | engineer-complex / high | Replace inventory scans with exact lookup and consolidate preparation/runtime probes. |

### Wave 3 (after Groups 1, 2, and 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3: real-runtime timing has no deterministic default (+1), performance acceptance is environment-sensitive (+2) | engineer-standard / high | Document the contract and prove end-to-end latency, fallbacks, and call counts. |

## Execution Groups

### Group 1: Explicit refresh and cheap template identity

**Goal:** Preserve the current sandbox by default while making requested
template refresh and required identity calculation efficient.

**Deliverables:**
1. `--refresh`/`--no-refresh` parsing, help, save support, mutually exclusive
   `refresh`/`no-refresh` global/project configuration, and false default with
   the established precedence.
2. Stable reuse selection using the documented input partition, separated from
   mutable preparation revision, plus a bounded adoption path for an existing
   compatible sandbox.
3. Explicit safe replacement when refresh is requested and the preparation
   revision differs; unchanged refresh requests reuse normally.
4. Versioned, atomic template artifact-digest memoization using recursive cheap
   metadata fingerprints and the existing full hash as fallback.
5. Focused configuration, identity, cache corruption/race, lifecycle, and
   backward-state adoption tests.

**Acceptance Criteria:**
- [ ] Default runs reuse the existing compatible sandbox across preparation
  revision changes to `FROM`, `INIT`, `COPY`, `RUN`, and prepared agent payload
  facts, and perform no copied-file content hashing.
- [ ] Changed template `ENV` and `ENTRYPOINT` values apply to the next reused
  invocation without refresh or replacement.
- [ ] `--refresh` and saved `refresh` select the current preparation revision;
  refresh failure preserves the prior sandbox unless the established removal
  boundary has already reported otherwise.
- [ ] `--no-refresh` overrides project/global `refresh`; project `no-refresh`
  overrides global `refresh`; `--refresh` overrides either negative directive;
  save replaces the opposite project directive without duplication.
- [ ] Explicit `--new --refresh` fails before provider work; configured refresh
  does not alter `--new`; `--name` retains compatibility/force rules; dry-run
  renders the effective choice without provider or cache writes.
- [ ] New sandboxes always prepare from current template inputs regardless of
  the refresh setting.
- [ ] Metadata equality reuses an exact prior content digest; any metadata
  difference, invalid entry, unsupported node, or read race uses the existing
  validation/full-hash behavior and cannot publish partial state.
- [ ] Existing users incur at most one bounded adoption discovery and do not
  receive an implicit replacement during rollout.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_environment_templates.py \
  tests/unit/test_microsandbox_backend.py \
  tests/test_cli.py tests/test_cli_contract.py tests/test_dry_run.py -q
```

**depends-on:** none

---

### Group 2: Direct reuse and preparation fact consolidation

**Goal:** Make a steady-state invocation perform only the authoritative dynamic
observations needed to execute in its already-prepared target.

**Deliverables:**
1. Exact-name provider lookup after stable selection, with all-sandbox listing
   restricted to discovery/listing/adoption operations that actually need it.
2. A creation-unique label on every new managed sandbox and an atomic
   completed-preparation record published only after complete preparation and
   invalidated by identity, creation-label, or preparation-revision mismatch.
3. One invocation-local fact context shared across selection, preparation,
   readiness, execution, synchronization, and finalization.
4. Elimination of duplicate Microsandbox version/capability, inspection,
   session, Docker, agent, secret-input, and equivalent provider probes. Agent
   and Docker health probes run after create/refresh, not before every reused
   arbitrary workload; same-generation guest mutation produces the workload's
   ordinary failure and LibreSBX never retries that workload.
5. Deterministic tests asserting steady-state call counts and every cache
   invalidation/fallback boundary.

**Acceptance Criteria:**
- [ ] Known-target reuse issues no full inventory list and no N+1 inspections.
- [ ] One invocation never repeats the same version, capability, inspection,
  session, Docker, agent, or credential-input observation.
- [ ] A valid completed-preparation record skips repeated setup probes; status
  is observed once, and the record makes no assertion about current guest
  agent or Docker health.
- [ ] Remove/create under the same exact name produces a different creation
  label and cannot consume the previous instance's preparation marker.
- [ ] A legacy sandbox without a creation label is adopted for direct lookup
  only; it receives no persisted preparation shortcut until explicit refresh
  or recreation creates a labeled instance.
- [ ] Stop/start, external provider removal, generation replacement, changed
  credentials, changed stable Docker/mask inputs, and preparation failure take
  the authoritative path and do not trust stale facts.
- [ ] Same-generation removal or corruption of the agent or Docker service is
  not hidden or retried: the selected workload receives the ordinary command
  failure. An unchanged-revision `--refresh` does not repair it; `--new` or
  explicit sandbox removal provides the documented recovery.
- [ ] `ls`, selector ambiguity, explicit bulk lifecycle commands, and first-use
  adoption retain complete discovery behavior.
- [ ] Pending-start state prevents interrupted session creation by this version
  from being mistaken for an empty sandbox. Pre-marker orphan recovery and
  upgrade migration are not implemented; uncertain development sandboxes are
  refreshed or recreated.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py \
  tests/test_real_microsandbox_host_agents.py -q
```

**depends-on:** Group 1

---

### Group 3: Unchanged Git synchronization fast path

**Goal:** Avoid Git transport and graph cleanup when all relevant ref maps still
match the last successfully synchronized state.

**Deliverables:**
1. A current-schema `sync-state.json` document containing canonical guest-head,
   ordinary host-head, and final owned-host-namespace digests.
2. One bounded guest ref digest probe and a bounded host read covering both
   ordinary host heads and the owned namespace under the generation lock.
3. Fast-path return when all three maps match, with no fetch or pruning
   commands.
4. Existing checked atomic fetch, object validation, host-contained pruning,
   guest-main pruning, and atomic baseline publication on every fallback.
5. Unit and transport-contract coverage for matches, either-side changes,
   malformed state, failures, races, non-commit refs, and removal synchronization.

**Acceptance Criteria:**
- [ ] A successful unchanged run performs no `git fetch`, host-contained graph
  query, guest-main graph query, or ref deletion.
- [ ] Guest branch creation/move/deletion, ordinary host-head movement, or host
  owned-namespace modification forces full synchronization and repairs/prunes
  the owned namespace.
- [ ] Baselines are generation-local, private, size-bounded, schema-validated,
  atomically replaced, and published only after all fetch/prune work succeeds.
- [ ] Existing synchronization locks, resource bounds, error categories,
  reporting, and final-removal safety remain unchanged.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/test_cli_contract.py -q
```

**depends-on:** none

---

### Group 4: User contract and measured end-to-end proof

**Goal:** Document explicit refresh and prove that the complete shipped reuse
path is materially faster without hiding fallback work.

**Deliverables:**
1. README, manual, and CLI help for default stable reuse, `--refresh`,
   `--no-refresh`, saved configuration precedence/clearing, cache fallback
   behavior, and diagnostic ownership.
2. A stdlib-only opt-in paired benchmark that builds immutable baseline and
   candidate executables from recorded commits, primes each path separately,
   and records raw baseline, candidate, and direct Microsandbox samples against
   one verified sandbox identity under temporary unique home and XDG roots.
3. Real CLI checks for default reuse after template mutation, explicit refresh,
   stopped reuse, changed Git refs, changed preparation inputs, and cache loss.
4. Aggregate unit/contract gates plus an installed-artifact performance report.

**Acceptance Criteria:**
- [ ] Documentation says ordinary commands do not refresh implicitly and names
  the opt-in exactly `--refresh`; it explains `--no-refresh`, project/global
  clearing, `--save`, `--new`, `--name`, and dry-run interactions.
- [ ] The benchmark records the baseline/candidate executable paths and commit
  IDs, uses one explicit priming/adoption run before each twenty-sample series,
  verifies the same target sandbox before and after each series, reports the
  first run separately, retains raw command durations and direct Microsandbox
  control samples, and uses the arithmetic mean of the two middle ordered
  samples for an even-sized median.
- [ ] The fixture creates and verifies uncontaminated temporary `HOME`,
  `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `XDG_DATA_HOME`, and `XDG_STATE_HOME`.
  Baseline and candidate share only the intended state needed to address the
  same sandbox; uncached and cached template series use separate explicit cache
  roots and assert their expected contents afterward.
- [ ] The candidate median is at most 50 percent of the immediately measured
  baseline median and no greater than 350 ms; cached template resolution is at
  most 25 percent of its paired uncached baseline median.
- [ ] Real default reuse preserves the same sandbox across a changed template
  input; real explicit refresh prepares current input after the safe lifecycle
  boundary.
- [ ] Real unchanged Git synchronization skips fetch/pruning, while a changed
  guest ref, ordinary host head, or owned host ref forces and completes normal
  synchronization.
- [ ] Full repository tests pass and the worktree remains clean after opt-in
  real-test cleanup.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q

# Once this gate is set, these exact nodes fail rather than skip when a
# prerequisite or behavior is absent.
LIBRESBX_REAL_REUSE=1 \
LIBRESBX_TEST_MSB="$(realpath "$(command -v msb)")" \
LIBRESBX_TEST_MSB_HOME="$(realpath "${MSB_HOME:?set MSB_HOME}")" \
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_real_microsandbox_reuse_performance.py::test_existing_sandbox_adoption_then_direct_reuse \
  tests/test_real_microsandbox_reuse_performance.py::test_same_generation_agent_corruption_fails_without_retry \
  tests/test_real_microsandbox_reuse_performance.py::test_same_generation_docker_corruption_fails_without_retry \
  tests/test_real_microsandbox_reuse_performance.py::test_three_map_git_baseline_invalidates \
  tests/test_real_microsandbox_reuse_performance.py::test_refresh_cache_loss_and_failure_fallbacks \
  tests/test_real_microsandbox_reuse_performance.py::test_reused_sandbox_performance
```

**depends-on:** Group 1, Group 2, Group 3

---

## QA Criteria

_What must be verified on main after merge._

- [ ] With no refresh setting, edit a template COPY source and verify that the
  next `/bin/true` uses the same sandbox ID without reading copied contents.
- [ ] Enable `--refresh`, repeat the edit, and verify that safe synchronization
  precedes replacement and the new sandbox contains the changed input.
- [ ] Exercise every CLI/project/global `refresh` and `no-refresh` precedence
  pair, project save/clearing, explicit `--new --refresh` rejection, exact-name
  compatibility, and mutation-free dry-run rendering.
- [ ] Run unchanged `/bin/true` twenty times and verify no inventory listing,
  duplicate preparation/runtime probes, Git fetch, or pruning appears in the
  trace.
- [ ] Change guest refs, ordinary host heads, host owned refs, credentials, and
  sandbox generation independently and verify each relevant slow path repairs
  or reprobes state.
- [ ] Compare installed baseline, candidate, and direct Microsandbox medians on
  the same running sandbox and retain raw samples with the verification record.
- [ ] Run the full repository suite and all changed real Microsandbox commands,
  including relevant failure paths.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Stable selection could adopt the wrong sandbox when several match a project. | High | Require exact compatible identity and instance facts; preserve existing ambiguity errors instead of guessing, and persist an exact name only after unambiguous selection. |
| Explicit refresh could destroy uncommitted guest-only work. | High | Use the existing guarded lifecycle and final Git synchronization boundary; report/refuse under the same unsafe-removal conditions rather than replay preparation in place. |
| Metadata fingerprints can miss content changes on unusual filesystems. | Medium | Include path, kind, mode, size, device/inode, nanosecond mtime and ctime where available; treat unsupported or unstable metadata as a cache miss. The trusted host boundary makes this memoization, not adversarial validation. |
| A completed-preparation record is mistaken for current guest health after external mutation. | High | Bind the record to exact sandbox identity and creation label, retain one dynamic status observation, make no live-health claim, and report the selected workload's ordinary failure without retry. |
| A preparation marker survives remove/create under the same deterministic identity. | High | Require a creation-unique label on every new managed sandbox and deny preparation shortcuts to unlabeled legacy instances. |
| Probe consolidation accidentally reuses a fact across a lifecycle mutation. | High | Scope facts to one invocation and explicitly invalidate affected entries after start, stop, create, remove, secret modification, or refresh. |
| Git baseline digests hide changed or damaged refs. | High | Require freshly observed guest heads, ordinary host heads, and owned host namespace under the existing lock; any uncertainty runs the complete current fetch/validation/pruning path. |
| Performance threshold varies with host load. | Medium | Measure baseline and candidate consecutively on the same host and sandbox with raw samples and a direct Microsandbox control; use the relative median gate. |

---

## Review Results

### Plan Review, 2026-08-05T05:09:13Z

- **Context:** Plan review before execution
- **Target SHA-256:** `62ff9ac6107dda33d529295c8654ef599907980a664afb11ef93b6d3123fb197`
- **Base commit:** `2b984b19a3e68638e2d41ec1296ccbf26e06b55d`
- **Branch:** `wish/fast-sandbox-reuse`
- **Reviewer:** `/root/review_fast_reuse_plan`
- **Verdict:** BLOCKED (`overdesigned-plan` with `ambiguous-spec`)
- **HIGH gaps:** per-mechanism evidence was not recorded; the Git pair omitted
  ordinary host heads used by pruning; persisted readiness claimed mutable
  guest health; and the stable/preparation/invocation input partition was
  undefined.
- **MEDIUM gap:** the direct-wish rationale was absent.
- **Validation:** target hash, base, branch, repository guidance, and relevant
  control flow were inspected. Planned implementation tests were correctly not
  run against the planning-only tree.
- **Resolution:** the wish now records measured phase/call evidence, uses a
  three-map Git baseline, persists only historical completed-preparation facts,
  defines the field partition and lifecycle matrix, specifies immutable paired
  benchmark inputs and an absolute target, and explains direct planning.

The amended content requires a fresh independent plan review before approval.

### Plan Rereview, 2026-08-05T05:21:52Z

- **Context:** Plan rereview before execution
- **Target SHA-256:** `c422d3e723fe39b1faeb203f0f8478ae3fd0e49266393165a5c8fa2e17424326`
- **Base commit:** `2b984b19a3e68638e2d41ec1296ccbf26e06b55d`
- **Branch:** `wish/fast-sandbox-reuse`
- **Reviewer:** `/root/rereview_fast_reuse_plan`
- **Verdict:** BLOCKED (`ambiguous-spec`)
- **Resolved prior gaps:** all five gaps from the first review.
- **HIGH gap:** an unchanged-revision `--refresh` both reused normally and was
  described as repairing same-generation guest corruption. The questioner lens
  also found template `ENV` inconsistently classified despite its current
  per-exec behavior.
- **Performance advisory:** SHIP with no HIGH gaps; per-stage evidence and the
  immutable paired benchmark protocol are adequate.
- **Resolution:** `--refresh` now reconciles preparation revision only and does
  not repair an unchanged revision. Same-generation corruption fails normally
  and is recovered with `--new` or explicit removal. Template `ENV`, like
  `ENTRYPOINT`, is invocation-local and applies on the next reuse.

The twice-amended content requires a fresh independent plan review before
approval.

### Plan Review and Advisory Lenses, 2026-08-05T05:26:26Z

- **Context:** Third plan review before execution
- **Target SHA-256:** `e5cf15fbd3f0b8585c755a66e84c9f90c4179fc14e026ed8f71db61fa776c948`
- **Base commit:** `2b984b19a3e68638e2d41ec1296ccbf26e06b55d`
- **Branch:** `wish/fast-sandbox-reuse`
- **Reviewer:** `/root/final_plan_review_fast_reuse`
- **Formal verdict:** SHIP with no severity-tagged gaps.
- **Architecture advisory:** FIX-FIRST because deterministic identity is not a
  creation generation for non-isolated sandboxes; stale preparation state could
  survive external remove/create under the same name.
- **QA advisory:** FIX-FIRST because the opt-in command did not name all
  required real nodes or their actual environment gates, and the benchmark did
  not isolate `XDG_CACHE_HOME`.
- **Resolution:** every new managed sandbox now has a creation-unique label;
  legacy adoption permits direct selection but no preparation shortcut. Group
  4 names exact non-skipping real nodes and requires unique home/all-XDG roots,
  separate uncached/cached roots, and contamination assertions.

The advisory-amended content requires a fresh independent plan review before
approval.

### CLI/DX Advisory, 2026-08-05

- **Target SHA-256:** `b86d9274eb979b84e1851c6878aff221db92c5e65894dfbcba07a64bcd804f64`
- **Reviewer:** `/root/dx_fast_reuse_plan`
- **Verdict:** FIX-FIRST advisory.
- **HIGH gap:** positive-only `--refresh`/`refresh` made the stated precedence
  impossible to reverse at a narrower layer and left no clearing behavior for
  saved configuration.
- **Resolution:** `--no-refresh` and `no-refresh` now provide the negative
  override; mutual exclusion, save replacement, every precedence pair, and
  exact `--new`, `--name`, and dry-run interactions are specified and tested.

The CLI-amended content requires a fresh independent plan review before
approval.

### Final Plan Review, 2026-08-05T05:38:48Z

- **Context:** Plan review before execution
- **Target SHA-256:** `7e432097cfe4ad992c59740d208a4eed3696006688aa4c0312385f080b3dac5d`
- **Base commit:** `2b984b19a3e68638e2d41ec1296ccbf26e06b55d`
- **Branch:** `wish/fast-sandbox-reuse`
- **Reviewer:** `/root/ultimate_review_fast_reuse`
- **Verdict:** SHIP
- **Severity-tagged gaps:** None.
- **Advisory lenses:** performance, architecture, QA, CLI/DX, and questioner
  concerns were resolved; the final architecture, QA, and CLI/DX rechecks all
  returned SHIP.
- **Evidence:** scope, field/lifecycle partition, state ownership, every group
  criterion/dependency/validation command, measured mechanism, immutable
  benchmark protocol, three-map Git baseline, creation label, and tri-state
  refresh precedence were inspected against current control flow.
- **Validation boundary:** implementation tests were not run against the
  planning-only base. They remain required by each execution group.

The plan is approved for execution.

### Post-Rebase Plan Review, 2026-08-05T05:42:55Z

- **Context:** Affected-surface review after rebasing onto advanced local main
- **Target SHA-256:** `8d6567af37cba6a4e8955c13ba8712def800b95b6e6e4537fbf596f16da2c35a`
- **Topic before evidence append:** `d273c348b6640646363b601e969e5c58861d46a6`
- **Rebased parent:** `a147951eda4612873bec2d6d686f19ad1e4510e6`
- **Reviewer:** `/root/post_rebase_review_fast_reuse`
- **Verdict:** SHIP
- **Severity-tagged gaps:** None.
- **Evidence:** advanced main removed Docker daemon probing only from explicit
  `sbx ls`; ordinary managed-run raw discovery, Docker readiness, agent probe,
  and Git synchronization paths remain applicable. Scope, measurements,
  criteria, and validation commands require no amendment.

The approved plan remains ready for execution.

### Group 3 Execution Review, 2026-08-05T06:24:36Z

- **Target:** `93b0b8d1c23b7603529137c052d33cfd4c7b757d`
- **Reviewer:** `/root/review_fast_reuse_group3`
- **Verdict:** **FIX-FIRST**
- **HIGH gap:** the fallback path can prune against a later host-head map but
  publish the digest captured before synchronization. An `H0 -> H1 -> H0`
  race can therefore make the next three-map probe match while preserving an
  incorrectly pruned owned ref.
- **Required correction:** publish a host-head digest corresponding to the map
  actually used for pruning, or withhold publication when that relationship
  cannot be established. Add deterministic race coverage without increasing
  the unchanged fast path probe count.
- **Evidence:** diff check passed; 320 transport and CLI tests passed; 149
  relevant unit tests passed with three unchanged Python 3.14 process-reaping
  nodes deselected; 11 focused baseline and fallback tests passed. The three
  excluded test and helper blocks are byte-identical between base and target.
- **Fix budget:** loop 1 of 3, using the repository override.

### Group 3 Execution Rereview, 2026-08-05T06:41:08Z

- **Target:** `0827fbdff8b85076f0c8d0b53e00b92fdd47f0e9`
- **Reviewer:** `/root/review_fast_reuse_group3`
- **Verdict:** **FIX-FIRST**
- **Resolved:** fallback publication now records the host-head map actually
  used for pruning, and deterministic `H0 -> H1 -> H0` coverage proves repair
  on the next synchronization without adding an unchanged-path command.
- **HIGH gap:** host-contained pruning now reads ref names through strict UTF-8
  text decoding, so a valid non-UTF-8 host branch name fails synchronization.
  Use the bounded byte-safe command path and add transport coverage.
- **HIGH gap:** the existing real-Git inbound retry fixture sends the new guest
  digest probe to upload-pack, causing an extra fallback fetch. Route probe and
  transport arguments separately and assert first-fetch/second-probe behavior.
- **Evidence:** the required suite had 470 passes plus the three unchanged
  Python 3.14 process-reaping failures. The aggregate gate exposed the retry
  fixture regression; its seven other failures were outside the Group 3 diff.
- **Fix budget:** loop 2 of 3, using the repository override.

### Group 3 Execution Rereview, 2026-08-05T06:50:54Z

- **Target:** `8339dbe3a7bf2c1764e15af405a85f764d5b6bad`
- **Reviewer:** `/root/review_fast_reuse_group3`
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** none.
- **Resolved:** host inventory collection is byte-safe and retains bounded
  execution and error classification; a valid non-UTF-8 host ref completes
  synchronization and unchanged reuse. The inbound retry fixture now routes
  the guest digest probe separately and proves first-fetch/second-probe
  behavior. The prior ABA correction remains intact.
- **Validation:** 957 affected tests passed with only the three unchanged
  Python 3.14 process-reaping nodes deselected; the non-UTF-8, ABA, and retry
  nodes passed explicitly. Aggregate validation had 2,138 passes, 23 skips,
  three deselections, and seven failures classified outside the Group 3 diff.
- **Fix budget:** resolved after loop 2 of 3.

### Group 1 Execution Review, 2026-08-05T07:00:41Z

- **Target:** `c2fcb651a541b1ec6faf13d45d862b8774d3230a`
- **Reviewer:** `/root/review_fast_reuse_group1`
- **Verdict:** **FIX-FIRST**
- **HIGH gap:** selected preparation revision is never populated, so an
  unchanged `--refresh` always replaces the sandbox. Populate authoritative
  Group 1 revision evidence and test unchanged plus invocation-only changes.
- **HIGH gap:** existing reuse suppresses agent and Docker readiness behavior
  before Group 2's creation label and completed-preparation evidence exist.
  Restore the current probes and defer that atomic behavior change to Group 2.
- **HIGH gap:** forced named refresh rebuilds the plan with the selected stored
  workspace policy but constructs hooks from the caller's earlier policy. Use
  the selected policy consistently and cover both forced mode directions.
- **HIGH gap:** legacy adoption still performs full discovery every invocation
  because no bounded selection record is persisted. Implement the approved
  one-time adoption state without pulling in Group 2 preparation facts.
- **Evidence:** 1,039 focused tests, compileall, diff check, and architecture
  ownership gate passed. Seven-COPY cached resolution measured 0.446 ms versus
  40.124 ms uncached. The deferred manual grammar failure belongs to Group 4.
- **Fix budget:** loop 1 of 3, using the repository override.

### Group 1 Execution Rereview, 2026-08-05T07:24:31Z

- **Target:** `582319c041de3437eb514b1acf5770e2072c6e89`
- **Reviewer:** `/root/review_fast_reuse_group1`
- **Verdict:** **FIX-FIRST**
- **Resolved:** ordinary unchanged refresh, invocation-only reuse, current
  agent and shallow auto-Docker probes, selected hook policy, and bounded
  legacy adoption state now satisfy their Group 1 contracts.
- **HIGH gap:** the forced workspace-mode branch restores selected revision,
  Docker, INIT, manifest, and label facts, then replaces the original plan
  instead of that restored plan. Preserve all selected facts while changing
  only workspace policy, and cover both forced mode directions with real
  selection labels.
- **Evidence:** 1,046 focused tests, nine regression nodes, three architecture
  ownership checks, compilation, and diff checks passed. Cache measurement
  remains 0.446 ms cached versus 40.124 ms uncached.
- **Fix budget:** loop 2 of 3, using the repository override.

### Group 1 Execution Rereview, 2026-08-05T07:30:30Z

- **Target:** `75b1767f621f1d103f25aef13e319a70eb642c45`
- **Reviewer:** `/root/review_fast_reuse_group1`
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** none.
- **Resolved:** forced workspace-mode changes now compose onto the fully
  restored selected plan, preserving revision, Docker, INIT, manifest, label,
  hook, and session facts. Real selection-state tests cover both mode
  directions, unchanged reuse, and guarded changed-preparation replacement.
- **Validation:** 1,048 focused tests, four forced-mode regressions, three
  architecture ownership checks, compilation, and diff checks passed.
- **Fix budget:** resolved after loop 2 of 3.

### Group 1 Quality Reviews, 2026-08-05

- **Target:** `75b1767f621f1d103f25aef13e319a70eb642c45`
- **Reviewers:** `/root/perf_fast_reuse_group3` and
  `/root/arch_fast_reuse_group3`
- **Verdicts:** performance **SHIP**; architecture and quality **SHIP**.
- **Severity-tagged gaps:** no CRITICAL, HIGH, or MEDIUM gaps. One LOW
  architecture note records that future plan fields must be classified across
  stable, forced, preparation, and invocation identities.
- **Performance evidence:** default reuse performs no COPY content reads,
  adopted selection becomes exact-name lookup, and state fallbacks are bounded.
  The engineer's seven-COPY cache ratio was 1.11 percent; independent read-only
  samples confirmed metadata-hit work remains materially below full hashing.
- **Architecture evidence:** state records are narrow versioned optimization
  hints with bounded private atomic storage; guarded replacement, module
  ownership, trust boundaries, and current readiness behavior remain intact.
  No Group 2 completed-preparation state or broader subsystem was introduced.

### Group 1 Integration Validation, 2026-08-05

- **Integrated commit:** `5e4c8da9261cfd8d53c81c7eb70b3270a74ca9e5`
- **Candidate:** `75b1767f621f1d103f25aef13e319a70eb642c45`
- **Result:** all 1,048 Group 1 tests passed on the integration tree. The
  widened cross-group Git, CLI, and backend gate passed 969 tests with only the
  three previously classified Python 3.14 process-reaping nodes deselected.
  Compileall and aggregate diff checks passed.
- **Scope rationale:** Groups 1 and 3 both touched the Microsandbox backend
  contract surface, so validation repeated both group gates after the automatic
  merge rather than relying only on their isolated branch results.

### Group 2 Execution Review, 2026-08-05T08:23:24Z

- **Target:** `975910fe9d0575f595fc4549c1a2d1e3a79a8638`
- **Reviewer:** `/root/review_fast_reuse_group2`
- **Verdict:** **FIX-FIRST**
- **HIGH gap:** detachable-session reconciliation can autostop a sandbox after
  selection cached `Running`, but does not invalidate that inspection. Session
  preparation then skips restart and sends the workload to the stopped target.
- **Required correction:** invalidate invocation facts immediately after a
  successful final-session autostop. Add deterministic cached-running,
  autostop, fresh-inspect, start, single-exec coverage, including local session
  tests and the aggregate gate.
- **Other evidence:** generation labels, narrow private atomic preparation
  records, warm no-session exact reuse, credential sharing, and no-retry
  same-generation failure behavior passed review. The engineer reported 807
  required-gate, 127 auth, 138 CLI/architecture, 10 deterministic, and 2,181
  aggregate passes.
- **Fix budget:** loop 1 of 3, using the repository override.

### Group 2 Execution Rereview, 2026-08-05T08:39:08Z

- **Target:** `efbc171acae376cc18a5233ff13f1112b67bf60c`
- **Reviewer:** `/root/review_fast_reuse_group2`
- **Verdict:** **FIX-FIRST**
- **Resolved:** successful final-session autostop invalidates cached inspection;
  failed stop preserves facts and errors; production-provider regression proves
  stop, fresh inspect, restart, and one workload execution.
- **HIGH gap:** empty production local-session reconciliation performs two
  guest inventories before and two after the workload. Skip inventory when
  trusted host context proves no detachable session exists, share one
  observation per unchanged boundary, and invalidate it after relevant
  mutations.
- **Required coverage:** production-shaped empty warm reuse must be exactly
  version, inspect, workload exec; terminal, live, and uncertain contexts must
  still trigger required reconciliation and race revalidation.
- **Evidence:** 130 local-session tests and 806 Group 2 tests passed with two
  opt-in skips. Two transient non-disk failures passed on clean baseline and
  candidate reruns; disk exhaustion explained the remaining aggregate cascade.
- **Fix budget:** loop 2 of 3, using the repository override.

### Group 2 Execution Rereview, 2026-08-05T08:52:48Z

- **Target:** `acbdb593c3db0325d5388216df8927323ce0a530`
- **Reviewer:** `/root/review_fast_reuse_group2`
- **Verdict:** **FIX-FIRST**
- **Resolved:** empty pristine local-session context now avoids guest inventory;
  trusted live, uncertain, terminal, and workload-created contexts retain the
  required observation and mutation-boundary behavior. Autostop status
  invalidation remains correct.
- **HIGH gap:** guest session creation becomes durable before trusted host
  context publication. Interruption in that interval can leave live guest work
  with an empty host catalog, making the shortcut unsafe for later autostop.
- **Required correction:** establish the smallest durable invariant that makes
  pristine empty host context authoritative, or force inventory when proof is
  absent. Cover provider-start success followed by host publication failure,
  lease release, and subsequent autostop preserving the live session.
- **Evidence:** 43 focused and 938 Group 2/local tests passed with two opt-in
  skips. The contaminated aggregate did not exercise interrupted registration.
- **Fix budget:** loop 3 of 3, using the repository override.

### Group 2 Final Execution Rereview, 2026-08-05T09:22:40Z

- **Target:** `17c996b678dde541f214c969281965e1a3d62088`
- **Reviewer:** `/root/review_fast_reuse_group2`
- **Verdict:** **BLOCKED**
- **Resolved:** tokenized pending intent protects new LocalDtach starts across
  host-context publication interruption, including cleanup, attachment, and
  transition races. Pristine warm reuse remains version, inspect, and exec.
- **HIGH gap:** pre-token sandboxes have no generation-bound rollout marker.
  A legacy live provider session orphaned before host-context publication is
  therefore indistinguishable from proven-empty state, so first post-upgrade
  autostop can skip inventory and stop legitimate live work.
- **Required correction:** make empty-skip eligibility persistent,
  sandbox-generation-bound, and upgrade-aware. Legacy or unknown state must
  inventory authoritatively once before establishing eligibility; verified
  clean generations must retain the three-call warm path.
- **Validation:** 12 focused and 730 affected tests passed. The aggregate had
  2,189 passes, 23 skips, and 16 individually classified environment,
  process-control, packaging, and deferred-documentation failures.
- **Cause:** `model-capacity`. The criteria and environment are sufficient, but
  three corrections did not close the empty-catalog upgrade boundary.
- **New evidence:** the candidate always supplies a catalog-existence callback,
  while missing historical state returns false and enables the shortcut for a
  reachable pre-token orphaned session.
- **Corrective route:** obtain explicit authorization for one higher-effort
  fresh engineering and independent rereview cycle, or revise the wish.
- **Budget:** attempts=3/3; effort_escalations=0/2; appeal=none.

### User Scope Decision, 2026-08-05

- **Decision:** pre-token orphan recovery is an accepted development-only edge
  case and is now explicitly out of scope. LibreSBX is unreleased, so backwards
  compatibility for earlier development builds is not required.
- **Effect:** the final Group 2 blocker is superseded. Candidate `17c996b`
  remains subject to fresh plan review and execution rereview against the
  amended contract; no fourth compatibility fix is authorized or needed.
- **Recovery contract:** users who distrust a legacy sandbox refresh or
  recreate it. Pending-start protection remains required for sessions begun by
  the current implementation.

### Simplified Plan Rereview, 2026-08-05T10:22:09Z

- **Target:** `d7e168019edcd44b007f8734388e93dc66e3967f`
- **Content SHA-256:**
  `ba83f516dc637c46f9c3bf428017f670da59b6f383eb21c8f81d2777ef59dd9d`
- **Reviewer:** `/root/review_fast_reuse_simplified_plan`
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** none.
- **Evidence:** Scope OUT, Decision 11, Simplicity Case, Group 2 acceptance,
  and the user decision consistently exclude pre-marker recovery while keeping
  current-version pending-start protection mandatory and testable. Remaining
  legacy references concern sandbox selection or preparation rather than
  session recovery. The simplification matches the unreleased `0.12.0`
  compatibility policy; structure and diff checks passed.
- **Outcome:** the amended plan is approved to govern fresh Group 2 execution
  rereview. Candidate `17c996b` was not reviewed by this plan reviewer.

### Group 2 Simplified-Contract Execution Rereview, 2026-08-05T10:31:51Z

- **Implementation:** `17c996b678dde541f214c969281965e1a3d62088`
- **Base:** `62ae6f0139e3ff1b26189ecb1913549c6804b2e6`
- **Governing plan:** `5bfa3ded8db24e16819af862ca8cf1a794db371d`
- **Reviewer:** `/root/review_fast_reuse_group2_simplified`
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** none.
- **Evidence:** warm production reuse is version, exact inspect, and workload
  exec; preparation state is generation/revision-bound; lifecycle mutations
  invalidate affected facts; mutable agent and Docker health is not persisted;
  same-generation corruption fails without retry; and current LocalDtach starts
  retain pending intent whenever guest durability may remain. Group 1 and 3
  contracts remain intact. Pre-marker migration is excluded by the approved
  contract and was not treated as a gap.
- **Validation:** 12 focused and 730 affected tests passed; broader syntax,
  diff, and 452-test evidence passed apart from known Python 3.14 behavior. The
  aggregate had 2,189 passes, 23 skips, and 16 individually classified
  environment or deferred failures, none on pending-session behavior.

### Group 2 Quality Reviews, 2026-08-05

- **Target:** `17c996b678dde541f214c969281965e1a3d62088`
- **Governing plan:** `5bfa3ded8db24e16819af862ca8cf1a794db371d`
- **Reviewers:** `/root/perf_fast_reuse_group3` and
  `/root/arch_fast_reuse_group3`
- **Verdicts:** performance **SHIP**; architecture **FIX-FIRST**.
- **Performance gaps:** none. Provider work falls from four calls to two, the
  production sequence is version, inspect, and exec, and both trusted-host
  empty-catalog boundaries add about 0.010 ms total.
- **HIGH architecture gap:** an interruption after sandbox creation but before
  or during template `RUN` can leave a labeled existing sandbox without a
  completion record. A later invocation skips `RUN` yet publishes completion,
  certifying preparation that was never proven.
- **Required correction:** publish completed-preparation state only after the
  current invocation freshly creates and fully prepares the sandbox, or another
  path proves every stage. Existing sandboxes with absent or mismatched state
  retain the authoritative slow path and receive no new completion marker.
- **Required coverage:** interruption after create, following invocation,
  retained slow path, and no false completion publication.
- **Quality fix budget:** loop 1 of 1.

### Group 2 Quality Rereview, 2026-08-05

- **Target:** `703a4c34942e93786d0dd4049071543bc0bd83d9`
- **Reviewer:** `/root/arch_fast_reuse_group3`
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** none.
- **Resolved:** completed-preparation state publishes only after a fresh sandbox
  is created and all preparation stages succeed. Existing sandboxes with absent
  or mismatched evidence retain live readiness checks and receive no marker.
  Interrupted template `RUN` remains uncertified; marker-write failure cannot
  become in-memory success.
- **Validation:** six direct and twenty affected preparation, warm-path, and
  pending-session nodes passed; the affected gate had 814 passes and two opt-in
  skips with two separately reproduced transient nodes deselected. Compile and
  diff checks passed.
- **Quality fix budget:** resolved at loop 1 of 1.

### Group 2 Integration Validation, 2026-08-05

- **Integrated commit:** `d9fd151af7e40e661a5b454b574f0c4a0a27df80`
- **Candidate:** `703a4c34942e93786d0dd4049071543bc0bd83d9`
- **Result:** the widened backend, CLI, local-session, credential, auth-mount,
  and Git-return gate passed 1,224 tests with two opt-in real-host skips and
  five exact Python 3.14 process-lock/reaping deselections. Compileall and
  aggregate diff checks passed.
- **Environment evidence:** the unmodified Group 2 command passed 815 tests,
  skipped two opt-in real-host nodes, and reproduced only the known active-lease
  `/proc/locks` failure. A transient local-session cleanup race passed all three
  parameterizations on immediate rerun and the complete widened recheck.
- **Scope rationale:** Group 2 changed backend, CLI, credential, Git state, and
  local/session orchestration boundaries, so integration validation covered all
  twelve changed source and test surfaces rather than only the nominal group
  command.

### Group 3 Performance Review, 2026-08-05

- **Target:** `8339dbe3a7bf2c1764e15af405a85f764d5b6bad`
- **Reviewer:** `/root/perf_fast_reuse_group3`
- **Advisory verdict:** **FIX-FIRST**
- **MEDIUM gap:** a failed preliminary host probe suppresses baseline
  publication even after the authoritative fetch and both pruning passes
  succeed, so the next unchanged invocation repeats the full path. Publish the
  baseline solely from the successful authoritative result.
- **LOW gap:** the host comparison runs when no valid baseline exists or the
  guest probe already failed or mismatched. Only run it while a fast-path match
  remains possible.
- **Measured evidence:** the complete match performs one bounded guest probe
  and one combined host probe. A 21-run read-only host probe had a 1.985 ms warm
  median; 10,000 baseline parse and two-digest iterations had a 12.555 us
  median. Live guest and installed CLI timing remains in Group 4.
- **Fix budget:** loop 3 of 3, using the repository override.

### Group 3 Performance Rereview, 2026-08-05

- **Target:** `7a80f87819a9628b2fceff5f1c2ec56afe9c1897`
- **Reviewer:** `/root/perf_fast_reuse_group3`
- **Advisory verdict:** **SHIP**
- **Severity-tagged gaps:** none.
- **Resolved:** authoritative fallback always publishes its returned three-map
  baseline. Missing or invalid baselines and failed or mismatched guest probes
  skip impossible host comparisons, while a possible complete match remains
  exactly one guest probe followed by one host probe.
- **Measured evidence:** the read-only host probe warm median was 1.964 ms,
  compared with 1.985 ms before the fix; baseline parsing plus two digests had
  a 12.464 us median. The affected 957-test gate and eight focused fallback,
  byte-safe, ABA, and retry nodes passed apart from the three unchanged Python
  3.14 process-reaping failures already classified outside this diff.
- **Fix budget:** resolved at loop 3 of 3.

### Group 3 Integration Validation, 2026-08-05

- **Integrated commit:** `752ab4f94f08d2886b2bfb551692f330b0299d90`
- **Candidate:** `7a80f87819a9628b2fceff5f1c2ec56afe9c1897`
- **Result:** the widened affected gate passed with 957 tests and three exact
  deselections. Python compilation and aggregate diff checks passed.
- **Environment gap:** the unmodified required command passed 471 tests and
  failed only the three byte-identical Python 3.14 process-group tests whose
  killed descendants remain visible in `/proc`. Independent review verified
  those helpers and tests are outside the Group 3 implementation diff.
- **Scope rationale:** integration reached the Git synchronization core and
  its Microsandbox retry fixture, so validation included unit, transport, CLI,
  and backend contract coverage rather than only the nominal Group 3 list.

### Group 4 Execution and Quality Reviews, 2026-08-05

- **Candidate:** `2e807958bbc6eaf3a10245a5bddec742a408fde2`
- **Reviewers:** `/root/review_fast_reuse_group4`,
  `/root/review_fast_reuse_group4_perf`, and
  `/root/review_fast_reuse_group4_dx`
- **Implementation verdict:** **SHIP** with no severity-tagged code,
  performance-methodology, or DX gaps.
- **Evidence contract:** every candidate timing sample requires the exact
  production provider and host-Git sequence, rejects unclassified lifecycle,
  readiness, synchronization, and pruning work, and retains raw durations and
  combined event traces in mandatory JSON. The benchmark uses a labeled,
  completed-preparation generation, immutable recorded baseline and candidate
  artifacts, twenty samples per series, exact cache contents, and the approved
  even-sized median.
- **User contract:** README, manual, top-level help, and both run-help routes
  agree that preparation is stable by default and refresh is explicit. The
  earlier-development session edge is one short compatibility note and has no
  migration path, per the user scope decision.
- **Fix loops:** three of three used. The first corrected help, manual, scope,
  lifecycle evidence, and benchmark methodology. The second made candidate
  traces exhaustive. The third reduced only README wording to satisfy the
  packaged-entrypoint bound; independent DX rereview returned **SHIP**.

### Group 4 Integration Validation and External Block, 2026-08-05

- **Integrated commits:** `1b08295` and `d12bd07`
- **Candidates:** `2e807958bbc6eaf3a10245a5bddec742a408fde2`
  and `40278c6512c094d254fd2ec57c037b042c8bc613`
- **Actionable aggregate:** 2,198 tests passed, 29 opt-in tests skipped, and
  twelve exact known environment or Python 3.14 failures were deselected. The
  unmodified aggregate produced the same twelve failures plus the README size
  failure; the README fix passed its packaging assertion and the documentation
  suite, and the actionable aggregate then passed cleanly.
- **Real gate behavior:** with `LIBRESBX_REAL_REUSE=1`, all six required nodes
  error rather than skip because `LIBRESBX_TEST_MSB` is absent.
- **External blocker:** `msb`, `MSB_HOME`, and the mandated local source checkout
  `/home/z/src/microsandbox` are unavailable. The six real lifecycle nodes,
  twenty-sample installed-artifact medians, and latency thresholds therefore
  remain unexecuted. No package-manager or downloaded Microsandbox substitute
  was installed.
- **Disposition:** implementation and evidence-harness quality are approved,
  but Group 4 remains blocked on real-backend evidence and is not marked done.

---

## Files to Create/Modify

```text
.genie/wishes/fast-sandbox-reuse/WISH.md
src/libresbx/cli.py
src/libresbx/config.py
src/libresbx/environment_templates.py
src/libresbx/git_return.py
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
README.md
sbx.1
tests/unit/test_environment_templates.py
tests/unit/test_git_return.py
tests/unit/test_microsandbox_backend.py
tests/contract/test_git_return_transport.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_dry_run.py
tests/test_real_microsandbox_git_return.py
tests/test_real_microsandbox_host_agents.py
tests/test_real_microsandbox_reuse_performance.py
```

---
