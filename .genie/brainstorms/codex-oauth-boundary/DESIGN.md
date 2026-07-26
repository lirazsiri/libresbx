# Design: Codex Host-Mediated Credentials

| Field | Value |
|-------|-------|
| **Slug** | `codex-oauth-boundary` |
| **Date** | 2026-07-26 |
| **WRS** | 100/100 |

## Problem

LibreSBX must stop projecting the host's live Codex authentication state into
an untrusted Microsandbox guest. The guest needs usable Codex authentication,
but OAuth refresh authority must remain on the trusted host and real
credentials must never be substituted for traffic sent to an
attacker-controlled destination.

## Scope

### IN

- Remove every built-in Codex mount or copy of the host's real `auth.json`.
- Never directly project or persist OAuth refresh tokens, ID tokens, access
  tokens, or API keys in guest files, environment values, arguments, output,
  or diagnostics. Refresh and ID tokens never enter MSB.
- Preserve API-key authentication through MSB's host-side secret substitution
  restricted to `api.openai.com`.
- Give OAuth guest Codex a non-secret `chatgptAuthTokens` facade whose access
  token is an MSB placeholder, refresh token is empty, and account metadata is
  non-secret.
- Register the real OAuth access token as an MSB secret restricted to
  `chatgpt.com`.
- Require authority and TLS identity validation so an attacker hostname, raw
  IP, DNS redirection, or mismatched certificate never receives a substituted
  credential.
- Require exactly MSB 0.6.6 for this first contract and fail before guest
  credential use for any other version.
- Delegate OAuth refresh to the trusted host Codex app-server through
  `account/read {"refreshToken": true}`.
- Serialize concurrent LibreSBX refresh attempts, preserve the selected
  ChatGPT `account_id`, and reconcile the current token into the sandbox owned
  by each attached invocation. Other invocations reconcile independently after
  the same shared lock.
- Reconnect or restart guest Codex after secret rotation when required by
  current MSB connection-scoped secret snapshots.
- Add focused tests, an opt-in real proof, documentation, and the required
  feature version bump.

### OUT

- Enforcing that substitution occurs only in an `Authorization` header or only
  on specific methods and paths at an allowed OpenAI hostname.
- Preventing an active compromised guest from attempting reflection or other
  credential recovery through the allowed OpenAI authority.
- Preventing a credential recovered through that accepted reflection risk from
  subsequently being exfiltrated to an attacker-controlled destination.
- Claiming complete credential non-exportability until upstream MSB provides
  field/path policy suitable for that stronger boundary.
- A LibreSBX OAuth implementation, authenticated proxy, credential daemon,
  token database, secret manager, or general policy language.
- Guest login, logout, account switching, or guest-owned OAuth refresh.
- Claude or provider-general credential brokering.
- Spend quotas or rate limiting for intentionally authorized live compute.
- Seamless rotation on an already-pooled MSB connection.

## Approach

Use Microsandbox's existing destination-bound secret substitution as the
credential-use boundary.

After requiring exact runtime output `msb 0.6.6`, in API-key mode LibreSBX
continues to register
`OPENAI_API_KEY@api.openai.com`. The real value exists only in the trusted host
environment used by `msb create --secret` or `msb modify --secret` and in
MSB's trusted runtime memory; the guest normally sees only MSB's placeholder.
Host configuration remains the canonical API-key source, and LibreSBX creates
no durable credential store.

In OAuth mode, LibreSBX reads trusted host Codex state and creates two separate
artifacts:

1. A guest-local facade containing the MSB placeholder as the access token, an
   empty refresh token, and only the account metadata Codex needs locally.
2. The real access token supplied to MSB from a narrow host child environment
   and retained in trusted MSB runtime memory, destination-bound to
   `chatgpt.com`. Host Codex remains the canonical durable OAuth store; refresh
   and ID tokens never enter MSB.

Destination binding remains mandatory. MSB must validate exact HTTP authority
and TLS SNI alignment, pin the resolved destination, and verify the upstream
TLS peer before substitution. A placeholder sent to an attacker-controlled
hostname or raw IP, redirected across authorities, rebound after resolution, or
presented over a mismatched/disabled-verification TLS connection remains a
placeholder or triggers the configured block-and-terminate behavior; MSB never
directly places the real credential on that connection.

LibreSBX observes the trusted access token's expiry while managing an attached
session. Before expiry it acquires a per-auth-state host advisory lock, rereads
canonical state, and asks the official host `codex app-server` to force a
managed ChatGPT refresh only if still necessary. Codex owns the provider
protocol and refresh-token rotation. LibreSBX rereads the updated host state,
verifies that the facade's selected ChatGPT `account_id` is unchanged, and
updates only the sandbox owned by that invocation with
`msb modify --secret`. Other attached invocations wake independently, acquire
the same lock, reread the already-refreshed canonical state, and update their
own sandboxes. No global sandbox registry or daemon is introduced.

MSB 0.6.6 snapshots secret values per connection. This design therefore does
not require unsupported next-request rotation. After changing a token,
LibreSBX must cause guest Codex to establish a new authenticated connection;
if that cannot happen transparently, it terminates the current guest Codex
process with clear resume/retry guidance while preserving the sandbox and
workspace.

MSB 0.6.6 is field-agnostic at an allowed hostname. This version accepts that
limitation. Strict `Authorization`-only and compute-path-only substitution is a
future hardening feature, triggered when MSB exposes a stable policy interface
or a demonstrated exploit requires a different boundary. If wrong-field use
at an allowed OpenAI authority reflects the real token to the guest, the guest
may subsequently exfiltrate it to an attacker destination without further MSB
substitution. Destination binding alone does not prevent that end-to-end
failure; block-and-terminate protects wrong-destination substitution only.

## Simplicity Case

- **Simplest complete design:** replace the OAuth mount with the same
  destination-bound MSB secret mechanism already used for API keys, add one
  non-secret guest facade, and delegate refresh to host Codex.
- **Added machinery:** one advisory lock prevents concurrent refresh-token
  rotation; account continuity prevents rotating a sandbox onto another
  account; exact MSB 0.6.6 gating fixes the reviewed destination contract;
  explicit reconnection handles current MSB connection snapshots.
- **Deferred until measured:** field/header/path policy is deferred until an
  upstream MSB contract exists or allowed-authority reflection is demonstrated;
  reactive guest refresh is deferred unless proactive refresh plus reconnect
  proves insufficient in real sessions.
- **Complexity removed:** no upstream policy dependency, route table, custom
  proxy, daemon, OAuth client, token cache, refresh database, capability
  language, or seamless pooled-connection claim.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Never project the host refresh token or live `auth.json`. | Refresh authority is durable and must remain host-owned. |
| 2 | Keep MSB secrets destination-bound to the expected OpenAI hostname and verified TLS identity. | The real credential must not be sent to an attacker-controlled host or IP. |
| 3 | Defer field/header/method/path restrictions at the allowed OpenAI authority. | Current MSB does not expose this policy; the user explicitly accepted handling it later. |
| 4 | Delegate OAuth refresh to host Codex app-server. | Codex already owns the provider protocol and canonical credential state. |
| 5 | Serialize refresh with a host advisory lock and reread state under the lock. | Multiple sandboxes must not race a rotating refresh token. |
| 6 | Reconnect guest Codex after rotation. | Current MSB snapshots secrets per connection, so changing the source alone is not a seamless guarantee. |
| 7 | Keep the supervisor invocation-scoped. | The current experience does not justify a new daemon or recovery subsystem. |
| 8 | Pin the first boundary to exact MSB 0.6.6. | Destination/TLS behavior is security-critical and cannot be inferred for other versions. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A compromised guest abuses field-agnostic substitution at an allowed OpenAI host, learns the token, then exfiltrates it. | High | Record this as an accepted v1 limitation and add field/path policy later; block-and-terminate does not mitigate allowed-authority reflection. |
| 2 | A guest sends the placeholder to an attacker host or IP. | High | Require MSB authority binding, DNS pinning, TLS verification, and real tests proving no substitution occurs. |
| 3 | An old pooled connection keeps the expired token. | Medium | Reconnect or restart guest Codex after rotation; never claim seamless next-request rotation. |
| 4 | Concurrent sessions race refresh-token rotation. | Medium | Use a bounded per-auth-state advisory lock and reread canonical state before refreshing. |
| 5 | Host account changes during refresh. | High | Compare account/workspace before and after refresh and refuse to rotate on mismatch. |
| 6 | App-server or facade compatibility changes. | Medium | Test the supported packaged Codex contract and fail with host-login guidance rather than exposing guest login. |
| 7 | A compromised live guest consumes account compute. | High | Document this accepted capability; stopping the sandbox removes its usable substitution channel. |

## Success Criteria

- [ ] Built-in Codex never mounts or copies the real host `auth.json` and never
  directly projects or persists a real refresh token, ID token, API key, or
  access token in normal guest-visible state.
- [ ] API-key and OAuth Codex compute work using MSB placeholders and
  host-sourced secrets restricted respectively to `api.openai.com` and
  `chatgpt.com`.
- [ ] Exact MSB 0.6.6 is required, and sending either placeholder through an
  alternate hostname, raw IP, Host/`:authority` versus SNI mismatch, forged
  allowed SNI to an attacker IP, cross-authority redirect, DNS
  redirection/rebinding, invalid TLS peer, or disabled TLS verification never
  causes MSB to transmit the real credential.
- [ ] OAuth refresh uses host Codex app-server, simultaneous LibreSBX sessions
  perform at most one necessary refresh, and account/workspace mismatch fails
  without rotating the sandbox.
- [ ] After refresh, the sandbox and guest filesystem workspace persist while
  guest Codex reconnects or exits with clear resume guidance before using the
  new token.
- [ ] Documentation explicitly distinguishes destination isolation from the
  deferred field/path non-exportability guarantee, including the possibility
  that allowed-authority reflection could expose a token for later
  exfiltration.

## Next Step

After an independent design review returns SHIP, persist the evidence below
and verify its content digest before reviewing the updated wish.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `5e2bf227aded1eb46ad12a8ac480dc754bf57438bbca51deeadfd0f69dea897b`
- **Reviewer:** /root/relaxed_design_review
- **Reviewed at:** 2026-07-26T03:59:50.000Z
<!-- genie-design-review:end -->
