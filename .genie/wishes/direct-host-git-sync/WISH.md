# Wish: Direct sandbox Git synchronization into host remote-tracking refs

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `direct-host-git-sync` |
| **Date** | 2026-07-23 |
| **Author** | Codex + user |
| **Appetite** | medium |
| **Branch** | `wish/direct-host-git-sync-prerelease` |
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

## Governing Threat Model

This wish follows the project-wide threat model committed as `a75d22b` on
2026-07-24. The guest runtime, guest Git repository, objects, refs, names,
protocol bytes, command output, and guest-originated diagnostics are untrusted.
The LibreSBX host process, host OS/runtime, host-side tools, source repository,
`.git/config`, `.git/config.worktree`, host environment, and LibreSBX
configuration are trusted.

Trusted host state may be invalid or make Git fail, but that is an ordinary
operational condition rather than an adversarial sandbox boundary. This wish
therefore constrains data and effects crossing from the guest while relying on
normal trusted-host Git behavior. Inspecting remotes, remote-tracking prefixes,
and fetch destinations solely to choose a readable unused prefix is UX
discovery, not security enforcement.

## Scope

### IN

- Use the existing ordinary Git repository discovery needed to identify the
  source root, recorded object format, and creation metadata. Trusted invalid or
  unsupported host repository state may fail through normal Git/LibreSBX error
  handling; do not add a per-sync security revalidation layer.
- Allocate a stable remote-tracking prefix per sandbox and source repository:
  prefer `sbx`; when occupied, use `sbx-` plus the shortest unique leading
  fragment of `GenerationManifest.identity`, which is the full lowercase
  hexadecimal identity. Start with its first character and expand one
  character at a time until unique. If the full-identity candidate is occupied,
  fail closed rather than allocating another namespace form.
- Use ordinary Git discovery to treat configured remote names, existing
  top-level `refs/remotes/*` prefixes, configured fetch destinations beneath
  `refs/remotes/*`, and prefixes already allocated by another active LibreSBX
  sandbox for the same source repository as occupied. This is UX discovery for
  a readable collision-free prefix, not a security scan or policy check.
- Persist the allocated prefix in the sandbox generation manifest so subsequent
  syncs, lifecycle commands, and rebased guest branches update the same owned
  namespace.
- Serialize allocation per canonical source repository. Under that source lock,
  scan all collision sources, allocate, revalidate the scan, and atomically
  persist the reservation before releasing the lock. This lock coordinates
  concurrent LibreSBX allocations; it is not a defense against trusted host
  users or tools changing repository state.
- Fetch guest `refs/heads/*` directly into
  `refs/remotes/<allocated-prefix>/*` in the source repository with an explicit
  owned force wildcard refspec, atomic ref updates and pruning restricted to
  that refspec. The fetch must use `--no-write-fetch-head`, `--no-prune-tags`,
  `--no-write-commit-graph`, `--no-auto-maintenance`, `--no-tags`,
  `--no-recurse-submodules`, `--atomic`, and `--prune`, plus
  `-c core.hooksPath=/dev/null`, `-c protocol.ext.allow=always`,
  `-c fetch.fsckObjects=true`, and `-c transfer.fsckObjects=true`, and use the
  existing bounded Microsandbox upload-pack proxy. These flags directly keep
  writes inside the requested ref namespace, suppress unrelated fetch
  side-effects, and ask trusted host Git to validate untrusted guest objects.
- Mirror guest branch creation, advancement, rewrite, and deletion only within
  the sandbox-owned prefix. Host local branches, other remote prefixes, tags,
  the index, and the working tree remain unchanged.
- Run automatic synchronization after managed `run`/`exec` and before managed
  `stop`/`rm`; a failed pre-removal sync must prevent managed removal.
- Delete the public `git-fetch` command and hidden `sync` alias. They are
  unreleased compatibility surface with no current user story once managed
  lifecycle synchronization is automatic.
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
  promotion command. Delete the obsolete landing/staging implementation,
  manifest fields, output types, and tests rather than retaining dormant
  compatibility paths.
- Make the direct-sync manifest shape the only supported pre-release state
  format. Existing developer sandboxes created with the landing-era format
  must be discarded and recreated; do not add legacy loading, migration,
  preservation, equivalence checking, cleanup markers, or recovery refs.
- Add unit, contract, CLI, and real-Microsandbox coverage for the ref namespace,
  direct-fetch safety boundary, lifecycle behavior, and incremental transfer.
- Update README and man-page documentation to describe host refs as the result
  and remove landing/manual-promotion instructions.

### OUT

- No security inventory, policy engine, or per-sync safety revalidation for
  trusted host repository/configuration state. The host source repository,
  `.git/config`, `.git/config.worktree`, environment, tools, and LibreSBX
  configuration are trusted under the project threat model at `a75d22b`.
  Invalid trusted state may produce an ordinary operational error.
- No checkout, merge, rebase, cherry-pick, local branch creation, or host
  working-tree/index mutation.
- No synchronization of uncommitted guest files, stashes, tags, notes,
  replacement refs, pseudo-refs, or guest remote configuration.
- No additional object cache, persistent synchronization repository, staging
  repository, landing repository, bundle format, daemon, or background
  synchronization service.
- No commit-signature, author-identity, malware, secret, or source-code policy
  validation. Built-in Git object/ref checking is the proportional boundary for
  untrusted guest Git input, but failed-fetch residue is not guaranteed to have
  passed every check.
- No rejection of rebased or unrelated committed guest history solely because
  it is not a fast-forward from the creation snapshot.
- No backward-compatible loading or migration of landing-era pre-release
  manifests. Old developer state is disposable and may be removed manually
  before recreating a sandbox.
- No configured Git remote entry is created; the feature owns refs beneath
  `refs/remotes/` only.
- No quarantine repository in this wish; adding one requires measured evidence
  and a new user decision.
- No Bubblewrap behavior change. This wish covers managed KVM/Microsandbox
  isolated Git workspaces.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Apply the project threat model from `a75d22b`: guest Git data is untrusted; host process, tools, repository, configuration, and environment are trusted. | This keeps security work proportional to the actual guest-to-host boundary. Invalid host state is handled as an ordinary Git/LibreSBX failure, not with a policy scanner. |
| 2 | Fetch directly into the source repository with trusted host Git. | Git already supplies negotiation, object/ref validation, explicit refspecs, and atomic updates. A second bare repository is unnecessary for the accepted threat model. |
| 3 | Use only `refs/remotes/<prefix>/*` as new durable sync state. | These refs provide the requested `git branch -r` UX while leaving local branches, the index, and the working tree untouched. |
| 4 | Prefer `sbx`, then expand `GenerationManifest.identity` from its first lowercase hexadecimal character; fail if the full-identity candidate is occupied. | Ordinary discovery of existing remotes, remote-tracking prefixes, fetch destinations, and LibreSBX allocations keeps names readable and collision-free. This is UX discovery, not a trust check. |
| 5 | Persist the chosen prefix and serialize concurrent LibreSBX allocations per source repository. | Persistence gives stable ref names; the narrow lock prevents two LibreSBX creates racing to choose the same prefix without treating trusted host tools as attackers. |
| 6 | Mirror all guest local branches and permit rewrites only inside the owned prefix. | A remote-tracking namespace should represent the guest's current committed branch set, including rebases and deletion, without imposing an unstated fast-forward policy. |
| 7 | Use the owned wildcard refspec, atomic/prune, no-tags/submodules/FETCH_HEAD/maintenance/commit-graph options, disabled hooks, bounded guest proxy, and Git object checking. | Each control directly constrains untrusted guest input or guarantees the requested no-unrelated-side-effects behavior; none scans trusted host configuration. |
| 8 | Retain the committed one-time `fast`/`hardened` seed snapshot, but remove it from the sync data path. | The seed modes remain by user request. Guest-copy validation uses recorded repository metadata, while direct fetch negotiates against the source repository without reading the seed. |
| 9 | Make a clean pre-release state-format break and delete landing-era code instead of supporting or migrating it. | LibreSBX has not released this behavior and has no compatibility consumers; one current format is simpler than a legacy branch, migration, or preservation contract. |
| 10 | Accept malformed or unchecked unreachable residue after a rejected fetch. | The user accepts that direct fetch may leave unreachable residue and a later fetch may not recheck an object already present. Ordinary Git GC mitigates it; quarantine stays out unless measurement and a new decision reopen scope. |

## Simplicity Case

- **Simplest complete design:** One host-controlled `git fetch --atomic` maps
  guest `refs/heads/*` to a persisted, sandbox-owned
  `refs/remotes/<prefix>/*`; Git's existing fetch negotiation, pack checking,
  and ref transaction provide the data path and integrity checks.
- **Added machinery:** A small prefix allocator and one persisted prefix field
  are required because the user explicitly needs readable refs for multiple
  sandboxes without colliding with existing remotes. A source-repository lock
  is the minimum coordination needed because per-sandbox locks cannot serialize
  two concurrent LibreSBX allocations into the same repository. Ordinary Git
  remote/ref discovery serves naming UX only. Bounded proxy execution is
  retained because guest protocol bytes remain untrusted.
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
  fsck, landing repositories and session IDs, promotion commands, all
  landing-era manifest/loading/reporting/test paths, repeated guest-to-host
  cumulative delta transfer, trusted-host security inventory/policy, and
  per-sync repository security revalidation.

## Dependencies

**depends-on:** none
**blocks:** none

## Reopen Authorization

On 2026-07-24, the user explicitly authorized one additional
correction/re-review cycle after the earlier three-loop procedural block. The
user directed this wish to adopt the project-wide threat model in commit
`a75d22b` and remove the overdesigned trusted-host defenses. Earlier review
records remain below as historical evidence; their host-config attacker
assumptions do not govern this DRAFT.

## Pre-release Replacement Decision

On 2026-07-24, the user clarified that LibreSBX has not released the landing
behavior and has no compatibility consumers. This revision therefore replaces
that behavior outright. Landing-era manifests, synchronization code, output,
tests, and local developer state are not a supported migration input; existing
development sandboxes must be discarded and recreated. Historical review
records below remain audit evidence only and do not impose compatibility work.

## Execution Amendment

Git 2.43 has no batch mode for `git check-ref-format`; invoking it once per
guest-controlled ref creates process amplification proportional to the
namespace size. During execution, structural validation therefore uses one
bounded trusted-host `git for-each-ref` enumeration of refs already accepted by
Git's ref store, followed by exact raw-byte ownership-prefix, nonempty-suffix,
and length checks before deterministic ASCII rendering. Do not implement a
per-ref subprocess loop or a second ref parser.

## Success Criteria

- [x] After committing on guest `master` and exiting `sbx codex`,
  `git -C <source> branch -r` contains `sbx/master`, and
  `git -C <source> log sbx/master` resolves the guest commit without a manual
  command.
- [x] A guest `feature/readme` branch appears as
  `refs/remotes/<prefix>/feature/readme`; a guest branch deletion removes only
  its corresponding ref beneath that sandbox's owned prefix.
- [x] When `sbx` is occupied and
  `GenerationManifest.identity` is `c245010e8dc8...`, the sandbox receives
  `sbx-c` unless an occupied prefix requires `sbx-c2`, `sbx-c24`, or a longer
  shortest-unique prefix. A `--new` sandbox allocates from the newly recomputed
  full manifest identity, not from its sandbox display name or prior identity;
  allocation fails if `sbx-c245010e8dc8...` is also occupied.
- [x] Two sandboxes for the same source repository receive stable distinct
  prefixes and cannot update or prune each other's refs, including when their
  creates race.
- [x] A sandbox rebase or force update changes its owned remote-tracking ref,
  while `FETCH_HEAD`, host local branches, `HEAD`, index contents, working-tree
  status, tags, configured remotes, and unrelated remote-tracking refs remain
  unchanged.
- [x] Guest protocol failure, object-check failure, protocol-byte/time/process/
  file-limit failure, ordinary host `ENOSPC`, or an atomic ref-update failure
  reports synchronization failure and leaves all destination refs at their
  previous OIDs.
- [x] Prefix allocation discovers ordinary effective remote names,
  top-level remote-tracking prefixes, and remote fetch destinations and selects
  a readable unused namespace. No host-config policy or security preflight is
  introduced.
- [x] Managed `rm` does not remove the sandbox when its final direct sync fails;
  after a successful sync, removal leaves the published host refs usable.
- [x] A second sync after one small additional commit transfers only the new
  Git delta negotiated against the source repository, and an unchanged sync
  transfers no pack objects; the regression fixture records proxy byte/object
  evidence rather than relying on wall-clock timing.
- [x] New sandbox state contains the selected one-time seed snapshot but no
  staging bare repository, landing repository, or landing session directory.
- [x] Landing-era manifest fields, loaders, synchronization code, reporting,
  commands, and tests are deleted; newly created sandboxes use only the
  direct-sync format.
- [x] CLI output and documentation mention the updated host refs and contain no
  promotion instruction or manual `git-fetch`/`sync` command. Output contains
  only bounded, deterministically ASCII-escaped ref names and abbreviated
  hexadecimal OIDs, never commit subjects or raw Git/proxy diagnostics. C1
  U+009B, bidi U+202E, ESC, CR, and LF appear only as ASCII `\xHH` byte
  escapes.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — unwired namespace allocation | `engineer-standard` / high | Build and test the collision-free prefix allocator and source lock without changing persisted state. |

### Wave 2 (sequential, after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — direct Git transport | `engineer-standard` / high | Build and test an unwired direct-fetch engine using trusted host Git and the bounded guest upload-pack proxy. |

### Wave 3 (sequential, after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 3 — replacement cutover and terminal-safe UX | `engineer-standard` / high | Replace the landing pipeline, manifest shape, callers, and reporting with direct sync and delete obsolete compatibility code. |

### Wave 4 (sequential, after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 4 | engineer | 2 — real-runtime and documentation proof | `engineer-standard` / high | Prove the real UX and incremental negotiation, update help/docs, then run the full suite. |

## Execution Groups

### Group 1: Build sandbox-owned host ref prefix allocation

**Goal:** Build and test the deterministic prefix allocator and source lock as
unwired helpers, leaving the current manifest and lifecycle untouched until the
single replacement cutover.

**Deliverables:**
1. Implement a validated prefix value and deterministic allocator that prefers
   `sbx`. For fallback, read
   the full validated lowercase hexadecimal `GenerationManifest.identity`,
   start with its first character, and expand one character at a time until
   `sbx-<fragment>` is unique. `--new` must use the identity recomputed for the
   new plan. If all candidates through `sbx-<full-identity>` are occupied, fail
   closed.
2. Add a canonical-source-repository lock helper for the later cutover to hold
   across collision discovery, allocation, final revalidation, and manifest
   persistence. Group 1 tests lock exclusion but does not write a manifest.
3. Use normal effective Git configuration/ref semantics to discover configured
   remote names, top-level remote-tracking prefixes, and fetch destinations.
   Keep this helper limited to extracting candidate namespace collisions; do
   not classify, reject, sanitize, or secure trusted host configuration.
4. Add focused tests for the common case, configured remote names, existing
   top-level refs, wildcard and exact fetch destinations under normal Git
   semantics, `--new`, full-identity exhaustion, and lock exclusion. Add no
   manifest mutation, landing-era fixture, or migration test.

**Acceptance Criteria:**
- [x] A collision-free repository allocates exactly `sbx`.
- [x] The allocator expands the full manifest identity from its first
  character and produces the shortest unique fallback; it never parses the
  project-name/display-name component.
- [x] `--new` receives a prefix based on its recomputed manifest identity.
- [x] Occupation of `sbx-<full-identity>` produces a deterministic allocation
  failure.
- [x] The source lock excludes concurrent allocator critical sections.
- [x] Namespace discovery is a narrow UX helper and introduces no host-config
  security policy or preflight.
- [x] Group 1 changes no manifest schema or persisted sandbox state.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py \
  -k 'prefix or namespace or source_lock'
```

**depends-on:** none

---

### Group 2: Build the unwired direct-fetch engine and contract tests

**Goal:** Implement one bounded host-controlled direct-fetch engine that mirrors
committed guest branches atomically, without activating it in lifecycle code.

**Activation boundary:** Through the end of this group, the new engine remains
unwired so the replacement of `synchronize_generation`, `SyncResult`, CLI, and
lifecycle call sites happens once in Group 3. The new internal
`direct_sync_guest_heads(...) -> DirectSyncResult` API is invoked only by its
focused contract tests. `DirectSyncResult` carries the allocated prefix,
updated/removed ref names as raw bytes with validated full OIDs; it prints
nothing and has no compatibility-only transfer indicator.

**Deliverables:**
1. Implement the unwired direct engine with a direct guest transport URL, not a
   configured remote, and exactly one owned force wildcard refspec:
   `+refs/heads/*:refs/remotes/<validated-prefix>/*`. The fetch invocation must
   include `-c core.hooksPath=/dev/null`,
   `-c protocol.ext.allow=always`, `-c fetch.fsckObjects=true`,
   `-c transfer.fsckObjects=true`, `--no-write-fetch-head`,
   `--no-prune-tags`, `--no-write-commit-graph`, `--no-auto-maintenance`,
   `--no-tags`, `--no-recurse-submodules`, `--atomic`, and `--prune`.
2. Run trusted host Git against the manifest's ordinarily discovered source
   repository and propagate unusable trusted host state as a bounded
   operational failure. Add no host repository/configuration security
   preflight or policy.
3. Retain the constrained upload-pack proxy and enforce protocol, stderr,
   wall-time, idle-time, CPU, memory, per-file size, and open-file limits around
   guest `git-upload-pack`. The host invokes the generated `ext::` URL directly
   rather than creating a configured remote. Do not introduce a destination
   quota or scanner; ordinary host `ENOSPC` is a bounded operational failure.
4. Let `--prune` reconcile deleted guest branches only through the owned
   wildcard destination. Do not run any second ref transaction after the
   atomic fetch.
5. Keep the direct engine independent of the two-advertisement protocol, seed
   hydration, staging fsck, staging publication, landing leases, and landing
   result fields. Add an I/O tripwire proving the engine never opens, reads,
   copies, or hydrates `seed.git`.
6. Add real-Git contract tests for branch creation, advancement, rewrite,
   deletion, prefix isolation, guest protocol/object failure, resource limits,
   and atomic ref failure. Assert the expected fetch flags, owned refspec,
   built-in object checking, and generated guest proxy invocation without
   adding trusted-host security-policy or old-state compatibility cases.
7. Snapshot before and after each contract case and assert byte-for-byte
   equality for an existing or absent `FETCH_HEAD`, tag refs, configured
   remotes/config, unrelated refs and remote-tracking namespaces, `HEAD`, the
   index file, worktree files, and porcelain status.

**Acceptance Criteria:**
- [x] A direct engine call makes every guest local branch available beneath the
   allocated host prefix without changing any host local branch or worktree
   state; the engine remains unwired until the replacement cutover.
- [x] Rewrites and deletions affect only the owned prefix.
- [x] Any failed fetch leaves every destination ref at its pre-sync OID.
- [x] The new engine creates no staging or landing repository and performs no
  `seed.git` I/O.
- [x] `FETCH_HEAD`, tags, configured remotes, unrelated refs, `HEAD`, index, and
  working tree are unchanged.
- [x] Contract coverage targets untrusted guest protocol/objects/refs and
  requested side-effect bounds; it introduces no host-config adversary suite.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py tests/contract/test_git_return_transport.py \
  -k 'direct or fetch or proxy or atomic or limit'
```

**depends-on:** Group 1

---

### Group 3: Activate lifecycle synchronization and safe reporting

**Goal:** Replace the pre-release landing pipeline at existing lifecycle
boundaries and report only safe, bounded host refs.

**Deliverables:**
1. In one replacement cutover, bump the generation manifest to the direct-sync
   schema and require its allocated prefix. Under the Group 1 source lock,
   perform collision discovery, allocation, final revalidation, and atomic
   manifest persistence. Replace landing-based `SyncResult` fields with the
   `DirectSyncResult` prefix and updated/removed-ref fields, switch the existing
   `synchronize_generation` API to the direct engine, and update every
   lifecycle/CLI caller and current-format test. Do not retain an adapter,
   alternate result shape, hybrid schema, or old-manifest branch.
2. Run automatic direct sync after managed `run`/`exec` and before managed
   `stop`/`rm`, preserving the existing failure semantics. A failed final sync
   prevents removal and retains the live sandbox.
3. Replace landing paths, inspection commands, and manual-promotion output with
   updated/removed destination refs. Structurally validate them through one
   bounded trusted-host `git for-each-ref` enumeration, then enforce the exact
   raw owned-namespace prefix, a nonempty suffix, and the 1024-byte per-ref
   limit without per-ref subprocesses. Cap displayed output at 4096 entries,
   preserve printable ASCII `0x20..0x7e` except encode backslash as `\\`, and
   encode every other byte as uppercase `\xHH`. Do not normalize or emit
   Unicode: UTF-8 U+009B becomes `\xC2\x9B`, U+202E becomes `\xE2\x80\xAE`,
   and ESC/CR/LF become `\x1B`, `\x0D`, and `\x0A`.
4. Print only fixed 12-character lowercase hexadecimal old/new OIDs. Suppress
   bounded raw Git/proxy stdout and stderr, including in failure paths, and
   emit fixed host-generated categories for transport, resource-limit,
   object-check, ref-transaction, and ordinary host-operation failures. Never
   read or render commit subjects, author fields, or guest-controlled
   diagnostics.
5. Preserve `fast`/`hardened` creation and direct guest-copy validation against
   recorded repository metadata while deleting landing session state,
   manifest fields, managers, commands, result types, and obsolete tests.
   Specifically remove `SESSION_LABEL`, `session_id`, `landing_namespace`,
   `landing_path`, the `_resolve_generation_directory` old-layout fallback,
   the legacy-layout branch in `discard_generation`, the missing
   `git_seed_mode` fallback, and
   `test_legacy_identity_generation_layout_remains_loadable_and_removable`.
   Strictly reject landing, hybrid, and legacy directory/schema shapes without
   adapters or fixtures.
6. Delete the public `git-fetch` command and hidden `sync` alias plus their
   selector, lifecycle, help, documentation, and test branches. Automatic
   synchronization at managed lifecycle boundaries is the only sync UX.
7. Add current-format lifecycle tests for run, exec, stop, successful removal,
   failed-removal retention, and updated/removed refs. Add byte-level encoder
   and CLI capture tests covering UTF-8 encodings of C1 U+009B and bidi U+202E,
   literal ESC, CR, LF, invalid UTF-8, backslash, oversized/count-limited
   output, hostile commit subjects, and malicious raw Git/proxy diagnostics.

**Acceptance Criteria:**
- [x] Managed run/exec/stop synchronize current-format generations
  automatically, and failed final sync blocks `rm`.
- [x] `SyncResult`, `synchronize_generation`, all callers, CLI reporting, and
  engine activation change together and the CLI gates pass.
- [x] The direct-sync schema persists one stable prefix under the source lock;
  concurrent creates cannot reserve the same prefix, and landing/hybrid/legacy
  schemas and layouts are rejected without fallback.
- [x] Successful output is printable ASCII bounded to 4096 structurally
  validated destination ref names of at most 1024 raw bytes each and fixed
  12-character lowercase hexadecimal OIDs.
- [x] Adversarial commit subjects cannot inject terminal output because
  subjects are never read or printed; C1, bidi, ESC, CR, LF, invalid UTF-8, and
  raw diagnostics are escaped or suppressed deterministically.
- [x] Current state retains the selected seed snapshot but has no staging,
  landing, or landing-session synchronization state, and no landing-era
  compatibility implementation remains.

**Validation:**
```bash
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q \
  tests/unit/test_git_return.py tests/contract/test_git_return_transport.py \
  tests/test_cli.py tests/test_cli_contract.py tests/test_dry_run.py \
  tests/unit/test_sbx_compat.py
```

**depends-on:** Group 2

---

### Group 4: Prove real-runtime, incremental, documentation, and full-suite behavior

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
3. Update README, `sbx.1`, CLI and Docker-style help, docs assertions, dry-run
   expectations, and architecture assertions to describe direct host refs,
   collision handling, automatic lifecycle behavior, and retained seed modes.
   Remove landing/manual-promotion guidance and every `git-fetch`/`sync`
   command reference.
4. Resolve `/home/z/.local/bin/msb` before invoking the real test so
   `LIBRESBX_TEST_MSB` receives an absolute non-symlink executable path. Use an
   explicit absolute `LIBRESBX_TEST_MSB_HOME` and pinned
   `LIBRESBX_TEST_MSB_IMAGE=docker/sandbox-templates:codex`. Release evidence is
   valid only when the direct-sync and incremental tests pass without skips.
5. Run `tests/test_docs.py` explicitly, then the exact complete repository
   suite with an absolute `PYTHONPATH`.

**Acceptance Criteria:**
- [x] The non-skipped real `helloworld` flow ends with `git branch -r` and
  `git log <prefix>/<branch>` succeeding without a follow-up promotion command.
- [x] Captured pack object membership proves the first delta is not resent;
  unchanged sync emits no packfile.
- [x] Fresh state has the selected one-time seed snapshot but no additional
  persistent synchronization object database.
- [x] README, man page, and all help surfaces contain no landing/manual
  promotion or `git-fetch`/`sync` command guidance.
- [x] Docs and the complete repository suite pass with absolute `PYTHONPATH`.

**Validation:**
```bash
env \
  LIBRESBX_TEST_MSB="$(readlink -f /home/z/.local/bin/msb)" \
  LIBRESBX_TEST_MSB_HOME=/home/z/.microsandbox \
  LIBRESBX_TEST_MSB_IMAGE=docker/sandbox-templates:codex \
  PYTHONPATH="$(pwd -P)/src" \
  python3 -m pytest -q tests/test_real_microsandbox_git_return.py -rs

PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q tests/test_docs.py
PYTHONPATH="$(pwd -P)/src" python3 -m pytest -q tests
```

**depends-on:** Group 3

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] From a clean `helloworld` repository, commit on guest `master`, exit, and
  observe the commit at `sbx/master` with `git branch -r` and `git log`.
- [x] Create two sandboxes plus an existing `sbx` remote and verify readable,
  shortest-unique, stable prefixes with no cross-prefix updates or pruning;
  repeat with concurrent creation and configured fetch destinations, and
  verify full-identity exhaustion fails closed. Confirm this is ordinary
  effective Git namespace discovery, not a host-config policy scan.
- [x] Rebase and delete guest branches, then verify the sandbox prefix mirrors
  the guest while `FETCH_HEAD`, host local branches, tags, configured remotes,
  unrelated refs, `HEAD`, index, and working tree remain unchanged. Assert the
  owned wildcard, atomic/prune, no-tags/submodules/FETCH_HEAD/maintenance/
  commit-graph, disabled-hooks, and object-checking fetch options.
- [x] Force guest protocol/object/resource/ref failures and verify destination
  refs roll back atomically and managed removal is refused. Do not add trusted
  host configuration or repository-state security-policy cases; invalid host
  state may fail through ordinary Git/LibreSBX error handling.
- [x] Decode the test-only observed packs for the
  large-first/small-second/unchanged-third fixture and confirm first-only OIDs
  are absent from the second pack and no third pack exists. Confirm sync never
  reads the persistent seed and creates no staging or landing object database.
- [x] Verify the landing/staging managers, result fields, manifest fields,
  promotion output, and landing-era/old-state fixtures are absent; newly
  created sandboxes use only direct-sync state.
- [x] Verify successful output is bounded printable ASCII containing escaped
  ref bytes and abbreviated hexadecimal OIDs only. Exercise U+009B, U+202E,
  ESC, CR, LF, invalid UTF-8, backslash, adversarial subjects, and raw
  Git/proxy diagnostics; no literal control/bidi byte or raw diagnostic reaches
  captured terminal output.
- [x] Run the explicit real-Microsandbox command without skips, `tests/test_docs.py`,
  and the complete repository suite from an absolute `PYTHONPATH`.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| A failed direct fetch may leave malformed or unchecked unreachable objects, and a later fetch may not recheck an object already present. | High | This is an explicitly accepted direct-wish tradeoff. Request built-in Git object checks and rely on ordinary Git GC to mitigate unreachable residue. Quarantine remains OUT unless measurement and a new user decision reopen it. |
| Wildcard fetch/prune semantics could affect refs outside the owned namespace if constructed incorrectly. | High | Construct destination refspecs exclusively from the persisted prefix and assert unrelated refs are unchanged in real-Git contract tests. |
| Concurrent LibreSBX creates could reserve the same readable prefix. | Medium | Serialize LibreSBX scan/allocation/persistence per source repository and test concurrent creation. |
| Trusted host repository or configuration state may be invalid or change in ways Git cannot use. | Low | Treat this as an ordinary operational failure under the project threat model; do not add host-state security scans or policy machinery. |
| A structurally valid guest ref or raw Git diagnostic could contain terminal controls or bidi text. | High | Carry ref names as bytes, deterministically ASCII-escape all non-printable/non-ASCII bytes, suppress raw diagnostics, and test C1, bidi, ESC, CR, LF, invalid UTF-8, and output bounds. |
| The retained seed modes could accidentally remain coupled to the sync transport and reintroduce full-seed I/O. | Medium | Keep guest-copy validation direct and contract-test with an I/O tripwire that sync never opens, reads, copies, or hydrates `seed.git`. |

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

### Plan re-review — 2026-07-23T09:02:21Z

- **Context:** Plan re-review loop 2
- **Target commit:** `137da18bbedf2a5ea5f1e8a47f86fb37cf596816`
- **Reviewed SHA-256:** `670b5ca327f6c0180cc7ba6419ed2561ee1610addda0465cbca621c124c1a884`
- **Verdict:** **FIX-FIRST**
- **Verified corrections:** Full-identity exhaustion, byte-oriented safe
  reporting, explicit acceptance of failed-fetch residue, preservation of
  legacy landings, delayed engine wiring, five execution groups, and the
  real-runtime/incremental-transfer evidence contract.
- **HIGH gaps:** Reject include-hidden local configuration and
  `fetch.bundleURI` so the proxy remains the only transport; perform complete
  destination-repository safety validation before every direct sync; prepare
  legacy compatibility before lifecycle activation.
- **MEDIUM gap:** Name the existing `synchronize_generation` cutover API rather
  than a nonexistent `synchronize_guest_repository` alias.
- **Corrective route:** Fix loop 3, then perform the final permitted plan
  re-review.

### Final plan re-review — 2026-07-23T09:16:20Z

- **Context:** Final plan re-review loop 3
- **Target commit:** `1c3f9573cd97eb27881c4b9641a4c62df797f1df`
- **Reviewed SHA-256:** `001d8b19b0ba0ffadb06f66a6efa7d4a21f81c5672c1743e5bff737aa69272d9`
- **Verdict:** **BLOCKED**
- **Verified corrections:** The shared bounded no-includes inventory,
  bundle-URI/include rejection, per-sync repository revalidation, legacy-first
  group ordering, real `synchronize_generation` cutover API, simplified UX,
  seed separation, and no-new-landing contract are coherent.
- **HIGH gap:** `git config --local --no-includes` omits the separate
  worktree configuration scope. With `extensions.worktreeConfig`, hostile
  `.git/config.worktree` transport, fsck, include, partial/promisor, remote,
  and fetch-refspec settings can bypass both the proxy-only preflight and
  namespace collision inventory.
- **Diagnosis:** Missing Git worktree-scope context in the final correction.
  The smallest route is a single bounded effective repository-scope inventory
  such as `git config --no-includes --null --show-scope --list` under the
  already sanitized environment, with worktree-scoped hostile-config tests.
  Three automatic fix loops are exhausted; another revision/re-review requires
  explicit authorization.

### User-authorized plan reopening — 2026-07-24

- **Context:** Additional correction/re-review cycle after the procedural
  three-loop block
- **Authorization:** The user explicitly reopened the wish and directed removal
  of the hostile-host security machinery.
- **Governing threat model:** Project commit
  `a75d22be1b00fddc5d580c681f7dc1c80197fc65`
- **Diagnosis:** **overdesigned-plan** — the blocked candidate treated trusted
  host repository/configuration/environment state as an attacker, contrary to
  the project threat model.
- **Disposition:** Preserve prior reviews as history, return the wish to DRAFT,
  remove trusted-host policy/preflight requirements, and retain only
  guest-boundary controls plus ordinary namespace UX discovery.

### Plan re-review after authorized simplification — 2026-07-24T02:34:55Z

- **Context:** Fresh independent plan review after the user-authorized
  correction
- **Target commit:** `81293dbd45c0107a6a2ad3cf9267b859cc24dda8`
- **Baseline/main:** `a75d22be1b00fddc5d580c681f7dc1c80197fc65`
- **Reviewed SHA-256:** `f6c93fee668ac3ef45d6a5c6f02fa01e40cf6de1063ce64b4893724b1054170f`
- **Verdict:** **SHIP**
- **Evidence:** Detached target and baseline ancestry, artifact digest, file
  inventory, Markdown structure, dependency chain, Git/API names, and
  `git diff --check` passed. No CRITICAL, HIGH, or MEDIUM plan gaps remained.
  The simplified plan follows the project threat model, keeps the four groups
  independently shippable, and preserves the requested direct incremental Git
  UX without staging, landing, promotion, or trusted-host policy machinery.
- **Execution clarifications:** Keep full OIDs in `DirectSyncResult`, represent
  deletions without a fabricated new OID, and report deterministic omission
  counts after the 4,096-entry display cap. Include existing CLI/lifecycle
  compatibility tests in Group 2 validation. Express resource bounds using
  existing protocol and process limits rather than inventing a destination
  quota scanner, while preserving atomic ref failure and the accepted
  unreachable-object residue tradeoff. Retain the test-only pack recorder
  because it directly proves the requested incremental-transfer behavior.

### Pre-release replacement plan review — 2026-07-24T03:08:26Z

- **Context:** Plan review after removing landing backward compatibility
- **Target commit:** `3d207742fdd0a4cdc8542be47551615e7decc0c5`
- **Baseline/main:** `baf652f7b5f1d058c9e6409c9e46955cbb15ef56`
- **Reviewed SHA-256:** `ece3e1d33ce732cdd3c22e714badeab7a9d67fca54c51bdb84fc9a1d92708631`
- **Verdict:** **FIX-FIRST**
- **HIGH gaps:** Group 1 created a temporary hybrid manifest; the deletion
  contract did not name every existing old-layout/session/fallback branch; and
  an undefined destination-disk limit invited a quota subsystem.
- **MEDIUM gaps:** Remove the unjustified manual `git-fetch`/`sync` surface and
  unused transfer indicator, rerun allocator/transport gates at activation,
  resolve the real-runtime executable path, and distinguish old-state fixtures
  from unrelated `sbx_compat` coverage.
- **Corrective route:** Apply the `overdesigned-plan` route in this wish:
  keep allocation unwired until one strict schema cutover, explicitly delete
  all named old-state paths, use existing process/protocol/file limits plus
  ordinary `ENOSPC`, and remove unsupported compatibility surface.

### Pre-release replacement re-review — 2026-07-24T03:15:22Z

- **Context:** Plan re-review after pre-release simplification
- **Target commit:** `0558551f6048b034eafcef82ae771b9bdc5e6adb`
- **Baseline/main:** `baf652f7b5f1d058c9e6409c9e46955cbb15ef56`
- **Reviewed SHA-256:** `e8b828f68e3d6bf5e7fde6aefaf43701cddcde95bdb61cd9aa457aefa3894e77`
- **Verdict:** **SHIP**
- **Evidence:** Exact detached commit, baseline ancestry, artifact digest,
  wish-only diff, whitespace, structure, dependency chain, file inventory,
  repository APIs, Git flags, and resolved Microsandbox executable passed.
  No CRITICAL or HIGH gaps remain. The plan has no transitional manifest,
  landing-era preservation, migration, compatibility loader, destination quota,
  manual sync command, or compatibility-only transfer indicator.
- **Execution clarifications:** Group 3 owns command routing and inline-help
  deletion; Group 4 owns public README/man-page/docs-assertion updates and final
  documentation gates. A deleted ref reports its old OID and no fabricated new
  OID. When the 4,096-entry display cap truncates output, report a deterministic
  omitted-entry count.

### Group 1 execution review — 2026-07-24T03:29:52Z

- **Target commit:** `56bf4c3834a2eab0c16f21953c2aab5f10bb6490`
- **Integrated baseline:** `5d95f5fe8a32cdbcd1f086ec330f346e3e8a9b13`
- **Verdict:** **SHIP**
- **Evidence:** The diff is limited to `git_return.py` and its unit tests.
  Independent review verified validated prefix values, deterministic
  shortest-fragment allocation, trusted-host namespace discovery, canonical
  source locking, and the absence of manifest/schema/lifecycle wiring.
  Integrated focused validation passed: 9 tests, 49 deselected. The engineer's
  exact candidate also passed the complete Git-return unit file (58 tests) and
  unit suite (395 tests).
- **Quality advisory:** The implementation passed security, maintainability,
  performance, and scope review. Group 3 integration coverage should make lock
  contention scheduling explicit; partial-glob and `--new` integration
  evidence remain part of the downstream cutover tests.

### Group 2 execution re-review — 2026-07-24T03:56:22Z

- **Target commit:** `b10682cf0b3bd24afc547738c08f2cda66535e00`
- **Integrated baseline:** `5c9603a2c5ce559a1387eb35e6b0a99fa8744d66`
- **Verdict:** **SHIP** after one fix loop
- **Evidence:** Independent review verified explicit full-OID creation,
  update, and deletion transitions; one atomic/pruned direct fetch; all required
  fetch flags; byte-preserving ref enumeration; broad host-state snapshots
  including an existing `FETCH_HEAD`; accepted non-commit Git-object behavior
  confined to the owned namespace; and no lifecycle, manifest, seed, landing,
  quota, or scanner coupling. Integrated focused validation passed: 21 tests,
  67 deselected. The exact candidate's affected suites passed 88 tests.
- **Fix-loop disposition:** The first candidate discarded old OIDs and could
  fail reporting after a successful transaction under the smaller report cap.
  The reviewed fix retains old/new transitions and uses the existing protocol
  budget with a deterministic greater-than-1-MiB regression.

### Groups 1–2 integration remediation

- **Target commit:** `5b9c40e058e0e272cac235cbc4ac75f6e65da9d9`
- **Verdict:** **SHIP**
- **Evidence:** The integrated architecture gate exposed Group 1's intentional
  `source_repository_lock` use of `os.path.realpath` as an undeclared exact
  normalization owner. A one-line test declaration records that owner without
  relaxing exact set equality. Independent review found no gaps; the focused
  test passed once and the architecture suite passed 15 tests.

### Execution amendment review

- **Target commit:** `f96b74feb9f8111304b3545e3fb0a7a2c3dc3179`
- **Reviewed WISH SHA-256:** `1ba4130107bf11806a292e8f44c6b97e328820b4c040444b9925754c57a7661a`
- **Verdict:** **SHIP**
- **Evidence:** Git 2.43 exposes no batch mode for `check-ref-format`.
  Independent review approved one bounded trusted-host `for-each-ref`
  enumeration as Git's structural ref-store boundary, followed by exact raw
  ownership-prefix, nonempty-suffix, length, and safe-rendering checks. This
  removes per-ref process amplification without adding a second ref parser or
  changing the requested UX.

### Group 3 final execution review

- **Target commit:** `25ea3ad1013a8063acd56c117e32e52b233348d9`
- **Integrated baseline:** `5438557b4ad607e943978da7e0ae99af4b6e54ff`
- **Verdict:** **SHIP** after three fix loops
- **Evidence:** Independent execution and quality reviews found no severity
  gaps. The integrated cutover provides strict schema-v2 prefix persistence,
  automatic lifecycle synchronization, seed-free reuse/sync, one direct atomic
  fetch, bounded byte-safe transition reporting, truthful category-preserving
  lifecycle recovery, and deletion of landing, old-layout, and manual-sync
  paths. Integrated Group 3 validation passed 386 tests.
- **Fix-loop disposition:** Reviews removed recurring seed I/O, post-transaction
  report failures, per-ref process amplification, guest-spoofable diagnostics,
  masked restoration failures, false provider-preservation claims, and
  overlong-ref display coupling. The approved execution amendment uses bounded
  trusted-host ref enumeration instead of per-ref validation subprocesses.

### Group 4 final execution review

- **Target commits:** `50d424d867578d6b9206e888c2b9339a63d0891c`,
  `c535f27fb0b6b64b115eac127ad6bd830343ab48`
- **Integrated baseline:** `47e1fa2bba52b2da8245652bf2745552347a9752`
- **Verdict:** **SHIP** after one documentation fix loop
- **Evidence:** Independent execution and quality reviews found no implementation
  or test-evidence gaps. The real Microsandbox proof covers collision-safe
  direct host refs, ordinary `git branch -r`/`log`/`diff` inspection, forced
  updates, deletion, failed-removal retention, and decoded first, incremental,
  and unchanged upload-pack transfers. State inspection proves synchronization
  adds no landing, staging repository, or production transfer telemetry.
  README, man page, CLI help, dry-run output, and architecture assertions now
  describe only automatic direct synchronization.
- **Fix-loop disposition:** DX review found one stale README sentence describing
  the creation seed as return infrastructure. The fix states that the seed is
  creation-only and direct synchronization never reads it, with a regression
  assertion; targeted re-review returned SHIP.
- **Integrated validation:** Real Microsandbox: 6 passed, zero skipped;
  documentation: 14 passed; complete suite: 680 passed, 2 optional skips.

### Final aggregate execution review

- **Reviewed candidate:** `64e6ccd3f16d0340b442ccc0feff0d38d83aecfc`
- **Final remediation:** `0ff742bfbbdd036bbe53ccdd2908c93fec54dd3b`
- **Baseline/main:** `bd34ee896c9392a693bb5fd6c6cd2e4b7b836592`
- **Verdict:** **SHIP** after one final cleanup loop
- **Evidence:** The final lifecycle and scope gates verified every acceptance
  criterion, the direct owned-ref fetch boundary, strict pre-release schema
  replacement, creation-only seed, automatic lifecycle behavior, bounded safe
  reporting, real incremental negotiation, and the absence of live landing,
  staging, promotion, compatibility, or manual-sync paths.
- **Cleanup disposition:** One reviewer found dormant landing-era residue:
  two orphaned validators, an unused limit field, an unused push-race fixture,
  and a stale test name. The remediation removed 102 net lines, added exact AST
  architecture guards, and passed targeted independent re-review.
- **Final exact-tree validation:** Focused Git-return/architecture tests:
  106 passed; real Microsandbox: 6 passed, zero skipped; complete suite:
  680 passed, 2 optional skips; `git diff --check` clean.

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
