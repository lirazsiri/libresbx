# Wish: Project Host Codex and Claude into Built-in Sandboxes

| Field | Value |
|-------|-------|
| **Status** | DRAFT |
| **Slug** | `host-agent-projection` |
| **Date** | 2026-07-24 |
| **Author** | Codex |
| **Appetite** | medium |
| **Branch** | `host-agent-projection` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm — direct wish_ |

## Summary

Make the built-in `codex` and `claude` templates prefer the compatible native
tool already installed on the trusted host, exposed to the guest through a
read-only Microsandbox mount and a stable PATH launcher. This removes the
roughly ten-second registry installation from the normal first launch while
retaining the current network npm installation only when no compatible local
payload can be resolved.

## Scope

### IN

- Resolve the host Codex or Claude selected by `PATH` only when LibreSBX falls
  through to the corresponding built-in template; project-local and global
  templates, including templates named `codex` or `claude`, keep their current
  behavior.
- Support the current official Linux x86-64 layouts: an official Codex npm
  launcher whose adjacent platform package contains the
  `x86_64-unknown-linux-musl` native payload directory, a directly installed
  Codex native ELF, and Claude's resolved native ELF.
- Validate canonical sources as real regular files/directories, validate Linux
  x86-64 ELF compatibility, probe the selected native executable's version,
  and derive a payload fingerprint from its canonical source, version, and
  deterministic file metadata.
- Mount the selected Codex target directory at
  `/opt/libresbx/host-tools/codex:ro` or the selected Claude executable at
  `/opt/libresbx/host-tools/claude/claude:ro`; register a Microsandbox
  `--script` named `codex` or `claude` so both the built-in entrypoint and an
  explicit guest command use the mounted native executable.
- Keep `npm install --global @openai/codex@latest` or
  `npm install --global @anthropic-ai/claude-code@latest` as the built-in
  fallback only when local discovery returns absent, unresolvable, or
  incompatible before sandbox creation.
- Include projection mode (`local` or `network-fallback`), local version, and
  payload fingerprint in template/sandbox identity and a built-in-agent
  compatibility label used during persistent-sandbox selection.
- Add focused unit/contract coverage, an opt-in real Microsandbox proof for
  exact versions/read-only behavior/latency, user documentation, and the
  required package version bump from `0.2.0` to `0.3.0`.

### OUT

- No downloader, host-tool cache, daemon, package builder, trust database, or
  background update process.
- No new CLI/config option for selecting a host payload or forcing a projection
  mode; the built-in template is local-first and falls back automatically.
- No change to general `--ro-bind` or template `COPY` semantics, which remain
  private pre-boot copies in Microsandbox mode.
- No projection for custom templates or arbitrary executables, and no
  cross-platform packaging beyond LibreSBX's supported Linux x86-64 host/guest
  runtime.
- No vendoring of Codex, Claude, Node, glibc, or host shared-library trees into
  LibreSBX.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use Microsandbox's native read-only mount plus `--script` primitives. | They already provide the required live immutable exposure and a PATH entry without copying hundreds of megabytes or adding a guest package manager step. Direct probes succeeded for host Codex 0.145.0 and Claude 2.1.216, and writes failed with `Read-only file system`. |
| 2 | Resolve local tools only for the actual built-in fallback, not by the template name or `agent` flag alone. | A project/global template may also be named `codex` or `claude`; keeping discovery on the built-in provenance boundary leaves all user templates unchanged. |
| 3 | Project the full Codex target directory but only the Claude executable. | Codex's Rust CLI ships alongside `codex-code-mode-host`, `rg`, `bwrap`, and resources addressed relative to the native binary. The current Claude installation is one dynamically linked ELF that ran successfully in the built-in image. |
| 4 | Select local projection first; retain the current npm preparation as a pre-create fallback for absent, unresolvable, or incompatible host tools. | This preserves a working built-in template on hosts without a supported local installation while making the common local path fast. The selected mode is fixed before planning; a mount or guest launch failure does not silently switch to a network install. |
| 5 | Fingerprint the selected mode and host payload and filter persistent reuse by a dedicated compatibility label. | Existing selection intentionally reconnects to the most recent workspace sandbox even when other creation settings differ. A narrow built-in-agent label prevents a host path/version change or a local/fallback transition from reusing a sandbox prepared for another payload, while preserving normal `--new` identity behavior. |
| 6 | Keep general read-only projections as copies. | Their private-copy contract is documented and tested. A distinct built-in host-tool projection prevents this feature from changing unrelated isolation behavior. |
| 7 | Treat a 3.0-second cached-image first launch as the performance gate. | Baselines were 9.98s for Codex and 10.85s for Claude. A no-preparation LibreSBX create measured 0.58s, while direct create-plus-version probes measured about 0.18s and 0.39s; 3.0s is at least 70% below both baselines and leaves more than five times the observed LibreSBX floor for variance. |

## Simplicity Case

- **Simplest complete design:** Resolve one trusted host payload while building
  an actual built-in template, attach immutable projection metadata to that
  resolved template, translate it to one `:ro` mount and one Microsandbox
  script, and otherwise emit the existing npm `RUN`. No payload is copied,
  downloaded, transformed, or managed by LibreSBX on the fast path.
- **Added machinery:** One small host-agent resolver is required because the
  host `codex` command may be a JavaScript launcher while the guest must receive
  its adjacent native platform payload. One compatibility fingerprint/label is
  required because current persistent selection does not require the newly
  computed plan identity to match the most recent workspace sandbox.
- **Deferred until measured:** Support another official host layout only after
  a real supported-host installation cannot be resolved by the direct-ELF or
  current official npm-layout paths. Add content hashing instead of trusted
  version plus deterministic stat metadata only if a same-version in-place
  replacement is observed to evade the payload fingerprint. Consider a
  configurable mode only if automatic local-first selection causes a concrete
  user need that the fallback cannot serve.
- **Complexity removed:** No Node runtime in the guest, guest-side resolver,
  cache invalidation protocol, download lock, package mirror, retry state, or
  recovery path. Local discovery either selects a complete compatible payload
  before create or leaves the unchanged npm fallback; failures after selection
  are reported directly.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [ ] With compatible host installations, `sbx --new --template codex codex
  --version` and the Claude equivalent print exactly the corresponding host
  command's version output and execute no template preparation/npm command.
- [ ] The Codex target directory and Claude executable appear in
  `msb create` as `--mount-dir ...:ro` and `--mount-file ...:ro`,
  respectively, and an attempted guest write to each mounted native executable
  fails.
- [ ] A missing, malformed, unsupported-architecture, or unresolvable local
  installation selects the existing network npm preparation before create;
  an error after a valid local projection has been selected fails clearly and
  never runs npm as a retry.
- [ ] Custom templates, including project/global templates named `codex` or
  `claude`, do not perform host-tool discovery and retain their existing
  template plan.
- [ ] Changing between local and network-fallback modes, or changing the local
  canonical source, reported version, or payload metadata, changes the
  compatibility fingerprint; automatic reuse excludes mismatched built-in
  sandboxes and an explicit mismatched selector fails with an actionable error.
- [ ] On the reference host with both built-in images already cached, each
  clean `--new` version launch completes in at most 3.0 seconds. This is
  materially below the measured 9.98s Codex and 10.85s Claude baselines.
- [ ] User documentation explains local-first behavior and network fallback
  without exposing irrelevant implementation detail, the full non-real test
  suite passes, and `pyproject.toml` reports version `0.3.0`.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — stateful persistent-reuse compatibility | `engineer-standard` / high | Implement local-first discovery, built-in template selection, read-only projection, stable scripts, and compatibility-aware identity/reuse with focused deterministic tests. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — real-runtime timing is environment-sensitive; package version/release surface changes | `engineer-standard` / high | Prove the complete feature on real Microsandbox, document the user behavior, bump to 0.3.0, and run regression gates. |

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

### Group 1: Local-first host-agent projection

**Goal:** Make actual built-in Codex and Claude plans select and safely reuse
the exact compatible host-native payload without a guest npm install.

**Deliverables:**
1. Add a small `host_agents` resolver with injected filesystem/process seams
   for direct ELF and official Codex npm-layout discovery, Linux x86-64 ELF
   validation, exact version probing, and deterministic payload fingerprints.
2. Extend built-in template resolution with explicit local versus
   network-fallback metadata; custom template resolution never calls the host
   resolver, and fallback retains the current verbose npm preparation.
3. Translate local metadata into the stable `/opt/libresbx/host-tools/...`
   `:ro` mounts and `--script` PATH launchers without changing ordinary
   read-only projection semantics.
4. Put mode/version/payload identity into the template digest and a
   built-in-agent compatibility label; use the label to accept automatic and
   explicit persistent reuse only for compatible built-in payloads.
5. Add focused unit, CLI-contract, and dry-run tests for discovery variants,
   local and fallback plans, exact create arguments, no npm on the fast path,
   selected-path failure behavior, identity transitions, and custom-template
   non-regression.

**Acceptance Criteria:**
- [ ] A compatible fixture Codex npm installation resolves the target directory
  containing `bin/codex` and support resources; direct Codex and Claude ELF
  fixtures resolve as files, with normalized exact version and payload
  fingerprints.
- [ ] Missing/incompatible/unresolvable fixtures return the fallback decision
  without mutating anything; version-probe or filesystem errors are contained
  to discovery and represented as fallback before planning.
- [ ] Local built-ins have no template `RUN`, emit the expected `:ro` mount and
  named script, and use that script for default and explicit commands.
- [ ] Fallback built-ins retain the exact current verbose npm `RUN`; session
  mocks prove npm is never called following any selected-local create, mount,
  readiness, or workload failure.
- [ ] Built-in compatibility labels reject local/fallback or fingerprint
  mismatches, while matching labels and unrelated custom templates preserve
  existing persistent-selection behavior.
- [ ] Existing workspace, authentication, template-copy, and user `--ro-bind`
  tests remain green.

**Validation:**
```bash
python -m pytest -q \
  tests/unit/test_host_agents.py \
  tests/unit/test_environment_templates.py \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_microsandbox_auth_mounts.py \
  tests/test_cli_contract.py \
  tests/test_dry_run.py
```

**depends-on:** none

---

### Group 2: Real-runtime proof and release surfaces

**Goal:** Demonstrate the version, immutability, fallback, and latency outcomes
end to end, then ship the behavior as LibreSBX 0.3.0.

**Deliverables:**
1. Add an explicit opt-in real Microsandbox test that resolves the installed
   host Codex and Claude, records their exact `--version` output, launches a
   fresh built-in sandbox for each, compares exact guest output, verifies a
   mounted-executable write fails, measures elapsed launch time, and removes
   every test sandbox in cleanup.
2. Cover the missing-local fallback at the CLI/session contract boundary
   without requiring a registry download in the default suite.
3. Update `README.md` and `sbx.1` with concise local-first/fallback behavior,
   update documentation assertions, and bump `[project].version` to `0.3.0`.
4. Run the full non-real suite plus the reference-host real proof with cached
   built-in images and retain elapsed-time evidence for both agents.

**Acceptance Criteria:**
- [ ] The real proof compares exact nonempty host and guest version output for
  Codex and Claude, and both guest write attempts fail while the host payloads
  remain unchanged.
- [ ] Each measured fresh version launch is at most 3.0 seconds on the same
  cached-image reference host used for the 9.98s/10.85s baselines; the test
  reports individual elapsed values on failure.
- [ ] The missing-local contract executes the existing correct npm package
  preparation, while a selected-local failure test observes no npm command.
- [ ] Documentation states that compatible host tools are mounted read-only,
  that missing/incompatible local tools fall back to network installation, and
  that custom templates are unaffected.
- [ ] Package metadata is exactly `0.3.0`; the complete non-real suite passes,
  and real-test cleanup verifies that no test sandbox remains.

**Validation:**
```bash
python -m pytest -q
LIBRESBX_REAL_HOST_AGENTS=1 python -m pytest -q \
  tests/test_real_microsandbox_host_agents.py
python -m build
```

**depends-on:** group-1-local-first-host-agent-projection

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] From `/home/z/projects/helloworld` with
  `XDG_CONFIG_HOME=/tmp/libresbx-perf-empty-config`, capture host and guest
  output for `/usr/bin/time env ... sbx --new --template codex codex --version`
  and its Claude equivalent; exact versions match and each elapsed value is
  `<=3.0s`.
- [ ] Inspect each created sandbox, confirm the host payload mount has `ro`
  options, attempt to append to the mounted native executable, require a
  nonzero result, then remove the exact sandbox and verify absence.
- [ ] With host-agent lookup injected as unavailable, verify the dry-run and
  session contract select the appropriate existing verbose npm preparation;
  with lookup selected, verify no `npm`, `npx`, or registry preparation process
  is invoked.
- [ ] Run custom templates named `codex` and `claude` through resolution tests
  and confirm their digest, copies, runs, environment, and entrypoint are
  unaffected by host discovery.
- [ ] Change fixture path, version, payload stat metadata, and local/fallback
  mode independently; each mismatch must prevent silent persistent reuse.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Official Codex launcher/package layouts can change. | Medium | Support the current official adjacent optional-package layout and direct ELF form only. An unrecognized layout takes the existing npm fallback; add another resolver only after a real layout is observed. |
| Claude is dynamically linked and a future host build may require libraries absent from the built-in image. | Medium | Validate Linux x86-64 ELF before selection and retain the pre-create fallback for incompatible discovery. If a selected payload later fails in the guest, report that failure without silently changing modes; do not mount host library trees. |
| Live read-only mounts reflect in-place host changes while a sandbox exists. | Medium | Fingerprint trusted version and deterministic payload metadata for selection and reject compatibility-label mismatches on later launches. The host is trusted; do not add content-addressed storage or anti-tamper machinery. |
| Timing varies with image pulls, host load, and Git synchronization. | Medium | Gate only on the same reference host with both images cached, report elapsed time per agent, and use a 3.0s ceiling that is over five times the measured 0.58s no-preparation floor while still at least 70% faster than baseline. |
| Automatic fallback could conceal why the fast path was not used. | Low | Show local versus network-fallback mode and the normalized local version in verbose/dry-run diagnostics without exposing host package internals in ordinary output. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

---

## Files to Create/Modify

```
CREATE src/libresbx/host_agents.py
CREATE tests/unit/test_host_agents.py
CREATE tests/test_real_microsandbox_host_agents.py
MODIFY src/libresbx/environment_templates.py
MODIFY src/libresbx/cli.py
MODIFY src/libresbx/microsandbox_backend.py
MODIFY tests/unit/test_environment_templates.py
MODIFY tests/unit/test_microsandbox_backend.py
MODIFY tests/test_cli_contract.py
MODIFY tests/test_dry_run.py
MODIFY README.md
MODIFY sbx.1
MODIFY tests/test_docs.py
MODIFY pyproject.toml
```
