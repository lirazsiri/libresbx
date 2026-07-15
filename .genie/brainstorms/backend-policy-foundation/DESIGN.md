# Design: Backend Policy Foundation

| Field | Value |
|-------|-------|
| **Slug** | `backend-policy-foundation` |
| **Date** | 2026-07-15 |
| **WRS** | 100/100 |

## Problem

The current single-module CLI interleaves parsing, path normalization, agent state, mount policy, bwrap rendering, execution, and cleanup, so adding a second isolation backend would duplicate security-sensitive decisions and risk changing the established interface. A behavior-preserving internal foundation is required before any KVM runtime code can be reviewed safely.

## Scope

### IN

- Characterize the current CLI/config, generated bwrap argv, command resolution/staging, supported Claude direct behavior, cleanup, stdout/stderr, and exit semantics before refactoring; record full, fork-only, and fixed retained-legacy test inventories separately.
- Introduce immutable stdlib models for invocation data, isolation policy, projection intents with current-behavior origin/layer metadata, validated projection plans, command-staging recipes/leases, exact bwrap launch plans, and normal command outcomes.
- Keep config document path identity/deduplication inside a config store; introduce one runtime projection planner that owns source/destination normalization, coverage, conflict/missing/hidden semantics, and generic ordered-layer application.
- Move supported Claude detection, project-path encoding, and direct project-state discovery into a pure Claude projection producer that contributes intents without acquiring resources or emitting bwrap arguments.
- Move command resolution and executable staging into a command preparer that returns a rewritten invocation, projection intent/recipe, and lease without duplicating projection coverage rules.
- Move exact bwrap argv construction into a concrete `BwrapPlan`, exact current dry-run formatting into a separate presenter, and child execution/outcome into a concrete `BwrapSession`.
- Add an application-level run session above pure projection producers, command staging, and the backend to acquire the concrete staging lease, open/wait the bwrap session, and close backend then staging in reverse order.
- Replace helper-level print/`sys.exit` branches with the smallest structured domain failure carrying existing message/stream/exit behavior, adding narrower variants only where current handling requires them.
- Deliberately fix one unsafe side effect while preserving every other supported public behavior: dry-run acquires no staging or preparation resources.
- Remove the unused experimental `--fork` and `--fork-cleanup` feature completely: parser state, help/examples, overlay setup/cleanup, resume notices, optional `fuse-overlayfs` guidance, user documentation, and legacy fork behavior tests; retain only a small rejection regression for the old spellings.
- Keep `src/bwrapwrap/cli.py` as thin orchestration/presentation and split capability-owned modules before any one new module becomes another monolith.
- Add unit and contract tests for the new boundaries plus parity fixtures that prove representative generated argv and observable behavior remain unchanged.
- Preserve Python 3.10+, the zero-runtime-dependency package, both console entry points, and explicit capability skips for retained integration tests.

### OUT

- QEMU, KVM, guest images/controllers/protocols, virtio-fs, passt, EROFS, VM caches, or any new external/runtime dependency.
- `--kvm`, `--backend`, backend config directives, host policy approval, or any other user-visible flag/directive.
- Changing the authority of `.bwrapwrap`; origin/layer data preserves current merge/order behavior but host approval remains for the KVM runtime wish.
- Codex detection/state/auth, new Claude credential rules, environment filtering, or keyring handling.
- Any replacement for, migration path for, or new implementation of the removed fork experiment.
- Workspace-provider/Git clone/export abstractions, isolated branches, or host import behavior.
- Rewriting the CLI with argparse/click, changing packaging, or opportunistic feature work.

## Approach

Build characterization tests first, remove the discarded experiment, then move one retained responsibility at a time behind deep internal interfaces:

1. **Characterize, then delete fork:** pin the baseline to the checkout, record full/fork-only/retained inventories, then remove both flags, parser/runtime overlay code, user documentation, optional dependency guidance, and legacy tests before new interfaces are introduced. A small regression contract may name the old spellings only to prove they are rejected as ordinary unknown options before resource activity.
2. **Invocation and policy:** invocation carries exact argv/cwd and the current live-environment inheritance contract, including when `HOME`/`PATH` overrides are read. Isolation policy carries network, ptrace, hidden paths, and projection intents. Backend choice is not introduced.
3. **Config and runtime paths:** the config store alone owns document-relative normalization used to load/save/deduplicate `.bwrapwrap`. Runtime producers emit source, destination, mode, required/existence behavior, precedence layer, and structured origin (kind plus optional CLI position or config file/line). The projection planner applies generic runtime normalization, coverage, conflicts, missing/hidden behavior, and layer order; it never branches on producer names.
4. **Pure Claude projections; concrete staging lease:** the Claude adapter deterministically selects existing direct project-state paths and emits projection intents with no acquire/close surface. The command preparer previews resolution/staging and acquires only the concrete staging recipe needed for execution. Dry-run renders intended projections without acquisition.
5. **Exact bwrap plan and presentation:** `BwrapPlan.argv` is exact executable data. A separate concrete dry-run formatter reproduces the current joined-argv text; no new redacted/diagnostic format is introduced here.
6. **Concrete sessions and composition:** `BwrapSession` owns only the child bwrap process and returns `CommandOutcome(exit_code/signal)` for normal workload completion. An application `RunSession` owns the concrete command-staging lease and reverse-order idempotent rollback/close; Claude has no lease and bwrap has no agent knowledge.
7. **Minimal structured failures:** infrastructure failures carry the current message, output stream, and exit semantics. Workload nonzero/signal outcomes are not failures. Existing cleanup suppression remains compatible except the explicitly authorized dry-run correction.

The module names are implementation choices, but ownership is not: config document identity stays in the config store; runtime projection semantics stay in the projection planner; command staging owns the only preparation recipe/lease; supported direct Claude state is a pure projection producer; bwrap syntax stays in the concrete bwrap plan; and the application run session owns staging/backend cleanup. No fork-shaped interface and no generic backend protocol is frozen before a KVM consumer exists.

Alternatives rejected:

- **Add KVM branches inside `main()`:** fastest prototype, but duplicates policy/config/path decisions already interleaved in a roughly 500-line entry module.
- **Create one large sandbox-spec object and two renderers:** moves the monolith into a god object mixing orchestration, agent state, policy, and lifecycle.
- **Introduce the full future provider/session/image architecture now:** speculative without a second backend and too large for a behavior-preserving foundation.
- **Rewrite the CLI around a framework:** adds dependencies and behavior risk unrelated to the required seam.
- **Retain the unused fork flags as a legacy branch:** keeps confusing UI and obsolete overlay machinery alive, and would pressure future backends to emulate an experiment with no active user need.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Preserve supported behavior, remove the fork experiment, and authorize the dry-run correction | Config and normal argv/output/exit behavior stay stable; dry-run becomes acquisition-free; the two unused fork flags disappear. |
| 2 | Characterization tests precede moves | Current quirks are part of the compatibility surface until a later wish explicitly changes them. |
| 3 | Composed immutable models, not one spec object | Invocation, policy, projection, and lifecycle change for different reasons. |
| 4 | One projection planner | Centralizes the highest-risk path/precedence rules and prevents backend drift. |
| 5 | Runtime intents carry layer plus structured origin | Layer drives current order; origin makes current merge/order fixtures diagnosable without controlling planner logic. |
| 6 | Claude adapter is a pure projection producer | Direct Claude support discovers existing paths but acquires nothing after fork removal, so a lease would be speculative. |
| 7 | Concrete bwrap plan/session; application owns the staging lease | Avoids freezing a generic backend API and prevents bwrap/Claude reverse dependencies. |
| 8 | Minimal structured failure, one CLI mapper | Makes modules testable without a speculative taxonomy; workload exits remain normal outcomes. |
| 9 | Standard library only | Preserves the package's current runtime footprint. |
| 10 | Delay workspace and VM-specific interfaces | Avoids shallow abstractions until a real second implementation defines the contract. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Mount ordering or coverage changes | High | Golden argv fixtures for default, PATH/toolchain, explicit bind, config, hidden file, Claude, and staging cases before refactor. |
| 2 | Argument/config precedence or output changes | High | Black-box characterization of flags, negations, save/amend, errors, help, stdout/stderr, and exit codes. |
| 3 | Staging resources leak or are removed incorrectly | High | Lease fault-injection tests for every retained acquisition point and idempotent double-close. |
| 4 | Real user Claude state is touched by tests | High | Redirect HOME/PATH into temporary fixtures and use fake subprocess runners; retain separately gated real bwrap/Claude integration coverage. |
| 5 | Models become a disguised monolith | Medium | Separate invocation, policy, projection, plan, and lease types; reject fields without an owning consumer in this wish. |
| 6 | Extra indirection makes a small codebase harder to read | Medium | Prefer a few capability-owned deep modules, no pass-through wrapper layers, and architecture assertions based on dependency direction. |
| 7 | Existing repository config can still widen access | Medium | Preserve behavior deliberately, record origin now, and make host-approval enforcement a blocking criterion of the KVM runtime wish. |
| 8 | Current tests depend on an installed `bww` instead of the checkout | Medium | Ensure fixtures invoke the checkout module/entry path deterministically before using results as parity evidence. |
| 9 | Environment is captured at a different phase | High | Characterize live inheritance timing, `HOME`, `PATH`, absent variables, and mutations between recipe/planning and child execution. |
| 10 | The dry-run fix is mistaken for a refactor regression | Medium | Name it as an authorized observable change and give it a before/after regression fixture. |
| 11 | Removing fork surprises a latent user | Medium | Remove the flags, code, tests, and user-guide instructions together; keep only a small regression assertion for the old spellings and the wish/release record, with no compatibility shim. |

Assumptions: current supported behavior except the named dry-run correction and deliberate fork-feature removal is the compatibility baseline; no fork migration is required because the experiment is unused; Python 3.10 dataclasses are sufficient; console entry points are the supported public API while inexpensive helper re-exports may be retained; and KVM work will consume the resulting policy/projection boundary in the next wish.

## Success Criteria

- [ ] The pre-refactor characterization suite records representative bwrap argv/order and black-box behavior for default execution, network/ptrace overrides, explicit/config binds, save/amend, hidden `.bwrapwrap`, PATH/toolchain/staging, supported Claude direct state, cleanup, dry-run, missing commands, and helper failures.
- [ ] All tests deterministically invoke the checkout with `PYTHONPATH=src`/module execution; a temporary-venv install smoke-tests both `bww` and `sandbox` entry points. Evidence separately records the full baseline (`67 passed, 4 skipped`), fork-only contribution (`1 passed, 4 skipped`), fixed retained-legacy baseline/final (`66 passed`), and growing total-suite counts.
- [ ] Each planned projection includes source, destination, mode, required/existence behavior, explicit precedence layer, and structured origin kind/location in deterministic order; planner logic is generic and does not branch on origin kind.
- [ ] Tests prove the config store alone owns save/amend document identity, while the projection planner alone owns runtime normalization/coverage/conflict/missing/hidden semantics; overlapping, missing, hidden, and already-covered inputs retain current behavior.
- [ ] Golden tests capture token arrays at the subprocess boundary and show equivalent bwrap argv for every characterized case, including order, duplicates, and whitespace-bearing paths; dry-run text separately remains compatible.
- [ ] Supported Claude direct fixtures produce the same selected current-project paths and non-Claude no-op behavior without touching real user state; the adapter exposes no recipe, acquisition, lease, close, fork, or overlay concept.
- [ ] Dry-run creates no staging/preparation directory, copies no file, invokes no helper/command subprocess, and leaves no artifact; this named correction has a regression test against the pre-refactor behavior.
- [ ] Fault-injection tests cover staging directory/copy/chmod, child start/wait, and cleanup—including failure between an effect and lease registration—and prove reverse-order rollback/idempotent close without adding fork or overlay machinery.
- [ ] Minimal structured failures preserve existing messages, stdout/stderr placement, and exit codes; normal command nonzero/signal outcomes pass through unchanged, and suppressed cleanup behavior is characterized.
- [ ] Environment tests cover inheritance timing, `HOME`, `PATH`, absent variables, and a variable changed between recipe creation and child execution.
- [ ] `--fork`, `--fork-cleanup`, fork parser/runtime state, resume output, Claude overlay machinery, optional `fuse-overlayfs` guidance, and legacy fork behavior tests are absent from retained source/help/user documentation; a small removal-contract test covers `--fork`, `--fork=name`, and `--fork-cleanup` as ordinary unknown options rejected before resource activity, and no fork execution path remains.
- [ ] `cli.py` contains orchestration and presentation only; it does not construct mount arguments, normalize projection paths, discover supported direct Claude state, call helpers directly, or perform backend cleanup.
- [ ] No new runtime dependency, console entry point, public flag/directive/default, README claim, or man-page interface change is introduced beyond the documented dry-run correction and fork-feature removal.
- [ ] A stdlib-AST architecture test classifies every source module, rejects direct/transitive Claude↔bwrap and domain→CLI imports, confines runtime path-normalization/coverage calls to the planner allowlist and config document normalization to the config-store allowlist, and fails on unclassified modules.

## Next Step

After an independent design review returns SHIP, persist the evidence below and verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `4c45f91b5d9ba648745275ee3fb94661877319f4de0ea8e890d78fcac6b58a38`
- **Reviewer:** /root/fork_removal_design_review
- **Reviewed at:** 2026-07-15T17:02:26.000Z
<!-- genie-design-review:end -->
