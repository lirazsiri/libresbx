# Wish: Sandbox Tooling Injection

| Field | Value |
|-------|-------|
| **Status** | BLOCKED |
| **Slug** | `sandbox-tooling-injection` |
| **Date** | 2026-07-17 |
| **Author** | Codex with user direction |
| **Appetite** | medium |
| **Branch** | `main` |
| **Delivery** | Local development: commit directly to `main`; no pull request |
| **Repos touched** | `libresbx` |
| **Design** | [DESIGN.md](../../brainstorms/sandbox-tooling-injection/DESIGN.md) |

## Summary

Add explicit, persistent opt-in provisioning of Genie inside LibreSBX's existing
Microsandbox guests so users do not reinstall it by hand for every sandbox.
Reuse the current persistent guest and agent-bootstrap lifecycle, Genie's
supported verified installer, and local integration synchronization while
keeping host tool homes, custom images, and generic framework infrastructure
out of the trust boundary.

## Problem

Users cannot declaratively make Genie available in a LibreSBX Microsandbox, so
each distinct persistent guest requires manual setup or unsafe ad-hoc host-state
copying before the framework and its client integrations can be used.

## Scope

### IN

- Add `--with-genie` and `--no-genie` plus a `with-genie` `.libresbx`
  directive with existing CLI-over-config precedence and `--save` amendment
  semantics.
- Reject effective Genie enablement with bubblewrap before saving or acquiring
  resources; allow `--no-genie` to override persisted enablement for bwrap.
- Carry Genie enablement and one provisioning-recipe revision through
  `MicrosandboxPlan` identity and conditional dry-run presentation.
- Extend the concrete Microsandbox session with first-use guest-native Genie
  installation and reconnect-time integration-only synchronization.
- Fetch an immutable audited installer revision to a fixed guest path, compare
  its SHA-256 with a LibreSBX constant, retain Genie's attestation/cosign release
  verification, and forbid insecure/channel/home overrides.
- Run install, probe, and sync from `/root` using fixed absolute executables, a
  minimal guest environment, and allowlisted `codex`, `claude`, or `none`
  integration mode.
- Fail before workload execution on installer, checksum, provenance, probe,
  sync, or unexpected version-change errors, with actionable progress/errors.
- Add deterministic fake-boundary coverage, architecture/config/docs contracts,
  and one separately gated real-Microsandbox smoke test.
- Document identity-scoped installation, target-specific explicit update and
  removal flows, trust cost, and repository-local Codex/Claude skill paths.

### OUT

- Bubblewrap provisioning or changes to its current host-side skill behavior.
- Automatic enablement from `.genie/`, host `PATH`, or host installations.
- Mirroring `~/.genie`, `~/.codex`, `~/.claude`, arbitrary personal skills, or
  plugin caches into a guest.
- A general framework registry, provisioning protocol, package manager,
  manifest format, trust database, daemon, background updater, or retry state
  machine.
- Custom images or image variants, custom kernel/root-filesystem machinery, or
  changes to the off-the-shelf digest-pinned Microsandbox image contract.
- Silent Genie binary updates, non-stable channels, local-checkout injection,
  offline mirrors, or exact cross-machine framework-version pinning.
- Credential-projection changes, project-write restrictions, network-default
  changes, or changes to current Codex/Claude package pins.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use explicit positive/negative Genie policy | Repository contents and host state are not consent to install another trusted framework. |
| 2 | Keep provisioning KVM-only | The missing environment is the persistent guest; bwrap has different host projection semantics. |
| 3 | Put enablement and recipe revision in plan identity | Enabled and disabled state cannot leak across guests, and incompatible recipe changes get a clean replacement path. |
| 4 | Use guest-native official installation | Genie configures the actual guest client/home and no broad host home crosses the boundary. |
| 5 | Pin installer commit `73b6daf3275dfea2f7a875d85ec49cc1b54e7881` and SHA-256 `3dc210b720c8236ac0c0d1ea21d267af9aa63cc61269f4416fe2f88a02484e40` | Prevents unauthorized installer substitution without inventing a verifier; the script retains upstream release provenance verification and the authorized publisher remains explicitly trusted. |
| 6 | Install once and run only `update --sync-only` on reconnect | Avoids repeated setup and repairs installed integration assets without silently updating the binary. |
| 7 | Use a fixed guest environment and allowlisted argv | Host/config values cannot choose insecure mode, another channel/home, or a shadowed executable. |
| 8 | Implement Genie directly | One framework does not justify a registry, protocol, or generic lifecycle abstraction. |
| 9 | Keep project skills in repository conventions | `.agents/skills/` and `.claude/skills/` already travel through the live project mount. |

### Pinned Genie Installer Contract

- **Revision:** `73b6daf3275dfea2f7a875d85ec49cc1b54e7881`
- **URL:** `https://raw.githubusercontent.com/automagik-dev/genie/73b6daf3275dfea2f7a875d85ec49cc1b54e7881/install.sh`
- **SHA-256:** `3dc210b720c8236ac0c0d1ea21d267af9aa63cc61269f4416fe2f88a02484e40`
- **Guest workdir:** `/root`
- **Guest environment:** exactly `HOME=/root`,
  `PATH=/root/.local/bin:/usr/local/bin:/usr/bin:/bin`,
  `GENIE_HOME=/root/.genie`, `GENIE_CHANNEL=stable`, `INSECURE=0`,
  `GENIE_INSTALL_SOURCE_ONLY=0`, and `LC_ALL=C`; no inherited host, config, or
  workload variables.
- **Absolute prerequisites checked before fetch:** `/usr/bin/env`,
  `/usr/bin/test`, `/usr/bin/curl`, `/usr/bin/sha256sum`, `/usr/bin/bash`,
  `/usr/bin/tar`, and `/usr/bin/uname`.
- **Fixed download target:** `/tmp/libresbx-genie-install.sh`.
- **Install invocation:** `/usr/bin/bash
  /tmp/libresbx-genie-install.sh --integrations <mode>`, where `<mode>` is only
  `codex`, `claude`, or `none`; the audited installer hands off to
  `genie install --integrations <mode>` and retains its stable-manifest plus
  attestation/cosign verification path.
- **Reconnect invocation:** `/root/.local/bin/genie --no-interactive update
  --sync-only`, bracketed by `/root/.local/bin/genie --version` probes.

## Simplicity Case

- **Simplest complete design:** one optional policy value and one concrete Genie
  provisioning step beside the existing persistent-agent bootstrap.
- **Added machinery:** a recipe revision is required by the existing managed
  identity/reuse contract; immutable installer revision and checksum are
  required because network-fetched code runs before the workload with project
  and possibly subscription-credential access.
- **Deferred until measured:** extract a common framework interface after a
  second framework is requested; add personal host-skill import after a user
  story defines source/collision rules; pin exact releases if users require
  cross-machine reproducibility or rollback evidence appears; add offline
  artifacts only for a demonstrated offline bootstrap need.
- **Complexity removed:** no host synchronization, installer marker database,
  image variant, generic manifest, daemon, retry/recovery framework, or
  background update state.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] CLI/config/save precedence is deterministic, and invalid effective
  bwrap+Genie combinations fail before config mutation or resource acquisition.
- [ ] Genie enablement and recipe revision separate managed sandbox identities;
  dry-run reports conditional ensure/sync intent without performing work.
- [ ] First use installs through the immutable checksummed official installer,
  upstream provenance verification, fixed environment, and selected client
  integration before workload execution.
- [ ] Reconnect avoids reinstall/download, runs noninteractive sync-only, proves
  the pre/post Genie version is unchanged, and then runs the workload.
- [ ] Every provisioning failure is actionable and fail-closed with no insecure
  retry, direct-host execution, or fallback backend.
- [ ] Host/config values cannot choose insecure mode, another channel/home, a
  shadowed executable, or a non-allowlisted integration mode.
- [ ] Missing fixed prerequisites fail before the installer fetch and name the
  missing guest executable plus the image/remediation expectation.
- [ ] No broad agent/framework home or arbitrary personal skill projection is
  added, and existing disabled/KVM/auth behavior remains unchanged.
- [ ] Documentation names per-plan installation cost, publisher trust, exact
  project skill paths, target-specific update/removal commands, and the
  distinction between `--no-genie`, guest uninstall, and `msb rm`.
- [ ] Focused, full, architecture, and docs validation pass; the gated real-
  Microsandbox harness skips only for named prerequisites, while release/QA
  records a successful capability-enabled run using `genie doctor --json` as
  the public integration probe.

## Execution Strategy

### Wave 1 (complete vertical feature)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 6 — stateful agent lifecycle, security-sensitive bootstrap, and public acceptance | `engineer-complex` / high | Land the complete opt-in policy, secure provisioning lifecycle, deterministic coverage, and minimum usable docs together. |

### Wave 2 (validation-only after Group 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 3 — capability-gated integration plus release/QA evidence | `engineer-standard` / high | Add the real-Microsandbox harness, run full regression gates, and record a capability-enabled smoke result. |

The groups are sequential. Group 1 is a complete independently usable vertical
feature; Group 2 adds validation only and does not activate or redefine public
behavior. No parallel writers or new worktrees are required.

## Execution Groups

### Group 1: Complete opt-in Genie provisioning

**Goal:** Deliver a complete documented opt-in that securely provisions and
reconciles Genie before each enabled workload.

**Deliverables:**
1. Extend parsing, config load/amend/save, and effective policy with
   `--with-genie`, `--no-genie`, and `with-genie`, including pre-save bwrap
   compatibility validation.
2. Add Genie enablement and a constant recipe revision to `MicrosandboxPlan`
   identity, then implement prerequisite preflight, immutable installer fetch,
   SHA-256 comparison, verified stable install, client integration selection,
   version probes, and reconnect sync-only ordering under the pinned contract.
3. Render conditional `ensure-genie-if-missing` and
   `sync-genie-after-ensure` dry-run lines with sandbox name, integration mode,
   immutable installer revision/checksum, and no acquisition or secret values.
4. Add deterministic config/identity/ordering/hostile-environment/failure tests
   and architecture assertions using fake process/network boundaries.
5. Ship CLI help, README, and man-page guidance for opt-in/config, per-identity
   first use, publisher trust, target-specific explicit update/removal, stable
   no-auto-update behavior, and repository-local versus personal skills.

**Acceptance Criteria:**
- [ ] CLI overrides config in both directions; `--save` adds/removes only the
  Genie directive and rejects `--with-genie --no-kvm --save` without writing.
- [ ] Effective enablement with bwrap gives a what/why/next error, while
  `--no-genie` restores valid bwrap behavior over persisted enablement.
- [ ] Enabled/disabled and recipe-revision plans have the intended identity
  differences; all unrelated identity behavior remains stable.
- [ ] Dry-run contains accurate conditional intent and performs no probe,
  download, checksum, install, sync, or other resource acquisition.
- [ ] Missing Genie performs prerequisite preflight → fixed fetch → host-side
  checksum comparison → verified install → version probe → workload in order,
  with `codex`, `claude`, or `none` mode.
- [ ] Existing Genie performs probe → sync-only → unchanged-version proof →
  workload, with no installer download or full update.
- [ ] The exact pinned URL/SHA, fixed environment/workdir/absolute paths, and
  allowlisted mode are locked by contract tests; hostile values cannot select
  insecure mode, another channel/home, or a shadowed executable.
- [ ] Missing prerequisite, checksum, installer, provenance, probe, sync, and
  version-change failures stop before fetch/workload as applicable and provide
  a what/why/next infrastructure error.
- [ ] Help, README, man page, parser, config, and runtime agree; disabled sessions
  retain current calls and no broad host-home/personal-skill projection appears.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_cli.py tests/test_cli_contract.py tests/test_dry_run.py tests/unit/test_config.py tests/unit/test_microsandbox_backend.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_docs.py tests/contract/test_lifecycle.py tests/test_architecture.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** none

---

### Group 2: Real-Microsandbox smoke and final regression

**Goal:** Prove the already complete feature in a real isolated guest and capture
the final regression evidence without changing its public contract.

**Deliverables:**
1. Add `tests/test_microsandbox_integration.py` with a named environment gate,
   explicit Microsandbox/KVM/network prerequisite checks, a temporary project
   and HOME with no real credentials, unique managed identity, and cleanup.
2. Exercise one Codex guest through first install and reconnect, then use the
   supported `genie doctor --json` diagnostic inside the target guest to prove
   its Codex integration is enabled/healthy without inspecting private layouts.
3. Run focused, docs, architecture, packaging, and complete checkout-pinned
   regression gates; record the capability-enabled smoke command and outcome.

**Acceptance Criteria:**
- [ ] With the gate absent, the smoke skips with a named opt-in reason; with the
  gate present, each missing capability reports its exact prerequisite.
- [ ] A capability-enabled run records first install and reconnect success,
  unchanged Genie version, and healthy Codex integration from
  `genie doctor --json`.
- [ ] The smoke never reads the real HOME or credentials and removes its unique
  sandbox/project artifacts even when assertions fail.
- [ ] Full deterministic tests pass independently of the gated environment, and
  the implementation remains within the approved files and thin-adapter scope.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_microsandbox_integration.py -q -ra
LIBRESBX_RUN_MICROSANDBOX_INTEGRATION=1 env PYTHONPATH="$PWD/src" python3 -m pytest tests/test_microsandbox_integration.py -q -ra
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
```

**depends-on:** complete-opt-in-genie-provisioning

---

## QA Criteria

_What must be verified on main after the implementation commit._

- [ ] Saving `with-genie`, overriding it with `--no-genie`, and re-enabling it
  select the documented KVM/bwrap identities without corrupting `.libresbx`.
- [ ] A real Codex or Claude Microsandbox installs Genie once, reconnects with
  sync-only behavior, and exposes the expected integration before the agent.
- [ ] Dry-run, first-use progress, provisioning failures, explicit update, and
  removal guidance answer what happened, why, and the next action.
- [ ] Existing disabled KVM, authentication, bubblewrap, packaging, help, and
  entry-point behavior remain regression-free.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Authorized Genie publisher/workflow ships malicious attested code | High | Explicit opt-in and TCB documentation; no claim that provenance makes the publisher harmless. |
| Host/config values influence installer behavior | High | Fixed workdir/environment/absolute argv and hostile-environment tests. |
| Integration sync updates the binary | High | Use only sync-only and compare pre/post versions before workload execution. |
| Stable manifest rolls back or varies across new guests | Medium | Report resolved version, accept first-install variability, and trigger exact pinning only on reproducibility demand or rollback evidence. |
| Each plan identity repeats first setup | Medium | Document identity-scoped persistence and show target identity in dry-run/progress. |
| Installer prerequisites drift in the base image | Medium | Validate before fetch, fail actionably, and maintain a gated real-guest smoke. |

---

## Review Results

### User Scope Rejection — 2026-07-17

- **Decision:** The user rejected this plan after approval because it hardwires
  Genie instead of solving reusable skills/framework provisioning.
- **Specification blocker:** Genie must be example template content, not a
  LibreSBX flag, directive, installer contract, or production integration.
- **Corrective route:** Do not execute this wish. Resume discovery in
  [Sandbox environment templates](../../brainstorms/sandbox-environment-templates/DRAFT.md),
  then replace this plan only after a new reviewed design captures generic
  cross-project template selection and inheritance.

### Plan Review — 2026-07-17T05:34:31Z

- **Review context:** Plan review against the reviewed design and repository
  `AGENTS.md`.
- **Reviewed target:** `WISH.md` SHA-256
  `7f7003e2acbe16b260e60a34280ba6d13ad39b193fe37e2515f7e6c64cff725d`.
- **Reviewer:** `/root/tooling_injection_plan_review`
- **Verdict:** SHIP
- **Validations:** pinned installer bytes matched SHA-256
  `3dc210b720c8236ac0c0d1ea21d267af9aa63cc61269f4416fe2f88a02484e40`;
  upstream manifest/attestation/cosign path and integration forwarding were
  present; `genie doctor --json` was supported; design evidence verified;
  `git diff --cached --check`, placeholder/structure scans, validation-path
  inspection, two-row task linkage, scope, dependency, architecture, and direct
  `main` delivery checks passed.
- **Gaps:** none.
- **Note:** implementation-dependent tests were not run because the planned
  flags and new smoke-test file do not exist yet.

---

## Files to Create/Modify

```text
src/libresbx/cli.py
src/libresbx/config.py
src/libresbx/microsandbox_backend.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_dry_run.py
tests/test_docs.py
tests/test_microsandbox_integration.py
tests/contract/test_lifecycle.py
tests/unit/test_config.py
tests/unit/test_microsandbox_backend.py
tests/test_architecture.py
README.md
sbx.1
```
