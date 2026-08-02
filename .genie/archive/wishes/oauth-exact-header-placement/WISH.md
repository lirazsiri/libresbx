# Wish: Adopt exact-header placement for OAuth access tokens

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `oauth-exact-header-placement` |
| **Date** | 2026-07-28 |
| **Author** | Codex + user |
| **Appetite** | small |
| **Branch** | `feat/oauth-exact-header-placement` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Restrict the already-isolated built-in Codex and Claude OAuth access tokens to
the exact `Authorization: Bearer <placeholder>` request-header placement using
Microsandbox 0.6.7. Preserve the existing destination authorities, refresh
flow, and secret rotation behavior while preventing reuse of sandboxes created
under the older destination-only OAuth policy.

## Scope

### IN

- Render Codex OAuth and Claude OAuth secrets with Microsandbox
  `--secret-exact-header`, header `Authorization`, and scheme `Bearer`.
- Require Microsandbox 0.6.7 for these OAuth paths and bump their reuse schema
  so destination-only sandboxes are rejected before secret reconciliation,
  including direct lifecycle operations such as `sbx exec`.
- Add focused, non-adversarial planning/reuse tests and concise user
  documentation for the stronger placement boundary.

### OUT

- Live credentials, provider calls, login, refresh, hostile probes, reflection
  attempts, or rerunning the prior wrong-placement security matrix.
- Changing `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` placement.
- Method/path restrictions, response scanning, a proxy, or a new credential
  subsystem.
- Microsandbox changes, version bumps, release work, remote branches, or pull
  requests.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Configure both OAuth secrets as exact `Authorization` headers with the `Bearer` scheme. | Codex and Claude already consume their placeholders as bearer access tokens, and Microsandbox 0.6.7 exposes this exact placement primitive. |
| 2 | Keep the existing OAuth host authorities: `chatgpt.com` for Codex and `api.anthropic.com` for Claude. | This change narrows placement at the already-reviewed destinations without broadening network or provider scope. |
| 3 | Retain ordinary `msb modify --secret` for rotation. | Microsandbox preserves the create-time exact-header policy when replacing the value, as established by the shipped synthetic proof. |
| 4 | Bump only OAuth reuse schemas and gate only exact-header OAuth plans on 0.6.7. | An existing destination-only sandbox cannot be upgraded through `modify`; API-key paths do not use the new feature and remain compatible with their current runtime floor. |
| 5 | Verify configuration and admission behavior without deliberate bypass attempts. | The user requested adoption without adversarial testing; the shipped `exact-header-secret-placement` wish already owns the synthetic negative matrix. |
| 6 | Apply the OAuth schema and 0.6.7 admission check in both plan-based reuse and direct lifecycle recovery. | `sbx exec` can reconcile and restart a named sandbox without rebuilding its plan; central admission before that path's first mutation closes the old-schema reuse edge without adding a migration. |

## Simplicity Case

- **Simplest complete design:** attach exact-header metadata to the two existing
  OAuth secret plans, render one different create flag, raise their runtime
  floor, and reject old reuse schemas.
- **Added machinery:** one immutable exact-header metadata field is required to
  distinguish OAuth placement from unchanged API-key placement.
- **Deferred until measured:** method/path enforcement or response containment
  requires a later upstream primitive and an explicit product decision.
- **Complexity removed:** no proxy, protocol parser, policy engine, new token
  store, compatibility migration, or live security harness.

## Dependencies

**depends-on:** exact-header-secret-placement
**blocks:** none

## Success Criteria

- [x] New built-in Codex OAuth sandboxes configure
  `CODEX_OAUTH_ACCESS_TOKEN@chatgpt.com;header=Authorization;scheme=Bearer`
  through `--secret-exact-header`.
- [x] New built-in Claude OAuth sandboxes configure
  `CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com;header=Authorization;scheme=Bearer`
  through `--secret-exact-header`.
- [x] OAuth creation and reuse require canonical Microsandbox 0.6.7 or newer,
  and destination-only OAuth sandboxes are rejected before modify, start, or
  exec through both normal invocation and direct lifecycle paths.
- [x] OAuth rotation continues through value-only `msb modify --secret`;
  existing refresh and recovery behavior remains unchanged.
- [x] API-key plans retain ordinary destination-bound `--secret` behavior and
  their existing runtime compatibility.
- [x] Focused synthetic/configuration tests, the normal test suite,
  documentation checks, and `git diff --check` pass without reading or using a
  live credential and without hostile probes.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — stateful reuse policy plus prior auth-boundary rework | `engineer-standard` / high | Wire exact-header OAuth placement, admission/version changes, focused tests, and documentation. |

## Execution Groups

### Group 1: Exact-header OAuth production wiring

**Goal:** Narrow production Codex and Claude OAuth substitution to their exact
bearer authorization-header placement without changing other credential modes.

**Deliverables:**
1. Exact-header secret metadata and create-argument rendering for the two OAuth
   plans, with unchanged value-only rotation.
2. OAuth-only Microsandbox 0.6.7 gating and new reuse schemas, with shared
   admission for normal reuse and direct lifecycle recovery that rejects
   destination-only sandboxes before reload, restart, or execution.
3. Focused non-adversarial tests and documentation describing the enforced
   placement and unchanged API-key behavior.

**Acceptance Criteria:**
- [x] Codex and Claude OAuth plans render the exact-header flag, authority,
  header, and scheme and never render those OAuth secrets through generic
  `--secret`.
- [x] OAuth runtime preflight requires canonical 0.6.7 or newer while API-key
  plans retain the prior floor.
- [x] Old OAuth schemas fail admission before runtime mutation, and matching
  new schemas still reconcile with `msb modify --secret` before execution.
- [x] Direct `sbx exec` lifecycle recovery applies the same schema and runtime
  admission before secret reconciliation, start/restart, or guest execution.
- [x] No test invokes a live provider, reads a real credential, or deliberately
  attempts a bypass; prior shipped exact-header proof is referenced rather than
  repeated.

**Validation:**
```bash
PYTHONPATH=src pytest -q tests/unit/test_microsandbox_auth_mounts.py tests/unit/test_microsandbox_backend.py tests/test_dry_run.py tests/test_cli.py tests/test_cli_contract.py tests/test_docs.py
PYTHONPATH=src pytest -q
git diff --check
```

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] Dry-run output shows exact-header OAuth configuration for built-in Codex
  and Claude without exposing access-token values.
- [x] Reused current-schema OAuth sandboxes rotate through generic
  `msb modify --secret`, while old-schema reuse is rejected first.
- [x] API-key and explicit direct-credential fallback behavior remains
  unchanged.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| A future client stops using the standard bearer authorization header for these access tokens. | Medium | Keep the contract explicit and fail closed; widen only after grounded provider/client evidence and review. |
| Existing persistent OAuth sandboxes retain the destination-only policy. | High | Bump the provider reuse schemas so users must remove and recreate those sandboxes. |
| Raising the shared boundary runtime floor could unnecessarily affect API keys. | Medium | Gate 0.6.7 on exact-header OAuth metadata rather than all credential-boundary plans. |

---

## Review Results

### Plan review — 2026-07-28T16:18:10+08:00

- **Reviewed SHA-256:** `51fcb58072a7be189dec6191d750bac78997009bda01417dc9d9343e13e79ac7`
- **Verdict:** SHIP; no CRITICAL or HIGH gaps.
- **Evidence:** problem, OAuth-only IN/OUT scope, shipped exact-header
  dependency, one execution group, validations, and Simplicity Case are
  concrete and executable. Decision 6 plus the group criteria require shared
  schema and canonical Microsandbox 0.6.7 admission before direct lifecycle
  secret reload, reconciliation, start/restart, or guest execution.
- **Questioner re-review:** SHIP after the direct `sbx exec` lifecycle edge was
  added explicitly to scope, acceptance, `tests/test_cli_contract.py`, and the
  focused validation command.
- **Supply-chain advisory:** SHIP; OAuth-only placement, value redaction,
  version admission, old-schema rejection, and unchanged generic API-key
  behavior are all explicit. The shipped synthetic proof records the tested
  Microsandbox binary provenance and rotation behavior.
- **Read-only validation:** `git diff --check`, trailing-whitespace scan, file
  existence checks, and validation-block `bash -n` passed. Implementation
  tests were correctly deferred to execution.

### Group 1 execution review — 2026-07-28T16:37:46+08:00

- **Target:** `5252d7c54157b44d823109b2ae68127fc80b7876`
  (`Use exact authorization headers for OAuth secrets`) against base
  `84c3cef8f1af50521f8232d6fce6858158e53285`.
- **Verdict:** SHIP with no CRITICAL, HIGH, MEDIUM, or LOW implementation
  gaps. The separate auth/secret quality reviewer also returned SHIP with no
  findings.
- **Acceptance evidence:** Codex and Claude OAuth create with
  `--secret-exact-header` and exact `Authorization`/`Bearer` metadata; OAuth
  uses schema 2 and canonical MSB 0.6.7 admission; Codex API keys retain schema
  1, generic create/rotation, and the 0.6.6 floor. Both normal reuse and direct
  `sbx exec` admit schema/runtime before secret mutation or guest execution.
- **Focused validation:** orchestrator rerun of the prescribed command passed
  `696 passed in 9.99s`; `git diff --check` passed.
- **Complete validation:** absolute-`PYTHONPATH` suite produced `1391 passed,
  16 skipped, 1 failed in 62.75s`. The sole failure is
  `tests/test_packaging.py::test_wheel_installs_entry_points_without_network`,
  which expects the already-absent `Other actions` top-level help heading. The
  orchestrator independently reproduced the identical failure on clean local
  `main`; it is not caused by this diff. The focused group is clean, but the
  literal full-suite gate remains non-green, so task
  `t_ms4do20vc65ca76d` remains `in_progress` and this wish remains
  `IN_PROGRESS`.
- **Safety:** deterministic fixtures, configuration tests, and subprocess
  fakes only. No live credential, provider request, login, refresh, or
  deliberate bypass probe was used.

### Post-rebase execution review — 2026-07-28T16:45:38+08:00

- **Current base:** local `main` advanced to
  `1a1a138ccbfb63960cb943694b47667e125c5eb1`
  (`fix: support custom templates in direct auth`). The topic rebased cleanly;
  the implementation is now
  `f842456ec2793be8b3769feb8e1304590f4b7906` and this lifecycle document was
  rewritten as `c196c49d1a1f3b73b43b5746d1b503d7df0aaabe`.
- **Verdict:** execution reviewer and auth/secret quality reviewer both
  returned SHIP with no findings. The inherited custom-template direct-auth
  branch remains separate from brokered OAuth, creates no exact-header secret
  or OAuth boundary, and retains its current-main tests and documentation.
- **Rebased validation:** the focused command passed `703 passed in 13.44s`;
  the complete absolute-`PYTHONPATH` suite produced `1398 passed, 16 skipped,
  1 failed in 54.00s`; `git diff --check` passed. The sole failure remains the
  same baseline packaging assertion described above, and
  `tests/test_packaging.py` is unchanged by this topic.
- **Gate state:** the implementation and affected regression gates are clean,
  but the literal complete-suite command remains non-green because of that
  unrelated baseline failure. The task and wish therefore remain
  `in_progress`; local `main` has not been fast-forwarded.

### Integration and final QA — 2026-07-28

- **Authorized integration:** after a final rebase onto current local `main`,
  the OAuth topic passed its focused gate (`703 passed in 13.99s`) and
  fast-forwarded `main` to
  `8b199bff141ca0bc576754da986b34ae0024a841`.
- **Archived feature branch:** local
  `refs/heads/feat/oauth-exact-header-placement` moved atomically to
  `refs/archived/feat/oauth-exact-header-placement` at the exact integrated
  tip `8b199bff141ca0bc576754da986b34ae0024a841`.
- **Baseline repair:** the user separately authorized fixing the stale
  packaging expectation. Commit
  `2c83b9783d36932181e50894d97c6fbb6e014f42`
  (`Fix stale packaging help expectation`) removed only the obsolete
  `Other actions` assertion. Independent review returned SHIP with no
  findings; the targeted installed-wheel smoke passed.
- **Final validation:** on the integrated OAuth plus baseline-fix tree,
  `PYTHONPATH="$PWD/src" pytest -q` passed `1399 passed, 16 skipped in
  71.71s`; `git diff --check` passed. No live credential, provider request,
  login, refresh, or deliberate bypass probe ran.
- **Archived fix branch:** local
  `refs/heads/fix/packaging-help-baseline` moved atomically to
  `refs/archived/fix/packaging-help-baseline` at
  `2c83b9783d36932181e50894d97c6fbb6e014f42`.
- **Lifecycle:** task `t_ms4do20vc65ca76d` is `done`; all success and QA
  criteria are satisfied. The wish is SHIPPED.

---

## Files to Create/Modify

```
.genie/wishes/oauth-exact-header-placement/WISH.md
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
README.md
sbx.1
tests/unit/test_microsandbox_auth_mounts.py
tests/unit/test_microsandbox_backend.py
tests/test_dry_run.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
```
