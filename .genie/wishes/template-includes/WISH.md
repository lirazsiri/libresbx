# Wish: Template Includes

| Field | Value |
|-------|-------|
| **Status** | IN_PROGRESS |
| **Slug** | `template-includes` |
| **Date** | 2026-07-28 |
| **Author** | Codex |
| **Appetite** | medium |
| **Branch** | `feat/template-includes` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/template-includes/DESIGN.md) |

## Summary

Add deterministic, single-level `INCLUDE <name>` fragments to LibreSBX
environment templates. Project fragments override user fragments, allowing
Claude and Codex overlays to share engineering setup without duplicating or
drifting while preserving their managed built-in images and agent-specific
entrypoints.

## Scope

### IN

- Parse and resolve at most one named top-level `INCLUDE` fragment with
  project-first, user-second precedence; fragments may not include another
  fragment.
- Compose fragment `COPY`, `RUN`, and `ENV` instructions at parse time with
  source-aware diagnostics and deterministic semantic identity. Composition
  preserves relative `RUN` order without changing the existing create-time
  `COPY`/`ENV` phases.
- Pass the project template directory explicitly from CLI configuration into
  template resolution.
- Document the directive and refactor the live Claude/Codex overlays around a
  shared user fragment after the active launcher supports it.
- Add focused unit, CLI, dry-run, packaging, and documentation coverage.

### OUT

- Nested or recursive includes, remote includes, URLs, arbitrary file paths,
  fragment `FROM`, and fragment `ENTRYPOINT`.
- New image inheritance, package formats, registries, caches, or migration
  compatibility paths.
- Changes to the managed Claude and Codex base images or credential boundary.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `INCLUDE` accepts one simple extensionless name. | Reuses template naming rules and excludes traversal and ambiguous paths. |
| 2 | Resolution receives an explicit project template directory and checks it before the user directory. | Precedence remains correct regardless of where the top-level template was found. |
| 3 | Fragments allow only `COPY`, `RUN`, and `ENV`. | Shared preparation composes safely without replacing the image or agent command. |
| 4 | A top-level template permits at most one `INCLUDE`; fragments permit none. | One shared layer satisfies the confirmed use case without multiple-fragment or graph semantics. |
| 5 | Expansion is parse-time composition at the include line. | It preserves relative order among top-level and included `RUN` instructions and their source locations without promising cross-phase runtime order for `COPY` or `ENV`. |
| 6 | No-include templates retain their existing digest. | Users who do not use the feature should not receive replacement sandboxes. |
| 7 | Digest identity uses the semantic effective expanded preparation plan and artifact digests. | Equivalent fragments must have equal identity; comments and fragment source paths are not preparation behavior. |

## Simplicity Case

- **Simplest complete design:** resolve one named local fragment through two
  ordered directories and expand its setup instructions with the existing
  parser and validators.
- **Added machinery:** an explicit project-template-directory argument and
  source-aware parsed instructions, required for correct precedence and error
  attribution.
- **Deferred until measured:** nested composition requires a concrete need for
  more than one shared layer; remote sources require a separately approved
  trust and reproducibility model.
- **Complexity removed:** no include graph, cycle state, recursion depth,
  network fetch, cache, fragment manifest, image inheritance, or compatibility
  alias.

### Alternatives Rejected

- Duplicated complete overlays retain the drift that prompted the feature.
- A shared provisioning script retains duplicated wrapper `RUN` directives and
  cannot provide native project-over-user fragment override semantics.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] `INCLUDE common` resolves project-first and falls back to the user
  fragment.
- [ ] Included `COPY`, `RUN`, and `ENV` instructions compose at parse time;
  top-level and included `RUN` instructions retain relative order without
  changing the existing create-time `COPY`/`ENV` phases.
- [ ] Invalid names, missing fragments, a second top-level `INCLUDE`, forbidden
  fragment directives (including `INCLUDE`), duplicate environments, and copy
  conflicts fail with exact source locations.
- [ ] Effective operation and copied-artifact changes affect sandbox identity;
  equivalent expanded fragments have equal digests and comment/path-only
  changes do not.
- [ ] Existing templates without includes preserve behavior and digest.
- [ ] Claude and Codex live overlays contain `INCLUDE common`, omit `FROM`, and
  share common tooling while retaining agent-specific configuration.
- [ ] Focused unit, CLI, dry-run, packaging, and documentation checks pass.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — stateful parser composition and public syntax | engineer-standard / high | Implement resolution, composition, diagnostics, identity, and focused tests. |

### Wave 2 (sequential, after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 1 — docs and local configuration migration | engineer-trivial / low | Document INCLUDE and migrate/validate the live shared overlays. |

## Execution Groups

### Group 1: Deterministic include resolution

**Goal:** Add the minimal source-aware resolver, parser, and Microsandbox
consumer support for one project-first named fragment.

**Deliverables:**
1. Resolver and CLI plumbing for an explicit project template directory.
2. Parse-time fragment composition restricted to `COPY`, `RUN`, and `ENV`,
   with at most one top-level include and none in fragments.
3. Deterministic semantic digest framing and aggregate conflict validation.
4. Microsandbox propagation of each included `RUN` source path and line into
   preparation diagnostics and dry-run rendering.
5. Focused resolver, CLI, Microsandbox lifecycle, and dry-run tests for success
   and failure paths.

**Acceptance Criteria:**
- [ ] Project fragments override user fragments; absent project fragments fall
  back to user fragments.
- [ ] Explicit, project, and user top-level templates use the same include
  precedence.
- [ ] Fragment operations compose at parse time; top-level and included `RUN`
  instructions preserve relative order while `COPY`/`ENV` retain their
  existing create-time phases.
- [ ] `FROM`, `ENTRYPOINT`, any fragment `INCLUDE`, a second top-level
  `INCLUDE`, invalid names, and missing fragments fail clearly.
- [ ] Included `RUN` nonzero exits and process-start errors report the
  fragment's exact source path and line; dry-run output labels each included
  `RUN` with that same source.
- [ ] Effective operation and copied-artifact changes alter identity;
  equivalent expanded fragments have equal digests, comment/path-only changes
  do not, and no-include digest fixtures remain unchanged.

**Files:**
```text
src/libresbx/environment_templates.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
tests/unit/test_environment_templates.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_dry_run.py
```

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_environment_templates.py \
  tests/unit/test_microsandbox_backend.py \
  tests/test_cli.py \
  tests/test_dry_run.py -q
```

**depends-on:** none

---

### Group 2: Documentation and live overlay parity

**Goal:** Explain the bounded composition contract and use it to share the
current Claude/Codex engineering setup.

**Deliverables:**
1. README and manual documentation for syntax, lookup precedence, restrictions,
   identity, and an overlay example.
2. Packaging/docs assertions needed to keep README and manual aligned.
3. After the reviewed topic is fast-forwarded to `main` and that exact
   implementation is deployed, preflight the ordinary active `sbx` with
   `PYTHONPATH` unset against an isolated include fixture.
4. Only after that preflight succeeds, create a live `common` fragment and
   minimal Claude and Codex overlays by modifying exactly
   `/home/z/.config/libresbx/templates/common`,
   `/home/z/.config/libresbx/templates/claude`, and
   `/home/z/.config/libresbx/templates/codex`.

**Acceptance Criteria:**
- [ ] Documentation states project-first then user fallback and the exact
  allowed and forbidden fragment directives.
- [ ] Both live agent overlays omit `FROM`, include `common`, and dry-run to
  their managed default images.
- [ ] Shared tooling appears once in `common`; only agent-specific setup remains
  in the individual overlays.
- [ ] `pytest --version` and `python3 -m build --version` are represented by
  the expanded preparation plan for both agents.
- [ ] A failed active-launcher preflight stops before any live file changes; a
  failed post-write assertion restores all three exact paths to their prior
  contents or absence and stops the cutover.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest tests/test_docs.py tests/test_packaging.py tests/test_dry_run.py -q

# Run only after fast-forwarding the reviewed topic to main and deploying that
# exact main commit as the ordinary active sbx.
set -eu
live=/home/z/.config/libresbx/templates
candidate=${CANDIDATE_TEMPLATE_DIR:?set to the reviewed candidate directory}
sbx_path=$(command -v sbx)
for name in common claude codex; do
  test -f "$candidate/$name" && test ! -L "$candidate/$name"
done
probe_root=$(mktemp -d)
backup="$probe_root/backup"
mkdir -p "$probe_root/xdg/libresbx/templates" "$backup"
cleanup() { rm -rf "$probe_root"; }
rollback() {
  for name in common claude codex; do
    if test -f "$backup/$name.present"; then
      cp -p "$backup/$name" "$live/$name"
    else
      rm -f "$live/$name"
    fi
  done
}
trap cleanup EXIT

# Preflight is read-only with respect to the three live targets and must stop
# the cutover on failure.
printf 'RUN echo included-probe\n' >"$probe_root/xdg/libresbx/templates/common"
printf 'INCLUDE common\n' >"$probe_root/xdg/libresbx/templates/probe"
env -u PYTHONPATH XDG_CONFIG_HOME="$probe_root/xdg" \
  "$sbx_path" --template probe --dry-run /bin/true >"$probe_root/preflight"
grep -F 'echo included-probe' "$probe_root/preflight"

# Immediately before live writes, snapshot exact prior contents or absence.
mkdir -p "$live"
for name in common claude codex; do
  if test -e "$live/$name"; then
    test -f "$live/$name" && test ! -L "$live/$name"
    cp -p "$live/$name" "$backup/$name"
    : >"$backup/$name.present"
  fi
done

# Install the reviewed candidate contents at exactly the three live paths.
# Any failed assertion below restores the snapshot and exits nonzero.
trap 'rollback; cleanup' EXIT
cp "$candidate/common" "$live/common"
cp "$candidate/claude" "$live/claude"
cp "$candidate/codex" "$live/codex"
grep -Fx 'INCLUDE common' "$live/claude"
grep -Fx 'INCLUDE common' "$live/codex"
! grep -Eq '^[[:space:]]*FROM([[:space:]]|$)' "$live/claude"
! grep -Eq '^[[:space:]]*FROM([[:space:]]|$)' "$live/codex"
test "$(grep -c 'python3-pytest' "$live/common")" -eq 1
test "$(grep -c 'python3-build' "$live/common")" -eq 1
! grep -F 'python3-pytest' "$live/claude" "$live/codex"
! grep -F 'python3-build' "$live/claude" "$live/codex"
env -u PYTHONPATH "$sbx_path" --template claude --dry-run /bin/true \
  >"$probe_root/claude"
env -u PYTHONPATH "$sbx_path" --template codex --dry-run /bin/true \
  >"$probe_root/codex"
grep -F 'docker/sandbox-templates:claude-code' "$probe_root/claude"
grep -F 'docker/sandbox-templates:codex' "$probe_root/codex"
grep -F 'python3-pytest' "$probe_root/claude"
grep -F 'python3-build' "$probe_root/claude"
grep -F 'python3-pytest' "$probe_root/codex"
grep -F 'python3-build' "$probe_root/codex"
trap cleanup EXIT
```

**depends-on:** Group 1

---

## QA Criteria

_What must be verified on main after merge._

- [ ] Project precedence and user fallback work through the real CLI.
- [ ] Claude and Codex remain managed no-`FROM` overlays with their expected
  built-in images and agent entrypoints.
- [ ] Existing templates without `INCLUDE` behave unchanged.
- [ ] Full repository tests pass without new warnings or dirty tracked files.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Project lookup context is unavailable inside the parser. | High | Thread the project template directory explicitly from `ConfigStore`; never infer it from the top-level path. |
| Fragment errors lose their source location. | Medium | Store path and line with parsed operations and assert diagnostics. |
| Aggregate conflicts bypass checks across files. | High | Validate one expanded instruction stream after parsing. |
| Live overlays break the currently installed launcher. | Medium | After fast-forward and deployment, require an ordinary `sbx` preflight with `PYTHONPATH` unset before live writes; snapshot exact targets and roll back all three on any later assertion failure. |
| Feature work broadens into general inheritance. | High | Enforce the single-level fragment grammar and OUT scope in tests and review. |

---

## Review Results

### Plan Review — 2026-07-28T08:15:10Z

- **Context:** Plan review
- **Target SHA-256:** `29cbf4b36829b7069224d46a1f0d059f9c6d81bbe8745eb03693384e2ac706bc`
- **Base commit:** `b815c2f5dc987b1ff23c40df2fc12d199651b0b2`
- **Branch:** `feat/template-includes`
- **Design reviewed-content SHA-256:** `9eb17f3d728b230fb56879ccc2b6544e4d64e510a6162c294d57a82540e08152`
- **Reviewer:** `/root/plan_rereview`
- **Verdict:** SHIP
- **Severity-tagged gaps:** None

Evidence: design review evidence verified; backend diagnostic propagation and
tests are in scope; live activation is post-fast-forward and post-deployment
with an ordinary-`sbx` preflight, exact-path snapshot, and rollback; parse-time
composition, semantic digest identity, include cardinality, group
dependencies, file scopes, and validation commands are explicit. Static
checks, `git diff --cached --check`, cutover `bash -n`, planned-file existence,
and placeholder scans passed.

### Group 1 Execution Review — 2026-07-28T08:30:59Z

- **Target:** `dcd0040ab7a8a24a9881ae0c29e3686fbf370719`
- **Target tree:** `19b6c8eac024263a9e88d806c5911edccae07bec`
- **Reviewer:** `/root/group1_review`
- **Verdict:** SHIP
- **Severity-tagged gaps:** None

Evidence: project-first fallback, all top-level selector forms, parse-time
composition, forbidden directives, source-aware runtime errors and dry-run
labels, semantic digest compatibility, and exact seven-file scope were
verified. The engineer and orchestrator independently ran the governing suite:
`475 passed in 7.94s` and `475 passed in 8.32s`, respectively.

### Group 1 Quality Review — 2026-07-28T08:33:00Z

- **Target:** `dcd0040ab7a8a24a9881ae0c29e3686fbf370719`
- **Reviewer:** `/root/group1_quality`
- **Verdict:** SHIP
- **Severity-tagged gaps:** None

Evidence: include-name confinement, trusted-file reads, fragment restrictions,
source provenance, digest v4 compatibility, scope discipline, AST parsing, and
`git diff --check` passed. No residual security, correctness, maintainability,
typing, source-location, identity, or regression risk was identified.

### Group 2 Pre-integration Review — 2026-07-28T08:45:00Z

- **Target diff SHA-256:** `0bf99c6fee1993451e6b51894a2437b913f1a6451c4a3c8342d419683d236dcc`
- **Reviewer:** `/root/group2_review`
- **Verdict:** SHIP for repository documentation/tests and candidate files
- **Severity-tagged gaps:** None

Evidence: README/manual contract parity, installed-wheel include coverage,
candidate no-`FROM` overlays, shared-only common setup, preserved Codex tail,
existing trusted COPY sources, and isolated parser/dry-run behavior passed.
Engineer and orchestrator runs of the governing suite passed with `44 passed
in 7.12s` and `44 passed in 12.54s`.

### Group 2 Pre-integration Quality Review — 2026-07-28T08:45:00Z

- **Reviewer:** `/root/group2_quality`
- **Verdict:** SHIP for repository documentation/tests and candidate files
- **Severity-tagged gaps:** None

Evidence: public semantics match implementation; candidate shared and
agent-specific boundaries are correct; managed entrypoints and images remain;
copy destinations respect image ownership constraints. Live activation remains
pending because unowned concurrent edits commented the package-install line in
both active overlays. Those edits must be preserved until the user explicitly
decides whether to supersede them.

### Aggregate Repository Execution Review — 2026-07-28T08:51:07Z

- **Target:** `b815c2f5dc987b1ff23c40df2fc12d199651b0b2..b06025a12400bcefbb4bc0cf9696d3eed33ccd4a`
- **Target tree:** `cbe676cb85290c434d0a8b34e3659fda0b978a7d`
- **Diff SHA-256:** `54ba62ae34ff66096fa6824845467d7a930cd6964a4a88d6ba782cc87e565ae7`
- **Reviewer:** `/root/aggregate_execution_review`
- **Verdict:** SHIP for repository integration
- **Severity-tagged gaps:** None

Evidence: complete CLI/resolver/parser/backend control flow, source provenance,
semantic identity compatibility, exact tracked scope, documentation accuracy,
candidate structure, and the packaging assertion correction were independently
verified. The orchestrator's exact-tree full suite passed with `1383 passed,
15 skipped in 58.45s`. Live activation remains outside this verdict and the
wish stays `IN_PROGRESS` until ordinary-launcher activation and main QA finish.

### Post-rebase Repository Review — 2026-07-28T09:05:27Z

- **Base:** `8b199bff141ca0bc576754da986b34ae0024a841`
- **Reviewed HEAD:** `01db10c7825d10789a8bf776c3e16a40fcd5be0d`
- **Reviewed tree:** `e702a816c6bc14929bace8187442029b7f9ccf1d`
- **Diff SHA-256:** `e56a3176872f36c5b11a72960b56baa12ddbcb5aa96837d8f9b27e1fa7dc6db0`
- **Reviewer:** `/root/post_rebase_review_2`
- **Verdict:** SHIP for repository integration
- **Severity-tagged gaps:** None

Evidence: base identity and range-diff, current selector and parser control
flow, OAuth exact-header integration, exact 15-file scope, and diff cleanliness
passed. The post-rebase full suite passed with `1422 passed, 16 skipped in
76.53s`. Live activation remains pending and the wish remains `IN_PROGRESS`.

---

## Files to Create/Modify

```text
src/libresbx/environment_templates.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
tests/unit/test_environment_templates.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_dry_run.py
tests/test_docs.py
tests/test_packaging.py
README.md
sbx.1
.genie/INDEX.md
.genie/brainstorms/template-includes/DRAFT.md
.genie/brainstorms/template-includes/DESIGN.md
.genie/wishes/template-includes/WISH.md
```
