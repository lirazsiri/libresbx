# Wish: Claude host-mediated OAuth boundary

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `claude-oauth-boundary` |
| **Date** | 2026-07-27 |
| **Author** | Codex + user |
| **Appetite** | medium |
| **Branch** | `feat/claude-oauth-boundary` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Replace built-in Claude's live projection of the host OAuth credential file
with a destination-bound Microsandbox access-token secret. Claude receives only
its supported `CLAUDE_CODE_OAUTH_TOKEN` placeholder and the already filtered
non-secret account snapshot; the host refresh token remains host-only. Preserve
the shared `--disable-credential-isolation` option for its existing built-in
Codex OAuth use and extend it to built-in Claude subscription auth as an
explicit fallback that restores the prior live read-write Claude credential
mount when the isolated mechanism is unusable.

**Problem:** built-in Claude currently needs a live writable host credential
mount, so an untrusted guest receives host refresh authority even though
Microsandbox can destination-bind the already-issued access token.

**Direct-wish rationale:** this is a narrow extension of the shipped Codex
credential boundary and the merged Claude first-launch/account-state behavior,
with no unresolved product choice that requires a separate brainstorm.

## Current Evidence and Credential Contract

- Installed Claude Code `2.1.220` documents and consumes
  `CLAUDE_CODE_OAUTH_TOKEN`, and identifies `api.anthropic.com` as the
  first-party model API authority.
- The trusted host credential is a top-level JSON object containing a
  `claudeAiOauth` object. Isolation accepts `accessToken` only as a non-empty
  opaque string and `expiresAt` only as a positive integer epoch-millisecond
  value (booleans are invalid) strictly greater than the current wall clock
  plus `300000` milliseconds.
- `refreshToken` and `refreshTokenExpiresAt` may be present in trusted host
  state but are ignored and never retained by the parser result. All other
  credential fields are non-authoritative for this boundary.
- The trusted host profile identity is the exact non-empty string tuple
  `(.oauthAccount.accountUuid, .oauthAccount.organizationUuid)`. The parser
  does not normalize either value. Missing or malformed credential/profile
  fields fail closed with redacted errors.
- Installed Claude access tokens are opaque and the persisted credential does
  not retain the login response's `tokenAccount`. Under LibreSBX's stated
  threat model, host auth and profile are trusted state that may be invalid;
  offline token/profile correlation is therefore not invented as a new
  security scan. A stale trusted tuple can cause an ordinary provider failure,
  while the tuple is reread before every create/modify and prevents known
  cross-profile sandbox reuse.

## Scope

### IN

- Parse trusted host Claude OAuth state without retaining or projecting its
  refresh token, validate access-token expiry, and select the trusted stable
  account identity `(oauthAccount.accountUuid,
  oauthAccount.organizationUuid)` from the host Claude profile while leaving
  the existing guest snapshot allowlist unchanged.
- Set guest `CLAUDE_CODE_OAUTH_TOKEN` to an MSB placeholder and bind the real
  access token only to verified TLS for `api.anthropic.com`.
- Require exact MSB 0.6.6 and the exact Claude OAuth labels defined below;
  reject legacy, direct-mode, wrong-mode, and wrong-account sandbox reuse.
- Reconcile the current access token into reused sandboxes with
  `msb modify --secret` before execution.
- Extend `--disable-credential-isolation` to built-in Claude subscription auth,
  restoring the existing live read-write `~/.claude/.credentials.json`
  projection with a prominent provider-specific lifetime warning, without
  changing its existing built-in Codex behavior.
- Add deterministic parser/control-flow tests, a compact real-MSB
  allow/disallow boundary proof, conditional live client QA, and user
  documentation.

### OUT (superseded 2026-07-28 for automatic refresh; see Decisions)

- ~~Refreshing, rotating, logging into, logging out of, or otherwise mutating a
  real Claude credential without a later explicit user authorization.~~
  Superseded: the user explicitly authorized automatic refresh on 2026-07-28.
- Implementing Claude's OAuth protocol or calling its token endpoint directly.
  Still OUT — automatic refresh (below) delegates to the real host `claude`
  CLI instead.
- A custom proxy, credential daemon, token store, provider-general broker, or
  guest-owned refresh mechanism.
- Header/path restrictions or complete non-exportability from an active guest
  at the allowed Anthropic authority.
- Changing the existing filtered `.claude.json` onboarding/account snapshot.
- Offline derivation of account identity from the opaque current access token;
  the installed Claude credential store does not retain its login/refresh
  `tokenAccount`, so this is deferred until a documented non-refresh local
  interface or equivalent grounded fixture exists.
- Version bumps or release metadata.
- Any change to Claude API-key behavior: its current destination-bound
  `ANTHROPIC_API_KEY@api.anthropic.com` path remains unchanged and receives no
  Claude OAuth exact-version gate or OAuth boundary labels.
- Any change to the shipped built-in Codex OAuth/direct-fallback behavior
  except regression coverage proving that the shared option still works.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use Claude Code's supported `CLAUDE_CODE_OAUTH_TOKEN` environment variable with an MSB placeholder. | It avoids fabricating or projecting `.credentials.json`; the guest needs only an external access token and has no refresh token to use. |
| 2 | Bind OAuth to `api.anthropic.com` and keep `--on-secret-violation block-and-terminate`. | Installed Claude Code identifies this as its first-party API authority, and MSB can substitute only after verified TLS to that host. |
| 3 | Fail closed when host access-token expiry is absent, malformed, expired, or within a five-minute window, *unless* an automatic refresh (Decision 8) recovers it first. | Superseded 2026-07-28: the user explicitly authorized automatic refresh, redefining this wish's original OUT-of-scope boundary. An expired token cannot prove positive guest access safely; automatic refresh restores freshness before this check is reached. |
| 8 | On near-expiry, invoke the real host `claude` CLI (`--safe-mode --no-session-persistence -p "..." --model haiku`, isolated scratch cwd) instead of implementing Anthropic's OAuth refresh endpoint directly, mirroring Codex's delegation to `codex app-server`. | Codex exposes a metadata-only forced-rotate RPC (`account/read {"refreshToken": true}`); Claude Code has no equivalent primitive. Manual research (real installed Claude CLI, isolated scratch `HOME`, real credentials never touched) confirmed `claude auth status`/`claude doctor` never refresh, but a real `-p` invocation does transparently rotate an actually-invalid token via the stored `refreshToken` and persists it to `.credentials.json` — the same mechanism Claude Code already uses reactively after any real 401. `--safe-mode` was chosen over `--bare` because `--bare` forces API-key-only auth and never touches the OAuth credential at all. This can only recover a token that has truly expired, not one merely inside the lead window but still server-valid; that known asymmetry with Codex is accepted, not treated as a defect. |
| 4 | Use the exact trusted host profile tuple `(oauthAccount.accountUuid, oauthAccount.organizationUuid)` for Claude OAuth reuse identity. | Installed Claude populates these fields from login/refresh `tokenAccount`; the persisted OAuth shape does not retain `tokenAccount` and its access token is opaque. Under the project threat model host auth/profile state is trusted but may be invalid, so an absent or changed tuple is an ordinary fail-closed operational error rather than a new adversarial boundary. |
| 5 | Label Claude OAuth sandboxes with `sbx.claude-boundary-schema=1`, `sbx.claude-auth-mode=oauth`, and `sbx.claude-account-id=<fingerprint>`. | Exact provider-specific labels prevent legacy, direct-mode, or another-account reuse without altering Codex or Claude API-key labels. |
| 6 | Define `<fingerprint>` as lowercase hex SHA-256 over a domain-separated, length-framed profile tuple. | Hash `b"libresbx-claude-account-label-v1"` followed, in tuple order, by each UTF-8 value prefixed with its unsigned 8-byte big-endian byte length. This is deterministic and avoids putting raw account identifiers in runtime labels. |
| 7 | Keep `--disable-credential-isolation` shared and invocation-only. | Existing built-in Codex OAuth continues unchanged; built-in Claude subscription auth gains the same recovery control, while custom-template/unsupported and provider API-key uses are rejected. |

## Simplicity Case

- **Simplest complete design:** reuse MSB's existing destination-bound secret
  primitive and Claude's existing external OAuth-token environment variable;
  remove the normal credential mount and reconcile one access-token secret.
- **Added machinery:** one small Claude credential parser, expiry/profile
  check, and three Claude OAuth reuse labels are required to avoid exporting
  refresh authority or reusing a sandbox across auth modes/accounts.
- **Deferred until measured:** automatic host refresh waits for an official,
  bounded Claude interface and explicit authorization to exercise a resettable
  real credential; stronger policy at the allowed authority waits for upstream
  MSB support or a demonstrated attack requiring it.
- **Complexity removed:** no guest facade file, OAuth client, refresh lock,
  daemon, proxy, custom protocol, token database, or new durable secret store.

## Dependencies

**depends-on:** none
**blocks:** none

The former `claude-auth-state` dependency is already satisfied by merged base
commit `05b0508` (`Merge fix/claude-first-launch-dialogs`); any stale lifecycle
document that still presents it as pending is non-authoritative.

## Success Criteria

- [x] Normal built-in Claude OAuth plans never mount, copy, persist, or expose
  the host `.credentials.json`, refresh token, or real access token in guest
  state, argv, dry-run output, diagnostics, or new LibreSBX storage.
- [x] Guest Claude receives the literal MSB placeholder through
  `CLAUDE_CODE_OAUTH_TOKEN`; the real access token is sourced only in the child
  environment for `msb create --secret` or `msb modify --secret` and is
  restricted to `api.anthropic.com`.
- [x] MSB 0.6.7 or newer is required for exact-header isolated built-in Claude
  OAuth credentials, and legacy, wrong-mode, or wrong-account sandboxes are
  rejected before modify, start, or exec.
- [x] Empty access tokens and absent or malformed `expiresAt` metadata fail
  before sandbox creation/reuse without echoing credential values; non-empty
  opaque access tokens are accepted. Near-expiry credentials (Decision 8,
  2026-07-28) trigger one locked, delegated real-`claude` CLI refresh attempt
  before failing; a refresh that still leaves the token near-expiry or
  expired fails exactly as before, without leaking token/refresh values.
- [x] Trusted credential expiry and the exact profile account tuple are reread
  and validated immediately before both `msb create` and
  `msb modify --secret`; account mismatch rejects before modify, start, or
  exec.
- [x] A reused sandbox receives the current host access-token mapping before
  execution while existing guest processes and connections remain untouched.
- [x] Existing filtered onboarding/account metadata still gives fresh guest
  Claude immediate status and interactive readiness without exposing unrelated
  host profile state.
- [x] `--disable-credential-isolation claude` restores the live read-write host
  credential projection only for built-in Claude subscription auth, rejects
  Claude API-key and custom/unsupported use, preserves existing built-in Codex
  behavior, bypasses the Claude isolated-boundary preflight, and warns that
  surviving guest processes retain read/write/refresh authority for the
  sandbox mount lifetime until it is stopped or removed.
- [x] Focused/full synthetic tests and the real-MSB allow/disallow authority
  proof pass. The opt-in real client test records an expected redacted skip
  while the current host token is expired; positive status/model evidence is
  conditional QA only with an already-valid token or later explicit refresh
  authorization.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — credential parsing plus reuse invariants | `engineer-standard` / high | Implement Claude access-token isolation, labels, reconciliation, and synthetic coverage. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — explicit unsafe fallback and integration surface | `engineer-standard` / high | Extend the direct credential fallback, documentation, and opt-in real no-refresh validation. |

## Execution Groups

### Group 1: Destination-bound Claude access token

**Goal:** Make built-in Claude subscription authentication usable without
placing host refresh authority or real token values in guest-visible state.

**Deliverables:**
1. A focused Claude OAuth parser that returns a redacted account identity,
   access token, and trusted expiry while discarding refresh state.
2. Placeholder guest environment, `api.anthropic.com` MSB secret planning,
   exact-runtime validation, boundary labels, reuse admission, and
   invocation-time secret reconciliation.
3. Synthetic parser, planning, ordering, reuse, expiry, and redaction tests.

**Acceptance Criteria:**
- [x] Complete synthetic host OAuth/profile fixtures produce one
  `CLAUDE_CODE_OAUTH_TOKEN@api.anthropic.com` secret and guest
  `CLAUDE_CODE_OAUTH_TOKEN=$MSB_CLAUDE_CODE_OAUTH_TOKEN`, with no normal
  credential projection.
- [x] Only the access token enters the `msb` child environment; refresh token
  and credential document never enter commands, guest artifacts, errors, or
  stored state.
- [x] New sandboxes receive the secret at create; reused matching sandboxes run
  `msb modify --secret` before start or exec.
- [x] Exact boundary labels are required for automatic and explicit-name reuse,
  and trusted host account identity—not guest metadata—authorizes reconcile.
- [x] Invalid or insufficiently fresh credentials fail before any runtime
  mutation and never call a real refresh path.

**Validation:**
```bash
PYTHONPATH=src pytest -q tests/unit/test_claude_credentials.py tests/unit/test_microsandbox_auth_mounts.py tests/unit/test_microsandbox_backend.py tests/test_dry_run.py
```

**depends-on:** none

---

### Group 2: Claude fallback and boundary proof

**Goal:** Preserve explicit direct access when isolation fails and complete the
boundary with deterministic and real-MSB proofs that require no OAuth refresh.

**Deliverables:**
1. Claude support in `--disable-credential-isolation`, including applicability
   checks, provider-specific warnings, docs, and tests.
2. A compact synthetic real-MSB test proving the intended authority receives
   the substituted sentinel while a reachable disallowed authority does not,
   plus an opt-in real client test that skips unless the existing host token is
   already outside the refresh window.
3. Focused CLI, documentation, packaging, and full-suite validation.

**Acceptance Criteria:**
- [x] Dry-run proves the fallback restores only the host Claude credential
  mount and does not configure secrets, boundary labels, version preflight, or
  reconcile.
- [x] The fallback rejects Claude API-key mode, custom/unsupported agents,
  missing `HOME`, and missing host credentials without exposing values, while
  existing built-in Codex fallback tests remain green.
- [x] Normal isolated-path documentation and fallback warnings accurately
  distinguish their trust boundaries and state that fallback exposure persists
  for surviving guest processes until the sandbox is stopped or removed.
- [x] A later isolated Claude launch rejects reuse of a direct-mode sandbox
  before modify, start, or exec.
- [x] The real test never invokes login or refresh, never prints credentials or
  raw identity, and its redacted skip is expected completion evidence when the
  current token is not already usable. A positive status/model assertion runs
  only with an already-valid token or later explicit refresh authorization.
- [x] The full suite, docs tests, `git diff --check`, and package build pass.

**Validation:**
```bash
PYTHONPATH=src pytest -q
LIBRESBX_REAL_MICROSANDBOX=1 PYTHONPATH=src pytest -q tests/test_real_microsandbox_claude_auth.py -k destination_boundary
LIBRESBX_REAL_HOST_AGENTS=1 PYTHONPATH=src pytest -q tests/test_real_microsandbox_claude_auth.py
python -m build
git diff --check
```

**depends-on:** Group 1

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] Inspect a normal guest structurally and prove it has the external-token
  placeholder and filtered metadata but no `.credentials.json` or real token.
- [x] With an already-valid host token, verify first guest status and one
  minimal model request succeed while the host credential hash, inode, size,
  and mtime remain unchanged.
- [x] Verify a reachable disallowed authority cannot receive the real secret
  using the compact real-MSB boundary test.
- [x] Verify the explicit fallback dry run shows the live writable Claude
  credential mount and its warning without performing a real refresh.
- [x] Run focused, full, documentation, and packaging checks.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Installed Claude changes or removes `CLAUDE_CODE_OAUTH_TOKEN`. | High | Pin behavior with an opt-in real client test and fail closed when the external-token contract is unavailable. |
| Current real host access token is expired. | High | Do not refresh implicitly; complete synthetic proof and defer positive live QA until explicit authorization produces a fresh token. |
| Claude uses another authority for a model flow. | Medium | Bind only the observed first-party API authority; fail closed and widen only with grounded real evidence and user-visible review. |
| Direct fallback exposes refresh authority to the guest. | High | Keep the flag invocation-only and provider-scoped, but warn that the resulting persistent mount remains exposed to surviving guest processes until sandbox stop/removal; reject direct-mode reuse from isolated launches. |

---

## Review Results

### Plan review — 2026-07-27T06:53:11Z

- **Context:** plan review before execution
- **Reviewed SHA-256:** `0c3fcfdd647566f962b02cce97c6b989d9043bac606f070f7f82c4e9f0764fdc`
- **Verdict:** FIX-FIRST
- **Validation:** document structure present; `git diff --check` passed;
  implementation validations intentionally not run for a plan-only branch.
- **HIGH:** preserve existing Codex fallback while adding Claude; do not reject
  all non-Claude uses of the shared option.
- **HIGH:** define exact Claude credential shape, epoch-millisecond expiry,
  accepted opaque access token, token/profile account correlation, label
  schema, and precise API-key scope.
- **HIGH:** make deterministic and real-MSB tests the completion gate while the
  real token is expired; keep positive live model access as conditional QA
  requiring an already-valid token or later explicit refresh authorization.
- **MEDIUM:** add `git diff --check`, record the merged `claude-auth-state`
  dependency, and state the testable problem/direct-wish rationale.
- **Advisory security lens:** warn that the direct fallback exposure persists
  for the sandbox/mount lifetime, and revalidate trusted expiry immediately
  before create or modify.

### Plan re-review — 2026-07-27T07:08:43Z

- **Context:** plan re-review, fix loop 1/3, before execution
- **Reviewed SHA-256:** `88336bb8faf7b8a11d4687c8df011a73453162d9e2fe071a9f4f44478f0f24f4`
- **Verdict:** SHIP
- **Validation:** all initial HIGH/MEDIUM gaps resolved; both groups have
  concrete acceptance criteria, dependencies, and validation commands;
  implementation checks intentionally deferred because this is a plan-only
  handoff.
- **Dependency evidence:** merged commit `05b0508` is an ancestor of the
  reviewed branch.
- **DX advisory for execution:** update `sbx --help`, `sbx help run`, README,
  and `sbx.1` consistently for the shared Codex/Claude option; rejection
  errors must state what failed, why the mode is unsupported, and the next
  action (remove the flag or use built-in subscription auth).

### Group 1 execution review — 2026-07-27

- **Reviewed commit:** `99b2ba79fcf6da630f9f9bea8650579443064645`
- **Verdict:** SHIP
- **Validation:** independent `git diff --check HEAD^ HEAD` passed; supplied
  exact-tree group validation passed `344 passed in 3.96s`.
- **Evidence:** the parser discards refresh state and enforces token freshness;
  normal Claude OAuth plans use the MSB placeholder and destination-bound
  `api.anthropic.com` secret; exact runtime and provider labels gate reuse;
  matching reuse reconciles the reread token before start or exec.
- **Non-blocking MEDIUM:** the exact-version failure message still names the
  Codex boundary when enforcing the Claude boundary; use a provider-neutral or
  provider-specific diagnostic in a later touched path.

### Group 2 execution review fix-loop 1 — 2026-07-28

- **Reviewed commit:** `349588a38e966847e75d776d99f372ab120e874a`
- **Verdict:** FIX-FIRST
- **CRITICAL:** direct Claude and Claude API-key plans both lacked a credential
  boundary discriminator, allowing automatic or explicit-name cross-mode reuse.
- **HIGH:** the direct fallback checked only the host environment, allowing a
  non-empty template/config/CLI-forwarded `ANTHROPIC_API_KEY` to bypass
  rejection.
- **Positive evidence:** focused mount, bypass, warning, Codex-preservation, and
  no-version-bump checks passed; `git diff --check` passed.

### Group 2 execution review fix-loop 2 — 2026-07-28

- **Reviewed commit:** `b11a63cd3ebb170b6cb6e71d4a9d2b191ac75b03`
- **Verdict:** FIX-FIRST
- **HIGH:** the reuse fix overcorrected by assigning ordinary Claude API-key
  plans an OAuth-style boundary, version preflight, and reconcile path.
- **Required correction:** use a direct-fallback-only reuse discriminator while
  preserving pre-feature Claude API-key planning and runtime behavior.

### Group 2 execution re-review — 2026-07-28

- **Reviewed commit:** `8876c3d40199869be461008ac87cdc9ae290920d`
- **Verdict:** SHIP
- **Validation:** focused affected tests passed `19 passed, 332 deselected`;
  package build and `git diff --check` passed.
- **Evidence:** the explicit Claude fallback mounts credentials read-write;
  direct/API-key cross-reuse is rejected in both directions; effective API-key
  bypasses fail redacted; ordinary Claude API-key and Codex behavior remain
  unchanged.

### Automatic refresh addendum — 2026-07-28

- **Authorization:** the user explicitly redefined this wish's original
  OUT-of-scope refresh boundary mid-conversation ("I am redefining those
  boundaries... we should auto refresh Claude OAuth credentials if we can do
  that cleanly"), on the condition that libresbx never implements Anthropic's
  OAuth protocol itself (Decisions 3 and 8 above).
- **Evidence:** manual research against the real installed `claude` CLI
  (2.1.220), always in an isolated scratch `HOME` with the real
  `~/.claude/.credentials.json` never mutated, established that `claude auth
  status`/`claude doctor` never refresh, but `claude -p "..."` transparently
  rotates an actually-invalid access token via its stored `refreshToken` and
  persists the result to disk — confirmed via corrupted-token round-trips.
- **Implementation:** `load_claude_oauth_credentials` no longer enforces
  freshness; `ClaudeOAuthPreflight` gained the same double-checked-lock,
  refresh-then-reread control flow as `CodexOAuthPreflight`, delegating to
  `_refresh_with_claude_cli` (`claude --safe-mode --no-session-persistence -p
  "..." --model haiku` in an isolated scratch cwd) instead of calling
  Anthropic's OAuth endpoint directly.
- **Validation:** `tests/unit/test_claude_credentials.py` rewritten to cover
  refresh-then-reread, lock concurrency, account-mismatch pre/post-refresh,
  timeout/non-zero-exit, and still-stale-after-refresh fail-closed cases,
  mirroring `tests/unit/test_codex_credentials.py`. New opt-in
  `tests/test_real_claude_credentials.py` (gated by
  `LIBRESBX_REAL_HOST_AGENTS=1`) proves the real CLI repairs a corrupted
  access token end-to-end with zero side effects (a canary `SessionStart`
  hook never fires under `--safe-mode`) and leaves the real host credentials
  file untouched; it was run and passed against this developer's real login.

---

### Lifecycle closure review — 2026-08-02

- **Current main target:** `7e432e5a6854f867e0705d7e98628cbf6fa5f289`
- **Verdict:** `SHIP`
- **Closure:** implementation is complete and integrated; the governing
  success, group acceptance, and QA criteria are satisfied, and lifecycle
  bookkeeping has been reconciled.

---

## Files to Create/Modify

```
.genie/wishes/claude-oauth-boundary/WISH.md
src/libresbx/claude_credentials.py
src/libresbx/microsandbox_backend.py
src/libresbx/cli.py
src/libresbx/sbx_compat.py
tests/unit/test_claude_credentials.py
tests/unit/test_microsandbox_auth_mounts.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_dry_run.py
tests/test_real_microsandbox_claude_auth.py
tests/test_real_claude_credentials.py
tests/test_docs.py
README.md
sbx.1
```
