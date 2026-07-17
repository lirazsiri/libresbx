# Wish: Docker SBX Interface Compatibility

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `docker-sbx-interface-compatibility` |
| **Date** | 2026-07-18 |
| **Author** | Codex with user direction |
| **Appetite** | medium |
| **Branch** | `feature/docker-sbx-interface-compatibility` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Add a broad but deliberately shallow Docker Sandboxes-style command surface to
LibreSBX. The implementation is an argv classifier and translation layer over
LibreSBX's existing managed run path and the installed open-source Microsandbox
CLI; commands without a faithful existing primitive are rejected and deferred
instead of being reimplemented.

## Scope

### IN

- Add deterministic top-level routing for managed runs, Docker-compatible
  translations, and explicitly unsupported Docker commands. Unknown operands
  remain on LibreSBX's existing managed path; they are never reinterpreted as
  provider-native Microsandbox commands.
- Normalize `sbx run [--cpus COUNT] [-m SIZE|--memory SIZE] claude|codex
  [WORKSPACE] [-- AGENT_ARGS...]`, current `sbx claude`, current `sbx codex`,
  and executable shorthand into the existing LibreSBX planner/session; add
  `sbx run [--cpus COUNT] [-m SIZE|--memory SIZE] -- COMMAND [ARG...]` for
  arbitrary workloads. The only workspace-candidate spellings are `.`, `..`,
  absolute paths, and tokens beginning `./` or `../`; later local validation
  requires the candidate to resolve to an existing directory. All bare relative
  tokens, including `project`, `README.md`, and `prompt`, remain legacy agent
  arguments even if a matching filesystem entry exists. At most one workspace
  candidate is allowed, and it may be followed by `-- AGENT_ARGS`; every token
  after that separator is preserved exactly. Inputs not recognized as this
  added grammar preserve the existing `sbx run PROFILE [LEGACY_AGENT_ARGS...]`
  managed interpretation unchanged.
- Resolve the one validated `WORKSPACE` against the outer invocation cwd, then
  use that resolved directory as the effective managed project cwd for
  host-owned `ConfigStore` project lookup, default or selected template resolution,
  `Invocation.cwd`, cwd projection, plan identity/sandbox naming, and every
  subsequent managed planning/session operation. The outer cwd is used only to
  resolve the workspace token; the workspace token is not agent argv. With no
  workspace, the invocation's current cwd remains the effective project cwd.
- Translate the directly representable Docker-style surface: `ls` including
  JSON/quiet, `exec` including interactive/TTY/env/workdir/user plus stopped-
  guest start, multi-name `stop`, forced multi-name `rm`, plain `cp`, and
  `version`. Provide exactly the separate provider-health forms `sbx diagnose`,
  `sbx -D diagnose`, and `sbx --debug diagnose`, translating to `msb doctor`
  and `msb --debug doctor`; local `sbx diagnose --help` performs no provider
  call.
  No other `diagnose` token is accepted: reject Docker `--output`/`--upload`,
  Microsandbox `--fix`/`-y`, and all other operands/options before activity.
  Repair flags are excluded because they mutate host state. `diagnose` is not
  presented as Docker compatibility.
- Preserve argv, stdio, exit status, and signals across translated commands and
  provider calls; support the top-level Docker `-D`/`--debug` spelling where
  Microsandbox has an equivalent diagnostic flag.
- Before lifecycle recognition, give every existing LibreSBX-only global option
  precedence: if `--no-kvm`, network/ptrace, bind/ro-bind, cpu/memory/env/
  template/save/dry-run, or any of their existing split/attached value forms
  appears before the first operand, keep the entire invocation on the legacy
  managed path. Only `-D`/`--debug` is a compatibility-global prefix for a
  recognized lifecycle command.
- Reject known Docker commands and flags that lack faithful existing semantics
  with actionable messages that name the supported alternative or deferral.
- Add local top-level and per-command help that performs no provider call, and
  update README, `sbx.1`, deterministic tests, and installed-wheel tests to
  distinguish compatibility claims from LibreSBX/Microsandbox extensions.

### OUT

- Docker binaries, Docker Desktop, Docker login/logout, Docker daemon/account/
  organization state, telemetry, or any Docker runtime integration.
- `create`, detached run/exec, explicit `--name` reattachment, clone mode,
  Docker image templates, kits, multiple Docker workspaces, or agents beyond
  the existing Claude/Codex contracts; these require managed lifecycle or
  identity behavior beyond argv translation.
- Docker policy, stored-secret, ports, reset, template-management, TUI,
  completion, setup, or experimental kit emulation.
- `cp --follow-link`, `rm --all`, exec env-file/privileged/detach options,
  diagnose `--output`/`--upload`/`--fix`/`-y`, Docker table/JSON schemas, or
  byte-for-byte Docker diagnostics where Microsandbox v0.6.6 has no direct
  equivalent.
- A registry, compatibility database, daemon, protocol, state machine, custom
  VMM/controller, image builder, or changes to the thin Microsandbox backend.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Classify argv once before legacy option parsing or resource activity. | Routing cannot safely fall back after a partially executed parser or provider command. |
| 2 | Keep every managed run spelling on the existing planner/session. | Authentication, templates, config, identity, bootstrap, dry-run, bwrap/KVM behavior, exits, and signals must not fork. |
| 3 | Translate only options with direct Microsandbox v0.6.6 primitives. | The user requested interface glue and explicitly authorized deferral instead of new infrastructure. |
| 4 | Add `cp` to the compatibility slice and expose `diagnose` only as provider health. | `msb copy` directly supports the constrained copy contract; plain/debug `msb doctor` is useful read-only glue but is not a Docker-compatible command. |
| 5 | Start a stopped sandbox before compatible `exec`. | Docker documents this behavior and Microsandbox exposes `inspect`, `start`, and `exec` directly. |
| 6 | Known unsupported Docker commands fail; every other non-lifecycle operand stays on the existing managed route. | This preserves current LibreSBX command behavior and prevents an unknown workload name from unexpectedly becoming a provider control command. |
| 7 | Promise semantic command compatibility, not Docker output identity. | Microsandbox resource data cannot honestly reproduce Docker-specific agent, port, workspace, and account fields. |
| 8 | Defer `create`/`--name` together. | Faithful reattachment requires managed identity/spec persistence and an acquire-without-workload lifecycle, which is more than translation glue. |
| 9 | Require `rm -f|--force`; reject unforced `rm` before provider activity. | Microsandbox has no faithful Docker confirmation/stop-before-remove behavior, while forced removal maps directly. |
| 10 | Lifecycle targets are any resources the caller is already authorized to address through `msb`. | The wrapper translates argv and does not add a LibreSBX ownership registry or narrow the provider's existing authority. |
| 11 | Recognize a `run` workspace lexically, then validate it locally outside the pure classifier. | Only `.`, `..`, absolute paths, `./…`, and `../…` are unambiguous against legacy agent args; existence and directory type require filesystem access. |
| 12 | Existing LibreSBX-only global options before the first operand win over lifecycle names. | `sbx --no-kvm ls`, `sbx --dry-run exec`, and `sbx --template dev stop` must retain their established managed meaning and perform no provider control call. |
| 13 | A validated workspace replaces the managed project cwd after resolution against the outer cwd. | Config, templates, invocation projection, identity, naming, planning, and session behavior must describe the requested workspace rather than the shell directory that launched `sbx`. |
| 14 | Keep `diagnose` read-only and grammar-closed. | Plain/debug doctor is direct health glue; forwarding output/upload/repair or arbitrary provider flags would overclaim compatibility or authorize host mutation. |

## Simplicity Case

- **Simplest complete design:** one pure top-level classifier, one normalized
  managed-run route, small allowlisted argv translations, one subprocess
  boundary, and one explicit unsupported-name set.
- **Added machinery:** command-specific parsing exists only where Docker and
  Microsandbox spell the same primitive differently; `exec` performs one
  inspect/start preflight because stopped-target behavior is a current
  compatibility criterion.
- **Deferred until measured:** add `create`/`--name`, ports, policy, secrets,
  completion, or output schemas only when a concrete user story justifies the
  non-translation behavior and its persistent or platform-specific semantics.
- **Complexity removed:** no Docker dependency, daemon, registry, durable
  compatibility state, background process, recovery loop, output emulation
  layer, custom controller, or alternate sandbox runtime.

## Dependencies

**depends-on:** sandbox-environment-templates
**blocks:** none

## Success Criteria

- [x] Explicit `run`, Claude/Codex shorthand, and absolute executable
  shorthand share the existing managed planning/session path; `run --` safely
  carries arbitrary relative commands and exact arguments. Workspace recognition
  follows the lexical rule and validates one candidate as an existing directory
  without adding filesystem access to the classifier.
- [x] The one validated workspace is resolved against the outer cwd and becomes
  the effective project cwd for config/template discovery, `Invocation.cwd`,
  cwd projection, plan identity/sandbox name, and all managed planning/session
  behavior; it is removed from agent argv. If omitted, the current cwd remains
  effective.
- [x] `ls`, `exec`, `stop`, forced `rm`, validated `cp`, and `version` map only
  their directly supported options to exact Microsandbox argv and preserve
  process I/O and outcomes; plain `diagnose` maps to `msb doctor` and debug
  `diagnose` maps to `msb --debug doctor` only as provider health, outside the
  Docker compatibility surface, rejecting every other token without provider
  activity.
- [x] Compatible `exec` starts a stopped target before execution and fails
  before the workload for missing targets, malformed inspection, or failed
  starts.
- [x] Known unsupported Docker commands/options fail before provider activity
  with a precise boundary message; every other unknown operand retains the
  existing managed-workload interpretation and never falls through to `msb`.
- [x] Existing global flags, config/save behavior, environment templates,
  bwrap selection, managed identity, authentication, dry-run, agent bootstrap,
  and disabled/KVM runtime behavior remain regression-free; a LibreSBX-only
  global option before the first operand forces the whole legacy managed route
  and causes no lifecycle provider call.
- [x] Top-level and local command help, README, manual, unit/contract tests, and
  installed entry points name the exact compatibility subset, semantic-output
  boundary, managed unknown-command behavior, and deferred features without
  claiming Docker parity; `diagnose` is labeled provider health.

## Execution Strategy

### Wave 1 (core translation)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4 — public CLI routing plus stopped-session orchestration | `engineer-complex` / high | Implement the classifier, managed normalization, direct translations, unsupported boundaries, and deterministic behavioral coverage. |

### Wave 2 (delivery and regression, after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — public documentation and installed-entry validation | `engineer-standard` / high | Complete user-facing documentation, packaging coverage, and full regression validation without broadening the translation contract. |

The groups are sequential because both exercise the public CLI contract and the
second validates and documents the finalized behavior from the first. One
writer works in the dedicated topic worktree at a time.

## Execution Groups

### Group 1: Route and translate the supported interface

**Goal:** Deliver the complete translation-only runtime surface with exact,
testable routing and no new sandbox subsystem.

**Deliverables:**
1. Add a focused compatibility module that classifies top-level argv, parses
   only the supported Docker-style subset, and returns managed or provider
   execution requests without acquiring resources.
2. Normalize explicit `run` and existing shorthand into the current CLI path.
   The exact added grammar is `sbx run [--cpus COUNT]
   [-m SIZE|--memory SIZE] claude|codex [WORKSPACE] [-- AGENT_ARGS...]` or
   `sbx run [--cpus COUNT] [-m SIZE|--memory SIZE] -- COMMAND [ARG...]`:
   CPU/memory flags occur after `run` and before the agent/separator; `-m SIZE`
   and `--memory SIZE` are exact aliases; tokens after `--` are copied exactly.
   The pure classifier marks only `.`, `..`, absolute paths, and tokens beginning
   `./` or `../` as workspace candidates. A later local validation step requires
   that candidate to resolve to an existing directory: `.`, `..`, existing
   `./dir`, `../dir`, and `/absolute/dir` succeed; nonexistent candidates and
   candidates resolving to files fail before acquisition. Bare `project`,
   `README.md`, `prompt`, and every other bare relative token are legacy agent
   args regardless of filesystem contents. Only one workspace candidate is
   accepted; it may be followed by `-- AGENT_ARGS`. Thus bare Docker workspace
   syntax is intentionally not compatible—use `./project` instead of `project`.
   Resolve the validated workspace against the outer invocation cwd and remove
   its token from agent argv. The resolved directory then replaces the managed
   project cwd for host-owned `ConfigStore` project lookup, default/selected template
   resolution, `Invocation.cwd`, cwd projection, plan identity/sandbox naming,
   and every later managed planning/session step; the outer cwd has no further
   semantic role. With no workspace, retain the current cwd as today.
   When no workspace candidate is recognized,
   `sbx run PROFILE [LEGACY_AGENT_ARGS...]` passes unchanged to the existing
   managed parser. A second candidate and Docker-only run flags (`--detach`,
   `--name`, ports, secrets, and multiple workspaces) fail before acquisition;
   every new-grammar `run` option not listed here is rejected locally.
3. Implement exact Microsandbox translations for `ls`, `exec`, `stop`, forced
   `rm`, validated `cp`, and `version`; bracket stopped-target exec with inspect
   and start while preserving exit/signal outcomes. Implement the separately
   labeled provider-health grammar as exactly `sbx diagnose` -> `msb doctor`
   and `sbx -D diagnose`/`sbx --debug diagnose` -> `msb --debug doctor`.
   `sbx diagnose --help` is local. Reject every other trailing or prefixed
   `diagnose` token before provider activity, explicitly including Docker
   `--output`/`--upload` and Microsandbox `--fix`/`-y`; never expose repair.
4. Define `exec` as `sbx exec [-i|--interactive] [-t|--tty]
   [-e ENV|--env ENV] [-w DIR|--workdir DIR] [-u USER|--user USER]
   NAME [--] COMMAND [ARG...]`, where `ENV` is `NAME=VALUE` or `NAME`.
   A literal assignment is preserved; a bare name is resolved from the host
   environment locally or fails before provider activity if unset. Preserve
   option/env order while selecting exactly one provider mode: neither
   interactive nor TTY emits `--no-tty`; interactive alone emits `--stream`;
   and TTY alone or with interactive (`-t`, `--tty`, `-it`, `-ti`, or separate
   aliases) emits `--tty`. Reject missing targets/commands, malformed env names,
   detach/privileged/env-file, and unsupported option clusters.
5. Accept forced removal with the flag anywhere among operands, including
   `sbx rm -f a` and `sbx rm a --force`: require at least one `-f|--force`,
   preserve name order, and translate only the forced form. Reject missing
   force, missing names, `--all`, and every unknown flag before provider
   activity. Validate `sbx cp SRC DST` so exactly one
   endpoint is `NAME:/absolute/path`, the other is local, and zero/two sandbox
   endpoints, relative sandbox paths, flags, or extra operands fail locally.
6. Treat lifecycle names as provider resource names under the caller's existing
   Microsandbox authorization, with no managed-resource ownership restriction.
   Add known-unsupported Docker command/option errors; keep all other operands
   on the existing managed route, with no fallback after side effects.
7. Add local `sbx COMMAND --help`/`sbx help COMMAND` handling for every added
   command and top-level help, all without invoking `msb`; label `diagnose` as
   the provider-health alias `msb doctor`, outside Docker compatibility, and
   document its closed plain/debug grammar and non-mutating boundary.
8. Add pure parser/argv tests and fake-process CLI contract tests covering
   valid forms, hostile/ambiguous argv, errors, output, exits, and signals.
9. Add a Group-1 installed-entry smoke test for both `sbx` and `libresbx`, plus
   minimum top-level/local help and unknown-managed-routing coverage, so the
   first wave is independently usable before the full documentation wave.
10. Route before lifecycle parsing: if any existing LibreSBX-only global option
    appears before the first operand—including `--no-kvm`, network/ptrace,
    bind/ro-bind, cpu/memory/env/template/save/dry-run and their existing value
    forms—return the entire argv to the legacy managed parser. Only a leading
    `-D`/`--debug` may prefix recognized compatibility lifecycle commands.

**Acceptance Criteria:**
- [x] `sbx run claude -- --continue` and `sbx claude --continue` reach equivalent
  managed plans/calls; the same holds for Codex and executable/run-- commands.
  Token tests lock post-`run` `--cpus`, `-m`/`--memory`, exact post-separator
  argv, local rejection of every excluded form, and unchanged
  `sbx run PROFILE [LEGACY_AGENT_ARGS...]` behavior whenever no workspace
  candidate is recognized. Workspace cases explicitly cover `.`, `..`,
  existing `./`/`../`/absolute directories, nonexistent candidates, file
  candidates, multiple candidates, an explicit workspace followed by
  `-- AGENT_ARGS`, and bare `project`/`README.md`/`prompt` tokens even when
  matching entries exist.
- [x] A contract test launches from an outer cwd different from the explicit
  workspace and proves the resolved workspace drives the host-owned `ConfigStore`,
  default/selected template lookup, `Invocation.cwd`, cwd projection, plan
  identity/sandbox name, and subsequent planning/session calls; the workspace
  token is absent from agent argv. A paired omitted-workspace case proves the
  outer current cwd remains effective, and multiple candidates fail locally.
- [x] Every supported lifecycle form produces locked token-by-token `msb`
  argv, including JSON/quiet list; exec's `--no-tty`/`--stream`/`--tty` mapping
  for short/long interactive and TTY aliases, literal and host-resolved env,
  stopped start, ordered names, force before/after names, forced-only removal,
  validated copy, provider-health doctor, debug, and version reporting.
- [x] Diagnose argv is locked exactly: plain emits `msb doctor`; `-D` and
  `--debug` emit `msb --debug doctor`; `diagnose --help` is local; output/upload,
  `--fix`/`-y`, extra operands, duplicate/misplaced debug, and every unknown
  option return a local error with no inspect/doctor/other provider process call.
- [x] Unsupported commands and flags perform no provider call, explain the
  translation boundary, and name a usable LibreSBX/Microsandbox alternative
  when one exists.
- [x] Unrecognized operands preserve the existing managed-workload route and
  its argv, cwd, environment, stdio, exit status, and signal behavior; they do
  not invoke a provider control command.
- [x] `sbx --no-kvm ls`, `sbx --dry-run exec`, `sbx --template dev stop`, and
  each split/attached value form of every existing LibreSBX-only global option
  remain wholly managed and make no lifecycle provider call; `sbx -D ls` and
  `sbx --debug exec ...` alone exercise compatibility-global prefix routing.
- [x] Existing managed and bwrap tests show no alternate auth/template/identity
  or agent-bootstrap implementation was introduced.
- [x] Both installed entry points pass a smoke covering managed `run`, one
  lifecycle translation, unknown-managed routing, unsupported failure, and
  local top-level/per-command help without a provider call.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_cli.py tests/test_cli_contract.py tests/unit/test_sbx_compat.py -q -ra
```

**depends-on:** none

---

### Group 2: Document, package, and regression-test the interface

**Goal:** Make the compatibility contract discoverable and prove both installed
entry points retain the full existing LibreSBX behavior.

**Deliverables:**
1. Update CLI help, README, and `sbx.1` with command examples, supported flags,
   exact `run`/workspace/`-m`, exec aliases/env resolution, force-anywhere `rm`,
   and `cp` grammar; document LibreSBX-global routing precedence, the `./project`
   workaround for intentionally unsupported bare Docker workspace syntax, the
   workspace-as-effective-project-cwd behavior and omitted-workspace default,
   semantic-output boundary, provider target authority, exact read-only
   plain/debug `diagnose` grammar, managed unknown operands, and deferred
   features.
2. Extend docs and packaging tests so both `sbx` and `libresbx` installed entry
   points expose the same compatibility dispatcher and no Docker dependency.
3. Run focused, docs, architecture, packaging, and complete deterministic test
   suites; fix only wish-scoped regressions.

**Acceptance Criteria:**
- [x] Help, README, and manual agree on the supported command matrix and never
  claim full Docker compatibility or Docker-backed execution; they state the
  lexical workspace rule, `./project` migration, global-option precedence,
  aliases, host-env failure behavior, forced-only removal grammar, workspace
  effects on managed config/template/identity/planning, and diagnose's rejection
  of Docker output/upload and Microsandbox repair flags.
- [x] Installed-wheel tests cover managed `run`, one translated lifecycle
  command, unsupported-command failure, unknown managed routing, and local help
  through both console entry points.
- [x] Architecture tests keep the translator above the thin Microsandbox
  adapter and reject new Docker/runtime/state dependencies.
- [x] The complete deterministic suite passes independently of Docker, network,
  or a real VM capability.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_docs.py tests/test_packaging.py tests/test_architecture.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** route-and-translate-the-supported-interface

---

## QA Criteria

_What must be verified on main after merge._

- [x] Daily Docker-style commands (`run`, `ls`, `exec`, `stop`, `rm`, `cp`,
  `version`) operate through LibreSBX/Microsandbox only; `diagnose` operates as
  a separately labeled provider-health alias.
- [x] Provider-health argv is closed to plain/debug doctor plus local
  `diagnose --help`; output/upload, `--fix`/`-y`, and all extra tokens fail
  before any provider process or host mutation.
- [x] Existing `sbx claude`, `sbx codex`, absolute executable, templates,
  bwrap, KVM, config/save, dry-run, and error/exit behavior remain compatible.
- [x] An explicit single workspace becomes the complete managed project context
  after outer-cwd resolution and never reaches agent argv; omission preserves
  current-cwd behavior.
- [x] Every existing LibreSBX-only global option before the first operand keeps
  the invocation managed and makes no lifecycle provider call; only
  compatibility `-D`/`--debug` may prefix a recognized lifecycle command.
- [x] Unsupported Docker commands fail clearly and provider control is never
  inferred from an unknown operand; lifecycle targets may name any
  resource allowed by the caller's existing Microsandbox authority.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Current `sbx RELATIVE_COMMAND` users are accidentally rerouted as provider controls. | High | Keep every unknown operand on the existing managed path and require an explicit supported lifecycle command for provider control. |
| A second parser forks existing managed option semantics. | High | Normalize to the legacy parser before planning and contract-test equivalent calls. |
| Bare Docker workspace operands collide with legacy agent args. | Medium | Use a lexical workspace contract and document the deliberate compatibility loss: spell a bare directory as `./project`; test that bare tokens stay legacy regardless of filesystem contents. |
| Workspace validation succeeds but later planning still uses the launch cwd. | High | Replace the effective project cwd once, contract-test every config/template/invocation/projection/identity consumer from a different outer cwd, and assert the token is not agent argv. |
| A lifecycle-looking operand follows an existing LibreSBX global option. | High | Give all LibreSBX-only global options before the first operand routing precedence and assert no provider call for split and attached value forms. |
| Provider `doctor` flags expand health reporting into output/upload or host repair. | High | Close the grammar to plain/debug doctor plus local help; reject Docker output/upload and Microsandbox fix/yes with exact no-provider tests. |
| Lifecycle commands can mutate provider-native sandboxes. | Medium | State that they may target any resource permitted by the caller's existing Microsandbox authority and preserve, rather than broaden, that authority. |
| Microsandbox inspection JSON changes. | Medium | Isolate validation to the minimal stopped/running field and fail actionably on malformed shapes. |
| Docker's interface changes. | Medium | Name and test the supported subset; avoid a blanket parity promise. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan Review — 2026-07-18T01:22:31+08:00

- **Reviewed SHA-256:** `0a6158c6af139933846370f19d528442d2d02ae6ed373d38dbe5b0963a4f8eaa`
- **Repository commit:** `485df1c`
- **Verdict:** FIX-FIRST
- **Diagnosis:** `ambiguous-spec`; revise at the same model/effort.
- **Validation:** digest matched; focused baseline `72 passed`; complete
  deterministic baseline `407 passed, 2 skipped`.
- **HIGH:** define an honest `rm` contract because Docker's confirmation and
  stop-before-remove behavior do not map directly to unforced `msb rm`.
- **HIGH:** define token-level `run` grammar for flag placement, workspace
  operands, template collision, separator behavior, and legacy profile args.
- **HIGH:** define exact `exec` mappings for `-i`, `-t`, combined forms,
  environment, separator, omitted command, and unsupported flags.
- **MEDIUM:** make Group 1 independently usable with minimum help/migration and
  installed-entry routing coverage.

### Plan Re-review — Loop 1 — 2026-07-18

- **Reviewed SHA:** `4e6c34...`
- **Verdict:** FIX-FIRST
- **Validation:** complete deterministic baseline `407 passed, 2 skipped`.
- **HIGH:** make workspace recognition lexical, preserve bare relative legacy
  args, and validate the single explicit candidate later as an existing
  directory.
- **HIGH:** give all existing LibreSBX-only globals before the first operand
  precedence over lifecycle recognition, with no provider activity.
- **MEDIUM:** add Docker `run -m`, exec long interactive/TTY forms and host-env
  name resolution, plus forced `rm` flags before or after names.

### Plan Re-review — Loop 2 — 2026-07-18

- **Reviewed SHA:** `b764669...`
- **Verdict:** FIX-FIRST
- **Validation:** complete deterministic baseline `407 passed, 2 skipped`.
- **HIGH:** define how an explicit workspace changes the managed project cwd
  and every downstream config/template/invocation/projection/identity consumer.
- **HIGH:** close the `diagnose` grammar and provider argv, including explicit
  rejection of Docker output/upload and Microsandbox host-repair flags.

### Plan Re-review — Loop 3 — 2026-07-18T02:02:49+08:00

- **Reviewed SHA-256:** `022e26792adeece60b8d2897e63937f4b96a408b307de8c7daf81d44627d1aa4`
- **Repository commit:** `485df1c`
- **Verdict:** SHIP
- **Gaps:** none.
- **Validation:** focused CLI baseline `48 passed`; complete deterministic
  baseline `407 passed, 2 skipped` for existing opt-in real-runtime proofs.
- **Verified:** exact run/workspace/global-option routing, forced-only removal,
  exec transports, copy endpoints, closed read-only diagnose grammar, local
  help, Group-1 installed smoke, and translation-only architecture.

### Group 1 Execution Review — 2026-07-17T18:33:18Z

- **Reviewed commit:** `c6d01b65f75824d819831b286f2ea96348107c89`
- **Verdict:** FIX-FIRST
- **Validation:** Group 1 `132 passed`; architecture/packaging `17 passed`;
  diff and compile checks passed.
- **HIGH:** move provider subprocess, inspect/status, and start/exec ownership
  from `sbx_compat` into the existing thin `microsandbox_backend` dependency
  seam; make the translator resource-free and enforce that architecture.
- **HIGH:** reject debug-prefixed diagnose help; add the lifecycle target-
  authority warning to local help; make unsupported option errors actionable;
  and cover every boolean plus split/attached LibreSBX global precedence form.
- **MEDIUM:** reject attached post-`run` CPU/memory forms outside the approved
  grammar and present `diagnose` under a separate provider-health heading.

### Group 1 Re-review — Fix Loop 1 — 2026-07-17T18:56:10Z

- **Reviewed commit:** `a639283901d86fef40bb5a9a76b40e1987a7f910`
- **Verdict:** SHIP
- **Gaps:** none.
- **Validation:** Group 1 `170 passed`; backend/architecture/packaging
  `84 passed`; complete deterministic suite `536 passed, 2 skipped`; diff
  check passed.
- **Architecture lens:** SHIP; provider execution is solely in
  `microsandbox_backend`, `sbx_compat` is a pure translator, and tests enforce
  the boundary.
- **DX lens:** SHIP; provider-health separation, lifecycle authority, local
  help, actionable failures, and dual-entry installed smoke are verified.

### Group 1 QA Review — 2026-07-18

- **Reviewed commit:** `a639283901d86fef40bb5a9a76b40e1987a7f910`
- **Verdict:** FIX-FIRST
- **Validation:** focused changed surface `210 passed`; complete deterministic
  suite `536 passed, 2 skipped` for gated real-Microsandbox proofs.
- **HIGH:** add regression tests proving a nonzero inspect result and a failed
  stopped-target start both fail before the workload process is invoked.
- **MEDIUM:** pin positive nonzero provider exit propagation and the absence of
  stdin/stdout/stderr redirection on inherited-I/O provider calls.
- **MEDIUM:** cover the declared hostile `exec` allowlist, including
  privileged, env-file, unsupported clusters, and malformed environment names,
  with no provider activity.

### Group 1 QA Fix — Loop 2 — 2026-07-18

- **Fix commit:** `2afab6c`
- **Scope:** tests only; production behavior was unchanged.
- **Coverage added:** inspect and stopped-target start failures short-circuit
  before workload execution; inherited provider stdio and positive nonzero exit
  propagation; privileged/env-file/hostile-cluster and malformed-env rejection
  before discovery or provider activity.
- **Validation:** Group 1 `178 passed`; focused backend/CLI contract
  `98 passed`; complete deterministic suite `546 passed, 2 skipped`; diff
  check passed.

### Group 1 QA Re-review — Fix Loop 2 — 2026-07-18

- **Reviewed commit:** `2afab6c`
- **Verdict:** SHIP
- **Gaps:** none.
- **Validation:** focused compatibility/backend/CLI/architecture/packaging
  suite `220 passed`; complete deterministic suite `546 passed, 2 skipped`;
  production source diff from `a639283` was empty.
- **Verified:** inspect/start failure short-circuiting, inherited stdio, positive
  nonzero provider exits, and hostile/malformed exec rejection all have direct
  no-provider/no-workload regression ownership.

### Group 2 Implementation — 2026-07-18

- **Implementation commit:** `96c007329efda75c7e3c054f0ae40554d13c8a9c`
- **Scope:** CLI help, README, manual, documentation assertions, installed-wheel
  dual-entry coverage, provider-free routing checks, and architecture guards.
- **Validation:** focused docs/packaging/architecture suite `28 passed`;
  complete deterministic suite `549 passed, 2 skipped`; diff check passed.

### Group 2 Execution Review — 2026-07-18

- **Reviewed commit:** `96c007329efda75c7e3c054f0ae40554d13c8a9c`
- **Verdict:** SHIP
- **Gaps:** none.
- **Validation:** focused docs/packaging/architecture suite `28 passed`;
  complete deterministic suite `549 passed, 2 skipped`; diff check passed.
- **Acceptance lens:** help, README, and manual agree on the exact translation
  subset, workspace migration/effective cwd, lifecycle authority, semantic
  output, closed provider-health grammar, managed unknowns, and deferrals;
  both installed entry points are covered without a Docker dependency.
- **Architecture/QA lens:** all classifier functions are AST-identical to the
  prior commit, only help constants changed in production source, adapter
  ownership remains enforced, and no Docker runtime/state subsystem appeared.
- **DX lens:** SHIP; all sixteen local-help forms worked provider-free, invalid
  forms gave corrective guidance, the manual rendered successfully, and no
  material documentation drift was found.
- **Operational note:** a reviewer accidentally attempted one real managed run
  while sampling. No matching process remained and `msb list --format json`
  confirmed that no sandbox with the reported topic-specific name persisted;
  no cleanup mutation was necessary.

### Final Whole-Wish Review — 2026-07-18T03:30:29+08:00

- **Reviewed commit:** `96c007329efda75c7e3c054f0ae40554d13c8a9c`
- **Reviewed base:** `485df1c`
- **Wish SHA-256:** `52eccc540f05e0a2547f6134c059097b642d297333338595d47cdcefd7feeb99`
- **Verdict:** SHIP
- **Gaps:** none.
- **Validation:** Group 1 `178 passed`; docs/packaging/architecture
  `28 passed`; focused final QA `274 passed`; complete deterministic suite
  `549 passed, 2 skipped`; compile and diff checks passed.
- **Verified:** deterministic managed/provider routing, effective workspace cwd,
  exact direct Microsandbox translations, failure short-circuiting, I/O/outcome
  preservation, provider-free local boundaries, dual installed entries, and
  consistent help/docs/manual.
- **Scope:** the compatibility module remains a pure translator above the
  existing Microsandbox adapter; no Docker dependency, daemon, registry, state
  store, alternate runtime, image builder, or controller was introduced.

### Post-Rebase Integration Review — 2026-07-18T03:35:18+08:00

- **Reviewed commit:** `468177312bd4927d1caf3413f1526573148c2d46`
- **Reviewed base:** `29dc2b6aaa2cef804f8698357d115b5033071405`
- **Verdict:** FIX-FIRST
- **Validation:** focused integration review `303 passed`; complete
  deterministic suite `556 passed, 2 skipped`; compile and diff checks passed.
- **Verified:** runtime conflict resolution correctly selects the resolved
  workspace before constructing the new host-owned `ConfigStore`.
- **HIGH:** compatibility help, README, manual, wish criteria, and documentation
  assertions retained a stale repository-local `.libresbx` claim after main
  moved project configuration under the host config root. Replace that claim
  and prove a conflicting repository-local file is ignored.

### Post-Rebase Fix Re-review — 2026-07-18T03:42:28+08:00

- **Reviewed commit:** `fb277a4dd486000a3e4e3929f4489ca4b7ac9bec`
- **Verdict:** SHIP
- **Gaps:** none.
- **Validation:** focused integration/QA suite `303 passed`; complete
  deterministic suite `556 passed, 2 skipped`; compile and diff checks passed.
- **Verified:** all active public and wish language now states that workspace
  selects host-owned project configuration/default-template identity and that
  repository-local `.libresbx` remains ignored. A conflicting local file test
  proves the host-owned configuration wins. Runtime functions and provider
  behavior are unchanged.

### Post-Merge QA — 2026-07-18

- **Main commit:** `f08d708d81ae4d3dad8317ad6e78ddaaf8420a07`
- **Verdict:** SHIP
- **Validation:** complete deterministic suite `556 passed, 2 skipped`; Python
  compilation and diff checks passed on local main.
- **Workspace preservation:** the user's pre-existing staged brainstorm,
  `.gitignore` edit, and unrelated untracked files remained unchanged.

---

## Files to Create/Modify

```
.genie/wishes/docker-sbx-interface-compatibility/WISH.md
src/libresbx/sbx_compat.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
README.md
sbx.1
tests/unit/test_sbx_compat.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
tests/test_packaging.py
tests/test_architecture.py
```
