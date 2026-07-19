# Wish: Configurable Sandbox Keep-Alive

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `configurable-sandbox-keep-alive` |
| **Date** | 2026-07-19 |
| **Author** | Codex |
| **Appetite** | small |
| **Branch** | `wish/configurable-sandbox-keep-alive` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Add a host-side lifecycle policy that keeps persistent KVM sandboxes running by
default, matching Docker SBX, while allowing users to opt into stopping them
after each attached workload exits. The policy inherits from user-global config
to project config, remains outside templates, and never contributes to sandbox
identity.

## Scope

### IN

- Parse `autostop` as a host configuration directive, with keep-alive as the absent/default behavior; load user-global configuration first and then project configuration so either level can enable it.
- Accept `--autostop` for one invocation and persist it to the existing project-level config path when combined with `--save`.
- After workload completion and required private-workspace synchronization, stop the persistent Microsandbox when the effective policy is `autostop`, preserving the workload exit result unless stopping fails.
- Document configuration, precedence, default behavior, persistence, and the explicit exclusion from template and identity inputs.
- Add focused config, CLI/session, dry-run, documentation, and identity regression coverage.

### OUT

- Removing sandboxes, changing Microsandbox persistence semantics, or terminating arbitrary background processes separately from stopping the VM.
- Adding the lifecycle policy to environment templates, template hashes, `MicrosandboxPlan`, sandbox labels, or sandbox identity/fingerprint inputs.
- Changing bubblewrap lifecycle or adding an idle timeout, daemon, scheduler, or recovery subsystem.
- Automatically migrating or rewriting existing global configuration files.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Keep-alive remains the default. | This matches Docker SBX and preserves current persistent/reconnect behavior. |
| 2 | Expose exactly one opt-in spelling, `autostop` in config and `--autostop` on the CLI; absence means keep-alive. | The action-oriented name is clear, and a user-global opt-in is intentionally global rather than project-negatable. |
| 3 | Merge the host-only boolean global-first then project, and resolve CLI `--autostop` over the merged value; never add it to `MicrosandboxPlan`. | This follows the existing config/load/save model while keeping a lifecycle-only setting outside guest identity. |
| 4 | CLI orchestration owns the sequence: execute the workload, perform the existing private-workspace synchronization attempt, then call an explicit session/backend stop operation in finalization when effective `autostop` is enabled. | Stopping earlier would force synchronization to restart the VM; an explicit provider-adapter method keeps provider command construction within the existing backend without making policy part of the plan. |
| 5 | `--autostop --save` writes `autostop` through the existing `ConfigStore.amend()` project path; global configuration remains manually user-owned. | This matches all existing saved options and ensures `--save` never mutates the user-global file. |
| 6 | Preserve existing workload/synchronization precedence, but make any requested stop failure an infrastructure failure and include all earlier failure context. | Users must not be told autostop succeeded when it did not; deterministic combined diagnostics retain the workload status and synchronization failure details needed to debug. |

## Simplicity Case

- **Simplest complete design:** Add one boolean config directive/CLI flag to the existing parser and global-first/project-second merge, save it through the existing project amendment path, and conditionally call one explicit `MicrosandboxSession.stop()` provider adapter after the existing synchronization attempt.
- **Added machinery:** One config field/directive, one CLI/save field, and one conditional provider call; each directly serves the requested global, per-project, and invocation lifecycle control.
- **Deferred until measured:** Additional CLI flags, idle timeouts, signal-specific behavior, background lifecycle management, and retry policies remain deferred until a concrete user requirement demonstrates need.
- **Complexity removed:** No template changes, new persistence format, fingerprint version, runtime labels, daemon, scheduler, or sandbox recreation path.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] With no lifecycle directive, a completed KVM workload leaves its persistent sandbox running and reusable.
- [ ] `autostop` in user-global config stops the sandbox after workload completion for every project, and project config is loaded afterward without disabling it.
- [ ] Project `autostop` enables stopping when the global file omits it; repeated directives are idempotent.
- [ ] `--autostop` enables stopping for one invocation, and `--autostop --save` writes `autostop` only to the current project's encoded config path.
- [ ] Autostop occurs after private-workspace synchronization and preserves the workload exit status when stopping succeeds.
- [ ] Outcome precedence matches the explicit matrix: workload success + sync failure returns the sync infrastructure failure; workload failure + sync failure preserves the workload status and reports sync as secondary; with either prior outcome, stop success changes nothing and stop failure returns an infrastructure failure whose diagnostic includes any workload status and synchronization failure.
- [ ] Toggling only this policy produces the same `MicrosandboxPlan.identity`, sandbox name, create arguments, and template identity.
- [ ] Templates cannot contain the lifecycle directive, and documentation identifies this as host configuration rather than template syntax.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — stateful lifecycle behavior (+2) and cross-layer config/CLI/backend change (+1) | engineer-standard / high | Implement, document, and validate the narrowly scoped lifecycle policy. |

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

### Group 1: Add host-configured autostop lifecycle

**Goal:** Let global and project host configuration control whether a reusable KVM sandbox is stopped after a session without changing sandbox identity.

**Deliverables:**
1. Boolean config parsing/merging for `autostop`, defaulting to keep-alive and loading global before project.
2. CLI-owned lifecycle ordering plus an explicit backend session stop adapter that conditionally stops after execution and the private-workspace synchronization attempt.
3. CLI parsing and project-level `--save` support plus focused regression tests proving precedence, ordering, failure behavior, default compatibility, and identity independence.
4. README, installed man page, and CLI/config help updates describing the setting.

**Acceptance Criteria:**
- [ ] All wish success criteria have deterministic automated coverage where applicable.
- [ ] Existing KVM persistence, stop/rm lifecycle, template, and configuration tests continue to pass.
- [ ] Production changes remain within existing config, CLI orchestration, and Microsandbox adapter modules.
- [ ] Tests cover every workload/synchronization/stop success-failure combination in the documented outcome matrix.

**Validation:**
```bash
pytest -q tests/unit/test_config.py tests/unit/test_microsandbox_backend.py tests/test_cli.py tests/test_cli_contract.py tests/test_docs.py
```

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] Default sessions remain running and reconnect without sandbox recreation.
- [ ] Effective `autostop` sessions stop only after workload and synchronization work finishes.
- [ ] Switching between lifecycle policies reuses the exact same sandbox identity.
- [ ] Global/project resolution and malformed directive/value inputs produce deterministic behavior and diagnostics.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Stop timing could interfere with private Git return. | High | Make CLI the ordering owner, invoke the backend stop adapter after every synchronization attempt, and assert provider-call ordering. |
| A lifecycle-only field could accidentally enter identity serialization. | Medium | Keep it out of `MicrosandboxPlan` and add an identity/create-argv regression test. |
| Users may expect a project to negate a global opt-in. | Low | Document that user-global `autostop` intentionally applies to every project; omit an inverse until a concrete need is requested. |
| Stop failure could obscure a nonzero workload result. | Medium | A stop failure deterministically wins the exit code as infrastructure failure while its diagnostic includes the workload status and any synchronization failure. |

---

## Review Results

### 2026-07-19T02:32:08Z — Plan review

- **Context:** Revised Genie plan review with questioner lens
- **Target SHA-256:** `c3b8f94d2c3621d011762a3c225f3151ec4e176415706f2afaaefcc52b697420`
- **Repository commit:** `f8277236c7f2120e4fa200fd4259b27818d450b8`
- **Verdict:** SHIP
- **Evidence:** Problem, scope, dependencies, acceptance criteria, validation, lifecycle ordering, one-way global/project resolution, project-level save behavior, deterministic failure precedence, identity exclusion, and repository constraints passed review. No CRITICAL or HIGH gaps.
- **Environment note:** Direct `pytest` was unavailable during plan review; a prior dependency setup attempt failed for lack of disk space. Execution validation remains required.

### 2026-07-19T02:34:05Z — Naming correction review

- **Context:** Public configuration spelling changed by user from hyphenated `autostop` wording to the exact `autostop` / `--autostop` interface now recorded throughout this wish.
- **Target SHA-256:** `5276694937b0128ada95fced04455a8ef5f718797a552f0454e53c45a725900d`
- **Repository commit:** `124b89fd3f6cfe92fd8c837dacd9eab1ec6ab1bf`
- **Verdict:** SHIP
- **Evidence:** Scope, decisions, success criteria, execution, QA, risk, save, test, and documentation obligations consistently use `autostop` and `--autostop`; no stale competing directive remains and keep-alive is only the default behavior. No gaps.

### 2026-07-19T02:41:29Z — Execution review, candidate `663cab6`

- **Verdict:** FIX-FIRST
- **Validation:** Supported equivalent of the five-file wish suite passed (`254 passed`); `git diff --check` passed; detached review tree was clean.
- **HIGH:** The outcome-matrix test covered five of eight workload/synchronization/stop combinations; add the three missing rows and diagnostic assertions.
- **LOW:** Restore the unrelated help-text deletion of “and commands.”
- **Fix route:** Bounded loop 1 in the existing group lane; task remains in progress.

### 2026-07-19T02:45:27Z — Execution re-review, candidate `b83fb52`

- **Verdict:** SHIP
- **Validation:** Supported five-file suite passed (`257 passed in 1.83s`); `git diff --check` passed; exact detached review tree was clean.
- **Evidence:** All eight workload × synchronization × stop outcomes are covered; original help wording is restored; configuration resolution, project-only save, stop ordering/failure precedence, provider stop semantics, and identity/template exclusions satisfy the wish. No gaps remain.

### 2026-07-19 — Integrated validation

- **Focused wish gate:** `257 passed in 1.67s` on the merged integration branch.
- **Full suite audit:** Reached `254 passed` before the first failure in `tests/test_integration.py::TestBasicExecution::test_echo`; the installed bubblewrap environment lacks host path `/etc/fonts`, producing `bwrap: Can't find source path /etc/fonts`. This is unrelated to the KVM autostop diff and occurs in a `--no-kvm` integration test.
- **Mainline audit:** Local `main` remains at the plan base `f827723`; no rebase is required before fast-forward.

---

## Files to Create/Modify

```
src/libresbx/config.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
tests/unit/test_config.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
README.md
sbx.1
```
