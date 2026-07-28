# Design: Extensible synchronization integrations

| Field | Value |
|-------|-------|
| **Slug** | `extensible-sync-integrations` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |

## Problem

LibreSBX exposes committed Git exchange as a dedicated `git-sync` feature, but
isolated sandboxes can accumulate other tool-specific state that users need to
reconcile with trusted host state. Adding a bespoke command and implementation
for every uncommon tool would grow LibreSBX around integrations that most users
do not need.

## Scope

### IN

- Replace the public `sbx git-sync [SELECTOR]` command with
  `sbx sync [SELECTOR]`.
- Preserve committed Git exchange as the built-in default synchronizer for
  isolated Git sandboxes.
- Add ordered external synchronization integrations configured only through
  LibreSBX's existing trusted global and project configuration store.
- Run configured integrations under explicit `sbx sync` and at every existing
  automatic Git synchronization boundary.
- Invoke external integrations as trusted host executables with fixed argv, no
  shell, a minimal environment, bounded diagnostics, and a versioned context.
- Preserve generation locking, selector safety, truthful partial-result
  reporting, and existing workload/lifecycle failure precedence.
- Prevent a guest-writable path from becoming a host executable hook.

### OUT

- Executable hooks, plugin definitions, or configuration loaded from the
  current working tree, guest repository, guest filesystem, or guest Git
  objects.
- A plugin marketplace, package manager, Python entry-point API, daemon, event
  bus, retry service, or general workflow engine.
- A generic file-merge language or a LibreSBX-owned Genie reconciliation
  implementation.
- Automatic semantic changes to integration-owned documents such as Genie
  `WISH.md`.
- Live shared writable mounts of tool state as a substitute for reconciliation.
- A pre-1.0 `git-sync` compatibility alias.

## Approach

Extract the current Git-specific orchestration into one synchronization
coordinator. The coordinator resolves a `ManagedSyncTarget`, acquires its
per-sandbox synchronization lock, runs the built-in Git synchronizer first
when the target is an isolated Git workspace, then runs configured external
integrations in deterministic order. The same coordinator serves explicit
`sbx sync`, managed run/exec completion, and the existing pre-stop/pre-remove
durability boundaries.

### Target and locking contract

`ManagedSyncTarget` is an immutable host-side value recovered from a fresh
provider inspection while the target's existing workload/lifecycle admission
rules are in force. It contains:

- exact sandbox name, provider (`"microsandbox"`), resolved provider
  executable, validated canonical effective provider state root (`MSB_HOME`,
  whether explicitly selected or resolved from the provider default), observed
  runtime status, and validated workspace mode;
- canonical host project root and absolute POSIX guest workspace path from the
  managed identity labels;
- the isolated generation identity when and only when the mode is
  `isolated-git`; and
- the canonical host sources of every effective read-write mount in the
  inspected runtime.

The invocation CWD is not part of this authority. At coordinator entry,
LibreSBX resolves the effective `MSB_HOME` exactly once: an explicit value or
the provider default is made absolute, canonicalized, and validated. That
frozen value is stored in `ManagedSyncTarget`. Every provider invocation made
by the coordinator or its Git operations—inspection, start, Git transport,
copy/exec, stop, and confirmation inspection—receives a freshly constructed
provider environment with `MSB_HOME` explicitly set to that exact value.
Provider code must not re-resolve a default or inherit a competing ambient
value later in the pipeline. The same exact string is exposed to hooks as
`sandbox.provider_state_root`.

The coordinator constructs
the project `ConfigStore` from the target's validated canonical host project
root, so synchronizing a target from another directory cannot select that
directory's project hooks. Missing, malformed, or inconsistent managed labels,
generation state, or active mount data fail target recovery before Git or any
external executable runs.

Every managed sandbox, including `live-git` and `live-non-git`, has one
host-owned per-sandbox synchronization lock in LibreSBX's existing private
state root. The safe exact sandbox name is the lock key. The lock covers the
fresh inspection, target recovery, Git, all external integrations, and outcome
construction. For `isolated-git`, the existing generation lock is acquired
second and held inside the per-sandbox lock; all call sites use this order.
This keeps Git's generation validation while preventing two non-Git hook runs
from racing. Workload/removal admission remains outermost, as it is today.

Provider inspection, not current CLI/config options, is authoritative after
restart. LibreSBX reads the active Microsandbox mount table and collects the
canonical `host` source for every effective writable `Bind` mount, including
the live workspace and credential mounts. Read-only binds and private copies
are excluded. An absent, duplicate, relative, syntactically invalid, or
unclassifiable active mount entry fails closed. The canonical project tree is
always an additional forbidden executable region even when it is a private
copy. Thus an executable cannot become eligible merely because launch-time
configuration is unavailable or has since changed.

Explicit `sbx sync` retains the current exact-one-target selector contract.
Lifecycle selectors may already cover several targets. Those targets are
deduplicated in provider order; all required per-sandbox sync locks are
acquired in sorted sandbox-name order to avoid deadlock, and synchronization
then runs in provider order. The first failed target stops later targets and
blocks the lifecycle mutation. The aggregate records earlier targets as
completed, the failing target as failed or possibly partial, and remaining
targets as skipped; it never reports the selected set as converged.

Only after target recovery and writable-exposure discovery does LibreSBX locate
the global and target-project config documents. Before reading either document,
it rejects a document whose lexical path, canonical path, or any lexical or
canonical component in its resolution chain equals or descends from the
canonical project tree or a recovered guest-writable host exposure. Resolution
validates both component chains, opens the canonical file
`O_RDONLY|O_NOFOLLOW`, and confirms the opened object is the expected regular
file with `fstat`; content is read through that stable descriptor with the
existing size and decoding bounds. Its validated canonical document identity
and line number are retained as provenance. Missing optional documents remain
absent only after their existing parent chain passes the same exclusion check.
This applies to both global and project config, preventing configuration
itself—not only its executable value—from becoming a guest-written hook.

External integrations are named in the existing host-owned `ConfigStore`.
Definitions use a narrow line form:

```text
sync-hook NAME /absolute/host/executable
```

The grammar is exactly:

```text
sync-hook NAME ABSOLUTE_PATH
no-sync-hook NAME
```

It uses the existing config line normalization: leading and trailing
whitespace is ignored, a line whose first non-whitespace character is `#` is a
comment, and a whitespace run separates fields. There is no quoting, escaping,
inline-comment, tilde, or environment-variable expansion. `NAME` must match
`[a-z][a-z0-9-]{0,62}`. `ABSOLUTE_PATH` is the normalized remainder after
`NAME`; it may contain internal whitespace, but paths with leading or trailing
whitespace are not representable. It must be a nonempty absolute host path.
`no-sync-hook` takes exactly one name and is valid only in project config.
Unknown fields, extra fields on suppression, duplicate names within one
document (whether definition or suppression), and suppression of a name not
defined globally are config errors.

Global definitions establish slots in their document order. A project
definition with the same name replaces that slot without moving it; a project
suppression removes that slot; and new project definitions append in project
document order. Each effective entry retains immutable provenance:
`(effective_config_path, line_number, name)`, plus the replaced global
path/line when applicable. Validation and runtime failures report the
effective provenance; ordering diagnostics may also identify the replaced
origin. No hook value is merged from two lines.

Definitions remain ordinary trusted host configuration after the validation
above: global at
`$XDG_CONFIG_HOME/libresbx/config`, project-specific at
`$XDG_CONFIG_HOME/libresbx/projects/<encoded-host-path>/config`. Nothing in the
working tree is consulted. The effective XDG root is derived from the same
explicit host environment used by the command, and project lookup uses the
recovered target root described above.

### Executable identity

For each effective entry, LibreSBX validates both the configured lexical
absolute path and its canonical path. Every lexical and canonical component in
the complete resolution chain must be outside (neither equal to nor descended
from) the canonical project tree and every recovered writable host exposure.
The canonical target must be a regular file with at least one execute bit.
LibreSBX then executes that canonical path through the normal path-based
process API. There is no open-descriptor execution contract. Under the stated
threat model the remaining host path and host operating system are trusted, so
a bespoke stable-descriptor/`fexecve` subsystem is disproportionate once no
guest-writable component participates in resolution.

An executable is either an exact ELF file (the first four bytes are
`0x7f 45 4c 46`) or a script matching this exact byte grammar:

```text
first line: b"#!"+ INTERPRETER + b"\n"
INTERPRETER: 1..125 bytes, beginning with b"/", containing no byte in
             0x00..0x20 or 0x7f
```

The first line is therefore at most 127 bytes excluding its required LF.
CRLF, a missing LF, whitespace, control bytes, and any shebang argument make
the file invalid; LibreSBX does not emulate or broaden kernel shebang parsing.
The interpreter bytes must decode to the configured host filesystem encoding
as an absolute path. Its lexical and canonical basename must not be `env`, so
environment-selected interpreter lookup is forbidden. The
interpreter's lexical path, canonical path, and complete resolution chain are
validated by the same regular-file, executable-bit, project-tree, and
guest-writable-exposure rules before the script is invoked. Relative
interpreters, environment-selected interpreters, malformed or overlong
shebangs, shebang arguments, and all formats other than exact ELF or this
script form fail configuration validation.

LibreSBX invokes each executable directly with fixed argv:

```text
/absolute/host/executable sync
```

`argv[0]` is the canonical resolved executable path and `argv[1]` is exactly
`sync`; there are no further arguments.

### External protocol v1

The executable receives one UTF-8 JSON object followed by `\n` on stdin. The
serialized document must not exceed 65,536 bytes. Protocol v1 has exactly these
fields; unknown future fields must be ignored by integrations:

```json
{
  "protocol_version": 1,
  "reason": "explicit",
  "sandbox": {
    "name": "sbx-example-0123456789ab",
    "provider": "microsandbox",
    "provider_executable": "/absolute/path/to/msb",
    "provider_state_root": "/absolute/path/to/effective-msb-home",
    "runtime_status": "Running",
    "workspace_mode": "isolated-git",
    "guest_workspace": "/workspace/project"
  },
  "host": {
    "project_root": "/absolute/host/project"
  },
  "git": {
    "state": "completed",
    "failure_category": null,
    "may_be_partial": false
  }
}
```

`protocol_version` is integer `1`. All path, name, and provider fields,
including `provider_state_root`, are
nonempty strings. `runtime_status` is a nonempty string or JSON `null` if the
provider supplied no status. `reason` is one of `explicit`, `post-run`, `post-exec`,
`pre-stop`, or `pre-remove`; `workspace_mode` is one of `isolated-git`,
`live-git`, or `live-non-git`. `git.state` is `completed`,
`not-applicable`, or `failed`; `failure_category` is null unless state is
`failed`, when it is one of `provider`, `host-operation`, `ref-transaction`,
`runtime-recovery`, or `cleanup`; `may_be_partial` is boolean and may be true
only for `failed`. Git `not-applicable` is the normative no-op for both live
workspace modes. This compact object is derived solely from the target's
lossless typed `GitSyncOutcome`; it is not the stored Git result. Its pure
projection depends only on direction and cleanup fields that are final before
hooks run. `completed` means outbound and inbound completed and required
cleanup completed. `failed` preserves the first failed Git operation's
category and sets `may_be_partial` if any direction, ref transaction, or
cleanup fact says host or guest state may have changed. The outcome's
runtime/restoration field is filled after the shared envelope restores the
target and does not rewrite those direction facts. Since the pipeline stops on
Git failure, a v1 integration is invoked only with `completed` or
`not-applicable`; the failed summary remains available to aggregate
diagnostics.

The child CWD is exactly `/`. Its environment is constructed from scratch:
`PATH=/usr/bin:/bin`, `LANG=C.UTF-8`, `LC_ALL=C.UTF-8`, and synthetic
`HOME=/`. `XDG_CONFIG_HOME`, `MSB_HOME`, Python variables, Git variables,
dynamic-loader variables (`LD_*` and equivalents), interpreter startup/config
variables, secrets, sandbox variables, provider variables, and all other
ambient values are omitted. The integration uses the explicit canonical
`provider_state_root` and `provider_executable` protocol fields when it needs
to address the inspected runtime.

Each integration gets 30 seconds wall-clock time. LibreSBX creates a new
process group, closes stdin after writing the context, and captures at most
65,536 bytes from each of stdout and stderr. Reaching either output limit is a
failure even if the child would exit zero. On timeout or output overflow,
LibreSBX sends `SIGTERM` to the process group, waits at most 2 seconds, then
sends `SIGKILL`, waits at most 2 additional seconds for members of that
process group, and drains only within the existing byte bounds. A member still
present after the post-`SIGKILL` wait produces
`integration-process-group-cleanup`; LibreSBX returns the bounded failure
instead of waiting indefinitely. Diagnostics are bytes rendered with the
existing bounded ASCII/control escaping and are never parsed as JSON,
commands, paths, or trusted structured state.

On every leader termination path, including exit zero, LibreSBX checks only
the process group it created, sends `SIGTERM` to remaining group members,
waits at most 2 seconds, sends `SIGKILL` as needed, and performs the same
bounded 2-second post-kill wait. Finding additional group members makes the
step fail as `integration-descendants` even when cleanup succeeds and the
leader exited zero; surviving group members instead produce
`integration-process-group-cleanup`. The containment and cleanup guarantee is
limited to members of that created process group. A trusted hook that detaches,
changes session or process group, or daemonizes is unsupported behavior;
LibreSBX does not claim to discover, contain, or terminate detached
descendants.

Exit zero means only that integration completed its own contract. Failures use
one of these stable categories: `config`, `target-recovery`, `lock`,
`git-provider`, `git-host-operation`, `git-ref-transaction`,
`git-runtime-recovery`, `git-cleanup`, `integration-spawn`,
`integration-timeout`, `integration-output-limit`, `integration-exit`,
`integration-signal`, `integration-descendants`, or
`integration-process-group-cleanup`. Nonzero normal exit maps to
`integration-exit`; signal death maps to `integration-signal`. Reports include
the hook provenance and a bounded numeric exit code or signal number, never raw
child bytes.

Git failure stops the pipeline before external hooks because integrations may
depend on the committed project state being current. External hooks run in
order and stop on the first failure. Reports name each completed, skipped, or
failed integration without claiming overall convergence after a partial
failure. For post-workload synchronization, the workload's existing exit
precedence remains authoritative. For pre-stop and pre-remove synchronization,
any configured integration failure blocks the destructive lifecycle action,
matching current Git durability behavior.

The coordinator uses one runtime coordination envelope per target. Under the
per-sandbox lock it performs target/config preparation, starts a target that
was observed stopped when applicable Git or hook work needs it, runs Git, runs
the ordered hooks until the first step failure while that temporarily started
target remains running, and finally makes exactly one restoration attempt.
This applies equally to stopped
`isolated-git`, `live-git`, and `live-non-git` targets. It never restores
between Git and hooks. A pipeline failure skips later steps but still reaches
the single restoration path.

Runtime preparation is a frozen typed `RuntimePreparationOutcome` with
nullable `initial_status`, `state` (`not-required`, `ready`, `failed`, or
`uncertain`), `start_dispatched`, `temporarily_started`, and a nullable typed
failure category. Inspection, target/config recovery, or lock failure is
`failed` with its specific category and may leave `initial_status` null.
`ready` requires the start command to succeed and a
pinned-environment confirmation inspection to report a running state. A start
spawn, timeout, signal, or nonzero failure is `failed`; a missing, malformed,
contradictory, or unavailable confirmation is `uncertain`. Once a start
command is dispatched for an initially stopped target, restoration is required
even if preparation cannot confirm whether the start succeeded.

Runtime restoration is a frozen typed `RuntimeRestorationOutcome` with
`state` (`not-required`, `restored`, `failed`, or `uncertain`), `attempted`,
`final_status`, and a nullable typed failure category. Exactly one stop command
is dispatched when restoration is required—there is no retry. Spawn failure,
timeout, signal, or nonzero exit is `failed`. After a zero exit, exactly one
confirmation inspection is made: `restored` requires it to report the stopped
state; unavailable or malformed inspection, or any other status, is
`uncertain`. Both `failed` and `uncertain` are restoration failures for
convergence and lifecycle policy, warn that the target may remain running, and
block a pending stop/remove mutation. An initially running target has
`not-required`; LibreSBX leaves it running.

The coordinator's sole return boundary is a frozen `AggregateSyncOutcome`.
It contains the reason and an ordered tuple of frozen per-target outcomes. Each
per-target outcome always contains the minimal selected-target identity
(provider-order position, provider name, and exact sandbox name), an optional
fully recovered `ManagedSyncTarget`, its typed `RuntimePreparationOutcome`,
the complete existing lossless typed `GitSyncOutcome`, an ordered tuple of
frozen external steps, its typed `RuntimeRestorationOutcome`, and a
`later_steps_skipped` boolean. `GitSyncOutcome` remains nested without
flattening: it preserves outbound state and result, inbound state, both
direction failure categories, guest- and host-cleanup facts, and its
Git-owned direction/restoration facts. For live modes its typed value is
`not-applicable`; for isolated Git it is the current lossless direction
outcome. The shared envelope's final `RuntimeRestorationOutcome` supplies the
existing Git outcome's runtime/restoration fact after hooks, without changing
its already-frozen direction and cleanup fields. The protocol's compact `git`
object uses the same pure projection over those direction and cleanup fields
before invocation; it is never a replacement for the final nested outcome.

Preparation includes lock acquisition, inspection, target recovery,
writable-exposure recovery, config opening/reading, and runtime preparation.
When recovery fails before a start is dispatched, `ManagedSyncTarget` is null,
the typed failure is retained in `RuntimePreparationOutcome`, Git and every
already identified external step are `skipped`, restoration is
`not-required`, and `later_steps_skipped` records that any
not-yet-discoverable remainder was also skipped. When failure occurs after a
start dispatch, the same skipped facts are retained and the one required
restoration attempt is recorded. A generic external step has `name`, `state`
(`completed`, `failed`, or `skipped`), nullable typed `failure_category`, and
nullable bounded exit/signal metadata; Git is not coerced into this smaller
type. Only the coordinator constructs these values after bounded process-group
handling and restoration; integrations receive JSON copies and cannot supply
or mutate outcome fields. Presentation and lifecycle policy consume the
completed aggregate and never reconstruct success from printed output or
exceptions. Overall convergence is true only when runtime preparation
succeeded or was not required, Git completed or was not applicable, every
applicable hook completed, and restoration was restored or not required.

The configured executable is trusted host code and is not sandboxed by
LibreSBX. Its implementation owns validation of all guest-derived data,
snapshots, conflict handling, and any provider operations it performs. It also
owns concurrency safety and idempotency for shared host state across different
sandboxes, using its native transaction or lock mechanism. LibreSBX serializes
one sandbox pipeline but deliberately adds no global or per-integration lock
across targets. This is the extension boundary that permits a separately
distributed Genie adapter without making Genie a LibreSBX dependency.

Python entry-point plugins were rejected because they couple extensions to
LibreSBX's interpreter, dependency graph, internal types, and compatibility
policy. Declarative path synchronization was rejected because it cannot express
semantic SQLite reconciliation or conflict detection without growing into a
bespoke synchronization language.

## Simplicity Case

- **Simplest complete design:** One existing coordinator generalized from Git,
  one built-in Git step, and an ordered list of configured host executables
  receiving a small versioned context.
- **Added machinery:** The external process protocol is paid for by the current
  requirement to support uncommon semantic synchronizers without adding them
  to LibreSBX. Named override/suppression is paid for by the existing
  global-plus-project configuration hierarchy. Runtime/path bounds are paid for
  by executing trusted host code after handling guest-controlled state.
- **Deferred until measured:** Plugin discovery, negotiated capabilities,
  parallel hooks, retries, per-hook lifecycle filters, richer result schemas,
  package installation, and background synchronization require at least two
  real integrations whose needs cannot be met by protocol v1.
- **Complexity removed:** No compatibility alias, workspace hook discovery,
  shell evaluation, in-process plugin ABI, plugin registry, file-merge DSL,
  daemon, shared writable tool state, or automatic document-status inference.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Rename `git-sync` to `sync` without a compatibility alias. | LibreSBX is pre-1.0, and one general command avoids parallel sync surfaces. |
| 2 | Keep Git built in and run it first. | Git is the universal existing behavior, and later integrations may rely on current committed documents. |
| 3 | Use external host executables rather than Python plugins. | A subprocess contract isolates dependencies and avoids an in-process ABI or package system. |
| 4 | Load definitions only from the existing XDG-backed global/project `ConfigStore`. | Those host configuration locations already provide the required precedence; validating each document's resolution chain accounts for any explicit guest-writable exposure without consulting the guest workspace. |
| 5 | Execute a validated canonical host path with the normal path API; accept only exact ELF or the bounded argument-free shebang grammar, applying the same path rule to its direct absolute non-`env` interpreter. | A guest-modifiable executable, interpreter, or path component would turn an authorized workspace write into unintended host code execution; trusted host paths do not require descriptor execution. |
| 6 | Use fixed argv, JSON stdin, minimal environment, and bounded diagnostic output. | This avoids shell injection and makes the protocol independently testable. |
| 7 | Run configured integrations at all existing Git sync boundaries and under explicit `sbx sync`. | Configuration is explicit opt-in and eliminates periodic manual reconciliation. |
| 8 | Run steps and selected targets sequentially, stopping on the first failure. | Ordering remains understandable and avoids running dependent reconciliation against known-stale state. |
| 9 | Keep tool-specific merge semantics outside LibreSBX. | LibreSBX provides lifecycle and trust boundaries; an adapter owns its own data model and conflicts. |
| 10 | Use one runtime envelope around preparation, Git, all hooks, and one restoration attempt. | A temporarily started stopped target must remain available to every step while preserving a single truthful restoration fact. |
| 11 | Preserve the existing lossless `GitSyncOutcome` inside each target outcome and derive protocol JSON from it. | Compact extension context must not discard outbound, inbound, cleanup, or runtime-restoration evidence used by reporting and lifecycle policy. |
| 12 | Resolve canonical effective `MSB_HOME` once and pin it in all provider calls and hook context. | Inspection, synchronization, restoration, and the hook must address one provider state identity. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Guest replaces configuration, an executable, an interpreter, or a resolution component and gains host execution. | High | Recover effective writable sources from active mounts; reject lexical/canonical config and execution chains under those sources or the project; read config from a validated descriptor; permit only direct absolute validated shebang interpreters. |
| 2 | Shell quoting or inherited environment expands the host authority surface. | High | Execute an absolute path with fixed argv and a minimal allowlisted environment; never invoke a shell. |
| 3 | An integration mishandles untrusted guest data or races another target while updating shared host state. | High | State the adapter trust contract explicitly, bound transport/diagnostics, and require integration-owned validation, idempotency, conflict, and concurrent-invocation tests. |
| 4 | Hook or restoration failure obscures Git or workload outcomes. | High | Preserve the nested lossless Git outcome, typed runtime preparation/restoration outcomes, ordered hook outcomes, and existing workload/lifecycle failure precedence. |
| 5 | Automatic integrations add unexpected latency. | Medium | Hooks exist only after explicit configuration, run sequentially with a timeout, and report their identity; per-hook phase controls are deferred until measured. |
| 6 | The hook API grows into a general event framework. | Medium | Protocol v1 supports synchronization reasons only and has no arbitrary events, callbacks, or background runner. |
| 7 | A global hook is unwanted for one project. | Medium | Project configuration can replace or suppress a named global hook. |
| 8 | A non-Git managed sandbox has no applicable work. | Low | Run configured hooks; if neither Git nor hooks apply, report that there is nothing to synchronize without provider mutation. |

## Success Criteria

- [ ] `sbx sync [SELECTOR]` preserves the current committed Git exchange,
  selector behavior, bounded reporting, and generation locking for isolated Git
  sandboxes.
- [ ] `git-sync` is rejected as an unsupported command and is absent from help,
  documentation, packaging claims, and tests.
- [ ] With no configured hook, automatic lifecycle behavior launches no
  external integration subprocess and differs only by the public command
  rename; required provider inspection is explicitly permitted.
- [ ] Global and project hook definitions load from the existing host config
  paths with deterministic order, same-name project replacement, and project
  suppression, retaining validated canonical path-and-line provenance.
- [ ] Before either config is read, its lexical path, canonical path, and every
  resolution component are proven outside the project and all recovered
  guest-writable exposures; content is read from the validated stable
  descriptor, and unsafe config placement fails before parsing.
- [ ] Syncing from outside the target project loads project hooks for the
  target's validated host project root, never for the invocation CWD.
- [ ] Relative executable paths, unsafe lexical/canonical resolution
  components, project-contained executables, executables under effective
  writable guest exposures, missing files, non-regular files, and
  non-executable files fail before invocation with the responsible config path
  and line.
- [ ] Effective writable exposure is recovered from active provider mount data
  after restart or config change; incomplete mount data fails closed.
- [ ] Native executables must begin with exact ELF magic and run by validated
  canonical path through the normal path API; scripts match the exact
  LF-terminated 127-byte-maximum, argument-free shebang grammar and use a
  direct absolute non-`env` interpreter whose lexical/canonical resolution
  chain passes the same guest-unwritable validation.
- [ ] A hostile working tree, guest repository, guest filesystem, or guest Git
  object cannot define, replace, reorder, or alter a hook executable or its
  invocation context.
- [ ] A configured test hook receives the exact protocol-v1 JSON context under
  explicit, post-run, post-exec, pre-stop, and pre-remove synchronization.
- [ ] The coordinator resolves canonical effective `MSB_HOME` once; inspection,
  start, Git transport/copy/exec, stop, and confirmation inspection explicitly
  receive that exact value, and `ManagedSyncTarget` and hook context expose the
  same string without inheriting provider environment variables.
- [ ] Hooks run after successful Git exchange, in configured order, and stop at
  the first failure; reports distinguish completed, skipped, and failed steps
  without claiming convergence.
- [ ] Live Git and live non-Git managed targets use the same per-sandbox lock,
  receive Git `not-applicable`, and run configured hooks without a Git
  generation.
- [ ] One typed runtime envelope spans preparation/start, Git, and all hooks;
  an initially stopped isolated or live target remains running through the
  final hook and receives exactly one stop attempt afterward, including when a
  step or start confirmation fails.
- [ ] Runtime preparation distinguishes ready, failed, and uncertain start
  evidence; runtime restoration distinguishes restored, failed stop, and
  uncertain confirmation, and every non-restored result blocks convergence and
  pending stop/remove mutation.
- [ ] Multi-target stop/remove acquires locks in sorted-name order, executes
  targets in provider order, stops on first failure, and retains completed,
  failed/partial, and skipped facts in one immutable aggregate.
- [ ] A preparation failure retains minimal selected-target identity, its typed
  runtime preparation fact, an absent `ManagedSyncTarget` when recovery did not
  complete, skipped identified steps, the applicable one-attempt restoration
  fact, and a true `later_steps_skipped` marker.
- [ ] Every per-target outcome nests the existing lossless `GitSyncOutcome`,
  preserving outbound result/state, inbound state, both direction categories,
  guest/host cleanup, and Git runtime/restoration facts; the protocol's compact
  Git state/category/partial fields are deterministically derived from it.
- [ ] Hook timeout, oversized output, hostile diagnostic bytes, signal exit,
  nonzero exit, extra process-group members, and members surviving the bounded
  two-second post-`SIGKILL` wait produce bounded typed failures without leaking
  raw output; detached descendants are explicitly unsupported and outside the
  containment guarantee.
- [ ] Post-workload and destructive lifecycle operations preserve the current
  exit/failure precedence, with any pre-stop/pre-remove hook failure preventing
  the lifecycle mutation.
- [ ] A separately implemented fixture adapter can copy, validate, reconcile,
  and return bounded state without importing LibreSBX or modifying its source.
- [ ] The fixture adapter is invoked concurrently for two different managed
  targets sharing host state and proves adapter-owned locking/transactions,
  idempotent replay, and either deterministic convergence or a truthful
  conflict; LibreSBX adds no global integration lock.
- [ ] Focused unit, CLI contract, architecture, documentation, packaging, and
  real-Microsandbox tests pass with no version bump.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `4fbb25f7a2cfa1ed2ca3cf0f9dd4522823623f24dbbd49f18cc6ad792cae70ed`
- **Reviewer:** /root/sync_design_final_review
- **Reviewed at:** 2026-07-28T08:27:38.000Z
<!-- genie-design-review:end -->
