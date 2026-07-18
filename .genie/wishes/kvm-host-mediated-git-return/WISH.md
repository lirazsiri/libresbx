# Wish: Git-aware private KVM workspaces with host-mediated Git return

| Field | Value |
|-------|-------|
| **Status** | APPROVED |
| **Slug** | `kvm-host-mediated-git-return` |
| **Date** | 2026-07-18 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `wish/kvm-host-mediated-git-return` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/kvm-host-mediated-git-return/DESIGN.md) |

## Summary

Make KVM/Microsandbox launches from Git worktrees private by default, removing
the guest's live write path into the host checkout while preserving a clear
compatibility escape hatch for non-Git directories and explicit user opt-out.
Return only changed committed guest branches through a host-owned bare landing
repository so users can inspect and promote results with ordinary Git without
automatically changing the original worktree.

## Scope

### IN

- Detect supported Git worktrees before KVM projection; default them to private
  repository/workspace mode and capture a creation-time branch/OID manifest.
- Preserve live writable behavior for definitively non-Git directories with a
  warning; add explicit `--live-workspace` opt-out for Git directories and make
  the mode part of persistent sandbox identity.
- Keep known control-plane masks active in live mode and report them in dry-run.
- Synchronize changed guest `refs/heads/*` only: ref-discover first, compare to
  the seed manifest, and import candidates into a per-sandbox host-owned bare
  landing repository under `refs/remotes/sbx-<session>/*`.
- Support automatic final sync after foreground command completion and an
  on-demand sync when concurrent streaming exec is available.
- Keep original host refs, working tree, config, hooks, and object database
  unchanged until explicit promotion.

### OUT

- No automatic checkout, merge, cherry-pick, branch update, or working-tree
  mutation in the original repository.
- No guest-writable host Git directory, bare repository, object store,
  alternates, refs directory, or shared `.git` subtree.
- No automatic import of tags, notes, replacement refs, stashes, guest remotes,
  pseudo-refs, dangling commits, or uncommitted state.
- No continuous background polling, immutable sync-generation archive, or
  custom Git daemon/protocol in the first version.
- No bubblewrap workspace-policy change; this wish covers KVM/Microsandbox.
- No linked-worktree/submodule materialization when metadata points outside the
  copied root; fail closed and require the explicit live override until that
  shape receives a separate design.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Git worktrees default to private mode in KVM; non-Git paths retain live compatibility behavior. | Git provides a commit/ref return boundary; non-Git paths do not. |
| 2 | `--live-workspace` explicitly opts a Git worktree back into live writable behavior. | Restoring a host write channel must be visible, deliberate, and part of persistent sandbox identity. |
| 3 | Broken/unsupported Git discovery fails closed. | Discovery failure must not become a downgrade oracle to a live host mount. |
| 4 | The repository root is the private-copy unit for nested launches; guest cwd preserves the relative launch path. | Git metadata and branches live at the root; dry-run reports the broadened read boundary. |
| 5 | The seed baseline is an immutable branch-name/OID manifest captured at sandbox creation. | Comparing against current host refs would misclassify independent host movement as sandbox output. |
| 6 | Ref discovery precedes pack transfer and only changed branches are fetched. | `ls-remote` avoids creating a landing repo or transferring objects for untouched sandboxes. |
| 7 | Changed refs land in a per-sandbox bare host repository under `refs/remotes/sbx-<session>/*`. | It isolates untrusted objects and has no working tree; explicit promotion remains the review boundary. |
| 8 | Upload-pack over `msb exec --quiet --stream` is primary; multi-branch bundle is fallback. | Standard Git smart transport is incremental and avoids a resident service; bundle handles non-byte-clean streams. |
| 9 | Final sync is automatic; periodic polling is deferred. | Command completion is a concrete loss boundary; background coordination lacks current demand evidence. |

## Simplicity Case

- **Simplest complete design:** Git-aware private KVM copy, one seed manifest,
  changed-only heads fetch into one per-sandbox bare landing repo, and explicit
  promotion. Non-Git paths keep current live behavior.
- **Added machinery:** Worktree discovery and the seed manifest select safe mode
  and distinguish copied input from guest output. Ref discovery and candidate
  refspecs avoid unnecessary packs and confusing remote refs. A bare landing
  repo provides the requested safe host space. Final sync avoids losing commits
  at command exit. One host transport wrapper bridges Git's packet stream.
- **Deferred until measured:** periodic sync when users demonstrate a need for
  visibility during long-running commands; linked-worktree materialization when
  fail-closed handling proves too restrictive; immutable generations when
  current changed-set refs are insufficient; tags/non-branch refs when needed.
- **Complexity removed:** no shared mutable Git state, push service, global
  object pool, merge automation, custom artifact format, or recovery database.

## Dependencies

**depends-on:** kvm-runtime-core
**blocks:** none

## Success Criteria

- [ ] Normal KVM launch inside a supported Git worktree selects private mode;
  guest writes cannot alter the original worktree or `.git` metadata.
- [ ] Definitively non-Git launch retains live writable compatibility behavior
  with a warning; `--live-workspace` explicitly selects it inside Git.
- [ ] Mode affects persistent sandbox identity; private and live modes are never
  silently reused interchangeably.
- [ ] Broken/unsupported Git discovery fails closed without silently selecting a
  live writable mount.
- [ ] Dry-run reports repository root, guest relative cwd, selected mode, and
  applied masks.
- [ ] Seed branch/OID manifest is captured once at sandbox creation and is used
  instead of later host refs.
- [ ] Ref discovery transfers no pack when all guest heads match the seed; no
  landing repo or sandbox refs remain for an unchanged sandbox.
- [ ] Only changed existing heads and deterministic new heads are fetched into
  `refs/remotes/sbx-<session>/*`; unchanged heads never appear. Existing heads
  publish any OID change. A new head publishes only if
  `git rev-list <tip> --not <all-seed-heads>` returns at least one commit;
  alias-only names are suppressed.
- [ ] Existing branch rewinds are imported; branches returning to seed or
  disappearing are pruned only from the sandbox namespace.
- [ ] Landing fetch uses `--no-write-fetch-head`, `--no-tags`,
  `--no-recurse-submodules`, disabled hooks/maintenance, and never changes
  original local refs, working tree, tags, replacement refs, notes, stash, or
  guest remotes.
- [ ] Final sync is attempted after successful and failed foreground commands;
  failed sync preserves the sandbox and last successful landing state.
- [ ] User can inspect landed refs and explicitly promote a selected ref; no
  code is checked out or merged automatically.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 6 — orchestration, stateful sandbox identity/manifest, multi-package KVM/CLI work, and subjective security acceptance | engineer-complex / high | Implement Git detection, private/live mode selection, root/cwd projection, seed manifest capture, and control-plane mask integration. |
| 2 | engineer | 7 — Git transport, host landing state, ref classification, lifecycle/error recovery, and no deterministic runtime stream guarantee | engineer-complex / high | Implement host-controlled upload-pack transport, ref discovery, changed-only refspecs, per-sandbox bare landing repo, final/on-demand sync, validation, and cleanup. |
| 3 | engineer | 4 — public CLI/config/docs and cross-backend compatibility | engineer-complex / high | Add `--live-workspace` parsing/config/identity, dry-run and warnings, non-Git fallback, unsupported-shape diagnostics, and user documentation. |
| 4 | qa | 5 — integration lifecycle, security boundary, and runtime stream tests | engineer-complex / high | Add contract/unit/integration coverage for unchanged/changed/rewound/deleted branches, landing isolation, exit/final-sync failures, and stream/fallback behavior; run full gates. |

Complexity routing follows the wish skill rubric; group dependencies below are
the source of truth for execution order.

## Execution Groups

### Group 1: Git-aware workspace policy and seed baseline

**Goal:** Select private versus live KVM workspace mode safely and record the
immutable Git baseline needed for changed-only return.

**Deliverables:**

1. Read-only Git worktree discovery, repository-root/relative-cwd resolution,
   supported-shape checks, and fail-closed diagnostics.
2. Private-copy projection, `--live-workspace` mode identity, non-Git warning,
   control-plane mask application, and creation-time branch/OID manifest.

**Acceptance Criteria:**

- [ ] Unit/contract tests prove mode selection, nested root/cwd reporting,
  private/live identity separation, manifest capture, and fail-closed behavior.

**Validation:**

```bash
pytest -q tests/test_cli.py tests/test_cli_contract.py tests/unit/test_microsandbox_backend.py
```

**depends-on:** none

---

### Group 2: Changed-only host landing synchronization

**Goal:** Expose changed guest branches as untrusted remote-tracking refs in an
isolated host landing repository without touching the original checkout.

**Deliverables:**

1. Host-owned byte-clean upload-pack stream wrapper plus bundle fallback.
2. Seed-vs-advertised ref classification, deterministic new-head reachability
   checks, candidate fetches, bare landing repo, atomic/pruned namespace
   updates, object/resource validation, and recovery.

**Acceptance Criteria:**

- [ ] Tests prove unchanged preflight avoids pack/landing creation, changed
  heads land under `refs/remotes/sbx-<session>/*`, alias-only new heads are
  suppressed, new heads with commits outside seed history import, rewinds
  import, reset/deletion prunes only sandbox refs, `FETCH_HEAD` is untouched,
  and failed sync retains last good state.

**Validation:**

```bash
pytest -q tests/unit/test_microsandbox_backend.py tests/test_cli_contract.py tests/contract
```

**depends-on:** Group 1

---

### Group 3: CLI compatibility, diagnostics, and documentation

**Goal:** Make automatic policy selection understandable and controllable while
preserving non-Git compatibility behavior.

**Deliverables:**

1. Parse/configure `--live-workspace`, include it in sandbox identity, and wire
   dry-run/startup reporting and warnings.
2. Document Git/non-Git behavior, private landing promotion, unsupported Git
   shapes, masks, and explicit security trade-offs.

**Acceptance Criteria:**

- [ ] CLI/config/docs tests show the selected mode, root/cwd, masks, warning,
  and explicit opt-out consistently.

**Validation:**

```bash
pytest -q tests/test_docs.py tests/test_cli.py tests/test_cli_contract.py tests/unit/test_sbx_compat.py
```

**depends-on:** Group 1

---

### Group 4: End-to-end QA and security regression coverage

**Goal:** Verify the complete lifecycle and prevent reintroduction of live
guest-to-host Git/control-plane writes.

**Deliverables:**

1. Integration tests for private copy, guest commits, changed-only landing,
   final sync on success/failure, and explicit promotion boundaries.
2. Regression tests for non-Git live fallback, masks, linked-worktree failure,
   malformed/untrusted pack handling, and no automatic checkout/merge.

**Acceptance Criteria:**

- [ ] Full repository gates pass and each success criterion has test evidence.

**Validation:**

```bash
pytest -q
```

**depends-on:** Group 2, Group 3

## QA Criteria

- [ ] Git worktree launches default to private mode and changed-only landing;
  non-Git launches preserve live compatibility with an explicit warning.
- [ ] Host original repositories cannot be modified by guest workspace writes or
  automatic synchronization.
- [ ] Existing CLI, bubblewrap, templates, and non-Git workflows remain green.

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Git object parsing remains an untrusted host boundary. | High | Current Git, fsck, quotas, disabled hooks/maintenance, bare no-worktree landing, and no auto-checkout. |
| Dirty/ignored files may expose secrets in private mode. | High | Explicit docs/dry-run boundary; clean-seed mode deferred. |
| Linked worktrees need separate materialization. | High | Fail closed and test the diagnostic; do not follow external `.git` pointers. |
| Microsandbox stream/concurrency differs by runtime version. | Medium | Byte-clean/concurrent-exec contract tests and bundle fallback. |
| Main moves while sandbox runs. | Medium | Immutable seed manifest defines comparison baseline. |

## Review Results

### Plan review — 2026-07-18T10:25:17Z

- **Verdict:** SHIP
- **Reviewer:** `/root/wish_plan_review_git_return`
- **Evidence:** `design-review-evidence.mjs verify DESIGN.md` exit 0; bounded
  design digest `db7155f3d8bdf74b95992bd230ab52dcd42ab6f4c9fafe13e3da979d44b8e6c6`;
  `git diff --check` passed; structural test-path checks passed.
- **Gaps:** None at CRITICAL or HIGH severity.

## Files to Create/Modify

```text
src/libresbx/cli.py
src/libresbx/config.py
src/libresbx/models.py
src/libresbx/microsandbox_backend.py
src/libresbx/preparation.py
src/libresbx/sbx_compat.py
README.md
sbx.1
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
tests/test_dry_run.py
tests/test_microsandbox_backend.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_sbx_compat.py
tests/unit/test_preparation.py
tests/unit/test_projections.py
tests/contract/
```
