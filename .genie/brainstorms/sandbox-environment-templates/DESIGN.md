# Design: Sandbox Environment Templates

| Field | Value |
|-------|-------|
| **Slug** | `sandbox-environment-templates` |
| **Date** | 2026-07-17 |
| **WRS** | 100/100 |

## Problem

LibreSBX users need to inject reusable local tools and skills into selected
Microsandbox projects without manual guest setup or framework-specific LibreSBX
code. The first decisive case is a user-global template that injects the host's
local Genie version into a randomly named project while projects that do not
select that template remain unchanged.

## Scope

### IN

- Add `--template <selector>` and a project-local `template <selector>`
  directive, including CLI precedence and `--save` persistence.
- Resolve simple names from
  `$XDG_CONFIG_HOME/libresbx/templates/<name>` (or
  `~/.config/libresbx/templates/<name>`) and resolve explicit absolute or
  `./relative` file selectors without a search path.
- Parse one flat, extensionless template file containing optional `FROM` and
  repeatable `COPY` instructions, blank lines, comments, and shell-style quoted
  operands.
- Map `FROM` to the digest-pinned Microsandbox image and `COPY` of regular files
  or directories to Microsandbox pre-boot copy primitives.
- Hash the resolved template and copied regular-file/directory type, mode, and
  content into the managed sandbox identity.
- Explain selection, resolution, digest, image, and copies in dry-run output.
- Document the format and prove it through unit, CLI, packaging, and a
  capability-gated real Microsandbox test using the local Genie executable.
- Isolate the real test under temporary user/config/project paths and guarantee
  removal plus post-test absence of every persistent guest it creates.

### OUT

- Genie-specific production code, installers, versions, probes, or lifecycle.
- Actual Dockerfile compatibility, `RUN`/preparation commands, Docker/BuildKit,
  image construction, or package installation.
- Explicit template-to-template inheritance, merge graphs, or condition
  languages; one selected template only overlays built-in defaults.
- Remote registries, downloads, signing, caches, daemons, snapshots, or update
  and recovery protocols.
- Template-owned secrets, environment, mounts, resources, or network policy.
- Bubblewrap template support; an explicitly selected template with bwrap fails
  clearly instead of being ignored.

## Approach

Introduce an isolated template parser/resolver that produces an immutable
resolved template plan before backend acquisition. A simple selector such as
`genie` resolves to the user's single global template directory; `./genie` or
an absolute path resolves exactly that extensionless file. The grammar is a
small Dockerfile-inspired subset:

```text
# Every instruction is optional.
FROM node@sha256:<digest>
COPY ~/.genie/bin/genie /usr/local/bin/genie
COPY ~/.genie/bin/VERSION /usr/local/bin/VERSION
```

`FROM` overrides the existing `DEFAULT_IMAGE`; without it the existing pinned
image remains authoritative. `COPY` accepts exactly a host source and absolute
guest destination, expands a leading `~` against the runtime `HOME`, resolves
relative sources against the template file's directory, and maps files and
directories to Microsandbox `--copy-file`/`--copy-dir`. Sources are explicit,
must exist, and may not be top-level or nested symlinks, devices, sockets, or
other special entries.

LibreSBX computes a canonical digest from the resolved instructions plus each
copy source's relevant type, permission mode, bytes, and directory entries.
That digest participates in `MicrosandboxPlan` identity, so a locally rebuilt
Genie binary creates a new managed guest instead of reconnecting to one
containing stale bytes. The resolver rejects every ancestor/equal overlap among
template destinations; `MicrosandboxPlan` rejects every overlap between
template copies and the complete cwd/bind/auth/hidden projection set.

The project `.libresbx` file remains runtime policy and adds only the template
selector. CLI selection overrides it, and `--save` persists only an explicit
CLI selection. Dry-run resolves and hashes inputs but performs no Microsandbox
list/create/copy/exec action.

Actual Dockerfiles lost because honest compatibility requires a builder and
layer/build-context semantics. OCI image aliases lost because the local Genie
case should not require publishing an image. Dev Container Features and
snapshots lost because they add build tooling or opaque mutable state without a
current requirement. Explicit inheritance lost because built-in defaults plus
one overlay satisfy every accepted user story.

## Simplicity Case

- **Simplest complete design:** one optional selector, one flat extensionless
  file, optional `FROM`, repeatable `COPY`, and direct translation to existing
  Microsandbox create arguments.
- **Added machinery:** a parser/resolver is required to turn a reusable name or
  path into backend-neutral inputs; content hashing is required because the
  persistent guest must change when a local copied artifact changes; CLI and
  project selectors support temporary and durable opt-in; configurable `FROM`
  is retained because the repository explicitly requires a configurable
  off-the-shelf digest-pinned image and omission preserves the current default.
- **Deferred until measured:** preparation commands wait until a required
  template cannot be represented by copies; explicit inheritance waits until
  two real templates require composition; a hash cache waits until measured
  template planning latency is unacceptable; distribution waits until
  templates must cross hosts.
- **Complexity removed:** no image builder, registry, framework adapter, package
  solver, readiness marker, retry/recovery state, updater, daemon, snapshot
  format, or inheritance graph.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Templates are flat extensionless files. | There is one artifact type and no required grouped asset layout. |
| 2 | Support only optional `FROM` and repeatable `COPY` in v1. | They are familiar and map directly to existing Microsandbox capabilities without pretending to implement Dockerfiles. |
| 3 | Omitted instructions use existing LibreSBX/Microsandbox defaults. | Empty templates remain valid and avoid boilerplate. |
| 4 | Simple names use one XDG user-global directory; explicit paths resolve directly. | This covers cross-project reuse and project-owned files without a search path or registry. |
| 5 | One template overlays built-in defaults; there is no explicit template inheritance. | No accepted example needs composition, so a parent graph would be speculative. |
| 6 | Copied regular-file/directory type, mode, and content affect identity. | Persistent guests must not silently retain an older local framework build. |
| 7 | Templates are Microsandbox-only in v1. | The requested defaults and copy primitives belong to the KVM backend; silently ignoring a selection in bwrap would be incorrect. |
| 8 | Genie appears only in docs/tests as generic template data. | The mechanism must remain usable for any future skill or framework. |
| 9 | Reject symlinks and special copy sources in v1. | Microsandbox documents file/directory copies but not a portable symlink contract; the accepted local Genie source is a regular file. |
| 10 | One `environment_templates.py` owns resolution, grammar, hashing, and internal conflicts; `MicrosandboxPlan` owns cross-plan conflicts and final identity. | This keeps a deep pure planning interface while the backend remains authoritative for its complete projection plan. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | A host executable may be ABI-incompatible with the selected image. | Medium | The real test validates the current local Genie/default-image pair; other incompatibilities surface as the guest command's normal nonzero result. |
| 2 | Hashing a large copied tree may slow planning. | Medium | Hash only explicit sources, measure real latency, and add no cache until a failing performance threshold exists. |
| 3 | A selected template can inject executable content. | Medium | Selection is explicit and dry-run shows the resolved source and destination before acquisition. |
| 4 | Copy destinations may conflict with live mounts or one another. | High | Reject all internal overlaps in template resolution and all template-vs-complete-plan overlaps in `MicrosandboxPlan` before acquisition. |
| 5 | Symlinks and special entries have unclear portable copy semantics. | Medium | Reject top-level and nested symlinks, devices, sockets, and unsupported types before acquisition. |
| 6 | A source can mutate after hashing but before Microsandbox reads it. | Medium | Require source stability for one plan/create operation and guarantee later planning detects changes; add no snapshot/staging path without a demonstrated race. |
| 7 | A negative real test could pass because acquisition failed, or leak persistent guests. | High | Prove the no-template guest first runs `true`, require Microsandbox's specific missing-executable `NotFound`/`ENOENT` diagnostic rather than a generic nonzero result, remove both precomputed guest names in `finally`, and assert both absent afterward. |
| 8 | The default image could someday include a `genie` executable, weakening the negative proof. | Low | Treat unexpected no-template Genie success as a test failure that makes the default change explicit. |

## Success Criteria

- [ ] `--template genie` and `template genie` resolve the same XDG user-global
  extensionless file; CLI overrides project configuration; `--save` persists an
  explicit selector; explicit absolute and `./relative` paths resolve exactly.
- [ ] Empty templates and omitted instructions preserve the current pinned image
  and add no copies, while missing templates, unknown instructions, invalid
  arity, unpinned `FROM`, missing/special sources, non-absolute guest
  destinations, symlinks anywhere in a copied tree, and bwrap/template
  combinations fail before Microsandbox acquisition.
- [ ] File and directory `COPY` entries produce the matching Microsandbox
  pre-boot copy arguments; the resolver rejects internal destination overlaps;
  the complete backend plan rejects overlaps with cwd, binds, auth projections,
  and hidden paths.
- [ ] Equivalent resolved inputs produce the same template digest; changing an
  instruction or copied source type, permission mode, bytes, directory entry,
  or removal changes the managed sandbox identity.
- [ ] Dry-run identifies selector, resolved path, template digest, effective
  image, and copy operations without running any Microsandbox acquisition or
  workload action.
- [ ] A capability-gated end-to-end test accepts explicit absolute
  Microsandbox/Genie inputs; uses temporary `HOME`, `XDG_CONFIG_HOME`, template,
  and two randomly named project paths; copies the resolved local Genie ELF and
  its sibling `VERSION` metadata to `/usr/local/bin/`; verifies exact normalized
  host/guest versions with the template; proves the no-template guest runs
  `true` before `genie --version`
  produces Microsandbox's specific spawn `NotFound`/`ENOENT` diagnostic; and in
  `finally` removes both dry-run-precomputed guest names with
  `msb rm --force --quiet` and verifies neither remains in
  `msb list --format json`. A generic nonzero status is insufficient, while the
  provider's host exit-code mapping is not rewritten by LibreSBX. Capability
  skips occur only during preflight, before either guest is acquired.
- [ ] Installed-wheel coverage uses isolated XDG template/copy fixtures through
  both packaged entry points, asserts the resolved path, digest, image, and
  `--copy-file` dry-run plan, and proves the source checkout was not imported.
- [ ] No production branch or constant names Genie, no template path is
  hardwired, default no-template and bubblewrap behavior remain unchanged, and
  the complete test and packaging suites pass.

## Next Step

After an independent design review returns SHIP, persist the evidence below and verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `b0f43d95929418f2140a0315006e07c886a273c191a0a6653b4d8495d448ff4b`
- **Reviewer:** /root/tooling_injection_design_review
- **Reviewed at:** 2026-07-17T07:53:31.000Z
<!-- genie-design-review:end -->
