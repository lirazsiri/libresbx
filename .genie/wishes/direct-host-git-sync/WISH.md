# Wish: Direct sandbox Git synchronization into host remote-tracking refs

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
| **Slug** | `direct-host-git-sync` |
| **Date** | 2026-07-23 |
| **Author** | Codex + user |
| **Appetite** | medium |
| **Branch** | `wish/direct-host-git-sync` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Make the ordinary Git experience the synchronization contract for isolated
Microsandbox workspaces. After a managed sandbox command exits, committed guest
branches appear automatically in the source repository as collision-safe
remote-tracking refs such as `sbx/master` or
`sbx-c/feature/readme`, without changing a host local branch, index, or working
tree.

Keep the committed one-time `fast`/`hardened` seed snapshot contract, but remove
seed hydration from synchronization. Replace the disposable-staging,
durable-landing, and manual-promotion pipeline with one bounded host-controlled
`git fetch` directly from the guest. The source repository's Git object
database and the sandbox-owned remote-tracking refs are the only durable
synchronization result.

## Scope

### IN

- Allocate a stable remote-tracking prefix per sandbox and source repository:
  prefer `sbx`; when occupied, use `sbx-` plus the shortest unique leading
  fragment of `GenerationManifest.identity`, which is the full lowercase
  hexadecimal identity. Start with its first character and expand one
  character at a time until unique.
- Treat configured Git remotes, existing top-level `refs/remotes/*` prefixes,
  every configured fetch refspec destination that can write beneath a
  top-level `refs/remotes/*` prefix, and prefixes already allocated by another
  active LibreSBX sandbox for the same source repository as occupied.
- Persist the allocated prefix in the sandbox generation manifest so subsequent
  syncs, lifecycle commands, and rebased guest branches update the same owned
  namespace.
- Serialize allocation per canonical source repository. Under that source lock,
  scan all collision sources, allocate, revalidate the scan, and atomically
  persist the reservation before releasing the lock. Revalidate the persisted
  ownership under the same lock immediately before every sync or migration and
  fail closed if a remote or fetch destination later claims the namespace.
- Fetch guest `refs/heads/*` directly into
  `refs/remotes/<allocated-prefix>/*` in the source repository with an explicit
  owned force wildcard refspec, atomic ref updates and pruning restricted to
  that refspec. The fetch must use `--no-write-fetch-head`, `--no-prune-tags`,
  `--no-write-commit-graph`, `--no-auto-maintenance`, `--no-tags`,
  `--no-recurse-submodules`, `--atomic`, and `--prune`, plus
  `-c core.hooksPath=/dev/null`, object checking, and the existing bounded
  Microsandbox upload-pack proxy.
- Mirror guest branch creation, advancement, rewrite, and deletion only within
  the sandbox-owned prefix. Host local branches, other remote prefixes, tags,
  the index, and the working tree remain unchanged.
- Run automatic synchronization after managed `run`/`exec` and before managed
  `stop`/`rm`; a failed pre-removal sync must prevent managed removal.
- Replace landing-path and promotion-command output with a bounded concise list
  of validated host remote-tracking ref names updated or removed and
  abbreviated hexadecimal OIDs only. Do not read or print untrusted commit
  subjects or other guest-controlled display text.
- Retain the committed `fast`/`hardened` persistent `seed.git` modes as the
  immutable one-time creation snapshot. Initial guest-copy validation continues
  to run directly inside the guest against the captured creation heads and
  object format; it does not read `seed.git`. Synchronization must not open,
  read, copy, or hydrate `seed.git` or its objects.
- Remove creation and runtime dependence on a disposable staging bare
  repository, persistent landing repository, landing session ID, and manual
  promotion command.
- Load existing generation manifests safely. For a still-existing legacy
  sandbox, migrate under the source lock in this order: allocate and atomically
  persist the prefix while retaining legacy metadata; direct-fetch the current
  guest; compare every legacy landing ref to its corresponding destination ref
  by exact OID; and only then activate the migrated manifest and consider
  cleanup. If any legacy ref is absent, deleted, rewritten, or otherwise not
  anchored at the exact same OID, retain the entire landing artifact and report
  its recovery path. Missing, unsafe, unreadable, or failed migration state
  also retains the artifact and prevents activation.
- Add unit, contract, CLI, and real-Microsandbox coverage for the ref namespace,
  direct-fetch safety boundary, lifecycle behavior, and incremental transfer.
- Update README and man-page documentation to describe host refs as the result
  and remove landing/manual-promotion instructions.

### OUT

- No checkout, merge, rebase, cherry-pick, local branch creation, or host
  working-tree/index mutation.
- No synchronization of uncommitted guest files, stashes, tags, notes,
  replacement refs, pseudo-refs, or guest remote configuration.
- No additional object cache, persistent synchronization repository, staging
  repository, landing repository, bundle format, daemon, or background
  synchronization service.
- No commit-signature, author-identity, malware, secret, or source-code policy
  validation; Git structural validation and namespace ownership are the trust
  boundary.
- No rejection of rebased or unrelated committed guest history solely because
  it is not a fast-forward from the creation snapshot.
- No automatic global deletion of historical orphaned landing directories from
  older installations; legacy artifacts without a live sandbox remain
  untouched for manual recovery.
- No configured Git remote entry is created; the feature owns refs beneath
  `refs/remotes/` only.
- No Bubblewrap behavior change. This wish covers managed KVM/Microsandbox
  isolated Git workspaces.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Fetch directly into the source repository with host Git. | Git already validates incoming packs and can update an explicit refspec atomically; an additional bare repository is not required for the agreed threat model. |
| 2 | Use only `refs/remotes/<prefix>/*` as durable sync state. | These refs give the requested ordinary Git UX while leaving local branches, the index, and the working tree untouched. |
| 3 | Prefer `sbx`, then expand `GenerationManifest.identity` from its first lowercase hexadecimal character to allocate `sbx-<shortest-unique-prefix>`. | The source is already validated, is stable for an existing generation, and is recomputed for `--new`; this makes fallback behavior exact without parsing the display name. |
| 4 | Reserve prefix ownership in the generation manifest under a canonical-source-repository lock. | Ref presence alone cannot prove ownership, while serialization makes scan/allocation/revalidation/atomic persistence safe across concurrent creates. Every later sync revalidates the reservation and fails closed on a new remote claim. |
| 5 | Mirror all guest local branches and permit rewrites inside the owned prefix. | A remote-tracking namespace should represent the guest's current committed branch set, including rebases, without imposing an unstated fast-forward policy. |
| 6 | Rely on `fetch.fsckObjects`, the exact side-effect-disabling fetch invocation, the owned refspec, protocol/resource limits, and atomic updates. | The trusted host Git process writes the repository, while these controls bound and validate the untrusted guest protocol input without allowing local config, hooks, tags, maintenance, or unrelated refspecs to widen the write boundary. |
| 7 | Retain the committed one-time `fast`/`hardened` seed snapshot, but remove it from the sync data path. | The seed modes provide an explicit creation-snapshot durability choice. Guest-copy validation probes the guest directly against captured metadata, while direct fetch negotiates against accepted objects already in the source repository. |
| 8 | Preserve legacy artifacts unless every landing ref is anchored at the exact corresponding host ref OID. | A current guest may have rewritten or deleted a branch, so successful direct fetch alone does not prove that every older landing commit remains reachable. Retaining the entire artifact is the simplest data-safe recovery rule. |
| 9 | Accept Git-validated but unreachable objects in the source object database after a rejected or failed publication. | The user accepted this direct-wish tradeoff in exchange for removing staging and landing repositories. Ordinary Git garbage collection can reclaim unreachable objects; a quarantine is deferred unless measured growth invalidates the tradeoff. |

## Simplicity Case

- **Simplest complete design:** One host-controlled `git fetch --atomic` maps
  guest `refs/heads/*` to a persisted, sandbox-owned
  `refs/remotes/<prefix>/*`; Git's existing fetch negotiation, pack checking,
  and ref transaction provide the data path and integrity checks.
- **Added machinery:** A small prefix allocator and one persisted prefix field
  are required because the user explicitly needs readable refs for multiple
  sandboxes without colliding with existing remotes. A source-repository lock
  is the minimum coordination needed because per-sandbox locks cannot serialize
  two concurrent allocations into the same repository. Bounded proxy execution
  is retained because guest protocol bytes remain untrusted.
- **Direct-wish rationale:** The user explicitly chose the ordinary host-ref UX
  and accepted that a direct fetch can leave structurally validated,
  unreachable objects in the source object database. This accepted boundary,
  plus Git's normal garbage collection, is why this wish does not introduce a
  quarantine or another durable object database.
- **Deferred until measured:** A quarantine repository is added only if an
  observed rejected fetch leaves unacceptable unreachable-object growth in the
  source repository. Resumable transfers are added only if measured interrupted
  large-pack retries create material user pain.
- **Complexity removed:** Per-sync seed hydration, staging lifecycle and full
  fsck, landing repositories and session IDs, promotion commands, landing
  recovery/validation, and repeated guest-to-host cumulative delta transfer.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] After committing on guest `master` and exiting `sbx codex`,
  `git -C <source> branch -r` contains `sbx/master`, and
  `git -C <source> log sbx/master` resolves the guest commit without a manual
  command.
- [ ] A guest `feature/readme` branch appears as
  `refs/remotes/<prefix>/feature/readme`; a guest branch deletion removes only
  its corresponding ref beneath that sandbox's owned prefix.
- [ ] When `sbx` is occupied and
  `GenerationManifest.identity` is `c245010e8dc8...`, the sandbox receives
  `sbx-c` unless an occupied prefix requires `sbx-c2`, `sbx-c24`, or a longer
  shortest-unique prefix. A `--new` sandbox allocates from the newly recomputed
  full manifest identity, not from its sandbox display name or prior identity.
- [ ] Two sandboxes for the same source repository receive stable distinct
  prefixes and cannot update or prune each other's refs, including when their
  creates race.
- [ ] A sandbox rebase or force update changes its owned remote-tracking ref,
  while host local branches, `HEAD`, index contents, working-tree status, tags,
  configured remotes, and unrelated remote-tracking refs remain byte-for-byte
  unchanged.
- [ ] Guest protocol failure, object-check failure, byte/time/disk limit
  failure, or an atomic ref-update failure reports synchronization failure and
  leaves all destination refs at their previous OIDs.
- [ ] Hostile local Git configuration, including pruning tags, commit-graph
  writing, maintenance, and an executable `reference-transaction` hook, cannot
  widen the fetch. `FETCH_HEAD`, tags, configured remotes, unrelated refs,
  `HEAD`, index bytes, and working-tree bytes/status remain unchanged.
- [ ] Managed `rm` does not remove the sandbox when its final direct sync fails;
  after a successful sync, removal leaves the published host refs usable.
- [ ] A second sync after one small additional commit transfers only the new
  Git delta negotiated against the source repository, and an unchanged sync
  transfers no pack objects; the regression fixture records proxy byte/object
  evidence rather than relying on wall-clock timing.
- [ ] New sandbox state contains the selected one-time seed snapshot but no
  staging bare repository, landing repository, or landing session directory.
- [ ] A legacy live sandbox can complete a direct sync and expose its commits
  through the allocated host prefix. Its landing is removed only when every
  legacy ref has an exact-OID corresponding host ref; rewritten, deleted,
  multibranch-partial, and failed migrations retain the landing and an
  actionable recovery path.
- [ ] CLI output and documentation mention the updated host refs and contain no
  instruction to inspect or promote a landing. Output contains only bounded,
  validated ref names and abbreviated hexadecimal OIDs, never commit subjects.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — source-scoped ownership and collision rules | `engineer-standard` / high | Define and test serialized, stable readable prefix allocation and manifest compatibility. |

### Wave 2 (sequential, after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — security-sensitive Git transport | `engineer-standard` / high | Replace staging publication with the exact bounded, no-side-effect atomic direct fetch. |

### Wave 3 (sequential, after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 2 — lifecycle and terminal-safe UX | `engineer-standard` / high | Integrate direct sync into lifecycle commands and replace landing/promotion reporting. |

### Wave 4 (sequential, after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 3 — lossless legacy transition | `engineer-standard` / high | Migrate legacy live sandboxes with exact-OID anchoring and data-safe artifact retention. |

### Wave 5 (sequential, after Wave 4)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 5 | engineer | 2 — real-runtime and documentation proof | `engineer-standard` / high | Prove the real UX and incremental negotiation, update help/docs, then run the full suite. |

## Execution Groups

### Group 1: Allocate and persist sandbox-owned host ref prefixes

**Goal:** Give every isolated sandbox a stable, readable, collision-safe
`refs/remotes/` namespace that can be updated and pruned safely.

**Deliverables:**
1. Add a manifest field for the allocated host remote-tracking prefix, with
   schema loading rules for existing manifests that lack it.
2. Implement deterministic allocation that prefers `sbx`. For fallback, read
   the full validated lowercase hexadecimal `GenerationManifest.identity`,
   start with its first character, and expand one character at a time until
   `sbx-<fragment>` is unique. `--new` must use the identity recomputed for the
   new plan and persisted into that new manifest.
3. Add a canonical-source-repository lock. Hold it across scanning remote
   names, configured fetch destination refspecs, existing top-level
   `refs/remotes/*` prefixes, and other manifests; allocation; a final
   revalidation; and atomic manifest persistence.
4. Revalidate persisted ownership under the source lock before sync. A
   configured remote or fetch destination that later claims the allocated
   prefix is an error, not permission to keep updating that namespace.
5. Add focused unit tests for the common case, every collision source,
   configured wildcard and exact fetch destinations, unsafe refspec
   destinations, stable reuse, a later remote claim, legacy manifests,
   `--new`, and two concurrently created sandboxes racing for the same source.

**Acceptance Criteria:**
- [ ] A collision-free repository allocates exactly `sbx`.
- [ ] The allocator expands the full manifest identity from its first
  character and produces the shortest unique fallback; it never parses the
  project-name/display-name component.
- [ ] `--new` receives a prefix based on its recomputed manifest identity.
- [ ] Reloading a sandbox preserves its prefix while ownership still
  revalidates; a later remote or fetch-destination claim fails closed.
- [ ] A manifest cannot claim a prefix already owned by a different sandbox for
  the same source repository.
- [ ] Concurrent creation cannot persist the same prefix twice.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py -k 'prefix or manifest or runtime_labels or concurrent'
```

**depends-on:** none

---

### Group 2: Publish guest heads directly into the owned host namespace

**Goal:** Replace staging and landing publication with one bounded,
host-controlled direct fetch that mirrors committed guest branches atomically.

**Deliverables:**
1. Invoke host Git with a direct guest transport URL, not a configured remote,
   and exactly one owned force wildcard refspec:
   `+refs/heads/*:refs/remotes/<validated-prefix>/*`. The fetch invocation must
   include `-c core.hooksPath=/dev/null`, `-c fetch.fsckObjects=true`,
   `--no-write-fetch-head`, `--no-prune-tags`, `--no-write-commit-graph`,
   `--no-auto-maintenance`, `--no-tags`, `--no-recurse-submodules`, `--atomic`,
   and `--prune`. Explicit command-line settings must override hostile
   repository-local config.
2. Retain the constrained upload-pack proxy and enforce protocol, stderr,
   wall-time, idle-time, CPU, memory, file-size, open-file, and destination disk
   limits around the fetch.
3. Let `--prune` reconcile deleted guest branches only through the owned
   wildcard destination. Do not run any second ref transaction after the
   atomic fetch.
4. Remove the two-advertisement race protocol, seed hydration, staging fsck,
   and staging publication from the active sync path. Add an I/O tripwire test
   proving synchronization never opens, reads, copies, or hydrates
   `seed.git`.
5. Add real-Git contract tests for creation, advancement, rewrite, deletion,
   collision isolation, and atomic failure. Run them with hostile local config
   enabling tag pruning, commit-graph writes, maintenance, and an executable
   `reference-transaction` hook that would leave a marker or fail if invoked.
6. Snapshot before and after each contract case and assert byte-for-byte
   equality for an existing or absent `FETCH_HEAD`, tag refs, configured
   remotes/config, unrelated refs and remote-tracking namespaces, `HEAD`, the
   index file, worktree files, and porcelain status.

**Acceptance Criteria:**
- [ ] One successful sync makes every guest local branch available beneath the
   allocated host prefix without changing any host local branch or worktree
   state.
- [ ] Rewrites and deletions affect only the owned prefix.
- [ ] Any failed fetch leaves every destination ref at its pre-sync OID.
- [ ] No active sync code creates a staging or landing repository.
- [ ] `FETCH_HEAD`, tags, configured remotes, unrelated refs, `HEAD`, index, and
  working tree are unchanged, and the hostile `reference-transaction` hook is
  not executed.
- [ ] Sync performs no `seed.git` I/O.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/contract/test_git_return_transport.py
```

**depends-on:** Group 1

---

### Group 3: Integrate lifecycle synchronization and safe reporting

**Goal:** Make direct fetch automatic at the existing lifecycle boundaries and
report only safe, bounded host-ref results.

**Deliverables:**
1. Run automatic direct sync after managed `run`/`exec` and before managed
   `stop`/`rm`, preserving the existing failure semantics. A failed final sync
   prevents removal and retains the live sandbox.
2. Replace landing paths, inspection commands, and manual-promotion output with
   updated/removed destination refs. Validate every reported ref against the
   owned namespace with `git check-ref-format`, cap output at the existing
   `SyncLimits.ref_count` of 4096 entries and `SyncLimits.ref_name_bytes` of
   1024 UTF-8 bytes per ref, and print only the ref plus fixed 12-character
   lowercase hexadecimal old/new OIDs as applicable.
3. Never read or render commit subjects, author fields, guest stderr, or other
   guest-controlled metadata as a successful-sync description.
4. Preserve `fast`/`hardened` creation and direct guest-copy validation while
   removing landing session state from new-generation lifecycle code.
5. Update CLI and compatibility help behavior and tests so `git-fetch`/`sync`
   describes automatic host remote-tracking refs rather than a separate
   landing or manual promotion step.
6. Add lifecycle tests for run, exec, stop, successful removal, failed-removal
   retention, bounded reporting, hostile subjects/control characters, and
   updated/removed refs.

**Acceptance Criteria:**
- [ ] Managed run/exec/stop synchronize automatically, and failed final sync
  blocks `rm`.
- [ ] Successful output is bounded to 4096 validated destination ref names of
  at most 1024 UTF-8 bytes each and fixed 12-character lowercase hexadecimal
  OIDs.
- [ ] Adversarial commit subjects cannot inject terminal output because
  subjects are never read or printed.
- [ ] New state retains the selected seed snapshot but has no staging, landing,
  or landing-session synchronization state.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/test_cli.py tests/test_cli_contract.py tests/unit/test_sbx_compat.py
```

**depends-on:** Group 2

---

### Group 4: Migrate legacy live sandboxes without losing landing refs

**Goal:** Activate direct synchronization only after every legacy ref is either
anchored exactly in the source repository or preserved in its recovery
artifact.

**Deliverables:**
1. Under the canonical source lock, migrate in this exact order: allocate and
   atomically persist the prefix while retaining the legacy landing metadata;
   direct-fetch the current guest; enumerate every legacy landing ref and OID;
   compare each corresponding `refs/remotes/<prefix>/<branch>` by exact OID;
   decide cleanup; and only then activate the migrated manifest.
2. Delete the legacy landing only when every legacy ref has an exact-OID
   corresponding destination ref. Successful fetch is not sufficient.
3. If the current guest deleted or rewrote a legacy branch, only some branches
   match, any equivalence check fails, or any migration operation fails, retain
   the complete legacy landing and its manifest metadata. Report the validated
   recovery path and leave enough state for a later retry.
4. Treat a missing, unsafe, or unreadable expected landing as a migration
   failure and do not activate the new lifecycle contract.
5. Add tests for exact equivalence cleanup, rewritten branch, deleted branch,
   multiple branches with a partial mismatch, fetch failure, comparison
   failure, cleanup failure, retained recovery guidance, and retry.

**Acceptance Criteria:**
- [ ] No legacy landing ref loses its only exact-OID anchor during migration.
- [ ] Every mismatch or failure retains the whole artifact and a usable
  recovery path.
- [ ] Direct-sync activation and legacy cleanup occur only after the ordered
  safety checks succeed.
- [ ] A fully equivalent multibranch landing is cleaned up only after every ref
  comparison succeeds.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py tests/test_cli_contract.py -k 'legacy or migration or recovery'
```

**depends-on:** Group 3

---

### Group 5: Prove real-runtime, incremental, documentation, and full-suite behavior

**Goal:** Produce non-skipped real Microsandbox evidence, prove Git negotiation
without production telemetry, and align all user-facing documentation.

**Deliverables:**
1. Extend the real-Microsandbox test to commit in a guest, exit, observe the
   automatically created host ref, inspect/diff it, force-update it, delete a
   guest branch, and verify failed-removal retention.
2. Add a test-only upload-pack observer that records guest-to-host packfile
   bytes and decodes a retained copy in an isolated test object database. For a
   large first commit, a small second commit, and an unchanged third sync,
   assert that the first pack contains first-delta-only OIDs, the second pack
   contains second-delta OIDs but none of the first-only OIDs, and the third
   produces zero packfile bytes and zero pack objects. Do not add production
   counters or telemetry.
3. Update README, `sbx.1`, CLI/compatibility help, docs assertions, dry-run
   expectations, and architecture assertions to describe direct host refs,
   collision handling, automatic lifecycle behavior, and retained seed modes,
   with no landing/manual-promotion instructions.
4. Run the real proof with explicit absolute `LIBRESBX_TEST_MSB` and
   `LIBRESBX_TEST_MSB_HOME` paths and a pinned
   `LIBRESBX_TEST_MSB_IMAGE=docker/sandbox-templates:codex`. Release evidence is
   valid only when the direct-sync and incremental tests pass without skips.
5. Run `tests/test_docs.py` explicitly, then the exact complete repository
   suite with an absolute `PYTHONPATH`.

**Acceptance Criteria:**
- [ ] The non-skipped real `helloworld` flow ends with `git branch -r` and
  `git log <prefix>/<branch>` succeeding without a follow-up promotion command.
- [ ] Captured pack object membership proves the first delta is not resent;
  unchanged sync emits no packfile.
- [ ] Fresh state has the selected one-time seed snapshot but no additional
  persistent synchronization object database.
- [ ] README, man page, and all help surfaces contain no landing/manual
  promotion guidance.
- [ ] Docs and the complete repository suite pass with absolute `PYTHONPATH`.

**Validation:**
```bash
env \
  LIBRESBX_TEST_MSB=/home/z/.local/bin/msb \
  LIBRESBX_TEST_MSB_HOME=/home/z/.microsandbox \
  LIBRESBX_TEST_MSB_IMAGE=docker/sandbox-templates:codex \
  PYTHONPATH="$(pwd -P)/src" \
  python3 -m pytest -q tests/test_real_microsandbox_git_return.py -rs

PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q tests/test_docs.py
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q tests
```

**depends-on:** Group 4

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] From a clean `helloworld` repository, commit on guest `master`, exit, and
  observe the commit at `sbx/master` with `git branch -r` and `git log`.
- [ ] Create two sandboxes plus an existing `sbx` remote and verify readable,
  shortest-unique, stable prefixes with no cross-prefix updates or pruning;
  repeat with concurrent creation and configured fetch destinations.
- [ ] Rebase and delete guest branches, then verify the sandbox prefix mirrors
  the guest while host local branches, tags, configured remotes, index, and
  working tree remain unchanged.
- [ ] Enable hostile fetch/maintenance/tag config and an executable
  `reference-transaction` hook; force transport/object/ref failure and verify
  the hook does not run, all destination refs roll back atomically, and managed
  removal is refused. Confirm `FETCH_HEAD`, tags, remotes, unrelated refs,
  `HEAD`, index, and worktree remain unchanged.
- [ ] Decode the test-only observed packs for the
  large-first/small-second/unchanged-third fixture and confirm first-only OIDs
  are absent from the second pack and no third pack exists. Confirm sync never
  reads the persistent seed and creates no staging or landing object database.
- [ ] Upgrade existing live legacy sandboxes with equivalent, rewritten,
  deleted, and partially equivalent multibranch landings. Verify exact-OID
  anchoring before cleanup and artifact/recovery-path retention otherwise.
- [ ] Verify successful output is bounded to validated ref names and abbreviated
  hexadecimal OIDs and never contains an adversarial commit subject.
- [ ] Run the explicit real-Microsandbox command without skips, `tests/test_docs.py`,
  and the complete repository suite from an absolute `PYTHONPATH`.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Direct fetch may leave unreachable but Git-validated objects if fetch or its atomic ref transaction fails after object receipt. | Medium | This is an explicitly accepted direct-wish tradeoff. Perform ownership checks before fetch, document that ordinary Git GC reclaims unreachable objects, and add a quarantine only if measured growth proves unacceptable. |
| Wildcard fetch/prune semantics could affect refs outside the owned namespace if constructed incorrectly. | High | Construct destination refspecs exclusively from the persisted prefix and assert unrelated refs are unchanged in real-Git contract tests. |
| Concurrent sandboxes could reserve the same prefix. | High | Use the canonical-source lock around scan, allocation, revalidation, and atomic manifest persistence; test concurrent creates. |
| Local Git config or hooks could widen direct-fetch side effects. | High | Override the exact fetch controls on the command line, disable hooks, and run hostile-config/reference-transaction contract tests with complete host-state snapshots. |
| The retained seed modes could accidentally remain coupled to the sync transport and reintroduce full-seed I/O. | Medium | Keep guest-copy validation direct and contract-test with an I/O tripwire that sync never opens, reads, copies, or hydrates `seed.git`. |
| Legacy landing cleanup could remove the only reference to a commit. | High | Compare every corresponding published ref by exact OID and delete only after full equivalence; rewritten, deleted, partial, and failure cases retain the complete artifact and recovery path. |

---

## Review Results

### Plan review — 2026-07-23T08:21:27Z

- **Context:** Plan review before execution
- **Target:** `.genie/wishes/direct-host-git-sync/WISH.md`
- **Reviewed SHA-256:** `c90c0594f5b7223bfc40f03aac0deea42b815c6fee26f9690ba37d7572c9f967`
- **Baseline:** `55d28162f0717945044b1eaeb62639dbefaace6a`
- **Verdict:** **FIX-FIRST**
- **Validation evidence:** Dedicated external worktree and exact baseline
  verified; Markdown structure, fences, placeholders, and whitespace passed;
  local Git 2.43 documentation confirmed fetch/prune/hook semantics.
- **HIGH gaps:** Specify and test the complete no-side-effect direct-fetch
  command; serialize prefix allocation per source repository; make commit
  reporting terminal-safe; preserve mismatched legacy landing refs; require
  non-skipped real-runtime/full-suite evidence; include all affected help/docs
  files and tests.
- **MEDIUM gaps:** Split transport, lifecycle, migration, and final QA into
  bite-sized groups; define the exact fallback identity source including
  `--new`.
- **Corrective route:** Revise the wish through `fix`, then repeat plan review.

---

## Files to Create/Modify

```text
src/libresbx/git_return.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
tests/unit/test_git_return.py
tests/unit/test_sbx_compat.py
tests/contract/test_git_return_transport.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_real_microsandbox_git_return.py
tests/test_dry_run.py
tests/test_architecture.py
tests/test_docs.py
README.md
sbx.1
```
