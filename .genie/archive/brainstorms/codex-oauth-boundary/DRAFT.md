# Codex Host-Mediated Credentials — Revised Brainstorm Draft

## Seed

LibreSBX currently live-mounts the host's `~/.codex/auth.json` into an
untrusted Microsandbox guest. That exposes the long-lived OAuth refresh token
and lets a compromised guest retain account access after the sandbox stops.
API keys have the same persistence problem if projected conventionally.

## Revised user intent

- Stop mounting or copying the host's live Codex authentication state.
- Keep OAuth refresh tokens entirely on the trusted host.
- Let normal guest Codex traffic use an OAuth access token or API key through
  Microsandbox's existing host-side secret substitution.
- Keep every secret destination-bound to its expected OpenAI hostname and
  verified TLS identity. A placeholder sent to an attacker-controlled hostname
  or IP must not be replaced with the real credential.
- Pin this first boundary to exact MSB 0.6.6, whose destination/TLS behavior is
  the reviewed contract; fail closed on any other version.
- Before each new LibreSBX Codex invocation, delegate any needed refresh to
  the official host Codex app-server and coordinate concurrent invocations so
  only one refresh occurs when necessary.
- Rotate the host-side MSB mapping without stopping or restarting existing
  sandboxes, Codex sessions, or other guest processes.
- Defer strict enforcement that substitution occurs only in the intended
  `Authorization` header or on particular OpenAI paths and methods.

## Accepted limitation

This first version removes direct credential projection but does not claim
complete credential non-exportability from an actively compromised guest. MSB
0.6.6 is destination-bound but field-agnostic: a guest may place its
placeholder in another header sent to the allowed OpenAI authority. Protecting
against reflection or other credential recovery through that allowed authority
requires a later upstream field/path policy or another explicit design. If the
guest recovers a token through that accepted risk, destination binding cannot
stop it from later exfiltrating the literal token.

The relaxation does not permit sending credentials to arbitrary destinations.
OpenAI authority binding, DNS pinning, TLS verification, and violation
termination remain mandatory.

## Chosen approach

1. Preserve the existing MSB API-key secret at `api.openai.com`.
2. Replace the OAuth `auth.json` mount with a guest-local facade containing an
   MSB placeholder access token, empty refresh token, and non-secret account
   metadata.
3. Register the real OAuth access token as a host-side MSB secret restricted to
   `chatgpt.com`.
4. During each new invocation's preflight, refresh canonical host OAuth state
   through `codex app-server` and
   `account/read {"refreshToken": true}` under a per-auth-state advisory lock.
5. Reconcile the current access token with that invocation's sandbox through
   `msb modify --secret` before start or exec. MSB uses the new mapping for
   future connections while existing connections retain their prior snapshot.
6. Never interrupt existing guest work for credential rotation. If an old
   connection outlives token validity, the user starts a new invocation.
7. Keep the implementation invocation-scoped: no monitor, daemon, process
   controller, OAuth client, proxy, token database, or provider-general
   framework.

## Wish readiness

WRS: ██████████ 100/100

Problem ✅ | Scope ✅ | Decisions ✅ | Risks ✅ | Criteria ✅
