# Wish: Project Host Codex and Claude into Built-in Sandboxes

| Field | Value |
|-------|-------|
| **Status** | SHIPPED |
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
- Bound every local exposure to the canonical payload itself: mount only the
  official Codex `vendor/x86_64-unknown-linux-musl` directory, only the
  canonical executable file for direct Codex, and only the canonical Claude
  executable file. Parent package directories and unrelated siblings are
  never mounted.
- Validate canonical sources as trees containing only real regular files and
  directories, validate Linux x86-64 ELF compatibility, probe the selected
  native executable's exact `--version` output on the host, and fingerprint
  canonical source/version plus sorted `(relative path, type, mode, size,
  mtime_ns)` records. Symlinks, special files, or a layout needing resources
  outside the bounded payload make local discovery incompatible.
- Mount the official Codex target directory at
  `/opt/libresbx/host-tools/codex:ro`, a direct Codex ELF at
  `/opt/libresbx/host-tools/codex/bin/codex:ro`, or Claude at
  `/opt/libresbx/host-tools/claude/claude:ro`. Register a Microsandbox script
  whose exact body is respectively
  `exec /opt/libresbx/host-tools/codex/bin/codex "$@"` or
  `exec /opt/libresbx/host-tools/claude/claude "$@"`.
- Keep `npm install --global @openai/codex@latest` or
  `npm install --global @anthropic-ai/claude-code@latest` as the built-in
  fallback only when local discovery returns absent, unresolvable, or
  incompatible before sandbox creation.
- After creating a selected local sandbox and before any user workload, execute
  the mounted command with `--version` and require the same zero status and
  byte-for-byte stdout/stderr as the discovered host result. If that probe fails,
  remove the new sandbox and retry exactly once with the existing network
  fallback plan; if removal fails, abort without fallback. Never fallback or
  re-execute after a user workload begins.
- Include the selected mode and payload fingerprint in template/sandbox
  identity. Label every built-in sandbox with the explicit compatibility tuple
  `(agent kind, mode, payload fingerprint)`, including a deterministic
  fingerprint for each network fallback recipe, and require tuple equality
  during automatic or explicit persistent selection.
- Add focused unit/contract coverage, an opt-in real Microsandbox proof for
  exact versions/effective read-only behavior/latency, a repeatable benchmark
  protocol, user documentation, and the required package version bump from
  the final rebased `0.6.0` baseline to `0.7.0`.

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
- No exposure of the Codex package root, platform-package root, `node_modules`,
  an executable's containing directory, or any unrelated sibling merely to
  satisfy an unrecognized resource lookup; such a candidate takes the fallback
  or fails before workload according to the bounded probe lifecycle.
- No vendoring of Codex, Claude, Node, glibc, or host shared-library trees into
  LibreSBX.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Use Microsandbox's native read-only mount plus `--script` primitives. | They already provide the required live immutable exposure and a PATH entry without copying hundreds of megabytes or adding a guest package manager step. Direct probes succeeded for host Codex 0.145.0 and Claude 2.1.216, and writes failed with `Read-only file system`. |
| 2 | Resolve local tools only for the actual built-in fallback, not by the template name or `agent` flag alone. | A project/global template may also be named `codex` or `claude`; keeping discovery on the built-in provenance boundary leaves all user templates unchanged. |
| 3 | Expose only a canonical bounded source and use a fixed-target forwarding script. | The official Codex npm layout is self-contained below `vendor/x86_64-unknown-linux-musl`, so only that canonical directory is mounted. Direct Codex and Claude candidates mount only their canonical executable file. The exact scripts are `exec /opt/libresbx/host-tools/codex/bin/codex "$@"` and `exec /opt/libresbx/host-tools/claude/claude "$@"`; parent directories and unrelated siblings remain invisible. |
| 4 | Select local projection first, then admit one narrowly timed compatibility fallback. | Absence or incompatibility selects current npm preparation before create. A newly created local sandbox must reproduce the exact discovered `--version` output before any workload; probe failure removes it and retries the precomputed network plan once. Failed removal, reused-sandbox failure, and any failure after workload start abort without fallback or replay. |
| 5 | Label compatibility as the explicit tuple `(agent kind, mode, payload fingerprint)`. | Existing selection intentionally reconnects to the most recent workspace sandbox even when other creation settings differ. Tuple equality prevents Codex/Claude, local/fallback, or payload-version/path changes from crossing reuse boundaries, while preserving normal `--new` identity behavior. Network fallback receives a fingerprint of its exact package recipe and image rather than an empty wildcard. |
| 6 | Keep general read-only projections as copies. | Their private-copy contract is documented and tested. A distinct built-in host-tool projection prevents this feature from changing unrelated isolation behavior. |
| 7 | Fingerprint only stable, enumerated metadata fields. | For each bounded local source, hash canonical source and exact version output plus entries sorted by POSIX relative path and type, each containing only type, permission mode, size, and `mtime_ns`. Excluding atime, ctime, inode, device, uid, gid, and traversal order keeps repeated discovery stable while ordinary payload replacements change identity. |
| 8 | Treat 3.0 seconds as the cached-image absolute gate and report a small candidate distribution. | The supplied 9.98s Codex and 10.85s Claude baselines are single cold observations, not distributions. Five clean `--new` cached-image runs per agent use the identical external timing boundary and environment; acceptance requires the first and median candidate runs to be `<=3.0s` and reports min/max/spread. That is approximately 70% below the observations while leaving more than five times the 0.58s no-preparation floor. Repeated network-install baselines are unnecessary because the absolute gate owns acceptance. |

## Simplicity Case

- **Simplest complete design:** Resolve one trusted host payload while building
  an actual built-in template, attach immutable projection metadata to that
  resolved template, translate it to one `:ro` mount and one Microsandbox
  script, and otherwise emit the existing npm `RUN`. No payload is copied,
  downloaded, transformed, or managed by LibreSBX on the fast path.
- **Added machinery:** One small host-agent resolver is required because the
  host `codex` command may be a JavaScript launcher while the guest must receive
  its adjacent, bounded native platform payload. One versioned compatibility
  tuple is required because current persistent selection does not require the
  newly computed plan identity to match the most recent workspace sandbox. One
  pre-workload `--version` probe and at most one fallback create are required
  because host ELF checks cannot prove guest dynamic/runtime compatibility.
- **Deferred until measured:** Support another official host layout only after
  a real supported-host installation cannot be resolved by the direct-ELF or
  current official bounded npm-layout paths. Add content hashing to production
  discovery only if a same-version replacement that preserves every declared
  metadata field is observed. Consider a configurable mode only if automatic
  local-first selection causes a concrete user need that the fallback cannot
  serve.
- **Complexity removed:** No Node runtime in the guest, guest-side resolver,
  cache invalidation protocol, download lock, package mirror, retry state, or
  persistent probe database. Local discovery either chooses a bounded candidate
  or the unchanged npm fallback; a new local candidate gets one compatibility
  probe and one possible pre-workload fallback, and the user command is never
  replayed.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] With compatible host installations, `sbx --new --template codex codex
  --version` and the Claude equivalent print exactly the corresponding host
  command's version output and execute no template preparation/npm command.
- [x] The Codex target directory and Claude executable appear in
  `msb create` as `--mount-dir ...:ro` and `--mount-file ...:ro`,
  respectively. Official Codex npm discovery exposes only the canonical target
  directory, direct Codex/Claude discovery exposes only the canonical
  executable, and unrelated source siblings are absent from both create
  arguments and guest paths.
- [x] Microsandbox receives the exact script body
  `exec /opt/libresbx/host-tools/codex/bin/codex "$@"` or
  `exec /opt/libresbx/host-tools/claude/claude "$@"`; argument-forwarding tests
  preserve empty, spaced, and option-like arguments without shell evaluation.
- [x] A missing, malformed, unsupported-architecture, or unresolvable local
  installation selects the existing network npm preparation before create;
  when known-layout validation or the pre-workload probe reveals an outside
  sibling/resource requirement, it never broadens the mount.
- [x] Every new local sandbox runs the mounted tool's `--version` before any
  workload and requires the exact discovered output. Probe failure successfully
  removes that sandbox and retries the network-fallback plan once; failed
  cleanup, reusable-sandbox failure, or any failure after workload start aborts
  without npm retry or workload replay.
- [x] Custom templates, including project/global templates named `codex` or
  `claude`, do not perform host-tool discovery and retain their existing
  template plan.
- [x] Changing between local and network-fallback modes, or changing the local
  canonical source, reported version, or payload metadata, changes the
  compatibility tuple. Automatic reuse excludes and explicit selection rejects
  Codex-versus-Claude mismatches in both local and fallback modes, as well as
  same-agent mode/fingerprint mismatches.
- [x] Local payload fingerprints hash entries sorted by relative path/type and
  use exactly type, permission mode, size, and `mtime_ns` plus canonical source
  and exact version output. Repeated scans and atime-only changes are stable;
  mode, size, `mtime_ns`, path, type, or version changes are detected.
- [x] The opt-in real proof inspects the effective mount as `ro`, performs the
  write as root, requires `EROFS`/`Read-only file system`, and proves the host
  executable's pre/post stat fields and SHA-256 digest are unchanged. Once
  opted in, absence of either host agent is a failure rather than a skip.
- [x] On the cached-image reference host, five clean `--new` runs per agent use
  the exact supplied command/environment/timing boundary. The first and median
  are each at most 3.0 seconds and the report includes all values, min, max,
  and spread; the supplied 9.98s/10.85s values are identified as single cold
  observations, not repeated baselines.
- [x] User documentation explains local-first behavior and network fallback
  without exposing irrelevant implementation detail, the full non-real test
  suite passes, and `pyproject.toml` reports version `0.7.0`.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 2 — stateful persistent-reuse compatibility | `engineer-standard` / high | Implement local-first discovery, built-in template selection, read-only projection, stable scripts, and compatibility-aware identity/reuse with focused deterministic tests. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 2 — real-runtime timing is environment-sensitive; package version/release surface changes | `engineer-standard` / high | Prove the complete feature on real Microsandbox, document the user behavior, bump to 0.7.0 after the final rebase onto the current 0.6.0 release, and run regression gates. |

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
   Official npm resolution returns only the canonical
   `vendor/x86_64-unknown-linux-musl` directory; direct resolution returns only
   the canonical executable file.
2. Extend built-in template resolution with explicit local versus
   network-fallback metadata; custom template resolution never calls the host
   resolver, and fallback retains the current verbose npm preparation.
3. Translate local metadata into the stable `/opt/libresbx/host-tools/...`
   `:ro` mounts and exact fixed-target, `"$@"`-forwarding `--script` launchers
   without changing ordinary read-only projection semantics.
4. Encode the compatibility label as a versioned representation of exactly
   `(agent kind, mode, payload fingerprint)`. For local mode, fingerprint the
   canonical source/version and sorted relative
   path/type/mode/size/`mtime_ns` records; for fallback, fingerprint the exact
   package recipe and effective image.
5. Add the pre-workload compatibility transition: probe every newly created
   local sandbox with the mounted command's `--version`, compare exact
   discovered output, and on failure remove it before retrying one
   network-fallback plan. Never retry after workload start, and never admit a
   local sandbox to normal reuse until this lifecycle succeeds.
6. Add focused unit, CLI-contract, and dry-run tests for bounded discovery,
   sibling invisibility, fingerprint stability, local/fallback plans,
   compatibility tuples and mismatch selection, exact create/script arguments,
   probe ordering/cleanup/single retry, no post-workload replay, and
   custom-template non-regression.

**Acceptance Criteria:**
- [x] A compatible fixture Codex npm installation resolves the target directory
  containing `bin/codex` and support resources; direct Codex and Claude ELF
  fixtures resolve as files, with exact captured version output and payload
  fingerprints.
- [x] The official-layout create plan contains only the canonical target
  directory source; direct plans contain only the canonical executable source.
  Fixture sentinels next to the target/package/executable are absent from mount
  arguments and inaccessible at the corresponding guest tool path.
- [x] Missing/incompatible/unresolvable fixtures return the fallback decision
  without mutating anything; version-probe or filesystem errors are contained
  to discovery and represented as fallback before planning. A symlink, special
  file, missing bounded resource, or known outside-sibling requirement never
  causes a broader source mount.
- [x] Local built-ins have no template `RUN`, emit the expected `:ro` mount and
  exact named script body, and use that script for default and explicit
  commands. Script tests prove literal `"$@"` forwarding.
- [x] Fingerprint tests randomize traversal order and atime while preserving the
  same result, then independently change relative path, entry type, permission
  mode, size, `mtime_ns`, canonical source, and version and require a changed
  result. No atime/ctime/inode/device/uid/gid field enters the serialized
  fingerprint record.
- [x] Local and fallback plans both emit a compatibility label whose decoded
  tuple is exactly `(agent kind, mode, payload fingerprint)`. Automatic
  selection excludes and explicit selection rejects Codex↔Claude candidates
  in local and fallback modes; same-agent mode/fingerprint mismatches behave
  likewise, while exact tuples reuse normally.
- [x] A new local session calls create, then the exact mounted `--version`
  probe, then workload. A mismatched/nonzero probe calls guarded removal and
  one fallback create before workload; removal failure aborts. Reusable-local
  selection is label-compatible and represents a sandbox previously admitted
  by this probe lifecycle.
- [x] Fallback built-ins retain the exact current verbose npm `RUN`; session
  mocks prove no fallback or second workload occurs after user workload begins,
  regardless of exit or exception.
- [x] Existing workspace, authentication, template-copy, and user `--ro-bind`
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
end to end, then ship the behavior as LibreSBX 0.7.0.

**Deliverables:**
1. Add an explicit opt-in real Microsandbox test that resolves the installed
   host Codex and Claude, records their exact `--version` output, launches a
   fresh built-in sandbox for each, compares exact guest output, verifies a
   mounted-executable write fails as root with an EROFS diagnostic, inspects the
   effective mount options, compares pre/post host metadata and SHA-256, and
   removes every test sandbox in cleanup. Without opt-in it may skip; with
   `LIBRESBX_REAL_HOST_AGENTS=1`, either host agent being unavailable fails.
2. Cover the missing-local fallback at the CLI/session contract boundary
   without requiring a registry download in the default suite.
3. Update `README.md` and `sbx.1` with concise local-first/fallback behavior,
   update documentation assertions, and bump `[project].version` to `0.7.0`.
4. Record the benchmark protocol and evidence: working directory
   `/home/z/projects/helloworld`, empty
   `XDG_CONFIG_HOME=/tmp/libresbx-perf-empty-config`, cached built-in images,
   and the external `/usr/bin/time` boundary around the complete `sbx`
   command. Treat supplied baselines as one observation each; run five clean
   candidate `--new` launches per agent, clean up outside the timing boundary,
   and report first, median, min, max, and spread.
5. Run the full non-real suite plus the reference-host real proof and retain
   exact command, environment, version, mount, cleanup, and elapsed evidence.

**Acceptance Criteria:**
- [x] The real proof compares exact nonempty host and guest version output for
  Codex and Claude. `msb inspect` reports the effective tool mount `ro`; a root
  append fails with `EROFS` or `Read-only file system`; the mounted executable's
  host stat tuple and SHA-256 are identical before and after.
- [x] With real-test opt-in absent, runtime prerequisites may skip consistently
  with existing real tests. With `LIBRESBX_REAL_HOST_AGENTS=1`, missing Codex
  or Claude is an assertion failure, not a skip.
- [x] The benchmark records these exact timing commands from
  `/home/z/projects/helloworld`:
  `/usr/bin/time -f 'elapsed=%e' env XDG_CONFIG_HOME=/tmp/libresbx-perf-empty-config sbx --new --template codex codex --version`
  and the identical Claude form. Cleanup and summary calculation occur outside
  that boundary.
- [x] The report labels 9.98s (Codex host/guest 0.145.0) and 10.85s (Claude
  host 2.1.216/guest 2.1.195) as supplied single cold observations. For five
  cached-image candidate runs per agent, first and median are `<=3.0s`, all
  values plus min/max/spread are reported, and no repeated network baseline is
  required.
- [x] The missing-local contract executes the existing correct npm package
  preparation. A new-local probe mismatch removes the sandbox then selects
  that fallback exactly once, while cleanup failure or any post-workload
  failure observes no fallback/replay.
- [x] Documentation states that compatible host tools are mounted read-only,
  that missing/incompatible local tools fall back to network installation, and
  that custom templates are unaffected.
- [x] Package metadata is exactly `0.7.0`; the complete non-real suite passes,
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

- [x] From `/home/z/projects/helloworld` with
  `XDG_CONFIG_HOME=/tmp/libresbx-perf-empty-config`, capture host and guest
  output using the exact `/usr/bin/time -f 'elapsed=%e' env ... sbx --new
  --template codex codex --version` boundary and its Claude equivalent. Run
  five clean cached-image candidates per agent; exact versions match, first
  and median are `<=3.0s`, and evidence reports every value/min/max/spread.
- [x] Record supplied baselines verbatim as single cold observations:
  Codex `9.98s` with host/guest `0.145.0`; Claude `10.85s` with host `2.1.216`
  and registry guest `2.1.195`. Do not present them as repeated samples or
  require new network-baseline runs; the absolute candidate gate owns
  acceptance.
- [x] Inspect each created sandbox's effective mount, require `ro`, snapshot
  host type/mode/size/`mtime_ns` and SHA-256, and as guest root attempt to
  append to the mounted executable. Require nonzero status plus
  `EROFS`/`Read-only file system`, require unchanged host metadata/digest, then
  remove the exact sandbox and verify absence.
- [x] Place sentinel siblings beside an official Codex target, direct Codex
  ELF, and Claude ELF. Assert the official plan mounts only the canonical
  target directory, direct plans mount only the executable, scripts have the
  exact fixed exec target and literal `"$@"`, and sentinels are not visible
  through the guest tool projection.
- [x] With host-agent lookup injected as unavailable, verify the dry-run and
  session contract select the appropriate existing verbose npm preparation;
  with lookup selected, verify create→exact-version-probe→workload ordering.
  Probe mismatch removes the new sandbox then retries fallback once; failed
  removal, reusable-sandbox mismatch, and post-workload failures run neither a
  fallback nor a second workload.
- [x] Run custom templates named `codex` and `claude` through resolution tests
  and confirm their digest, copies, runs, environment, and entrypoint are
  unaffected by host discovery.
- [x] Change fixture path, version, payload stat metadata, and local/fallback
  mode independently; each mismatch must prevent silent persistent reuse.
  Exercise automatic exclusion and explicit rejection for Codex↔Claude in both
  local and fallback modes.
- [x] Repeat fingerprinting after randomized traversal and atime-only changes
  and require stability. Independently change relative path/type/mode/size/
  `mtime_ns`; require fingerprint changes and assert no atime-derived field is
  serialized.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Official Codex launcher/package layouts can change. | Medium | Support only the current canonical target directory and direct ELF form. Never mount a parent/sibling to accommodate an unrecognized layout; use the existing fallback and add another bounded resolver only after a real layout is observed. |
| Claude or direct Codex may be dynamically/runtime incompatible despite host validation. | Medium | Probe exact mounted `--version` before the first workload. A new-sandbox probe failure is the sole post-create fallback point: guarded removal must succeed, then one fallback plan may run. Reused or post-workload failures abort; do not mount host library/resource trees. |
| Live read-only mounts reflect in-place host changes while a sandbox exists. | Medium | Fingerprint trusted version and deterministic payload metadata for selection and reject compatibility-label mismatches on later launches. The host is trusted; do not add content-addressed storage or anti-tamper machinery. |
| Metadata enumeration can become unstable or accidentally include access time. | Medium | Serialize only sorted relative path/type/mode/size/`mtime_ns` records and test traversal-order and atime invariance. The opt-in RO proof separately hashes bytes before/after; production discovery does not add a 350MB content-hash cost. |
| Timing varies with image pulls, host load, and Git synchronization. | Medium | Gate only on the same reference host with both images cached and the identical full-command timing boundary. Report five candidates with first/median/min/max/spread and use a 3.0s absolute ceiling—approximately 70% below the single observations and over five times the 0.58s no-preparation floor. |
| Automatic fallback could conceal why the fast path was not used. | Low | Show local versus network-fallback mode and the normalized local version in verbose/dry-run diagnostics without exposing host package internals in ordinary output. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### 2026-07-24 — Plan review: FIX-FIRST

The review found six blocking plan gaps:

1. Codex source boundaries and launcher bodies were underspecified, allowing a
   future implementation to expose package parents or executable siblings.
2. The persistent compatibility label did not explicitly include agent kind,
   so Codex/Claude cross-reuse was not fully excluded in local and fallback
   modes.
3. Host-side ELF/version validation did not prove that a selected payload could
   execute in the guest, while the fallback boundary after selection was too
   broad.
4. The real read-only proof checked only a failed write, not effective mount
   options, root EROFS diagnostics, or unchanged host metadata/content.
5. Payload fingerprint fields and ordering were not exact enough to prove
   atime/traversal stability.
6. The latency claim treated single baseline observations too strongly and did
   not prescribe repeated candidate measurements with the identical command,
   environment, and timing boundary.

This DRAFT revision addresses those gaps and requires a new independent plan
review before approval.

### 2026-07-24 — Plan re-review: SHIP

- **Target commit:** `f95de4b6ba6899436d356f885aba8b13cf0b5148`
- **Reviewed SHA-256:** `116c10144968bcb17f0c17ff6e851bf7c1a14096db82a60da232991089d5f653`
- **Verdict:** **SHIP**
- **Evidence:** Independent plan and performance reviews verified bounded
  directory/file projections and exact launchers, agent-aware compatibility,
  the create→probe→single-fallback boundary, deterministic metadata
  fingerprints, effective read-only/EROFS proof, and a reproducible five-run
  cached-image benchmark. Both execution groups have concrete criteria,
  dependencies, and validation commands. No cache, downloader, daemon,
  package builder, or persistent retry state was introduced.

### 2026-07-24 — Group 1 execution review: SHIP

- **Target commit:** `1b80d1220242833dd7dfa8be6e4eebecc5392896`
- **Integrated baseline:** `80eda5fc5af89d36b528fd0a6c59096eca23da6d`
- **Verdict:** **SHIP** after two fix loops
- **Evidence:** Independent execution and quality reviews verified exact
  bounded host/guest version parity, canonical bounded mounts, fixed argument-
  forwarding scripts, stable source/version/metadata fingerprints, versioned
  agent/mode/payload compatibility, exact-name selection, stopped-state
  restoration, and the single pre-workload fallback boundary. No workload
  replay, cache, downloader, daemon, or persistent retry state was added.
- **Fix-loop disposition:** The first loop corrected incomplete version
  comparison, fingerprints, fallback identity, mount destinations, forbidden
  payload entries, and missing boundary tests. The second added truly streaming
  probe limits, restored exact selector precedence and stopped reuse state, and
  stopped converting programming defects into network fallback.
- **Integrated validation:** Required Group 1 suite: 343 passed.
  Exact-candidate full suite: 747 passed, 8 optional skips.

### 2026-07-24 — Group 2 execution review: SHIP

- **Target commit:** `95f0c3000a3e71c43f632a16977479109733b1e4`
- **Integrated baseline:** `51b161cac0d07f4d8f3189c0534cdb868c4cbf6d`
- **Verdict:** **SHIP** after two fix loops
- **Evidence:** Independent execution and performance reviews verified the
  genuine installed `sbx` console boundary, exact host/guest versions, five
  fresh cached-image launches per agent, effective read-only mounts, guest-root
  EROFS, unchanged host payloads, and exact runtime/state/ref cleanup.
  Documentation and package/man-page metadata consistently report `0.3.0`.
- **Final retained benchmark:** Codex `0.145.0`:
  `[1.05, 0.99, 1.06, 0.97, 1.34]` seconds, first/median `1.05`;
  Claude Code `2.1.216`:
  `[1.50, 1.50, 1.47, 1.50, 1.51]` seconds, first/median `1.50`.
  Both pass the 3.0-second gate versus the single prior observations of
  9.98 seconds and 10.85 seconds.
- **Fix-loop disposition:** The first loop replaced an internal Python-module
  benchmark with the exact external GNU-time/user-command boundary. The second
  isolated LibreSBX state, used lifecycle cleanup, compare-deleted only the
  proven-new ref namespace, and asserted complete pre/post inventory equality.
- **Validation:** Real proof: 2 passed in 44.31 seconds; complete suite:
  749 passed, 10 optional skips; `0.3.0` sdist and wheel build passed on the
  exact candidate. Integrated complete suite: 749 passed, 10 optional skips.

### 2026-07-24 — Post-rebase aggregate validation

- **Target commit:** `a5a091fae8df1af2c512f283b9f610e9649e2e0e`
- **Current-main baseline:** `951df2a6057fad1643293c66b097486050dd43b4`
- **Evidence:** Rebased onto the current `0.4.1` main line and applied the
  repository's pre-release semantic-versioning policy, producing `0.5.0`.
  The complete suite passed with 776 tests and 10 optional skips. The genuine
  installed-console real proof passed both agents in 44.20 seconds, preserved
  the exact pre-test runtime/state/ref inventory, and left no candidate
  sandbox behind.
- **Final retained benchmark:** Codex `0.145.0`:
  `[1.11, 1.02, 0.99, 1.00, 0.96]` seconds, median `1.00`;
  Claude Code `2.1.216`:
  `[1.56, 1.50, 1.50, 1.44, 1.54]` seconds, median `1.50`.
  The `0.5.0` wheel and source distribution built successfully, and the wheel
  metadata reports `Version: 0.5.0`.

### 2026-07-24 — Final-main rebase validation

- **Target commit before evidence update:** `45ab2656a5047eedfac0bc799a984c13f96fe991`
- **Current-main baseline:** `5720610cf27e4d4144d75178ee3055bfa2160d69`
- **Evidence:** Rebased onto the subsequently advanced `0.6.0` main line,
  retained the current-main directory-first behavior, and applied the
  pre-release semantic-versioning policy as `0.7.0`. The genuine installed-
  console proof still passed both agents in 44.66 seconds, including ten fresh
  launches, exact version parity, effective read-only/EROFS checks, unchanged
  host payloads, and exact runtime/state/ref cleanup. The `0.7.0` wheel and
  source distribution built successfully.
- **Regression disposition:** 779 tests passed with 10 optional skips and the
  two current-main failures deselected. Both failures reproduce unchanged on
  baseline `5720610`: its directory-first help update left one characterization
  assertion expecting the removed `sbx run codex ...` example, and one real
  tooling-template test deliberately removes the source tree from the
  subprocess import path. Neither failure is in the host-agent projection diff.

### 2026-07-24 — Final execution fix review: SHIP

- **Target commit:** `e087fcd4d279ac81174baf93b322d5696ebe71c5`
- **Verdict:** **SHIP** after one final fix loop.
- **Evidence:** The normal implicit and explicit Codex/Claude workloads now
  retain their named `argv[0]` and therefore execute through the registered
  fixed-target PATH scripts; the pre-workload readiness probe still invokes
  the absolute mounted payload. Focused tests prove literal forwarding of
  empty, spaced, and option-like arguments and bounded guest-path sibling
  absence for the official Codex directory, direct Codex ELF, and Claude ELF
  layouts. Independent re-review found no remaining gap.
- **Validation:** Affected suites passed 246 tests with 2 optional real skips;
  post-commit focus passed 10 tests. The candidate-owned aggregate passed 784
  tests with 10 optional skips and the two byte-identical current-main failures
  deselected.

### 2026-07-24 — Exact final-candidate runtime and build proof

- **Target commit before evidence update:** `86c5c94a38421782feafdf801f3d94878a7aafb6`
- **Real proof:** 2 passed in 44.15 seconds on the genuine installed `sbx`
  console path. Codex `0.145.0` completed
  `[0.99, 1.02, 0.97, 0.99, 0.97]` seconds (first/median `0.99`);
  Claude Code `2.1.216` completed
  `[1.48, 1.50, 1.52, 1.54, 1.54]` seconds (first `1.48`, median `1.52`).
  This exact tree therefore proves the registered scripts on the normal
  workload path as well as exact version parity, read-only/EROFS behavior,
  unchanged host payloads, and complete runtime/state/ref cleanup.
- **Build proof:** The exact final source produced
  `libresbx-0.7.0.tar.gz` and `libresbx-0.7.0-py3-none-any.whl`; wheel metadata
  reports `Version: 0.7.0`.
- **Isolated residual evidence:** The approved full-suite criterion is
  unchanged. The only two non-real failures are current-main failures whose
  test blobs are byte-identical at baseline and candidate and which reproduce
  directly on baseline `5720610`; 784 other tests pass with 10 optional skips.

### 2026-07-24 — Final aggregate review: SHIP

- **Target commit before lifecycle closure:**
  `23e66ad0e90130046d2c7cf968d22411cd8c2b5f`
- **Baseline:** `5720610cf27e4d4144d75178ee3055bfa2160d69`
- **Verdict:** **SHIP**
- **Evidence:** Independent execution re-review found no critical, high, or
  medium gaps. It verified the exact post-fix real proof, registered-script
  workload path, fallback and cleanup boundaries, bounded read-only
  projections, benchmark gates, exact `0.7.0` build metadata, simplicity and
  threat-model compliance, and isolated the two residual failures as
  byte-identical current-main failures rather than candidate regressions.

---

## Files to Create/Modify

```
CREATE .genie/wishes/host-agent-projection/WISH.md
CREATE src/libresbx/host_agents.py
CREATE tests/unit/test_host_agents.py
CREATE tests/test_real_microsandbox_host_agents.py
MODIFY src/libresbx/environment_templates.py
MODIFY src/libresbx/cli.py
MODIFY src/libresbx/microsandbox_backend.py
MODIFY tests/test_architecture.py
MODIFY tests/test_cli.py
MODIFY tests/test_docs.py
MODIFY tests/unit/test_environment_templates.py
MODIFY tests/unit/test_microsandbox_backend.py
MODIFY README.md
MODIFY sbx.1
MODIFY pyproject.toml
```
