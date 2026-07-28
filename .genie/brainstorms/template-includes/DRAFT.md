# Template includes

## Problem

Claude and Codex overlays need the same shared engineering tooling, but the
flat template format currently requires duplicated directives and allows the
two overlays to drift.

## Scope

### In

- Add an `INCLUDE <name>` template directive.
- Resolve named includes from the project template directory first and the
  user template directory second.
- Expand the included fragment at the directive's position.
- Include fragment content and copied artifact content in sandbox identity.
- Refactor the live Claude and Codex overlays to include one shared fragment.
- Document and test resolution, validation, precedence, and diagnostics.

### Out

- OCI image inheritance or changes to `FROM`.
- Remote includes, package registries, URLs, or filesystem traversal.
- Legacy aliases or fallback syntax.
- Treating trusted host configuration as an adversarial boundary.

## Proposed decisions

- `INCLUDE` accepts exactly one simple, extensionless template name.
- The resolver receives the project template directory explicitly; it does not
  infer lookup scope from the including file's location.
- Lookup order is project templates, then user templates.
- Included fragments support `COPY`, `RUN`, and `ENV`.
- Included fragments reject `FROM`, `ENTRYPOINT`, and nested `INCLUDE` in v1.
- Existing aggregate validation catches duplicate `ENV` names and overlapping
  `COPY` destinations across the top-level template and its fragment.
- Missing or invalid includes report both the including source location and
  the selected fragment location where applicable.

## Risks and constraints

- Project precedence must apply even when the top-level template came from the
  user directory or an explicit path.
- Inline expansion must preserve deterministic `RUN` ordering.
- Source line diagnostics need a source path per parsed directive rather than
  assuming every directive came from the top-level file.
- Included files are trusted host configuration but can still be missing,
  malformed, replaced during reading, or operationally invalid.
- Existing templates without `INCLUDE` must retain their current digest and
  behavior.

## Acceptance criteria

- A project `common` fragment shadows a user `common` fragment.
- A missing project fragment falls back to the user fragment.
- Both Claude and Codex no-`FROM` overlays retain their managed built-in image
  and agent behavior while loading the shared fragment.
- Included `COPY`, `RUN`, and `ENV` behave as if written at the `INCLUDE` line.
- Fragment changes select a different sandbox identity.
- Invalid names, missing fragments, forbidden directives, duplicate
  environments, and copy conflicts fail with clear source-located errors.
- Existing unit, CLI, dry-run, packaging, and documentation checks pass.

## Simplicity case

One named, single-level local fragment is sufficient for the current parity
use case. Recursive includes would add graph traversal, cycle diagnostics,
depth policy, and more precedence interactions without a present requirement.
Restricting fragments to composable setup directives avoids allowing a shared
fragment to silently replace a managed image or agent entrypoint.

## Readiness

WRS: 100/100

- Problem: filled
- Scope: filled
- Decisions: filled; the user confirmed the single-level fragment contract
- Risks: filled
- Criteria: filled
