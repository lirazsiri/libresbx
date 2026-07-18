# Design: Docker SBX Interface Compatibility

| Field | Value |
|-------|-------|
| **Slug** | `docker-sbx-interface-compatibility` |
| **Date** | 2026-07-17 |
| **WRS** | 100/100 |

## Problem

LibreSBX's flat wrapper grammar prevents users and simple scripts from reusing
Docker Sandboxes' familiar stable `sbx` lifecycle commands even where the
existing Microsandbox backend provides equivalent operations. The first
compatibility slice should cover the everyday command loop without importing
Docker account state, experimental features, or another sandbox runtime.

## Scope

### IN

- Add one deterministic top-level classifier with four outcomes: managed run,
  Docker-compatible lifecycle translation, explicit excluded-command error, or
  provider-native Microsandbox passthrough.
- Normalize `sbx run claude|codex` into the existing managed execution path.
- Preserve LibreSBX extensions `sbx claude`, `sbx codex`, and
  `sbx /absolute/executable [ARG...]` as aliases for that same managed path.
- Add `sbx run -- COMMAND [ARG...]` as the unambiguous managed form for an
  arbitrary relative executable and its exact argv.
- Translate stable Docker-style `ls`, `exec`, `stop`, `rm`, and `version` to
  the discovered open-source Microsandbox executable, supporting only options
  with direct current equivalents.
- Forward other unrecognized top-level operands to Microsandbox exactly,
  preserving argv, stdio, exit status, and signals, and document this as a
  LibreSBX provider-native extension rather than Docker compatibility.
- Keep existing global LibreSBX options, project config, environment templates,
  bubblewrap selection, authentication, managed identity, agent bootstrap, and
  dry-run behavior on the unified managed-run path.
- Update help, README, installed manual, unit/contract tests, and installed-wheel
  coverage with the exact supported and excluded surface.

### OUT

- Docker login/logout, Docker account or organization state, telemetry,
  governance, Docker SBX binaries, Docker Desktop, or Docker daemon integration.
- Experimental `kit` and `setup`, early-access Docker template compatibility,
  and Docker policy, secret, ports, copy, TUI, reset, daemon, diagnose, or shell
  completion commands.
- Docker `create`, detached run, `--name`, agents beyond Claude/Codex,
  workspace path operands, additional workspaces, clone mode, `rm --all`, or
  exec detach/user/privileged/env-file/detach-key behavior.
- Docker run-local `--template IMAGE` compatibility; LibreSBX's global
  `--template SELECTOR` remains a distinct flat `FROM`/`COPY` environment
  feature.
- Docker table/JSON schemas, byte-for-byte diagnostics, or flags without a
  direct LibreSBX/Microsandbox semantic equivalent.
- A command registry, trust database, compatibility database, daemon, recovery
  framework, custom VMM/controller, or changes to the thin Microsandbox runtime
  architecture.

## Approach

Introduce a pure argv classifier at the CLI boundary before the current managed
option parser performs runtime work. The classifier assigns each invocation to
exactly one route:

1. `run`, `claude`, `codex`, and an absolute first operand use managed run.
2. `ls`, `exec`, `stop`, `rm`, and `version` use small compatibility parsers
   and translate to exact Microsandbox subprocess calls.
3. Every known Docker top-level command outside the accepted slice is rejected
   with an actionable unsupported message; this set explicitly includes
   `login`, `logout`, `kit`, and `setup`.
4. Any other operand is forwarded unchanged to the discovered `msb` executable
   as provider-native access.

Explicit `run` accepts Claude or Codex with agent arguments after `--`, plus the
already shared CPU and memory controls. It also accepts the LibreSBX-only
`run -- COMMAND [ARG...]` escape hatch. Wrapper shorthand is normalized into
the same internal managed request, after which the existing config, template,
policy, plan, agent auth/bootstrap, bwrap/KVM selection, dry-run, and session
code remains authoritative. No second run implementation is permitted.

Lifecycle translations remain deliberately narrow:

- `ls` maps default listing directly, maps `--json` to provider JSON, and
  derives quiet names for `-q/--quiet` without claiming Docker's output schema.
- `exec SANDBOX COMMAND [ARG...]` maps interactive/TTY, repeatable environment,
  and workdir options already supported by Microsandbox; it starts a stopped
  target before execution and returns the workload's exact exit/signal result.
- `stop SANDBOX...` and `rm SANDBOX...` preserve ordered names; `rm` maps
  `-f/--force`. No implicit all-resource mutation is added.
- `version` reports the LibreSBX package version and the discovered
  Microsandbox version without presenting either as Docker SBX.

Lifecycle and passthrough routes act with the invoking user's existing
Microsandbox authority and may address provider-native resources. Managed
creation still goes only through LibreSBX's existing labeled deterministic
plan. The design adds no resource registry or ownership database.

Broad Docker emulation lost because it requires policy, secret, port, template,
daemon, output-schema, and account subsystems that are outside the request.
Passthrough-only routing lost because it cannot make Docker's differently named
daily commands work. Managed-only lifecycle filtering lost because it requires
extra inspection/state and would contradict the requested provider-native
escape hatch without adding a trust-boundary benefit for the same Unix user.

## Simplicity Case

- **Simplest complete design:** one pure argv classifier, one normalized
  managed-run path, five narrow lifecycle translations plus version, and one
  exact provider passthrough route.
- **Added machinery:** lifecycle translation is required because Docker and
  Microsandbox spell or position equivalent operations differently; an explicit
  excluded-command set is required to enforce the login/experimental boundary;
  command-specific parsers exist only for directly representable options.
- **Deferred until measured:** add `create` and `--name` only after a concrete
  detached named-guest workflow justifies separating acquisition from
  execution; add another agent only after LibreSBX owns its bootstrap/auth
  contract; add ports/copy only after Microsandbox exposes stable primitives and
  a real user story; add Docker output schemas only for a named consumer.
- **Complexity removed:** no Docker dependency, login/account state, daemon,
  registry, new durable resource state, background process, output emulation
  framework, custom controller, or alternate VM runtime.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Classify argv once before command-specific parsing. | Dispatch must be deterministic and side-effect free; fallback after partial execution would be ambiguous. |
| 2 | The Docker-compatible slice is `run`, `ls`, `exec`, `stop`, `rm`, and `version`. | These cover the stable daily lifecycle and have direct current local equivalents. |
| 3 | Explicit run and shorthand share the existing planner/session. | Auth, templates, policy, identity, bootstrap, dry-run, and error behavior must not fork. |
| 4 | Preserve shorthand for Claude, Codex, and absolute executables; use `run --` for other arbitrary commands. | These are the user-prioritized conveniences while avoiding collisions such as a guest command named `rm` or `exec`. |
| 5 | Known excluded Docker names fail; other names pass through exactly to `msb`. | This honors the explicit login/experimental exclusions while retaining provider-native power without wrapper churn. |
| 6 | Lifecycle operations address Microsandbox names directly and add no registry. | The invoking user already has the same provider authority; a second ownership database adds state without protection. |
| 7 | Compatibility is semantic, not byte-for-byte output emulation. | Provider data does not match Docker's agent/port/workspace schemas and no named machine consumer requires them. |
| 8 | Docker run-local image templates and LibreSBX global environment templates remain separate. | Their artifact and trust semantics diverge; pretending equivalence would break the existing feature. |
| 9 | Defer `create` and `--name` together. | Detached named lifecycle would require an acquisition-only session boundary and explicit-name/identity rules not needed by the 80/20 loop. |
| 10 | The compatibility wish depends on completion of `sandbox-environment-templates`. | Both change CLI parsing/help/docs, and the compatibility router must preserve the finalized template contract rather than race it. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Docker's CLI changes after the reviewed 0.35.0-era documentation. | Medium | Name the supported subset in docs/tests and avoid a blanket drop-in or full-parity claim. |
| 2 | Existing `sbx python ...` users encounter provider passthrough instead of a guest workload. | High | Document the intentional ambiguity fix and exact migration to `sbx run -- python ...`; retain Claude/Codex/absolute shorthand. |
| 3 | Docker and LibreSBX both spell a template flag differently in meaning. | High | Accept LibreSBX templates only as the existing global pre-command option; reject run-local Docker `--template` with the correct alternative. |
| 4 | Passthrough or lifecycle commands can mutate a non-LibreSBX Microsandbox. | Medium | State that these routes use the caller's provider authority, preserve exact argv, and never broaden OS/provider permissions. |
| 5 | `exec` against a stopped target may diverge from Docker behavior. | Medium | Inspect/start through provider primitives before exec and test running, stopped, missing, and failed-start cases. |
| 6 | A second parser could fork existing managed option semantics. | High | Normalize to one managed request before invoking the existing parser/planner; contract-test both spellings to identical plans/calls. |
| 7 | Provider JSON shape changes. | Medium | Keep parsing isolated to quiet-name derivation and stopped-target detection, validate shapes, and surface provider-specific errors. |

## Success Criteria

- [ ] `sbx run claude -- --continue` and `sbx claude --continue` produce the
  same managed plan, auth/bootstrap behavior, Microsandbox create/reconnect and
  exec calls, notices, and exit/signal propagation; the same holds for Codex.
- [ ] `sbx /absolute/tool ARG...` and `sbx run -- /absolute/tool ARG...`
  normalize to the same managed workload, while `sbx run -- python ARG...`
  preserves arbitrary relative workload argv without colliding with lifecycle
  names.
- [ ] Existing global options and project settings—including bwrap selection,
  network, binds, CPU, memory, environment, environment template, save, and
  dry-run—retain their current precedence and validation on every managed form.
- [ ] `ls` default/JSON/quiet, `exec` with the supported interactive/TTY/env/
  workdir subset, multi-name `stop`, forced and unforced multi-name `rm`, and
  `version` translate to exact documented Microsandbox operations and preserve
  subprocess stdout, stderr, exit status, and workload signals.
- [ ] `exec` starts a stopped target before executing and fails clearly for a
  missing target, malformed provider inspection, or failed start without
  running the workload.
- [ ] Known excluded Docker commands—including login/logout and experimental
  kit/setup—fail before invoking Microsandbox or Docker, while an unrecognized
  provider-native command receives the exact remaining argv and process I/O.
- [ ] Run-local Docker-only options (`--name`, `--clone`, detached, image
  `--template`, kit, workspace operands) and unsupported exec/rm options fail
  with actionable scope messages rather than being ignored or partially
  applied.
- [ ] Help, README, and `sbx.1` show the Docker-compatible subset, LibreSBX
  shorthand, `run --` migration, template syntax separation, provider
  passthrough, and concrete OUT boundaries without claiming full parity.
- [ ] Unit/contract and installed-wheel tests exercise both `libresbx` and
  `sbx`; existing template, KVM, bwrap, packaging, exit/signal, and complete
  test suites pass without Docker SBX, Docker login, or network access.

## Next Step

After an independent design review returns SHIP, persist the evidence below and verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** PENDING
- **Reviewed content SHA-256:** PENDING
- **Reviewer:** PENDING
- **Reviewed at:** PENDING
<!-- genie-design-review:end -->
