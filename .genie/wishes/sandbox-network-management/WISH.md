# Wish: Sandbox Network Policy and Port Publishing

| Field | Value |
|-------|-------|
| **Status** | APPROVED |
| **Slug** | `sandbox-network-management` |
| **Date** | 2026-07-26 |
| **Author** | Codex |
| **Appetite** | large |
| **Branch** | `wish/sandbox-network-management` |
| **Repos touched** | libresbx |
| **Design** | _No brainstorm — direct wish_ |

## Problem

LibreSBX cannot currently express an allowlist or explicit host-to-guest port
mapping before an untrusted sandbox workload starts, even though its installed
Microsandbox provider can enforce both at VM creation.

## Direct-Wish Rationale

The user supplied the target Docker SBX policy, ports, and TUI workflows and
explicitly chose not to modify Microsandbox for live mutation or complete
access logging. Read-only inspection confirmed the remaining adapter contract:
Microsandbox 0.6.6 exposes creation-time policy/port flags and structured
network inspection, while `msb modify --help` exposes no network or port
mutation. The simplest in-repository design is therefore decidable without a
separate brainstorm: expose those public creation-time primitives, persist them
in the existing config hierarchy, and state the existing-runtime boundary.

## Summary

LibreSBX will expose Microsandbox 0.6.6's native creation-time network policy
and port-publishing primitives through run options, the existing global/project
configuration hierarchy, and focused `sbx policy` and `sbx ports` commands.
Users can prepare a deny-by-default sandbox before untrusted code runs, inspect
the desired and active configuration, and publish only explicit host ports
without LibreSBX implementing a proxy, packet filter, or background service.

## Scope

### IN

- Require Microsandbox 0.6.6 or newer for its native `--net-default*`,
  `--net-rule`, `--port`, and structured `inspect --format json` network
  configuration. Record this as an intentional incompatible minimum increase
  from 0.5.3 for all LibreSBX commands; do not add a fallback path.
- Add repeatable run options `--net-rule RULE` and `-p/--port SPEC`, plus
  `--net-default-egress {allow,deny}` and
  `--net-default-ingress {allow,deny}`. Preserve `--no-net` as Microsandbox's
  deny-by-default shorthand, allow it with narrow allow rules, and reject every
  simultaneous explicit default in the same config/CLI layer as redundant or
  contradictory.
- Persist the same settings through `--save` in the existing global/project
  config format. Normalize each layer before merging (`no-net` becomes two deny
  defaults), merge rules in global-then-project-then-command-line order, and
  merge semantic defaults by existing CLI-over-project-over-global precedence.
  Pass the effective values through `MicrosandboxPlan.create_argv()` to
  `msb create`.
- Add `sbx policy` list/default/add/remove commands for global or project
  desired state, with stable one-based rule numbers in each rendered snapshot,
  JSON output, and an active-runtime inspection mode backed by `msb inspect`.
- Add `sbx ports` list/add/remove commands for global or project desired
  state, with JSON output and an active-runtime inspection mode. Require the
  provider's explicit `HOST_PORT:GUEST_PORT[/udp]` or
  `BIND_ADDR:HOST_PORT:GUEST_PORT[/udp]` syntax (TCP has no suffix) and default
  omitted bind addresses to host loopback through Microsandbox.
- State after every config mutation whether a selected existing sandbox is
  unchanged and that `sbx --new` is required to instantiate the new desired
  policy or port set.
- Cover parsing, config layering, provider argument translation, inspection,
  dry-run output, help, README, man page, and installed-package behavior.

### OUT

- Live mutation of the policy or published ports of an already-created
  sandbox; Microsandbox 0.6.6 exposes these settings only at creation time.
- A host-access audit log, allowed-host history, hit counters, or a Network Log
  view; the current provider has no complete stable event source for these.
- A LibreSBX network proxy, DNS server, firewall engine, daemon, packet
  capture, eBPF collector, or parser of Microsandbox's private runtime logs.
- Docker SBX policy profiles, organization governance, remote policy sources,
  filesystem rules, ephemeral host-port allocation, or non-loopback publishing
  without an explicit bind address.
- A LibreSBX package version bump; release work owns version changes.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Delegate enforcement and forwarding to Microsandbox 0.6.6. | It is the project's off-the-shelf KVM runtime and already enforces rules outside the untrusted guest. Reimplementing those mechanisms would violate the thin-adapter boundary. |
| 2 | Treat policy and ports as creation-time desired configuration. | The installed provider cannot change them live. Honest pending-state UX is smaller and safer than recreating a sandbox implicitly or maintaining a second forwarding process. |
| 3 | Preserve today's behavior when no new directive is configured. | Existing users should not acquire an accidental deny-all policy or a new published listener. Restriction remains explicit. |
| 4 | Reuse the existing global/project config files. | Host-controlled config is trusted state in the project threat model; a new policy database or profile store is unnecessary. |
| 5 | Mirror only Microsandbox's public rule and port grammar, including first-match rule order. | This keeps dry-run/config errors clear while leaving network decision semantics and final validation with the provider. Global rules precede project rules; a project may replace a default but not reorder the global baseline. |
| 6 | Bind published ports to loopback unless the user writes a bind address. | Local-only publishing is the safe useful default; broader host exposure remains an explicit capability. |
| 7 | Raise the single supported Microsandbox minimum to 0.6.6. | Conditional legacy behavior would complicate every public command. LibreSBX is pre-1.0, and the requested provider-native features establish a concrete new baseline. |
| 8 | Keep four network-state views distinct. | Global inputs and project inputs produce one merged effective desired state; only that effective state is compared with the selected sandbox's effective active state. Missing trusted project context or provider inspection yields “comparison unavailable,” never an inferred match. |

## CLI Contract

Run/config options retain the existing “options before `run`” grammar:

```text
sbx [--no-net]
    [--net-default-egress allow|deny]
    [--net-default-ingress allow|deny]
    [--net-rule RULE]...
    [-p|--port SPEC]...
    [--save] [DIRECTORY] [COMMAND...]
```

`--no-net` is accepted with `--net-rule` and rejected with either explicit
default in the same layer. Normalize it to two deny defaults before layering,
so a higher-precedence project or command-line layer overrides lower defaults
without a false conflict. With no effective policy directive, emit no provider
policy flags. Once any rule/default directive exists, resolve an unset egress
default to deny and an unset ingress default to allow, and emit both resolved
provider default flags so desired state, admission classification, and active
inspection cannot diverge. Exact duplicate rules or ports in the same effective
configuration are collapsed at their first position; listener conflicts with
different destinations are errors.

After normalized layer merge, classify outbound connectivity from the
effective egress policy rather than its spelling. With no effective policy
directive, use a distinct `provider-default` classification: retain
Microsandbox's untouched public-internet baseline and today's agent/secret
behavior. Once any rule/default directive exists, an unset egress default
resolves to an explicit emitted deny without synthesizing the untouched
baseline's implicit public/DNS allows. For that explicit-policy path, `offline`
means default-deny with no egress-capable allow rule, `restricted-online` means
default-deny with at least one egress-capable allow rule, and `online` means
default-allow.
Both-direction rules are egress-capable. Agent admission and
destination-scoped secret forwarding use this classification; Microsandbox
remains the only authority on whether any particular endpoint is reachable.

Policy management uses these exact forms:

```text
sbx policy ls [--global | --project DIRECTORY | --sandbox SELECTOR] [--json]
sbx policy default DIRECTION ACTION [--global | --project DIRECTORY]
sbx policy add RULE [--global | --project DIRECTORY]
sbx policy rm RULE_NUMBER [--global | --project DIRECTORY]
```

`DIRECTION` is `egress` or `ingress`; `ACTION` is `allow`, `deny`, or `unset`.
Mutation/list scope defaults to `--project .`. `--sandbox` is mutually
exclusive with writable scopes and is read-only active inspection. Desired
state listing and mutation do not discover or invoke Microsandbox. Active
inspection does.

Parse comma-separated provider rule lists into atomic canonical rule-token
rows before merge, numbering, JSON rendering, or active comparison. A
`--project` snapshot includes inherited global rows followed by project rows
and identifies each row's owner. Removal may delete only a row owned by the
selected writable scope. Attempting to remove inherited row `N` fails with
`rule N is inherited from global scope; use --global to remove it.` Global
snapshots contain only global rows.

Port management uses these exact forms:

```text
sbx ports ls [--global | --project DIRECTORY | --sandbox SELECTOR] [--json]
sbx ports add SPEC [--global | --project DIRECTORY]
sbx ports rm PORT_NUMBER [--global | --project DIRECTORY]
```

Its scope and provider-discovery behavior match `sbx policy`. Mutations say
“saved desired configuration; existing sandboxes are unchanged; use
`sbx --new` to apply it.” Project port snapshots use the same owner-aware
numbering contract; removing an inherited row fails with
`port N is inherited from global scope; use --global to remove it.`

Desired policy JSON is one object with `scope`, nullable `default_egress` and
`default_ingress`, and ordered `rules`; every rule has `number`, canonical
`rule`, and `source` (`global` or `project`). Desired port JSON is one object
with `scope` and ordered `ports`; every port has `number`, canonical `spec`,
and `source`. Active JSON has `sandbox`, `enabled`, provider-reported defaults,
ordered rules or ports, and `comparison` (`match`, `pending`, or
`unavailable`). Human output presents the same fields without ANSI when stdout
is not a TTY.

## Simplicity Case

- **Simplest complete design:** Extend the immutable run plan and the existing
  layered text configuration with native Microsandbox policy and port values,
  add small config-oriented management commands, and render the active
  provider configuration from bounded `msb inspect` JSON. A changed config
  applies only to a newly created sandbox.
- **Added machinery:** One `networking.py` module owns typed rule/port values,
  single-line validation, deterministic config operations, and bounded display
  normalization. It exists because both the ordinary CLI and the later TUI
  need one interpretation of the public provider grammar.
- **Deferred until measured:** Live mutation and complete access logging become
  eligible only when a released Microsandbox version exposes stable public
  operations/events for them. Ephemeral host ports become eligible only when
  Microsandbox allocates and reports them natively.
- **Complexity removed:** No proxy, resolver, firewall, daemon, packet capture,
  audit database, policy profile engine, rule UUIDs, recovery protocol,
  automatic sandbox replacement, or parsing of provider-private log text.

## Dependencies

**depends-on:** none
**blocks:** sandbox-management-tui

## Success Criteria

- [ ] With no new network or port settings, generated provider arguments and
  reuse behavior are unchanged from the current release after satisfying the
  intentional new Microsandbox 0.6.6 minimum.
- [ ] A deny-by-default project with explicit allowed destinations generates
  ordered `--net-default-egress deny` and repeatable `--net-rule` arguments
  before the first guest workload runs.
- [ ] `--no-net` maps to deny-by-default, may be combined with narrow allow
  rules as Microsandbox documents, and locally rejects every simultaneous
  explicit default in the same layer as redundant or contradictory.
- [ ] Post-merge connectivity classification is spelling-independent:
  equivalent `--no-net` and explicit egress-deny allowlists produce the same
  `offline` or `restricted-online` agent-admission and secret-forwarding
  behavior.
- [ ] Each layer normalizes before existing CLI-over-project-over-global
  precedence is applied; higher-layer semantic defaults override lower-layer
  `--no-net` or explicit defaults without cross-layer conflict.
- [ ] An untouched policy is classified `provider-default` and preserves the
  provider's agent-capable public-internet baseline; an unset egress default
  on every explicit-policy path resolves to an emitted deny with only the
  user-supplied egress-capable allows. Tests cover untouched, rule-only, and
  ingress-only configurations.
- [ ] Global rules precede project rules under provider first-match semantics;
  project defaults replace configured global defaults; policy/port directives
  save without losing unrelated config and reject malformed or multiline
  values before invoking Microsandbox.
- [ ] `sbx policy` and `sbx ports` support human and JSON desired-state output,
  exact add/remove mutations, global/project scope, and active configuration
  inspection without claiming that an existing sandbox was changed.
- [ ] Comma-separated rules are normalized to atomic numbered rows; project
  snapshots identify inherited owners; removal affects only the selected
  owning scope and returns the exact inherited-row diagnostics above.
- [ ] Port publishing defaults to loopback, preserves explicit IPv4/IPv6 bind
  addresses and TCP/UDP protocol, rejects zero/out-of-range/ambiguous specs,
  and never silently binds all interfaces.
- [ ] Provider inspection is bounded, schema-checked, and rendered as inert
  terminal text even when strings originate from guest-influenced state.
- [ ] Global inputs, project inputs, effective desired state, and effective
  active state remain distinct; comparisons use only the two effective states
  and report unavailable without a trusted selected-sandbox project label or
  valid provider inspection.
- [ ] Effective `offline` policy rejects built-in agent launches and omits
  destination-scoped API-key forwarding. Effective `restricted-online` or
  `online` policy permits agent launch and destination-scoped secret
  forwarding; the provider policy—not LibreSBX host guessing—decides whether
  required agent endpoints are reachable.
- [ ] Help, README, man page, dry-run output, tests, and package metadata agree
  on the Microsandbox 0.6.6 minimum and the creation-time-only boundary.
- [ ] No feature, fix, test, documentation, or packaging change in this wish
  changes `[project].version`.

## Execution Strategy

### Wave 1 (sequential)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 1 | engineer | 4 — CLI routing (+2), stateful config mutation (+2) | `engineer-complex` / high | Add typed network policy/config behavior and the policy management surface. |

### Wave 2 (after Wave 1)

| Group | Agent | Complexity | Model | Description |
|-------|-------|------------|-------|-------------|
| 2 | engineer | 4 — CLI routing (+2), stateful config mutation (+2) | `engineer-complex` / high | Add port publishing, active inspection, documentation, and aggregate validation. |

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

### Group 1: Add creation-time network policy management

**Goal:** Let users persist, inspect, and instantiate restrictive native
Microsandbox policies before untrusted guest code executes.

**Deliverables:**
1. Add typed default/rule values and public-grammar validation in
   `src/libresbx/networking.py`, then extend `ConfigDocument`,
   `ConfigAmendment`, and `ConfigStore` with ordered global/project network
   directives that preserve unrelated config lines.
2. Add the four run options and map the effective policy onto the immutable
   `MicrosandboxPlan`, identity representation, dry run, and provider creation
   argv. Raise the provider minimum to 0.6.6 with exact discovery diagnostics.
3. Add the exact `sbx policy` CLI/JSON contract above, including snapshot-local
   rule numbers, four distinct state views, explicit scope, and the
   creation-time-only notice.
4. Add focused unit/contract tests and update relevant help text without
   changing the package version.

**Acceptance Criteria:**
- [ ] Unit tests cover every default/rule grammar branch, conflicting
  `--no-net` combinations, cross-layer overrides, global/project/CLI ordering,
  atomic comma-list normalization, inherited-row rejection, duplicate
  handling, snapshot-local removal, and config round trips.
- [ ] Backend tests prove exact provider argv ordering, identity changes for
  different desired policies, unchanged default argv, explicit resolved
  defaults for rule-only and ingress-only policy, dry-run fidelity, and
  rejection of Microsandbox versions older than 0.6.6.
- [ ] CLI contract tests prove human/JSON listing and active inspection,
  bounded malformed provider JSON failure, explicit next-sandbox notices, and
  no provider mutation of existing sandboxes.
- [ ] Agent contract tests prove the untouched provider-default behavior,
  legacy offline rejection/secret omission, unset-default rule behavior, and
  spelling-independent restricted-online allowlists without host-side endpoint
  inference.
- [ ] Existing no-network, save, selection, and compatibility suites remain
  green.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest \
  tests/unit/test_networking.py tests/unit/test_config.py \
  tests/unit/test_microsandbox_backend.py tests/unit/test_sbx_compat.py \
  tests/test_cli.py tests/test_cli_contract.py -q -ra
```

**depends-on:** none

---

### Group 2: Add creation-time port publishing and finish the public contract

**Goal:** Let users persist, inspect, and instantiate explicit host-to-guest
port mappings through Microsandbox's native publisher.

**Deliverables:**
1. Add typed port parsing and canonical formatting to `networking.py`, extend
   run/config handling with repeatable `-p/--port`, and map effective ports to
   provider creation argv and identity.
2. Add the exact `sbx ports` desired-state list/add/remove and active-inspection
   contract above with table/JSON output and an explicit next-sandbox notice
   after changes.
3. Add focused tests for address families, protocols, conflicts, config
   layering, provider inspection, output sanitization, and unchanged defaults.
4. Update `README.md`, `sbx.1`, CLI help, installed-package expectations, and
   architecture/dependency assertions. Do not change `[project].version`.

**Acceptance Criteria:**
- [ ] Parser tests cover loopback-default, explicit IPv4/IPv6 bind addresses,
  TCP/UDP, boundary ports, duplicate/conflicting listeners, and all invalid
  forms without opening a socket.
- [ ] Backend and dry-run tests prove exact `--port` argv, stable canonical
  identity, and no port arguments when unconfigured.
- [ ] CLI contract tests prove desired and active human/JSON output,
  add/remove config updates, explicit next-sandbox messaging, and no
  live provider mutation or automatic sandbox replacement.
- [ ] Documentation gives runnable deny-by-default and local web-server
  examples, identifies the 0.6.6 minimum, and plainly states that existing
  sandboxes retain their creation-time network configuration.
- [ ] The full repository test suite passes without a package version change.

**Validation:**
```bash
env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" \
  python3 -m pytest tests/ -q -ra
```

**depends-on:** Group 1

---

## QA Criteria

_What must be verified on dev after merge. The QA agent tests each criterion._

- [ ] On a KVM-capable development host with Microsandbox 0.6.6, a fresh
  deny-by-default sandbox reaches an allowed test destination and cannot reach
  a denied destination or private/metadata target.
- [ ] A service listening in a fresh sandbox is reachable only through the
  explicitly published loopback port; an unconfigured port and non-loopback
  host interface are not exposed.
- [ ] Editing policy or ports while a matching sandbox already exists leaves
  that sandbox unchanged, reports the pending state, and `sbx --new` creates a
  sandbox with the desired configuration.
- [ ] Existing default, `--no-net`, Git isolation, lifecycle, and host-agent
  flows behave as before when no policy or port directive is configured.

---

## Assumptions / Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Microsandbox changes its public rule or port grammar. | Medium | Pin the minimum to 0.6.6, test exact argv and inspect schema, and fail clearly rather than reinterpret unknown forms. |
| Existing installations still use Microsandbox 0.5.x. | Medium | Treat 0.6.6 as the new project-wide minimum, emit the exact upgrade diagnostic, update installation docs, and add no pre-1.0 fallback path. |
| Users assume a saved change altered an existing sandbox. | High | Every mutation prints the existing-runtime boundary; desired and active views are visibly separate in CLI and TUI. |
| A broad bind exposes a guest service to the LAN. | High | Default to provider loopback behavior, require an explicit bind address, and display non-loopback mappings prominently. |
| Provider/guest-influenced inspection text targets the terminal. | Medium | Bound JSON reads, validate types, disable markup, and sanitize control characters before display. |

---

## Review Results

_The read-only reviewer returns evidence; the invoking orchestrator appends a timestamped block here after plan, execution, and PR reviews._

### Plan review — 2026-07-26T11:31:03Z

- **Target commit:** `83a9675e7892f1f7e28d4302076a1979a6086708`
- **Artifact SHA-256:** `d7d930b8d8f555c40c08ec926e707eafebbf86ee94c661e4c02874a354f17e57`
- **Verdict:** SHIP
- **Evidence:** Active-wish lint passed for all seven files; local Microsandbox
  0.6.6 capability checks confirmed creation-time policy, ports, and structured
  inspection but no live mutation; untouched, rule-only, ingress-only,
  cross-layer, exact-argv, active-inspection, and scope boundaries are
  execution-ready with no blocking gaps.

---

## Files to Create/Modify

```
src/libresbx/networking.py
src/libresbx/config.py
src/libresbx/models.py
src/libresbx/cli.py
src/libresbx/sbx_compat.py
src/libresbx/microsandbox_backend.py
tests/unit/test_networking.py
tests/unit/test_config.py
tests/unit/test_sbx_compat.py
tests/unit/test_microsandbox_backend.py
tests/test_cli.py
tests/test_cli_contract.py
tests/test_docs.py
tests/test_dry_run.py
tests/test_architecture.py
tests/test_packaging.py
README.md
sbx.1
```
