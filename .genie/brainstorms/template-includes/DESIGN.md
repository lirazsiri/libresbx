# Design: Template Includes

| Field | Value |
|-------|-------|
| **Slug** | `template-includes` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |

## Problem

Claude and Codex overlays need the same shared engineering tooling, but the
flat template format currently requires duplicated directives and allows the
two overlays to drift.

## Scope

### IN

- Add an optional, single top-level `INCLUDE <name>` template directive.
- Resolve includes from the project template directory first and the user
  template directory second.
- Expand fragment `COPY`, `RUN`, and `ENV` directives in place.
- Include effective fragment operations and copied artifacts in sandbox
  identity.
- Document and test lookup, validation, precedence, composition, and errors.
- After fast-forward and deployment, refactor exactly the live
  `/home/z/.config/libresbx/templates/{common,claude,codex}` files to include
  one shared fragment.

### OUT

- OCI image inheritance or changes to `FROM`.
- Remote includes, URLs, package registries, arbitrary relative paths, or
  filesystem traversal.
- Recursive or nested includes.
- `FROM` or `ENTRYPOINT` inside included fragments.
- Legacy aliases or fallback syntax.

## Approach

Add `INCLUDE` to the existing deterministic template resolver. The CLI passes
the project template directory explicitly alongside the already injected user
configuration location. When the parser encounters `INCLUDE common`, it reads
the first regular nonsymlink file found at:

1. `<project-config>/templates/common`
2. `<user-config>/libresbx/templates/common`

The selected fragment is parsed at that position and may contribute `COPY`,
`RUN`, and `ENV`. A top-level template may contain at most one `INCLUDE`;
fragments may contain none. "Inline" means parse-time composition into one
effective preparation plan. It preserves the relative order of top-level and
included `RUN` instructions, but does not create cross-phase runtime ordering:
`COPY` and `ENV` still apply in their existing create/configuration phases
before template `RUN` preparation.

Aggregate validation continues to reject duplicate environment names and
overlapping guest copy destinations. Parsed directives carry their actual
source path and line so failures identify either the including template or
included fragment, including `RUN` failures rendered or raised by the
Microsandbox backend. The template digest hashes the semantic effective
expanded preparation plan and copied artifact digests, not the fragment's raw
text or source path. Therefore fragments with identical effective operations
produce the same digest, and comment-only or fragment-path-only changes do not
replace a sandbox.

The live configuration cutover is a post-integration deployment action, not a
topic-worktree prerequisite. After the reviewed implementation is
fast-forwarded to `main` and deployed, an isolated fixture must prove that the
ordinary active `sbx`, invoked with `PYTHONPATH` unset, resolves `INCLUDE`.
Failure stops before changing any live configuration. Immediately before
writing the three exact live files, preserve each file's prior contents or
absence; any post-write syntax, dry-run, image, or shared-tool assertion failure
restores all three and stops the cutover.

Alternatives rejected:

- Duplicating both complete overlays retains the drift that prompted the
  feature.
- A shared provisioning script retains duplicated wrapper `RUN` directives and
  cannot provide native project-over-user fragment override semantics.
- Inferring the project search directory from the including file fails for
  user-level and explicitly selected top-level templates.
- Recursive includes add graph traversal, cycle handling, depth limits, and
  additional precedence interactions without a current use case.
- Allowing `FROM` or `ENTRYPOINT` in a fragment could silently turn managed
  agent overlays into standalone templates or replace agent-specific commands.

## Simplicity Case

- **Simplest complete design:** one named, single-level local fragment expanded
  through the existing parser with project-first and user-second lookup.
- **Added machinery:** one explicit project-template-directory input and
  source-aware parsed instructions, both required for correct precedence and
  diagnostics.
- **Deferred until measured:** nested includes only if a concrete template
  needs more than one shared layer; remote includes only if a future explicit
  trust and reproducibility requirement is approved.
- **Complexity removed:** no include graph, cycle state, recursion depth,
  network retrieval, fragment cache, new artifact format, or image-inheritance
  protocol.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `INCLUDE` accepts exactly one simple extensionless name. | Matches named template conventions and prevents traversal or ambiguous path semantics. |
| 2 | Lookup is project templates, then user templates. | Gives repositories intentional local overrides while retaining a reusable user default. |
| 3 | The resolver receives the project template directory explicitly. | Correct precedence must not depend on where the top-level template happened to resolve. |
| 4 | Fragments permit only `COPY`, `RUN`, and `ENV`. | These are composable setup operations; image and entrypoint selection remain owned by the top-level template. |
| 5 | A top-level template permits at most one `INCLUDE`; fragments permit none. | The confirmed use case needs one shared fragment and does not justify multiple-fragment or graph semantics. |
| 6 | Expansion occurs at parse time at the `INCLUDE` line. | It determines relative ordering among top-level and included `RUN` instructions while leaving existing create-time `COPY`/`ENV` phases unchanged. |
| 7 | Existing templates without `INCLUDE` retain behavior and digest. | Avoids replacing existing reusable sandboxes for an unused feature. |
| 8 | Identity hashes the semantic effective expanded preparation plan, not fragment source identity. | Equivalent operations and artifacts must reuse a sandbox regardless of comments or which equal-precedence file supplied them. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Project precedence is lost for user or explicit top-level templates. | High | Pass the project template directory explicitly from the configuration store and test all top-level selector forms. |
| 2 | Diagnostics incorrectly attribute fragment failures to the top-level file. | Medium | Carry source path and line on parsed copies/runs/environment entries and assert exact locations. |
| 3 | Effective fragment changes fail to change sandbox identity, or nonsemantic changes replace a sandbox. | High | Hash the effective expanded operations and artifact digests; test semantic changes, equivalent fragments, and comment/path-only changes. |
| 4 | Aggregate conflicts bypass validation across source files. | High | Validate the single expanded instruction stream after composition. |
| 5 | Live templates become unusable before installed LibreSBX supports `INCLUDE`. | Medium | After fast-forward and deployment, require an isolated ordinary-`sbx` preflight with `PYTHONPATH` unset before modifying the three exact live paths; snapshot them and roll all three back on any later assertion failure. |
| 6 | Trusted config files disappear or change while read. | Medium | Reuse regular-file, nonsymlink, stable-stat reads and return ordinary operational errors. |

## Success Criteria

- [ ] A project `common` fragment shadows a user `common` fragment.
- [ ] A missing project fragment falls back to the user fragment.
- [ ] Missing or invalid include names fail at the including source line.
- [ ] Included `COPY`, `RUN`, and `ENV` compose at parse time; included and
  top-level `RUN` instructions retain relative order without changing the
  existing create-time `COPY`/`ENV` phases.
- [ ] A second top-level `INCLUDE`, plus fragment `FROM`, `ENTRYPOINT`, and
  `INCLUDE`, fail at the directive's own source line.
- [ ] Duplicate environments and copy destination conflicts across files fail clearly.
- [ ] Effective operation or copied-artifact changes affect sandbox identity;
  equivalent fragments have equal digests and comment/path-only changes do not.
- [ ] Templates without includes preserve their existing behavior and digest.
- [ ] Claude and Codex overlays remain no-`FROM` managed overlays and share the common engineering setup.
- [ ] Live activation occurs only after fast-forward and deployment; the
  ordinary active `sbx` preflight runs without `PYTHONPATH`, and any cutover
  failure stops before mutation or restores all three exact live paths.
- [ ] Focused unit, CLI, dry-run, packaging, and documentation checks pass.

## Next Step

After an independent design review returns SHIP, persist the evidence below
and verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `9eb17f3d728b230fb56879ccc2b6544e4d64e510a6162c294d57a82540e08152`
- **Reviewer:** /root/design_rereview
- **Reviewed at:** 2026-07-28T08:10:19.000Z
<!-- genie-design-review:end -->
