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
  character at a time until unique. If the full-identity candidate is occupied,
  fail closed rather than allocating another namespace form.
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
  ownership under the same lock immediately before every sync, including a
  legacy sandbox's first direct sync, and fail closed if a remote or fetch
  destination later claims the namespace.
- Fetch guest `refs/heads/*` directly into
  `refs/remotes/<allocated-prefix>/*` in the source repository with an explicit
  owned force wildcard refspec, atomic ref updates and pruning restricted to
  that refspec. The fetch must use `--no-write-fetch-head`, `--no-prune-tags`,
  `--no-write-commit-graph`, `--no-auto-maintenance`, `--no-tags`,
  `--no-recurse-submodules`, `--atomic`, and `--prune`, plus
  `-c core.hooksPath=/dev/null`, `-c protocol.ext.allow=always`,
  `-c fetch.fsckObjects=true`, and `-c transfer.fsckObjects=true`, and use the
  existing bounded Microsandbox upload-pack proxy.
- Before constructing or invoking the direct fetch, inspect repository-local
  config with one bounded, fail-closed read. Reject malformed/oversized output;
  every local `url.*.insteadOf` or `url.*.pushInsteadOf` directive; local
  `protocol.allow` or `protocol.<name>.allow` overrides; and local
  `fetch.fsckObjects`, `fetch.fsck.*`, `fetch.fsck.skipList`,
  `transfer.fsckObjects`, or `transfer.fsck.*` directives that could ignore,
  skip, or downgrade object checking. The generated `ext::` URL must reach only
  the LibreSBX upload-pack proxy.
- Mirror guest branch creation, advancement, rewrite, and deletion only within
  the sandbox-owned prefix. Host local branches, other remote prefixes, tags,
  the index, and the working tree remain unchanged.
- Run automatic synchronization after managed `run`/`exec` and before managed
  `stop`/`rm`; a failed pre-removal sync must prevent managed removal.
- Replace landing-path and promotion-command output with a bounded concise list
  of host remote-tracking refs updated or removed. After structural validation,
  encode ref names from their raw bytes into deterministic printable ASCII:
  preserve bytes `0x20` through `0x7e` except encode backslash as `\\`, and
  encode every other byte as uppercase `\xHH`. Thus C1 controls, bidi code
  points, ESC, CR, LF, and invalid UTF-8 never reach the terminal literally.
  Print fixed abbreviated hexadecimal OIDs only; never read commit subjects.
  Suppress raw Git/proxy stdout and stderr and map failures to fixed
  host-generated diagnostic categories.
- Retain the committed `fast`/`hardened` persistent `seed.git` modes as the
  one-time creation snapshot by user request. Initial guest-copy validation
  continues to run directly inside the guest against recorded repository
  metadata (creation heads, HEAD, and object format); it does not validate from
  or read `seed.git`. Synchronization must not open, read, copy, or hydrate
  `seed.git` or its objects.
- Remove creation and runtime dependence on a disposable staging bare
  repository, persistent landing repository, landing session ID, and manual
  promotion command.
- Load existing generation manifests safely. For a still-existing legacy
  sandbox, allocate and persist its ordinary prefix under the source lock, then
  direct-fetch the current guest. A successful direct fetch activates the host
  refs independently of the legacy landing. Never inspect, rewrite, move, or
  delete any legacy landing artifact in this wish; leave it untouched for
  manual recovery whether branches match, rewrite, delete, or fetch fails. Do
  not add a migration phase, cleanup marker, or other persisted migration state.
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
  validation. Object checking is requested, but failed-fetch residue is not
  guaranteed to have passed it.
- No rejection of rebased or unrelated committed guest history solely because
  it is not a fast-forward from the creation snapshot.
- No automatic deletion of any legacy landing artifact, whether its sandbox is
  live or historical and whether its refs match current host refs. All remain
  untouched for manual recovery.
- No configured Git remote entry is created; the feature owns refs beneath
  `refs/remotes/` only.
- No quarantine repository in this wish; adding one requires measured evidence
  and a new user decision.
- No Bubblewrap behavior change. This wish covers managed KVM/Microsandbox
  isolated Git workspaces.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Fetch directly into the source repository with host Git. | Host Git negotiates the pack, requests object checking, and updates the explicit refspec atomically. A failed fetch can still leave malformed or not-yet-checked unreachable objects; the user accepts that residue risk for this direct design. |
| 2 | Use only `refs/remotes/<prefix>/*` as durable sync state. | These refs give the requested ordinary Git UX while leaving local branches, the index, and the working tree untouched. |
| 3 | Prefer `sbx`, then expand `GenerationManifest.identity` from its first lowercase hexadecimal character to allocate `sbx-<shortest-unique-prefix>`; fail if the full-identity candidate is occupied. | The source is already validated, is stable for an existing generation, and is recomputed for `--new`; this makes fallback and exhaustion behavior exact without parsing the display name or inventing another form. |
| 4 | Reserve prefix ownership in the generation manifest under a canonical-source-repository lock. | Ref presence alone cannot prove ownership, while serialization makes scan/allocation/revalidation/atomic persistence safe across concurrent creates. Every later sync revalidates the reservation and fails closed on a new remote claim. |
| 5 | Mirror all guest local branches and permit rewrites inside the owned prefix. | A remote-tracking namespace should represent the guest's current committed branch set, including rebases, without imposing an unstated fast-forward policy. |
| 6 | Run a bounded repository-local config preflight, then use the exact side-effect-disabling fetch invocation, explicit safe `-c` overrides, the owned refspec, protocol/resource limits, and atomic updates. | Rejecting URL rewrites, protocol policy overrides, and fsck ignore/skip/downgrade directives ensures the generated `ext::` URL invokes only the bounded LibreSBX proxy and local config cannot weaken object checking or widen the write boundary. |
| 7 | Retain the committed one-time `fast`/`hardened` seed snapshot, but remove it from the sync data path. | The seed modes remain by user request as a creation-snapshot durability choice. Guest-copy validation probes the guest directly against recorded repository metadata, while direct fetch negotiates against objects already in the source repository without reading the seed. |
| 8 | Never automatically inspect, modify, move, or delete a legacy landing artifact in this wish. | Direct host refs can activate after their own successful fetch without making crash-sensitive claims about older landing equivalence. Leaving every artifact untouched is the simplest data-safe manual-recovery rule and requires no migration state. |
| 9 | Accept malformed or unchecked unreachable object residue in the source object database after a rejected or failed fetch. | The user explicitly accepts that a failed direct fetch may leave malformed objects and that a later fetch may treat pre-existing objects as present without rechecking them. Ordinary Git garbage collection mitigates unreachable residue; quarantine remains out of scope unless measurement and a new user decision reopen it. |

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
  and accepted that a failed direct fetch can leave malformed or unchecked
  unreachable objects in the source object database, and that a later fetch
  might not recheck residue it finds already present. Ordinary Git garbage
  collection can reclaim unreachable residue. This accepted boundary is why
  this wish does not introduce a quarantine or another durable object database.
- **Deferred until measured:** Quarantine remains explicitly OUT; it may be
  reconsidered only if observed residue causes unacceptable growth or
  correctness risk and the user reopens that decision. Resumable transfers are
  added only if measured interrupted large-pack retries create material user
  pain.
- **Complexity removed:** Per-sync seed hydration, staging lifecycle and full
  fsck, new landing repositories and session IDs, promotion commands, legacy
  landing equivalence/cleanup state, and repeated guest-to-host cumulative
  delta transfer.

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
  full manifest identity, not from its sandbox display name or prior identity;
  allocation fails if `sbx-c245010e8dc8...` is also occupied.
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
  writing, maintenance, URL rewrites, protocol policies, fsck skip/ignore
  directives, and an executable `reference-transaction` hook, cannot redirect,
  weaken, or widen the fetch. The fail-closed preflight proves the LibreSBX
  proxy is the only transport. `FETCH_HEAD`, tags, configured remotes,
  unrelated refs, `HEAD`, index bytes, and working-tree bytes/status remain
  unchanged.
- [ ] Managed `rm` does not remove the sandbox when its final direct sync fails;
  after a successful sync, removal leaves the published host refs usable.
- [ ] A second sync after one small additional commit transfers only the new
  Git delta negotiated against the source repository, and an unchanged sync
  transfers no pack objects; the regression fixture records proxy byte/object
  evidence rather than relying on wall-clock timing.
- [ ] New sandbox state contains the selected one-time seed snapshot but no
  staging bare repository, landing repository, or landing session directory.
- [ ] A legacy live sandbox can complete a direct sync and expose its current
  guest heads through the allocated host prefix while its legacy landing
  remains byte-for-byte untouched for manual recovery in matching, rewritten,
  deleted, multibranch, and failed-fetch cases.
- [ ] CLI output and documentation mention the updated host refs and contain no
  promotion instruction. Output contains only bounded, deterministically
  ASCII-escaped ref names and abbreviated hexadecimal OIDs, never commit
  subjects or raw Git/proxy diagnostics. C1 U+009B, bidi U+202E, ESC, CR, and
  LF appear only as ASCII `\xHH` byte escapes.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — source-scoped ownership and collision rules | `engineer-standard` / high | Define and test serialized, stable readable prefix allocation and manifest compatibility. |

### Wave 2 (sequential, after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — security-sensitive Git transport | `engineer-standard` / high | Build and test an unwired direct-fetch engine/API with bounded config preflight and no side effects. |

### Wave 3 (sequential, after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 3 — atomic compatibility cutover and terminal-safe UX | `engineer-standard` / high | Atomically adapt `SyncResult`, all lifecycle callers, CLI/reporting, and activate the direct engine. |

### Wave 4 (sequential, after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 1 — legacy compatibility retention | `engineer-trivial` / low | Load legacy manifests while leaving every legacy landing artifact untouched. |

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
   new plan and persisted into that new manifest. If all candidates through
   `sbx-<full-identity>` are occupied, fail closed.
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
   `--new`, full-identity exhaustion, and two concurrently created sandboxes
   racing for the same source.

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
- [ ] Occupation of `sbx-<full-identity>` produces a deterministic allocation
  failure and no manifest reservation.
- [ ] Concurrent creation cannot persist the same prefix twice.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py -k 'prefix or manifest or runtime_labels or concurrent'
```

**depends-on:** none

---

### Group 2: Build the unwired direct-fetch engine and contract tests

**Goal:** Implement one bounded host-controlled direct-fetch engine that mirrors
committed guest branches atomically, without activating it in lifecycle code.

**Compatibility boundary:** Through the end of this group, the existing
`synchronize_guest_repository`, `SyncResult`, CLI, and lifecycle call sites
remain wired to the current landing behavior and their existing tests continue
to pass. The new internal
`direct_sync_guest_heads(...) -> DirectSyncResult` API is invoked only by its
focused contract tests. `DirectSyncResult` carries the allocated prefix,
updated/removed ref names as raw bytes with validated full OIDs, and the
existing transfer indicator; it prints nothing.

**Deliverables:**
1. Implement the unwired direct engine with a direct guest transport URL, not a
   configured remote, and exactly one owned force wildcard refspec:
   `+refs/heads/*:refs/remotes/<validated-prefix>/*`. The fetch invocation must
   include `-c core.hooksPath=/dev/null`,
   `-c protocol.ext.allow=always`, `-c fetch.fsckObjects=true`,
   `-c transfer.fsckObjects=true`, `--no-write-fetch-head`,
   `--no-prune-tags`, `--no-write-commit-graph`, `--no-auto-maintenance`,
   `--no-tags`, `--no-recurse-submodules`, `--atomic`, and `--prune`.
2. Before URL construction or fetch, run one byte-oriented
   `git config --local --null --name-only --list` preflight capped at 1 MiB,
   4096 entries, and 1024 bytes per key. Reject overflow, malformed NUL framing,
   duplicate ambiguity, and every case-insensitive key matching
   `url.*.insteadof`, `url.*.pushinsteadof`, `protocol.allow`,
   `protocol.*.allow`, `fetch.fsckobjects`, `fetch.fsck.*`,
   `transfer.fsckobjects`, or `transfer.fsck.*`. Reject even safe-looking
   duplicates so repository-local config cannot redirect the generated URL or
   weaken the explicit settings.
3. Retain the constrained upload-pack proxy and enforce protocol, stderr,
   wall-time, idle-time, CPU, memory, file-size, open-file, and destination disk
   limits around the fetch.
4. Let `--prune` reconcile deleted guest branches only through the owned
   wildcard destination. Do not run any second ref transaction after the
   atomic fetch.
5. Keep the direct engine independent of the two-advertisement protocol, seed
   hydration, staging fsck, staging publication, landing leases, and landing
   result fields. Add an I/O tripwire proving the engine never opens, reads,
   copies, or hydrates `seed.git`.
6. Add real-Git contract tests for creation, advancement, rewrite, deletion,
   collision isolation, and atomic failure. Run them with hostile local config
   enabling tag pruning, commit-graph writes, maintenance, URL rewrites to a
   marker helper, protocol allow overrides, fsck skip/ignore/downgrade keys,
   and an executable `reference-transaction` hook that would leave a marker or
   fail if invoked. Assert preflight rejection occurs before fetch and neither
   the configured helper nor proxy runs; in the successful case, record that
   exactly the generated LibreSBX proxy is invoked.
7. Snapshot before and after each contract case and assert byte-for-byte
   equality for an existing or absent `FETCH_HEAD`, tag refs, configured
   remotes/config, unrelated refs and remote-tracking namespaces, `HEAD`, the
   index file, worktree files, and porcelain status.

**Acceptance Criteria:**
- [ ] A direct engine call makes every guest local branch available beneath the
   allocated host prefix without changing any host local branch or worktree
   state, while existing lifecycle behavior remains unchanged.
- [ ] Rewrites and deletions affect only the owned prefix.
- [ ] Any failed fetch leaves every destination ref at its pre-sync OID.
- [ ] Every hostile local URL/protocol/fsck directive fails before fetch; the
  success fixture proves the generated LibreSBX proxy is the only transport.
- [ ] The new engine creates no staging or landing repository and performs no
  `seed.git` I/O.
- [ ] `FETCH_HEAD`, tags, configured remotes, unrelated refs, `HEAD`, index, and
  working tree are unchanged, and the hostile `reference-transaction` hook is
  not executed.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py tests/contract/test_git_return_transport.py \
  -k 'direct or config or fetch or proxy'
```

**depends-on:** Group 1

---

### Group 3: Integrate lifecycle synchronization and safe reporting

**Goal:** Make direct fetch automatic at the existing lifecycle boundaries and
report only safe, bounded host-ref results.

**Deliverables:**
1. In one compatibility cutover, adapt the existing `SyncResult` from landing
   fields to the `DirectSyncResult` prefix and updated/removed-ref fields,
   switch `synchronize_guest_repository` to the new engine, and update every
   lifecycle/CLI caller and test. No committed intermediate state may expose a
   changed `SyncResult` while callers still expect landing fields, or activate
   the engine before reporting and failure semantics are adapted.
2. Run automatic direct sync after managed `run`/`exec` and before managed
   `stop`/`rm`, preserving the existing failure semantics. A failed final sync
   prevents removal and retains the live sandbox.
3. Replace landing paths, inspection commands, and manual-promotion output with
   updated/removed destination refs. Validate raw ref bytes against the owned
   namespace with `git check-ref-format`, cap output at 4096 entries and 1024
   bytes per ref, preserve printable ASCII `0x20..0x7e` except encode backslash
   as `\\`, and encode every other byte as uppercase `\xHH`. Do not normalize
   or emit Unicode: UTF-8 U+009B becomes `\xC2\x9B`, U+202E becomes
   `\xE2\x80\xAE`, and ESC/CR/LF become `\x1B`, `\x0D`, and `\x0A`.
4. Print only fixed 12-character lowercase hexadecimal old/new OIDs. Suppress
   bounded raw Git/proxy stdout and stderr, including in failure paths, and
   emit fixed host-generated categories for config-policy, transport, resource
   limit, object-check, and ref-transaction failures. Never read or render
   commit subjects, author fields, or guest-controlled diagnostics.
5. Preserve `fast`/`hardened` creation and direct guest-copy validation against
   recorded repository metadata while removing landing session state from
   new-generation lifecycle code.
6. Update CLI and compatibility help behavior and tests so `git-fetch`/`sync`
   describes automatic host remote-tracking refs rather than a separate
   landing or manual promotion step.
7. Add lifecycle tests for run, exec, stop, successful removal, failed-removal
   retention, and updated/removed refs. Add byte-level encoder and CLI capture
   tests covering UTF-8 encodings of C1 U+009B and bidi U+202E, literal ESC,
   CR, LF, invalid UTF-8, backslash, oversized/count-limited output, hostile
   commit subjects, and malicious raw Git/proxy diagnostics.

**Acceptance Criteria:**
- [ ] Managed run/exec/stop synchronize automatically, and failed final sync
  blocks `rm`.
- [ ] `SyncResult`, all callers, CLI reporting, and engine activation change
  together and the CLI gates pass.
- [ ] Successful output is printable ASCII bounded to 4096 structurally
  validated destination ref names of at most 1024 raw bytes each and fixed
  12-character lowercase hexadecimal OIDs.
- [ ] Adversarial commit subjects cannot inject terminal output because
  subjects are never read or printed; C1, bidi, ESC, CR, LF, invalid UTF-8, and
  raw diagnostics are escaped or suppressed deterministically.
- [ ] New state retains the selected seed snapshot but has no staging, landing,
  or landing-session synchronization state.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/test_cli.py tests/test_cli_contract.py tests/test_dry_run.py \
  tests/unit/test_sbx_compat.py
```

**depends-on:** Group 2

---

### Group 4: Preserve legacy landing artifacts during compatibility loading

**Goal:** Let legacy live sandboxes use current direct host refs without making
any automatic recovery or cleanup claim about their historical landing.

**Deliverables:**
1. Continue loading legacy manifest fields needed to find a live sandbox, and
   allocate/persist the ordinary host prefix under the source lock. Add no
   migration phase, cleanup marker, equivalence record, or recovery-ref format.
2. Direct-fetch the live guest's current heads through the same activated
   engine as a new sandbox. Success or failure changes no legacy landing file,
   directory, ref, legacy landing field in the generation manifest, or
   ownership/mode bit. Persisting the ordinary prefix field is permitted; it is
   not a migration-state marker.
3. Never enumerate or compare legacy landing OIDs and never automatically
   inspect, modify, move, or delete the artifact. Host refs become usable after
   their own successful fetch, independently of the retained landing.
4. Add snapshot tests for matching, rewritten, deleted, multibranch, and failed
   direct-fetch cases; assert the entire legacy landing tree remains
   byte-for-byte unchanged and existing landing fields retain their exact
   values in every case.

**Acceptance Criteria:**
- [ ] Legacy host refs can activate after a successful direct fetch without a
  landing equivalence or migration state.
- [ ] Every legacy landing remains byte-for-byte untouched regardless of guest
  branch state or fetch outcome.
- [ ] No automatic legacy landing deletion or recovery-ref mechanism exists.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py tests/test_cli_contract.py -k 'legacy or retained'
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
  repeat with concurrent creation and configured fetch destinations, and
  verify full-identity exhaustion fails closed.
- [ ] Rebase and delete guest branches, then verify the sandbox prefix mirrors
  the guest while host local branches, tags, configured remotes, index, and
  working tree remain unchanged.
- [ ] Enable hostile URL rewrites, protocol policies, fsck ignore/skip/downgrade
  directives, fetch/maintenance/tag config, and an executable
  `reference-transaction` hook. Verify the bounded preflight fails before any
  hostile helper or proxy starts, then verify a clean case invokes only the
  generated proxy. Force transport/object/ref failure and verify the hook does
  not run, all destination refs roll back atomically, and managed removal is
  refused. Confirm `FETCH_HEAD`, tags, remotes, unrelated refs, `HEAD`, index,
  and worktree remain unchanged.
- [ ] Decode the test-only observed packs for the
  large-first/small-second/unchanged-third fixture and confirm first-only OIDs
  are absent from the second pack and no third pack exists. Confirm sync never
  reads the persistent seed and creates no staging or landing object database.
- [ ] Use existing live legacy sandboxes with matching, rewritten, deleted, and
  multibranch landings plus a failed-fetch case. Verify direct host refs
  activate on success while every landing tree remains byte-for-byte untouched
  and existing legacy landing manifest fields retain their exact values in all
  cases.
- [ ] Verify successful output is bounded printable ASCII containing escaped
  ref bytes and abbreviated hexadecimal OIDs only. Exercise U+009B, U+202E,
  ESC, CR, LF, invalid UTF-8, backslash, adversarial subjects, and raw
  Git/proxy diagnostics; no literal control/bidi byte or raw diagnostic reaches
  captured terminal output.
- [ ] Run the explicit real-Microsandbox command without skips, `tests/test_docs.py`,
  and the complete repository suite from an absolute `PYTHONPATH`.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| A failed direct fetch may leave malformed or unchecked unreachable objects, and a later fetch may not recheck an object already present. | High | This is an explicitly accepted direct-wish tradeoff. Request object checks, fail before fetch on local fsck downgrades, and rely on ordinary Git GC to mitigate unreachable residue. Quarantine remains OUT unless measurement and a new user decision reopen it. |
| Wildcard fetch/prune semantics could affect refs outside the owned namespace if constructed incorrectly. | High | Construct destination refspecs exclusively from the persisted prefix and assert unrelated refs are unchanged in real-Git contract tests. |
| Concurrent sandboxes could reserve the same prefix. | High | Use the canonical-source lock around scan, allocation, revalidation, and atomic manifest persistence; test concurrent creates. |
| Repository-local URL/protocol/fsck config or hooks could redirect or weaken direct fetch. | High | Run the bounded fail-closed key preflight, keep explicit safe `-c` overrides, disable hooks, prove the proxy is the only transport, and run hostile-config/reference-transaction tests with complete host-state snapshots. |
| A structurally valid guest ref or raw Git diagnostic could contain terminal controls or bidi text. | High | Carry ref names as bytes, deterministically ASCII-escape all non-printable/non-ASCII bytes, suppress raw diagnostics, and test C1, bidi, ESC, CR, LF, invalid UTF-8, and output bounds. |
| The retained seed modes could accidentally remain coupled to the sync transport and reintroduce full-seed I/O. | Medium | Keep guest-copy validation direct and contract-test with an I/O tripwire that sync never opens, reads, copies, or hydrates `seed.git`. |
| Legacy landing cleanup could remove the only reference to a commit or require crash-sensitive transition state. | High | Never inspect, modify, move, or delete a legacy landing in this wish; snapshot-test that all artifacts remain untouched. |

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

### Plan re-review — 2026-07-23T08:40:14Z

- **Context:** Plan re-review loop 1
- **Target commit:** `86c45749c54164ddf8be62a6e24776932a3e82c1`
- **Reviewed SHA-256:** `0e9e9e6fc3b7a24567d11a94117cd844164d24ee3364d0490581a58f522fc52c`
- **Verdict:** **FIX-FIRST**
- **Verified corrections:** Source-scoped locking, later-claim revalidation,
  exact identity/`--new` behavior, complete file inventory, five dependent
  groups, non-skipped runtime evidence, and a pack-membership oracle.
- **HIGH gaps:** Neutralize hostile local URL/protocol/fsck configuration;
  ASCII-escape guest-controlled ref names and diagnostics; record the actual
  malformed-object residue/later-fetch risk; make legacy activation and cleanup
  crash-decidable.
- **MEDIUM gaps:** Keep the direct engine unwired until lifecycle/reporting
  adapts its interface, and define fail-closed full-identity prefix exhaustion.
- **Corrective route:** Fix loop 2; prefer preserving legacy artifacts over
  introducing cleanup transition state.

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
