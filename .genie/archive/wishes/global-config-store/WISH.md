# Wish: Global Configuration Store

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `global-config-store` |
| **Date** | 2026-07-18 |
| **Author** | Codex |
| **Appetite** | medium |
| **Branch** | `feature/global-config-store` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Move LibreSBX runtime configuration out of the project checkout so untrusted repository contents cannot change sandbox policy when a user checks out a branch. The new source of truth is `${XDG_CONFIG_HOME:-$HOME/.config}/libresbx`: a global `config`, a global default `template`, and per-project encoded directories containing their own `config` and `template`.

## Scope

### IN

- Replace project-local `.libresbx` loading and `--save` writes with host-owned config files under `${XDG_CONFIG_HOME:-$HOME/.config}/libresbx`.
- Use a flat Codex/Claude-style project directory encoding so each project maps to one directory name under the LibreSBX config root.
- Resolve templates from explicit CLI selectors, project template, global template, and named/relative selectors without reading files from the project checkout by default.
- Update docs and tests so the trust boundary is explicit.

### OUT

- No migration command for existing `.libresbx` files.
- No nested per-project directory tree.
- No remote, daemon, database, or new package format.
- No changes to Microsandbox itself.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Ignore project-local `.libresbx` entirely. | The user's threat model is that checked-out repository contents are untrusted and must not influence sandbox configuration. |
| 2 | Store config in `${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/config` and `${root}/projects/<encoded-path>/config`. | This keeps all policy in host-owned user config while allowing both global and project-specific defaults. |
| 3 | Store templates in `${root}/template` and `${root}/projects/<encoded-path>/template`; keep named templates under `${root}/templates/<name>`. | The requested global/project default template files are simple, while existing named-template behavior remains usable for explicit selection. |
| 4 | Use a flat encoded absolute realpath as the project directory name. | One directory per project avoids recursion and makes lookup deterministic. |

## Simplicity Case

- **Simplest complete design:** Teach `ConfigStore` how to compute a user config root, global config path, encoded project directory, and default template selectors. Keep the existing line-oriented config grammar.
- **Added machinery:** One path encoder and a host config root resolver are required by the requested flat per-project layout and XDG location.
- **Deferred until measured:** Automatic migration from `.libresbx`, config inspection commands, and multiple config profiles are deferred until users need them.
- **Complexity removed:** Project checkout config is removed from the runtime trust boundary; no masking of `.libresbx` is needed once it is ignored.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] A `.libresbx` file in the current directory does not affect backend, network, bind, resource, environment, or template selection.
- [x] `--save` writes project-specific config under `${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/projects/<encoded-project>/config`.
- [x] Global config at `${root}/config` applies before project-specific config, and CLI options override both.
- [x] Global default template at `${root}/template` applies automatically when no CLI or project template is selected.
- [x] Project default template at `${root}/projects/<encoded-project>/template` overrides the global default template.
- [x] Named templates remain available under `${root}/templates/<name>` for explicit selectors.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 3: stateful path/config behavior plus docs/tests | engineer-standard / high | Implement global/project config storage, remove project-local influence, update tests and docs. |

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

### Group 1: Global config storage

**Goal:** Move all sandbox configuration reads and writes out of the project checkout.

**Deliverables:**
1. Config loading and saving from global and encoded per-project files under the LibreSBX config root.
2. Template resolution that supports requested global/project default template files.
3. Tests and documentation for the new trust boundary.

**Acceptance Criteria:**
- [x] Project-local `.libresbx` is ignored and not masked into the sandbox as config.
- [x] `--save` writes project-specific host config outside the checkout.
- [x] Global and per-project defaults compose predictably.
- [x] Existing explicit named templates continue to resolve.

**Validation:**
```bash
PYTHONPATH=src pytest tests/unit/test_config.py tests/unit/test_environment_templates.py tests/test_cli.py tests/test_docs.py tests/test_packaging.py -q
PYTHONPATH=src pytest -q
```

**depends-on:** none

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] A malicious `.libresbx` in a checkout cannot change sandbox behavior.
- [x] `sbx --save` reports and writes a path under `${XDG_CONFIG_HOME:-$HOME/.config}/libresbx/projects/`.
- [x] First-run template behavior still works with the new `${root}/template`.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Existing users with `.libresbx` need to move config manually. | Medium | Document the new location and intentionally avoid trusting repo-local migration input automatically. |
| Encoding collisions could map two projects to one directory. | Medium | Encode absolute realpath bytes with a reversible percent-style scheme. |
| Tests assume `.libresbx` masking. | Low | Update tests to assert the file is ignored rather than hidden as active config. |

---

## Review Results

### Execution review — 2026-07-18T09:15:55Z

- Target: `6c6f50093cd68cd240e1bf431818c3aa744162d7`
- Verdict: **FIX-FIRST**
- HIGH: an absolute `XDG_CONFIG_HOME` incorrectly required `HOME`, contrary
  to the documented fallback contract.
- Product coverage: 131 focused tests passed. Packaging and full-suite checks
  also exposed host limitations (`ensurepip` and `/etc/fonts`) unrelated to
  this feature.

### Fix loop 1 re-review — 2026-07-18T09:24:07Z

- Target: `4e96fb508fa108d9a537b73109eb6b7855fcd3a9`
- Verdict: **SHIP**
- The XDG-only defect is fixed; `HOME` is now required only for the fallback.
- Evidence: 26 config tests and 14 focused CLI trust-boundary tests passed;
  `git diff --check` passed; no scope creep or remaining product gaps found.
- Validation limitation: the complete wish commands cannot currently collect
  cleanly on committed `main` because of pre-existing `ExecutionProfile`
  source/test drift. The host also lacks `ensurepip`; these failures are not
  caused by the reviewed two-file fix and remain separate repository debt.

---

## Files to Create/Modify

```
src/libresbx/config.py
src/libresbx/environment_templates.py
src/libresbx/cli.py
tests/unit/test_config.py
tests/unit/test_environment_templates.py
tests/test_cli.py
tests/test_docs.py
tests/test_packaging.py
README.md
sbx.1
.genie/wishes/global-config-store/WISH.md
```
