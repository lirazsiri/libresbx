# Wish: Sandbox Environment Templates

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `sandbox-environment-templates` |
| **Date** | 2026-07-17 |
| **Author** | Codex |
| **Appetite** | medium |
| **Branch** | `main` |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/sandbox-environment-templates/DESIGN.md) |

## Summary

Add flat, extensionless environment templates that selected Microsandbox
projects can use to override the pinned image and privately copy local files or
directories into a fresh persistent guest. The mechanism stays framework-neutral;
the decisive real test injects the host's local Genie executable and proves it
is available only when that template is selected.

## Scope

### IN

- Add `--template SELECTOR` and `template SELECTOR` project configuration,
  including CLI precedence, `--save`, help text, and clear bwrap incompatibility.
- Add one deep pure planning module with the public seam
  `resolve_template(selector, *, cwd, home, xdg_config_home) -> ResolvedTemplate`.
- Resolve simple names from the XDG user-global extensionless template directory
  and explicit absolute/`./relative` files directly.
- Parse optional `FROM` and repeatable `COPY` instructions with blank lines,
  comments, and shell-style quoted operands; reject symlinks and special sources.
- Hash normalized instructions and copied regular-file/directory type, mode, and
  content; detect internal copy overlaps before backend acquisition.
- Translate the immutable template result into the existing Microsandbox image,
  private-copy, cross-plan conflict, identity, and dry-run contracts.
- Document the format and cover it through unit, CLI, architecture, packaging,
  and capability-gated real Microsandbox tests.

### OUT

- Genie-specific production branches, paths, installers, versions, probes, or
  lifecycle behavior.
- Actual Dockerfile compatibility, `RUN`/preparation, Docker/BuildKit, image
  construction, or package installation.
- Explicit template inheritance, merge graphs, remote distribution, registries,
  signing, caches, daemons, snapshots, or recovery protocols.
- Template-owned environment, secrets, mounts, resources, or network policy.
- Bubblewrap template execution; explicit selection with bwrap is an error.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use one flat extensionless file with optional `FROM` and repeatable `COPY`. | It is familiar, readable, and maps directly to existing Microsandbox capabilities without promising Dockerfile semantics. |
| 2 | Simple names resolve only from `$XDG_CONFIG_HOME/libresbx/templates`, while explicit paths resolve directly. | This covers cross-project and project-owned templates without a search path or registry. |
| 3 | Keep all template filesystem logic in `environment_templates.py`; CLI only composes and `MicrosandboxPlan` owns complete-plan behavior. | One deep resolver interface hides parsing/hashing/internal conflicts and preserves the backend's authority over identity and argv. |
| 4 | Reject all top-level/nested symlinks and special sources in v1. | Microsandbox has a documented regular file/directory copy contract but no required portable symlink semantics. |
| 5 | Hash copied input type, permission mode, and content into persistent identity. | Rebuilding a local tool must select a fresh guest instead of reconnecting to stale copied bytes. |
| 6 | Retain optional digest-pinned `FROM`. | Repository guidance requires a configurable off-the-shelf bootable image; omission still preserves the current default and no builder is introduced. |
| 7 | Use the real local Genie ELF and its sibling `VERSION` metadata only as external test data. | Together they prove generic local framework injection and the exact installed version without hardwiring Genie into production. |

## Simplicity Case

- **Simplest complete design:** one optional selector, one flat file, optional
  `FROM`, repeatable `COPY`, and direct translation to current Microsandbox
  create arguments.
- **Added machinery:** one resolver is required for reusable names/paths and
  deterministic parsing; content hashing is required by persistent guest reuse;
  CLI/project selectors support temporary and durable opt-in; `FROM` satisfies
  the repository's configurable digest-pinned image contract.
- **Deferred until measured:** preparation waits for a template that cannot be
  represented by copies; explicit inheritance waits for two real composition
  cases; a hash cache waits for measured planning latency; distribution waits
  until templates must cross hosts.
- **Complexity removed:** no builder, framework API, package solver, readiness
  state, retry/recovery state, registry, cache, updater, daemon, snapshot format,
  or inheritance graph.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] CLI and project selectors resolve the same XDG template; CLI wins; save
  persists explicit selection; absolute and `./relative` selectors resolve
  exactly; all runtime environment inputs are explicit rather than ambient.
- [x] Empty templates preserve current defaults; malformed templates, unpinned
  `FROM`, missing/symlink/special sources, invalid destinations, internal copy
  overlaps, and bwrap/template combinations fail before Microsandbox acquisition.
- [x] `COPY` produces exact file/directory pre-boot copy arguments and the
  complete backend plan rejects overlaps with cwd, binds, auth, and hidden paths.
- [x] Equivalent resolved inputs have the same digest; instruction or copied
  source type/mode/content/tree changes select a different managed identity.
- [x] Dry-run reports selector, resolved path, digest, effective image, and
  copies without acquiring or executing Microsandbox.
- [x] Installed-wheel coverage exercises templates through both entry points
  under isolated XDG state without importing the checkout.
- [x] A real test uses two random project names and isolated temporary state,
  proves the exact local Genie version runs only with the selected template,
  proves the no-template guest is healthy before Microsandbox reports its
  specific missing-executable `NotFound`/`ENOENT` diagnostic for Genie, and
  always removes then verifies absence of both persistent guests.
- [x] Production code contains no Genie-specific logic; no-template KVM and all
  existing bwrap behavior remain unchanged; the complete suite passes.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — filesystem planning/content identity affects persistent guest selection | `engineer-standard` / medium | Add the pure template model/resolver, focused unit coverage, and architecture boundary only. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — user-facing activation, persistent identity, and complete projection conflict behavior | `engineer-standard` / high | Land config/CLI/help/save/bwrap activation and its Microsandbox plan, argv, and dry-run effects atomically. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 3 | engineer | 3 — persistent real resources plus capability-gated external validation | `engineer-standard` / high | Complete docs, installed-wheel coverage, real Genie proof, cleanup, and regression validation. |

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

### Group 1: Resolve flat templates

**Slug:** `resolve-and-select-flat-templates`

**Goal:** Ship a deterministic immutable resolver as an independently usable
planning boundary, without config, CLI, help, save, bwrap, or backend activation.

**Deliverables:**
1. Add `environment_templates.py` with immutable `TemplateCopy` and
   `ResolvedTemplate` values plus
   `resolve_template(selector, *, cwd, home, xdg_config_home)` owning selector
   resolution, `FROM`/`COPY` grammar, explicit path expansion, source validation,
   deterministic hashing, and template-internal destination conflicts.
2. Add focused resolver unit tests covering grammar, selector resolution,
   source validation, deterministic content identity, and source-located errors.
3. Add architecture guards that keep all template filesystem/parsing/hashing
   logic behind the resolver interface and prevent it from depending on config,
   CLI, or backend modules.

**Acceptance Criteria:**
- [x] Empty/comment-only templates resolve with no image override or copies.
- [x] Named, absolute, and `./relative` selectors resolve deterministically;
  missing files, invalid names, suffix-bearing named artifacts, malformed
  quoting, unknown instructions, wrong arity, duplicate `FROM`, unpinned images,
  missing/symlink/special sources, relative guest destinations, and internal
  destination overlaps return source-located errors.
- [x] Regular files and symlink-free directories hash deterministically over
  normalized semantics, type, permission mode, names, and bytes; relevant
  mutations change the digest.
- [x] Resolver tests pass explicit `cwd`, `home`, and `xdg_config_home`; no
  resolver behavior reads ambient runtime configuration.
- [x] Group 1 changes only the pure resolver, its focused unit tests, and the
  architecture boundary, and can ship without exposing a selectable template
  through either entry point.

**Validation:**
```bash
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/unit/test_environment_templates.py tests/test_architecture.py
```

**depends-on:** none

---

### Group 2: Translate templates to Microsandbox

**Slug:** `translate-templates-to-microsandbox`

**Goal:** Atomically expose template selection and apply every accepted selector
through the existing thin Microsandbox plan without changing default behavior.

**Deliverables:**
1. Extend config parsing/amendment and CLI parsing/help/save/precedence for one
   opaque template selector, passing runtime `HOME`/`XDG_CONFIG_HOME` explicitly.
   Do not ship accepted config or CLI selection without the backend effect in
   this same group.
2. Reject template selection with bwrap before template resolution or runtime
   discovery.
3. Extend `MicrosandboxPlan.build` to consume an immutable resolved template,
   choose its optional pinned image, create private-copy projections, reject all
   template-vs-complete-plan destination overlaps, and include only resolved
   template identity data in managed sandbox identity.
4. Preserve the existing project/auth/hidden projections, agent bootstrap,
   lifecycle, default image, and no-template identity path.
5. Extend dry-run formatting with a non-executing template summary and exact
   Microsandbox `--copy-file`/`--copy-dir` create arguments.

**Acceptance Criteria:**
- [x] CLI and project selectors resolve the same XDG file; CLI wins; `--save`
  persists an explicit CLI selector; absolute and `./relative` selectors resolve
  exactly; tests inject every runtime environment input.
- [x] Resolver, config, CLI, and bwrap validation failures occur before any
  Microsandbox dependency call, and accepted selection is never inert.
- [x] File and directory copies translate to exact pre-boot copy arguments;
  optional `FROM` replaces only the image argument and remains digest-pinned.
- [x] Template identity changes on image/digest/copy input changes; equivalent
  resolved inputs reuse identity; no-template plans retain existing identity and
  argv behavior.
- [x] Equal/ancestor overlaps with cwd, binds, auth projections, hidden paths,
  or another template destination fail before `msb list/create`.
- [x] Dry-run reports selector, resolved file, digest, effective image, and
  quoted copies while its injected process boundary receives zero calls.

**Validation:**
```bash
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/unit/test_config.py tests/unit/test_microsandbox_backend.py \
  tests/test_cli.py tests/test_cli_contract.py tests/test_dry_run.py \
  tests/test_architecture.py
```

**depends-on:** `resolve-and-select-flat-templates`

---

### Group 3: Prove packaged and real local Genie behavior

**Slug:** `prove-packaged-and-real-local-genie-behavior`

**Goal:** Document the feature and prove both opt-in success and default absence without leaking persistent resources.

**Deliverables:**
1. Update README and the installed `sbx.1` manual with template location,
   selection, optional grammar, defaulting, trust/compatibility boundaries,
   dry-run, and a generic local Genie example; extend `tests/test_docs.py` so
   their public contract cannot drift.
2. Extend installed-wheel tests so both `libresbx` and `sbx` resolve and dry-run
   an isolated XDG template/copy fixture without importing the checkout.
3. Add a gated real Microsandbox test accepting absolute
   `LIBRESBX_TEST_MSB`/`LIBRESBX_TEST_GENIE`, using isolated temporary
   `HOME`/`XDG_CONFIG_HOME` and two UUID-named projects, copying the resolved
   local ELF plus its sibling `VERSION` metadata, and computing the expected
   version from the resolved local ELF.
4. Precompute both sandbox names by dry-run; prove template-selected exact
   version success; prove the no-template guest runs `true` then produces
   Microsandbox's specific spawn `NotFound`/`ENOENT` diagnostic for missing
   Genie. Do not rewrite the provider's host exit-code mapping, and do not accept
   a generic nonzero result. In `finally`, attempt both
   `msb rm --force --quiet` operations independently and non-throwingly, capture
   and report each removal's stderr as cleanup diagnostic, then make a successful
   final `msb list --format json` query and its assertion that both names are
   absent the authoritative cleanup result. Allow skips only during a preflight
   before either sandbox is acquired.

**Acceptance Criteria:**
- [x] README, installed `sbx.1`, and help describe the exact implemented grammar
  and do not claim Dockerfile, installer, inheritance, or cross-host
  distribution support; `tests/test_docs.py` detects contract drift.
- [x] Installed-wheel tests cover template resolution/digest/image/copy dry-run
  through both entry points with `PYTHONPATH` absent.
- [x] The gated real test fails on arbitrary acquisition/runtime errors, compares
  normalized host/guest Genie versions exactly, specifically owns the provider's
  spawn `NotFound`/`ENOENT` diagnostic for the negative case only after `true`
  proves guest health, and proves deterministic cleanup even after an assertion
  or workload failure. Cleanup removal failures remain reported diagnostics,
  while the final successful list response and absence assertion are
  authoritative.
- [x] No production source names Genie, and the complete checkout plus packaging
  suite passes before the real test is run.

**Validation:**
```bash
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q tests

LIBRESBX_TEST_MSB="$(readlink -f "$(command -v msb)")"
LIBRESBX_TEST_GENIE="$(readlink -f "$(command -v genie)")"
export LIBRESBX_TEST_MSB LIBRESBX_TEST_GENIE
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_real_microsandbox_templates.py
```

**depends-on:** `translate-templates-to-microsandbox`

---

## QA Criteria

_What must be verified on local `main` after implementation. The QA agent tests each criterion._

- [x] A real local Genie executable copied by a selected template reports the
  exact host version inside a new randomly named project.
- [x] A healthy no-template guest in a different random project specifically
  lacks Genie, producing Microsandbox's missing-executable
  `NotFound`/`ENOENT` diagnostic rather than an acquisition failure or an
  unclassified nonzero status.
- [x] Both real persistent guests are removed in all test outcomes and absent
  from Microsandbox afterward.
- [x] Empty/no-template KVM and all existing bubblewrap behavior are unchanged.
- [x] Wheel-installed `libresbx` and `sbx` both resolve templates without the
  source checkout.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Host executable is ABI-incompatible with selected image. | Medium | Real test validates the current local Genie/default-image pair; other incompatibility remains the workload's ordinary failure. |
| Hashing large copied directories adds planning latency. | Medium | Hash only explicit inputs and add no cache until measured latency fails an agreed threshold. |
| Template injects executable host content. | Medium | Require explicit selection and expose every resolved source/destination in dry-run. |
| Copy destinations overlap other projections. | High | Resolver rejects all internal overlaps; backend rejects all cross-plan overlaps before acquisition. |
| Source mutates after hashing but before Microsandbox reads it. | Medium | Document source stability for one plan/create operation; subsequent planning detects change; no snapshot machinery without a demonstrated race. |
| Real test leaks persistent Microsandboxes or passes on infrastructure failure. | High | Precompute names, prove guest health, require exact workload result, attempt both force-removals independently while preserving stderr diagnostics, and use a successful final list plus absence assertion as the cleanup authority. |
| Microsandbox changes how a missing guest executable maps to the host process status. | Low | Assert the provider's semantic `NotFound`/`ENOENT` diagnostic after a healthy guest command, not a LibreSBX-manufactured numeric status. The observed Microsandbox 0.6.6 mapping is status 1. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-17T06:26:35Z

- **Reviewer:** `/root/tooling_injection_design_review`
- **Reviewed content SHA-256:** `8f2de8ea488aaf6656adc642fe065b104c1e549cac349a191c06dc3398aeefb3`
- **Git blob:** `35b5b25c7b04f15cfe1a1fe60d2db1708935872a`
- **Verdict:** FIX-FIRST
- **HIGH:** Checkout validation commands used ambient `pytest` and the full
  command collected outside `tests/`.
- **HIGH:** Group 1 exposed template selection before Group 2 supplied any
  backend effect, so it was not independently shippable.
- **MEDIUM:** The installed `sbx.1` manual and its drift test were omitted.
- **MEDIUM:** Reviewed planning artifacts appeared engineer-owned.
- **Questioner additions:** use stable group dependency slugs and make real
  cleanup tolerate an absent sandbox name without masking the primary result.
- **Resolution:** Fix loop 1 made Group 1 resolver-only, moved selection and
  backend effect atomically into Group 2, pinned/scoped validation, added the
  manual contract, corrected lifecycle ownership/dependency slugs, and made the
  final successful list/absence assertion authoritative for cleanup.

### Plan re-review — 2026-07-17T06:32:02Z

- **Reviewer:** `/root/tooling_injection_design_review`
- **Reviewed content SHA-256:** `9092c01a640500d75265e6dea61cef9c1d5ae07042c8f96f6a15e0d67bf71c8d`
- **Git blob:** `7d52d06dd52aea4fb8ff237c286d5fd630f296ea`
- **Verdict:** SHIP
- **Gaps:** none
- **Evidence:** governing design verification, staged diff checks, stable task
  rows/dependency slugs, corrected 69-test focused gate, corrected 256-test
  checkout gate, installed-manual ownership, and live Microsandbox/Genie
  interface checks all passed. The questioner lens reported no remaining
  severity-tagged findings.

### Group 1 execution reviews — 2026-07-17T06:44:51Z

- **Target commit:** `f9ca86f60be45d41929b64a006e7f6a2de22d009`
- **Base:** `0675caff97902e68e34d2c72af889a6fa5a07c75`
- **Acceptance reviewer:** `/root/tooling_injection_design_review`
- **Acceptance verdict:** SHIP; no gaps. The authorized three-file diff,
  immutable resolver API, explicit runtime inputs, selector/grammar/error
  contract, symlink/special rejection, overlap checks, and deterministic digest
  behavior were verified.
- **Quality reviewer:** `/root/tooling_injection_plan_review`
- **Quality verdict:** SHIP; no gaps. Path traversal, descriptor safety,
  stability checks, hashing framing/order, error quality, module depth, and
  absence of speculative/framework-specific machinery were verified.
- **Orchestrator validation:** focused gate `55 passed`; `git diff --check`
  passed. Both reviewers independently ran the complete suite with `296 passed`.

### Group 2 execution review, loop 0 — 2026-07-17T06:57:59Z

- **Target commit:** `45925effd46c379923ce0fd33f60bd9f8ab52c85`
- **Base:** `5067372c4947c4b34bb0e7c39b165e21ebb5838e`
- **Acceptance reviewer:** `/root/tooling_injection_design_review`
- **Verdict:** FIX-FIRST
- **HIGH:** Microsandbox discovery fell back to ambient process `HOME` when the
  explicitly injected runtime environment omitted it, violating the explicit
  environment boundary.
- **Quality reviewer:** `/root/tooling_injection_plan_review`
- **Verdict:** FIX-FIRST
- **HIGH:** `--template` accepted empty, newline, NUL, and surrounding-whitespace
  selectors; `--save` could persist a non-round-trippable line or inject another
  `.libresbx` directive.
- **Resolution required:** use only injected `HOME`; validate both CLI spellings
  through one selector-text invariant; enforce it defensively before
  `ConfigStore.amend` writes; prove rejected saves leave existing bytes intact.
- **Evidence:** focused gate `101 passed`, full suite `316 passed`, and diff checks
  passed before these missing adversarial cases were added.

### Group 2 execution re-review, loop 1 — 2026-07-17T07:04:51Z

- **Implementation:** original `45925ef`, fix `ddb55f1`; current reviewed tree
  `402e854fc23d1665f06bbc0919bd10be713b0e79`.
- **Acceptance reviewer:** `/root/tooling_injection_design_review`
- **Verdict:** SHIP; the injected-environment boundary and original acceptance
  criteria are closed. Focused gate `119 passed`; full suite `334 passed`.
- **Quality reviewer:** `/root/tooling_injection_plan_review`
- **Verdict:** FIX-FIRST
- **HIGH:** resolved XDG/template/copy paths containing physical newlines could
  forge extra line-oriented dry-run metadata because `shlex.quote` preserves
  newline bytes inside its quoted result.
- **Resolution required:** make selector/path/image/copy diagnostics and command
  arguments single-line safe by escaping control characters; test a
  newline-bearing XDG/template parent and copy source, requiring exactly one
  genuine digest line and no attacker-chosen metadata line.

### Group 2 final execution reviews, loop 2 — 2026-07-17T07:17:57Z

- **Implementation commits:** `45925ef`, `ddb55f1`, `0a58ec3`; reviewed target
  tree `a3ee94e11f32a05e8924811d067b4f6f12230fc9`.
- **Acceptance reviewer:** `/root/tooling_injection_design_review`
- **Acceptance verdict:** SHIP; no gaps. All original criteria, explicit
  environment ownership, selector/config hardening, centralized line-safe
  diagnostics/command rendering, redaction, and unchanged execution argv were
  verified. Focused gate: `121 passed`.
- **Quality reviewer:** `/root/tooling_injection_plan_review`
- **Quality verdict:** SHIP; no gaps. Adversarial newline/XDG reproduction emits
  one genuine digest/create/execute line with no forged metadata; selector,
  conflict, no-template identity, and adapter-thinness checks remain clean.
- **Orchestrator validation:** focused gate `121 passed`; complete checkout gate
  `336 passed`; `git diff --check` passed.
- **Fix budget:** 2 of 3 loops used; both HIGH findings are closed.

### Execution ground-truth correction — 2026-07-17

- A real Microsandbox 0.6.6 run proved that the no-template guest executes
  `true`, then reports the missing `genie` executable as a provider spawn
  `NotFound`/`ENOENT` failure while returning host status 1.
- The prior exact-status-127 criterion was an assistant-authored assumption,
  not a user requirement. The user requires that Genie work only when the
  template is selected.
- The design and plan now require the provider-specific missing-executable
  diagnostic and reject generic nonzero results. LibreSBX will not add an
  image-wide shell wrapper solely to rewrite the provider's exit status.
- Design and plan review evidence is being renewed before Group 3 resumes.

### Corrected design re-review — 2026-07-17T07:53:31Z

- **Reviewer:** `/root/tooling_injection_design_review`
- **Reviewed content SHA-256:**
  `b0f43d95929418f2140a0315006e07c886a273c191a0a6653b4d8495d448ff4b`
- **Verdict:** SHIP; no gaps.
- **Evidence:** the provider-semantic negative proof, exact local Genie ELF plus
  sibling `VERSION` inputs, deterministic cleanup authority, framework-neutral
  production boundary, and `AGENTS.md` scope discipline were independently
  verified. No stale exit-127 requirement remains in the reviewed design.

### Corrected plan re-review — 2026-07-17T07:55:36Z

- **Reviewer:** `/root/tooling_injection_design_review`
- **Reviewed WISH SHA-256:**
  `1afb78f2105cbb2d046d29e52f3c38b8e38a49178d25e2bad5f11db2d7e4b0c8`
- **Git blob:** `030a5afcc6b6d6bf60693c21d0a227080730b3ab`
- **Verdict:** SHIP; no gaps.
- **Questioner:** `/root/tooling_injection_plan_questioner`; SHIP with no
  severity-tagged findings.
- **Evidence:** the revised negative proof, exact Genie test inputs, randomized
  project isolation, cleanup authority, group/task continuity, scoped commands,
  and absence of a status-rewriting wrapper or new subsystem were independently
  verified. Group 3 resumes under its existing task after this lifecycle update.

### Group 3 execution review, loop 0 — 2026-07-17T08:05:23Z

- **Target commit:** `bbff63a00aec12c4b4429a0837cded46d10cceb9`
- **Base:** `fb4ff1254254eeadfa3c90f2b0208939fdf4164c`
- **Target tree:** `a212fba1c632227861c2a87fc7b655a81270c92b`
- **Acceptance reviewer:** `/root/tooling_injection_design_review`
- **Acceptance verdict:** FIX-FIRST.
- **HIGH:** the real test reintroduced an exact `returncode == 1` contract even
  though the corrected design makes `ExecFailed`/`NotFound`/`ENOENT` the
  authority and records status 1 only as observed Microsandbox 0.6.6 behavior.
- **Required resolution:** retain nonzero plus the exact provider diagnostic
  tokens, but remove the numeric equality assertion.
- **Quality reviewer:** `/root/tooling_injection_plan_review`
- **Quality verdict:** SHIP; no gaps. The real-test failure/cleanup behavior,
  adapter mkdir/workdir corrections, installed-wheel isolation, public docs,
  framework-neutral production boundary, and thin-adapter scope passed review.
- **Validation evidence:** complete checkout `341 passed, 1 expected opt-in
  skip`; explicit real gate `1 passed`; both randomized sandboxes removed with
  status 0 and absent from a successful final JSON list.

### Group 3 execution re-review, loop 1 — 2026-07-17T08:14:48Z

- **Fix commit:** `7300da3648223c68d7d958fbd544e50ad08f38b6`
- **Reviewed implementation tree:**
  `77289fab690d1648bbedc5ee63a83337d184e2a3`
- **Acceptance reviewer:** `/root/tooling_injection_design_review`; SHIP with no
  gaps. The sole HIGH was closed by removing only the four-line numeric status
  assertion while preserving nonzero and all provider-semantic tokens.
- **Quality reviewer:** `/root/tooling_injection_plan_review`; SHIP with no
  gaps. Complete checkout `341 passed, 1 expected opt-in skip`; explicit real
  gate `1 passed`; cleanup and final absence verification passed.

### Final execution review — 2026-07-17

- **Reviewer:** `/root/tooling_injection_plan_questioner`
- **Commit:** `7300da3648223c68d7d958fbd544e50ad08f38b6`
- **Tree:** `77289fab690d1648bbedc5ee63a83337d184e2a3`
- **Verdict:** SHIP; no severity-tagged findings.
- **Independent evidence:** complete checkout `341 passed, 1 expected opt-in
  skip`; focused feature gate `146 passed`; real Microsandbox 0.6.6/local Genie
  5.260713.1 proof `1 passed`; compileall, diff checks, design-evidence
  verification, exact selected/default behavior, and cleanup all passed.
- **Orchestrator validation:** complete checkout `341 passed, 1 expected opt-in
  skip in 35.72s`; explicit real gate `1 passed in 29.09s`; both removals and
  final JSON list succeeded. All three wish task rows are `done`.

---

## Files to Create/Modify

```text
src/libresbx/environment_templates.py
src/libresbx/config.py
src/libresbx/cli.py
src/libresbx/microsandbox_backend.py
README.md
sbx.1
tests/unit/test_environment_templates.py
tests/unit/test_config.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_dry_run.py
tests/test_architecture.py
tests/test_docs.py
tests/test_packaging.py
tests/test_real_microsandbox_templates.py
```

`WISH.md` and `.genie/INDEX.md` are orchestrator-owned lifecycle artifacts, not
engineer implementation files. `DRAFT.md` and `DESIGN.md` are immutable planning
evidence for this execution and are likewise outside engineer ownership.
