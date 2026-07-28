# Brainstorm: Extensible synchronization integrations

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

LibreSBX currently exposes Git exchange as the dedicated `git-sync` command,
but isolated sandboxes can also accumulate tool-specific state that users may
want to reconcile with trusted host state. Adding one command and bespoke
implementation per tool would create an endless collection of sync features.

## Current Direction

Replace the dedicated public `git-sync` concept with one `sync` lifecycle.
Git remains the built-in default synchronizer. Optional integrations may
participate through a small host-controlled extension boundary.

All extension configuration and executable selection must come from normal
LibreSBX user-level or project-level host configuration. LibreSBX must never
discover or execute a hook, plugin, or configuration file from the guest
workspace or current working tree. Guest-provided data remains untrusted.

## Repository Fit

LibreSBX already loads global configuration from
`$XDG_CONFIG_HOME/libresbx/config` and trusted project configuration from
`$XDG_CONFIG_HOME/libresbx/projects/<encoded-host-path>/config`, with the
project document overriding or extending the global document. It explicitly
ignores `.libresbx` in the current working directory. The extension should use
this existing `ConfigStore` rather than introduce another discovery location.
For sync hooks, both config documents and every lexical/canonical component in
their resolution chains must first be proven outside the recovered project and
guest-writable exposures, then read from validated stable descriptors with
canonical path-and-line provenance.

The current Git exchange already has a bounded orchestration path, selector
resolution, generation locking, truthful composite reporting, and lifecycle
failure precedence. General synchronization should extract and reuse that
orchestration rather than wrap `git-sync` in a second coordinator.

## Scope

### In

- A public `sbx sync [SELECTOR]` command.
- Existing committed Git exchange as the default built-in integration.
- A small, ordered synchronization integration boundary.
- User-level and project-level enablement through LibreSBX's existing trusted
  host configuration hierarchy.
- A way to support niche integrations such as Genie reconciliation without
  making Genie a built-in LibreSBX subsystem.
- Bounded input, output, time, and failure behavior at the guest-to-host trust
  boundary.

### Out

- Executable hooks or plugin definitions loaded from the current working tree,
  guest repository, guest filesystem, or guest Git objects.
- A plugin marketplace, package manager, daemon, event bus, or general workflow
  engine.
- Live shared writable mounts of host state into the guest.
- Automatic lifecycle-status decisions for tool-specific documents such as
  Genie `WISH.md`.
- Retaining a separate public `git-sync` compatibility alias while LibreSBX is
  pre-1.0, unless explicitly requested.

## Approaches

### A. Host executable integrations (recommended)

Add repeatable named integration definitions to the existing host-owned config.
Each definition contains a strict ASCII name and an absolute host executable.
LibreSBX validates the executable's complete lexical/canonical resolution chain
outside guest-writable exposure and executes the canonical path through the
normal path-based process API without a shell. Native files must be exact ELF;
scripts use an exact 127-byte-maximum first-line grammar with a direct absolute
non-`env` shebang interpreter, no shebang arguments, and the interpreter
validated by the same rule. It then supplies the normative bounded protocol-v1
context, including the validated effective provider state root (`MSB_HOME`).
Target
project configuration is selected from the inspected managed sandbox identity,
not the invocation CWD. Git remains an internal built-in synchronizer and runs
first when applicable.

This adds one subprocess protocol and no plugin loader, package manager,
registry, daemon, or workspace discovery.

### B. Python entry-point plugins

Discover installed Python packages through entry points and call an in-process
interface. This gives a richer API but couples extensions to LibreSBX's Python
environment, import lifecycle, dependency graph, and internal types. It also
requires compatibility policy for a feature with no current adoption evidence.

### C. Declarative path synchronization

Let configuration name host/guest paths and copy strategies. This is smaller
for plain files but cannot safely express semantic reconciliation such as two
SQLite databases, conflict validation, or tool-specific lifecycle documents.
It would either fail the Genie use case or grow into a bespoke sync language.

## Settled Decisions

1. Public command: `sbx sync [SELECTOR]`; remove `git-sync` rather than retain a
   pre-1.0 compatibility alias.
2. Git remains built in, enabled by default for isolated Git sandboxes, and
   executes before external integrations.
3. External integrations are named host executables configured only through
   the existing global/project `ConfigStore`.
4. Executables must be absolute host paths. LibreSBX uses fixed argv and never
   invokes a shell.
5. Global and project definitions are keyed by name with config path-and-line
   provenance; the project definition
   replaces a same-name global definition while otherwise preserving
   deterministic global-then-project order, and project suppression removes a
   global slot.
6. Hook stdin, output, runtime, environment, CWD, process group, and failure
   categories are fixed by protocol v1. A nonzero exit is a typed integration
   failure; success means only that integration's own contract completed.
   Hooks run from `/` with synthetic `HOME=/`, no XDG, provider, loader, or
   interpreter ambient variables. Cleanup covers only members of LibreSBX's
   created process group, with bounded TERM and KILL waits; detached descendants
   are unsupported trusted-hook behavior and are not claimed as contained.
7. Hooks are trusted host code, but all guest data they consume remains
   untrusted under the existing project threat model.
8. LibreSBX does not interpret Genie state or provide a general merge engine.
   A Genie integration owns its own validation and reconciliation.

9. Configured integrations participate automatically at every existing Git
   synchronization boundary and also run under explicit `sbx sync`.
10. Every managed target has a per-sandbox sync lock. Active runtime mounts are
    authoritative for writable host exposure. One runtime envelope covers
    preparation/start, Git, every hook, and exactly one restoration attempt;
    stopped isolated and live targets stay temporarily running through hooks.
11. Each per-target aggregate entry retains minimal selected identity, typed
    runtime preparation/restoration outcomes (including uncertainty), optional
    recovered target, the current lossless nested `GitSyncOutcome`, skipped
    identified steps, and an explicit `later_steps_skipped` marker. The compact
    protocol Git summary is derived from, and never replaces, that outcome.
12. Adapters own concurrency safety and idempotency for shared host state
    across different targets; LibreSBX adds no global integration lock.
13. The effective `MSB_HOME` is resolved and canonicalized once per target,
    explicitly pinned in every provider invocation, and exposed unchanged to
    hooks.

## Risks

- A project-local command path could be replaced by the guest and become a
  sandbox escape. Mitigation: writable exposures come from active mount
  inspection; config, executable, and direct absolute script-interpreter
  resolution chains must be guest-unwritable before config read or execution.
- Arbitrary shell evaluation could make quoting and environment inheritance
  part of the security boundary. Mitigation: fixed argv, no shell, minimal
  environment.
- A generic hook framework could quietly become a workflow engine.
  Mitigation: one sync invocation protocol; no general events or arbitrary
  lifecycle callbacks.
- Concurrent host and guest writes can make naive two-way state merging lossy.
  Mitigation: LibreSBX serializes each target's complete pipeline; each
  integration owns cross-target locking/transactions, idempotency, snapshots,
  validation, conflict detection, and truthful convergence reporting.
- One optional integration failure could obscure Git results or the workload's
  exit status. Mitigation: ordered per-integration outcomes, the complete
  existing Git direction/cleanup/restoration outcome, typed runtime-envelope
  outcomes, and retention of existing workload/lifecycle failure precedence.
- Automatically running expensive integrations at every lifecycle edge can
  add latency. This is accepted as explicit configuration opt-in; protocol v1
  bounds each invocation and defers per-phase filters until measured.

## Acceptance Criteria

- `sbx sync` preserves the current Git synchronization behavior by default.
- An integration executable cannot be sourced from or resolved relative to the
  guest workspace.
- User and project configuration follow the existing LibreSBX precedence
  rules with exact grammar, ordering, suppression, and provenance.
- A configured test integration can exchange bounded state without a LibreSBX
  code change.
- Live and isolated targets serialize through a per-sandbox lock, and restart
  recovery derives executable exclusions from active writable mounts.
- Stopped isolated and live targets remain temporarily running across Git and
  all hooks, then receive exactly one bounded restoration attempt whose typed
  result distinguishes failure from uncertain final status.
- The effective canonical `MSB_HOME` is resolved once, explicitly pinned in
  every provider call, and passed unchanged in hook context.
- Each target retains the current lossless nested Git outcome; protocol v1
  receives only its deterministically derived compact summary.
- Conflicts and partial failures are reported without claiming convergence.
- Existing workload, stop, and remove failure precedence remains deterministic.
- No configured integration means no external integration subprocess and no
  behavior change beyond the public `git-sync` to `sync` command rename;
  provider inspection remains permitted.
- A hostile guest repository cannot alter the configured executable, argv,
  environment, order, or host project identity passed by LibreSBX.
- Process-group cleanup has bounded post-`SIGKILL` waiting and makes no
  containment claim for a trusted hook's detached descendants.
- A concurrency fixture proves that an adapter safely and idempotently handles
  two different targets sharing host state without a LibreSBX global lock.
