# Wish: Responsive Sandbox Management TUI

| Field | Value |
|-------|-------|
| **Status** | APPROVED |
| **Slug** | `sandbox-management-tui` |
| **Date** | 2026-07-26 |
| **Author** | Codex |
| **Appetite** | large |
| **Branch** | `wish/sandbox-management-tui` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Problem

LibreSBX's lifecycle, effective network policy, and published-port state are
spread across commands and configuration files, so a terminal user cannot
navigate and operate the managed sandbox set with the keyboard-and-mouse
workflow shown in the supplied Docker SBX reference.

## Direct-Wish Rationale

The user supplied wide and narrow screenshots and explicitly called out
highlighted start/exec keys, mouse navigation, Right/Left drill-down, sandbox
creation/removal, policy rules, and ports. Those artifacts settle the
interaction model. Read-only provider inspection also settles the boundary:
Microsandbox 0.6.6 supports the required lifecycle, creation-time policy, and
creation-time ports but exposes neither complete network audit events nor live
network mutation. A Textual application over existing/shared LibreSBX services
is therefore a direct implementation plan; a separate design phase would not
change the chosen user flow or provider constraint.

## Summary

LibreSBX will gain an explicit `sbx tui` interface for discovering, creating,
starting, stopping, entering, and removing sandboxes, plus inspecting and
editing the creation-time network policy and published-port configuration from
`sandbox-network-management`. The interface will support both mouse and
highlighted keyboard actions, use a two-pane wide layout and a drill-down narrow
layout, and make pending-versus-active network state impossible to confuse.

## Scope

### IN

- Add a bounded `tui` optional dependency extra containing Textual, compatible
  with LibreSBX's supported Python versions, and an explicit `sbx tui` command.
  A minimal install reports `install libresbx[tui]` and preserves bare `sbx`.
- Extract a narrow sandbox-management service boundary from existing CLI and
  backend operations so the TUI and command-line paths share selection,
  lifecycle, inspection, policy, and port behavior rather than shelling out to
  `sbx`.
- Render `sbx.managed=true` inventory by default with name, type/agent,
  directory, status, and available actions. An explicit “all” toggle may show
  unmanaged Microsandbox entries read-only. Refresh on entry, explicit `r`,
  and after each action rather than running a new background monitor.
- In terminals at or above the documented breakpoint, show inventory on the
  left and selected-sandbox details on the right. The breakpoint is 120
  columns. Below it, show one pane at a time: Right/Enter opens details and
  Left/Escape returns.
- Provide Overview, Network Rules, and Published Ports detail views. Show
  desired project/global settings separately from active provider settings and
  label unapplied differences as requiring a new sandbox.
- Support arrow keys, Tab/Shift-Tab, Enter, Escape, mnemonic keys displayed in
  each action label, and mouse click/scroll wherever the terminal reports mouse
  events.
- Provide New Sandbox, start, stop, exec, and remove flows with the exact
  lifecycle contract below. Suspend the TUI cleanly for interactive terminal
  handoff and require confirmation for removal.
- Add deterministic headless interaction, resize, focus, action, error, and
  plain-text rendering tests plus user documentation.

### OUT

- A Network Log or allowed-host history. Microsandbox 0.6.6 does not expose a
  complete stable audit event source, and this wish will not infer one from
  private runtime logs.
- Live policy or port mutation of an existing sandbox; edits manage desired
  creation-time state and show the `sbx --new` requirement.
- Filesystem rules, Docker SBX policy profiles, remote governance, organization
  controls, resource metrics charts, or a browser/web deployment.
- A new daemon, polling process, notification service, terminal emulator, or
  parallel sandbox execution scheduler.
- Replacing existing noninteractive CLI commands or changing bare `sbx`
  invocation behavior.
- A LibreSBX package version bump; release work owns version changes.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use Textual rather than hand-written curses escape handling. | Mouse events, focus, tables, responsive layout, and headless interaction tests are current requirements; the off-the-shelf framework is smaller and more portable than bespoke terminal machinery. |
| 2 | Add `sbx tui` explicitly. | Bare `sbx` already has workload semantics. An explicit command avoids an incompatible surprise and remains script-safe. |
| 3 | Share typed services with the existing CLI. | Running nested `sbx` subprocesses would duplicate parsing, complicate interactive exec, and create avoidable output/security boundaries. |
| 4 | Refresh only on demand and after actions. | The user asked for management, not continuous monitoring. This avoids polling state and update races while keeping displayed state understandable. |
| 5 | Show desired and active network state side by side. | Provider configuration is creation-time-only; a single merged view could falsely imply that a security policy is already enforced. |
| 6 | Treat provider and guest-derived strings as plain bounded text. | The guest and its diagnostics are untrusted and must not inject Textual markup, controls, or unbounded content into the host terminal. |
| 7 | Ship Textual as the `tui` optional extra. | The TUI is an explicit command and the current core has no runtime dependencies. Minimal/script-only installs should not bear the framework cost; enabled installs get one clear supported dependency set. |
| 8 | Preserve LibreSBX-managed lifecycle semantics. | The screenshots justify lifecycle controls, but the UI must not create a second meaning for them. New Sandbox is a fresh managed run, Start is a thin shared-service provider start, and exec/stop/remove retain current synchronization and locking invariants. |

## Lifecycle Contract

- **Inventory:** show only provider records with `sbx.managed=true` by default.
  The `a` toggle includes unmanaged records for inspection, disables every
  mutating action for them, and labels them “unmanaged.”
- **New Sandbox:** collect directory, supported agent/template, and an optional
  command, then invoke the existing managed run path with `--new`. A blank
  command opens the existing managed interactive-shell resolution. This action
  creates and immediately enters a workload; it is not create-only state.
- **Start:** call a shared internal lifecycle service for exactly one stopped
  managed sandbox. It preserves the sandbox's existing
  filesystem/configuration, participates in the existing removal-admission
  locking contract, and calls provider `start` without running a guest command.
  This wish adds no public `sbx start` command.
- **Stop:** invoke the existing managed `sbx stop SELECTOR` contract, including
  Git return, dirty-state safety, and lifecycle locks.
- **Exec:** prompt for a command defaulting to the existing interactive shell
  resolver, then invoke `sbx exec -it SELECTOR -- COMMAND...` with the selected
  sandbox's existing user/workdir defaults. No TUI-only user/workdir/env
  options are added.
- **Remove:** invoke the existing `sbx rm SELECTOR` contract after exact-name
  confirmation. No force checkbox is present in the first version.
- **Terminal handoff:** New Sandbox and Exec suspend Textual, let the existing
  managed/exec path own the TTY, then restore the prior selected inventory row
  after exit, signal, or infrastructure failure.
- **Launch diagnostics:** missing optional support emits exactly `TUI support
  is not installed; install libresbx[tui] and retry.`; noninteractive launch
  emits exactly `sbx tui requires an interactive terminal.` to stderr and exits
  nonzero.

## Simplicity Case

- **Simplest complete design:** One optionally installed Textual application launched by `sbx tui`,
  backed by small shared service functions and three detail views. Inventory is
  loaded on entry or explicit refresh; actions call the same provider adapter
  used by the CLI and then reload state.
- **Added machinery:** Textual is the only optional runtime dependency,
  justified by required mouse input, responsive layouts, focus navigation, and
  headless UI testing. A thin service module is justified because both CLI and
  TUI need the same trusted-host operations and validation.
- **Deferred until measured:** Automatic refresh becomes eligible only if
  explicit refresh proves operationally inadequate. Network Log becomes
  eligible only when Microsandbox exposes complete stable structured audit
  events. A plugin system becomes eligible only after a second independently
  maintained management surface is requested.
- **Complexity removed:** No daemon, watcher, event bus, terminal protocol,
  web server, background subprocess registry, local cache/database, custom
  widget framework, or inferred network telemetry.

## Dependencies

**depends-on:** sandbox-network-management
**blocks:** none

## Success Criteria

- [ ] `sbx tui` launches only from a TUI-enabled install on an interactive
  terminal, reports exact missing-extra and non-TTY diagnostics otherwise, and
  bare `sbx` retains its current behavior.
- [ ] Wide terminals show inventory and selected details concurrently; narrow
  terminals show one pane, Right/Enter drills in, and Left/Escape returns
  without losing selection.
- [ ] Every visible action is reachable by arrows/Tab and Enter, by its displayed
  mnemonic key, and by mouse click where mouse events are available.
- [ ] New Sandbox, stop, exec, remove, refresh, policy editing, and port editing
  share the same validation and backend behavior as their CLI equivalents;
  Start uses the exact managed-only internal service contract above.
- [ ] Interactive exec suspends/restores the application and terminal modes,
  returns to the same selection after exit, and surfaces provider exit/failure
  without corrupting the screen.
- [ ] Removal requires a confirmation that names the exact sandbox and does
  not alter state when canceled.
- [ ] Managed inventory is the default; unmanaged entries appear only under
  the explicit all toggle and remain read-only.
- [ ] Network Rules and Published Ports visibly separate desired from active
  configuration and identify any difference as pending a newly created
  sandbox; the UI never claims an existing runtime changed.
- [ ] All guest/provider-derived strings are length-bounded, control-sanitized,
  and rendered with markup disabled.
- [ ] Headless UI tests cover keyboard, mouse, focus, resize breakpoint,
  empty/error states, confirmations, service calls, exec suspend/resume, and
  pending network configuration.
- [ ] Help, README, man page, architecture/dependency tests, and installed wheel
  agree on the command and optional dependency; minimal and TUI-enabled wheel
  installs behave as documented and `[project].version` is unchanged.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — shared lifecycle/service routing (+2) | `engineer-standard` / high | Establish bounded shared read-only management services. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — subjective responsive acceptance (+2) | `engineer-standard` / high | Build the responsive read-only TUI shell with keyboard and mouse interaction. |

### Wave 3 (parallel after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 4 — interactive process lifecycle (+2), subjective terminal acceptance (+2) | `engineer-complex` / high | Add managed lifecycle and terminal-handoff actions. |
| 4 | engineer | 4 — stateful config mutations (+2), subjective terminal acceptance (+2) | `engineer-complex` / high | Add policy/port editing, pending-state UX, documentation, and aggregate validation. |

Complexity scoring rubric: score each group independently and record the total plus a short rationale in **Complexity**. Add:

- **+2** each for orchestration / agent-lifecycle / routing; cost / model / escalation; stateful work; subjective acceptance.
- **+1** each for multi-package work; OTel-label dependency; no deterministic test; prior rework; prompt-skill change; CI / release work.

Route the total in **Model** by portable role and reasoning effort: **0–1** →
`engineer-trivial` / low; **2–3** → `engineer-standard` / medium or high;
**4–6** → `engineer-complex` / high; **7+** → `engineer-complex` plus an
independent `final-gate` at the highest justified effort. Codex maps these to
the `genie_*` profiles; other runtimes use their matching native roles. Keep
model and effort in runtime session/agent configuration, never skill frontmatter.

## Execution Groups

### Group 1: Extract bounded read-only management services

**Goal:** Give the CLI and future TUI one typed, bounded interpretation of
managed inventory, inspection, and effective network state.

**Deliverables:**
1. Extract typed read-only inventory/inspection/policy/port service functions
   from the existing CLI/backend path into `management.py`, preserving current
   provider discovery, selection, and error semantics.
2. Model global inputs, project inputs, merged effective desired state, and
   effective active state separately. Derive selected project context only from
   the trusted `sbx.host-cwd` label and return comparison unavailable when
   context or inspection is missing.
3. Sanitize and bound every provider/guest-derived field before returning a
   presentation model; keep unmanaged entries identifiable and non-mutable.
4. Add deterministic service tests for inventory selection, network comparison,
   malformed/hostile data, missing project context, and provider errors.

**Acceptance Criteria:**
- [ ] Service tests prove managed-only and all-inventory modes, trusted
  project-context derivation, the four distinct network states, exact effective
  comparison, and unavailable comparison.
- [ ] Security-focused tests feed control characters, ANSI, markup syntax,
  wide Unicode, multiline values, and oversized strings through every visible
  field and observe inert bounded service values.
- [ ] Existing list, provider discovery, and network-management tests remain
  green; this group adds no framework dependency, mutation, timer, watcher,
  subprocess cache, or package version change.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_management.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli.py tests/test_cli_contract.py -q -ra
```

**depends-on:** sandbox-network-management

---

### Group 2: Build the responsive read-only TUI shell

**Goal:** Present the shared inventory/details model through the requested
wide/narrow, keyboard-and-mouse navigable terminal interface.

**Deliverables:**
1. Add a bounded Textual dependency under `[project.optional-dependencies].tui`,
   mirror that dependency in the existing `test` extra so current CI's
   `.[test]` install can collect Pilot tests, route `sbx tui` through
   `sbx_compat.py`, and implement exact missing-extra/non-TTY diagnostics
   without changing bare `sbx`.
2. Add `tui.py` with inventory, Overview/Network Rules/Published Ports
   details, wide split layout, narrow drill-down layout, keyboard focus/actions,
   mouse selection/scroll, managed/all toggle, empty state, explicit refresh,
   and recoverable error presentation.
3. Render only bounded service values with markup disabled and retain selection
   across refresh and resize.
4. Add Textual Pilot tests plus minimal-install and TUI-extra packaging tests.

**Acceptance Criteria:**
- [ ] CLI/packaging tests prove `sbx tui` routing, exact missing-extra and
  non-TTY failures, successful optional-extra import, and unchanged bare
  invocation in a minimal wheel install.
- [ ] Textual Pilot tests prove wide/narrow layouts, Right/Enter and
  Left/Escape navigation, arrows/Tab focus, mnemonic keys, mouse selection,
  scroll, resize without lost selection, managed/all toggle, empty inventory,
  explicit refresh, and retry after an inspection failure.
- [ ] Hostile presentation values remain inert and bounded with markup
  disabled.
- [ ] This group introduces no mutating action, background timer, watcher,
  subprocess cache, or package version change.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_management.py tests/unit/test_tui.py \
  tests/unit/test_sbx_compat.py tests/test_cli.py tests/test_cli_contract.py \
  tests/test_architecture.py tests/test_packaging.py -q -ra
```

**depends-on:** Group 1

---

### Group 3: Add managed lifecycle and terminal-handoff actions

**Goal:** Make common sandbox lifecycle operations usable through identical
keyboard and mouse affordances while preserving CLI safety and terminal state.

**Deliverables:**
1. Extend the shared service with the exact internal Start contract above plus
   New Sandbox, stop, exec, and remove calls that reuse the existing managed
   run/provider adapter, selector rules, Git-return behavior,
   admission/workload locks, image ownership, and error normalization.
2. Add visible mnemonic buttons/labels and matching Textual actions for each
   operation, enable/disable them from current status, and refresh inventory
   only after a completed action or explicit `r`.
3. Implement the New Sandbox form and remove confirmation screen. New Sandbox
   always uses the existing managed run with `--new`; removal names the exact
   target and cancellation is side-effect-free.
4. Suspend the Textual application for interactive exec, restore terminal
   modes and the prior selection after every normal, nonzero, signaled, or
   provider-failure exit.
5. Add headless service/action tests and PTY-backed terminal restoration
   coverage.

**Acceptance Criteria:**
- [ ] Keyboard Enter/mnemonic and mouse click dispatch the same exact service
  call for New Sandbox, start, stop, exec, and remove; unavailable actions
  cannot be invoked.
- [ ] New Sandbox validates directory and supported agent/template choices,
  always selects `--new`, and enters the requested command or existing
  interactive-shell resolution; it never creates idle provider-only state.
- [ ] Start accepts exactly one stopped managed selector, participates in the
  removal-admission contract, preserves provider state, and runs no guest
  command.
- [ ] Remove cancellation causes no provider call, confirmation identifies the
  exact sandbox, and successful removal preserves existing Git-return and busy
  workload protections.
- [ ] PTY tests prove exec suspension/restoration across exit zero, nonzero,
  signal, and infrastructure failure without duplicated keystrokes, stuck
  mouse mode, or a corrupted screen.
- [ ] Refresh happens on entry, explicit `r`, and completed actions only; no
  timer or monitoring process is introduced.
- [ ] Unmanaged entries expose no mutating lifecycle action.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_management.py tests/unit/test_tui.py \
  tests/unit/test_sbx_compat.py tests/test_cli.py tests/test_cli_contract.py \
  tests/unit/test_microsandbox_backend.py tests/unit/test_git_return.py \
  -q -ra
```

**depends-on:** Group 2

---

### Group 4: Add policy and port editing with explicit pending state

**Goal:** Manage desired creation-time network rules and port mappings from the
TUI without implying that an existing sandbox was changed.

**Deliverables:**
1. Add rule/default and port add/remove dialogs backed only by the shared
   `sandbox-network-management` validation/config services.
2. Render global inputs, project inputs, merged effective desired state, and
   effective active state separately. Compare only the effective pair and show
   prominent “new sandbox required” or “comparison unavailable” states.
3. Add active/desired toggle keys, focused-row removal, confirmation for
   non-loopback publishing, and equivalent mouse controls.
4. Add headless tests for valid/invalid edits, config failures, cancel paths,
   pending-state comparisons, global/project scope, and active provider
   inspection failure.
5. Update help, README, `sbx.1`, dependency/architecture tests, and installed
   wheel tests; run the aggregate suite without changing the package version.

**Acceptance Criteria:**
- [ ] Rule/default and port edits produce byte-for-byte equivalent config and
  validation results to their CLI commands.
- [ ] Raw global/project inputs and effective desired/active data remain
  distinct; every effective difference displays the new-sandbox requirement,
  missing context displays comparison unavailable, and no live-apply action
  exists.
- [ ] A non-loopback bind requires a confirmation that displays the exact
  address and port; cancellation leaves config unchanged.
- [ ] Keyboard, mnemonic, and mouse paths have equivalent behavior for add,
  remove, scope selection, and desired/active toggles.
- [ ] No Network Log tab, runtime-log parser, daemon, watcher, live mutation,
  or package version change appears in the implementation.
- [ ] Focused and full repository suites pass.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q -ra
```

**depends-on:** Group 2

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] At 120 or more columns, inventory and selected details remain usable
  side-by-side; below the chosen breakpoint, the one-pane drill-down works with
  keyboard and mouse in a real terminal.
- [ ] New Sandbox/start/stop/exec/remove flows work against a real Microsandbox
  sandbox, and interactive handoff restores the TUI after the guest shell exits.
- [ ] A deny-by-default policy and loopback port edit are shown as pending for
  an existing sandbox; after `sbx --new`, active inspection matches the desired
  configuration.
- [ ] `NO_COLOR`, resize, empty inventory, and recoverable provider errors
  remain legible and navigable.
- [ ] Existing noninteractive CLI, package installation, Git isolation, and
  lifecycle behavior remain unchanged.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Textual API churn affects layout or tests. | Medium | Select a bounded compatible optional dependency during execution, use public widgets/Pilot APIs only, and cover the supported Python matrix. |
| Users mistake desired rules for active enforcement. | High | Separate tables and labels, compare explicitly, and omit every live-apply affordance. |
| Interactive exec leaves the terminal in application mode. | High | Use Textual's suspend mechanism and PTY tests for success, error, and signal exits. |
| Untrusted strings inject markup or terminal controls. | High | Normalize once in the shared service, cap all fields, disable markup, and test hostile values. |
| TUI scope expands into a second product. | Medium | Limit views/actions to current lifecycle plus this wish's policy/port configuration; defer logs, metrics, profiles, and plugins. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-26T11:33:05Z

- **Target commit:** `e91e52d09e56756f87d7ebe8b8de9fc4c00e5199`
- **Artifact SHA-256:** `2af66af2310daeeaf4d7bbba83b8f0d270003e0a57af3b8234f46525bb1e44e1`
- **Verdict:** SHIP
- **Evidence:** Active-wish lint and diff checks passed; the approved network
  dependency's deterministic desired-state contract is compatible with the
  TUI's desired-versus-active model; responsive navigation, optional Textual
  packaging, managed lifecycle/terminal handoff, and internal-only Start
  contracts have no blocking gaps and require no Microsandbox changes.

---

## Files to Create/Modify

```
pyproject.toml
src/libresbx/management.py
src/libresbx/tui.py
src/libresbx/cli.py
src/libresbx/sbx_compat.py
src/libresbx/microsandbox_backend.py
tests/unit/test_management.py
tests/unit/test_tui.py
tests/unit/test_sbx_compat.py
tests/test_cli.py
tests/test_cli_contract.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_git_return.py
tests/test_architecture.py
tests/test_docs.py
tests/test_packaging.py
README.md
sbx.1
```
