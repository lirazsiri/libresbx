# Wish: Exact-header OAuth secret placement

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `exact-header-secret-placement` |
| **Date** | 2026-07-28 |
| **Author** | Codex + user |
| **Appetite** | small |
| **Branch** | `test/exact-header-secret-placement` |
| **Repos touched** | `libresbx`; `microsandbox` only if the installed patch fails |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Black-box test Microsandbox 0.6.7 exact-header secret placement with a
synthetic credential and controlled fake HTTPS API, including deliberate
attempts to place the placeholder in the wrong header and malformed values.
If that boundary fails, repair the narrow Microsandbox implementation and
repeat the same proof without using a real provider token.

## Scope

### IN

- A real-MSB synthetic test that proves the sentinel is substituted only in
  the configured request header and scheme at the allowed TLS authority.
- Negative requests covering a different header, missing/wrong scheme,
  combined value, and duplicate configured header without exposing the
  sentinel in test output.
- A conditional Microsandbox fix, focused tests, and rebuilt local test binary
  only if the installed 0.6.7 behavior fails the synthetic proof.

### OUT

- Real Codex or Claude credentials, provider calls, login, refresh, or token
  reflection attacks.
- Production LibreSBX Codex/Claude wiring; the existing OAuth wishes may adopt
  the proven primitive in a separate reviewed change.
- Method/path restrictions or response scanning at an allowed authority.
- Changing OAuth or API-key placement in production.
- Version bumps, releases, publication, remote branches, or pull requests.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Test with an opaque random sentinel and a local controlled TLS capture. | It exercises the real network boundary without requiring or risking a provider credential. |
| 2 | Use representative OAuth shape `Authorization: Bearer <placeholder>` without claiming a client-specific contract. | It directly proves the provider-neutral exact-header mechanism intended for later Codex/Claude adoption. |
| 3 | Set the synthetic secret violation policy to `passthrough`. | Every wrong-placement request must reach the controlled fake API with the literal placeholder, eliminating false passes caused by arbitrary blocking or connection failure. |
| 4 | Repair Microsandbox only after a reproduced black-box failure. | The installed patch may already be correct; speculative upstream edits would risk unrelated behavior and collide with an existing dirty checkout. |

## Simplicity Case

- **Simplest complete design:** create the existing synthetic sandbox with one
  direct `--secret-exact-header` configuration and send the same placeholder
  in allowed and forbidden header shapes.
- **Added machinery:** only request-shape cases and all-header-value capture in
  the existing local TLS harness; both are required to prove the new boundary
  without false passes.
- **Deferred until measured:** method/path policy and response/reflection
  containment remain deferred until Microsandbox exposes those primitives or
  a demonstrated provider flow requires them.
- **Complexity removed:** no real token fixture, proxy, mock provider, token
  parser, credential database, or client-specific traffic capture.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] An opt-in test against the installed real MSB observes the random
  sentinel only for exactly one `Authorization: Bearer <placeholder>` request
  at the allowed TLS authority.
- [x] The same endpoint does not observe the sentinel when the placeholder is
  sent in another header, with no/wrong scheme, as a combined value, or in
  duplicate `Authorization` fields; every negative request reaches the fake
  API with the literal placeholder and every duplicate value is inspected.
- [x] No real credential, raw account identity, or sentinel is printed on
  failures, dry runs, diagnostics, or committed fixtures.
- [x] If the installed MSB fails, the failure is reproduced in a focused
  upstream test, repaired without consuming the dirty primary checkout, and
  the identical black-box test passes against the rebuilt binary.
- [x] The tested installed binary is recorded by resolved path, version,
  SHA-256, and ELF Build ID; any rebuilt artifact is recorded the same way
  alongside its exact clean source commit.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3 — security-sensitive real-runtime proof with conditional cross-repo fix | `engineer-standard` / high | Prove the exact-header boundary and repair only if reproduced. |

## Execution Groups

### Group 1: Prove exact-header OAuth-shaped placement

**Goal:** Establish with synthetic fake-API evidence that MSB substitutes an
OAuth-shaped secret only in the allowed exact header.

**Deliverables:**
1. Extend the compact real-MSB TLS harness with one positive exact-header
   request and the complete wrong-placement matrix.
2. Capture all values of repeated target headers, use a unique path per case,
   and require every negative request to arrive with placeholders unchanged.
3. Repeat the correct and wrong-placement requests after
   `msb modify --secret`, proving rotation preserves the exact-header policy.
4. Record installed/rebuilt binary provenance without printing the sentinel.
5. If and only if the installed black-box proof fails, add the smallest
   focused Microsandbox handler fix and regression test in an isolated
   detached worktree created at committed patch tip
   `bc63e55482fdcee305235f49d4178dc587ce3342`, rebuild, and rerun the proof
   through `LIBRESBX_TEST_MSB=<absolute-rebuilt-msb>`.

**Acceptance Criteria:**
- [x] The artificial real-runtime proof distinguishes correct placement from
  every wrong-placement case and passes against the tested binary.
- [x] The correct request arrives with the real random sentinel and every
  negative request arrives at its unique path with only literal placeholder
  values, including all duplicate `Authorization` values.
- [x] After live rotation, a fresh correct request receives the new sentinel,
  every wrong-placement case still arrives unchanged, and the existing
  pre-rotation connection keeps its old snapshot without a restart.
- [x] Existing destination-binding and live-rotation coverage remains green.
- [x] Any Microsandbox change is confined to the reproduced defect, does not
  overwrite the dirty primary checkout, and passes its focused Rust tests.

**Validation:**
```bash
LIBRESBX_REAL_MSB_CODEX_SYNTHETIC=1 PYTHONPATH=src pytest -q tests/test_real_microsandbox_codex_credentials.py
PYTHONPATH=src pytest -q
git diff --check

# Conditional only after a reproduced failure, from the isolated Microsandbox
# worktree rooted at bc63e55482fdcee305235f49d4178dc587ce3342:
cargo test -p microsandbox-network exact_header
cargo build -p microsandbox-cli --bin msb
LIBRESBX_TEST_MSB=<worktree>/target/debug/msb LIBRESBX_REAL_MSB_CODEX_SYNTHETIC=1 PYTHONPATH=src pytest -q tests/test_real_microsandbox_codex_credentials.py
```

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] Run the opt-in real-MSB test against the installed/rebuilt binary and
  confirm positive placement plus every negative control.
- [x] Confirm the fake API saw the sentinel only in the one correct
  `Authorization: Bearer` request and saw literal placeholders in all wrong
  placements.
- [x] Run the full LibreSBX suite and conditional focused Microsandbox tests.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Installed `msb` does not correspond exactly to the visible source checkout. | Medium | Treat the binary as the black-box target, record its version/path, and use an explicit rebuilt path for any repair verification. |
| The Microsandbox source checkout has unrelated staged and unstaged changes. | High | Never edit or reset it; use an isolated detached worktree from the patch commit and stop if the defect depends on uncommitted state. |
| A client uses a different OAuth header shape. | Low | This proof is provider-neutral and makes no production client claim; verify each installed client separately before adoption. |
| Negative requests are blocked before reaching the capture. | Medium | Use `--on-secret-violation passthrough`; require each unique negative path to arrive and reject any missing request as a failed test. |

---

## Review Results

### Plan review — 2026-07-28

- **Reviewed SHA-256:** `56c14f3a6139612a2d614575699666f79018455ba7f059b252e54f9c0d67abff`
- **Verdict:** SHIP
- **Validation:** `git diff --check` passed; implementation and real-runtime
  validations were correctly deferred to execution.
- **Evidence:** the plan is limited to the fake-API proof and conditional
  upstream repair; production adoption is OUT. Passthrough plus mandatory
  unique-path observation prevents arbitrary-block false passes, duplicate
  target fields require all-value inspection, the full matrix repeats after
  rotation, and any repair uses the exact committed upstream baseline in an
  isolated worktree with an explicit rebuilt-binary override.
- **Installed target:** resolved
  `/home/z/.local/opt/microsandbox/v0.6.7/bin/msb`, version `0.6.7`, SHA-256
  `7ca381d6871d7cb62594d72a7b4360244a8d5ed9b87f4219997efb9a24192412`,
  Build ID `0d67e1029e1331285f01a49444c8fe876fef23d6`.

### Group 1 execution review — 2026-07-28T15:23:36+08:00

- **Reviewed commits:**
  `7dfdb05fc5febdc15129ffcbf15d2d2eb40340af` (exact-header proof),
  `f1bacea1d5a10b673c0f45fe9dc0593fe40ce741` (stable runtime
  lookup), rebased onto current `main`
  `bd53203f66c4a103e0c8c20b5a643b2e745f5f52`
- **Verdict:** SHIP
- **Scope:** only `tests/test_real_microsandbox_codex_credentials.py`
  changed; no production LibreSBX or Microsandbox source changed.
- **Boundary evidence:** the fake HTTPS API received the real sentinel only
  for the exact `Authorization: Bearer` request. Wrong header, missing/wrong
  scheme, combined value, duplicate target fields, and a disallowed authority
  all arrived with literal placeholders. The complete matrix passed before
  and after live rotation, while the pre-rotation connection retained its old
  snapshot without interruption.
- **Validation:** focused real-runtime proof passed `2 passed in 6.50s`;
  `git diff --check` passed; worktree was clean. The full suite produced
  `1358 passed, 15 skipped, 2 failed`; both failures reproduced unchanged on
  clean `main` and concern unrelated packaging/help and subprocess import-path
  behavior. After rebasing onto
  `bd53203f66c4a103e0c8c20b5a643b2e745f5f52`, the focused proof passed
  again with `2 passed in 6.36s` and `git diff --check` remained clean.
- **Quality review:** SHIP with no remaining findings after stable
  installation-local `libkrunfw.so`/`.so.5` discovery replaced a
  version-specific filename.
- **Conditional repair:** not exercised because the installed Microsandbox
  proof passed; `/home/z/src/microsandbox` was not modified.

### Integration — 2026-07-28

- Local `main` fast-forwarded to the reviewed, rebased topic at `5fe7cd0`.
- Required QA and focused real-runtime validation were complete before this
  transition; the wish is SHIPPED.

---

## Files to Create/Modify

```
.genie/wishes/exact-header-secret-placement/WISH.md
tests/test_real_microsandbox_codex_credentials.py
# Conditional only after a reproduced upstream failure:
<isolated-microsandbox-worktree>/crates/network/lib/secrets/handler.rs
```
