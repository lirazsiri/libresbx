# Wish: Git-aware private KVM workspaces with host-mediated Git return

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `kvm-host-mediated-git-return` |
| **Date** | 2026-07-18 |
| **Author** | Codex + user |
| **Appetite** | large |
| **Branch** | `wish/kvm-host-mediated-git-return` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/kvm-host-mediated-git-return/DESIGN.md) |

## Summary

Make KVM/Microsandbox launches from conventional Git worktrees private snapshots
by default. The guest must not retain a live write path into the host checkout.
Return the guest's current changed branch set through a host-controlled Git
transport into an isolated bare landing repository, and require an explicit host
action before any result enters the original repository.

Definitively non-Git directories retain today's live writable behavior with a
warning. `--live-workspace` is the explicit Git escape hatch. Both live cases
receive a fixed, best-effort control-plane denylist, but remain documented as
unsafe because arbitrary project files can still be host-invoked.

## Scope

### IN

- Detect a supported conventional Git worktree before KVM projection and record
  its repository root, launch-relative cwd, object format, seed heads, and HEAD
  seed root when present.
- Default supported Git worktrees to a persistent private Microsandbox snapshot;
  make snapshot staleness and refresh-by-remove/relaunch explicit.
- Preserve live writable behavior for definitively non-Git paths and explicit
  `--live-workspace`, with warnings and typed control-plane masks.
- Store sandbox generation state in a private host directory, including an
  immutable seed graph, atomic manifest, and optional bare landing repository.
- Add `sbx sync SELECTOR`; automatically sync after managed `run` and `exec`,
  before managed `stop`, and before managed `rm`.
- Discover guest heads without a pack when possible; fetch provisional candidates
  through `git-remote-ext` and a bounded byte-clean Microsandbox stream into a
  disposable staging repository.
- Classify new heads on the host against the retained seed graph, validate fetched
  objects, and atomically push the complete desired changed set into a per-sandbox
  landing namespace `refs/remotes/sbx-<session>/*`.
- Print the landing path and exact ordinary-Git inspection/promotion guidance.

### OUT

- No automatic checkout, merge, cherry-pick, original-repository fetch, local
  branch update, or working-tree mutation.
- No guest-writable host Git directory, state directory, bare repository, object
  store, alternates file, refs directory, or shared `.git` subtree.
- No cross-sandbox object pool, guest network service, receive-pack endpoint,
  custom Git protocol, bundle fallback, daemon, or background polling.
- No tags, notes, replacement refs, stashes, guest remotes, pseudo-refs, dangling
  commits, or uncommitted guest state in the return channel.
- No bidirectional refresh/merge from a moving host checkout into an existing
  private sandbox. Sync, remove, and relaunch creates a fresh snapshot.
- No private mode for linked worktrees, shallow repositories, submodules,
  external common dirs, external object dirs/alternates, or bare launch roots in
  v1. Recognizable non-bare worktrees may use the explicit live escape hatch.
- No Bubblewrap workspace-policy change. This wish covers KVM/Microsandbox.
- No persistent config directive for live mode in v1; `--live-workspace` is an
  invocation flag and cannot be saved.

## Git Contracts Verified Against Official Documentation

- `git ls-remote --heads --refs` returns advertised branch names and OIDs; it
  does not transfer or expose the commit graph. Therefore a previously unseen
  branch cannot be classified as seed-only from the advertisement alone.
- Fetch refspecs control exactly which destination refs are updated. Fetch pruning
  is also refspec-driven, so a changed-only fetch cannot reconcile deleted or
  returned-to-seed refs by itself.
- `git fetch --atomic` protects only refs updated by that fetch. Fetch object
  checking is not quarantined and may leave rejected objects behind.
- `git receive-pack` uses a quarantine environment, and `git push --atomic`
  provides all-or-none remote ref updates. V1 therefore fetches into disposable
  staging and performs a second local atomic push into the persistent landing.
- A bare repository has no working tree, but it can still contain config, hooks,
  templates, and alternates. All host Git repos use an empty template, a disabled
  hooks path, sanitized config/environment, and ownership checks.
- SHA-1 and SHA-256 repositories are not interoperable; seed, staging, and landing
  repositories must use the discovered source object format.
- Git's `ext` transport is disabled by default as dangerous. LibreSBX enables it
  only with per-command `-c protocol.ext.allow=always` for its generated helper.

Primary references:

- https://git-scm.com/docs/git-fetch/2.43.0
- https://git-scm.com/docs/git-ls-remote/2.43.0
- https://git-scm.com/docs/git-remote-ext/2.43.0
- https://git-scm.com/docs/git-upload-pack/2.43.0
- https://git-scm.com/docs/git-push/2.43.0
- https://git-scm.com/docs/git-receive-pack/2.43.0
- https://git-scm.com/docs/git-init/2.43.0
- https://git-scm.com/docs/git-config/2.43.0
- https://git-scm.com/docs/git-check-ref-format/2.43.0
- https://git-scm.com/docs/gitrepository-layout/2.43.0

## Supported Repository Contract

Private mode supports a complete, non-bare, non-shallow worktree whose real
repository root contains a real `.git` directory and all of its Git metadata and
objects. The following must be true before creation and again immediately before
the private copy:

1. `--show-toplevel`, `--git-dir`, `--git-common-dir`, and the object directory
   resolve inside the copied repository root without symlink escape.
2. `.git` is a directory, not a linked-worktree/submodule `gitdir:` file.
3. `objects/info/alternates` and `objects/info/http-alternates` are absent/empty;
   the repository is neither shallow nor partial/promisor; local config contains
   no `extensions.partialClone`, promisor remote, or partial-clone filter; and the
   index contains no gitlink entries. A complete-object integrity check must not
   accept promised missing objects.
4. The object format is `sha1` or `sha256`, and a strict seed integrity check
   succeeds before the workload is allowed to run.
5. The configured guest image supplies a compatible `git` and
   `/usr/bin/git-upload-pack`; this is probed after creation and before templates
   or the workload. Failure removes an unused new sandbox and reports the explicit
   `--live-workspace` compatibility option.
6. Microsandbox's copy operation preserves ordinary symlinks rather than
   dereferencing them. A runtime contract test must prove that an in-root symlink
   to an outside host path remains a guest symlink and cannot disclose that host
   target through copy materialization.
7. A resolved HEAD commit is always retained as an internal immutable seed root,
   even when HEAD is detached. For an unborn repository the seed-root set may be
   empty. Detached HEAD is therefore supported without misclassifying an
   unchanged alias branch as guest output.

Unsupported private eligibility fails closed by default. With
`--live-workspace`, worktree recognition intentionally stops after a trustworthy
non-bare root and containment check, so recognizable linked, shallow,
partial/promisor, gitlink, alternate, and external-metadata worktrees may use the
unsafe live fallback without satisfying private-copy checks. Genuinely broken or
ambiguous Git discovery still fails closed. A path proven to be outside any Git
worktree retains non-Git compatibility mode.

## Host State and Trust Boundary

Active state and retained results live at:

```text
${XDG_STATE_HOME:-$HOME/.local/state}/libresbx/
  sandboxes/<identity>/<generation>/
    manifest.json
    seed.git/
    locks/
    tmp/                         # disposable per-sync staging
  landings/<session-id>/
    manifest.json
    landing.git/                 # absent while the result set is empty
```

- The LibreSBX state root, active generation directory, and landing session
  directory are created with mode `0700`; regular state files use `0600`. A new
  random generation/session token is stored in the active manifest and a managed
  Microsandbox label.
- The manifest is written with fsync + atomic rename and records schema version,
  sandbox name/identity/generation, source root, guest root, relative cwd, object
  format, seed heads/roots, creation time, and current landing namespace/path.
- Creation/reuse/sync/removal validates each path component with `lstat`, rejects
  symlinks and unexpected uid or group/other write bits, and requires matching
  managed identity/generation labels. Cleanup is confined to the validated
  generation directory and guarded by its ownership marker.
- Active state and retained landings must not overlap the source repository or any
  read-write user/template projection. Planning rejects such overlap before
  sandbox creation.
- `seed.git` is a private, independent host snapshot created from the same stable
  pre-copy Git state without alternates and retained for deterministic host-side
  reachability. It is never projected into the guest. Seed branch refs and the
  internal HEAD seed-root ref are immutable.
- `landing.git` is the current changed set while a session is active. Managed
  `rm` freezes and retains a non-empty landing session, removes only active
  seed/tmp/lock state, and prints the still-valid landing path. If the result set
  is empty, no landing session remains. A later generation receives a new session
  ID and never overwrites an older retained landing.
- If the sandbox was removed outside LibreSBX, stale active state is never silently
  reused. Guarded recovery preserves any last-good non-empty landing under its old
  session ID, then a fresh generation creates independent active state. Corrupt or
  mismatched state fails closed.

## Live-mode Control-plane Masks

The v1 denylist is relative to the selected workspace root (repository root for
Git live mode, launch root for non-Git mode):

| Type | Relative paths |
|------|----------------|
| file | `.mcp.json`, `.git/config`, `.git/config.worktree` |
| directory | `.git/hooks`, `.codex`, `.claude`, `.cursor`, `.warp`, `.vscode` |

For each denylist entry, LibreSBX uses a typed read-only overlay only when the
host target already exists with the expected regular-file or real-directory
type. An absent target is skipped without creating a placeholder and is not
protected; guest code may create it through the live mount. A destination or
ancestor symlink and a wrong-typed existing target are rejected. The runtime
must realize every active mask as exactly one matching read-only bind or the
launch fails rather than claiming protection.

The live warning explicitly lists every skipped absent entry. Dry-run prints
active masks by type, prints each absent entry as `mask-skipped absent`, and
reports unsafe existing targets as launch-blocked. Documentation must call this
defense in depth: skipped and unlisted project files such as shell startup,
build, tool-version, and task configuration can still be created or changed and
executed by the host, so live mode is not a secure boundary.

## Synchronization Contract

1. Acquire the per-generation host lock and inspect the sandbox. Sync accepts only
   a LibreSBX-managed sandbox whose name, identity, generation, and repository path
   match the host manifest.
2. If stopped, start temporarily and restore the prior stopped state after sync.
3. Run `git ls-remote --heads --refs` through the generated external transport.
   Parse incrementally and require full object-format OIDs, `refs/heads/` prefix,
   `git check-ref-format` validity, and configured count/name/output limits.
4. If every advertised head exactly matches the seed and no landing changed refs
   need deletion, transfer no pack and keep no landing repository. For existing
   landed OIDs that still match the advertisement, reuse the validated landing
   result without a new pack.
5. Create a fresh staging bare repo with the source object format, empty template,
   sanitized Git environment, disabled hooks/maintenance, and no alternates.
   First fetch every immutable `seed.git` branch/internal root locally into
   `refs/libresbx/seed/*`; this gives one standard Git object view for host-side
   reachability without borrowing an alternate object store. Then fetch only
   provisional guest candidates into `refs/libresbx/staging/*` with
   `--atomic --no-write-fetch-head --no-tags --no-recurse-submodules
   --no-auto-maintenance`, `fetch.fsckObjects=true`, and explicit refspecs.
6. Fetch output is untrusted. Re-advertise after fetch and require the fetched tips
   and relevant head set to be stable; retry the entire disposable staging attempt
   at most once, then fail without changing the landing.
7. Run host-side reachability against the staged seed roots. Existing seed branch names are
   changed on any OID difference, including rewinds. A new branch is published
   only if `git rev-list <tip> --not <all-seed-roots>` returns a commit; alias-only
   names are suppressed. All desired tips must be commit objects with complete,
   strict-fsck-valid closure.
8. Reconcile the complete desired sandbox namespace into the session's
   `landing.git` by a local
   `git push --atomic` delta from staging with explicit force-update and deletion
   refspecs. Desired refs already present at the same validated landing OID are
   omitted from the delta; every new/updated desired ref is present in staging.
   The landing uses `receive.fsckObjects=true`, receive-pack quarantine, empty
   hooks, no maintenance, and compare-and-swap expectations under the host lock.
   No guest fetch writes directly into the last-good landing.
9. If the desired changed set is empty, guarded cleanup removes that session's
   landing directory.
   Any discovery, fetch, validation, limit, or publication failure deletes only
   disposable staging, preserves the sandbox and last-good landing ref namespace,
   prevents fsck-rejected objects from migrating through receive quarantine, and
   reports a retryable diagnostic.

The generated remote-ext command invokes one LibreSBX byte proxy with fixed argv;
it never uses a shell. Sandbox name and paths come only from the validated host
manifest, are passed after `--`, and are remote-ext percent/space escaped. The
proxy launches the absolute `msb` executable with `exec --quiet --stream` and the
absolute guest upload-pack path, separates stderr, applies wall/idle/byte/resource
limits, and reaps both sides on cancellation.

V1 has centralized conservative limits with test injection seams: advertisement
bytes, ref count/name length, protocol bytes, stderr bytes, staging file/process
resources, wall time, and idle time. It forces packed fetch storage, checks staging
and landing disk usage before publication, and reports the exceeded bound. Public
limit tuning is deferred; this wish does not add another config surface.

## Lifecycle and User Experience

- `sbx sync SELECTOR` is the explicit on-demand command. It prints whether refs
  changed, the stable landing path when present, and exact inspect/promote commands.
- Managed `run` and `exec` attempt sync after both successful and failed workloads.
  If the workload failed, its exit status wins and a sync failure is an additional
  diagnostic. If the workload succeeded but sync failed, the command returns an
  infrastructure failure and preserves the sandbox.
- Managed `stop` syncs before stopping. Managed `rm` starts a stopped private
  sandbox if needed, syncs, then stops and removes it. A sync failure aborts stop/rm
  so committed work is not destroyed. A successful rm freezes and retains a
  non-empty landing under its unique session ID while deleting active seed/tmp
  state; relaunch uses a new session and cannot overwrite it. Native `msb stop/rm`
  bypasses this safety and is documented as an expert escape hatch.
- A reconnected private sandbox remains the creation snapshot even if the host
  repository moved. Notices explain: `sbx sync`, then managed remove and relaunch
  to refresh. No automatic host-to-guest update occurs.
- Landing refs live only in the landing repository; they do not magically appear
  in the original repo's `git branch -r`. Example inspection:

  ```bash
  git --git-dir=<landing.git> branch -r
  git --git-dir=<landing.git> log sbx-<session>/<branch>
  ```

  Example explicit promotion from the original repository:

  ```bash
  git fetch <landing.git> \
    refs/remotes/sbx-<session>/<branch>:refs/remotes/sbx-<session>/<branch>
  ```

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Git worktrees default private; non-Git paths retain warned live compatibility. | Git supplies a commit/ref return boundary; arbitrary directories do not. |
| 2 | `--live-workspace` is invocation-only and affects sandbox identity. | The unsafe escape hatch is explicit without adding config precedence in v1. |
| 3 | A retained private seed graph accompanies the OID manifest. | `ls-remote` cannot answer reachability and old seed objects may disappear from the moving source. |
| 4 | Fetch into disposable staging, then local atomic push into landing. | Fetch lacks quarantine; receive-pack supplies quarantine and atomic publication. |
| 5 | The result is the current changed branch set, not an archive. | It matches the requested low-noise remote namespace without a recovery subsystem. |
| 6 | Streaming upload-pack only; no bundle fallback. | Supported Microsandbox `--stream` is byte-faithful, so a second artifact path is unjustified. |
| 7 | Final/on-demand/lifecycle sync; no polling daemon. | Covers loss boundaries and explicit demand without background coordination. |
| 8 | No automatic original-repo promotion. | Untrusted objects remain isolated until an explicit host decision. |
| 9 | Live worktree recognition precedes private eligibility; only existing exact-typed denylist paths are masked. | Keeps the explicit compatibility escape hatch usable without creating host placeholders or claiming absent paths are protected. |

## Success Criteria

- [ ] Supported Git launches default to a persistent private snapshot; guest writes
  cannot alter the original worktree or Git metadata.
- [ ] Definitively non-Git launches retain warned live behavior;
  `--live-workspace` explicitly selects it for Git and changes sandbox identity.
- [ ] Unsupported private Git shapes fail closed by default but a recognizable
  non-bare worktree can explicitly select live mode without private eligibility;
  broken/ambiguous discovery, copy-symlink contract failure, missing guest Git,
  and state mismatch still fail closed before workload execution.
- [ ] Host state uses validated private ownership/modes, atomic manifests,
  generation labels, non-overlap checks, and guarded cleanup; non-empty landings
  survive managed rm and later relaunch under unique session IDs.
- [ ] Seed graph, branch/OID manifest, and detached/resolved HEAD root are captured
  once from a stable creation state and remain independent of later host movement;
  partial/promisor/incomplete repositories fail closed.
- [ ] Dry-run reports source root, guest cwd, mode, snapshot behavior, state path,
  every active typed mask, and every skipped absent denylist path. Active masks
  block guest writes without host mutation; skipped paths are explicitly
  unprotected and no absent host entry is created during setup.
- [ ] Exact seed-equivalent advertisements transfer no pack and retain no landing;
  unchanged already-landed results avoid redundant transfer.
- [ ] Only current changed existing heads and new heads with commits outside seed
  history appear under `refs/remotes/sbx-<session>/*`; aliases are suppressed.
- [ ] Rewinds import; deletions and returns-to-seed remove only sandbox landing refs.
- [ ] Discovery/fetch races cannot publish a mixed snapshot; bounded retry failure
  preserves the last-good landing ref namespace.
- [ ] Fetch uses disposable staging, explicit heads-only refspecs, no tags,
  `FETCH_HEAD`, submodules, hooks, maintenance, inherited Git config, or alternates.
- [ ] Strict object/closure checks and transfer/resource limits reject malformed or
  excessive input; rejected objects remain disposable and last-good landing refs
  remain unchanged.
- [ ] Atomic local push publishes all additions/updates/deletions or none, using
  receive-pack quarantine and matching object format.
- [ ] `sbx sync`, post-run/post-exec, pre-stop, and pre-rm semantics work; failed
  pre-rm sync refuses removal, successful rm retains inspectable/promotable
  results, later relaunch preserves them, and dual-failure exit precedence is
  deterministic.
- [ ] CLI output gives the actual landing path and exact inspection/promotion
  commands; no result appears in the original repository before explicit fetch.
- [ ] Reconnect messaging documents stale snapshot semantics and refresh workflow.

## Execution Groups

### Group 1: Git workspace policy, state, and masks

**Goal:** Establish the private/live decision and all creation-time trust state.

**Deliverables:**

1. Add a deep `src/libresbx/git_return.py` capability for repository discovery,
   supported-shape validation, state paths/manifest/generation, seed snapshot, and
   typed mask policy. Keep `microsandbox_backend.py` a thin runtime adapter.
2. Wire private root copy/relative cwd, live identity, pre/post-copy validation,
   guest Git probe, mask rendering/application, stale-generation handling, and
   private snapshot notices.
3. Update the architecture dependency contract for the new module.

**Validation:**

```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/unit/test_git_return.py \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_preparation.py \
  tests/unit/test_projections.py \
  tests/test_cli.py tests/test_cli_contract.py tests/test_architecture.py
```

**external prerequisite:** The separately reviewed
`fix/restore-execution-profile-baseline` work and the two remaining baseline
convention/inventory repairs must be fast-forwarded into `main`; the full suite
must be green; then this wish branch must be rebased before Group 1 checkout.

**depends-on:** green rebased `main` after external baseline restoration

---

### Group 2: Bounded staged Git transport and landing publication

**Goal:** Import an untrusted guest's current changed branch set without exposing
the original repo or contaminating the last-good landing.

**Deliverables:**

1. Implement fixed-argv remote-ext byte proxy, bounded ref discovery, local seed
   hydration, provisional heads-only staging fetch, stable-snapshot retry, and
   host-side classification.
2. Implement strict validation and atomic local push into the landing repository,
   including force updates/deletions, quarantine, cleanup, and last-good recovery.

**Validation:**

```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/unit/test_git_return.py \
  tests/contract/test_git_return_transport.py \
  tests/unit/test_microsandbox_backend.py
```

**depends-on:** Group 1

---

### Group 3: Lifecycle CLI, diagnostics, and documentation

**Goal:** Make sync loss-safe, explicit, and understandable through normal CLI
lifecycle operations.

**Deliverables:**

1. Add `sbx sync SELECTOR`, post-run/post-exec sync, pre-stop/pre-rm sync, failure
   precedence, landing output, and promotion guidance. Keep `--live-workspace`
   invocation-only and reject `--save` combination.
2. Document supported shapes, masks and their limitations, snapshot refresh,
   state/landing paths, native-msb bypass, sync limits, and ordinary Git workflow.

**Validation:**

```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_cli.py tests/test_cli_contract.py tests/unit/test_sbx_compat.py \
  tests/test_docs.py tests/test_dry_run.py
```

**depends-on:** Group 1, Group 2

---

### Group 4: End-to-end QA and security regression

**Goal:** Prove the full creation, work, return, lifecycle, and isolation boundary.

**Deliverables:**

1. Add runtime/integration coverage for private copies, copy symlinks, typed live
   masks, guest commits, changed-set landing, detached-HEAD aliases/descendants,
   partial/promisor rejection, snapshot races, limits, malformed objects,
   rm-then-inspect/promotion, relaunch preserving the old landing, lifecycle
   failures, and explicit promotion.
2. Run the complete repository gates and map evidence to every success criterion.

**Validation:**

```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q
```

**depends-on:** Group 3

## QA Criteria

- [x] The committed baseline is green before feature work starts; unrelated
  baseline repair is performed and reviewed separately.
- [x] All success criteria have automated or explicit runtime evidence.
- [x] Existing Bubblewrap, templates, selectors, agents, and non-Git behavior stay
  green except for the intentional live-mode warning/masks.
- [x] `git diff --check`, documentation checks, architecture gates, and full pytest
  pass from the topic worktree.

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Host Git parses attacker-controlled protocol/object data. | High | Disposable staging, current Git, fixed transport, limits, strict fsck, receive quarantine, no checkout. |
| Live mode can still persist malicious host-invoked project files outside the denylist. | High | Explicit unsafe warning; fixed masks are defense in depth only. |
| Dirty/ignored files in the private snapshot may expose source-root secrets. | High | Dry-run/document broadened read boundary; clean-seed mode is deferred. |
| Existing Codex/Claude login projections remain guest-writable when API-key secret projection is unavailable. | High | Explicitly document as an existing credential boundary; this wish does not claim to solve it. |
| Persistent snapshots become stale relative to host. | Medium | Clear reconnect notice; sync, managed remove, relaunch refresh workflow. |
| First changed publication can transfer full reachable history into an empty landing. | Medium | Document cost; unchanged preflight avoids common no-change transfer; no shared pool/alternates. |
| Microsandbox stream or active nested typed masks differ by runtime version. | Medium | Version/runtime contract tests; require exact active mounts and fail closed rather than silently claiming protection. |

## Review Results

### Superseded plan review — 2026-07-18T10:25:17Z

- **Verdict:** SHIP (superseded by stronger review)
- **Reviewer:** `/root/wish_plan_review_git_return`

### Strong Git-grounded re-review — 2026-07-18T11:05:26Z

- **Verdict:** FIX-FIRST
- **Reviewers:** `/root/strong_plan_review`, `/root/strong_security_review`,
  `/root/strong_simplicity_review`
- **Primary corrections:** `ls-remote` lacks graph reachability; pruning is
  refspec-driven; fetch has no quarantine; persistent state/lifecycle and actual
  landing UX were unspecified; exact typed masks and repository compatibility
  were unresolved; bundle fallback was unnecessary.
- **Resolution:** This revision defines a retained seed graph, disposable fetch
  staging, receive-pack quarantine plus atomic push, explicit state and lifecycle,
  exact masks, supported shapes, and executable validation commands. It removes
  bundle fallback and persistent live-mode configuration.

### Final corrected plan review — 2026-07-18T11:44:00Z

- **Verdict:** SHIP
- **Reviewer:** `/root/revised_plan_review`
- **Reviewed WISH SHA-256:**
  `0eb74fc54c894d52c8323ca761fc4bb13ccdf9305546b004635c774602f919e3`
- **Design evidence:** verified SHIP digest
  `b399abe97aa7f2f050ed418a9cbcbc41c0309f27a028ca8700d173d9fb5bf921`
- **Git basis:** installed Git 2.43.0 plus official Git 2.43 manuals for
  advertisement/refspec/pruning, remote-ext, fetch non-quarantine, receive-pack
  quarantine, atomic push, repository layout, and object-format behavior.
- **Gaps:** None at CRITICAL or HIGH severity. Execution remains gated on the
  separately reviewed green-baseline prerequisite and rebase.

### Execution prerequisite — satisfied

- Reviewed baseline migration commits through `e0f0e798` were fast-forwarded
  into `main`.
- Reviewed convention repair `f015d5b` was fast-forwarded into `main`.
- This wish branch was rebased onto `main` and
  `PYTHONPATH="$PWD/src" python3 -m pytest -q` passed: 590 passed, 2 skipped.

### Final implementation review — 2026-07-18T16:28:57Z

- **Verdict:** SHIP
- **Reviewer:** `/root/git_return_final_review`
- **Reviewed target:** implementation through `6e6eaf5` plus the final live-mode
  fallback remediation in this worktree.
- **Reviewed WISH SHA-256:**
  `6bcbf15fcc9554f338dea67da7166b2a33094f6506e8ff7722b7f7e11b55abb5`
- **Design evidence:** verified SHIP digest
  `1987cd958082c563aba576e73183088faf0581310f19e932e6ae9d215036941d`
- **Evidence:** focused suite 235 passed; full suite 703 passed, 6 skipped;
  real Microsandbox 0.6.6 proofs 4 passed; `git diff --check` passed.
- **Resolution:** Ordinary non-Git directories and explicit live mode preserve
  their warned live fallback without creating host control-plane paths. Existing
  denylist targets are type-checked and mounted read-only; absent targets are
  enumerated as unprotected; symlink and wrong-type targets fail closed.
- **Gaps:** None at CRITICAL or HIGH severity.

### Delivery verification — 2026-07-18

- The topic branch was rebased onto current `main` (`2d3ae83`) after `main`
  advanced, preserving the Microsandbox ownership/version gate.
- Post-rebase full suite: 711 passed, 6 skipped.
- Post-rebase real Microsandbox 0.6.6 proofs: 4 passed.
- Design evidence and `git diff --check` verified successfully.
- The reviewed implementation was fast-forwarded to local `main` at `3fd27b4`;
  this lifecycle update marks the completed wish shipped.

## Files to Create/Modify

```text
src/libresbx/git_return.py
src/libresbx/cli.py
src/libresbx/models.py
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
README.md
sbx.1
tests/test_architecture.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
tests/test_dry_run.py
tests/contract/test_git_return_transport.py
tests/unit/test_git_return.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_sbx_compat.py
tests/unit/test_preparation.py
tests/unit/test_projections.py
```
