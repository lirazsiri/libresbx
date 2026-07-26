# Private Workspace and Host-Mediated Git Return — Brainstorm Draft

## Seed

Reduce the guest-to-host execution risk in two layers:

1. Mask a small fixed set of known host control-plane paths inside today's
   live writable workspace.
2. Add a stronger mode where the guest edits a private copy of the repository,
   commits there, and returns commits through a host-owned Git import boundary.

The second layer resumes the existing Raw topic `kvm-host-mediated-git-return`.
This brainstorm is exploratory only; it does not authorize implementation.

## Problem

The current sandbox deliberately gives guest code a live writable project
mount, so a malicious guest can persist host-side execution by changing ignored
or untracked MCP configuration, agent settings, or Git hooks that a trusted
host program later consumes.

## User Experience Being Explored

- Immediate defense-in-depth: known control-plane paths are unavailable or
  read-only inside a live workspace, with visible dry-run reporting.
- Strong mode: the working tree and its Git metadata are private to the guest.
- The guest may edit, test, and create ordinary Git commits.
- On sync, only guest-local branches whose tip differs from the sandbox's
  creation-time seed appear under the sandbox namespace in a host-owned
  landing repo.
- Updating the user's current branch or working tree remains an explicit
  host-side action after review.
- In Microsandbox mode, launching anywhere inside a supported Git worktree
  selects private Git workspace mode by default.
- Launching outside Git retains the current live writable workspace behavior,
  with a visible security warning; `--live-workspace` explicitly selects that
  compatibility behavior even inside Git.

## Scope Seed

### IN

- A fixed first-version mask set covering confirmed local execution surfaces,
  initially `.codex/`, `.mcp.json`, `.warp/`, `.git/hooks/`, and `.git/config`;
  exact Claude control files remain to be enumerated from the installed client
  contract rather than guessed.
- Masks applied before template `RUN` instructions and before the workload.
- A private repository/workspace inside Microsandbox with no live write channel
  to the original checkout or its Git metadata.
- Read-only Git worktree discovery and mode selection before sandbox identity
  and filesystem projections are finalized.
- Guest-created commits returned as untrusted Git objects, with all current
  changed `refs/heads/*` mapped into one host-owned bare landing repository and
  remote-tracking namespace.
- A small host-owned creation-time manifest of seeded branch names and commit
  IDs, used only to classify unchanged versus changed guest branches.
- Explicit promotion from the landing repository into the user's original
  repository using ordinary Git fetch/merge/cherry-pick operations.
- Host-side validation of object closure and the explicit ref namespace before
  atomically updating dedicated `refs/remotes/sbx-<session>/...` refs.
- Review before any merge, cherry-pick, or working-tree update.

### OUT (provisional)

- Claiming the fixed mask list covers every host execution surface.
- Mounting the host repository, bare repository, object database, refs, config,
  or hooks read-write into the guest.
- Letting the guest update the user's current branch, index, or working tree.
- Automatically merging a returned result into `main`.
- A custom VCS, custom object format, resident daemon, remote hosting service,
  or recovery framework.
- Changing bubblewrap workspace semantics as part of the first KVM-focused
  version.
- Implementation during this brainstorm.

## Ground Truth

- LibreSBX currently projects the selected working directory read-write at the
  same absolute path.
- Microsandbox already supports private pre-boot directory copies.
- The backend already has a later-applied mask mechanism for lexical paths
  inside the workspace, although the current CLI supplies no hidden paths.
- Git already provides content-addressed objects, commits, `upload-pack`,
  `ls-remote`, bundles, fetch, refspecs, and remote-tracking refs; no bespoke
  protocol or artifact format is needed.
- A raw writable bare repository is not a security boundary. A guest that can
  write its filesystem can also change refs, hooks, config, or corrupt objects.

## Automatic Workspace Mode Selection

For the KVM/Microsandbox backend, LibreSBX discovers whether the resolved launch
directory is inside a Git worktree before constructing the sandbox plan:

```text
supported Git worktree
    -> private repository/workspace mode (default)

definitively not a Git worktree
    -> current live writable directory mode + explicit warning

--live-workspace
    -> current live writable directory mode even inside Git
```

The compatibility override is explicit because it restores a direct
guest-to-host write channel. It must participate in persistent sandbox identity
so a private sandbox is never silently reused as a live one or vice versa. Dry
run and startup output name the selected mode, detected repository root, guest
working directory, and whether the override caused the less-isolated mode.

"Not a Git repository" and "Git discovery failed" are different states. A
directory that is definitively outside Git may use the compatibility fallback.
If Git markers exist but discovery is corrupt, inaccessible, unsafe, or the
repository shape is unsupported, LibreSBX fails closed with a diagnostic and
requires `--live-workspace`; it must not silently downgrade security.

When launched from a subdirectory, Git mode uses the discovered worktree root
as the private copy/import unit and preserves the launch directory's relative
path as the guest working directory. This follows "inside a Git repository"
semantics but may expose more of the repository to the guest than launching
from that subdirectory did previously, so the selected root must be visible in
dry-run output.

Linked worktrees and submodules commonly use a `.git` pointer to metadata
outside the worktree root. Copying only that directory would create a broken or
host-referencing private repository. The first version must either materialize
a standalone private Git repository using an off-the-shelf Git operation while
preserving the selected working-tree state, or fail closed and require the
explicit live override. It may not follow the pointer into a live host Git
directory from inside the guest.

The previously agreed fixed masks for known host control-plane paths remain
defense-in-depth in live mode; automatic Git detection selects workspace
mutability and return semantics, not whether known host invocation paths are
safe to expose. A truly unmasked legacy mode is not introduced by this design.

## How the Two Repositories Connect

The recommended first version has no live writable repository connection. The
host uses Microsandbox's existing private directory-copy primitive for ingress,
then treats the guest-private repository as a fetch-only untrusted remote:

```text
host repository
    |
    | Microsandbox privately copies the selected project directory
    v
guest-private repository
    |
    | guest edits, tests, and commits
    | host fetches through git-upload-pack over sbx exec --stream
    v
host-owned bare landing repository
refs/remotes/sbx-<session>/*
    |
    | user reviews and explicitly fetches/promotes selected commits
    v
host current branch / working tree
```

- **Seed:** Microsandbox copies the selected host project into guest-private
  storage before the workload starts. The copy includes the working tree and
  `.git`, so the guest starts with ordinary Git state while its index, refs,
  config, hooks, and object database are all private guest files.
- **Return:** a host-owned Git remote transport runs `git-upload-pack` inside
  the sandbox through Microsandbox's byte stream. The guest agent does not
  receive a host path, credential, or push authority. All returned refs and
  objects remain untrusted.
- **Import:** the host fetches the guest's current local branches with an
  explicit forced refspec:

  ```text
  +refs/heads/*:refs/remotes/sbx-<session>/*
  ```

  The host constructs concrete refspecs only for branches classified as
  changed. The force marker permits guest rewrites only inside its
  remote-tracking namespace. Fetching objects and updating those refs does not
  check out files or change a host branch.
- **Landing boundary:** the fetch target is a host-created bare repository for
  that sandbox, not the user's original repository. Its config and hooks are
  host-owned; guest `.git` files are never copied into it. It has no working
  tree, which prevents accidental checkout or execution during ingestion.
- **Promotion:** the user reviews the landed refs with normal Git, then fetches
  a selected ref into the original repository and merges, cherry-picks, or
  discards it. Importing every landed ref into the original repository remains
  available as an explicit convenience, but is no longer part of ingestion.

A live read-only view of the host directory is a possible ingress optimization,
but read access alone does not give the guest a writable worktree. It would need
either a private clone/copy or a runtime-provided copy-on-write overlay. A clone
still copies Git objects and checks out files; a custom overlay would add a new
backend mechanism. The first version should therefore use Microsandbox's
existing private `--copy-dir` behavior. If Microsandbox later exposes a native
copy-on-write snapshot, LibreSBX can adopt it as a measured startup optimization
without changing the return protocol.

This choice intentionally copies the selected directory's dirty, untracked,
and ignored files too. That matches "private copy of my current working
directory," but it can expose local secrets to the guest. A separate clean-HEAD
mode could seed only committed content if users need that confidentiality
boundary; it is not required for the first version unless selected explicitly.

The initial transport requires one narrow compatibility check: Microsandbox's
streaming exec must carry the Git protocol byte-for-byte without banners or TTY
translation. If it does not, the fallback uses the same multi-branch refspec
against a host-pulled bundle created with `--branches`; the namespace and user
experience do not change.

The candidate set is intentionally limited to changed committed guest-local
branches under `refs/heads/*`. It does not include arbitrary guest refs. Tags,
notes, replacement refs, stashes, guest remote-tracking refs, pseudo-refs,
dangling commits, and uncommitted work are not imported in the first version.

## Sync Timing and Visibility

The first version has two fetch triggers:

1. **On demand:** while the persistent sandbox is running, the user or
   LibreSBX can fetch its remote with an explicit `sync` operation. Git's smart
   protocol transfers only objects missing from the host. This requires a
   narrow runtime check that Microsandbox permits a second streaming exec while
   the foreground workload is still active; otherwise on-demand sync is
   available between foreground invocations.
2. **On foreground-command completion:** after the guest command returns,
   LibreSBX attempts one final fetch regardless of whether that command exited
   successfully. A failed final fetch must leave the sandbox available and the
   previous remote-tracking refs intact; it must not silently destroy the only
   remaining copy of committed work.

This is ordinary remote semantics: `refs/remotes/sbx-<session>/*` show the last
successful fetch, not a live filesystem view. A later version may add periodic
fetching only if users demonstrate a need for lower visibility latency; doing
so requires a timer/process lifecycle and failure reporting that the first
version does not otherwise need.

Sharing guest-writable pieces of `.git` is rejected as the real-time mechanism:

- Sharing refs alone exposes branch hashes but not the referenced objects.
- Sharing objects as well gives the guest raw write access to packs, loose
  objects, alternates, and lock/temporary state while host Git may be reading
  them.
- Sharing a whole bare repository recreates a guest-writable Git control plane
  and permits races, corruption, configuration changes, and bypass of the
  fetch quarantine/atomic ref-update boundary.
- A separate guest-writable mailbox or mirror avoids corrupting the original
  checkout but still needs a synchronization protocol and consistency rules;
  `git-upload-pack` already provides that protocol more safely.

The host may query live branch tips with `ls-remote`, but ordinary local
history, diff, merge, and cherry-pick need the corresponding objects, so a
fetch remains the coherent update boundary. A guest post-commit hook is not a
reliable trigger because the untrusted guest can remove it, bypass it, or spam
it.

## Host Landing Repository

Git directly supports the persistent safe-space primitive: a bare repository.
LibreSBX can create one per sandbox under host-controlled state, optionally
seed it from the trusted host base for incremental transfer, and fetch the
guest only through `git-upload-pack`:

```text
original host repo       guest-private repo
       |                         |
       | trusted seed            | untrusted fetch
       v                         v
       host-owned bare landing repo
       refs/remotes/sbx-<session>/*
```

This separates three kinds of state:

- The original repository keeps its working tree, local refs, config, hooks,
  and object database unchanged during sandbox ingestion.
- The landing repository contains untrusted guest objects and sandbox
  remote-tracking refs, but no checked-out files and no copied guest config or
  hooks.
- Promotion copies only user-selected commits/refs from the landing repository
  into the original repository through another ordinary Git fetch.

The landing repository is containment, not proof that the content is safe.
Host Git still parses untrusted pack/object data, so maintained Git, fsck,
atomic ref updates, resource limits, and disabled hooks/maintenance remain
required. The per-sandbox repository also bounds disk usage and makes cleanup
independent; a shared global object pool or alternates would couple sessions
and is deferred.

## Changed-Only Publication

At sandbox creation, the host records a bounded manifest of the branch refs
copied into the sandbox:

```text
refs/heads/main       -> <seed-main-oid>
refs/heads/release    -> <seed-release-oid>
```

This manifest is the comparison baseline. The host's current refs are not the
baseline because the host may advance independently while the sandbox is
running. If sandbox `main` remains at its seed commit while host `main` moves,
the sandbox has produced no `main` result and must not publish the stale tip.

Before creating or updating a landing repository, the host asks the sandbox
remote to advertise only `refs/heads/*` using Git's read-only ref-discovery
protocol. It compares branch names and commit IDs without transferring pack
objects:

- Same branch name and same seed commit ID: unchanged; do not fetch or publish.
- Seeded branch with a different commit ID: changed, including rewinds or
  force-updates; fetch into the sandbox namespace.
- New branch name: publish only when its tip contains committed history not
  already reachable from the union of seeded refs. A new name that merely
  aliases existing seed history contains no new sandbox result and is omitted.
- Seeded branch missing from the guest: do not delete or mutate any host branch.
  Branch-deletion publication is out of scope for the first version.

If no changed branches remain, LibreSBX reports "no committed sandbox changes"
and does not create a landing repository, or removes an empty provisional one.
If candidates exist, it creates the bare landing repository and fetches only
those concrete refs. The imported tips are verified against the advertised
selection before publication. Ref advertisement is an optimization, not a
trust decision: all fetched data still passes the untrusted-import checks.

The published sandbox namespace is the current changed set, not an append-only
history. If a previously published branch returns exactly to its seed tip, or
is removed in the guest, its sandbox remote-tracking ref is atomically pruned.
This never deletes a host local branch. If pruning leaves the changed set empty,
the per-sandbox landing repository may be discarded.

This produces the intended quiet UX: an untouched sandbox adds no remote refs;
changing sandbox `main` creates `sbx-<session>/main`; creating meaningful topic
branches creates only those corresponding remote refs.

## Return-Path Options

### A. Writable bare repository mounted into the guest

The guest clones from and pushes to a host bare repository through the shared
filesystem.

- Familiar UX and little orchestration.
- Rejected as the security boundary: the guest receives arbitrary filesystem
  mutation authority over Git control data, not only `git push` semantics.

### B. Fetch-only `git-upload-pack` over Microsandbox stream (recommendation)

The host configures a session-scoped remote whose host-owned transport runs
`git-upload-pack` inside the sandbox over `sbx exec --stream`. Git incrementally
fetches each preflight-classified changed guest branch into
`refs/remotes/sbx-<session>/*`.

- This is the ordinary untrusted-remote model and supports repeated `git fetch`
  without copying the repository or manufacturing a new artifact every time.
- It reuses Git's smart protocol and the existing Microsandbox execution
  stream; no daemon, shared bare repository, or custom synchronization protocol
  is introduced.
- It is conditional on a byte-clean stream test. The session remote becomes
  unavailable after the sandbox is destroyed, but the last fetched objects and
  remote-tracking refs remain local.

### C. Host-owned `git receive-pack` endpoint

The guest pushes over a narrow protocol to a host process that owns the bare
repository and enforces an allowed ref namespace.

- Preserves literal `git push` UX and lets Git validate the incoming pack.
- Requires a reachable transport, process lifecycle, authorization, timeout,
  and failure recovery. A resident service is not justified for the first
  version.

### D. Private directory copy plus multi-branch Git bundle return (fallback)

Microsandbox privately copies the selected project directory into the guest.
The guest commits normally. After the workload, the host controller uses
`sbx exec` to export all guest local branches as a standard Git bundle and
`sbx cp` to retrieve that one untrusted artifact. The host fetches it using the
same remote-tracking refspec.

- Uses off-the-shelf Git formats and commands with no shared mutable repository
  and no service lifecycle.
- Avoids rebuilding the input repository as a seed bundle and works even if
  the exec stream cannot carry Git protocol traffic.
- Adds pack creation, copy, temporary-artifact, and cleanup steps to every
  refresh, so it is the fallback rather than the default connection.

### E. Push to an external Git host

Give the guest a credential and push a branch to GitHub or another remote.

- Familiar collaboration model.
- Adds credential exfiltration, remote-ref authority, network dependence, and
  provider policy. Defer unless local bundle import proves insufficient.

## Simplicity Gate

- **Simplest complete design:** fixed control-path masks for live mode, plus an
  optional Microsandbox private-directory-copy mode exposed as a fetch-only
  Git remote. Ref discovery selects only branch tips that differ from the seed
  manifest, then concrete refspecs map those branches into a per-sandbox
  host-owned bare landing repository; promotion to the original repo is
  explicit.
- **Justified durable state:** remote-tracking refs and fetched objects are the
  normal Git state needed so the user can inspect every committed branch using
  ordinary Git tools. A per-sandbox bare repo is justified by the requested
  separation from the original host object database; no additional
  synchronization database is needed. The only extra metadata is a bounded
  seed-ref manifest required to distinguish sandbox output from copied input.
- **Deferred:** receive-pack service, remote credentials, object caches,
  bidirectional reconciliation, automatic merges, configurable mask grammars,
  periodic background fetching, and import of non-branch refs.
- **Rejected complexity:** a raw shared bare repo appears simpler but fails the
  threat model because filesystem write authority is broader than push
  authority.

## Decisions Captured

- Masking is useful defense-in-depth but not the complete containment story.
- Private mode must not expose host Git metadata read-write.
- KVM launches inside a supported Git worktree default to private Git mode;
  non-Git launches retain live writable compatibility behavior with a warning,
  and `--live-workspace` is the explicit Git-mode opt-out.
- Git-like but broken or unsupported repositories fail closed instead of
  silently falling back to a live writable mount.
- Nested launches isolate the discovered repository root and preserve the
  relative launch directory inside the guest.
- A commit is the return boundary; arbitrary guest working-tree state does not
  become host working-tree state automatically.
- The host owns result extraction through the Microsandbox management plane;
  the guest agent neither pushes to nor receives a path into a host repository.
- Every current guest `refs/heads/*` ref maps only to
  `refs/remotes/sbx-<session>/*`; no guest ref updates a host local branch.
- Automatic ingestion targets a host-created bare landing repository, never the
  user's original repository; promotion out of it is explicit.
- Branch publication is changed-only relative to the immutable creation-time
  seed manifest, never relative to the host's later-moving branch tips.
- Ref advertisement precedes pack transfer; when no committed branch changed,
  no guest pack is fetched and no empty landing repository is retained.
- Existing seeded branches publish any tip-OID change, including rewinds; new
  branch names publish only when they introduce committed history not already
  reachable from the seed.
- The landing namespace mirrors the current changed set: refs returning to the
  seed or disappearing from the guest are pruned only from that sandbox
  namespace, and an empty landing repository is disposable.
- Tags and all other semantic or internal ref namespaces are excluded by
  default; `--mirror` is never used.
- Host import never updates the checked-out branch or runs returned code.
- Host fetch disables hooks, automatic tags, and recursive submodule fetching;
  it does not write `FETCH_HEAD` or run automatic maintenance.
- Sync is available on demand and is attempted automatically after each
  foreground guest command; remote-tracking refs represent the last successful
  fetch rather than shared live state.
- No guest-writable `.git` directory, subdirectory, object store, or ref store
  is mounted into the host repository for real-time visibility.

## Open Decisions

1. **Seed confidentiality:** the current recommendation copies the selected
   working directory, including dirty, untracked, and ignored files. Is that
   intended, or must private mode exclude ignored/untracked files to avoid
   disclosing local secrets to the guest?
2. **Session lifetime:** after the final successful fetch, should LibreSBX keep
   the landing repository until explicit removal, or apply a documented
   retention policy after all desired refs have been promoted?
3. **Linked-worktree seeding:** should the first version materialize linked
   worktrees/submodules as standalone private repositories, or fail closed and
   require `--live-workspace` until that shape is supported?

## Risks and Constraints

- Git objects can contain hostile filenames, symlinks, and control files. Host
  import must not check them out or execute hooks; review occurs before merge.
- Fetch is an untrusted parser boundary. Use a maintained host Git, object
  verification, atomic ref updates, no automatic tags/submodules, and bounded
  bytes, refs, disk, CPU, and time.
- A host-side remote transport must be generated from validated session IDs and
  fixed argv; guest data must never become a shell command or host Git config.
- Comparing with current host refs instead of the creation-time seed would
  misclassify independent host movement as sandbox output; the seed manifest is
  immutable for the sandbox lifetime.
- Guest refs may change between advertisement and fetch during a live sync.
  Final publication must validate the fetched tips, and final sync should occur
  after the foreground workload stops; periodic live sync remains best-effort
  remote semantics.
- Repository detection errors must not become a downgrade oracle that turns a
  repository-like directory into a live writable mount.
- Copying a nested repository root may broaden guest read access relative to a
  subdirectory launch; dry-run and startup reporting must make that boundary
  explicit.
- A valid commit is authenticated only by its content hash, not by a trusted
  author. It remains untrusted guest output.
- Masking directories can break legitimate guest-side project configuration;
  the UX needs a clear diagnostic rather than silent absence.
- Sharing credentials for network access remains a separate exfiltration risk
  and is not solved by the Git return path.
- Copying a dirty host workspace deliberately exposes its untracked and ignored
  files to the guest; that confidentiality trade-off must be explicit even
  though the copy remains isolated from guest-to-host writes.

## Criteria Seed

- [ ] In live mode, a guest cannot modify each enumerated host control path, and
  dry-run names every applied mask.
- [ ] In private mode, changing the guest working tree, Git config, hooks, refs,
  index, or objects cannot change the original host repository.
- [ ] A supported Git worktree automatically selects private mode; a non-Git
  directory retains live writable behavior with a clear warning; and
  `--live-workspace` explicitly opts a Git worktree out.
- [ ] Git discovery/preparation errors and unsupported Git repository shapes
  fail closed rather than silently selecting live writable behavior.
- [ ] A nested launch reports and isolates the discovered repository root while
  preserving the launch subdirectory as the guest working directory.
- [ ] Only guest-local branches whose tip differs from the immutable seed
  manifest are imported into matching `refs/remotes/sbx-<session>/*` refs in a
  per-sandbox host-owned bare landing repository.
- [ ] Ref discovery transfers no pack objects; when every advertised branch
  matches the seed manifest, no landing repo is retained and no sandbox remote
  refs appear.
- [ ] Independent movement of a host branch after sandbox creation does not
  cause the unchanged sandbox copy of that branch to be published.
- [ ] A previously published sandbox ref is pruned when it returns to its seed
  tip or disappears, and the landing repository is discardable when no changed
  sandbox refs remain.
- [ ] Repeated fetches update and prune only that sandbox's remote-tracking
  namespace, including guest force-updates, without changing host local refs.
- [ ] Users can sync a running persistent sandbox on demand, and every
  foreground command completion attempts a final atomic sync even after a
  nonzero guest exit.
- [ ] A failed sync preserves the last successful sandbox refs and leaves the
  persistent sandbox recoverable; no partial ref update is visible.
- [ ] Host Git never consumes guest branches through a guest-writable shared
  `.git` directory, object store, or ref store.
- [ ] Automatic ingestion does not add guest objects or refs to the original
  host repository; promoting a selected landed ref is an explicit Git action.
- [ ] Tags, notes, replacement refs, stashes, guest remotes, pseudo-refs,
  dangling commits, and uncommitted state are not imported automatically.
- [ ] Import disables hooks and automatic maintenance and performs no checkout,
  current-branch update, `FETCH_HEAD` write, or working-tree mutation.
- [ ] The user can review the returned diff and explicitly merge/cherry-pick or
  discard it using normal Git.
- [ ] Malformed protocol or bundle data, unexpected refs, missing objects, and
  interrupted imports fail without partially changing existing sandbox refs.

## Wish Readiness

WRS: ████████░░ 80/100

Problem ✅ | Scope ✅ | Decisions ░ | Risks ✅ | Criteria ✅
