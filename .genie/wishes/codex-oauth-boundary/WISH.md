# Wish: Codex host-mediated credentials

| Field | Value |
|-------|-------|
| **Status** | BLOCKED |
| **Slug** | `codex-oauth-boundary` |
| **Date** | 2026-07-26 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `wish/codex-oauth-boundary` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/codex-oauth-boundary/DESIGN.md) |

## Summary

Replace LibreSBX's live guest mount of host Codex OAuth state with
host-mediated Microsandbox secret use for both ChatGPT OAuth and API keys. A
compromised guest may spend only through the live, four-route Codex compute
channel; it cannot read, reflect, mint, or retain reusable account credentials.

The implementation is fail-closed and depends on an upstream MSB
credential-use policy contract that current MSB 0.6.6 does not provide:
Authorization-field-only substitution, exact compute-route restriction, and
next-request rotation or connection draining, all exposed through a
machine-readable capability indicator.

## Scope

### IN

- Remove every built-in Codex projection of the host's real `auth.json`.
- Pin the built-in guest client contract to `@openai/codex@0.145.0` and verify
  the exact `codex-cli 0.145.0` runtime before credential use.
- Model API-key and OAuth credentials as host-only child-environment sources
  for `msb create --secret` and `msb modify --secret`.
- Query and require the upstream MSB field, route, violation, and
  next-request-rotation capability contract before create, start, or exec.
- Bind credential substitution to the exact complete
  `Authorization: Bearer` field and the four reviewed Codex compute tuples:
  `api.openai.com:443 POST/GET /v1/responses` and
  `chatgpt.com:443 POST/GET /backend-api/codex/responses`, with GET accepted
  only for a valid WebSocket upgrade.
- Generate the reviewed `chatgptAuthTokens` guest facade with placeholder-only
  access state, empty refresh state, non-secret `last_refresh`, and the exact
  deliberately non-authoritative local metadata JWT.
- Delegate proactive OAuth refresh to the trusted host Codex app-server's
  token-free `account/read {"refreshToken": true}` operation.
- Serialize refreshers, enforce account/workspace continuity, reconcile secrets
  before every reuse, and rotate a stopped sandbox before starting it.
- Add credential-boundary schema/auth/account/client identity to reuse
  eligibility so legacy live-mounted or mismatched sandboxes are never reused.
- Add deterministic unit/CLI coverage, opt-in real MSB/Codex security proofs,
  documentation, packaging coverage, and the `0.9.0` feature version bump.

### OUT

- A LibreSBX proxy, OAuth implementation, credential daemon, token cache,
  general policy engine, secret manager, trust database, or refresh database.
- Guest login, logout, account switching, refresh, Agent Identity bootstrap,
  credential management, or any credential-bearing OpenAI route beyond the
  four pinned compute tuples.
- Support for guest Codex versions other than exactly 0.145.0 in this
  credential boundary.
- Provider-general brokering, including Claude.
- Spend quotas, rate limiting, or preventing a compromised live guest from
  consuming compute through the deliberately granted compute routes.
- Shipping a weaker fallback on MSB 0.6.6 or inferring capabilities from an MSB
  version string.
- Active capability-probe sandboxes or guest-triggered refresh in v1.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Keep API keys and every real OAuth bearer outside guest-visible state. | Hiding only the refresh token still leaves immediately reusable stolen authority. |
| 2 | Depend on upstream MSB field/route/rotation policy rather than add a LibreSBX proxy. | MSB is the existing egress trust boundary; duplicating it would create a new protocol and lifecycle. |
| 3 | Restrict authenticated requests to four immutable Codex 0.145.0 compute tuples. | Authority-only substitution permits reflection and credential-minting routes, violating compute-only use. |
| 4 | Pin the fallback and accepted guest client to exact Codex 0.145.0. | The route and facade contracts are security properties of a specific reviewed client build. |
| 5 | Use an exact synthetic `chatgptAuthTokens` facade. | Codex receives local routing metadata and a stable placeholder without any provider-signed ID/access/refresh token. |
| 6 | Refresh only through host app-server `account/read`. | Official Codex owns the OAuth protocol and canonical host state while the operation response carries no token. |
| 7 | Rotate before every reuse and before starting a stopped sandbox. | Secret source references are resolved by create/modify; start does not ingest a credential. |
| 8 | Put boundary schema, auth mode, client contract, and account identity in reuse eligibility. | A legacy or mismatched persistent sandbox may retain the old live mount or bind the wrong account metadata. |
| 9 | Fail closed when any host auth, Codex, MSB, route, account, or lifecycle invariant is absent. | Compatibility fallback would silently weaken the user-requested boundary. |

## Simplicity Case

- **Simplest complete design:** one small pure Codex credential-contract module,
  MSB's existing host-side secret source, a static four-route policy, a static
  non-secret OAuth facade, and an invocation-scoped host refresh supervisor.
- **Added machinery:** exact route gating is required to prevent allowed-host
  reflection and child-credential minting; client pinning keeps that route set
  reviewable; a reuse schema prevents legacy live mounts; one bounded advisory
  lock prevents concurrent refresh-token races; machine-readable capability
  discovery prevents unsupported MSB behavior from running.
- **Deferred until measured:** guest-triggered refresh waits for observed
  early-401 failures after proactive refresh; another Codex version requires a
  separately reviewed immutable contract; provider generalization and quota
  policy require separate user needs.
- **Complexity removed:** no proxy, daemon, OAuth client, token cache, active
  probe sandbox, general route-policy language, retry state machine, secret
  store, or compatibility branch.

## Dependencies

**depends-on:** superradcompany/microsandbox/credential-use-policy-v1
**blocks:** none

## Success Criteria

- [ ] No built-in Codex plan, dry run, launch, reuse, or diagnostic mounts,
  copies, prints, or stores the real host `auth.json`, API key, OAuth ID token,
  access token, or refresh token in guest-visible or durable MSB state.
- [ ] API-key and OAuth guests observe only deterministic MSB placeholders;
  credential substitution occurs only in the complete Authorization Bearer
  field on the four pinned compute tuples.
- [ ] Placeholder use in any other field, authority, method, path, malformed
  path alias, non-WebSocket GET, or credential/bootstrap route is blocked and
  terminates the sandbox without sending a request or exposing a sentinel.
- [ ] Codex 0.145.0 model turns and remote compaction work in both auth modes,
  while no reusable bearer, agent identity, private key, or other child
  credential appears in guest state after real traffic.
- [ ] An expiring OAuth access token is refreshed through the official host
  app-server, rotated into MSB, and used by the next matching request even over
  a previously pooled connection; guest facade and sandbox identity remain
  stable.
- [ ] Concurrent refreshers perform at most one necessary refresh, and any
  pre/post-refresh account or workspace mismatch fails redacted without
  rotating into the guest's existing facade.
- [ ] New, running-reuse, and stopped-reuse lifecycle ordering is exact:
  create-with-secret; modify-before-exec; modify-while-stopped-before-start.
  Failed preflight or modify never starts or executes the guest.
- [ ] Legacy live-mounted, wrong-mode, wrong-account, wrong-client, and
  wrong-boundary sandboxes are ineligible for automatic or explicit-name reuse.
- [ ] MSB 0.6.6, missing machine-readable policy capabilities, missing/malformed
  host auth, incompatible Codex, and refresh/TLS failures all fail before
  credential-bearing guest execution with bounded redacted errors.
- [ ] The implementation advances package metadata to `0.9.0`, focused and
  complete repository tests pass, packaging checks pass, and documentation
  states both the non-exportability guarantee and accepted live compute abuse.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — security-sensitive credential routing contract | `engineer-standard` / high | Implement pure credential parsing, facade, pinned-client, and policy contracts. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 4 — orchestration plus persistent lifecycle state | `engineer-complex` / high | Integrate MSB capability gating, secret policy, rotation ordering, and reuse eligibility. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 4 — host process orchestration plus refresh concurrency | `engineer-complex` / high | Add host-owned OAuth refresh supervision and account continuity. |

### Wave 4 (after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 4 — real security proof plus release/CI surface | `engineer-complex` / high | Prove the boundary end to end, document it, bump version, and run release gates. |

## Execution Groups

### Group 1: Codex credential and client contracts

**Goal:** Represent built-in Codex authentication without putting real
credential material in a guest artifact.

**Deliverables:**
1. Add a focused `codex_credentials` module for trusted host auth parsing,
   exact account identity, the reviewed synthetic JWT/facade, MSB placeholders,
   and the four immutable route-policy tuples.
2. Pin the fallback package to `@openai/codex@0.145.0` and add exact runtime
   client-contract validation.
3. Replace OAuth mount planning with a non-secret facade projection and
   host-only secret-source metadata; preserve API-key precedence.
4. Add sentinel-based pure tests for facade schema, JWT serialization,
   malformed auth rejection, route constants, version checks, and planning
   redaction.

**Acceptance Criteria:**
- [ ] Planning in either auth mode contains no real host credential or host auth
  mount and exposes only the expected placeholder/facade.
- [ ] The facade matches the exact reviewed `chatgptAuthTokens` schema and
  deliberately non-authoritative three-segment metadata token.
- [ ] Any non-0.145.0 built-in Codex runtime fails before credential use.
- [ ] Unit tests prove unique sentinels are absent from plans, argv, rendered
  dry runs, projections, errors, and serialized guest artifacts.

**Validation:**
```bash
pytest -q tests/unit/test_codex_credentials.py tests/unit/test_environment_templates.py tests/unit/test_microsandbox_auth_mounts.py tests/test_dry_run.py
```

**depends-on:** none

---

### Group 2: MSB policy, rotation, and reuse lifecycle

**Goal:** Make Microsandbox the fail-closed, compute-route-only credential-use
boundary across create and persistent reuse.

**Deliverables:**
1. Query the upstream machine-readable MSB credential-policy capabilities and
   require exact field/location, four-route, violation, and next-request
   rotation semantics for both auth modes.
2. Emit the field/authority/method/path-bound secret policy and
   block-and-terminate behavior without credential values in argv or durable
   configuration.
3. Implement exact lifecycle ordering: create with secret; running reuse
   modifies before exec; stopped reuse modifies while stopped before start.
4. Add credential-boundary schema, auth mode, account/client contract identity
   and exact selection checks for automatic and explicit-name reuse.
5. Add fake-process tests covering ordering, failure interruption, pooled
   rotation capability, legacy/mode/account/client mismatches, and no-request
   violation semantics.

**Acceptance Criteria:**
- [ ] Unsupported MSB, including 0.6.6, fails redacted before create/start/exec
  and no active probe sandbox is created.
- [ ] The only policy-eligible uses are complete Authorization Bearer values on
  the four exact tuples; every other placeholder occurrence terminates.
- [ ] API-key changes and OAuth rotations are reconciled before workload
  traffic, including stopped persistent sandboxes.
- [ ] A failed preflight or modify cannot start or execute the sandbox.
- [ ] No pre-feature, wrong-mode, wrong-account, or wrong-client sandbox is
  reused, including through explicit `--name`.

**Validation:**
```bash
pytest -q tests/unit/test_microsandbox_backend.py tests/unit/test_microsandbox_auth_mounts.py tests/test_cli_contract.py tests/test_cli.py tests/test_dry_run.py
```

**depends-on:** group-1

---

### Group 3: Host-owned OAuth refresh

**Goal:** Keep long-running ChatGPT OAuth sessions usable without transferring
refresh authority into the guest.

**Deliverables:**
1. Add an invocation-scoped supervisor that observes trusted JWT expiry and
   invokes the host Codex app-server's token-free
   `account/read {"refreshToken": true}` operation inside the pre-expiry
   window.
2. Add a bounded per-auth-state advisory lock, canonical-state rereads, exact
   account/workspace continuity checks, and current-token reconciliation into
   the active sandbox.
3. Bound, parse, sanitize, and discard app-server stdout/stderr; surface
   redacted host-login guidance for unavailable, malformed, expired, or
   permanently failed refresh.
4. Add deterministic clock/process/concurrency tests for refresh timing,
   single-refresh serialization, same-account rotation, mismatch rejection,
   transient observation behavior, shutdown, and sentinel redaction.

**Acceptance Criteria:**
- [ ] The supervisor delegates OAuth protocol work only to official host Codex
  and never reads a token from the app-server response.
- [ ] Two simultaneous sessions serialize and perform at most one needed
  refresh, then reconcile the same canonical current token to each sandbox.
- [ ] Account/workspace mismatch before or after refresh prevents rotation and
  requires a fresh session.
- [ ] Refresh and supervisor failures never expose host auth, process output, or
  credential sentinels to the guest or diagnostics.
- [ ] Supervisor teardown is bounded and leaves no daemon or durable retry
  state.

**Validation:**
```bash
pytest -q tests/unit/test_codex_credentials.py tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py
```

**depends-on:** group-2

---

### Group 4: Real security proof, documentation, and release gates

**Goal:** Demonstrate the complete non-exportable compute channel on supported
MSB/Codex and ship the documented `0.9.0` contract.

**Deliverables:**
1. Add an opt-in real Microsandbox/Codex test that capability-gates itself,
   exercises API-key and OAuth compute, rotates over a pooled connection, and
   cleans every sandbox in `finally`.
2. Exercise allowed-host wrong-header/body/query reflection attempts,
   disallowed authorities/routes/path aliases, non-WebSocket GET, and
   Agent-Identity/credential-minting attempts; prove no request/sentinel/child
   credential is returned or retained.
3. Update CLI/help and README security documentation with host login,
   compatible MSB/Codex requirements, exact fail-closed messages, and the
   accepted live-compute-abuse limitation.
4. Bump `pyproject.toml` to `0.9.0`, update packaging expectations, and run the
   complete repository gates.

**Acceptance Criteria:**
- [ ] Real supported compute succeeds in both modes while guest inspection after
  traffic finds no real or derived reusable authentication artifact.
- [ ] Every field/route/authority violation is blocked before delivery and
  terminates the sandbox; all test sandboxes are absent after cleanup.
- [ ] Pooled-connection rotation makes the next request use the new API key or
  OAuth access token.
- [ ] User-facing docs describe the exact guarantee, prerequisites, failure
  recovery, host refresh ownership, and accepted live compute consumption.
- [ ] Version, complete tests, docs checks, and packaging checks pass.

**Validation:**
```bash
pytest -q
LIBRESBX_REAL_MSB_CODEX_CREDENTIALS=1 pytest -q tests/test_real_microsandbox_codex_credentials.py
python -m build
```

**depends-on:** group-3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] API-key and OAuth Codex model turns work on the supported
  MSB/Codex combination without a real credential in guest state.
- [ ] OAuth continues across expiry and API-key changes take effect on the next
  request, including pooled connections and stopped sandbox reuse.
- [ ] Reflection, wrong-route, credential-minting, malformed path, legacy reuse,
  and account-switch attempts all fail closed without credential leakage.
- [ ] Existing non-Codex agents, workspace modes, Git return, and ordinary
  Microsandbox lifecycle behavior remain unchanged.
- [ ] Installation artifacts report version `0.9.0` consistently.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Upstream MSB never exposes the required field/route/rotation capability contract. | High | Keep the wish explicitly dependent and fail closed; do not substitute a bespoke LibreSBX proxy without a new user decision. |
| An allowed OpenAI compute endpoint reflects or mints credential material despite exact route restriction. | High | Treat the endpoint as trusted per project scope, run controlled reflection/retained-artifact tests, and keep every non-compute route unavailable. |
| Codex 0.145.0 route or facade assumptions are wrong in packaged execution. | High | Pin and verify exact version, bind constants to reviewed source, and require real capability-gated proof before shipment. |
| Host Codex app-server changes its refresh operation. | Medium | Probe only the documented token-free operation and fail with host-login guidance; add no legacy interface. |
| Concurrent trusted host Codex refresh changes account state. | High | Reread canonical auth before and after refresh and rotate only for the same account/workspace. |
| A compromised guest consumes substantial compute while its allowed channel is live. | High | Document this accepted threat boundary; stopping/removing the sandbox revokes the usable placeholder channel. |

---

## Review Results

### Plan review — 2026-07-25T18:43:19Z

- **Reviewer:** `/root/wish_plan_review`
- **Target SHA-256:** `d0f63c25a5727beaec11e9d37da971898472f93da768b5f95bb154849a588730`
- **Governing design evidence:** verified `SHIP`
- **Verdict:** `BLOCKED`
- **Diagnosis:** `missing-context` plus `ambiguous-spec`
- **Checks:** design evidence, placeholder scan, structural counts, validation
  shell syntax, dependency DAG shape, and staged diff checks passed. Repository
  wish lint was unavailable. `python -m build` was unavailable in the current
  validation environment.

Blocking findings:

1. The named upstream MSB dependency is not a released, pinned, executable
   contract. It lacks a release/commit, capability schema and query, policy
   syntax, error behavior, and conformance command. Execution must remain
   blocked until that off-the-shelf interface exists and is frozen.
2. Group 1 is not independently shippable if facade/secret behavior can activate
   before the complete field/route/rotation capability gate. Pure inactive
   contracts must remain inactive, or Groups 1 and 2 must be combined.
3. Exhaustive field/path no-delivery and pooled-connection rotation proofs
   belong to the pinned upstream MSB conformance suite. LibreSBX can prove
   capability verification, exact policy emission, lifecycle ordering,
   observed termination, real compute, and guest non-observation.
4. The exact guest Codex runtime probe cannot occur before creation and cannot
   run while a sandbox is stopped. A reviewed plan must distinguish trusted
   pre-create artifact contract validation from post-create/post-start,
   pre-workload runtime verification.
5. The final group must split security integration proof from
   documentation/version/release work, and its packaging validation must name a
   reproducible environment that supplies `build`.

Questioner advisory agreed that the missing upstream contract and misplaced
upstream conformance proof block plan approval. It also recommended
reconsidering continuous refresh, the machine-readable discovery requirement,
and group count only after the real upstream interface is known; no speculative
plan correction is made while that context is absent.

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
