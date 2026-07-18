# Design: Git-aware private KVM workspaces with host-mediated return

| Field | Value |
|-------|-------|
| **Slug** | `kvm-host-mediated-git-return` |
| **Date** | 2026-07-18 |
| **WRS** | 100/100 |

## Problem

LibreSBX currently gives a KVM guest a live writable project mount. Untrusted
guest code can therefore alter files the host later invokes as control plane:
Git hooks/config, MCP declarations, agent settings, editor tasks, or any other
project-local executable configuration. A Git repository supplies a conventional
commit/ref boundary that lets the guest work privately and lets the host recover
reviewable results without sharing mutable Git state.

## Chosen Architecture

For a supported Git worktree, copy the repository root into Microsandbox with
the runtime's existing private `--copy-dir` primitive and preserve the relative
launch cwd. Capture an immutable host seed snapshot and manifest before allowing
templates or the workload to run. The persistent guest is a creation snapshot;
later host changes do not flow into it.

For return, treat the guest as an untrusted Git remote. A generated
`git-remote-ext` endpoint runs one fixed LibreSBX byte proxy, which launches
`msb exec --quiet --stream ... -- /usr/bin/git-upload-pack <guest-root>`. The
host first advertises `refs/heads/*`. It creates a disposable bare staging
repository, fetches every immutable seed head locally into an internal namespace,
then fetches only provisional guest candidates. This produces one standard Git
object view without alternates. It rechecks the advertised snapshot and classifies
branch reachability locally against the staged seed graph.

The persistent bare landing is not the fetch target. After staging validation,
LibreSBX performs a local `git push --atomic` of the complete desired changed set
into `refs/remotes/sbx-<session>/*`, with explicit deletions and force updates.
`git-receive-pack` provides the quarantine boundary that fetch lacks. Any failure
discards staging and leaves the prior landing ref namespace unchanged;
fsck-rejected objects do not migrate, although a late receive failure may leave
validated objects unreachable.

The original checkout is never an automatic transport target. Users inspect the
separate landing repo and explicitly fetch a selected sandbox ref when ready.

For paths proven not to be Git worktrees, keep today's live writable behavior
with a warning. `--live-workspace` explicitly opts a Git worktree into the same
unsafe mode. A fixed typed denylist is overlaid read-only as defense in depth,
without claiming that arbitrary host-invoked project files are safe.

## Why This Is the Smallest Complete Design

- Microsandbox already supplies the private directory copy and byte-faithful
  full-duplex stream; no new VM, filesystem, daemon, or bundle path is needed.
- `git-upload-pack`, `git-remote-ext`, a disposable bare repo, and local atomic
  push are standard Git pieces. The only adapter is a bounded transparent byte
  proxy between Git and `msb`.
- A retained seed graph is necessary because an OID advertisement cannot prove
  that a new branch is merely an alias of seed history.
- Staging is necessary because Git fetch does not quarantine rejected objects.
- A separate landing is necessary to keep untrusted objects and refs out of the
  original repository until explicit promotion.
- One `git_return.py` module owns Git discovery, state, transport, classification,
  and publication. `microsandbox_backend.py` stays a thin runtime adapter.

Deferred: background polling, bidirectional host-to-guest refresh, private mode
for linked worktrees, shallow/partial repos, and submodules, tags/non-head refs,
cross-sandbox object pools, immutable result generations, bundle transport,
persistent live policy, and automatic promotion.

## Official Git Semantics Used

This design targets the installed Git 2.43 command surface and was checked
against the matching official manuals.

1. `ls-remote --heads --refs` returns `<oid><TAB><ref>` advertisements; it
   does not provide objects needed for graph traversal.
2. Fetch refspecs map source refs to destination refs. Pruning follows those
   refspecs, so changed-only candidate refspecs cannot also reconcile every stale
   sandbox ref.
3. `fetch --atomic` makes the fetch's ref changes atomic, but `fetch.fsckObjects`
   is not quarantined and can leave rejected objects in the target object store.
4. `push --atomic` requests all-or-none receive-side ref updates. Receive-pack
   runs incoming objects in quarantine before promotion.
5. Remote-ext connects Git's smart protocol to an external command over stdin and
   stdout. Git classifies `ext` as dangerous, so it is enabled only on generated
   invocations.
6. Bare means no working tree, not no config/hooks. Empty templates, disabled
   hooks, sanitized inherited config, and ownership validation remain required.
7. SHA-1 and SHA-256 repositories cannot interoperate; every generated repository
   uses the discovered source object format.

References:

- https://git-scm.com/docs/git-fetch/2.43.0
- https://git-scm.com/docs/git-ls-remote/2.43.0
- https://git-scm.com/docs/git-remote-ext/2.43.0
- https://git-scm.com/docs/git-upload-pack/2.43.0
- https://git-scm.com/docs/git-push/2.43.0
- https://git-scm.com/docs/git-receive-pack/2.43.0
- https://git-scm.com/docs/git-config/2.43.0
- https://git-scm.com/docs/git-init/2.43.0
- https://git-scm.com/docs/git-check-ref-format/2.43.0
- https://git-scm.com/docs/gitrepository-layout/2.43.0

## Repository Compatibility Boundary

V1 supports a conventional complete worktree with a real in-root `.git`
directory, no shallow or partial/promisor boundary, no gitlinks/submodules, no
external common or object directory, and no alternates. Local config must contain
no `extensions.partialClone`, promisor remote, or partial-clone filter, and the
complete-object integrity check must not tolerate promised missing objects. Git
discovery and realpaths must remain inside the copied root. The source format may
be SHA-1 or SHA-256 and is recorded.

A resolved HEAD commit is retained as an immutable internal seed root even when
HEAD is detached; an unborn repository may have no HEAD root. New-head
reachability excludes all seed branch tips plus this HEAD root, so an unchanged
branch alias of a detached creation commit is suppressed while a descendant
commit is returned.

These checks define private-copy eligibility, not worktree recognition for the
explicit live fallback. With `--live-workspace`, discovery stops after Git
reports a contained non-bare worktree root. Recognizable linked, shallow,
partial/promisor, gitlink, alternate, and external-metadata worktrees can
therefore run live without satisfying private checks; genuinely broken or
ambiguous Git discovery remains an error.

Private discovery is revalidated immediately before copy. Host seed refs are checked for
stability across materialization, and the private guest copy is integrity-checked
before any workload. A guest image must contain compatible Git and an absolute
upload-pack executable. Unsupported or ambiguous shapes fail closed with an
actionable live-mode compatibility message.

Microsandbox must preserve rather than dereference ordinary source symlinks. A
runtime test with an outside-root target is a release gate; inability to prove the
contract blocks private mode rather than risking host disclosure.

## State Model

Host state lives under a private XDG state root:

```text
.../libresbx/
  sandboxes/<identity>/<generation>/
    manifest.json
    seed.git/
    locks/
    tmp/
  landings/<session-id>/
    manifest.json
    landing.git/     # absent while the current result set is empty
```

The root, active generation, and landing session directories are `0700`; files are
`0600`. The active manifest is fsync/rename atomic and binds a random
generation/session token to managed Microsandbox labels. It records the immutable
source/guest paths, relative cwd, object format, seed heads/roots, and landing
namespace. Every reuse or mutation validates `lstat`, uid, modes, non-symlink
components, ownership marker, and matching runtime labels.

The state and landing roots must be outside the source repo and every guest-writable
projection. Cleanup can remove only a validated generation/session directory.
Managed removal deletes active seed/tmp state but freezes and retains a non-empty
landing session; the printed landing path remains valid. A new sandbox gets a new
session ID and never overwrites an older landing. External/native removal leaves
stale active state that is detected; guarded recovery preserves its last-good
non-empty landing before a later fresh creation and never silently rebinds it.

`seed.git` is an independent host-only seed graph without alternates. The guest
cannot access it. Its immutable refs include branch tips and the resolved HEAD
root. It remains for the sandbox lifetime so new-head reachability is deterministic
even if the original repository advances and prunes old objects.

## Live Mask Model

V1 masks these workspace-relative paths:

- Files: `.mcp.json`, `.git/config`, `.git/config.worktree`
- Directories: `.git/hooks`, `.codex`, `.claude`, `.cursor`, `.warp`, `.vscode`

After the live root mount, a typed nested read-only mount covers each denylisted
target that already exists with its expected type. Absent targets are skipped
without creating host placeholders and are explicitly reported as unprotected;
guest code may create them through the live mount. Symlinked destinations or
ancestors and wrong-typed existing targets are rejected. The runtime must report
exactly one matching read-only bind for every active mask or launch fails rather
than reporting false protection. Dry-run and the live warning enumerate skipped
absent entries separately from active masks.

This is deliberately a denylist. It cannot protect against `.envrc`, task/build
files, tool installers, generated binaries, or other future host consumers. Live
mode remains explicitly unsafe.

## Synchronization Flow

```text
validated manifest + managed sandbox
              |
              v
 bounded ls-remote --heads --refs advertisement
              |
    exact seed set? ---- yes ----> no pack; remove absent landing
              |
              no
              v
 disposable staging.git
 local-fetch seed branches + internal HEAD root into refs/libresbx/seed/*
 guest-fetch provisional heads via remote-ext/msb/upload-pack
              |
 stable re-advertisement + strict fsck + resource limits
              |
 host rev-list against immutable seed.git
              |
 complete desired changed ref set
              |
 local git push --atomic (receive quarantine)
              |
 landing.git:refs/remotes/sbx-<session>/*
```

Existing seeded branch names publish any changed OID, including rewinds. New
names publish only when their tip reaches at least one commit outside the union of
all seed roots (branch tips plus resolved HEAD). Deleted branches and branches
returned to seed are explicit receive-side deletions. If the final desired set is
empty, the active session landing directory is removed.

All advertised refs require exact heads prefix, full-format OIDs, ref-format
validation, and bounded count/name/output. Staging first fetches all trusted seed
heads locally into `refs/libresbx/seed/*`, then guest candidates into
`refs/libresbx/staging/*`; `rev-list` therefore sees both graphs in one repository.
The proxy is binary, shell-free, fixed-argv, absolute-path, stderr-separated, and
subject to wall, idle, byte, CPU, memory/file, and cleanup limits. Git runs with no
system/global config, an empty template, disabled hooks/maintenance/submodules/
tags/FETCH_HEAD, and explicit fsck settings. Public limit tuning is deferred.

Publication is an atomic delta: landing refs already validated at the desired OID
need no push and no staging object hydration. Every new or updated desired ref is
present in staging, and every stale landing ref is an explicit deletion in the
same atomic push.

Discovery and fetch are separate protocol sessions, so the guest can race them.
After fetching, re-advertise and require the relevant snapshot to match the fetched
tips. Retry a disposable attempt once; persistent churn fails without publication.

## Lifecycle

- `sbx sync SELECTOR` syncs on demand and prints the landing path plus commands.
- Managed `run` and `exec` sync after success or failure.
- Managed `stop` syncs first; managed `rm` starts if required, syncs, then removes.
  A sync failure refuses destructive lifecycle actions. Successful removal freezes
  and retains a non-empty landing, then removes only active seed/tmp state.
- If workload and sync both fail, the workload status wins and sync is reported.
  If only sync fails, the command returns infrastructure failure.
- A stopped sandbox is temporarily started for explicit sync and restored stopped.
- Native `msb` lifecycle commands are documented bypasses.
- Reuse keeps the old private snapshot. Refresh is `sync`, managed remove, relaunch;
  the relaunch uses a new session and preserves the prior landing.

Landing refs exist only in the landing repository. The CLI never claims they are
already visible from the original repo. Promotion is a user-issued explicit fetch
of one `refs/remotes/sbx-<session>/<branch>` ref.

## Security Boundaries

| Boundary | Control |
|----------|---------|
| Guest workspace -> original checkout | Private copy; no writable host projection in Git mode. |
| Guest Git server -> host parser | Fixed upload-pack endpoint, bounded byte proxy, disposable staging. |
| Advertised names -> host refs/argv | Exact prefix/OID/ref validation; no shell; manifest-derived endpoints. |
| Fetched objects -> persistent landing | Strict validation, receive-pack quarantine, atomic push. |
| Landing -> original repo | Separate object/ref store; no automatic checkout or promotion. |
| Guest -> host state | 0700 non-overlapping state, generation labels, lstat/uid/mode checks. |
| Live workspace -> existing known control plane | Exact typed denylist masks plus explicit skipped-absent risk and unsafe warning. |

Known residual risks: Git's parser remains an attack surface; the guest sees all
dirty/ignored files copied from the repository root; live mode can persist through
unlisted files; current writable agent-login projections are a separate existing
credential boundary; a first changed publication may transfer full history.

## Success Criteria

- Supported Git roots run from a private persistent snapshot and cannot write the
  original worktree or `.git`.
- Private state, seed graph, generation binding, and guarded cleanup survive
  reconnects without stale/corrupt rebinding; non-empty landings survive managed
  removal and later relaunch under unique session IDs.
- Non-Git and explicit live behavior is compatible, warned, identity-distinct,
  and masks every existing exact-typed denylist target without host mutation;
  absent targets are skipped and truthfully listed as unprotected.
- Exact seed state causes no pack/landing; changed/current heads alone appear in
  the landing namespace; aliases, returns-to-seed, and deletions do not.
- Races, malformed objects, excessive streams, and failed publication preserve
  the last-good landing ref namespace and sandbox; fsck-rejected objects remain in
  disposable/quarantined storage and do not migrate.
- Receive quarantine and atomic push reconcile all sandbox refs or none.
- `sync`, run/exec finalization, stop, and rm enforce the documented loss boundary.
- Users receive truthful landing inspection/promotion guidance; the original repo
  remains unchanged until their explicit Git command.
- Full repository tests, runtime copy/mask contracts, docs, and architecture gates
  pass from a green committed baseline.

## Next Step

Run an independent design review against this revision, persist new bounded design
evidence, then re-run the wish plan review before execution.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `1987cd958082c563aba576e73183088faf0581310f19e932e6ae9d215036941d`
- **Reviewer:** /root/git_return_final_review
- **Reviewed at:** 2026-07-18T16:28:57.000Z
<!-- genie-design-review:end -->
