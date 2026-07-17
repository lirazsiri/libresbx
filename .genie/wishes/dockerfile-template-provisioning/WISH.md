# Wish: Dockerfile-Style Template Provisioning

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
| **Slug** | `dockerfile-template-provisioning` |
| **Date** | 2026-07-17 |
| **Author** | Codex |
| **Appetite** | large |
| **Branch** | `feature/template-provisioning` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Extend shipped environment templates with the smallest familiar provisioning
primitive needed for real development environments: ordered shell-form `RUN`.
Add a flat named execution-profile mechanism so `sbx run codex ...` resolves an
executable, fixed flags, and profile environment before transparently appending
the user's arguments. The decisive proof uses an explicit template to install
Genie and git-gtr, initialize a fresh hello repository, and launch Codex through
a profile containing its documented hook-trust automation flag.

## Problem

LibreSBX cannot currently prepare guest-native tools or testably launch a named,
preconfigured Codex command, so a fresh hello repository cannot noninteractively
produce sandbox-created proof that Genie and git-gtr both work without a hook
trust dialogue; solve that with the fewest new template and lifecycle concepts.

## Scope

### IN

- Add repeatable shell-form `RUN` to flat environment templates, with exact
  source location, deterministic identity, dry-run output, and ordered execution
  inside a fresh persistent Microsandbox.
- Parse `RUN` as a case-sensitive directive followed by required whitespace and
  a nonempty command. Ignore line indentation and all directive-separating
  whitespace, then preserve every byte from the first non-whitespace command
  character through the end of the logical line: quotes, pipes, `$`, `#`,
  internal whitespace, and trailing whitespace all reach `/bin/sh -c`. Blank
  and full-line comment lines are ignored; `#` within `RUN` is shell input, not
  a template comment.
- Add built-in `codex` and `claude` execution profiles plus two flat template
  directives: one `PROFILE name ["executable", "fixed-flag", ...]` per name and
  repeatable `PROFILE_ENV name KEY=value`. A template may replace a built-in or
  add a profile without introducing blocks, inheritance, or a profile store.
- Add `sbx run PROFILE [user args...]`. Resolve the profile first, append every
  user argument unchanged, then perform existing agent detection, auth/network
  projection, bootstrap, and exactly-once yolo-flag injection based on the
  resolved executable.
- Reserve an exact first command token of `run` for profile dispatch. Preserve
  direct execution for every other first token; a program literally named
  `run` remains directly invocable by path, for example
  `sbx /absolute/path/to/run ...`, in both KVM and bwrap modes.
- Use the minimum safe preparation lifecycle: an existing managed guest without
  a valid digest-keyed readiness marker is discarded and recreated before any
  `RUN`, but only after a fresh
  `msb inspect --format json <expected-name>` immediately before `rm` verifies
  `active_config.labels["sbx.managed"] == "true"` and the exact planned
  `sbx.identity`. Warn that guest-private state will be lost before removal. A
  guest whose `RUN` fails uses the same fail-closed verification. Do not rerun
  in partial state or remove an unrelated/mismatched guest.
- Delete the tracked project `.libresbx`; every fixture and real proof selects a
  test-local template explicitly. An optional update to the invoking user's
  `~/.config/libresbx/templates/` is a post-validation local action, not a
  repository artifact or test prerequisite.
- Prove a fresh hello repository runs the standard verified Genie installer,
  the standard git-gtr installer, noninteractive `genie setup --quick --codex`,
  and `genie init`, then
  launches Codex through a template-defined `codex` profile containing
  `--dangerously-bypass-hook-trust`. Codex must invoke one deterministic copied
  verification script; that script exercises both tools and creates a
  machine-checkable artifact from their actual output.

### OUT

- `ENTRYPOINT`, `CMD`, a template-selected default workload, no-command template
  launch, or special end-of-options handling for template launch.
- Dockerfile parsing beyond `FROM`, `COPY`, and shell-form `RUN`; no `ARG`,
  `ENV`, `WORKDIR`, stages, inheritance, or build context.
- Profile blocks, profile files, aliases, inheritance, discovery, a trust
  database, or a user-global profile registry.
- An image builder, custom VMM/controller, package manager, artifact registry,
  preparation cache, snapshot format, daemon, rollback engine, or home-grown
  root filesystem.
- Automatic trust of arbitrary hooks, mutation of Codex trust databases, or
  suppression of normal Codex approval/sandbox policy; only an explicit
  selected profile may supply the documented hook-trust bypass flag.
- Bubblewrap preparation, implicit templates, or Genie/git-gtr-specific
  production branches and paths.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Add only shell-form `RUN` for provisioning. | Standard installers and repository setup need guest execution; the rest of Dockerfile syntax does not serve the requested proof. |
| 2 | Add flat named profiles instead of `ENTRYPOINT`/`CMD`. | `sbx run PROFILE [args...]` directly expresses fixed agent flags and environment without default-command composition, override rules, or a second command language. |
| 3 | Ship implicit `codex` and `claude` profiles; template `PROFILE` replaces a same-named built-in and otherwise adds a profile. | Existing agents remain available out of the box, while an explicitly selected template can add the vetted hook-trust flag. |
| 4 | A profile argv is a nonempty JSON string array. `PROFILE_ENV` uses the existing shell-like tokenization for exactly `name` and `KEY=value`, performs no variable or command expansion, permits an empty value, and rejects duplicate keys within one profile. | This reuses familiar flat parsing, keeps argv unambiguous, and avoids blocks or a new artifact format. |
| 5 | Effective environment precedence is built-in defaults, then template `PROFILE_ENV`, then project `.libresbx env`, then explicit CLI `--env`; later layers win. Profile environment applies only to `sbx run` profile mode. | Defaults remain overridable and the most explicit user input wins, matching existing environment behavior. |
| 6 | Reserve only an exact first token `run` for profile mode. User arguments after the profile name are appended byte-for-byte, including leading flags; all other first tokens remain direct commands, and `sbx /absolute/path/to/run ...` is the explicit escape for a program named `run`. | The one-token reservation makes dispatch unambiguous without special `--` parsing; compatibility tests cover the narrowed exception in KVM and bwrap. |
| 7 | Resolve the profile before existing agent planning. The built-ins resolve to `codex` and `claude`; template replacements may use absolute paths or PATH names under the same executable rules as direct commands. | Agent kind, auth projection, networking, bootstrap, and current yolo behavior must follow the actual resolved executable, not the profile name. |
| 8 | Hash normalized `RUN`, `PROFILE`, and `PROFILE_ENV` semantics into the existing template digest. | One deterministic template identity is the smallest contract and prevents stale selected-template state; no separate profile/version database is introduced. |
| 9 | Run `RUN` in order through `/bin/sh -c` at the project working directory after built-in agent bootstrap. | Shell form supports standard installers and per-repository setup, and Genie integration setup must see the bootstrapped Codex installation. |
| 10 | Mark readiness only after every `RUN` succeeds. Missing/corrupt readiness triggers a warning, then a fresh `msb inspect --format json <expected-name>` immediately before `rm`; proceed only when `active_config.labels["sbx.managed"] == "true"` and `active_config.labels["sbx.identity"]` exactly equals the planned identity. Failed-`RUN` cleanup uses the same guard. `msb list` determines presence/absence only. | Inspect is the provider's best available fail-closed ownership check. Missing/malformed/changed/unowned/mismatched inspect output stops automatic deletion and requires manual cleanup; no lock or recovery subsystem is added. |
| 11 | Let the gated real proof consume Genie's current verified `stable` release; pin the immutable commit-addressed installer script and its SHA-256 and record the observed release version. | The standard installer intentionally resolves a moving stable manifest and exposes no version pin. This deliberate live-integration risk stays outside deterministic parser/lifecycle coverage. |
| 12 | Put `--dangerously-bypass-hook-trust` in the explicitly selected template's `codex` profile. | The documented flag is intended for automation that has vetted hook sources and avoids fabricating Codex's hash-specific trust records. |

## Profile Contract

The effective registry begins with:

```text
codex  -> ["codex"]
claude -> ["claude"]
```

A template may declare:

```text
PROFILE codex ["codex", "exec", "--dangerously-bypass-hook-trust", "--json"]
PROFILE_ENV codex LIBRESBX_TOOLING_PROFILE=1
PROFILE diagnostics ["/usr/local/bin/diagnose", "--compact"]
```

Profile names must match `[a-z][a-z0-9_-]*`. Each name may have at most one
`PROFILE`; arrays must be valid JSON with at least one nonempty string.
`PROFILE_ENV` must target an effective built-in or template-declared profile,
use the existing environment-name grammar, and provide exactly one decoded
`KEY=value` token after the profile name. Unknown profiles, forward references,
duplicates, malformed JSON, empty argv/items, and malformed environment entries
fail before backend acquisition with template path and line.

For `sbx run codex --model gpt-5 prompt`, resolution is:

```text
template fixed argv + unchanged user remainder
-> existing agent detection and yolo injection
-> ["codex", EXISTING_YOLO_FLAG, "exec",
    "--dangerously-bypass-hook-trust", "--json",
    "--model", "gpt-5", "prompt"]
```

The existing yolo flag remains injected exactly once even if the resolved
profile already contains it. An unknown or missing profile name is a CLI error
that lists the available names and makes no Microsandbox call.

An exact first command token `run` is reserved. Thus `sbx run codex ...`
dispatches a profile, while `sbx /opt/example/run ...` directly executes that
path. KVM and bwrap tests cover the absolute-path escape; no claim is made that
the previously valid direct spelling `sbx run ...` remains compatible.

Built-in profiles are CLI shorthand and follow the selected backend just like
the equivalent direct command, including bwrap. A template-defined or
template-overridden profile is available only when its KVM-only template is
explicitly selected; bwrap continues to reject `--template`, not profiles as a
category.

## Simplicity Case

- **Simplest complete design:** one guest setup instruction plus a flat map from
  a short name to fixed argv/environment. `sbx run` performs ordinary argv
  concatenation and hands the result to the existing backend path.
- **Minimum lifecycle state:** one readiness marker is necessary because the
  guest persists before setup completes. Missing/corrupt marker recovery warns
  that guest-private changes will be destroyed, performs the fresh guarded
  `inspect` immediately before remove, then uses Microsandbox remove/create.
  Inspect-then-remove is not atomic: a concurrent provider-side name replacement
  remains a residual TOCTOU risk. We accept that provider limitation rather than
  add locks; inspect failure stops and directs the user to manual cleanup. There
  are no per-step markers, retries, rollback records, layers, or cleanup daemon.
- **No launch mini-language:** removing `ENTRYPOINT`, `CMD`, no-command launch,
  and special override parsing eliminates composition cases that the requested
  named-agent UX does not need.
- **Deferred until measured:** preparation snapshots/layers, cache reuse across
  projects, exec-form `RUN`, `WORKDIR`, build arguments, secret mounts, remote
  template distribution, and profile inheritance wait for separate requirements.
- **Framework-neutral boundary:** production knows only instructions, profile
  argv/environment, and executable-based agent detection. Genie and git-gtr
  remain real-test consumers, not production concepts.

## Dependencies

**depends-on:** sandbox-environment-templates
**blocks:** none

## Success Criteria

- [x] Existing `FROM`/`COPY` templates and direct command invocations whose
  first token is not exactly `run` remain compatible; `run` is documented as
  reserved, and `sbx /absolute/path/to/run ...` executes directly in KVM and
  bwrap. Valid ordered `RUN` resolves deterministically and failures include
  template path and line.
- [x] Parser tests prove `RUN` preserves quotes, pipes, `$`, inline `#`, internal
  and trailing whitespace; indentation, separator whitespace, blank lines, and
  full-line comments do not alter its semantic digest.
- [x] Built-in `codex` and `claude` profiles work without a template; templates
  can replace either built-in or add a valid new profile.
- [x] `PROFILE`/`PROFILE_ENV` validation, duplicate rules, reference ordering,
  deterministic digest, and environment precedence match the Profile Contract.
- [x] `sbx run PROFILE [user args...]` appends every user argument unchanged,
  including flag-only remainders, while unknown/missing profiles fail before
  backend acquisition; direct syntax remains unchanged except for the documented
  exact first-token reservation of `run`.
- [x] Resolution happens before agent detection so a profile-resolved Codex or
  Claude receives existing auth, network, bootstrap, terminal, and yolo behavior;
  the existing yolo flag appears exactly once.
- [x] A new guest runs bootstrap, ordered `RUN`, atomic readiness mark, then the
  workload; a ready reconnect probes and skips `RUN`; no-`RUN` templates add no
  readiness lifecycle calls.
- [x] An existing marker-less guest is removed and recreated before `RUN`. A
  dependency-seam test uses a non-idempotent early instruction plus a later
  failure and proves the next invocation sees no residue from the failed guest.
- [x] Missing or corrupt readiness warns before deletion that guest-private
  state will be lost, runs fresh
  `msb inspect --format json <expected-name>` directly before `rm`, and proceeds
  only when `active_config.labels` contains `sbx.managed="true"` and the exact
  planned `sbx.identity`; missing, malformed, changed, unowned, or mismatched
  inspect output never causes automatic removal/recreation and instead reports
  the manual-cleanup path.
- [x] A failed `RUN` prevents later steps, readiness, and workload, reports
  selector/path/line plus provider diagnostics, and removes the failed guest;
  cleanup failure is reported without masking the original instruction failure.
- [x] Dry-run shows normalized preparation, effective profile registry, profile
  environment names, and final resolved argv without creating or executing a
  sandbox. Every profile environment value renders as `<redacted>`; the value
  may contribute to the semantic digest but never appears in dry-run/help/error
  output.
- [x] A real fresh hello repository installs and initializes Genie and git-gtr,
  launches `sbx run codex` with the hook-trust bypass, and has Codex execute one
  copied deterministic verification script that atomically produces a
  guest-created JSON artifact containing actual outputs plus successful git-gtr
  lifecycle data.
- [x] The real proof has a secret-safe auth preflight, exact noninteractive Codex
  argv, bounded timeouts, the expected bypass-enabled status without an
  interactive hook-trust prompt, and verified guest cleanup.
- [x] The repository has no tracked `.libresbx`; all test templates are explicit
  and test-local, and any user template update remains an optional local action.
- [x] Production stays framework-neutral, KVM remains a thin Microsandbox
  adapter, bwrap retains direct and built-in profile behavior while rejecting
  selected templates (and therefore their profiles), and full plus
  installed-wheel suites pass.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 5 — parsing/routing plus stateful preparation cleanup | `engineer-complex` / high | Ship `RUN`, profiles, safe recovery, public docs, and packaged coverage as one vertical slice. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 6 — external installers, Codex lifecycle, network, and cleanup | `engineer-complex` / high | Run the fresh-sandbox Genie/git-gtr/Codex proof and final regression. |

Complexity scores include +2 for stateful guest work and +2 for agent routing;
Group 1 adds +1 for prior rework. Group 2 includes +2 for orchestration, +2 for
stateful external lifecycle, +1 for a nondeterministic network proof, and +1 for
prior rework. Scores 4–6 route to `engineer-complex` / high. Model and effort
remain runtime configuration, never skill frontmatter.

## Execution Groups

### Group 1: Ship preparation and profiles as one vertical slice

**Slug:** `ship-template-preparation-and-profiles`

**Goal:** Accept guest setup and named profiles only together with the runtime
that executes/resolves them, so no independently shipped group leaves `RUN`
inert or profiles disconnected from existing agent behavior.

**Deliverables:**
1. Extend the pure template model/parser for exact shell-form `RUN`, normalized
   `PROFILE`, and `PROFILE_ENV` using the Profile Contract and source locations.
2. Add the two built-ins and `sbx run` resolution. Merge profile/project/CLI
   environment in the specified order, append user args unchanged, and feed the
   result through existing executable-based agent planning.
3. Hash normalized semantics, including profile environment values, into the
   template digest and expose preparation, profiles, selected profile,
   environment names, and final argv in dry-run. Render every environment value
   as `<redacted>` and test that the literal value is absent from all output.
4. Execute bootstrap then ordered `/bin/sh -c` instructions at the project
   workdir and atomically mark readiness. Treat missing/corrupt readiness as
   destructive recovery: emit a progress warning, then run
   `msb inspect --format json <expected-name>` directly before `rm` and verify
   both exact `active_config.labels` values. Guard failed-instruction removal
   identically. Use `msb list` only to determine presence/absence; failed or
   unsafe inspect stops with manual-cleanup guidance.
5. Delete the tracked `.libresbx` implicit selector before running focused
   baseline tests; Group 1 fixtures select any required template explicitly and
   locally.
6. Update minimum CLI help, README, and `sbx.1` contracts plus drift tests with
   reserved `run`/absolute-path escape, exact grammar, built-ins/precedence,
   redaction, destructive-recovery warning/state-loss boundary, trusted-template
   exposures, and dry-run behavior.
7. Add installed-wheel coverage through `libresbx` and `sbx` for `RUN`, built-in
   and template profiles, profile environment/redaction, argument preservation,
   and dry-run without importing the checkout or calling Microsandbox.
8. Add resolver, CLI, backend, dry-run, architecture, and dependency-seam tests,
   including the non-idempotent-early-step/later-failure recovery scenario.

**Acceptance Criteria:**
- [x] All parsing, resolution, precedence, compatibility, digest, and source-line
  criteria in the Profile Contract and Success Criteria pass focused tests.
- [x] Built-in and replaced `codex`/`claude` profiles retain existing auth,
  network, bootstrap, terminal, and exactly-once yolo injection.
- [x] New, ready, marker-less, stopped, failed-`RUN`, cleanup-failed, and no-`RUN`
  session paths obey the minimum lifecycle without retrying in partial state.
- [x] Missing/corrupt marker and failed-`RUN` tests assert the state-loss warning,
  exact command adjacency of successful `inspect` then `rm`, and exact
  `active_config.labels` managed/identity matching. Missing, malformed, changed,
  unowned, or identity-mismatched inspect results make no `rm` call; earlier
  `list` presence never authorizes deletion.
- [x] Dry-run and failure-output tests prove profile environment names are shown
  with `<redacted>` values and the literal values never render, while changing a
  value still changes the deterministic template digest.
- [x] The tracked `.libresbx` is deleted and focused compatibility tests use no
  implicit or user-global template.
- [x] Help, README, man page, and drift tests make the completed core public;
  installed wheels through both entry points resolve and dry-run `RUN`/profiles
  with no checkout import or Microsandbox call.
- [x] Built-in profiles follow direct-command backend behavior, including
  bwrap; only explicit `--template` selection and its template-defined profiles
  remain KVM-only.
- [x] CLI tests reserve exact first token `run`, preserve direct commands for all
  other first tokens, and prove `sbx /absolute/path/to/run ...` in KVM and bwrap.
- [x] The group is independently shippable and adds no image builder, snapshot,
  retry framework, daemon, trust database, or framework-specific production path.

**Validation:**
```bash
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/unit/test_environment_templates.py \
  tests/unit/test_microsandbox_backend.py tests/test_cli.py \
  tests/test_dry_run.py tests/test_architecture.py \
  tests/test_packaging.py tests/test_docs.py
```

**depends-on:** none

---

### Group 2: Prove a seamless sandboxed Codex toolchain

**Slug:** `prove-seamless-sandboxed-codex-toolchain`

**Goal:** Prove a fresh real sandbox can prepare and launch the requested
toolchain through `sbx run codex` without manual hook trust.

**Deliverables:**
1. Add a capability-gated real test with isolated XDG/MSB state and a fresh
   hello Git repository. Before guest acquisition, accept a nonempty
   `OPENAI_API_KEY`, or require the invoking HOME's `.codex/auth.json` to be a
   regular nonsymlink and copy it mode `0600` into isolated HOME. Never print,
   interpolate into assertion messages, or snapshot either secret.
2. Build an explicit test-local template that copies a clean absolute git-gtr
   release tree, runs its standard installer, fetches an immutable
   commit-addressed Genie installer script, verifies a test-constant SHA-256,
   and runs its intentionally floating verified stable install plus
   noninteractive `genie setup --quick --codex` and `genie init`.
3. Since standard installer locations are absent from the non-login PATH, add
   template `RUN` steps linking `$HOME/.genie/bin/genie` and
   `$HOME/bin/git-gtr` into `/usr/local/bin`. Do not add `ENV` or
   installer-specific production behavior.
4. Define the template profile as
   `PROFILE codex ["codex", "exec", "--dangerously-bypass-hook-trust",
   "--json", "--output-last-message",
   ".libresbx-tooling-last-message.txt"]` and set
   `PROFILE_ENV codex LIBRESBX_TOOLING_PROFILE=1`. Invoke exactly
   `sbx --template <absolute-test-template> run codex <fixed-prompt>`; the
   existing backend adds its external-sandbox yolo flag exactly once.
5. Create a deterministic test-owned executable guest verification script,
   copy it to `/usr/local/bin/libresbx-tooling-proof`, and preserve executable
   mode. The script alone runs the exact
   `genie --version` and `git gtr version` probes, checks
   `LIBRESBX_TOOLING_PROFILE=1`, configures local `gtr.worktrees.dir` as
   `./.gtr-worktrees`, and creates/lists/removes the known test-owned branch
   `libresbx-tooling-proof` using
   `git gtr new libresbx-tooling-proof --from-current --no-fetch --no-copy --yes`,
   `git gtr list --porcelain`, and
   `git gtr rm libresbx-tooling-proof --delete-branch --force --yes`.
6. Have the script atomically rename a completed JSON artifact with schema
   `libresbx-tooling-proof/v1`, literal Genie/git-gtr outputs, profile-env value,
   branch/worktree path, and boolean create/list/remove results to
   `.libresbx-tooling-proof.json`. The fixed Codex prompt instructs it only to
   execute `/usr/local/bin/libresbx-tooling-proof` exactly once and report
   completion; it does not describe or delegate the individual probes.
7. Bound install/provisioning at 15 minutes and Codex at 10 minutes. Parse Codex
   JSONL and require a single Bash `-c`/`-lc` shell tool-call event whose sole
   payload is exactly `/usr/local/bin/libresbx-tooling-proof`, then validate the
   artifact schema/outputs/booleans and absence of the guest worktree. Require
   Codex's deterministic hook-bypass-enabled status item, while asserting that
   combined process output has no case-insensitive interactive hook-trust
   approval, dialogue, or prompt text.
8. In `finally`, independently attempt removal of every derived sandbox and
   prove absence using a successful `msb list --format json`. The proof uses
   only its isolated explicit test-local template. Independently force-remove
   `.gtr-worktrees/libresbx-tooling-proof`, prune the host Git registry, and
   delete `refs/heads/libresbx-tooling-proof` if present; then verify directory
   absence, no matching `git worktree list --porcelain` record, and no proof
   branch ref. Attempt every cleanup step and report cleanup defects without
   masking a primary test failure. After final regression only, the operator may
   optionally update a user-global template outside Git.

**Acceptance Criteria:**
- [x] Final regression confirms the Group 1 public/package contract without
  moving documentation or installed-wheel implementation into this group.
- [x] Real-test preflight proves Microsandbox capability, clean git-gtr input,
  absent derived guest name, and usable auth without disclosing credentials.
- [x] Standard installers complete through `RUN`, explicit `/usr/local/bin`
  links make both tools available to the non-login workload, and Genie setup/init
  see the bootstrapped Codex installation.
- [x] The exact `sbx run codex` invocation exits within timeout, emits parseable
  JSONL with the exact verification-script payload through Codex's Bash wrapper,
  reports that hook bypass is enabled without any interactive trust dialogue,
  and leaves an atomically written `libresbx-tooling-proof/v1` artifact
  containing actual Genie/git-gtr output and successful create/list/remove
  proof.
- [x] Finally-cleanup independently attempts sandbox removal, host worktree
  force-removal, registry prune, and branch deletion, then proves sandbox,
  directory, worktree registry entry, and branch ref absence after success,
  assertion failure, timeout, or installer failure without masking the primary
  failure.
- [x] Full tests pass, the proof has no implicit/user-global template dependency,
  any optional user-global update remains outside Git, and production remains
  framework-neutral outside documentation/tests.

**Validation:**
```bash
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q tests

LIBRESBX_TEST_MSB="$(readlink -f "$(command -v msb)")" \
LIBRESBX_TEST_GTR_SOURCE="/absolute/clean/git-worktree-runner" \
LIBRESBX_TEST_TOOLING=1 \
PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest -q \
  tests/test_real_microsandbox_tooling_template.py
```

**depends-on:** ship-template-preparation-and-profiles

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] Ordinary `FROM`/`COPY` templates, no-template KVM invocations, and direct
  guest commands whose first token is not exactly `run` retain existing
  identity, create argv, and workload behavior; absolute-path `run` works in
  KVM and bwrap.
- [x] `sbx run codex` and `sbx run claude` work without a template; an explicitly
  selected template can replace a built-in and add a profile.
- [x] A fresh hello repository selected into the tooling template runs Genie
  lifecycle commands and creates/lists/removes a git-gtr worktree under the
  configured in-repository `.gtr-worktrees` path.
- [x] Codex starts with vetted Genie hooks and no hook-trust dialogue only because
  the selected template profile supplies the documented bypass flag.
- [x] A non-idempotent preparation step followed by failure never leaves a guest
  that a subsequent invocation reuses or reruns in partial state.
- [x] Missing/corrupt readiness visibly warns of guest-private-state loss, and
  inspect-observed unowned or identity-mismatched guests produce no `rm`; the
  residual provider TOCTOU is documented rather than claimed away.
- [x] All real-test guests and git-gtr worktrees are absent after success,
  assertion failure, timeout, or installer failure.

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Standard Genie installation needs public network and release-verification tools, and stable intentionally floats. | High | Gate the proof, pin/checksum the immutable installer script, record the observed stable version, and keep deterministic tests network-independent. |
| `--dangerously-bypass-hook-trust` runs enabled hooks without persisted review. | High | Supply it only from an explicitly selected profile whose installer source is pinned/reviewed; do not alter other approval or sandbox settings. |
| A crash or marker corruption can leave an incomplete guest, while marker loss on a modified ready guest is indistinguishable. | High | Warn that guest-private state will be lost; inspect `active_config.labels` immediately before removal and fail closed to manual cleanup on missing/malformed/unsafe output. |
| The provider offers no atomic inspect-and-remove operation, so a concurrent name replacement after a valid inspect is a residual TOCTOU risk. | Medium | Use adjacent inspect/rm as the best available provider verification, document the race, and do not add a lock subsystem whose authority the provider cannot enforce. |
| `RUN` can mutate the live writable project or disclose projected agent auth/API secrets over guest network access. | High | Name each exposure, show commands in dry-run, require explicit trusted-template selection, and add no automatic discovery. |
| Local git-gtr source may be dirty or contain symlinks. | Medium | Require an explicit absolute clean source tree and reject it during preflight before guest acquisition. |
| External installers or Codex may be slow or drift. | Medium | Use bounded timeouts, exact diagnostics without secrets, deterministic cleanup, and no retry/cache subsystem. |

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### 2026-07-17T09:21:55Z — Plan review

- **Reviewed wish SHA-256:** `7b181c06d8cf7e7309f44dfe45080f4c614ae7de93c292d7d88c720ba97e0c26`
- **Validation evidence:** `6 failed, 140 passed`
- **Verdict:** FIX-FIRST
- **Gap 1:** [HIGH] The plan retained tracked implicit `.libresbx` and a
  user-global default template instead of deleting the repository selector and
  keeping all proof templates explicit/test-local.
- **Gap 2:** [HIGH] Marker-less recovery reran provisioning in potentially
  partial state and claimed retry/exactly-once behavior that is invalid for a
  non-idempotent early instruction followed by a later failure.
- **Gap 3:** [HIGH] Parser and execution work were split, so the first group could
  accept `RUN` inertly instead of shipping a complete vertical slice.
- **Gap 4:** [HIGH] The real proof lacked a secret-safe auth preflight, concrete
  noninteractive Codex argv, machine-checkable guest artifact with actual tool
  output, bounded timeouts, and an assertion that no trust warning appeared.
- **Gap 5:** [HIGH] The Problem was not one testable sentence.
- **Disposition:** Status remains FIX-FIRST until a fresh independent plan
  review returns SHIP.

### 2026-07-17T09:39:36Z — Plan re-review (fix loop 1)

- **Reviewed wish SHA-256:** `839c41ea36097a50492349ae74433f90d2ec79cc93c96acf359bd83576264b09`
- **Verdict:** FIX-FIRST
- **Gap 1:** [HIGH] Making `run` a profile dispatcher silently broke the existing
  direct command spelling without reserving the token, documenting the break,
  or testing an explicit direct escape in both KVM and bwrap.
- **Gap 2:** [HIGH] Marker-loss recovery did not disclose destructive loss of
  guest-private state or require a fresh managed-ownership/exact-identity check
  immediately before deletion, leaving unrelated/mismatched guests at risk.
- **Gap 3:** [HIGH] The Codex prompt itself performed and reported the toolchain
  checks, so the proof was model-dependent rather than a deterministic copied
  guest script with a verified shell tool-call event and artifact schema.
- **Gap 4:** [HIGH] Real-test cleanup did not independently remove/prune and
  verify absence of the host-visible worktree registry entry and proof branch
  on every exit path without masking the primary failure.
- **Gap 5:** [HIGH] Group 1 omitted the minimum public docs/drift contract and
  installed-wheel `RUN`/profile coverage, so the claimed vertical slice was not
  independently public or package-shippable.
- **Disposition:** Status remains FIX-FIRST until a fresh independent plan
  review returns SHIP.

### 2026-07-17T09:45:50Z — Plan re-review (fix loop 2)

- **Reviewed wish SHA-256:** `f960677e6bd97bb28790d68edbcde60c80e4972c156b5f735d7798d0455b3604`
- **Verdict:** FIX-FIRST
- **Gap 1:** [HIGH] The destructive-recovery guard relied on
  `msb list --format json` for ownership labels, but list is only a
  presence/absence surface. The plan needed a fresh
  `msb inspect --format json <expected-name>` immediately before removal,
  validation of exact `active_config.labels` managed/identity values, fail-closed
  tests for unsafe inspect output, and an explicit residual inspect-to-remove
  TOCTOU limitation rather than an atomicity claim.
- **Disposition:** Status remains FIX-FIRST until a fresh independent plan
  review returns SHIP.

### 2026-07-17T09:49:38Z — Final plan review (fix loop 3)

- **Reviewed wish SHA-256:** `f3399f41cac219db7399100eca1cd9f3742fa6030f034f010cdfec1782d6db5c`
- **Evidence:** pre-implementation unit baseline `113 passed`;
  `git diff --check` passed; worktree verified through git-gtr and native Git;
  real read-only `msb inspect --format json` confirmed ownership labels under
  `active_config.labels`.
- **Verdict:** SHIP
- **Gaps:** none.
- **Disposition:** Plan approved for execution.

### 2026-07-17T10:09:46Z — Group 1 execution review

- **Validation:** exact Group 1 command `184 passed`; `git diff --check`
  passed; changed files matched the approved group scope.
- **Verdict:** FIX-FIRST
- **Gap:** [HIGH] running guests were removed without Microsandbox's required
  `--force`, so real marker-loss and failed-`RUN` recovery could not succeed.
- **Advisory gaps:** distinguish semantic marker invalidity from provider
  failure, reject NUL in `RUN`, contain process-seam errors, and add direct
  no-`RUN`/built-in/replaced-Claude coverage.

### 2026-07-17T10:19:13Z — Group 1 re-review (fix loop 1)

- **Validation:** exact Group 1 command `196 passed`; `git diff --check`
  passed.
- **Verdict:** FIX-FIRST
- **Gap:** [HIGH] `_capture()` did not translate cleanup-inspection
  `OSError`/`ValueError`, allowing a raw exception to mask the original failed
  `RUN` and omit manual-cleanup guidance.

### 2026-07-17T10:21:56Z — Group 1 re-review (fix loop 2)

- **Validation:** exact Group 1 command `198 passed`; full suite `397 passed,
  1 skipped`; `git diff --check` passed.
- **Verdict:** SHIP
- **Gaps:** none.
- **Evidence:** forced guarded removal, readiness sentinels, fail-closed provider
  errors, NUL rejection, process-error containment, installed-wheel built-ins,
  no-`RUN` lifecycle behavior, and replaced-Claude behavior all have direct
  passing coverage. Architecture/security re-review reported no findings.

### 2026-07-17T10:59:00Z — Group 2 execution review

- **Provided evidence:** real proof `1 passed in 58.07s`; Genie `5.260714.3`,
  git-gtr `2.8.0`, Codex `0.144.5`; full suite `397 passed, 2 skipped`.
- **Verdict:** FIX-FIRST
- **Gap:** [HIGH] Host cleanup verification exceptions could mask the primary
  failure and skip later cleanup checks.
- **Additional lens findings:** cleanup targeted only the preview-derived guest;
  diagnostics could expose secret-bearing output; JSONL capture had a
  cross-pipe scheduling race.

### 2026-07-17T11:09:04Z — Group 2 re-review (fix loop 1)

- **Validation:** non-real gate `3 passed, 1 skipped`; full suite `400 passed,
  2 skipped`; exact Group 1 suite `198 passed`; compilation and diff check
  passed.
- **Verdict:** SHIP
- **Evidence:** Cleanup checks are independently contained, primary failures are
  preserved, every guest added to isolated Microsandbox state is removed,
  diagnostics withhold captured streams, and complete-stdout JSONL parsing has
  direct fault coverage.
- **Security follow-up:** A supplied git-gtr version probe still ran after auth
  staging and raw doctor/version output remained reachable from diagnostics.

### 2026-07-17T11:13:10Z — Final Group 2 re-review (fix loop 2)

- **Validation:** non-real gate `4 passed, 1 skipped`; full suite `401 passed,
  2 skipped`; exact Group 1 suite `198 passed`; compilation and diff check
  passed.
- **Verdict:** SHIP
- **Gaps:** none.
- **Evidence:** Source/provider preflights run before auth staging with
  credential variables removed; doctor/version output is withheld; git-gtr
  version output is strict-format validated; injected-secret tests cover the
  remaining paths. The earlier cleanup, JSONL, exact-payload, artifact, and
  no-dialogue guarantees remain covered. Final architecture/security lens:
  no findings.

### 2026-07-17T11:15:48Z — Root final validation

- **Real proof:** `5 passed in 53.07s`, including a fresh isolated
  Microsandbox with Genie `5.260714.3`, git-gtr `2.8.0`, Codex's exact Bash
  payload, required hook-bypass status, no interactive trust dialogue, and
  cleanup `ok` for guest, worktree registry/directory, and branch.
- **Full regression:** `401 passed, 2 skipped in 10.89s`.
- **Diff hygiene:** `git diff --check` passed.
- **Runtime refinement:** The standard noninteractive Genie setup is
  `genie setup --quick --codex`. Codex `0.144.5` reports the requested command
  through a Bash `-c`/`-lc` wrapper and emits an informational bypass-enabled
  status; neither behavior introduces an interactive trust step.

### 2026-07-17T11:17:24Z — Final whole-branch execution review

- **Target:** `feature/template-provisioning` at `7d50e41`, based on `b89c276`.
- **Validation:** reviewer non-real gate `4 passed, 1 skipped`; provided live
  proof `5 passed in 53.07s`; full suite `401 passed, 2 skipped`; exact Group 1
  suite `198 passed`; clean status and diff hygiene.
- **Verdict:** SHIP
- **Gaps:** none.
- **Evidence:** Named profiles, ordered `RUN`, lifecycle recovery, public docs,
  installed-wheel behavior, secret-safe real proof, cleanup, and review history
  satisfy the Wish. Production remains framework-neutral and adds no builder,
  daemon, cache framework, trust database, snapshot system, or tool-specific
  branch.

## Files to Create/Modify

```text
src/libresbx/environment_templates.py
src/libresbx/microsandbox_backend.py
src/libresbx/cli.py
tests/unit/test_environment_templates.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_dry_run.py
tests/test_architecture.py
tests/test_packaging.py
tests/test_real_microsandbox_tooling_template.py
tests/test_docs.py
README.md
sbx.1
.libresbx  # delete tracked implicit selector
```
