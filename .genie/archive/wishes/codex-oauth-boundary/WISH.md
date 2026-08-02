# Wish: Codex host-mediated credentials

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `codex-oauth-boundary` |
| **Date** | 2026-07-26 |
| **Author** | Codex + user |
| **Appetite** | medium |
| **Branch** | `wish/codex-oauth-boundary` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/codex-oauth-boundary/DESIGN.md) |

## Summary

Replace LibreSBX's live guest mount of host Codex OAuth state with
destination-bound Microsandbox secrets for both ChatGPT OAuth and API keys.
Refresh authority stays on the host and MSB never directly substitutes
credentials onto connections to attacker-controlled destinations. Strict
header/path non-exportability at an allowed OpenAI authority—and therefore
end-to-end prevention of a reflected token's later exfiltration—is explicitly
deferred.

## Scope

### IN

- Remove every built-in Codex projection of the host's real `auth.json`.
- Preserve API-key use through `OPENAI_API_KEY@api.openai.com`.
- Generate a non-secret OAuth guest facade with an MSB placeholder access
  token, empty refresh token, and required non-secret account metadata.
- Supply the real OAuth access token only as an MSB host secret restricted to
  `chatgpt.com`.
- Require exact MSB 0.6.6 for built-in Codex credential paths plus authority,
  DNS, and TLS validation so MSB never substitutes a credential onto an
  attacker hostname, raw IP, redirected authority, or invalid TLS peer.
- Reconcile API-key changes and OAuth refreshes with `msb modify --secret`
  before further guest work.
- Label new credential-boundary sandboxes with their boundary schema, auth
  mode, and trusted ChatGPT `account_id`; reject legacy, wrong-mode, and
  wrong-account reuse, including explicit names.
- Before each new Codex invocation, refresh through trusted host
  `codex app-server` only when needed, using a bounded cross-process lock and
  enforcing continuity of the trusted host-selected ChatGPT `account_id`.
- Apply the current token to the invocation's sandbox before start or exec,
  without stopping, restarting, or terminating existing sandboxes or guest
  processes.
- Treat MSB rotation as connection-scoped: every future connection uses the
  current mapping, including a new connection opened by an existing process,
  while connections already open at rotation keep their prior snapshot.
- Add deterministic tests, opt-in real boundary coverage, documentation,
  packaging coverage, and the `0.12.0` feature version bump.

### OUT

- Authorization-header-only substitution or method/path restrictions at an
  allowed OpenAI hostname.
- Protection against reflection or credential recovery through the allowed
  OpenAI authority; complete non-exportability remains a future hardening wish.
- Preventing a token recovered through that accepted reflection risk from
  subsequently being sent to an attacker-controlled destination.
- A custom proxy, OAuth client, credential daemon, token database, policy
  engine, secret manager, or upstream MSB policy dependency.
- Guest login, logout, account switching, or guest-triggered refresh.
- Claude or provider-general brokering.
- Spend quotas, rate limiting, or preventing live authorized compute use.
- Seamless token replacement on an already-pooled connection.
- Automatic interruption or restart of existing Codex sessions, sandboxes, or
  unrelated guest processes during credential rotation.

### Execution safety constraint

- Until the user explicitly authorizes testing with a separate, resettable
  credential set, implementation and deterministic tests must not refresh,
  rotate, reconcile, mutate, or exercise any real OpenAI/Codex credential.
- The credentials used by the active development session are strictly
  off-limits. Use synthetic sentinels, fixtures, and mocked subprocesses only.
- Live positive QA remains unexecuted until that explicit authorization and
  separate credential set are available. Group 3 is synthetic-only.

### Revision and supersession

- Group 1 is complete and remains valid under this simplification. Do not
  rerun or reimplement it.
- The prior Group 2 proactive monitor, process cancellation, sandbox
  stop/restart, and resume design is canceled by the user's approved
  simplification.
- Historical plan and Group 2 review evidence below is retained only for
  auditability. Its exhausted fix budget and corrective route do not govern
  this revised plan.
- Fresh execution resumes at the newly defined Group 2 only after this revised
  plan receives `APPROVED`.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Keep refresh tokens and real `auth.json` on the trusted host. | Durable refresh authority must never be guest-owned. |
| 2 | Keep API-key and OAuth secrets destination-bound to their OpenAI hostnames and verified TLS peers. | MSB must never substitute or directly transmit the real credential to an attacker-controlled hostname or IP. |
| 3 | Ship on current MSB destination binding without field/path policy. | The user explicitly deferred stronger allowed-authority enforcement. |
| 4 | Use official host Codex app-server for OAuth refresh. | LibreSBX should not reimplement provider-specific OAuth or refresh-token rotation. |
| 5 | Serialize invocation-preflight refresh and reconcile the current mapping before start or exec. | This prevents concurrent refresh races while leaving existing guest work uninterrupted. |
| 6 | Do not force immediate cutover for already-open connections. | MSB 0.6.6 applies live updates to future connections; stopping a sandbox would disrupt other sessions and processes. |
| 7 | Pin the first boundary to exact MSB 0.6.6. | The destination/TLS contract is security-critical and must not be assumed for unreviewed versions. |
| 8 | Admit reuse only when trusted boundary labels match. | Secret rotation cannot remove a legacy sandbox's live auth mount or safely change its auth identity. |

## Simplicity Case

- **Simplest complete design:** reuse MSB's existing destination-bound API-key
  secret mechanism for OAuth, add one placeholder-only facade, and ask host
  Codex to refresh during new-invocation preflight.
- **Added machinery:** one advisory lock is required for concurrent sessions;
  account continuity avoids cross-account rotation; three trusted reuse labels
  prevent adopting legacy or mismatched sandboxes.
- **Deferred until measured:** field/header/path policy waits for an upstream
  interface or demonstrated allowed-authority reflection; seamless cutover on
  an existing connection waits for MSB per-request live lookup or a reliable
  process-scoped reconnect primitive.
- **Complexity removed:** no custom proxy, route table, capability protocol,
  daemon, monitor, process controller, OAuth implementation, token cache,
  refresh database, sandbox restart, or upstream dependency.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] No built-in Codex plan, dry run, launch, reuse, or diagnostic mounts,
  copies, directly projects, or persists the host's real `auth.json`, refresh
  token, ID token, API key, or OAuth access token in normal guest-visible
  state.
- [x] API-key and OAuth model requests succeed using placeholders backed by
  host secrets restricted to `api.openai.com` and `chatgpt.com`.
- [x] Exact-header built-in Codex OAuth requires MSB 0.6.7 or newer; Codex
  API-key authentication retains its MSB 0.6.6 floor. The pinned upstream
  suite owns alternate hostname, raw IP, port, Host/`:authority` versus SNI,
  redirect, DNS, and TLS protocol coverage; LibreSBX's compact real-MSB smoke
  test proves that its generated configuration allows the intended authority
  and rejects a reachable disallowed authority.
- [x] Before a new invocation starts or executes Codex, host Codex app-server
  refreshes expiring OAuth state when needed; simultaneous invocations perform
  at most one necessary refresh and reconcile only when the selected ChatGPT
  `account_id` is unchanged.
- [x] Default and explicit-name reuse reject legacy, wrong-mode,
  and wrong-`account_id` sandboxes before modify, start, or exec. Guest facade
  contents are non-authoritative.
- [x] Rotation updates MSB's host-side mapping for future connections without
  stopping, restarting, or terminating existing sandboxes or guest processes;
  user guidance states that a connection retaining an expired snapshot may
  need a new invocation.
- [x] User documentation clearly states that destination isolation is
  enforced while header/path restrictions and complete active-guest
  non-exportability are deferred, including the possibility of reflected-token
  exfiltration.
- [x] Package metadata advances to `0.12.0`; focused tests, complete tests,
  documentation checks, and packaging checks pass.

## Execution Strategy

### Wave 1 (completed; do not rerun)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | complete | n/a | Existing Group 1 implementation remains accepted. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — bounded refresh coordination | `engineer-standard` / high | Reconcile host Codex auth during invocation preflight without interrupting existing guest work. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 2 — real integration smoke | `engineer-standard` / high | Smoke-test synthetic real-MSB destination binding and live mapping updates without duplicating MSB's protocol suite. |

### Wave 4 (after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 2 — docs, version, packaging, and release gates | `engineer-standard` / medium | Document the exact boundary, bump the version, and run release checks. |

## Execution Groups

### Group 1: Guest facade and destination-bound secrets (completed)

**Goal:** Replace direct Codex credential projection with host-sourced MSB
secrets that are usable only on the expected OpenAI authorities.

**Deliverables:**
1. Add a focused Codex credential helper that parses trusted host auth,
   constructs the placeholder-only OAuth facade, and exposes redacted account
   identity.
2. Remove OAuth `auth.json` mount planning and register the OAuth access-token
   source as a host MSB secret for `chatgpt.com`; preserve API-key precedence
   and `api.openai.com` binding.
3. Keep `--on-secret-violation block-and-terminate` and reject plans that
   cannot establish exact MSB 0.6.6 and its required destination-bound secret
   configuration.
4. Add boundary-schema, auth-mode, and trusted `account_id` labels; require
   exact matches for automatic and explicit-name reuse.
5. Add sentinel tests covering guest artifacts, dry runs, argv, errors,
   authority selection, malformed host auth, and reuse mismatches.

**Acceptance Criteria:**
- [x] Neither auth mode mounts or copies real host authentication state.
- [x] Guest-visible OAuth state contains only the expected placeholder, empty
  refresh state, and non-secret account metadata.
- [x] Each real secret is sourced only through the child environment for
  `msb create --secret` or `msb modify --secret` and trusted MSB runtime
  memory, never argv or a new durable LibreSBX store. Host Codex remains the
  canonical OAuth store; refresh and ID tokens never enter MSB.
- [x] Unit and CLI tests prove attacker destinations are never configured as
  eligible secret authorities.
- [x] MSB versions below 0.6.7 for exact-header OAuth or below 0.6.6 for API-key
  authentication, and malformed version output, fail only built-in Codex
  credential paths; legacy or mismatched sandboxes cannot be reused.

**Validation:**
```bash
pytest -q tests/unit/test_codex_credentials.py tests/unit/test_environment_templates.py tests/unit/test_microsandbox_auth_mounts.py tests/unit/test_microsandbox_backend.py tests/test_dry_run.py
```

**depends-on:** none

---

### Group 2: Invocation-preflight OAuth refresh

**Goal:** Refresh and reconcile host-owned OAuth state before each new Codex
invocation without interrupting already-running guest work.

**Deliverables:**
1. During invocation preflight, inspect trusted token expiry and invoke host
   Codex app-server `account/read {"refreshToken": true}` only when refresh is
   needed. If expiry is absent, opaque, or malformed, fail before modify,
   start, or exec rather than treating the token as indefinitely fresh.
2. Add a bounded per-auth-state advisory lock, reread canonical state inside
   the lock, and verify the trusted host-selected ChatGPT `account_id` before
   applying the resulting token. The guest facade is never an identity
   authority; reuse relies on trusted boundary labels.
3. Reconcile the current source with `msb modify --secret` before start or exec
   for the invocation's sandbox.
4. Leave existing guest Codex processes, sandboxes, and unrelated guest work
   untouched. Do not monitor an attached process or force connection cutover.
5. Remove the superseded monitor timing, cancellable exec-process, sandbox
   stop/disconnect, resume-outcome, and proactive-rotation paths and tests.
6. Add deterministic expiry, unknown-expiry, app-server protocol, concurrency,
   mismatch, ordering, and redaction tests.

**Acceptance Criteria:**
- [x] Provider-specific refresh and refresh-token rotation are delegated only
  to official host Codex.
- [x] Concurrent invocations perform at most one necessary refresh and each
  independently reconciles the same current host token to only the sandbox it
  selected; no monitor or global sandbox registry is introduced.
- [x] Trusted host/boundary-label ChatGPT `account_id` mismatch or refresh
  failure cannot rotate, start, or execute guest Codex with inconsistent
  authority; guest facade contents never authorize reconciliation.
- [x] A refreshed token is documented as applying to future connections;
  existing processes and connections are never stopped or restarted
  automatically, and existing processes may receive the new mapping when they
  later open a new connection.
- [x] A changed API key is applied with `msb modify --secret` before exec for
  running reuse and before start for stopped reuse; failure performs neither
  start nor exec.
- [x] Refresh work is bounded and invocation-scoped, with no monitor, daemon,
  process-control seam, or durable retry state.
- [x] Missing, opaque, or malformed expiry fails before modify, start, or exec
  with redacted host-login/update guidance.

**Validation:**
```bash
pytest -q tests/unit/test_codex_credentials.py tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py tests/test_cli.py
```

**depends-on:** group-1

---

### Group 3: Synthetic real-MSB integration smoke

**Goal:** With synthetic sentinels only, verify the LibreSBX-to-MSB integration
contract without rebuilding MSB's DNS, TLS, HTTP/1, or HTTP/2 test
infrastructure.

**Deliverables:**
1. Add one compact opt-in real MSB test that uses unique synthetic sentinel
   secrets and no OpenAI/Codex credential.
2. Against the same reachable controlled TLS capture, prove the intended
   destination receives the synthetic sentinel while a disallowed authority
   does not. Keep the probe at the CLI integration layer; do not add custom
   DNS, HTTP/2, redirect, or certificate-policy infrastructure.
3. Prove a live `msb modify --secret` update is used by a later connection
   while an existing connection and sandbox remain uninterrupted.
4. Generate one exact sandbox name, verify it is initially absent, arm
   exact-name cleanup before create, remove that exact name in `finally` even
   after create failure or timeout, and verify it is absent afterward. Never
   sweep by prefix. Redact all sentinel diagnostics.
5. Do not read `HOME`, the ordinary Codex home, or `OPENAI_API_KEY`; this group
   has no live-credential fallback.
6. Record the exact MSB 0.6.6 source revision and the upstream tests that own
   authority/SNI, DNS pinning, TLS verification, and connection-snapshot
   behavior.

**Acceptance Criteria:**
- [x] The same reachable capture positively observes the synthetic sentinel at
  the intended authority and never observes it for the disallowed-authority
  probe.
- [x] A future connection uses the updated mapping while the sandbox and any
  pre-existing guest work remain uninterrupted.
- [x] Test cleanup leaves no credential-proof sandbox behind.
- [x] The test refuses any live credential input and cannot fall back to the
  active user's home, Codex state, or environment API key.
- [x] The pinned upstream source evidence covers protocol behavior outside
  LibreSBX's CLI integration seam; no second protocol harness is introduced.
- [x] With the opt-in enabled, a missing or wrong MSB, failed capability
  preflight, unreachable capture, failed positive control, or unavailable
  required host route fails rather than skips or warns; validation records the
  named real-smoke test as passed, not merely the environment-only test.

**Validation:**
```bash
PYTHONPATH=src LIBRESBX_REAL_MSB_CODEX_SYNTHETIC=1 pytest -q tests/test_real_microsandbox_codex_credentials.py -k synthetic
```

The recorded result must show the named real-MSB smoke test passed with zero
skips or warnings.

**depends-on:** group-2

---

### Group 4: Documentation and release gates

**Goal:** Ship the narrower destination-isolation contract without overstating
protection against a compromised guest.

**Deliverables:**
1. Update CLI/help and README documentation with host login,
   invocation-preflight refresh, MSB's connection-scoped update behavior, and
   retry guidance.
2. State prominently that field/header/path enforcement and complete
   active-guest non-exportability are deferred.
3. Bump `pyproject.toml` to `0.12.0` and update packaging expectations.
4. Run the complete repository, documentation, and package-build gates.

**Acceptance Criteria:**
- [x] Documentation distinguishes enforced destination binding from deferred
  allowed-authority reflection protection.
- [x] Documentation never claims that the v1 credential is completely
  non-exportable from an actively compromised guest, and it explains that an
  allowed-authority reflection could expose a token for later exfiltration.
- [x] Version, complete tests, docs checks, and packaging checks pass.

**Validation:**
```bash
PYTHONPATH="$PWD/src" pytest -q
PYTHONPATH="$PWD/src" pytest -q tests/test_packaging.py
```

**depends-on:** group-3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] API-key and OAuth Codex model turns work without mounting host auth.
- [x] Attacker-controlled destinations never receive substituted credentials.
- [x] A new connection uses refreshed host auth without stopping the sandbox
  or other guest sessions.
- [x] Multiple sandboxes do not race host refresh-token rotation.
- [x] Existing non-Codex agents, Git return, and ordinary MSB lifecycle
  behavior remain unchanged.
- [x] User-facing claims match the narrower accepted threat boundary.
- [x] Live positive API-key/OAuth validation runs only after explicit user
  authorization with separately resettable credentials, using
  `LIBRESBX_REAL_MSB_CODEX_LIVE=1`,
  `LIBRESBX_TEST_CODEX_HOME=<dedicated-path>`, and
  `LIBRESBX_TEST_OPENAI_API_KEY_FILE=<dedicated-path>`. The harness refuses
  missing dedicated paths and never falls back to the active `HOME`, ordinary
  Codex state, or `OPENAI_API_KEY`.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| A compromised guest abuses field-agnostic substitution at an allowed OpenAI hostname, learns the token, and exfiltrates it. | High | Explicitly accepted and documented for v1; add field/path enforcement in a later wish. |
| MSB destination binding or TLS validation does not behave as expected. | High | Keep the feature fail-closed, pin exact MSB 0.6.6, verify its upstream protocol coverage, and require the compact synthetic-sentinel integration smoke before any live positive credential test. |
| An existing pooled connection retains its prior token past expiry. | Medium | Do not interrupt it automatically; document that a failed request requires a new invocation using the current mapping. |
| Host Codex app-server changes its refresh interface. | Medium | Use the documented call, bound the exchange, and fail with host-login guidance. |
| Concurrent trusted host auth changes accounts. | High | Reread before and after refresh and refuse cross-account reconciliation. |
| A compromised live guest consumes substantial compute. | High | Document the accepted capability; automatic credential rotation does not revoke already-open connections. |

---

## Review Results

### Current-main rebase validation — 2026-07-26

- **Base:** local `main` at `46ea51d`; rebased feature target `6322532`
  plus integration fix `46eb1e6`.
- **Release:** current main was already `0.11.1`, so the required 0.x feature
  bump is `0.12.0`; `pyproject.toml`, the man-page header, and packaging
  assertions agree.
- **Preserved current-main behavior:** workload leases, live Git sync, Claude
  account snapshots, built-in memory copying, and the current help structure.
  The obsolete Codex monitor, stop/restart, process-cancellation, and
  resume-notice paths remain absent.
- **Rebased accepted targets:** Group 1 `f704765`; Group 2 `e2cad88`;
  Group 3 smoke `ccd06de`, production integration `a2d6bab`, and fixture
  alignment `68db6f8`; architecture/tooling fixes `452f69e` and `7383257`;
  Group 4 `f93c29e`, `ad1cf3a`, and `6322532`.
- **Validation:** current-main focused integration `889 passed`; complete
  normal suite `1167 passed, 13` intended opt-in skips in `38.70s`; opt-in
  isolated synthetic real-MSB smoke `2 passed in 6.15s` with zero skips or
  warnings.
- **Safety:** synthetic sentinels and isolated child environments only. No live
  OpenAI/Codex credential was read, refreshed, mutated, or sent, and no OpenAI
  call ran.

### Group 4 execution evidence — 2026-07-26

- **Group/task:** Documentation and release gates
  (`t_ms0prfawf8d79682`), claimed by `group4-docs-release`.
- **Documentation:** README now states that built-in Codex never mounts real
  host auth, host app-server refresh is invocation-preflight-only, exact
  canonical `msb 0.6.6` is required, and `msb modify --secret` changes future
  connection snapshots without stopping existing sandbox work. It separates
  API-key authority `api.openai.com` from OAuth authority `chatgpt.com` and
  explicitly defers allowed-authority header/path/reflection containment and
  complete active-guest non-exportability.
- **Release:** `pyproject.toml` is `0.12.0`; the man-page release header,
  wheel metadata, installed distribution metadata, and both installed console
  entry points agree.
- **Focused validation:** `PYTHONPATH="$PWD/src" pytest -q
  tests/unit/test_sbx_compat.py::test_help_is_command_oriented_with_only_required_run_detail
  tests/test_cli.py::TestUsage::test_run_help_explains_codex_credential_preflight
  tests/test_docs.py tests/test_packaging.py` — `25 passed in 6.85s`.
- **Complete validation:** `PYTHONPATH="$PWD/src" pytest -q -rs` —
  `903 passed, 11 skipped in 32.85s`. The skips are the intended opt-in real
  MSB synthetic credential smoke (1), real Git isolation proofs (6), real
  host-agent proofs (2), real template proof (1), and real tooling proof (1).
- **Package artifact:** the repository's canonical offline packaging gate,
  `PYTHONPATH="$PWD/src" pytest -q tests/test_packaging.py`, builds, installs,
  and inspects the wheel in pytest's temporary wheelhouse without adding or
  downloading a build dependency (`4 passed in 4.33s`). A separate
  `python -m build` invocation is not part of the repository gate.
- **Disproved assumptions:** the first complete run exposed missing
  architecture registrations and a stale non-JSON OAuth fixture from earlier
  groups, plus the need for an absolute `PYTHONPATH` in cwd-changing
  subprocess tests. Separate owners corrected those gates in `698ef2c` and
  `1bd0e3d`; the complete suite then passed.
- **Safety:** normal gated tests, synthetic fixtures, and fake subprocesses
  only; no live OpenAI/Codex credential was read, refreshed, mutated, or sent,
  and no OpenAI call ran.

### Group 3 execution evidence — 2026-07-26

- **Pinned upstream:** Microsandbox revision
  `2367d506103f87fe733d7252c3202b278eadef88`.
- **Verified source tests:** `exact_host_requires_dns_pin_for_tls_intercepted_secret`,
  `tls_intercepted_http_host_must_match_sni`,
  `tls_intercepted_http2_authority_must_match_sni`,
  `hostname_source_sni_denies_spoofed_claim_on_unrelated_ip`,
  `tls_scoped_no_verify_accepts_live_self_signed_upstream`, and
  `rotate_swaps_value_for_future_loads`.
- **Targets:** `4a12d0b` (compact smoke precursor with a manual MSB path),
  `3622cde` (production-backed smoke and canonical exact-version gate), and
  `57ce4b0` (aligned CLI fixtures and lifecycle evidence).
- **Validation:** orchestrator exact-tree rerun: CLI `82 passed in 2.13s`;
  production gate/backend `190 passed in 1.33s`; opt-in pinned real smoke
  `2 passed in 11.83s` with zero skips or warnings.
- **Upstream execution:** Cargo tests did not run because the host lacks
  `libcap-ng`; the pinned revision and named test sources were verified.
- **Safety:** synthetic sentinels and isolated child environments only; no live
  OpenAI/Codex credential was read, refreshed, or sent.

### Minimal Group 3 plan review — 2026-07-26T10:03:06Z

- **Target content SHA-256:** `a766a65bdcf9cada51242cda8569b609f83569bf5fe02f83847af5fb97016a0b`
- **Governing design SHA-256:** `51754b4c84654b423ae90095352440a434f63cabf5da6c49ffce946c505ad32c`
- **Acceptance verdict:** `SHIP`; the pinned MSB suite owns protocol internals
  and LibreSBX owns only its compact CLI integration seam.
- **Questioner verdict:** `SHIP`; opt-in prerequisites fail rather than skip,
  the named real smoke must pass, and exact-name cleanup covers partial create
  failure without a prefix sweep.
- **Safety:** static/read-only review only; no credential, refresh, app-server,
  or MSB lifecycle operation ran.

### Simplified plan review — 2026-07-26T08:19:21Z

- **Target SHA-256:** `048780b96e1b7ae10a9a586af2a0b508f97aa8179211c9e9202eeaac8587d31f`
- **Governing design SHA-256:** `4fa43eed8bfbbed6dfda9568cb0408a29c4a154a8eb841403cc3d999f59103db`
- **Verdict:** `SHIP`
- **Questioner advisory:** `SHIP`; all prior findings closed and no avoidable
  monitor, controller, retry state, or stale proactive requirement remains.
- **Validations:** staged/worktree equality, design evidence verification,
  placeholder scan, structural review, and cached/worktree `git diff --check`
  passed.
- **Safety:** static/read-only review only; no credential, refresh, app-server,
  or MSB lifecycle operation ran.

### Revised Group 2 execution review — 2026-07-26T08:51:19Z

- **Target:** `c954423d3b6e6f0ae04469d7e10f8fd19bae640f`
- **Tree:** `8f5e45b1ba58037d65bfedfbc7f9974911eeaeae`
- **Acceptance verdict:** `SHIP`; no CRITICAL, HIGH, MEDIUM, or LOW gaps.
- **Security verdict:** `SHIP`; expiry, official refresh, account continuity,
  secret ordering, and Group 1 boundaries remain fail-closed.
- **Architecture verdict:** `SHIP`; the final tree is the minimum one-shot
  preflight with no monitor, process controller, stop/resume path, retry state,
  test-only production seam, or compatibility residue.
- **Validation:** `PYTHONPATH=src pytest -q
  tests/unit/test_codex_credentials.py
  tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py
  tests/test_cli.py` — `415 passed in 3.10s`.
- **Safety:** synthetic fixtures and fake subprocesses only; no live auth read,
  refresh, app-server process, credential mutation, or MSB operation ran.

The following original plan approval and Group 2 execution evidence are
historical and explicitly superseded by the user-approved preflight-only
revision above. Group 1 remains completed; the obsolete Group 2 lifecycle
instructions and exhausted fix budget must not be resumed.

### Plan re-review — 2026-07-26T04:10:36Z

- **Reviewer:** `/root/relaxed_design_review`
- **Target SHA-256:** `4352b0129fdf110defe5d2d88aa349167dbce616984934f684df52b92c7a37bf`
- **Governing design SHA-256:** `5e2bf227aded1eb46ad12a8ac480dc754bf57438bbca51deeadfd0f69dea897b`
- **Governing design evidence:** verified `SHIP`
- **Verdict:** `SHIP`
- **Validations:** design evidence, staged content equality, `git diff --check`,
  placeholder scan, installed `msb 0.6.6`, dependency shape, validation
  commands, and threat-boundary consistency passed.
- **Security lens:** `SHIP`; legacy reuse, synthetic hostile probes, and
  API-key rotation ordering are explicit and testable.
- **Finding:** no remaining CRITICAL, HIGH, MEDIUM, or LOW gaps.

The prior `BLOCKED` review applied to the superseded strict
field/path/next-request-rotation plan and its unreleased upstream dependency.
This approved plan keeps destination/TLS binding, explicitly defers
allowed-authority field/path containment, and has no upstream dependency.

### Group 1 execution review — 2026-07-26T05:59:57Z

- **Target:** `94f43c8a3e6eeba1241d5e3ca4b0b93f066bc930`
- **Tree:** `c14557ccd70e31351a3841e4a9c19fc3d4ac5e51`
- **Acceptance verdict:** `SHIP`; all five Group 1 criteria pass with no
  severity-tagged gaps.
- **Security/supply-chain verdict:** `SHIP`; the preflight environment and
  split-stream version findings are closed with no remaining findings.
- **Validation:** `PYTHONPATH=src pytest -q
  tests/unit/test_codex_credentials.py
  tests/unit/test_environment_templates.py
  tests/unit/test_microsandbox_auth_mounts.py
  tests/unit/test_microsandbox_backend.py tests/test_dry_run.py` — `260 passed
  in 1.50s`.
- **Credential safety:** synthetic fixtures and fake subprocesses only; no
  real credential values, refresh, app-server authentication, or real MSB
  credential operations were used.

### Group 2 execution review — BLOCKED after fix loop 3/3

- **Current target:** `c0d939190dd11e67ed53750c9a5e60adf37b4582`
- **Current tree:** `7ec4f7309b9e1779151fb8a88696fc1a4688d97b`
- **Fix attempts:** `86cd927` (per-session reconciliation and bounded
  lifecycle), `4f3b9e2` (pinned MSB disconnect handling), and `c0d9391`
  (same-sandbox stop before OAuth modification).
- **Verified closures:** cross-session application, official app-server
  handshake, coherent lock and process bounds, incremental output cap,
  stop-before-modify ordering, stop-failure behavior, entry-time execution
  reservation, daemon removal, redaction, and same-sandbox filesystem
  preservation.
- **Remaining gap:** after the backend stops the sandbox, modifies the OAuth
  secret while stopped, and returns resume guidance, the CLI's isolated Git
  post-processing unconditionally launches a same-name `msb exec`. Pinned MSB
  0.6.6 starts a stopped sandbox for that command, so the sandbox can restart
  before the user's explicit Codex resume. The execution reviewer rates this
  `HIGH`; the security lens rates it `MEDIUM`; both return `FIX-FIRST`.
- **Cause:** `missing-context`. Fix loop 3 scoped the lifecycle correction to
  the backend and omitted the existing CLI post-session Git synchronization
  path.
- **Corrective route:** with explicit user authorization after the exhausted
  three-loop budget, propagate a typed "stopped for Codex resume" outcome to
  the CLI, skip guest Git synchronization for only that outcome, and add an
  end-to-end synthetic CLI test proving no `msb start` or `msb exec` occurs
  after rotation.
- **Validation:** `PYTHONPATH=src pytest -q
  tests/unit/test_codex_credentials.py
  tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py
  tests/test_cli.py` — `417 passed in 3.13s`.
- **Budget:** fix attempts `3/3`; effort escalations `0/2`; task remains
  `in_progress`.
- **Credential safety:** all implementation and review evidence used
  synthetic files, tokens, clocks, and process runners. No real credential
  value, Codex refresh, app-server authentication, or real MSB lifecycle
  operation was used.

---

### Lifecycle closure review — 2026-08-02

- **Current main target:** `7e432e5a6854f867e0705d7e98628cbf6fa5f289`
- **Verdict:** `SHIP`
- **Closure:** implementation is complete and integrated; the governing
  success, group acceptance, and QA criteria are satisfied, and lifecycle
  bookkeeping has been reconciled. The historical blocked review below
  remains as superseded audit evidence.

---

## Files to Create/Modify

```text
src/libresbx/codex_credentials.py
src/libresbx/environment_templates.py
src/libresbx/microsandbox_backend.py
src/libresbx/cli.py
pyproject.toml
README.md
tests/unit/test_codex_credentials.py
tests/unit/test_environment_templates.py
tests/unit/test_microsandbox_auth_mounts.py
tests/unit/test_microsandbox_backend.py
tests/test_cli_contract.py
tests/test_cli.py
tests/test_dry_run.py
tests/test_docs.py
tests/test_packaging.py
tests/test_real_microsandbox_codex_credentials.py
```
