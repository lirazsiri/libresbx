# Wish: Extensible synchronization integrations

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

Replace the Git-specific `sbx git-sync` surface with one `sbx sync` lifecycle
whose built-in Git step remains the default and whose optional host-executable
integrations are configured through LibreSBX's trusted global/project config.
Configured integrations run after Git under explicit sync and every existing
automatic synchronization boundary, without loading executable hooks from the
workspace or teaching LibreSBX any tool-specific merge format.

## Scope

### IN

- Add a deep synchronization coordinator shared by explicit sync, managed
  run/exec completion, and pre-stop/pre-remove durability boundaries.
- Preserve the current lossless committed-Git exchange as the built-in first
  synchronization step for isolated Git sandboxes.
- Rename `git-sync` to `sync` across parsing, help, diagnostics, docs,
  packaging assertions, and real tests.
- Reserve the removed `git-sync` spelling so it fails locally with migration
  guidance instead of running as a guest workload.
- Extend the existing XDG-backed global/project `ConfigStore` with ordered,
  provenance-carrying `sync-hook` and `no-sync-hook` directives.
- Recover immutable managed target identity, canonical effective
  `MSB_HOME`, active writable exposures, and project configuration authority
  from trusted host/provider state.
- Invoke configured host integrations through fixed argv, no shell, a
  synthetic environment, protocol-v1 JSON stdin, and bounded process/output
  supervision.
- Preserve multi-target ordering, per-sandbox locking, one runtime
  start/restore envelope, truthful partial outcomes, and existing
  workload/lifecycle failure precedence.
- Publish `docs/sync-adapters.md` and the independently executable
  `tests/fixtures/sync_adapters/reconcile.py` adapter demonstrating safe
  reconciliation, concurrency, and idempotency from outside the checkout.

### OUT

- A built-in Genie adapter or any LibreSBX-owned Genie/SQLite merge logic.
- Workspace, guest, or Git-object hook discovery.
- Python entry points, a plugin registry, package installation, a marketplace,
  a daemon, background synchronization, or a workflow/event engine.
- A generic file synchronization or merge language.
- Per-hook lifecycle filters, retries, parallel execution, capability
  negotiation, or structured hook output beyond protocol v1.
- Live shared writable tool state or automatic edits to integration-owned
  lifecycle documents.
- A `git-sync` compatibility alias or a version bump outside release work.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | One public `sbx sync [SELECTOR]` command replaces `git-sync`. | LibreSBX is pre-1.0; one synchronization surface avoids permanent aliases and special commands. |
| 2 | Git remains an internal lossless step and runs first where applicable. | Current Git behavior is universal and later integrations may depend on current committed documents. |
| 3 | Integrations are absolute host executables configured only through existing XDG global/project config. | This supports niche tools without an in-process ABI while preventing guest workspace code from becoming host execution authority. |
| 4 | Config documents and executable resolution chains are rejected if they overlap the project or an active guest-writable host exposure. | Explicit guest write access must not silently become host code execution. |
| 5 | Hooks use fixed argv, protocol-v1 JSON stdin, a synthetic environment/CWD, and bounded diagnostics/process supervision. | This avoids shell and ambient-environment injection while providing a small independently testable contract. |
| 6 | Configured hooks participate automatically at every existing Git sync boundary. | Configuration is explicit opt-in and removes the need for periodic manual reconciliation. |
| 7 | One per-target runtime envelope spans preparation, Git, hooks, and one restoration attempt. | A stopped sandbox must remain available to all steps and still produce one truthful restoration result. |
| 8 | The aggregate nests the current lossless Git direction/cleanup outcome and coordinator-owned preparation/restoration/hook outcomes. | The general coordinator must not flatten existing partial Git facts or reconstruct success from output. |
| 9 | Adapters own guest-data validation, transactions, conflicts, cross-target concurrency, and idempotency. | Tool-specific semantic reconciliation stays outside LibreSBX rather than becoming a generic merge subsystem. |

## Simplicity Case

- **Simplest complete design:** Generalize the existing sync orchestration into
  one coordinator, keep Git as the built-in first step, and append a configured
  ordered list of host executables receiving one bounded protocol object.
- **Added machinery:** Named config override/suppression is required by the
  existing global/project hierarchy; managed target and aggregate outcome
  values are required to reuse one coordinator across Git/non-Git and
  single/multi-target lifecycle paths; process/path bounds are required because
  trusted host code consumes guest-derived state.
- **Deferred until measured:** Plugin discovery, installation, richer output,
  retries, phase filters, parallelism, capabilities, and background work
  require at least two real integrations that protocol v1 cannot support.
- **Complexity removed:** No alias, shell hook, workspace discovery, in-process
  plugin ABI, registry, merge DSL, daemon, shared writable state, or
  tool-specific reconciliation in LibreSBX.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] `sbx sync [SELECTOR]` preserves current isolated-Git exchange, selector
  behavior, generation locking, directional/cleanup facts, and bounded
  reporting.
- [ ] `git-sync`, `git-sync --help`, and `help git-sync` fail locally before
  provider or workload activity with: what changed, the replacement command,
  and the next action; `sync --help` and `help sync` both resolve to the new
  command's help.
- [ ] With no configured hook, no external integration subprocess runs;
  provider inspection needed by the coordinator is allowed.
- [ ] Global/project `sync-hook NAME ABSOLUTE_PATH` and project-only
  `no-sync-hook NAME` implement the design's exact grammar, deterministic
  replacement/suppression order, and path/line provenance.
- [ ] Syncing from outside the project selects config from the target's
  validated canonical host project identity, never invocation CWD or guest
  labels that fail validation.
- [ ] Config documents, executable paths, and relevant resolution components
  overlapping the project or active guest-writable host paths fail before hook
  authority or invocation.
- [ ] Fresh provider inspection, rather than launch-time or current config,
  reconstructs effective writable `Bind` sources after process restart or
  configuration change; absent, duplicate, relative, syntactically invalid,
  unclassifiable, or incomplete active mount records fail target recovery
  before Git or hooks.
- [ ] Accepted native executables begin with the exact four ELF bytes
  `0x7f 45 4c 46`; an accepted script begins with exactly
  `b"#!"+INTERPRETER+b"\n"`, where `INTERPRETER` is 1–125 bytes, absolute,
  argument-free, and contains no control or whitespace byte (127 bytes before
  the required LF, 128 including it). The direct non-`env` interpreter's
  complete lexical/canonical resolution chain passes the same file,
  execute-bit, project, and writable-exposure checks.
- [ ] The coordinator resolves canonical effective `MSB_HOME` once, pins it
  into every provider operation, and provides the exact same state identity to
  the adapter.
- [ ] Protocol v1 fixes field names, types, nullability, reasons, Git summary,
  provider identity, JSON size, environment/CWD, timeout/output bounds, exit
  categories, and future-field tolerance.
- [ ] Hooks run after successful Git exchange, in configured order, and stop at
  first failure; reports retain completed, failed/partial, and skipped facts
  without claiming convergence.
- [ ] Live Git and live non-Git targets receive Git `not-applicable`, use the
  same per-sandbox synchronization lock, and run configured hooks without a Git
  generation.
- [ ] One runtime envelope keeps an initially stopped target available through
  Git and all hooks and makes exactly one bounded restoration attempt.
- [ ] Failure before target recovery completes still returns provider-order
  position, provider name, and exact sandbox name; no `ManagedSyncTarget`;
  typed runtime preparation; typed skipped Git and every already identified
  hook; the applicable not-required or one-attempt restoration outcome; and
  `later_steps_skipped=true` for any remainder that could not be discovered.
- [ ] Restoration results distinguish not-required, restored, failed, and
  uncertain; failed/uncertain restoration blocks convergence and destructive
  lifecycle mutation and warns that the sandbox may remain running.
- [ ] Multi-target stop/remove locks in sorted sandbox-name order, executes in
  provider order, and stops on first sync failure without performing the
  requested destructive stop/remove mutation on any selected target; completed
  synchronization effects are retained rather than rolled back, and
  earlier/failing/later target facts remain truthful.
- [ ] Hook timeout, output overflow, hostile diagnostics, nonzero/signal exit,
  surviving original-process-group members, and bounded cleanup failure produce
  typed safe diagnostics.
- [ ] Workload exit status keeps precedence after failed post-run/post-exec
  sync, while successful workloads surface sync failure; pre-stop/pre-remove
  sync failure prevents the lifecycle mutation.
- [ ] The committed `tests/fixtures/sync_adapters/reconcile.py` consumes
  protocol v1 from a temporary CWD outside the checkout, handles hostile
  guest-derived input, and proves transactional, idempotent, concurrent
  reconciliation with the checkout and installed LibreSBX removed from its
  import path.
- [ ] README, `sbx.1`, and live help explain Git-first ordering, automatic
  lifecycle participation, partial outcomes, trusted host execution, untrusted
  guest data, and how to create/find the host-owned project configuration.
- [ ] A public adapter-author reference documents argv, schema, reasons,
  environment/CWD, bounds, outcomes, trust/concurrency obligations, future
  fields, unsupported detached/daemonized behavior, and the narrow exact-ELF
  or bounded argument-free absolute non-`env` shebang/interpreter constraints.
- [ ] Focused unit, CLI contract, architecture, docs, packaging, and enabled
  real-Microsandbox tests pass with no version bump. The enabled sync proof is
  `tests/test_real_microsandbox_git_return.py::test_real_sync_hook_runs_at_explicit_and_lifecycle_boundaries`
  under `real_microsandbox_sync`; if neither real-runtime prerequisite is
  declared it may skip, but a partial, invalid, non-executable, or unusable
  declared `LIBRESBX_TEST_MSB`/`LIBRESBX_TEST_MSB_HOME` preflight must fail
  rather than skip.

## Execution Strategy

### Wave 1 (sequential foundation)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — stateful config/protocol contract (+2), multi-module (+1) | engineer-standard / high | Add host-owned hook configuration, immutable synchronization values, and the bounded external runner without lifecycle wiring. |

### Wave 2 (after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 5 — orchestration (+2), stateful runtime/locking (+2), prior sync rework (+1) | engineer-complex / high | Generalize explicit and post-workload synchronization and cut the CLI from `git-sync` to `sync`. |

### Wave 3 (after Group 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 5 — lifecycle orchestration (+2), stateful multi-target restoration (+2), prior lifecycle rework (+1) | engineer-complex / high | Wire external synchronization into stop/remove and prove multi-target runtime restoration and failure precedence. |

### Wave 4 (after Group 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — nondeterministic real-runtime gate (+1), CI/release surface (+1), multi-surface docs/fixture delivery (+1) | engineer-standard / high | Publish adapter documentation and fixture, close all help/docs/package drift, and run real/full validation. |

## Execution Groups

### Group 1: Host integration configuration and runner

**Goal:** Build the independently testable trusted-host extension boundary
without changing current lifecycle behavior.

**Deliverables:**
1. Add provenance-carrying sync-hook definitions and suppression to
   `ConfigStore`, including global/project ordering and safe document reads.
2. Make `synchronization.py` the sole owner of immutable managed-target,
   step, Git-summary projection, preparation/restoration, and aggregate
   synchronization values.
3. Add a host integration runner implementing path/exposure validation,
   protocol-v1 serialization, synthetic execution context, bounded concurrent
   pipe capture, process-group cleanup, and typed failures.

**Acceptance Criteria:**
- [ ] Config grammar, duplicates, overrides, suppression, undefined
  suppression, whitespace paths, source path/line, and hostile project-local
  config cases are owned by unit tests.
- [ ] Symlinked/unsafe config and executable resolution chains fail before
  invocation; ordinary invalid trusted host state produces actionable config
  errors rather than a security scan.
- [ ] Executable-format tests distinguish exact ELF magic from truncated or
  near-magic headers and cover valid maximum-length script lines, missing LF,
  CRLF, overlong lines, arguments, relative or `env` interpreters, control or
  whitespace bytes, non-executable/non-regular interpreters, and unsafe
  lexical/canonical interpreter components.
- [ ] Protocol fixtures own every v1 field, enum, nullability rule, size bound,
  environment/CWD value, diagnostic cap, timeout, and exit category.
- [ ] Runner tests cover partial writes, both pipes filling, descendants
  retaining pipes, timeout, overflow, signal/nonzero exit, and bounded group
  cleanup without indefinite waits.
- [ ] `models.py` remains dependency-free; `config.py` owns only config
  grammar/provenance and imports no synchronization/provider/CLI module;
  `synchronization.py` may depend on `config`, `errors`, `git_return`, and
  `models` but not `cli`, `sbx_compat`, or `microsandbox_backend`;
  `microsandbox_backend.py` supplies provider operations through injected
  seams and may depend on `synchronization`; `sbx_compat.py` remains pure
  parsing. `tests/test_architecture.py` encodes this acyclic graph and rejects
  reverse or newly unplanned edges.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/unit/test_config.py \
  tests/unit/test_synchronization.py \
  tests/test_architecture.py
```

**depends-on:** none

---

### Group 2: General coordinator and CLI cutover

**Goal:** Make explicit and post-workload synchronization use one coordinator
while preserving the complete Git contract.

**Deliverables:**
1. Build fresh target and active-mount recovery, canonical provider-state
   pinning, per-sandbox locking, and the single-target runtime envelope:
   preparation/start, Git-first execution, ordered hooks, exactly one
   applicable restoration attempt, and aggregate reporting.
2. Replace public parsing/help/routing of `git-sync` with `sync`, including the
   reserved removed-command diagnostic.
3. Route managed run and exec completion through the coordinator for isolated,
   live-Git, and live-non-Git targets.

**Acceptance Criteria:**
- [ ] Explicit `sync` preserves every existing successful/partial Git direction,
  cleanup, restoration, and ref-transition fact.
- [ ] Removed-command invocations fail before provider/workload activity and
  recommend exact `sync` replacements.
- [ ] Isolated Git runs Git then hooks; live targets skip Git and run hooks;
  empty pipelines report nothing applicable without mutation.
- [ ] Initially stopped isolated and live targets start at most once, remain
  available through Git and all hooks, and receive exactly one applicable
  restoration attempt even after step or start-confirmation failure.
- [ ] Recovery is driven by fresh active Microsandbox mount data after host
  process restart or launch-configuration change; absent, duplicate, relative,
  syntactically invalid, unclassifiable, and incomplete mount records all fail
  closed before Git or hook execution.
- [ ] Every pre-recovery failure aggregate retains minimal identity
  `(provider_order_position, provider_name, exact_sandbox_name)`, has no
  `ManagedSyncTarget`, records typed preparation, skipped Git and each
  already-known hook, records not-required restoration unless a start was
  dispatched and the single restoration attempt otherwise, and sets
  `later_steps_skipped=true`.
- [ ] Sync from another directory uses the selected target's project
  configuration and provider-state root.
- [ ] Post-run/post-exec workload and sync failure precedence remains identical
  to the existing Git-only contract.
- [ ] No-hook paths launch no external integration process.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/unit/test_synchronization.py \
  tests/unit/test_sbx_compat.py \
  tests/test_cli.py \
  tests/test_cli_contract.py
```

**depends-on:** Group 1

---

### Group 3: Destructive lifecycle and runtime restoration

**Goal:** Reuse the Group 2 single-target envelope for multi-target destructive
stop/remove without weakening active-workload or durability safeguards.

**Deliverables:**
1. Integrate the completed single-target envelope and per-target hook plans
   into stop/remove preflight with sorted lock
   acquisition, provider-order execution, fail-closed mutation, and aggregate
   reporting.
2. Preserve dirty-worktree, active-workload, force, cleanup, and runtime
   restoration contracts.

**Acceptance Criteria:**
- [ ] Every target reached by the multi-target flow uses the Group 2 envelope:
  an initially stopped target starts at most once, remains available through
  Git and every hook, and receives exactly one restoration attempt.
- [ ] Stop failure and uncertain confirmation are distinct, bounded, retain all
  completed step facts, and block stop/remove mutation.
- [ ] Multi-target second-target sync failure reports the first target's
  completed sync effects, the second failed/partial, and remaining skipped;
  it performs no requested destructive stop/remove mutation on any selected
  target and does not attempt to roll back completed synchronization effects.
- [ ] Lock acquisition order is deterministic and no lifecycle call site
  bypasses the shared coordinator.
- [ ] Existing active-workload, dirty isolated workspace, and force behavior
  remains unchanged.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_synchronization.py \
  tests/test_cli_contract.py \
  -k 'sync or exec or stop or remove or lifecycle or workload'
```

**depends-on:** Group 2

---

### Group 4: Adapter authoring, documentation, and release proof

**Goal:** Make the new surface usable without insider knowledge and prove it
against packaged and real Microsandbox behavior.

**Deliverables:**
1. Publish README/man/help migration and configuration guidance, including how
   `--save` reveals the host-owned project config path and how definitions,
   overrides, and suppressions are hand-edited.
2. Publish the complete protocol-v1 adapter-author reference at
   `docs/sync-adapters.md` and the standalone minimal fixture at
   `tests/fixtures/sync_adapters/reconcile.py`; Group 4 owns both artifacts and
   their external-CWD execution proof.
3. Update documentation/packaging drift gates and run focused, full, and
   enabled real-Microsandbox validation.

**Acceptance Criteria:**
- [ ] Top-level help, `sync --help`, `help sync`, README, `sbx.1`, examples,
  diagnostics, and package smoke tests contain no stale public `git-sync`
  command except explicit migration-error documentation/tests.
- [ ] Help explains applicable Git-first behavior, automatic hook boundaries,
  partial failure, trusted host execution, and the untrusted guest-data
  obligation.
- [ ] Config/runtime errors identify what failed, hook name and config
  path/line where available, why, and the exact retry/fix/suppress action.
- [ ] The author reference and fixture are sufficient to implement and run an
  adapter without reading internal source; a subprocess test starts the
  committed fixture from a temporary CWD outside the checkout with neither the
  checkout nor an installed LibreSBX on `sys.path`/`PYTHONPATH`, and proves no
  `libresbx` import occurs.
- [ ] `docs/sync-adapters.md` states that only exact ELF or the bounded,
  LF-terminated, argument-free absolute non-`env` shebang form is supported,
  and describes the interpreter resolution-chain validation and actionable
  config path/line failures.
- [ ] The exact enabled node
  `tests/test_real_microsandbox_git_return.py::test_real_sync_hook_runs_at_explicit_and_lifecycle_boundaries`
  is registered with `@pytest.mark.real_microsandbox_sync`, preflights
  `LIBRESBX_TEST_MSB` and `LIBRESBX_TEST_MSB_HOME` before fixture mutation,
  skips only when neither is declared, and fails (never skips) for partial,
  invalid, non-executable, or unusable declared prerequisites. It writes and
  verifies a host-owned marker for explicit sync plus post-run, post-exec,
  pre-stop, and pre-remove invocation before the full suite is accepted.

**Validation:**
```bash
PYTHONPATH=src pytest -q \
  tests/test_docs.py \
  tests/test_packaging.py \
  tests/test_real_microsandbox_git_return.py
PYTHONPATH=src pytest -q
LIBRESBX_TEST_MSB=/absolute/path/to/msb \
LIBRESBX_TEST_MSB_HOME=/absolute/path/to/msb-home \
PYTHONPATH=src pytest -q -m real_microsandbox_sync \
  tests/test_real_microsandbox_git_return.py::test_real_sync_hook_runs_at_explicit_and_lifecycle_boundaries
```

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] `sbx sync` exchanges committed Git state exactly as `git-sync` did before
  the cutover, including bounded transition reporting and partial failures.
- [ ] A configured adapter runs automatically after run/exec and before
  stop/remove, while an unconfigured installation incurs no adapter subprocess.
- [ ] Live and isolated targets, stopped-target recovery, and multi-target
  lifecycle failure retain deterministic safe state.
- [ ] Restart/config-change mount recovery and pre-recovery aggregate facts
  match the target, runtime, skipped-step, and restoration contracts exactly.
- [ ] Guest-writable project/config/bind paths cannot become hook definition,
  executable, or invocation authority.
- [ ] Help, README, man page, packaging, migration error, and adapter-author
  reference agree with the live CLI and protocol.
- [ ] Full and enabled real-Microsandbox gates pass without a version change.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Guest-writable configuration or executable path becomes host execution. | High | Recover active writable exposures, reject unsafe config/executable resolution before authority, and test bind/symlink cases. |
| Coordinator flattens current Git or restoration evidence. | High | Nest the existing lossless Git outcome and retain typed preparation, runtime restoration, hook, partial, and skipped facts. |
| Hook failure or runtime restoration obscures workload/lifecycle results. | High | Preserve existing precedence, use one runtime envelope, and report ordered typed facts. |
| Adapter mishandles hostile guest data or concurrent host state. | High | Make validation, transactions, conflicts, idempotency, and cross-target concurrency explicit adapter obligations with fixture tests. |
| Generic sync becomes a plugin platform or workflow engine. | Medium | Keep one external process protocol and defer discovery, installation, capabilities, retries, filters, parallelism, and background execution. |
| Automatic hooks add latency or surprise. | Medium | Hooks require explicit trusted configuration, have fixed time/output bounds, identify themselves in reports, and do not run when absent. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-28T08:39:24Z

- **Reviewed SHA-256:** `8299fdf1d52425df13d67136c233d6497315d5212434934707cad325215318df`
- **Verdict:** **FIX-FIRST**
- **Evidence:** Linked design evidence verified; document and whitespace checks
  passed. The reviewer required explicit restart-safe mount recovery,
  executable/interpreter grammar, pre-recovery partial outcomes, concrete
  adapter artifact ownership, and a real-runtime gate that cannot pass through
  invalid-prerequisite skips.

### Plan re-review — 2026-07-28T08:47:42Z

- **Reviewed SHA-256:** `555c18dcb2365343e6329f35be7ef50fc7eda434c713d70c1f6d53c62ac00280`
- **Verdict:** **SHIP**
- **Evidence:** Linked design evidence verified at
  `4fbb25f7a2cfa1ed2ca3cf0f9dd4522823623f24dbbd49f18cc6ad792cae70ed`;
  all prior HIGH gaps were closed; every execution group has concrete
  deliverables, acceptance criteria, validation, and dependencies; no
  CRITICAL, HIGH, or MEDIUM gaps remain.
- **Advisory lenses:** Architecture and questioner re-reviews both returned
  **SHIP**, confirming one single-target runtime envelope, an acyclic module
  boundary, truthful multi-target mutation wording, concrete adapter
  artifacts, complete help coverage, and auditable real-runtime evidence.

### Group 1 execution review — 2026-07-28T10:20:31Z

- **Base:** `4401be8d5c172902d31d4fc644e097d55876ef17`
- **Candidate sequence:** `763cc1919d0fd617adc758fb931b4a9789a62031`,
  `0ae29484c22d77c20a9a873a110bf5246eb96929`,
  `8b4da58a605419c63deffd719cbef17886f294ce`,
  `cc5214f166d804f626348f7b620aa4d96b188f12`
- **Validation:** The final candidate passed the exact Group 1 validation with
  `141 passed`; the affected backend/CLI suites passed with `598 passed`.
- **Verdict:** **BLOCKED** after fix loop 3/3.
- **Closed findings:** Executable authority is target-bound; lexical config
  paths are retained; raw config hooks cannot cross into the runner;
  runtime-status nullability, descendant cleanup, exact direct adapter argv,
  and complete executable/interpreter symlink-chain validation are covered.
  Architecture and security advisory re-reviews returned **SHIP** for the final
  candidate.
- **Remaining HIGH gap:** `config.py::_validate_resolution_chain` still checks
  only each original prefix and its final `realpath`. A trusted outer XDG
  symlink whose raw target traverses a project or active writable exposure can
  hide that forbidden intermediate component behind a safe final resolution.
  Configuration-document resolution needs the same bounded component-by-
  component absolute/relative symlink-target walk as executable resolution,
  with project/writable pivot and safe relative multi-link tests.
- **Diagnosis:** Incomplete remediation across the separate config and
  executable path resolvers. This is not missing context, ambiguous
  specification, environment failure, overdesign, or model capacity.
  Automatic fix budget is exhausted (`attempts=3/3`,
  `effort_escalations=0/2`); Group 1 and its task remain in progress pending
  explicit direction.

---

## Files to Create/Modify

```text
.genie/brainstorms/extensible-sync-integrations/DESIGN.md
.genie/brainstorms/extensible-sync-integrations/DRAFT.md
.genie/wishes/extensible-sync-integrations/WISH.md
.genie/INDEX.md
src/libresbx/config.py
src/libresbx/synchronization.py
src/libresbx/sbx_compat.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
tests/unit/test_config.py
tests/unit/test_synchronization.py
tests/unit/test_sbx_compat.py
tests/unit/test_microsandbox_backend.py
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
