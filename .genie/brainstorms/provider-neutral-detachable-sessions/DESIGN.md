# Design: Provider-neutral detachable sessions

| Field | Value |
|-------|-------|
| **Slug** | `provider-neutral-detachable-sessions` |
| **Date** | 2026-07-29 |
| **WRS** | 100/100 |

## Problem

LibreSBX can run several concurrent workloads in one persistent sandbox, but
each interactive terminal remains coupled to the host `sbx` process that
started it. Users who do not manually wrap LibreSBX in tmux cannot deliberately
detach, survive a client disconnect, discover the surviving terminal, and
reattach later. The Cloudflare provider must preserve rather than narrow this
multi-workload contract.

## Scope

### IN

- Add a provider-neutral identity and lifecycle for detachable interactive
  sessions without changing ordinary attached `run` and `exec` behavior except
  for the intentional shared singular-selector precedence defined below.
- Add opt-in `--detachable` to managed runs and interactive `exec`.
- Add `sbx sessions [SELECTOR]` and
  `sbx attach [SELECTOR[:SESSION]]`.
- Use one provider-neutral client detach sequence, `Ctrl-P Ctrl-Q`, intercepted
  before the bytes reach the guest.
- Implement and test the first adapter on local Microsandbox using private
  guest-side dtach sessions as an off-the-shelf PTY/session primitive.
- Preserve multiple independently running sessions in one sandbox.
- Define workload accounting, stop/remove, synchronization, autostop,
  disconnect, exit-status, and stale-session reconciliation behavior.
- Define the narrow provider session contract that Cloudflare can later
  implement with native Sandbox SDK sessions.
- Revise the approved Cloudflare wish before its execution so it consumes this
  contract and removes its one-active-workload restriction.

### OUT

- Making all interactive workloads detachable by default.
- Requiring users to learn or directly operate dtach, tmux, or screen.
- A LibreSBX host daemon, custom terminal multiplexer, durable output journal,
  terminal recording, or replay beyond the provider's bounded terminal buffer.
- Reattaching to noninteractive stream workloads.
- Preserving a live process or PTY across sandbox/container stop, host reboot,
  provider eviction, or provider failure.
- Higher-level collaboration controls, per-client terminal ownership, or
  force-stealing an existing attachment.
- User-chosen session names, session migration between sandboxes/providers, or
  cross-provider aggregate inventory.
- Installing packages or otherwise modifying an image's package-managed dtach.
- A package version bump outside release work.

## Approach

### Public contract

`--detachable` is a one-invocation option accepted by managed `run` and by
`sbx exec`. It requires an interactive PTY, whether explicitly requested or
selected by the existing agent/shell auto-TTY rule. It cannot be saved.

```text
sbx [OPTIONS] --detachable [run] COMMAND...
sbx exec --detachable [PTY OPTIONS] SELECTOR [--] COMMAND...
sbx sessions [--json|-q|--quiet] [SELECTOR]
sbx attach [SELECTOR[:SESSION]]
```

Starting a detachable workload creates a provider-assigned, sandbox-local
session number, prints the sandbox and session number to stderr once the PTY is
ready, and attaches the current terminal. `Ctrl-P Ctrl-Q` detaches only this
client and makes `sbx` return success; EOF, terminal closure, process death,
and transport loss also detach without terminating the remote workload when
the provider confirms that the session remains live. Signals typed into the
terminal continue to go to the remote foreground process; ordinary `Ctrl-C`
does not mean detach.

`sessions` resolves zero or more sandboxes with the existing selector rules
and lists their provider-authoritative session inventory:

```text
ID  AGE  STATE     SANDBOX  COMMAND
1   2m   detached  box      codex
2   8m   attached  box      bash
```

The JSON form uses bounded strings and exposes exact timestamps plus
`sandbox`, `session`, `status`, `attached`, `command`, and `created`. Quiet
form prints unambiguous `SANDBOX:SESSION` selectors. The human form collapses
liveness and attachment into `attached`, `detached`, `exited`, or `unknown`,
uses a compact age, and shows the user-requested command without
template-expanded arguments. Every row keeps `ID` and `SANDBOX` in separate
columns, even when only one sandbox matches. `COMMAND` remains last because it
has variable width. The table does not truncate commands to predict a terminal
width.

With no arguments, `attach` uses an empty sandbox selector. All singular
sandbox name/fragment selection uses one shared resolution rule: apply
exact-name preference and then fragment matching to sandboxes associated with
the current launch directory; if that scope yields exactly one match, use it.
Otherwise apply the same exact-name/fragment rule to the global provider
inventory and require exactly one match. For attach, an empty selector first
considers CWD-associated sandboxes with a matching live detachable session,
then global session-bearing sandboxes when none exists locally, and requires
exactly one such sandbox. Ambiguity reports the relevant matching sandboxes
without attaching or starting a workload. `SELECTOR:SESSION` chooses a
numbered session directly, while
`:SESSION` applies the current-directory sandbox selection. The prototype does
not accept the obsolete two-operand attach form.

An explicit selector that resolves to an existing host directory retains its
current distinct meaning: select sandboxes whose recorded launch directory is
that canonical directory, then apply the calling command's cardinality rule.
It is not reinterpreted as a sandbox-name fragment. Singular `exec`, `sync`,
`attach`, and `cp` require exactly one directory-associated sandbox;
multi-target commands retain their documented behavior.

With SELECTOR but no SESSION, the selected sandbox must have exactly one live
detachable session. A supplied session fragment must resolve uniquely within
that sandbox. Session ambiguity likewise reports candidates without side
effects. Attach rejects a missing, exited, non-detachable, or uncertain
session. Multiple clients may connect to the existing PTY and share input,
output, and terminal size; the most recent resize controls the PTY. The
inventory `attached` field remains true until the final client disconnects.
Attach returns the workload exit status if it remains attached until exit; a
successful deliberate detach returns zero because the workload has not exited.

The provider-neutral application owns this selector resolver and
reuses it for managed `--name`, `exec`, `sync`, `attach`, `cp`, and later
singular operations. Provider adapters return inventory and do not implement
their own precedence. Multi-target commands such as `ls`, `stop`, and forced
`rm` reuse the same matching primitive but retain their explicit cardinality
policy. Implementation must audit and consolidate the currently separate
managed-run and provider-command selector paths rather than adding an
attach-specific third version.

Output produced while detached is replayed only to the bound supplied by the
provider primitive. LibreSBX promises a resumed live terminal, not complete
terminal history. Applications capable of redrawing on resize remain the
expected TUI experience.

### Provider session boundary

Add a small session capability below CLI/application policy:

- `start_terminal(sandbox, command, terminal, metadata) -> SessionConnection`
- `list_sessions(sandbox) -> bounded SessionRecord[]`
- `attach_terminal(sandbox, session) -> SessionConnection`
- `terminate_session(sandbox, session) -> terminal outcome`
- `reconcile_sessions(sandbox) -> bounded reconciliation result`
- `acknowledge_reconciled(sandbox, session) -> bounded acknowledgement result`

`SessionConnection` carries session identity, raw terminal frames, resize,
disconnect, and terminal exit. Providers own their session IDs and liveness
evidence. The application owns selector rules, display, detach-key handling,
post-workload synchronization, autostop, and stop/remove policy. This boundary
does not require the full Cloudflare provider refactor and can ship first with
one local implementation. The application acknowledges a provider terminal
record only after its trusted host effects are durably reconciled; providers
then retire that record idempotently so the bounded catalog remains reusable.

Every workload continues to count toward the existing active workload count;
detaching changes attachment state, not workload liveness. Several workloads
and detachable sessions may coexist in one sandbox. Short catalog/control
mutations are serialized, but workload execution is never serialized merely
because the filesystem is shared.

### Local Microsandbox adapter

The local adapter atomically claims the first free sandbox-local number from
`1` through `256`. A number remains the session identity for the lifetime of
its provider record and may be reused only after that record is reconciled and
retired. The command remains a descriptive display field, not an identifier.
Other providers expose the same short numeric contract through their adapter.

The local adapter uses one private dtach Unix-domain socket per session inside
the existing sandbox. Commands are launched without shell interpolation through
a small fixed guest wrapper that records the final exit status and removes the
session socket. dtach provides exactly one durable PTY per workload, concurrent
independent sessions, disconnect survival, raw byte forwarding, and resize
handling while the microVM remains running.

LibreSBX selects a fixed private guest directory, safe provider-generated socket
names, restrictive filesystem permissions, and dtach's detach-character-disabled
mode. It never discovers, attaches to, lists, changes, or trusts a user's tmux,
screen, dtach, or other terminal-manager state. Local session discovery probes
only LibreSBX-owned socket paths and parses bounded results. Guest-returned
names, commands, timestamps, status, and exit files remain untrusted
display/operational data: validate IDs, sanitize display fields, cap counts and
bytes, and never derive host paths or host commands from guest values.

The local force primitive is used only after admission closes and immediately
before the whole sandbox is stopped or removed. It records and rechecks the
workload PID/start time, dtach master PID/start time, parent and process-group
relationships, executable and mode/path arguments, and the device/inode of the
named socket before signalling. This rejects stale identities and an
unlink/rebind that leaves the original identity record in place. It is not an
authentication boundary against the untrusted same-UID guest: that guest can
replace both the socket and every guest-owned identity artifact with a second
conforming dtach tree. In that counterexample the force primitive may signal
the substitute. A later synchronization or discard failure can prevent the
whole-sandbox stop/removal and leave the original tree alive. Effects remain
inside that sandbox; retrying whole-sandbox force is recovery. LibreSBX does
not promise per-session survival against guest state substitution and does not
add a host registry or daemon for a capability that is not exposed as an
independent kill command.

Detachable mode uses `command -v dtach` before starting the workload. When it
returns a dtach path, LibreSBX uses that executable without a separate
capability test. When it finds none, LibreSBX copies its bundled static dtach
executable into a private runtime directory in the sandbox. This fallback is
part of detachable-session support for built-in and custom images. It does not
install packages or modify an image-provided dtach.

The host terminal client recognizes `Ctrl-P Ctrl-Q` before forwarding input.
dtach's own detach character is disabled, so it never intercepts a guest
keystroke. On deliberate detach or connection loss the client disconnects the
`msb exec` dtach attachment, not the dtach master or workload. Host-side tmux
continues to see and handle its own prefix before bytes reach LibreSBX, and
there is no nested tmux terminal model, status bar, prefix, window namespace,
or configuration. No resident host process is required.

dtach intentionally keeps no screen history. On attachment LibreSBX forwards
the current terminal size and requests redraw with `SIGWINCH`; it does not
inject `Ctrl-L` into the guest. Full-screen agents are expected to redraw.
Output emitted while no client is attached may be lost, and host terminal
scrollback remains the only local scrollback. This matches the common
contract's no-history floor without hiding tmux-like behavior behind LibreSBX.

### Reconciliation and lifecycle

An attached client that observes workload exit performs the existing
post-workload synchronization and returns the remote exit status. A detached
workload can exit with no host client, so its next `sessions`, `attach`,
`sync`, `exec`, `run`, `stop`, or `rm` operation first performs bounded
provider reconciliation. Reconciliation completes deferred synchronization
before forgetting the ended session. It never replays a command.

If synchronization requires a particular trusted host checkout that is not
available from the reconnecting host/directory, the committed guest work
remains in the sandbox and the session is reported as ended-but-pending until
an eligible explicit `sync` or launch-directory operation completes it.
Terminal output is not retained merely to keep this pending state.

Autostop is evaluated only after the final active workload ends and deferred
post-workload synchronization completes. Because there is intentionally no
host daemon, an unattended local session that exits may leave the sandbox
running until the next reconciliation. This is reported behavior, not false
autostop success.

Plain `stop` and `rm` refuse a sandbox with any active session. Forced removal
closes admission, terminates all provider sessions, waits for terminal state,
then follows the existing forced synchronization/discard contract. Local force
rechecks the recorded dtach process tree and socket before signaling, but the
untrusted guest runs under one UID: a complete same-UID substitution of the
tree and its guest-owned identity state can redirect that guest-local signal.
If the later forced synchronization or discard transition fails, teardown
stops at that failure and the original tree may remain alive. Effects never
cross the selected sandbox. Retrying force, including its eventual
whole-sandbox stop or removal, is the recovery path; v1 does not promise that
an adversarial guest cannot preserve one session against a failed forced
transition. An attached client is just one connection to a session; its
disappearance never proves that the workload exited.

For a later Cloudflare adapter, each provider session maps to one explicit
Sandbox SDK session/PTY and the gateway catalog holds a bounded collection of
session records rather than one active lease. The container remains keepalive
while any session is active. R2 publication occurs only at a quiescent boundary
after the exact provider writer universe has ended; otherwise the prior backup remains the
last durable revision. Reconciliation may defer that publication until the
next authenticated gateway operation rather than adding a scheduler.

## Alternatives

1. **Transparent provider adapters (chosen):** private dtach sessions locally, native
   sessions remotely. This reuses mature primitives and keeps one UX.
2. **Resident host broker around `msb exec`:** rejected because it adds daemon
   installation, IPC authentication, host process recovery, output storage,
   and reboot behavior solely to reproduce dtach.
3. **Use private guest tmux:** rejected because nested tmux is common, tmux
   intercepts prefix/window commands, and its status, screen, configuration,
   and terminal-emulation behavior would leak through an allegedly transparent
   adapter.
4. **Require users to use tmux themselves:** rejected because it does not
   provide a portable LibreSBX contract and is the usability gap being solved.
5. **Build a custom PTY carrier:** rejected because dtach already supplies the
   required single-process detach/attach primitive without multiplexing.
6. **Wrap every PTY automatically:** rejected for v1 because it changes direct
   terminal semantics and adds a guest dependency to existing runs.

## Simplicity Case

- **Simplest complete design:** One opt-in flag, two lifecycle commands, one
  narrow provider session capability, private dtach sessions locally, and native
  provider sessions remotely.
- **Added machinery:** Session inventory is required to select among multiple
  terminals; reconciliation is required because a detached workload can exit
  without a host client; a fixed guest wrapper is required to preserve exact
  argv and exit status through dtach.
- **Deferred until measured:** Default-on detachable terminals, custom names,
  collaboration, recording, force-attach, automatic dtach installation, and
  background cleanup wait for actual adoption or support evidence.
- **Complexity removed:** No host daemon, custom multiplexer, output database,
  replay log, scheduler, cross-provider registry, nested terminal multiplexer,
  or single-session admission rule.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Preserve multiple active workloads and sessions per sandbox. | This is an existing, heavily used LibreSBX contract. |
| 2 | Make detachable execution opt-in with `--detachable`. | It adds capability without changing current PTY behavior or nesting users unexpectedly. |
| 3 | Use `sessions` and `attach` as provider-neutral commands. | Users need discovery and reconnection independently of provider implementation. |
| 4 | Use provider-assigned sandbox-local session numbers and one shared CWD-first, global-second singular sandbox resolver; bare attach narrows an ambiguous scope by matching sessions. | Sandbox scoping keeps numbers short, shared explicit resolution prevents drift, and session-aware bare attach avoids false sandbox ambiguity. |
| 5 | Intercept `Ctrl-P Ctrl-Q` in the host client. | One portable detach gesture must not depend on guest configuration or reach the application. |
| 6 | Use one private dtach socket per local Microsandbox session with dtach input scanning disabled. | It is an off-the-shelf single-PTY carrier without tmux's window, prefix, screen, or nesting behavior. |
| 7 | Use an image-provided `dtach` when `command -v` finds one, otherwise use LibreSBX's bundled static fallback. | The fast path avoids an unnecessary copy, while custom images remain detachable without package installation or modification of image-owned software. |
| 8 | Treat provider inventory as authoritative and reconcile lazily. | It supports reconnecting from another client without a drifting host registry or scheduler. |
| 9 | Keep detached workloads active for stop/remove and autostop purposes. | Attachment loss is not process exit. |
| 10 | Promise no historical output beyond what a provider naturally buffers. | dtach deliberately keeps no screen history while Cloudflare has a bounded ring; durable recording is a separate product. |
| 11 | Preserve dtach's native multiple-client attachment semantics. | Raw clients share one PTY, including input, output, and the most recent terminal size, without adding a collaboration protocol. |
| 12 | Snapshot remote state only at a quiescent no-writer boundary. | Concurrent session writes make per-session-completion snapshots falsely consistent. |
| 13 | Let adapters allocate stable sandbox-local numbers, with the local adapter atomically claiming the first free number. | Numeric targets reduce typing on narrow and mobile terminals without adding user-selected names or a host registry. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | The image does not provide dtach. | Low | Stage LibreSBX's bundled static fallback in a private runtime directory. |
| 2 | Guest code tampers with private dtach sockets or status artifacts. | Medium | Guest is already untrusted and can kill peer processes; use restrictive paths, validate and bound all returned data, report disappearance/uncertainty, and derive no host effects from it. |
| 3 | A detached workload exits before any client returns. | Medium | Lazy reconciliation completes deferred sync; do not claim immediate autostop or retain an output journal. |
| 4 | Concurrent sessions modify Git state while another session exits. | High | Do not equate individual exit with quiescence or remote durability; synchronize/backup only through the existing coordinated boundary and document shared-workspace concurrency. |
| 5 | Transport failure is ambiguous between detach and session death. | Medium | Query provider liveness; report uncertain if it cannot be established; never terminate or replay automatically. |
| 6 | A TUI does not redraw cleanly because dtach retains no screen. | Medium | Forward size, request redraw with `SIGWINCH`, test supported agents, document the no-history floor, and leave ordinary PTYs unchanged. |
| 7 | Cloud container loss destroys active sessions. | High | Keep alive while active, retain the last quiescent backup, and state clearly that live-process checkpointing is not promised. |
| 8 | Session inventory grows without bound. | Low | Inventory contains live and narrowly pending records only; reconcile/remove terminal records and cap provider responses. |

## Success Criteria

- [ ] Existing ordinary local `run`, `exec`, concurrent-workload, PTY, signal,
  host-paste, synchronization, and lifecycle behavior remains unchanged when
  `--detachable` is absent except for the intentional shared CWD-first/global-
  second singular name/fragment precedence.
- [ ] Two detachable commands run concurrently in one Microsandbox, appear as
  distinct live sessions, and can be detached and reattached independently.
- [ ] `Ctrl-P Ctrl-Q` returns the client successfully without those bytes
  reaching the guest and without ending the workload.
- [ ] Abrupt client termination leaves the local dtach-backed workload live and
  a later `attach` reconnects to the same PTY.
- [ ] Terminal resize, raw input/output, foreground `Ctrl-C`, agent TUI
  redraw, and remote exit status work through initial attach and reattach.
- [ ] `sessions` table, quiet, and JSON output are deterministic, bounded,
  sanitized, selector-scoped, and show attachment state.
- [ ] Missing/ambiguous sandbox selectors, missing session numbers,
  noninteractive use, missing dtach, exited
  sessions, and uncertain liveness produce actionable failures without
  starting another workload.
- [ ] Two simultaneous clients share one session's input, output, and terminal
  size; one disconnect leaves it attached until the final client disconnects.
- [ ] Bare `sbx attach` prefers exactly one CWD-associated sandbox with a live
  detachable session, otherwise exactly one such global sandbox, then requires
  exactly one live detachable session in it; ambiguity reports candidates
  without side effects.
- [ ] Managed `--name`, `exec`, `sync`, `attach`, `cp`, and future singular
  operations use one provider-neutral CWD-first/global-second resolver; local
  and future remote adapters contain no alternate precedence implementation.
- [ ] Existing-directory selectors remain canonical launch-directory
  selectors, never name fragments, and singular commands require exactly one
  associated sandbox while multi-target commands retain documented cardinality.
- [ ] Plain stop/remove refuse any active detachable session; force terminates
  all sessions under closed admission before completing the existing cleanup
  contract.
- [ ] A detached session is still counted in `ls` active workloads, and
  autostop never stops a sandbox while any workload remains.
- [ ] An exited detached session is reconciled without replay, committed Git
  work is not silently lost, and unavailable host sync context remains visibly
  pending.
- [ ] Guest-controlled dtach/status output cannot inject terminal controls,
  select host paths, construct host argv, escape bounds, or cause a different
  sandbox/session to be managed.
- [ ] Host tmux nesting tests prove LibreSBX creates no inner tmux server,
  status line, prefix, window, or screen model; dtach input scanning is disabled
  and every non-detach byte is forwarded unchanged.
- [ ] Reattach forwards the current size and `SIGWINCH` without injecting
  `Ctrl-L`, and the documented contract does not promise detached scrollback.
- [ ] The provider session contract has a deterministic fake implementation,
  and the local adapter passes the same multi-session lifecycle contract tests
  intended for Cloudflare.
- [ ] The Cloudflare wish is revised to depend on this contract, replace its
  single active lease with bounded per-session records, keep the container
  alive while any session runs, and publish backups only at quiescence.

## Next Step

Crystallize this draft, run independent design review, then create a focused
wish whose first implementation target is local Microsandbox. Revise the
Cloudflare provider wish before executing it.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** REVIEW REQUIRED
- **Reason:** Native simultaneous dtach attachment and the remote quiescence
  dependency changed the reviewed content.
- **Prior review:** The 2026-08-03 SHIP digest covered the earlier
  single-client design and is superseded for this revision.
- **Required next step:** Record a fresh independent review of this exact
  design content before treating it as approved.
<!-- genie-design-review:end -->
