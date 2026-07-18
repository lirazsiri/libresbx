# Docker SBX Interface Compatibility — Brainstorm Draft

## Seed

LibreSBX should accept the stable, high-value portion of Docker Sandboxes'
`sbx` command shape so common invocations transfer with minimal relearning,
while retaining LibreSBX's shorter wrapper syntax and its Microsandbox backend.

## Problem

LibreSBX already supplies persistent Microsandbox guests and convenient direct
command invocation, but its flat CLI grammar is not compatible with Docker
Sandboxes' subcommand-oriented `sbx` interface. Users and scripts therefore
cannot move between the tools even where both already expose equivalent
lifecycle operations.

## User Intent Captured

- Prioritize the roughly 20% of Docker SBX functionality that provides roughly
  80% of everyday value.
- Do not implement Docker login/logout or experimental features.
- Preserve existing LibreSBX conveniences as extensions: `sbx claude`,
  `sbx codex`, and direct command paths remain usable.
- Where Docker and LibreSBX behavior overlap, both entry forms must reach one
  implementation rather than diverging paths.
- Where semantics are materially incompatible, reject or keep the LibreSBX
  extension separate rather than weakening it.
- Continue using the open-source Microsandbox runtime as the KVM backend; do
  not introduce Docker SBX, Docker login, a custom controller, or a second VMM.

## Ground Truth

- Docker's current stable daily lifecycle is `run`, `create`, `exec`, `ls`,
  `stop`, and `rm`; its broader surface also includes login, policy, secrets,
  ports, copy, templates, a daemon, reset, completion, diagnostics, TUI, and
  experimental kits/setup.
- LibreSBX already creates or reconnects a deterministic persistent
  Microsandbox and executes an arbitrary command, but exposes no lifecycle
  subcommand dispatcher.
- Microsandbox already provides the provider primitives needed for listing,
  creating, executing in, stopping, and removing sandboxes.
- LibreSBX owns managed-sandbox identity, policy, projections, authentication,
  agent bootstrap, and templates; lifecycle compatibility must not bypass
  those contracts when creating a managed sandbox.

## Candidate Approaches

### A. Narrow compatibility dispatcher (recommended)

Recognize a small allowlist of stable Docker-compatible subcommands, normalize
Docker-style `run` plus LibreSBX shorthand into the existing managed execution
path, and translate lifecycle commands to exact Microsandbox operations.
Recognized Docker commands outside the supported slice receive an explicit
compatibility error; other tokens remain a documented provider-native
Microsandbox passthrough.

### B. Only transparent forwarding to `msb`

This is too weak on its own: Docker and Microsandbox names/options differ and
it cannot make `sbx run claude`, `sbx ls`, or Docker-style `exec` work. The
chosen approach retains passthrough only as an explicitly documented extension
after handling supported and deliberately excluded Docker command names.

### C. Broad Docker flag and output emulation

This offers stronger drop-in claims but requires a second CLI specification,
translation state, output schemas, and unsupported policy/secret/port/template
machinery. It conflicts with the requested 80/20 scope.

## Scope

### IN

- A deterministic top-level dispatcher with four outcomes: managed run,
  Docker-compatible lifecycle translation, explicit excluded-command error,
  or provider-native Microsandbox passthrough.
- Docker-style `sbx run claude|codex` and a LibreSBX extension
  `sbx run -- COMMAND [ARG...]`, both normalized into the existing managed run
  path. Existing `sbx claude`, `sbx codex`, and absolute executable shorthand
  normalize to that same path.
- Docker-compatible `ls`, `exec`, `stop`, `rm`, and `version` commands over the
  discovered Microsandbox executable. `ls` accepts `--json` and `-q/--quiet`;
  `exec` accepts the directly representable interactive/TTY/environment/workdir
  options; `rm` accepts `-f/--force`; stop/rm accept one or more names.
- Exact Microsandbox passthrough for unrecognized, non-excluded top-level
  operands, preserving argv, stdio, exit status, and signals. This is a
  LibreSBX provider extension, not a Docker compatibility claim.
- Current LibreSBX options remain available on the managed path. In particular,
  environment templates stay the global form
  `sbx --template SELECTOR run claude`; Docker's divergent run-local image
  `--template` flag is rejected with an actionable explanation.
- Help, errors, docs, unit/contract tests, and installed-entry-point coverage
  that distinguish Docker-compatible forms from LibreSBX extensions.

### OUT

- Docker login/logout, account or organization governance, telemetry, and
  Docker daemon integration.
- Experimental `kit` and `setup`, plus early-access template compatibility.
- Docker policy, secret, ports, copy, TUI, reset, daemon, or clone-mode
  emulation in the first compatibility slice.
- Docker-compatible output schemas or flags without a direct existing
  LibreSBX/Microsandbox semantic equivalent.
- Docker `create`, detached run, `--name`, alternate agents, workspace path
  operands, additional workspaces, clone mode, Docker image-template selection,
  `rm --all`, and exec detach/user/privileged/env-file/detach-key options.
- Replacing Microsandbox or bypassing LibreSBX's managed creation contracts.

## Decisions

1. Use one explicit dispatch classifier before command-specific parsing; do not
   infer behavior after partially executing a provider command.
2. Implement Docker-compatible `run`, `ls`, `exec`, `stop`, `rm`, and `version`
   only. This is the stable daily lifecycle with direct local equivalents.
3. Normalize explicit `run` and wrapper shorthand into one existing managed
   planner/session. Do not duplicate auth, template, identity, or agent
   bootstrap behavior.
4. Preserve only the shorthand forms the user explicitly prioritized:
   `claude`, `codex`, and absolute executables. Use `sbx run -- COMMAND` for
   arbitrary relative executables whose names could collide with subcommands.
5. Treat unrecognized non-Docker operands as exact `msb` passthrough, but
   intercept all known excluded Docker command names with an unsupported message
   so login/experimental surfaces never accidentally fall through.
6. Translate lifecycle operations without a registry or new durable state.
   Names address Microsandbox resources directly; managed creation remains
   label/identity checked by the existing run path.
7. Promise semantic command compatibility, not Docker's table/JSON schema or
   byte-for-byte diagnostics.
8. Keep Docker `--template IMAGE` and LibreSBX `--template SELECTOR` separate
   because one selects a Docker sandbox image and the other resolves the
   repository's flat `FROM`/`COPY` environment artifact.
9. Defer `create` and `--name` together until named detached lifecycle has a
   concrete use case that justifies separating acquisition from execution and
   reconciling explicit names with deterministic identity.

## Simplicity Gate

- **Simplest complete design:** one pure argv classifier, one managed-run
  normalization path, five small lifecycle translations plus version, and one
  exact provider passthrough path.
- **Justified additions:** lifecycle translation is required because Docker and
  Microsandbox spell/options differ; an excluded-name set is required to honor
  the explicit login/experimental boundary; small parsers are required only for
  directly representable flags.
- **Deferred triggers:** add `create`/`--name` only when detached named guests are
  a demonstrated workflow; add more agents when LibreSBX owns their bootstrap
  and auth contract; add ports/copy only when Microsandbox exposes stable
  primitives and a real use case; add output-schema compatibility only when a
  named consumer requires it.
- **Complexity removed:** no Docker dependency, login, account state, daemon,
  registry, compatibility database, background process, new resource record,
  output emulation layer, or custom VMM/controller.

## Risks & Assumptions

- Docker's CLI is changing quickly; compatibility must name and test the
  supported surface rather than imply full parity.
- `create` can easily diverge from LibreSBX's create-and-exec lifecycle; it
  should ship only if the existing session boundary can acquire without running
  a workload cleanly.
- Provider-native lifecycle operations could affect unrelated Microsandbox
  guests; listing and mutations should default to LibreSBX-managed resources.
- Docker names and LibreSBX deterministic identities differ. Explicit Docker
  `--name` is deferred with `create`; the first slice addresses provider
  resources by the names users see in `ls`.
- `sbx exec` targets an existing sandbox, unlike LibreSBX's old relative-command
  shorthand; relative arbitrary workloads migrate to `sbx run -- COMMAND` so
  command names cannot collide silently.
- Provider passthrough can mutate non-LibreSBX Microsandbox resources. This is
  intentional user-owned CLI access, documented separately from managed run;
  no command is broadened beyond the invoking user's existing `msb` authority.

## Criteria Seed

- [ ] Docker-style `sbx run claude` and existing `sbx claude` execute through
  the same planning and Microsandbox session contracts.
- [ ] Absolute executable paths remain direct LibreSBX workload commands and
  are never mistaken for lifecycle subcommands.
- [ ] `sbx run -- COMMAND` preserves the arbitrary workload escape hatch for
  relative executable names, with exact argv and exit/signal propagation.
- [ ] `ls`, `exec`, `stop`, `rm`, and `version` accept only their documented
  directly representable subset and translate to exact Microsandbox operations.
- [ ] Unrecognized provider-native commands preserve argv, stdio, exit status,
  and signals, while known excluded Docker commands never fall through.
- [ ] Unsupported Docker commands fail with an actionable boundary message and
  are not silently forwarded.
- [ ] Existing options, templates, bubblewrap behavior, workload exit/signal
  propagation, and both packaged entry points remain compatible.

## WRS

WRS: `██████████ 100/100`

- Problem ✅
- Scope ✅
- Decisions ✅
- Risks ✅
- Criteria ✅
