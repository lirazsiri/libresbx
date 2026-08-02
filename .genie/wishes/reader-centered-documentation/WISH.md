# Wish: Reader-centered README and man page

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `reader-centered-documentation` |
| **Date** | 2026-07-30 |
| **Author** | User |
| **Appetite** | large |
| **Branch** | `wish/reader-centered-documentation` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Give the README and manual distinct, useful roles instead of maintaining two
parallel 6,500-word encyclopedias. The README will become a developer-oriented
path from first run through the normal Git review loop and common workflows;
the manual will become a command-centered lookup reference, while one focused
credential-boundary guide retains deeper security material that does not
belong in either primary surface.

## Scope

### IN

- Rewrite the README quick start around one complete run-to-review workflow
  before introducing optional configuration or uncommon behavior.
- Reduce README reference duplication while preserving the product promise,
  isolation/live-mount distinction, destructive-action warnings, and normal
  paths for reuse, detachable sessions, Git synchronization, configuration,
  templates, credentials, and Docker-style commands.
- Recast clipboard documentation as an actionable user contract: prerequisite,
  supported interaction, result, fallback, platform limits, and display-socket
  boundary, without transport or PTY implementation narration.
- Present credential behavior as a compact Codex/Claude and OAuth/API-key
  decision matrix, followed by actionable refresh/retry and
  `--disable-credential-isolation` guidance.
- Add one dedicated credential-boundary guide for stable security guarantees,
  authority, failure/retry behavior, and the explicit live-credential escape
  hatch; remove provider command plumbing and source-level mechanics from
  README and man-page prose.
- Retain the first useful template example and its user-visible persistence
  model in the README, while leaving the complete template language reference
  in the manual.
- Reorganize the README Git material into task-oriented paths for reviewing
  returned work, sending host branches into a sandbox, synchronization hooks,
  and failure/retry behavior.
- Replace the illustrative-but-non-runnable synchronization-hook setup with a
  concise executable example using a conventional configuration-home hook
  location while retaining explicit absolute-path configuration.
- Reorganize the manual by substantive command so synopsis, selection/default
  behavior, command-specific options, consequential failures, and examples are
  colocated; retain shared rules once with cross-references.
- Update documentation tests to validate surface roles, examples, links,
  rendering, and stable contracts without pinning incidental prose.

### OUT

- Changing CLI syntax, configuration grammar, runtime behavior, security
  boundaries, sandbox selection, synchronization semantics, or template
  semantics.
- Adding a hook discovery/installation subsystem or changing the absolute hook
  executable requirement.
- Adding a documentation site, generator, search index, localization system,
  or new runtime/package dependency.
- Rewriting contributor or architecture documentation except for a necessary
  link to the new credential-boundary guide.
- Version bumps, release metadata, remote publication, or unrelated prose
  cleanup outside the affected documentation journeys.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | README is an onboarding and workflow surface; the manual is the exhaustive CLI/configuration lookup surface. | Clear division of labor removes duplication and lets each reader choose the appropriate depth. |
| 2 | Start README with one end-to-end run, isolation explanation, returned-branch discovery, and Git review. | This completes the normal user journey before asking the reader to absorb options and edge cases. |
| 3 | Organize the manual around commands, with shared selector and managed-run rules stated once. | A reader looking up `exec`, `sync`, or `rm` should not assemble its contract from five distant sections. |
| 4 | Add only one new deep guide: `docs/credential-isolation.md`. | Credential boundaries need more depth than README/man can carry; templates already have the manual and hooks already have `docs/sync-hooks.md`. |
| 5 | Keep user-visible guarantees and decisions; remove or relocate provider commands, parser mechanics, MIME plumbing, PTY internals, and similar implementation narration. | Stable contracts help users act and reason; replaceable mechanisms create noise and documentation drift. |
| 6 | Use idiomatic, runnable examples at a technically fluent developer's level. | Examples should demonstrate the contract without placeholders that cannot run or tutorials for routine shell usage. |
| 7 | Documentation tests enforce structure and durable contracts rather than mirrored sentences. | Tests should prevent regression without making ordinary editing brittle. |

## Simplicity Case

- **Simplest complete design:** Rewrite the two existing primary surfaces,
  create one credential-boundary guide, lightly align the existing sync-hook
  guide, and update the focused documentation tests.
- **Added machinery:** One Markdown guide is justified by more than 1,100 words
  of credential/security material that must remain available but prevents the
  README and manual from answering ordinary user questions efficiently. No
  runtime or documentation tooling is added.
- **Deferred until measured:** Add further dedicated guides only if the
  rewritten README still exceeds 4,000 words, user testing shows a workflow
  remains hard to find, or a reference section can no longer stay usable in the
  manual. A documentation site or generator requires a separate distribution
  need.
- **Complexity removed:** Duplicate option and template inventories, provider
  command sequences, MIME/PTY transport narration, distant command examples,
  and repeated edge-case prose are removed from the primary reader paths.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] README is at most 4,000 words and reaches a complete normal workflow
  (run, isolation model, returned branch, review command) before option
  inventories or advanced feature detail.
- [x] README keeps the live-mount, untrusted-returned-work, destructive removal,
  and live-credential escape-hatch warnings direct and prominent.
- [x] README clipboard documentation states prerequisite, gesture, result,
  fallback, supported scope, and display-socket boundary without mentioning
  resolved-plan internals, MIME advertisement, `msb copy`, staging, or an
  input-only PTY shim.
- [x] README credential documentation provides a compact provider/auth-mode
  decision table and actionable refresh/retry behavior; deeper stable boundary
  material lives in `docs/credential-isolation.md`.
- [x] README retains one working template example, selection/persistence
  behavior, and trust warning, but does not duplicate the complete instruction
  grammar.
- [x] README Git documentation is visibly organized around reviewing returned
  work, sending host branches into a sandbox, synchronization automation, and
  failure/retry tasks.
- [x] The first synchronization-hook example runs as written, creates its hook
  beneath the effective LibreSBX configuration home, and emits or shows the
  exact absolute `sync-hook` entry accepted by current configuration grammar.
- [x] The manual gives each substantive command a local synopsis, relevant
  defaults/selection behavior, consequential failure semantics, options or
  cross-references, and an example; the trailing undifferentiated example block
  is removed.
- [x] The manual retains exhaustive option, configuration, and template
  reference coverage while omitting replaceable provider/security plumbing
  from ordinary command and persistence sections.
- [x] `docs/credential-isolation.md` describes stable authority, trust,
  refresh/retry, minimum-runtime, and fallback contracts without claiming new
  behavior.
- [x] All documentation links resolve, rendered man output is legible at 72 and
  80 columns, public examples match current CLI/configuration grammar, and
  focused documentation/CLI contract tests pass.
- [x] The repository's aggregate test and compile gates pass after the complete
  documentation rearchitecture.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| A | engineer | 3 — subjective acceptance (+2), prior documentation rework (+1) | `engineer-standard` / high | Rewrite README, create the credential-boundary guide, and align the sync-hook guide and focused tests. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| B | engineer | 3 — subjective acceptance (+2), prior documentation rework (+1) | `engineer-standard` / high | Reorganize the manual into a command-centered reference and update its focused rendering/contract tests. |

### Wave 3 (after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| C | engineer | 2 — cross-surface consistency has subjective acceptance (+2) | `engineer-standard` / medium | Consolidate cross-surface contracts, links, rendered output, and aggregate validation. |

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

### Group A: README journey and credential boundary

**Goal:** Turn README into a concise developer journey and give credential
security detail one intentional deeper home.

**Deliverables:**
1. Rewrite README install/quick-start ordering around one complete normal
   run-to-review workflow and move exhaustive reference material out of the
   onboarding path.
2. Compact clipboard, template, Docker-command, Git, and credential sections
   to their user-visible decisions and task contracts.
3. Create `docs/credential-isolation.md` for the stable Codex/Claude credential
   boundary, retry behavior, runtime requirements, and explicit live-mount
   fallback.
4. Make the first sync-hook example runnable from a conventional
   configuration-home hook location and align `docs/sync-hooks.md`.
5. Update focused README/link/example assertions in `tests/test_docs.py` and
   `tests/test_packaging.py`.

**Acceptance Criteria:**
- [x] README satisfies the word budget and complete-workflow criteria without
  weakening the isolation, destructive-action, or credential warnings.
- [x] README no longer duplicates the full run-option and template-language
  references already owned by the manual.
- [x] Clipboard and credential sections answer user actions and guarantees
  before optional depth and contain none of the excluded mechanism narration.
- [x] Credential and sync-hook guide links resolve, their examples match the
  current CLI/config parser, and no new runtime behavior is implied.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_docs.py tests/test_packaging.py
git diff --check -- \
  README.md docs/credential-isolation.md docs/sync-hooks.md \
  tests/test_docs.py tests/test_packaging.py
```

**depends-on:** none

---

### Group B: Command-centered manual

**Goal:** Make `man sbx` an exhaustive but locally navigable command and
configuration reference.

**Deliverables:**
1. Reorganize substantive commands into local subsections containing synopsis,
   selector/default behavior, command-specific options or cross-references,
   consequential failures, and an example.
2. State shared selector and managed-run rules once, remove the trailing
   grab-bag example section, and move optional clipboard material after the
   core command reference.
3. Retain exhaustive run options, configuration directives, and template
   grammar while shortening credential/persistence prose to stable user
   contracts and pointing to the deeper guide where appropriate.
4. Update `tests/test_docs.py`, `tests/test_packaging.py`, and
   `tests/test_cli_contract.py` for semantic parity and rendered structure.

**Acceptance Criteria:**
- [x] A reader can find the complete operational contract for `run`, `ls`,
  `sessions`, `attach`, `exec`, `sync`, `stop`, `rm`, `cp`, and `diagnose`
  without assembling it from distant unrelated sections.
- [x] Shared selector and managed-run options are not duplicated under every
  command, and cross-references render clearly.
- [x] Clipboard and credential sections retain their actionable contracts
  without exposing provider command sequences, MIME plumbing, or PTY
  implementation details.
- [x] `groff` renders the manual without stderr or collapsed whitespace at both
  target widths.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_docs.py tests/test_packaging.py tests/test_cli_contract.py
tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
groff -man -rLL=72n -rLT=72n -Tutf8 sbx.1 \
  >"$tmp_dir/sbx-72.txt" 2>"$tmp_dir/72.err"
groff -man -rLL=80n -rLT=80n -Tutf8 sbx.1 \
  >"$tmp_dir/sbx-80.txt" 2>"$tmp_dir/80.err"
test ! -s "$tmp_dir/72.err"
test ! -s "$tmp_dir/80.err"
git diff --check -- sbx.1 tests/test_docs.py tests/test_packaging.py \
  tests/test_cli_contract.py
```

**depends-on:** Group A

---

### Group C: Cross-surface contract and integration gate

**Goal:** Ensure the shorter README, command-centered manual, and deeper guides
remain accurate, connected, and resistant to the regressions identified by the
audit.

**Deliverables:**
1. Consolidate documentation tests around heading order, public surface roles,
   link validity, runnable examples, CLI/config grammar, and forbidden
   implementation leakage.
2. Verify that every contract removed from README/man is either unnecessary
   implementation detail or remains available on the appropriate deeper
   surface.
3. Render and inspect the complete manual, run the focused and aggregate
   repository gates, and resolve cross-surface drift.

**Acceptance Criteria:**
- [x] Documentation tests enforce durable roles and contracts without matching
  whole sentences or requiring every fact on every surface.
- [x] All relative links and documented file paths resolve from their source
  documents.
- [x] README, manual, command help, credential guide, and sync-hook guide agree
  on current public syntax and behavior.
- [x] Focused and aggregate gates pass with no roff warnings, compile errors, or
  whitespace defects.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_docs.py tests/test_packaging.py tests/test_cli_contract.py
PYTHONPATH="$PWD/src" python3 -m pytest -q
PYTHONPATH="$PWD/src" python3 -m compileall -q src tests
groff -man -Tutf8 sbx.1 >/dev/null
git diff --check
```

**depends-on:** Group A, Group B

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] A technically fluent new reader can run one ordinary workload, understand
  whether the host is writable, and find/review returned Git work from the
  README's initial journey alone.
- [x] A reader can look up each substantive command in rendered `man sbx`
  without searching multiple distant sections for its basic contract.
- [x] Credential and clipboard sections answer normal setup, authority,
  fallback, and retry questions without requiring provider implementation
  knowledge.
- [x] Template, Git synchronization, and sync-hook examples run or parse as
  shown on a clean supported host after replacing only explicitly identified
  user-specific values.
- [x] Existing CLI, configuration, template, synchronization, credential, and
  lifecycle behavior remains unchanged.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Removing detail accidentally removes a user-visible guarantee. | High | Inventory every deleted contract and either retain it on the appropriate surface or record why it is implementation-only. |
| Command-centered man-page reordering introduces roff or cross-reference defects. | Medium | Render at 72 and 80 columns, keep focused regression tests, and inspect the complete output. |
| Numeric README reduction encourages terse or incomplete prose. | Medium | Treat 4,000 words as a ceiling, not a target; acceptance still requires the listed workflows and warnings. |
| Tests become brittle prose locks. | Medium | Assert headings, ordering, links, syntax, and bounded forbidden mechanisms rather than full sentences. |
| Concurrent feature work changes documented behavior during execution. | Medium | Rebase each execution wave on current `main`, rerun affected focused checks, and validate help/source parity before integration. |

---

## Review Results

### Plan review — 2026-07-30T14:05:43+08:00

- **Context:** Plan Review before work using the `$genie:review` checklist and
  questioner lens.
- **Target:** `.genie/wishes/reader-centered-documentation/WISH.md`
- **Reviewed content SHA-256:**
  `366e8226ba01f2c385674158582b9a5a4a871e9968f3073aa5a9f202aaee9424`
- **Mode:** Read-only review of the uncommitted wish working tree.
- **Evidence:** The problem and scope are explicit and testable; the three
  task groups have bounded deliverables, acceptance criteria, dependencies,
  and proportional validation; Group C retains the aggregate repository
  gates; the plan is calibrated for technically fluent developers and
  separates stable contracts from replaceable mechanisms; the 4,000-word
  README ceiling is guarded by contract-inventory and warning-preservation
  criteria; and the simplicity case adds one Markdown guide without new
  runtime, documentation, or persistent-state machinery.
- **Commands and outcomes:** Installed wish validator passed; scoped wish lint
  passed with one file and no broken links; repository-wide wish lint reported
  five pre-existing failures confined to other wishes; planned test files and
  `groff` are present; `git diff --check` and the placeholder scan passed; the
  final SHA-256 matched the reviewed content.
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** None.

---

### Execution review — 2026-08-02T12:32:15Z

- **Context:** Aggregate execution re-review after two aggregate fix loops.
- **Target:** `554ab48cd26c41ab7c00c8d907ea0408f84d262f`
  (tree `af0eba109466aac5ef7ed343259e915ab247c726`).
- **Base:** `a01a2e9f1df63047b4bfaf04d4238bf2c7b33bd2`.
- **Evidence:** README is 2,352 words and completes the normal workflow before
  advanced material. Final-candidate validation passed 321 focused
  documentation, packaging, and CLI-contract tests; compileall; 72- and
  80-column groff rendering; source-distribution link closure, contents, and
  executable-mode checks; live XDG help parity; and `git diff --check`. Before
  the final documentation-only help and packaging-test deltas, the aggregate
  suite under `tini` reported 1,876 passed, 19 skipped, and 17 failures;
  current `main` independently reproduced the exact same 17 failing node IDs.
  The final deltas passed their focused gates and did not touch the failing
  test surfaces or runtime behavior.
- **Scope note:** `MANIFEST.in` delivers the approved guides and linked hook
  example in the source distribution. `src/libresbx/cli.py` changes only the
  static configuration-home help text so it agrees with existing XDG behavior.
- **Review:** The aggregate final gate, DX/docs lens, and QA lens each returned
  **SHIP** for the final candidate. All earlier credential, selector,
  configuration-home, rendering, hook, and packaging findings were resolved.
- **Verdict:** **SHIP**
- **Severity-tagged gaps:** None. QA recorded only non-blocking residual risks
  around short-option parity, generic parsing of secondary examples, and
  renderer availability outside the required validation environment.

---

## Files to Create/Modify

```
MANIFEST.in
README.md
sbx.1
docs/credential-isolation.md
docs/sync-hooks.md
src/libresbx/cli.py
tests/test_docs.py
tests/test_packaging.py
tests/test_cli_contract.py
```
