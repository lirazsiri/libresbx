# Sandbox Environment Templates — Brainstorm Draft

## Seed

LibreSBX needs a reusable way to select a prepared sandbox environment across
project boundaries. A template may contain skills and frameworks such as Genie,
but LibreSBX must not know what Genie is or hardwire any framework-specific
installer, version, health check, flag, or lifecycle.

## Problem

The KVM backend has one built-in image/bootstrap path, while users need named,
reusable environment definitions that can inject local tools and skills into
selected projects without repeating manual guest setup.

## User Intent Captured

- Templates are the abstraction; Genie is only the first end-to-end example.
- A template is one flat, extensionless file such as `templates/genie`.
- A template may be empty; omitted settings inherit the existing
  LibreSBX/Microsandbox defaults.
- User-global templates can be reused across unrelated repositories, while a
  project opts into one template explicitly.
- The decisive proof creates a randomly named project, selects a template that
  injects the host's local Genie binary, verifies the same Genie version inside
  the sandbox, and verifies a project without the template cannot run Genie.

## Ground Truth

- Microsandbox 0.6.6 already accepts a digest-pinned OCI image plus pre-boot
  `--copy-file` and `--copy-dir` operations.
- LibreSBX already derives a managed persistent sandbox identity from the
  effective image, project, projections, policy, agent, and resources.
- The local Genie installation exposes a real executable at
  `~/.genie/bin/genie` and sibling `VERSION` metadata used by that executable;
  copying both files to `/usr/local/bin/` is generic file injection, not a
  framework-specific installation path.
- Actual Dockerfile compatibility would require build context, layers, and
  image-build semantics that do not exist in the thin Microsandbox adapter.

## Scope

### IN

- `--template <selector>` plus a `template <selector>` project directive, with
  the CLI value overriding project configuration and `--save` persisting an
  explicitly supplied selection.
- Simple names resolving to
  `$XDG_CONFIG_HOME/libresbx/templates/<name>` (falling back to
  `~/.config/libresbx/templates/<name>`) and explicit absolute or `./relative`
  template file paths.
- One flat, extensionless, Dockerfile-inspired file with optional `FROM` and
  repeatable `COPY` instructions; blank lines and `#` comments are valid.
- `FROM <digest-pinned-image>` overriding the existing image default.
- `COPY <host-source> <absolute-guest-destination>` for regular files or
  directories, mapped directly to Microsandbox pre-boot copies. Quoted paths
  are accepted, `~` expands against the runtime `HOME`, and relative sources
  resolve from the template file's containing directory.
- A deterministic digest over the resolved template and copied inputs,
  including relevant regular-file/directory type, mode, and content, added to
  the managed sandbox identity so changing the local Genie binary selects a
  fresh guest.
- Dry-run output naming the selected template, resolved path, digest, image,
  and copy operations without acquiring Microsandbox resources.
- Unit, CLI, packaging, and capability-gated real Microsandbox coverage.
- A real test isolated under temporary `HOME`, `XDG_CONFIG_HOME`, project, and
  template paths; both persistent sandbox names are known before acquisition,
  removed in `finally`, and verified absent afterward.

### OUT

- Any Genie-specific production path, installer, version, flag, probe, or
  special case.
- Actual Dockerfile compatibility, Docker/BuildKit, or image construction.
- Template `RUN`/preparation commands, package installation, or readiness and
  recovery state in the first version.
- Explicit template-to-template inheritance, multiple inheritance, merge
  graphs, or condition languages; every template only overlays built-in
  defaults.
- Remote registries, downloads, signatures, caches, daemons, update protocols,
  snapshots, or template distribution.
- Template behavior in the bubblewrap backend; selecting a template while
  bubblewrap is selected fails clearly rather than being ignored.
- Environment variables, secrets, live mounts, resources, or network policy in
  templates; those remain project/CLI runtime policy.

## Options Considered

### A. Flat native launch templates (chosen)

Example user-global file at `~/.config/libresbx/templates/genie`:

```text
# FROM is omitted, so the current Microsandbox image remains the default.
COPY ~/.genie/bin/genie /usr/local/bin/genie
COPY ~/.genie/bin/VERSION /usr/local/bin/VERSION
```

A project selects it with:

```text
template genie
```

The file borrows the readable `FROM`/`COPY` vocabulary without claiming
Dockerfile compatibility. Both instructions map directly to capabilities the
current Microsandbox adapter already uses.

### B. Actual Dockerfiles

Familiar, but accepting them honestly implies build contexts, layers, `RUN`,
ignore rules, variable expansion, and a Docker-compatible builder. That would
turn a thin launch adapter into an image-build subsystem.

### C. OCI image aliases

Very small at runtime and useful for teams that already publish images, but it
does not satisfy injecting a private local Genie build without an external
build/publish workflow.

### D. Dev Container Features or snapshots

Both provide established reuse mechanisms, but Features require a supporting
build/configuration tool and snapshots are opaque mutable state. Neither is
needed to prove the current local-injection story.

## Decisions

1. Use flat extensionless files; no manifest directory or suffix.
2. Use a deliberately small `FROM`/`COPY` grammar, not actual Dockerfile
   compatibility.
3. Make every instruction optional and keep existing defaults authoritative.
4. Resolve simple names from one user-global template directory and allow an
   explicit file path for project-owned templates; do not add a search path.
5. Overlay exactly one selected template on built-in defaults; defer explicit
   template inheritance until two real templates require composition.
6. Map `COPY` directly to Microsandbox pre-boot copy primitives and include
   copied input content in identity; do not add an installer lifecycle.
7. Apply templates only to KVM/Microsandbox and reject incompatible bwrap use.
8. Prove genericity with the real local Genie binary while forbidding Genie
   knowledge in production code.
9. Reject top-level and nested symlinks plus other special copy sources in v1;
   Microsandbox's portable copy contract is clear only for files/directories.
10. Let template resolution reject overlaps within its own `COPY` list, while
    `MicrosandboxPlan` rejects overlaps against the complete project/auth/policy
    projection set.

## Simplicity Gate

- **Simplest complete design:** one optional selector, one flat file, optional
  `FROM`, repeatable `COPY`, and direct translation to existing Microsandbox
  create arguments.
- **Justified additions:** content hashing is required because persistent guest
  reuse must not retain an older local binary after its source changes; CLI and
  project selectors cover one-off and durable selection; configurable `FROM`
  satisfies the repository's explicit digest-pinned off-the-shelf image
  contract while omission preserves the current default.
- **Deferred triggers:** add preparation commands only when a required template
  cannot be represented by copies; add explicit inheritance only after two
  concrete templates need composition; add distribution only when templates
  must cross hosts.
- **Complexity removed:** no builder, registry, framework API, package solver,
  readiness state, retry state machine, cache, updater, daemon, snapshot
  protocol, or multiple-inheritance resolver.

## Risks & Assumptions

- A copied local executable must be compatible with the selected guest image;
  the real test validates the current Genie/default-image pair, while other
  incompatibilities fail as ordinary guest command failures.
- Hashing large copied directories may add planning latency. The first version
  measures this naturally and adds no cache without evidence.
- Templates can inject executable content. Selection is explicit and dry-run
  shows every host source and guest destination.
- Copy destinations can conflict with the live project or another copy. Reject
  all template-internal destination overlaps in the resolver and reject every
  cross-plan overlap in `MicrosandboxPlan` before calling Microsandbox.
- Symlinks and other special filesystem entries have ambiguous portable copy
  semantics. Reject top-level and nested symlinks, devices, sockets, and other
  unsupported source types in v1.
- A source can change between hashing and Microsandbox reading it. Require
  sources to remain stable for one plan/create operation and detect changes on
  subsequent planning; do not add snapshot/staging machinery without a real
  race report.

## Criteria Seed

- [ ] A simple name and explicit path both resolve deterministic flat template
  files, while missing, malformed, or incompatible selections fail before
  Microsandbox acquisition.
- [ ] An empty template and omitted `FROM`/`COPY` instructions preserve current
  Microsandbox defaults.
- [ ] `FROM` and `COPY` map to the existing pinned-image and private-copy
  arguments without any framework-specific production logic.
- [ ] Changing template semantics or copied source type/mode/content changes the
  managed sandbox identity.
- [ ] Dry-run reports the resolved template and copy plan without executing or
  copying anything.
- [ ] A capability-gated real test uses explicit absolute Microsandbox/Genie
  inputs and isolated temporary user/config/project paths, creates two random
  project names, proves the local host Genie version runs with the template,
  proves the no-template guest can run `true` before producing Microsandbox's
  specific missing-executable `NotFound`/`ENOENT` diagnostic for Genie, and
  always removes and verifies absence of both guests.
- [ ] Installed-wheel coverage resolves and dry-runs a template through both
  packaged entry points without importing the source checkout.
- [ ] Existing test and packaging suites pass, and bwrap behavior is unchanged
  when no template is selected.

## WRS

WRS: `██████████ 100/100`

- Problem ✅
- Scope ✅
- Decisions ✅
- Risks ✅
- Criteria ✅
