# Wish: Remove the Bubblewrap backend

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `remove-bubblewrap-backend` |
| **Date** | 2026-07-18 |
| **Author** | Codex + user |
| **Appetite** | medium |
| **Branch** | `wish/remove-bubblewrap-backend` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Make LibreSBX a Microsandbox/KVM-only product by deleting the deliberate,
opt-in Bubblewrap execution path and its public selection surface. This is a
product and threat-model simplification, not remediation of a fail-open bug:
hosts without usable Microsandbox/KVM must receive the existing provider
failure, and LibreSBX must never fall back to direct host execution or a weaker
isolation backend.

## Scope

### IN

- Remove the `--no-kvm`, `--ptrace`, and `--no-ptrace` CLI options and reject
  their old spellings through the ordinary unknown-option path before runtime
  acquisition.
- Remove the `bwrap` configuration directive, backend-selection state,
  Bubblewrap planning/session code, and the proven Bubblewrap-only dependency
  closure (`runner`, `preparation`, and `projections`, plus exclusive Claude and
  model types), including the obsolete no-op `kvm` config assertion.
- Simplify help, README, manual, packaging contracts, architecture rules, and
  tests so the supported runtime is unambiguously Microsandbox/KVM.
- Preserve Microsandbox executable discovery and provider-error surfacing,
  dry-run acquisition safety, command exit/signal behavior, configuration
  precedence, templates, mounts, and lifecycle commands present at execution
  base `2d3ae83`.

### OUT

- No replacement fallback backend, direct-host execution mode, container
  runtime, custom VMM, or compatibility shim for Bubblewrap.
- No unrelated Microsandbox features, CLI redesign, configuration migration
  framework, packaging migration, or optimization work.
- No home-grown `/dev/kvm` probe or replacement for `msb doctor`; runtime
  capability diagnosis remains owned by Microsandbox.
- No removal of generic policy, projection, command-staging, or error models
  still consumed by the Microsandbox path.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | KVM is the only execution backend | It is the product's current default and the only backend that satisfies the hardware-isolation promise. |
| 2 | Fail closed when KVM or Microsandbox is unavailable | Replacing hardware isolation silently would violate the user's threat model. |
| 3 | Delete `bwrap` selection syntax instead of deprecating it indefinitely | The project is pre-1.0, the user explicitly chose removal, and retaining dead syntax preserves the conceptual cost. |
| 4 | Expose no backend selector or assertion | The sole runtime needs no selection surface; `kvm`, `bwrap`, and Bubblewrap-only policy controls must all fail instead of implying a choice. |
| 5 | Delete the proven Bubblewrap-only dependency closure | `runner` is the sole production consumer of `preparation`, `projections`, and the Claude projection producer; conditional retention would leave dead architecture. |
| 6 | Implement in parallel from base `2d3ae83` | The user explicitly chose parallel progress. Keep the removal isolated and validated against this committed mainline base; resolve overlap only during later integration after Git-return lands. |

## Simplicity Case

- **Simplest complete design:** one CLI path always plans and executes through
  the existing Microsandbox adapter; missing executables and provider failures
  return nonzero without executing the workload on the host.
- **Added machinery:** none. A small removal-contract test is retained for the
  deleted flags so they cannot accidentally become workload arguments.
- **Deferred until measured:** alternative host support remains out of scope
  unless a concrete supported user story requires LibreSBX on machines without
  KVM.
- **Complexity removed:** one backend implementation, one application lifecycle,
  backend selection in CLI/config, ptrace-only policy, separate dry-run output,
  shared-kernel threat-model documentation, and their associated tests.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] Every supported run routes through Microsandbox; no Bubblewrap or direct
  host subprocess path, import, executable discovery, or backend branch remains.
- [x] `--kvm`, `--no-kvm`, `--bwrap`, `--ptrace`, and `--no-ptrace`, including
  value forms, fail before config/provider activity; the same strings after `--`
  remain workload arguments; `kvm`, `bwrap`, and `ptrace` config directives fail
  with path/line-aware invalid-configuration errors.
- [x] Missing/non-executable Microsandbox and provider-reported KVM failures
  return nonzero, surface the existing discovery/provider diagnostic, and never
  launch the requested command directly on the host.
- [x] Public help, README, manual, configuration docs, and package smoke tests
  describe one KVM backend consistently.
- [x] The complete automated suite and offline built-wheel smoke tests pass on
  the isolated removal branch; wheel metadata, both installed entry-point help
  outputs, and installed manuals consistently describe KVM as the sole runtime.
- [x] Later integration onto Git-return is explicitly deferred: no claim of
  compatibility with that unmerged branch is made by this execution group.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — cross-cutting public-contract deletion, current branch overlap, and branch-local full validation | `engineer-standard` / high | Delete Bubblewrap coherently, simplify the surviving KVM path, update all contracts, and run the branch-local full gate. |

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

### Group 1: KVM-only runtime and public contract

**Goal:** Remove the Bubblewrap backend and leave one complete, fail-closed
Microsandbox/KVM execution path.

**Deliverables:**
1. Delete `bwrap_backend.py`, `runner.py`, `preparation.py`, and `projections.py`;
   remove the exclusive Claude producer/model types and backend/ptrace selection
   from CLI parsing, configuration, compatibility routing, dependency injection,
   architecture rules, and runtime orchestration.
2. Update documentation and tests, retaining focused removal contracts and
   proving missing KVM prerequisites cannot execute the workload on the host.
3. Validate source, package, docs, CI, and real-test skip behavior on the
   isolated branch rebased to execution base `2d3ae83`. Preserve a clean commit
   for later rebase and conflict resolution; do not merge the sibling Git-return
   branch here.

**Acceptance Criteria:**
- [x] `bwrap_backend.py`, `runner.py`, `preparation.py`, `projections.py`, and
  their exclusive types/tests are absent, with no production import or
  subprocess reference to Bubblewrap.
- [x] The CLI and config expose no alternative-backend selector or ptrace
  policy or backend assertion; old CLI backend/ptrace flags fail before provider
  activity, and `kvm`/`bwrap`/`ptrace` config directives fail rather than being
  ignored.
- [x] Microsandbox dry-run, execution, lifecycle, templates, configuration,
  mounts, and credentials present at execution base `2d3ae83` retain their tests
  and pass.
- [x] README, manual, wheel metadata, and both installed entry-point help outputs
  positively identify Microsandbox/KVM as the sole runtime and contain no claim
  that Bubblewrap or `--no-kvm` is supported.

**Validation:**
```bash
if rg -n -i -- 'bubblewrap|bwrap|--no-kvm|--ptrace|--no-ptrace' src/libresbx README.md sbx.1 pyproject.toml .github; then exit 1; fi
PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] `sbx --dry-run true` renders a Microsandbox plan without creating or
  starting a sandbox.
- [x] A normal KVM run and the supported lifecycle commands preserve workload
  outcomes and managed-sandbox identity.
- [x] With a hostile workload executable isolated in `PATH`, both missing `msb`
  and a fake `msb` reporting KVM/capability denial return nonzero, surface the
  existing failure, leave the workload marker absent, and make only the expected
  provider calls; no additional KVM detector is introduced.
- [x] Legacy flags are rejected through shorthand and `sbx run`, including
  value forms, before config/provider activity; after `--` they remain ordinary
  workload arguments. Global and project `kvm`/`bwrap`/`ptrace` directives all
  fail with path/line context.
- [x] The offline wheel contains no deleted backend/orchestration modules; its
  metadata and both installed entry-point help outputs are KVM-only, and the
  installed manual matches the source manual.
- [x] The wish is not marked `SHIPPED` from branch-local validation alone;
  later integration must preserve the Git-return safety contract, resolve the
  known overlapping files, and rerun affected and full checks.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Git-return changes overlap the same public surface | High | User explicitly accepted parallel implementation; keep a clean isolated commit and defer rebase/conflict resolution plus full revalidation to integration. |
| Existing pre-1.0 users rely on `--no-kvm` | Medium | Record the breaking removal in this wish and commit history; old spellings fail deterministically instead of selecting a weaker backend. |
| Shared code is mistaken for Bubblewrap-only code | Medium | Trace imports from the KVM entry path and delete only modules with no surviving consumer. |
| Test environments lack `/dev/kvm` | Low | Keep deterministic fake-provider coverage and explicit real-test skips; do not retain a production backend for test convenience. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-18T16:18:40Z

- **Context:** mandatory read-only Genie plan review
- **Base `main`:** `f015d5b8b3bf94e89afa80339ace25d44d38c24d`
- **Reviewed SHA-256:** `50f7924b65cea922ea2a6ca75c539ead10911820d8cb45d68f98c4e816b2ef40`
- **Dependency inspected:** `wish/kvm-host-mediated-git-return` at `6e6eaf532c47649cd1063e08fcaed1419663edd6`
- **Commands/evidence:** inspected the wish, `AGENTS.md`, source/import graph,
  tests, packaging, CI, and dependency candidate; confirmed dependency
  sequencing, no bespoke KVM preflight, consistent migration behavior, the
  proven deletion closure, hostile-workload fail-closed coverage, legacy
  grammar boundaries, and CI/wheel/manual coverage.
- **Baseline attempt:** `582 passed, 3 skipped, 7 failed`; the seven failures
  were existing environment-specific Bubblewrap `/etc/fonts` assumptions and
  unavailable Python 3.14 `ensurepip`, not plan defects or implementation
  validation.
- **Severity-tagged gaps:** none.
- **Verdict:** **SHIP** — approved for execution after
  `kvm-host-mediated-git-return` is integrated into `main`.

### User sequencing amendment — 2026-07-18

- The user explicitly directed implementation to start in parallel and accepted
  that Git-return overlap will be resolved later.
- This changes the dependency DAG and invalidates the preceding plan approval.
- Status returned to `DRAFT` pending a fresh plan review of the parallel lane.

### Parallel plan re-review — 2026-07-18T16:34:37Z

- **Context:** mandatory read-only Genie plan re-review
- **Target commit:** `c581574f80400347f5010d3da6add4d898d6fe53`
- **Reviewed SHA-256:** `3a4c425e90122142c59d060ef8cfac154745322f4ec703eeefdd723a1cfb2cca`
- **Base and merge-base:** `2d3ae83fb104dfa0e28ed187360b6c7881c1849b`
- **Evidence:** verified clean worktree, complete wish, amendment diff,
  repository guidance, CLI/config routing, packaging, CI, documentation,
  deletion/import surface, branch-local criteria, and deferred Git-return
  integration responsibility.
- **Prior gaps:** stale execution base and impossible branch-local Git-return
  criteria are fixed.
- **Severity-tagged gaps:** none.
- **Verdict:** **SHIP** — approved for isolated parallel implementation.

### Group 1 execution review — 2026-07-18T17:15:52Z

- **Reviewed commit:** `e73d9f6f09f08219b04c789b7c36e64c2c941a60`
- **Context:** detached, clean, read-only worktree; reviewer was not the
  engineer or fixer.
- **Fix loop:** 1/3. The initial candidate was FIX-FIRST because the declared
  test extra omitted `setuptools`, which its packaging test imports. The fixer
  added the dependency and closed all tagged QA/architecture/editorial gaps.
- **Validation:** clean Python 3.13 `.[test]` install; full suite `431 passed,
  2 skipped`; offline wheel/installed-entry-point gate `3 passed`; forbidden
  term scan, `compileall`, and `git diff --check` passed. Both skips are explicit
  real-Microsandbox opt-ins.
- **Security/quality evidence:** missing/non-executable provider and provider KVM
  denial never execute the hostile host workload; exact provider calls are
  bounded; legacy flags/config directives fail before provider activity; only
  `microsandbox_backend.py` owns production subprocess execution; wheel and CI
  contain no deleted backend.
- **Scope:** Git-return integration was intentionally not assessed and remains
  deferred to later conflict resolution and combined validation.
- **Severity-tagged gaps:** none. One LOW editorial observation remains:
  “By default”/“Microsandbox mode” faintly imply alternatives despite the rest
  of the public contract being unambiguously KVM-only.
- **Execution verdict:** **SHIP**.
- **QA verdict:** **SHIP**.
- **Quality verdict:** **SHIP**.

### Group 1 integrated validation — 2026-07-18

- **Integrated commit:** `a3c6356` contains reviewed group tip `e73d9f6`.
- **Static gate:** forbidden-term scan and `git diff --check` passed.
- **Full gate:** Python 3.13 declared-test environment, `431 passed, 2
  skipped in 8.11s`; both skips are explicit real-Microsandbox opt-ins.
- **Environment notes:** a fresh-cache attempt was blocked by DNS, and a first
  `/var/tmp` run used an overlong Unix-socket path. The unchanged suite passed
  in one run with short task-owned `TMPDIR=/var/tmp/lbxv` and the validated
  task-populated Python 3.13 environment.

### Final isolated-candidate gate — 2026-07-18T17:34:01Z

- **Base:** `2d3ae83fb104dfa0e28ed187360b6c7881c1849b`
- **Candidate:** `66ee8b3454ee4fdfa16305b6693e4e3992cdb7f8`
- **Reviewed group tip:** `e73d9f6f09f08219b04c789b7c36e64c2c941a60`
- **Ancestry/cleanliness:** merge-base equals the execution base; reviewed tip is
  an ancestor; detached worktree was clean; post-review delta contained only
  persisted wish evidence.
- **Validation:** forbidden-term/deleted-import scans, `git diff --check`,
  `compileall`, and full Python 3.13 suite passed (`431 passed, 2 skipped in
  8.29s`).
- **Scope/lifecycle:** no replacement backend, KVM probe, new subsystem, or
  unrelated feature; wish and index remain `IN_PROGRESS`; Git-return
  compatibility and mainline integration remain explicitly deferred.
- **Severity-tagged gaps:** none.
- **Verdict:** **SHIP** for isolated-candidate handoff only; this is not a
  Git-return compatibility or mainline-shipment verdict.

### Mainline integration review — 2026-07-19T03:13:17Z

- **Base:** `7daaddafc50d9791b8a6542dc4355d7408ac0f3f`
- **Reviewed candidate:** `4ae29c595d51e7e26cb69a5e6cc6fc4c8adeca47`
- **Integration:** rebased onto the shipped Git-return and configurable-autostop
  work; their implementation remains unchanged while the Bubblewrap backend and
  every backend-selection option/assertion are removed.
- **User clarification:** `--kvm`, `--no-kvm`, `--bwrap`, ptrace controls, and
  value forms fail before config/provider activity; `kvm`, `bwrap`, and `ptrace`
  config directives fail with path/line context. README, manual, help, metadata,
  and CI expose no backend choice while still describing Microsandbox/KVM as the
  sole runtime.
- **Validation:** focused CLI/config/docs gate `206 passed`; independent focused
  integration/architecture/package gates passed; offline wheel gate `3 passed`;
  full suite `576 passed, 6 skipped, 3 failed`. The same three Git-return
  process-group tests fail unchanged on exact `main` because this container's
  PID 1 does not reap terminated adopted children; no candidate-only failure was
  found.
- **Static evidence:** forbidden selection-surface scan, deleted-import scan,
  `compileall`, and `git diff --check` passed; detached review tree was clean.
- **Review lanes:** standard integration **SHIP**, architecture **SHIP**, QA
  **SHIP**; no severity-tagged gaps remain.
- **Verdict:** **SHIP** for local mainline integration.

---

## Files to Create/Modify

```text
.genie/INDEX.md
.genie/wishes/remove-bubblewrap-backend/WISH.md
README.md
sbx.1
pyproject.toml
.github/workflows/tests.yml
src/libresbx/cli.py
src/libresbx/config.py
src/libresbx/models.py
src/libresbx/claude.py (prune Bubblewrap-only producer; retain consumed path encoding)
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
src/libresbx/bwrap_backend.py (delete)
src/libresbx/runner.py (delete)
src/libresbx/preparation.py (delete)
src/libresbx/projections.py (delete)
tests/
```
