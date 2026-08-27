# Wish: Refresh stale host-agent projections

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `refresh-stale-host-agent-projection` |
| **Date** | 2026-08-27 |
| **Author** | Liraz Siri |
| **Appetite** | small |
| **Branch** | `fix/refresh-stale-host-agent-projection` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Make an existing local Codex or Claude sandbox recover automatically when a
host package update invalidates its read-only agent projection. Authoritative
reconnects will refresh only the changed local agent payload before the
readiness probe, preserving the sandbox and its other prepared state.

## Direct-wish rationale

The failure is reproduced against `sbx-turnkey-410fd764949b`, and the relevant
history already bounds both cause and remedy. Commit `b11f8f2` introduced the
digest-qualified in-place host-agent refresh and its copy-before-probe order;
`cd44bd6` refactored preparation reuse and left those refresh primitives in the
codebase without activating them for authoritative reuse; `602b874`
reconstructed local payloads so selector-only reconnects reach the surviving
readiness probe. The current failure shows the remaining connection is the
narrow same-kind local fingerprint mismatch that must activate the surviving
copy and probe path. Because the failure, regression point, and reusable
mechanism are all concrete, another brainstorm would not resolve an open
product or architecture choice.

The Design field retains the exact literal required by Genie's wish linter.
Its em dash is an unavoidable parser token, not documentation prose.

## Scope

### IN

- Detect a recorded local host-agent fingerprint mismatch during authoritative
  named or implicit sandbox reuse.
- Refresh the matching Codex or Claude payload in place before probing and
  launching it.
- Cover the common `sbx codex` reconnect and explicit selector reconnect with
  focused tests and a real Microsandbox regression check.

### OUT

- Broad sandbox preparation refresh, sandbox replacement, or refresh of
  fallback/network-installed agents.
- Changes to host-agent discovery, supported platforms, or package layouts.
- A project version bump or compatibility path for obsolete behavior.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Refresh only when the selected sandbox records the same local agent kind and its payload fingerprint differs from the currently resolved host payload. | The concrete failure is an invalidated local VirtioFS projection after package replacement. Unchanged payloads and fallback agents need no work. |
| 2 | Reuse the existing digest-qualified refresh plan and copy-before-probe sequence. | Those primitives already provide bounded guest paths and ordered recovery without adding another refresh mechanism. |
| 3 | Preserve authoritative sandbox selection and all non-agent preparation state. | The user selected an existing sandbox; replacing it would discard useful state to repair one mount. |

## Simplicity Case

- **Simplest complete design:** compare the recorded local payload identity with
  the currently resolved payload during authoritative reuse, then activate the
  existing in-place refresh path only on mismatch.
- **Added machinery:** none; the implementation reconnects existing payload
  relocation, refresh planning, copy, and probe primitives that a prior change
  disconnected from authoritative reuse.
- **Deferred until measured:** generalized mount reconciliation or automatic
  full preparation refresh; adopt either only if real failures involve state
  beyond a changed local agent payload.
- **Complexity removed:** no new cache, state format, recovery protocol,
  configuration option, sandbox recreation, or duplicate validation pass.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] After the host Codex or Claude payload fingerprint changes, `sbx codex`,
  `sbx claude`, and equivalent authoritative selector reconnects refresh the
  matching payload before readiness probing and workload execution.
- [ ] An unchanged local payload performs no refresh, and fallback or mismatched
  agent identities retain their existing behavior. Missing or malformed
  identities retain their currently characterized behavior as well.
- [ ] A sandbox with completed preparation admits only the agent payload copy
  and readiness probe for a same-kind local fingerprint mismatch. No create,
  remove, or unrelated preparation call occurs.
- [ ] The affected `turnkey` sandbox launches Codex successfully after the
  repaired LibreSBX build is installed, without recreating the sandbox.
- [ ] Focused tests, the complete non-real suite, compile checks, and diff
  hygiene pass without changing the project version.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3: stateful reconnect behavior (+2) and prior rework (+1) | engineer-standard / high | Restore narrow same-agent payload mismatch recovery, prove its ordering and no-op boundaries, and verify it against the live failure. |

## Execution Groups

### Group 1: Restore authoritative host-agent refresh

**Goal:** Repair stale local host-agent projections during authoritative reuse
without refreshing or replacing unrelated sandbox state.

**Deliverables:**
1. Selection logic that activates the existing digest-qualified payload refresh
   only for a recorded same-kind local fingerprint mismatch.
2. Regression tests for implicit and explicit authoritative reconnects, refresh
   ordering, unchanged payloads, completed preparation, and excluded missing,
   malformed, fallback, or different-agent identities. Exact call assertions
   must exclude create, remove, and unrelated preparation work.
3. Real CLI evidence against the affected `turnkey` sandbox after installing
   the candidate from the local source checkout.

**Acceptance Criteria:**
- [ ] A changed local payload is copied to its digest-qualified guest path and
  the launch executable is rewritten before the readiness probe runs.
- [ ] The existing sandbox remains selected and is not removed or recreated.
- [ ] With preparation already completed, a same-kind local payload mismatch
  admits only the agent payload copy and readiness probe before the workload;
  no create, remove, or unrelated preparation call occurs.
- [ ] Unchanged payloads and missing, malformed, fallback, or different-agent
  identities retain their currently characterized behavior and do not enter
  mismatch recovery.
- [ ] Codex starts successfully in `sbx-turnkey-410fd764949b` after the host
  update that reproduced the stale projection, and command output names that
  exact sandbox ID.

**Validation:**
```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/unit/test_microsandbox_backend.py tests/test_cli.py
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
PYTHONPATH="$PWD/src" .venv/bin/python -m compileall -q src tests
git diff --check

# Install the candidate from this local source checkout, then prove the exact
# provider identity and created_at survive the real reconnect.
set -eu
make install-cli
SANDBOX_ID=sbx-turnkey-410fd764949b
cd /home/z/projects/turnkey
provider_before="$(
  msb list --format json |
    jq -ce --arg name "$SANDBOX_ID" \
      '[.[] | select(.name == $name and
                     ((.created_at | type) == "string") and
                     ((.created_at | length) > 0)) |
              {name, image, created_at}] |
       if length == 1 then .[0] else error("expected one exact sandbox") end'
)"
printf 'provider before: %s\n' "$provider_before"
codex_output="$(sbx codex --version 2>&1)"
printf '%s\n' "$codex_output"
case "$codex_output" in
  *"# Microsandbox ID: $SANDBOX_ID"*) ;;
  *) exit 1 ;;
esac
provider_after="$(
  msb list --format json |
    jq -ce --arg name "$SANDBOX_ID" \
      '[.[] | select(.name == $name and
                     ((.created_at | type) == "string") and
                     ((.created_at | length) > 0)) |
              {name, image, created_at}] |
       if length == 1 then .[0] else error("expected one exact sandbox") end'
)"
printf 'provider after: %s\n' "$provider_after"
test "$provider_after" = "$provider_before"
```

The focused tests disprove ordering and selection regressions quickly. The
complete suite is proportional because the change affects shared managed
lifecycle selection. The real CLI command proves the user-visible recovery
against the available backend and affected persistent sandbox. Its captured
before-and-after identity tuples record the exact provider name, image, and
`created_at`, while the output assertion ties the successful Codex invocation
to that exact sandbox.

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] The affected persistent `turnkey` sandbox runs the updated host Codex.
- [ ] Refresh occurs before readiness probing and workload execution.
- [ ] Existing sandbox identity and non-agent preparation state are preserved.
- [ ] A completed preparation admits only agent copy and probe on a same-kind
  local mismatch, with no create, remove, or unrelated preparation calls.
- [ ] Unchanged, missing, malformed, fallback, and different-agent reconnects
  retain their existing paths.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Refresh is accidentally broadened to every authoritative reconnect. | High | Gate on recorded local mode, matching agent kind, and unequal fingerprints; assert no refresh for unchanged and excluded identities. |
| Copy ordering leaves the readiness probe pointed at the invalid projection. | High | Reuse the existing refresh argv and digest-qualified executable rewrite, and assert copy-before-probe-before-workload ordering. |
| Real verification mutates or replaces the persistent sandbox. | Medium | Inspect sandbox identity before and after; the recovery must use in-place copy and must not call remove or create. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### 2026-08-27 plan review

- **Context:** independent plan re-review after fix loop 1 of 3
- **Target:** `d0d3523f113bd171593c5d65eb939b5466f44a11`
- **Reviewed content SHA-256:** `fa1478687133c0f75e83a7842c05a044f5f3aeade72479202eedb5b18e42b707`
- **Verdict:** SHIP
- **Gaps:** none
- **Evidence:** The plan records the earlier repair and its later removal,
  constrains recovery to a same-kind local fingerprint mismatch, requires the
  completed-preparation path to admit only agent copy and readiness probing,
  preserves cheap excluded paths, and verifies the exact persistent sandbox
  identity before and after the real command.

### 2026-08-27 execution review

- **Target:** `73a08f60c5c5d1eb7881f33aae4691320b155bf9`
- **Reviewed diff SHA-256:** `76b34be0e63e064b9a0c99db8c975c384127d3aca5fd28e986ab3c91be6ec702`
- **Verdict:** SHIP
- **Gaps:** none
- **Evidence:** Nine focused recovery tests pass. The candidate full suite has
  2,420 passes, 30 skips, and the same 16 failures as unmodified `main`, which
  has 2,414 passes. Compile and diff checks pass. Live verification returned
  Codex 0.150.1 from `sbx-turnkey-410fd764949b`; its exact name, image,
  creation time, and running state were unchanged before and after.

### 2026-08-27 quality review

- **Target:** `73a08f60c5c5d1eb7881f33aae4691320b155bf9`
- **Verdict:** SHIP
- **Gaps:** no CRITICAL, HIGH, or MEDIUM gaps
- **Evidence:** Selection performs only an in-process label comparison on the
  unchanged path. Valid same-kind local mismatches reuse the bounded existing
  relocation and copy primitives; malformed, fallback, different-agent, and
  unchanged identities retain their prior behavior. Completed preparation
  admits only copy, probe, and workload. Copy or probe failure aborts before
  workload and never removes an existing sandbox.

### 2026-08-27 integration and QA

- **Integrated target:** local `main` at
  `e45a5abe1296f380bd10040cfe6cb0f44146871c`
- **QA:** The installed candidate matched the committed source. The affected
  persistent sandbox returned Codex 0.150.1 and retained its exact provider
  name, image, creation time, and running status.
- **Outcome:** SHIPPED

---

## Files to Create/Modify

```
.genie/wishes/refresh-stale-host-agent-projection/WISH.md
src/libresbx/microsandbox_backend.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
```
