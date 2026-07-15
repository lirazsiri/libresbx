# Wish: Backend Policy Foundation

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `backend-policy-foundation` |
| **Date** | 2026-07-15 |
| **Author** | Codex with user direction |
| **Appetite** | large |
| **Branch** | `main` |
| **Delivery** | Local development: commit directly to `main`; no pull request |
| **Repos touched** | `bwrapwrap` |
| **Design** | [DESIGN.md](../../brainstorms/backend-policy-foundation/DESIGN.md) |

## Summary

Refactor the current single-module implementation into explicit invocation, config, runtime-projection, pure direct-Claude projection, command staging, bwrap planning/session, application lifecycle, and error boundaries before adding KVM. Preserve the established supported CLI/config/output contract while making dry-run acquisition-free and completely removing the unused `--fork`/`--fork-cleanup` experiment before it can shape or confuse future backends.

## Problem

The current single-module CLI entangles policy, preparation, bwrap execution, cleanup, and an unused fork experiment, so a second backend cannot be added without duplicating security-sensitive behavior or inheriting obsolete UI.

## Scope

### IN

- Pin all tests to the checkout and characterize exact token-array bwrap plans, config precedence, environment timing, supported direct-Claude state, staging, cleanup, errors, streams, and exit outcomes.
- Extract immutable invocation, isolation-policy, runtime-projection, command-staging recipe/lease, exact bwrap-plan, and command-outcome models using only the Python standard library.
- Separate config document identity/deduplication from one generic runtime projection planner with explicit layers and structured origins.
- Extract command resolution/staging into a pure preview plus acquired staging lease, and supported direct-Claude behavior into a pure projection producer with no acquire/close surface.
- Add concrete `BwrapPlan`/`BwrapSession` ownership, a compatibility dry-run presenter, and an application run session that owns staging/backend rollback and cleanup.
- Replace helper-level print/exit behavior with minimal structured infrastructure failures mapped once by the CLI; preserve workload nonzero/signal outcomes.
- Make `cli.py` thin orchestration/presentation and enforce dependency/path-ownership rules with stdlib-AST architecture tests.
- Fix dry-run resource acquisition, with explicit regression coverage and documentation.
- Immediately after baseline capture, remove `--fork`, `--fork-cleanup`, their parser/runtime/overlay/cleanup/resume machinery, optional `fuse-overlayfs` guidance, user documentation, and legacy fork behavior tests; retain only a small removal-contract test for the old spellings.

### OUT

- QEMU/KVM, guest/controller protocols, virtio-fs, passt, EROFS, VM images/caches, or any external runtime dependency.
- `--kvm`, `--backend`, backend config directives, host policy approvals, or changes to repository `.bwrapwrap` authority.
- Codex integration, new Claude credential/session policy, environment filtering, or keyring handling.
- Any replacement, migration path, or new implementation for the removed fork experiment.
- Workspace/Git clone/export/import providers or isolated branch enforcement.
- CLI framework or packaging migration, unrelated cleanup, and opportunistic features.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Characterization precedes refactor | Current ordering, precedence, environment timing, and output quirks must be evidenced before code moves. |
| 2 | Tests invoke the checkout deterministically | The current harness can select an installed `bww`, which is invalid parity evidence. |
| 3 | Config identity and runtime projection normalization are separate | Save/amend document semantics and runtime mount semantics change for different reasons. |
| 4 | Runtime planner is generic and layer-driven | Producers supply ordered intents; origin is diagnostic and never dispatch logic. |
| 5 | Command staging is preview then lease; Claude is pure projection | Dry-run can render intended paths without mutation, and direct Claude has no resource lifecycle after fork removal. |
| 6 | Concrete bwrap types only | A generic backend protocol waits for the real KVM consumer. |
| 7 | Application run session owns the staging lease | Bwrap and Claude remain independent; staging/backend rollback is immediate, reverse-order, and idempotent. |
| 8 | Exact argv and presentation are separate | Executable token boundaries stay correct while current dry-run formatting remains compatible. |
| 9 | Minimal structured infrastructure failure | Avoid a speculative hierarchy; child nonzero/signal is a normal command outcome. |
| 10 | Dry-run acquisition is explicitly corrected | Resource acquisition should not be preserved as a compatibility quirk. |
| 11 | Fork is removed, not ported | Deleting the unused flags and machinery avoids a confusing legacy path and prevents future backends from inheriting a failed experiment. |

## Dependencies

**depends-on:** none
**blocks:** kvm-runtime-core

## Success Criteria

- [x] Tests always invoke the checkout with an absolute source path; a temporary-venv smoke test proves both console entry points use the built checkout.
- [x] Pre-refactor token-array and black-box characterization covers default, net/ptrace, CLI/config/save, bind order, hidden config, PATH/toolchain/staging, supported direct-Claude behavior, environment timing, cleanup, errors, streams, and outcomes.
- [x] Existing supported behavior remains equivalent after refactor except acquisition-free dry-run and deliberate fork-feature removal; a fixed retained-legacy parity inventory has matching baseline/final counts, the deleted fork file is accounted for separately, and growing total-suite counts are reported separately.
- [x] Config document identity lives only in the config store; runtime normalization, coverage, conflicts, missing/hidden semantics, and layers live only in the projection planner.
- [x] The command preparer exposes a pure staging preview plus acquired lease; the Claude adapter exposes only pure projection intents and no recipe/acquire/lease/close surface; neither imports the bwrap backend.
- [x] `BwrapPlan.argv` is exact immutable executable data; the dry-run presenter preserves compatible output without acquiring resources.
- [x] The application run session owns reverse-order rollback across the concrete staging lease and bwrap session, including partial-start failures and idempotent double-close.
- [x] Dry-run starts no helper/command subprocess and creates/copies/mounts nothing.
- [x] Minimal structured failures preserve existing message, stream, and exit behavior; workload nonzero/signal outcomes pass through unchanged.
- [x] `cli.py` owns no mount argv, runtime path normalization, supported Claude discovery, helper call, staging, or backend cleanup.
- [x] AST architecture checks enforce all direct/transitive dependency and path-ownership rules and fail on unclassified source modules.
- [x] `--fork`/`--fork-cleanup`, fork state/runtime code, resume output, overlay dependency guidance, and legacy behavior tests are absent from retained source/help/user documentation; a small removal-contract test proves `--fork`, `--fork=name`, and `--fork-cleanup` are ordinary unknown options rejected before resource activity, and no fork execution path remains.
- [x] No new runtime dependency, public flag/directive/default, or interface change lands beyond documentation of the dry-run correction and fork-feature removal.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — state-isolated harness work plus prior harness ambiguity | `engineer-standard` / medium | Pin tests to the checkout and freeze the observable pre-refactor contract. |

### Wave 2 (sequential removal)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — bounded public-feature deletion with safety regression | `engineer-standard` / medium | Remove fork flags, runtime machinery, user docs, optional dependency guidance, and legacy behavior tests before extracting new interfaces. |

### Wave 3 (sequential foundation after removal)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 3 — high-risk mount-policy extraction plus prior review rework | `engineer-standard` / high | Extract config, immutable models, structured failure, and runtime projection planning. |

### Wave 4 (parallel after Group 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — stateful command-staging lease plus pure agent projection | `engineer-standard` / high | Extract command staging preview/lease and pure supported direct-Claude projection with no fork/overlay concepts. |
| 5 | engineer | 3 — stateful command execution and exact compatibility surface | `engineer-standard` / high | Extract exact bwrap plan/session and dry-run presentation behind the new policy/projection model. |

### Wave 5 (sequential integration after Groups 4 and 5)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 6 | engineer | 4 — orchestration, stateful lifecycle, and multi-module integration | `engineer-complex` / high | Compose pure projections, command staging, bwrap, outcomes, rollback, and safety behavior in the application run session. |

### Wave 6 (sequential final gate)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 7 | engineer | 4 — CLI integration, CI gate, and subjective architecture validation | `engineer-complex` / high | Cut over the thin CLI, enforce architecture, verify fork absence, document the dry-run correction, and run full packaging/integration validation. |

### File Ownership

| Group | Exclusive production/docs ownership | Exclusive test ownership |
|-------|-------------------------------------|--------------------------|
| 1 | Test harness and optional test-only build metadata | `tests/conftest.py`, `tests/characterization/`, `tests/test_packaging.py` |
| 2 | First sequential phase ownership of `cli.py`, README, and man page for fork deletion | Delete `tests/test_fork.py`; create the small removed-option contract; make only removal-required black-box updates |
| 3 | `config.py`, `errors.py`, `models.py`, `projections.py` | Corresponding unit tests and the predeclared complete module map in `tests/test_architecture.py` |
| 4 | `preparation.py`, `claude.py` | Command-staging and pure supported direct-Claude unit/contract fixtures only |
| 5 | `bwrap_backend.py` | Bwrap plan/session/presenter unit and contract fixtures only |
| 6 | `runner.py` | Runner/bwrap/staging integration and safety-activation contracts |
| 7 | Final sequential phase ownership of `cli.py`, README, man page, and CI workflow | Assertion/fixture-only updates to the fixed retained inventory without changing its case count; new final coverage goes in separate contract/integration files; edit `tests/test_architecture.py` only to remove the explicit temporary CLI-normalization exception and validate final ownership |

Groups 4 and 5 consume but do not edit Group 3 models, the shared harness, or the architecture classifier. If a core contract is insufficient, work returns to Group 3 rather than creating parallel incompatible edits. Groups 2 and 7 edit the CLI/docs only in separate sequential phases: Group 2 deletes fork; Group 7 performs the later architectural cutover and final documentation pass.

## Execution Groups

### Group 1: Checkout-pinned characterization

**Goal:** Establish trustworthy, machine-independent parity evidence before moving production behavior.

**Deliverables:**
1. Change the test harness to invoke the repository checkout through an absolute `PYTHONPATH`/module command by default, with an explicit override retained for intentional cross-implementation testing; record the full baseline, the fork-only baseline, and a fixed retained-legacy parity inventory excluding `tests/test_fork.py`.
2. Add deterministic fake HOME/PATH/Claude/command fixtures and token-array characterization covering the complete retained behavior surface without reading or modifying real user state; record fork-specific help/output only in the separately discarded baseline rather than retained assertions; delete the fork-only `skip_no_fuse_overlayfs` harness fixture; replace all retained silent environment-dependent test returns with fixtures or explicit skips.
3. Add a no-silent-return test convention check and a reproducible wheel/temporary-venv smoke test for `bww` and `sandbox`, using declared test-only build tooling with no network download during validation.

**Acceptance Criteria:**
- [x] No retained test silently returns based on the developer's real HOME or installed commands; environmental integration skips use explicit reasons and are visible with `-ra`.
- [x] The Group 1-owned harness contains no fork/fuse-only fixture; production/docs/legacy-test deletion remains exclusively Group 2-owned.
- [x] Retained help/output characterization asserts only surviving interface text; fork-specific help/output is baseline evidence for deletion and cannot make the post-removal suite fail.
- [x] Golden fixtures capture subprocess token arrays, ordering, duplicates, whitespace-bearing paths, stream/exit behavior, and environment inheritance timing.
- [x] The harness asserts the invoked module resolves below the absolute repository `src/`; evidence records the current full baseline (`67 passed, 4 skipped`), fork-only contribution (`1 passed, 4 skipped`), retained-legacy baseline (`66 passed` across `test_cli.py`, `test_dry_run.py`, `test_integration.py`, and `test_userbinds.py`), and the no-download packaging result.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_fork.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_cli.py tests/test_dry_run.py tests/test_integration.py tests/test_userbinds.py -q -ra
```

**depends-on:** none

---

### Group 2: Fork feature removal

**Goal:** Delete the unused fork experiment immediately after recording its baseline so no new interface or later backend inherits it.

**Deliverables:**
1. Remove `--fork`, `--fork-cleanup`, all parser/runtime state, Claude overlay setup/cleanup, resume notices, fork-only imports/helpers, help text, examples, README/man-page instructions, and optional `fuse-overlayfs` installation guidance.
2. Delete `tests/test_fork.py`; add a small state-isolated removal contract covering `--fork`, `--fork=name`, and `--fork-cleanup` as ordinary unknown options rejected before command/helper launch or filesystem mutation.
3. Run the fixed retained-legacy inventory after deletion and record the intentional removal delta separately from the growing total suite.

**Acceptance Criteria:**
- [x] Retained source, help output, README, and man page contain no fork feature, overlay machinery, resume path, or `fuse-overlayfs` requirement; no fork execution path remains.
- [x] The three old option spellings fail through the ordinary unknown-option path before any command/helper subprocess or state mutation; the removal contract is the only retained executable test that names them, while discard-only numeric baseline evidence remains in `tests/characterization/BASELINE.md`.
- [x] `tests/test_fork.py` is absent, the checkout-pinned retained-legacy inventory remains `66 passed`, and the complete post-removal suite passes before interface extraction begins.

**Validation:**
```bash
if rg -n -i -- 'fork|fuse-overlayfs|fusermount|overlay|resume with:|\.bww' src/bwrapwrap README.md bww.1; then exit 1; fi
if rg -n -i --glob '!test_removed_options.py' --glob '!BASELINE.md' -- 'fork|fuse-overlayfs' tests; then exit 1; fi
test ! -e tests/test_fork.py
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_removed_options.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_cli.py tests/test_dry_run.py tests/test_integration.py tests/test_userbinds.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** checkout-pinned-characterization

---

### Group 3: Policy and runtime projection core

**Goal:** Extract deterministic config, model, failure, and projection ownership without moving stateful agent/backend lifecycle.

**Deliverables:**
1. Add immutable invocation, isolation-policy, projection-intent/plan, command-staging recipe/lease interface, command-outcome, origin/layer, and minimal infrastructure-failure values; concrete `BwrapPlan` remains exclusively Group 5.
2. Extract config load/save/amend document identity and one generic runtime projection planner with current coverage/order/missing/hidden behavior.
3. Add unit and AST ownership tests covering config versus runtime normalization, layer-driven planning, structured origin, and dependency direction; predeclare every planned module/edge so later parallel groups do not edit the classifier.

**Acceptance Criteria:**
- [x] Planner behavior matches Group 1 characterization and never branches on origin kind.
- [x] Config-store and runtime-planner path responsibilities are independently tested and cannot import through the CLI.
- [x] Values contain only fields consumed by current bwrap behavior/tests; no VM/workspace protocol appears.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_config.py tests/unit/test_models.py tests/unit/test_projections.py tests/test_architecture.py tests/characterization -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** fork-removal

---

### Group 4: Command staging and Claude projections

**Goal:** Isolate stateful command staging behind one preview/lease while making supported direct-Claude state a pure projection producer with no lifecycle surface.

**Deliverables:**
1. Add a command preparer that previews resolution/staging then acquires one concrete staging lease, plus a Claude adapter that deterministically emits supported direct project-state projection intents without acquisition.
2. Implement staging-local rollback/idempotent-close behavior without wiring production CLI or bwrap and without introducing agent lease, fork, or overlay concepts.
3. Add state-isolated staging preview/lease fault-injection tests and pure Claude projection tests; hand off the exact dry-run behavior/documentation requirement to Groups 6/7.

**Acceptance Criteria:**
- [x] Staging preview invokes no helper/command subprocess and performs no mkdir/copy/chmod/staging mutation while producing deterministic intended invocation/projection values.
- [x] Supported direct-Claude and non-Claude flows retain behavior without touching real user state; the Claude adapter exposes no recipe/acquire/lease/close, fork, overlay, or resume concept.
- [x] Staging fault injection covers directory/copy/chmod, cleanup, and the post-effect/pre-registration window; the one concrete lease closes idempotently without importing runner/bwrap.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_preparation.py tests/unit/test_claude.py tests/contract/test_staging_lease.py tests/test_architecture.py tests/characterization -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** policy-and-runtime-projection-core

---

### Group 5: Concrete bwrap plan and session

**Goal:** Make bwrap syntax, presentation, execution, and normal outcomes a concrete capability independent of agent preparation.

**Deliverables:**
1. Add exact immutable `BwrapPlan.argv` construction from invocation/policy/projection values and a separate compatibility dry-run formatter.
2. Add `BwrapSession` owning only the child bwrap process and returning normal exit/signal outcomes without agent/preparation cleanup knowledge.
3. Port supplied-invocation/projection golden plan, presentation, user-bind, network/ptrace, hidden config, and outcome fixtures to the concrete backend without depending on command/Claude preparers.

**Acceptance Criteria:**
- [x] Token arrays match applicable Group 1 goldens from supplied fixtures; exact plan/presenter behavior is deterministic and staging integration remains for Group 6.
- [x] Bwrap modules import neither Claude nor application-runner modules, and command outcomes pass through unchanged.
- [x] Planning starts no subprocess or resource acquisition; the session owns no staging lease.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_bwrap_backend.py tests/contract/test_bwrap_plans.py tests/test_architecture.py tests/characterization -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** policy-and-runtime-projection-core

---

### Group 6: Run-session integration and safety activation

**Goal:** Compose pure projections, concrete command staging, and concrete bwrap capabilities into one deterministic application lifecycle before changing the public CLI.

**Deliverables:**
1. Add `RunSession` orchestration with this fixed contract: parse/configure to invocation/policy, pure Claude intents, and staging preview; dry-run plans intended projections/`BwrapPlan` and formats without acquisition; execution acquires the staging lease, plans realized values, opens/waits `BwrapSession`, and closes backend then staging in reverse order.
2. Integrate command staging and pure Claude projections with concrete bwrap plan/session behavior, normal outcomes, notices, and one infrastructure-failure mapping seam.
3. Activate acquisition-free dry-run in runner contracts; add end-to-end fake integration, post-effect/pre-registration rollback, and safety-regression tests without editing the public CLI yet.

**Acceptance Criteria:**
- [x] Runner imports the staging preparer, pure Claude producer, and concrete bwrap, while none imports runner or each other; no generic backend/session protocol or agent lease is introduced.
- [x] Dry-run integration produces compatible intended staging/Claude projections with zero acquisition, and execution registers the single staging lease immediately before the next effect.
- [x] Runner integration covers child start/wait, normal nonzero/signal outcomes, backend close, staging close, notices, structured failures, the dry-run correction, and idempotent repeated close.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/test_runner.py tests/contract/test_runner_bwrap_integration.py tests/contract/test_safety_fixes.py tests/contract/test_lifecycle.py tests/test_architecture.py tests/characterization -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** command-staging-and-claude-projections, concrete-bwrap-plan-and-session

---

### Group 7: CLI cutover and final gate

**Goal:** Integrate the extracted capabilities behind a thin compatible CLI and prove the foundation is safe to unblock KVM runtime work.

**Deliverables:**
1. Cut `cli.py` over to config/model/planner/preparer/runner/bwrap capabilities, retain inexpensive compatibility re-exports, and remove direct mount/state/helper/cleanup ownership.
2. Finalize AST architecture enforcement, full fake and real-gated test topology, reproducible wheel/venv packaging checks, verify the early fork deletion and removal contract remain intact, document the dry-run correction, and capture fixed retained-legacy parity separately from the growing total suite.
3. Add a Python 3.10+ CI matrix and a real-gated unique-path cleanup test that inspects mountinfo/process arguments/runtime paths, then run full checkout-pinned validation twice with visible skip reasons and matching counts.

**Acceptance Criteria:**
- [x] `cli.py` satisfies every prohibited-ownership criterion and architecture tests classify every source module.
- [x] Help/config/output/default behavior and both entry points are unchanged except that dry-run is acquisition-free and the fork options no longer exist; both changes are documented/tested.
- [x] The fixed retained-legacy inventory keeps the same four files and 66-case cardinality and matches its `66 passed` baseline; any Group 7 assertion/fixture adaptation does not add/delete/parametrize those cases, new coverage lives elsewhere, and the larger final total suite passes twice with counts matching each other and all added/deleted tests accounted for; no real HOME mutation, leaked process/mount/temp path, runtime dependency, or unrelated change exists; Python 3.10 is an explicit CI gate.

**Validation:**
```bash
if rg -n -i -- 'fork|fuse-overlayfs|fusermount|overlay|resume with:|\.bww' src/bwrapwrap README.md bww.1; then exit 1; fi
if rg -n -i --glob '!test_removed_options.py' --glob '!BASELINE.md' -- 'fork|fuse-overlayfs' tests; then exit 1; fi
test ! -e tests/test_fork.py
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_cli.py tests/test_dry_run.py tests/test_integration.py tests/test_userbinds.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_removed_options.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** run-session-integration-and-safety-activation

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] `bww` and `sandbox` installed from the built checkout preserve help, config, default isolation, bind, network/ptrace, dry-run text, supported Claude direct behavior, stdout/stderr, and command exit behavior except for the explicitly removed fork options.
- [x] Dry-run creates no state or helper process; source, help, README, and man page contain no fork feature or `fuse-overlayfs` requirement; only the small removed-option regression test names the old spellings.
- [x] Fake HOME/PATH contracts never touch the real user state; retained real bwrap integration tests are separately gated with explicit skip reasons.
- [x] Token-array goldens and AST ownership checks would fail on mount reorder, duplicate loss, backend↔Claude coupling, domain→CLI imports, misplaced runtime normalization, or an unclassified module.
- [x] The fixed retained-legacy checkout-pinned inventory matches its baseline, the separately reported growing total suite passes twice with matching final counts, both entry points pass a temporary-install smoke test, and runtime dependency metadata remains unchanged.
- [x] Python 3.10 and the host interpreter pass the unit/contract/packaging matrix; real cleanup validation proves unique mount/process/runtime paths are gone or reports an explicit capability skip.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Installed `bww` masks checkout regressions | High | Absolute checkout invocation is Group 1's first gate; packaging is tested separately in a temp venv. |
| Refactor changes mount/config/environment/exit behavior | High | Freeze token-array and black-box characterization first; compare after every group. |
| Command staging failure leaks or deletes state | High | Pure preview, immediate concrete lease registration, acquisition fault injection, and idempotent close. |
| Tests inspect or mutate real Claude/user state | High | Complete fake HOME/PATH/agent fixtures, real-state canary hashing, and no silent environment-dependent returns. |
| Abstractions become another monolith or speculative API | Medium | Capability-owned concrete modules, concrete bwrap types, no generic backend/workspace protocol, and AST dependency enforcement. |
| Repository `.bwrapwrap` still widens bwrap access | Medium | Preserve compatibility here while recording current origin/layer; make host approval a blocking KVM-runtime criterion. |
| Authorized dry-run correction surprises users | Medium | Limit it to the named case and add explicit tests/messages/docs. |
| Removing fork surprises a latent user | Medium | Remove flags/code/legacy tests/user-guide instructions together, retain one rejection regression, record the decision in this wish/release history, and do not provide a shim. |
| Local host cannot prove Python 3.10 or real bwrap cleanup | Medium | Make both explicit CI/capability-gated checks with visible skip evidence; never infer them from a different interpreter or fake-only test. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Superseded Plan Review — 2026-07-15T06:20:34Z

This review covered the earlier plan that preserved and hardened fork behavior. It was superseded by the user's decision to remove the experiment completely and does not authorize execution of the revised plan.

- **Review context:** Fresh Genie plan review against the digest-verified governing design and current repository.
- **Target:** `.genie/wishes/backend-policy-foundation/WISH.md`
- **Reviewed content SHA-256:** `8ed1f5a2b8d7eda567d3c1403fb5a3e45bb0766da17b004d1f6a1193ebf0e022`
- **Reviewer:** `/root/foundation_design_review`
- **Verdict:** `SHIP`
- **Validation:** Governing design evidence verified; checkout-pinned baseline returned `67 passed, 4 skipped` with explicit skip reasons; placeholder and structure scans passed; all six groups have dependencies and real validation commands; no repository `wishes:lint` script exists.
- **Gaps:** No blocking or corrective gaps. Group 2 owns the predeclared architecture classifier; Group 6 validates it. Group 3 owns preparation-local leases; Group 5 owns cross-capability `RunSession` composition.

### Plan Review — 2026-07-15T17:06:17Z

- **Review context:** Fresh Genie plan review after the user-directed complete fork removal and simplification of direct-Claude projection.
- **Target:** `.genie/wishes/backend-policy-foundation/WISH.md`
- **Reviewed content SHA-256:** `5d231baa2c2cc95b6ee425172d25c96cff30eb7ded5ffbc47012de39658525dd`
- **Reviewer:** `/root/fork_removal_plan_review`
- **Verdict:** `SHIP`
- **Validation:** Fresh governing-design evidence verified; all seven groups have concrete deliverables, acceptance criteria, ownership, dependencies, and validation commands; full baseline returned `67 passed, 4 skipped`, fork-only returned `1 passed, 4 skipped`, and the fixed retained inventory returned `66 passed`; placeholder and diff checks passed; no repository `wishes:lint` command exists.
- **Gaps:** None. Fork removal is Group 2 immediately after characterization; Claude is a pure projection producer; command staging owns the only preparation lease; final validation preserves the fixed inventory while reporting the growing total suite separately.

### Group 1 Execution Review — 2026-07-15T17:43:50Z

- **Group/task:** Checkout-pinned characterization (`t_mrlopxbs4cf97091`)
- **Target content bundle SHA-256:** `d9e7dce23f24565945e034edfc589c481e54483fd488aa928378f6d9f6c8c4b1`
- **Reviewer:** `/root/group1_execution_review`
- **Verdict:** `SHIP` after fix loop 2/2; independent QA verdict also `SHIP` with no remaining findings.
- **Validation:** Full checkout suite `86 passed, 4 skipped`; fork-only discard inventory `1 passed, 4 skipped`; fixed retained inventory `66 passed`; characterization plus offline packaging `19 passed`; `git diff --check` passed.
- **Evidence:** Checkout resolution is absolute and pinned; HOME/PATH/Claude state is isolated; both installed entry points are tested offline; staging lifecycle, exact projection order/conflicts/missing behavior, environment timing, infrastructure errors, and streams/outcomes are characterized; live characterization contains no fork contract.
- **Gaps:** None. Production source and user documentation were untouched.

### Group 2 Execution Review — 2026-07-15T18:01:03Z

- **Group/task:** Fork feature removal (`t_mrmc16u804908ed5`)
- **Scoped diff SHA-256:** `c0e5c487d53fed0551c223f65f2a303b3d99b8adcf1676de079bfb2dcdadea83`
- **Reviewer:** `/root/group2_execution_review`
- **Verdict:** `SHIP` after fix loop 2/2; independent DX/docs verdict also `SHIP`.
- **Validation:** Fork/overlay/fuse source and executable-test scans passed; legacy fork test is absent; removed-option regression `3 passed`; fixed retained inventory `66 passed`; full checkout suite `89 passed`; man page rendered without diagnostics; `git diff --check` passed.
- **Evidence:** Both flags and all parser/runtime/overlay/cleanup/resume machinery are removed; the three old spellings are rejected before subprocess or filesystem effects; live/module/packaged `bww` and `sandbox` help are byte-identical and accurately disclose scoped Claude projections; discard-only numeric baseline evidence remains.
- **Gaps:** None. No replacement fork abstraction or compatibility shim was introduced.

### Group 3 Execution Review — 2026-07-15T18:27:40Z

- **Group/task:** Policy and runtime projection core (`t_mrlopxe0715f17d1`)
- **Scoped content SHA-256:** `eec660c02af5a2a8e46f2b8fe378f8de17a2fe551289f88fb9f3af37d6a9f3ba`
- **Reviewer:** `/root/group3_execution_review`
- **Verdict:** `SHIP` after fix loop 2/2; independent architecture verdict also `SHIP`.
- **Validation:** Architecture mutation suite `13 passed`; focused Group 3 suite `62 passed`; full checkout suite `132 passed`; compileall and `git diff --check` passed.
- **Evidence:** Config-document identity and runtime planning are separately owned; planning is layer-driven and origin-independent; conflict computation is planner-owned; staging necessity derives from one intended-projection recipe; dependency and normalization gates cover ordinary aliases, finite dynamic/reflected forms, definition-time expressions, and transitive violations; runner is the sole planned planner consumer.
- **Gaps:** No blocking gaps. The architecture gate is intentionally finite rather than a hostile-code Python evaluator; unusual computed metaprogramming must be banned or mutation-tested if introduced.

### Group 4 Execution Review — 2026-07-15T18:47:26Z

- **Group/task:** Command staging and Claude projections (`t_mrlopxg330762ee0`)
- **Scoped content SHA-256:** `f200c389a9ea3a851246dad2bb801fb7381a650fdff7d0e09fe74af6da5e0e81`
- **Reviewer:** `/root/group4_execution_review`
- **Verdict:** `SHIP` after fix loop 1/2; independent security verdict also `SHIP`.
- **Validation:** Focused Group 4 suite `73 passed`; full checkout suite `190 passed`; architecture, compile, and diff checks passed.
- **Evidence:** Preview is effect-free; one staging lease realizes the exact recipe and rolls back/cleans idempotently; forged/traversal recipes fail before effects; direct Claude remains projection-only and preserves candidate-specific file types without writable scope widening.
- **Gaps:** No blocking gaps. Legacy usable-symlink following and the same-UID pathname-copy TOCTOU window are explicitly characterized compatibility risks, not silently strengthened claims.

### Group 5 Execution Review — 2026-07-15T18:47:00Z

- **Group/task:** Concrete bwrap plan and session (`t_mrlopxi8d44351cd`)
- **Scoped content SHA-256:** `73900963157afa5e8420a7f62d96b732bc8ce056ccdbe1999f6e1b7eec516cdc`
- **Reviewer:** `/root/group5_execution_review`
- **Verdict:** `SHIP` after fix loop 1/2; independent security verdict also `SHIP`.
- **Validation:** Focused Group 5 suite `49 passed`; full checkout suite `190 passed`; hostile-PATH and cleanup-fault probes plus diff checks passed.
- **Evidence:** Plans preserve exact shell-free argv and presentation; launch requires an explicit absolute executable; hostile PATH cannot substitute bwrap; normal exit/signal outcomes pass through; failed terminate/wait leaves close retryable and successful close idempotent.
- **Gaps:** None. Group 6/7 must resolve and supply the trusted absolute host bwrap helper; Group 5 intentionally performs no PATH lookup.

### Group 6 Execution Review — 2026-07-15T18:59:33Z

- **Group/task:** Run-session integration and safety activation (`t_mrlovzkld13cff17`)
- **Scoped content SHA-256:** `792bc61e5bdcb577b71d2cc79f89d7597e4383e9a4dca7c35c23c0224d5c0a6f`
- **Reviewer:** `/root/group6_execution_review`
- **Verdict:** `SHIP`; independent architecture and security verdicts also `SHIP`.
- **Validation:** Focused Group 6 suite `48 passed`; full checkout suite `206 passed`; expanded lifecycle/security probes and staged diff checks passed.
- **Evidence:** Dry-run is acquisition-free; execution records staging before child effects and closes backend before staging; normal exit/signal/notices pass through; primary failures survive cleanup failures; cleanup remains retryable/idempotent; helper resolution uses fixed or explicit absolute paths and never PATH; no generic backend/agent lease was introduced.
- **Gaps:** No blocking gaps. Pathname-only helper validation accepts usable symlinks and does not bind device/inode or verify ownership/ancestor permissions; current fixed root-owned system candidates make exposure low, and stronger binding is required before external helper selection is exposed.

### Group 3 Integration Handback Review — 2026-07-15T19:21:15Z

- **Group/task:** Policy and runtime projection core (`t_mrlopxe0715f17d1`)
- **Scoped staged-diff SHA-256:** `12efc11d090203f3c70241b45432a22992102420f57ae60415f645d6ae12ce6b`
- **Reviewer:** `/root/group3_destination_review`
- **Verdict:** `SHIP` after integration handback.
- **Validation:** Focused Group 3 suite `65 passed`; architecture gate `13 passed`; full checkout suite `213 passed`; compile and scoped diff checks passed; a real bubblewrap 0.9.0 symlinked-Cargo probe returned `0`.
- **Evidence:** Host sources and host coverage identities remain canonicalized; guest destinations and guest coverage identities remain lexical absolute paths; conflicts key on guest-visible destination; a canonical symlink target is mounted at the lexical `~/.cargo` destination advertised by sandbox `PATH`.
- **Gaps:** None.

### Group 6 Integration Handback Review — 2026-07-15T19:22:29Z

- **Group/task:** Run-session integration and safety activation (`t_mrlovzkld13cff17`)
- **Scoped content SHA-256:** `a15ddd1ad22eb57a8661484a1a1fcde6842beabd275b8fe35189e5793f3d74ce`
- **Reviewer:** `/root/group6_execution_review`
- **Verdict:** `SHIP` after fix loop 1/2; independent architecture/security review also returned `SHIP`.
- **Validation:** Focused Group 6 suite `52 passed`; full checkout suite `213 passed`; combined architecture/projection semantics `26 passed`; compile and diff checks passed; a real bubblewrap probe executed a tool through symlink-backed `~/.cargo/bin`.
- **Evidence:** `RunSession.from_environment` exclusively owns the raw environment snapshot, normalized/deduplicated toolchain and external-PATH projections, sandbox `PATH`, covered roots, and production planner; dry-run remains acquisition-free; hostile environment values cannot select bwrap; recorder/session substitution requires explicit `RunSessionDependencies` injection.
- **Gaps:** No blocking gaps. The existing pathname-only helper validation residual remains low while production candidates are fixed root-owned system paths; stronger inode/ownership binding is required before external helper selection is exposed.

### Group 7 Execution Review — 2026-07-15T19:43:04Z

- **Group/task:** CLI cutover and final gate (`t_mrlopxka910b4f46`)
- **Full staged diff SHA-256:** `37e1de62ba83aab8fbc5a905ff93711b0b19a8fdf2e6d213a545f81dfd3aa4f3`
- **Reviewers:** `/root/group7_execution_review`, `/root/group7_arch_security_review`, `/root/group7_qa_dx_review`
- **Verdict:** `SHIP` after fix loop 1/2 from all three independent reviews.
- **Validation:** Fixed retained inventory `66 passed`; removed-option contract `3 passed`; focused Group 7 gate `24 passed`; architecture/security/lifecycle gate `54 passed`; full checkout suite `223 passed` twice; built `bww` and `sandbox` each passed the 66-case retained inventory; real cleanup ran successfully; packaging, compile, manual rendering, forbidden scans, and staged diff checks passed.
- **Evidence:** The CLI delegates through `RunSession.from_environment` and owns no mount, helper lookup, staging, subprocess, Claude discovery, cleanup, or runtime-normalization machinery; dry-run is acquisition-free; the real cleanup test separates capability preflight from scenario failures; recursive qualified source discovery closes nested-module classifier escapes; CI selects Python 3.10–3.13 without bypassing the selected interpreter and pins new third-party actions to verified commit SHAs.
- **Gaps:** No blocking gaps. The inherited publish workflow's mutable actions remain unchanged and need separate release-chain hardening; fixed helper candidates remain pathname- rather than inode-bound; host environment/read-only credentials and documented config/symlink/staging compatibility risks remain intentionally visible inside the sandbox.

### Final Execution Review — 2026-07-15T19:48:14Z

- **Review context:** Independent whole-wish execution gate after all seven tasks reached `done`.
- **Reviewed staged bundle SHA-256:** `6048b2c396769b33acd25f1a2e1865f098015506e7f4621078cc52a692f59d36`
- **Reviewer:** `/root/wish_final_execution_gate`
- **Verdict:** `SHIP`; no critical, high, or medium gaps.
- **Validation:** Governing design digest verified; fixed retained inventory `66 passed`; removed-option contract `3 passed`; full checkout suite `223 passed` twice; architecture/CI/CLI/docs/packaging/real-cleanup/lifecycle gate `34 passed`; fresh installed `bww` and `sandbox` each passed the 66-case retained inventory; compile, manual rendering, staged diff, action-pin provenance, and secret scans passed.
- **Evidence:** Fork/fuse/overlay/resume code and user interface are absent; Python 3.10–3.13 CI uses the selected interpreter; the CLI remains thin under recursive architecture enforcement; dry-run acquires nothing; real bubblewrap cleanup ran without skipping; no runtime dependency or implementation scope creep was introduced.
- **Gaps:** Only documented low residuals remain: fixed bwrap helpers are pathname- rather than inode-bound, and the unchanged publish workflow still uses mutable action references.

### Local Delivery — 2026-07-16

- **Authorization:** The user authorized committing and integrating the reviewed bundle into local `main`.
- **Workflow note:** This repository is currently developed locally without pull requests. Reviewed wishes may be committed directly to `main` when the user explicitly authorizes integration.
- **Lifecycle:** Required execution review and QA gates passed before the direct-main commit, so this wish transitions to `SHIPPED` with that integration.

---

## Files to Create/Modify

```text
README.md
bww.1
pyproject.toml
.github/workflows/tests.yml
src/bwrapwrap/cli.py
src/bwrapwrap/config.py
src/bwrapwrap/errors.py
src/bwrapwrap/models.py
src/bwrapwrap/projections.py
src/bwrapwrap/preparation.py
src/bwrapwrap/claude.py
src/bwrapwrap/bwrap_backend.py
src/bwrapwrap/runner.py
tests/conftest.py
tests/characterization/
tests/unit/
tests/contract/
tests/test_architecture.py
tests/test_packaging.py
tests/test_cli.py
tests/test_dry_run.py
tests/test_fork.py (delete)
tests/test_integration.py
tests/test_removed_options.py
tests/test_userbinds.py
```
