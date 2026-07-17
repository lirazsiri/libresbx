# Agent Guidance

## Scope discipline

Keep implementations close to the feature the user actually requested. Prefer
the simplest conventional design that satisfies the stated threat model and
user experience.

Before introducing a new subsystem, protocol, artifact format, package builder,
trust database, daemon, or recovery framework, stop and check whether an
off-the-shelf component or a smaller design already solves the requirement. Do
not turn integration work into infrastructure development without an explicit
user decision.

Treat feature creep as a correctness problem. During planning and after each
execution group, compare the work against the original request and remove
requirements that are merely interesting, theoretically stronger, or useful
for a possible future product. Security hardening must be proportional to the
actual trust boundary and must not silently replace a usable first version with
a bespoke platform.

For the KVM backend specifically, use a configurable off-the-shelf bootable
image cached by digest. Do not build Ubuntu from individual packages or add
custom repository rollback machinery as part of the KVM engine.

The KVM backend is a thin adapter to the open-source Microsandbox runtime.
Do not reintroduce Docker Sandbox/SBX, Kata, a custom VMM/controller, or
home-grown kernel and root-filesystem machinery unless the user explicitly
reopens that architectural decision.

## Genie worktree workflow

All repository-mutating work in progress managed by Genie must happen in a
dedicated external `git gtr` worktree. This includes lifecycle documents and
implementation work produced by brainstorm, wish, work, fix, docs, and related
stages. Read-only inspection, review, and status commands may run from `main`,
but Genie must not edit tracked files there while work is in progress.

Create a fresh topic branch from the current committed `main` with
`git gtr new <branch> --from-current --no-fetch --no-copy --yes`, then verify
it with both `git gtr list --porcelain` and `git worktree list --porcelain`.
Do not reuse another topic's worktree or copy uncommitted `main` state into the
new worktree. If the task depends on uncommitted changes, stop and get explicit
direction instead of stashing, resetting, or silently carrying them over.

After the work passes its required checks, commit it on the topic branch. If
local `main` advanced, rebase the topic branch onto it and rerun affected
checks, then fast-forward local `main`. Preserve unrelated `main` changes and
do not create a pull request unless the user explicitly asks for one.
