# Design: Cloudflare remote sandbox provider

| Field | Value |
|-------|-------|
| **Slug** | `cloudflare-sandbox-backend` |
| **Date** | 2026-07-28 |
| **WRS** | 100/100 |

## Problem

LibreSBX currently requires a local Linux x86-64 host with `/dev/kvm` and
Microsandbox. Users need an explicit Cloudflare-hosted option that preserves
the ordinary launch, terminal, persistence, and management experience where
the remote platform has equivalent primitives. A Cloudflare failure must never
fall back to local execution.

## Scope

### IN

- Add explicit `local` and `cloudflare` providers behind one
  provider-neutral application lifecycle; local remains the default.
- Select a provider with `--provider local|cloudflare` or host-owned
  project/global configuration while preserving ordinary `run`, `ls`, `exec`,
  `sync`, `stop`, `rm`, `cp`, selector, dry-run, terminal, and exit-status
  concepts.
- Add a version-pinned, user-deployed gateway that adapts Cloudflare's official
  Sandbox SDK and base image.
- Use authenticated HTTPS/WSS, exact capability preflight, bounded parsing,
  secret redaction, and fail-closed provider selection.
- Support isolated Git workspaces without a public remote, including one
  bounded RPC-streamed import, the existing committed-Git return semantics, and
  provider-authoritative inventory.
- Preserve one current workspace across Cloudflare sleep/recreation with the
  Sandbox SDK's R2 backup/restore primitive.
- Map noninteractive execution to streamed results, interactive execution to
  SDK PTY WebSockets, and `--no-net` to provider-native egress denial.
- Implement API-key isolation for the built-in Codex and Claude templates with
  deployment-owned Worker secrets and exact outbound interception; configuring
  either deployment secret remains optional.
- Add deterministic fake-gateway coverage, opt-in real Cloudflare lifecycle
  coverage, deployment documentation, a support matrix, and cost/retention/
  trust guidance.

### OUT

- Automatic migration or reuse of local sandboxes and automatic local fallback
  after any Cloudflare failure.
- Live writable binds, `--disable-git-isolation`, and non-Git live directory
  semantics.
- Host OAuth projection or refresh, arbitrary dynamic host credentials,
  the enhanced host image/file paste helper, advanced destination allowlists, and public
  ports/tunnels. These are follow-ups after their own boundaries settle.
- Per-sandbox CPU/memory sizing, multiple instance-class routing, dynamic
  guest-selected images, `FROM`, or a guest Dockerfile/image builder.
- Raw Containers orchestration, a custom VMM, Kubernetes, a generic remote
  execution protocol, a multi-cloud controller, or a hosted LibreSBX service.
- Warm pools, snapshot history, background reconciliation, a cleanup daemon,
  a general operation journal, or automatic workload replay.
- Persisting gateway or provider credentials in guest state/R2, or exposing
  intercepted secrets to the guest.
- A package version bump outside explicit release work.

## Approach

Introduce a deep provider-neutral application boundary rather than emulating
`msb`. `sbx_compat` classifies public syntax into the minimum normalized
requests needed by the current local provider and the new Cloudflare provider.
A `SandboxApplication` owns workspace planning, provider selection,
selector/reuse rules, active-workload admission, template policy,
synchronization ordering, autostop, failure precedence, and presentation.
Providers implement inventory, inspect, acquire/reuse, execute, open-terminal,
copy, stop, and remove and return normalized identity, command, lifecycle, and
durability results.

Dependency direction is `cli/sbx_compat → application → provider contract`.
The local and Cloudflare adapters import the contract but never the CLI or each
other. Only the local adapter compiles normalized input to `MicrosandboxPlan`,
constructs `MicrosandboxSession`, invokes `msb`, and supplies the `msb` Git
transport. The shared Git exchange consumes bounded provider-neutral
exec/file transport. Provider choice occurs before Microsandbox discovery, so
a Cloudflare error has no path to local acquisition.

The Cloudflare adapter hides HTTPS streaming and PTY WebSocket details behind
normalized results. It speaks one narrow LibreSBX gateway contract to a
user-deployed Worker. The gateway delegates isolation, files, processes, PTYs,
outbound policy, and backup creation/restoration to Cloudflare's official
Sandbox SDK. It adds only authenticated capability reporting, a single-tenant
sandbox catalog, one current backup pointer, and an active-workload lease. One
gateway deployment and Bearer key is one v1 tenant.

### Minimal gateway state and lifecycle

One Coordinator Durable Object is the authoritative catalog and serializer at
the expected single-user scale. A sandbox record contains:

- LibreSBX name and workspace identity;
- Cloudflare sandbox ID and creation time;
- the deployment-fixed instance class and lifecycle state;
- current backup handle, monotonically increasing revision, and expiry; and
- an optional active-workload lease containing kind, provider session/process
  ID, starting revision, start time, and deadline.

Every mutating request supplies the revision returned by its preceding inspect
or acquire. A stale revision is rejected before mutation. The client never
automatically retries a workload mutation after an uncertain response.
Concurrent mutations are rejected as busy. The active-workload lease begins
before command or PTY start and ends only after the remote process exits and
its durability boundary completes; a dropped PTY connection is not process
exit. Ordinary stop/remove refuses an active workload, while explicit force
terminates the provider process, observes its terminal state, then continues.

Later inspect, execute, stop, or remove calls reconcile a surviving lease by
querying its recorded SDK process. A live process remains busy. A terminal
process completes or reports the backup boundary against the lease's starting
revision before the lease clears. Unknown provider status remains uncertain
and force-only. A deadline is diagnostic and never clears a lease by itself.
This bounded reconciliation is specific to the one active workload; it does
not retain request history or replay a command.

After a completed workspace mutation, the gateway first confirms that the
recorded foreground process and its SDK-tracked process group are terminal,
then creates a new R2 backup and compare-and-swaps the current pointer from the
inspected revision. A still-running descendant leaves the workload busy until
it exits or explicit force terminates the process group. This prevents a
known writer from racing the backup; the documented SDK guarantee remains
limited to completed writes, and unmanaged/detached writers are unsupported.
The gateway reports durable success only after publication. If it fails before
publication, the prior backup remains current and the new snapshot is an
orphan bounded by R2 lifecycle. If it fails after publication but before the
response, inventory reveals the new revision; because the command result may
be lost, the client reports uncertainty and tells the user to inspect rather
than replaying the command.

Stop snapshots and destroys the active container but keeps the catalog record.
Remove refuses an active workload unless forced, destroys the container,
deletes the current backup's two documented objects, and deletes the catalog
record only after both deletions succeed. If deletion is partial, the record
stays in a minimal `deleting` state with the exact backup handle; repeating
`rm` retries those deletions. There is no general recovery command, operation
history, phased mutation journal, or cleanup queue.

The deployment requires `LIBRESBX_BACKUP_TTL_SECONDS`. The gateway passes that
TTL when creating each backup and exposes the resulting expiry. Its dedicated
R2 bucket uses bucket-scoped credentials and a lifecycle rule longer than the
configured TTL. The SDK's restore TTL prevents use after expiry but does not
delete objects, so the lifecycle rule bounds abandoned data. Superseded backup
cleanup deletes the publicly documented
`backups/{backupId}/data.sqsh` and `backups/{backupId}/meta.json` keys.
Cleanup failure is a warning; the new backup remains current and the orphan is
bounded by lifecycle.

### Workspace and process transport

For initial import, the trusted host creates one conventional bounded tar
stream and the gateway writes it through Sandbox SDK RPC streaming before
extracting it in a fresh guest staging directory. Extraction rejects absolute,
parent, NUL, duplicate, hardlink, device/FIFO, unsupported/sparse,
excessive-entry, oversized-entry, and expansion-over-limit archives and never
follows a pre-existing or newly created symlink while materializing later
entries. Git symbolic-link entries are preserved as symlinks, including their
target text, because the archive originates on the trusted host and extraction
occurs only inside the untrusted guest; they are not dereferenced.

For guest-to-host Git exchange, the gateway streams one bounded Git bundle into
a private host staging file; it is never extracted into the host workspace.
Trusted host Git applies the existing object/ref validation,
`fetch.fsckObjects`, `transfer.fsckObjects`, exact refspec, and atomic
owned-ref update semantics. RPC streaming removes the earlier bridge
transport's 32 MiB file limit, so no chunk protocol is introduced.

Interactive sessions relay raw binary PTY frames and resize controls without
interpreting terminal bytes. Noninteractive sessions stream stdout/stderr and
return the provider-observable exit code. Local execution retains current
signal provenance; Cloudflare returns the provider-reported shell exit code
because its noninteractive SDK result does not identify an originating signal.
Explicit keepalive maps to the provider primitive and carries cost guidance.

### Network and credential boundary

`--no-net` applies the Sandbox SDK outbound policy before untrusted execution.
Advanced network rules are rejected for Cloudflare in this wish.

For built-in agent API-key isolation, the deployment may store
`LIBRESBX_OPENAI_API_KEY` and `LIBRESBX_ANTHROPIC_API_KEY` as Worker secrets.
During a matching active agent workload, the outbound handler reads the
relevant Worker secret and injects it only at the contract-approved HTTPS
host, port, and header. It strips guest-supplied authorization, denies or
revalidates redirects, and verifies container identity plus active-workload
lease on every request. The material never enters Coordinator storage, guest
environment, argv, filesystem, backup, logs, diagnostics, or dry-run. Missing
deployment secrets produce actionable guidance to log in inside the guest,
provide an explicit guest environment value, configure the Worker secret, or
select local.

This intentionally does not project host OAuth state or support dynamic
host-side credential refresh. The accepted exact-placement boundary also
cannot promise containment if an allowed upstream reflects the injected secret
in its response; that limitation is documented rather than hidden behind
response scanning.

### Transport and provenance

The gateway accepts one normalized HTTPS origin without userinfo, query, or
fragment and derives same-origin WSS. It rejects redirects, plaintext,
certificate/hostname failure, and cross-origin authorization forwarding. The
Bearer appears only in the `Authorization` header, including the WebSocket
handshake, and every stateful route authenticates before body processing. The
host uses one maintained `aiohttp` dependency for bounded streaming HTTP, TLS,
and WebSocket transport.

The gateway package pins Node `22.22.3` with its bundled npm `10.9.8` and
commits exact Wrangler and Sandbox SDK versions with an integrity lockfile and
uses `npm ci`. Its Cloudflare Sandbox base image is pinned by the
SDK-compatible tag and immutable digest; `latest`, unpinned `npx`, and
update-on-deploy are forbidden. Authenticated preflight returns the
exact LibreSBX gateway protocol, SDK version, container build/image digest, RPC
mode, operations, outbound-interception support, R2 capability and configured
retention, fixed instance class, and stream/frame limits. The host compares
required values exactly before source upload or sandbox acquisition.

## Simplicity Case

- **Required seam:** A real second provider requires one application boundary;
  the local adapter remains the only place that understands Microsandbox.
- **Required gateway additions:** The stock bridge lacks authoritative
  LibreSBX inventory and durable workspace ownership. One catalog, one current
  backup pointer, and one active-workload lease fill those gaps.
- **R2 rather than custom persistence:** Cloudflare sandboxes lose local
  filesystem state after sleep; the SDK's own backup/restore primitive supplies
  persistence. A deployment lifecycle rule bounds orphan storage.
- **No bespoke recovery system:** Revision preconditions prevent stale writes;
  inventory exposes the durable outcome; uncertain command responses are never
  replayed; repeated `rm` handles the one partial-deletion case.
- **No dynamic credential store:** Optional API keys remain deployment-owned
  Worker secrets and are read only at an approved outbound request.
- **One fixed compute class:** Instance sizing is a deployment decision, not a
  new per-sandbox scheduler.
- **Deferred until demanded:** OAuth projection, advanced network rules, paste,
  multiple classes, warm pools, snapshot history, tunnels, and multi-tenancy.

## Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Local remains default; explicit/configured provider selection chooses Cloudflare. | Existing users remain unchanged and location stays an explicit trust/cost decision. |
| 2 | Management commands operate on exactly one selected provider. | Cross-provider inventory and selectors would create ambiguous identity and failures. |
| 3 | Use a user-deployed gateway on the official Sandbox SDK. | The SDK supplies runtime primitives; the gateway adds only missing lifecycle and auth semantics. |
| 4 | One deployment/key is one v1 tenant. | This avoids local owner identifiers and multi-tenant policy. |
| 5 | The gateway owns remote inventory, active state, fixed class, and current backup. | A host shadow database would drift and prevent use from another host. |
| 6 | Stream one bounded conventional tar or Git artifact over RPC. | RPC removes the earlier 32 MiB file limit; chunks and delta caches are unnecessary. |
| 7 | Keep one current R2 backup with deployment-configured TTL and longer bucket lifecycle. | Persistence is required; retention is an operator cost/privacy choice, not a hard-coded product value. |
| 8 | Use revision preconditions, one active-workload lease, and no automatic workload replay. | This handles concurrency and surviving PTYs without an operation journal. |
| 9 | Stop snapshots then destroys; remove deletes the container and exact current-backup objects before removing the record. | These mappings preserve lifecycle while making partial deletion repeatable. |
| 10 | The instance class is fixed in the gateway deployment. | Cloudflare class is deployment configuration; routing classes per sandbox adds a scheduler with no v1 requirement. |
| 11 | Support API-key forwarding only from optional Worker secrets. | It preserves the guest boundary without durable credential state; OAuth remains a separate feature. |
| 12 | Fail unsupported local-only capabilities before remote acquisition. | Silent degradation would misrepresent the requested environment. |
| 13 | Never fall back to local execution. | Remote location is an explicit user decision. |

## Public CLI and Setup Contract

Provider options remain in LibreSBX's pre-command/pre-`run` option position:

```text
sbx [--provider local|cloudflare]
    [--cloudflare-url HTTPS_ORIGIN]
    [other managed options]
    [run] [COMMAND...]
sbx [--provider local|cloudflare] ls [--json|-q|--quiet] [SELECTOR]
sbx [--provider local|cloudflare] exec SELECTOR COMMAND...
sbx [--provider local|cloudflare] sync [SELECTOR]
sbx [--provider local|cloudflare] stop [SELECTOR]
sbx [--provider local|cloudflare] rm [OPTIONS] SELECTOR
sbx [--provider local|cloudflare] cp SOURCE DESTINATION
sbx [--provider local|cloudflare] diagnose
```

Post-command provider options are rejected with the canonical form. `help` and
`version` are provider-free.

The existing host-owned config accepts scalar directives
`provider local|cloudflare` and `cloudflare-url HTTPS_ORIGIN`.
`--provider` and `--cloudflare-url` are saveable with `--save`. Managed
run/save precedence is explicit CLI, project config, global config, then
built-in `local`. Management and `diagnose` use explicit CLI,
invocation-current-directory project config, global config, then `local`; they
never probe another provider. A not-found error names the selected provider
and shows the exact explicit-provider retry.

The gateway origin resolves as explicit `--cloudflare-url`, then
`LIBRESBX_CLOUDFLARE_URL`, project `cloudflare-url`, then global
`cloudflare-url`. The client Bearer comes only from
`LIBRESBX_CLOUDFLARE_API_KEY` and is not saveable. The Worker stores the
matching `LIBRESBX_GATEWAY_API_KEY`, bucket-scoped `R2_ACCESS_KEY_ID` and
`R2_SECRET_ACCESS_KEY`, and optional agent API-key secrets. Its deployment sets
`CLOUDFLARE_ACCOUNT_ID`, `BACKUP_BUCKET_NAME`, and
`LIBRESBX_BACKUP_TTL_SECONDS`. Wrangler
`containers[].instance_type` is the sole instance-class authority; the gateway
manifest value is generated from and contract-tested against it, with no
operator-set class environment label.

The committed Wrangler contract names the Sandbox SDK container/Durable Object
binding `SANDBOX`, the LibreSBX catalog Durable Object binding and class
`COORDINATOR`/`Coordinator` with an explicit migration tag, and the dedicated
R2 binding `BACKUP_BUCKET`. Public variables and secrets are exactly the names
above plus the optional `LIBRESBX_OPENAI_API_KEY` and
`LIBRESBX_ANTHROPIC_API_KEY`.

The gateway deploys from the `cloudflare-gateway/` directory of a source
checkout at an exact recorded LibreSBX commit; it is not bundled inside the
Python wheel. Release work later maps that commit into a matching release tag.
The setup tutorial covers: Workers Paid/Containers access; a dedicated R2
bucket and lifecycle longer than the chosen backup TTL; checkout/commit
verification; the pinned Node toolchain and `npm ci`; committed
Wrangler/container deployment and bindings; gateway and R2 secret
creation/rotation; optional agent secrets; origin/client-key configuration;
`diagnose`; local-only dry-run; and a first sandbox. Upgrade checks out the
exact intended commit (or its matching tag after release), uses the committed
lockfile/image digest, applies the declared Durable Object migration, and
requires compatible `diagnose` output before further use.

Missing or invalid origin/key, TLS failure, protocol/image mismatch, missing R2
binding, invalid retention, and unsupported options each fail with one concise
what/why/next message and state that no sandbox launched and local was not
used. Normal workloads otherwise return the provider-observable exit status.

## Support, Inspection, and Failure UX

| Surface | Cloudflare behavior |
|---------|---------------------|
| Isolated Git workspace, unpublished commits, `--git-seed-mode` | Supported through existing seed/return policy and streamed transfer. |
| Non-Git directory, `--disable-git-isolation`, saved/CLI `bind` | Rejected before network activity; initialize/commit Git or select `local`. |
| `ro-bind` | Supported as a bounded snapshot copied into the guest, not a live host path. |
| `env`, autostop/keepalive, `--new`, `--name`, `--force` | Supported with normalized lifecycle semantics. |
| `--cpus`, `--memory`, or saved resource values | Rejected; change the fixed gateway deployment class or select `local`. |
| Built-in Codex/Claude templates | Supported by pinned image preparation, guest login/explicit guest env, or optional deployment API-key interception. Host OAuth projection is out. |
| Custom template `COPY`, `RUN`, `ENV`, `ENTRYPOINT` | Supported after provider-neutral validation and streamed inputs. |
| Template `FROM`, raw image selector, guest image build | Rejected; bake trusted dependencies into the gateway image or select `local`. |
| Terminal text/native or bracketed paste | Supported as uninterpreted PTY bytes. |
| Enhanced host image/file paste helper | Not installed for Cloudflare; a qualifying agent PTY still launches and raw Ctrl+V is forwarded. Use `cp` from the host or select `local`. |
| `--disable-credential-isolation` | Rejected; use isolated Worker-secret forwarding, explicit guest env/login, or `local`. |
| `--no-net` | Supported through provider-native outbound controls. |
| Advanced outbound rules and public ports/tunnels | Out; no option is silently ignored. |

Any unsupported saved directive blocks before network activity and identifies
its config path/line, why Cloudflare cannot preserve it, and an exact
alternative.

Cloudflare dry-run is entirely local: no DNS, TLS, auth, upload, acquisition,
or mutation. It renders provider, normalized non-secret origin,
sandbox/workspace identity, “deployment-defined” instance class and retention,
keepalive/autostop, network intent, template steps, streamed inputs, optional
credential placements without values, and would-be gateway operations. It
directs users to `diagnose` for live class/retention/capabilities.

Cloudflare `diagnose` is authenticated and read-only. It checks origin
normalization, TLS/certificate, Bearer auth, exact protocol/SDK/image/RPC
manifest, outbound interception, R2 binding, positive backup TTL, fixed
instance class, and stream/frame limits. It performs zero sandbox acquisition,
restore, upload, lease, or mutation and prints exact remediation.

When Cloudflare is selected, human `ls` uses compact `NAME`, `STATE`, `CLASS`,
`BACKUP-EXPIRES`, and `ACTIVE` fields. Its JSON rows
contain `name`, `provider`, `workspace`, `state`, `instance_class`,
`created_at`, nullable `backup` (`revision`, `expires_at`, `durability`),
nullable `active_workload` (`kind`, `started_at`), and nullable `git_dirty`.
`state` may be `deleting` while repeated `rm` completes exact backup deletion.
Provider IDs and guest diagnostics are bounded untrusted strings. Because
management never aggregates providers, selected-local human and JSON inventory
remain byte-for-byte compatible with the existing Microsandbox output.

On a lost workload response, the CLI prints the sandbox, last inspected
revision, whether inventory now shows a newer durable revision, and the exact
`sbx --provider cloudflare ls --json` command. It explicitly says the command
will not be replayed and that its exit result may be unavailable. Users inspect
or sync the workspace before deciding on another command. `stop` and `rm`
remain repeatable according to their idempotent mappings.

## Current State and Dependencies

Current `main` at design time (`1a7afc47a3f347a89a9cce74dfe430ceaece683b`)
routes managed and provider commands directly through
`microsandbox_backend.py`; `sbx_compat` emits provider-shaped argv, and
`git_return.py` embeds an `msb_executable`. The wish must perform the provider
extraction rather than assume an interface exists.

The only cross-wish dependency is `extensible-sync-integrations` for shared
`sync` lifecycle and failure precedence; it is currently `APPROVED`.
Cloudflare OAuth, paste, and advanced network parity are explicitly deferred
follow-ups and may depend on their respective wishes after those integrate.

## Delivery Decomposition

This remains one end-to-end wish because neither an unused provider abstraction
nor a standalone gateway gives users the requested launch experience. Work is
split into seven independently reviewed groups:

1. provider-neutral application boundary and unchanged local adapter, after
   the approved synchronization wish is integrated;
2. pinned gateway protocol, authentication, minimal catalog, and fixed-class
   authority;
3. Sandbox SDK command/file/PTY transport and active-lease reconciliation;
4. one-current-backup R2 durability, stop/restore, and repeatable removal;
5. built-in-agent Worker-secret interception with optional deployment secrets;
6. Cloudflare host client, workspace/Git transport, CLI/config/management,
   offline policy, and fake-gateway end-to-end tests;
7. deployment/upgrade/decommission docs, CI/package gates, and real-Cloudflare
   proof.

Groups 2–5 form small gateway slices; Groups 3 and 4 build on Group 2, and
Group 5 builds on Group 3. Group 1 starts only after
`extensible-sync-integrations` is integrated and its exact commit is recorded.
Group 6 depends on Groups 1–5; Group 7 depends on Group 6. Each group must pass
its review before the next wave, and the feature is not integrated in a partial
state.
Documentation includes a first-run tutorial; upgrade, key rotation, provider
switch, uncertain-result inspection, and decommission how-tos; complete CLI,
config, environment, output, error, and support reference; and explanation of
trust, sleep persistence, retention/orphans, and cost.

The normal credential-free CI uses Node `22.22.3` through
`actions/setup-node@48b55a011bda9f5d6aeb4c2d9c7362e8dae4041e`
(`v6.4.0`) and runs gateway `npm ci`, unit tests, typecheck, and lint in
addition to Python gates. The real
Cloudflare suite remains opt-in to avoid secrets in ordinary CI, but successful
Group 7 completion requires explicitly supplied endpoint/key/bucket
prerequisites and a recorded passing run; absent prerequisites block that group
rather than convert the proof to a passing skip.

## Risks & Assumptions

| # | Risk | Severity | Mitigation |
|---|------|----------|------------|
| 1 | Cloudflare, the gateway, R2, and the authenticated network path become trusted with host source and optional API keys. | High | Make the changed boundary explicit; require user-owned HTTPS deployment/key and dedicated bucket; keep guest data untrusted. |
| 2 | Sandbox SDK/toolchain APIs and images evolve. | High | Pin SDK/Wrangler/Node/image digest with integrity lock; use RPC and exact authenticated preflight before upload/acquisition. |
| 3 | A response can be lost after a command or backup publication. | High | Require inspected revision, CAS the backup pointer, retain the prior backup before publication, expose the resulting revision, and never replay a workload automatically. |
| 4 | Backup expiry or failed deletion can lose or retain source unexpectedly. | High | Require operator-selected TTL, expose expiry, use a dedicated scoped bucket, delete documented exact keys, and configure a longer lifecycle bound for orphans. |
| 5 | Credential interception can drift or an allowed upstream can reflect a secret. | High | Pin exact hosts/ports/headers; strip guest auth; validate redirects and active identity; keep secrets only in Worker secret storage; document reflection limitation. |
| 6 | Initial transfer and Git exchange are slower than local copy. | Medium | Stream one bounded artifact with progress; add no chunks/cache/delta protocol until measured. |
| 7 | Keepalive, fixed instance class, R2, Workers, and egress incur cost. | Medium | Keep local default, require explicit selection, expose live configuration in diagnose/inventory, document cost, and omit warm pools. |
| 8 | Live binds and non-Git directories cannot be equivalent remotely. | Medium | Scope v1 to isolated Git workspaces and reject unsupported requests before network activity. |
| 9 | Two clients can target one sandbox concurrently. | Medium | Serialize catalog mutations, use revision preconditions and one active-workload lease, and return busy/stale rather than merging streams. |

## Success Criteria

- [ ] With no provider selection, current local behavior, output, tests, and
  Microsandbox discovery remain unchanged.
- [ ] CLI compatibility produces normalized application requests; one
  application service owns lifecycle policy; only the local adapter imports or
  constructs Microsandbox-specific values.
- [ ] Explicit or saved Cloudflare selection uses ordinary managed syntax
  without probing `msb` or `/dev/kvm`, and any failure never selects local.
- [ ] CLI grammar, config/environment names and precedence, management lookup,
  provider-free help/version, and provider-scoped not-found guidance match the
  public contract.
- [ ] An isolated Git project with unpublished commits can launch remotely,
  preserve provider-observable workload status, synchronize committed guest
  branches, stop, restore after destruction, and remove through ordinary CLI
  commands.
- [ ] `ls`, selection, reuse, `--new`, `exec`, `sync`, `stop`, `rm`, and `cp`
  use the single-tenant provider-authoritative catalog.
- [ ] Interactive sessions preserve raw bytes, resize, input, and
  provider-observable exit code; no exact Cloudflare signal provenance is
  claimed.
- [ ] A workspace above 32 MiB transfers as one bounded RPC stream; import
  preserves Git symlinks without following them and rejects hardlinks, special
  files, traversal, and limit violations; returned Git enters only a private
  host file and existing trusted-Git fsck/refspec/atomic-ref handling.
- [ ] A workspace mutation is durable only after revision-CAS publication of a
  new R2 backup; failure before publication retains the prior backup, while
  response loss never causes automatic workload replay.
- [ ] Backup begins only after the recorded foreground process and tracked
  process group are terminal; a live descendant remains busy, force terminates
  the group, and documentation states that detached/unmanaged writers are
  unsupported and only completed writes receive the SDK consistency guarantee.
- [ ] Sleep or stop followed by reuse restores the last complete unexpired
  workspace; configured TTL/expiry are visible; superseded cleanup covers the
  documented two keys and lifecycle bounds orphans.
- [ ] Stop/remove preserve active-workload refusal and force behavior after PTY
  disconnect; partial remove remains visibly `deleting`, and repeated `rm`
  retries exact current-backup deletion without a general recovery subsystem.
- [ ] A surviving active lease is reconciled from its recorded provider process
  and starting revision: live stays busy, terminal completes/reports the
  backup boundary before clearing, unknown remains uncertain/force-only, and a
  deadline alone never clears it.
- [ ] Cloudflare rejects CPU/memory requests before network activity; dry-run
  labels class/retention deployment-defined; diagnose and inventory show exact
  deployed values.
- [ ] `--no-net` denies public guest egress before execution.
- [ ] Optional OpenAI/Anthropic deployment secrets never enter guest state,
  Coordinator storage, backup, logs, diagnostics, or dry-run and reach only
  exact approved HTTPS destinations/headers during a matching active workload;
  host OAuth is not claimed.
- [ ] The gateway key never appears in saved config, argv, logs, diagnostics,
  dry-run, or exception text.
- [ ] Origin validation rejects plaintext, userinfo, query, fragment,
  redirects, certificate/hostname failure, and cross-origin authorization;
  stateful routes authenticate before body processing.
- [ ] Lockfile/toolchain/base-image digest and authenticated capability manifest
  pin one compatible SDK/image/RPC contract; mismatch fails before upload or
  acquisition.
- [ ] Wrangler exposes exactly `SANDBOX`, `COORDINATOR`/`Coordinator` with its
  migration, and `BACKUP_BUCKET`; production backup preflight validates
  matching `CLOUDFLARE_ACCOUNT_ID`, `BACKUP_BUCKET_NAME`,
  `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, and positive TTL.
- [ ] Every support-matrix row is locked by parser/config/provider tests;
  unsupported saved directives fail before network activity with provenance
  and an exact alternative; raw/native PTY paste remains byte-transparent while
  the enhanced image/file helper is absent and `cp` is documented.
- [ ] Dry-run performs no network activity and renders the non-secret plan;
  diagnose performs the specified read-only checks with no acquisition or
  mutation; Cloudflare inventory matches its settled schema while local
  inventory remains byte-for-byte compatible.
- [ ] An uncertain workload response prints sandbox/revision/inventory guidance,
  states that exit status may be unavailable, and never launches a replay.
- [ ] Fake-gateway tests cover hostile identifiers, streaming frames/archives,
  Git refs, revision conflicts, backup expiry/publication/delete failures,
  truncation, disconnects, timeouts, concurrent clients, active leases,
  partial deletion, and no fallback.
- [ ] With explicit endpoint/key/bucket prerequisites, the opt-in real
  Cloudflare tests are recorded passing and prove noninteractive and PTY execution,
  transfer above 32 MiB, R2 restoration after destruction, Git return, offline
  denial, optional credential non-disclosure, stop/remove cleanup, and no local
  fallback; absent prerequisites block completion rather than count as a pass.
- [ ] Documentation provides reproducible deployment/upgrade/decommission,
  setup verification, the named tutorial/how-to/reference/explanation
  deliverables, exact-source-commit gateway discovery, concise
  help/man-page/package-description coverage, and no project version change.
- [ ] Credential-free CI pins Node and its setup action and runs gateway
  install/test/typecheck/lint; static CI tests enforce the pinning and gateway
  gate while keeping the real-provider suite opt-in.

## Next Step

After an independent design review returns SHIP, persist the evidence below and
verify its content digest before running `wish`.

<!-- genie-design-review:start -->
## Design Review Evidence

- **Verdict:** SHIP
- **Reviewed content SHA-256:** `da1a3e0c57c16e41b9902d8bc1cc4438c9cbd79d0597ed4aca6689c897351835`
- **Reviewer:** Codex /root/cloudflare_design_review
- **Reviewed at:** 2026-07-28T11:23:10.000Z
<!-- genie-design-review:end -->
