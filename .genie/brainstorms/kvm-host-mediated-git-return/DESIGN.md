# Design: Git-aware private KVM workspaces with host-mediated return

| Field | Value |
|-------|-------|
| **Slug** | `kvm-host-mediated-git-return` |
| **Date** | 2026-07-18 |
| **WRS** | 100/100 |

<!-- Sections cover the five WRS dimensions plus the chosen approach. -->

## Problem

LibreSBX currently gives the guest a live writable project mount, allowing
untrusted guest code to alter host-consumed MCP/configuration files, agent
settings, or Git hooks. Git repositories provide a natural boundary for a
private guest workspace and a standard, reviewable return path without granting
the guest write access to the host checkout.

## Scope

### IN
- Detect Git worktree context before KVM workspace projection and default
  supported repositories to private-copy mode.
- Preserve the current live writable behavior for non-Git directories, with a
  warning, and provide an explicit `--live-workspace` opt-out for Git users.
- Apply the fixed known control-plane masks in live mode as defense in depth.
- Capture a creation-time branch/OID seed manifest for each private sandbox.
- Discover guest branch tips with `ls-remote`, fetch only branches changed from
  the seed into a host-owned per-sandbox bare landing repository, and expose
  them under `refs/remotes/sbx-<session>/*`.
- Automatically attempt final synchronization after foreground commands and
  support on-demand synchronization while the runtime permits a concurrent
  stream.
- Keep original host refs, working tree, Git config, hooks, and object database
  untouched until explicit promotion/review.

### OUT
- No automatic merge, cherry-pick, checkout, or working-tree update.
- No guest-writable host bare repository, shared Git object store, alternates,
  refs directory, or `.git` subtree.
- No import of tags, notes, replacement refs, stashes, guest remotes,
  pseudo-refs, dangling commits, or uncommitted state.
- No continuous background polling in the first version; defer until measured
  latency demand justifies a lifecycle process.
- No bubblewrap workspace-policy change in this KVM-focused wish.
- No support for linked worktrees/submodules whose Git metadata lives outside
  the copied root; fail closed and require the explicit live override until a
  standalone materialization design is approved.
- No custom VCS, artifact format, resident Git daemon, external Git service, or
  bespoke VM/filesystem machinery.

## Approach

Use Microsandbox's existing private directory-copy behavior for a Git worktree.
The guest receives a private copy of the repository root and starts in the
relative launch directory; the host records branch tips at creation time. A
host-owned transport runs `git-upload-pack` inside the sandbox through
`msb exec --quiet --stream`, preserving Git's bidirectional packet stream
without a guest-to-host path or network listener.

On sync, host Git first performs ref discovery (`ls-remote --heads`) and
compares advertised branch OIDs with the immutable seed manifest. Existing
branches with changed tips and new branches containing commits not reachable
from seed history are candidates. If there are none, no landing repository is
retained. Otherwise, LibreSBX creates a host-owned bare landing repository,
fetches only concrete candidate refs, and maps them to
`refs/remotes/sbx-<session>/*`. Existing seeded branches that rewind count as
changed; branches returning to seed are pruned from the sandbox namespace.

Users inspect the landing repository with normal Git and explicitly promote
selected refs into the original checkout. The original repository is never
the automatic fetch target.

The alternatives rejected were: a live writable project mount (the original
guest-to-host persistence flaw), a shared writable bare repository (raw Git
control-plane authority), copying `.git` back (config/hooks/lock/alternates
leakage and inconsistent state), guest-side push/receive-pack (unnecessary
service lifecycle), and seed/result bundles as the primary transport (extra
pack/copy lifecycle when the standard upload-pack stream is available). A
multi-branch bundle remains a fallback if the runtime stream is not byte-clean.

## Simplicity Case

- **Simplest complete design:** Git-aware private copy plus one heads-only,
  changed-only fetch into one per-sandbox bare landing repo. Non-Git paths keep
  the existing live behavior; Git users can explicitly opt out.
- **Added machinery:** Git worktree discovery and the seed manifest are needed
  to choose the mode and distinguish copied input from guest output. Ref
  discovery avoids pack transfer when no branch changed. A per-sandbox bare
  repo is justified by the requested safe host landing area and prevents
  untrusted objects entering the original repo before review. The final-sync
  hook is needed to avoid losing commits when a command exits.
- **Deferred until measured:** periodic polling requires evidence that users
  need branch visibility during long-running commands; linked-worktree
  materialization requires evidence that fail-closed handling is insufficient;
  immutable sync generations require evidence that current changed-set refs do
  not provide enough recovery.
- **Complexity removed:** no shared mutable Git state, push service, custom
  protocol, merge automation, global object pool, tag/ref mirror, or recovery
  database.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Git worktrees default to private mode in KVM; non-Git paths retain live compatibility mode. | Git supplies a commit/ref boundary; non-Git paths lack an equivalent return model. |
| 2 | `--live-workspace` is an explicit Git opt-out. | Restoring a host write channel must be visible and deliberate. |
| 3 | Broken or unsupported Git shapes fail closed. | Detection failure must not be a downgrade oracle to live writes. |
| 4 | Compare guest refs to a creation-time seed manifest, not current host refs. | Host branches may advance independently while the sandbox runs. |
| 5 | Import only changed `refs/heads/*` into a per-sandbox bare landing repo. | Keeps the host quiet, avoids unnecessary packs, and isolates untrusted objects. |
| 6 | Use upload-pack over streaming exec; bundles are fallback. | Standard Git incremental transport avoids a new service and artifact lifecycle. |
| 7 | Final sync is automatic; periodic polling is deferred. | Final command completion is a concrete loss boundary; continuous polling is not yet evidenced. |
| 8 | No automatic promotion into the original checkout. | Review and merge remain explicit host decisions. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Git parses untrusted pack/object data. | High | Maintained Git, fsck/object verification, atomic refs, disabled hooks/maintenance, and resource limits. |
| 2 | Dirty/untracked/ignored files copied into private mode may contain secrets. | High | State the boundary in dry-run/docs; add clean-seed mode only as a separately justified follow-up. |
| 3 | Ref tips can change between discovery and fetch. | Medium | Final sync after foreground exit, bounded retries/validation, and never promote automatically. |
| 4 | Nested launch copies the repository root, broadening guest read scope. | Medium | Report root and guest cwd; make scope explicit in dry-run. |
| 5 | Linked worktree metadata points outside the copied root. | High | Detect and fail closed; do not follow host Git pointers from the guest. |
| 6 | Runtime stream may add banners or fail concurrent exec. | Medium | Narrow byte-clean/concurrency compatibility tests; use multi-branch bundle fallback for transport failure. |
| 7 | Guest can force-update/delete branches. | Low | Allow updates only in sandbox namespace; prune only sandbox refs; never mutate host refs. |

## Success Criteria

- [ ] A normal KVM launch from a Git worktree selects private mode; the original
  worktree and `.git` metadata remain unchanged after guest writes.
- [ ] A non-Git launch selects live compatibility mode with a warning, and
  `--live-workspace` selects it explicitly inside Git; mode affects sandbox
  identity.
- [ ] Git discovery or preparation failures and unsupported linked-worktree
  shapes fail closed without silently selecting live mode.
- [ ] Dry-run reports detected repository root, guest relative cwd, mode, and
  applied masks.
- [ ] Creation records seeded branch names/OIDs and does not compare against
  later-moving host refs.
- [ ] Ref discovery transfers no pack when all guest branches match the seed;
  no landing repo or sandbox remote refs remain in that case.
- [ ] Only changed/new deterministic guest branches are fetched into
  `refs/remotes/sbx-<session>/*`; existing heads publish any OID change, while
  a new head publishes only when `git rev-list <tip> --not <all-seed-heads>`
  returns at least one commit.
- [ ] Existing branch rewinds are imported; branches returning to seed or
  disappearing are pruned only from the sandbox namespace.
- [ ] Automatic final sync runs after successful and failed foreground guest
  commands; failed sync preserves the sandbox and last good landing state.
- [ ] On-demand sync works when concurrent streaming exec is supported; the
  byte stream carries Git protocol data without TTY translation or banners.
- [ ] Landing fetch uses `--no-write-fetch-head`, `--no-tags`,
  `--no-recurse-submodules`, disabled hooks/maintenance, and never updates
  original local branches, working tree, tags, replacement refs, notes, stash,
  or guest remotes.
- [ ] User can inspect landed refs with normal Git and explicitly promote a
  selected ref; no code is checked out or merged automatically.

## Next Step

After an independent design review returns SHIP, persist the evidence below and verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `db7155f3d8bdf74b95992bd230ab52dcd42ab6f4c9fafe13e3da979d44b8e6c6`
- **Reviewer:** /root/design_review_git_return
- **Reviewed at:** 2026-07-18T10:24:11.000Z
<!-- genie-design-review:end -->
