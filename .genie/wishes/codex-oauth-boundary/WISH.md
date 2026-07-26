# Wish: Codex host-mediated credentials

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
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
- Delegate proactive OAuth refresh to trusted host `codex app-server`, use a
  bounded cross-process lock, and enforce continuity of the selected ChatGPT
  `account_id`.
- Reconnect or restart guest Codex after rotation when current MSB connection
  snapshots require it, preserving the sandbox and guest filesystem workspace.
- Add deterministic tests, opt-in real boundary coverage, documentation,
  packaging coverage, and the `0.11.0` feature version bump.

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

### Execution safety constraint

- Until the user explicitly authorizes testing with a separate, resettable
  credential set, implementation and deterministic tests must not refresh,
  rotate, reconcile, mutate, or exercise any real OpenAI/Codex credential.
- The credentials used by the active development session are strictly
  off-limits. Use synthetic sentinels, fixtures, and mocked subprocesses only.
- Group 3's opt-in real-credential validation remains unexecuted until that
  explicit authorization and separate credential set are available.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Keep refresh tokens and real `auth.json` on the trusted host. | Durable refresh authority must never be guest-owned. |
| 2 | Keep API-key and OAuth secrets destination-bound to their OpenAI hostnames and verified TLS peers. | MSB must never substitute or directly transmit the real credential to an attacker-controlled hostname or IP. |
| 3 | Ship on current MSB destination binding without field/path policy. | The user explicitly deferred stronger allowed-authority enforcement. |
| 4 | Use official host Codex app-server for OAuth refresh. | LibreSBX should not reimplement provider-specific OAuth or refresh-token rotation. |
| 5 | Serialize refresh and reconnect after secret rotation. | This prevents concurrent refresh races and handles current connection-scoped MSB snapshots honestly. |
| 6 | Preserve sandbox and guest filesystem workspace state if guest Codex must restart. | Token continuity should not discard the user's work. |
| 7 | Pin the first boundary to exact MSB 0.6.6. | The destination/TLS contract is security-critical and must not be assumed for unreviewed versions. |
| 8 | Admit reuse only when trusted boundary labels match. | Secret rotation cannot remove a legacy sandbox's live auth mount or safely change its auth identity. |

## Simplicity Case

- **Simplest complete design:** reuse MSB's existing destination-bound API-key
  secret mechanism for OAuth, add one placeholder-only facade, and ask host
  Codex to refresh.
- **Added machinery:** one advisory lock is required for concurrent sessions;
  account continuity avoids cross-account rotation; explicit reconnection is
  required by current MSB connection snapshots; three trusted reuse labels
  prevent adopting legacy or mismatched sandboxes.
- **Deferred until measured:** field/header/path policy waits for an upstream
  interface or demonstrated allowed-authority reflection; reactive refresh
  waits for failures that proactive refresh plus reconnect cannot handle.
- **Complexity removed:** no custom proxy, route table, capability protocol,
  daemon, OAuth implementation, token cache, refresh database, or upstream
  dependency.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] No built-in Codex plan, dry run, launch, reuse, or diagnostic mounts,
  copies, directly projects, or persists the host's real `auth.json`, refresh
  token, ID token, API key, or OAuth access token in normal guest-visible
  state.
- [ ] API-key and OAuth model requests succeed using placeholders backed by
  host secrets restricted to `api.openai.com` and `chatgpt.com`.
- [ ] Exact MSB 0.6.6 is required, and alternate hostname, raw IP,
  non-default port, Host/`:authority` versus SNI mismatch, forged allowed SNI
  to an attacker IP, cross-authority redirect, DNS redirection/rebinding,
  invalid TLS peer, and disabled TLS verification cases never cause MSB to
  send the real credential.
- [ ] Host Codex app-server refreshes expiring OAuth state; simultaneous
  LibreSBX sessions perform at most one necessary refresh and reconcile the
  resulting token only when the selected ChatGPT `account_id` is unchanged.
- [ ] Default and explicit-name reuse reject legacy, wrong-mode,
  wrong-`account_id`, and tampered-facade sandboxes before modify, start, or
  exec.
- [ ] Rotation establishes a new guest Codex connection before further
  authenticated work, or exits that Codex process with clear resume guidance
  while preserving the sandbox and guest filesystem workspace.
- [ ] User documentation clearly states that destination isolation is
  enforced while header/path restrictions and complete active-guest
  non-exportability are deferred, including the possibility of reflected-token
  exfiltration.
- [ ] Package metadata advances to `0.11.0`; focused tests, complete tests,
  documentation checks, and packaging checks pass.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — auth contract plus backend integration | `engineer-standard` / high | Replace the OAuth mount with the placeholder facade and destination-bound MSB secret. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 4 — process orchestration and shared refresh state | `engineer-complex` / high | Add host Codex refresh coordination, lifecycle reconciliation, and reconnect behavior. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 3 — real security integration proof | `engineer-standard` / high | Prove destination binding and functional API-key/OAuth use with real MSB. |

### Wave 4 (after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 2 — docs, version, packaging, and release gates | `engineer-standard` / medium | Document the exact boundary, bump the version, and run release checks. |

## Execution Groups

### Group 1: Guest facade and destination-bound secrets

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
- [ ] Neither auth mode mounts or copies real host authentication state.
- [ ] Guest-visible OAuth state contains only the expected placeholder, empty
  refresh state, and non-secret account metadata.
- [ ] Each real secret is sourced only through the child environment for
  `msb create --secret` or `msb modify --secret` and trusted MSB runtime
  memory, never argv or a new durable LibreSBX store. Host Codex remains the
  canonical OAuth store; refresh and ID tokens never enter MSB.
- [ ] Unit and CLI tests prove attacker destinations are never configured as
  eligible secret authorities.
- [ ] Non-0.6.6 or malformed MSB version output fails only built-in Codex
  credential paths, and legacy or mismatched sandboxes cannot be reused.

**Validation:**
```bash
pytest -q tests/unit/test_codex_credentials.py tests/unit/test_environment_templates.py tests/unit/test_microsandbox_auth_mounts.py tests/unit/test_microsandbox_backend.py tests/test_dry_run.py
```

**depends-on:** none

---

### Group 2: Host-owned OAuth refresh and lifecycle

**Goal:** Keep attached OAuth sessions usable across expiry without giving
refresh authority to the guest or racing concurrent sandboxes.

**Deliverables:**
1. Add an invocation-scoped supervisor that observes trusted token expiry and
   invokes host Codex app-server
   `account/read {"refreshToken": true}` before expiry.
2. Add a bounded per-auth-state advisory lock, reread canonical state inside
   the lock, and verify the facade's selected ChatGPT `account_id` before
   rotation.
3. Reconcile the current source before running or starting a reused sandbox,
   then establish a new guest Codex connection after rotation.
4. Preserve sandbox and guest filesystem workspace state and surface redacted
   resume guidance when the current Codex process must exit.
5. Add deterministic clock, process, concurrency, mismatch, shutdown, and
   redaction tests.

**Acceptance Criteria:**
- [ ] Provider-specific refresh and refresh-token rotation are delegated only
  to official host Codex.
- [ ] Concurrent sessions perform at most one necessary refresh and each
  attached invocation independently reconciles the same current host token to
  only its owned sandbox; no global sandbox registry is introduced.
- [ ] ChatGPT `account_id` mismatch or refresh failure cannot rotate, start, or
  execute guest Codex with inconsistent authority.
- [ ] A refreshed token is never assumed to replace a pooled connection;
  reconnect or explicit resume occurs first.
- [ ] A changed API key is applied with `msb modify --secret` before exec for
  running reuse and before start for stopped reuse; failure performs neither
  start nor exec.
- [ ] Supervisor teardown is bounded and leaves no daemon or durable retry
  state.

**Validation:**
```bash
pytest -q tests/unit/test_codex_credentials.py tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py tests/test_cli.py
```

**depends-on:** group-1

---

### Group 3: Real destination-boundary proof

**Goal:** Prove that normal Codex use works while credentials are never
substituted onto connections to attacker-controlled destinations.

**Deliverables:**
1. Add an opt-in real MSB/Codex test for API-key and OAuth model requests.
2. Using unique synthetic sentinel secrets only, attempt placeholder use
   against attacker hostnames, raw IPs, redirected
   authorities, non-default ports, Host/`:authority` versus SNI mismatch,
   forged allowed SNI to an attacker IP, cross-authority redirects, DNS
   redirection/rebinding, invalid TLS identity, and disabled upstream TLS
   verification; prove no real credential reaches the capture endpoint.
3. Use live credentials only for positive requests to the expected OpenAI
   authorities; exercise OAuth refresh and the required reconnect/resume path
   without routing live credentials through hostile capture cases.
4. Clean every test sandbox in `finally` and redact all sentinel diagnostics.

**Acceptance Criteria:**
- [ ] Real API-key and OAuth compute succeeds through the expected OpenAI
  authorities.
- [ ] Every attacker-destination case observes no real credential and fails
  according to MSB's destination policy.
- [ ] Refresh followed by reconnect uses the new access token without losing
  sandbox or workspace state.
- [ ] Test cleanup leaves no credential-proof sandbox behind.

**Validation:**
```bash
LIBRESBX_REAL_MSB_CODEX_CREDENTIALS=1 pytest -q tests/test_real_microsandbox_codex_credentials.py
```

**depends-on:** group-2

---

### Group 4: Documentation and release gates

**Goal:** Ship the narrower destination-isolation contract without overstating
protection against a compromised guest.

**Deliverables:**
1. Update CLI/help and README documentation with host login, refresh,
   reconnect, supported MSB behavior, and recovery guidance.
2. State prominently that field/header/path enforcement and complete
   active-guest non-exportability are deferred.
3. Bump `pyproject.toml` to `0.11.0` and update packaging expectations.
4. Run the complete repository, documentation, and package-build gates.

**Acceptance Criteria:**
- [ ] Documentation distinguishes enforced destination binding from deferred
  allowed-authority reflection protection.
- [ ] Documentation never claims that the v1 credential is completely
  non-exportable from an actively compromised guest, and it explains that an
  allowed-authority reflection could expose a token for later exfiltration.
- [ ] Version, complete tests, docs checks, and packaging checks pass.

**Validation:**
```bash
pytest -q
python -m build
```

**depends-on:** group-3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] API-key and OAuth Codex model turns work without mounting host auth.
- [ ] Attacker-controlled destinations never receive substituted credentials.
- [ ] OAuth continues after host refresh and guest reconnect without losing the
  sandbox workspace.
- [ ] Multiple sandboxes do not race host refresh-token rotation.
- [ ] Existing non-Codex agents, Git return, and ordinary MSB lifecycle
  behavior remain unchanged.
- [ ] User-facing claims match the narrower accepted threat boundary.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| A compromised guest abuses field-agnostic substitution at an allowed OpenAI hostname, learns the token, and exfiltrates it. | High | Explicitly accepted and documented for v1; add field/path enforcement in a later wish. |
| MSB destination binding or TLS validation does not behave as expected. | High | Keep the feature fail-closed and require synthetic-sentinel capture tests before any live positive credential test. |
| Reconnection disrupts an interactive Codex session. | Medium | Preserve sandbox and guest filesystem workspace state and provide deterministic resume guidance. |
| Host Codex app-server changes its refresh interface. | Medium | Use the documented call, bound the exchange, and fail with host-login guidance. |
| Concurrent trusted host auth changes accounts. | High | Reread before and after refresh and refuse cross-account reconciliation. |
| A compromised live guest consumes substantial compute. | High | Document the accepted capability; stopping the sandbox removes its usable substitution channel. |

---

## Review Results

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
