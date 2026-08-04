# Wish: Docker-Capable Microsandboxes

| Field | Value |
|-------|-------|
| **Status** | COMPLETE |
| **Slug** | `docker-capable-microsandboxes` |
| **Date** | 2026-08-04 |
| **Author** | Liraz Siri |
| **Appetite** | large |
| **Branch** | `wish/docker-capable-microsandboxes` |
| **Repos touched** | `libresbx` |
| **Design** | _No brainstorm, direct wish_ |

## Summary

Local agents need to build and run containers inside their KVM guest without
receiving host Docker authority, but the current 4 GiB writable root is a fixed
Microsandbox upper disk and Docker cannot place a native OverlayFS upper on the
guest's root OverlayFS. LibreSBX will provide configurable root capacity,
recognize Docker SBX's OCI capability label, attach a per-sandbox sparse ext4
disk at `/var/lib/docker`, and start Docker implicitly only when the template
has not made an explicit PID 1 choice.

## Problem Evidence and Direct-Wish Rationale

- The real Cloudflare gateway image build exhausted the guest's 3.9 GiB
  formatted root after nested `overlay2` failed and copy-amplifying `vfs` plus
  copy-on-write `fuse-overlayfs` alternatives were exercised. The investigation
  is retained in commit `c3a48c8` at
  `.genie/wishes/cloudflare-sandbox-backend/HOST_DOCKER_STORAGE_REPORT.md`.
- Host inspection traced that capacity to Microsandbox 0.6.7's default 4 GiB
  sparse ext4 OCI upper disk. The upstream runtime already supports a managed
  root size, sparse ext4 disk volumes, OCI label inspection, and PID 1 handoff.
  The 4096 MiB default is defined by
  [`DEFAULT_OCI_UPPER_SIZE_MIB`](https://github.com/superradcompany/microsandbox/blob/v0.6.7/sdk/rust/lib/sandbox/config.rs#L25),
  and the same release exposes
  [`SandboxBuilder::root_disk`](https://github.com/superradcompany/microsandbox/blob/v0.6.7/sdk/rust/lib/sandbox/builder.rs#L145-L180).
- `20G` root and `50G` Docker capacity are accepted product defaults chosen for
  parity with Docker SBX and explicitly accepted for general workspace
  headroom, not claims about the failed build's exact minimum or a requirement
  caused by Docker. Both remain configurable because peak project usage is
  workload-dependent.
- Generic `INIT auto|PATH` is in this wish because the requested Docker
  contract says explicit template init must override label-inferred Docker
  startup while preserving Docker storage so the agent can start the daemon on
  demand.
- This direct wish follows a completed user-led design discussion covering the
  failure attribution, Docker SBX comparison, storage penalty, configuration,
  image label, Microsandbox init detection, explicit-init precedence, and
  agent-controlled startup. A separate brainstorm would restate settled
  decisions rather than resolve remaining product ambiguity.

## Scope

### IN

- Make the managed OCI root disk configurable with a `20G` local default.
- Resolve `docker auto`, `docker on`, and `docker off`, with `auto` driven by
  the exact OCI label `com.docker.sandboxes.start-docker=true` and a `50G`
  default Docker disk size.
- Pull and inspect OCI images through Microsandbox before finalizing a normal
  creation plan; do not implement registry authentication or manifest fetching
  in LibreSBX.
- Attach one lifecycle-owned sparse ext4 named volume at `/var/lib/docker` for
  each Docker-capable sandbox so Docker can use its native OverlayFS backend
  without a nested OverlayFS upper directory. Docker 29 reports the default
  containerd snapshotter as `overlayfs`; older engines report the equivalent
  classic storage driver as `overlay2`.
- Mount an ephemeral tmpfs at `/run` for Docker-capable sandboxes so daemon
  PID files, sockets, and boot-scoped runtime state do not persist in the OCI
  writable root across stop and start.
- Add template `INIT auto` and `INIT /absolute/guest/path` support using
  Microsandbox's PID 1 handoff.
- Treat an explicit template `INIT` as stronger than the Docker label's
  implicit startup request. Keep Docker storage and capability available while
  allowing the agent or selected init system to start Docker on demand.
- Use `/usr/bin/dockerd` as the implicit init for a labeled or forced Docker
  sandbox that has no explicit `INIT`, and verify the daemon before launching
  the requested workload.
- Use Docker-enabled built-in agent images so the default Codex and Claude
  sandboxes advertise and receive Docker capability.
- Include Docker resolution, root size, Docker disk size, init choice, and
  resolved image identity in sandbox reuse decisions and user-visible dry-run
  or inspection output.
- Remove the Docker named volume when its owning managed sandbox is removed,
  including bounded cleanup after a failed creation.
- Require Microsandbox 0.6.8 before any image pull, volume creation, or sandbox
  mutation on the local backend.
- Add focused unit, CLI, lifecycle, documentation, and opt-in real-host tests.

### OUT

- Mounting the host Docker socket, sharing the host Docker daemon, or granting
  access to host-equivalent Docker authority.
- A LibreSBX daemon, process supervisor, Docker installer, image builder,
  registry client, storage driver, or filesystem implementation.
- Shared writable Docker image stores or layer caches between sandboxes.
- Automatic `docker system prune`, automatic filesystem trim, live disk
  shrinking, or silent recreation of existing sandboxes.
- Docker port publication beyond LibreSBX's existing explicit network and port
  controls.
- Generic init arguments or init-specific environment directives before an
  image demonstrates that `INIT auto` or an explicit path is insufficient.
- Cloudflare provider implementation. This wish removes the local guest
  storage blocker so that the existing Cloudflare wish can resume its own
  image-build validation.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Default local root capacity is `20G`; default Docker capacity is `50G`. | These match Docker SBX's documented defaults and replace the proven-insufficient 4 GiB root without allocating 70 GiB of physical host blocks up front. |
| 2 | Docker mode is `auto`, `on`, or `off`; `--docker` maps to `on` and `--no-docker` maps to `off`. | Capability is distinct from daemon readiness. `required` would incorrectly reject the intended agent-controlled stopped state. |
| 3 | `auto` recognizes only the exact `com.docker.sandboxes.start-docker=true` OCI label. | The label is Docker SBX's image-directed capability contract and avoids image-name heuristics. |
| 4 | LibreSBX uses `msb image pull` and `msb image inspect` for normal resolution. | Microsandbox already owns OCI acquisition, cache, credentials, and metadata; duplicating that boundary would violate the thin-adapter design. |
| 5 | Docker storage is a lifecycle-owned sparse ext4 named volume mounted at `/var/lib/docker`. | Native block-backed ext4 gives Docker a valid OverlayFS backing filesystem and isolates bursty layer usage from `/`. Accept Docker's `overlayfs` containerd snapshotter and the classic `overlay2` driver. |
| 6 | Explicit template `INIT` overrides the Docker label's implicit `/usr/bin/dockerd` init. | Explicit host configuration must beat inferred image behavior while the label still requests storage and Docker capability. |
| 7 | A labeled sandbox with explicit `INIT` may be Docker-capable but stopped. | The agent can start Docker only when a task needs it, avoiding unnecessary daemon overhead and preserving the template's PID 1 contract. |
| 8 | A labeled sandbox without explicit `INIT` runs `/usr/bin/dockerd` through Microsandbox's init handoff. | This uses the runtime's first-class PID 1 and shutdown handling without adding a LibreSBX supervisor. |
| 9 | `INIT` accepts only `auto` or one absolute path in the first version. | Both map directly to existing Microsandbox primitives and cover image-selected and reproducibly pinned init systems without speculative syntax. |
| 10 | Storage and init choices participate in persistent identity. | Reusing a sandbox created with different capacity, mounts, or PID 1 behavior would violate the requested configuration. |
| 11 | Docker volume ownership uses no persistent LibreSBX ledger. | The invocation that creates an absent deterministic name may roll it back until handoff; afterward, only a validated managed sandbox and exact mount authorize removal. Crash-orphaned volumes are reported and never guessed safe for later automatic deletion. |
| 12 | Local creation requires Microsandbox 0.6.8 before mutation. | The managed root-disk primitive is absent through 0.6.6, and 0.6.7 discards OCI config labels from persisted image inspection. Version 0.6.8 is the first usable floor once label preservation is included. |
| 13 | Uncached `--dry-run` does not pull an image. | Dry-run remains non-mutating; it reports label-driven Docker resolution as pending when local image metadata is unavailable. |
| 14 | Docker capability mounts `/run` as tmpfs. | Microsandbox otherwise persists `/run` in the OCI upper. Docker then leaves PID 1 in `/run/docker.pid`, and the relaunched daemon correctly refuses to start. Ephemeral runtime state restores the normal Linux boot contract while `/var/lib/docker` remains persistent. |

## Simplicity Case

- **Simplest complete design:** project existing Microsandbox primitives: one
  root-disk size, one OCI label check, one named disk mount, and one optional
  init handoff. Let Docker and Microsandbox own container execution, PID 1,
  signals, and block storage.
- **Added machinery:** image metadata resolution is required because `auto`
  must distinguish Docker-capable custom images without name coupling; managed
  volume ownership is required because named volumes outlive sandbox removal;
  readiness states are required to distinguish implicit startup failure from a
  valid explicit-init sandbox where Docker is available but stopped. No
  durable volume ledger is added: the current operation either proves
  ownership from the managed sandbox mount or leaves an orphan for explicit
  diagnosis.
- **Deferred until measured:** automatic host block reclamation requires a
  demonstrated discard gap after prune and `fstrim`; shared read-only Docker
  cache requires measured duplicate storage significant enough to justify a
  new isolation design; init argv or env syntax requires a real image that
  cannot use `auto` or an absolute path alone.
- **Complexity removed:** no host socket, VFS or fuse-overlayfs fallback,
  registry protocol, custom supervisor, Docker installation flow, storage
  profile matrix, background pruning, or cross-sandbox writable cache.
- **Rejected smaller alternatives:** increasing only `/` leaves Docker layers
  competing with the workspace and does not solve nested OverlayFS; attaching
  a Docker disk to every sandbox imposes the cost on images that did not ask
  for it; mounting the host socket crosses the stated authority boundary; and
  replacing native Microsandbox image, init, or volume facilities with
  LibreSBX implementations adds ownership without improving the user contract.

## Dependencies

**depends-on:** none
**blocks:** none

## Success Criteria

- [x] Local sandboxes default to a 20 GiB managed root disk, and explicit
  `root-size` configuration projects an exact validated Microsandbox size.
- [x] Microsandbox versions below 0.6.8 fail before image pull, named-volume
  creation, or sandbox mutation.
- [x] `docker auto` enables Docker only for an image whose exact OCI label is
  `com.docker.sandboxes.start-docker=true`; `docker on` forces capability and
  `docker off` suppresses label-driven capability.
- [x] Normal creation delegates pull and inspection to Microsandbox, while an
  uncached dry-run performs no pull and identifies unresolved automatic Docker
  capability clearly.
- [x] A Docker-capable sandbox receives a unique 50 GiB sparse ext4 named disk
  at `/var/lib/docker`, and `docker-size` changes that creation-time capacity.
- [x] A Docker-capable sandbox mounts `/run` as tmpfs while keeping
  `/var/lib/docker` on its persistent ext4 disk; a non-Docker sandbox receives
  neither Docker-specific mount.
- [x] A newly created default Docker disk has a 50 GiB logical capacity while
  consuming substantially fewer host blocks before writes; the real-host
  proof records allocated bytes after writes and after optional prune or trim
  without promising reclamation.
- [x] Docker reports the native `overlayfs` containerd snapshotter or classic
  `overlay2` driver with `/var/lib/docker` on the dedicated ext4 filesystem
  rather than the guest root OverlayFS.
- [x] `INIT auto` and `INIT /absolute/path` map exactly to Microsandbox, reject
  invalid or duplicate values, affect template identity, and persist across
  stop and start.
- [x] Without explicit `INIT`, a labeled or forced Docker sandbox starts
  `/usr/bin/dockerd` through Microsandbox init handoff and is healthy before
  the requested workload runs.
- [x] With explicit `INIT`, that init remains PID 1, Docker storage remains
  attached, and a stopped Docker daemon is reported as available rather than
  treated as creation failure; the agent can subsequently start it.
- [x] Built-in Codex and Claude selections use Docker-enabled images by
  default; `--no-docker` uses their non-Docker behavior without a Docker
  volume or daemon.
- [x] Stop and restart preserve Docker images and the selected init; managed
  removal and failed-creation cleanup remove the exact owned Docker volume
  without touching unrelated volumes.
- [x] A crash-orphaned Docker volume without a currently validated owning
  sandbox is reported but never automatically reused or removed.
- [x] Sandbox identity prevents silent reuse across root-size, Docker mode,
  Docker-size, init, image-manifest, or Docker-label changes.
- [x] Documentation explains capacity, sparse physical allocation, explicit
  init precedence, agent-controlled Docker startup, cleanup, and the absence
  of host Docker authority.
- [x] Focused tests and the repository aggregate test gate pass, and an opt-in
  real-host test builds and runs a container before and after sandbox restart.

## Execution Strategy

### Wave 1 (sequential feasibility gate)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| A | engineer | 3: stateful runtime proof plus prior storage failure | engineer-standard / high | Prove the exact Microsandbox label, disk, init, native OverlayFS, restart, and cleanup primitives on a disposable sandbox. |

### Wave 2 (sequential, after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| B | engineer | 2: public template syntax plus persistent init identity | engineer-standard / high | Add generic `INIT auto|PATH` as one complete, independently usable Microsandbox template capability. |

### Wave 3 (sequential, after Wave 2)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| C | engineer | 6: public configuration plus stateful image, storage, and lifecycle orchestration | engineer-complex / high | Deliver Docker configuration, label resolution, storage, startup precedence, readiness, reuse, restart, and cleanup atomically. |

### Wave 4 (sequential, after Wave 3)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| D | engineer | 2: cross-surface documentation and opt-in real integration | engineer-standard / high | Finish built-in defaults, observability, documentation, aggregate regression, and real-host proof. |

## Execution Groups

### Group A: Microsandbox Docker feasibility proof

**Goal:** Prove the off-the-shelf runtime primitives and exact image contract
before production behavior depends on them.

**Deliverables:**
1. An opt-in real-host test that inspects the exact official image pairs
   `docker/sandbox-templates:codex-docker` and
   `docker/sandbox-templates:codex`, plus
   `docker/sandbox-templates:claude-code-docker` and
   `docker/sandbox-templates:claude-code`, through `msb image inspect` without
   implementing registry access. It records all four resolved manifests and
   fails if any reference differs from the planned built-in contract. These
   are the documented [Docker agent template variants](https://docs.docker.com/ai/sandboxes/customize/templates/).
2. A disposable named disk mounted at `/var/lib/docker`, with guest evidence
   for ext4 capacity and Docker's native `overlayfs` or `overlay2` backing,
   plus an ephemeral tmpfs at `/run` for boot-scoped daemon state.
3. A real boot with `/usr/bin/dockerd` as Microsandbox init, followed by
   `docker info`, a small image build and run, stop/start persistence, and
   managed cleanup evidence.
4. A real explicit-init case showing that Docker storage remains usable while
   Docker may initially be stopped and started later by the guest.
5. Recorded host apparent and allocated bytes before and after Docker writes;
   discard results are evidence only and do not gate the feature unless the
   sparse file consumes its full logical size at creation.

**Acceptance Criteria:**
- [x] The Docker-enabled Codex and Claude images both expose the exact `true`
  label and an executable `/usr/bin/dockerd`; both corresponding non-Docker
  variants omit the label, and all four resolved manifest identities are
  recorded.
- [x] Docker starts as the handoff init without a LibreSBX supervisor and
  remains controllable through the Microsandbox agent channel.
- [x] Docker uses its native `overlayfs` or `overlay2` backend on the dedicated
  ext4 volume and completes a representative build and container run.
- [x] `/run` is tmpfs, `/var/run` resolves into it, and Docker leaves no stale
  PID or socket state in the persistent OCI upper across stop and start.
- [x] Stop/start preserves Docker data, and removing the disposable sandbox
  plus named volume leaves no managed test resources.
- [x] A newly created 50 GiB Docker disk is sparse rather than fully allocated;
  host allocated bytes increase after representative writes and are recorded
  after optional prune or trim as evidence, not as a reclamation guarantee.
- [x] With the real-host opt-in sentinel set, a missing executable, wrong
  Microsandbox version, missing image reference, unavailable KVM, or other
  prerequisite fails the test instead of skipping it; the completed run has
  zero skipped cases.
- [x] If any required primitive fails, execution stops for plan correction
  rather than adding VFS, fuse-overlayfs, a host socket, or a custom
  supervisor as an unreviewed fallback.

**Validation:**
```bash
test "$("$LIBRESBX_REAL_MSB" --version)" = "msb 0.6.8"
test -n "$LIBRESBX_REAL_MSB_HOME"
LIBRESBX_RUN_REAL_MICROSANDBOX_DOCKER=1 \
  LIBRESBX_REAL_CODEX_DOCKER_IMAGE=docker/sandbox-templates:codex-docker \
  LIBRESBX_REAL_CODEX_IMAGE=docker/sandbox-templates:codex \
  LIBRESBX_REAL_CLAUDE_DOCKER_IMAGE=docker/sandbox-templates:claude-code-docker \
  LIBRESBX_REAL_CLAUDE_IMAGE=docker/sandbox-templates:claude-code \
  PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/test_real_microsandbox_docker.py -q -rs --capture=tee-sys
```

This opt-in gate is proportional because the group exists to prove real KVM,
block-device, PID 1, Docker storage-driver, and lifecycle behavior that mocks
cannot establish. The `LIBRESBX_REAL_*` values point to the exact runtime, an
isolated disposable Microsandbox home, and the exact Codex and Claude Docker
and non-Docker image references. The test records all four resolved manifests,
uses a unique
`libresbx-test-*` resource prefix, records the
matching sandbox and volume inventories before it runs, cleans up in `finally`,
and fails if any matching resource remains. Unrelated concurrent resources do
not participate in that assertion.

**depends-on:** none

---

### Group B: Generic Microsandbox init templates

**Goal:** Let a trusted template select Microsandbox's native init handoff as a
complete capability independent of Docker.

**Deliverables:**
1. Template parsing and immutable planning for `INIT auto` and one absolute
   guest path, including source diagnostics and semantic digest framing.
2. Exact `msb create --init VALUE` projection, dry-run rendering, persistent
   identity, reuse, stop/start, and error behavior.
3. Focused documentation and tests showing a systemd or s6-capable image can
   boot under `INIT auto` and a pinned absolute path remains exact.
4. An opt-in real-host CLI lifecycle test that creates from a pinned
   init-capable image, verifies the selected guest PID 1, stops, restarts, and
   removes the sandbox without relying on Docker behavior.

**Acceptance Criteria:**
- [x] Duplicate,
  relative, empty, NUL-containing, or fragment-scoped init declarations fail
  with exact source locations.
- [x] `INIT auto` and an absolute path render exactly once in `msb create`,
  persist across stop/start, and missing init support fails clearly.
- [x] Effective init changes produce distinct identities; an
  entrypoint-only change retains the existing execution-only identity contract
  unless it changes init resolution.
- [x] Templates without `INIT` preserve existing behavior and identity.
- [x] The opt-in real-host CLI path proves both `INIT auto` and an absolute
  init path across create, stop, restart, and removal; selecting the gate with
  missing prerequisites fails rather than skips.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_environment_templates.py \
  tests/unit/test_microsandbox_backend.py \
  tests/test_cli_contract.py \
  tests/test_dry_run.py -q

test "$("$LIBRESBX_REAL_MSB" --version)" = "msb 0.6.8"
test -n "$LIBRESBX_REAL_MSB_HOME"
test -n "$LIBRESBX_REAL_INIT_IMAGE"
LIBRESBX_RUN_REAL_MICROSANDBOX_INIT=1 \
  PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/test_real_microsandbox_init.py -q -rs
```

The focused suites cover parsing and planning. The selected real-host gate uses
a digest-pinned init-capable image and must complete with zero skips, proving
the public CLI lifecycle for this independently usable feature.

**depends-on:** Group A

---

### Group C: Atomic Docker capability and managed lifecycle

**Goal:** Atomically expose Docker configuration and deliver its complete
image, storage, startup, reuse, restart, failure, and removal behavior.

**Deliverables:**
1. A 0.6.8 preflight before mutation, plus `root-size`, `docker`, and
   `docker-size` parsing, precedence, `--save`, validation, help, and defaults
   `20G`, `auto`, and `50G`.
2. Exact OCI-label resolution through `msb image pull` and `msb image inspect`
   for normal execution, including clear failures and an unresolved non-pulling
   dry-run state for uncached images.
3. Root-disk, Docker-disk, and Docker-specific `/run` tmpfs create arguments
   using native Microsandbox primitives.
4. A deterministic `libresbx-docker-<sandbox-identity>` volume name, pre-create
   absence check, exact `kind=disk,size=SIZE` attachment at
   `/var/lib/docker`, and no persistent ownership ledger.
5. Implicit `/usr/bin/dockerd` init and bounded readiness only when no explicit
   template init wins.
6. Docker states `unavailable`, `available`, and `running`, where explicit-init
   `available` is successful and permits later guest startup.
7. Reuse validation, restart readiness, failed-creation rollback, and guarded
   removal. After an atomic pre-create absence check, a successful volume-create
   response authorizes that same invocation to remove the exact name if later
   creation fails before a sandbox mount exists. After sandbox handoff, validate
   the managed sandbox identity and exact named mount, remove the sandbox, then
   remove that volume in the same operation. If the second step fails or the
   process crashes, report the retained volume and never auto-delete or reuse it
   later without a current owning-sandbox proof.
8. Identity inputs for root size, Docker mode and resolved capability, Docker
   size, init, resolved manifest digest, and capability label.
9. Focused fake-provider lifecycle tests for command ordering, interruption,
   ownership rejection, rollback, and idempotent cleanup.

**Acceptance Criteria:**
- [x] Docker-capable creation attaches exactly one owned disk volume at
  `/var/lib/docker` and mounts `/run` as tmpfs; non-capable creation projects
  neither Docker-specific mount.
- [x] Versions below 0.6.8 fail before any `image pull`, `volume`, `create`, or
  other mutating provider command.
- [x] CLI, project, global, and built-in precedence is deterministic;
  `--save` records only explicit choices and malformed sizes or modes fail.
- [x] Only exact label value `true` enables `auto`; `on` does not require the
  label and `off` suppresses its storage and startup projection.
- [x] Uncached dry-run does not pull and clearly reports unresolved automatic
  capability.
- [x] Root and Docker sizes are rendered exactly once and do not leak provider
  mount syntax into CLI or configuration contracts.
- [x] Implicit Docker startup must become healthy before workload execution;
  failure performs bounded cleanup of the exact volume proved created by that
  invocation and reports both primary and cleanup errors when necessary.
- [x] Explicit-init creation never replaces PID 1 or fails merely because
  Docker is stopped; the status changes to `running` after the guest starts it.
- [x] Stop/start preserves the volume and re-establishes the appropriate
  readiness state without duplicating Docker processes.
- [x] Remove validates sandbox and volume ownership, removes both in safe
  order, refuses unrelated resources, and reports any retained recoverable
  volume.
- [x] An existing deterministic volume without a currently validated owning
  sandbox is treated as a collision, never reused or removed automatically.
- [x] Existing non-Docker lifecycle, credential, workspace, mask, and
  synchronization behavior remains covered and passing.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_config.py \
  tests/unit/test_microsandbox_backend.py \
  tests/unit/test_sbx_compat.py \
  tests/test_cli_contract.py \
  tests/test_dry_run.py \
  tests/test_architecture.py -q
```

This group changes persistent provider lifecycle state, so it includes focused
lifecycle behavior plus the repository architecture boundary test.

**depends-on:** Group B

---

### Group D: Defaults, observability, documentation, and final proof

**Goal:** Make Docker capability understandable and usable by default while
proving the complete feature and preserving ordinary non-Docker behavior.

**Deliverables:**
1. Docker-enabled built-in Codex and Claude image defaults, with `docker off`
   retaining a documented lightweight non-Docker path.
2. Dry-run, inspection, listing, and diagnostics output for resolved image
   digest, root and Docker capacities, mount location, init source, Docker
   availability, daemon state, and storage driver.
3. README and manual documentation for configuration, image-label behavior,
   explicit-init precedence, agent-controlled startup, ephemeral `/run`,
   physical storage high-water behavior, cleanup, and security boundaries.
4. Opt-in real-host end-to-end coverage for default Docker, explicit-init
   stopped-to-running transition, restart persistence, isolation between two
   sandboxes, and complete removal.
5. Full repository regression evidence.

**Acceptance Criteria:**
- [x] A default built-in agent sandbox resolves the Docker label, attaches the
  disk, starts Docker implicitly, and successfully builds and runs a container.
- [x] A labeled custom template with explicit init retains that PID 1 and lets
  the guest start Docker later against the same dedicated disk.
- [x] `--no-docker` creates an ordinary sandbox without Docker volume or
  implicit daemon startup.
- [x] Two Docker-capable sandboxes have distinct daemons, volumes, and writable
  image stores; neither can access the host Docker daemon.
- [x] User-facing output distinguishes logical capacity from physical sparse
  allocation and never promises automatic reclamation after deletion.
- [x] Dry-run and inspection identify root capacity, Docker capacity and mount,
  resolved image digest, and whether init came from an explicit template or
  the implicit Docker label; listing and diagnostics distinguish unavailable,
  available, and running Docker states and report the selected storage driver.
- [x] README, manual, help, examples, and tests agree on defaults, precedence,
  modes, init behavior, Docker-specific mounts, creation-time identity, and
  cleanup.
- [x] Focused real-host validation and the complete repository test gate pass.

**Validation:**
```bash
PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/test_docs.py tests/test_packaging.py tests/test_dry_run.py -q

LIBRESBX_RUN_REAL_MICROSANDBOX_DOCKER=1 \
  PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/test_real_microsandbox_docker.py -q

make test
```

Documentation and packaging checks cover the public contract, the opt-in real
test covers the KVM and Docker boundary, and `make test` is required because
this group changes built-in defaults and shared create/remove behavior.

**depends-on:** Group C

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [x] A fresh default Codex and Claude sandbox reports a 20 GiB root, a 50 GiB
  Docker filesystem, and Docker's native `overlayfs` or `overlay2` backend on
  the dedicated ext4 mount.
- [x] A representative container build that previously exceeded the 4 GiB
  guest root completes without writing Docker layers into `/`.
- [x] A labeled template with explicit `INIT` boots under that init, reports
  Docker available but stopped, and permits the agent to start and use Docker.
- [x] Stop/start preserves images and containers; removal reclaims the managed
  sandbox and named volume while leaving unrelated volumes intact.
- [x] A non-Docker image under `docker auto` and a `docker off` built-in both
  retain ordinary command, credential, workspace, network, and sync behavior.
- [x] The Cloudflare wish can resume its pinned image-build validation without
  a host Docker socket or VFS storage amplification.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| `/usr/bin/dockerd` cannot safely serve as Microsandbox's handoff init. | High | Group A proves it before implementation. Failure returns for plan correction; no custom supervisor is authorized. |
| Microsandbox cannot inspect labels before create without a separate pull. | Medium | Use its documented `image pull` and `image inspect` commands during normal preparation; keep uncached dry-run unresolved and non-mutating. |
| Docker-enabled images change their label, daemon path, or init behavior. | High | Record resolved manifest identity, validate the executable and readiness, and prevent reuse across resolved capability changes. |
| Sparse guest deletion does not reclaim host blocks. | Medium | Report logical and physical use when available, document high-water behavior, and defer automated reclamation until discard is measured. |
| Named-volume cleanup removes an unrelated resource. | High | Derive collision-resistant names from trusted plan identity, require a currently validated owning sandbox and exact mount before removal, and test refusal paths. |
| Explicit init does not provide a way to launch Docker. | Medium | Treat Docker as available but stopped and document agent-controlled startup; do not override explicit PID 1 or claim readiness. |
| Larger defaults exhaust a constrained host. | Medium | Sparse allocation avoids up-front physical cost; diagnostics report host free space and `docker off` provides the lightweight path. |

---

## Review Results

### 2026-08-04T03:24:51Z plan review

- **Context:** `plan`
- **Reviewed artifact:** initial direct-wish draft, SHA-256
  `6c03be0d975eb592d3f4448469920671676398f166832208f101d06bd7f287e3`
- **Evidence:** read-only inspection of the wish, current LibreSBX Microsandbox
  compatibility code and tests, upstream `msb 0.6.7` help and JSON output,
  repository history, and the retained Cloudflare storage report.
- **Verdict:** `BLOCKED`
- **Diagnosis:** missing context and ambiguous specification.
- **Required corrections:** state the direct-wish evidence and relationship to
  the Cloudflare work; choose an exact named-volume ownership rule that does
  not rely on unsupported volume labels; establish Microsandbox 0.6.7 as the
  pre-mutation floor; make execution groups independently shippable; ensure
  the feasibility gate cannot pass by skipping; add compatibility-test files;
  and map capacity and observability evidence to acceptance criteria.
- **Disposition:** this draft was amended to address each item and requires a
  fresh independent verdict before approval.

### 2026-08-04T03:31:59Z plan review, fix loop 1

- **Reviewed artifact:** amended draft, SHA-256
  `f27ee7fc0e831b60451552505453f9c3060ddb5f48f7048d98b8c89e3fba03c9`
- **Primary verdict:** `SHIP`; prior blocking findings were resolved.
- **Questioner finding:** `FIX-FIRST`; failed-create cleanup lacked an
  ownership proof before a sandbox mount existed, and Group B lacked a real
  public CLI lifecycle gate.
- **Non-blocking findings:** distinguish the accepted 20 GiB product default
  from the storage incident's measured minimum, bind the feasibility test to
  exact images, and avoid making provider-internal allocated-byte discovery a
  public observability contract.
- **Disposition:** the wish remains blocked while those contracts are amended
  and independently re-reviewed.

### 2026-08-04T03:37:48Z plan review, fix loop 2

- **Reviewed artifact:** second amended draft, SHA-256
  `2142f1520d7bc9c9939abb2b79fd5a1efb56aad3fbd81e9676eadff08f68e1e5`
- **Primary verdict:** `FIX-FIRST`; the exact feasibility contract named the
  Codex image pair but omitted the Claude pair required by the built-in-default
  deliverable.
- **Questioner verdict:** no remaining material HIGH or MEDIUM gaps; the
  earlier rollback and independently shippable init findings were resolved.
- **Disposition:** bind the real-host proof to all four official image variants
  and obtain a final independent verdict.

### 2026-08-04T03:39:11Z plan review, fix loop 3

- **Reviewed artifact:** final substantive draft, SHA-256
  `c62f6ca6dacfdc99d4519490148ede153aa149b07b0b93288d39fcadfcf311e4`
- **Primary verdict:** `SHIP`; all four exact Codex and Claude Docker and
  non-Docker image contracts are present in the feasibility deliverables,
  validation, and acceptance criteria, with no material gaps remaining.
- **Questioner verdict:** `SHIP` at 2026-08-04T03:39:19Z; no new material HIGH
  or MEDIUM issue.
- **Disposition:** approved for execution. No implementation has started.

### 2026-08-04 execution evidence correction

- **Microsandbox floor:** the real feasibility run proved that 0.6.7 retains
  the required disk and init primitives but does not expose persisted OCI
  config labels. The repaired upstream-based runtime reports 0.6.8, exposes
  the exact capability label for both Docker-enabled images, and preserves the
  absent-label contract for both non-Docker variants. The active minimum is
  therefore 0.6.8.
- **Docker storage terminology:** the official
  [Docker containerd image-store documentation](https://docs.docker.com/engine/storage/containerd/)
  states that Docker Engine 29 uses the containerd image store by default and
  its OverlayFS snapshotter reports `overlayfs`, superseding the classic
  `overlay2` storage driver. The real image reported `overlayfs` on the
  dedicated ext4 disk. Active criteria accept either native OverlayFS backend
  while still rejecting `vfs`, `fuse-overlayfs`, or storage on the guest root.
- **Ephemeral runtime state:** the first restart proof found `/var/run` linked
  to persistent `/run`, with `/run/docker.pid` retaining PID 1. The relaunched
  daemon refused to start because that PID was still the new guest's PID 1.
  Projecting Microsandbox's public tmpfs mount at `/run` restored the ordinary
  boot-scoped runtime-directory contract. The complete build, stop/start,
  explicit-init, agent-start, trim, and cleanup proof then passed.
- **Disposition:** these corrections align the plan with proved runtime
  behavior without changing the storage architecture, authority boundary, or
  feature scope.

### 2026-08-04T05:42:08Z Group A execution review

- **Context:** execution
- **Target:** `5d5628eb2bea74f161368c499fe785d6f8f3889e`
- **Completed diff:** Group A plan evidence and
  `tests/test_real_microsandbox_docker.py`
- **Target digests:** WISH
  `49851a97b9bca3c4e1da6229ecf9a4b5270a8c225ce2ebecccef9d33440b366d`;
  fixture
  `ab2a6958fce2af216b398baaf46787b7ada312acdcca9eab8b282ca7114f7215`
- **Supplied runtime outcomes:** frozen `msb 0.6.8` binary hash
  `5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5`;
  fresh empty-home run `1 passed in 321.57s`; cached evidence rerun
  `1 passed in 21.79s`; final sandbox and volume inventories empty.
- **Read-only checks:** exact commit and two-file Group A diff inspected;
  `git diff --check` passed; Python AST parse passed. The reviewer did not
  rerun the state-mutating real-host gate.
- **Verdict:** `FIX-FIRST`
- **HIGH:** directly prove `/var/run` resolves into tmpfs-backed `/run` before
  stop, after restart, and under explicit init.
- **HIGH:** retain successful manifest, allocation, driver, persistence, trim,
  and full runtime-hash records with uncaptured or tee'd pytest output.
- **MEDIUM:** record actual PID 1 identity for implicit dockerd and explicit
  tini before and after the agent starts Docker.
- **Positive evidence:** exact image and label assertions, executable dockerd,
  native OverlayFS, sparse ext4, build/run, restart persistence, delayed guest
  startup, zero-skip selection, and complete cleanup are enforced. No
  supervisor, host socket, storage fallback, registry implementation, or scope
  expansion was found.
- **Disposition:** Group A remains in progress for fix loop 1 of 3.

### 2026-08-04T06:02:42Z Group A execution re-review, fix loop 1

- **Context:** execution
- **Target:** `c8378ee6042565975fd84015f06c9ece85994d1b`
- **Reviewed delta:**
  `5d5628eb2bea74f161368c499fe785d6f8f3889e..c8378ee6042565975fd84015f06c9ece85994d1b`
- **Target digests:** WISH
  `5e59ac8d312f8d13d8bd2c0c456c8636e13ede183db42af6e85940fb02f790d5`;
  fixture
  `b4976dbbaeb537fbe690832cabd598d5f348470604f0676c231c07f43aa732c9`
- **Runtime:** `msb 0.6.8`; SHA-256
  `5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5`,
  independently matched to the reviewed binary.
- **Run:** fresh isolated home, `1 passed in 330.74s`, zero skips;
  sandbox and volume inventories restored to empty.
- **Tee evidence:** `/tmp/libresbx-msb-docker-final.vHy2py-evidence.log`;
  SHA-256
  `4ef14d838808d234dddfdb95367659759d682ad69c3040726efbb5ef531d1461`.
- **Resolved manifests:** Codex Docker
  `sha256:2a5d13d41b005906a8ce27ddd6baf97f6eda37359a991e0afa225fa2dce53001`;
  Codex non-Docker
  `sha256:88a321b6245b6c0d928da13dd6cc7145c3c614557c1fdca8fa857fc2253f0672`;
  Claude Docker
  `sha256:fd14358c94c266b3e04395b33bf90195f891d3b5e922ddf6ca19763789db5d73`;
  Claude non-Docker
  `sha256:5bcdf86713ddaffa47f6efb2d14288798ac24feea58a4e994579dd31a7514847`.
  Docker labels were exactly `true`; non-Docker labels were absent.
- **Lifecycle evidence:** `/var/run` resolved to tmpfs-backed `/run` in all
  three required phases; dockerd was PID 1 before stop and after restart; tini
  remained PID 1 before and after agent-started Docker; native `overlayfs` and
  persistent build, container, and volume data were recorded.
- **Allocation evidence:** 50 GiB apparent size and 3,715,072 allocated bytes
  at creation; 19,513,344 allocated bytes after writes; trim succeeded and its
  resulting allocation was recorded.
- **Read-only checks:** exact delta inspection, `git diff --check`, AST
  parsing, binary and log hashing, and structured evidence-contract validation
  passed. The reviewer did not rerun the state-mutating gate.
- **Verdict:** `SHIP`
- **Gaps:** none.
- **Residual risks:** only the declared mutable-image and sparse-allocation
  high-water risks remain; the run records their current identities and
  measurements.
- **Disposition:** prior HIGH, HIGH, and MEDIUM findings are closed. Group A
  proceeds to quality review.

### 2026-08-04 Group A quality review

- **Context:** execution quality
- **Target:** `6105725f5a34df778c7d2980b68d1e6d440b55ad`
- **Target digests:** WISH
  `aca4b77d9d184a53bcab51c41f071d178cd0b3efed73373081488c704eef9fc1`;
  fixture
  `b4976dbbaeb537fbe690832cabd598d5f348470604f0676c231c07f43aa732c9`.
- **Verdict:** `FIX-FIRST`
- **HIGH:** cleanup deletes every sandbox and volume under a shared prefix,
  which can remove another concurrent proof's resources. Cleanup and final
  assertions must target only the exact names owned by this invocation and
  must ignore unrelated inventory changes.
- **MEDIUM:** the active validation command captures successful stdout even
  though structured runtime evidence is a Group A deliverable. Use tee or
  uncaptured output and retain the exact command with the evidence.
- **Positive evidence:** guest-only Docker authority, native drivers, strict
  opt-in failure behavior, `/run` tmpfs, sparse ext4, PID 1 identity, bounded
  operations, and proportional runtime cost passed review. No host socket,
  registry implementation, fallback driver, or hidden selected skip was found.
- **Disposition:** Group A remains in progress for its single quality fix
  loop, within the group-wide limit of 3.

### 2026-08-04 Group A quality re-review

- **Context:** execution quality
- **Target:** `0400af52f890b429fb78a10e16e256497ede886d`
- **Reviewed delta:**
  `6105725f5a34df778c7d2980b68d1e6d440b55ad..0400af52f890b429fb78a10e16e256497ede886d`
- **Target digests:** WISH
  `dff7469c23febb9e22e3cd26e805390042eb9e441c7376a21d310da11b37d93e`;
  fixture
  `0d723031986cd82424cd9c8cebf3b0dd2a34fc0395e8ab57b088d86a257707f8`.
- **Evidence log:**
  `/tmp/libresbx-msb-docker-quality.AN1z6C-evidence.log`; SHA-256
  `f387e2365c5ce8ded98fe2e7f915c1f333fe1eff94f78bd20d3bdd5678ce40f3`.
- **Runtime:** SHA-256
  `5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5`.
- **Validation:** `2 passed in 332.99s`, zero skips; owned resources and final
  inventories empty.
- **Read-only checks:** exact target and delta inspection, `git diff --check`,
  AST parse with two tests, artifact hashing, and structured evidence parsing
  passed. The reviewer did not rerun the state-mutating gate.
- **Verdict:** `SHIP`
- **Gaps:** none.
- **Resolved findings:** cleanup removes only exact invocation-owned names;
  the regression test preserves unrelated same-prefix and concurrently
  changing resources; the active validation tees successful structured output.
- **Residual risks:** unchanged declared mutable-image and sparse-allocation
  risks.
- **Disposition:** Group A proceeds to orchestrator validation.

### 2026-08-04 Group A orchestrator validation

- **Scope rationale:** Group A exists to prove real KVM, OCI metadata, sparse
  block storage, PID 1 handoff, Docker's native OverlayFS backend, stop/start,
  explicit-init precedence, and exact cleanup. The opt-in real-host command is
  the smallest validation that reaches those boundaries; a mock suite cannot
  replace it.
- **Command:** the Group A validation command was run with the four exact image
  references, cached isolated Microsandbox home
  `/tmp/libresbx-msb-docker-quality.AN1z6C`, firmware 5.6.1, and
  `--capture=tee-sys`.
- **Result:** `2 passed in 24.02s`, zero skips.
- **Evidence log:**
  `/tmp/libresbx-msb-docker-orchestrator-validation.log`; SHA-256
  `b71f39ac40d32f5831fa1abf6e5679cf9f6c5d31a16550eb57459fd04e75d1f5`.
- **Runtime:** `msb 0.6.8`; SHA-256
  `5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5`.
- **Observed contract:** exact labels and manifests, sparse 50 GiB ext4 disk,
  tmpfs-backed `/run`, native `overlayfs`, dockerd PID 1, persistent build and
  Docker-volume data across restart, explicit tini PID 1 with later guest
  Docker startup, successful trim evidence, and exact-owned cleanup all
  passed. Final sandbox and volume inventories were empty.
- **Disposition:** Group A is validated with clean functional and quality
  reviews and may be marked done.

### 2026-08-04T06:58:42Z Group B execution review

- **Context:** execution
- **Target:** `2f09903802a613545a93b3b83d2750fb552730f3`
- **Parent:** `8cef8c902fbd1871af07801d51a1641fe2d59986`
- **Tree:** `a7d329fb8ce3ded2928e018c8fd08afcd33968c5`
- **Diff SHA-256:**
  `724054e55984146d92cbe2abeefe13c1e9704b5948a0f89ff88e1abdd927b708`.
- **Verdict:** `FIX-FIRST`
- **HIGH:** the real init fixture hardcodes a runtime, firmware, and unrelated
  home under `/home/z`. It must validate and use the WISH-defined executable
  and isolated home so preflight and execution cannot diverge.
- **HIGH, pre-existing baseline:** the exact focused command has 830 passes and
  two manual-selector failures that reproduce on current main and Group A.
  Resolve that independently or formally correct the validation contract;
  do not fold unrelated selector documentation into Group B.
- **MEDIUM:** README and man-page examples add `INIT auto` to
  `node:22-bookworm` without evidence that image is init-capable. Keep the
  generic example init-free or use the proved digest-pinned init image in a
  separate focused example.
- **Positive evidence:** exact parsing and source diagnostics, one native init
  projection, identity behavior, no-init compatibility, 0.6.8 preflight,
  native diagnostic capture, and the supplied two-case real lifecycle proof
  passed review. No Group C Docker lifecycle behavior entered the diff.
- **Disposition:** Group B remains in progress for fix loop 1 of 3 while the
  unrelated baseline validation defect is repaired separately.

### 2026-08-04T07:17:03Z Group B execution re-review, fix loop 1

- **Context:** execution
- **Integration base:** `c5a2b9c80ce82b9f5a3b721c2cdcc1d072b90503`
- **Target:** `3a553d18b44015ebb010b0ce4889d48a8d26196e`
- **Tree:** `ae4291c1c3dcd638c4d41556a4a3a25ade1024f1`
- **Full diff SHA-256:**
  `a5890e05372e45264c37639943d2efbfc673c154c7ff155382582b60663072c1`.
- **Fix delta SHA-256:**
  `bad66406760953afc8ff5aa5b5c7271e6cbdde39a3e15e690e7d0d482cec44b1`.
- **Fixture SHA-256:**
  `30727406980e564022c6c89824dce3588e2831ad59e982cffae76a82291490eb`.
- **Verdict:** `SHIP`
- **Resolved findings:** the real fixture validates and uses the configured
  absolute resolved runtime and home; firmware configuration is inherited;
  cleanup targets only the exact sandbox proved absent; generic Node examples
  make no unsupported init claim.
- **Baseline disposition:** separately reviewed repair
  `1b068dc2804b060c876d4de009fed5bd8a6b1805` is ancestral to the integration
  base and remains outside Group B's diff.
- **Real evidence:** `2 passed in 24.82s`, zero skips; log SHA-256
  `a073d35edcec8c4a1b3376737cb5e1901e7c6be78acdce8e7bf7e46bcc42ba13`;
  final owned inventory empty.
- **Documentation evidence:** 44 passed.
- **Read-only checks:** `git diff --check`, changed-Python AST parsing, and
  hardcoded runtime and firmware path checks passed.
- **Gaps:** none.
- **Disposition:** Group B proceeds to quality review and exact integrated
  validation.

### 2026-08-04T07:25:44Z Group B quality review

- **Context:** execution quality
- **Integration base:** `c5a2b9c80ce82b9f5a3b721c2cdcc1d072b90503`
- **Target:** `f0a3a3f7dc62c0e3d25731d321e951f0eddc6095`; tree
  `d324c8114284ac33ef8260f95e254804a134c0f3`.
- **Production diff SHA-256:**
  `a5890e05372e45264c37639943d2efbfc673c154c7ff155382582b60663072c1`.
- **Verdict:** `FIX-FIRST`
- **HIGH:** init-enabled creation selects quiet provider execution, whose
  unbounded captured output can consume host memory and whose raw diagnostics
  can reflect guest-controlled terminal bytes. Bound capture, render control
  bytes safely, preserve useful missing-init diagnostics, and test oversized
  and hostile output.
- **Positive evidence:** exact source-located parsing, non-shell argv
  projection, legacy identity preservation, init-specific identity, exact
  cleanup, digest-pinned real image, documentation accuracy, and isolation
  from Group C all passed quality review.
- **Retained validation:** functional `SHIP`; documentation 44 passed; real
  fixture 2 passed in 24.82s, zero skips, final owned inventory empty.
- **Disposition:** Group B remains in progress for its single quality fix
  loop, within the group-wide limit of 3.

### 2026-08-04T07:39:58Z Group B quality re-review, fix loop 1

- **Context:** execution quality
- **Parent:** `fdca3661db66fa6a843f5641583697b9c27663f2`
- **Target:** `2181144fe61cffc65f54a50ba65db3a7fcba4d57`; tree
  `8fdb04c5cee39702eb6b1bf32710c51aa82b1de7`.
- **Fix delta SHA-256:**
  `4e56c4987e53e61c23e3fc9a9aceee8ac9ba2c11edba08fd3478fcb6a4be941d`.
- **Verdict:** `FIX-FIRST`
- **Resolved finding:** init-create output is memory bounded, diagnostics are
  terminal safe, missing-init details remain useful, hostile and oversized
  output is tested, and no-init templates retain inherited streaming.
- **HIGH, new evidence:** exceptional runner exits do not guarantee that the
  exact `msb create` process group is terminated and reaped. Ctrl-C or an
  ignored TERM can let creation continue while cleanup begins. Protect every
  exceptional path, bound termination escalation, and test interruption plus
  ignored TERM.
- **Retained validation:** focused gate 835 passed; real init gate 2 passed,
  zero skips; runtime and evidence hashes matched; final inventory empty.
- **Disposition:** Group B remains in progress for fix loop 2 of 3.

### 2026-08-04T07:53:16Z Group B quality re-review, fix loop 2

- **Context:** execution quality
- **Parent:** `2a3dac6cd1b221257b9aa606d684e9e623c5909d`
- **Target:** `a60896ffbd2c90cad6795a8e286dd383275d11ab`; tree
  `0640754d781528b209aa2c57a4c632d0857d80f0`.
- **Fix delta SHA-256:**
  `c566ee3c27f5154fc276985162ea508da3b18ba85118c3114e8478d32ade3fc5`.
- **Verdict:** `SHIP`
- **Resolved finding:** the bounded runner retains an unreaped process leader
  as its exact process-group anchor. Base exceptions, overflow, and timeout
  terminate the owned group with bounded TERM grace and KILL escalation, close
  readers, and reap before returning or propagating. Real-process tests cover
  interruption and ignored TERM without changing no-init streaming.
- **Preserved behavior:** memory bounds, terminal-safe diagnostics, and useful
  missing-init errors remain intact.
- **Validation evidence:** focused gate 838 passed; real init gate 2 passed,
  zero skips; evidence-log SHA-256
  `fac6d40712fffaa52d2134b5ce0660b3f678cce910fe1c5e4d52df73935f63cb`;
  final inventory empty.
- **Gaps:** none.
- **Disposition:** Group B proceeds to orchestrator validation.

### 2026-08-04 Group B orchestrator validation

- **Scope rationale:** the focused gate covers trusted template parsing,
  structural identity, exact provider argv, bounded diagnostics, CLI and
  dry-run contracts, and process-group lifecycle regressions. The real gate is
  additionally required because PID 1 handoff and stop/start persistence
  cannot be established with fake providers.
- **Focused command:** the exact Group B unit, backend, CLI-contract, and
  dry-run command passed 838 tests in 11.59s.
- **Real command:** a fresh isolated home, configured `msb 0.6.8`, firmware
  5.6.1, and digest-pinned
  `lscr.io/linuxserver/baseimage-ubuntu@sha256:ecaa091d46d431796bb153890e6af8276561a6ccfd02c44686e1b14c6b85cdd1`
  passed both `INIT auto` and `INIT /init` cases in 25.51s with zero skips.
- **Evidence log:** `/tmp/libresbx-init-orchestrator-validation.log`;
  SHA-256
  `4f0b2929b01c7c152f9ae7129a2545cf9291809959d4c8567d901a6b7e26f5a2`.
- **Runtime:** SHA-256
  `5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5`.
- **Cleanup:** final sandbox and volume inventories were empty. The verified
  temporary runtime home was moved to trash and remains recoverable.
- **Disposition:** Group B is validated with clean functional and quality
  reviews and may be marked done after group-lane cleanup.

### 2026-08-04 Group C execution review

- **Context:** execution
- **Parent:** `b7e0a15acc1dc2d4ebfc7ed123af9f62667d34a9`
- **Target:** `ed22a4c732b3694f76b20b9a0783130eab893a56`; tree
  `a9d46e9228f8f27ebab09709b8d6d14575ebcdc1`.
- **Diff SHA-256:**
  `8eb0f5978038ebeba2de1c14fc0d936e49f239912b1ec58351ed48da5171ebd4`.
- **Verdict:** `FIX-FIRST`
- **HIGH:** explicit `INIT /usr/bin/dockerd` is treated as implicit Docker init
  because readiness checks use only the effective path. Preserve explicit
  versus inferred provenance in planning and identity, and test creation,
  restart, and named reuse when the explicitly selected daemon is unavailable.
- **MEDIUM:** when post-create inventory or guarded removal cannot verify
  ownership, diagnostics retain the correct volume but may not name it.
  Include the exact retained volume and verification guidance in both paths.
- **Positive evidence:** exact label semantics, overrides, non-pulling dry-run,
  pre-mutation version order, native mounts, collision refusal, bounded
  readiness, rollback authority, safe removal order, and second-step retained
  volume behavior passed. No ledger, supervisor, registry client, or deferred
  machinery entered scope.
- **Architecture evidence:** the allowlist change records an existing sessions
  normalization owner introduced by ancestor `9e120d0a`; it does not hide new
  Group C coupling.
- **Supplied validation:** exact gate 1,092 passed; broader CLI 103 passed.
- **Disposition:** Group C remains in progress for fix loop 1 of 3.

### 2026-08-04 Group C execution re-review, fix loop 1

- **Context:** execution
- **Parent:** `5f2ae982bad274ac6e0e717a3abfab96fe47a74b`
- **Target:** `651034b36954bc90e51b2ce220d7e053eea6ede6`; tree
  `19c1b2845c248f88b7e40187690d01b72d8a5175`.
- **Fix delta SHA-256:**
  `06fed6b6b290fc084f1d5344f1a833c81d038f62820550d2384decbaadf1c3d6`.
- **Verdict:** `SHIP`
- **Resolved provenance:** explicit `/usr/bin/dockerd` persists through plan
  identity, runtime labels, and dry-run output. Only inferred provenance enters
  implicit readiness, while explicit dockerd remains successfully available
  when stopped on creation and restart. Named reuse rejects provenance
  collisions.
- **Resolved diagnostics:** invocation ownership begins only after successful
  volume creation. Inventory uncertainty and guarded-removal verification
  failures retain resources, name the exact volume, and require sandbox
  absence plus ownership verification before manual removal.
- **Validation evidence:** five targeted regressions passed; broader lifecycle
  suite 603 passed; exact Group C gate 1,097 passed.
- **Read-only checks:** `git diff --check` and changed-Python AST parsing passed.
- **Gaps:** none.
- **Disposition:** Group C proceeds to quality review and exact integrated
  validation.

### 2026-08-04T09:10:43Z Group C quality review

- **Context:** execution quality
- **Review target:** `a452b2a7e6cbc2aacc111eee47f121b5b3370fe4`
- **Production range:**
  `b7e0a15acc1dc2d4ebfc7ed123af9f62667d34a9..651034b36954bc90e51b2ce220d7e053eea6ede6`;
  tree `19c1b2845c248f88b7e40187690d01b72d8a5175`.
- **Binary diff SHA-256:**
  `dc1ff98f947b8b73b611fe0e8e367c6d36e0ab818fc9f1182a117fad832fdc62`.
- **Verdict:** `FIX-FIRST`
- **HIGH:** image inspection newly relies on a pre-existing bounded-output
  helper that does not terminate and reap its exact process group on every
  base exception. Add interruption and ignored-TERM real-process coverage.
- **HIGH:** failed volume cleanup after interrupted creation converts
  `KeyboardInterrupt` or `SystemExit` into an ordinary infrastructure failure.
  Preserve the original interruption as primary while naming the exact
  retained volume.
- **MEDIUM:** sandbox-removal failure follows validated Docker ownership but
  names only the sandbox. Name the retained volume and full safe manual
  recovery sequence so retry does not collide.
- **MEDIUM:** `sbx help run` omits `--root-size`, `--docker`, and
  `--docker-size` even though top-level help exposes them.
- **Positive evidence:** pre-mutation ordering, bounded OCI metadata reduction,
  exact no-ledger volume authority, safe removal order, init provenance,
  identity/reuse, restart, and non-Docker coverage passed. No deferred
  subsystem or Group D scope entered.
- **Retained validation:** exact Group C gate 1,097 passed; broader lifecycle
  suite 603 passed.
- **Disposition:** Group C remains in progress for its single quality fix
  loop, within the group-wide limit of 3.

### 2026-08-04T09:23:58Z Group C quality re-review, fix loop 1

- **Context:** execution quality
- **Parent:** `d4ab3aa2b2a5586810e8feef2ed170cd96d93c21`
- **Target:** `786c22cf12b2741e9eb07142a662101ddb9faf66`; tree
  `b29b51e33db6f0788e9ff6734bac75d130eb26c7`.
- **Fix delta SHA-256:**
  `a724bcf6653199b538cc7aed3736b16484ac4d3cb31a9c2418586346f6587df4`.
- **Verdict:** `FIX-FIRST`
- **Resolved findings:** bounded process cleanup anchors the exact group,
  escalates TERM to KILL, closes readers, reaps, and preserves interruption;
  failed invocation-owned cleanup chains the exact retained-volume diagnostic;
  no-init streaming and collision refusal remain unchanged.
- **HIGH, new evidence:** help and the manual imply split `--docker MODE`, but
  valid grammar is bare `--docker`, `--docker=MODE`, or `--no-docker`. Document
  and test the exact grammar so MODE cannot become an unintended workload.
- **MEDIUM, new evidence:** after sandbox handoff clears rollback authority,
  a later guarded removal failure can omit the already validated exact volume.
  Retain diagnostic identity without restoring deletion authority and test the
  post-handoff path.
- **Retained validation:** targeted 7 passed; host-agent, lifecycle, and
  compatibility 742 passed; exact Group C 1,100 passed; broader CLI 420 passed.
- **Disposition:** Group C remains in progress for fix loop 2 of 3.

### 2026-08-04 Group C quality re-review, fix loop 2

- **Context:** execution quality
- **Parent:** `482c54f8c1288b81a82bc939c6a409ca96133eca`
- **Target:** `319aeec1e9168f462f3f15e9c31337274948b01a`; tree
  `f9722ddb07fdf519448026e69f7454a244ec17fb`.
- **Fix delta SHA-256:**
  `d09eb23306c2d111427667cbff1f71729e03600bdcab61d59d35ec42d4db4bc2`.
- **Verdict:** `SHIP`
- **Grammar evidence:** bare `--docker` selects on,
  `--docker=auto|on|off` selects an explicit mode, and `--no-docker` selects
  off. Top-level help, local-run help, and the manual agree. Split recognized
  modes fail before workspace resolution, configuration loading, or save.
- **Ownership evidence:** successful handoff retains the exact volume name only
  for diagnostics and clears invocation rollback authority. Automatic removal
  still requires validated sandbox identity and exact mount, with
  sandbox-before-volume order. Failed sandbox removal issues no volume command
  and names the safe recovery sequence.
- **Preserved quality:** process-group cleanup, TERM/KILL escalation, reader
  closure, reaping, no-init streaming, and interruption semantics remain
  intact.
- **Validation evidence:** focused regressions 11 passed; exact Group C gate
  1,108 passed; broader lifecycle and CLI gate 1,170 passed.
- **Read-only checks:** `git diff --check` and changed-Python AST parsing passed.
- **Gaps:** none.
- **Disposition:** Group C proceeds to orchestrator validation.

### 2026-08-04 Group C orchestrator validation

- **Scope rationale:** the declared Group C gate covers configuration,
  provider lifecycle, compatibility translation, CLI contracts, dry-run, and
  architecture. Because a quality fix also hardened the shared bounded-output
  runner, validation was widened to its direct tests and the repository gate.
- **Declared gate:** 1,108 tests passed in 14.34s.
- **Affected shared-runtime gate:** `tests/unit/test_host_agents.py` and
  `tests/test_cli.py` passed 132 tests in 3.09s.
- **Full-gate invocation:** bare `make test` failed collection because the
  uninstalled worktree did not expose `src/`. The corrected
  `PYTHONPATH="$PWD/src" make test` invocation collected 2,110 tests and
  produced 2,064 passes, 22 selected skips, and 24 failures.
- **Baseline comparison:** six session-harness failures and eleven removed-
  option workload cases reproduce at the exact pre-Group-C baseline. Five
  packaging failures are the independently reproduced system setuptools
  limitation. They are not Group C regressions.
- **Group D debt:** the two remaining contract-parity failures are the manual
  configuration grammar missing the new storage keys and a legacy
  provider-error fixture still advertising `msb 0.5.3`. Group D explicitly
  owns complete documentation parity and the final repository gate, so both
  are mandatory inputs to that group rather than a fourth Group C fix loop.
- **Disposition:** Group C's declared and directly affected runtime gates pass,
  functional and quality reviews are `SHIP`, and its three-loop budget is
  respected. Group C may be marked done after lane cleanup; Group D may not
  complete until the recorded full-gate debt is green.

### 2026-08-04 Group D execution, review, and validation

- **Initial candidate:** `d10f2eefd02e8672ea6a12d6c1db347321751ae8`.
- **Final candidate:** `9521e1d3a8760fe949e3e5e799eb6ad9dfe0d0b9`.
- **Functional review:** `SHIP` after two fix loops. The public real-host proof
  now observes an explicit non-Docker PID 1 with Docker `available`, verifies
  passwordless guest `sudo`, starts Docker on the same dedicated disk, observes
  `running`, and proves PID 1 remains unchanged. Inventory probes share one
  five-second deadline and one 4 KiB stdout-and-stderr budget across retries.
- **Execution-quality review:** `SHIP` after the third and final permitted fix
  loop. Aggregate bounded-output overflow is an explicit failure independent
  of a child's exit status. Central validation protects host version, OCI
  inspection, guest synchronization, guest-agent verification, and Docker
  inventory callers while retaining exact process-group cleanup and reaping.
- **Pinned real-host evidence:** 3 tests passed in 71.03s against Microsandbox
  0.6.8 binary SHA-256
  `5a6a801deea201ae27e1eb98de8886a78a82da4c90294d33191b0799ca7761c5`.
  The proof covered native OverlayFS, sparse ext4 storage, restart persistence,
  built-in defaults, explicit-init guest startup, `--no-docker`, two-sandbox
  isolation, absence of host Docker mounts, and empty final sandbox and volume
  inventories.
- **Focused evidence:** the final bounded-output fix passed 522 tests. The
  exact pre-integration non-session gate passed 2,093 tests with 22 opt-in
  skips.
- **Full-gate baseline:** 2,097 tests passed, 23 skipped, and the only six
  failures were unchanged detachable-session harness tests whose reviewed fix
  was still on a separate integration lane. Local `main` subsequently received
  that work. The Docker feature must rebase onto current `main` and pass the
  literal repository gate before final execution review.
- **Disposition:** Group D is ready for lane cleanup and task completion. The
  aggregate feature remains in progress until current-main integration and the
  final review gate succeed.

### 2026-08-04 Current-main integration validation

- **Rebase:** the complete feature was rebased onto local `main` at
  `7c29f92a1f884e4386e59063b5ed941a2340b860`, which includes the independently
  reviewed detachable-session harness fixes.
- **Conflict resolution:** the sole content conflict retained the current
  Docker dry-run workload-argument contract and the current-main session
  behavior. Its focused removed-options gate passed 42 tests.
- **Integration adjustments:** README remains within its enforced 1,800-word
  entrypoint budget at 1,799 words. The older Claude adversarial helper now
  maps explicit bounded-output overflow to its existing payload-free failure
  contract while preserving the process-reaping assertion. Independent review
  returned `SHIP`.
- **Complete repository gate:** `make test` with the repository bootstrap
  contract and a neutral external `TEST_VENV` passed 2,136 tests with 23
  explicit opt-in skips in 61.13s.
- **Real-host gate:** the final production tree is unchanged from the reviewed
  bounded-output candidate whose pinned Microsandbox 0.6.8 Docker gate passed
  3 tests in 71.03s with zero skips and empty final resource inventories.
- **Disposition:** all four execution groups and the current-main integration
  gate pass. The feature proceeds to final aggregate execution review.

### 2026-08-04 Final aggregate review

- **Target:** `2f702580154cbd809c96fa2efb575406adb887fc`.
- **Verdict:** `SHIP`, with no critical or high gaps.
- **Independent gate:** the reviewer repeated the complete repository gate and
  observed 2,136 passes with 23 explicit opt-in skips in 61.09s. The production
  source and manual at that target matched the pinned real-gate tree.
- **Audit cleanup:** the final file inventory now matches the actual feature
  diff. README and the manual distinguish LibreSBX's 0.6.8 runtime minimum from
  the historical Microsandbox versions that introduced credential primitives.
- **Lifecycle:** all acceptance and QA criteria are satisfied. The wish is
  complete and ready for local-main integration and branch archival.

---

## Files to Create/Modify

```text
.genie/wishes/docker-capable-microsandboxes/WISH.md
README.md
sbx.1
src/libresbx/cli.py
src/libresbx/config.py
src/libresbx/environment_templates.py
src/libresbx/host_agents.py
src/libresbx/microsandbox_backend.py
src/libresbx/sbx_compat.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
tests/test_dry_run.py
tests/test_real_microsandbox_claude_auth.py
tests/test_real_microsandbox_docker.py
tests/test_real_microsandbox_init.py
tests/test_removed_options.py
tests/unit/test_config.py
tests/unit/test_environment_templates.py
tests/unit/test_host_agents.py
tests/unit/test_microsandbox_backend.py
tests/unit/test_sbx_compat.py
```
