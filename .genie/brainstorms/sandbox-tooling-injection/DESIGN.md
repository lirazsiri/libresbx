# Design: Sandbox Tooling Injection

| Field | Value |
|-------|-------|
| **Slug** | `sandbox-tooling-injection` |
| **Date** | 2026-07-17 |
| **WRS** | 100/100 |

## Problem

LibreSBX bootstraps the selected coding agent in a persistent Microsandbox but
does not provide a deliberate, repeatable way to make optional frameworks such
as Genie available there. Users must repeat setup manually, while mirroring
host tool homes would couple the guest to mutable client internals and expose
more host code, configuration, and credentials than the workload needs.

## Scope

### IN

- Add explicit `--with-genie` and `--no-genie` CLI controls plus a persisted
  `with-genie` `.libresbx` directive using existing config precedence and
  `--save` amendment behavior.
- Make enabled Genie state part of the KVM plan identity and dry-run output so
  enabled and disabled invocations never share a persistent guest.
- Extend the current Microsandbox bootstrap phase with a Genie-specific,
  guest-native installation and integration-reconciliation step.
- Fetch an immutable audited revision of Genie's supported installer, retain
  its built-in release attestation/cosign verification, reject insecure bypass,
  and select Codex, Claude, or no client integration from the launched command.
- Execute provisioning commands from `/root` under a minimal fixed guest
  environment, clearing installer controls and preventing host/config values
  from selecting an insecure mode, another channel/home, or a shadowed tool.
- Install only when the guest CLI is absent; on reconnect, probe the installed
  CLI and run only its local integration synchronization, never an implicit
  binary/channel update.
- Fail before workload execution on install, verification, or reconciliation
  failure, with progress and actionable error reporting consistent with the
  current agent bootstrap.
- Document that repository-local Codex/Claude skills already travel through the
  live project mount and add deterministic unit/contract coverage plus a gated
  real-Microsandbox smoke test.

### OUT

- Bubblewrap support for `--with-genie` or parity with its host-side agent
  discovery behavior.
- Automatic enablement based on `.genie/`, host `PATH`, or detected host
  installations.
- Mirroring `~/.genie`, `~/.codex`, `~/.claude`, arbitrary personal skills, or
  an entire host plugin cache into the guest.
- A general framework registry, provisioning protocol, package manager,
  manifest format, trust database, daemon, or background updater.
- Custom Microsandbox images, image variants, kernel/root-filesystem machinery,
  or replacement of the configurable off-the-shelf digest-pinned image.
- Silent Genie binary updates, dev/homolog channel selection, local-checkout
  injection, or offline package mirroring.
- Changing credential projection, project write access, network defaults, or
  existing Codex/Claude package pinning.

## Approach

Add one optional boolean to the existing CLI/config document and carry it into
`MicrosandboxPlan`. Include the boolean and a small constant recipe revision in
the identity document. The revision changes only when LibreSBX changes an
incompatible provisioning contract; ordinary reconnects retain the same guest.
Dry-run reports that Genie will be ensured but performs no probe, fetch, or
mutation.

After `_ensure_agent`, a concrete `_ensure_genie` step runs only when enabled.
If `/root/.local/bin/genie --version` fails, fixed argv-based guest commands
download a LibreSBX-pinned, immutable revision of the official installer to a
fixed temporary path, return its SHA-256 for comparison with a LibreSBX package
constant, and execute it only after the comparison succeeds. The installer
continues to verify the resolved stable release through its upstream
attestation/cosign flow and receives the allowlisted `codex`, `claude`, or
`none` integration mode according to the canonical agent detected by the
existing plan. The install therefore performs the documented equivalent of
`genie install --integrations codex|claude|none`. The install command runs from
`/root` through a minimal fixed guest environment with a known `HOME` and
`PATH`; `INSECURE`, `GENIE_CHANNEL`, `GENIE_HOME`, and other inherited installer
controls are absent. The installer's own final version check is authoritative;
LibreSBX then probes and reports the installed version. No user-shaped value is
interpolated into shell text.

If Genie is already present, LibreSBX invokes
`genie --no-interactive update --sync-only` under the same fixed guest
environment. This reconciles the selected client's plugin, skills, and optional
roles from the installed Genie payload without fetching or installing a newer
Genie binary. The pre/post version must be identical. Any nonzero result or
version change is an infrastructure failure and the workload does not start.

Provisioning is per complete plan identity, not merely per repository. Codex,
Claude, non-agent, CPU/memory, bind, network, and other identity variants can
each incur their own first install. A direct `sbx --with-genie genie update`
would target the non-agent identity, not an existing Codex or Claude guest.
Documentation therefore gives a target-specific flow: obtain the managed name
from `sbx --with-genie --dry-run codex` (or `claude`), then run the explicit
update through `msb exec <name> -- /root/.local/bin/genie update -y`.
`--no-genie` selects a separate disabled identity; it does not uninstall from
an enabled guest. An in-guest uninstall is repaired on the next enabled launch,
while `msb rm <name>` removes that guest and its persistent Genie state.

The effective backend/Genie combination is validated before `--save` or any
runtime acquisition. Effective Genie enablement with bubblewrap fails with an
actionable message such as “Genie provisioning requires KVM; remove
`--no-kvm` or add `--no-genie`.” A CLI `--no-genie` may override a persisted
`with-genie` directive and makes bubblewrap valid; `--with-genie --no-kvm
--save` is rejected without modifying `.libresbx`.

Repository-local standalone skills remain repository files under the client's
normal project convention and need no projection feature because the working
tree is already a live mount. Personal host skills are a distinct future
problem: selecting individual sources, mapping client-specific destinations,
and resolving collisions would require a separate user story and threat model.

Alternatives rejected:

- **Read-only host-home projection:** fast, but leaks mutable internal layouts,
  risks credentials and unrelated code, uses the wrong guest-home paths, and
  becomes stale because private copies are created only on first boot.
- **Prebuilt image variants:** reproducible, but violates the thin-adapter
  boundary and creates image-building and release infrastructure for one tool.
- **Automatic `.genie/` detection:** removes a flag but lets repository content
  silently trigger third-party network installation; explicit policy is safer.
- **Generic tool manifests/recipes:** premature with one requested framework;
  add another concrete integration first and extract only the proven common
  contract.

## Simplicity Case

- **Simplest complete design:** one opt-in boolean and one concrete provisioning
  step beside the existing agent bootstrap, using Genie's supported installer
  and reconciliation commands inside the already persistent guest.
- **Added machinery:** a recipe revision is justified by the existing managed
  sandbox identity contract; an immutable installer revision plus checksum is
  justified because executing mutable network-fetched shell before the workload
  crosses the project's supply-chain trust boundary.
- **Deferred until measured:** create a shared framework interface only after a
  second framework is requested; add personal host-skill import only after a
  concrete need defines selection and collision rules; add offline artifacts
  only when a user must bootstrap without network.
- **Complexity removed:** no host-state synchronization, installer marker file,
  package registry, image variant, daemon, retry state machine, background
  update, or custom recovery flow.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Explicit `--with-genie`/`--no-genie` plus `with-genie` config | Makes installation optional and persistable without treating repository contents or host state as consent. |
| 2 | KVM/Microsandbox only | This is the persistent guest that lacks host tooling; bubblewrap has different host-projection semantics. |
| 3 | Enabled state and recipe revision enter the sandbox identity | Prevents enabled/disabled state leakage and gives incompatible recipe changes a clean replacement path. |
| 4 | Guest-native supported installer, not host copying | Lets Genie configure the actual guest client/home and avoids exposing unrelated host internals. |
| 5 | Immutable installer script plus upstream provenance verification | Bounds network/mirror substitution without reimplementing Genie's artifact-verification system; the authorized publisher remains explicitly trusted. |
| 6 | Install once; local integration sync on reconnect; no auto-update | Satisfies no-manual-repeat setup while preserving user control over binary upgrades. |
| 7 | One concrete Genie integration | Avoids a speculative registry/protocol before a second framework proves a shared abstraction. |
| 8 | Repository-local skills use the existing live project mount | They already reach the guest through standard client conventions; another copy/sync path would duplicate state. |

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Network or mirror substitution supplies an unauthorized installer or release | High | Pin and checksum the audited installer revision, preserve upstream attestation/cosign verification, use a fixed environment, forbid insecure bypass, and fail closed. |
| 2 | An authorized Genie publisher or release-workflow compromise ships malicious but validly attested code | High | Explicitly accept only on user opt-in and document that enabling Genie adds its publisher/release workflow to the trusted computing base with project-write and mounted subscription-credential-read capability. Provenance authenticates this producer; it does not make that producer harmless. |
| 3 | Genie integration layout changes | Medium | Delegate layout ownership to Genie's installer/sync commands, pin the installer contract, and cover one gated real-guest smoke test. |
| 4 | Reconnect silently retains incomplete integration | High | Run local integration-only synchronization before every enabled workload and fail on nonzero exit. |
| 5 | Full sync unexpectedly updates the binary | High | Invoke only the documented sync-only mode and assert the pre/post version is unchanged in tests. |
| 6 | Host/config environment selects insecure mode, another channel/home, or a shadowed executable | High | Use a minimal fixed guest environment and fixed `/root` workdir; clear installer controls; use absolute paths and allowlisted argv; test hostile inherited values. |
| 7 | Config enables Genie for non-agent commands | Low | Install the CLI with no client integration and state that this is a distinct non-agent guest, not a route into Codex/Claude guest state. |
| 8 | First setup is slow, repeats for identity variants, or lacks dependencies | Medium | Explain identity-scoped persistence, show the target name in dry-run, reuse current progress reporting, validate required tools before fetch, and provide an actionable failure. |
| 9 | Users expect personal host skills to appear | Medium | Document exact project conventions and the explicit exclusion; collect a concrete import/collision user story before adding host projections. |
| 10 | Mutable stable manifest selects different or older validly attested releases across new guests | Medium | Accept first-install non-reproducibility and rollback exposure, report the resolved version, and never silently upgrade an existing guest. Pin an exact upstream-supported release in a new wish if users require cross-machine repeatability or rollback evidence appears. |

Assumptions: first setup may use public network access; the off-the-shelf Node
image continues to support the official Linux installer prerequisites or fails
with a clear diagnostic; the user wants explicit project/CLI policy rather than
automatic host mirroring; and repository-local client skill conventions remain
the preferred way to share standalone project skills.

## Success Criteria

- [ ] `--with-genie` and `--no-genie` follow current CLI-over-config precedence;
  `--save` adds or removes `with-genie` without disturbing unrelated lines.
- [ ] The KVM plan identity differs only as intended when Genie enablement or
  its provisioning recipe revision changes, and managed-sandbox ownership
  checks remain unchanged.
- [ ] An enabled first use installs Genie through the immutable checksummed
  official installer, preserves upstream provenance verification, selects the
  correct client integration, probes the installed version, and starts the
  workload only after success.
- [ ] An enabled reconnect does not redownload or reinstall Genie; it performs
  noninteractive integration-only sync, proves the binary version is unchanged,
  and then starts the workload.
- [ ] Any script checksum, installer, provenance verification, probe, or sync
  failure becomes an actionable infrastructure failure before workload exec;
  LibreSBX never retries insecurely, falls back to another backend, or runs the
  command directly on the host.
- [ ] Provisioning uses fixed absolute executables, a fixed `/root` workdir, a
  minimal guest environment, and allowlisted argv; hostile host/config values
  cannot select `INSECURE`, another channel/home, or a shadowed executable.
- [ ] Dry-run uses conditional wording such as `ensure-genie-if-missing` and
  `sync-genie-after-ensure`, and includes the target sandbox, integration mode,
  immutable installer revision/checksum, and exec intent without fetching,
  probing, mutating, or exposing environment/credential values.
- [ ] Disabled KVM behavior and all current agent bootstrap/authentication
  behavior remain unchanged; effective enablement with bubblewrap is rejected
  before save/acquisition, while `--no-genie` can override persisted enablement
  and retain valid bubblewrap behavior.
- [ ] Unit and contract tests fake all process/network boundaries and prove
  command ordering, first-use versus reconnect behavior, agent/none integration
  selection, config save/override semantics, identity separation, failure
  propagation, version stability, and absence of broad host-home projections.
- [ ] A separately gated Microsandbox smoke test validates one real Codex or
  Claude guest can see both `genie --version` and the selected integration after
  first install and reconnect.
- [ ] README, help, and man page explain opt-in behavior, first-use network and
  identity-scoped repetition, authorized-publisher trust cost, target-specific
  update command, `--no-genie` versus `msb rm` removal semantics, and the
  personal-skill exclusion. They name `.agents/skills/` for repository Codex
  skills and `.claude/skills/` for repository Claude skills, and distinguish
  those from Genie-managed guest user-tier/plugin assets.
- [ ] No framework registry/protocol, package builder, custom image, daemon,
  background updater, host trust database, or generic recovery machinery is
  introduced.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `6b36efa7d9c1eb17fcbe4adc60bf6eadc1e15a1da3629e0485348d607a739720`
- **Reviewer:** /root/tooling_injection_design_review
- **Reviewed at:** 2026-07-17T05:23:48.000Z
<!-- genie-design-review:end -->
