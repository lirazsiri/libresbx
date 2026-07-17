# Sandbox Tooling Injection — Brainstorm Draft

## Seed

Make optional skills and agent frameworks such as Genie available inside a
LibreSBX Microsandbox without requiring the user to reinstall or copy them by
hand for every sandbox.

## Problem

LibreSBX bootstraps the selected coding agent in a persistent Microsandbox, but
does not yet provide a deliberate, repeatable way to make optional host-side
skills and frameworks available there. Users therefore repeat setup manually,
while ad-hoc mounting or copying risks leaking mutable host state, credentials,
or incompatible tool versions into the guest.

## Initial Scope

### IN

- The optional KVM/Microsandbox backend and its existing persistent-sandbox
  lifecycle.
- A repeatable way to select and provision agent tooling needed inside the
  sandbox, initially including Genie as the reference integration.
- Clear update/reconciliation behavior when selected tooling changes.
- Preserve the current no-extra-setup experience when no optional tooling is
  selected.
- Tests that do not require real credentials or mutate the developer's actual
  agent/tooling directories.

### OUT

- Building a general package manager, registry, trust database, daemon, or
  custom artifact format.
- Baking individual host installations or user credentials into the base
  Microsandbox image.
- Replacing Microsandbox's pinned, configurable bootable image or creating a
  custom VM/runtime layer.
- Automatic injection of every host skill or framework without explicit user
  intent.
- Solving distribution for arbitrary operating systems or non-agent software.

## Context Observed

- The KVM backend is a thin adapter to the open-source Microsandbox runtime.
- A sandbox is persistent and keyed by a deterministic plan identity.
- The backend already performs first-use installation of a pinned Codex or
  Claude package before executing the workload.
- The plan accepts private pre-boot copies and live mounts; sensitive agent
  credentials/state already have separate projection treatment.
- Claude's bubblewrap path exposes its `skills` directory read-only, but that
  host-path projection is not automatically a suitable cross-VM installation
  and update contract.

## Approaches Considered

1. **Guest-native bootstrap (chosen):** an explicit `--with-genie` option and
   `with-genie` project directive reuse Genie's supported installer inside the
   persistent guest. The installer is fetched from an immutable audited
   revision and its existing attestation/cosign verification remains the
   release trust mechanism. On reconnect, the installed CLI is probed and its
   own local `--sync-only` convergence refreshes the selected agent integration
   without performing a binary update.
2. **Read-only host projection:** mount selected host skill/plugin directories
   into the guest. This is fast and reflects updates immediately, but couples
   guest behavior to mutable host layouts and can cross the VM trust boundary
   too broadly.
3. **Prebuilt image variants:** select an image already containing Genie and
   other tools. This is reproducible at launch but multiplies image variants and
   turns a thin integration into image-building infrastructure.

The simplicity gate favors guest-native installation attached to the existing
first-use/reconciliation point. It adds no daemon, package format, registry,
image variant, host-home mirror, or new VM machinery. Enabling Genie becomes
part of the sandbox identity so enabled and disabled invocations never share
guest state. The binary is installed once from the verified stable channel and
is not silently upgraded on later launches; the user can explicitly update it
inside the persistent guest. A small provisioning recipe revision in the plan
identity can force a fresh sandbox if LibreSBX later changes an incompatible
bootstrap contract.

Project-local standalone skills do not require injection: Codex and Claude
skill directories stored under their repository conventions are already
visible through the live project mount. Importing arbitrary personal skills
from host home is excluded from the first version; it has different selection,
collision, and trust semantics. A second requested framework is the trigger to
extract a small common integration interface rather than inventing one now.

## Decisions

1. Add explicit `--with-genie` / `--no-genie` CLI control and a persisted
   `with-genie` `.libresbx` directive; do not infer consent from `.genie/` or a
   host installation.
2. Support the KVM/Microsandbox backend only. Enabling it is included in the
   deterministic sandbox identity and dry-run presentation.
3. Install guest-native from an immutable audited revision of Genie's official
   installer, retaining its release provenance verification and refusing
   insecure bypasses.
4. Select the installer integration mode from the canonical launched agent;
   non-agent commands receive the CLI with no client integration.
5. On reconnect, probe the CLI and run only Genie's local integration sync;
   never perform an implicit binary/channel update.
6. Run provisioning from `/root` with a minimal fixed guest environment,
   absolute executables, and allowlisted argv so inherited values cannot select
   insecure mode, another channel/home, or a shadowed tool.
7. Keep the implementation Genie-specific. Do not add a general framework
   registry, plugin protocol, manifest format, image builder, or host trust
   database.
8. Treat repository-local skills as documentation/current-mount behavior and
   defer personal host-skill import until a concrete user story identifies
   source selection and collision rules.

## Risks & Assumptions

- **Trust boundary:** mounting an entire host plugin/skill home can expose
  unrelated code, configuration, or secrets to a compromised guest.
- **Supply chain:** a mutable installer could change between launches; fetch an
  immutable reviewed installer revision, retain its built-in release
  provenance verification, and fail closed on verification errors.
- **Version drift:** the agent, plugin, CLI, and skill inventory may have
  related but different versions; reconciliation cannot assume one directory is
  the whole product.
- **Persistence:** a persistent guest avoids setup on every invocation, but a
  changed declaration must not silently keep stale tooling.
- **Compatibility:** Genie may need runtime binaries and hooks in addition to
  prompt files; copying only `skills/` is likely incomplete.
- **Compatibility:** a future Genie release may stop supporting the pinned
  installer contract; document the supported channel, cover a gated real-guest
  smoke test, and revise the recipe identity only for an incompatible change.
- **Offline:** first setup requires network access just as current agent
  bootstrap does; offline package mirroring is explicitly out of scope.

## Criteria Seed

- [ ] With Genie selected, the first sandbox use makes a compatible pinned
  Genie installation available before the agent starts.
- [ ] Reusing an unchanged persistent sandbox performs no redundant install.
- [ ] Changing the declared Genie version/source reconciles it or fails with a
  concrete remediation; it never silently claims success with stale tooling.
- [ ] A sandbox with no selected optional tooling retains current behavior.
- [ ] Provisioning does not expose unrelated host skill/config/credential
  directories and never persists secrets in an image or plan fingerprint.
- [ ] The design uses supported installers/packages or bounded read-only
  project inputs rather than inventing a package manager or image builder.
- [ ] `--with-genie` and `--no-genie` override project config, and `--save`
  persists/removes the directive using the existing amendment semantics.
- [ ] Enabling Genie selects a distinct managed sandbox, appears in a redacted
  dry run, and performs no installation during dry run.
- [ ] The official installer runs only when the CLI is absent; reconnect runs
  local integration convergence but never a full update.
- [ ] Installer, verification, or sync failure stops before the workload with a
  useful error and does not fall back to an unisolated execution path.
- [ ] No implementation path projects `~/.genie`, `~/.codex`, `~/.claude`, or
  all host skills into the guest.
- [ ] Documentation explains that repository-local skills already travel with
  the project and that personal host-skill mirroring is not provided.
- [ ] Documentation states that provisioning is per complete sandbox identity,
  gives target-specific update/removal commands, and treats the authorized
  Genie publisher/release workflow as part of the opt-in trusted computing base.

## WRS

WRS: `██████████ 100/100`

- Problem ✅
- Scope ✅
- Decisions ✅
- Risks ✅
- Criteria ✅
