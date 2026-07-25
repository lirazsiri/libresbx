# Codex Host-Mediated Credentials — Brainstorm Draft

## Seed

LibreSBX currently live-mounts the host's `~/.codex/auth.json` into an
untrusted Microsandbox guest. A compromised guest can therefore read both the
short-lived OAuth access token and the long-lived refresh token. It can also
read an API key if that key is exposed conventionally. The resulting bearer
credentials can be used away from the sandbox to consume the user's account.

## Problem

Move all built-in Codex authentication authority to the trusted host boundary
so an untrusted guest never receives an OAuth refresh token, OAuth access
token, or API key and can spend against the account only through its live
sandbox-scoped outbound channel.

## User Intent Captured

- Stop mounting the host's live Codex `auth.json` into the guest.
- The refresh token must never cross into guest-visible state.
- OAuth access tokens and API keys must also be non-exportable: the guest may
  use them but must not see their real values.
- Refresh is a host responsibility and ordinary long-running sandbox Codex use
  should continue across access-token expiry.
- A compromised guest may consume authorized compute while its sandbox channel
  remains live; it must not obtain credential bytes that work from another
  machine or after that channel is stopped.
- A guest-triggered refresh would be useful, but is not required when proactive
  host refresh provides the same ordinary continuity.

## Verified Ground Truth

- LibreSBX currently represents subscription auth as a read-write
  `--mount-file <host auth.json>:<guest auth.json>`.
- LibreSBX already maps `OPENAI_API_KEY` to
  `--secret OPENAI_API_KEY@api.openai.com` and terminates the sandbox on a
  secret policy violation.
- Microsandbox secrets are host-side TLS placeholder substitution, not
  guest-readable injection. The guest sees `$MSB_<name>`; the real value is
  substituted only after allowed-host, DNS pin, TLS identity, and HTTP
  authority checks pass.
- Microsandbox 0.6.6 substitutes placeholders in any header at an allowed host
  and keeps CLI `NAME@HOST` values as host environment source references
  rather than durable config or command arguments. Its field-agnostic behavior
  permits a guest-controlled reflection header and does not meet this design's
  non-exportability boundary.
- `msb modify --secret NAME@HOST` rotates a running sandbox's secret for future
  connections without changing its guest-visible placeholder.
- Microsandbox 0.6.6 snapshots secret values per TCP/TLS connection, so a
  rotated value does not affect later HTTP requests multiplexed over an
  existing connection. Seamless OAuth rotation therefore requires an upstream
  request-boundary refresh or connection-drain capability.
- The same upstream dependency must bind injection to the complete exact
  `Authorization: Bearer` field, enforce a minimal model-compute method/path
  allowlist, and expose these semantics through a stable machine-readable
  capability indicator. MSB 0.6.6 lacks this complete contract.
- The official Codex app-server can refresh host-managed ChatGPT OAuth state.
  LibreSBX can use that supported host interface instead of implementing the
  OAuth token protocol itself.
- Official Codex tag `rust-v0.145.0` (peeled commit
  `25af12f7e61572b0bc18ddb1008be543b91519b0`) supports
  `auth_mode = "chatgptAuthTokens"` with locally parsed account metadata and
  fixes ordinary API-key and OAuth compute to the Responses routes enumerated
  below. A stable synthetic guest `auth.json` can preserve that path while
  containing only a placeholder access token, empty refresh token, non-secret
  `last_refresh`, matching account/workspace identity, and a deliberately
  invalid metadata token with no bearer authority.

## Scope

### IN

- Apply one host-mediated credential boundary to the built-in Codex profile for
  both `OPENAI_API_KEY` and host Codex OAuth login.
- Remove every projection of the host's real Codex `auth.json`.
- Give API-key Codex the existing MSB placeholder environment and restrict
  substitution to exact `Authorization: Bearer` and the two pinned API-key
  Codex 0.145.0 Responses tuples at `api.openai.com`.
- Give OAuth Codex the exact non-secret guest facade:
  `auth_mode = "chatgptAuthTokens"`, `OPENAI_API_KEY = null`,
  placeholder-only `tokens.access_token`, empty `tokens.refresh_token`,
  matching `tokens.account_id`, non-secret `last_refresh`, and the exact
  deterministic three-segment metadata token specified below.
- Pin every credential-boundary guest Codex launch, including the fallback
  package, to `@openai/codex@0.145.0`; require exact version output
  `codex-cli 0.145.0` and fail closed for every other build.
- Restrict OAuth placeholder substitution to exact
  `Authorization: Bearer` and the two pinned OAuth Codex 0.145.0 Responses
  tuples at `chatgpt.com`; do not make the real bearer available to
  `auth.openai.com`, guest login/refresh, Agent Identity/bootstrap, or
  credential-management flows.
- Use the trusted host Codex app-server to refresh the canonical host
  credential before expiry only through token-free
  `account/read {"refreshToken": true}`; bound and sanitize the
  exchange, discard its stdout/stderr, then reread canonical state and rotate
  without exposing the value.
- Reconcile the current credential into every reused running sandbox before
  guest execution, covering API-key changes and OAuth refreshes with the same
  next-request rotation semantics.
- Coordinate LibreSBX refresh attempts with a bounded host advisory lock, then
  reread trusted host auth state inside the lock before deciding to refresh.
- Require an upstream MSB contract for field/location-bound Bearer injection,
  minimal method/path policy enforcement, and next-request rotation or
  connection draining. Query its stable machine-readable capability indicator
  and fail closed without active behavior probing. Apply the complete contract
  to both auth modes; treat MSB 0.6.6 as unsupported.
- Complete auth, capability, exact-Codex-0.145.0, account/workspace, and reuse
  preflight before create, modify, or stopped-sandbox start; pass the
  credential only in the narrow child environment for
  `msb create --secret` or `msb modify --secret`. `msb start` never ingests a
  credential.
- Version the credential boundary and include its schema, auth mode, pinned
  Codex contract, and non-secret account/workspace identity in every reuse
  decision, including explicit `--name`. Never adopt a legacy live-auth mount,
  change auth modes in place, or rotate a sandbox onto another account.
- Fail closed before acquisition when built-in Codex has neither a host API key
  nor usable host OAuth state, or when the compatible host Codex refresh
  interface is unavailable.
- Add focused unit, CLI, packaging, and capability-gated real
  Microsandbox/Codex security coverage, documentation, and the `0.9.0` feature
  version bump.

### OUT

- Reducing OAuth scopes or preventing a compromised guest from consuming
  compute through its intentionally live Codex capability.
- Protecting against a compromised allowed OpenAI endpoint, compromised trusted
  host, or another trusted host process with permission to read the user's
  credentials.
- A LibreSBX OAuth client, token endpoint implementation, custom credential
  daemon, general-purpose secret manager, policy engine, trust database, or
  custom proxy.
- Projecting the real ID token, access token, refresh token, or API key into any
  guest file, environment value, process argument, command output, or
  diagnostic.
- Guest-side login, logout, or account switching for the built-in Codex
  profile; authenticate on the host and start a new LibreSBX session.
- Claude, non-OpenAI providers, general endpoint authorization beyond the
  indispensable compute allowlist, spend quotas, or rate limiting.
- Guest-side Agent Identity/bootstrap or other reusable child-credential
  minting.
- Shipping OAuth brokering on MSB 0.6.6 by assuming pooled connections will
  eventually reconnect.
- Supporting a guest Codex build other than exactly 0.145.0, including
  `@openai/codex@latest`.
- A guest-triggered refresh protocol in v1. Reconsider only if real early-401
  failures remain after proactive refresh, and then prefer an upstream MSB or
  Codex callback.

## Chosen Approach

### One MSB egress-secret boundary, two host credential sources

For API-key mode, retain the existing `OPENAI_API_KEY@api.openai.com` MSB
secret and make its precedence explicit. After all preflight checks, a new
sandbox receives it through `msb create --secret`; a reused running sandbox
must complete `msb modify --secret` before exec; and a reused stopped sandbox
must complete `msb modify --secret` while still stopped before `msb start`.
The guest's `OPENAI_API_KEY` contains only MSB's placeholder, which Codex
sends as a Bearer value and MSB substitutes at the verified egress boundary.
Key reconciliation receives the same next-request semantics as OAuth;
eventual reconnection is insufficient.

For OAuth mode, the host reads the canonical trusted Codex auth state and
derives two separate artifacts:

1. A real access token supplied only to the relevant
   `msb create --secret` or `msb modify --secret` child environment under a
   LibreSBX-owned variable and registered as an MSB secret allowed only by the
   pinned model-compute policy at `chatgpt.com`.
2. A stable non-secret guest auth facade containing exactly
   `auth_mode = "chatgptAuthTokens"`, `OPENAI_API_KEY = null`,
   placeholder-only `tokens.access_token`, empty `tokens.refresh_token`,
   matching `tokens.account_id`, and non-secret `last_refresh`. Its
   `tokens.id_token` is the deterministic, deliberately invalid local metadata
   token specified next; it has no provider signature or bearer authority.

The host refresh supervisor uses the official host Codex app-server. It parses
the trusted access token's expiry, waits until a conservative pre-expiry
window, acquires a per-auth-state advisory lock, rereads the token and selected
account/workspace, and asks Codex to refresh only if still due through
token-free `account/read {"refreshToken": true}`. The exchange is
bounded; stdout/stderr are sanitized and discarded. LibreSBX rereads canonical
state and rotates only when the post-refresh account/workspace still matches
the facade; mismatch fails redacted and requires a fresh sandbox. The
supervisor lives only for the attached invocation; no daemon or refresh
database is created.

### Exact Codex 0.145.0 contract

The source of truth is official tag `rust-v0.145.0`, peeled commit
`25af12f7e61572b0bc18ddb1008be543b91519b0`, whose
`codex-rs/Cargo.toml` declares version 0.145.0. The fallback package is
`@openai/codex@0.145.0`; all credential-boundary launches require exact output
`codex-cli 0.145.0`.

In `codex-rs/login/src/token_data.rs`, Codex 0.145.0 locally parses top-level
`email`, `https://api.openai.com/profile.email`, and, below
`https://api.openai.com/auth`, `chatgpt_plan_type`,
`chatgpt_user_id`, fallback `user_id`, `chatgpt_account_id`, and
`chatgpt_account_is_fedramp`. The facade emits only the exact four-field
subset `chatgpt_account_id`, `chatgpt_account_is_fedramp`,
`chatgpt_plan_type`, and `chatgpt_user_id`, with three non-empty
host-derived strings and the host-derived FedRAMP Boolean.

The facade's `tokens.id_token` has exactly three non-empty
base64url-without-padding segments:

1. Fixed header
   `eyJhbGciOiJub25lIiwidHlwIjoiSldUIiwibGlicmVzYngiOiJtZXRhZGF0YS1vbmx5In0`,
   encoding
   `{"alg":"none","typ":"JWT","libresbx":"metadata-only"}`.
2. Base64url of canonical compact JSON with this exact key order and no other
   keys:
   `{"https://api.openai.com/auth":{"chatgpt_account_id":"<account>","chatgpt_account_is_fedramp":<boolean>,"chatgpt_plan_type":"<plan>","chatgpt_user_id":"<user>"}}`.
3. Fixed marker
   `bGlicmVzYngtbWV0YWRhdGEtb25seS1ub3QtYS1zaWduYXR1cmU`, encoding
   `libresbx-metadata-only-not-a-signature`.

`alg: none` plus the non-empty marker deliberately makes this locally parsed
metadata invalid as an unsecured JWT or provider-signed bearer.

Codex 0.145.0 fixes the API-key base URL to
`https://api.openai.com/v1`, the ChatGPT base to
`https://chatgpt.com/backend-api/codex`, and normal HTTP/WebSocket Responses
to `responses` in `model-provider-info/src/lib.rs` and
`codex-api/src/endpoint/{responses,responses_websocket}.rs`. Stable remote
compaction v2 uses Responses too. With the bundled 0.145.0 catalog supplied as
static `model_catalog`, the complete credential-bearing route allowlist is:

| Auth | Authority | Method | Path |
|------|-----------|--------|------|
| API key | `api.openai.com:443` | `POST` | `/v1/responses` |
| API key | `api.openai.com:443` | `GET` | `/v1/responses` |
| OAuth | `chatgpt.com:443` | `POST` | `/backend-api/codex/responses` |
| OAuth | `chatgpt.com:443` | `GET` | `/backend-api/codex/responses` |

The GET tuples require a valid WebSocket Upgrade. Authority matching requires
matching lower-case ASCII SNI and HTTP authority, normalizing only an implicit
or explicit port 443. For an origin-form request target, compare the raw path
before `?` directly to the table without decoding or normalizing; query is not
used for route matching. Reject a different port/authority/method/path,
userinfo, IP literal, percent sign or encoded alias, backslash, dot segment,
double slash, trailing slash, control byte, invalid UTF-8, fragment, or
non-Upgrade GET. Placeholder use in query is still a policy violation.

Ordinary turns, streaming, local tools, and compaction are supported.
Remote-model discovery, legacy compact, realtime, memories, images,
feedback/upload, login/refresh, Agent Identity, connectors/apps, cloud tasks,
and credential management are disabled rather than widening the allowlist.

Both modes require an upstream Microsandbox secret-policy contract. It
substitutes only a complete placeholder in the exact
`Authorization: Bearer` field; block-and-terminates for placeholder
occurrences in every other header, query, body, authority, method, or path;
limits substitution to the exact four tuples above; and makes rotation effective on the next eligible
request over pooled connections or drains them first. Login, refresh, Agent
Identity/bootstrap, and credential-management routes remain denied. MSB
publishes this through a stable machine-readable capability indicator that
LibreSBX queries; LibreSBX adds neither active probing nor a proxy. MSB 0.6.6
lacks the contract and fails closed before guest creation/start.

Preflight resolves auth, capability, exact Codex 0.145.0, account/workspace,
sandbox state, and reuse identity before create, modify, or start. Feature-created
sandboxes record a credential-boundary schema/version, auth mode, Codex
contract, and non-secret account/workspace identity. Every reuse path,
including explicit `--name`, requires an exact match. Legacy live-auth
sandboxes, API-key/OAuth mode changes, OAuth account switches, and incompatible
clients require a fresh sandbox or fail closed; they are never reconciled in
place. After preflight, a new sandbox uses `msb create --secret`; a running
reuse requires successful `msb modify --secret` before exec; and a stopped
reuse requires successful `msb modify --secret` while stopped, then
`msb start`, then exec. Any failure aborts without the later start or exec.
Only create/modify receive the narrow credential child environment;
`msb start` does not.

### Alternatives rejected

- **Access-token-only file or environment:** removes the refresh token but
  leaves an immediately reusable bearer inside the compromised guest.
- **Guest-readable MSB secret:** misunderstands the actual MSB facility and
  fails the non-exportability requirement.
- **LibreSBX authenticated proxy/daemon:** could attach credentials but
  duplicates the egress boundary MSB already provides and creates a new
  protocol and lifecycle.
- **LibreSBX OAuth refresh implementation:** duplicates the official Codex
  client, embeds provider protocol details, and owns refresh-token rotation
  failure modes unnecessarily.
- **Guest-side refresh through the real refresh token:** the refresh response
  would deliver new access and refresh credentials directly into the guest.
- **MSB 0.6.6 best-effort rotation:** existing pooled connections retain the old
  secret snapshot, so continuity would be timing-dependent.
- **Field-agnostic substitution:** lets a guest put the placeholder in an
  echoed custom field and recover the substituted credential.
- **Authority-only substitution:** can expose credential-minting routes,
  including Agent Identity/bootstrap, instead of compute alone.
- **Any non-0.145.0 Codex build:** can change routes and auth bootstrap
  behavior without a matching reviewed policy.

## Decisions

1. API keys, OAuth access tokens, and OAuth refresh tokens are all forbidden
   from guest-visible state; there is no weaker access-token fallback.
2. The upstream MSB field-bound, compute-route, next-request secret policy is
   the sole credential-use boundary.
3. API-key mode takes precedence when `OPENAI_API_KEY` is set, matching current
   behavior.
4. OAuth refresh stays in official trusted host Codex app-server through only
   token-free `account/read {"refreshToken": true}`; LibreSBX does not
   implement OAuth.
5. OAuth Codex receives the exact `chatgptAuthTokens` facade and deterministic
   three-segment metadata token with the four-field payload allowlist only
   under `https://api.openai.com/auth`, not the host file or a token snapshot.
6. Substitution is limited to exact `Authorization: Bearer` and the four
   immutable Codex 0.145.0 authority/method/path tuples; login, refresh, Agent
   Identity/bootstrap, and credential-management routes are denied.
7. Every running-sandbox reuse reconciles current secret material before
   execution; secret values do not participate in sandbox identity, while auth
   mode and a digest of non-secret account identity do.
8. Both modes require the machine-readable complete MSB capability contract
   and fail before creation/start without it; MSB 0.6.6 is unsupported.
9. Host refresh is proactive in v1. A guest-triggered path is deferred until a
   measured early-401 failure justifies an upstream callback.
10. A built-in Codex launch without a host credential fails closed and directs
    the user to authenticate on the host.
11. Refresh rotates only within the facade's account/workspace; mismatch
    requires a fresh sandbox.
12. Credential-boundary schema, auth mode, exact Codex 0.145.0 contract, and
   non-secret account/workspace identity must match for all reuse, including
   explicit `--name`; legacy and cross-mode sandboxes are never adopted.
13. A stopped sandbox is modified successfully before start, while new and
    running paths use create/modify respectively; only create/modify receive
    the credential child environment.

## Simplicity Gate

- **Simplest complete design:** the upstream MSB field/route/rotation contract
  for both modes, one static non-secret facade, and a bounded host supervisor
  that delegates refresh to the official Codex app-server.
- **Added machinery:** the facade is required because unmodified Codex needs
  ChatGPT mode/account metadata without real tokens; the supervisor is required
  for sessions longer than one access-token lifetime; one advisory lock is
  required to prevent concurrent LibreSBX sessions from racing a rotating host
  refresh token; the machine-readable MSB gate is required because 0.6.6 is
  field-agnostic and connection-scoped; boundary identity prevents unsafe
  legacy, cross-mode, or cross-account reuse; and the Codex pin keeps the
  compute policy reviewable.
- **Deferred until measured:** guest-triggered refresh waits for observed early
  401s after proactive refresh; general authorization beyond the indispensable
  compute allowlist and spend limiting wait for separate requirements; keyring
  and non-file Codex stores wait until explicitly supported.
- **Complexity removed:** no custom proxy, OAuth protocol, token cache,
  background daemon, refresh database, retry state machine beyond the official
  Codex component, active-probe harness, general secret store, LibreSBX proxy
  or policy engine, compatibility fallback, or moving latest-Codex support.

## Risks & Assumptions

- **Allowed-host abuse:** a compromised guest can spend the account through
  `api.openai.com` or `chatgpt.com` while running. This is the explicitly
  accepted capability; stopping the sandbox removes its usable channel.
- **Reflection and minting:** require exact Bearer-field injection and minimal
  pinned-client compute routes; every other occurrence or route, including
  Agent Identity/bootstrap, is blocked and terminates.
- **MSB dependency:** 0.6.6 is field-agnostic and rotates only for future
  connections. Both modes remain unavailable until the complete upstream
  contract is declared by a stable machine-readable indicator.
- **Codex interface evolution:** require exactly 0.145.0, use only token-free
  app-server `account/read`, and cover the four allowed tuples and complete
  denied route set with a real test; do not add compatibility branches.
- **Refresh races with trusted host tools:** LibreSBX serializes its own
  refreshers and rereads under lock. A concurrent trusted host Codex process is
  an operational concurrency case governed by Codex's storage behavior, not an
  adversarial boundary. An account/workspace mismatch before or after refresh
  fails redacted and requires a fresh sandbox.
- **Synthetic metadata drift:** expose only claims Codex demonstrably requires.
  A Codex change that requires additional metadata fails capability testing
  rather than copying the real ID token.
- **Refresh failure:** a transient host refresh failure keeps the still-valid
  current access value and retries within the pre-expiry window; a permanent
  failure stops further rotation and surfaces an actionable host-login error.
  No refresh token or upstream response is exposed to the guest.
- **Guest mutation:** a compromised guest can alter its private auth facade or
  attempt arbitrary requests, but upstream policy substitutes only on allowed
  compute tuples and terminates on all other occurrences/routes.
- **TLS interception compatibility:** OAuth and API-key brokering require Codex
  to trust MSB's injected CA and send HTTP traffic through the intercepted
  path. Capability-gated real tests prove this for each supported built-in
  Codex path.

## Success Criteria

- [ ] Planning a built-in Codex launch never emits a mount/copy of the host's
  real `auth.json`, and no guest-visible artifact contains its real API key,
  ID token, access token, or refresh token.
- [ ] With `OPENAI_API_KEY`, the guest sees only the deterministic MSB
  placeholder and allowed model-compute calls succeed. Guest-local inspection
  proves placeholder visibility separately; a capture-field or capture-host
  attempt delivers no request and terminates.
- [ ] The OAuth facade exactly matches the specified `chatgptAuthTokens`
  schema, including matching account/workspace, non-secret `last_refresh`,
  placeholder-only access, empty refresh, and the exact three-segment metadata
  token. Tests decode its fixed header, canonical payload only under
  `https://api.openai.com/auth`, and fixed marker; assert the four-field
  facade allowlist; prove 0.145.0 parses it locally; and prove it is invalid as
  a provider-signed bearer.
- [ ] Every credential-boundary guest and the fallback package are exactly
  Codex 0.145.0; every other or unverifiable build fails before create,
  modify, start, or exec.
- [ ] The complete accepted tuple set is exactly
  `api.openai.com:443 POST /v1/responses`,
  `api.openai.com:443 GET /v1/responses`,
  `chatgpt.com:443 POST /backend-api/codex/responses`, and
  `chatgpt.com:443 GET /backend-api/codex/responses`, with WebSocket Upgrade
  required for GET. Tests cover raw-path/query canonicalization and every
  rejected alias class specified above.
- [ ] Any placeholder occurrence outside exact `Authorization: Bearer`, or at
  a disallowed authority/method/path, delivers no request and terminates.
- [ ] Login, refresh, Agent Identity/bootstrap, and credential-management
  routes cannot mint a guest bearer, private key, or child credential; real
  model requests leave no such artifact behind.
- [ ] Host diagnostics, dry-run output, subprocess argv, MSB durable config and
  inspect output, guest environment/files/process state, and allowed responses
  contain no real credential value; disallowed capture endpoints record no
  request.
- [ ] Reusing a running API-key sandbox after the host key changes rotates the
  secret before execution without changing sandbox identity; the next request
  uses the new key even on a pooled connection.
- [ ] In OAuth mode, an expiring host token is refreshed by the official host
  Codex token-free `account/read {"refreshToken": true}` operation with
  bounded, sanitized/discarded output, and the next eligible pooled request
  uses the new token. Account/workspace mismatch prevents rotation, fails
  redacted, and requires a fresh sandbox.
- [ ] Two LibreSBX OAuth sessions reaching the refresh window concurrently
  serialize, reread host state under lock, and perform at most one necessary
  refresh; each running sandbox receives the resulting current access value.
- [ ] Stopping or removing the sandbox makes the placeholder unusable. Exact
  ordering is: new preflight then `msb create --secret`; running-reuse
  preflight then successful `msb modify --secret` then exec; stopped-reuse
  preflight then successful `msb modify --secret` while stopped, then
  `msb start`, then exec. Failure aborts without later start/exec, and only
  create/modify receive the credential child environment.
- [ ] Reuse, including explicit `--name`, requires exact boundary schema,
  auth mode, pinned Codex contract, and non-secret account/workspace identity;
  legacy live-auth mounts, cross-mode reuse, and account switches are rejected
  without starting or modifying the old sandbox.
- [ ] Missing host credentials, malformed host OAuth state, unsupported host
  Codex refresh capability, non-0.145.0 Codex, absent/incompatible
  machine-readable MSB field/route/rotation capability, permanent refresh
  failure, and TLS interception failure each produce a bounded, redacted error
  before create/start. MSB 0.6.6 is unsupported.
- [ ] Unit and CLI tests use sentinels to prove exact redaction and command
  ordering without active capability probing; the capability-gated real test
  checks 0.145.0's exact four allowed tuples and denied route set, uses disposable
  credentials or controlled endpoints, and cleans every sandbox in `finally`.
- [ ] Documentation states the precise guarantee: credentials are
  non-exportable, but a compromised running guest can still consume the
  account through allowed OpenAI hosts.
- [ ] `pyproject.toml` advances from `0.8.2` to `0.9.0` in the eventual
  user-visible implementation, and the complete repository test and packaging
  gates pass.

## WRS

WRS: `██████████ 100/100`

- Problem ✅
- Scope ✅
- Decisions ✅
- Risks ✅
- Criteria ✅
