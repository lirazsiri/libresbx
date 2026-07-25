# Design: Codex Host-Mediated Credentials

| Field | Value |
|-------|-------|
| **Slug** | `codex-oauth-boundary` |
| **Date** | 2026-07-26 |
| **WRS** | 100/100 |

## Problem

LibreSBX currently live-mounts the host's `~/.codex/auth.json` into an
untrusted Microsandbox guest, exposing both short-lived OAuth access authority
and the long-lived refresh authority. API keys are similarly dangerous if
projected conventionally. Built-in Codex authentication must instead remain at
the trusted host boundary so a compromised guest can spend through its live,
allowlisted sandbox channel but cannot recover a reusable OAuth token or API
key for use elsewhere.

## Scope

### IN

- Replace the built-in Codex OAuth `auth.json` mount with Microsandbox
  host-side egress-secret substitution.
- Keep OAuth access tokens, refresh tokens, ID tokens, and API keys out of all
  guest-visible files, environment values, process arguments, output, and
  diagnostics.
- Retain API-key authentication through
  `OPENAI_API_KEY@api.openai.com`, with reconciliation before every reuse of a
  running sandbox.
- Generate a stable, non-secret guest OAuth facade with the exact supported
  Codex shape: `auth_mode = "chatgptAuthTokens"`,
  `OPENAI_API_KEY = null`, `tokens.access_token` set only to the MSB
  placeholder, `tokens.refresh_token = ""`, `tokens.account_id` set to the
  selected account/workspace identifier, the deterministic three-segment
  metadata token specified below in `tokens.id_token`, and a non-secret
  `last_refresh`.
- Pin every built-in guest Codex credential-boundary launch, including the
  fallback package, to `@openai/codex@0.145.0` and require
  `codex --version` to report exactly `codex-cli 0.145.0`.
- Limit the metadata-token payload to the explicit four-claim facade allowlist
  `chatgpt_account_id`, `chatgpt_account_is_fedramp`,
  `chatgpt_plan_type`, and `chatgpt_user_id`, nested only under
  `https://api.openai.com/auth`. It carries no email, issuer, audience,
  expiry, scope, subject, provider signature, or bearer authority and is used
  only by Codex 0.145.0's local metadata parser.
- Restrict OAuth access-token substitution to the exact `chatgpt.com`
  authority, the exact `Authorization: Bearer` field, and the immutable
  Codex 0.145.0 method/path tuples specified below. Do not allow it at
  `auth.openai.com` or on login, refresh, agent-identity/bootstrap, or other
  credential-management routes.
- Keep refresh on the trusted host by asking the official Codex app-server to
  perform the token-free `account/read` operation with
  `{"refreshToken": true}` before expiry, then reread canonical host auth state
  and rotate only the resulting access token into MSB.
- Serialize LibreSBX refresh attempts with a bounded per-auth-state advisory
  lock and reread trusted host state after acquiring it.
- Declare an external MSB secret-policy dependency with three semantics:
  field/location-bound `Authorization: Bearer` injection, method/path policy
  enforcement, and next-request rotation (or connection draining) for pooled
  connections. MSB must publish these semantics through a stable,
  machine-readable capability indicator; LibreSBX queries the indicator and
  fails closed without actively probing live traffic.
- Apply that complete MSB capability contract to API-key and OAuth modes,
  including key reconciliation, sandbox create, stopped-sandbox start, and
  running-sandbox reuse. Treat MSB 0.6.6 as lacking the contract.
- Complete auth, account/workspace, exact Codex 0.145.0, MSB-capability, and
  credential-boundary reuse checks before `msb create`, `msb modify`, or
  `msb start`. Pass the real credential only in the narrow child environment
  for `msb create --secret` or `msb modify --secret`; `msb start` never
  ingests a credential.
- Mark created sandboxes with a credential-boundary schema/version, auth mode,
  exact Codex 0.145.0 contract, and non-secret account/workspace identity.
  Reuse, including explicit `--name`, requires an exact match; legacy
  live-mounted sandboxes, mode changes, and account changes require a fresh
  sandbox or fail closed.
- Add focused unit, CLI, packaging, and capability-gated real
  Microsandbox/Codex security tests; document the exact security guarantee.
- Advance the user-visible pre-1.0 feature version from `0.8.2` to `0.9.0`
  when this design is implemented.

### OUT

- Preventing a compromised live guest from consuming compute through its
  intentionally granted, allowlisted Codex channel.
- OAuth scope reduction, spend quotas, rate limiting, or general-purpose API
  authorization beyond the narrow model-compute route allowlist indispensable
  to credential non-exportability.
- Protecting against a compromised trusted host, host process, or allowed
  OpenAI endpoint.
- A LibreSBX OAuth client, token endpoint implementation, credential daemon,
  authenticated proxy, general-purpose secret manager, policy engine, trust
  database, or refresh database.
- Real ID-token, access-token, refresh-token, or API-key projection through any
  guest-visible channel.
- Guest-side login, logout, account switching, or refresh for built-in Codex;
  users authenticate on the host and start a new session.
- Guest-side Agent Identity bootstrap or any other flow that mints a bearer,
  private key, or reusable child credential.
- Provider-general credential brokering, including Claude.
- Shipping OAuth brokering against MSB 0.6.6 by assuming a pooled connection
  will eventually reconnect.
- Supporting any guest Codex version other than exactly 0.145.0, including
  `@openai/codex@latest`.
- A guest-triggered refresh protocol in v1. Reconsider it only if measured
  early-401 failures remain after proactive host refresh, preferably through an
  upstream MSB or Codex callback.

## Approach

Use one existing Microsandbox egress-secret boundary with two trusted host
credential sources.

In API-key mode, preserve the existing
`OPENAI_API_KEY@api.openai.com` registration. The guest receives only MSB's
deterministic placeholder. After all preflight checks, a new sandbox receives
the source through `msb create --secret`; every reused sandbox receives the
current source through `msb modify --secret` before it can run guest code. For
a stopped sandbox, `modify --secret` must succeed while the sandbox remains
stopped, and only then may LibreSBX call `msb start`. For a running sandbox,
`modify --secret` must succeed before exec. The key itself is passed only in
the `create` or `modify` child process's environment and never becomes sandbox
identity or durable configuration. The same next-request rotation guarantee
used by OAuth applies to this reconciliation; LibreSBX does not treat eventual
reconnection as sufficient for either credential mode.

In OAuth mode, the host reads the canonical trusted Codex auth state and
derives two deliberately separate artifacts:

1. The real access token exists only in a LibreSBX-owned environment variable
   supplied to the relevant `msb create --secret` or
   `msb modify --secret` child-process environment and registered as an MSB
   secret allowed only by the model-compute policy at `chatgpt.com`.
2. A stable guest `auth.json` facade has exactly
   `auth_mode = "chatgptAuthTokens"`, `OPENAI_API_KEY = null`, a
   `tokens` object whose `access_token` is the matching MSB placeholder, whose
   `refresh_token` is empty, and whose `account_id` is the selected
   account/workspace identifier, plus a non-secret `last_refresh`. Its
   `id_token` is the deterministic, deliberately invalid metadata token
   specified in the next section. No real host auth file, real ID token, or
   real bearer is copied or mounted.

For sessions that cross an access-token lifetime, a supervisor scoped to the
attached LibreSBX invocation parses the trusted access JWT expiry and acts
inside a conservative pre-expiry window. It acquires a bounded advisory lock,
rereads canonical state, verifies that the selected account/workspace still
matches the facade, and delegates a still-needed refresh to the official host
Codex app-server using only `account/read` with
`{"refreshToken": true}`. LibreSBX bounds the app-server exchange, sanitizes
and discards its stdout/stderr after parsing the expected token-free response,
then rereads canonical state. Rotation proceeds only if the post-refresh
account/workspace is the same; any mismatch produces a redacted error and
requires a fresh sandbox. A failed refresh leaves a still-valid current token
in place until the next ordinary supervisor observation; expiry or a permanent
failure produces a redacted, actionable host-login error. LibreSBX does not
implement the OAuth protocol, a retry state machine, or a second token cache.

### Pinned Codex metadata-token contract

The supported guest build is exactly Codex CLI 0.145.0, corresponding to
official tag `rust-v0.145.0` at peeled commit
`25af12f7e61572b0bc18ddb1008be543b91519b0`; that tag declares workspace
version `0.145.0` in `codex-rs/Cargo.toml`. The built-in fallback installs
`@openai/codex@0.145.0`, and every credential-boundary launch checks for exact
output `codex-cli 0.145.0`. A custom, newer, older, `latest`, or otherwise
unverifiable guest Codex build fails closed rather than widening the policy.

Official 0.145.0 source
`codex-rs/login/src/token_data.rs` parses a JWT-shaped value locally without
verifying its header or signature. Its complete ID-token claim read set is
top-level `email`, `https://api.openai.com/profile.email`, and, beneath
`https://api.openai.com/auth`, `chatgpt_plan_type`,
`chatgpt_user_id`, fallback `user_id`, `chatgpt_account_id`, and
`chatgpt_account_is_fedramp`. The facade deliberately emits only the exact
four-field subset Codex needs here:
`chatgpt_account_id`, `chatgpt_account_is_fedramp`,
`chatgpt_plan_type`, and `chatgpt_user_id`. Preflight requires non-empty
host-derived values for the three strings and the host-derived Boolean for
FedRAMP; it never emits `email`, `profile`, or fallback `user_id`.

`tokens.id_token` is exactly three non-empty base64url-without-padding
segments joined by literal dots:

1. Header segment:
   `eyJhbGciOiJub25lIiwidHlwIjoiSldUIiwibGlicmVzYngiOiJtZXRhZGF0YS1vbmx5In0`,
   which is the UTF-8 JSON bytes
   `{"alg":"none","typ":"JWT","libresbx":"metadata-only"}`.
2. Payload segment: base64url without padding of UTF-8 canonical compact JSON
   with keys in exactly this order:
   `{"https://api.openai.com/auth":{"chatgpt_account_id":"<account>","chatgpt_account_is_fedramp":<boolean>,"chatgpt_plan_type":"<plan>","chatgpt_user_id":"<user>"}}`.
   Values are JSON escaped normally; no other key is permitted.
3. Marker segment:
   `bGlicmVzYngtbWV0YWRhdGEtb25seS1ub3QtYS1zaWduYXR1cmU`, which is
   the UTF-8 text `libresbx-metadata-only-not-a-signature`.

The `alg: none` header paired with a non-empty marker segment is intentional:
it is locally parsed metadata for Codex 0.145.0 and is deliberately invalid as
an unsecured JWT or any provider-signed bearer. LibreSBX never sends it in
`Authorization`, and the MSB policy recognizes only the distinct access-token
placeholder.

### Pinned Codex compute-route contract

Official 0.145.0 source fixes the API-key base URL at
`https://api.openai.com/v1`, the ChatGPT base URL at
`https://chatgpt.com/backend-api/codex`
(`codex-rs/model-provider-info/src/lib.rs`), and the normal Responses path at
`responses` for HTTP POST and WebSocket transport
(`codex-rs/codex-api/src/endpoint/responses.rs`,
`responses_websocket.rs`, and `provider.rs`). Stable remote compaction v2 uses
that same Responses route; it is forced on. LibreSBX also supplies the pinned
build's bundled model catalog as the static `model_catalog`, so remote model
discovery is not needed.

The complete immutable credential-bearing allowlist is:

| Auth mode | Canonical authority | Method | Canonical path | Use |
|-----------|---------------------|--------|----------------|-----|
| API key | `api.openai.com:443` | `POST` | `/v1/responses` | SSE Responses turns and remote compaction v2 |
| API key | `api.openai.com:443` | `GET` | `/v1/responses` | Responses WebSocket upgrade only |
| ChatGPT OAuth | `chatgpt.com:443` | `POST` | `/backend-api/codex/responses` | SSE Responses turns and remote compaction v2 |
| ChatGPT OAuth | `chatgpt.com:443` | `GET` | `/backend-api/codex/responses` | Responses WebSocket upgrade only |

Authority comparison uses the lower-case ASCII TLS SNI and HTTP authority
together: the listed host with implicit or explicit port 443 normalizes to the
table entry; userinfo, a different port, an IP literal, an alternate DNS name,
or disagreement between SNI and HTTP authority is denied. The request target
must be origin-form. MSB takes the raw path bytes before `?` and compares them
directly to one table literal without percent-decoding or path normalization.
The query is not used for route matching. A percent sign or backslash in the
raw path, an encoded alias, dot segment, empty segment/double slash, trailing
slash, control byte, invalid UTF-8, fragment, or non-exact method/path is
denied; a placeholder anywhere in the query is still a secret-policy violation.
The two `GET` tuples additionally require a valid WebSocket Upgrade handshake.

This supports ordinary Codex model turns, streaming, built-in local tools, and
automatic/explicit compaction through Responses. Codex 0.145.0 optional
network functions are intentionally unavailable rather than vaguely
allowlisted: remote `/models`, legacy `/responses/compact`, realtime calls,
memories, image generation, feedback/upload, login/logout/refresh, Agent
Identity/bootstrap, connectors/apps, cloud tasks, and credential management.
The trusted guest configuration pins the static catalog and remote compaction
v2 and disables Agent Identity and those optional functions. A future Codex
upgrade requires a separately reviewed replacement of this four-tuple
constant and its tests.

Both credential modes depend on an upstream MSB secret-policy contract that
is not present in MSB 0.6.6. The contract:

1. substitutes a registered placeholder only when it is the complete value of
   the exact `Authorization: Bearer` credential field;
2. blocks and terminates if the placeholder occurs in any other header, query
   parameter, body field, authority, method, or path;
3. limits substitution to the four exact canonical
   authority/method/path tuples above, excluding login, refresh, Agent
   Identity/bootstrap, and all credential-management routes; and
4. makes a rotated secret effective on the next eligible request, including a
   request on a pooled HTTP/2/TLS connection, or drains old connections before
   allowing that request.

MSB publishes those semantics through a stable machine-readable capability
indicator. LibreSBX queries that indicator and validates the selected policy
shape; it does not infer support from the version and does not build an active
network-probe subsystem. Missing or incompatible capability data fails closed
before guest creation or start.

Preflight resolves the host credential, account/workspace identity, exact
Codex 0.145.0 build and static route contract, MSB capabilities, sandbox state,
and sandbox reuse identity before any credential reconciliation or lifecycle
transition. Every feature-created sandbox records a credential-boundary
schema/version, auth mode, Codex contract, and non-secret account/workspace
identity. A running or stopped sandbox is eligible for reconciliation only
when all fields match. This rule also applies to an explicit `--name`:
LibreSBX never adopts a legacy sandbox that mounted `auth.json`, changes
API-key mode to OAuth or vice versa in place, or rotates an OAuth sandbox to a
different account/workspace. It creates a fresh sandbox where normal
acquisition permits it, otherwise fails closed.

After successful preflight, command ordering is exact:

1. New sandbox: pass the credential only in the child environment for
   `msb create --secret`; abort without guest exec if create fails.
2. Reused running sandbox: pass the credential only in the child environment
   for `msb modify --secret`; exec only after modify succeeds.
3. Reused stopped sandbox: while it remains stopped, pass the credential only
   in the child environment for `msb modify --secret`; call `msb start` only
   after modify succeeds, then exec. Any modify failure aborts without start
   or exec.

`msb start` has no credential environment and is never a credential-ingestion
command. Capability, account, client, and reuse failures likewise cause no
modify, start, or exec.

Alternatives considered:

- An access-token-only guest file removes the refresh token but leaves an
  immediately reusable bearer in the compromised guest.
- Guest-side refresh exposes both the refresh authority and the returned
  credentials.
- A new LibreSBX proxy or credential daemon duplicates MSB's existing trust
  boundary and adds protocol, lifecycle, and recovery machinery.
- A LibreSBX OAuth implementation duplicates the official Codex client and
  owns provider-specific rotation failures.
- Best-effort rotation on MSB 0.6.6 makes long-session correctness depend on
  connection timing.
- Field-agnostic host substitution leaves a reflection oracle because a
  compromised guest can place the placeholder in an echoed custom header.
- Host-only credential management without a compute-route allowlist lets a
  guest mint and export a child bearer or Agent Identity private key.
- Any guest Codex build other than exactly 0.145.0 can change request routes or
  credential bootstrap behavior without a matching policy update.

## Simplicity Case

- **Simplest complete design:** use MSB's existing placeholder substitution for
  both credential modes once upstream MSB exposes field-bound, compute-route
  policy and next-request rotation, plus one static non-secret OAuth facade and
  a bounded invocation-scoped supervisor that delegates refresh to the
  official Codex app-server, against exactly Codex 0.145.0 and its four static
  compute tuples.
- **Added machinery:** the facade is required because Codex needs ChatGPT mode
  and account metadata without real tokens; the supervisor is required for
  sessions longer than one access-token lifetime; the advisory lock prevents
  concurrent LibreSBX sessions from racing a rotating refresh token; the
  machine-readable capability gate prevents unsupported MSB semantics from
  silently violating non-exportability or rotation; boundary identity prevents
  adopting legacy or wrong-account sandboxes; and pinning Codex keeps the
  minimal compute-route policy reviewable.
- **Deferred until measured:** guest-triggered refresh waits for observed
  early-401 failures after proactive refresh; provider generalization,
  general endpoint authorization beyond the indispensable compute allowlist,
  quotas, and keyring-backed stores each require a separate user need.
- **Complexity removed:** there is no custom proxy, OAuth protocol, token cache,
  daemon, active-probe harness, refresh database, general secret store,
  LibreSBX policy engine, legacy fallback, or support for a moving
  any guest Codex build other than exactly 0.145.0.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Forbid API keys and all real OAuth bearer material from guest-visible state. | An access token is still reusable stolen authority; hiding only the refresh token does not meet the stated threat model. |
| 2 | Use an upstream MSB secret policy as the sole credential-use boundary. | Field-bound Bearer injection, compute-route restriction, and next-request rotation close export paths without adding a LibreSBX proxy or protocol. |
| 3 | Preserve API-key precedence when `OPENAI_API_KEY` is present. | This matches current LibreSBX behavior and avoids ambiguous mixed authentication. |
| 4 | Delegate host OAuth refresh only through app-server `account/read` with `{"refreshToken": true}`. | Codex owns the provider protocol and canonical state update while LibreSBX receives no token in the protocol response. |
| 5 | Give guest Codex the exact `chatgptAuthTokens` facade and deterministic three-segment metadata token whose payload contains the four-field facade allowlist only under `https://api.openai.com/auth`. | Codex 0.145.0 retains only required locally parsed routing metadata while the `alg: none` plus non-empty marker shape is deliberately invalid as a provider-signed bearer. |
| 6 | Bind substitution to the exact `Authorization: Bearer` field and the four immutable Codex 0.145.0 authority/method/path tuples. | Authority-only or arbitrary-header substitution permits reflection or credential-minting routes; login, refresh, bootstrap, and credential management must remain blocked. |
| 7 | Reconcile the current secret before every running-sandbox reuse and apply next-request semantics to both auth modes. | Host API-key changes and completed OAuth refreshes must take effect without timing dependence or secret-bearing sandbox identity. |
| 8 | Gate both modes on an explicit machine-readable MSB capability contract. | MSB 0.6.6 lacks field-bound substitution and next-request rotation; an active behavior probe is unnecessary infrastructure and cannot certify every policy edge. |
| 9 | Refresh proactively on the host in v1. | This satisfies ordinary long-session continuity without inventing a guest-to-host refresh protocol. |
| 10 | Fail before acquisition when host auth or required capabilities are absent. | A guest login fallback would either leak authority or weaken the boundary silently. |
| 11 | Keep the supervisor invocation-scoped. | The requirement does not justify a new host daemon or persistent recovery subsystem. |
| 12 | Keep the exact guarantee to credential non-exportability. | A compromised live guest is intentionally still authorized to consume compute through the allowlisted channel. |
| 13 | Require the account/workspace identity to match before and after refresh. | Rotating a sandbox onto another account changes its authority; a mismatch must be redacted and require a fresh sandbox. |
| 14 | Version the credential boundary and include it, auth mode, supported Codex contract, and non-secret account/workspace in reuse eligibility. | Explicit names must not bypass isolation or adopt a legacy live-auth mount, wrong mode, or wrong account. |
| 15 | Pin all credential-boundary guest Codex launches and the fallback package to exactly 0.145.0. | The four compute tuples and disabled credential-bootstrap routes must match the code that emits requests; there is no `latest` or compatibility-contract alternative in v1. |
| 16 | Reconcile a stopped sandbox before starting it, and never pass a credential to `msb start`. | Failed reconciliation must leave the guest stopped, and the credential environment must exist only for `create --secret` or `modify --secret`. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A compromised guest consumes account compute through the allowed OpenAI host while running. | High | State this as the accepted capability; stopping/removing the sandbox revokes its usable placeholder channel. |
| 2 | A guest places the placeholder in an echoed header, query, or body field. | High | Require upstream MSB to substitute only the complete exact `Authorization: Bearer` field and block-and-terminate every other occurrence. |
| 3 | A guest calls an allowed-host credential-minting or Agent Identity bootstrap route. | High | Bind substitution to the four Codex 0.145.0 tuples, disable guest bootstrap/auth-management flows, and test that no child bearer or private key is minted. |
| 4 | MSB rotation remains connection-scoped or field-agnostic. | High | Treat MSB 0.6.6 as unsupported; require a stable machine-readable indicator for the complete external contract before create/start in either auth mode. |
| 5 | Codex app-server or guest auth requirements evolve. | Medium | Pin the supported client/contract, invoke only token-free `account/read`, and run capability-gated tests; fail cleanly instead of adding legacy branches. |
| 6 | Concurrent LibreSBX refreshers race a rotating host refresh token. | Medium | Use a bounded advisory lock and reread canonical host state under the lock so only a still-needed refresh occurs. |
| 7 | A trusted host Codex process refreshes concurrently or switches accounts. | High | Reread canonical state before and after `account/read`; rotate only when account/workspace still matches the facade, otherwise fail redacted and require a fresh sandbox. |
| 8 | Synthetic claims drift from Codex needs or appear authoritative. | Medium | Use the exact deterministic three-segment schema and four-field payload allowlist, assert that it remains locally parseable by 0.145.0 and invalid as a provider-signed bearer, and fail the pinned-client integration test rather than copying the real ID token. |
| 9 | Refresh fails near expiry. | Medium | Keep a still-valid current access value until the next ordinary supervisor observation and surface a redacted host-login error on expiry or permanent failure; add no separate retry state. |
| 10 | A legacy, wrong-mode, wrong-account, or wrong-client sandbox is explicitly named. | High | Require exact credential-boundary schema, auth mode, account/workspace, and Codex-contract identity for every reuse path; never reconcile into a pre-feature sandbox. |
| 11 | The guest mutates its private facade or sends its placeholder arbitrarily. | Low | Upstream policy substitutes only on allowed compute tuples and terminates for every other field, authority, method, or path; elsewhere the placeholder has no credential value. |
| 12 | Codex bypasses MSB TLS interception or does not trust its CA. | High | Capability-gated real tests prove the supported built-in API-key and OAuth paths traverse the intercepted boundary. |
| 13 | Secret material reaches app-server output, logs, argv, inspect output, or durable MSB state during orchestration. | High | Bound and sanitize the token-free app-server exchange, discard stdout/stderr, pass values only through `create --secret` or `modify --secret` child environments, and test all diagnostics and durable surfaces with unique sentinels. |

## Success Criteria

- [ ] Planning a built-in Codex launch never emits a mount or copy of the
  host's real `auth.json`; no guest-visible artifact contains a real API key,
  ID token, access token, or refresh token.
- [ ] With `OPENAI_API_KEY`, guest Codex sees only the deterministic MSB
  placeholder and allowed model-compute requests to `api.openai.com` succeed.
  A guest-local assertion separately proves the placeholder is visible;
  attempts to place it in a capture header/query/body or send it to a capture
  authority deliver no request and invoke block-and-terminate.
- [ ] With host OAuth, the guest facade has exactly
  `auth_mode = "chatgptAuthTokens"`, `OPENAI_API_KEY = null`,
  placeholder-only `tokens.access_token`, empty `tokens.refresh_token`,
  matching `tokens.account_id`, non-secret `last_refresh`, and the exact
  three-segment metadata token specified above. Tests decode its fixed header,
  canonical payload nested only under `https://api.openai.com/auth`, and fixed
  non-signature marker; assert the four-field facade allowlist; prove Codex
  0.145.0 locally parses it; and prove it is invalid as a provider-signed
  bearer.
- [ ] Every credential-boundary guest reports exactly
  `codex-cli 0.145.0`, the fallback install is
  `@openai/codex@0.145.0`, and any other or unverifiable version fails before
  create, modify, start, or exec.
- [ ] The only credential-bearing route tuples accepted are
  `api.openai.com:443 POST /v1/responses`,
  `api.openai.com:443 GET /v1/responses`,
  `chatgpt.com:443 POST /backend-api/codex/responses`, and
  `chatgpt.com:443 GET /backend-api/codex/responses`; GET requires WebSocket
  Upgrade. Ordinary turns, streaming, local tools, and compaction work through
  these tuples with the pinned static model catalog.
- [ ] Exact raw-path tests prove query omission from matching and denial of a
  different authority/port/method, encoded alias, percent sign, backslash,
  dot segment, double slash, trailing slash, fragment, control byte, invalid
  UTF-8, and non-Upgrade GET. Optional remote-model, legacy compact, realtime,
  memory, image, feedback/upload, login/refresh, Agent Identity, connector,
  cloud-task, and credential-management routes remain unavailable.
- [ ] Placeholder use outside the complete exact `Authorization: Bearer`
  field, including any other header, query, or body occurrence, delivers no
  request and terminates the sandbox.
- [ ] Placeholder use at any disallowed authority, method, or path, including
  `auth.openai.com`, login, refresh, Agent Identity/bootstrap, and
  credential-management routes, delivers no request, never materializes a
  credential, and terminates the sandbox.
- [ ] Dry-run output, subprocess argv, host diagnostics, MSB durable config and
  inspect output, guest files/environment/process state, and captured
  allowed responses contain no real credential sentinel. Disallowed capture
  endpoints record no request.
- [ ] Real API-key and OAuth model requests leave no guest bearer, Agent
  Identity private key, or other reusable child credential before or after the
  request.
- [ ] Reusing a running API-key sandbox after the host key changes rotates the
  secret before guest execution without changing sandbox identity; its next
  request, including on a pooled connection, uses the new key.
- [ ] In OAuth mode, the official host Codex interface refreshes expiring
  canonical auth state only through bounded, token-free
  `account/read {"refreshToken": true}`; its stdout/stderr are
  sanitized/discarded; and MSB makes the next eligible request use the new
  access token even on a previously pooled connection.
- [ ] The account/workspace identifier matches the facade before and after
  refresh. A mismatch performs no rotation, emits only a redacted error, and
  requires a fresh sandbox.
- [ ] Two concurrent LibreSBX OAuth sessions serialize, reread under lock, and
  perform at most one necessary refresh; every active sandbox receives the
  resulting current access value.
- [ ] Stopping or removing a sandbox makes its placeholder unusable. Exact
  lifecycle tests prove: a new sandbox runs preflight then
  `msb create --secret`; a reused running sandbox runs preflight then a
  successful `msb modify --secret` before exec; a reused stopped sandbox runs
  preflight, successfully executes `msb modify --secret` while still stopped,
  then calls `msb start`, then exec. Any failure aborts without the subsequent
  start or exec.
- [ ] Real credential values are present only in the narrow child environment
  for `msb create --secret` or `msb modify --secret`; `msb start` receives no
  credential environment. Capability, account/workspace, exact-client, and
  reuse preflight all complete before modify or start.
- [ ] Reuse eligibility, including explicit `--name`, requires an exact
  credential-boundary schema/version, auth mode, supported Codex contract, and
  non-secret account/workspace identity. Tests reject a legacy live-auth mount,
  API-key-to-OAuth and OAuth-to-API-key changes, and OAuth account switches
  without altering or starting the old sandbox.
- [ ] Missing or malformed host auth, unsupported Codex refresh capability,
  non-0.145.0 Codex, absent/incompatible machine-readable MSB
  field-policy or rotation capability, permanent refresh failure, and TLS
  interception failure each produce a bounded, redacted, actionable error
  before guest creation or start. MSB 0.6.6 follows this unsupported path.
- [ ] Unit and CLI tests prove exact command ordering and redaction with unique
  sentinels and do not implement a live capability probe. A capability-gated
  real test uses disposable credentials or controlled endpoints, cleans every
  sandbox in `finally`, proves their absence afterward, and verifies the
  exact 0.145.0 client's complete four-tuple allowed set and denied route set.
- [ ] Documentation states the exact guarantee: credentials are
  non-exportable, but a compromised running guest can consume the account
  through the allowed OpenAI authority.
- [ ] The implementation advances `pyproject.toml` from `0.8.2` to `0.9.0`,
  and the complete repository test and packaging gates pass.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `9022fb37ebcbac1de740172e43049791f0bfeb0a53884e79f106c585223216e6`
- **Reviewer:** /root/design_rereview2
- **Reviewed at:** 2026-07-25T18:36:31.000Z
<!-- genie-design-review:end -->
