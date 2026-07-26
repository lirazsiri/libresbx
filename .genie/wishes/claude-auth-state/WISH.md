# Wish: Claude works immediately in fresh sandboxes

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
| **Slug** | `claude-auth-state` |
| **Date** | 2026-07-26 |
| **Author** | Codex |
| **Appetite** | medium |
| **Branch** | `fix/claude-interactive-onboarding` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

When Claude works on the host, `sbx claude` must work immediately in a newly
created sandbox: authentication status is complete, a model request succeeds,
and the bare interactive client opens without login or setup inside the guest.
The smallest fix keeps the existing OAuth credential projection and adds only
Claude's boolean onboarding-complete marker plus the three non-secret native
account fields missing from the fresh guest; it does not expose unrelated
Claude configuration, history, or plugin state. This is a direct wish because
the current and expected behavior are reproduced and testable.

## Current Evidence

- On 2026-07-26 with host and guest Claude Code `2.1.220`, host
  `claude auth status --json` returned non-null `email`, `orgId`, and `orgName`.
- The very first status call in a removed-and-recreated built-in Claude sandbox
  returned `loggedIn: true`, `authMethod: "claude.ai"`,
  `subscriptionType: "pro"`, and null `email`, `orgId`, and `orgName`.
- A subsequent real model request returned `AUTH_OK`; after that request, guest
  status returned all three identity fields. The defect is fresh-sandbox status
  parity, not proof that the OAuth credential is unusable.
- A controlled distinct sandbox then received a `.claude.json` containing only
  the three mapped `oauthAccount` strings. Without a model request, all six
  compared status properties (`loggedIn`, `authMethod`, `subscriptionType`,
  `email`, `orgId`, and `orgName`) matched the host. The pre-injection status
  lacked only the three mapped identity values. The test inventoried sandboxes
  before/after and removed exactly its one `--new` sandbox.
- Host and guest structural inspection (keys and types only) located the native
  source fields under `oauthAccount`. The required mapping is:

| Host `.claude.json` input | Guest `auth status --json` output | Rule |
|---------------------------|-----------------------------------|------|
| `oauthAccount.emailAddress` | `email` | required non-empty string |
| `oauthAccount.organizationUuid` | `orgId` | required non-empty string |
| `oauthAccount.organizationName` | `orgName` | required non-empty string |

Claude Code 2.1.220 separately checks the top-level
`hasCompletedOnboarding` boolean before entering its interactive session. It
must be exactly `true`, and all three account fields must be present and
correctly typed, or no metadata snapshot is created. `loggedIn`, `authMethod`,
and `subscriptionType` continue to come from Claude's existing
credential/authentication behavior rather than this snapshot.

## Scope

### IN

- Read the trusted host `~/.claude.json` when built-in Claude subscription
  authentication is selected and extract top-level
  `hasCompletedOnboarding: true` plus exactly `emailAddress`,
  `organizationUuid`, and `organizationName` from `oauthAccount`.
- Materialize that allowlisted metadata as a private host-side native
  `.claude.json` snapshot, copy it into a newly created Claude sandbox, and
  remove the host-side snapshot after Microsandbox consumes it.
- Preserve the existing writable `~/.claude/.credentials.json` OAuth projection
  and API-key precedence.
- Cover planning, dry-run redaction, absent/incomplete profile data, and real
  fresh-sandbox status and bare-interactive checks before any model request.
- Document the projected metadata boundary and release the regression fix as
  version `0.11.1`.

### OUT

- Mounting or copying the complete host `~/.claude.json`.
- Changing the existing threat model in which a built-in Claude subscription
  sandbox can read and update its explicitly projected OAuth credential file.
- Refreshing a persistent sandbox's credential mount after Claude atomically
  replaces the host credential file; that is a distinct stale-mount defect.
- Host-mediated OAuth brokering, a credential daemon, a custom OAuth protocol,
  token refresh machinery, or changes to the blocked `codex-oauth-boundary`
  wish.
- Codex authentication, custom templates, arbitrary commands, and
  `ANTHROPIC_API_KEY` authentication.
- Legacy aliases, migrations, or compatibility fallbacks for pre-`1.0`
  behavior.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use Claude Code's existing `.claude.json` shape with top-level `hasCompletedOnboarding: true` and a single `oauthAccount` object containing exactly `emailAddress`, `organizationUuid`, and `organizationName`. | Claude Code 2.1.220 empirically checks the boolean before interactive startup and maps the account fields to status `email`, `orgId`, and `orgName`; a LibreSBX-specific profile format or protocol adds no value. |
| 2 | Copy a filtered private snapshot instead of binding the host `.claude.json`. | The host file contains unrelated histories, settings, usage, plugin, and project state, and a writable bind would broaden guest authority unnecessarily. |
| 3 | Treat host account metadata as trusted but optional operational state. | The repository threat model trusts host-user state. Missing, malformed, or incomplete source metadata omits the snapshot while leaving the existing usable OAuth credential path intact; a failure to materialize a validated snapshot is an ordinary operational error and must not silently fall back. |
| 4 | Apply the snapshot only to built-in Claude subscription auth. | API-key mode does not need Claude account-profile metadata, and other agents/providers are outside the reported bug. |
| 5 | Prove status parity before the first guest model request and keep one opt-in live request as an explicit release regression. | A model request populates guest-local profile state and can hide the status regression, while the follow-on request verifies that adding metadata did not break the user-reported authentication workflow. |
| 6 | Keep credential-rotation repair out of this wish. | The reporter reproduced the defect after sandbox removal; stale persistent mounts have a different cause and correction. |
| 7 | Copy the filtered snapshot into the running sandbox with `msb copy --quiet HOST_SNAPSHOT SANDBOX:/home/agent/.claude.json` after create and before the first workload. | Live validation showed Microsandbox 0.6.6 rejects create-time `--copy-file` when the image destination already exists, even when the plan also contains `--rm`. The supported `msb copy` command directly overwrites the guest path without a staging artifact, guest shell, utility, or user assumption. Copy failure removes the newly created sandbox and does not change the host boundary. |

## Simplicity Case

- **Simplest complete design:** On built-in Claude OAuth planning, read the
  trusted host profile; require top-level `hasCompletedOnboarding` to be exactly
  boolean `true` and non-empty string `oauthAccount.emailAddress`,
  `oauthAccount.organizationUuid`, and `oauthAccount.organizationName`; and
  describe one private native `.claude.json` snapshot projection. Real execution atomically
  materializes that snapshot under existing LibreSBX state after invocation
  validation and before `msb create`; after create, `msb copy` installs it at
  the built-in agent home before the first workload. The create path removes
  the host snapshot in `finally` after the copy attempt, and a failed guest
  copy removes the newly created sandbox. Dry-run computes and renders only
  sanitized intent and performs no state creation or replacement. If any
  required profile value is
  unavailable, keep today's credential-only plan. Once a complete snapshot is
  selected, filesystem, permission, serialization, or cleanup failures abort
  with a sanitized operational error rather than silently changing behavior.
- **Added machinery:** One small allowlist/filter, one atomic private JSON
  materialization step, and one ordinary post-create Microsandbox `copy`
  operation. Each exists because a fresh sandbox currently returns
  `loggedIn: true` with null identity fields until a model turn populates its
  local profile.
- **Deferred until measured:** Reconcile account switches or credential-file
  inode replacement on persistent reuse only after a separate reproduction and
  wish defines that lifecycle contract. Brokering or non-exportable credentials
  remain governed by provider-specific wishes and require explicit threat-model
  decisions.
- **Complexity removed:** No new subsystem, daemon, protocol, package,
  background refresh, trust database, cache invalidation framework, whole-file
  mount, or provider-general abstraction.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] A host-authenticated user can remove or create a fresh project sandbox and
  immediately use `sbx claude` without logging in or performing setup inside the
  guest.
- [ ] With a host Claude Pro login and no `ANTHROPIC_API_KEY`, the first
  `sbx claude auth status --json` in a newly created sandbox reports
  `loggedIn: true` and the same non-secret `email`, `orgId`, `orgName`,
  `authMethod`, and `subscriptionType` as host `claude auth status --json`.
- [ ] The corresponding first `--text` status includes Login method,
  Organization, and Email without requiring a prior model request.
- [ ] A model request still succeeds through the existing projected OAuth
  credential after the metadata snapshot is added.
- [ ] The guest metadata snapshot contains only the allowlisted native
  top-level `hasCompletedOnboarding: true` boolean and
  `oauthAccount.emailAddress`, `oauthAccount.organizationUuid`, and
  `oauthAccount.organizationName` strings; it contains no OAuth token, project,
  history, settings, usage, plugin, MCP, or unrelated top-level host state.
- [ ] The host `~/.claude.json` is never mounted into the guest, and guest
  changes to the copied snapshot cannot modify it.
- [ ] The temporary host-side filtered snapshot is removed after successful or
  failed sandbox creation; the persistent guest retains only its private copy.
- [ ] Missing, malformed, or incomplete optional host profile metadata neither
  exposes partial arbitrary state nor breaks the existing credential-only
  Claude authentication path.
- [ ] `ANTHROPIC_API_KEY`, Codex, custom-template, and arbitrary-command plans
  do not receive the Claude metadata snapshot.
- [ ] Dry-run performs no snapshot filesystem write and shows projection intent
  without account values or other profile content.
- [ ] A test inventories the relevant LibreSBX state tree before and after
  dry-run and proves that no path, contents, permissions, or timestamps changed.
- [ ] Package version is `0.11.1`, and README/man-page documentation describes
  the exact metadata and credential exposure.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — private state materialization is stateful | `engineer-standard` / high | Add the filtered native Claude account snapshot, projection planning, and focused unit coverage. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — real-runtime validation lacks a deterministic hosted identity fixture; release metadata is user-visible | `engineer-standard` / high | Add fresh-sandbox regression evidence, docs, and the `0.10.2` release bump. |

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

### Group 1: Filtered Claude account snapshot

**Goal:** Give a fresh built-in Claude OAuth sandbox only the native account
metadata required to report its authenticated host identity.

**Deliverables:**
1. A narrowly scoped reader/filter for the trusted host `oauthAccount` object
   with an explicit field allowlist and ordinary handling of unavailable or
   invalid optional metadata.
2. A sanitized projection descriptor during planning, followed only on real
   execution by atomic private materialization under the existing LibreSBX state
   root after validation and before `msb create`, one post-create/pre-workload
   `msb copy` to the effective built-in Claude agent home, and cleanup of the
   consumed host snapshot.
3. Focused unit tests for projection selection, exact filtered content,
   permissions/atomic replacement, missing/incomplete metadata, API-key
   precedence, dry-run redaction, and non-Claude exclusions.

**Acceptance Criteria:**
- [ ] A complete host fixture produces exactly
  `{"oauthAccount":{"emailAddress":...,"organizationUuid":...,"organizationName":...}}`
  with string values matching the fixture and no other keys.
- [ ] The create plan uses neither `--copy-file` nor `--mount-file` for the
  metadata snapshot and never projects the original host `.claude.json`;
  one post-create
  `msb copy --quiet HOST_SNAPSHOT SANDBOX:/home/agent/.claude.json` installs
  the filtered snapshot at the native destination before the first workload.
- [ ] The snapshot and its parent are private host-user state and are written
  atomically without credential values appearing in errors or dry-run output.
- [ ] Dry-run may read and validate trusted host metadata to decide projection
  intent but creates, replaces, or chmods no snapshot or state path.
- [ ] The create path removes only its test/invocation-owned host snapshot in
  `finally`, after successful or failed Microsandbox creation and after
  successful or failed post-create copy.
- [ ] A failed post-create `msb copy` produces a sanitized operational error,
  removes the newly created sandbox, always attempts host snapshot cleanup, and
  never runs the requested workload.
- [ ] Missing, invalid, or incomplete optional profile metadata yields the
  existing credential-only plan without copying arbitrary partial host state.
- [ ] After complete metadata is accepted, snapshot materialization,
  permission, serialization, and cleanup failures produce sanitized operational
  errors and never silently fall back to a different projection plan.
- [ ] Claude API-key mode and all non-Claude plans remain unchanged.

**Validation:**
```bash
pytest -q tests/unit/test_microsandbox_auth_mounts.py tests/unit/test_microsandbox_backend.py tests/test_cli.py tests/test_dry_run.py
```

**depends-on:** none

---

### Group 2: Fresh-sandbox contract and release

**Goal:** Prove the user-visible first-status behavior and document the precise
exposure boundary as a `0.10.2` bug-fix release.

**Deliverables:**
1. A focused Claude-only real Microsandbox regression that creates a distinct
   Claude sandbox, runs host and guest status before any guest model request,
   compares the required non-secret fields, and cleans up its sandbox in
   `finally` without resolving or requiring Codex.
2. A follow-on real model request demonstrating that subscription OAuth remains
   usable after account metadata is projected.
3. README and man-page updates describing the filtered copied account metadata
   separately from the writable OAuth credential projection.
4. The required `0.10.2` patch version bump.

**Acceptance Criteria:**
- [ ] The real test would fail on current `main` because the first guest status
  has null account identity, and passes when host and first guest JSON/text
  statuses agree on the required fields.
- [ ] The test never prints tokens or the full host/guest Claude state and
  removes only the sandbox it created.
- [ ] The test snapshots the pre-run runtime/state inventory, uses `--new`,
  resolves exactly one newly created sandbox identity, and in `finally` removes
  only that identity; pre-existing project sandboxes and state are untouched.
- [ ] Status parsing and comparison failures report only field names, value
  types/presence, and exit categories—not raw JSON documents, account values,
  subprocess output containing identity, or any credential material.
- [ ] A real Claude model request succeeds after the first-status assertion.
- [ ] Documentation does not claim that account metadata itself grants model
  authentication and accurately warns that the existing OAuth credential
  remains guest-readable and writable.
- [ ] `pyproject.toml` is the only package-version source and contains `0.10.2`.

**Validation:**
```bash
pytest -q
LIBRESBX_REAL_HOST_AGENTS=1 pytest -q tests/test_real_microsandbox_claude_auth.py
```

**depends-on:** Group 1

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] From a host Claude Pro login, inventory existing sandboxes/state, launch
  one distinct test-owned sandbox with `--new`, and verify its very first
  `claude auth status --text` prints Login method, Organization, and Email.
- [ ] Verify the matching first JSON status fields equal the host fields and a
  subsequent minimal model request succeeds.
- [ ] Inspect the guest snapshot structurally and confirm it contains no tokens
  or unrelated host Claude state; modify it in the guest and verify the host
  `.claude.json` is unchanged.
- [ ] Verify API-key Claude, Codex, custom templates, arbitrary commands, and
  existing OAuth credential projection tests remain unchanged.
- [ ] Remove only the test-owned sandbox in `finally`, verify the pre-existing
  inventory remains intact, and run the full suite plus opt-in real Claude test
  without exposing credentials or raw identity values in captured output.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Claude Code changes which `.claude.json` fields its status command consumes. | Medium | Record the verified 2.1.220 mapping above, run the focused real test against the exact installed host/guest executable, keep the three-field allowlist explicit, and fail closed to credential-only behavior when required fields are absent. |
| The copied metadata contains more host state than the UI contract needs. | High | Assert the exact top-level and nested key sets and prohibit copying or mounting the source file wholesale. |
| Writing a snapshot introduces unsafe permissions, partial JSON, or retained host artifacts. | Medium | Reuse existing private-directory and atomic `0600` JSON primitives, bound the document, remove the consumed snapshot in `finally`, and add focused permission/error/cleanup tests. |
| A real hosted test mutates user state or leaks identity/token values. | High | Inventory first, use `--new`, resolve exactly one created identity, compare parsed fields with sanitized diagnostics, never inspect token values, and clean only that identity in `finally`. |
| Guest-local Claude updates overwrite the copied snapshot after launch. | Low | Status parity is required at first invocation; subsequent guest-local updates are expected private sandbox state and are not synchronized back. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Interactive onboarding regression — 2026-07-26

- **Observed:** `sbx claude auth status --text` and non-interactive model
  requests succeed in a fresh sandbox, but bare `sbx claude` displays Claude's
  login-method onboarding screen.
- **Root cause:** The filtered guest `.claude.json` omitted the trusted host's
  top-level `hasCompletedOnboarding: true`. Claude Code 2.1.220 uses that
  boolean independently of its valid OAuth credential and account identity
  fields when deciding whether to start interactive onboarding.
- **Repair boundary:** Add only that exact boolean `true` to the existing
  filtered snapshot; do not copy false, missing, malformed, or unrelated
  top-level host state. Require it together with the existing complete
  three-string `oauthAccount` allowlist.
- **Regression gate:** In a fresh owned sandbox, start bare interactive Claude
  through a pseudo-terminal without choosing a login method; prove normal
  session startup and the absence of onboarding/login prompts, then terminate
  it within a bounded timeout and preserve the existing guarded cleanup and
  privacy assertions.
- **Release:** Current `main` advanced to `0.11.0` before integration, so this
  user-visible bug fix is `0.11.1`.

### Plan review — 2026-07-26T11:19:39+08:00

- **Verdict:** SHIP
- **Reviewed SHA-256:** `3695b5dc1c11e5dfba039b8939094e7b7091b72d6a6eafb7b1a2f0eb661ee07c`
- **Context:** Direct wish plan on `design/claude-auth-state`.
- **Checks:** Exact three-field source/type/status mapping and controlled
  six-field parity evidence; dry-run no-write and live create/cleanup timing;
  Claude-only opt-in real gate; exact `--new` test-owned cleanup; sanitized
  diagnostics; explicit dependencies, validations, scope, and simplicity case.
- **Gaps:** None.

### Live-evidence plan correction — 2026-07-26T13:38:17+08:00

- **Reviewed SHA-256:** `511d6267b72b25338f965eaba2e7c14dd80bc3441927930c69972d1e0b613cbf`
- **Verdict:** SHIP after simplification.
- **Evidence:** Microsandbox 0.6.6 rejected create-time copy to the image-existing
  native path both directly and with `--rm`; both attempts created zero
  runtimes and zero state. Installed help confirmed no create-time overwrite
  flag and confirmed the supported host-to-guest `msb copy` command.
- **Correction:** Replace the rejected create-time projection and the
  superseded staged-guest-install proposal with one direct post-create
  `msb copy --quiet HOST_SNAPSHOT SANDBOX:/home/agent/.claude.json` before the
  first workload. Copy failure is sanitized, always attempts host snapshot
  cleanup, and removes the newly created sandbox.
- **Questioner:** The direct copy removes the guest staging artifact, shell,
  utility, ownership, and user assumptions; no `overdesigned-plan` or
  `ambiguous-spec` gap remains.

### Group 1 execution review — 2026-07-26T13:02:00+08:00

- **Target:** `7ace4647c6304db204a8107c4cbc945460048d01`
- **Verdict:** FIX-FIRST
- **Validation evidence:** Engineer reported the required focused selection as
  `251 passed in 2.04s` with `PYTHONPATH=$PWD/src`; the orchestrator will rerun
  it after remediation.
- **HIGH:** Keep Group 1 at its base package version; Group 2 owns the approved
  patch bump, while the original pre-rebase commit selected the wrong version.
- **HIGH:** Custom Claude-derived templates and arbitrary commands using
  `--template claude` can receive the account snapshot; enforce the wish's
  built-in-command-only boundary and add CLI dry-run regressions.
- **HIGH:** Strengthen privacy and dry-run tests so they prove nested allowlist
  filtering, complete absence of the original host path, and unchanged
  pre-existing state contents, modes, and timestamps.
- **LOW:** Surface a sanitized staging-file cleanup failure instead of silently
  suppressing an unlink error that can leave private account metadata behind.
- **Additional coverage:** Prove fresh-parent permissions, atomic publication,
  sibling cleanup ownership, malformed input handling, and injected filesystem
  failures in proportion to the approved Group 1 criteria.

### Group 1 execution re-review — 2026-07-26T13:24:00+08:00

- **Target:** `d3dba644d2ac7e4b8978a44900709f274f50cf75`
- **Verdict:** SHIP
- **Primary review:** No CRITICAL, HIGH, MEDIUM, or LOW gaps. All original
  Group 1 criteria and the prior version, exclusion, dry-run, allowlist,
  atomicity, ownership, malformed-input, and cleanup findings are closed.
- **Security lens:** SHIP. The exact three-field boundary, built-in-only
  selection, private atomic snapshot, sanitized staging/final cleanup failures,
  and unchanged writable OAuth credential boundary were verified.
- **QA lens:** SHIP. The strengthened tests behaviorally own custom-template
  and arbitrary-command exclusions, nested filtering, whole-argv source
  absence, recursive dry-run immutability, fresh-parent permissions, atomic
  publication, sibling preservation, malformed input, and filesystem faults.
- **Reviewer evidence:** Fixer exact-target validation reported the required
  selection as `260 passed in 2.37s`, packaging as `3 passed in 4.12s`, plus
  passing compileall and diff-check. The orchestrator reruns the required
  selection before completing the task.

### Group 2 execution review — 2026-07-26T14:04:00+08:00

- **Target:** `8dd66b949509397b6963cd7f57208917dd8fbe45`
- **Verdict:** FIX-FIRST
- **HIGH:** Bound and time-limit the production `msb copy` operation while
  discarding untrusted diagnostics; prove timeout/overflow or spawn failure
  still cleans the host snapshot and owned sandbox and suppresses the workload.
- **HIGH:** Replace the live test's unbounded subprocess capture with a
  terminating/reaping bounded runner whose diagnostics expose categories only.
- **HIGH:** Inventory the complete LibreSBX state root with path, kind, mode,
  non-sensitive content digest, and timestamps; seed a sentinel and prove no
  snapshot residue or pre-existing-state mutation.
- **HIGH:** Make every release claim match `pyproject.toml`: update the man-page
  header to the package version and add a parity regression.
- **MEDIUM:** Mark private snapshot path/account fields `repr=False`; extend the
  live proof to structurally validate the guest snapshot, mutate its guest copy,
  and verify the host source remains unchanged without logging values.
- **MEDIUM:** Cover process-spawn exceptions on the copy path and document that
  the metadata copy is conditional on complete fields and built-in `sbx claude`
  subscription auth, excluding API-key, Codex, custom templates, and arbitrary
  commands.
- **Baseline evidence:** Base and target blobs are identical for the sole
  failing Codex help characterization and its implementation; the orchestrator
  independently reproduces the required gates after remediation.

### Group 2 execution re-review — 2026-07-26T14:28:00+08:00

- **Target:** `c0d18490edbe69d74d31bd011b4ae11bf91efee8`
- **Verdict:** FIX-FIRST (fix loop 2/3).
- **Closed:** Production copy timeout/output handling, live output bounds,
  complete state inventory, version parity, representation privacy, guest
  structural/mutation proof, host immutability, documentation boundaries, and
  copy failure topology.
- **HIGH remaining:** The reused bounded runner waits without a deadline for
  reader threads after the direct child exits. A descendant can inherit
  stdout/stderr, keep the pipes open, and hang the live proof indefinitely.
  Bound the entire process-group/pipe lifecycle and add a descendant-inherits-
  pipes regression.
- **Review note:** The primary and QA reviewers returned SHIP, but the security
  lens supplied a concrete reproducible lifecycle gap. The group remains in
  progress until that HIGH finding is fixed and independently re-reviewed.

### Group 2 final re-review — 2026-07-26T14:40:41+08:00

- **Target:** `3d81a725475c2c0022f7de7ca15caed972e24482`
- **Verdict:** FIX-FIRST (fix loop 3/3).
- **HIGH:** Explicit `--template claude` with a command beginning in `claude`
  still selects the snapshot because the selector provenance is not checked.
  Enforce the documented built-in-shortcut-only boundary and cover both the
  template default and explicit Claude command forms.
- **HIGH:** Process-group signaling currently occurs after the direct child is
  reaped, leaving a numeric PID/PGID reuse race. Observe exit without reaping,
  complete owned-group signaling and bounded pipe cleanup while the leader
  remains an identity anchor, then reap it; add ordering/race coverage.
- **MEDIUM:** Name the exact guest-local `/home/agent/.claude.json` destination
  in README/man documentation and its regression.
- **Review note:** Primary execution review returned SHIP, while focused
  security and docs lenses supplied the concrete gaps above. The group remains
  in progress through the final permitted fix loop.

### Final execution gate — 2026-07-26T15:04:29+08:00

- **Target:** `97cc28e75d79f131873a9953a47a8039d641605b`
- **Verdict:** SHIP.
- **Final gate:** No CRITICAL, HIGH, MEDIUM, or LOW gaps. Shortcut provenance,
  unreaped process-group identity anchoring, direct-copy cleanup, exact
  allowlisting, dry-run immutability, live guest/host separation, versioning,
  documentation, and scope all satisfy the wish.
- **Security gate:** SHIP. The prior PID/PGID race and explicit-template
  projection path are closed. One nonblocking operational edge remains if
  `os.waitid` itself raises despite LibreSBX installing no external child
  reaper; it is not guest-triggerable in the supported control flow.
- **Docs gate:** SHIP. Runtime exclusions, guest-local
  `/home/agent/.claude.json`, conditional metadata behavior, OAuth warnings,
  and `0.10.2` claims match both public documents.
- **Orchestrator validation:** Full suite produced `831 passed, 11 skipped` and
  one Codex help characterization failure. The exact failing test also fails
  unchanged on base `9d2cfa9`, proving it is pre-existing and unrelated.
  The opt-in Claude gate passed `3 passed in 24.45s`, with its guarded owned-
  sandbox cleanup and state/host immutability assertions.

### Post-rebase integration — 2026-07-26T15:18:00+08:00

- **New base:** local `main` advanced from `9d2cfa9` to `bee984f`; the topic
  branch was rebased onto it before integration.
- **Version:** current `main` was already `0.10.1`, so the SemVer patch release
  is `0.10.2`; `pyproject.toml`, the man-page header, and this wish agree.
- **Full suite:** `857 passed, 11 skipped in 29.94s`.
- **Live gate:** the first post-rebase run detected a concurrent trusted-host
  profile fingerprint change while still cleaning its owned sandbox and state.
  An immediate guarded rerun passed `3 passed in 27.95s`, confirming the
  feature's first-status, guest-only mutation, model-request, host-immutability,
  and exact cleanup assertions on the rebased graph.

### Local merge — 2026-07-26T15:26:00+08:00

- **Merged target:** `027db6271c4f301cadab5a7f4a15348837ae15d1`
- **Method:** Fast-forwarded clean local `main` after the exact-target
  post-rebase gate returned SHIP.
- **QA:** Full suite `857 passed, 11 skipped`; guarded live Claude rerun
  `3 passed in 27.95s`.

---

## Files to Create/Modify

```
pyproject.toml
README.md
sbx.1
src/libresbx/cli.py
src/libresbx/git_return.py
src/libresbx/microsandbox_backend.py
tests/test_cli.py
tests/test_dry_run.py
tests/test_real_microsandbox_claude_auth.py
tests/unit/test_microsandbox_auth_mounts.py
tests/unit/test_microsandbox_backend.py
```
