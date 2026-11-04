# Agent Guidance

## Scope discipline

Keep implementations close to the feature the user actually requested. Prefer
the simplest conventional design that satisfies the stated threat model and
user experience.

At handoff, all completed repository changes must either be committed or the
final response must state clearly that they remain uncommitted. Never leave the
Git state implicit. When changes are committed, identify each commit with both
its commit ID and subject, for example `abc1234 commit subject`.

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

## Documentation

Explain features in terms of their user-visible benefits and behavior. Describe
an implementation mechanism only when readers need to understand it to obtain
the benefit or use the feature correctly.

Prefer clarity and readability over exhaustive precision and completeness.
Optimize for the common reader's path and reduce mental transaction costs
without condescension. Calibrate technical detail to the expected audience's
expertise.

## Project threat model

Unless a feature explicitly defines a different boundary, LibreSBX treats the
guest runtime, guest filesystem and processes, and all guest-provided data as
untrusted. Guest-provided data includes a guest Git repository and its objects,
refs, and names, as well as command output and diagnostics returned to the host.

LibreSBX treats its host process, the host operating system and runtime, and
host-side tools as trusted. The host source repository and host-user-controlled
state are also trusted, including `.git/config`, `.git/config.worktree`, the
host environment, and LibreSBX configuration. Trusted state can still be
invalid or cause an operation to fail; handle that as an ordinary operational
error, not as an adversarial sandbox boundary. Do not add scans, policy engines,
or other security machinery to defend against trusted host state.

Explicit writable exposure changes the boundary for the exposed path. For
example, `--disable-git-isolation` and writable host binds intentionally let the
guest modify host state. Treat that as a user-authorized capability, keep it
explicit, and do not silently enable or broaden it.

Validate data and constrain effects where they cross from the untrusted guest
to the trusted host, in proportion to the actual risk. Prefer trusted host
tools and off-the-shelf isolation or validation primitives over bespoke
infrastructure. Inspecting host Git remotes or ref destinations to choose a
clear, collision-free namespace is ordinary UX discovery, not a security scan.

Wishes, plans, and reviews must not silently broaden this threat model. If a
proposal needs to treat another actor or host-controlled input as adversarial,
identify the new attacker and changed trust boundary explicitly and obtain a
user decision before adding requirements or implementation for it.

For the KVM backend specifically, use a configurable off-the-shelf bootable
image cached by digest. Do not build Ubuntu from individual packages or add
custom repository rollback machinery as part of the KVM engine.

The KVM backend is a thin adapter to the open-source Microsandbox runtime.
Do not reintroduce Docker Sandbox/SBX, Kata, a custom VMM/controller, or
home-grown kernel and root-filesystem machinery unless the user explicitly
reopens that architectural decision.

Preserve image ownership by avoiding redundant `msb create --mkdir PATH`
arguments and pre-boot `--copy-file` destinations inside image-owned
directories. Using `--mkdir` for an existing path such as
`/home/agent/.codex` can change `/home/agent` to root ownership even while the
leaf remains agent-owned; `--copy-file HOST:/home/agent/.codex/AGENTS.md` can
change both existing directories to root ownership. Post-create `msb copy`
preserves their ownership.

## Versioning

Use Semantic Versioning, with the `[project].version` value in
`pyproject.toml` as the single source of truth. For stable `1.x` and later
releases, increment MAJOR for incompatible changes, MINOR for backward-
compatible user-visible features, and PATCH for backward-compatible bug fixes.
While the project is on `0.x`, increment MINOR for either incompatible changes
or user-visible features, and PATCH for backward-compatible bug fixes.

Treat every `0.x` release as a pre-release. Until `1.0.0`, do not add legacy
compatibility paths, migrations, aliases, or fallback behavior unless the user
explicitly requests compatibility for a specific change. Prefer removing the
obsolete behavior and updating focused tests and documentation.

Temporarily defer version bumps to explicit release work while the project is
stabilizing. Feature, fix, incompatibility, test, refactor, and documentation
branches must not change `[project].version` or duplicate version claims merely
because they are user-visible. An explicitly requested release owns the single
version bump and updates package metadata, the man-page header, release
documentation, tags, and other version claims together. Continue to choose that
release version according to the Semantic Versioning rules above.

Versions must be valid PEP 440 package versions for PyPI. If a prerelease is
needed, use PEP 440 notation such as `1.2.0rc1`. Any release tag, title, or other
version claim must identify the same version as the package metadata.

## End-to-end command verification

Treat fixture and unit tests as supporting evidence, not as a substitute for
exercising the real CLI against an actual backend. Any change to a user-facing
command must be tested end to end through that command before handoff when the
required backend is available.

Keep verification proportional for minor CLI UI changes. For syntax aliases,
help text, formatting, or parser-only changes that preserve the backend request
and lifecycle behavior, run focused parser and command-contract tests plus a
local CLI smoke check. Do not run the full suite or a real-backend lifecycle
proof solely because the affected command is user-facing.

Always prioritize an end-to-end `run` check for launch, session, and lifecycle
changes. Exercise every command changed by the work, including its normal
success path and the relevant exit or failure path. For detachable-session
changes, verify a real run from launch through `sessions`, detach or reattach
when applicable, workload exit, and the final `sessions` result.

Any Microsandbox source, version, build, or installation change, and any
LibreSBX internal-mechanics change that can affect sandbox creation or reuse,
must pass at least one isolated real-backend lifecycle test before handoff.
Exercise the complete lifecycle through the public commands: create or first
run, list and inspect, exec or a subsequent run, stop, start or re-exec, remove,
and a final list proving cleanup. Test every command whose request or lifecycle
behavior changed. Use exact disposable resource names and isolated test state;
never target an active workload. Verify the selected `msb` executable and
version before and after the test so a build or SDK test cannot silently replace
the shared installation.

If the environment cannot run a required end-to-end check, state that gap
explicitly. Do not describe fixture coverage or a passing suite as equivalent
to real command verification.

## Local development workflow

`local` is the integration branch for completed local development. Keep `main`
tracking upstream; do not use it as the destination for local feature work.

Develop repository changes in a fresh dedicated external Git worktree based on
committed `local`, using Git directly:
`git worktree add -b <topic> <external-path> local`.
Inspect status, staged changes, and existing worktrees first. Do not copy,
stash, reset, or commit another session's uncommitted changes.

After the task's required checks pass, commit each concern on its topic branch
and integrate it into `local`. Prefer a fast-forward; when completed branches
diverge, preserve their commits with a reviewed merge and rerun affected checks.
Preserve unrelated staged and unstaged work in the main checkout. Do not leave
completed development stranded on feature branches or create a pull request
unless the user asks.

Before deleting an integrated topic branch, preserve its exact tip in an
annotated `archive/YYYY-MM-DD/<branch>` tag. Verify its commits are reachable
from `local` and its worktree is clean, then remove that task's worktree and
delete the topic branch. Leave active sessions and uncommitted work untouched;
archive those branches only after their work is completed and integrated.

This workflow applies to Genie lifecycle documents and implementation stages
as well as ordinary feature, fix, test, and documentation tasks.
